# -*- coding: utf-8 -*-
"""Windows 11 Fluent-style translation card.

Top-level translucent, click-through, never-activated window. The visible card
is painted manually (soft shadow + 10 px rounded surface + hairline border) so it
matches Win11 flyouts in both light and dark themes.
"""
import winreg

from PySide6.QtCore import Qt, QRect, QRectF
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

SHADOW = 12         # logical px reserved around the card for the soft shadow
PAD_X = 11
PAD_Y = 8
RADIUS = 8

MIN_W_EN, MAX_W_EN = 236, 360
MIN_W_ZH, MAX_W_ZH = 190, 292

THEMES = {
    "light": {
        "bg": "#F9F9F9", "shadow": (0, 0, 0), "shadow_a": 16,
        "border": (0, 0, 0, 26), "divider": (0, 0, 0, 20),
        "title": "#1A1A1A", "text": "#242424", "soft": "#3B3B3B", "muted": "#5F5F5F",
        "accent": "#0F6CBD", "chip_bg": "#E7F1FB",
    },
    "dark": {
        "bg": "#2B2B2B", "shadow": (0, 0, 0), "shadow_a": 60,
        "border": (255, 255, 255, 28), "divider": (255, 255, 255, 22),
        "title": "#F5F5F5", "text": "#EDEDED", "soft": "#D6D6D6", "muted": "#B3B3B3",
        "accent": "#70CCFF", "chip_bg": "#21405A",
    },
}

F_UI = ["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei"]
F_DISPLAY = ["Segoe UI Variable Display", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei"]
F_ZH = ["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"]


def read_system_theme() -> str:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) else "dark"
    except OSError:
        return "light"


def _font(families, px, weight=QFont.Weight.Normal, italic=False):
    f = QFont()
    f.setFamilies(list(families))
    f.setPixelSize(max(8, int(round(px))))
    f.setWeight(weight)
    f.setItalic(italic)
    return f


def resolve_families(base, custom=""):
    """Prepend a user-chosen font family in front of the built-in fallback chain."""
    base = list(base)
    if custom:
        return [custom] + [b for b in base if b != custom]
    return base


def _wrap_height(text, font, width) -> int:
    fm = QFontMetrics(font)
    rect = fm.boundingRect(QRect(0, 0, max(10, int(width)), 10000),
                           int(Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere), text)
    return max(int(fm.height()), int(rect.height()))


def _elide_to_lines(text, font, width, max_lines) -> str:
    fm = QFontMetrics(font)
    full_h = _wrap_height(text, font, width)
    if full_h <= max_lines * fm.lineSpacing() + 2:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _wrap_height(text[:mid] + "…", font, width) <= max_lines * fm.lineSpacing() + 2:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip(" ;,，；") + "…"


def _clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            # Detach immediately so the old labels cannot paint over the new card
            # for a frame while deleteLater() is pending.
            w.hide()
            w.setParent(None)
            w.deleteLater()
        else:
            sub = item.layout()
            if sub is not None:
                _clear_layout(sub)


class CardWindow(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setWindowTitle("随输词译")
        self._layout = QVBoxLayout(self)
        self._card_scale = 1.0
        self._font_scale = 1.0
        self._font_family = ""
        self._radius = float(RADIUS)
        self._apply_margins()
        self._layout.setSpacing(0)
        self._data = None
        self._theme = "light"
        self.hide()

    # -- style: user-adjustable scale / font --------------------------------
    def _apply_margins(self):
        self._layout.setContentsMargins(
            SHADOW + self._s(PAD_X), SHADOW + self._s(PAD_Y),
            SHADOW + self._s(PAD_X), SHADOW + self._s(PAD_Y),
        )

    def _s(self, value, minimum=0):
        """Scale a layout dimension by the card scale."""
        return max(minimum, int(round(float(value) * self._card_scale)))

    def _fs(self, base_px):
        """Effective font pixel size = base * card scale * font scale."""
        return max(8.0, float(base_px) * self._card_scale * self._font_scale)

    def _fams(self, base):
        return resolve_families(base, self._font_family)

    def set_style(self, card_scale=None, font_scale=None, font_family=None):
        changed = False
        if card_scale is not None:
            cs = max(0.7, min(1.6, float(card_scale)))
            if abs(cs - self._card_scale) > 1e-6:
                self._card_scale = cs
                changed = True
        if font_scale is not None:
            fs = max(0.7, min(1.6, float(font_scale)))
            if abs(fs - self._font_scale) > 1e-6:
                self._font_scale = fs
                changed = True
        if font_family is not None:
            fam = str(font_family or "").strip()
            if fam != self._font_family:
                self._font_family = fam
                changed = True
        if not changed:
            return
        self._radius = RADIUS * self._card_scale
        self._apply_margins()
        if self._data is not None:
            self.set_content(self._data, theme=self._theme)
        self.update()

    # -- theme ---------------------------------------------------------------
    def set_theme(self, theme: str):
        theme = "dark" if theme == "dark" else "light"
        if theme != self._theme:
            self._theme = theme
            if self._data is not None:
                self.set_content(self._data, theme=theme)

    def current_theme(self):
        return self._theme

    # -- warm-up -------------------------------------------------------------
    def warm_up(self, theme):
        """Paint once off-screen so the first real card does not pay first-paint cost."""
        try:
            sample = {"kind": "en", "word": "warmup", "phonetic": "", "pos": [["n.", ["预热"]]],
                      "meta": "", "forms": "", "show_meta": False, "show_forms": False}
            self.set_content(sample, theme=theme)
            self.move(-12000, -12000)
            self.show()
            QApplication.processEvents()
            self.hide()
        except Exception:
            try:
                self.hide()
            except Exception:
                pass
        finally:
            _clear_layout(self._layout)
            self._data = None

    # -- content -------------------------------------------------------------
    def set_content(self, data, theme=None):
        if theme:
            theme = "dark" if theme == "dark" else "light"
            self._theme = theme
        T = THEMES[self._theme]
        self._data = data
        _clear_layout(self._layout)
        if data["kind"] == "en":
            content_w, content_h = self._build_en(data, T)
        else:
            content_w, content_h = self._build_zh(data, T)
        self._content_w = content_w
        w = content_w + 2 * (SHADOW + self._s(PAD_X))
        h = content_h + 2 * (SHADOW + self._s(PAD_Y))
        self.setFixedSize(w, h)
        self._layout.activate()
        self.update()

    def _lbl(self, text, font, color, wrap=False, width=None, height=None,
             align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter):
        lab = QLabel(text)
        lab.setFont(font)
        lab.setStyleSheet(f"color: {color}; background: transparent;")
        lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        lab.setAlignment(align)
        if wrap:
            lab.setWordWrap(True)
        if width is not None:
            lab.setFixedWidth(int(width))
        if height is not None:
            lab.setFixedHeight(int(height))
        return lab

    def _chip(self, text, font, T, height=None):
        if height is None:
            height = self._s(18)
        pad = self._s(6)
        rad = self._s(5)
        lab = QLabel(text)
        lab.setFont(font)
        lab.setFixedHeight(int(height))
        lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lab.setStyleSheet(
            f"color: {T['accent']}; background-color: {T['chip_bg']}; "
            f"border-radius: {rad}px; padding: 0px {pad}px;"
        )
        lab.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        return lab

    @staticmethod
    def _hbox(spacing=0):
        lay = QHBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(spacing)
        return lay

    def _row_widget(self, layout, height):
        w = QWidget()
        w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        w.setStyleSheet("background: transparent;")
        w.setLayout(layout)
        w.setFixedHeight(int(height))
        layout.setContentsMargins(0, 0, 0, 0)
        return w

    def _spacer(self, h):
        w = QWidget()
        w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        w.setFixedHeight(int(h))
        return w

    def _divider(self, T):
        w = QWidget()
        w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        w.setFixedHeight(1)
        c = T["divider"]
        w.setStyleSheet(f"background-color: rgba({c[0]},{c[1]},{c[2]},{c[3]});")
        return w

    # -- English -> Chinese --------------------------------------------------
    def _build_en(self, data, T):
        word = str(data.get("word") or "")
        phonetic = str(data.get("phonetic") or "")
        pos_list = data.get("pos") or []
        meta = str(data.get("meta") or "")
        forms = str(data.get("forms") or "")
        show_meta = data.get("show_meta", True)
        show_forms = data.get("show_forms", True)

        f_word = _font(self._fams(F_DISPLAY), self._fs(23), QFont.Weight.DemiBold)
        f_phon = _font(self._fams(F_UI), self._fs(12), QFont.Weight.Normal)
        f_chip = _font(self._fams(F_UI), self._fs(10), QFont.Weight.DemiBold)
        f_meta = _font(self._fams(F_UI), self._fs(10), QFont.Weight.Medium)
        f_pos = _font(self._fams(F_UI), self._fs(11.5), QFont.Weight.DemiBold)
        f_def = _font(self._fams(F_UI), self._fs(13.5), QFont.Weight.Normal)
        f_forms = _font(self._fams(F_UI), self._fs(10), QFont.Weight.Normal)

        fm_word = QFontMetrics(f_word)
        fm_phon = QFontMetrics(f_phon)
        fm_chip = QFontMetrics(f_chip)
        fm_pos = QFontMetrics(f_pos)
        fm_def = QFontMetrics(f_def)
        fm_forms = QFontMetrics(f_forms)
        fm_meta = QFontMetrics(f_meta)

        chip_w = fm_chip.horizontalAdvance("英 → 中") + 2 * self._s(6)
        header_nat = (fm_word.horizontalAdvance(word)
                      + (self._s(7) + fm_phon.horizontalAdvance(f"/{phonetic}/") if phonetic else 0)
                      + self._s(12) + chip_w)
        nat_w = header_nat
        rows_src = []
        for pair in pos_list[:4]:
            try:
                p, defs = pair[0], pair[1]
            except Exception:
                continue
            if isinstance(defs, (list, tuple)):
                defs = "；".join(str(x) for x in defs if x)
            defs = str(defs or "").strip()
            if not defs:
                continue
            rows_src.append((str(p), defs))
            nat_w = max(nat_w, fm_pos.horizontalAdvance(str(p)) + self._s(7) + fm_def.horizontalAdvance(defs))
        if show_forms and forms and forms.strip():
            nat_w = max(nat_w, fm_forms.horizontalAdvance("词形  " + forms.strip()))
        if show_meta and meta and meta.strip():
            nat_w = max(nat_w, fm_meta.horizontalAdvance(meta.strip()) + 4)
        content_w = max(MIN_W_EN * self._card_scale,
                        min(MAX_W_EN * self._card_scale, int(round(nat_w)) + 2))
        self._apply_margins()

        y = 0
        # --- header row (elide very long headwords so they can never spill out of the card)
        header_h = max(fm_word.height(), fm_phon.height(), self._s(18)) + 1
        phon_text = f"/{phonetic}/" if phonetic else ""
        fixed_w = chip_w + self._s(12) + ((self._s(7) + fm_phon.horizontalAdvance(phon_text)) if phonetic else 0)
        word_avail = max(60, content_w - fixed_w)
        word_disp = word
        if fm_word.horizontalAdvance(word_disp) > word_avail:
            word_disp = fm_word.elidedText(word_disp, Qt.TextElideMode.ElideRight, word_avail)
        hlay = self._hbox(0)
        word_lab = self._lbl(word_disp, f_word, T["title"],
                             width=min(word_avail, fm_word.horizontalAdvance(word_disp) + 2),
                             height=header_h, align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hlay.addWidget(word_lab)
        if phonetic:
            hlay.addSpacing(self._s(7))
            phon_lab = self._lbl(phon_text, f_phon, T["muted"],
                                 width=fm_phon.horizontalAdvance(phon_text) + 2,
                                 height=header_h, align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
            hlay.addWidget(phon_lab)
        hlay.addStretch(1)
        chip = self._chip("英 → 中", f_chip, T)
        hlay.addWidget(chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self._layout.addWidget(self._row_widget(hlay, header_h))
        y += header_h

        # --- meta badges
        if show_meta and meta.strip():
            y += self._s(2)
            meta_text = fm_meta.elidedText(meta.strip(), Qt.TextElideMode.ElideRight, content_w)
            meta_h = fm_meta.height()
            self._layout.addWidget(self._lbl(meta_text, f_meta, T["accent"], height=meta_h, width=content_w))
            y += meta_h

        has_forms = bool(show_forms and forms.strip())
        if rows_src or has_forms:
            # --- divider
            y += self._s(6)
            self._layout.addWidget(self._divider(T))
            y += 1 + self._s(6)

        # --- part-of-speech / definitions
        max_pos_w = max([fm_pos.horizontalAdvance(p) for p, _ in rows_src] + [0])
        defs_avail = max(60, content_w - max_pos_w - self._s(7))
        first_row = True
        for p, defs in rows_src:
            text = _elide_to_lines(defs, f_def, defs_avail, 2)
            dh = _wrap_height(text, f_def, defs_avail)
            row_h = max(fm_pos.height(), dh)
            if not first_row:
                y += self._s(3)
                self._layout.addWidget(self._spacer(self._s(3)))
            first_row = False
            rlay = self._hbox(0)
            p_w = max_pos_w + 2
            p_lab = self._lbl(p, f_pos, T["accent"], width=p_w, height=row_h,
                              align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            p_lab.setContentsMargins(0, self._s(1), 0, 0)
            rlay.addWidget(p_lab)
            rlay.addSpacing(self._s(5))
            d_lab = self._lbl(text, f_def, T["text"], wrap=True, width=defs_avail, height=row_h,
                              align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            rlay.addWidget(d_lab)
            self._layout.addWidget(self._row_widget(rlay, row_h))
            y += row_h

        # --- inflected forms
        if has_forms:
            y += self._s(6)
            forms_text = "词形  " + forms.strip()
            forms_text = fm_forms.elidedText(forms_text, Qt.TextElideMode.ElideRight, content_w)
            forms_h = fm_forms.height()
            self._layout.addWidget(self._lbl(forms_text, f_forms, T["muted"], height=forms_h, width=content_w))
            y += forms_h

        return content_w, y

    # -- Chinese pinyin -> English ------------------------------------------
    def _build_zh(self, data, T):
        items = (data.get("items") or [])[:5]
        pinyin_input = data.get("input") or ""
        partial = bool(data.get("partial"))

        f_chip = _font(self._fams(F_UI), self._fs(10), QFont.Weight.DemiBold)
        f_input = _font(self._fams(F_UI), self._fs(10.5), QFont.Weight.Medium)
        f_idx = _font(self._fams(F_UI), self._fs(10), QFont.Weight.DemiBold)
        # The Chinese candidate is only an anchor for the eye; the English
        # translation is the focal point of the Chinese -> English card.
        f_word = _font(self._fams(F_ZH), self._fs(12.5), QFont.Weight.Medium)
        f_pin = _font(self._fams(F_UI), self._fs(10), QFont.Weight.Normal)
        f_def = _font(self._fams(F_UI), self._fs(15.5), QFont.Weight.DemiBold)

        fm_chip = QFontMetrics(f_chip)
        fm_input = QFontMetrics(f_input)
        fm_idx = QFontMetrics(f_idx)
        fm_word = QFontMetrics(f_word)
        fm_pin = QFontMetrics(f_pin)
        fm_def = QFontMetrics(f_def)

        single = len(items) == 1
        INDEX_W = self._s(12)
        INDENT = 0 if single else INDEX_W + self._s(6)
        chip_text = "中 → 英"
        chip_w = fm_chip.horizontalAdvance(chip_text) + 2 * self._s(6)
        tail = "前缀补全" if partial else ""
        header_nat = (chip_w + self._s(7) + fm_input.horizontalAdvance(pinyin_input)
                      + (self._s(6) + fm_input.horizontalAdvance(tail) if tail else 0))
        prepared = []
        for i, it in enumerate(items):
            wword = it.get("word") or ""
            pinyin = it.get("pinyin") or ""
            defs = (it.get("defs") or "").strip()
            prepared.append((str(i + 1), wword, pinyin, defs))
        if single and prepared:
            _idx, wword, _pinyin, defs = prepared[0]
            # Single entry: the small Chinese word rides on the header line so the
            # large English translation below gets the full card width.
            header_nat = max(header_nat,
                             chip_w + self._s(7) + fm_input.horizontalAdvance(pinyin_input)
                             + self._s(6) + self._s(5) + fm_word.horizontalAdvance(wword) + self._s(6))
            nat_w = max(header_nat, fm_def.horizontalAdvance(defs))
        else:
            nat_w = header_nat
            for _idx, wword, pinyin, defs in prepared:
                line1_nat = (INDEX_W + self._s(6) + fm_word.horizontalAdvance(wword)
                             + self._s(7) + fm_pin.horizontalAdvance(pinyin))
                nat_w = max(nat_w, line1_nat)
                if defs:
                    nat_w = max(nat_w, INDENT + fm_def.horizontalAdvance(defs))
        content_w = max(MIN_W_ZH * self._card_scale,
                        min(MAX_W_ZH * self._card_scale, int(round(nat_w)) + 2))
        self._apply_margins()

        y = 0
        # --- compact header: [中 → 英] pinyin (+ · 中文词 when only one entry)
        header_h = max(self._s(18), fm_chip.height(), fm_input.height())
        if single and prepared:
            header_h = max(header_h, fm_word.height())
        # Elide an over-long pinyin buffer so it cannot push the header past the card edge.
        pin_avail = content_w - (fm_chip.horizontalAdvance(chip_text) + self._s(18)) - self._s(7)
        if tail:
            pin_avail -= self._s(6) + fm_input.horizontalAdvance(tail)
        if single and prepared:
            pin_avail -= self._s(6) + fm_input.horizontalAdvance("·") + self._s(5) + fm_word.horizontalAdvance(prepared[0][1])
        pin_avail = max(40, pin_avail)
        pin_disp = pinyin_input
        if fm_input.horizontalAdvance(pin_disp) > pin_avail:
            pin_disp = fm_input.elidedText(pin_disp, Qt.TextElideMode.ElideMiddle, pin_avail)
        hlay = self._hbox(0)
        hlay.addWidget(self._chip(chip_text, f_chip, T), 0, Qt.AlignmentFlag.AlignVCenter)
        hlay.addSpacing(self._s(7))
        hlay.addWidget(self._lbl(pin_disp, f_input, T["muted"], height=header_h,
                                 align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter))
        if tail:
            hlay.addSpacing(self._s(6))
            hlay.addWidget(self._lbl(tail, f_input, T["accent"], height=header_h,
                                     align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter))
        if single and prepared:
            _idx, wword, _pinyin, _defs = prepared[0]
            hlay.addSpacing(self._s(6))
            hlay.addWidget(self._lbl("·", f_input, T["muted"], height=header_h,
                                     align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter))
            hlay.addSpacing(self._s(5))
            hlay.addWidget(self._lbl(wword, f_word, T["soft"], height=header_h,
                                     align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter))
        hlay.addStretch(1)
        self._layout.addWidget(self._row_widget(hlay, header_h))
        y += header_h

        def_avail = content_w - INDENT
        defs_max_lines = 2
        if single and prepared:
            _idx, _wword, _pinyin, defs = prepared[0]
            if defs:
                y += self._s(4)
                self._layout.addWidget(self._spacer(self._s(4)))
                text = _elide_to_lines(defs, f_def, def_avail, defs_max_lines)
                dh = _wrap_height(text, f_def, def_avail)
                d_lab = self._lbl(text, f_def, T["title"], wrap=True, width=def_avail, height=dh,
                                  align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
                self._layout.addWidget(d_lab)
                y += dh
            return content_w, y

        y += self._s(5)
        self._layout.addWidget(self._spacer(self._s(5)))
        for n, (idx, wword, pinyin, defs) in enumerate(prepared):
            if n > 0:
                y += self._s(6)
                self._layout.addWidget(self._spacer(self._s(6)))
            line1_h = max(fm_word.height(), fm_pin.height(), fm_idx.height()) + 1
            l1 = self._hbox(0)
            i_lab = self._lbl(idx, f_idx, T["accent"], width=INDEX_W, height=line1_h,
                              align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            l1.addWidget(i_lab)
            l1.addSpacing(self._s(6))
            w_w = fm_word.horizontalAdvance(wword) + 2
            w_lab = self._lbl(wword, f_word, T["soft"], width=w_w, height=line1_h,
                              align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            l1.addWidget(w_lab)
            l1.addSpacing(self._s(7))
            p_lab = self._lbl(pinyin, f_pin, T["muted"], width=max(10, fm_pin.horizontalAdvance(pinyin) + 2),
                              height=line1_h, align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
            l1.addWidget(p_lab)
            l1.addStretch(1)
            self._layout.addWidget(self._row_widget(l1, line1_h))
            y += line1_h

            if defs:
                text = _elide_to_lines(defs, f_def, def_avail, defs_max_lines)
                dh = _wrap_height(text, f_def, def_avail)
                l2 = self._hbox(0)
                l2.addSpacing(INDENT)
                d_lab = self._lbl(text, f_def, T["title"], wrap=True, width=def_avail, height=dh,
                                  align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
                l2.addWidget(d_lab)
                self._layout.addWidget(self._row_widget(l2, dh))
                y += dh
        return content_w, y

    # -- painting ------------------------------------------------------------
    def paintEvent(self, event):
        T = THEMES[self._theme]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        # Soft ambient shadow simulated with stacked translucent rounded rectangles.
        sr, sg, sb = T["shadow"]
        max_a = T["shadow_a"]
        for i in range(SHADOW, 0, -1):
            t = 1.0 - (i / float(SHADOW))
            alpha = int(max_a * (t ** 2.4))
            if alpha <= 0:
                continue
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(sr, sg, sb, alpha))
            r = QRectF(SHADOW - i, SHADOW - i + 1.2, w - 2 * (SHADOW - i), h - 2 * (SHADOW - i))
            rad = self._radius + i * 0.42
            p.drawRoundedRect(r, rad, rad)
        card = QRectF(SHADOW, SHADOW, w - 2 * SHADOW, h - 2 * SHADOW)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(T["bg"]))
        p.drawRoundedRect(card, self._radius, self._radius)
        # Hairline border like Win11 flyouts (drawn inside the card bounds).
        bc = T["border"]
        pen = p.pen()
        pen.setColor(QColor(bc[0], bc[1], bc[2], bc[3]))
        pen.setWidthF(1.0)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        inset = card.adjusted(0.5, 0.5, -0.5, -0.5)
        p.drawRoundedRect(inset, max(1.0, self._radius - 0.5), max(1.0, self._radius - 0.5))
        p.end()