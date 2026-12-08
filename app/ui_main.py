"""主界面：设备 / 模式与贴靠 / 画质 三个标签。

关键交互：
- 鼠标按住侧边按键条顶部的抓手或画面边缘的细条 → 出现半透明预览框，
  松开时按落点自动决定：左侧吸附 / 右侧吸附 / 窗口模式。
- 侧边按键条含 返回/主页/菜单/手机模式/副屏模式/左吸附/右吸附/窗口/停止。
- 支持全局快捷键 Ctrl+Alt+D/P/L/R/W。
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

import adbkit
import apps
import config
import engine
import hotkeys
import license as lic
import theme
import version
import win32dock

_user32 = ctypes.windll.user32


def _left_button_down() -> bool:
    return bool(_user32.GetAsyncKeyState(0x01) & 0x8000)

SIZE_ITEMS = [("原始", 0), ("2160", 2160), ("1920", 1920), ("1600", 1600),
              ("1440", 1440), ("1200", 1200), ("1080", 1080), ("720", 720)]
FPS_ITEMS = [120, 90, 60, 30]
BITRATES = ["100M", "60M", "50M", "40M", "30M", "20M", "12M", "8M", "4M", "2M"]
CODECS = [("H.264（兼容性最好）", "h264"),
          ("H.265 / HEVC（同码率更清晰）", "h265"),
          ("AV1（仅新机型支持）", "av1")]
ORIENTS = [("竖屏", 0), ("横屏·顺时针", 90), ("横屏·逆时针", 270), ("倒立", 180)]
WIDTH_ITEMS = [("自适应", "auto"), ("窄", "narrow"), ("中", "medium"),
               ("宽", "wide"), ("半屏", "half")]
PRESETS = {
    "竖屏·720p（60fps 4M）": (720, 60, "4M", "h264", 0),
    "竖屏·1080p（60fps 8M）": (1080, 60, "8M", "h264", 0),
    "竖屏·1440p（60fps 20M）": (1440, 60, "20M", "h264", 0),
    "竖屏·2160p 4K（30fps 40M H.265）": (2160, 30, "40M", "h265", 0),
    "横屏·720p（60fps 4M）": (720, 60, "4M", "h264", 90),
    "横屏·1080p（60fps 8M）": (1080, 60, "8M", "h264", 90),
    "横屏·1440p（60fps 20M）": (1440, 60, "20M", "h264", 90),
    "横屏·2160p 4K（30fps 40M H.265）": (2160, 30, "40M", "h265", 90),
    "自定义": None,
}

KEY_BACK, KEY_HOME, KEY_RECENT = 4, 3, 187
EDGE_LABEL = {"left": "左侧吸附", "right": "右侧吸附", "window": "窗口模式"}


class Task(QtCore.QThread):
    ok = Signal(object)
    fail = Signal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            self.ok.emit(self._fn())
        except Exception as exc:  # noqa: BLE001
            self.fail.emit(f"{type(exc).__name__}: {exc}")


class SignalBridge(QtCore.QObject):
    line = Signal(str)
    exited = Signal(str, int)
    icon = Signal(str, str)


class DragHandle(QtWidgets.QWidget):
    """可拖动的小区域：按键条顶部抓手 / 画面与按键条之间的细条。"""

    began = Signal(QtCore.QPointF)
    moved = Signal(QtCore.QPointF)
    released = Signal(QtCore.QPointF)

    def __init__(self, style="grip"):
        super().__init__(None)
        self.kind = style
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        if style in ("rz_left", "rz_right"):
            self.setCursor(Qt.SizeHorCursor)
            self.setToolTip("左右拖动：调整画面宽度")
        elif style == "rz_bottom":
            self.setCursor(Qt.SizeVerCursor)
            self.setToolTip("上下拖动：调整画面高度")
        elif style == "rz_grip":
            self.setCursor(Qt.SizeHorCursor)
            self.setToolTip("左右拖动：调整贴靠画面的宽度")
        else:
            self.setCursor(Qt.OpenHandCursor)
            self.setToolTip("按住拖动：向左→左吸附，向右→右吸附，中间→窗口模式")
        self._active = False
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._poll)

    def _poll(self) -> None:
        if not self._active:
            self._timer.stop()
            return
        if not _left_button_down():
            self._finish()

    def _finish(self) -> None:
        if not self._active:
            return
        self._active = False
        self._timer.stop()
        self.setCursor(self._idle_cursor())
        pos = QtGui.QCursor.pos()
        self.released.emit(QtCore.QPointF(pos))

    def _idle_cursor(self):
        if self.kind in ("rz_left", "rz_right", "rz_grip"):
            return Qt.SizeHorCursor
        if self.kind == "rz_bottom":
            return Qt.SizeVerCursor
        return Qt.OpenHandCursor

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._active = True
            self.setCursor(Qt.ClosedHandCursor)
            self._timer.start()
            self.began.emit(event.globalPosition())

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._active:
            self.moved.emit(event.globalPosition())

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._finish()

    def paintEvent(self, event):  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = self.rect()
        col = getattr(self, "colors", {})
        if self.kind == "grip":
            painter.fillRect(rect, QtGui.QColor(col.get("grip_bg", "#f4f6f8")))
            painter.setPen(QtGui.QPen(QtGui.QColor(col.get("grip_line", "#dbe1e6")), 1))
            painter.drawLine(rect.left() + 2, rect.top(), rect.left() + 2, rect.bottom())
            painter.setPen(Qt.NoPen)
            painter.setBrush(QtGui.QColor(col.get("grip_dot", "#a8b3bd")))
            cx, cy = rect.width() / 2, rect.height() / 2
            for offset in (-12, -4, 4, 12):
                painter.drawEllipse(QtCore.QPointF(cx, cy + offset), 1.6, 1.6)
        else:
            painter.fillRect(rect, QtGui.QColor(col.get("bar_bg", "#eef2f5")))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QtGui.QColor(col.get("bar_text", "#9aa7b2")))
            cx = rect.width() / 2
            for i in range(3):
                painter.drawEllipse(QtCore.QPointF(cx - 6 + i * 6, rect.height() / 2), 1.8, 1.8)
        painter.end()


class ControlBar(QtWidgets.QWidget):
    """贴边按键条：导航 / 模式 / 吸附 / 停止 / 画质 / 全屏。竖排用于手机，横排用于平板/盒子。"""

    nav = Signal(int)
    mode = Signal(str)
    edge = Signal(str)
    stop = Signal()
    quality = Signal()
    fullscreen = Signal()
    rotate = Signal()
    dragBeg = Signal(QtCore.QPointF)
    dragMove = Signal(QtCore.QPointF)
    dragEnd = Signal(QtCore.QPointF)

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setObjectName("bar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.apply_theme(theme.palette("system"))
        self._horizontal = False
        self._dragging = False
        self._drag_from = QtCore.QPointF()
        self._items: list[tuple[str, object]] = []

        self.header = DragHandle("header")
        self.header.colors = self._colors
        self._items.append(("header", self.header))

        self.nav_back = self._mk("返回", lambda: self.nav.emit(KEY_BACK))
        self.nav_home = self._mk("主页", lambda: self.nav.emit(KEY_HOME))
        self.nav_menu = self._mk("菜单", lambda: self.nav.emit(KEY_RECENT))
        self._items.append(("sep", None))
        self.btn_phone = self._mk("手机", lambda: self.mode.emit("mirror"), "切到手机镜像")
        self.btn_tablet = self._mk("平板", lambda: self.mode.emit("tablet"), "平板横屏铺满")
        self.btn_tv = self._mk("盒子", lambda: self.mode.emit("tv"), "机顶盒横屏铺满")
        self.btn_virtual = self._mk("副屏", lambda: self.mode.emit("virtual"), "切到应用副屏")
        self._items.append(("sep", None))
        self.btn_left = self._mk("左吸", lambda: self.edge.emit("left"), "吸附到屏幕左侧")
        self.btn_right = self._mk("右吸", lambda: self.edge.emit("right"), "吸附到屏幕右侧")
        self.btn_window = self._mk("窗口", lambda: self.edge.emit("window"), "取消吸附")
        self._items.append(("sep", None))
        self.quality_combo = None
        self.btn_quality = self._mk("画质", lambda: self.quality.emit(),
                                    "打开画质 / 分辨率设置")
        self.btn_rotate = self._mk("旋转", lambda: self.rotate.emit(),
                                   "画面顺时针转 90°（不动手机）")
        self.btn_full = self._mk("全屏", lambda: self.fullscreen.emit(), "全屏 / 退出全屏")
        self._items.append(("stretch", None))
        self._items.append(("sep", None))
        self.btn_stop = self._mk("停止", lambda: self.stop.emit(), "停止投屏")
        self.btn_stop.setObjectName("danger")

        self._rebuild(False)
        self.setToolTip("空白处按住可拖动")

    # -------------------------------------------------- 构建 / 排版
    def _mk(self, text, slot, tip="") -> QtWidgets.QPushButton:
        btn = QtWidgets.QPushButton(text)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setProperty("active", False)
        if tip:
            btn.setToolTip(tip)
        btn.clicked.connect(slot)
        self._items.append(("btn", btn))
        return btn

    def _rebuild(self, horizontal: bool) -> None:
        self._horizontal = horizontal
        old = self.layout()
        if old is not None:
            # 交给临时 widget 销毁；必须留引用，否则连带子控件一起被回收
            self._junk = QtWidgets.QWidget()
            self._junk.setLayout(old)
        direction = (QtWidgets.QBoxLayout.LeftToRight if horizontal
                     else QtWidgets.QBoxLayout.TopToBottom)
        lay = QtWidgets.QBoxLayout(direction, self)
        if horizontal:
            lay.setContentsMargins(6, 4, 6, 4)
        else:
            lay.setContentsMargins(4, 4, 4, 6)
        lay.setSpacing(2 if not horizontal else 3)
        for kind, w in self._items:
            if kind == "stretch":
                if horizontal:
                    lay.addStretch(1)
                continue
            if kind == "sep":
                line = QtWidgets.QFrame()
                line.setObjectName("sep")
                if horizontal:
                    line.setFrameShape(QtWidgets.QFrame.VLine)
                    line.setFixedWidth(1)
                else:
                    line.setFrameShape(QtWidgets.QFrame.HLine)
                    line.setFixedHeight(1)
                lay.addWidget(line)
                continue
            if kind == "header":
                if horizontal:
                    w.setFixedHeight(30)
                    w.setFixedWidth(22)
                else:
                    w.setFixedWidth(0)
                    w.setFixedHeight(20)
                lay.addWidget(w)
                continue
            if kind == "combo":
                w.setFixedHeight(30 if horizontal else 30)
                if horizontal:
                    w.setMinimumWidth(92)
                    w.setMaximumWidth(120)
                lay.addWidget(w)
                continue
            # btn
            if horizontal:
                w.setFixedHeight(30)
                w.setMinimumWidth(44)
                w.setMaximumWidth(76)   # 横排时按钮不许被拉宽，多余空间交给 stretch
            else:
                w.setFixedHeight(32)    # 竖排收紧，15 个按钮才排得进一列
                w.setMinimumWidth(0)
                w.setMaximumWidth(16777215)
            lay.addWidget(w)
        lay.activate()
        self.updateGeometry()
        self.setMinimumSize(1, 1)   # 换朝向后别让旧布局的最小尺寸把窗口撑大
        self.resize(lay.sizeHint())

    def set_orientation(self, horizontal: bool) -> None:
        if horizontal == self._horizontal:
            return
        self._rebuild(horizontal)

    @property
    def is_horizontal(self) -> bool:
        return self._horizontal

    def thickness(self) -> int:
        return 46 if self._horizontal else 50

    def apply_theme(self, p: dict) -> None:
        self._colors = p
        self.setStyleSheet(theme.bar_qss(p))
        if getattr(self, "header", None) is not None:
            self.header.colors = p
            self.header.update()

    # -------------------------------------------------- 空白处拖动
    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._drag_from = event.globalPosition()
            self.dragBeg.emit(event.globalPosition())

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._dragging:
            self.dragMove.emit(event.globalPosition())

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.dragEnd.emit(event.globalPosition())

    def mark(self, edge: str, mode: str) -> None:
        for btn, key in ((self.btn_left, "left"), (self.btn_right, "right"),
                         (self.btn_window, "window")):
            self._set_active(btn, edge == key)
        self._set_active(self.btn_phone, mode == "mirror")
        self._set_active(self.btn_tablet, mode == "tablet")
        self._set_active(self.btn_tv, mode == "tv")
        self._set_active(self.btn_virtual, mode == "virtual")
        self._set_active(self.btn_full, edge == "fullscreen")

    @staticmethod
    def _set_active(btn: QtWidgets.QPushButton, on: bool) -> None:
        btn.setProperty("active", bool(on))
        btn.style().unpolish(btn)
        btn.style().polish(btn)


def quality_warning(size: int, fps: int, bitrate: str, codec: str) -> str:
    """按当前选择提示可能遇到的问题；没有风险就返回空串。"""
    tips = []
    try:
        mb = int(str(bitrate).rstrip("Mm"))
    except Exception:
        mb = 0
    if size >= 2160:
        tips.append("4K 要求手机硬件编码器支持，负载和发热都高，老机型可能黑屏"
                    "或只出 1080p")
    elif size >= 1440:
        tips.append("2K 以上对手机编码器压力大，无线传容易掉帧")
    if mb >= 40:
        tips.append(f"{mb}M 码率需要 USB 3.0 有线或 5GHz / Wi-Fi 6，"
                    "2.4G 无线基本会卡顿、花屏")
    if fps >= 90:
        tips.append("90 / 120fps 只有部分机型支持，不支持的会自动压到 60fps")
    if codec == "h265":
        tips.append("H.265 要 Android 5.0+ 且带硬编，不支持会黑屏，改回 H.264 即可")
    elif codec == "av1":
        tips.append("AV1 只有较新机型（骁龙 8 系 / 部分天玑）支持，"
                    "多数设备选了会启动失败")
    return "；".join(tips)


def parse_mb(bitrate: str) -> int:
    try:
        return int(str(bitrate).rstrip("Mm"))
    except Exception:
        return 0


class QualityPopup(QtWidgets.QDialog):
    """画质设置小窗：预设或直接改分辨率 / 帧率 / 码率 / 编码器。"""

    applied = Signal(str, int, int, str, str, int)   # 预设, 高, 帧率, 码率, 编码器, 方向

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("画质设置")
        self.setModal(True)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        lay = QtWidgets.QGridLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setHorizontalSpacing(8)
        lay.setVerticalSpacing(6)

        lay.addWidget(QtWidgets.QLabel("预设"), 0, 0)
        self.preset = QtWidgets.QComboBox()
        for name in PRESETS:
            self.preset.addItem(name)
        lay.addWidget(self.preset, 0, 1, 1, 3)

        lay.addWidget(QtWidgets.QLabel("分辨率"), 1, 0)
        self.cmb_size = QtWidgets.QComboBox()
        for text, value in SIZE_ITEMS:
            self.cmb_size.addItem(f"{text}p" if value else text, value)
        lay.addWidget(self.cmb_size, 1, 1)

        lay.addWidget(QtWidgets.QLabel("帧率"), 1, 2)
        self.cmb_fps = QtWidgets.QComboBox()
        for fps in FPS_ITEMS:
            self.cmb_fps.addItem(f"{fps}", fps)
        lay.addWidget(self.cmb_fps, 1, 3)

        lay.addWidget(QtWidgets.QLabel("码率"), 2, 0)
        self.cmb_br = QtWidgets.QComboBox()
        for br in BITRATES:
            self.cmb_br.addItem(br, br)
        lay.addWidget(self.cmb_br, 2, 1)

        lay.addWidget(QtWidgets.QLabel("编码器"), 2, 2)
        self.cmb_codec = QtWidgets.QComboBox()
        for text, value in CODECS:
            self.cmb_codec.addItem(text, value)
        lay.addWidget(self.cmb_codec, 2, 3)

        lay.addWidget(QtWidgets.QLabel("方向"), 3, 0)
        self.cmb_orient = QtWidgets.QComboBox()
        for text, value in ORIENTS:
            self.cmb_orient.addItem(text, value)
        lay.addWidget(self.cmb_orient, 3, 1, 1, 3)

        self.warn = QtWidgets.QLabel()
        self.warn.setObjectName("hint")
        self.warn.setWordWrap(True)
        self.warn.setMinimumHeight(32)
        lay.addWidget(self.warn, 4, 0, 1, 4)

        row = QtWidgets.QHBoxLayout()
        self.btn_ok = QtWidgets.QPushButton("应用")
        self.btn_ok.setObjectName("primary")
        self.btn_ok.clicked.connect(self._ok)
        self.btn_no = QtWidgets.QPushButton("取消")
        self.btn_no.clicked.connect(self.close)
        row.addStretch(1)
        row.addWidget(self.btn_no)
        row.addWidget(self.btn_ok)
        lay.addLayout(row, 5, 0, 1, 4)

        self.preset.currentIndexChanged.connect(self._on_preset)
        for w in (self.cmb_size, self.cmb_fps, self.cmb_br, self.cmb_codec, self.cmb_orient):
            w.currentIndexChanged.connect(self._on_manual)
        self.setFixedWidth(400)

    def load(self, preset_name: str, size: int, fps: int, bitrate: str,
             codec: str = "h264", orient: int = 0) -> None:
        widgets = (self.preset, self.cmb_size, self.cmb_fps, self.cmb_br,
                   self.cmb_codec, self.cmb_orient)
        for w in widgets:
            w.blockSignals(True)
        idx = self.preset.findText(preset_name)
        self.preset.setCurrentIndex(idx if idx >= 0 else self.preset.count() - 1)
        self._fill(size, fps, bitrate, codec, orient)
        for w in widgets:
            w.blockSignals(False)
        self._refresh_warn()

    def _fill(self, size: int, fps: int, bitrate: str, codec: str, orient: int) -> None:
        i = self.cmb_size.findData(size)
        self.cmb_size.setCurrentIndex(i if i >= 0 else 0)
        i = self.cmb_fps.findData(fps)
        self.cmb_fps.setCurrentIndex(i if i >= 0 else 2)
        i = self.cmb_br.findData(bitrate)
        self.cmb_br.setCurrentIndex(i if i >= 0 else 0)
        i = self.cmb_codec.findData(codec)
        self.cmb_codec.setCurrentIndex(i if i >= 0 else 0)
        i = self.cmb_orient.findData(orient)
        self.cmb_orient.setCurrentIndex(i if i >= 0 else 0)

    def _on_preset(self, index: int) -> None:
        spec = PRESETS.get(self.preset.itemText(index))
        if not spec:
            return
        size, fps, bitrate, codec, orient = spec
        widgets = (self.cmb_size, self.cmb_fps, self.cmb_br, self.cmb_codec, self.cmb_orient)
        for w in widgets:
            w.blockSignals(True)
        self._fill(size, fps, bitrate, codec, orient)
        for w in widgets:
            w.blockSignals(False)
        self._refresh_warn()

    def _on_manual(self, _index: int) -> None:
        if self.preset.currentText() != "自定义":
            self.preset.blockSignals(True)
            i = self.preset.findText("自定义")
            self.preset.setCurrentIndex(i if i >= 0 else 0)
            self.preset.blockSignals(False)
        self._refresh_warn()

    def _refresh_warn(self) -> None:
        text = quality_warning(int(self.cmb_size.currentData() or 0),
                               int(self.cmb_fps.currentData() or 60),
                               str(self.cmb_br.currentData() or "8M"),
                               str(self.cmb_codec.currentData() or "h264"))
        self.warn.setText(("注意：" + text) if text else "")

    def _ok(self) -> None:
        self.applied.emit(self.preset.currentText(), int(self.cmb_size.currentData() or 0),
                          int(self.cmb_fps.currentData() or 60),
                          str(self.cmb_br.currentData() or "8M"),
                          str(self.cmb_codec.currentData() or "h264"),
                          int(self.cmb_orient.currentData() or 0))
        self.accept()


class Ghost(QtWidgets.QWidget):
    """拖动时的落点半透明预览框。"""

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

    def paintEvent(self, event):  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        painter.setBrush(QtGui.QColor(15, 118, 110, 55))
        painter.setPen(QtGui.QPen(QtGui.QColor("#0f766e"), 2))
        painter.drawRoundedRect(rect, 8, 8)
        painter.end()


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        win32dock.ensure_dpi_awareness()
        self.cfg = config.load()
        self._theme_mode = self.cfg.get("theme", "system")
        self.pro = lic.is_pro()
        self.trial = lic.trial_state()
        self.sessions: dict[str, dict] = {}
        # 扫描到但还没连上的地址（含需要配对的无线调试端口），user 点一下就能连
        self._discovered: dict[str, dict] = {}
        self.dock: win32dock.AppBarDock | None = None
        self.docked_serial = ""
        self._active_serial = ""
        self._prefer_serial = ""      # 下一次刷新要优先选中的设备（刚连上的那台）
        self._fill = False
        self._tasks: list[Task] = []
        self._reconnect_count: dict[str, int] = {}
        self._quitting = False

        self._monitor = (0, 0, 1920, 1080)
        self._edge = "window"
        self._mirror_w = 0
        self._mirror_rect = None
        self._bar_rect = None
        self._grip_rect = None
        self._overlay_on = False
        self._desktop_saved: dict[str, dict] = {}
        self._dock_host = 0
        self._freeze: QtWidgets.QLabel | None = None
        self._freeze_timer: QtCore.QTimer | None = None
        self._live_timer: QtCore.QTimer | None = None
        self._pending_live: dict[str, bool] = {}
        self._bar: ControlBar | None = None
        self._grip: DragHandle | None = None
        self._rz: dict[str, DragHandle] = {}
        self._rz_mode = ""
        self._rs: dict | None = None
        self._fs = False
        self._fs_prev = None
        self._fs_side = "left"
        self._ghost: Ghost | None = None
        self._drag: dict | None = None

        self.bridge = SignalBridge()
        self.bridge.line.connect(self.append_log)
        self.bridge.exited.connect(self.on_session_exited)
        self.bridge.icon.connect(self._on_icon_ready)

        self.setWindowTitle(f"手机投屏到电脑 v{version.__version__}")
        self.resize(620, 560)
        self.setMinimumSize(560, 520)
        self.setAcceptDrops(True)
        self._build_ui()
        self._load_cfg_into_ui()
        hint_h = max(440, min(820, self.sizeHint().height()))
        self.resize(620, hint_h)
        self._build_tray()
        self._apply_style()
        self._wire_live()      # 配置装载完再挂，免得启动时误触发重启

        self.hotkeys = hotkeys.HotkeyFilter(self._on_hotkey)
        failed = self.hotkeys.register_all()
        if failed:
            self.append_log("快捷键被占用: " + "、".join(failed))
        self.hotkeys.install(QtWidgets.QApplication.instance())

        self._kill_stale_scrcpy()
        if self.pro:
            self.append_log("完整功能已开通。")
        elif self.trial.get("expired"):
            self.append_log("试用已结束：当前为基础档（1080p 以内、20M、H.264）。")
        else:
            self.append_log(f"试用中，还剩 {self.trial['days_left']:.1f} 天。")

        self._dock_timer = QtCore.QTimer(self)
        self._dock_timer.setInterval(2000)
        self._dock_timer.timeout.connect(self._keep_docked)
        self._dock_timer.start()
        self._strip_timer = QtCore.QTimer(self)
        self._strip_timer.setInterval(300)
        self._strip_timer.timeout.connect(self._keep_strips)
        self._strip_timer.start()
        self._fs_timer = QtCore.QTimer(self)
        self._fs_timer.setInterval(180)
        self._fs_timer.timeout.connect(self._fs_watch)
        self._fs_timer.start()
        self._guard_miss = 0
        self._guard_busy = False
        self._guard_until = 0.0
        self._guard_timer = QtCore.QTimer(self)
        self._guard_timer.setInterval(3000)
        self._guard_timer.timeout.connect(self._guard_virtual)
        self._guard_timer.start()

        QtCore.QTimer.singleShot(250, self.refresh_devices)

    # ============================================================ 界面
    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QVBoxLayout(central)
        root.setContentsMargins(8, 6, 8, 6)
        root.setSpacing(4)

        head = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel(f"手机投屏到电脑  v{version.__version__}")
        title.setObjectName("h1")
        head.addWidget(title)
        head.addStretch(1)
        self.btn_pro = QtWidgets.QPushButton()
        self.btn_pro.setObjectName("primary")
        self.btn_pro.clicked.connect(self.show_reward)
        head.addWidget(self.btn_pro)
        self.btn_about = QtWidgets.QPushButton("关于")
        self.btn_about.setFixedWidth(60)
        self.btn_about.clicked.connect(self.show_about)
        head.addWidget(self.btn_about)
        root.addLayout(head)
        self._refresh_pro()

        self.tabs = QtWidgets.QTabWidget()
        self.tabs.addTab(self._tab_device(), "设备")
        self.tabs.addTab(self._tab_mode(), "模式")
        self.tabs.addTab(self._tab_quality(), "画质")
        self.tabs.addTab(self._tab_tools(), "工具")
        root.addWidget(self.tabs)

        # 让窗口高度贴合最高的那一页，去掉标签页下方的大片空白
        max_h = 0
        for i in range(self.tabs.count()):
            max_h = max(max_h, self.tabs.widget(i).sizeHint().height())
        self.tabs.setMinimumHeight(max_h + 8)
        self.tabs.setMaximumHeight(max_h + 8)
        self.tabs.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                                QtWidgets.QSizePolicy.Fixed)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self.btn_start = QtWidgets.QPushButton("开始投屏")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self.start_mirror)
        self.btn_switch = QtWidgets.QPushButton("切换模式")
        self.btn_switch.clicked.connect(self.switch_mode)
        self.btn_stop = QtWidgets.QPushButton("停止当前")
        self.btn_stop.clicked.connect(lambda: self.stop_serial(self.current_serial()))
        self.btn_stop_all = QtWidgets.QPushButton("全部停止")
        self.btn_stop_all.clicked.connect(self.stop_all)
        for b in (self.btn_start, self.btn_switch, self.btn_stop, self.btn_stop_all):
            row.addWidget(b)
        root.addLayout(row)

        self.log_view = QtWidgets.QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(46)
        self.log_view.setMaximumHeight(58)
        self.log_view.setPlaceholderText("运行日志")
        root.addWidget(self.log_view)
        self.btn_switch.setEnabled(False)
        self.btn_stop.setEnabled(False)
        self.btn_stop_all.setEnabled(False)

    def _wire_live(self) -> None:
        """设置项一改就生效，不用手动断开再投。"""
        for w, name in ((self.size_combo, "分辨率"), (self.fps_combo, "帧率"),
                        (self.bitrate_combo, "码率"), (self.codec_combo, "编码器"),
                        (self.orient_combo, "方向"), (self.audio_combo, "声音"),
                        (self.control_combo, "控制方式"), (self.camera_combo, "摄像头方向"),
                        (self.mode_combo, "投屏模式")):
            w.currentIndexChanged.connect(lambda _i=0, n=name: self._live_apply(n))
        for w in (self.size_combo, self.fps_combo, self.bitrate_combo, self.codec_combo):
            w.currentIndexChanged.connect(self._update_quality_warn)
        self._update_quality_warn()
        for w, name in ((self.chk_awake, "保持唤醒"), (self.chk_screenoff, "投屏熄屏"),
                        (self.chk_touches, "显示触摸点"), (self.chk_record, "录屏")):
            w.toggled.connect(lambda _c=False, n=name: self._live_apply(n))
        self.app_edit.editingFinished.connect(lambda: self._live_apply("启动应用"))
        self.width_combo.currentIndexChanged.connect(lambda _i=0: self._relayout_now("画面宽度"))
        self.start_edge.currentIndexChanged.connect(lambda _i=0: self._relayout_now("贴靠位置"))
        self.chk_top.toggled.connect(self._apply_topmost_now)
        self.chk_bar.toggled.connect(self._apply_bar_visible)

    def _apply_bar_visible(self, _checked: bool = False) -> None:
        """按键条开关：当场显示 / 隐藏，不重启画面。"""
        self._save_cfg()
        on = self.chk_bar.isChecked() and bool(self.sessions)
        self._show_bars(on)
        self.append_log("侧边按键条：" + ("已显示" if on else "已隐藏"))

    def _tab_device(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        gb = QtWidgets.QGroupBox("设备")
        gl = QtWidgets.QVBoxLayout(gb)
        gl.setContentsMargins(8, 6, 8, 6)
        gl.setSpacing(3)
        row = QtWidgets.QHBoxLayout()
        self.device_combo = QtWidgets.QComboBox()
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        self.btn_refresh = QtWidgets.QPushButton("刷新")
        self.btn_refresh.setFixedWidth(56)
        self.btn_refresh.clicked.connect(self.refresh_devices)
        self.btn_history = QtWidgets.QPushButton("历史")
        self.btn_history.setFixedWidth(56)
        self.btn_history.setToolTip("最近连过的设备")
        self.btn_history.clicked.connect(self.show_history)
        row.addWidget(self.device_combo, 1)
        row.addWidget(self.btn_refresh)
        row.addWidget(self.btn_history)
        gl.addLayout(row)
        self.device_hint = QtWidgets.QLabel("正在读取设备…")
        self.device_hint.setObjectName("hint")
        self.device_hint.setWordWrap(True)
        gl.addWidget(self.device_hint)
        lay.addWidget(gb)

        gb2 = QtWidgets.QGroupBox("无线连接")
        grid = QtWidgets.QGridLayout(gb2)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setSpacing(4)
        self.host_edit = QtWidgets.QLineEdit()
        self.host_edit.setPlaceholderText("手机 IP，例如 192.168.1.23")
        self.port_spin = QtWidgets.QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(5555)
        self.btn_conn = QtWidgets.QPushButton("连接")
        self.btn_conn.setFixedWidth(56)
        self.btn_conn.clicked.connect(self.connect_wireless)
        grid.addWidget(QtWidgets.QLabel("地址"), 0, 0)
        grid.addWidget(self.host_edit, 0, 1, 1, 2)
        grid.addWidget(QtWidgets.QLabel("端口"), 0, 3)
        grid.addWidget(self.port_spin, 0, 4)
        grid.addWidget(self.btn_conn, 0, 5)

        self.pair_addr = QtWidgets.QLineEdit()
        self.pair_addr.setPlaceholderText("配对地址 ip:端口")
        self.pair_code = QtWidgets.QLineEdit()
        self.pair_code.setPlaceholderText("6 位配对码")
        self.pair_code.setMaxLength(10)
        self.btn_pair = QtWidgets.QPushButton("配对")
        self.btn_pair.setFixedWidth(56)
        self.btn_pair.clicked.connect(self.do_pair)
        grid.addWidget(QtWidgets.QLabel("配对"), 1, 0)
        grid.addWidget(self.pair_addr, 1, 1, 1, 2)
        grid.addWidget(self.pair_code, 1, 3)
        grid.addWidget(self.btn_pair, 1, 5)

        row2 = QtWidgets.QHBoxLayout()
        self.btn_scan = QtWidgets.QPushButton("扫描局域网")
        self.btn_scan.clicked.connect(self.scan_mdns)
        self.btn_to_wifi = QtWidgets.QPushButton("USB 转无线")
        self.btn_to_wifi.clicked.connect(self.usb_to_wireless)
        self.btn_disc = QtWidgets.QPushButton("断开无线")
        self.btn_disc.clicked.connect(self.disconnect_wireless)
        for b in (self.btn_scan, self.btn_to_wifi, self.btn_disc):
            row2.addWidget(b)
        grid.addLayout(row2, 2, 0, 1, 6)

        self.chk_autostart = QtWidgets.QCheckBox("开机自动启动")
        self.chk_autostart.toggled.connect(self._on_autostart)
        grid.addWidget(self.chk_autostart, 3, 0, 1, 3)
        self.wifi_hint = QtWidgets.QLabel("USB 直连时无需填 IP；无线请先“USB 转无线”或扫描")
        self.wifi_hint.setObjectName("hint")
        grid.addWidget(self.wifi_hint, 3, 3, 1, 3)
        lay.addWidget(gb2)
        return page

    def _tab_mode(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        gb = QtWidgets.QGroupBox("画面")
        form = QtWidgets.QGridLayout(gb)
        form.setContentsMargins(8, 6, 8, 6)
        form.setSpacing(4)
        self.mode_combo = QtWidgets.QComboBox()
        self.mode_combo.addItem("自动识别", "auto")
        self.mode_combo.addItem("手机镜像", "mirror")
        self.mode_combo.addItem("平板横屏", "tablet")
        self.mode_combo.addItem("机顶盒/电视", "tv")
        self.mode_combo.addItem("应用副屏（虚拟屏）", "virtual")
        self.mode_combo.addItem("桌面模式（虚拟屏）", "desktop")
        self.mode_combo.addItem("镜像外接屏（电脑模式）", "display")
        self.mode_combo.addItem("摄像头当画面", "camera")
        self.mode_combo.addItem("OTG 仅键鼠控制", "otg")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        form.addWidget(QtWidgets.QLabel("模式"), 0, 0)
        form.addWidget(self.mode_combo, 0, 1, 1, 3)

        self.app_edit = QtWidgets.QLineEdit()
        self.app_edit.setPlaceholderText("副屏里启动的应用包名，默认 设置")
        form.addWidget(QtWidgets.QLabel("启动应用"), 1, 0)
        form.addWidget(self.app_edit, 1, 1, 1, 3)
        self.app_hint = QtWidgets.QLabel(
            "副屏必须跑一个应用才有画面（系统桌面和微信不支持，会黑屏）；默认用「设置」，"
            "可换成 cn.wps.moffice_eng、cn.nr19.mbrowser 等。")
        self.app_hint.setObjectName("hint")
        self.app_hint.setWordWrap(True)
        form.addWidget(self.app_hint, 2, 0, 1, 4)

        form.addWidget(QtWidgets.QLabel("控制"), 3, 0)
        self.control_combo = QtWidgets.QComboBox()
        self.control_combo.addItem("鼠标 + 键盘", "sdk")
        self.control_combo.addItem("硬件键鼠（uhid）", "uhid")
        self.control_combo.addItem("只看不控", "none")
        form.addWidget(self.control_combo, 3, 1)
        form.addWidget(QtWidgets.QLabel("音频"), 3, 2)
        self.audio_combo = QtWidgets.QComboBox()
        self.audio_combo.addItem("关闭（最流畅）", False)
        self.audio_combo.addItem("转发声音", True)
        self.audio_combo.setCurrentIndex(1)   # 默认转发声音
        form.addWidget(self.audio_combo, 3, 3)

        self.camera_combo = QtWidgets.QComboBox()
        self.camera_combo.addItem("后置摄像头", "back")
        self.camera_combo.addItem("前置摄像头", "front")
        form.addWidget(QtWidgets.QLabel("摄像头"), 4, 0)
        form.addWidget(self.camera_combo, 4, 1, 1, 3)
        self.camera_combo.setEnabled(False)
        lay.addWidget(gb)

        gb2 = QtWidgets.QGroupBox("贴靠")
        dl = QtWidgets.QGridLayout(gb2)
        dl.setContentsMargins(8, 6, 8, 6)
        dl.setSpacing(4)
        self.width_combo = QtWidgets.QComboBox()
        for text, key in WIDTH_ITEMS:
            self.width_combo.addItem(text, key)
        dl.addWidget(QtWidgets.QLabel("画面宽度"), 0, 0)
        dl.addWidget(self.width_combo, 0, 1, 1, 3)

        self.start_edge = QtWidgets.QComboBox()
        self.start_edge.addItem("右侧吸附", "right")
        self.start_edge.addItem("左侧吸附", "left")
        self.start_edge.addItem("窗口", "window")
        dl.addWidget(QtWidgets.QLabel("开始时"), 1, 0)
        dl.addWidget(self.start_edge, 1, 1, 1, 3)

        self.chk_bar = QtWidgets.QCheckBox("显示侧边按键条")
        self.chk_bar.setChecked(True)
        self.chk_top = QtWidgets.QCheckBox("画面永远置顶")
        self.chk_top.setToolTip("勾上才盖住其他窗口；默认不勾，点哪个窗口哪个到前面")
        self.chk_top.setChecked(False)
        dl.addWidget(self.chk_bar, 2, 0, 1, 2)
        dl.addWidget(self.chk_top, 2, 2, 1, 2)

        self.theme_combo = QtWidgets.QComboBox()
        self.theme_combo.addItem("界面配色：跟随系统", "system")
        self.theme_combo.addItem("界面配色：深色", "dark")
        self.theme_combo.addItem("界面配色：浅色", "light")
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        dl.addWidget(self.theme_combo, 3, 0, 1, 4)
        lay.addWidget(gb2)

        hint = QtWidgets.QLabel(
            "快捷键：P 手机镜像 · L/R 吸附 · 0 窗口 · S 停止 · D 副屏")
        hint.setObjectName("hint")
        dl.addWidget(hint, 4, 0, 1, 4)
        return page

    def _tab_quality(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        gb = QtWidgets.QGroupBox("画质")
        ql = QtWidgets.QGridLayout(gb)
        ql.setContentsMargins(8, 6, 8, 6)
        ql.setSpacing(4)
        self.preset_combo = QtWidgets.QComboBox()
        for name in PRESETS:
            self.preset_combo.addItem(name)
        self.preset_combo.currentIndexChanged.connect(self.on_preset_changed)
        ql.addWidget(QtWidgets.QLabel("预设"), 0, 0)
        ql.addWidget(self.preset_combo, 0, 1, 1, 3)

        self.size_combo = QtWidgets.QComboBox()
        for text, value in SIZE_ITEMS:
            self.size_combo.addItem(text, value)
        self.fps_combo = QtWidgets.QComboBox()
        for fps in FPS_ITEMS:
            self.fps_combo.addItem(str(fps), fps)
        self.bitrate_combo = QtWidgets.QComboBox()
        for br in BITRATES:
            self.bitrate_combo.addItem(br, br)
        ql.addWidget(QtWidgets.QLabel("分辨率"), 1, 0)
        ql.addWidget(self.size_combo, 1, 1)
        ql.addWidget(QtWidgets.QLabel("帧率"), 1, 2)
        ql.addWidget(self.fps_combo, 1, 3)
        ql.addWidget(QtWidgets.QLabel("码率"), 2, 0)
        ql.addWidget(self.bitrate_combo, 2, 1)

        self.codec_combo = QtWidgets.QComboBox()
        for text, value in CODECS:
            self.codec_combo.addItem(text, value)
        ql.addWidget(QtWidgets.QLabel("编码器"), 2, 2)
        ql.addWidget(self.codec_combo, 2, 3)

        self.orient_combo = QtWidgets.QComboBox()
        for text, value in ORIENTS:
            self.orient_combo.addItem(text, value)
        ql.addWidget(QtWidgets.QLabel("方向"), 3, 0)
        ql.addWidget(self.orient_combo, 3, 1)

        self.quality_warn = QtWidgets.QLabel()
        self.quality_warn.setObjectName("hint")
        self.quality_warn.setWordWrap(True)
        ql.addWidget(self.quality_warn, 4, 0, 1, 4)
        lay.addWidget(gb)

        gb2 = QtWidgets.QGroupBox("行为")
        ol = QtWidgets.QGridLayout(gb2)
        ol.setContentsMargins(8, 6, 8, 6)
        ol.setSpacing(3)
        self.chk_awake = QtWidgets.QCheckBox("保持手机唤醒")
        self.chk_screenoff = QtWidgets.QCheckBox("投屏时关闭手机屏幕")
        self.chk_reconnect = QtWidgets.QCheckBox("断线自动重连")
        self.chk_record = QtWidgets.QCheckBox("同时录屏到 MP4")
        self.chk_record.toggled.connect(self._on_record_toggled)
        self.chk_touches = QtWidgets.QCheckBox("画面显示触摸点")
        ol.addWidget(self.chk_awake, 0, 0)
        ol.addWidget(self.chk_screenoff, 0, 1)
        ol.addWidget(self.chk_reconnect, 1, 0)
        ol.addWidget(self.chk_record, 1, 1)
        ol.addWidget(self.chk_touches, 2, 0, 1, 2)
        lay.addWidget(gb2)
        return page

    def _tab_tools(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)

        gb = QtWidgets.QGroupBox("文件与应用")
        gl = QtWidgets.QGridLayout(gb)
        gl.setContentsMargins(8, 6, 8, 6)
        gl.setSpacing(4)

        # 这一页自己的设备下拉框：装 APK、推/取文件、列应用都按这里选的设备走，
        # 不用先去「设备」页选。
        self.tool_combo = QtWidgets.QComboBox()
        self.tool_combo.setToolTip("选择要对哪台设备操作")
        self.tool_combo.currentIndexChanged.connect(self._on_tool_device_changed)
        self.btn_tool_refresh = QtWidgets.QPushButton("刷新")
        self.btn_tool_refresh.setFixedWidth(56)
        self.btn_tool_refresh.clicked.connect(self.refresh_devices)
        gl.addWidget(QtWidgets.QLabel("设备"), 0, 0)
        gl.addWidget(self.tool_combo, 0, 1, 1, 2)
        gl.addWidget(self.btn_tool_refresh, 0, 3)

        self.btn_apk = QtWidgets.QPushButton("安装 APK")
        self.btn_apk.setToolTip("选 APK 装到手机；也可以直接把 apk 拖进本窗口")
        self.btn_apk.clicked.connect(self.install_apk_dialog)
        self.btn_push = QtWidgets.QPushButton("推文件到手机")
        self.btn_push.clicked.connect(self.push_file_dialog)
        self.btn_pull = QtWidgets.QPushButton("从手机取文件")
        self.btn_pull.clicked.connect(self.pull_file_dialog)
        gl.addWidget(self.btn_apk, 1, 0)
        gl.addWidget(self.btn_push, 1, 1)
        gl.addWidget(self.btn_pull, 1, 2)

        self.pkg_combo = QtWidgets.QComboBox()
        self.pkg_combo.setEditable(True)
        self.pkg_combo.setPlaceholderText("选应用或直接输包名")
        self.btn_pkg_refresh = QtWidgets.QPushButton("列出应用")
        self.btn_pkg_refresh.setFixedWidth(76)
        self.btn_pkg_refresh.clicked.connect(self.refresh_packages)
        gl.addWidget(QtWidgets.QLabel("应用"), 2, 0)
        gl.addWidget(self.pkg_combo, 2, 1, 1, 2)
        gl.addWidget(self.btn_pkg_refresh, 2, 3)

        row = QtWidgets.QHBoxLayout()
        self.btn_app_start = QtWidgets.QPushButton("启动")
        self.btn_app_start.clicked.connect(lambda: self.pkg_action("start"))
        self.btn_app_stop = QtWidgets.QPushButton("强停")
        self.btn_app_stop.clicked.connect(lambda: self.pkg_action("stop"))
        self.btn_app_un = QtWidgets.QPushButton("卸载")
        self.btn_app_un.clicked.connect(lambda: self.pkg_action("uninstall"))
        for b in (self.btn_app_start, self.btn_app_stop, self.btn_app_un):
            row.addWidget(b)
        gl.addLayout(row, 3, 0, 1, 4)
        lay.addWidget(gb)

        gb2 = QtWidgets.QGroupBox("快捷操作")
        hl = QtWidgets.QGridLayout(gb2)
        hl.setContentsMargins(8, 6, 8, 6)
        hl.setSpacing(4)
        self.btn_shot = QtWidgets.QPushButton("截图到电脑")
        self.btn_shot.clicked.connect(self.take_screenshot)
        self.btn_power = QtWidgets.QPushButton("电源键")
        self.btn_power.clicked.connect(lambda: self.device_key("KEYCODE_POWER"))
        self.btn_wake = QtWidgets.QPushButton("亮屏")
        self.btn_wake.clicked.connect(lambda: self.device_key("KEYCODE_WAKEUP"))
        self.btn_sleep = QtWidgets.QPushButton("息屏")
        self.btn_sleep.clicked.connect(lambda: self.device_key("KEYCODE_SLEEP"))
        self.btn_rot = QtWidgets.QPushButton("旋转")
        self.btn_rot.clicked.connect(self.rotate_now)
        self.btn_volup = QtWidgets.QPushButton("音量+")
        self.btn_volup.clicked.connect(lambda: self.device_key("KEYCODE_VOLUME_UP"))
        self.btn_voldn = QtWidgets.QPushButton("音量-")
        self.btn_voldn.clicked.connect(lambda: self.device_key("KEYCODE_VOLUME_DOWN"))
        self.btn_clip = QtWidgets.QPushButton("剪贴板到手机")
        self.btn_clip.clicked.connect(self.send_clipboard)
        for i, b in enumerate((self.btn_shot, self.btn_power, self.btn_wake, self.btn_sleep)):
            hl.addWidget(b, 0, i)
        for i, b in enumerate((self.btn_rot, self.btn_volup, self.btn_voldn, self.btn_clip)):
            hl.addWidget(b, 1, i)
        lay.addWidget(gb2)

        self.tool_hint = QtWidgets.QLabel("提示：APK 可直接拖到窗口上安装；截图存到「截图」目录，录屏存到「rec」目录")
        self.tool_hint.setObjectName("hint")
        self.tool_hint.setWordWrap(True)
        lay.addWidget(self.tool_hint)
        self._sync_tool_combo()
        return page

    # ============================================================ 工具动作
    def _on_tool_device_changed(self, _index: int = 0) -> None:
        """工具页选了哪台，主设备下拉框也跟着切过去，避免两处不一致。"""
        serial = self.tool_combo.currentData() or ""
        if not serial:
            return
        idx = self.device_combo.findData(serial)
        if idx >= 0 and idx != self.device_combo.currentIndex():
            self.device_combo.setCurrentIndex(idx)

    def _sync_tool_combo(self) -> None:
        """把主下拉框里的设备复制一份到工具页的下拉框。"""
        combo = getattr(self, "tool_combo", None)
        if combo is None:
            return
        cur = combo.currentData() or self.current_serial()
        combo.blockSignals(True)
        combo.clear()
        for i in range(self.device_combo.count()):
            combo.addItem(self.device_combo.itemText(i), self.device_combo.itemData(i))
        if cur:
            idx = combo.findData(cur)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def _tool_serial(self, need_device: bool = True) -> str:
        combo = getattr(self, "tool_combo", None)
        serial = (combo.currentData() if combo is not None else "") or self._target_serial()
        if need_device and not serial:
            self.append_log("没有选设备：先在「设备」页或本页的设备下拉框里选一台，再点刷新。")
            try:
                self.tool_hint.setText("还没有设备：先点本页右上角「刷新」，再在设备下拉框里选一台。")
            except Exception:
                pass
        return serial

    def install_apk_dialog(self, path: str = "") -> None:
        if not self._need_pro("安装应用到设备"):
            return
        serial = self._tool_serial()
        if not serial:
            return
        if not path:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "选 APK", "", "安卓安装包 (*.apk);;所有文件 (*)")
        if not path:
            return
        self.append_log(f"正在安装 {Path(path).name} …")

        def work():
            adbkit.ensure_device(serial)
            return adbkit.install_apk(serial, Path(path))

        self._run(work,
                  lambda res: self.append_log(
                      ("安装成功：" if res[0] else "安装失败：") + Path(path).name + "  " + res[1]))

    def push_file_dialog(self) -> None:
        if not self._need_pro("推文件到设备"):
            return
        serial = self._tool_serial()
        if not serial:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选要推到手机的文件")
        if not path:
            return

        def work():
            adbkit.ensure_device(serial)
            return adbkit.push_file(serial, Path(path),
                                    self.cfg.get("remote_dir", "/sdcard/Download/"))

        self._run(work,
                  lambda res: self.append_log(("已推送：" if res[0] else "推送失败：") + res[1]))

    def pull_file_dialog(self) -> None:
        if not self._need_pro("从设备取文件"):
            return
        serial = self._tool_serial()
        if not serial:
            return
        remote, ok = QtWidgets.QInputDialog.getText(
            self, "从手机取文件", "手机上的路径，例如 /sdcard/DCIM/Camera/xxx.jpg")
        if not ok or not remote.strip():
            return
        dest = adbkit.app_root() / "取回的文件"

        def work():
            adbkit.ensure_device(serial)
            return adbkit.pull_file(serial, remote.strip(), dest)

        self._run(work,
                  lambda res: self.append_log(("已取回：" if res[0] else "取回失败：") + res[1]))

    def refresh_packages(self) -> None:
        if not self._need_pro("应用管理"):
            return
        serial = self._tool_serial()
        if not serial:
            return
        self.btn_pkg_refresh.setEnabled(False)
        self.append_log("正在读应用列表…")

        def work():
            adbkit.ensure_device(serial)
            pkgs = adbkit.list_packages(serial)
            rows = []
            for p in pkgs:
                rows.append((apps.describe(p), p))
            rows.sort(key=lambda r: r[0])
            return rows

        def done(rows):
            self.btn_pkg_refresh.setEnabled(True)
            self.pkg_combo.clear()
            for label, p in rows:
                self.pkg_combo.addItem(label, p)
                self.pkg_combo.setItemIcon(
                    self.pkg_combo.count() - 1,
                    self._badge_icon(label.split("    ")[0], p))
            self.append_log(f"共 {len(rows)} 个第三方应用")

        self._run(work, done)

    def _on_icon_ready(self, pkg: str, path: str) -> None:
        return

    def _badge_icon(self, name: str, pkg: str) -> QtGui.QIcon:
        colors = ["#0f766e", "#2563eb", "#b45309", "#7c3aed", "#be123c",
                  "#0369a1", "#4d7c0f", "#a16207"]
        color = colors[sum(ord(c) for c in pkg) % len(colors)]
        pm = QtGui.QPixmap(44, 44)
        pm.fill(Qt.transparent)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QtGui.QColor(color))
        p.drawRoundedRect(0, 0, 44, 44, 10, 10)
        p.setPen(QtGui.QColor("#ffffff"))
        f = p.font()
        f.setPixelSize(22)
        f.setBold(True)
        p.setFont(f)
        p.drawText(pm.rect(), Qt.AlignCenter, (name or pkg)[:1])
        p.end()
        return QtGui.QIcon(pm.scaled(22, 22, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _pkg_name(self) -> str:
        txt = self.pkg_combo.currentText().strip()
        data = self.pkg_combo.currentData()
        return str(data) if data and txt == self.pkg_combo.currentText() else txt

    def pkg_action(self, action: str) -> None:
        if not self._need_pro("应用管理"):
            return
        serial = self._tool_serial()
        pkg = self._pkg_name()
        if not serial or not pkg:
            return
        fn = {"start": adbkit.start_pkg, "stop": adbkit.force_stop,
              "uninstall": adbkit.uninstall_pkg}[action]

        def work():
            adbkit.ensure_device(serial)
            return fn(serial, pkg)

        self._run(work,
                  lambda res: self.append_log(f"{pkg} → {action}：" + (res[1] or str(res[0]))))

    def device_key(self, code: str) -> None:
        serial = self._tool_serial()
        if serial:
            self._run(lambda: adbkit.key_event(serial, code),
                      lambda res: self.append_log(f"{code}：{res[1] or 'ok'}"))

    def rotate_now(self) -> None:
        serial = self._tool_serial()
        if serial:
            self._run(lambda: adbkit.rotate_screen(serial),
                      lambda res: self.append_log("旋转：" + (res[1] or "ok")))

    def take_screenshot(self) -> None:
        serial = self._tool_serial()
        if not serial:
            return
        dest = adbkit.app_root() / "截图" / (time.strftime("%Y%m%d-%H%M%S") + ".png")
        self._run(lambda: adbkit.screenshot(serial, dest),
                  lambda res: self.append_log("截图已保存：" + res[1] if res[0] else "截图失败"))

    def send_clipboard(self) -> None:
        serial = self._tool_serial()
        if not serial:
            return
        cb = QtWidgets.QApplication.clipboard()
        text = cb.text()
        if not text.strip():
            self.append_log("电脑剪贴板是空的")
            return
        self._run(lambda: adbkit.clipboard_set(serial, text),
                  lambda res: self.append_log(res[1] or "已发送"))

    def dropEvent(self, event) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            p = url.toLocalFile()
            if p.lower().endswith(".apk"):
                self.install_apk_dialog(p)
                event.acceptProposedAction()
                return
            if Path(p).is_file():
                if not self._need_pro("拖拽推文件"):
                    return
                serial = self._tool_serial()
                if serial:
                    self._run(lambda: adbkit.push_file(serial, Path(p)),
                              lambda res: self.append_log(("已推送：" if res[0] else "推送失败：") + res[1]))
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def _on_autostart(self, checked: bool) -> None:
        try:
            import winreg
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows\CurrentVersion\Run",
                                 0, winreg.KEY_SET_VALUE)
            if checked:
                winreg.SetValueEx(key, "PhoneMirror", 0, winreg.REG_SZ,
                                  f'"{sys.executable}"')
            else:
                try:
                    winreg.DeleteValue(key, "PhoneMirror")
                except FileNotFoundError:
                    pass
            winreg.CloseKey(key)
            self.append_log("开机自启：" + ("已开启" if checked else "已关闭"))
        except Exception as exc:  # noqa: BLE001
            self.append_log(f"开机自启设置失败：{exc}")

    def show_history(self) -> None:
        hist = self.cfg.get("history", [])
        if not hist:
            QtWidgets.QMessageBox.information(self, "连接历史", "还没有连过的设备。")
            return
        items = [f"{h['label']}  ({h['serial']})" for h in hist]
        item, ok = QtWidgets.QInputDialog.getItem(self, "连接历史", "选一个重新连接：",
                                                  items, 0, False)
        if not ok:
            return
        serial = hist[items.index(item)]["serial"]
        if ":" in serial:
            host, port = serial.rsplit(":", 1)
            self.host_edit.setText(host)
            self.port_spin.setValue(int(port) if port.isdigit() else 5555)
            self.connect_wireless()
        else:
            QtWidgets.QMessageBox.information(self, "连接历史",
                                              "这台是 USB 设备，插上线后在「刷新」里选它即可。")

    def _remember_device(self, serial: str) -> None:
        label = serial
        idx = self.device_combo.findData(serial)
        if idx >= 0:
            label = self.device_combo.itemText(idx)
        hist = [h for h in self.cfg.get("history", []) if h.get("serial") != serial]
        hist.insert(0, {"serial": serial, "label": label})
        self.cfg["history"] = hist[:8]

    # ============================================================ 授权 / 支持页
    def _refresh_pro(self) -> None:
        if getattr(self, "btn_pro", None) is None:
            return
        if self.pro:
            self.btn_pro.setText("已开通 · 支持页")
            self.btn_pro.setEnabled(True)
        elif self.trial.get("expired"):
            self.btn_pro.setText("完整功能")
        else:
            self.btn_pro.setText(f"试用中 剩 {self.trial['days_left']:.1f} 天")

    def _need_pro(self, what: str = "") -> bool:
        """未注册时统一提示：请输入注册码，注册后使用此功能。点确定直接打开支持页。"""
        if self.pro:
            return True
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("需要注册")
        box.setIcon(QtWidgets.QMessageBox.Information)
        box.setText("请输入注册码，注册后使用此功能。")
        if what:
            box.setInformativeText(f"「{what}」需要注册后才能使用。")
        btn_ok = box.addButton("确定", QtWidgets.QMessageBox.AcceptRole)
        box.addButton("取消", QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(btn_ok)
        box.exec()
        if box.clickedButton() is btn_ok:
            self.show_reward()
        return False

    def _asset_pixmap(self, names: tuple[str, ...]) -> QtGui.QPixmap:
        roots = [adbkit.app_root(), Path(getattr(sys, "_MEIPASS", "") or ".")]
        for name in names:
            for root in roots:
                cand = root / "assets" / name
                if cand.exists():
                    pm = QtGui.QPixmap(str(cand))
                    if not pm.isNull():
                        return pm
        return QtGui.QPixmap()

    def _reward_pixmap(self) -> QtGui.QPixmap:
        return self._asset_pixmap(("reward.png", "reward.jpg"))

    def _wechat_pixmap(self) -> QtGui.QPixmap:
        return self._asset_pixmap(("wechat.png", "wechat.jpg"))

    def _qr_block(self, pm: QtGui.QPixmap, caption: str, size: int = 200) -> QtWidgets.QWidget:
        box = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        if pm.isNull():
            lab = QtWidgets.QLabel("二维码图片缺失")
            lab.setAlignment(Qt.AlignCenter)
            lab.setFixedSize(size, size)
            lab.setObjectName("hint")
        else:
            lab = QtWidgets.QLabel()
            lab.setAlignment(Qt.AlignCenter)
            lab.setPixmap(pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        v.addWidget(lab, 0, Qt.AlignHCenter)
        cap = QtWidgets.QLabel(caption)
        cap.setAlignment(Qt.AlignCenter)
        cap.setObjectName("hint")
        v.addWidget(cap)
        return box

    def show_reward(self) -> None:
        self.pro = lic.is_pro()
        self.trial = lic.trial_state()
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("支持作者")
        dlg.setMinimumWidth(500)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(8)

        ttl = QtWidgets.QLabel("<h3>支持作者 · 完整功能</h3>")
        lay.addWidget(ttl)

        if self.pro:
            status = "完整功能已开通，感谢支持。"
        elif self.trial.get("expired"):
            status = ("当前为基础档：手机镜像、1080p 以内、20M 码率、H.264。"
                      "下面扫码支持作者后获取开通码。")
        else:
            status = (f"试用中，还剩 {self.trial['days_left']:.1f} 天；"
                      "到期后回落基础档。下面扫码支持作者可获取开通码。")
        lab_status = QtWidgets.QLabel(status)
        lab_status.setObjectName("hint")
        lab_status.setWordWrap(True)
        lay.addWidget(lab_status)

        qr_row = QtWidgets.QHBoxLayout()
        qr_row.setSpacing(18)
        qr_row.addStretch(1)
        qr_row.addWidget(self._qr_block(self._reward_pixmap(), "① 扫码支持 20 元"))
        qr_row.addWidget(self._qr_block(self._wechat_pixmap(), "② 加作者微信"))
        qr_row.addStretch(1)
        lay.addLayout(qr_row)

        guide = QtWidgets.QLabel(
            "步骤：① 扫码支持 20 元并截图留存\n"
            "② 复制下面的机器码，加作者微信，把截图 + 机器码一起发过去\n"
            "③ 收到开通码（形如 ABCD-EFGH）后粘到输入框点激活\n"
            f"也可以用邮箱：{version.__email__}　一台电脑一个码。")
        guide.setObjectName("hint")
        guide.setWordWrap(True)
        lay.addWidget(guide)

        row1 = QtWidgets.QHBoxLayout()
        code_edit = QtWidgets.QLineEdit(lic.machine_id())
        code_edit.setReadOnly(True)
        row1.addWidget(QtWidgets.QLabel("机器码"))
        row1.addWidget(code_edit, 1)
        btn_copy = QtWidgets.QPushButton("复制")
        btn_copy.setFixedWidth(60)
        btn_copy.clicked.connect(lambda: (
            QtWidgets.QApplication.clipboard().setText(lic.machine_id()),
            self.append_log("已复制机器码")))
        row1.addWidget(btn_copy)
        lay.addLayout(row1)

        row2 = QtWidgets.QHBoxLayout()
        key_edit = QtWidgets.QLineEdit()
        key_edit.setPlaceholderText("输入开通码，例如 ABCD-2345")
        key_edit.setEnabled(not self.pro)
        row2.addWidget(QtWidgets.QLabel("开通码"))
        row2.addWidget(key_edit, 1)
        btn_act = QtWidgets.QPushButton("激活")
        btn_act.setObjectName("primary")
        btn_act.setEnabled(not self.pro)
        row2.addWidget(btn_act)
        lay.addLayout(row2)

        def do_activate() -> None:
            code = key_edit.text().strip()
            if not code:
                QtWidgets.QMessageBox.warning(dlg, "提示", "先把开通码粘进来。")
                return
            if lic.activate(code):
                self.pro = True
                self._refresh_pro()
                self._update_quality_warn()
                self.append_log("完整功能已开通")
                QtWidgets.QMessageBox.information(dlg, "成功", "完整功能已开通。")
                dlg.accept()
            else:
                QtWidgets.QMessageBox.warning(
                    dlg, "开通码不对",
                    "这个码和本机机器码对不上。复制机器码重新发给作者，确认没有漏字。")

        btn_act.clicked.connect(do_activate)

        links = QtWidgets.QLabel(
            f"<p style='margin:0'>CNB 仓库：<a href='{version.__repo_cnb__}'>"
            f"{version.__repo_cnb__}</a><br>"
            f"CNB 主页：<a href='{version.__site_cnb__}'>{version.__site_cnb__}</a><br>"
            f"GitHub 仓库：<a href='{version.__repo_github__}'>"
            f"{version.__repo_github__}</a><br>"
            f"GitHub 主页：<a href='{version.__site_github__}'>"
            f"{version.__site_github__}</a></p>")
        links.setObjectName("hint")
        links.setWordWrap(True)
        links.setTextFormat(Qt.RichText)
        links.setOpenExternalLinks(True)
        links.setTextInteractionFlags(Qt.TextBrowserInteraction)
        lay.addWidget(links)

        row3 = QtWidgets.QHBoxLayout()
        btn_mail = QtWidgets.QPushButton("复制邮箱")
        btn_mail.clicked.connect(lambda: (
            QtWidgets.QApplication.clipboard().setText(version.__email__),
            self.append_log(f"已复制邮箱：{version.__email__}")))
        btn_close = QtWidgets.QPushButton("关闭")
        btn_close.clicked.connect(dlg.reject)
        row3.addStretch(1)
        row3.addWidget(btn_mail)
        row3.addWidget(btn_close)
        lay.addLayout(row3)

        dlg.exec()

    def _lic_text(self) -> str:
        if self.pro:
            return "已开通（完整功能）"
        if self.trial.get("expired"):
            return "基础档（试用已结束）"
        return f"试用中（剩 {self.trial['days_left']:.1f} 天）"

    def show_about(self) -> None:
        try:
            scv = adbkit.scrcpy_version()
        except Exception:
            scv = "未知"
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("关于")
        dlg.setMinimumWidth(480)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(8)

        head = QtWidgets.QLabel(f"<h3>{version.__app_name__} v{version.__version__}</h3>")
        lay.addWidget(head)

        body = QtWidgets.QLabel(
            "<p>Windows 上的安卓投屏与反控工具：USB / 无线、自动识别手机/平板/机顶盒、"
            "贴靠成屏幕一部分、多设备同时投屏、最高 4K 与 H.265 / AV1 编码、"
            "APK 安装、文件互传、截图录屏。</p>"
            f"<p>内核：scrcpy（{scv}）+ adb，界面 Qt for Python。</p>"
            f"<p>作者：{version.__author__}</p>"
            "<p>"
            f"CNB 源码：<a href='{version.__repo_cnb__}'>{version.__repo_cnb__}</a><br>"
            f"CNB 主页：<a href='{version.__site_cnb__}'>{version.__site_cnb__}</a><br>"
            f"GitHub 源码：<a href='{version.__repo_github__}'>{version.__repo_github__}</a><br>"
            f"GitHub 主页：<a href='{version.__site_github__}'>{version.__site_github__}</a><br>"
            f"更新下载：<a href='{version.__releases__}'>{version.__releases__}</a><br>"
            f"联系邮箱：<a href='mailto:{version.__email__}'>{version.__email__}</a></p>"
            f"<p>当前状态：{self._lic_text()}（点右上角按钮可查看支持页）</p>"
            "<p>开源许可：本项目 MIT；scrcpy / adb 为 Apache-2.0；Qt for Python 为 LGPL v3。"
            "完整第三方声明见安装目录 THIRD_PARTY_NOTICES.md。</p>")
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        body.setOpenExternalLinks(True)
        body.setTextInteractionFlags(Qt.TextBrowserInteraction)
        lay.addWidget(body)

        row = QtWidgets.QHBoxLayout()
        btn_mail = QtWidgets.QPushButton("复制邮箱")
        btn_mail.clicked.connect(lambda: (
            QtWidgets.QApplication.clipboard().setText(version.__email__),
            self.append_log(f"已复制邮箱：{version.__email__}")))
        btn_site = QtWidgets.QPushButton("打开项目主页")
        btn_site.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl(version.__homepage__)))
        btn_new = QtWidgets.QPushButton("打开更新页")
        btn_new.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl(version.__releases__)))
        btn_ok = QtWidgets.QPushButton("关闭")
        btn_ok.setObjectName("primary")
        btn_ok.clicked.connect(dlg.accept)
        for b in (btn_mail, btn_site, btn_new):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(btn_ok)
        lay.addLayout(row)
        dlg.exec()

    def _apply_style(self) -> None:
        p = theme.palette(self._theme_mode)
        self.setStyleSheet(theme.window_qss(p))
        if self._bar is not None:
            self._bar.apply_theme(p)

    def _on_theme_changed(self, _index: int = 0) -> None:
        mode = self.theme_combo.currentData() or "system"
        self._theme_mode = mode
        self._apply_style()
        p = theme.palette(mode)
        icon = QtGui.QIcon(self._make_icon())
        self.setWindowIcon(icon)
        self.tray.setIcon(icon)
        self.append_log(f"配色已切换：{self.theme_combo.currentText()}"
                        + (f"（跟随系统：{'深色' if p['dark'] else '浅色'}, 主题色 {p['accent']}）"
                           if mode == "system" else ""))

    # ============================================================ 托盘
    def _make_icon(self) -> QtGui.QIcon:
        # 优先用自定义头像（assets/icon.png 或 .icons/app.png），找不到才画默认图标
        for cand in (adbkit.app_root() / "assets" / "icon.png",
                     adbkit.app_root() / ".icons" / "app.png",
                     Path(getattr(sys, "_MEIPASS", "")) / "assets" / "icon.png"):
            if cand.exists():
                pm = QtGui.QPixmap(str(cand))
                if not pm.isNull():
                    return QtGui.QIcon(
                        pm.scaled(64, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        pix = QtGui.QPixmap(64, 64)
        pix.fill(Qt.transparent)
        p = QtGui.QPainter(pix)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        accent = theme.palette(getattr(self, "_theme_mode", "system"))["accent"]
        p.setBrush(QtGui.QColor(accent))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(6, 6, 40, 52, 8, 8)
        p.setBrush(QtGui.QColor("#ffffff"))
        p.drawRoundedRect(12, 14, 28, 38, 4, 4)
        p.end()
        return QtGui.QIcon(pix)

    def _build_tray(self) -> None:
        self.tray = QtWidgets.QSystemTrayIcon(self._make_icon(), self)
        menu = QtWidgets.QMenu()
        act_show = menu.addAction("显示面板")
        act_show.triggered.connect(self._show_from_tray)
        menu.addSeparator()
        for key, label in hotkeys.LABELS.items():
            act = menu.addAction(label)
            act.triggered.connect(lambda _=False, k=key: self._on_hotkey(k))
        menu.addSeparator()
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("手机投屏到电脑")
        self.tray.activated.connect(
            lambda reason: self._show_from_tray()
            if reason == QtWidgets.QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ============================================================ 工具
    def append_log(self, text: str) -> None:
        stamp = QtCore.QTime.currentTime().toString("HH:mm:ss")
        self.log_view.append(f"[{stamp}] {text}")
        if self.log_view.document().blockCount() > 400:
            self.log_view.clear()

    def _run(self, fn, on_ok=None, on_fail=None) -> None:
        task = Task(fn, self)
        self._tasks.append(task)

        def _cleanup():
            if task in self._tasks:
                self._tasks.remove(task)

        task.ok.connect(lambda res: (on_ok(res) if on_ok else None, _cleanup()))
        task.fail.connect(lambda msg: (self.append_log("失败: " + msg),
                                       on_fail(msg) if on_fail else None, _cleanup()))
        task.start()

    def _target_serial(self) -> str:
        return self._active_serial or self.docked_serial or self.current_serial()

    def current_serial(self) -> str:
        return self.device_combo.currentData() or ""

    def _dpr(self) -> float:
        try:
            return float(self.devicePixelRatioF() or 1.0)
        except Exception:
            return 1.0

    def _bar_px(self) -> int:
        thick = self._bar.thickness() if self._bar else 50
        return int(round(thick * self._dpr()))

    def _gap_px(self) -> int:
        return int(round(7 * self._dpr()))

    # ============================================================ 配置
    def _load_cfg_into_ui(self) -> None:
        c = self.cfg
        self.host_edit.setText(c.get("wireless_host", ""))
        self.port_spin.setValue(int(c.get("wireless_port", 5555)))
        self.app_edit.setText(c.get("start_app", ""))
        self.chk_awake.setChecked(bool(c.get("stay_awake", True)))
        self.chk_screenoff.setChecked(bool(c.get("turn_screen_off", False)))
        self.chk_reconnect.setChecked(bool(c.get("auto_reconnect", True)))
        self.chk_top.setChecked(bool(c.get("topmost", False)))
        self.chk_bar.setChecked(bool(c.get("show_bar", True)))
        self.chk_record.setChecked(bool(c.get("record", False)))
        self.chk_touches.setChecked(bool(c.get("show_touches", False)))

        import winreg  # noqa: PLC0415
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
                winreg.QueryValueEx(k, "PhoneMirror")
            self.chk_autostart.setChecked(True)
        except Exception:  # noqa: BLE001
            self.chk_autostart.setChecked(False)

        self._loading_cfg = True
        preset = str(c.get("quality_preset", "竖屏·1080p"))
        for i in range(self.preset_combo.count()):
            if self.preset_combo.itemText(i).startswith(preset):
                self.preset_combo.setCurrentIndex(i)
                break
        self.on_preset_changed(self.preset_combo.currentIndex())

        size = int(c.get("max_size", 1080))
        idx = self.size_combo.findData(size)
        self.size_combo.setCurrentIndex(idx if idx >= 0 else 2)
        fps = int(c.get("max_fps", 60))
        idx = self.fps_combo.findData(fps)
        self.fps_combo.setCurrentIndex(idx if idx >= 0 else 2)
        idx = self.bitrate_combo.findData(c.get("bitrate", "8M"))
        self.bitrate_combo.setCurrentIndex(max(0, idx))
        idx = self.codec_combo.findData(c.get("codec", "h264"))
        self.codec_combo.setCurrentIndex(max(0, idx))
        idx = self.orient_combo.findData(int(c.get("display_orientation", 0) or 0))
        self.orient_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._loading_cfg = False

        control = "uhid" if c.get("hw_input") else ("sdk" if c.get("control", True) else "none")
        for i in range(self.control_combo.count()):
            if self.control_combo.itemData(i) == control:
                self.control_combo.setCurrentIndex(i)
                break
        self.audio_combo.setCurrentIndex(1 if c.get("audio", True) else 0)

        mode = "virtual" if c.get("virtual_display") else "mirror"
        for i in range(self.mode_combo.count()):
            if self.mode_combo.itemData(i) == mode:
                self.mode_combo.setCurrentIndex(i)
                break
        edge = c.get("start_edge") or c.get("dock_edge", "right")
        if edge == "off":
            edge = "window"
        for i in range(self.start_edge.count()):
            if self.start_edge.itemData(i) == edge:
                self.start_edge.setCurrentIndex(i)
                break
        w = c.get("width_preset", "auto")
        for i in range(self.width_combo.count()):
            if self.width_combo.itemData(i) == w:
                self.width_combo.setCurrentIndex(i)
                break
        t = c.get("theme", "system")
        idx = self.theme_combo.findData(t)
        self.theme_combo.blockSignals(True)
        self.theme_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.theme_combo.blockSignals(False)
        self._on_mode_changed()

    def _save_cfg(self) -> None:
        mode = self.mode_combo.currentData()
        self.cfg.update({
            "wireless_host": self.host_edit.text().strip(),
            "wireless_port": self.port_spin.value(),
            "max_size": self.size_combo.currentData(),
            "max_fps": self.fps_combo.currentData(),
            "bitrate": self.bitrate_combo.currentData(),
            "codec": self.codec_combo.currentData() or "h264",
            "start_app": self.app_edit.text().strip(),
            "stay_awake": self.chk_awake.isChecked(),
            "turn_screen_off": self.chk_screenoff.isChecked(),
            "auto_reconnect": self.chk_reconnect.isChecked(),
            "topmost": self.chk_top.isChecked(),
            "show_bar": self.chk_bar.isChecked(),
            "quality_preset": self.preset_combo.currentText().split("（")[0],
            "start_edge": self.start_edge.currentData(),
            "width_preset": self.width_combo.currentData(),
            "audio": bool(self.audio_combo.currentData()),
            "hw_input": self.control_combo.currentData() == "uhid",
            "control": self.control_combo.currentData() != "none",
            "virtual_display": mode == "virtual",
            "theme": self.theme_combo.currentData() or "system",
            "record": self.chk_record.isChecked(),
            "show_touches": self.chk_touches.isChecked(),
            "camera_facing": self.camera_combo.currentData() or "back",
            "display_orientation": (int(self.orient_combo.currentData() or 0)
                                    if getattr(self, "orient_combo", None) is not None
                                    else int(self.cfg.get("display_orientation", 0) or 0)),
        })
        config.save(self.cfg)

    # ============================================================ 设备
    def _kill_stale_scrcpy(self) -> None:
        """清掉上次残留的投屏窗口：它们是最顶层，会把按键条盖住，看着像"按钮消失了"。"""
        try:
            import subprocess
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq scrcpy.exe", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, encoding="utf-8",
                                 errors="ignore", timeout=10,
                                 creationflags=0x08000000).stdout
        except Exception:
            return
        pids = []
        for line in (out or "").splitlines():
            parts = [p.strip('" ') for p in line.split(",")]
            if len(parts) >= 2 and parts[1].isdigit():
                pids.append(parts[1])
        if not pids:
            return
        for pid in pids:
            try:
                subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True,
                               timeout=10, creationflags=0x08000000)
            except Exception:
                pass

    def _on_device_changed(self, _index: int = 0) -> None:
        """下拉里切换设备时，下面的 IP 和端口跟着变。"""
        serial = self.device_combo.currentData() or ""
        if not serial:
            return
        if ":" in serial:
            host, port = serial.rsplit(":", 1)
            self.host_edit.setText(host)
            if port.isdigit():
                self.port_spin.setValue(int(port))
        else:
            # USB 直连：序列号不是 IP，不要塞进地址栏，免得误点“连接”
            self.host_edit.clear()
            self.host_edit.setPlaceholderText("USB 直连不用填 IP；要转无线点「USB转无线」")
        self._sync_tool_combo()

    def refresh_devices(self) -> None:
        self.btn_refresh.setEnabled(False)
        # 记过的无线地址 + 之前扫到过的地址都带上重连一遍：别的 adb（ApkStart /
        # Android Studio）重启 server 会把无线连接清掉，只 list 的话设备就像凭空消失。
        addrs = [h.get("serial", "") for h in self.cfg.get("history", [])
                 if ":" in (h.get("serial") or "")][:4]
        for a in list(self._discovered):
            if ":" in a and a not in addrs:
                addrs.append(a)
        addrs = addrs[:8]
        prefer = self._prefer_serial
        self._prefer_serial = ""

        def work():
            adbkit.ensure_server()
            if addrs:
                adbkit.ensure_wireless(addrs)
            # 顺手做一次 mdns 发现：开了「无线调试」的设备（联想平板这类随机端口）
            # 不走 5555，只 list 的话根本不会出现在列表里。
            try:
                for it in adbkit.mdns_services():
                    it.setdefault("connected", False)
                    self._discovered[it["address"]] = it
            except Exception:
                pass
            devs = adbkit.list_devices()
            if not any(d.usable for d in devs):
                # 一台都没连上：多半是设备在软件启动之后才开机，mDNS 没广播出来。
                # 主动扫一遍局域网并连上去，刷新完就能在列表里看到它。
                try:
                    for it in adbkit.lan_scan():
                        it.setdefault("connected", False)
                        self._discovered[it["address"]] = it
                except Exception:
                    pass
                devs = adbkit.list_devices()
            return devs

        self._run(work, lambda devs: self._on_devices(devs, prefer),
                  lambda m: self.btn_refresh.setEnabled(True))

    def _on_devices(self, devices, prefer: str = "") -> None:
        self.btn_refresh.setEnabled(True)
        prev = prefer or self.current_serial() or self.cfg.get("last_serial", "")
        live = {d.serial for d in devices}

        def _rank(title):
            t = title.lower()
            return 2 if ("box" in t or " tv" in t or "tv " in t) else 0

        rows: list[tuple[str, str]] = []
        for d in sorted(devices, key=lambda x: _rank(x.title)):
            rows.append((d.title, d.serial))

        # 扫描到但当前连不上的地址也列出来，否则用户根本点不到它
        extra = []
        for addr, it in self._discovered.items():
            if addr in live:
                continue
            it["connected"] = False
            name = it.get("name") or addr
            if it.get("kind") == "pairing":
                tag = "需配对"
            else:
                tag = "未连接"
            extra.append((f"{name}  [{tag}] {addr}", addr))
        rows.extend(sorted(extra, key=lambda r: r[0]))
        for it in self._discovered.values():
            if it.get("address") in live:
                it["connected"] = True

        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for title, serial in rows:
            self.device_combo.addItem(title, serial)
        if prev:
            idx = self.device_combo.findData(prev)
            if idx >= 0:
                self.device_combo.setCurrentIndex(idx)
        self.device_combo.blockSignals(False)

        # 「工具」页自己那个设备下拉框同步一份，装 APK / 推文件时直接在那儿选设备
        tool_combo = getattr(self, "tool_combo", None)
        if tool_combo is not None:
            cur = tool_combo.currentData() or self.current_serial() or prev
            tool_combo.blockSignals(True)
            tool_combo.clear()
            for title, serial in rows:
                tool_combo.addItem(title, serial)
            if cur:
                idx = tool_combo.findData(cur)
                if idx >= 0:
                    tool_combo.setCurrentIndex(idx)
            tool_combo.blockSignals(False)
            self.btn_tool_refresh.setEnabled(True)

        # 注意：这里不要再调 _on_device_changed()。
        # 刷新只是重画列表，绝不能把用户手输在“地址”里的 IP 覆盖掉。
        for d in devices:
            if d.usable:
                self._remember_device(d.serial)
        if devices:
            bad = [d for d in devices if not d.usable]
            msg = f"发现 {len(devices)} 台设备"
            if extra:
                msg += f"，另有 {len(extra)} 个扫描到的地址未连接"
            if bad:
                msg += "；未授权/离线: " + "、".join(f"{d.serial}={d.state}" for d in bad)
            self.device_hint.setText(msg)
        elif extra:
            self.device_hint.setText("只扫到地址、还没连上：选中它再点「连接」；需要配对的先在上面填配对码")
        else:
            self.device_hint.setText("没有检测到设备：USB 请开开发者模式与 USB 调试；无线请填 IP 或扫描"
                                     "（扫到过又消失＝本机别的 adb 重启了服务，点「刷新」会自动重连）")

    # ============================================================ 无线
    def connect_wireless(self) -> None:
        host = self.host_edit.text().strip()
        if not host:
            QtWidgets.QMessageBox.warning(self, "提示", "先填手机 IP。")
            return
        port = self.port_spin.value()
        self.append_log(f"连接无线 {host}:{port} …")
        self._run(lambda: adbkit.connect_wireless(host, port),
                  lambda res: self._after_wireless(host, res))

    def _after_wireless(self, host, res) -> None:
        ok, msg = res
        self.append_log(msg or "(无输出)")
        if ok:
            self.cfg["wireless_host"] = host
            addr = host if ":" in host else f"{host}:{self.port_spin.value()}"
            self._prefer_serial = addr
            self.refresh_devices()
        else:
            QtWidgets.QMessageBox.warning(self, "连接失败",
                                          msg + "\n\n确认同网、已开无线调试。"
                                          "\nAndroid 11+ 的「无线调试」要先配对（配对码），"
                                          "只填 IP 是连不上的。")

    def do_pair(self) -> None:
        addr = self.pair_addr.text().strip()
        code = self.pair_code.text().strip()
        if not addr or not code:
            QtWidgets.QMessageBox.warning(self, "提示", "配对地址和配对码都要填。")
            return
        self._run(lambda: adbkit.pair_wireless(addr, code), self._after_pair)

    def _after_pair(self, res) -> None:
        ok, msg = res
        self.append_log(msg or "(无输出)")
        if not ok:
            QtWidgets.QMessageBox.warning(self, "配对失败", msg + "\n\n地址是手机弹窗里的 ip:端口"
                                                          "（配对端口和连接端口不是一个），码是 6 位数字。")
            return
        self.append_log("配对成功，正在连接 …")
        ip = self.pair_addr.text().strip().rsplit(":", 1)[0]

        def work():
            # 配对用的端口不能拿来连接，重新问一次 mdns 拿连接端口；
            # 刚配对完设备可能还没广播，等两秒再问一次。
            for attempt in range(2):
                cands: list[str] = []
                try:
                    for it in adbkit.mdns_services():
                        a = it.get("address", "")
                        if a.startswith(ip + ":") and it.get("kind") == "connect" and a not in cands:
                            cands.append(a)
                except Exception:
                    pass
                for a in list(self._discovered):
                    if a.startswith(ip + ":") and a not in cands:
                        cands.append(a)
                last = ""
                for a in cands:
                    ok2, msg2 = adbkit.connect_wireless(a)
                    last = msg2
                    if ok2:
                        return a, True, msg2
                if attempt == 0:
                    time.sleep(2)
            return "", False, last or "配对成功，但没找到它的连接端口，点「扫描局域网」再来一次"

        def after(r):
            addr, ok2, msg2 = r
            self.append_log(f"配对后连接 {addr or ip} → {'已连接' if ok2 else msg2}")
            if ok2:
                self._prefer_serial = addr
            else:
                QtWidgets.QMessageBox.information(
                    self, "已配对", "配对成功，但这台还没连上。\n点一次「扫描局域网」，"
                                  "列表里会出现它（带 [未连接]），选中再点「连接」。")
            self.refresh_devices()

        self._run(work, after)

    def scan_mdns(self) -> None:
        self.btn_scan.setEnabled(False)
        self.append_log("扫描局域网 …")
        self._run(adbkit.lan_scan, self._on_mdns,
                  lambda m: self.btn_scan.setEnabled(True))

    def _on_mdns(self, items) -> None:
        self.btn_scan.setEnabled(True)
        if not items:
            self.append_log("没扫到设备，确认同 Wi-Fi 且已开无线调试。")
            return
        for it in items:
            it.setdefault("connected", False)
            self._discovered[it["address"]] = it
            self.append_log(f"{it['kind']}: {it['address']}")
        pairs = [it for it in items if it["kind"] == "pairing"]
        if pairs:
            self.pair_addr.setText(pairs[0]["address"])
            self.pair_code.setFocus()
            self.append_log("这台要配对：在平板上「使用配对码配对设备」，把 6 位码填到上面再点配对")
        todo = [it["address"] for it in items if it["kind"] == "connect"]
        if not todo:
            self.refresh_devices()
            return

        def work():
            res = []
            for addr in todo:
                ok, msg = adbkit.connect_wireless(addr)
                res.append((addr, ok, msg))
            return res

        def after(res):
            for addr, ok, msg in res:
                if ok:
                    self.append_log(f"{addr} → 已连接")
                else:
                    self.append_log(f"{addr} → 连不上{(('：' + msg) if msg else '')}")
                if addr in self._discovered:
                    self._discovered[addr]["connected"] = ok
            self.refresh_devices()

        self._run(work, after)

    def usb_to_wireless(self) -> None:
        serial = self.current_serial()
        if not serial:
            QtWidgets.QMessageBox.warning(self, "提示", "先选一台 USB 设备。")
            return

        def work():
            # 必须先读 IP：一旦 tcpip，USB 那条连接就会消失，再读就读不到了
            ip = adbkit.wifi_ip(serial)
            ok, msg = adbkit.enable_tcpip(serial)
            if not ip:
                return False, f"{msg} | 读不到 Wi-Fi IP，先确认手机连的是 Wi-Fi"
            if not ok:
                return False, f"{msg} | 切换无线失败"
            ok2, msg2 = adbkit.connect_wireless(ip, 5555)
            return ok2, f"{msg} | IP={ip} | 无线: {msg2}"

        self._run(work, lambda res: (self.append_log(res[1]),
                                     self.refresh_devices() if res[0] else None))

    def disconnect_wireless(self) -> None:
        serial = self.current_serial()
        addr = serial if ":" in serial else (self.host_edit.text().strip() or "")
        if not addr:
            QtWidgets.QMessageBox.warning(self, "提示", "先选无线设备或填 IP。")
            return
        self._run(lambda: adbkit.disconnect_wireless(addr),
                  lambda res: (self.append_log(res[1] or "已断开"), self.refresh_devices()))

    # ============================================================ 参数
    def _on_mode_changed(self, _index: int = 0) -> None:
        mode = self.mode_combo.currentData()
        self.app_edit.setEnabled(mode == "virtual")
        self.app_hint.setVisible(mode == "virtual")
        self.camera_combo.setEnabled(mode == "camera")

    def on_preset_changed(self, index: int) -> None:
        preset = PRESETS.get(self.preset_combo.itemText(index))
        editable = preset is None
        for w in (self.size_combo, self.fps_combo, self.bitrate_combo, self.codec_combo):
            w.setEnabled(editable)
        if preset:
            size, fps, br, codec, orient = preset
            # 未注册：超过基础档的预设点了要提示，并且把参数落到基础档能跑的值，
            # 免得界面上写着 4K 实际只给 1080p
            if not self.pro and not getattr(self, "_loading_cfg", False) \
                    and (size > lic.FREE_SIZE or parse_mb(br) > lic.FREE_BITRATE_MAX
                         or codec != lic.FREE_CODEC):
                self._need_pro("4K / 高码率 / H.265 画质")
                size = min(size, lic.FREE_SIZE)
                br = lic.FREE_BITRATE
                codec = lic.FREE_CODEC
            idx = self.size_combo.findData(size)
            self.size_combo.setCurrentIndex(idx if idx >= 0 else 0)
            idx = self.fps_combo.findData(fps)
            self.fps_combo.setCurrentIndex(idx if idx >= 0 else 0)
            idx = self.bitrate_combo.findData(br)
            self.bitrate_combo.setCurrentIndex(idx if idx >= 0 else 0)
            idx = self.codec_combo.findData(codec)
            self.codec_combo.setCurrentIndex(idx if idx >= 0 else 0)
            # 预设自带方向（竖屏 / 横屏）；加载配置时不覆盖已保存的角度
            if getattr(self, "orient_combo", None) is not None \
                    and not getattr(self, "_loading_cfg", False):
                idx = self.orient_combo.findData(orient)
                self.orient_combo.blockSignals(True)
                self.orient_combo.setCurrentIndex(idx if idx >= 0 else 0)
                self.orient_combo.blockSignals(False)
                self.cfg["display_orientation"] = orient
        self._update_quality_warn()

    def _on_record_toggled(self, on: bool) -> None:
        """录屏属于注册功能，勾上就提示并把勾去掉。"""
        if on and not self.pro:
            self.chk_record.blockSignals(True)
            self.chk_record.setChecked(False)
            self.chk_record.blockSignals(False)
            self._need_pro("同时录屏到 MP4")

    def _update_quality_warn(self, *_a) -> None:
        """设置区里实时提示当前选择可能遇到的兼容性 / 带宽问题。"""
        if getattr(self, "quality_warn", None) is None:
            return
        size = int(self.size_combo.currentData() or 0)
        fps = int(self.fps_combo.currentData() or 60)
        br = str(self.bitrate_combo.currentData() or "8M")
        codec = str(self.codec_combo.currentData() or "h264")
        parts = []
        if not self.pro:
            over = []
            if size and size > lic.FREE_SIZE:
                over.append(f"分辨率超过 {lic.FREE_SIZE}p")
            if parse_mb(br) > lic.FREE_BITRATE_MAX:
                over.append(f"码率超过 {lic.FREE_BITRATE_MAX}M")
            if codec != lic.FREE_CODEC:
                over.append("编码器超出基础档")
            if over:
                parts.append("、".join(over)
                             + f"，开始投屏时会自动降到 {lic.FREE_SIZE}p / "
                               f"{lic.FREE_BITRATE_MAX}M / H.264")
        tip = quality_warning(size, fps, br, codec)
        if tip:
            parts.append("注意：" + tip)
        self.quality_warn.setText("\n".join(parts))

    def _read_options(self) -> engine.Options:
        mode = self.mode_combo.currentData()
        control = self.control_combo.currentData()
        app = self.app_edit.text().strip()
        if mode == "virtual" and not app:
            app = "com.android.settings"
        o = engine.Options(
            max_size=int(self.size_combo.currentData() or 0),
            max_fps=int(self.fps_combo.currentData() or 60),
            bitrate=self.bitrate_combo.currentData() or "8M",
            codec=self.codec_combo.currentData() or "h264",
            audio=bool(self.audio_combo.currentData()),
            virtual_display=(mode == "virtual"),
            desktop=(mode == "desktop"),
            desktop_size=self.cfg.get("desktop_size", "1920x1080/160"),
            desktop_flex=bool(self.cfg.get("desktop_flex", True)),
            desktop_keep_apps=bool(self.cfg.get("desktop_keep_apps", True)),
            start_app=app,
            control=(control != "none"),
            hw_input=(control == "uhid"),
            otg=(mode == "otg"),
            stay_awake=self.chk_awake.isChecked(),
            turn_screen_off=self.chk_screenoff.isChecked(),
            topmost=self.chk_top.isChecked(),
            record=self.chk_record.isChecked(),
            record_dir=self.cfg.get("record_dir", ""),
            camera=(mode == "camera"),
            camera_facing=self.camera_combo.currentData() or "back",
            show_touches=self.chk_touches.isChecked(),
            display_orientation=int(self.orient_combo.currentData() or 0),
        )
        if not self.pro:      # 基础档：1080p 以内 + 20M 以内 + H.264
            o.max_size = min(o.max_size or lic.FREE_SIZE, lic.FREE_SIZE)
            o.max_fps = min(o.max_fps, 60)
            if parse_mb(o.bitrate) > lic.FREE_BITRATE_MAX:
                o.bitrate = lic.FREE_BITRATE
            o.codec = lic.FREE_CODEC
            o.virtual_display = False
            o.desktop = False
            o.display_id = 0
            o.camera = False
            o.record = False
            o.otg = False
            o.fill_screen = False
        return o

    # ============================================================ 投屏
    def start_mirror(self, _checked: bool = False, replace: bool = False) -> None:
        serial = self.current_serial()
        if not serial:
            QtWidgets.QMessageBox.warning(self, "提示", "先选一台设备。")
            return
        old = None
        if serial in self.sessions:
            if not replace:
                self.append_log("该设备已在投屏，改设置会自动重启。")
                return
            old = self.sessions.get(serial)
            if old.get("docked"):
                self._release_dock()
                old["docked"] = False
        options = self._read_options()
        mode = self.mode_combo.currentData() or "mirror"
        if not self.pro:
            names = {"tablet": "平板模式", "tv": "机顶盒/电视模式",
                     "virtual": "应用副屏", "desktop": "桌面模式",
                     "display": "镜像外接屏（电脑模式）", "camera": "摄像头模式",
                     "otg": "仅键鼠控制（OTG）"}
            if mode in names:
                self._need_pro(names[mode])
                return
            if self.chk_record.isChecked():
                self.chk_record.setChecked(False)
                self.append_log("录屏属于完整档，这次先关掉。")
        if mode == "desktop" and not self.cfg.get("desktop_notice"):
            QtWidgets.QMessageBox.information(
                self, "桌面模式",
                "桌面模式会临时打开手机的三项开发者开关（自由窗口、外接屏桌面、非固定尺寸窗口）。\n"
                "停止投屏时会自动还原；如果手机上原本没开过，退出后会删掉这三项。")
            self.cfg["desktop_notice"] = True
        if options.otg and ":" in serial:
            QtWidgets.QMessageBox.warning(self, "提示", "OTG 只能走 USB 线。")
            return
        self._save_cfg()
        self._reconnect_count[serial] = 0
        self._mirror_w = 0

        sess = engine.MirrorSession(
            serial, options,
            on_line=self.bridge.line.emit,
            on_exit=lambda rc: self.bridge.exited.emit(serial, rc),
        )

        def work():
            kind = ""
            fill = False
            err = ""
            if mode == "desktop":
                try:
                    self._desktop_saved[serial] = adbkit.desktop_tweaks(serial)
                except Exception as exc:  # noqa: BLE001
                    err = f"改手机桌面开关失败：{exc}"
            elif mode == "display":
                try:
                    found = [d for d in adbkit.list_displays(serial) if d["id"] != 0]
                except Exception:
                    found = []
                if not found:
                    err = "没找到外接屏。先把手机一线连到显示器/电视，切进电脑模式再试。"
                else:
                    def _area(d):
                        w, h = d["size"].split("x")
                        return int(w) * int(h)
                    best = max(found, key=_area)
                    options.display_id = best["id"]
            if mode in ("auto", "tv", "tablet") and self.pro:
                try:
                    kind = adbkit.device_kind(serial)
                except Exception:
                    kind = ""
                fill = (mode in ("tv", "tablet")
                        or (mode == "auto" and kind in ("tv", "tablet")))
                options.fill_screen = fill
            if err:
                return (0, "", False, err)
            return (sess.start(), kind, fill, "")

        def after(hres):
            hwnd, kind, fill, err = hres
            if err:
                self._desktop_saved.pop(serial, None)
                self.append_log(err)
                self._freeze_hide()
                QtWidgets.QMessageBox.warning(self, "提示", err)
                return
            if mode == "auto" and self.pro:
                self.append_log(f"识别到设备类型：{'电视/机顶盒' if kind == 'tv' else ('平板' if kind == 'tablet' else '手机')}"
                                + ("，横屏铺满" if fill else "，按手机竖屏投"))
                target = kind if kind in ("tv", "tablet") else "mirror"
                for i in range(self.mode_combo.count()):
                    if self.mode_combo.itemData(i) == target:
                        self.mode_combo.blockSignals(True)
                        self.mode_combo.setCurrentIndex(i)
                        self.mode_combo.blockSignals(False)
                        break
            self._active_serial = serial
            self.sessions[serial] = {"session": sess, "hwnd": hwnd, "docked": False,
                                     "fill": fill}
            self.append_log(f"已开始：{serial}")
            self._update_rows()
            if options.otg:
                self.append_log("OTG 模式：键鼠直接控制手机，无画面。")
                self._freeze_hide()
                return
            if not hwnd:
                self.append_log("未拿到窗口，可停止后重试。")
                self._freeze_hide()
                return
            win32dock.strip_frame(hwnd)
            win32dock.refresh_cursor()
            if fill:
                self._layout_fullscreen(serial)
            else:
                self._mirror_w = self._mirror_width(serial, options)
                # 热重启时沿用当前布局，别每次改个设置就把窗口跳回默认吸附位
                edge = (self._edge if (replace and self._edge)
                        else (self.start_edge.currentData() or "right"))
                if edge in ("left", "right"):
                    self._apply_edge(serial, edge)
                else:
                    self._layout_floating(serial)
            self._finish_replace(old)

        self._run(work, after)

    def _finish_replace(self, old) -> None:
        """新画面已经摆好：把旧窗口压在新窗口上面挡一会儿，等新画面解码稳住再撤。"""
        if old is not None:
            try:
                o = int(old.get("hwnd") or 0)
                new_rec = self.sessions.get(self._active_serial) or {}
                n = int(new_rec.get("hwnd") or 0)
                if o and n and o != n:
                    r = win32dock.window_rect(o)
                    win32dock.place_above(o, n, r)      # 旧窗口放到新窗口之上
            except Exception:
                pass
            QtCore.QTimer.singleShot(1500, lambda: self._retire_old(old))
        self._freeze_end(600)

    def _mirror_width(self, serial: str, options: engine.Options) -> int:
        ml, mt, mr, mb = win32dock.monitor_rects(int(self.winId()))[0]
        w, h = mr - ml, mb - mt
        key = self.width_combo.currentData()
        if key == "half":
            return max(240, (w // 2) - self._bar_px() - self._gap_px())
        if key in ("narrow", "medium", "wide"):
            base = {"narrow": 380, "medium": 500, "wide": 660}[key]
            return int(round(base * self._dpr()))
        # 优先用 scrcpy 实际窗口的宽高比：旋转过之后它才是准的
        rec = self.sessions.get(serial) or {}
        hwnd = int(rec.get("hwnd") or 0)
        aspect = 0.0
        if hwnd:
            try:
                r = win32dock.window_rect(hwnd)
                if r and (r[2] - r[0]) > 60 and (r[3] - r[1]) > 60:
                    aspect = (r[2] - r[0]) / (r[3] - r[1])
            except Exception:
                aspect = 0.0
        if aspect <= 0:
            aspect = 16 / 9 if (options.virtual_display or options.desktop
                                or options.display_id) else adbkit.screen_aspect(serial)
            if int(getattr(options, "display_orientation", 0) or 0) in (90, 270):
                aspect = 1 / aspect      # 转 90/270° 后宽高互换
        return max(320, min(int(w * 0.6), int(h * aspect)))

    def _bars(self) -> None:
        if self._bar is None:
            self._bar = ControlBar()
            self._bar.apply_theme(theme.palette(self._theme_mode))
            self._bar.nav.connect(self._send_key)
            self._bar.mode.connect(self._bar_mode)
            self._bar.edge.connect(self._bar_edge)
            self._bar.stop.connect(lambda: self.stop_serial(self._target_serial()))
            self._bar.fullscreen.connect(self._toggle_fullscreen)
            self._bar.quality.connect(self._open_quality_popup)
            self._bar.rotate.connect(self._rotate_display)
            for name, sig in (("dragBeg", self._drag_begin), ("dragMove", self._drag_move),
                              ("dragEnd", self._drag_end)):
                getattr(self._bar, name).connect(sig)
            for w in (self._bar.header,):
                w.began.connect(self._drag_begin)
                w.moved.connect(self._drag_move)
                w.released.connect(self._drag_end)
        if self._grip is None:
            self._grip = DragHandle("grip")
            self._grip.moved.connect(self._drag_move)
            self._grip.released.connect(self._drag_end)
            self._grip.began.connect(self._drag_begin)
        if not self._rz:
            self._rz = {}
            for name in ("rz_left", "rz_right", "rz_bottom"):
                h = DragHandle(name)
                h.began.connect(lambda _p, n=name: (self._rz_set_mode(n), self._rs_begin(_p)))
                h.moved.connect(self._rs_move)
                h.released.connect(self._rs_end)
                self._rz[name] = h
        if self._ghost is None:
            self._ghost = Ghost()

    def _show_bars(self, visible: bool) -> None:
        visible = bool(visible)
        for w in (self._bar, self._grip):
            if w and w.isVisible() != visible:
                w.setVisible(visible)
        if not visible:
            for w in self._rz.values():
                if w.isVisible():
                    w.hide()

    def _place(self, widget, rect_phys, visible=True, raise_it=True) -> None:
        if widget is None:
            return
        if not rect_phys:
            if widget.isVisible():
                widget.hide()
            return
        dpr = self._dpr()
        x, y, r, b = rect_phys
        geo = QtCore.QRect(int(round(x / dpr)), int(round(y / dpr)),
                           max(1, int(round((r - x) / dpr))),
                           max(1, int(round((b - y) / dpr))))
        # 几何没变、本来就显示着就别再 setGeometry / show / raise：
        # 这些覆盖窗口反复重排会让鼠标指针在屏幕上"冻"住一两秒
        if widget.geometry() == geo and widget.isVisible() == bool(visible):
            return
        widget.setGeometry(geo)
        if visible:
            widget.show()
            if raise_it:
                widget.raise_()
        else:
            widget.hide()

    # ---------------------------------------------------------- 浮层层级
    def _overlay_widgets(self) -> list:
        ws = [self._bar, getattr(self, "_grip", None)]
        rz = getattr(self, "_rz", None)
        if rz:
            ws.extend(rz.values())
        ghost = getattr(self, "_ghost", None)
        if ghost:
            ws.append(ghost)
        return [w for w in ws if w is not None]

    def _overlay_top(self, on: bool) -> None:
        """只有吸附和全屏才把按键条/拉伸条置顶；窗口模式当普通窗口，不抢前台。

        改 WindowStaysOnTopHint 会让 Qt 销毁并重建原生窗口，切功能时反复重建
        会让 DWM 切光标合成方式、鼠标指针卡在屏幕上一两秒，所以标志没变就直接跳过。
        """
        on = bool(on)
        self._overlay_on = on
        if getattr(self, "_overlay_flag", None) == on:
            return
        self._overlay_flag = on
        for w in self._overlay_widgets():
            vis = w.isVisible()
            geo = w.geometry()
            w.setWindowFlag(Qt.WindowStaysOnTopHint, on)
            if vis:                 # 换标志要重建原生窗口，位置补回来再显示
                w.setGeometry(geo)
                w.show()

    # ---------------------------------------------------------- 贴靠布局
    def _apply_edge(self, serial: str, edge: str, width: int = 0) -> None:
        self._fs = False
        self._overlay_top(True)
        self._bars()
        self._bar.set_orientation(False)   # 贴边吸附固定竖排
        rec = self.sessions.get(serial)
        if not rec or not rec.get("hwnd"):
            return
        mon = win32dock.monitor_rects(int(self.winId()))[0]
        self._monitor = mon
        if width:
            self._mirror_w = max(240, min(int((mon[2] - mon[0]) * 0.6), width))
        if not self._mirror_w:
            self._mirror_w = max(320, int((mon[3] - mon[1]) * 9 / 16))
        self._edge = edge
        self._fill = False
        rec["fill"] = False
        if not self._dock_host:
            self._dock_host = win32dock.hidden_host()
        if self.dock is None:
            self.dock = win32dock.AppBarDock(self._dock_host)
        self._bars()
        self._layout_docked()
        self.docked_serial = serial
        rec["docked"] = True
        self.append_log(f"{EDGE_LABEL.get(edge, edge)}，画面宽 "
                        f"{self._mirror_rect[2] - self._mirror_rect[0]} px")

    def _layout_docked(self) -> None:
        if not self.dock:
            return
        bar, gap = self._bar_px(), self._gap_px()
        total = bar + gap + self._mirror_w
        code = win32dock.ABE_RIGHT if self._edge == "right" else win32dock.ABE_LEFT
        l, t, r, b = self.dock.reserve(self._monitor, code, total)
        if self._edge == "right":
            self._bar_rect = (r - bar, t, r, b)
            self._grip_rect = (r - bar - gap, t, r - bar, b)
            self._mirror_rect = (l, t, r - bar - gap, b)
        else:
            self._bar_rect = (l, t, l + bar, b)
            self._grip_rect = (l + bar, t, l + bar + gap, b)
            self._mirror_rect = (l + bar + gap, t, r, b)
        self._place_session_window()
        self._place(self._bar, self._bar_rect, visible=self.chk_bar.isChecked())
        self._place(self._grip, self._grip_rect, visible=self.chk_bar.isChecked())
        self._place_rz(None)
        self._mark_bar()

    def _place_video(self, rec: dict | None = None) -> None:
        """把视频窗口摆到 _mirror_rect。非置顶模式下不改层级，避免隔几秒跳回最前。"""
        rec = rec if rec is not None else self.sessions.get(self.docked_serial)
        if not rec or not rec.get("hwnd") or not self._mirror_rect:
            return
        top = self.chk_top.isChecked()
        win32dock.place(rec["hwnd"], self._mirror_rect, topmost=top,
                        no_raise=not top)

    def _place_session_window(self) -> None:
        self._place_video(self.sessions.get(self.docked_serial))

    def _layout_fullscreen(self, serial: str) -> None:
        """平板/盒子铺满：按键条横排贴上下；手机仍竖排贴右侧，保证按钮看得见。"""
        self._bars()
        self._overlay_top(True)
        self._set_orientation()
        self._release_dock()
        self._fs = False
        mon = win32dock.monitor_rects(int(self.winId()))[0]
        rec = self.sessions.get(serial)
        bar = self._bar_px() if self.chk_bar.isChecked() else 0
        mode = self.mode_combo.currentData()
        self._edge = "full"
        self._fill = True
        self.docked_serial = serial
        if mode in ("tv", "tablet") and bar:
            if mode == "tv":
                self._bar_rect = (mon[0], mon[1], mon[2], mon[1] + bar)
                self._mirror_rect = (mon[0], mon[1] + bar, mon[2], mon[3])
            else:
                self._bar_rect = (mon[0], mon[3] - bar, mon[2], mon[3])
                self._mirror_rect = (mon[0], mon[1], mon[2], mon[3] - bar)
            self._place(self._bar, self._bar_rect)
            self._place(self._grip, None, visible=False)
        elif bar and self._bar:
            self._mirror_rect = (mon[0], mon[1], mon[2] - bar, mon[3])
            self._bar_rect = (mon[2] - bar, mon[1], mon[2], mon[3])
            self._place(self._bar, self._bar_rect)
            self._place(self._grip, None, visible=False)
        else:
            self._mirror_rect = (mon[0], mon[1], mon[2], mon[3])
            self._show_bars(False)
        if rec:
            rec["fill"] = True
            rec["docked"] = False
            if rec.get("hwnd"):
                self._place_video(rec)
        self._place_rz(None)
        self._mark_bar()
        self.append_log(f"铺满整屏：{self._mirror_rect[2] - self._mirror_rect[0]}×"
                        f"{self._mirror_rect[3] - self._mirror_rect[1]}")

    def _layout_floating(self, serial: str, rect_phys=None) -> None:
        self._bars()
        self._fs = False
        self._overlay_top(False)          # 窗口模式：所有浮层普通层级
        self._bar.set_orientation(False)   # 浮动窗口旁固定竖排
        mon, work = win32dock.monitor_rects(int(self.winId()))
        ml, mt, mr, mb = work
        if rect_phys:
            w = max(200, rect_phys[2] - rect_phys[0])
            h = max(200, rect_phys[3] - rect_phys[1])
            self._mirror_w = w
        else:
            w = self._mirror_w or max(320, int((mb - mt) * 9 / 16))
            h = int(w * 16 / 9)
            if h > mb - mt - 40:
                h = mb - mt - 40
                w = int(h * 9 / 16)
        if rect_phys:
            x, y = rect_phys[0], rect_phys[1]
            x = max(ml, min(mr - w, x))
            y = max(mt, min(mb - h, y))
        else:
            x = ml + (mr - ml - w) // 2
            y = mt + 40
        self._mirror_rect = (x, y, x + w, y + h)
        self._edge = "window"
        self._fill = False
        self._release_dock()
        rec = self.sessions.get(serial)
        if rec:
            rec["docked"] = False
            rec["fill"] = False
            if rec.get("hwnd"):
                self._place_video(rec)
        bar = self._bar_px()
        if self.chk_bar.isChecked() and self._bar:
            right_room = mr - (x + w)
            if right_room >= bar:
                self._bar_rect = (x + w, y, x + w + bar, y + h)
            else:
                self._bar_rect = (x - bar, y, x, y + h)
            self._place(self._bar, self._bar_rect)
            self._place(self._grip, None)
        else:
            self._show_bars(False)
        self._place_rz(self._mirror_rect)
        self._mark_bar()

    def _release_dock(self) -> None:
        if self.dock:
            self.dock.release()
            self.dock = None
        self.docked_serial = ""
        self._bar_rect = self._grip_rect = None
        win32dock.refresh_cursor()

    def _mark_bar(self) -> None:
        if self._bar:
            mode = self.mode_combo.currentData()
            if mode in ("otg", "auto"):
                mode = "mirror"
            self._bar.mark(self._edge, mode)

    def _keep_docked(self) -> None:
        if self._fs:
            return
        if not self.sessions:
            return
        if self._fill and self.docked_serial and self._mirror_rect:
            self._place_session_window()
            if self.chk_bar.isChecked():
                self._place(self._bar, self._bar_rect)
            self._place(self._grip, None, visible=False)
        elif self.dock and self.docked_serial:
            self._place_session_window()
        elif self._mirror_rect and self._bar:
            self._place(self._bar, self._bar_rect)

    def _guard_virtual(self) -> None:
        """副屏没有前台应用（比如应用被返回键退出）时，自动把它拉回来，避免黑屏。"""
        serial = self._target_serial()
        rec = self.sessions.get(serial)
        if not rec:
            self._guard_miss = 0
            return
        sess = rec["session"]
        if not getattr(sess, "options", None) or not sess.options.virtual_display:
            return
        did = getattr(sess, "display_id", 0)
        pkg = sess.options.start_app.strip()
        if not did or not pkg:
            return
        if self._guard_busy or time.time() < self._guard_until:
            return
        self._guard_busy = True

        def work():
            return adbkit.display_resumed(serial, did)

        def after(res):
            self._guard_busy = False
            if res:
                self._guard_miss = 0
                return
            self._guard_miss += 1
            if self._guard_miss < 2:
                return
            self._guard_miss = 0
            self._guard_until = time.time() + 10
            self.append_log("副屏没有画面，重新启动应用 …")
            self._run(lambda: adbkit.start_on_display(serial, did, pkg),
                      lambda ok: self.append_log("副屏已恢复" if ok else "副屏恢复失败"))

        self._run(work, after)

    # ---------------------------------------------------------- 拖动
    # ---------------------------------------------------------- 边缘拉伸
    def _rz_set_mode(self, mode: str) -> None:
        self._rz_mode = mode

    def _rs_begin(self, gpos) -> None:
        if not self._mirror_rect:
            return
        self._bars()
        dpr = self._dpr()
        self._rs = {"x": gpos.x() * dpr, "y": gpos.y() * dpr,
                    "rect": tuple(self._mirror_rect), "edge": self._edge,
                    "serial": self._target_serial()}

    def _rs_move(self, gpos) -> None:
        if not self._rs or not self._monitor:
            return
        dpr = self._dpr()
        dx = int(gpos.x() * dpr) - int(self._rs["x"])
        dy = int(gpos.y() * dpr) - int(self._rs["y"])
        x0, y0, x1, y1 = self._rs["rect"]
        mon = self._monitor
        mode = self._rz_mode

        if mode == "grip" and self._edge in ("left", "right"):
            nw = (x1 - x0) - dx if self._edge == "right" else (x1 - x0) + dx
            nw = max(240, min(int((mon[2] - mon[0]) * 0.75), nw))
            gap = self._gap_px()
            if self._edge == "right":
                r = (self._bar_rect[0] - gap) if self._bar_rect else x1
                new = (r - nw, y0, r, y1)
            else:
                l = (self._bar_rect[2] + gap) if self._bar_rect else x0
                new = (l, y0, l + nw, y1)
            self._mirror_w = nw
        elif mode == "rz_left":
            nx0 = max(mon[0] + 40, min(x1 - 200, x0 + dx))
            new = (nx0, y0, x1, y1)
        elif mode == "rz_right":
            nx1 = max(x0 + 200, min(mon[2], x1 + dx))
            new = (x0, y0, nx1, y1)
        elif mode == "rz_bottom":
            ny1 = max(y0 + 200, min(mon[3], y1 + dy))
            new = (x0, y0, x1, ny1)
        else:
            return

        self._mirror_rect = new
        self._mirror_w = new[2] - new[0]
        self._place_session_window()
        if self._edge == "window":
            self._place_rz(new)

    def _rs_end(self, gpos) -> None:
        self._rs_move(gpos)
        rs = self._rs
        self._rs = None
        if not rs:
            return
        self._save_cfg()
        serial = rs["serial"]
        if self._rz_mode == "grip" and rs["edge"] in ("left", "right"):
            self._apply_edge(serial, rs["edge"], width=self._mirror_w)
        else:
            x0, y0, x1, y1 = self._mirror_rect
            self._layout_floating(serial, (x0, y0, x1, y1))

    def _place_rz(self, rect_phys) -> None:
        """窗口模式下：在画面左/右/下三边压三条窄的拉伸区。"""
        if not rect_phys:
            for w in self._rz.values():
                w.hide()
            return
        x0, y0, x1, y1 = rect_phys
        t = max(8, int(14 / self._dpr()))
        geo = {
            "rz_left": (x0, y0, x0 + t, y1),
            "rz_right": (x1 - t, y0, x1, y1),
            "rz_bottom": (x0, y1 - t, x1, y1 + t),
        }
        for name, rect in geo.items():
            w = self._rz[name]
            self._place(w, rect, visible=True, raise_it=False)
            try:
                if self._overlay_on:   # 吸附 / 全屏：真置顶
                    win32dock.raise_window(int(w.winId()))
                else:                  # 窗口模式：只压在视频窗口上面，不越过别的程序
                    rec = self.sessions.get(self.docked_serial) or {}
                    if rec.get("hwnd"):
                        win32dock.place_above(int(w.winId()), int(rec["hwnd"]), rect)
            except Exception:
                pass

    def _keep_strips(self) -> None:
        """窗口模式下频繁把三条拉伸条顶回最上层，防止被视频窗口盖住后“消失”。"""
        if self._fs:
            return
        if self._edge == "window" and self._mirror_rect and self.sessions:
            self._place_rz(self._mirror_rect)

    def _drag_begin(self, gpos) -> None:
        serial = self._target_serial()
        rec = self.sessions.get(serial)
        if not rec or not rec.get("hwnd") or not self._mirror_rect:
            return
        # 左/右吸附状态下抓一下就往窗口模式走：先脱离贴靠，再按跟手拖动
        if self._fs:
            self._fs = False
            self._fs_prev = None
            self._edge = "window"
        if self._edge in ("left", "right") or self.dock:
            self._detach_to_window(serial)
        dpr = self._dpr()
        self._bars()
        self._drag = {"serial": serial,
                      "x": gpos.x() * dpr, "y": gpos.y() * dpr,
                      "rect": tuple(self._mirror_rect)}

    def _detach_to_window(self, serial: str) -> None:
        """把贴靠状态的画面原位摘下来，变成普通窗口，之后拖动按窗口逻辑走。"""
        x0, y0, x1, y1 = self._mirror_rect
        self._release_dock()
        self._edge = "window"
        self._fill = False
        rec = self.sessions.get(serial)
        if rec:
            rec["docked"] = False
            rec["fill"] = False
        self._layout_floating(serial, (x0, y0, x1, y1))
        self.append_log("已从贴靠切换为窗口模式")

    def _drag_move(self, gpos) -> None:
        if not self._drag:
            return
        dpr = self._dpr()
        dx = int(gpos.x() * dpr) - int(self._drag["x"])
        dy = int(gpos.y() * dpr) - int(self._drag["y"])
        x0, y0, x1, y1 = self._drag["rect"]
        w, h = x1 - x0, y1 - y0
        mon = self._monitor
        nx = max(mon[0] - w + 100, min(mon[2] - 100, x0 + dx))
        ny = max(mon[1], min(mon[3] - 80, y0 + dy))
        rect = (nx, ny, nx + w, ny + h)
        self._drag["ghost"] = rect
        self._place(self._ghost, rect, visible=True)

    def _drag_end(self, gpos) -> None:
        if not self._drag:
            return
        self._drag_move(gpos)
        drag = self._drag
        self._drag = None
        if self._ghost:
            self._ghost.hide()
        rect = drag.get("ghost") or drag["rect"]
        serial = drag["serial"]
        mon = self._monitor
        width = rect[2] - rect[0]
        cx = (rect[0] + rect[2]) // 2
        span = mon[2] - mon[0]
        if cx <= mon[0] + span * 0.30:
            self._apply_edge(serial, "left", width=width)
        elif cx >= mon[2] - span * 0.30:
            self._apply_edge(serial, "right", width=width)
        else:
            self._layout_floating(serial, rect)

    # ---------------------------------------------------------- 动作
    def _send_key(self, code: int) -> None:
        serial = self._target_serial()
        rec = self.sessions.get(serial)
        if not rec:
            self.append_log("没有在投屏的设备")
            return
        did = getattr(rec["session"], "display_id", 0)
        args = ["shell", "input"]
        if did:
            args += ["-d", str(did)]
        args += ["keyevent", str(code)]
        names = {KEY_BACK: "返回", KEY_HOME: "主页", KEY_RECENT: "菜单"}
        self.append_log(f"按键 {names.get(code, code)}" + (f" → display {did}" if did else ""))
        self._run(lambda: adbkit.adb(args, serial=serial, timeout=10))

    def _bar_mode(self, mode: str) -> None:
        for i in range(self.mode_combo.count()):
            if self.mode_combo.itemData(i) == mode:
                self.mode_combo.setCurrentIndex(i)
                break
        self.switch_mode()

    def _open_quality_popup(self) -> None:
        """按键条 / 主界面的「画质」：弹标准对话框设预设、分辨率、帧率、码率。"""
        pop = QualityPopup(self)
        pop.applied.connect(self._apply_quality)
        pop.setStyleSheet(theme.window_qss(theme.palette(self._theme_mode)))
        pop.load(self.preset_combo.currentText(),
                 int(self.size_combo.currentData() or 0),
                 int(self.fps_combo.currentData() or 60),
                 str(self.bitrate_combo.currentData() or "8M"),
                 str(self.codec_combo.currentData() or "h264"),
                 int(self.orient_combo.currentData() or 0))
        pop.adjustSize()
        w, h = pop.width(), pop.height()
        if self._bar_rect:                 # 有按键条就贴着它弹
            dpr = self._dpr()
            bar = [v / dpr for v in self._bar_rect]
            mon = [v / dpr for v in self._fs_edges()]
            if self._bar and self._bar.is_horizontal:
                x = bar[0] + 8
                y = bar[3] + 6 if bar[1] < mon[1] + 100 else bar[1] - h - 6
            else:
                x = bar[2] + 6 if bar[0] < mon[0] + 100 else bar[0] - w - 6
                y = bar[1] + 60
        else:                              # 没投屏就居中在主窗口上
            g = self.frameGeometry()
            x, y = g.center().x() - w // 2, g.center().y() - h // 2
            mon = [v / self._dpr() for v in self._fs_edges()]
        x = max(mon[0] + 8, min(x, mon[2] - w - 8))
        y = max(mon[1] + 8, min(y, mon[3] - h - 8))
        pop.move(int(x), int(y))
        pop.exec()

    def _apply_quality(self, preset_name: str, size: int, fps: int, bitrate: str,
                       codec: str = "h264", orient: int = 0) -> None:
        # 未注册：画质小窗里选到超过基础档的档位，同样提示，并落到基础档
        if not self.pro and (size > lic.FREE_SIZE or parse_mb(bitrate) > lic.FREE_BITRATE_MAX
                             or codec != lic.FREE_CODEC):
            self._need_pro("4K / 高码率 / H.265 画质")
            size = min(size, lic.FREE_SIZE)
            bitrate = lic.FREE_BITRATE
            codec = lic.FREE_CODEC
        widgets = (self.preset_combo, self.size_combo, self.fps_combo,
                   self.bitrate_combo, self.codec_combo, self.orient_combo)
        for w in widgets:
            w.blockSignals(True)
        idx = self.preset_combo.findText(preset_name)
        if idx < 0:                       # 「自定义」没有同名项时按实际数值写回
            for i in range(self.preset_combo.count()):
                if self.preset_combo.itemText(i).startswith("自定义"):
                    idx = i
                    break
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        idx = self.size_combo.findData(size)
        self.size_combo.setCurrentIndex(idx if idx >= 0 else 0)
        idx = self.fps_combo.findData(fps)
        self.fps_combo.setCurrentIndex(idx if idx >= 0 else 2)
        idx = self.bitrate_combo.findData(bitrate)
        self.bitrate_combo.setCurrentIndex(max(0, idx))
        idx = self.codec_combo.findData(codec)
        self.codec_combo.setCurrentIndex(max(0, idx))
        idx = self.orient_combo.findData(orient)
        self.orient_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.cfg["display_orientation"] = int(orient or 0)
        for w in widgets:
            w.blockSignals(False)
        self._update_quality_warn()
        self.append_log(f"画质：{self.size_combo.currentText()} / {fps}fps / {bitrate} / "
                        f"{self.codec_combo.currentText()} / {self.orient_combo.currentText()}")
        self._live_apply("画质")

    # ---------------------------------------------------------- 全屏
    def _fs_edges(self):
        mon = win32dock.monitor_rects(int(self.winId()))[0]
        return mon

    def _toggle_fullscreen(self) -> None:
        if self._fs:
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def _enter_fullscreen(self) -> None:
        serial = self._target_serial()
        rec = self.sessions.get(serial)
        if not rec or not rec.get("hwnd"):
            self.append_log("先开始投屏再进全屏")
            return
        mon = self._fs_edges()
        self._overlay_top(True)
        self._set_orientation()
        self._fs_prev = (self._edge, tuple(self._mirror_rect or (0, 0, 0, 0)))
        self._fs = True
        self._show_bars(False)
        self._place_rz(None)
        self._mirror_rect = (mon[0], mon[1], mon[2], mon[3])
        self._edge = "fullscreen"
        self._place_video(rec)
        self.append_log("全屏：鼠标移到屏幕边缘呼出菜单，按「窗口」退出")

    def _exit_fullscreen(self, restore_widget: bool = True) -> None:
        self._fs = False
        serial = self._target_serial()
        edge, rect = self._fs_prev or ("window", None)
        self._fs_prev = None
        self._show_bars(False)
        if not restore_widget or serial not in self.sessions:
            self._edge = edge
            self._mark_bar()
            return
        if edge in ("left", "right"):
            w = rect[2] - rect[0] if rect and rect[2] > rect[0] else 0
            self._apply_edge(serial, edge, width=w)
        elif edge == "full":
            self._layout_fullscreen(serial)
        else:
            self._layout_floating(serial)

    def _fs_watch(self) -> None:
        """全屏时盯鼠标：靠边就把菜单条拉出来，离开就收起。"""
        if not self._fs or not self.sessions:
            return
        mon = self._fs_edges()
        try:
            cx, cy = win32dock.cursor_pos()
        except Exception:
            return
        zone = int(round(6 * self._dpr()))
        side = ""
        if cx <= mon[0] + zone:
            side = "left"
        elif cx >= mon[2] - zone:
            side = "right"
        elif cy <= mon[1] + zone:
            side = "top"
        elif cy >= mon[3] - zone:
            side = "bottom"
        if side:
            if side != self._fs_side or not self._bar or not self._bar.isVisible():
                self._fs_side = side
                self._show_fs_bar(side)
        elif self._bar and self._bar.isVisible() and self._bar_rect:
            b = self._bar_rect
            if (cx < b[0] - 30 or cx > b[2] + 30
                    or cy < b[1] - 30 or cy > b[3] + 30):
                self._bar.hide()
                self._grip and self._grip.hide()

    def _show_fs_bar(self, side: str) -> None:
        self._bars()
        mon = self._fs_edges()
        horizontal = side in ("top", "bottom")
        self._bar.set_orientation(horizontal)
        self._bar.setMinimumSize(1, 1)
        thick = self._bar_px()
        g = max(8, int(round(8 * self._dpr())))
        if side == "left":
            rect = (mon[0], mon[1], mon[0] + thick, mon[3])
        elif side == "right":
            rect = (mon[2] - thick, mon[1], mon[2], mon[3])
        elif side == "top":
            rect = (mon[0], mon[1], mon[2], mon[1] + thick)
        else:
            rect = (mon[0], mon[3] - thick, mon[2], mon[3])
        self._bar_rect = rect
        self._place(self._bar, rect, visible=True)
        try:
            win32dock.raise_window(int(self._bar.winId()))
        except Exception:
            pass
        if self._grip:
            self._grip.hide()
        self._mark_bar()

    def _set_orientation(self) -> None:
        """手机竖排贴两侧；平板/盒子横排贴上下。"""
        mode = self.mode_combo.currentData()
        self._bars()
        self._bar.set_orientation(mode in ("tv", "tablet"))

    def _bar_edge(self, edge: str) -> None:
        serial = self._target_serial()
        if serial not in self.sessions:
            return
        if edge == "window":
            self._layout_floating(serial)
        else:
            self._apply_edge(serial, edge)

    def _on_hotkey(self, action: str) -> None:
        if action == "stop":
            self.stop_all()
            return
        if action in ("desktop", "phone", "virtual"):
            mode = {"desktop": "mirror", "phone": "mirror", "virtual": "virtual"}[action]
            for i in range(self.mode_combo.count()):
                if self.mode_combo.itemData(i) == mode:
                    self.mode_combo.setCurrentIndex(i)
                    break
            self.switch_mode()
        else:
            self._bar_edge(action)

    def _update_rows(self) -> None:
        running = bool(self.sessions)
        for b in (self.btn_stop, self.btn_stop_all, self.btn_switch):
            b.setEnabled(running)

    def stop_serial(self, serial: str) -> None:
        if not serial or serial not in self.sessions:
            return
        rec = self.sessions.pop(serial)
        rec["session"].stop()
        if self._active_serial == serial:
            self._active_serial = next(iter(self.sessions), "")
        if rec.get("docked"):
            self._release_dock()
        self._show_bars(False)
        saved = self._desktop_saved.pop(serial, None)
        if saved:
            try:
                adbkit.desktop_restore(serial, saved)
                self.append_log("已还原手机的桌面模式开关")
            except Exception as exc:  # noqa: BLE001
                self.append_log(f"还原桌面开关失败：{exc}")
        self.append_log(f"已停止：{serial}")
        self._update_rows()
        win32dock.refresh_cursor()

    def stop_all(self) -> None:
        for serial in list(self.sessions):
            self.stop_serial(serial)

    def switch_mode(self) -> None:
        serial = self._target_serial()
        if not serial or serial not in self.sessions:
            self.start_mirror()
            return
        self._save_cfg()
        # 不先停旧会话：先起新的，等新画面接上再把旧的收掉，中间不露桌面、不闪黑
        self._freeze_begin(serial)
        self._restart_serial(serial)

    def _restart_serial(self, serial: str) -> None:
        idx = self.device_combo.findData(serial)
        if idx >= 0:
            self.device_combo.setCurrentIndex(idx)
        self.start_mirror(replace=True)

    # -------------------------------------------------- 重启遮罩（减少花屏 / 闪黑）
    def _freeze_begin(self, serial: str) -> None:
        """抓一张当前投屏窗口的画面，盖在原位置，等新会话接上再撤掉。"""
        rec = self.sessions.get(serial) or {}
        hwnd = int(rec.get("hwnd") or 0)
        if not hwnd:
            return
        try:
            r = win32dock.window_rect(hwnd)
            if not r or (r[2] - r[0]) < 40 or (r[3] - r[1]) < 40:
                return
            scr = QtGui.QGuiApplication.primaryScreen()
            pm = scr.grabWindow(hwnd) if scr else None
            if pm is None or pm.isNull():
                return
            img = pm.toImage()
            if img.width() < 8 or img.height() < 8:
                return
            # 全黑说明没抓到（GPU 直出），宁可不盖也别盖一块黑
            bright = 0
            nx, ny = 8, 8
            for iy in range(ny):
                for ix in range(nx):
                    c = img.pixelColor(int(img.width() * (ix + 0.5) / nx),
                                       int(img.height() * (iy + 0.5) / ny))
                    if c.red() + c.green() + c.blue() > 30:
                        bright += 1
            if bright < 4:
                return
            if self._freeze is None:
                self._freeze = QtWidgets.QLabel(
                    None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
                self._freeze.setScaledContents(True)
                self._freeze.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                self._freeze_timer = QtCore.QTimer(self)
                self._freeze_timer.setSingleShot(True)
                self._freeze_timer.timeout.connect(self._freeze_hide)
            dpr = self._dpr()
            self._freeze.setPixmap(pm)
            self._freeze.setGeometry(int(r[0] / dpr), int(r[1] / dpr),
                                     max(1, int((r[2] - r[0]) / dpr)),
                                     max(1, int((r[3] - r[1]) / dpr)))
            self._freeze.show()
            self._freeze.raise_()
            self._freeze_timer.start(8000)      # 保险：万一新会话没起来也别挡着
        except Exception:
            return

    def _freeze_end(self, delay_ms: int = 700) -> None:
        if getattr(self, "_freeze", None) is not None:
            QtCore.QTimer.singleShot(delay_ms, self._freeze_hide)

    def _freeze_hide(self) -> None:
        if getattr(self, "_freeze_timer", None) is not None:
            self._freeze_timer.stop()
        if getattr(self, "_freeze", None) is not None:
            was = self._freeze.isVisible()
            self._freeze.hide()
            if was:
                win32dock.refresh_cursor()

    def _retire_old(self, old: dict) -> None:
        """新会话已经接上，把上一路旧进程收掉。"""
        try:
            old["session"].stop()
        except Exception:
            pass

    def _rotate_display(self) -> None:
        """顺时针转 90°：0 → 90 → 180 → 270。只转电脑上看到的画面，手机不动。"""
        serial = self._target_serial()
        if not serial or serial not in self.sessions:
            self.append_log("先开始投屏，再点“旋转”。")
            return
        cur = int(self.cfg.get("display_orientation", 0) or 0)
        nxt = (cur + 90) % 360
        self.cfg["display_orientation"] = nxt
        if getattr(self, "orient_combo", None) is not None:
            i = self.orient_combo.findData(nxt)
            self.orient_combo.blockSignals(True)
            self.orient_combo.setCurrentIndex(i if i >= 0 else 0)
            self.orient_combo.blockSignals(False)
        self._save_cfg()
        name = {0: "0°（正）", 90: "90°（横屏·顺时针）",
                180: "180°（倒立）", 270: "270°（横屏·逆时针）"}[nxt]
        self.append_log(f"画面旋转：{name}")
        self.switch_mode()

    # -------------------------------------------------- 设置改完立刻生效
    def _live_apply(self, what: str) -> None:
        """改设置就马上照做：正在投屏就热重启一次；没投屏只保存。"""
        self._pending_live[what] = True
        self._save_cfg()
        if self._live_timer is None:
            self._live_timer = QtCore.QTimer(self)
            self._live_timer.setSingleShot(True)
            self._live_timer.timeout.connect(self._do_live_apply)
        self._live_timer.start(450)      # 防抖：一次改好几项只重启一次

    def _do_live_apply(self) -> None:
        names = "、".join(self._pending_live.keys()) or "设置"
        self._pending_live.clear()
        serial = self._target_serial()
        if serial and serial in self.sessions:
            self.append_log(f"{names} 已生效（重启画面）")
            self.switch_mode()
        else:
            self.append_log(f"{names} 已保存，下次投屏生效")

    def _relayout_now(self, what: str) -> None:
        """只改布局（宽度、贴靠位置），不用重连视频。"""
        self._save_cfg()
        serial = self._target_serial()
        rec = self.sessions.get(serial)
        if not rec or not rec.get("hwnd"):
            self.append_log(f"{what} 已保存")
            return
        options = self._read_options()
        self._mirror_w = self._mirror_width(serial, options)
        if rec.get("fill"):
            self._layout_fullscreen(serial)
        elif self._edge in ("left", "right"):
            self._apply_edge(serial, self._edge)
        else:
            self._layout_floating(serial, rect_phys=self._mirror_rect)
        self.append_log(f"{what} 已生效")

    def _apply_topmost_now(self, _checked: bool = False) -> None:
        """置顶开关：直接改窗口层级，不重启画面。"""
        self._save_cfg()
        rec = self.sessions.get(self._target_serial()) or {}
        hwnd = int(rec.get("hwnd") or 0)
        if not hwnd:
            return
        top = self.chk_top.isChecked()
        try:
            r = win32dock.window_rect(hwnd)
            if self._edge in ("left", "right") or rec.get("fill"):
                win32dock.place(hwnd, r, topmost=True)
            else:
                win32dock.place(hwnd, r, topmost=top, no_raise=not top)
        except Exception:
            pass
        self.append_log("置顶：" + ("开" if top else "关"))

    def on_session_exited(self, serial: str, rc: int) -> None:
        if self._quitting or serial not in self.sessions:
            return
        self.stop_serial(serial)
        if self.chk_reconnect.isChecked() and self._reconnect_count.get(serial, 0) < 3:
            self._reconnect_count[serial] = self._reconnect_count.get(serial, 0) + 1
            self.append_log(f"3 秒后第 {self._reconnect_count[serial]} 次重连 …")
            QtCore.QTimer.singleShot(3000, lambda: self._restart_serial(serial))

    # ============================================================ 退出
    def quit_app(self) -> None:
        self._quitting = True
        self.stop_all()
        self._release_dock()
        self._show_bars(False)
        self._save_cfg()
        try:
            self.hotkeys.unregister_all()
        except Exception:
            pass
        self.tray.hide()
        win32dock.refresh_cursor()
        QtWidgets.QApplication.instance().quit()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        if self.tray.isVisible() and not self._quitting:
            event.ignore()
            self.hide()
            self.tray.showMessage("手机投屏", "已最小化到托盘，投屏继续运行。",
                                  QtWidgets.QSystemTrayIcon.Information, 3000)
            return
        self._quitting = True
        self.stop_all()
        self._release_dock()
        event.accept()






