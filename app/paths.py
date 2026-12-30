# -*- coding: utf-8 -*-
"""Filesystem locations for source runs and the packaged executable."""
import os
import sys
from pathlib import Path

APP_NAME = "随输词译"
APP_ID = "SuiShuCiYi"


def resource_dir() -> Path:
    """Directory holding resources/ and assets/ (PyInstaller _MEIPASS when frozen)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    override = os.environ.get("SSCY_DATA_DIR")
    if override:
        p = Path(override)
    else:
        base = os.environ.get("APPDATA") or str(Path.home())
        p = Path(base) / APP_ID
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return resource_dir() / "resources" / "dictionary.db"


def icon_path() -> Path:
    return resource_dir() / "assets" / "app.ico"


def config_path() -> Path:
    return data_dir() / "config.json"


def log_path() -> Path:
    return data_dir() / "app.log"


def exe_path() -> Path:
    """The real executable path for shortcuts / Run key (not the one-file temp dir)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    return Path(__file__).resolve().parent.parent / "SuiShuCiYi.exe"