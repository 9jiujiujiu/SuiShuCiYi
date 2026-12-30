# -*- coding: utf-8 -*-
"""Offline dictionary lookups (SQLite, read-only, in-process)."""
import functools
import json
import re
import sqlite3
import threading
import unicodedata
from pathlib import Path

from .paths import db_path

PINYIN_RE = re.compile(r"^[a-zv']+$")


class DictionaryError(RuntimeError):
    """Raised when the bundled dictionary is missing, unreadable or corrupt."""


def _fmt_defs(defs: str, max_len: int = 120) -> str:
    text = defs.strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip("; ,") + "…"
    return text


class Dictionary:
    def __init__(self, path=None):
        self.path = str(path or db_path())
        self._local = threading.local()
        self._lock = threading.Lock()
        self._conn = self._open()
        # Warm the page cache for typical lookups without blocking startup for long.
        try:
            self._conn.execute("SELECT count(*) FROM en").fetchone()
        except Exception:
            pass

    def _open(self):
        p = Path(self.path)
        if not p.is_file():
            raise DictionaryError(f"词库文件缺失：{p}")
        try:
            # Read-only URI: never create an empty dictionary next to a missing one.
            uri = p.resolve().as_uri() + "?mode=ro"
            con = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=2.0)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA cache_size=-16000")
            con.execute("PRAGMA mmap_size=134217728")
            # Validate the schema now so a truncated/wrong file fails at startup
            # with a clear message instead of throwing on every keystroke.
            con.execute("SELECT 1 FROM en LIMIT 1").fetchone()
            con.execute("SELECT 1 FROM zh LIMIT 1").fetchone()
        except sqlite3.Error as exc:
            raise DictionaryError(f"词库文件无法读取或已损坏：{p}（{exc}）") from exc
        return con

    @functools.lru_cache(maxsize=4096)
    def lookup_en(self, raw_word: str):
        word = (raw_word or "").strip().lower().replace("’", "'")
        if not word or len(word) > 48:
            return None
        candidates = [word]
        if word.endswith("'s") and len(word) > 2:
            candidates.append(word[:-2])
        row = None
        for w in candidates:
            row = self._conn.execute(
                "SELECT display_word, phonetic, pos_json, meta, forms FROM en WHERE word=?",
                (w,),
            ).fetchone()
            if row is not None:
                break
        if row is None:
            return None
        try:
            pos = json.loads(row["pos_json"])
        except Exception:
            pos = []
        return {
            "kind": "en",
            "word": row["display_word"],
            "phonetic": row["phonetic"],
            "pos": pos,
            "meta": row["meta"],
            "forms": row["forms"],
        }

    @staticmethod
    def _syllable_boundaries(pinyin_disp: str):
        parts = [p for p in pinyin_disp.split() if p]
        pos = 0
        out = set()
        for p in parts[:-1]:
            pos += len(Dictionary._syllable_key(p))
            out.add(pos)
        return out

    @staticmethod
    def _syllable_key(s: str) -> str:
        # Small local copy so lookup does not import the build-time pinyin helpers.
        table = str.maketrans({"ü": "v", "ǖ": "v", "ǘ": "v", "ǚ": "v", "ǜ": "v"})
        s = s.translate(table).lower()
        s = unicodedata.normalize("NFD", s)
        s = "".join(ch for ch in s if not unicodedata.combining(ch))
        s = s.replace("u:", "v")
        return re.sub(r"[^a-zv]", "", s)

    @functools.lru_cache(maxsize=4096)
    def lookup_zh(self, raw_pinyin: str, limit: int = 3):
        raw = (raw_pinyin or "").strip().lower().replace("’", "'")
        if not raw or not PINYIN_RE.match(raw):
            return None
        boundaries = []
        clean = []
        pos = 0
        for ch in raw:
            if ch == "'":
                boundaries.append(pos)
            else:
                clean.append(ch)
                pos += 1
        key = "".join(clean)
        if not key or len(key) > 36:
            return None
        # With an explicit apostrophe (e.g. xi'an) look further down the homophone
        # list so syllable-boundary matches such as 西安 can be promoted.
        fetch_n = 60 if boundaries else 10
        rows = self._conn.execute(
            "SELECT word, pinyin_disp, defs FROM zh WHERE pinyin=? ORDER BY rank LIMIT ?",
            (key, fetch_n),
        ).fetchall()
        partial = False
        if not rows:
            partial = True
            rows = self._conn.execute(
                "SELECT word, pinyin_disp, defs FROM zh WHERE pinyin>? AND pinyin<? "
                "ORDER BY score DESC LIMIT 12",
                (key, key + "\uffff"),
            ).fetchall()
        if not rows:
            return None
        items = [
            {"word": r["word"], "pinyin": r["pinyin_disp"], "defs": _fmt_defs(r["defs"])}
            for r in rows
        ]
        if boundaries:
            wanted = set(boundaries)

            def matches(item):
                return wanted.issubset(self._syllable_boundaries(item["pinyin"]))

            # Keep boundary-compatible candidates first (e.g. xi'an -> 西安) and drop
            # clearly incompatible ones when at least one compatible match exists.
            good = [it for it in items if matches(it)]
            if good:
                items = good
        return {
            "kind": "zh",
            "input": key,
            "partial": partial,
            "items": items[: max(1, min(limit, 5))],
        }


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    d = Dictionary()
    for w in ["abandon", "apple", "study", "china", "may", "run", "well-known"]:
        print(d.lookup_en(w))
    for p in ["xuexi", "pingguo", "shijian", "nihao", "lvxing", "luse", "xi'an", "xuex", "pingg"]:
        print(p, d.lookup_zh(p))