# -*- coding: utf-8 -*-
"""Windows 11 Fluent-style settings window for 随输词译.

Adjusts the floating card's size, font family and font size, plus the input
assistance and system options. Every change is applied and saved immediately.
A single credit "制作人：九九9九" is shown at the bottom-right corner of the footer.
"""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QFontMetrics, QIcon, QPainter,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractButton, QApplication, QButtonGroup, QComboBox,
                               QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from . import config as cfgmod, shortcut
from .card_window import THEMES, F_DISPLAY, F_UI, F_ZH, resolve_families
from .paths import APP_NAME, icon_path

WATERMARK_TEXT = "制作人：九九9九"
SHADOW = 20
RADIUS = 10
CARD_RADIUS = 8.0

FONT_CHOICE_DEFAULT = "跟随系统（Segoe UI / 雅黑）"
_PRIORITY_FONTS = [
    "Microsoft YaHei UI", "Microsoft YaHei", "DengXian", "SimSun", "SimHei",
    "KaiTi", "FangSong", "YouYuan", "STZhongsong", "NSimSun",
    "Segoe UI", "Segoe UI Variable Text", "Arial", "Consolas",
]

_PANEL = {
    "light": {
        "panel_bg": "#F3F3F3", "border": QColor(0, 0, 0, 34),
        "group_bg": "#FBFBFB", "group_border": "rgba(0,0,0,0.07)", "divider": "rgba(0,0,0,0.06)",
        "text": "#1A1A1A", "muted": "#5F5F5F", "accent": "#0F6CBD", "accent_hover": "#1A7AD0",
        "on_accent": "#FFFFFF", "track": "#D6D6D6", "field_bg": "#FFFFFF",
        "field_border": "rgba(0,0,0,0.12)", "hover": "rgba(0,0,0,0.045)",
        "scroll": "rgba(0,0,0,0.28)", "shadow_a": 46,
    },
    "dark": {
        "panel_bg": "#202020", "border": QColor(255, 255, 255, 36),
        "group_bg": "#2B2B2B", "group_border": "rgba(255,255,255,0.08)", "divider": "rgba(255,255,255,0.07)",
        "text": "#F3F3F3", "muted": "#B3B3B3", "accent": "#70CCFF", "accent_hover": "#8AD8FF",
        "on_accent": "#0A1F2E", "track": "#4A4A4A", "field_bg": "#2D2D2D",
        "field_border": "rgba(255,255,255,0.10)", "hover": "rgba(255,255,255,0.06)",
        "scroll": "rgba(255,255,255,0.30)", "shadow_a": 92,
    },
}


def _font(families, px, weight=QFont.Weight.Normal):
    f = QFont()
    f.setFamilies(list(families))
    f.setPixelSize(max(8, int(round(px))))
    f.setWeight(weight)
    return f


class ToggleSwitch(QAbstractButton):
    """Win11-style pill toggle."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(42, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._theme = "light"

    def set_theme(self, theme):
        self._theme = "dark" if theme == "dark" else "light"
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = self._theme == "dark"
        T = _PANEL[self._theme]
        w, h = float(self.width()), float(self.height())
        on = self.isChecked()
        if on:
            p.setPen(Qt.PenStyle.NoPen)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 128) if dark else QColor(0, 0, 0, 110), 1.2))
        p.setBrush(QColor(T["accent"]) if on else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(0.6, 0.6, w - 1.2, h - 1.2), (h - 1.2) / 2.0, (h - 1.2) / 2.0)
        d = 16.0
        x = w - d - 4.0 if on else 4.0
        if on:
            knob = QColor("#0A0A0A") if dark else QColor("#FFFFFF")
        else:
            knob = QColor("#C9C9C9") if dark else QColor("#5F5F5F")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, (h - d) / 2.0, d, d))
        p.end()


class CardPreview(QWidget):
    """Approximate live preview of the floating card using the current settings."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(110)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._theme = "light"
        self._cfg = dict(cfgmod.DEFAULTS)
        self._spec = None

    def _calc_spec(self):
        cfg = self._cfg
        cs = float(cfg.get("card_scale", 1.0))
        fs = float(cfg.get("font_scale", 1.0))
        fam = cfg.get("font_family", "")
        k = cs * fs * 0.72

        def f(base, weight=QFont.Weight.Normal, base_list=F_UI):
            return _font(resolve_families(base_list, fam), max(8.0, base * k), weight)

        fonts = {
            "word": f(23, QFont.Weight.DemiBold, F_DISPLAY),
            "phon": f(12),
            "chip": f(10, QFont.Weight.DemiBold),
            "meta": f(10, QFont.Weight.Medium),
            "pos": f(11.5, QFont.Weight.DemiBold),
            "def": f(13.5),
            "forms": f(10),
        }
        fms = {key: QFontMetrics(font) for key, font in fonts.items()}
        dim = min(1.25, cs)
        pad_x = int(round(11 * dim))
        pad_y = int(round(8 * dim))
        row_h = max(fms["word"].height(), fms["phon"].height())
        show_meta = bool(cfg.get("show_meta", True))
        show_forms = bool(cfg.get("show_forms", True))
        meta_h = fms["meta"].height() if show_meta else 0
        def_h = max(fms["pos"].height(), fms["def"].height())
        forms_h = fms["forms"].height() if show_forms else 0
        total = (pad_y * 2 + row_h + ((2 + meta_h) if show_meta else 0)
                 + 6 + 1 + 6 + def_h + ((6 + forms_h) if show_forms else 0))
        return {"fonts": fonts, "fms": fms, "pad_x": pad_x, "pad_y": pad_y, "row_h": row_h,
                "show_meta": show_meta, "show_forms": show_forms, "def_h": def_h, "total": total,
                "chip_h": fms["chip"].height() + 5}

    def set_state(self, theme, cfg):
        self._theme = "dark" if theme == "dark" else "light"
        self._cfg = dict(cfg)
        self._spec = self._calc_spec()
        new_h = int(round(self._spec["total"])) + 2
        if new_h != self.height():
            self.setFixedHeight(new_h)
        self.update()

    def paintEvent(self, event):
        T = THEMES[self._theme]
        if self._spec is None:
            self._spec = self._calc_spec()
        sp = self._spec
        fonts, fms = sp["fonts"], sp["fms"]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        box = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(T["bg"]))
        p.drawRoundedRect(box, CARD_RADIUS, CARD_RADIUS)
        p.setPen(QPen(QColor(*T["border"]), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), CARD_RADIUS - 0.5, CARD_RADIUS - 0.5)

        x = float(sp["pad_x"])
        inner_w = w - 2 * sp["pad_x"]
        inner_r = w - sp["pad_x"]
        y = float(sp["pad_y"])
        fmw, fmph, fmchip = fms["word"], fms["phon"], fms["chip"]

        chip_text = "英 → 中"
        cw = float(fmchip.horizontalAdvance(chip_text) + 14)
        ch = float(sp["chip_h"])
        row_h = float(sp["row_h"])
        word = "vocabulary"
        p.setFont(fonts["word"])
        p.setPen(QColor(T["title"]))
        p.drawText(QRectF(x, y, inner_w - cw - 8, row_h),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, word)
        ww = float(fmw.horizontalAdvance(word))
        phon = "/vəˈkæbjələri/"
        wx = x + ww + 8
        if wx + fmph.horizontalAdvance(phon) < inner_r - cw - 6:
            p.setFont(fonts["phon"])
            p.setPen(QColor(T["muted"]))
            p.drawText(QRectF(wx, y, inner_r - cw - wx - 4, row_h),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, phon)
        chip = QRectF(inner_r - cw, y + (row_h - ch) / 2.0, cw, ch)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(T["chip_bg"]))
        p.drawRoundedRect(chip, 5, 5)
        p.setFont(fonts["chip"])
        p.setPen(QColor(T["accent"]))
        p.drawText(chip, Qt.AlignmentFlag.AlignCenter, chip_text)
        y += row_h

        if sp["show_meta"]:
            y += 2
            fmm = fms["meta"]
            p.setFont(fonts["meta"])
            p.setPen(QColor(T["accent"]))
            meta = "牛津3000 · 柯林斯3★ · 中考 · 高考"
            p.drawText(QRectF(x, y, inner_w, fmm.height()),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       fmm.elidedText(meta, Qt.TextElideMode.ElideRight, int(inner_w)))
            y += fmm.height()

        y += 6
        p.setPen(QPen(QColor(*T["divider"]), 1.0))
        p.drawLine(QPointF(x, y + 0.5), QPointF(inner_r, y + 0.5))
        y += 6

        fmp, fmd = fms["pos"], fms["def"]
        p.setFont(fonts["pos"])
        p.setPen(QColor(T["accent"]))
        p.drawText(QRectF(x, y, 60, fmp.height()),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "n.")
        dx = x + fmp.horizontalAdvance("n.") + 8
        defs = "词汇；词汇量；词表"
        p.setFont(fonts["def"])
        p.setPen(QColor(T["text"]))
        p.drawText(QRectF(dx, y, inner_r - dx, fmd.height()),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fmd.elidedText(defs, Qt.TextElideMode.ElideRight, int(max(10.0, inner_r - dx))))
        y += sp["def_h"]

        if sp["show_forms"]:
            y += 6
            fmf = fms["forms"]
            p.setFont(fonts["forms"])
            p.setPen(QColor(T["muted"]))
            p.drawText(QRectF(x, y, inner_w, fmf.height()),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "词形  复数 vocabularies")
        p.end()


class SettingsWindow(QWidget):
    def __init__(self, ctrl):
        super().__init__(
            None,
            Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint,
        )
        self.ctrl = ctrl
        self._theme_eff = ctrl._theme_eff
        self._loading = False
        self._drag_offset = None
        self._allow_close = False
        self._placed = False
        self._switches = []
        self._toggles = {}
        self._sliders = {}
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle(APP_NAME + " · 设置")
        try:
            ip = icon_path()
            if ip.exists():
                self.setWindowIcon(QIcon(str(ip)))
        except Exception:
            pass
        self.setMinimumSize(540, 480)
        self.resize(624, 776)
        self._build_ui()
        self._load_fonts()
        self.sync_from_cfg()
        self.apply_theme(self._theme_eff)

    # ------------------------------------------------------------------ UI build
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)
        outer.setSpacing(0)
        panel = QWidget(self)
        outer.addWidget(panel)
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(0)

        # custom title bar (draggable, with Win11-style close button)
        tb = QWidget(panel)
        tb.setFixedHeight(38)
        tbl = QHBoxLayout(tb)
        tbl.setContentsMargins(20, 4, 8, 0)
        tbl.setSpacing(8)
        icon_lab = QLabel(tb)
        try:
            ip = icon_path()
            if ip.exists():
                icon_lab.setPixmap(QIcon(str(ip)).pixmap(18, 18))
        except Exception:
            pass
        icon_lab.setFixedSize(20, 20)
        tbl.addWidget(icon_lab, 0, Qt.AlignmentFlag.AlignVCenter)
        title = QLabel(f"{APP_NAME}  ·  设置", tb)
        title.setObjectName("TitleBarText")
        tbl.addWidget(title, 0, Qt.AlignmentFlag.AlignVCenter)
        tbl.addStretch(1)
        self.btn_close = QPushButton("✕", tb)
        self.btn_close.setObjectName("Close")
        self.btn_close.setFixedSize(40, 28)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_close.clicked.connect(self.close)
        tbl.addWidget(self.btn_close, 0, Qt.AlignmentFlag.AlignVCenter)
        pl.addWidget(tb)

        # scrollable body
        scroll = QScrollArea(panel)
        scroll.setObjectName("Scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        body = QWidget()
        body.setObjectName("Body")
        body.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        body.setAutoFillBackground(False)
        self._body_layout = QVBoxLayout(body)
        self._body_layout.setContentsMargins(22, 2, 22, 4)
        self._body_layout.setSpacing(7)
        scroll.setWidget(body)
        pl.addWidget(scroll, 1)
        self._body = body

        bl = self._body_layout
        head = QWidget()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(10)
        h1 = QLabel("设置")
        h1.setObjectName("H1")
        hl.addWidget(h1, 0, Qt.AlignmentFlag.AlignBottom)
        sub = QLabel("调整浮卡尺寸、字体与输入辅助，修改即时生效")
        sub.setObjectName("Sub")
        hl.addWidget(sub, 0, Qt.AlignmentFlag.AlignBottom)
        hl.addStretch(1)
        bl.addWidget(head)

        self.preview = CardPreview()
        bl.addWidget(self.preview)

        # ---- 浮卡外观
        self._add_section("浮卡外观", [
            self._row_theme(),
            self._slider_row("浮卡大小", 80, 140, 5, 100, "card_scale",
                             lambda v: f"{int(v)}%", to_value=lambda v: round(v / 100.0, 2)),
            self._row_font(),
            self._slider_row("字体大小", 85, 135, 5, 100, "font_scale",
                             lambda v: f"{int(v)}%", to_value=lambda v: round(v / 100.0, 2)),
        ])

        # ---- 输入辅助
        self._add_section("输入辅助", [
            self._toggle_row("启用翻译浮卡", "enabled"),
            self._slider_row("翻译数量", 1, 5, 1, 1, "zh_candidates",
                             lambda v: f"{int(v)} 个", to_value=lambda v: int(v),
                             desc="中文候选词翻译个数，默认仅第 1 个"),
            self._slider_row("英文单词停留时间", 5, 80, 1, 26, "en_linger_ms",
                             lambda v: f"{v / 10.0:.1f} 秒", to_value=lambda v: int(v) * 100),
            self._toggle_row("显示考纲与词频标签", "show_meta"),
            self._toggle_row("显示常见词形变化", "show_forms"),
        ])

        # ---- 系统
        self._add_section("系统", [
            self._toggle_row("开机自动启动", "autostart"),
            self._toggle_row("桌面图标（快捷方式）", "shortcut"),
        ])
        self.lbl_shortcut = QLabel("")
        self.lbl_shortcut.setObjectName("Caption")
        self.lbl_shortcut.setWordWrap(True)
        self.lbl_shortcut.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        bl.addWidget(self.lbl_shortcut)
        bl.addStretch(1)

        # ---- footer (outside scroll): buttons on top, a single credit at bottom-right
        footer = QWidget(panel)
        footer.setFixedHeight(66)
        fvl = QVBoxLayout(footer)
        fvl.setContentsMargins(22, 4, 18, 5)
        fvl.setSpacing(3)
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(10)
        btn_quit = QPushButton("退出程序")
        btn_quit.setObjectName("Secondary")
        btn_quit.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_quit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn_quit.setToolTip("完全退出随输词译（右下角托盘图标也会消失）")
        btn_quit.clicked.connect(self.ctrl.quit_app)
        btn_row.addWidget(btn_quit)
        btn_row.addStretch(1)
        btn_reset = QPushButton("恢复默认")
        btn_reset.setObjectName("Secondary")
        btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_reset.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn_reset.clicked.connect(self._on_reset_clicked)
        btn_row.addWidget(btn_reset)
        btn_done = QPushButton("完成")
        btn_done.setObjectName("Primary")
        btn_done.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_done.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn_done.clicked.connect(self.close)
        btn_row.addWidget(btn_done)
        fvl.addLayout(btn_row)
        credit_row = QHBoxLayout()
        credit_row.setContentsMargins(0, 0, 2, 0)
        tray_hint = QLabel("关闭设置窗口后仍在托盘运行")
        tray_hint.setObjectName("FooterCredit")
        tray_hint.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        tray_hint.setToolTip("右键托盘「译」图标可再次打开设置或退出程序；左下角「退出程序」也可完全退出")
        credit_row.addWidget(tray_hint)
        credit_row.addStretch(1)
        credit = QLabel(WATERMARK_TEXT)
        credit.setObjectName("FooterCredit")
        credit.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        credit_row.addWidget(credit)
        fvl.addLayout(credit_row)
        pl.addWidget(footer)

    def _add_section(self, title, rows):
        sec = QWidget()
        sv = QVBoxLayout(sec)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(5)
        lab = QLabel(title)
        lab.setObjectName("Section")
        sv.addWidget(lab)
        group = QFrame()
        group.setObjectName("Group")
        group.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        gl = QVBoxLayout(group)
        gl.setContentsMargins(14, 2, 14, 2)
        gl.setSpacing(0)
        for i, row in enumerate(rows):
            if i > 0:
                div = QFrame()
                div.setObjectName("Divider")
                div.setFixedHeight(1)
                div.setFrameShape(QFrame.Shape.NoFrame)
                gl.addWidget(div)
            gl.addWidget(row)
        sv.addWidget(group)
        self._body_layout.addWidget(sec)

    def _row_shell(self, label, control, desc=None):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 5, 0, 5)
        h.setSpacing(12)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(1)
        lab = QLabel(label)
        lab.setObjectName("RowLabel")
        left.addWidget(lab)
        if desc:
            d = QLabel(desc)
            d.setObjectName("RowDesc")
            d.setWordWrap(True)
            left.addWidget(d)
        h.addLayout(left, 1)
        h.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        if desc:
            w.setToolTip(desc)
        w.setMinimumHeight(32)
        return w

    def _row_theme(self):
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        self.theme_group = QButtonGroup(self)
        self.theme_group.setExclusive(True)
        self.theme_buttons = {}
        for val, text in (("auto", "跟随系统"), ("light", "浅色"), ("dark", "深色")):
            b = QPushButton(text)
            b.setObjectName("SegBtn")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, v=val: self._on_theme_click(v))
            self.theme_group.addButton(b)
            self.theme_buttons[val] = b
            h.addWidget(b)
        return self._row_shell("主题", box)

    def _row_font(self):
        self.cb_font = QComboBox()
        self.cb_font.setObjectName("Combo")
        self.cb_font.setFixedWidth(224)
        self.cb_font.setMaxVisibleItems(16)
        self.cb_font.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cb_font.currentIndexChanged.connect(self._on_font_changed)
        return self._row_shell("字体", self.cb_font)

    def _slider_row(self, label, lo, hi, step, value, key, fmt, to_value, desc=None):
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setObjectName("Slider")
        sl.setFixedWidth(176)
        sl.setRange(lo, hi)
        sl.setSingleStep(step)
        sl.setPageStep(step * 2)
        sl.setValue(value)
        sl.setCursor(Qt.CursorShape.PointingHandCursor)
        sl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        val = QLabel(fmt(value))
        val.setObjectName("Value")
        val.setFixedWidth(52)
        val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(sl)
        h.addWidget(val)
        self._sliders[key] = (sl, val, fmt, to_value)
        sl.valueChanged.connect(lambda v, k=key: self._on_slider(k, v))
        return self._row_shell(label, box, desc)

    def _toggle_row(self, label, key, desc=None):
        sw = ToggleSwitch()
        sw.toggled.connect(lambda checked, k=key: self._on_toggle(k, checked))
        self._switches.append(sw)
        self._toggles[key] = sw
        return self._row_shell(label, sw, desc)

    # --------------------------------------------------------------- font list
    def _load_fonts(self):
        self._loading = True
        try:
            self.cb_font.clear()
            self.cb_font.addItem(FONT_CHOICE_DEFAULT, "")
            zh_fonts = []
            try:
                for fam in QFontDatabase.families():
                    try:
                        if QFontDatabase.WritingSystem.SimplifiedChinese in QFontDatabase.writingSystems(fam):
                            zh_fonts.append(fam)
                    except Exception:
                        pass
            except Exception:
                pass
            ordered = [f for f in _PRIORITY_FONTS if f in zh_fonts]
            ordered += sorted([f for f in zh_fonts if f not in ordered], key=str.lower)
            # Make sure the common fallbacks are always offered even if the probe failed.
            for f in ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "DengXian"):
                if f not in ordered:
                    ordered.append(f)
            for fam in ordered:
                self.cb_font.addItem(fam, fam)
        finally:
            self._loading = False

    # ----------------------------------------------------------------- handlers
    def _emit(self, patch):
        if self._loading:
            return
        self._ctrl_update(patch)

    def _ctrl_update(self, patch):
        self.ctrl.update_settings(dict(patch))

    def _on_theme_click(self, val):
        if self._loading:
            return
        self._emit({"theme": val})

    def _on_font_changed(self, _index):
        if self._loading:
            return
        self._emit({"font_family": self.cb_font.currentData() or ""})

    def _on_slider(self, key, value):
        entry = self._sliders.get(key)
        if entry is None:
            return
        _sl, val_lab, fmt, to_value = entry
        val_lab.setText(fmt(value))
        if self._loading:
            return
        self._emit({key: to_value(value)})

    def _on_toggle(self, key, checked):
        if self._loading:
            return
        if key == "autostart":
            ok = self.ctrl.apply_autostart(bool(checked))
            if not ok:
                self._loading = True
                self._toggles[key].setChecked(not checked)
                self._loading = False
                QMessageBox.warning(self, APP_NAME, "未能写入开机启动项，请确认程序位于固定目录后重试。")
            else:
                self.sync_from_cfg()
        elif key == "shortcut":
            if checked:
                ok, msg = shortcut.create_desktop_shortcut()
            else:
                ok, msg = shortcut.remove_desktop_shortcut()
            if not ok:
                self._loading = True
                self._toggles[key].setChecked(not checked)
                self._loading = False
                QMessageBox.warning(self, APP_NAME, "设置桌面图标失败：" + str(msg))
            self._update_shortcut_caption()
            self.sync_from_cfg()
        else:
            self._emit({key: bool(checked)})

    # --------------------------------------------------------------- sync/theme
    def sync_from_cfg(self):
        cfg = self.ctrl.cfg
        self._loading = True
        try:
            for key, (sl, val_lab, fmt, _to_value) in self._sliders.items():
                if key == "card_scale":
                    v = int(round(float(cfg.get("card_scale", 1.0)) * 100))
                elif key == "font_scale":
                    v = int(round(float(cfg.get("font_scale", 1.0)) * 100))
                elif key == "zh_candidates":
                    v = int(cfg.get("zh_candidates", 1))
                elif key == "en_linger_ms":
                    v = int(round(int(cfg.get("en_linger_ms", 2600)) / 100.0))
                else:
                    continue
                sl.setValue(v)
                val_lab.setText(fmt(sl.value()))
            idx = self.cb_font.findData(cfg.get("font_family", "") or "")
            if idx >= 0:
                self.cb_font.setCurrentIndex(idx)
            for val, btn in self.theme_buttons.items():
                btn.setChecked(cfg.get("theme", "auto") == val)
            self._toggles["enabled"].setChecked(bool(cfg.get("enabled", True)))
            self._toggles["show_meta"].setChecked(bool(cfg.get("show_meta", True)))
            self._toggles["show_forms"].setChecked(bool(cfg.get("show_forms", True)))
            if getattr(self.ctrl, "test_mode", False):
                autostart_on = bool(cfg.get("autostart", False))
            else:
                autostart_on = bool(cfgmod.autostart_registered())
            self._toggles["autostart"].setChecked(autostart_on)
            self._toggles["shortcut"].setChecked(bool(shortcut.desktop_shortcut_exists()))
        finally:
            self._loading = False
        self._update_shortcut_caption()
        self.preview.set_state(self._theme_eff, cfg)

    def _update_shortcut_caption(self):
        try:
            p = shortcut.shortcut_path()
            if p.exists():
                self.lbl_shortcut.setText(f"桌面快捷方式已就绪：{p.name}（双击即可启动）")
            else:
                self.lbl_shortcut.setText("打开开关后会在桌面生成「随输词译」快捷方式")
            self.lbl_shortcut.setToolTip(str(p))
        except Exception:
            self.lbl_shortcut.setText("")

    def apply_theme(self, theme):
        theme = "dark" if theme == "dark" else "light"
        self._theme_eff = theme
        self.setStyleSheet(self._qss(theme))
        for sw in self._switches:
            sw.set_theme(theme)
        self.preview.set_state(theme, self.ctrl.cfg)
        self.update()

    def _qss(self, theme):
        P = _PANEL[theme]
        return f"""
        QLabel {{ color: {P['text']}; background: transparent; font-size: 13px; }}
        QLabel#H1 {{ font-size: 24px; font-weight: 700; color: {P['text']}; }}
        QLabel#Sub {{ color: {P['muted']}; font-size: 12px; }}
        QLabel#TitleBarText {{ color: {P['muted']}; font-size: 12px; }}
        QLabel#Section {{ color: {P['muted']}; font-size: 12px; font-weight: 600; padding-left: 2px; }}
        QLabel#RowLabel {{ font-size: 13px; }}
        QLabel#RowDesc {{ color: {P['muted']}; font-size: 11px; }}
        QLabel#Value {{ color: {P['muted']}; font-size: 12px; }}
        QLabel#Caption {{ color: {P['muted']}; font-size: 11px; padding-left: 4px; }}
        QLabel#FooterCredit {{ color: {P['muted']}; font-size: 11px; }}
        QScrollArea#Scroll, QScrollArea#Scroll > QWidget, QWidget#Body {{ background: transparent; border: none; }}
        QFrame#Group {{ background: {P['group_bg']}; border: 1px solid {P['group_border']}; border-radius: 8px; }}
        QFrame#Divider {{ background: {P['divider']}; border: none; min-height: 1px; max-height: 1px; }}
        QPushButton#Close {{ background: transparent; border: none; border-radius: 6px; color: {P['text']}; font-size: 13px; }}
        QPushButton#Close:hover {{ background: #C42B1C; color: #FFFFFF; }}
        QPushButton#Primary {{ background: {P['accent']}; color: {P['on_accent']}; border: none; border-radius: 6px; padding: 6px 24px; font-size: 13px; font-weight: 600; min-height: 22px; }}
        QPushButton#Primary:hover {{ background: {P['accent_hover']}; }}
        QPushButton#Secondary {{ background: {P['field_bg']}; color: {P['text']}; border: 1px solid {P['field_border']}; border-radius: 6px; padding: 6px 16px; font-size: 13px; min-height: 22px; }}
        QPushButton#Secondary:hover {{ background: {P['hover']}; }}
        QPushButton#SegBtn {{ background: transparent; color: {P['text']}; border: 1px solid {P['field_border']}; border-radius: 6px; padding: 5px 15px; font-size: 12px; min-height: 18px; }}
        QPushButton#SegBtn:hover {{ background: {P['hover']}; }}
        QPushButton#SegBtn:checked {{ background: {P['accent']}; color: {P['on_accent']}; border: 1px solid {P['accent']}; font-weight: 600; }}
        QComboBox#Combo {{ background: {P['field_bg']}; color: {P['text']}; border: 1px solid {P['field_border']}; border-radius: 6px; padding: 2px 10px; min-height: 22px; font-size: 13px; }}
        QComboBox#Combo:hover {{ border-color: {P['accent']}; }}
        QComboBox#Combo QAbstractItemView {{ background: {P['field_bg']}; color: {P['text']}; border: 1px solid {P['field_border']}; selection-background-color: {P['accent']}; selection-color: {P['on_accent']}; outline: 0; padding: 4px; }}
        QSlider#Slider {{ min-height: 22px; }}
        QSlider#Slider::groove:horizontal {{ height: 4px; background: {P['track']}; border-radius: 2px; }}
        QSlider#Slider::sub-page:horizontal {{ background: {P['accent']}; border-radius: 2px; }}
        QSlider#Slider::handle:horizontal {{ width: 10px; height: 10px; margin: -5px 0; border-radius: 8px; background: {P['accent']}; border: 2px solid {P['panel_bg']}; }}
        QSlider#Slider::handle:horizontal:hover {{ background: {P['accent_hover']}; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px 2px 2px 0; }}
        QScrollBar::handle:vertical {{ background: {P['scroll']}; border-radius: 4px; min-height: 28px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        """

    # ------------------------------------------------------------------ painting
    def paintEvent(self, event):
        P = _PANEL[self._theme_eff]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        max_a = P["shadow_a"]
        for i in range(SHADOW, 0, -1):
            t = 1.0 - (i / float(SHADOW))
            alpha = int(max_a * (t ** 2.4))
            if alpha <= 0:
                continue
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, alpha))
            r = QRectF(SHADOW - i, SHADOW - i + 1.6, w - 2 * (SHADOW - i), h - 2 * (SHADOW - i))
            rad = RADIUS + i * 0.42
            p.drawRoundedRect(r, rad, rad)
        card = QRectF(SHADOW, SHADOW, w - 2 * SHADOW, h - 2 * SHADOW)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(P["panel_bg"]))
        p.drawRoundedRect(card, RADIUS, RADIUS)
        pen = QPen(P["border"])
        pen.setWidthF(1.0)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS - 0.5, RADIUS - 0.5)
        p.end()

    # ------------------------------------------------------------- window events
    def resizeEvent(self, event):
        super().resizeEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._placed:
            self._placed = True
            scr = QApplication.screenAt(self.cursor().pos()) or QApplication.primaryScreen()
            if scr is not None:
                avail = scr.availableGeometry()
                w = min(self.width(), max(400, avail.width() - 40))
                try:
                    body_h = self._body.sizeHint().height()
                except Exception:
                    body_h = 640
                # footer is 66 logical px; +20 covers the body's first-layout sizeHint slack
                # so the shortcut status caption still fits without scrolling
                want = 2 * SHADOW + 38 + body_h + 4 + 66 + 20
                h = min(max(440, want), max(420, avail.height() - 8))
                self.resize(w, h)
                self.move(avail.x() + (avail.width() - w) // 2,
                          avail.y() + (avail.height() - h) // 2)
            QTimer.singleShot(60, self._fit_to_content)

    def _fit_to_content(self):
        """Grow the window by any remaining scroll overflow so nothing is cut off on first open."""
        if not self.isVisible():
            return
        sc = self.findChild(QScrollArea)
        if sc is None:
            return
        scr = QApplication.screenAt(self.cursor().pos()) or QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr is not None else None
        max_h = max(420, avail.height() - 8) if avail is not None else 4000
        for _ in range(3):
            extra = sc.verticalScrollBar().maximum()
            if extra <= 0 or self.height() >= max_h:
                break
            new_h = min(max_h, self.height() + extra)
            if new_h <= self.height():
                break
            self.resize(self.width(), new_h)
            if avail is not None:
                self.move(avail.x() + (avail.width() - self.width()) // 2,
                          avail.y() + max(12, (avail.height() - self.height()) // 2))
            QApplication.processEvents()

    def _on_reset_clicked(self):
        ret = QMessageBox.question(
            self, "恢复默认设置",
            "确定把所有外观与输入辅助设置恢复为默认值吗？\n（开机自启与桌面快捷方式不会改变）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if ret == QMessageBox.StandardButton.Yes:
            self.ctrl.reset_settings()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        self.hide()

    def shutdown(self):
        self._allow_close = True
        self.close()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= SHADOW + 44:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)