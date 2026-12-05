"""Win32 贴靠层。

两个能力：
1. AppBar：向系统申请一段独占的桌面空间（任务栏就是用同一套机制），
   被占用的区域会从"工作区"里扣掉，其它窗口最大化时不会盖到手机画面上，
   这样手机屏幕就真的成为显示器的一部分。
2. 窗口整形：把 scrcpy 自己的窗口去掉标题栏/边框、从任务栏隐藏，精确摆进预留区域。
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as wt

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

HWND = wt.HWND
RECT = wt.RECT


def ensure_dpi_awareness() -> None:
    """开启 Per-Monitor V2 DPI 感知。

    否则在 125%/200% 缩放显示器上，GetMonitorInfo / SetWindowPos 拿到的是
    被系统虚拟化的逻辑坐标，算出来的贴靠区会和实际物理像素差一倍。
    """
    try:
        ctx = ctypes.c_void_p(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if user32.SetProcessDpiAwarenessContext(ctx):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


ensure_dpi_awareness()

# AppBar
ABE_LEFT, ABE_TOP, ABE_RIGHT, ABE_BOTTOM = 0, 1, 2, 3
ABM_NEW, ABM_REMOVE, ABM_QUERYPOS, ABM_SETPOS = 0, 1, 2, 3

# 窗口样式
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00000100

SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

MONITOR_DEFAULTTONEAREST = 2


class APPBARDATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", HWND),
        ("uCallbackMessage", wt.UINT),
        ("uEdge", wt.UINT),
        ("rc", RECT),
        ("lParam", wt.LPARAM),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wt.DWORD),
    ]


WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.EnumWindows.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.GetWindowThreadProcessId.argtypes = [HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetWindowTextLengthW.argtypes = [HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowLongW.argtypes = [HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wt.LONG
user32.SetWindowLongW.argtypes = [HWND, ctypes.c_int, wt.LONG]
user32.SetWindowLongW.restype = wt.LONG
user32.SetWindowPos.argtypes = [HWND, HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.MonitorFromWindow.argtypes = [HWND, wt.DWORD]
user32.MonitorFromWindow.restype = wt.HANDLE
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wt.BOOL
user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wt.HANDLE
user32.SetCursor.argtypes = [wt.HANDLE]
user32.SetCursor.restype = wt.HANDLE
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wt.BOOL
IDC_ARROW = 32512

shell32.SHAppBarMessage.argtypes = [wt.DWORD, ctypes.POINTER(APPBARDATA)]
shell32.SHAppBarMessage.restype = ctypes.c_size_t


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD),
                ("hCursor", wt.HANDLE), ("ptScreenPos", wt.POINT)]


user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
user32.ShowCursor.argtypes = [wt.BOOL]
user32.ShowCursor.restype = ctypes.c_int
CURSOR_SHOWING = 0x00000001


def refresh_cursor() -> None:
    """把系统光标恢复成可见，并原地重设一次。

    分层 / 覆盖窗口频繁重排时，DWM 会在硬件光标和软件光标之间来回切，
    表现为光标图像"冻"在屏幕上一个位置、实际鼠标还在动，一两秒后才恢复。
    另外被投屏窗口（SDL）带走的隐藏计数也在这里兜回来。
    """
    try:
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        user32.GetCursorInfo(ctypes.byref(ci))
        if not (ci.flags & CURSOR_SHOWING):
            for _ in range(16):
                if user32.ShowCursor(True) >= 0:
                    break
        user32.SetCursor(user32.LoadCursorW(None, IDC_ARROW))
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetCursorPos(pt.x, pt.y)
    except Exception:
        pass


def _text(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def windows_of_pid(pid: int) -> list[int]:
    result: list[int] = []

    def _cb(hwnd, lparam):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            result.append(int(hwnd))
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return result


def find_window(pid: int, title_hint: str = "", timeout: float = 15.0) -> int:
    """等到目标进程的第一个可见窗口出现，返回 HWND；超时返回 0。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for hwnd in windows_of_pid(pid):
            text = _text(hwnd)
            if title_hint and title_hint not in text:
                continue
            if not text:
                continue
            return hwnd
        time.sleep(0.25)
    return 0


def strip_frame(hwnd: int) -> None:
    """去掉标题栏/边框，并从任务栏与 Alt+Tab 列表中隐藏。"""
    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    style &= ~(WS_CAPTION | WS_THICKFRAME)
    user32.SetWindowLongW(hwnd, GWL_STYLE, style)
    ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    ex = (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
    user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0,
                        SWP_NOACTIVATE | SWP_FRAMECHANGED)


def monitor_rects(hwnd: int) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """返回 (显示器全矩形, 当前工作区矩形)，格式 (left, top, right, bottom)。"""
    mon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return (0, 0, 1920, 1080), (0, 0, 1920, 1040)
    m = mi.rcMonitor
    w = mi.rcWork
    return (m.left, m.top, m.right, m.bottom), (w.left, w.top, w.right, w.bottom)


def primary_monitor() -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    return monitor_rects(0)  # 0 = NULL，回落到主显示器


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = RECT()
    user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wt.BOOL
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom)


# --------------------------------------------------------------------------- 宿主窗口
_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.DefWindowProcW.argtypes = [HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON), ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON),
    ]


user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]
user32.RegisterClassExW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.CreateWindowExW.restype = HWND

_HOST_CLASS = "MirrorDockHost"


def hidden_host() -> int:
    """创建一个不可见窗口，专门用来接收 AppBar 的系统通知。"""
    global _WNDPROC_REF
    try:
        _WNDPROC_REF
    except NameError:
        _WNDPROC_REF = _WNDPROC(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = ctypes.cast(_WNDPROC_REF, ctypes.c_void_p)
        wc.hInstance = ctypes.windll.kernel32.GetModuleHandleW(None)
        wc.lpszClassName = _HOST_CLASS
        user32.RegisterClassExW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(0, _HOST_CLASS, "MirrorDockHost", 0,
                                  0, 0, 0, 0, None, None,
                                  ctypes.windll.kernel32.GetModuleHandleW(None), None)
    return int(hwnd or 0)



def place(hwnd: int, rect: tuple[int, int, int, int], topmost: bool = True,
          no_raise: bool = False) -> None:
    """no_raise=True 时只改位置和大小，不动层级（非置顶窗口就不会每次跳到最前）。

    位置、大小都没变且窗口已经可见时直接跳过：2 秒一次的纠偏定时器如果每次都
    真去 SetWindowPos + SWP_SHOWWINDOW，会让 DWM 反复切换光标合成方式，
    鼠标指针就会卡在屏幕上一两秒。
    """
    left, top, right, bottom = rect
    w, h = max(1, right - left), max(1, bottom - top)
    try:
        r = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        if ((r.left, r.top, r.right - r.left, r.bottom - r.top) == (left, top, w, h)
                and user32.IsWindowVisible(hwnd)):
            return
    except Exception:
        pass
    flags = SWP_NOACTIVATE | SWP_SHOWWINDOW
    after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
    if no_raise:
        after = 0
        flags |= 0x0004   # SWP_NOZORDER
    user32.SetWindowPos(hwnd, after, left, top, w, h, flags)


def raise_window(hwnd: int) -> None:
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                        SWP_NOACTIVATE | 0x0001 | 0x0002)  # NOSIZE|NOMOVE


def cursor_pos() -> tuple[int, int]:
    """当前鼠标的物理坐标。"""
    pt = ctypes.wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def place_above(hwnd: int, after_hwnd: int,
                rect: tuple[int, int, int, int]) -> None:
    """把 hwnd 放到 after_hwnd 上一层（让按键条压在铺满的投屏窗口上面）。"""
    left, top, right, bottom = rect
    user32.SetWindowPos(
        hwnd, after_hwnd,
        left, top, max(1, right - left), max(1, bottom - top),
        SWP_NOACTIVATE | SWP_SHOWWINDOW,
    )


class AppBarDock:
    """用 AppBar 独占一段桌面空间。释放前，工作区会一直保持收缩。"""

    def __init__(self, callback_hwnd: int):
        self.hwnd = int(callback_hwnd)
        self.registered = False
        self.rect: tuple[int, int, int, int] | None = None

    def _msg(self, code: int, abd: APPBARDATA) -> ctypes.c_size_t:
        return shell32.SHAppBarMessage(code, ctypes.byref(abd))

    def _base(self) -> APPBARDATA:
        abd = APPBARDATA()
        abd.cbSize = ctypes.sizeof(APPBARDATA)
        abd.hWnd = self.hwnd
        abd.uCallbackMessage = 0
        return abd

    def reserve(self, monitor: tuple[int, int, int, int], edge: int,
                thickness: int) -> tuple[int, int, int, int]:
        abd = self._base()
        if not self.registered:
            self._msg(ABM_NEW, abd)
            self.registered = True
        ml, mt, mr, mb = monitor
        abd.uEdge = edge
        if edge == ABE_RIGHT:
            abd.rc = RECT(mr - thickness, mt, mr, mb)
        elif edge == ABE_LEFT:
            abd.rc = RECT(ml, mt, ml + thickness, mb)
        elif edge == ABE_TOP:
            abd.rc = RECT(ml, mt, mr, mt + thickness)
        else:
            abd.rc = RECT(ml, mb - thickness, mr, mb)
        self._msg(ABM_QUERYPOS, abd)
        self._msg(ABM_SETPOS, abd)
        r = abd.rc
        self.rect = (r.left, r.top, r.right, r.bottom)
        return self.rect

    def release(self) -> None:
        if not self.registered:
            return
        abd = self._base()
        self._msg(ABM_REMOVE, abd)
        self.registered = False
        self.rect = None
