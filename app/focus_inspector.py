# -*- coding: utf-8 -*-
"""UIA inspector: focused control type, password flag and caret rect.

Caret geometry comes from the UI Automation TextPattern selection range, which
works in Edge/Chrome, Word, Notepad, WPF/WinForms text boxes and most classic
controls.

IMPORTANT: all uiautomation calls in this app must run on ONE thread. The
uiautomation package caches a process-wide COM client created in whichever
thread touches it first; calling that cached interface from a second thread
(especially an STA) randomly hangs the caller. So this class does not own a
thread: InputModeWatcher's UIA thread calls service() from its loop, while the
Qt controller just calls request()/get()/caret_for() on the cached snapshot.
"""
import threading
import time

from . import winutil

TEXT_TYPES = {"EditControl", "DocumentControl", "ComboBoxControl"}

# Rich-text editors embedded in web/Electron shells (Doubao's ProseMirror/tiptap,
# CodeMirror, Monaco, Ace) expose their focused editor as GroupControl with a
# descriptive ClassName instead of EditControl/DocumentControl.
TEXT_CLASS_HINTS = ("prosemirror", "tiptap", "codemirror", "monaco", "ace_editor")


class FocusInspector:
    def __init__(self, stop_event=None):
        self.stop_event = stop_event
        self._evt = threading.Event()
        self._lock = threading.Lock()
        self._info = {"fg": 0, "ts": 0.0, "caret": None, "pwd": False, "text": False, "type": "", "cls": ""}
        self._last_fg = -1
        self._last_poll = 0.0

    # -- API kept compatible with the old worker-thread class ----------------
    def start(self):
        return self

    def join(self, timeout=None):
        return None

    def request(self):
        self._evt.set()

    def get(self):
        with self._lock:
            return dict(self._info)

    def caret_for(self, fg: int, max_age: float = 1.5):
        info = self.get()
        if not info["fg"] or info["fg"] != fg:
            return None
        if time.monotonic() - info["ts"] > max_age:
            return None
        c = info.get("caret")
        if c and c.get("fg", fg) == fg:
            return c
        return None

    # -- called from the single UIA thread (InputModeWatcher) ----------------
    def service(self, auto):
        """Refresh the cached snapshot if a key asked for it, foreground changed,
        or 0.5 s elapsed since the last refresh."""
        requested = self._evt.is_set()
        fg = winutil.get_foreground()
        now = time.monotonic()
        if not requested and fg == self._last_fg and (now - self._last_poll) < 0.5:
            return
        if requested:
            self._evt.clear()
        self._last_fg = fg
        self._last_poll = now

        t0 = time.monotonic()
        info = {"fg": fg, "ts": t0, "caret": None, "pwd": False, "text": False, "type": "", "cls": ""}
        try:
            fe = auto.GetFocusedControl()
        except Exception:
            fe = None
        if fe is not None:
            try:
                info["type"] = fe.ControlTypeName or ""
            except Exception:
                info["type"] = ""
            try:
                info["cls"] = fe.ClassName or ""
            except Exception:
                info["cls"] = ""
            try:
                info["pwd"] = bool(fe.IsPassword)
            except Exception:
                info["pwd"] = False
            cls_l = info["cls"].lower()
            info["text"] = (info["type"] in TEXT_TYPES
                            or any(hint in cls_l for hint in TEXT_CLASS_HINTS))
            if info["text"] and not info["pwd"]:
                try:
                    tp = fe.GetPattern(auto.PatternId.TextPattern)
                except Exception:
                    tp = None
                if tp is not None:
                    try:
                        sels = tp.GetSelection()
                        if sels:
                            rects = sels[-1].GetBoundingRectangles()
                            if rects:
                                r = rects[-1]
                                left, top = float(r.left), float(r.top)
                                w, h = float(r.width()), float(r.height())
                                # A caret is a thin vertical bar; a full-control rect
                                # (returned when no caret is exposed) is rejected.
                                if 8 <= h <= 120 and w <= 14:
                                    info["caret"] = {
                                        "x": int(round(left + (w if w > 2 else 0))),
                                        "y": int(round(top)),
                                        "w": max(1, int(round(w))), "h": int(round(h)),
                                        "source": "uia", "fg": fg,
                                    }
                    except Exception:
                        pass
        info["ts"] = time.monotonic()
        with self._lock:
            self._info = info