#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the offline SQLite dictionary used by 随输词译.

Sources:
  * ECDICT core StarDict (MIT)  -> English -> Chinese entries
  * CC-CEDICT StarDict (CC BY-SA 4.0) -> Chinese -> English entries
  * jieba dict.txt (MIT) -> simplified-Chinese word frequencies for ranking

Usage:
  python tools/build_dict.py --ecdict <dir> --cedict <dir> --jieba <dict.txt> --out resources/dictionary.db
"""
import argparse
import gzip
import json
import os
import re
import sqlite3
import struct
import sys
import unicodedata
from collections import OrderedDict, defaultdict

CJK_RE = re.compile(r"[\u3400-\u9fff]")


def load_stardict(base, prefix):
    ifo = {}
    with open(os.path.join(base, prefix + ".ifo"), encoding="utf-8") as f:
        for line in f:
            if "=" in line:
                k, v = line.rstrip("\n").split("=", 1)
                ifo[k] = v
    count = int(ifo.get("wordcount", "0"))
    idx = open(os.path.join(base, prefix + ".idx"), "rb").read()
    dict_bytes = gzip.open(os.path.join(base, prefix + ".dict.dz"), "rb").read()
    pos = 0
    rows = []
    for _ in range(count):
        zero = idx.index(b"\x00", pos)
        word = idx[pos:zero].decode("utf-8", "replace")
        pos = zero + 1
        off, size = struct.unpack(">II", idx[pos:pos + 8])
        pos += 8
        rows.append((word, dict_bytes[off:off + size].decode("utf-8", "replace")))
    return rows, ifo


# --------------------------------------------------------------------------
# English -> Chinese (ECDICT)
# --------------------------------------------------------------------------

POS_MAP = {
    "a.": "adj.",
    "adj.": "adj.",
    "ad.": "adv.",
    "adv.": "adv.",
    "vt.": "v.",
    "vi.": "v.",
    "v.": "v.",
    "n.": "n.",
    "prep.": "prep.",
    "conj.": "conj.",
    "pron.": "pron.",
    "art.": "art.",
    "num.": "num.",
    "int.": "int.",
    "interj.": "int.",
    "aux.": "aux.",
    "abbr.": "abbr.",
    "pl.": "n.",
}

FORM_LABELS = {
    "过去式": "过去式",
    "过去分词": "过去分词",
    "现在分词": "现在分词",
    "第三人称单数": "三单",
    "复数": "复数",
    "比较级": "比较级",
    "最高级": "最高级",
    "过去式和过去分词": "过去式/过去分词",
    "现在分词和动名词": "现在分词",
}


def clean_en_senses(text, limit=6):
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    parts = re.split(r"[,，;；]", text)
    out = []
    for part in parts:
        part = part.strip(" \t\r\n.。:：")
        if not part:
            continue
        # Drop examples after a colon, they are usually long explanatory notes.
        part = part.strip()
        if len(part) > 28:
            part = part[:27].rstrip() + "…"
        if part not in out:
            out.append(part)
        if len(out) >= limit:
            break
    return out


def format_phonetic(raw):
    p = raw.strip()
    p = p.replace("'", "ˈ").replace(",", "ˌ").replace(":", "ː")
    p = p.replace("əː", "ɜː")
    p = re.sub(r"\s+", " ", p)
    return p.strip()


def format_forms(raw):
    parts = [p.strip() for p in raw.split("/") if p.strip()]
    groups = OrderedDict()
    for part in parts:
        m = re.match(r"^([^:：]+)[:：]\s*(.+)$", part)
        if not m:
            continue
        label = FORM_LABELS.get(m.group(1).strip(), m.group(1).strip())
        value = m.group(2).strip()
        if not value:
            continue
        groups.setdefault(value, [])
        if label not in groups[value]:
            groups[value].append(label)
    out = []
    for value, labels in groups.items():
        out.append("/".join(labels) + " " + value)
    return " · ".join(out)


def parse_en_entry(word, raw):
    text = raw.replace("\r\n", "\n").strip()
    if not text:
        return None
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    phonetic = ""
    meta = ""
    body_start = 0
    if lines and "/" in lines[0]:
        header = lines[0]
        left = header.find("/")
        right = header.rfind("/")
        if right > left:
            phonetic = format_phonetic(header[left + 1:right])
            rest = (header[:left] + " " + header[right + 1:]).strip()
            m = re.search(r"\[([^\]]+)\]", rest)
            if m:
                meta = " · ".join(x.strip() for x in m.group(1).split("·") if x.strip())
            body_start = 1
    pos_groups = OrderedDict()
    domain_defs = []
    forms_raw = ""
    for line in lines[body_start:]:
        if line.startswith("词形：") or line.startswith("词形:"):
            forms_raw = re.split(r"[:：]", line, 1)[1]
            continue
        m = re.match(r"^\[([^\]]+)\]\s*(.+)$", line)
        if m and not re.match(r"^[a-zA-Z]{1,6}\.$", m.group(1).strip()):
            senses = clean_en_senses(m.group(2), limit=3)
            if senses:
                domain_defs.append((m.group(1).strip(), senses))
            continue
        m = re.match(r"^([a-zA-Z]{1,6}\.)\s*(.+)$", line)
        if m:
            pos_raw = m.group(1).lower()
            pos = POS_MAP.get(pos_raw, pos_raw)
            senses = clean_en_senses(m.group(2), limit=5)
            if senses:
                pos_groups.setdefault(pos, [])
                for s in senses:
                    if s not in pos_groups[pos]:
                        pos_groups[pos].append(s)
        else:
            # Continuation without a POS marker: append to the last POS group.
            senses = clean_en_senses(line, limit=3)
            if senses:
                if pos_groups:
                    last_key = next(reversed(pos_groups))
                    for s in senses:
                        if s not in pos_groups[last_key]:
                            pos_groups[last_key].append(s)
                else:
                    domain_defs.append(("释义", senses))
    formatted_pos = []
    for i, (pos, senses) in enumerate(pos_groups.items()):
        cap = 4 if i == 0 else (3 if i == 1 else 2)
        selected = senses[:cap]
        if selected:
            formatted_pos.append([pos, selected])
        if len(formatted_pos) >= 3:
            break
    if not formatted_pos and domain_defs:
        # Only domain-specific definitions exist, e.g. technical words.
        for tag, senses in domain_defs[:2]:
            formatted_pos.append([tag, senses[:3]])
    if not formatted_pos:
        return None
    return {
        "word": word,
        "phonetic": phonetic,
        "pos": formatted_pos,
        "meta": meta,
        "forms": format_forms(forms_raw) if forms_raw else "",
    }


def import_en(rows, con):
    best = {}
    skipped = 0
    for word, raw in rows:
        w = word.strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z'\-]*", w):
            continue
        parsed = parse_en_entry(w, raw)
        if not parsed:
            skipped += 1
            continue
        key = w.lower()
        score = (len(parsed["meta"].split(" · ")) if parsed["meta"] else 0) * 10
        score += len(parsed["pos"]) * 4 + sum(len(s) for _, s in parsed["pos"])
        if w == key:
            score += 1  # slight preference for the lowercase headword
        prev = best.get(key)
        if prev is None or score > prev[0]:
            best[key] = (score, parsed)
    cur = con.cursor()
    data = []
    for key, (_score, parsed) in best.items():
        data.append((key, parsed["phonetic"], json.dumps(parsed["pos"], ensure_ascii=False),
                     parsed["meta"], parsed["forms"], parsed["word"]))
    cur.executemany(
        "INSERT OR REPLACE INTO en(word, phonetic, pos_json, meta, forms, display_word) VALUES (?,?,?,?,?,?)",
        data,
    )
    print(f"[en] parsed={len(best)} skipped={skipped}")
    return len(best)


# --------------------------------------------------------------------------
# Chinese -> English (CC-CEDICT)
# --------------------------------------------------------------------------

PINYIN_VOWELS = {
    "ü": "v", "ǖ": "v", "ǘ": "v", "ǚ": "v", "ǜ": "v", "ǚ": "v",
    "ń": "n", "ň": "n", "ǹ": "n", "ḿ": "m", "m̀": "m",
}


def pinyin_to_key(display):
    s = display.strip().lower()
    for a, b in PINYIN_VOWELS.items():
        s = s.replace(a, b)
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("u:", "v").replace("'", "").replace("’", "").replace("·", "")
    s = re.sub(r"[^a-zv]", "", s)
    return s


def clean_zh_groups(defs_text):
    groups = []
    for raw_part in re.split(r"[;；]", defs_text):
        part = raw_part.strip()
        if not part:
            continue
        low = part.lower()
        if low.startswith("cl:") or low.startswith("cl "):
            continue
        part = re.sub(r"\s+", " ", part)
        if len(part) > 60:
            part = part[:59].rstrip() + "…"
        if part not in groups:
            groups.append(part)
    return groups[:4]


def parse_zh_entry(word, raw):
    text = raw.replace("\r\n", "\n").strip()
    if not text:
        return []
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    # Traditional-only headwords carry "(简：...)" in their header; skip them.
    first_lines = [b.split("\n", 1)[0] for b in blocks]
    if any("(简：" in ln or "(簡：" in ln for ln in first_lines):
        return []
    senses = []
    for block in blocks:
        blines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not blines:
            continue
        m = re.match(r"^\[([^\]]+)\]\s*(.*)$", blines[0])
        if not m:
            continue
        pinyin_raw = m.group(1).strip()
        first_alt = re.split(r"[/|,，;；]", pinyin_raw)[0].strip()
        first_alt = re.sub(r"\s+", " ", first_alt)
        rest_first = m.group(2).strip()
        # Remove "(繁：...)" / "(简：...)" annotations that sit on the pinyin line.
        rest_first = re.sub(r"\((?:繁|简|簡)：[^)]*\)", "", rest_first).strip()
        defs_text = " ".join(([rest_first] if rest_first else []) + blines[1:])
        groups = clean_zh_groups(defs_text)
        if not groups:
            continue
        key = pinyin_to_key(first_alt)
        if not key or len(key) > 36:
            continue
        low_def = groups[0].lower()
        xref = low_def.startswith(("surname ", "variant of ", "old variant of ", "see ", "used in ", "abbr. for "))
        # Proper-noun/capitalized-pinyin senses are down-ranked but kept as fallback.
        common = 1 if (first_alt and first_alt[0].islower() and not xref) else 0
        senses.append({
            "key": key,
            "pinyin_disp": first_alt,
            "defs": "; ".join(groups),
            "common": common,
        })
    # Merge multiple senses sharing the same pinyin. Prefer a common sense over a
    # proper-noun/cross-reference sense; otherwise keep the first (dictionary order).
    by_key = OrderedDict()
    for s in senses:
        prev = by_key.get(s["key"])
        if prev is None or s["common"] > prev["common"]:
            by_key[s["key"]] = s
    return list(by_key.values())


def default_pinyin_key(word):
    """Most common pronunciation of a word, via pypinyin's phrase dictionary."""
    try:
        from pypinyin import Style, lazy_pinyin
        parts = lazy_pinyin(word, style=Style.TONE, errors="ignore")
        return pinyin_to_key(" ".join(parts))
    except Exception:
        return ""


def import_zh(rows, freq, con):
    try:
        from wordfreq import zipf_frequency
    except Exception:
        zipf_frequency = None

    # (pinyin_key, word) -> sense dict
    candidates = defaultdict(dict)
    parsed_words = 0
    for word, raw in rows:
        w = word.strip()
        if not CJK_RE.search(w) or len(w) > 12:
            continue
        # Ignore headwords with spaces / punctuation other than common middle dot.
        if not re.fullmatch(r"[\u3400-\u9fff·・A-Za-z0-9]+", w):
            continue
        senses = parse_zh_entry(w, raw)
        if not senses:
            continue
        parsed_words += 1
        for s in senses:
            cur = candidates[s["key"]].get(w)
            if cur is None or s["common"] > cur["common"]:
                candidates[s["key"]][w] = s

    # Cache word-level statistics.
    word_stats = {}

    def stats_for(w):
        st = word_stats.get(w)
        if st is not None:
            return st
        z = zipf_frequency(w, "zh") if zipf_frequency else 0.0
        jf = freq.get(w, 0)
        multi = 1 if len(w) > 1 else 0
        st = (z, jf, multi, default_pinyin_key(w))
        word_stats[w] = st
        return st

    rows_out = []
    key_words = defaultdict(dict)
    for key, words in candidates.items():
        is_multi_syllable = len(key) >= 3
        for w, s in words.items():
            z, jf, multi, dkey = stats_for(w)
            # Is this the word's primary pronunciation? (Accept the ü -> u alias too.)
            primary = 1 if (key == dkey or key.replace("v", "u") == dkey.replace("v", "u")) else 0
            score = s["common"] * 3000 + primary * 1500 + int(z * 500)
            score += int((jf + 1).bit_length() * 7)  # small jieba-frequency tiebreaker
            if is_multi_syllable and 2 <= len(w) <= 4:
                score += 25
            # Group by final pinyin key, including the "lv" -> "lu" typing alias, then rank.
            key_words[key][w] = (score, s)
            if "v" in key:
                alias = key.replace("v", "u")
                key_words[alias][w] = (score - 10, s)

    for k, words2 in key_words.items():
        scored = [(sc, w, s) for w, (sc, s) in words2.items()]
        scored.sort(key=lambda x: (-x[0], len(x[1]), x[1]))
        keep = scored[:8]
        # Proper nouns (capitalized pinyin) often score below the 8 most common
        # homophones; keep the two most frequent multi-character ones as well so
        # e.g. xi'an can surface 西安 via syllable-boundary filtering.
        if len(keep) < 12:
            extra = [x for x in scored[8:]
                     if len(x[1]) >= 2 and str(x[2].get("pinyin_disp", "")[:1]).isupper()][:2]
            keep += extra
        for rank, (score, w, s) in enumerate(keep):
            rows_out.append((k, w, s["pinyin_disp"], s["defs"], rank, int(score),
                             int(stats_for(w)[0] * 1000), s["common"]))
    con.executemany(
        "INSERT OR REPLACE INTO zh(pinyin, word, pinyin_disp, defs, rank, score, freq, common) VALUES (?,?,?,?,?,?,?,?)",
        rows_out,
    )
    print(f"[zh] words={parsed_words} keys={len(candidates)} rows={len(rows_out)}")
    return len(rows_out)


def load_jieba_freq(path):
    freq = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                freq[parts[0]] = int(parts[1])
    return freq


def main():
    ap = argparse.ArgumentParser()
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap.add_argument("--ecdict", required=True, help="directory containing ecdict-en-zh.*")
    ap.add_argument("--cedict", required=True, help="directory containing cc-cedict-zh-en.*")
    ap.add_argument("--jieba", required=True, help="path to jieba dict.txt")
    ap.add_argument("--out", default=os.path.join(here, "resources", "dictionary.db"))
    args = ap.parse_args()

    out = args.out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if os.path.exists(out):
        os.remove(out)
    con = sqlite3.connect(out)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("""
        CREATE TABLE en(
            word TEXT PRIMARY KEY,
            phonetic TEXT NOT NULL,
            pos_json TEXT NOT NULL,
            meta TEXT NOT NULL,
            forms TEXT NOT NULL,
            display_word TEXT NOT NULL
        )
    """)
    con.execute("""
        CREATE TABLE zh(
            pinyin TEXT NOT NULL,
            word TEXT NOT NULL,
            pinyin_disp TEXT NOT NULL,
            defs TEXT NOT NULL,
            rank INTEGER NOT NULL,
            score INTEGER NOT NULL,
            freq INTEGER NOT NULL,
            common INTEGER NOT NULL,
            PRIMARY KEY (pinyin, word)
        )
    """)
    con.execute("CREATE INDEX idx_zh_rank ON zh(pinyin, rank)")
    con.execute("CREATE INDEX idx_zh_score ON zh(pinyin, score DESC)")
    en_rows, _ = load_stardict(args.ecdict, "ecdict-en-zh")
    zh_rows, _ = load_stardict(args.cedict, "cc-cedict-zh-en")
    import_en(en_rows, con)
    freq = load_jieba_freq(args.jieba)
    import_zh(zh_rows, freq, con)
    con.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
    con.executemany("INSERT INTO meta VALUES (?,?)", [
        ("schema", "1"),
        ("source_en", "ECDICT core (MIT)"),
        ("source_zh", "CC-CEDICT (CC BY-SA 4.0)"),
        ("rank", "wordfreq + jieba frequency + pypinyin primary pronunciation"),
    ])
    con.commit()
    con.execute("VACUUM")
    con.close()
    print(f"[db] {out} size={os.path.getsize(out) / 1024 / 1024:.1f} MB")


if __name__ == "__main__":
    main()