# -*- coding: utf-8 -*-
"""Create / remove the desktop shortcut (随输词译.lnk) for the current install."""
import ctypes
import os
import sys
from pathlib import Path

from .paths import APP_NAME, exe_path, icon_path, resource_dir

CSIDL_DESKTOPDIRECTORY = 0x0010
SHGFP_TYPE_CURRENT = 0

SHORTCUT_DESC = "随输词译 - 随输随译的单词浮卡"


def desktop_dir() -> Path:
    """Real Desktop folder for the current user (respects folder redirection)."""
    override = os.environ.get("SSCY_DESKTOP_DIR")
    if override:
        return Path(override)
    try:
        buf = ctypes.create_unicode_buffer(520)
        rc = ctypes.windll.shell32.SHGetFolderPathW(None, CSIDL_DESKTOPDIRECTORY, None,
                                                    SHGFP_TYPE_CURRENT, buf)
        if rc == 0 and buf.value:
            return Path(buf.value)
    except Exception:
        pass
    return Path(os.environ.get("USERPROFILE") or str(Path.home())) / "Desktop"


def shortcut_path() -> Path:
    return desktop_dir() / f"{APP_NAME}.lnk"


def desktop_shortcut_exists() -> bool:
    try:
        return shortcut_path().exists()
    except OSError:
        return False


def _target_and_args():
    exe = exe_path()
    if exe.exists():
        return str(exe), ""
    if getattr(sys, "frozen", False):
        return sys.executable, ""
    # Running from source: point the shortcut at pythonw + launcher.py so it does
    # not open a console window.
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    launcher = resource_dir() / "launcher.py"
    return str(pyw if pyw.exists() else py), f'"{launcher}"'


def create_desktop_shortcut():
    """Returns (ok, message). message is the .lnk path on success, error text otherwise."""
    try:
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        ws = comtypes.client.CreateObject("WScript.Shell", dynamic=True)
        p = shortcut_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        target, args = _target_and_args()
        lnk = ws.CreateShortcut(str(p))
        lnk.TargetPath = target
        if args:
            lnk.Arguments = args
        exe = exe_path()
        lnk.WorkingDirectory = str(exe.parent if exe.exists() else resource_dir())
        ic = icon_path()
        if ic.exists():
            lnk.IconLocation = str(ic) + ",0"
        else:
            lnk.IconLocation = target + ",0"
        lnk.Description = SHORTCUT_DESC
        lnk.Save()
        if not p.exists():
            return False, "未生成快捷方式文件"
        return True, str(p)
    except Exception as exc:  # noqa: BLE001 - surface any COM/IO failure to the UI
        return False, str(exc)


def remove_desktop_shortcut():
    try:
        p = shortcut_path()
        if p.exists():
            p.unlink()
        return True, str(p)
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def refresh_shortcut_if_present() -> bool:
    """If the desktop shortcut exists but points to an old/moved exe, rewrite it.

    Returns True only when a stale shortcut was repaired.
    """
    try:
        p = shortcut_path()
        if not p.exists():
            return False
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitialize()
        except Exception:
            pass
        ws = comtypes.client.CreateObject("WScript.Shell", dynamic=True)
        lnk = ws.CreateShortcut(str(p))
        target, args = _target_and_args()
        cur_target = str(getattr(lnk, "TargetPath", "") or "")
        cur_args = str(getattr(lnk, "Arguments", "") or "")
        if cur_target == target and (not args or cur_args == args):
            return False
        ok, _msg = create_desktop_shortcut()
        return ok
    except Exception:
        return False