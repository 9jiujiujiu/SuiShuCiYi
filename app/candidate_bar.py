# -*- coding: utf-8 -*-
"""Locate the Windows 11 Microsoft Pinyin candidate bar on screen.

Windows 11 renders the candidate bar inside the full-screen TextInputHost XAML
window, so it has no queryable HWND. When a pinyin composition starts we take a
small in-memory screenshot just before the first key is delivered and one after
the bar appears; the diff's largest wide/tall block is the candidate bar. Frames
never touch disk. If detection fails the caller falls back to caret geometry.
"""
import threading

import numpy as np

from . import winutil

try:
    import mss
except Exception:  # pragma: no cover - optional fallback
    mss = None

_tls = threading.local()


def _sct():
    s = getattr(_tls, "sct", None)
    if s is None:
        s = mss.mss()
        _tls.sct = s
    return s


def capture(rect):
    if mss is None or not rect:
        return None
    shot = _sct().grab({
        "left": int(rect["left"]), "top": int(rect["top"]),
        "width": int(rect["width"]), "height": int(rect["height"]),
    })
    # mss returns BGRA; keep the three colour channels (diff does not care about order).
    return np.asarray(shot, dtype=np.uint8)[:, :, :3].copy()


def foreground_capture_rect(margin=70, max_w=2600, max_h=1600):
    hwnd = winutil.get_foreground()
    if not hwnd:
        return None
    wr = winutil.get_window_rect(hwnd)
    mi = winutil.monitor_info_for_window(hwnd)
    if not wr or not mi:
        return None
    left, top, right, bottom = wr
    ml, mt, mr, mb = mi["monitor"]
    left = max(left - margin, ml)
    top = max(top - margin, mt)
    right = min(right + margin, mr)
    bottom = min(bottom + margin, mb)
    if right - left < 80 or bottom - top < 60:
        return None
    return {
        "left": int(left), "top": int(top),
        "width": int(min(right - left, max_w)),
        "height": int(min(bottom - top, max_h)),
        "fg": int(hwnd),
    }


def capture_foreground_pre():
    """Called from the hook thread before the first letter reaches the app."""
    if mss is None:
        return None
    rect = foreground_capture_rect()
    if not rect:
        return None
    try:
        img = capture(rect)
    except Exception:
        return None
    if img is None:
        return None
    return (rect, img)


def _find_bands(mask, gap=7):
    """Row bands of changed pixels; small empty gaps (text line spacing) are merged."""
    row_counts = mask.sum(axis=1)
    rows = np.flatnonzero(row_counts > 0)
    if rows.size == 0:
        return []
    bands = []
    start = prev = int(rows[0])
    for y in rows[1:]:
        y = int(y)
        if y - prev > gap + 1:
            bands.append((start, prev + 1))
            start = y
        prev = y
    bands.append((start, prev + 1))
    return bands


def locate_candidate_bar(rect, pre, post, debug=False):
    """Return {left, top, width, height, ...} in physical screen pixels or None."""
    if pre is None or post is None or pre.shape != post.shape:
        return None
    try:
        diff = np.abs(pre.astype(np.int16) - post.astype(np.int16)).max(axis=2)
    except Exception:
        return None
    mask = diff > 24
    if int(mask.sum()) < 180:
        return None
    candidates = []
    for (top, bottom) in _find_bands(mask, gap=7):
        h = bottom - top
        if h < 24 or h > 96:
            continue
        band = mask[top:bottom]
        col_any = band.any(axis=0)
        cols = np.flatnonzero(col_any)
        if cols.size == 0:
            continue
        span = int(cols[-1] - cols[0] + 1)
        pixels = int(band.sum())
        peak = int(band.sum(axis=1).max())
        if span < 170 or pixels < 200 or peak < 20:
            continue
        # Text rows of a candidate bar span a wide horizontal range; a stray line of
        # typed text is much narrower and is rejected by the span threshold above.
        density = pixels / float(max(1, span * h))
        score = span * h * (0.5 + min(density, 0.6))
        candidates.append({
            "left": int(rect["left"] + int(cols[0])),
            "top": int(rect["top"] + top),
            "width": span,
            "height": int(h),
            "pixels": pixels,
            "peak": peak,
            "density": round(density, 3),
            "score": float(score),
        })
    if not candidates:
        return None
    # Prefer the broadest block; when two bands are close in score prefer the lower
    # one because the candidate bar sits underneath the inline composition text.
    candidates.sort(key=lambda c: -c["score"])
    best = candidates[0]
    if len(candidates) > 1:
        second = candidates[1]
        if (best["top"] < second["top"] and second["score"] >= best["score"] * 0.45
                and second["width"] >= best["width"] * 0.55):
            best = second
    if debug:
        return {"best": best, "all": candidates}
    return best