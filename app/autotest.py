"""端到端自测：真实设备 -> 投屏窗口 -> AppBar 贴靠 -> 校验工作区收缩 -> 还原。

用法：python app\autotest.py [设备序列号] [--edge right|left] [--width 自动|像素]
不弹主面板，只在桌面上短暂出现投屏窗口，结束后自动关闭并释放占位。
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import adbkit
import engine
import win32dock


def main() -> int:
    args = sys.argv[1:]
    serial = ""
    edge_name = "right"
    width_arg = 0
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--edge" and i + 1 < len(args):
            edge_name = args[i + 1]
            i += 2
            continue
        if a == "--width" and i + 1 < len(args):
            width_arg = int(args[i + 1])
            i += 2
            continue
        serial = a
        i += 1

    if not serial:
        devices = [d for d in adbkit.list_devices() if d.usable]
        if not devices:
            print(json.dumps({"ok": False, "error": "没有可用设备"}, ensure_ascii=False))
            return 2
        serial = devices[0].serial

    fps_samples: list[float] = []
    logs: list[str] = []

    def on_line(line: str) -> None:
        logs.append(line)
        if len(logs) > 200:
            del logs[:100]
        m = re.search(r"FPS:\s*([\d.]+)", line)
        if m:
            fps_samples.append(float(m.group(1)))

    opt = engine.Options(max_size=1080, max_fps=60, bitrate="8M", audio=False,
                         show_fps=True, topmost=True, borderless=True)
    sess = engine.MirrorSession(serial, opt, on_line=on_line)

    host = win32dock.hidden_host()
    monitor, work_before = win32dock.primary_monitor()
    ml, mt, mr, mb = monitor
    height = mb - mt
    if width_arg:
        thickness = width_arg
    else:
        aspect = adbkit.screen_aspect(serial)
        thickness = int(max(200, min((mr - ml) // 2, round(height * aspect))))

    result: dict = {"serial": serial, "edge": edge_name, "screen": monitor,
                    "work_before": work_before, "thickness": thickness}
    dock = None
    t0 = time.time()
    try:
        hwnd = sess.start(window_timeout=18)
        result["first_window_ms"] = int((time.time() - t0) * 1000)
        result["hwnd"] = hwnd
        if not hwnd:
            result["ok"] = False
            result["error"] = "未拿到投屏窗口"
            print(json.dumps(result, ensure_ascii=False))
            return 3

        win32dock.strip_frame(hwnd)
        edge = win32dock.ABE_RIGHT if edge_name == "right" else win32dock.ABE_LEFT
        dock = win32dock.AppBarDock(host)
        rect = dock.reserve(monitor, edge, thickness)
        result["dock_rect"] = rect
        win32dock.place(hwnd, rect, topmost=True)
        time.sleep(4)

        result["window_rect"] = win32dock.window_rect(hwnd)
        _, work_after = win32dock.monitor_rects(host)
        result["work_after"] = work_after
        result["workarea_shrunk"] = work_after != work_before
        result["window_matches_dock"] = tuple(result["window_rect"]) == tuple(rect)
        result["fps_samples"] = fps_samples[-6:]
        result["fps_avg"] = round(sum(fps_samples) / len(fps_samples), 1) if fps_samples else 0
        result["ok"] = bool(result["workarea_shrunk"] and result["window_matches_dock"])
        result["tail_logs"] = logs[-8:]
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 4
    finally:
        try:
            sess.stop()
        except Exception:
            pass
        if dock:
            dock.release()
        time.sleep(0.8)
        _, work_final = win32dock.primary_monitor()
        print("释放后工作区:", work_final, "（应回到初始值", work_before, "）")


if __name__ == "__main__":
    raise SystemExit(main())
