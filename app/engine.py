"""投屏引擎：封装 scrcpy 进程（画面、音频、输入注入都由它承担）。

设计要点：
- 一个 MirrorSession 对应一台设备的一次投屏，可并行多个。
- 视频走 scrcpy 原生的 H.264/H.265 硬解通道，这是"低延迟"的关键。
- 窗口由 scrcpy 创建，我们用 Win32 把它整形、摆进贴靠区（见 win32dock）。
"""
from __future__ import annotations

import re
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import adbkit

CREATE_NO_WINDOW = 0x08000000


@dataclass
class Options:
    # 画质
    max_size: int = 1080
    max_fps: int = 60
    bitrate: str = "8M"
    codec: str = "h264"
    # 模式
    audio: bool = True
    virtual_display: bool = False   # 安卓端新建独立虚拟屏（应用副屏），手机屏幕仍可正常用
    virtual_size: str = "1920x1080"
    start_app: str = ""             # 虚拟屏里要启动的包名，可空
    desktop: bool = False           # 桌面模式：新建虚拟屏并尽量起厂商桌面/多窗口
    desktop_size: str = "1920x1080/160"
    desktop_flex: bool = True       # 随窗口大小自动改虚拟屏分辨率
    desktop_keep_apps: bool = True  # 退出时把应用留在手机上，不销毁
    desktop_dpi_lock: bool = False  # 固定 dpi，不随缩放变化
    display_id: int = 0             # 非 0：镜像设备上已有的某块屏（如外接显示器/电脑模式屏）
    display_orientation: int = 0    # 画面顺时针旋转角度 0/90/180/270（只影响电脑显示）
    control: bool = True            # False = 只看不控
    hw_input: bool = False          # True = 硬件级键鼠模拟(uhid)
    otg: bool = False               # OTG：不投屏，只用电脑键鼠直接控制手机
    fill_screen: bool = False       # 铺满整屏（拉伸填满，不留黑边）
    # 记录 / 摄像头
    record: bool = False            # 边投边录 mp4
    record_dir: str = ""            # 录制输出目录（空 = 程序目录/rec）
    camera: bool = False            # 手机摄像头当信号源
    camera_facing: str = "back"     # front / back
    show_touches: bool = False      # 画面上显示触摸点
    # 行为
    stay_awake: bool = True
    turn_screen_off: bool = False
    power_off_on_close: bool = False
    show_fps: bool = False
    # 窗口
    topmost: bool = True
    borderless: bool = True


class MirrorSession:
    def __init__(self, serial: str, options: Options, on_line=None, on_exit=None):
        self.serial = serial
        self.options = options
        self.on_line = on_line
        self.on_exit = on_exit
        self.token = uuid.uuid4().hex[:8]
        self.title = f"Mirror-{self.token}"
        self.proc: subprocess.Popen | None = None
        self.pid = 0
        self.hwnd = 0
        self.display_id = 0        # 虚拟屏/电脑模式下 scrcpy 新建的 display id
        self._stopping = False
        self._reader: threading.Thread | None = None

    # ------------------------------------------------------------------ 命令
    def build_command(self) -> list[str]:
        o = self.options
        cmd = [adbkit.scrcpy_path(), "--serial", self.serial, "--window-title", self.title]

        if o.otg:
            cmd += ["--otg"]
            return cmd

        size = o.max_size
        if size:
            cmd += ["--max-size", str(size)]
        cmd += ["--max-fps", str(o.max_fps),
                "--video-bit-rate", o.bitrate, "--video-codec", o.codec]

        if not o.control:
            cmd += ["--no-control"]
        elif o.hw_input:
            cmd += ["--keyboard=uhid", "--mouse=uhid"]

        if o.audio:
            cmd += ["--audio-codec=opus"]
        else:
            cmd += ["--no-audio"]

        if o.display_orientation:
            # 只旋转电脑上看到的画面，设备本身不动（0/90/180/270 顺时针）
            cmd += [f"--display-orientation={o.display_orientation}"]

        if o.display_id:
            # 镜像设备上已经存在的那块屏（外接电视/显示器触发的电脑模式）
            cmd += [f"--display-id={o.display_id}"]
        elif o.desktop:
            cmd += [f"--new-display={o.desktop_size}"]
            if o.desktop_flex:
                cmd += ["-x"]
            if o.desktop_keep_apps:
                cmd += ["--no-vd-destroy-content"]
            cmd += ["--display-ime-policy=local"]
            if o.control and not o.hw_input:
                # 桌面里需要悬停、右键和快捷键，注入模式不够用，改用 UHID 硬件键鼠
                cmd += ["--keyboard=uhid", "--mouse=uhid"]
        elif o.virtual_display:
            cmd += [f"--new-display={o.virtual_size}"]
            if o.start_app.strip():
                cmd += [f"--start-app={o.start_app.strip()}"]

        # 这几项 scrcpy 要求控制通道可用，关了控制就必须跳过，否则进程直接退出
        can_control = o.control
        if o.stay_awake and can_control:
            cmd += ["--stay-awake"]
        if o.turn_screen_off and can_control:
            cmd += ["--turn-screen-off"]
        if o.power_off_on_close and can_control:
            cmd += ["--power-off-on-close"]
        if o.show_fps:
            cmd += ["--print-fps"]
        if o.borderless:
            cmd += ["--window-borderless", "--no-window-aspect-ratio-lock"]
        if o.fill_screen:
            cmd += ["--render-fit=stretched"]
        if o.show_touches and can_control:
            cmd += ["--show-touches"]
        if o.camera:
            cmd += ["--video-source=camera", f"--camera-facing={o.camera_facing}"]
        if o.record:
            folder = Path(o.record_dir or (adbkit.app_root() / "rec"))
            folder.mkdir(parents=True, exist_ok=True)
            name = time.strftime("%Y%m%d-%H%M%S") + ".mp4"
            cmd += ["--record", str(folder / name), "--record-format=mp4"]
        if o.topmost:
            cmd += ["--always-on-top"]
        return cmd

    # ------------------------------------------------------------------ 启动
    def start(self, wait_window: bool = True, window_timeout: float = 20.0) -> int:
        cmd = self.build_command()
        self._log("命令: " + " ".join(cmd))
        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=CREATE_NO_WINDOW,
        )
        self.pid = self.proc.pid
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()

        if self.options.otg or not wait_window:
            return 0

        import win32dock
        deadline = time.time() + window_timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                break
            hwnd = win32dock.find_window(self.pid, self.title, timeout=0.5)
            if hwnd:
                self.hwnd = hwnd
                self._log(f"窗口就绪 hwnd={hwnd}")
                return hwnd
        if self.proc.poll() is None:
            self._log("等待窗口超时（画面可能仍在后台起，稍后可重试贴靠）")
        return 0

    def _pump(self) -> None:
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            line = line.rstrip()
            if line:
                self._log(line)
        rc = self.proc.wait()
        if not self._stopping and self.on_exit:
            try:
                self.on_exit(rc)
            except Exception:
                pass

    def _log(self, text: str) -> None:
        m = re.search(r"New display:\s*\S+\s*\(id=(\d+)\)", text)
        if m:
            self.display_id = int(m.group(1))
        if self.on_line:
            try:
                self.on_line(text)
            except Exception:
                pass

    # ------------------------------------------------------------------ 停止
    def stop(self) -> None:
        self._stopping = True
        if not self.proc:
            return
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
            for _ in range(30):
                if self.proc.poll() is not None:
                    break
                time.sleep(0.1)
            if self.proc.poll() is None:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self._log("已停止")

    @property
    def running(self) -> bool:
        return bool(self.proc) and self.proc.poll() is None

