#!/usr/bin/env python3
"""
Tiền xử lý văn bản comment livestream tiếng Việt:
- Chuẩn hóa Unicode NFC (giữ nguyên raw_text gốc cho tính chỉ số start/end)
- Ánh xạ teencode từ data/raw/teencode_dict.json
- Tách từ giữ span ký tự chính xác + gán nhãn POS bằng underthesea.pos_tag
"""

import json
import re
import unicodedata
from pathlib import Path

from underthesea import pos_tag as uts_pos_tag

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_TEENCODE_PATH = ROOT_DIR / "data" / "raw" / "teencode_dict.json"

TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)
_TEENCODE_CACHE: dict[str, str] | None = None


def normalize_unicode(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def load_teencode_dict(path: Path = DEFAULT_TEENCODE_PATH) -> dict[str, str]:
    global _TEENCODE_CACHE
    if _TEENCODE_CACHE is not None and path == DEFAULT_TEENCODE_PATH:
        return _TEENCODE_CACHE
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    result = {str(k).lower(): str(v) for k, v in data.items()}
    if path == DEFAULT_TEENCODE_PATH:
        _TEENCODE_CACHE = result
    return result


def normalize_teencode(text: str, teencode_dict: dict[str, str] | None = None) -> str:
    """Chuẩn hóa NFC và thay thế từ viết tắt/teencode theo từ điển (dùng cho Intent)."""
    text = normalize_unicode(text)
    if teencode_dict is None:
        teencode_dict = load_teencode_dict()
    if not teencode_dict:
        return text

    def _replace(match: re.Match) -> str:
        word = match.group(0)
        return teencode_dict.get(word.lower(), word)

    return re.sub(r"\b\w+\b", _replace, text, flags=re.UNICODE)


def tokenize_with_spans(text: str) -> list[tuple[str, int, int]]:
    """Tách token giữ nguyên vị trí ký tự (start, end) trên raw_text đã chuẩn hóa NFC."""
    text = normalize_unicode(text)
    return [(m.group(0), m.start(), m.end()) for m in TOKEN_RE.finditer(text)]


def pos_tag_with_spans(raw_text: str) -> list[tuple[str, str, int, int]]:
    """
    Gán nhãn POS bằng underthesea.pos_tag(raw_text) và ánh xạ về từng token
    theo span ký tự gốc (token, pos, start, end) để đảm bảo không lệch offset.
    """
    text = normalize_unicode(raw_text)
    base_tokens = tokenize_with_spans(text)
    if not base_tokens:
        return []

    try:
        uts_tagged = uts_pos_tag(text)
    except Exception:
        return [(tok, "X", s, e) for tok, s, e in base_tokens]

    # Tạo bản đồ vị trí ký tự -> POS tag từ đầu ra underthesea
    char_pos: dict[int, str] = {}
    cursor = 0
    for phrase, tag in uts_tagged:
        phrase_str = str(phrase).strip()
        if not phrase_str:
            continue
        idx = text.find(phrase_str, cursor)
        if idx == -1:
            # Thử tìm từng từ con nếu underthesea tách khác khoảng trắng
            for sub in phrase_str.split():
                sub_idx = text.find(sub, cursor)
                if sub_idx != -1:
                    for c_i in range(sub_idx, sub_idx + len(sub)):
                        char_pos[c_i] = tag
                    cursor = sub_idx + len(sub)
        else:
            for c_i in range(idx, idx + len(phrase_str)):
                char_pos[c_i] = tag
            cursor = idx + len(phrase_str)

    result: list[tuple[str, str, int, int]] = []
    for tok, start, end in base_tokens:
        tag = char_pos.get(start, "X")
        result.append((tok, tag, start, end))
    return result
