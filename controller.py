from __future__ import annotations

import asyncio
import math
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

if __package__:
    from .native import WindowsInput
    from .overlay import Overlay
    from .snapshot import center, intersect, is_password, pixels, save_png, scan
else:
    from native import WindowsInput
    from overlay import Overlay
    from snapshot import center, intersect, is_password, pixels, save_png, scan


def bezier_path(start, end, pace):
    x, y = start
    dx, dy = end[0]-x, end[1]-y
    distance = math.hypot(dx, dy)
    if pace == "instant" or not distance:
        return [(*end, 0)]
    fraction = min(distance/900, 1)
    duration = .12 + .10*fraction if pace == "fast" else .32 + .30*fraction
    bend = random.uniform(-.12, .12)
    a = (x+.30*dx-bend*dy, y+.30*dy+bend*dx)
    b = (x+.72*dx-bend*dy/2, y+.72*dy+bend*dx/2)
    steps = round(duration*54)
    points = []
    for step in range(1, steps+1):
        t = step/steps
        s = t*t*(3-2*t)
        u = 1-s
        points.append((round(u**3*x + 3*u*u*s*a[0] + 3*u*s*s*b[0] + s**3*end[0]),
                       round(u**3*y + 3*u*u*s*a[1] + 3*u*s*s*b[1] + s**3*end[1]), t*duration))
    return points


class TakenOver(Exception):
    pass


class DesktopController:
    def __init__(self, config, character, *, backend=None, inputs=None, overlay=None):
        self.config, self.character = dict(config), character
        self.desktop, self.input = backend, inputs
        self.missing_element = ()
        self.overlay = overlay or Overlay()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sakura-desktop")
        self.runner = asyncio.Runner()
        self.pause_request = threading.Event()
        self.request_reason = ""
        self.reason = None
        self.point = self.target = None
        self.refs, self.windows = {}, {}
        self.next_window = 1
        self.status = ""
        self.box = None

    def close(self):
        self.pause_request.set()
        def release():
            try:
                self.overlay.close()
            finally:
                self.runner.close()
                self.refs.clear()
                self.desktop = None
        try:
            self.worker.submit(release).result()
        finally:
            self.worker.shutdown()

    def _show(self, *, ripple=False):
        if self.config["show_overlay"]:
            self.overlay.show({"character": self.character, "status": self.status, "point": self.point,
                               "box": self.box, "paused": self.reason is not None, "ripple": ripple})

    def _refresh(self):
        if self.config["show_overlay"] and self.reason is not None:
            self._show()
        else:
            self.overlay.hide()

    def configure(self, values):
        def apply():
            self.config = dict(values)
            self._refresh()
            return "applied"
        return self.worker.submit(apply).result()

    def update_character(self, character):
        def apply():
            self.character = character
            self._refresh()
        self.worker.submit(apply).result()

    def _check(self, hwnd=None, *, start=False):
        if self.pause_request.is_set():
            raise TakenOver(self.request_reason or "已由用户接管")
        if self.input.secure_desktop():
            raise TakenOver("Windows 安全桌面需要用户操作")
        escape = self.input.arm_escape() if start else self.input.escape()
        if escape:
            raise TakenOver("用户按下 Esc")
        pos = self.input.position()
        if self.point is not None and self.config["takeover_on_mouse_move"] and math.dist(pos, self.point) > 24:
            raise TakenOver("用户移动了鼠标")
        if hwnd is not None and self.input.foreground() != hwnd:
            raise TakenOver("前台窗口已切换")
        if self.point is None:
            self.point = pos

    def _foreground(self):
        return self.input.window(self.input.foreground())

    @staticmethod
    def _own(win):
        return win.pid in {os.getpid(), os.getppid()}

    def _guard(self, win):
        if win and win.app.lower() in {"consent.exe", "credentialuibroker.exe"}:
            raise TakenOver("Windows 身份验证窗口需要用户操作")

    def _list(self):
        active = self.input.foreground()
        previous = {(w.hwnd, w.pid): key for key, w in self.windows.items()}
        windows, lines = {}, []
        for w in self.input.windows():
            if self._own(w):
                continue
            key = previous.get((w.hwnd, w.pid))
            if not key:
                key = f"w{self.next_window}"
                self.next_window += 1
            windows[key] = w
            x, y, width, height = w.box
            lines.append(f"[{key}]{'*' if active == w.hwnd else ''} {w.title} | {w.app} | ({x}, {y}) {width}×{height}")
        self.windows = windows
        return {"windows": "\n".join(lines)}

    def _resolve(self, target=None):
        if target:
            self._list()
            if re.fullmatch(r"w\d+", target):
                win = self.windows.get(target)
            else:
                key = target.casefold()
                win = next((w for w in self.windows.values() if key in w.title.casefold() or key in w.app.casefold()), None)
        else:
            win = self._foreground()
        if not win or self._own(win):
            raise ValueError(f"找不到可操作的窗口：{target or '当前前台窗口'}")
        self._guard(win)
        return win

    async def _root(self, win):
        if self.input.foreground() == win.hwnd:
            root = await self.desktop.get_current_window()
            if self.input.foreground() == win.hwnd and root.process_id() == win.pid:
                return root
        # 后台快照不改变焦点；同进程同名窗口按位置区分。
        matches = [el for el in self.desktop.root().children() if el.process_id() == win.pid and el.name() == win.title]
        if len(matches) == 1:
            return matches[0]
        for element in matches:
            if pixels(element.bounds()) == win.box:
                return element
        raise ValueError("目标窗口已变化，请重新列出窗口")

    async def _read(self, win):
        # 自绘窗口可能只提供屏幕像素，仍可按坐标点击、截图或使用媒体键。
        try:
            root = await self._root(win)
        except self.missing_element:
            return {}, ""
        return scan(root, win.box, self._check)

    async def _snapshot(self, win):
        refs, summary = await self._read(win)
        self._check()
        self.target, self.refs = win, refs
        return {"snapshot": (win.title + "\n" + summary).rstrip()}

    def _target(self, args):
        if args.get("ref"):
            ref = args["ref"].removeprefix("@")
            if ref not in self.refs:
                raise ValueError(f"元素编号已失效，请重新获取快照：{ref}")
            win = self.input.window(self.target.hwnd)
            if not win or win.pid != self.target.pid:
                raise ValueError("目标窗口已关闭，请重新获取快照")
            self._guard(win)
            return win, self.refs[ref][0]
        if "x" in args and "y" in args:
            win = self.input.window(self.input.at((args["x"], args["y"])))
            if not win or self._own(win):
                raise ValueError("坐标处没有可操作的窗口")
            self._guard(win)
            return win, None
        return self._resolve(args.get("window")), None

    def _element_box(self, element, win):
        box = intersect(pixels(element.bounds()), win.box)
        if not box or not element.is_visible() or not element.is_enabled():
            raise ValueError("元素已不可操作，请重新获取快照")
        return box

    def _focus(self, win):
        self._check()
        self.input.focus(win.hwnd)
        self._check(win.hwnd)
        win = self.input.window(win.hwnd)  # 还原窗口后重新读取物理坐标。
        if not win:
            raise ValueError("目标窗口已关闭，请重新获取快照")
        self._guard(win)
        return win

    def _wait(self, delay, hwnd=None):
        end = time.monotonic() + delay
        while True:
            self._check(hwnd)
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, .015))

    def _move(self, point, win):
        start = time.monotonic()
        self._check(win.hwnd)
        self.point = self.input.position()
        path = bezier_path(self.point, point, self.config["pace"])
        last_frame = start
        for index, (x, y, at) in enumerate(path):
            # 高分辨率屏幕绘制较慢时跳过逾期帧，始终送达终点。
            if 0 < index < len(path)-1 and start+path[index+1][2] < time.monotonic():
                continue
            self._wait(start+at-time.monotonic(), win.hwnd)
            self.input.move((x, y))
            self.point = (x, y)
            now = time.monotonic()
            if index in (0, len(path)-1) or now-last_frame >= .028:
                self._show()
                last_frame = now

    def _aim(self, args, win, element):
        if element is not None:
            self.box = self._element_box(element, win)
        elif "x" in args and "y" in args:
            self.box = (args["x"]-9, args["y"]-9, 18, 18)
        elif "direction" in args:
            self.box = win.box
        else:
            raise ValueError("点击需要元素 ref 或绝对坐标 x、y")
        point = center(self.box)
        self._move(point, win)
        self._check(win.hwnd)
        if element is not None:
            self.box = self._element_box(element, win)
            point = center(self.box)
            if point != self.point:
                self._check(win.hwnd)
                self.input.move(point)
                self.point = point
                self._show()
        if self.input.at(point) != win.hwnd:
            raise ValueError("目标被另一个窗口遮挡，请重新获取快照")

    def _click(self, args, win, element):
        if element is not None:
            if is_password(element.attributes()):
                raise TakenOver("密码框需要用户操作")
        elif self.target and (self.target.hwnd, self.target.pid) == (win.hwnd, win.pid):
            for candidate, box in self.refs.values():
                if intersect((*self.point, 1, 1), box) and is_password(candidate.attributes()):
                    if candidate.is_visible() and intersect((*self.point, 1, 1), pixels(candidate.bounds())):
                        raise TakenOver("密码框需要用户操作")
        for index in range(2 if args.get("double_click") else 1):
            if index:
                self._wait(.045, win.hwnd)
            self._check(win.hwnd)
            self._guard(self._foreground())
            point = self.input.position()
            if self.input.at(point) != win.hwnd or not intersect((*point, 1, 1), self.box):
                raise TakenOver("光标已离开目标")
            self._check(win.hwnd)
            self.input.click(args.get("button", "left"))
        self._show(ripple=True)

    def _type(self, args, win):
        try:
            focus = self.desktop.focused_element()
            attrs = focus.attributes() if focus is not None else None
        except RuntimeError:
            # 自绘窗口可能没有可查询的 UIA 焦点元素。
            attrs = None
        if attrs is not None and is_password(attrs):
            raise TakenOver("密码框需要用户操作")
        if args.get("clear"):
            for key in ("Ctrl+A", "Backspace"):
                self._check(win.hwnd)
                self.input.hotkey(key)
        text, pace = args["text"], self.config["pace"]
        i = 0
        while i < len(text):
            self._check(win.hwnd)
            size = 1
            if pace == "instant":
                size = len(text)
            elif not text[i].isascii() and i+1 < len(text) and not text[i+1].isascii():
                size = random.choice((1, 2))
            self.input.type_text(text[i:i+size])
            i += size
            if i < len(text):
                self._wait(random.uniform(.035, .105) * (.4 if pace == "fast" else 1), win.hwnd)
        if args.get("press_enter"):
            self._check(win.hwnd)
            self.input.hotkey("Enter")

    async def _capture(self, args):
        screen = args.get("scope") == "screen"
        self.overlay.hide()
        if screen:
            win = self._foreground()
            if win and self._own(win):
                win = None
        elif args.get("window") or self.target is None:
            win = self._resolve(args.get("window"))
        else:
            win = self.input.window(self.target.hwnd)
            if not win or win.pid != self.target.pid:
                raise ValueError("目标窗口已关闭，请重新获取快照")
        self._guard(win)
        refs = {}
        if screen:
            monitor = await self.desktop.get_active_monitor()
            origin = (monitor.x, monitor.y)
            if args.get("annotate") and win:
                refs, _ = await self._read(win)
            self._check()
            capture = await self.desktop.capture_monitor(monitor)
        else:
            origin = win.box[:2]
            root = await self._root(win)
            if args.get("annotate"):
                refs, _ = scan(root, win.box, self._check)
            self._check()
            capture = root.capture()
        self._check()
        self._guard(self._foreground())
        save_png(capture, args["path"], origin, refs)
        if args.get("annotate"):
            self.target, self.refs = win, refs
        self._check()
        return {"title": win.title if win else "活动屏幕", "width": capture.width, "height": capture.height}

    async def _app(self, action, target):
        self._check()
        if action == "open" and not re.fullmatch(r"w\d+", target):
            self.desktop.open_application(target)
        else:
            win = self._resolve(target)
            if action == "focus":
                return await self._snapshot(self._focus(win))
            if action == "open":
                self._focus(win)
            else:
                self._check()
                self.input.manage(win.hwnd, action)
        self._check()
        self._guard(self._foreground())
        self.refs, self.target = {}, None
        return self._list()

    async def _dispatch(self, tool, args):
        if tool == "handover":
            if args["action"] == "pause":
                raise TakenOver(args.get("reason") or "已由用户接管")
            self.reason = self.point = self.target = None
            self.refs.clear()
            self.pause_request.clear()
            self.overlay.hide()
            return {"pausedForUser": False}
        if self.reason is not None:
            return {"pausedForUser": True, "reason": self.reason}
        if self.input is None:
            self.input = WindowsInput()
        self._check(start=True)
        if self.desktop is None:
            from terminator import Desktop, ElementNotFoundError, UnsupportedOperationError
            self.missing_element = (ElementNotFoundError, UnsupportedOperationError)
            self.desktop = Desktop()
        current = self._foreground()
        self._guard(current)
        if tool == "windows":
            return self._list()
        if tool == "snapshot":
            return await self._snapshot(self._resolve(args.get("window")))
        if tool == "screenshot":
            return await self._capture(args)

        action = args.get("action")
        label = args.get("label") or args.get("target") or ""
        verbs = {"app": "正在管理窗口", "click": "正在点击", "type": "正在输入",
                 "scroll": "正在滚动", "hotkey": "正在按键", "media": "正在控制媒体"}
        self.status = verbs[tool] + (f"「{label}」" if label else "")
        self._show()
        try:
            if tool == "app":
                return await self._app(action, args["target"])
            if tool == "media":
                self._check()
                self.input.media(action)
                return {"action": action}

            if tool == "hotkey":
                self._check(current.hwnd if current and not self._own(current) else None)
                self.input.hotkey(args["key"])
            else:
                win, element = self._target(args)
                win = self._focus(win)
                if tool in {"click", "scroll"} or element is not None:
                    self._aim(args, win, element)
                if tool == "click" or (tool == "type" and element is not None):
                    self._click(args, win, element)
                if tool == "type":
                    self._type(args, win)
                elif tool == "scroll":
                    for _ in range(args.get("amount", 3)):
                        self._check(win.hwnd)
                        if self.input.at(self.input.position()) != win.hwnd:
                            raise TakenOver("光标已离开目标窗口")
                        self.input.scroll(args["direction"])
                        if self.config["pace"] != "instant":
                            self._wait(.065 if self.config["pace"] == "natural" else .02, win.hwnd)
            self._check()
            current = self._foreground()
            self._guard(current)
            if not current or self._own(current):
                self.target, self.refs = None, {}
                return self._list()
            return await self._snapshot(current)
        finally:
            self.box = None
            self.overlay.finish()

    def _pause(self, reason):
        self.reason = reason
        self.box, self.target, self.refs = None, None, {}
        self._show()
        return {"pausedForUser": True, "reason": reason}

    async def _execute(self, tool, args):
        try:
            return await self._dispatch(tool, args)
        except TakenOver as error:
            return self._pause(str(error))
        except (OSError, RuntimeError):
            # UAC 切换可能恰好发生在阻塞的 UIA/Win32 调用内部。
            if self.input is not None and self.input.secure_desktop():
                return self._pause("Windows 安全桌面需要用户操作")
            raise
        finally:
            self.point = None

    def run(self, tool, args):
        if tool == "handover" and args["action"] == "pause":
            self.request_reason = args.get("reason", "")
            self.pause_request.set()
        return self.worker.submit(lambda: self.runner.run(self._execute(tool, args))).result()
