"""离线授权：机器码 + 开通码。首次运行给 3 天完整档试用，之后回落到基础档。

说明：本机校验，不需要服务器。机器码由系统 MachineGuid + 用户名算出，
换电脑会变；开通码由作者用 keygen.py 生成。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import winreg
from pathlib import Path

import adbkit

SECRET = b"huoxingciwei-sponsor-2026-12"
TRIAL_DAYS = 3
PRICE = 20
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
# 基础档上限（未开通时自动收敛到这些值）
FREE_SIZE = 1080
FREE_BITRATE_MAX = 20          # 单位 M
FREE_BITRATE = "20M"
FREE_CODEC = "h264"


def _machine_guid() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Cryptography") as k:
            return str(winreg.QueryValueEx(k, "MachineGuid")[0])
    except Exception:
        return os.environ.get("COMPUTERNAME", "unknown")


def machine_id() -> str:
    raw = (_machine_guid() + "|" + os.environ.get("USERNAME", "")).encode()
    h = hashlib.sha256(raw).hexdigest().upper()
    return "-".join(h[i:i + 4] for i in (0, 4, 8, 12))


def make_code(mid: str) -> str:
    mac = hmac.new(SECRET, mid.replace("-", "").upper().encode(), hashlib.sha256).digest()
    n = int.from_bytes(mac[:8], "big")
    chars = []
    for _ in range(8):
        chars.append(_ALPHABET[n % 32])
        n //= 32
    s = "".join(chars)
    return f"{s[:4]}-{s[4:]}"


def verify_code(mid: str, code: str) -> bool:
    return bool(code) and make_code(mid) == code.strip().upper()


def _state_path() -> Path:
    return adbkit.app_root() / "license.json"


def _load() -> dict:
    try:
        p = _state_path()
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save(data: dict) -> None:
    try:
        _state_path().write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
    except Exception:
        pass


def trial_state() -> dict:
    """首次运行记下时间；返回剩余天数与是否已过期。"""
    data = _load()
    now = time.time()
    start = float(data.get("trial_start") or 0)
    if not start or start > now + 86400:      # 首次运行，或系统时间被往回拨
        start = now
        data["trial_start"] = start
        _save(data)
    used = max(0.0, now - start)
    left = TRIAL_DAYS * 86400 - used
    return {"days_left": max(0.0, left / 86400), "expired": left <= 0,
            "start": start, "pro": is_pro()}


def is_pro() -> bool:
    data = _load()
    code = data.get("code", "")
    return bool(code) and verify_code(machine_id(), code)


def activate(code: str) -> bool:
    if not verify_code(machine_id(), code):
        return False
    data = _load()
    data["code"] = code.strip().upper()
    data["activated_at"] = time.time()
    _save(data)
    return True
