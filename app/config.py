"""配置持久化（保存上次的设备和参数）。"""
from __future__ import annotations

import json
from pathlib import Path

import adbkit

DEFAULTS = {
    "last_serial": "",
    "wireless_host": "",
    "wireless_port": 5555,
    "max_size": 1080,
    "max_fps": 60,
    "bitrate": "8M",
    "codec": "h264",
    "audio": True,
    "virtual_display": False,
    "start_app": "",
    "control": True,
    "hw_input": False,
    "stay_awake": True,
    "turn_screen_off": False,
    "show_bar": True,
    "dock_edge": "right",     # off / left / right
    "dock_width": "auto",     # auto（按手机比例） / half（半屏） / custom
    "custom_width": 420,
    "auto_reconnect": True,
    "quality_preset": "流畅",
    "desktop_size": "1920x1080/160",
    "desktop_flex": True,
    "desktop_keep_apps": True,
    "desktop_notice": False,
    "theme": "system",        # system（跟随系统）/ dark / light
    "display_orientation": 0,  # 电脑端画面旋转：0 / 90 / 180 / 270（顺时针）
}


def config_path() -> Path:
    return adbkit.app_root() / "settings.json"


def load() -> dict:
    data = dict(DEFAULTS)
    try:
        p = config_path()
        if p.exists():
            data.update(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        pass
    # 迁移：1.4.0 起画面默认不置顶（点哪个窗口哪个到前面）
    if int(data.get("cfg_ver", 0)) < 140:
        data["topmost"] = False
        data["audio"] = True
        data["cfg_ver"] = 140
    return data


def save(data: dict) -> None:
    try:
        config_path().write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass

