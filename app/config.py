# -*- coding: utf-8 -*-
"""Small JSON config + autostart helpers."""
import json
import logging
import os
import winreg

from .paths import config_path, exe_path

log = logging.getLogger("sscy")


def _as_bool(value, default: bool = True) -> bool:
    """Coerce persisted values defensively (a hand-edited "false" must be False)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("false", "0", "0.0", "no", "off", ""):
            return False
        if s in ("true", "1", "1.0", "yes", "on"):
            return True
    return default

DEFAULTS = {
    "enabled": True,
    "autostart": True,
    "theme": "auto",          # auto | light | dark
    "card_scale": 1.0,        # floating card scale (0.80 - 1.40)
    "font_family": "",        # "" = default Segoe UI Variable / Microsoft YaHei UI
    "font_scale": 1.0,        # text size multiplier (0.85 - 1.35)
    "zh_candidates": 1,       # how many pinyin candidates to translate (default: first only)
    "en_linger_ms": 2600,     # English card stays briefly after the word ends
    "zh_linger_ms": 180,      # Chinese card hides quickly after the candidate is committed
    "show_meta": True,
    "show_forms": True,
}

CARD_SCALE_MIN, CARD_SCALE_MAX = 0.80, 1.40
FONT_SCALE_MIN, FONT_SCALE_MAX = 0.85, 1.35
ZH_CAND_MIN, ZH_CAND_MAX = 1, 5
EN_LINGER_MIN_MS, EN_LINGER_MAX_MS = 500, 8000

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "SuiShuCiYi"


def _clamp_float(value, lo, hi, default):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if v != v:  # NaN
        return default
    return max(lo, min(hi, v))


def _clamp_int(value, lo, hi, default):
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def sanitize(cfg: dict) -> dict:
    """Clamp / coerce persisted values so a hand-edited config can never break layout."""
    cfg["enabled"] = _as_bool(cfg.get("enabled", True), True)
    cfg["autostart"] = _as_bool(cfg.get("autostart", True), True)
    if cfg.get("theme") not in ("auto", "light", "dark"):
        cfg["theme"] = "auto"
    cfg["card_scale"] = round(_clamp_float(cfg.get("card_scale"), CARD_SCALE_MIN, CARD_SCALE_MAX, 1.0), 2)
    cfg["font_scale"] = round(_clamp_float(cfg.get("font_scale"), FONT_SCALE_MIN, FONT_SCALE_MAX, 1.0), 2)
    fam = cfg.get("font_family", "")
    cfg["font_family"] = fam.strip() if isinstance(fam, str) else ""
    cfg["zh_candidates"] = _clamp_int(cfg.get("zh_candidates"), ZH_CAND_MIN, ZH_CAND_MAX, 1)
    cfg["en_linger_ms"] = _clamp_int(cfg.get("en_linger_ms"), EN_LINGER_MIN_MS, EN_LINGER_MAX_MS, 2600)
    cfg["zh_linger_ms"] = _clamp_int(cfg.get("zh_linger_ms"), 60, 2000, 180)
    cfg["show_meta"] = _as_bool(cfg.get("show_meta", True), True)
    cfg["show_forms"] = _as_bool(cfg.get("show_forms", True), True)
    return cfg


def load_config():
    cfg = dict(DEFAULTS)
    p = config_path()
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k in DEFAULTS:
                    if k in data:
                        cfg[k] = data[k]
        except Exception:
            # Corrupt JSON must not brick startup: keep a copy for diagnosis and
            # continue with defaults (the next save rewrites a clean file).
            log.exception("config.json is unreadable; falling back to defaults")
            try:
                p.replace(p.with_suffix(".json.corrupt"))
            except OSError:
                pass
    cfg = sanitize(cfg)
    # Environment override used by the test harness.
    if os.environ.get("SSCY_TEST") == "1":
        cfg["autostart"] = False
    return cfg


def save_config(cfg) -> bool:
    """Atomic write; never let a disk/permission error crash the UI."""
    p = config_path()
    tmp = p.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
        return True
    except OSError:
        log.exception("failed to save config to %s", p)
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return False


def autostart_command() -> str:
    return f'"{exe_path()}" --tray'


def set_autostart(enabled: bool) -> bool:
    """Register/remove the current exe under HKCU Run. Safe to call without admin."""
    if os.environ.get("SSCY_TEST") == "1":
        return False
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE)
                except FileNotFoundError:
                    pass
        # Read back: never report success when the registry silently ignored us.
        return (autostart_registered() is True) if enabled else (autostart_registered() is False)
    except OSError:
        log.exception("failed to update autostart registry entry")
        return False


def autostart_registered() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_VALUE)
            return True
    except OSError:
        return False


def autostart_matches_current_exe() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, RUN_VALUE)
            return str(value).strip() == autostart_command()
    except OSError:
        return False