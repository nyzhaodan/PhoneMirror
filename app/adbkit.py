"""ADB 通信层：设备发现、USB/无线连接、无线配对、屏幕参数读取。

只依赖 scrcpy 自带 adb.exe，无需额外安装驱动以外的环境。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000


# --------------------------------------------------------------------------- server
# 本机经常还跑着别的 adb（ApkStart、Android Studio、模拟器）。它们版本不同，
# 谁后启动谁就把 5037 上的 server 杀掉重建一次，重建之后所有无线连接会丢，
# 后开机的设备也可能这会儿问不到。所以每次刷新都先把 server 拉起来。
# 注意：不能用独立端口（ADB_SERVER_SOCKET 换端口），USB 设备只能被一台
# adb server 抢到，换端口会导致 USB 设备在另一边看不到。
def server_port() -> int:
    return 5037


def _ensure_server_env() -> None:
    """保持默认 5037，与系统里其他 adb 共用同一台 server，USB 才不会互相看不见。"""
    os.environ.pop("ADB_SERVER_SOCKET", None)


# --------------------------------------------------------------------------- 路径
def app_root() -> Path:
    """开发态返回项目根目录，打包态返回 exe 所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def scrcpy_dir() -> Path:
    """定位 scrcpy 目录：exe 同级 tools\\scrcpy 或开发态项目根 tools\\scrcpy。"""
    env = os.environ.get("MIRROR_SCRCPY_DIR")
    if env and Path(env).is_dir():
        return Path(env)
    root = app_root()
    for cand in (
        root / "tools" / "scrcpy",
        root.parent / "tools" / "scrcpy",
        root.parent.parent / "tools" / "scrcpy",
        Path.cwd() / "tools" / "scrcpy",
    ):
        if (cand / "adb.exe").exists():
            return cand
    raise FileNotFoundError("找不到 scrcpy 目录（应包含 adb.exe 与 scrcpy.exe）")


def adb_path() -> str:
    return str(scrcpy_dir() / "adb.exe")


def scrcpy_path() -> str:
    return str(scrcpy_dir() / "scrcpy.exe")


# --------------------------------------------------------------------------- 进程
def _run(cmd: list[str], timeout: float = 20.0) -> tuple[int, str]:
    _ensure_server_env()
    p = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )
    out = (p.stdout or "") + (p.stderr or "")
    return p.returncode, out


def adb(args: list[str], serial: str | None = None, timeout: float = 20.0) -> tuple[int, str]:
    cmd = [adb_path()]
    if serial:
        cmd += ["-s", serial]
    cmd += args
    return _run(cmd, timeout=timeout)


def ensure_server() -> None:
    _ensure_server_env()
    adb(["start-server"], timeout=30)


# --------------------------------------------------------------------------- 设备
@dataclass
class Device:
    serial: str
    state: str
    model: str = ""
    product: str = ""
    transport: str = "usb"

    @property
    def title(self) -> str:
        label = self.model or self.product or self.serial
        label = label.replace("_", " ")
        if self.serial.startswith("emulator"):
            return f"{label}  [模拟器]"
        if self.transport == "wifi":
            # 无线要带出 IP:端口，否则一堆型号名分不清哪台是哪台
            return f"{label}  [无线] {self.serial}"
        return f"{label}  [USB]"

    @property
    def usable(self) -> bool:
        return self.state == "device"


def list_devices() -> list[Device]:
    _, out = adb(["devices", "-l"])
    states = {"device", "offline", "unauthorized", "bootloader", "recovery",
              "sideload", "host", "no", "connecting", "authorizing", "unknown"}
    devices: list[Device] = []
    for raw in out.splitlines():
        line = raw.strip()
        if not line or line.lower().startswith("list of devices"):
            continue
        if line.startswith("*") or line.lower().startswith("adb"):
            continue        # "* daemon ..." 与 "adb.exe: failed ..." 这类提示行
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        if state not in states:
            continue        # 认不出来的行（报错、提示）一律不要当成设备
        model = product = ""
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1]
            elif token.startswith("product:"):
                product = token.split(":", 1)[1]
        transport = "wifi" if ":" in serial else "usb"
        devices.append(Device(serial=serial, state=state, model=model,
                              product=product, transport=transport))
    return devices


def device_info(serial: str) -> dict:
    """读取型号与屏幕像素尺寸，用于计算贴靠区宽高比。"""
    info: dict = {"model": "", "brand": "", "sdk": "", "width": 0, "height": 0}
    for key, prop in (("model", "ro.product.model"), ("brand", "ro.product.brand"),
                      ("sdk", "ro.build.version.sdk")):
        rc, out = adb(["shell", "getprop", prop], serial=serial, timeout=10)
        if rc == 0:
            info[key] = out.strip()
    rc, out = adb(["shell", "wm", "size"], serial=serial, timeout=10)
    if rc == 0:
        m = re.search(r"(\d+)x(\d+)", out)
        if m:
            info["width"] = int(m.group(1))
            info["height"] = int(m.group(2))
    return info


BLACK_DISPLAY_PKGS = {"com.miui.home", "com.android.launcher3"}


def display_resumed(serial: str, display_id: int, timeout: float = 15.0) -> str:
    """返回指定虚拟屏当前前台应用组件名；该屏没有前台应用时返回空串。"""
    rc, out = adb(["shell", "dumpsys", "activity", "activities"], serial=serial, timeout=timeout)
    if not out:
        return ""
    key = f"Display #{display_id} "
    if key not in out:
        return ""
    block = out.split(key, 1)[1].split("Display #", 1)[0]
    m = re.search(r"topResumedActivity=ActivityRecord\{[^ ]+ u\d+ (\S+?)[ }]", block)
    comp = m.group(1) if m else ""
    # MIUI 的副屏桌面在副屏上不绘制任何内容（纯黑），按屏幕"没东西"处理
    if comp.split("/")[0] in BLACK_DISPLAY_PKGS:
        return ""
    return comp


def resolve_component(serial: str, pkg: str) -> str:
    """把包名解析成 包名/Activity 形式。"""
    rc, out = adb(["shell", "cmd", "package", "resolve-activity", "--brief", pkg],
                  serial=serial, timeout=15)
    for line in reversed([ln.strip() for ln in (out or "").splitlines() if "/" in ln]):
        return line
    return ""


def start_on_display(serial: str, display_id: int, pkg: str) -> bool:
    """在指定虚拟屏上启动一个包。"""
    comp = resolve_component(serial, pkg)
    if not comp:
        return False
    rc, out = adb(["shell", "am", "start", "--display", str(display_id), "-n", comp],
                  serial=serial, timeout=20)
    text = out or ""
    return "Error" not in text and "Exception" not in text


def screen_aspect(serial: str, landscape: bool = False) -> float:
    info = device_info(serial)
    w, h = info.get("width") or 0, info.get("height") or 0
    if w <= 0 or h <= 0:
        w, h = 1080, 2400
    return w / h


TV_MARKS = ("tv", "box", "stb", "ott", "console", "television")


def device_kind(serial: str, timeout: float = 10.0) -> str:
    """判断设备类型：'tv' 电视/机顶盒 / 'tablet' 平板 / 'phone' 手机。

    只发一条 adb shell 命令（慢设备上也只等一次），依据：
    ro.build.characteristics 含 tv；产品名含 box/stb/tv；有电视特性；
    没有触摸屏 → 当电视；最小宽度 ≥ 600dp → 平板。
    """
    script = ('echo CHARS=$(getprop ro.build.characteristics); '
              'echo NAME=$(getprop ro.product.device)$(getprop ro.product.model); '
              'echo DPI=$(getprop ro.sf.lcd_density); '
              'wm size; '
              'pm list features | grep -E "touchscreen|television"')
    try:
        rc, out = adb(["shell", script], serial=serial, timeout=timeout)
    except Exception:
        return "phone"
    low = (out or "").lower()
    chars = _echo(low, "chars")
    name = _echo(low, "name")
    try:
        dpi = int(_echo(low, "dpi") or 0)
    except ValueError:
        dpi = 0
    if "tv" in [c.strip() for c in chars.split(",")] or "television" in chars:
        return "tv"
    if any(mark in name for mark in ("box", "stb", "tv", "ott", "console")):
        return "tv"
    if "television" in low:
        return "tv"
    if "touchscreen" not in low:
        return "tv"
    size = re.search(r"physical size: (\d+)x(\d+)", low) or re.search(r"(\d+)x(\d+)", low)
    if size and dpi > 0:
        w, h = int(size.group(1)), int(size.group(2))
        if min(w, h) * 160 / dpi >= 600:
            return "tablet"
    return "phone"


def _echo(text: str, key: str) -> str:
    m = re.search(rf"{key}=([^\s]*)", text)
    return m.group(1) if m else ""


# --------------------------------------------------------------------------- 无线
def connect_wireless(address: str, port: int = 5555, timeout: float = 25.0) -> tuple[bool, str]:
    target = address if ":" in address else f"{address}:{port}"
    rc, out = adb(["connect", target], timeout=timeout)
    ok = rc == 0 and ("connected to" in out.lower() or "already connected" in out.lower())
    return ok, out.strip()


def disconnect_wireless(address: str, port: int = 5555) -> tuple[bool, str]:
    target = address if ":" in address else f"{address}:{port}"
    rc, out = adb(["disconnect", target], timeout=15)
    return rc == 0, out.strip()


def ensure_wireless(addresses: list[str], timeout: float = 8.0) -> list[str]:
    """把记过的无线地址重新连回来。

    本机常驻着别的 adb（ApkStart、Android Studio、模拟器），它们版本不同，
    谁先动就把 5037 上的 server 重启一次，重启后所有无线连接会掉，
    `adb devices` 里就看不到设备。刷新前先把历史地址重连一遍即可恢复。
    """
    done: list[str] = []
    for addr in addresses:
        addr = (addr or "").strip()
        if ":" not in addr:
            continue
        try:
            rc, out = adb(["connect", addr], timeout=timeout)
        except Exception:
            continue
        low = (out or "").lower()
        if rc == 0 and "connected" in low and "failed" not in low and "cannot" not in low:
            done.append(addr)
    return done


def enable_tcpip(serial: str, port: int = 5555) -> tuple[bool, str]:
    """USB 连着的设备切到无线模式（需要 Android 已开启无线调试或支持 adb tcpip）。"""
    rc, out = adb(["tcpip", str(port)], serial=serial, timeout=20)
    return rc == 0, out.strip()


def wifi_ip(serial: str) -> str:
    """读取设备当前 Wi-Fi IPv4 地址。"""
    for cmds in (
        ["shell", "ip", "-f", "inet", "addr", "show", "wlan0"],
        ["shell", "ip", "route"],
    ):
        rc, out = adb(cmds, serial=serial, timeout=10)
        if rc != 0:
            continue
        m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", out)
        if m:
            return m.group(1)
        m = re.search(r"src\s+(\d+\.\d+\.\d+\.\d+)", out)
        if m:
            return m.group(1)
    return ""


def pair_wireless(address: str, code: str, timeout: float = 40.0) -> tuple[bool, str]:
    rc, out = adb(["pair", address, code.strip()], timeout=timeout)
    ok = rc == 0 and "successfully paired" in out.lower()
    return ok, out.strip()


def mdns_services() -> list[dict]:
    """扫描局域网内开启无线调试的设备（Android 11+ 的 mDNS 服务）。"""
    rc, out = adb(["mdns", "services"], timeout=15)
    items: list[dict] = []
    if rc != 0:
        return items
    for raw in out.splitlines():
        line = raw.strip()
        if not line or "_adb-tls" not in line:
            continue
        fields = line.split()
        if len(fields) < 3:
            continue
        name, svc, addr = fields[0], fields[1], fields[-1]
        if ":" not in addr:
            continue
        kind = "pairing" if "pairing" in svc else "connect"
        items.append({"name": name, "service": svc, "address": addr, "kind": kind})
    # 去重
    seen, uniq = set(), []
    for it in items:
        key = (it["address"], it["kind"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(it)
    return uniq


def _local_ips() -> list[str]:
    """本机 IPv4 地址（用于推算同网段）。"""
    rc, out = _run(["ipconfig"], timeout=10)
    ips = []
    for line in out.splitlines():
        # 中文系统 "IPv4 地址 . . . : 192.168.88.10"，英文 "IPv4 Address ..."
        if "IPv4" in line and ":" in line:
            ip = line.rsplit(":", 1)[1].strip().strip("()")
            if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
                ips.append(ip)
    return ips


def _arp_ips() -> list[str]:
    """ARP 表里的邻居 IP（机顶盒这类老设备通常只在 ARP 里露面）。"""
    rc, out = _run(["arp", "-a"], timeout=10)
    ips = []
    for line in out.splitlines():
        m = re.match(r"\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-fA-F:\-]{11,})\s", line)
        if m:
            ips.append(m.group(1))
    return ips


def _tcp_open(host: str, port: int, timeout: float = 0.35) -> bool:
    import socket
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def lan_scan(ports: tuple[int, ...] = (5555,)) -> list[dict]:
    """主动扫局域网：ARP 邻居 + 本机 /24 段，对 5555 端口探测后 adb connect。

    mDNS 只能发现开了"无线调试"的安卓 11+ 设备；机顶盒、老手机走的是
    `adb tcpip 5555`，不会广播 mDNS，必须主动探端口才看得见。
    """
    import concurrent.futures as cf

    items = mdns_services()
    seen = {it["address"] for it in items}

    candidates = set(_arp_ips())
    for ip in _local_ips():
        base = ip.rsplit(".", 1)[0]
        candidates.update(f"{base}.{i}" for i in range(1, 255))
    candidates.discard("")
    candidates -= {ip for ip in _local_ips()}

    open_hosts = []
    with cf.ThreadPoolExecutor(max_workers=96) as pool:
        fut = {pool.submit(_tcp_open, h, ports[0]): h for h in candidates}
        for f in cf.as_completed(fut):
            if f.result():
                open_hosts.append(fut[f])

    for ip in sorted(open_hosts):
        addr = f"{ip}:{ports[0]}"
        if addr in seen:
            continue
        seen.add(addr)
        ok, _msg = connect_wireless(addr)
        # 连不上也要返回：设备列表里得能看到它、点得到它
        items.append({"name": ip, "service": "tcp", "address": addr,
                      "kind": "connect", "connected": ok})
    return items


def scrcpy_version() -> str:
    rc, out = _run([scrcpy_path(), "--version"], timeout=20)
    first = out.splitlines()[0] if out else ""
    return first.strip()


# --------------------------------------------------------------------------- 桌面模式
DESKTOP_KEYS = (
    ("global", "enable_freeform_support"),
    ("global", "force_desktop_mode_on_external_displays"),
    ("global", "enable_non_resizable_multi_window"),
)


def settings_get(serial: str, ns: str, key: str) -> str:
    rc, out = adb(["shell", "settings", "get", ns, key], serial=serial, timeout=10)
    return out.strip() if rc == 0 else ""


def settings_put(serial: str, ns: str, key: str, value: str) -> bool:
    rc, _ = adb(["shell", "settings", "put", ns, key, value], serial=serial, timeout=10)
    return rc == 0


def settings_del(serial: str, ns: str, key: str) -> bool:
    rc, _ = adb(["shell", "settings", "delete", ns, key], serial=serial, timeout=10)
    return rc == 0


def desktop_tweaks(serial: str) -> dict[str, str]:
    """临时打开桌面模式需要的三项系统开关，返回原值以便退出时还原。"""
    saved: dict[str, str] = {}
    for ns, key in DESKTOP_KEYS:
        saved[f"{ns}:{key}"] = settings_get(serial, ns, key)
    for ns, key in DESKTOP_KEYS:
        settings_put(serial, ns, key, "1")
    return saved


def desktop_restore(serial: str, saved: dict[str, str] | None) -> None:
    """把 desktop_tweaks 改过的开关恢复原状（原来是 null 就删掉）。"""
    for item, old in (saved or {}).items():
        ns, key = item.split(":", 1)
        if old and old != "null":
            settings_put(serial, ns, key, old)
        else:
            settings_del(serial, ns, key)


_DISPLAY_RE = re.compile(r"--display-id=(\d+)\s*\(([0-9]+x[0-9]+)\)")


def list_displays(serial: str, timeout: float = 20.0) -> list[dict]:
    """列设备当前所有屏幕（id 与分辨率），用于镜像外接屏。"""
    rc, out = _run([scrcpy_path(), "--serial", serial, "--list-displays"],
                   timeout=timeout)
    if rc != 0:
        return []
    found = []
    for did, size in _DISPLAY_RE.findall(out):
        found.append({"id": int(did), "size": size})
    return found


# --------------------------------------------------------------------------- 工具动作
def key_event(serial: str, code: str) -> tuple[bool, str]:
    """发送按键，如 KEYCODE_POWER / KEYCODE_VOLUME_UP / KEYCODE_WAKEUP。"""
    return adb(["shell", "input", "keyevent", code], serial=serial, timeout=10)


def screenshot(serial: str, dest: Path) -> tuple[bool, str]:
    """截手机当前画面到本地 png（exec-out 直传，不落地到手机）。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [adb_path(), "-s", serial, "exec-out", "screencap", "-p"]
    with open(dest, "wb") as f:
        p = subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE,
                           creationflags=CREATE_NO_WINDOW)
    ok = p.returncode == 0 and dest.exists() and dest.stat().st_size > 1024
    return ok, str(dest) if ok else "截图失败"


def ensure_device(serial: str) -> bool:
    """动手之前先确认这台是连上的；无线地址没连就先 connect 一次。"""
    if not serial:
        return False
    if ":" in serial:
        connect_wireless(serial)
    for d in list_devices():
        if d.serial == serial and d.usable:
            return True
    return False


def push_file(serial: str, local: Path, remote_dir: str = "/sdcard/Download/") -> tuple[bool, str]:
    rc, out = adb(["push", str(local), remote_dir], serial=serial, timeout=120)
    return rc == 0, out.strip()


def pull_file(serial: str, remote: str, local_dir: Path) -> tuple[bool, str]:
    local_dir.mkdir(parents=True, exist_ok=True)
    rc, out = adb(["pull", remote, str(local_dir)], serial=serial, timeout=180)
    return rc == 0, out.strip()


def install_apk(serial: str, apk: Path, reinstall: bool = True) -> tuple[bool, str]:
    args = ["install"]
    if reinstall:
        args.append("-r")
    args.append(str(apk))
    rc, out = adb(args, serial=serial, timeout=300)
    return rc == 0 and "success" in out.lower(), out.strip()


def uninstall_pkg(serial: str, pkg: str) -> tuple[bool, str]:
    rc, out = adb(["uninstall", pkg], serial=serial, timeout=60)
    return rc == 0 and "success" in out.lower(), out.strip()


def force_stop(serial: str, pkg: str) -> tuple[bool, str]:
    return adb(["shell", "am", "force-stop", pkg], serial=serial, timeout=20)


def start_pkg(serial: str, pkg: str) -> tuple[bool, str]:
    rc, out = adb(["shell", "monkey", "-p", pkg, "-c",
                   "android.intent.category.LAUNCHER", "1"], serial=serial, timeout=25)
    return rc == 0 and "No activities found" not in out, out.strip()


def list_packages(serial: str, third_party: bool = True) -> list[str]:
    args = ["shell", "pm", "list", "packages"]
    if third_party:
        args.append("-3")
    rc, out = adb(args, serial=serial, timeout=25)
    if rc != 0:
        return []
    pkgs = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("package:"):
            pkgs.append(line.split(":", 1)[1])
    return sorted(pkgs)


def app_label(serial: str, pkg: str) -> str:
    """读应用显示名（读不到就返回包名）。"""
    rc, out = adb(["shell", "dumpsys", "package", pkg], serial=serial, timeout=20)
    m = re.search(r"applicationInfo[^\n]*labelRes=(\d+)", out)
    _ = m
    m2 = re.search(r"nonLocalizedLabel=([^\n]+)", out)
    if m2:
        return m2.group(1).strip()
    return pkg


def screen_state(serial: str) -> str:
    """返回 awake / asleep / unknown。"""
    rc, out = adb(["shell", "dumpsys", "power"], serial=serial, timeout=15)
    if rc != 0:
        return "unknown"
    if "mWakefulness=Awake" in out:
        return "awake"
    if "mWakefulness=Asleep" in out or "mWakefulness=Dozing" in out:
        return "asleep"
    return "unknown"


def set_screen(serial: str, on: bool) -> tuple[bool, str]:
    code = "KEYCODE_WAKEUP" if on else "KEYCODE_SLEEP"
    return key_event(serial, code)


def rotate_screen(serial: str) -> tuple[bool, str]:
    """关闭自动旋转并切到下一个方向（0→1→2→3）。"""
    adb(["shell", "settings", "put", "system", "accelerometer_rotation", "0"],
        serial=serial, timeout=10)
    rc, out = adb(["shell", "content", "query", "--uri",
                   "content://settings/system/accelerometer_rotation"], serial=serial, timeout=10)
    _ = rc, out
    _, cur = adb(["shell", "settings", "get", "system", "user_rotation"],
                 serial=serial, timeout=10)
    try:
        nxt = (int(cur.strip() or "0") + 1) % 4
    except ValueError:
        nxt = 0
    return adb(["shell", "settings", "put", "system", "user_rotation", str(nxt)],
               serial=serial, timeout=10)


def clipboard_set(serial: str, text: str) -> tuple[bool, str]:
    """把文本写进手机剪贴板（Android 10+ 的 cmd clipboard）。"""
    rc, out = adb(["shell", "cmd", "clipboard", "settext", text], serial=serial, timeout=15)
    if "No shell command implementation" in out or "Unknown command" in out:
        return False, "这台手机不支持命令行写剪贴板，可以直接在投屏窗口里用 Ctrl+V"
    return rc == 0 and "Error" not in out, out.strip() or "已发送到手机剪贴板"
