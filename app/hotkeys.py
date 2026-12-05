"""全局快捷键：Ctrl+Alt+D/P/L/R/W。

用 Win32 RegisterHotKey 注册，即使焦点在投屏窗口或手机画面上也能触发。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt

user32 = ctypes.WinDLL("user32", use_last_error=True)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

VK = {"D": 0x44, "P": 0x50, "L": 0x4C, "R": 0x52, "0": 0x30, "H": 0x48, "S": 0x53}


class MSG(ctypes.Structure):
    _fields_ = [
        ("hWnd", wt.HWND),
        ("message", wt.UINT),
        ("wParam", wt.WPARAM),
        ("lParam", wt.LPARAM),
        ("time", wt.DWORD),
        ("pt_x", wt.LONG),
        ("pt_y", wt.LONG),
        ("lPrivate", wt.DWORD),
    ]


# 键位 -> 动作名
BINDINGS = {
    "D": "virtual",   # 应用副屏
    "P": "phone",     # 手机镜像模式
    "L": "left",      # 左吸附
    "R": "right",     # 右吸附
    "0": "window",    # 窗口模式
    "S": "stop",      # 全部停止
}

LABELS = {
    "virtual": "Ctrl+Alt+D 应用副屏",
    "phone": "Ctrl+Alt+P 手机镜像",
    "left": "Ctrl+Alt+L 左吸附",
    "right": "Ctrl+Alt+R 右吸附",
    "window": "Ctrl+Alt+0 窗口模式",
    "stop": "Ctrl+Alt+S 全部停止",
}


class HotkeyFilter:
    """Qt 原生事件过滤器：把 WM_HOTKEY 转成动作回调。"""

    def __init__(self, dispatch):
        self._dispatch = dispatch
        self._ids: dict[int, str] = {}
        self._next = 0x4A01
        self._registered: list[int] = []

    def register_all(self) -> list[str]:
        failed = []
        for key, action in BINDINGS.items():
            code = VK.get(key)
            if code is None:
                continue
            hid = self._next
            self._next += 1
            ok = user32.RegisterHotKey(None, hid, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT,
                                       code)
            if ok:
                self._ids[hid] = action
                self._registered.append(hid)
            else:
                failed.append(f"Ctrl+Alt+{key}")
        return failed

    def unregister_all(self) -> None:
        for hid in self._registered:
            user32.UnregisterHotKey(None, hid)
        self._registered.clear()
        self._ids.clear()

    def install(self, app) -> None:
        from PySide6 import QtCore

        filt = self

        class _Filter(QtCore.QAbstractNativeEventFilter):
            def nativeEventFilter(self, event_type, message):  # noqa: N802
                try:
                    msg = ctypes.cast(int(message), ctypes.POINTER(MSG)).contents
                except Exception:
                    return False, 0
                if msg.message == WM_HOTKEY:
                    action = filt._ids.get(int(msg.wParam))
                    if action:
                        filt._dispatch(action)
                        return True, 0
                return False, 0

        self._filter = _Filter()
        app.installNativeEventFilter(self._filter)

