# -*- mode: python ; coding: utf-8 -*-
"""精简打包配置：只带界面真正用到的 Qt 部件，砍掉 Quick/Qml/Pdf/网络/软件 OpenGL 等大件。"""

EXCLUDES = [
    "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtSql", "PySide6.QtSvg", "PySide6.QtSvgWidgets", "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtDesigner", "PySide6.QtUiTools", "PySide6.QtTest", "PySide6.QtBluetooth",
    "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtSerialPort", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.Qt3DCore", "PySide6.QtAxContainer",
    "tkinter", "unittest", "pydoc", "pydoc_data", "doctest", "sqlite3", "xmlrpc",
    "numpy", "PIL", "pytest",
]

DROP_KEYWORDS = (
    "opengl32sw", "qt6quick", "qt6qml", "qt6pdf", "qt6opengl", "qt6network",
    "qt6sql", "qt6webengine", "qt6multimedia", "qt6designer", "qt6shadertools",
    "qt6charts", "qt6datavisualization", "qt6graphs", "qt6bluetooth", "qt6nfc",
    "qt6positioning", "qt6serialport", "qt6texttospeech", "qt6virtualkeyboard",
    "libcrypto-3", "libssl-3", "d3dcompiler", "qt63d",
)
DROP_PLUGIN_DIRS = ("plugins/tls", "plugins/networkinformation", "imageformats/qtiff",
                    "imageformats/qtga", "imageformats/qwebp", "imageformats/qicns",
                    "imageformats/qwbmp", "imageformats/qpdf", "imageformats/qgif",
                    "styles/qmodernwindowsstyle")


def _keep(entry) -> bool:
    dest = str(entry[0]).replace("\\", "/").lower()
    if any(k in dest for k in DROP_KEYWORDS):
        return False
    if any(k in dest for k in DROP_PLUGIN_DIRS):
        return False
    if "/plugins/platforms/" in dest and "qwindows" not in dest:
        return False
    if "/translations/" in dest and "qtbase_zh" not in dest:
        return False
    return True


a = Analysis(
    ["app/main.py"],
    pathex=[],
    binaries=[],
    datas=[("assets", "assets")],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

a.binaries = [x for x in a.binaries if _keep(x)]
a.datas = [x for x in a.datas if _keep(x)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PhoneMirror",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    icon="assets/icon.ico" if __import__("os").path.exists("assets/icon.ico") else None,
)
