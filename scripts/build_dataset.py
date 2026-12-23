#!/usr/bin/env python3
"""
Hậu xử lý & kiểm định dữ liệu synthetic inline-tagged:
1. Chuẩn hóa Unicode NFC.
2. Bóc thẻ XML tự động -> raw_text sạch + entities (start, end, label, text).
3. Kiểm tra lỗi tự động (thẻ mở không đóng, thẻ lồng nhau, nhãn lạ, offset mismatch).
4. Xuất BIO format (train_bio.txt), train.json / val.json (chia theo user_id),
   và comments_demo.csv.
5. Nạp comments vào bảng `comments` trong database/livestream.db.
6. In bảng thống kê phân bố Intent, Entity và tỷ lệ các ca khó.
"""

import csv
import json
import random
import re
import sqlite3
import unicodedata
from collections import Counter
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
IN_PATH = ROOT_DIR / "data" / "raw" / "synthetic_inline.jsonl"
PROCESSED_DIR = ROOT_DIR / "data" / "processed"
DB_PATH = ROOT_DIR / "database" / "livestream.db"

ALLOWED_INTENTS = {"DAT_HANG", "SUA_DON", "HUY_DON", "HOI_THONG_TIN", "KHAC"}
ALLOWED_ENTITIES = {"SP", "MA", "MAU", "SIZE", "SL", "SDT", "DIA_CHI"}

TAG_RE = re.compile(r"<(/?)([A-Za-z0-9_]+)>")
TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)


def parse_inline_xml(tagged_text: str) -> tuple[str, list[dict]]:
    """
    Bóc thẻ XML inline, kiểm tra nghiêm ngặt:
    - Không thẻ lồng nhau
    - Không thẻ mở không đóng hoặc đóng không mở
    - Nhãn phải thuộc ALLOWED_ENTITIES
    Trả về (raw_text, entities).
    """
    text = unicodedata.normalize("NFC", tagged_text)
    raw_parts: list[str] = []
    entities: list[dict] = []

    open_label: str | None = None
    entity_start: int | None = None
    cur_pos = 0
    raw_len = 0

    for match in TAG_RE.finditer(text):
        chunk = text[cur_pos : match.start()]
        if chunk:
            raw_parts.append(chunk)
            raw_len += len(chunk)

        is_close = match.group(1) == "/"
        label = match.group(2)

        if label not in ALLOWED_ENTITIES:
            raise ValueError(f"Unknown entity label: {label}")

        if not is_close:
            if open_label is not None:
                raise ValueError(f"Nested tag detected: <{label}> inside <{open_label}>")
            open_label = label
            entity_start = raw_len
        else:
            if open_label != label or entity_start is None:
                raise ValueError(f"Mismatched closing tag </{label}> (open={open_label})")
            raw_so_far = "".join(raw_parts)
            ent_text = raw_so_far[entity_start:raw_len]
            if not ent_text:
                raise ValueError(f"Empty entity for label {label}")
            entities.append(
                {
                    "label": label,
                    "text": ent_text,
                    "start": entity_start,
                    "end": raw_len,
                }
            )
            open_label = None
            entity_start = None

        cur_pos = match.end()

    if open_label is not None:
        raise ValueError(f"Unclosed tag: <{open_label}>")

    tail = text[cur_pos:]
    if tail:
        raw_parts.append(tail)

    raw_text = "".join(raw_parts)
    if "<" in raw_text or ">" in raw_text:
        raise ValueError(f"Residual angle bracket in raw_text: {raw_text}")

    # Unit test: kiểm tra 100% offset khớp chính xác
    for ent in entities:
        sliced = raw_text[ent["start"] : ent["end"]]
        if sliced != ent["text"]:
            raise AssertionError(
                f"Offset mismatch: expected {ent['text']!r}, got {sliced!r}"
            )

    return raw_text, entities


def to_bio(raw_text: str, entities: list[dict]) -> list[tuple[str, str]]:
    """Tách token và ánh xạ nhãn B-<NHAN>, I-<NHAN>, O theo span start/end."""
    tokens_with_spans = [(m.group(0), m.start(), m.end()) for m in TOKEN_RE.finditer(raw_text)]
    bio_pairs: list[tuple[str, str]] = []

    for tok, t_start, t_end in tokens_with_spans:
        assigned = "O"
        for ent in entities:
            e_start, e_end, label = ent["start"], ent["end"], ent["label"]
            if t_start >= e_start and t_end <= e_end:
                # Kiểm tra xem đây có phải token đầu tiên của entity không
                if t_start == e_start or all(
                    prev_end <= e_start for _, _, prev_end in tokens_with_spans if prev_end <= t_start
                ):
                    assigned = f"B-{label}"
                else:
                    assigned = f"I-{label}"
                break
        bio_pairs.append((tok, assigned))
    return bio_pairs


def sync_comments_to_db(records: list[dict]) -> None:
    if not DB_PATH.exists():
        print(f"Cảnh báo: Không tìm thấy DB tại {DB_PATH}, bỏ qua nạp bảng comments.")
        return
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM comments")
        cur.executemany(
            """
            INSERT INTO comments (comment_id, user_id, created_at, raw_text, intent, extracted_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r["comment_id"],
                    r["user_id"],
                    r["timestamp"],
                    r["raw_text"],
                    r["intent"],
                    json.dumps(r["entities"], ensure_ascii=False),
                )
                for r in records
            ],
        )
        conn.commit()
        print(f"Synced {len(records)} comments into SQLite table `comments` ({DB_PATH})")
    finally:
        conn.close()


def main() -> None:
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    raw_lines = IN_PATH.read_text(encoding="utf-8").splitlines()

    valid_records: list[dict] = []
    error_count = 0

    for line_no, line in enumerate(raw_lines, start=1):
        if not line.strip():
            continue
        item = json.loads(line)
        intent = item.get("intent")
        if intent not in ALLOWED_INTENTS:
            error_count += 1
            print(f"[Line {line_no}] Invalid intent: {intent}")
            continue
        try:
            raw_text, entities = parse_inline_xml(item["tagged_text"])
            bio = to_bio(raw_text, entities)
        except Exception as exc:
            error_count += 1
            print(f"[Line {line_no}] Parse/Validation error: {exc}")
            continue

        valid_records.append(
            {
                "comment_id": item["comment_id"],
                "user_id": item["user_id"],
                "timestamp": item["timestamp"],
                "raw_text": raw_text,
                "intent": intent,
                "entities": entities,
                "bio": bio,
                "scenario": item.get("scenario", ""),
                "hard_cases": item.get("hard_cases", []),
            }
        )

    # Chia train / val theo user_id (80/20) để tránh data leakage
    rng = random.Random(42)
    unique_users = sorted({r["user_id"] for r in valid_records})
    rng.shuffle(unique_users)
    val_cutoff = int(len(unique_users) * 0.2)
    val_users = set(unique_users[:val_cutoff])

    train_records = [r for r in valid_records if r["user_id"] not in val_users]
    val_records = [r for r in valid_records if r["user_id"] in val_users]

    # Lưu train.json & val.json (không cần trường bio thừa trong JSON offset)
    def to_json_item(r: dict) -> dict:
        return {
            "comment_id": r["comment_id"],
            "user_id": r["user_id"],
            "timestamp": r["timestamp"],
            "raw_text": r["raw_text"],
            "intent": r["intent"],
            "entities": r["entities"],
        }

    (PROCESSED_DIR / "train.json").write_text(
        json.dumps([to_json_item(r) for r in train_records], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (PROCESSED_DIR / "val.json").write_text(
        json.dumps([to_json_item(r) for r in val_records], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # Lưu train_bio.txt (định dạng CoNLL: token\tBIO, ngăn cách câu bằng dòng trống)
    with (PROCESSED_DIR / "train_bio.txt").open("w", encoding="utf-8") as f:
        for r in train_records:
            for tok, tag_bio in r["bio"]:
                f.write(f"{tok}\t{tag_bio}\n")
            f.write("\n")

    # Lưu comments_demo.csv sắp xếp theo thời gian
    sorted_all = sorted(valid_records, key=lambda r: r["timestamp"])
    with (PROCESSED_DIR / "comments_demo.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["comment_id", "user_id", "timestamp", "content"])
        writer.writeheader()
        for r in sorted_all:
            writer.writerow(
                {
                    "comment_id": r["comment_id"],
                    "user_id": r["user_id"],
                    "timestamp": r["timestamp"],
                    "content": r["raw_text"],
                }
            )

    sync_comments_to_db(sorted_all)

    # Thống kê kiểm định
    total = len(valid_records)
    intent_counts = Counter(r["intent"] for r in valid_records)
    entity_counts = Counter(e["label"] for r in valid_records for e in r["entities"])
    scenario_counts = Counter(r["scenario"] for r in valid_records)
    hard_case_counts = Counter(hc for r in valid_records for hc in r["hard_cases"])
    total_hard = sum(1 for r in valid_records if r["hard_cases"])

    print("\n================ DATASET VALIDATION SUMMARY ================")
    print(f"Total valid comments : {total} (rejected: {error_count})")
    print(f"Train / Val split    : {len(train_records)} / {len(val_records)} (by user_id: {len(unique_users) - len(val_users)} / {len(val_users)})")
    print(f"Offset check         : 100% PASSED")

    print("\n--- Intent Distribution ---")
    for intent, cnt in intent_counts.most_common():
        print(f"  {intent:<15}: {cnt:>4} ({cnt / total * 100:5.1f}%)")

    print("\n--- Entity Distribution ---")
    for ent, cnt in entity_counts.most_common():
        print(f"  {ent:<15}: {cnt:>4}")

    print("\n--- Scenario Distribution ---")
    for sc, cnt in scenario_counts.most_common():
        print(f"  {sc:<15}: {cnt:>4} ({cnt / total * 100:5.1f}%)")

    print(f"\n--- Hard Cases Coverage: {total_hard}/{total} ({total_hard / total * 100:.1f}%) ---")
    for hc, cnt in hard_case_counts.most_common():
        print(f"  {hc:<22}: {cnt:>4} ({cnt / total * 100:5.1f}%)")
    print("============================================================\n")


if __name__ == "__main__":
    main()
