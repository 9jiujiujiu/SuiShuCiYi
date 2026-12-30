# -*- coding: utf-8 -*-
"""Reads the Windows taskbar input indicator to know whether the active IME is in
Chinese or English mode. The UIA element is cached; reading its Name afterwards
takes well under a millisecond (verified on Windows 11 26200)."""
import logging
import threading
import time

log = logging.getLogger("sscy")


class InputModeWatcher(threading.Thread):
    """Owns the app's single UIA thread.

    Besides polling the taskbar input indicator it also drives the optional
    FocusInspector (``focus_inspector.service(auto)``), because the
    uiautomation package's COM client must only ever be used from one thread.
    """
    def __init__(self, stop_event: threading.Event, focus_inspector=None):
        super().__init__(name="InputModeWatcher", daemon=True)
        self.stop_event = stop_event
        self._focus = focus_inspector
        self._lock = threading.Lock()
        self._mode = None          # 'zh' | 'en' | None
        self._stamp = 0.0
        self._indicator = None
        self._last_find = 0.0
        self._unknown_count = 0

    # -- public API ---------------------------------------------------------
    @property
    def mode(self):
        with self._lock:
            return self._mode

    @property
    def stamp(self):
        with self._lock:
            return self._stamp

    def is_chinese(self):
        return self.mode == "zh"

    def is_english(self):
        return self.mode == "en"

    # -- implementation -----------------------------------------------------
    def run(self):
        auto = None
        last_raw = None
        warned_missing = False
        while not self.stop_event.is_set():
            if auto is None:
                try:
                    import uiautomation as auto_mod
                    # Retain the initializer object: it uninitializes COM in __del__.
                    self._uia_init = auto_mod.UIAutomationInitializerInThread()
                    self._auto = auto_mod
                    auto = auto_mod
                    log.info("input mode watcher started")
                except Exception:
                    # COM/UIA can be momentarily unavailable at logon; keep retrying
                    # instead of leaving the app permanently stuck in auto mode.
                    log.exception("input mode watcher init failed; retrying")
                    self.stop_event.wait(0.8)
                    continue
            try:
                if self._indicator is None:
                    now = time.monotonic()
                    if now - self._last_find > 1.5:
                        self._last_find = now
                        self._indicator = self._find_indicator(auto)
                        if self._indicator is None and not warned_missing:
                            warned_missing = True
                            log.info("input indicator not found yet; retrying")
                        elif self._indicator is not None:
                            warned_missing = False
                if self._indicator is not None:
                    name = self._indicator.Name or ""
                    if name != last_raw:
                        last_raw = name
                        log.info("input indicator name=%r", name)
                    m = self._interpret(name)
                    if m is not None:
                        self._unknown_count = 0
                        with self._lock:
                            if m != self._mode:
                                self._mode = m
                                self._stamp = time.monotonic()
                                log.info("ime mode -> %s", m)
                    else:
                        # Unknown wording (new Windows build / third-party IME):
                        # don't keep a stale mode forever; fall back to auto-detect.
                        self._unknown_count += 1
                        if self._unknown_count >= 6:
                            self._unknown_count = 0
                            with self._lock:
                                if self._mode is not None:
                                    self._mode = None
                                    self._stamp = time.monotonic()
                                    log.info("ime mode -> unknown (unrecognized indicator name)")
            except Exception:
                # The tray can be rebuilt (explorer restart); rediscover later.
                log.exception("input mode watcher error")
                self._indicator = None
            if self._focus is not None:
                try:
                    self._focus.service(auto)
                except Exception:
                    log.exception("focus inspector error")
            self.stop_event.wait(0.05)

    @staticmethod
    def _interpret(name: str):
        s = (name or "").lower()
        # Windows 11 zh-CN taskbar input indicator; builds differ: 英文模式/英语模式, 中文模式/汉语模式.
        if "英文模式" in name or "英语模式" in name or "english mode" in s:
            return "en"
        if "中文模式" in name or "汉语模式" in name or "chinese mode" in s:
            return "zh"
        # Some builds only expose the language itself in the tooltip.
        if "英语(美国)" in name or "英语（美国）" in name or "english (united states)" in s:
            return "en"
        if "微软拼音" in name or "microsoft pinyin" in s:
            return "zh"
        return None

    def _find_indicator(self, auto):
        root = auto.GetRootControl()
        tray = root.Control(searchDepth=1, ClassName="Shell_TrayWnd")
        if not tray.Exists(0.2):
            return None
        target = None
        stack = [(tray, 0)]
        visited = 0
        while stack and visited < 400:
            ctrl, depth = stack.pop()
            visited += 1
            if depth > 9:
                continue
            try:
                for ch in ctrl.GetChildren():
                    nm = ch.Name or ""
                    cls = ch.ClassName or ""
                    if cls == "SystemTray.NormalButton" and (
                        "输入指示" in nm or "input indicator" in nm.lower()
                        or "中文模式" in nm or "英文模式" in nm
                        or "汉语模式" in nm or "英语模式" in nm
                    ):
                        return ch
                    stack.append((ch, depth + 1))
            except Exception:
                continue
        return target