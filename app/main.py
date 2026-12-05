"""程序入口。`python main.py --selftest` 只做环境自检，不弹窗。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def selftest() -> int:
    import adbkit

    print("scrcpy 目录:", adbkit.scrcpy_dir())
    try:
        print("scrcpy 版本:", adbkit.scrcpy_version())
    except Exception as exc:  # noqa: BLE001
        print("scrcpy 检查失败:", exc)
    try:
        adbkit.ensure_server()
        devices = adbkit.list_devices()
        print(f"设备数: {len(devices)}")
        for d in devices:
            print(f"  - {d.title}  state={d.state}  serial={d.serial}")
    except Exception as exc:  # noqa: BLE001
        print("adb 检查失败:", exc)
    print("配置路径:", adbkit.app_root() / "settings.json")
    return 0


def icon_test() -> int:
    """`--name-test <serial> [pkg]`：验证中文名映射，结果写到 icon_test.txt。"""
    import adbkit
    import apps

    serial = sys.argv[sys.argv.index("--icon-test") + 1]
    pkg = "com.seetong.app.seetong"
    if len(sys.argv) > sys.argv.index("--icon-test") + 2:
        pkg = sys.argv[sys.argv.index("--icon-test") + 2]
    pkgs = adbkit.list_packages(serial)
    lines = [f"{p} -> {apps.describe(p)}" for p in pkgs]
    out = adbkit.app_root() / "icon_test.txt"
    out.write_text("\n".join(lines), encoding="utf-8")
    return 0


def main() -> int:
    if "--icon-test" in sys.argv:
        return icon_test()
    if "--selftest" in sys.argv:
        return selftest()

    from PySide6 import QtCore, QtGui, QtWidgets

    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("手机投屏到电脑")
    app.setQuitOnLastWindowClosed(False)

    from ui_main import MainWindow

    if "--ui-preview" in sys.argv:
        idx = sys.argv.index("--ui-preview")
        out = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else "ui_preview.png"
        qt_app = QtWidgets.QApplication.instance()
        win = MainWindow()
        win.show()

        def _snap():
            stem = out.rsplit(".", 1)[0]
            for i in range(win.tabs.count()):
                win.tabs.setCurrentIndex(i)
                qt_app.processEvents()
                win.grab().save(f"{stem}_{i + 1}.png")
            win.grab().save(out)
            print(f"已保存界面预览: {out}  尺寸={win.width()}x{win.height()} "
                  f"建议={win.sizeHint().width()}x{win.sizeHint().height()} 标签={win.tabs.count()}")
            win.quit_app()
            qt_app.quit()

        QtCore.QTimer.singleShot(900, _snap)
        return app.exec()

    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
