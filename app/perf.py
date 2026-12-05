"""性能实测：唤醒设备 + 持续注入滑动，统计 scrcpy 实际渲染帧率。

用法：python app\perf.py [序列号]
"""
from __future__ import annotations

import re
import statistics
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import adbkit
import engine


def main() -> int:
    serial = sys.argv[1] if len(sys.argv) > 1 else ""
    if not serial:
        devs = [d for d in adbkit.list_devices() if d.usable]
        if not devs:
            print("没有可用设备")
            return 2
        serial = devs[0].serial

    fps: list[float] = []
    skipped: list[int] = []
    logs: list[str] = []

    def on_line(line: str) -> None:
        logs.append(line)
        m = re.search(r"([\d.]+) fps(?: \(\+(\d+) frames skipped\))?", line)
        if m:
            fps.append(float(m.group(1)))
            skipped.append(int(m.group(2) or 0))

    adbkit.adb(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], serial=serial)
    adbkit.adb(["shell", "wm", "dismiss-keyguard"], serial=serial)

    opt = engine.Options(max_size=1080, max_fps=60, bitrate="8M", audio=False,
                         show_fps=True, topmost=False, borderless=True)
    sess = engine.MirrorSession(serial, opt, on_line=on_line)

    def stress() -> None:
        for _ in range(60):
            adbkit.adb(["shell", "input", "swipe", "540", "1800", "540", "600", "260"],
                       serial=serial, timeout=8)
            time.sleep(0.2)

    print(f"设备 {serial}，开始投屏 …")
    t0 = time.time()
    hwnd = sess.start(window_timeout=20)
    print(f"首帧窗口: {int((time.time() - t0) * 1000)} ms  hwnd={hwnd}")
    threading.Thread(target=stress, daemon=True).start()

    time.sleep(10)
    sess.stop()
    time.sleep(0.5)

    valid = [f for f in fps if f > 0]
    out = {
        "samples": len(fps),
        "avg_fps": round(statistics.mean(valid), 1) if valid else 0,
        "median_fps": round(statistics.median(valid), 1) if valid else 0,
        "max_fps": round(max(valid), 1) if valid else 0,
        "skipped_total": sum(skipped),
        "zero_ratio": round(sum(1 for f in fps if f == 0) / max(1, len(fps)), 2),
    }
    print(out)
    print("--- 日志尾部 ---")
    for line in logs[-12:]:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
