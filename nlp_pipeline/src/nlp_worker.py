#!/usr/bin/env python3
"""
Persistent JSON-Lines worker giữ LivestreamPipeline trong RAM.
Đọc từng dòng JSON từ stdin:
  {"req_id": "1", "user_id": "...", "raw_text": "...", "timestamp": "..."}
Ghi từng dòng JSON ra stdout:
  {"req_id": "1", "ok": true, "result": {...}}
"""

import json
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC_DIR))

from pipeline import LivestreamPipeline


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")

    pipeline = LivestreamPipeline()
    # Báo hiệu worker đã sẵn sàng
    sys.stdout.write(json.dumps({"ready": True}, ensure_ascii=False) + "\n")
    sys.stdout.flush()

    for line in sys.stdin:
        s = line.strip()
        if not s:
            continue
        req_id = None
        try:
            req = json.loads(s)
            req_id = req.get("req_id")
            result = pipeline.process_comment(
                {
                    "user_id": str(req.get("user_id", "unknown")),
                    "raw_text": str(req.get("raw_text") or req.get("text") or ""),
                    "timestamp": req.get("timestamp"),
                }
            )
            resp = {"req_id": req_id, "ok": True, "result": result}
        except Exception as exc:
            resp = {"req_id": req_id, "ok": False, "error": str(exc)}

        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
