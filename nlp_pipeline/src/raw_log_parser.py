#!/usr/bin/env python3
"""
Parser chuyển đổi luồng raw log từ TikTok-Live-Connector / Frontend Raw Log
sang định dạng đầu vào chuẩn cho `LivestreamPipeline.process_comment()`.

Hỗ trợ cả 2 dạng dòng:
1. Dòng log từ tab Luồng raw frontend:
   `14:32:19 comment {"type":"comment","ts":1797406339057,"user":{"id":"...","unique_id":"...","nickname":"..."},"text":"cho e 10 áo"}`
2. Dòng JSON thuần từ SSE / TikTok-Live-Connector:
   `{"type":"comment","ts":1797406339057,"user":{...},"text":"cho e 10 áo"}`
"""

import json
import re
import unicodedata
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Iterable

VN_TZ = timezone(timedelta(hours=7))
JSON_START_RE = re.compile(r"\{.*\}\s*$")


def ts_to_iso(ts_val) -> str:
    """Chuyển epoch ms (hoặc chuỗi ISO) sang ISO 8601 (+07:00)."""
    if isinstance(ts_val, (int, float)) and ts_val > 0:
        sec = ts_val / 1000.0 if ts_val >= 1e12 else float(ts_val)
        return datetime.fromtimestamp(sec, tz=VN_TZ).isoformat(timespec="seconds")
    if isinstance(ts_val, str) and ts_val.strip():
        return ts_val.strip()
    return datetime.now(tz=VN_TZ).isoformat(timespec="seconds")


def parse_raw_line(line: str) -> dict | None:
    """
    Parse 1 dòng raw log.
    Trả về dict chuẩn cho NLP pipeline nếu là event `comment` hợp lệ, ngược lại trả về None.
    """
    s = line.strip()
    if not s:
        return None

    m = JSON_START_RE.search(s)
    if not m:
        return None

    try:
        ev = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None

    if not isinstance(ev, dict):
        return None

    ev_type = str(ev.get("type", "")).lower()
    # Chỉ giữ lại comment/chat cho mô hình NLP
    if ev_type not in ("comment", "chat", "message"):
        if not (ev_type == "" and isinstance(ev.get("comment"), str)):
            return None

    raw_text = unicodedata.normalize("NFC", str(ev.get("text") or ev.get("comment") or "")).strip()
    if not raw_text:
        return None

    user = ev.get("user") if isinstance(ev.get("user"), dict) else ev
    user_id = str(user.get("id") or user.get("userId") or user.get("unique_id") or user.get("uniqueId") or "unknown")
    unique_id = str(user.get("unique_id") or user.get("uniqueId") or "")
    nickname = str(user.get("nickname") or unique_id or user_id)

    ts_raw = ev.get("ts") or ev.get("createTime")
    return {
        "user_id": user_id,
        "unique_id": unique_id,
        "nickname": nickname,
        "timestamp": ts_to_iso(ts_raw),
        "ts_ms": int(ts_raw) if isinstance(ts_raw, (int, float)) else 0,
        "raw_text": raw_text,
    }


def parse_raw_stream(lines: Iterable[str], sort_by_time: bool = True) -> list[dict]:
    """Parse nhiều dòng raw log, lọc chỉ giữ `comment` và sắp xếp theo thời gian tăng dần."""
    parsed = []
    for line in lines:
        item = parse_raw_line(line)
        if item is not None:
            parsed.append(item)

    if sort_by_time:
        parsed.sort(key=lambda x: (x["ts_ms"], x["timestamp"]))

    # Gán comment_id tuần tự và bỏ trường phụ ts_ms
    results = []
    for idx, item in enumerate(parsed, start=1):
        results.append(
            {
                "comment_id": idx,
                "user_id": item["user_id"],
                "unique_id": item["unique_id"],
                "nickname": item["nickname"],
                "timestamp": item["timestamp"],
                "raw_text": item["raw_text"],
            }
        )
    return results


if __name__ == "__main__":
    sample_lines = [
        '14:32:40 join {"type":"join","ts":1797406360754,"user":{"id":"7164644166932284442","unique_id":"nht.anh7501","nickname":"Nhật Anh"}}',
        '14:32:19 comment {"type":"comment","ts":1797406339057,"user":{"id":"7214086351116239898","unique_id":"xun.thu62","nickname":"hịhaa"},"text":"cho e 10 áo"}',
        '14:25:55 comment {"type":"comment","ts":1797405955900,"user":{"id":"6812435814354568193","unique_id":"hihhaihjahhaj","nickname":"xuân thu"},"text":"hi"}',
        '14:24:58 comment {"type":"comment","ts":1797405898948,"user":{"id":"6812435814354568193","unique_id":"hihhaihjahhaj","nickname":"xuân thu"},"text":"cho em 4 cái quần"}',
        '14:22:02 comment {"type":"comment","ts":1797405722800,"user":{"id":"6812435814354568193","unique_id":"hihhaihjahhaj","nickname":"xuân thu"},"text":"bán cho e 5 cái quần"}',
        '13:51:49 comment {"type":"comment","ts":1797403909550,"user":{"id":"7263735657557984261","unique_id":"contentmarketingtiktok","nickname":"Phạm Ân"},"text":"Ok"}',
        '14:32:14 system {"type":"system","ts":1797406334213,"text":"Đã kết nối phòng live @cherry.v04 (roomId: 7719788411804076801)"}',
        '14:32:14 system Đã kết nối luồng',
        '14:32:11 system Bắt đầu theo dõi @cherry.v04 (backend)',
    ]

    parsed = parse_raw_stream(sample_lines)
    print("=== PARSED NLP INPUT ===")
    print(json.dumps(parsed, ensure_ascii=False, indent=2))

    # Chạy thử qua LivestreamPipeline trên bản sao DB tạm
    import shutil
    import sqlite3
    from pipeline import LivestreamPipeline

    root = Path(__file__).resolve().parent.parent.parent
    tmp_db = root / "database" / "livestream_live_test.db"
    shutil.copy2(root / "database" / "livestream.db", tmp_db)
    conn = sqlite3.connect(tmp_db)
    conn.executescript("DELETE FROM order_logs; DELETE FROM order_items; DELETE FROM orders; DELETE FROM comments;")
    conn.commit()
    conn.close()

    pipe = LivestreamPipeline(db_path=tmp_db)
    print("\n=== NLP PIPELINE OUTPUT ===")
    for row in parsed:
        out = pipe.process_comment(row)
        print(json.dumps({
            "user_id": out["user_id"],
            "raw_text": out["raw_text"],
            "intent": out["intent"],
            "entities": out["entities"],
            "order_status": out["order"].get("status") if isinstance(out["order"], dict) else out["order"],
        }, ensure_ascii=False))
