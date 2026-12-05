"""安装程序：把自己内嵌的主程序装到用户目录，建快捷方式、写卸载项。

打包方式（build.py 会做）：
    pyinstaller --onefile --noconsole --add-data "payload;payload" installer.py

界面只用 Windows 原生 MessageBox（ctypes），不依赖 tkinter/Qt。
原因：本项目用的 python 环境打包时收不到 tcl/tk 数据，tkinter 版安装器在
--noconsole 下一启动就抛 TclError，双击毫无反应。
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import winreg
from pathlib import Path

APP_NAME = "PhoneMirror"
DISPLAY_NAME = "手机投屏到电脑"
VERSION = "__VERSION__"

MB_OK = 0x0
MB_ICONERROR = 0x10
MB_ICONINFORMATION = 0x40
MB_TOPMOST = 0x40000
IDYES = 6      # MessageBox 调不出来时的兜底返回值，当作“确认”


def _msg(text: str, title: str, flags: int) -> int:
    """原生消息框；极端环境下失败也不影响主流程。"""
    try:
        return int(ctypes.windll.user32.MessageBoxW(None, text, title, flags | MB_TOPMOST))
    except Exception:
        print(text)
        return IDYES


def install_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "Programs" / APP_NAME


def _bundle_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent))


def payload() -> Path:
    here = _bundle_root()
    for cand in (here / "payload" / "手机投屏.exe", here / "手机投屏.exe"):
        if cand.exists():
            return cand
    raise FileNotFoundError("安装包里找不到主程序 payload/手机投屏.exe")


def make_shortcut(target: Path, lnk: Path, workdir: Path) -> None:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');"
        "$s.TargetPath='%s';$s.WorkingDirectory='%s';$s.IconLocation='%s';$s.Save()"
        % (lnk, target, workdir, target)
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                   capture_output=True, creationflags=0x08000000)


UNINSTALL_BAT = r"""@echo off
chcp 65001 >nul
echo 正在卸载 手机投屏到电脑 …
timeout /t 1 >nul
del /f /q "%APPDATA%\Microsoft\Windows\Start Menu\Programs\%NAME%.lnk" 2>nul
del /f /q "%USERPROFILE%\Desktop\%NAME%.lnk" 2>nul
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\%APP%" /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v %APP% /f >nul 2>&1
cd /d "%LOCALAPPDATA%\Programs"
rmdir /s /q "%APP%" 2>nul
echo 已卸载。
timeout /t 2 >nul
"""


def do_install() -> str:
    target_dir = install_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    exe = target_dir / "手机投屏.exe"
    # 覆盖升级时先把正在跑的旧版本关掉，否则复制会失败
    if exe.exists():
        subprocess.run(["taskkill", "/F", "/IM", "手机投屏.exe"],
                       capture_output=True, creationflags=0x08000000)
    src = payload()
    if src.resolve() != exe.resolve():
        shutil.copy2(src, exe)

    root = _bundle_root()
    for extra in ("README.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        s = root / extra
        if s.exists():
            shutil.copy2(s, target_dir / extra)

    # scrcpy / adb 必须一起装，否则主程序找不到内核
    tools_src = root / "tools"
    if tools_src.is_dir():
        tools_dst = target_dir / "tools"
        if tools_dst.exists():
            shutil.rmtree(tools_dst, ignore_errors=True)
        shutil.copytree(tools_src, tools_dst)

    assets_src = root / "assets"
    if assets_src.is_dir():
        assets_dst = target_dir / "assets"
        if assets_dst.exists():
            shutil.rmtree(assets_dst, ignore_errors=True)
        shutil.copytree(assets_src, assets_dst)

    (target_dir / "卸载.bat").write_text(
        UNINSTALL_BAT.replace("%NAME%", DISPLAY_NAME).replace("%APP%", APP_NAME),
        encoding="utf-8")

    make_shortcut(exe, Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
                  / f"{DISPLAY_NAME}.lnk", target_dir)
    make_shortcut(exe, Path.home() / "Desktop" / f"{DISPLAY_NAME}.lnk", target_dir)

    key_path = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_NAME}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, DISPLAY_NAME)
        winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, VERSION)
        winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, str(exe))
        winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, str(target_dir))
        winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ,
                          f'"{target_dir / "卸载.bat"}"')
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
        try:
            winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD,
                              int(exe.stat().st_size // 1024))
        except OSError:
            pass
    return str(exe)


def _log_error(exc: BaseException) -> str:
    import traceback
    path = Path(os.environ.get("TEMP", ".")) / "PhoneMirror_install_error.log"
    try:
        path.write_text(traceback.format_exc(), encoding="utf-8")
    except Exception:
        pass
    return f"{exc}\n\n详细信息：\n{path}"


def main() -> int:
    if "--silent" in sys.argv:
        try:
            print(do_install())
        except Exception as exc:  # noqa: BLE001
            _log_error(exc)
            return 1
        return 0

    # 双击即装，装完直接启动。
    # 不先弹“是否安装”的确认——某些会话里 MessageBox 调不出来（返回 0），
    # 那就变成了双击没反应。这里改成弹窗只做“告知”，失败也不影响安装。
    target = install_dir()
    upgrading = (target / "手机投屏.exe").exists()

    try:
        exe = do_install()
    except Exception as exc:  # noqa: BLE001
        _msg("安装失败：\n\n" + _log_error(exc), "安装失败", MB_OK | MB_ICONERROR)
        return 1

    try:
        subprocess.Popen([exe], cwd=str(Path(exe).parent))
    except Exception as exc:  # noqa: BLE001
        _msg("安装完成，但启动失败：\n\n" + _log_error(exc),
             "启动失败", MB_OK | MB_ICONERROR)
        return 1

    if not (upgrading and "--quiet" in sys.argv):
        _msg(f"{DISPLAY_NAME} v{VERSION} {'已升级' if upgrading else '安装完成'}。\n\n"
             f"位置：{target}\n桌面和开始菜单都有快捷方式，程序已经启动。",
             "安装完成", MB_OK | MB_ICONINFORMATION)
    return 0


if __name__ == "__main__":
    sys.exit(main())
