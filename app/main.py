# -*- coding: utf-8 -*-
"""随输词译 — 输入英文字母或拼音时，在光标/候选框下方显示单词释义的轻量浮卡。

Single-process PySide6 app:
  * KeyboardHook   (thread)  WH_KEYBOARD_LL listener, never blocks keys
  * InputModeWatcher (thread) reads the taskbar input indicator (微软拼音 中/英)
  * FocusInspector (thread)  UIA focused-control type, password flag, caret rect
  * Controller     (Qt main thread)  token state machine + positioning
  * CardWindow     (Qt)      click-through Win11-style Fluent card
  * Tray icon                enable, autostart, theme, help, quit
"""
import logging
import os
import queue
import sys
import threading
import time

from PySide6.QtCore import QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from . import candidate_bar, config as cfgmod, shortcut as shortcut_mod, winutil
from .card_window import CardWindow, SHADOW, PAD_X, PAD_Y, read_system_theme
from .dictionary import Dictionary, DictionaryError
from .focus_inspector import FocusInspector
from .ime_mode import InputModeWatcher
from .keyboard_hook import KeyboardHook
from .paths import APP_NAME, icon_path, log_path, resource_dir

log = logging.getLogger("sscy")

VK_ESCAPE = 0x1B
VK_RETURN = 0x0D
VK_SPACE = 0x20
VK_BACK = 0x08
VK_TAB = 0x09
EN_DEBOUNCE = 0.085
ZH_FIRST_DELAY = 0.160
ZH_UPDATE_DEBOUNCE = 0.045
ZH_RETRY_DELAY = 0.120
EN_GAP = 8
ZH_GAP = 6
ZH_BELOW_EXTRA = 54   # logical px: gap + estimated candidate bar height when falling below
PREEDIT_H = 26        # logical px: one editor line when only the bar is known


def _dbg(msg):
    """Diagnostics for SSCY_DEBUG=1 (safe in windowed builds where stdout is None)."""
    if os.environ.get("SSCY_DEBUG") != "1":
        return
    try:
        from .paths import data_dir
        with open(data_dir() / "debug.log", "a", encoding="utf-8") as f:
            f.write("%.3f %s\n" % (time.monotonic(), msg))
    except Exception:
        pass
    try:
        if sys.stdout is not None:
            print("DEBUG " + msg, flush=True)
    except Exception:
        pass


def _apply_qt_palette(app, theme):
    try:
        app.setStyle("Fusion")
        if theme == "dark":
            pal = QPalette()
            bg, base, alt = QColor("#2B2B2B"), QColor("#232323"), QColor("#333333")
            text, disabled = QColor("#F3F3F3"), QColor("#8A8A8A")
            pal.setColor(QPalette.ColorRole.Window, bg)
            pal.setColor(QPalette.ColorRole.WindowText, text)
            pal.setColor(QPalette.ColorRole.Base, base)
            pal.setColor(QPalette.ColorRole.AlternateBase, alt)
            pal.setColor(QPalette.ColorRole.Text, text)
            pal.setColor(QPalette.ColorRole.Button, QColor("#323232"))
            pal.setColor(QPalette.ColorRole.ButtonText, text)
            pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#2B2B2B"))
            pal.setColor(QPalette.ColorRole.ToolTipText, text)
            pal.setColor(QPalette.ColorRole.Highlight, QColor("#3E7EA8"))
            pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
            pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled)
            pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled)
            pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled)
            app.setPalette(pal)
        else:
            app.setPalette(app.style().standardPalette())
    except Exception:
        log.exception("palette")


def _place_card(anchor, cw, ch, work, scale=1.0, margin=6.0):
    """Choose the visible card's top-left (physical px) for an anchor.

    Cards prefer sitting *above* the caret / pre-edit line so they never cover
    the IME candidate bar, the application's pre-edit line or the input area of
    chat windows. When only the candidate bar rectangle is known, the card sits
    just to the right of the bar; if there is no room there it moves above the
    pre-edit line, then below the bar. Everything is clamped into the work area.
    """
    wl, wt, wr, wb = work
    base = anchor.get("base")
    gap = 8.0 * scale
    if base == "bar" and "bar_right" in anchor:
        px = float(anchor["bar_right"]) + gap
        py = float(anchor["bar_top"])
        if px + cw > wr - margin:
            px = float(anchor["x"])
            py = float(anchor.get("above_y", anchor["bar_top"])) - PREEDIT_H * scale - ch
            if py < wt + margin:
                py = float(anchor["y"])
    else:
        above_y = anchor.get("above_y")
        px = float(anchor["x"])
        if above_y is not None:
            py = float(above_y) - ch
            if py < wt + margin:
                py = float(anchor["y"]) + float(anchor.get("below_extra", 0.0)) * scale
        else:
            py = float(anchor["y"])
    max_x = max(wl + margin, wr - cw - margin)
    max_y = max(wt + margin, wb - ch - margin)
    px = max(wl + margin, min(px, max_x))
    py = max(wt + margin, min(py, max_y))
    return px, py


class Controller(QObject):
    def __init__(self, app: QApplication, open_on_start: bool = False):
        super().__init__()
        self.app = app
        self._open_on_start = bool(open_on_start)
        self.cfg = cfgmod.load_config()
        self.enabled = bool(self.cfg.get("enabled", True))
        self.test_mode = os.environ.get("SSCY_TEST") == "1"
        self._mode_override = os.environ.get("SSCY_TEST_MODE_OVERRIDE", "") if self.test_mode else ""
        self.dictionary = Dictionary()
        self.card = CardWindow()
        self.stop_event = threading.Event()
        self.events = queue.Queue()
        self._settings = None

        self._token = None          # active typing token
        self._token_seq = 0
        self._display = None        # card currently on screen
        self._hide_at = None
        self._eval_due = None
        self._zh_show_due = None
        self._zh_update_due = None
        self._zh_pre = None         # (rect, pre_image) for candidate-bar detection
        self._zh_pre_attempts = 0
        self._shift_was_down = False
        self._alpha_in_shift = False
        self._last_fg = winutil.get_foreground()
        self._last_theme_check = 0.0
        self._theme_eff = self._effective_theme()
        self._last_tick_err = -1e9
        self._save_fail_warned = False
        self._tray_retries = 0

        # All uiautomation work (input indicator + focused control/caret) runs on
        # the mode_watcher thread: the uiautomation COM client is thread-bound and
        # using it from two threads at once can hang one of them at startup.
        self.focus = FocusInspector(self.stop_event)
        self.mode_watcher = InputModeWatcher(self.stop_event, focus_inspector=self.focus)
        self.hook = KeyboardHook(self.events, mode_getter=self._current_mode,
                                 stop_event=self.stop_event)
        self.mode_watcher.start()
        self.hook.start()

        _apply_qt_palette(self.app, self._theme_eff)
        self.card.set_style(self.cfg.get("card_scale", 1.0), self.cfg.get("font_scale", 1.0),
                            self.cfg.get("font_family", ""))
        self.card.set_theme(self._theme_eff)
        # Create the native window and DB caches now so the first lookup/card on
        # screen does not pay one-time initialization latency.
        try:
            winutil.make_no_activate(int(self.card.winId()))
        except Exception:
            pass
        self.card.warm_up(self._theme_eff)
        try:
            self.dictionary.lookup_en("apple")
            self.dictionary.lookup_zh("xuexi", 1)
        except Exception:
            pass

        self._tray = None
        self._tray_menu = None
        self._show_event = None
        if self._setup_tray():
            pass
        else:
            # Explorer/taskbar may not be ready yet at logon; retry for a while
            # before falling back to a visible settings window.
            self._schedule_tray_retry()
        self._ensure_autostart()
        if not self.test_mode:
            try:
                if shortcut_mod.refresh_shortcut_if_present():
                    log.info("repaired stale desktop shortcut")
            except Exception:
                log.exception("refresh desktop shortcut failed")
            self._start_show_listener()

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._timer.start(12)
        self.focus.request()
        if not self.test_mode:
            if getattr(self, "_open_on_start", False):
                # Manual launch (shortcut / exe double-click): show the settings
                # window so the user immediately sees the app is running.
                QTimer.singleShot(260, self.open_settings)
            else:
                # Autostart (`--tray`): stay quiet in the system tray.
                QTimer.singleShot(1800, self._first_hint)
        elif os.environ.get("SSCY_TEST_OPEN_SETTINGS") == "1":
            QTimer.singleShot(700, self.open_settings)

    # ------------------------------------------------------------------ theme
    def _current_mode(self):
        # Test harness hook: lets automated tests exercise both branches without
        # needing a physical Shift key to toggle 微软拼音.
        if self._mode_override in ("zh", "en"):
            return self._mode_override
        return self.mode_watcher.mode

    def _effective_theme(self):
        t = self.cfg.get("theme", "auto")
        if t in ("light", "dark"):
            return t
        return read_system_theme()

    def _refresh_theme(self, force=False):
        now = time.monotonic()
        if not force and now - self._last_theme_check < 1.2:
            return
        self._last_theme_check = now
        if self.cfg.get("theme", "auto") != "auto":
            return
        eff = read_system_theme()
        if eff != self._theme_eff:
            self._set_theme(eff, save=False)

    def _set_theme(self, theme, save=True):
        theme = "dark" if theme == "dark" else "light"
        self._theme_eff = theme
        _apply_qt_palette(self.app, theme)
        self.card.set_theme(theme)
        if self._display is not None:
            # Content was rebuilt at same size; keep the card where it is.
            disp = self._display
            tk = self._token
            if tk is not None and disp["token_id"] == tk["id"]:
                self._show_card_at(disp["anchor"], disp["kind"], tk, reuse=True)
        if self._settings is not None:
            self._settings.apply_theme(theme)
        if save:
            cfgmod.save_config(self.cfg)

    def _on_theme_action(self, action):
        val = action.data()
        self.cfg["theme"] = val
        cfgmod.save_config(self.cfg)
        self._last_theme_check = 0.0
        self._refresh_theme(force=True)
        if val in ("light", "dark") and val != self._theme_eff:
            self._set_theme(val)
        if self._settings is not None:
            self._settings.sync_from_cfg()

    # --------------------------------------------------------------- settings
    def _start_show_listener(self):
        """Listen for 'show settings' wake-ups sent by secondary launches."""
        try:
            k32 = _kernel32()
            self._show_event = k32.CreateEventW(None, False, False, SHOW_EVENT_NAME)
        except Exception:
            self._show_event = None
            return
        if self._show_event:
            self._show_timer = QTimer(self)
            self._show_timer.timeout.connect(self._poll_show_event)
            self._show_timer.start(180)

    def _poll_show_event(self):
        if not self._show_event:
            return
        try:
            if _kernel32().WaitForSingleObject(self._show_event, 0) == 0:
                log.info("show-settings signal received from another launch")
                self.open_settings()
        except Exception:
            pass

    def open_settings(self):
        """Show (or create) the Win11-style settings window."""
        try:
            self._reset_state(hide=True)
            if self._settings is None:
                from .settings_window import SettingsWindow
                self._settings = SettingsWindow(self)
            self._settings.sync_from_cfg()
            self._settings.apply_theme(self._theme_eff)
            self._settings.show()
            self._settings.raise_()
            self._settings.activateWindow()
            try:
                winutil.bring_to_front(int(self._settings.winId()))
            except Exception:
                pass
        except Exception as exc:  # noqa: BLE001
            log.exception("open_settings failed")
            QMessageBox.critical(None, APP_NAME, f"打开设置窗口失败：{exc}\n\n日志：{log_path()}")

    def _save_cfg(self) -> bool:
        """Persist config; surface a one-time warning instead of throwing from Qt slots."""
        ok = cfgmod.save_config(self.cfg)
        if ok:
            self._save_fail_warned = False
        elif not getattr(self, "_save_fail_warned", False):
            self._save_fail_warned = True
            log.error("failed to persist config; keeping in-memory settings")
            self._notify(APP_NAME, "设置已在本次运行中生效，但写入配置文件失败，重启后可能恢复默认。", 4000)
        return ok

    def update_settings(self, patch: dict):
        """Apply a batch of settings changes immediately and persist them."""
        if not patch:
            return
        self.cfg.update(patch)
        self.cfg = cfgmod.sanitize(self.cfg)
        self._save_cfg()
        self.enabled = bool(self.cfg.get("enabled", True))
        if getattr(self, "act_enable", None) is not None:
            self.act_enable.setChecked(self.enabled)
        if "enabled" in patch and not self.enabled:
            self._reset_state(hide=True)
        if "theme" in patch:
            self._last_theme_check = 0.0
            for a in getattr(self, "theme_actions", []):
                a.setChecked(a.data() == self.cfg.get("theme", "auto"))
            eff = self._effective_theme()
            if eff != self._theme_eff:
                self._set_theme(eff, save=False)
            elif self._settings is not None:
                self._settings.apply_theme(eff)
        if any(k in patch for k in ("card_scale", "font_scale", "font_family")):
            self.card.set_style(self.cfg.get("card_scale", 1.0), self.cfg.get("font_scale", 1.0),
                                self.cfg.get("font_family", ""))
            self._rerender_visible_card()
        if any(k in patch for k in ("show_meta", "show_forms", "zh_candidates")):
            self._rerender_visible_card()
        if "autostart" in patch:
            self.apply_autostart(bool(self.cfg.get("autostart", True)))
        if self._settings is not None:
            self._settings.sync_from_cfg()

    def reset_settings(self):
        """Restore appearance and input-assistance options to defaults (autostart untouched)."""
        patch = {k: v for k, v in cfgmod.DEFAULTS.items() if k not in ("autostart",)}
        self.update_settings(patch)

    def _rerender_visible_card(self):
        disp = self._display
        tk = self._token
        if disp is None or tk is None or disp.get("token_id") != tk.get("id"):
            return
        if disp.get("kind") == "en":
            data = self.dictionary.lookup_en(tk["text"])
            if data is None:
                return
            data["show_meta"] = bool(self.cfg.get("show_meta", True))
            data["show_forms"] = bool(self.cfg.get("show_forms", True))
            self.card.set_content(data, theme=self._theme_eff)
            self._show_card_at(disp["anchor"], "en", tk, reuse=True)
        else:
            data = self.dictionary.lookup_zh(tk["text"], self.cfg.get("zh_candidates", 1))
            if data is None:
                return
            self.card.set_content(data, theme=self._theme_eff)
            self._show_card_at(disp["anchor"], "zh", tk, reuse=True)

    def apply_autostart(self, checked: bool) -> bool:
        checked = bool(checked)
        ok = cfgmod.set_autostart(checked)
        if self.test_mode:
            ok = True
            self.cfg["autostart"] = checked
        elif ok:
            self.cfg["autostart"] = checked
        else:
            # Keep config in sync with what the registry really says.
            self.cfg["autostart"] = cfgmod.autostart_registered()
        self._save_cfg()
        if getattr(self, "act_autostart", None) is not None:
            self.act_autostart.setChecked(bool(self.cfg.get("autostart", False)))
        return ok

    # ------------------------------------------------------------------- tray
    def _make_icon(self):
        p = icon_path()
        if p.exists():
            ic = QIcon(str(p))
            if not ic.isNull():
                return ic
        pm = QPixmap(64, 64)
        pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#0F6CBD"))
        painter.drawRoundedRect(1, 1, 62, 62, 14, 14)
        painter.setPen(QColor("#FFFFFF"))
        f = painter.font()
        f.setPixelSize(38)
        f.setBold(True)
        painter.setFont(f)
        painter.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "译")
        painter.end()
        return QIcon(pm)

    def _setup_tray(self) -> bool:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log.warning("system tray unavailable")
            return False
        try:
            self._build_tray()
            return True
        except Exception:
            log.exception("failed to create tray icon")
            self._tray = None
            return False

    def _build_tray(self):
        self.tray_icon = self._make_icon()
        tray = QSystemTrayIcon(self.tray_icon, self)
        tray.setToolTip(APP_NAME + " · 随输随译的单词浮卡")
        menu = QMenu()
        menu.addAction("设置…", self.open_settings)
        menu.addSeparator()
        self.act_enable = QAction("启用翻译浮卡", menu, checkable=True)
        self.act_enable.setChecked(self.enabled)
        self.act_enable.triggered.connect(self._toggle_enabled)
        menu.addAction(self.act_enable)

        self.act_autostart = QAction("开机自动启动", menu, checkable=True)
        registered = cfgmod.autostart_registered() if not self.test_mode else bool(self.cfg.get("autostart", False))
        self.act_autostart.setChecked(registered)
        self.act_autostart.triggered.connect(self._toggle_autostart)
        menu.addAction(self.act_autostart)
        menu.addSeparator()

        theme_menu = menu.addMenu("主题")
        group = QActionGroup(theme_menu)
        group.setExclusive(True)
        self.theme_actions = []
        for val, label in (("auto", "跟随系统"), ("light", "浅色"), ("dark", "深色")):
            a = QAction(label, theme_menu, checkable=True)
            a.setData(val)
            a.setChecked(self.cfg.get("theme", "auto") == val)
            group.addAction(a)
            theme_menu.addAction(a)
            self.theme_actions.append(a)
        group.triggered.connect(self._on_theme_action)
        self.theme_group = group

        menu.addSeparator()
        menu.addAction("使用说明", self._show_help)
        menu.addAction("关于", self._show_about)
        menu.addSeparator()
        menu.addAction("退出", self._quit)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray
        self._tray_menu = menu
        return True

    def _schedule_tray_retry(self):
        if self.test_mode:
            return
        if self._tray_retries >= 6:
            # Still no tray (rare shell/Explorer failure): never leave an invisible
            # process with no way to open settings or quit.
            log.error("system tray still unavailable; falling back to settings window as main window")
            self.app.setQuitOnLastWindowClosed(True)
            self._open_on_start = True
            QTimer.singleShot(200, self.open_settings)
            QTimer.singleShot(700, lambda: QMessageBox.information(
                None, APP_NAME,
                "系统托盘暂时不可用，设置窗口将作为主窗口显示。\n"
                "关闭设置窗口会退出程序，可从桌面图标重新启动。"))
            return
        self._tray_retries += 1
        QTimer.singleShot(2500, self._retry_tray)

    def _retry_tray(self):
        if self._tray is not None:
            return
        if self._setup_tray():
            log.info("system tray available after %d retries", self._tray_retries)
            self._notify(APP_NAME, "已就绪：在任意输入框里输入英文单词或拼音试试看。\n单击托盘「译」图标可打开设置。", 4000)
        else:
            self._schedule_tray_retry()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                      QSystemTrayIcon.ActivationReason.DoubleClick):
            self.open_settings()

    def _notify(self, title, text, ms=3000):
        try:
            if self._tray is not None and self._tray.isVisible():
                self._tray.showMessage(title, text, self.tray_icon, ms)
        except Exception:
            pass

    def _toggle_enabled(self, checked):
        self.enabled = bool(checked)
        self.cfg["enabled"] = self.enabled
        cfgmod.save_config(self.cfg)
        if not self.enabled:
            self._reset_state(hide=True)
        if getattr(self, "act_enable", None) is not None:
            self.act_enable.setChecked(self.enabled)
        if self._settings is not None:
            self._settings.sync_from_cfg()

    def _toggle_autostart(self, checked):
        ok = self.apply_autostart(bool(checked))
        if not ok and not self.test_mode:
            # e.g. dev run where exe does not exist yet
            QMessageBox.information(None, APP_NAME, "未能写入开机启动项，请确认程序位于固定目录后重试。")
            self.act_autostart.setChecked(cfgmod.autostart_registered())
        if self._settings is not None:
            self._settings.sync_from_cfg()

    def _ensure_autostart(self):
        if self.test_mode:
            return
        if self.cfg.get("autostart", True):
            exe = cfgmod.exe_path()
            if exe.exists():
                ok = cfgmod.set_autostart(True)
                log.info("ensure autostart: exe=%s ok=%s registered=%s",
                         exe, ok, cfgmod.autostart_registered())
                if not ok:
                    self._notify(APP_NAME, "开机自启注册失败，可在设置中重新开启，或手动把快捷方式放入启动文件夹。", 5000)

    def _show_help(self):
        box = QMessageBox()
        box.setWindowTitle(APP_NAME + " · 使用说明")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText("随输词译使用说明")
        box.setInformativeText(
            "它不替换输入法，只是陪在光标旁的小卡片：\n\n"
            "• 英文：直接用微软拼音英文模式打字，浮卡出现在光标上方，显示音标、词性与多义项。\n"
            "• 中文：切到中文模式输入拼音，浮卡出现在光标上方（避开候选栏与输入区），"
            "默认只翻译选词栏第 1 个候选词的英文释义，可在设置里调整翻译数量。\n"
            "• 设置：单击托盘「译」图标（或右键 → 设置…）可调整浮卡大小、字体、字体大小、主题、"
            "翻译数量、开机自启与桌面图标。\n"
            "• Esc：立即隐藏浮卡；切换窗口时也会自动隐藏。\n\n"
            "浮卡不会抢焦点、不拦截按键，密码框内不会弹出。\n制作人：九九9九"
        )
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()

    def _show_about(self):
        QMessageBox.about(
            self._tray_menu or None, "关于 " + APP_NAME,
            f"<b>{APP_NAME}</b><br>输入即查的单词浮卡 · 英汉双向<br><br>"
            "离线词库：ECDICT（MIT）与 CC-CEDICT（CC BY-SA 4.0）<br>"
            "界面：Windows 11 Fluent 风格，Qt 6 / PySide6<br>"
            "制作人：九九9九"
        )

    def _first_hint(self):
        self._notify(APP_NAME, "已就绪：在任意输入框里输入英文单词或拼音试试看。\n单击托盘「译」图标可打开设置。", 4000)

    def quit_app(self):
        """Public quit entry (settings window button / tray menu)."""
        self._quit()

    def _quit(self):
        self.shutdown()
        self.app.quit()

    def shutdown(self):
        try:
            self._timer.stop()
        except Exception:
            pass
        try:
            if getattr(self, "_show_timer", None) is not None:
                self._show_timer.stop()
        except Exception:
            pass
        self.stop_event.set()
        try:
            self.hook.stop()
        except Exception:
            pass
        try:
            self.card.hide()
        except Exception:
            pass
        try:
            if self._settings is not None:
                self._settings.shutdown()
        except Exception:
            pass
        try:
            if self._tray is not None:
                self._tray.hide()
        except Exception:
            pass
        for th in (self.mode_watcher, self.focus, self.hook):
            try:
                th.join(timeout=0.4)
            except Exception:
                pass

    # ------------------------------------------------------------- state utils
    def _cancel_timers(self):
        self._eval_due = None
        self._zh_show_due = None
        self._zh_update_due = None
        self._zh_pre = None
        self._zh_pre_attempts = 0

    def _hide_card(self):
        if self.card.isVisible():
            self.card.hide()
        self._display = None
        self._hide_at = None

    def _reset_state(self, hide=True):
        self._token = None
        self._cancel_timers()
        if hide:
            self._hide_card()

    def _on_shift_down(self):
        # Hide immediately (also clears pinyin state); a new token can still start
        # while Shift is held for a capital letter.
        self._reset_state(hide=True)

    def _start_token(self, kind, fg, now, hook_token=None, auto=False):
        self._hide_card()
        self._token_seq += 1
        self._token = {
            "id": self._token_seq, "kind": kind, "text": "", "fg": fg,
            "started": now, "last_key": now, "auto": auto, "hook_token": hook_token,
        }
        self._cancel_timers()

    def _end_active_token(self, now, fast=False):
        tk = self._token
        self._token = None
        self._eval_due = None
        self._zh_show_due = None
        self._zh_update_due = None
        self._zh_pre = None
        if tk is None:
            if self._display is not None and fast:
                self._hide_at = now + 0.12
            return
        disp = self._display
        if disp is not None and disp["token_id"] == tk["id"]:
            self._hide_at = now + (0.12 if fast else (self.cfg.get("en_linger_ms", 2600) / 1000.0
                                                      if disp["kind"] == "en" else self.cfg.get("zh_linger_ms", 180) / 1000.0))
        else:
            self._hide_card()

    # ------------------------------------------------------------------ events
    def _tick(self):
        try:
            self._tick_inner()
        except Exception:
            # A failing slot must never kill the timer silently; log at most every 5 s.
            now = time.monotonic()
            if now - self._last_tick_err > 5.0:
                self._last_tick_err = now
                log.exception("tick failed")

    def _tick_inner(self):
        now = time.monotonic()
        # 1) Shift transition is evaluated before keys so Shift+Letter in one tick works.
        shift_down = bool(winutil.user32.GetAsyncKeyState(0x10) & 0x8000)
        if shift_down and not self._shift_was_down:
            self._shift_was_down = True
            self._alpha_in_shift = False
            self._on_shift_down()
        elif not shift_down and self._shift_was_down:
            self._shift_was_down = False
            if not self._alpha_in_shift:
                # A bare Shift tap toggles 中/英 in 微软拼音: drop lingering cards too.
                self._reset_state(hide=True)
            self._alpha_in_shift = False

        # 2) Hook events.
        for _ in range(96):
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "key":
                try:
                    self._on_key(payload, now)
                except Exception:
                    log.exception("on_key")
            elif kind == "hook_error":
                log.error("keyboard hook failed: %s", payload)
                self._notify(APP_NAME, "键盘监听初始化失败，浮卡暂不可用。", 4000)
            elif kind == "hook_ready":
                log.info("keyboard hook ready")

        # 3) Foreground change: hide and forget everything.
        fg = winutil.get_foreground()
        if fg != self._last_fg:
            self._last_fg = fg
            self.focus.request()
            self._reset_state(hide=True)

        # 4) Auto theme.
        self._refresh_theme()

        # 5) Debounced evaluations.
        if self._display is not None and self._hide_at is not None and self._token is None:
            if now >= self._hide_at:
                self._hide_card()
        tk = self._token
        if tk is not None:
            if self._display is not None and self._display["fg"] != tk["fg"]:
                self._reset_state(hide=True)
                tk = None
        if tk is not None and self._eval_due is not None and now >= self._eval_due:
            self._eval_due = None
            if tk["kind"] in ("en", "auto") and tk["text"]:
                self._evaluate_en(tk, now)
        if tk is not None and tk["kind"] == "zh":
            if self._zh_update_due is not None and now >= self._zh_update_due:
                self._zh_update_due = None
                self._update_zh_visible(tk, now)
            if self._zh_show_due is not None and now >= self._zh_show_due:
                self._zh_show_due = None
                self._show_zh_first(tk, now)
        if self._eval_due is not None and (tk is None or tk["kind"] not in ("en", "auto")):
            self._eval_due = None
        if self._zh_show_due is not None and (tk is None or tk["kind"] != "zh"):
            self._zh_show_due = None
        if self._zh_update_due is not None and (tk is None or tk["kind"] != "zh"):
            self._zh_update_due = None

    def _on_key(self, e, now):
        self.focus.request()
        if not self.enabled:
            return
        # A modal dialog (help/about/reset confirm) is on screen: don't pop cards over it.
        if QApplication.activeModalWidget() is not None:
            return
        vk = e["vk"]
        ctrl, alt = bool(e["ctrl"]), bool(e["alt"])
        ch = e.get("ch") or ""
        fg = e.get("fg") or 0
        # Never react to keys typed inside our own settings window (or its popups/menus).
        if self._settings is not None and self._settings.isVisible():
            try:
                if int(self._settings.winId()) == fg:
                    return
                aw = QApplication.activeWindow()
                if (aw is not None and aw.window() is self._settings) or QApplication.activePopupWidget() is not None:
                    return
            except Exception:
                pass
        if ctrl or alt or vk in (0x5B, 0x5C, 0x5D):
            self._reset_state(hide=True)
            return
        if vk == VK_ESCAPE:
            self._reset_state(hide=True)
            return
        tk = self._token
        if tk is not None and fg != tk["fg"]:
            self._reset_state(hide=True)
            tk = None

        lower = ch.lower() if len(ch) == 1 else ""
        is_alpha = len(lower) == 1 and "a" <= lower <= "z"
        is_apos = ch in ("'", "’")
        is_hyphen = ch == "-"
        is_digit = len(ch) == 1 and ch.isdigit()
        is_space = vk == VK_SPACE
        is_back = vk == VK_BACK
        is_enter_tab = vk in (VK_RETURN, VK_TAB)
        is_punct = (len(ch) == 1 and ch in ",.;:!?，。；：！？、") and not is_apos and not is_hyphen

        if is_alpha:
            if e.get("shift"):
                self._alpha_in_shift = True
            mode = self._current_mode()
            if tk is not None and tk["kind"] == "zh" and mode == "en":
                self._end_active_token(now, fast=True)
                tk = None
            elif tk is not None and tk["kind"] == "en" and mode == "zh":
                self._reset_state(hide=True)
                tk = None
            if tk is None:
                if mode == "zh":
                    kind, auto = "zh", False
                elif mode == "en":
                    kind, auto = "en", False
                else:
                    kind, auto = "auto", True
                self._start_token(kind, fg, now, hook_token=e.get("pre_token"), auto=auto)
                tk = self._token
                # Remember the hook's pre-frame token for this composition.
                tk["hook_token"] = e.get("pre_token")
            tk["text"] += lower
            tk["last_key"] = now
            if len(tk["text"]) > (28 if tk["kind"] == "zh" else 48):
                # Longer than any pinyin syllable / dictionary headword: stop tracking.
                self._reset_state(hide=True)
                return
            if tk["kind"] == "zh":
                if self._display is not None and self._display["kind"] == "zh" and self._display["token_id"] == tk["id"]:
                    self._zh_update_due = now + ZH_UPDATE_DEBOUNCE
                elif self._zh_show_due is None:
                    self._zh_show_due = now + ZH_FIRST_DELAY
            elif tk["kind"] == "auto":
                self._eval_due = now + EN_DEBOUNCE
            else:
                self._eval_due = now + EN_DEBOUNCE
            return

        if is_back:
            if tk is not None:
                tk["text"] = tk["text"][:-1]
                tk["last_key"] = now
                if not tk["text"]:
                    self._reset_state(hide=True)
                    return
                if tk["kind"] == "zh":
                    if self._display is not None and self._display["kind"] == "zh" and self._display["token_id"] == tk["id"]:
                        self._zh_update_due = now + 0.03
                    else:
                        self._zh_show_due = now + 0.04
                else:
                    self._eval_due = now + 0.06
            elif self._display is not None:
                self._hide_card()
            return

        if is_apos:
            if tk is not None:
                tk["text"] += "'"
                tk["last_key"] = now
                if tk["kind"] == "zh":
                    if self._display is not None and self._display["kind"] == "zh" and self._display["token_id"] == tk["id"]:
                        self._zh_update_due = now + ZH_UPDATE_DEBOUNCE
                    elif self._zh_show_due is None:
                        self._zh_show_due = now + ZH_FIRST_DELAY
                else:
                    self._eval_due = now + EN_DEBOUNCE
            return

        if is_hyphen:
            if tk is not None:
                if tk["kind"] == "en":
                    tk["text"] += "-"
                    tk["last_key"] = now
                    self._eval_due = now + EN_DEBOUNCE
                else:
                    self._end_active_token(now)
            return

        if is_space:
            if tk is not None:
                self._end_active_token(now)
            return

        if is_digit:
            if tk is not None:
                self._end_active_token(now, fast=True)
            elif self._display is not None:
                self._hide_at = now + 0.12
            return

        if is_enter_tab:
            if tk is not None:
                self._end_active_token(now, fast=True)
            elif self._display is not None:
                self._hide_at = now + 0.10
            return

        if is_punct:
            if tk is not None:
                self._end_active_token(now)
            elif self._display is not None:
                self._hide_at = now + 0.25
            return

        # Any other key (arrows, F-keys, etc.) is ignored on purpose.

    # ------------------------------------------------------------- safe checks
    def _safe_to_show(self, fg):
        if not self.enabled:
            return False
        try:
            if winutil.win32_password_focus():
                return False
        except Exception:
            pass
        info = self.focus.get()
        if info.get("fg") == fg and (time.monotonic() - info.get("ts", 0.0)) < 1.2:
            if info.get("pwd"):
                return False
            if info.get("type") and not info.get("text"):
                return False
        return True

    # ------------------------------------------------------------- evaluation
    def _evaluate_en(self, tk, now):
        text = tk["text"]
        if not text:
            return
        data = self.dictionary.lookup_en(text)
        if data is None:
            if tk.get("auto") and len(text) >= 2:
                zdata = self.dictionary.lookup_zh(text, self.cfg.get("zh_candidates", 1))
                # Only switch to pinyin when the letters are a complete syllable
                # sequence; partial-prefix matches like "hel" -> 合理 would
                # otherwise hijack English words (e.g. "hello") in auto mode.
                if zdata is not None and not zdata.get("partial"):
                    tk["kind"] = "zh"
                    tk["auto"] = False
                    self._hide_card()
                    self._zh_pre = None
                    self._zh_pre_attempts = 0
                    self._zh_show_due = now + ZH_RETRY_DELAY
                    return
            # Not a dictionary word: drop the old card for this token (keep typing).
            if self._display is not None and self._display["token_id"] == tk["id"]:
                self._hide_card()
            return
        if not self._safe_to_show(tk["fg"]):
            self._hide_card()
            return
        data["show_meta"] = bool(self.cfg.get("show_meta", True))
        data["show_forms"] = bool(self.cfg.get("show_forms", True))
        self.card.set_content(data, theme=self._theme_eff)
        anchor = self._anchor_for_en(tk)
        self._show_card_at(anchor, "en", tk)

    def _try_detect_bar(self, tk):
        """Return a bar anchor if the Microsoft Pinyin candidate bar can be located."""
        if self._zh_pre is None:
            pre = self.hook.take_pre(tk.get("hook_token"))
            if pre is not None:
                self._zh_pre = pre
                self._zh_pre_attempts = 0
        if self._zh_pre is None:
            return None
        rect, pre_img = self._zh_pre
        cur_fg = winutil.get_foreground()
        if rect.get("fg") != cur_fg or cur_fg != tk["fg"]:
            self._zh_pre = None
            return None
        try:
            post = candidate_bar.capture(rect)
        except Exception:
            post = None
        self._zh_pre_attempts += 1
        bar = candidate_bar.locate_candidate_bar(rect, pre_img, post)
        if bar:
            self._zh_pre = None
            left, top = int(bar["left"]), int(bar["top"])
            width, height = int(bar["width"]), int(bar["height"])
            return {
                "x": left, "y": top + height + ZH_GAP,
                "above_y": top - ZH_GAP,
                "bar_left": left, "bar_top": top,
                "bar_right": left + width, "bar_bottom": top + height,
                "base": "bar",
            }
        if self._zh_pre_attempts >= 5:
            self._zh_pre = None
        return None

    def _caret_for(self, fg):
        caret = self.focus.caret_for(fg, max_age=1.2)
        if caret is None:
            wc = winutil.win32_caret()
            if wc is not None and wc.get("fg") == fg:
                caret = wc
        return caret

    def _anchor_for_en(self, tk):
        fg = tk["fg"]
        caret = self._caret_for(fg)
        if caret is not None:
            cy, ch_ = int(caret["y"]), int(caret["h"])
            return {"x": int(caret["x"]) + 1, "y": cy + ch_ + EN_GAP, "above_y": cy - EN_GAP,
                    "below_extra": 0, "caret_top": cy, "base": "caret"}
        cx, cy = winutil.cursor_pos()
        return {"x": cx + 14, "y": cy + 22, "above_y": cy - 14, "below_extra": 0, "base": "mouse"}

    def _anchor_for_zh(self, tk, allow_detect=True):
        """Prefer above the caret (clear of pre-edit line + candidate bar).

        If the candidate bar was flipped above the caret line by the IME near
        the bottom of the screen, anchor to the bar itself (right of / above the
        bar). Without caret geometry, use the detected candidate bar, then the
        mouse pointer as a last resort.
        """
        fg = tk["fg"]
        caret = self._caret_for(fg)
        bar = tk.get("bar_anchor")
        if bar is None and allow_detect:
            bar = self._try_detect_bar(tk)
            if bar:
                tk["bar_anchor"] = bar
        if caret is not None:
            cy, ch_ = int(caret["y"]), int(caret["h"])
            if bar is not None and bar["bar_bottom"] <= cy + 4:
                return bar
            return {"x": int(caret["x"]), "y": cy + ch_ + ZH_GAP, "above_y": cy - ZH_GAP,
                    "below_extra": ZH_BELOW_EXTRA, "caret_top": cy, "base": "caret"}
        if bar:
            return bar
        cx, cy = winutil.cursor_pos()
        return {"x": cx + 14, "y": cy + 22, "above_y": cy - 14, "below_extra": 0, "base": "mouse"}

    def _show_zh_first(self, tk, now):
        if not self._safe_to_show(tk["fg"]):
            self._hide_card()
            return
        data = self.dictionary.lookup_zh(tk["text"], self.cfg.get("zh_candidates", 1))
        if data is None:
            return
        anchor = self._anchor_for_zh(tk)
        self.card.set_content(data, theme=self._theme_eff)
        self._show_card_at(anchor, "zh", tk)

    def _update_zh_visible(self, tk, now):
        disp = self._display
        if not (disp is not None and disp["kind"] == "zh" and disp["token_id"] == tk["id"]):
            if self._zh_show_due is None:
                self._zh_show_due = now + 0.03
            return
        if not self._safe_to_show(tk["fg"]):
            self._hide_card()
            return
        data = self.dictionary.lookup_zh(tk["text"], self.cfg.get("zh_candidates", 1))
        if data is None:
            return
        anchor = self._anchor_for_zh(tk)
        self.card.set_content(data, theme=self._theme_eff)
        self._show_card_at(anchor, "zh", tk)

    # ------------------------------------------------------------- positioning
    def _show_card_at(self, anchor, kind, tk, reuse=False):
        fg = tk["fg"]
        mi = winutil.monitor_info_for_window(fg)
        if not mi:
            mi = winutil.monitor_info_for_point(anchor["x"], anchor["y"])
        if not mi:
            return
        wl, wt, wr, wb = mi["work"]
        dpi = winutil.get_dpi_for_window(fg) or 96
        scale = max(0.75, dpi / 96.0)
        cw_log = (self.card.width() - 2 * SHADOW)
        ch_log = (self.card.height() - 2 * SHADOW)
        cw = cw_log * scale
        ch = ch_log * scale
        px, py = _place_card(anchor, cw, ch, (wl, wt, wr, wb), scale=scale, margin=6.0)
        x_log = int(round(px / scale - SHADOW))
        y_log = int(round(py / scale - SHADOW))
        was_visible = self.card.isVisible()
        self.card.move(x_log, y_log)
        if not was_visible:
            self.card.show()
        self._display = {"kind": kind, "fg": fg, "token_id": tk["id"], "anchor": anchor}
        self._hide_at = None
        _dbg("card kind=%s base=%s anchor=(%.1f,%.1f) dpi=%s scale=%.2f target=(%.1f,%.1f) move=(%d,%d)" % (
            kind, anchor.get("base"), anchor["x"], anchor["y"], dpi, scale, px, py, x_log, y_log))
        # Correct any DPI/monitor coordinate mismatch using physical geometry.
        try:
            rc = winutil.get_window_rect(int(self.card.winId()))
            if rc is not None:
                cur_left = rc[0] + SHADOW * scale
                cur_top = rc[1] + SHADOW * scale
                dx, dy = px - cur_left, py - cur_top
                if abs(dx) > 1.0 or abs(dy) > 1.0:
                    self.card.move(self.card.x() + int(round(dx / scale)), self.card.y() + int(round(dy / scale)))
                if os.environ.get("SSCY_DEBUG") == "1":
                    rc2 = winutil.get_window_rect(int(self.card.winId()))
                    _dbg("final rect=%s dlogical=(%d,%d) size=(%d,%d) correction=(%.1f,%.1f)" % (
                        rc2, self.card.x(), self.card.y(), self.card.width(), self.card.height(), dx, dy))
        except Exception:
            pass


SHOW_EVENT_NAME = "Local\\SuiShuCiYi_ShowSettings_Event"


def _kernel32():
    """Win32 kernel32 with 64-bit-safe signatures for the handle APIs we use."""
    import ctypes
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    k32.CreateEventW.restype = ctypes.c_void_p
    k32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_bool, ctypes.c_wchar_p]
    k32.OpenEventW.restype = ctypes.c_void_p
    k32.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p]
    k32.SetEvent.restype = ctypes.c_int
    k32.SetEvent.argtypes = [ctypes.c_void_p]
    k32.WaitForSingleObject.restype = ctypes.c_uint32
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.CloseHandle.restype = ctypes.c_int
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    return k32


def single_instance_guard():
    """Returns (ok, handle). Handle must stay alive for the process lifetime.

    When another instance already owns the mutex, signal it to bring up its
    settings window instead of this second process silently vanishing.
    """
    if os.environ.get("SSCY_TEST") == "1":
        return True, None
    k32 = _kernel32()
    handle = k32.CreateMutexW(None, False, "Local\\SuiShuCiYi_SingleInstance_Mutex")
    if not handle:
        log.error("CreateMutexW failed; continuing without single-instance guard")
        return True, None
    err = k32.GetLastError()
    if err == 183:  # ERROR_ALREADY_EXISTS
        try:
            # The first instance creates its wake-up event a few ms after the mutex;
            # retry briefly so an immediate second double-click is never lost.
            deadline = time.monotonic() + 2.0
            while True:
                ev = k32.OpenEventW(0x0002, False, SHOW_EVENT_NAME)  # EVENT_MODIFY_STATE
                if ev:
                    k32.SetEvent(ev)
                    k32.CloseHandle(ev)
                    break
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        except Exception:
            pass
        return False, handle
    return True, handle


def _install_excepthooks():
    """Log uncaught exceptions (windowed exe has no console) instead of dying silently."""
    def _hook(exc_type, exc, tb):
        try:
            log.error("unhandled exception", exc_info=(exc_type, exc, tb))
        except Exception:
            pass
        try:
            sys.__excepthook__(exc_type, exc, tb)
        except Exception:
            pass

    sys.excepthook = _hook

    def _thread_hook(args):
        try:
            th = getattr(args, "thread", None)
            log.error("unhandled exception in thread %s",
                      getattr(th, "name", "?"),
                      exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        except Exception:
            pass

    threading.excepthook = _thread_hook


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    test_mode = os.environ.get("SSCY_TEST") == "1"
    if not test_mode:
        try:
            logging.basicConfig(
                filename=str(log_path()), level=logging.INFO, encoding="utf-8",
                format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            )
        except Exception:
            pass
    _install_excepthooks()
    ok, mutex = single_instance_guard()
    if not ok:
        log.info("another instance is running; asked it to show settings")
        return 0
    open_on_start = "--tray" not in argv
    log.info("startup argv=%s open_on_start=%s", argv[1:], open_on_start)
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SuiShuCiYi.App")
    except Exception:
        pass
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    try:
        ctrl = Controller(app, open_on_start=open_on_start)
    except DictionaryError as exc:
        log.error("dictionary unavailable: %s", exc)
        QMessageBox.critical(
            None, APP_NAME,
            f"无法启动 {APP_NAME}：\n{exc}\n\n"
            "请确认整个程序文件夹完整（随输词译.exe 与 resources\\dictionary.db 必须在同一目录下）。\n"
            "如果移动过程序位置，请从新位置重新运行或重新创建桌面快捷方式。\n"
            f"日志：{log_path()}")
        _ = mutex
        return 2
    except Exception as exc:  # noqa: BLE001
        log.exception("startup failed")
        QMessageBox.critical(None, APP_NAME, f"启动失败：{exc}\n\n日志：{log_path()}")
        _ = mutex
        return 3
    app.aboutToQuit.connect(ctrl.shutdown)
    rc = app.exec()
    _ = mutex
    return rc


if __name__ == "__main__":
    sys.exit(main())