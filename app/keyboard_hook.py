# -*- coding: utf-8 -*-
"""Low-level keyboard hook (WH_KEYBOARD_LL). Listens only — never blocks a key.

The hook runs on its own thread with a message pump. Hook callbacks must return
quickly, so each key is translated to text here and pushed onto a thread-safe
queue that the Qt controller drains on a 15 ms timer. Before the first letter of
a possible Chinese composition is delivered, a tiny screenshot of the foreground
window is stashed in memory (used to find the Microsoft Pinyin candidate bar).
"""
import ctypes
import ctypes.wintypes as wt
import os
import queue
import threading
import time

from . import candidate_bar, winutil

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    imm32 = ctypes.windll.imm32
except OSError:
    imm32 = None

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012
LLKHF_INJECTED = 0x10


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.CallNextHookEx.argtypes = [wt.HANDLE, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.SetWindowsHookExW.restype = wt.HANDLE
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.UnhookWindowsHookEx.argtypes = [wt.HANDLE]
user32.GetMessageW.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.TranslateMessage.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = ctypes.c_ssize_t
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.PostThreadMessageW.restype = wt.BOOL
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetKeyboardLayout.restype = wt.HKL
user32.GetKeyboardLayout.argtypes = [wt.DWORD]
user32.ToUnicodeEx.restype = ctypes.c_int
user32.ToUnicodeEx.argtypes = [wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_ubyte),
                               wt.LPWSTR, ctypes.c_int, wt.UINT, wt.HKL]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetKeyState.restype = ctypes.c_short
user32.GetKeyState.argtypes = [ctypes.c_int]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetCurrentThreadId.restype = wt.DWORD
kernel32.GetCurrentThreadId.argtypes = []

VK_SHIFT, VK_CONTROL, VK_MENU, VK_CAPITAL = 0x10, 0x11, 0x12, 0x14
VK_LWIN, VK_RWIN = 0x5B, 0x5C
VK_ESCAPE, VK_RETURN, VK_SPACE, VK_BACK = 0x1B, 0x0D, 0x20, 0x08

# Keys whose release ends a pinyin composition (so the next letter needs a fresh pre-frame).
_RESET_KEYS = {VK_SPACE, VK_RETURN, VK_ESCAPE, 0x6C, 0x09,
               0xBE, 0xBC, 0xBA, 0xBD, 0xBF, 0xDB, 0xDD, 0xDC} | set(range(0x30, 0x3A))


def _allow_injected():
    # Remote-desktop / cloud-PC clients, on-screen keyboards and accessibility
    # tools deliver keystrokes with LLKHF_INJECTED set; accept them always.
    return True


class KeyboardHook(threading.Thread):
    def __init__(self, events: "queue.Queue", mode_getter=None, stop_event=None):
        super().__init__(name="KeyboardHook", daemon=True)
        self.events = events
        self.mode_getter = mode_getter or (lambda: None)
        self.stop_event = stop_event or threading.Event()
        self._thread_id = None
        self._hook = None
        self._lock = threading.Lock()
        self._pre = None
        self._pre_token = 0
        self._pre_ts = 0.0
        self._in_composition = False

    # -- called from the Qt thread ------------------------------------------
    def take_pre(self, token=None):
        """Return the pre-composition frame captured for the given token (or latest)."""
        with self._lock:
            pre = self._pre
            if token is not None and token != self._pre_token:
                return None
            self._pre = None
            return pre

    def drop_pre(self):
        with self._lock:
            self._pre = None

    def stop(self):
        tid = self._thread_id
        if tid:
            user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)

    # -- hook thread ---------------------------------------------------------
    def run(self):
        # Pay the one-time mss / GDI initialization cost on this thread now, so the
        # very first Chinese keystroke is not delayed by 150 ms.
        try:
            candidate_bar._sct().grab({"left": 0, "top": 0, "width": 8, "height": 8})
        except Exception:
            pass
        self._thread_id = kernel32.GetCurrentThreadId()
        proc = HOOKPROC(self._callback)
        self._proc_ref = proc
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, proc,
                                              kernel32.GetModuleHandleW(None), 0)
        if not self._hook:
            self.events.put(("hook_error", ctypes.get_last_error()))
            return
        self.events.put(("hook_ready", None))
        msg = wt.MSG()
        while not self.stop_event.is_set():
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret == 0 or ret == -1:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if not self.stop_event.is_set():
            # The hook message pump died unexpectedly; tell the UI so it can warn
            # the user instead of silently showing no cards.
            self.events.put(("hook_error", "message loop exited"))
        try:
            user32.UnhookWindowsHookEx(self._hook)
        except Exception:
            pass

    def _callback(self, n_code, w_param, l_param):
        if n_code >= 0 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
            try:
                self._on_keydown(l_param)
            except Exception:
                pass
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _keyboard_state_for(self, vk):
        state = (ctypes.c_ubyte * 256)()
        shift = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000) or vk == VK_SHIFT
        ctrl = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
        alt = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
        caps = bool(user32.GetKeyState(VK_CAPITAL) & 0x0001)
        if shift:
            state[VK_SHIFT] = 0x80
            state[0xA0] = 0x80  # VK_LSHIFT
        if caps:
            state[VK_CAPITAL] = 0x01
        return state, shift, ctrl, alt

    def _on_keydown(self, l_param):
        kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        vk = int(kb.vkCode)
        scan = int(kb.scanCode)
        injected = bool(kb.flags & LLKHF_INJECTED)
        if injected and not _allow_injected():
            return
        # Modifier keys themselves: report Shift so the controller can hide cards
        # while the user is switching IME mode.
        if vk in (0xA0, 0xA1, VK_SHIFT, 0xA2, 0xA3, VK_CONTROL, 0xA4, 0xA5):
            self.events.put(("modifier", vk))
            return
        state, shift, ctrl, alt = self._keyboard_state_for(vk)
        if vk in (VK_LWIN, VK_RWIN):
            self.events.put(("modifier", vk))
            return
        fg = winutil.get_foreground()
        pid = wt.DWORD(0)
        tid = user32.GetWindowThreadProcessId(fg, ctypes.byref(pid)) if fg else 0
        hkl = user32.GetKeyboardLayout(tid) if tid else None
        buf = ctypes.create_unicode_buffer(8)
        n = user32.ToUnicodeEx(vk, scan, state, buf, 8, 0, hkl) if hkl else 0
        ch = buf.value[:1] if n == 1 else ""
        # Fallback for layouts / timing where ToUnicodeEx refuses a letter.
        if not ch and 0x41 <= vk <= 0x5A and not ctrl and not alt:
            letter = chr(vk)
            caps = bool(user32.GetKeyState(VK_CAPITAL) & 1)
            ch = letter if (shift != caps) else letter.lower()
        is_alpha = ("a" <= ch.lower() <= "z") and len(ch) == 1
        # Pre-capture just before a new pinyin composition starts.
        if is_alpha and not ctrl and not alt and self.mode_getter() != "en":
            now = time.monotonic()
            with self._lock:
                if not self._in_composition or now - self._pre_ts > 12.0:
                    pre = candidate_bar.capture_foreground_pre()
                    self._pre = pre
                    self._pre_token += 1
                    self._pre_ts = now
                    self._in_composition = True
                token = self._pre_token
        else:
            token = self._pre_token
            with self._lock:
                if vk in _RESET_KEYS or (ctrl or alt or vk in (VK_LWIN, VK_RWIN)):
                    self._in_composition = False
                    self._pre = None
        self.events.put(("key", {
            "vk": vk, "ch": ch, "shift": shift, "ctrl": ctrl, "alt": alt,
            "injected": injected, "fg": fg, "pre_token": token,
            "pre_available": self._pre is not None and token == self._pre_token,
        }))