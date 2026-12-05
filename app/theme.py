"""配色：跟随 Windows 系统深色/浅色 + 系统主题色。"""
from __future__ import annotations

import winreg


def _reg(path: str, name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except Exception:
        return None


def system_is_dark() -> bool:
    v = _reg(r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
             "AppsUseLightTheme")
    return v == 0


def system_accent() -> str:
    """返回系统主题色 #RRGGBB，读不到就用默认青绿。"""
    raw = _reg(r"Software\Microsoft\Windows\DWM", "ColorizationColor")
    if isinstance(raw, int) and raw:
        r = (raw >> 16) & 0xFF
        g = (raw >> 8) & 0xFF
        b = raw & 0xFF
        if r + g + b > 60:  # 太黑就当没读到
            return f"#{r:02x}{g:02x}{b:02x}"
    return "#0f766e"


def _mix(c1: str, c2: str, t: float) -> str:
    a = tuple(int(c1[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(c2[i:i + 2], 16) for i in (1, 3, 5))
    out = tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))
    return "#%02x%02x%02x" % out


def palette(mode: str = "system") -> dict:
    """mode: system / dark / light"""
    dark = system_is_dark() if mode == "system" else (mode == "dark")
    accent = system_accent()

    if dark:
        p = {
            "dark": True,
            "accent": accent,
            "bar_bg": "#20242a",
            "bar_border": "#333a42",
            "bar_text": "#d9e1e8",
            "bar_hover": "#2c333a",
            "bar_active_text": "#ffffff",
            "bar_press": "#3a4149",
            "sep": "#353c44",
            "danger": "#ff8b8b",
            "danger_hover": "#3a2222",
            "win_bg": "#1b1f24",
            "card": "#23282e",
            "text": "#e6eaf0",
            "text_dim": "#9aa4af",
            "title": "#f2f5f8",
            "tab_bg": "#23282e",
            "input_bg": "#2a3037",
            "input_border": "#3a424a",
            "btn_bg": "#2a3037",
            "btn_hover": "#333a42",
            "btn_border": "#3d464f",
            "sel_bg": _mix(accent, "#000000", 0.55),
        }
    else:
        p = {
            "dark": False,
            "accent": accent,
            "bar_bg": "#fbfcfd",
            "bar_border": "#e2e7ec",
            "bar_text": "#33414e",
            "bar_hover": _mix(accent, "#ffffff", 0.90),
            "bar_active_text": "#ffffff",
            "bar_press": _mix(accent, "#ffffff", 0.78),
            "sep": "#e2e7ec",
            "danger": "#b23a3a",
            "danger_hover": "#fbecec",
            "win_bg": "#f6f7f9",
            "card": "#ffffff",
            "text": "#1f2937",
            "text_dim": "#6b7280",
            "title": "#111827",
            "tab_bg": "#f0f2f5",
            "input_bg": "#ffffff",
            "input_border": "#d1d5db",
            "btn_bg": "#ffffff",
            "btn_hover": "#eef1f5",
            "btn_border": "#d1d5db",
            "sel_bg": _mix(accent, "#ffffff", 0.88),
        }
    return p


def bar_qss(p: dict) -> str:
    return f"""
        #bar {{ background: {p['bar_bg']}; border-left: 1px solid {p['bar_border']}; }}
        QPushButton {{ background: transparent; border: none; border-radius: 8px;
                      color: {p['bar_text']}; font-size: 12px; padding: 3px 2px; }}
        QPushButton:hover {{ background: {p['bar_hover']}; color: {p['accent']}; }}
        QPushButton:pressed {{ background: {p['bar_press']}; }}
        QPushButton[active="true"] {{ background: {p['accent']}; color: {p['bar_active_text']}; }}
        QPushButton#danger {{ color: {p['danger']}; }}
        QPushButton#danger:hover {{ background: {p['danger_hover']}; color: {p['danger']}; }}
        QFrame#sep {{ background: {p['sep']}; max-height: 1px; max-width: 1px; border: none; }}
    """


def window_qss(p: dict) -> str:
    a = p["accent"]
    return f"""
        QMainWindow, QWidget {{ background-color: {p['win_bg']}; color: {p['text']};
                               font-family: 'Microsoft YaHei UI','微软雅黑','Segoe UI';
                               font-size: 13px; }}
        QLabel {{ background: transparent; }}
        QLabel#h1 {{ font-size: 18px; font-weight: 600; color: {p['title']}; }}
        QLabel#sub, QLabel#hint {{ color: {p['text_dim']}; font-size: 12px; }}
        QTabWidget::pane {{ border: 1px solid {p['input_border']}; border-radius: 8px;
                            background: {p['card']}; }}
        QTabBar::tab {{ background: {p['tab_bg']}; color: {p['text']}; padding: 6px 18px;
                        margin-right: 2px; border: 1px solid {p['input_border']};
                        border-bottom: none; border-top-left-radius: 6px;
                        border-top-right-radius: 6px; }}
        QTabBar::tab:selected {{ background: {p['card']}; color: {a}; font-weight: 600; }}
        QGroupBox {{ background: {p['card']}; border: 1px solid {p['input_border']};
                     border-radius: 8px; margin-top: 10px; padding: 10px 8px 8px 8px;
                     font-weight: 600; }}
        QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px;
                            color: {a}; }}
        QPushButton {{ color: {p['text']}; background: {p['btn_bg']}; padding: 6px 12px;
                       border: 1px solid {p['btn_border']}; border-radius: 6px; }}
        QPushButton:hover {{ background: {p['btn_hover']}; }}
        QPushButton:disabled {{ color: {p['text_dim']}; background: {p['tab_bg']}; }}
        QPushButton#primary {{ background: {a}; color: #ffffff; border: none;
                              font-weight: 600; padding: 8px 16px; }}
        QPushButton#primary:hover {{ background: {_mix(a, '#ffffff', 0.12)}; }}
        QLineEdit, QComboBox, QSpinBox {{ color: {p['text']}; background: {p['input_bg']};
                     padding: 4px 6px; border: 1px solid {p['input_border']};
                     border-radius: 5px; selection-background-color: {a};
                     selection-color: #ffffff; }}
        QComboBox QAbstractItemView {{ background: {p['input_bg']}; color: {p['text']};
                     selection-background-color: {p['sel_bg']}; selection-color: {a}; }}
        QCheckBox {{ color: {p['text']}; }}
        QCheckBox::indicator {{ width: 15px; height: 15px;
                     border: 1px solid {p['input_border']}; border-radius: 3px;
                     background: {p['input_bg']}; }}
        QCheckBox::indicator:checked {{ background: {a}; border-color: {a}; }}
        QTextEdit {{ border: 1px solid {p['input_border']}; border-radius: 6px;
                     color: {p['text']}; font-family: Consolas, monospace;
                     font-size: 12px; background: {p['input_bg']}; }}
    """
