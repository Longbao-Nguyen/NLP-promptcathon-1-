#!/usr/bin/env python3
"""
Kiểm thử End-to-End cho Module 2:
1. Huấn luyện & đánh giá trên tập val.json:
   - Macro-F1 phân loại Intent (TF-IDF + Logistic Regression)
   - Bảng so sánh Entity-level F1 của CRF không dùng POS vs có dùng POS
   - In 5-10 ví dụ dự đoán sai tiêu biểu để phân tích lỗi
2. Mô phỏng luồng livestream trên tập val.json (sắp xếp theo thời gian):
   - Chạy pipeline.process_comment() trên bản sao SQLite sạch (livestream_eval.db)
   - Kiểm tra dữ liệu trong bảng orders, order_items, order_logs và vòng đời multi-turn theo user_id.
"""

import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

from pipeline import LivestreamPipeline
from train_intent import train_and_evaluate as train_intent_eval
from train_ner import train_and_compare as train_ner_eval

VAL_PATH = ROOT_DIR / "data" / "processed" / "val.json"
SOURCE_DB = ROOT_DIR / "database" / "livestream.db"
EVAL_DB = ROOT_DIR / "database" / "livestream_eval.db"


def prepare_clean_eval_db() -> Path:
    shutil.copy2(SOURCE_DB, EVAL_DB)
    conn = sqlite3.connect(EVAL_DB)
    try:
        conn.executescript(
            """
            DELETE FROM order_logs;
            DELETE FROM order_items;
            DELETE FROM orders;
            DELETE FROM comments;
            """
        )
        conn.commit()
    finally:
        conn.close()
    return EVAL_DB


def run_e2e() -> None:
    print("============================================================")
    print("BÀI TEST 1: ĐÁNH GIÁ MÔ HÌNH INTENT & NER TRÊN TẬP VAL.JSON")
    print("============================================================")
    intent_res = train_intent_eval()
    ner_res = train_ner_eval()

    val_data = json.loads(VAL_PATH.read_text(encoding="utf-8"))

    print("\n--- BẢNG SO SÁNH CRF NER (KHÔNG POS vs CÓ POS) ---")
    print(f"  CRF không POS : Entity-level F1 = {ner_res['no_pos']['f1']:.4f}")
    print(f"  CRF có POS    : Entity-level F1 = {ner_res['with_pos']['f1']:.4f}")
    diff = ner_res["with_pos"]["f1"] - ner_res["no_pos"]["f1"]
    print(f"  Chênh lệch    : {diff:+.4f}")

    # Chọn mô hình tốt hơn cho pipeline E2E
    best_ner_file = "crf_with_pos.pkl" if ner_res["with_pos"]["f1"] >= ner_res["no_pos"]["f1"] else "crf_no_pos.pkl"

    # Phân tích lỗi Intent
    print("\n--- VÍ DỤ DỰ ĐOÁN SAI INTENT (tối đa 5) ---")
    intent_errors = 0
    for item, y_true, y_pred in zip(val_data, intent_res["y_val"], intent_res["y_pred"]):
        if y_true != y_pred:
            intent_errors += 1
            if intent_errors <= 5:
                print(f"  [{intent_errors}] Text: {item['raw_text']!r} | True: {y_true} -> Pred: {y_pred}")
    if intent_errors == 0:
        print("  (Không có lỗi Intent nào trên tập val!)")

    # Phân tích lỗi NER (trên bản có POS)
    print("\n--- VÍ DỤ DỰ ĐOÁN SAI NER (CRF có POS, tối đa 5) ---")
    ner_errors = 0
    for item, sent, y_true, y_pred in zip(
        val_data,
        ner_res["with_pos"]["val_sents"],
        ner_res["with_pos"]["y_val"],
        ner_res["with_pos"]["y_pred"],
    ):
        if y_true != y_pred:
            ner_errors += 1
            if ner_errors <= 5:
                diffs = [
                    f"{tok}({t}->{p})"
                    for (tok, _, _, _), t, p in zip(sent, y_true, y_pred)
                    if t != p
                ]
                print(f"  [{ner_errors}] Text: {item['raw_text']!r}")
                print(f"      Sai lệch token: {', '.join(diffs)}")
    if ner_errors == 0:
        print("  (Không có lỗi NER nào trên tập val!)")

    print("\n============================================================")
    print("BÀI TEST 2: MÔ PHỎNG LUỒNG LIVESTREAM TẬP VAL.JSON VÀO DB")
    print("============================================================")
    eval_db = prepare_clean_eval_db()
    pipeline = LivestreamPipeline(
        db_path=eval_db,
        ner_model_path=ROOT_DIR / "nlp_pipeline" / "models" / best_ner_file,
    )

    val_sorted = sorted(val_data, key=lambda x: x["timestamp"])
    for row in val_sorted:
        pipeline.process_comment(row)

    conn = sqlite3.connect(eval_db)
    conn.row_factory = sqlite3.Row
    try:
        n_comments = conn.execute("SELECT COUNT(*) FROM comments").fetchone()[0]
        n_orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        n_items = conn.execute("SELECT COUNT(*) FROM order_items").fetchone()[0]
        n_matched_variants = conn.execute("SELECT COUNT(*) FROM order_items WHERE variant_id IS NOT NULL").fetchone()[0]
        n_logs = conn.execute("SELECT COUNT(*) FROM order_logs").fetchone()[0]
        status_rows = conn.execute("SELECT status, COUNT(*) AS cnt FROM orders GROUP BY status").fetchall()
        action_rows = conn.execute("SELECT action, COUNT(*) AS cnt FROM order_logs GROUP BY action").fetchall()

        print(f"  DB đánh giá       : {eval_db}")
        print(f"  Comments đã xử lý : {n_comments}")
        print(f"  Orders tạo ra     : {n_orders}")
        print(f"  Order items       : {n_items} (khớp variant_id/SKU: {n_matched_variants}/{n_items})")
        print(f"  Order logs        : {n_logs}")
        print("  Phân bố trạng thái đơn :", {r["status"]: r["cnt"] for r in status_rows})
        print("  Phân bố hành động log  :", {r["action"]: r["cnt"] for r in action_rows})

        # In 3 ví dụ vòng đời đơn hàng multi-turn (có >= 2 log)
        multi_orders = conn.execute(
            """
            SELECT o.order_id, o.user_id, o.status, o.phone, o.address, COUNT(l.log_id) AS log_cnt
            FROM orders o
            JOIN order_logs l ON o.order_id = l.order_id
            GROUP BY o.order_id
            HAVING log_cnt >= 2
            ORDER BY log_cnt DESC, o.order_id ASC
            LIMIT 3
            """
        ).fetchall()
        print("\n--- MẪU VÒNG ĐỜI ĐƠN HÀNG MULTI-TURN TRONG DB ---")
        for mo in multi_orders:
            print(f"  Order #{mo['order_id']} | user={mo['user_id']} | status={mo['status']} | phone={mo['phone']} | addr={mo['address']}")
            logs = conn.execute(
                """
                SELECT l.action, c.raw_text, c.intent
                FROM order_logs l
                JOIN comments c ON l.comment_id = c.comment_id
                WHERE l.order_id = ?
                ORDER BY l.log_id ASC
                """,
                (mo["order_id"],),
            ).fetchall()
            for lg in logs:
                print(f"    -> [{lg['action']}] ({lg['intent']}) {lg['raw_text']}")
    finally:
        conn.close()


if __name__ == "__main__":
    run_e2e()
