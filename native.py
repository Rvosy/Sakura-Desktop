"""桌面物理像素、窗口句柄和系统输入。所有 Win32 资源由创建它们的线程持有。"""
import ctypes as C
import ntpath
import string
from ctypes import wintypes as W
from dataclasses import dataclass


def bind(dll, name, result, *arguments):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, arguments
    return fn


def checked(result):
    if not result:
        raise C.WinError(C.get_last_error())
    return result


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    title: str
    app: str
    box: tuple  # (left, top, width, height)，虚拟桌面物理像素


class Mouse(C.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("data", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", C.c_size_t)]


class Keyboard(C.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD), ("time", W.DWORD),
                ("extra", C.c_size_t)]


class Payload(C.Union):
    _fields_ = [("mouse", Mouse), ("keyboard", Keyboard)]


class Input(C.Structure):
    _fields_ = [("kind", W.DWORD), ("payload", Payload)]


MEDIA = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1,
         "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD}
MODIFIERS = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}
KEYS = {**MODIFIERS, "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
        "esc": 0x1B, "escape": 0x1B, "space": 0x20, "pageup": 0x21, "pagedown": 0x22,
        "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
        "insert": 0x2D, "delete": 0x2E, **{f"f{i}": 0x6F+i for i in range(1, 25)}}
EXTENDED_KEYS = {0x5B, 0x2D, 0x2E, *range(0x21, 0x29)}


class WindowsInput:
    def __init__(self):
        u = self.user = C.WinDLL("user32", use_last_error=True)
        k = self.kernel = C.WinDLL("kernel32", use_last_error=True)
        self.cloaked = bind(C.WinDLL("dwmapi"), "DwmGetWindowAttribute", W.LONG,
                            W.HWND, W.DWORD, C.c_void_p, W.DWORD)
        bind(u, "SetThreadDpiAwarenessContext", W.HANDLE, W.HANDLE)(-4)
        self.enum_proc = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        bind(u, "EnumWindows", W.BOOL, self.enum_proc, W.LPARAM)
        bind(u, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))
        bind(u, "GetWindowTextLengthW", C.c_int, W.HWND)
        bind(u, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
        bind(u, "GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT))
        bind(u, "IsWindowVisible", W.BOOL, W.HWND)
        bind(u, "IsIconic", W.BOOL, W.HWND)
        bind(u, "ShowWindow", W.BOOL, W.HWND, C.c_int)
        bind(u, "SetForegroundWindow", W.BOOL, W.HWND)
        bind(u, "AttachThreadInput", W.BOOL, W.DWORD, W.DWORD, W.BOOL)
        bind(k, "GetCurrentThreadId", W.DWORD)
        bind(u, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        bind(u, "GetForegroundWindow", W.HWND)
        bind(u, "WindowFromPoint", W.HWND, W.POINT)
        bind(u, "GetAncestor", W.HWND, W.HWND, W.UINT)
        bind(k, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        bind(k, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD))
        bind(k, "CloseHandle", W.BOOL, W.HANDLE)
        bind(u, "OpenInputDesktop", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        bind(u, "GetUserObjectInformationW", W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD))
        bind(u, "CloseDesktop", W.BOOL, W.HANDLE)
        bind(u, "GetCursorPos", W.BOOL, C.POINTER(W.POINT))
        bind(u, "SetCursorPos", W.BOOL, C.c_int, C.c_int)
        bind(u, "GetAsyncKeyState", C.c_short, C.c_int)
        bind(u, "GetKeyboardLayout", W.HANDLE, W.DWORD)
        bind(u, "VkKeyScanExW", C.c_short, W.WCHAR, W.HANDLE)
        bind(u, "SendInput", W.UINT, W.UINT, C.POINTER(Input), C.c_int)

    def secure_desktop(self):
        desktop = self.user.OpenInputDesktop(0, False, 1)  # DESKTOP_READOBJECTS
        if not desktop:
            if C.get_last_error() == 5:
                return True
            raise C.WinError(C.get_last_error())
        try:
            name = C.create_unicode_buffer(256)
            checked(self.user.GetUserObjectInformationW(desktop, 2, name, C.sizeof(name), C.byref(W.DWORD())))
            return name.value.casefold() != "default"
        finally:
            self.user.CloseDesktop(desktop)

    def process_name(self, pid):
        handle = self.kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            try:
                size = W.DWORD(32768)  # Windows 最大扩展路径长度
                path = C.create_unicode_buffer(size.value)
                if self.kernel.QueryFullProcessImageNameW(handle, 0, path, C.byref(size)):
                    return ntpath.basename(path.value)
            finally:
                self.kernel.CloseHandle(handle)
        return str(pid)

    def window(self, hwnd):
        if not hwnd or not self.user.IsWindowVisible(hwnd):
            return None
        cloaked = W.DWORD()
        if self.cloaked(hwnd, 14, C.byref(cloaked), C.sizeof(cloaked)) == 0 and cloaked.value:
            return None  # 其他虚拟桌面和系统隐藏的 UWP 窗口
        pid = W.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, C.byref(pid))
        title = C.create_unicode_buffer(1 + self.user.GetWindowTextLengthW(hwnd))
        self.user.GetWindowTextW(hwnd, title, len(title))
        rect = W.RECT()
        if not self.user.GetWindowRect(hwnd, C.byref(rect)):
            return None  # 枚举过程中窗口可能已经关闭
        box = (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
        return Window(hwnd, pid.value, title.value, self.process_name(pid.value), box)

    def windows(self):
        handles = []
        def collect(hwnd, param):
            handles.append(hwnd)
            return True
        checked(self.user.EnumWindows(self.enum_proc(collect), 0))
        return [w for hwnd in handles if (w := self.window(hwnd)) and w.title and min(w.box[2:]) > 0]

    def foreground(self):
        return self.user.GetForegroundWindow()

    def at(self, point):
        return self.user.GetAncestor(self.user.WindowFromPoint(W.POINT(*point)), 2)  # GA_ROOT

    def focus(self, hwnd):
        if self.user.IsIconic(hwnd):
            self.user.ShowWindow(hwnd, 9)
        if hwnd == self.foreground() or self.user.SetForegroundWindow(hwnd):
            return
        current = self.kernel.GetCurrentThreadId()
        foreground = self.user.GetWindowThreadProcessId(self.foreground(), None)
        if foreground and current != foreground and self.user.AttachThreadInput(current, foreground, True):
            try:
                if self.user.SetForegroundWindow(hwnd):
                    return
            finally:
                self.user.AttachThreadInput(current, foreground, False)
        raise RuntimeError("Windows 未允许切换到目标窗口，请手动切换后继续")

    def manage(self, hwnd, action):
        if action == "close":
            checked(self.user.PostMessageW(hwnd, 0x0010, 0, 0))  # WM_CLOSE
        else:
            self.user.ShowWindow(hwnd, {"minimize": 6, "maximize": 3}[action])

    def position(self):
        point = W.POINT()
        checked(self.user.GetCursorPos(C.byref(point)))
        return point.x, point.y

    def move(self, point):
        checked(self.user.SetCursorPos(*point))

    def arm_escape(self):
        return bool(self.user.GetAsyncKeyState(0x1B) & 0x8000)  # 清除旧边沿，保留当前按下状态。

    def escape(self):
        return bool(self.user.GetAsyncKeyState(0x1B) & 0x8001)

    def send(self, events):
        batch = (Input * len(events))(*events)
        if self.user.SendInput(len(batch), batch, C.sizeof(Input)) != len(batch):
            raise C.WinError(C.get_last_error())

    def click(self, button):
        flags = {"left": (2, 4), "right": (8, 16)}[button]
        self.send([Input(0, Payload(mouse=Mouse(flags=flag))) for flag in flags])

    def type_text(self, text):
        # KEYEVENTF_UNICODE 接收 UTF-16 码元，直接送给当前前台输入焦点。
        data = text.encode("utf-16-le")
        events = []
        for i in range(0, len(data), 2):
            unit = int.from_bytes(data[i:i+2], "little")
            for flags in (4, 6):
                events.append(Input(1, Payload(keyboard=Keyboard(scan=unit, flags=flags))))
        if events:
            self.send(events)

    def hotkey(self, key):
        chord = key.strip().lower()
        if chord.endswith("+"):
            chord = chord[:-1] + "plus"  # “+” 本身也可作为 Ctrl++ 的主键。
        *prefix, name = [part.strip() for part in chord.split("+")]
        modifiers = []
        for part in prefix:
            if part not in MODIFIERS:
                raise ValueError(f"未知修饰键：{part}")
            modifiers.append(MODIFIERS[part])
        if name == "plus":
            name = "+"
        if name in KEYS:
            vk = KEYS[name]
        elif len(name) == 1 and name.isascii() and name.isalnum():
            vk = ord(name.upper())
        elif len(name) == 1 and name in string.punctuation:
            thread = self.user.GetWindowThreadProcessId(self.foreground(), None)
            code = self.user.VkKeyScanExW(name, self.user.GetKeyboardLayout(thread))
            if code == -1:
                raise ValueError(f"当前键盘布局没有此键：{name}")
            vk = code & 0xFF
            for mask, modifier in ((0x100, "shift"), (0x200, "ctrl"), (0x400, "alt")):
                if code & mask:
                    modifiers.append(MODIFIERS[modifier])
        else:
            raise ValueError(f"未知按键：{name}")

        keys = list(dict.fromkeys([*modifiers, vk]))
        events = []
        for flags, sequence in ((0, keys), (2, reversed(keys))):
            for code in sequence:
                extended = 1 if code in EXTENDED_KEYS else 0
                events.append(Input(1, Payload(keyboard=Keyboard(vk=code, flags=flags | extended))))
        self.send(events)
        if vk == 0x1B:
            self.arm_escape()  # 消耗工具自身发送的 Esc 边沿。

    def scroll(self, direction):
        axis, sign = {"up": (0x800, 1), "down": (0x800, -1),
                      "left": (0x1000, -1), "right": (0x1000, 1)}[direction]
        self.send([Input(0, Payload(mouse=Mouse(data=120 * sign, flags=axis)))])

    def media(self, action):
        vk = MEDIA[action]
        # KEYEVENTF_EXTENDEDKEY，释放时再加 KEYEVENTF_KEYUP。
        self.send([Input(1, Payload(keyboard=Keyboard(vk=vk, flags=flags))) for flags in (1, 3)])
