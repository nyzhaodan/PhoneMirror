"""一键构建脚本。

用法：
    python build.py            # 版本号 +0.0.1
    python build.py --minor    # 版本号 +0.1.0
    python build.py --no-bump  # 不改版本号
    python build.py --no-installer  # 跳过安装版（快）

产物（dist_release/）：
    手机投屏_vX.Y.Z_绿色版.zip
    手机投屏_vX.Y.Z_安装版.exe

旧版本的 exe / zip / spec 每次构建后自动挪进「历史版本\\」，外面只留当前版本。
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
VER_FILE = APP / "version.py"
REL = ROOT / "dist_release"
HISTORY = ROOT / "历史版本"
EXE_NAME = "手机投屏.exe"

_VER_RE = re.compile(r"(\d+\.\d+\.\d+)")


def archive_old(version: str) -> list[str]:
    """把不是当前版本的产物挪进「历史版本」，外面只留最新的这一版。"""
    HISTORY.mkdir(exist_ok=True)
    moved: list[str] = []
    targets: list[Path] = []
    targets += sorted(ROOT.glob("手机投屏_v*.exe"))
    targets += sorted(ROOT.glob("手机投屏_*_安装版.spec"))
    targets += sorted(REL.glob("手机投屏_*"))
    targets += sorted((ROOT / "dist").glob("手机投屏_*.exe")) if (ROOT / "dist").is_dir() else []
    for f in targets:
        if not f.is_file():
            continue
        m = _VER_RE.search(f.name)
        if not m or m.group(1) == version:
            continue
        dest = HISTORY / f.name
        if dest.exists():
            dest.unlink()
        shutil.move(str(f), str(dest))
        moved.append(f.name)
    return moved


def read_version() -> str:
    m = re.search(r'__version__\s*=\s*"([^"]+)"', VER_FILE.read_text(encoding="utf-8"))
    return m.group(1) if m else "0.0.0"


def bump(minor: bool) -> str:
    cur = read_version()
    parts = [int(x) for x in cur.split(".")] + [0, 0, 0]
    if minor:
        parts[1] += 1
        parts[2] = 0
    else:
        parts[2] += 1
    new = f"{parts[0]}.{parts[1]}.{parts[2]}"
    txt = VER_FILE.read_text(encoding="utf-8")
    txt = re.sub(r'__version__\s*=\s*"[^"]+"', f'__version__ = "{new}"', txt)
    VER_FILE.write_text(txt, encoding="utf-8")
    return new


def run(cmd: list[str]) -> None:
    print(">", " ".join(cmd))
    p = subprocess.run(cmd, cwd=ROOT, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise SystemExit(f"命令失败：{cmd}")


def icon_args() -> list[str]:
    ico = ROOT / "assets" / "icon.ico"
    return ["--icon", str(ico)] if ico.exists() else []


def build_portable(version: str) -> Path:
    for proc in ("手机投屏.exe", "手机投屏_新版.exe", f"手机投屏_v{version}.exe"):
        subprocess.run(["taskkill", "/F", "/IM", proc], capture_output=True)
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", str(ROOT / "PhoneMirror.spec")])
    built = ROOT / "dist" / "PhoneMirror.exe"
    if not built.exists():
        raise SystemExit("打包失败：没有 dist/PhoneMirror.exe")
    shutil.copy2(built, ROOT / f"手机投屏_v{version}.exe")
    return built


def build_installer(version: str, built: Path) -> Path:
    stage = ROOT / "build_installer"
    if stage.exists():
        shutil.rmtree(stage)
    (stage / "payload").mkdir(parents=True)
    shutil.copy2(built, stage / "payload" / EXE_NAME)
    for name in ("README.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        if (ROOT / name).exists():
            shutil.copy2(ROOT / name, stage / name)
    shutil.copytree(ROOT / "tools", stage / "tools")

    src = (ROOT / "installer.py").read_text(encoding="utf-8")
    src = src.replace("__VERSION__", version)
    (stage / "installer_build.py").write_text(src, encoding="utf-8")

    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--noconsole",
         "--name", f"手机投屏_{version}_安装版",
         # 安装器只用 ctypes 原生消息框，不带 tkinter（这环境收不到 tcl/tk 数据，
         # 带了会在启动时 TclError 静默崩溃）
         "--exclude-module", "tkinter",
         "--exclude-module", "PySide6",
         "--add-data", f"{stage / 'payload'}{__import__('os').pathsep}payload",
         "--add-data", f"{stage / 'tools'}{__import__('os').pathsep}tools",
         "--add-data", f"{ROOT / 'assets'}{__import__('os').pathsep}assets",
         *icon_args(),
         # README/LICENSE 作为数据带上
         *sum((["--add-data", f"{stage / n}{__import__('os').pathsep}."]
               for n in ("README.md", "LICENSE", "THIRD_PARTY_NOTICES.md")
               if (stage / n).exists()), []),
         str(stage / "installer_build.py")])
    exe = ROOT / "dist" / f"手机投屏_{version}_安装版.exe"
    if not exe.exists():
        raise SystemExit("安装版打包失败")
    return exe


def make_green_zip(version: str) -> Path:
    name = f"手机投屏_{version}_绿色版.zip"
    out = REL / name
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.write(ROOT / f"手机投屏_v{version}.exe", f"手机投屏_{version}/手机投屏_v{version}.exe")
        for f in ("README.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
            if (ROOT / f).exists():
                z.write(ROOT / f, f"手机投屏_{version}/{f}")
        for p in sorted((ROOT / "assets").rglob("*")):
            if p.is_file():
                z.write(p, f"手机投屏_{version}/assets/{p.relative_to(ROOT / 'assets')}")
        for p in sorted((ROOT / "tools").rglob("*")):
            if p.is_file():
                z.write(p, f"手机投屏_{version}/tools/{p.relative_to(ROOT / 'tools')}")
        bat = ROOT / "启动.bat"
        if bat.exists():
            z.write(bat, f"手机投屏_{version}/启动.bat")
    return out


def update_changelog(version: str) -> None:
    path = ROOT / "CHANGELOG.md"
    line = f"## v{version}（{datetime.now():%Y-%m-%d}）\n- 待补充\n\n"
    if not path.exists():
        path.write_text("# 更新记录\n\n" + line, encoding="utf-8")
        return
    txt = path.read_text(encoding="utf-8")
    txt = txt.replace("# 更新记录\n\n", f"# 更新记录\n\n{line}", 1)
    path.write_text(txt, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minor", action="store_true")
    ap.add_argument("--no-bump", action="store_true")
    ap.add_argument("--no-installer", action="store_true")
    args = ap.parse_args()

    version = read_version() if args.no_bump else bump(args.minor)
    print(f"版本：v{version}")
    REL.mkdir(exist_ok=True)

    built = build_portable(version)
    green = make_green_zip(version)
    print("绿色版：", green)

    if not args.no_installer:
        setup = build_installer(version, built)
        shutil.copy2(setup, REL / setup.name)
        print("安装版：", REL / setup.name)

    update_changelog(version)
    moved = archive_old(version)
    if moved:
        print(f"历史版本：{len(moved)} 个旧文件已移入 {HISTORY.name}\\")
    for junk in ("build", "build_installer"):
        p = ROOT / junk
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink()
    print("完成")


if __name__ == "__main__":
    main()
