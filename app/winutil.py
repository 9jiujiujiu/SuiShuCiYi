# -*- coding: utf-8 -*-
"""Thin Win32 helpers (DPI-aware coordinates, caret, monitor geometry, window styles)."""
import ctypes
import ctypes.wintypes as wt

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    dwmapi = ctypes.windll.dwmapi
except OSError:
    dwmapi = None


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wt.DWORD)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("flags", wt.DWORD),
        ("hwndActive", wt.HWND), ("hwndFocus", wt.HWND), ("hwndCapture", wt.HWND),
        ("hwndMenuOwner", wt.HWND), ("hwndMoveSize", wt.HWND), ("hwndCaret", wt.HWND),
        ("rcCaret", RECT),
    ]


LRESULT = ctypes.c_ssize_t
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

user32.GetForegroundWindow.restype = wt.HWND
user32.GetForegroundWindow.argtypes = []
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetGUIThreadInfo.restype = wt.BOOL
user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.GetWindowRect.restype = wt.BOOL
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(RECT)]
user32.GetClientRect.restype = wt.BOOL
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(RECT)]
user32.ClientToScreen.restype = wt.BOOL
user32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.MonitorFromWindow.restype = wt.HANDLE
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.MonitorFromPoint.restype = wt.HANDLE
user32.MonitorFromPoint.argtypes = [POINT, wt.DWORD]
user32.GetMonitorInfoW.restype = wt.BOOL
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetDpiForWindow.restype = wt.UINT
user32.GetDpiForWindow.argtypes = [wt.HWND]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.SetWindowPos.restype = wt.BOOL
user32.SetWindowPos.argtypes = [wt.HWND, wt.HANDLE, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]
user32.BringWindowToTop.restype = wt.BOOL
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetFocus.restype = wt.HWND
user32.SetFocus.argtypes = [wt.HWND]
user32.AttachThreadInput.restype = wt.BOOL
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
user32.IsIconic.restype = wt.BOOL
user32.IsIconic.argtypes = [wt.HWND]
kernel32.GetCurrentThreadId.restype = wt.DWORD
kernel32.GetCurrentThreadId.argtypes = []

try:
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _get_long = user32.GetWindowLongPtrW
    _set_long = user32.SetWindowLongPtrW
except AttributeError:
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    user32.SetWindowLongW.restype = ctypes.c_long
    user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
    _get_long = user32.GetWindowLongW
    _set_long = user32.SetWindowLongW

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TRANSPARENT = 0x00000020
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
SW_SHOWNOACTIVATE = 4


def get_foreground():
    return int(user32.GetForegroundWindow() or 0)


def get_window_rect(hwnd):
    if not hwnd:
        return None
    r = RECT()
    if not user32.GetWindowRect(int(hwnd), ctypes.byref(r)):
        return None
    if r.right <= r.left or r.bottom <= r.top:
        return None
    return (int(r.left), int(r.top), int(r.right), int(r.bottom))


def _monitor_info(hmon):
    if not hmon:
        return None
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return None
    return {
        "monitor": (int(mi.rcMonitor.left), int(mi.rcMonitor.top),
                    int(mi.rcMonitor.right), int(mi.rcMonitor.bottom)),
        "work": (int(mi.rcWork.left), int(mi.rcWork.top),
                 int(mi.rcWork.right), int(mi.rcWork.bottom)),
        "primary": bool(mi.dwFlags & 1),
    }


def monitor_info_for_window(hwnd):
    hmon = user32.MonitorFromWindow(int(hwnd or 0), 2)  # MONITOR_DEFAULTTONEAREST
    return _monitor_info(hmon)


def monitor_info_for_point(x, y):
    pt = POINT(int(x), int(y))
    hmon = user32.MonitorFromPoint(pt, 2)
    return _monitor_info(hmon)


def cursor_pos():
    pt = POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        return (int(pt.x), int(pt.y))
    return (0, 0)


def get_class_name(hwnd):
    sb = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(int(hwnd), sb, 256)
    return sb.value


def _gui_thread_info():
    fg = get_foreground()
    if not fg:
        return fg, None, 0
    pid = wt.DWORD(0)
    tid = user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
    gti = GUITHREADINFO()
    gti.cbSize = ctypes.sizeof(GUITHREADINFO)
    if not user32.GetGUIThreadInfo(tid, ctypes.byref(gti)):
        return fg, None, tid
    return fg, gti, tid


def win32_caret():
    """Caret reported by GetGUIThreadInfo (works for classic Win32 edit controls)."""
    fg, gti, _tid = _gui_thread_info()
    if gti is None or not gti.hwndCaret:
        return None
    rc = gti.rcCaret
    if rc.right < rc.left or rc.bottom < rc.top:
        return None
    if rc.right == rc.left and rc.bottom == rc.top:
        return None
    pt = POINT(rc.left, rc.top)
    if not user32.ClientToScreen(gti.hwndCaret, ctypes.byref(pt)):
        return None
    w = max(1, int(rc.right - rc.left))
    h = max(1, int(rc.bottom - rc.top))
    return {"x": int(pt.x), "y": int(pt.y), "w": w, "h": h, "source": "win32", "fg": fg}


def win32_password_focus():
    """Fast conservative check for classic Edit controls with ES_PASSWORD."""
    _fg, gti, _tid = _gui_thread_info()
    if gti is None or not gti.hwndFocus:
        return False
    cls = get_class_name(gti.hwndFocus).lower()
    if "edit" not in cls:
        return False
    style = _get_long(gti.hwndFocus, GWL_STYLE)
    return bool(style & 0x0020)  # ES_PASSWORD


def get_dpi_for_window(hwnd):
    try:
        dpi = user32.GetDpiForWindow(int(hwnd or 0))
        return int(dpi or 96)
    except Exception:
        return 96


def make_no_activate(hwnd):
    """Make a top-level window click-through, non-activating and absent from Alt+Tab."""
    hwnd = int(hwnd)
    ex = _get_long(hwnd, GWL_EXSTYLE)
    ex |= WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT
    ex &= ~WS_EX_APPWINDOW
    _set_long(hwnd, GWL_EXSTYLE, ex)


def show_no_activate(hwnd):
    user32.ShowWindow(int(hwnd), SW_SHOWNOACTIVATE)


def bring_to_front(hwnd):
    """Reliably pull our own (normal) window to the foreground, even from a tray click."""
    try:
        hwnd = int(hwnd)
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        topmost = ctypes.c_void_p(-1)      # HWND_TOPMOST
        not_topmost = ctypes.c_void_p(-2)  # HWND_NOTOPMOST
        flags = 0x0001 | 0x0002            # SWP_NOSIZE | SWP_NOMOVE
        user32.SetWindowPos(hwnd, topmost, 0, 0, 0, 0, flags | 0x0040)
        user32.SetWindowPos(hwnd, not_topmost, 0, 0, 0, 0, flags)
        fg = get_foreground()
        cur = kernel32.GetCurrentThreadId()
        fg_tid = int(user32.GetWindowThreadProcessId(fg, None)) if fg else 0
        attached = False
        if fg_tid and fg_tid != cur:
            attached = bool(user32.AttachThreadInput(cur, fg_tid, True))
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetFocus(hwnd)
        if attached:
            user32.AttachThreadInput(cur, fg_tid, False)
        return get_foreground() == hwnd
    except Exception:
        return False