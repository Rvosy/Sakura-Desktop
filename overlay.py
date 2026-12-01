"""不获取焦点的 Win32 演出层。GUI 线程空闲时阻塞在 GetMessage。"""
import ctypes as C
import os
import queue
import threading
import time
from concurrent.futures import Future
from ctypes import wintypes as W
from pathlib import Path

if __package__:
    from .native import bind, checked
    from .snapshot import Image, ImageDraw, center
else:
    from native import bind, checked
    from snapshot import Image, ImageDraw, center
from PIL import ImageColor, ImageFont


def load_font(directory):
    for name in ("msyh.ttc", "segoeui.ttf"):
        try:
            return ImageFont.truetype(str(directory / name), 14)
        except OSError:
            continue
    return ImageFont.load_default()


def paint(size, origin, state, font, wave):
    image = Image.new("RGBA", size)
    draw = ImageDraw.Draw(image)
    name = state["character"].get("displayName") or "Sakura"
    tokens = state["character"].get("themeTokens") or {}
    primary = tokens.get("primary") or "#c65884"
    accent = tokens.get("accent") or "#ed97b3"
    ox, oy = origin
    left, top, right, bottom = 0, 0, size[0]-1, size[1]-1
    for inset in range(6):
        color = (*ImageColor.getrgb(accent)[:3], 48 - inset*7)
        draw.rectangle((left+inset, top+inset, right-inset, bottom-inset), outline=color)
    if state.get("box"):
        x, y, w, h = state["box"]
        draw.rounded_rectangle((x-ox, y-oy, x-ox+w-1, y-oy+h-1), radius=6, outline=accent, width=2)
    point = state.get("point")
    if point and not state.get("paused") and ox <= point[0] <= ox+right and oy <= point[1] <= oy+bottom:
        x, y = point
        x, y = x-ox, y-oy
        if 0 <= wave < 1:
            r = 4 + wave*22
            draw.ellipse((x-r, y-r, x+r, y+r), width=2, outline=(*ImageColor.getrgb(primary)[:3], int(245*(1-wave))))
        draw.polygon([(x,y), (x+19,y+14), (x+10,y+16), (x+6,y+24)], fill=primary, outline="white", width=2)
        tag_w = draw.textlength(name, font=font)+12
        tx = max(left, min(x+15, right-tag_w))
        ty = max(top, min(y+20, bottom-23))
        draw.rounded_rectangle((tx, ty, tx+tag_w, ty+23), radius=7, fill=primary)
        draw.text((tx+6, ty+11), name, font=font, anchor="lm", fill="white")
    status = "已由你接管 · 完成后告诉我继续" if state.get("paused") else name + " · " + state["status"]
    width = draw.textlength(status, font=font)+40
    x, y = (left+right-width)/2, bottom-57
    draw.rounded_rectangle((x,y,x+width,y+35), radius=18, fill=tokens.get("bubbleBackground") or "#fff7fb",
                           outline=tokens.get("border") or "#e4becf")
    draw.ellipse((x+13,y+14,x+20,y+21), fill=primary)
    draw.text((x+26,y+17), status, font=font, anchor="lm", fill=tokens.get("text") or "#3e2634")
    return image


class Header(C.Structure):
    _fields_ = [("size", W.DWORD), ("width", W.LONG), ("height", W.LONG), ("planes", W.WORD),
                ("depth", W.WORD), ("compression", W.DWORD), ("bytes", W.DWORD), ("xppm", W.LONG),
                ("yppm", W.LONG), ("used", W.DWORD), ("important", W.DWORD)]


class MonitorInfo(C.Structure):
    _fields_ = [("size", W.DWORD), ("monitor", W.RECT), ("work", W.RECT), ("flags", W.DWORD)]


class Surface:
    def __init__(self, user):
        self.user = u = user
        g = self.gdi = C.WinDLL("gdi32", use_last_error=True)
        ptr = C.c_void_p
        bind(u, "SetThreadDpiAwarenessContext", W.HANDLE, W.HANDLE)(-4)
        bind(u, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int,
             C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, ptr)
        bind(u, "DestroyWindow", W.BOOL, W.HWND)
        bind(u, "SetWindowDisplayAffinity", W.BOOL, W.HWND, W.DWORD)
        bind(u, "ShowWindow", W.BOOL, W.HWND, C.c_int)
        bind(u, "MonitorFromPoint", W.HANDLE, W.POINT, W.DWORD)
        bind(u, "GetMonitorInfoW", W.BOOL, W.HANDLE, C.POINTER(MonitorInfo))
        bind(u, "UpdateLayeredWindow", W.BOOL, W.HWND, W.HDC, C.POINTER(W.POINT), C.POINTER(W.SIZE),
             W.HDC, C.POINTER(W.POINT), W.DWORD, ptr, W.DWORD)
        bind(g, "CreateCompatibleDC", W.HDC, W.HDC)
        bind(g, "DeleteDC", W.BOOL, W.HDC)
        bind(g, "CreateDIBSection", W.HBITMAP, W.HDC, ptr, W.UINT, C.POINTER(ptr), W.HANDLE, W.DWORD)
        bind(g, "SelectObject", W.HGDIOBJ, W.HDC, W.HGDIOBJ)
        bind(g, "DeleteObject", W.BOOL, W.HGDIOBJ)
        self.font = load_font(Path(os.environ["WINDIR"]) / "Fonts")
        self.flush = bind(C.WinDLL("dwmapi"), "DwmFlush", W.LONG)
        # LAYERED | TRANSPARENT | TOPMOST | NOACTIVATE | TOOLWINDOW
        self.hwnd = checked(u.CreateWindowExW(0x080800A8, "STATIC", "", 0x80000000, 0, 0, 0, 0,
                                               None, None, None, None))
        u.SetWindowDisplayAffinity(self.hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE；截图时还会同步隐藏
        self.dc = self.bitmap = self.previous = None
        self.size = None

    def free_bitmap(self):
        if self.bitmap:
            self.gdi.SelectObject(self.dc, self.previous)
            self.gdi.DeleteObject(self.bitmap)
            self.bitmap = None

    def frame(self, state, wave):
        u = self.user
        point = center(state["box"]) if state.get("box") else state.get("point") or (0, 0)
        info = MonitorInfo(C.sizeof(MonitorInfo))
        checked(u.GetMonitorInfoW(u.MonitorFromPoint(W.POINT(*point), 2), C.byref(info)))
        r = info.monitor
        ox, oy, w, h = r.left, r.top, r.right-r.left, r.bottom-r.top
        if self.size != (w, h):
            self.free_bitmap()
            if not self.dc:
                self.dc = checked(self.gdi.CreateCompatibleDC(None))
            self.bits = C.c_void_p()
            header = Header(C.sizeof(Header), w, -h, 1, 32)
            self.bitmap = checked(self.gdi.CreateDIBSection(self.dc, C.byref(header), 0, C.byref(self.bits), None, 0))
            self.previous = checked(self.gdi.SelectObject(self.dc, self.bitmap))
            self.size = (w, h)
        image = paint(self.size, (ox, oy), state, self.font, wave)
        data = image.tobytes("raw", "BGRa")  # UpdateLayeredWindow 接受预乘 alpha
        C.memmove(self.bits, data, len(data))
        blend = (C.c_ubyte*4)(0, 0, 255, 1)
        checked(u.UpdateLayeredWindow(self.hwnd, None, C.byref(W.POINT(ox, oy)), C.byref(W.SIZE(w, h)),
                                      self.dc, C.byref(W.POINT()), 0, blend, 2))
        u.ShowWindow(self.hwnd, 8)  # SW_SHOWNA

    def close(self):
        self.free_bitmap()
        if self.dc:
            self.gdi.DeleteDC(self.dc)
        self.user.DestroyWindow(self.hwnd)


class Overlay:
    def __init__(self):
        self.tasks = queue.Queue()
        self.worker = None

    def _loop(self, ready):
        try:
            surface = Surface(self.user)
        except BaseException as error:
            ready.set_exception(error)
            return
        ready.set_result(None)
        u = self.user
        state = None
        ripple = idle = 0
        try:
            msg = W.MSG()
            while True:
                result = u.GetMessageW(C.byref(msg), None, 0, 0)
                if result == -1:
                    raise C.WinError(C.get_last_error())
                if not result:
                    break
                future = None
                try:
                    now = time.monotonic()
                    if msg.message == 0x8001:
                        command, data, future = self.tasks.get_nowait()
                        if command == "close":
                            future.set_result(None)
                            break
                        if command == "show":
                            state, idle = data, 0
                            ripple = now if state.get("ripple") else 0
                        elif command == "finish":
                            idle = now + .48
                        else:
                            state = None
                    elif msg.message != 0x113:  # WM_TIMER
                        u.TranslateMessage(C.byref(msg))
                        u.DispatchMessageW(C.byref(msg))
                        continue
                    u.KillTimer(surface.hwnd, 1)
                    if idle and now >= idle:
                        state = None
                    if state:
                        wave = (now-ripple)/.42 if ripple else 1
                        surface.frame(state, wave)
                        if wave < 1 or idle:
                            u.SetTimer(surface.hwnd, 1, 20 if wave < 1 else max(1, round((idle-now)*1000)), None)
                    else:
                        u.ShowWindow(surface.hwnd, 0)
                        if future and command == "hide":
                            surface.flush()
                    if future:
                        future.set_result(None)
                except Exception as error:
                    if future is None:
                        self.animation_error = error
                    else:
                        future.set_exception(error)
        finally:
            surface.close()

    def _call(self, command, data=None):
        if not self.worker:
            if command != "show":
                return
            u = self.user = C.WinDLL("user32", use_last_error=True)
            bind(u, "GetMessageW", C.c_int, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
            bind(u, "DispatchMessageW", C.c_ssize_t, C.POINTER(W.MSG))
            bind(u, "SetTimer", C.c_size_t, W.HWND, C.c_size_t, W.UINT, C.c_void_p)
            bind(u, "KillTimer", W.BOOL, W.HWND, C.c_size_t)
            bind(u, "PostThreadMessageW", W.BOOL, W.DWORD, W.UINT, W.WPARAM, W.LPARAM)
            ready = Future()
            self.animation_error = None
            self.worker = threading.Thread(target=self._loop, args=(ready,), name="sakura-desktop-overlay", daemon=True)
            self.worker.start()
            try:
                ready.result()
            except BaseException:
                self.worker.join()
                self.worker = None
                raise
        future = Future()
        self.tasks.put((command, data, future))
        checked(self.user.PostThreadMessageW(self.worker.native_id, 0x8001, 0, 0))
        future.result()
        if self.animation_error:
            error, self.animation_error = self.animation_error, None
            raise error

    def show(self, state):
        self._call("show", state)

    def hide(self):
        self._call("hide")

    def finish(self):
        self._call("finish")

    def close(self):
        if self.worker:
            try:
                self._call("close")
            finally:
                self.worker.join()
                self.worker = None
