#!/usr/bin/env python3
"""
Quản lý vòng đời đơn hàng (State Machine) theo user_id trong SQLite:
- HOI_THONG_TIN / KHAC: chỉ lưu bảng comments
- DAT_HANG: nếu có đơn MISSING_INFO thì bổ sung (UPDATE_INFO), ngược lại tạo đơn mới (CREATE)
- SUA_DON: cập nhật màu/size/số lượng hoặc thêm món cho đơn chưa CANCELLED/CONFIRMED (MODIFY_ITEM)
- HUY_DON: đổi trạng thái đơn gần nhất thành CANCELLED (CANCEL)
- Kiểm tra trường thiếu (phone, address, mau/size) -> status DRAFT hoặc MISSING_INFO + câu hỏi gợi ý.
"""

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from entity_matcher import CatalogMatcher

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "database" / "livestream.db"


def build_followup_question(missing_fields: list[str]) -> str | None:
    if not missing_fields:
        return None
    label_map = {
        "phone": "số điện thoại",
        "address": "địa chỉ giao hàng",
        "mau": "màu sắc",
        "size": "kích cỡ (size)",
    }
    readable = [label_map.get(f, f) for f in missing_fields]
    return f"Dạ shop đã ghi nhận đơn, bạn bổ sung thêm {', '.join(readable)} giúp shop nhé!"


class OrderManager:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH, matcher: CatalogMatcher | None = None):
        self.db_path = db_path
        self.matcher = matcher or CatalogMatcher(db_path)

    def _compute_missing(self, conn: sqlite3.Connection, order_id: int) -> list[str]:
        order = conn.execute(
            "SELECT phone, address FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        items = conn.execute(
            "SELECT color, size FROM order_items WHERE order_id = ?", (order_id,)
        ).fetchall()

        missing: list[str] = []
        if not order["phone"]:
            missing.append("phone")
        if not order["address"]:
            missing.append("address")
        if any(not it["color"] for it in items):
            missing.append("mau")
        if any(not it["size"] for it in items):
            missing.append("size")
        return missing

    def _refresh_order_status(self, conn: sqlite3.Connection, order_id: int, now_iso: str) -> tuple[str, list[str]]:
        missing = self._compute_missing(conn, order_id)
        status = "DRAFT" if not missing else "MISSING_INFO"
        conn.execute(
            """
            UPDATE orders
            SET status = ?, missing_fields = ?, updated_at = ?
            WHERE order_id = ?
            """,
            (status, json.dumps(missing, ensure_ascii=False), now_iso, order_id),
        )
        return status, missing

    def apply(
        self,
        user_id: str,
        raw_text: str,
        intent: str,
        entities: list[dict],
        parsed: dict,
        timestamp: str | None = None,
    ) -> dict:
        now_iso = timestamp or datetime.now().isoformat(timespec="seconds")
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()
            # 1. Luôn lưu comment vào bảng comments
            cur.execute(
                """
                INSERT INTO comments (user_id, created_at, raw_text, intent, extracted_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, now_iso, raw_text, intent, json.dumps(entities, ensure_ascii=False)),
            )
            comment_id = cur.lastrowid

            # 2. Nếu HOI_THONG_TIN hoặc KHAC -> kiểm tra xem có phải comment bổ sung thông tin ngắn (VD: "màu hồng", "size M", SĐT) cho đơn MISSING_INFO đang mở không
            if intent in ("HOI_THONG_TIN", "KHAC"):
                lower_txt = raw_text.lower()
                is_question = "?" in lower_txt or any(
                    q in lower_txt for q in ("bao nhiêu", "còn không", "còn ko", "giá sao", "mấy tiền")
                )
                has_supplement = bool(parsed.get("phone") or parsed.get("address")) or any(
                    e.get("label") in ("MAU", "SIZE", "SDT", "DIA_CHI") for e in entities
                )
                has_open_order = (
                    cur.execute(
                        "SELECT 1 FROM orders WHERE user_id = ? AND status = 'MISSING_INFO' LIMIT 1",
                        (user_id,),
                    ).fetchone()
                    is not None
                )
                if not is_question and has_supplement and has_open_order:
                    intent = "DAT_HANG"
                else:
                    conn.commit()
                    return {
                        "comment_id": comment_id,
                        "order_id": None,
                        "action": None,
                        "status": None,
                        "thieu": [],
                        "goi_y_hoi_lai": None,
                    }

            phone = parsed.get("phone")
            address = parsed.get("address")
            items = parsed.get("items", [])

            if intent == "DAT_HANG":
                active = cur.execute(
                    """
                    SELECT order_id, phone, address FROM orders
                    WHERE user_id = ? AND status = 'MISSING_INFO'
                    ORDER BY updated_at DESC, order_id DESC LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if active:
                    order_id = active["order_id"]
                    new_phone = phone or active["phone"]
                    new_address = address or active["address"]
                    cur.execute(
                        "UPDATE orders SET phone = ?, address = ?, updated_at = ? WHERE order_id = ?",
                        (new_phone, new_address, now_iso, order_id),
                    )
                    for it in items:
                        new_mau = it.get("mau")
                        new_size = it.get("size")
                        has_prod = bool(it.get("product_name_raw") or it.get("sku_prefix"))

                        # Nếu có màu/size bổ sung -> ưu tiên điền vào các item đang thiếu màu/size trong đơn
                        incomplete_rows = cur.execute(
                            """
                            SELECT item_id, product_name_raw, color, size, quantity
                            FROM order_items
                            WHERE order_id = ? AND (color IS NULL OR size IS NULL)
                            ORDER BY item_id DESC
                            """,
                            (order_id,),
                        ).fetchall()

                        if (new_mau or new_size) and incomplete_rows:
                            updated_any = False
                            for row in incomplete_rows:
                                upd_color = row["color"] or new_mau
                                upd_size = row["size"] or new_size
                                if upd_color != row["color"] or upd_size != row["size"]:
                                    cur.execute(
                                        """
                                        UPDATE order_items
                                        SET color = ?, size = ?, variant_id = COALESCE(?, variant_id)
                                        WHERE item_id = ?
                                        """,
                                        (upd_color, upd_size, it.get("variant_id"), row["item_id"]),
                                    )
                                    updated_any = True
                            if updated_any:
                                continue

                        if has_prod:
                            cur.execute(
                                """
                                INSERT INTO order_items (order_id, variant_id, product_name_raw, color, size, quantity)
                                VALUES (?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    order_id,
                                    it.get("variant_id"),
                                    it.get("product_name_raw") or it.get("product_name") or it.get("sku_prefix") or "unknown",
                                    new_mau,
                                    new_size,
                                    it.get("so_luong", 1),
                                ),
                            )
                    action = "UPDATE_INFO"
                else:
                    cur.execute(
                        """
                        INSERT INTO orders (user_id, phone, address, status, missing_fields, updated_at)
                        VALUES (?, ?, ?, 'MISSING_INFO', '[]', ?)
                        """,
                        (user_id, phone, address, now_iso),
                    )
                    order_id = cur.lastrowid
                    for it in items:
                        cur.execute(
                            """
                            INSERT INTO order_items (order_id, variant_id, product_name_raw, color, size, quantity)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (
                                order_id,
                                it.get("variant_id"),
                                it.get("product_name_raw") or it.get("product_name") or it.get("sku_prefix") or "unknown",
                                it.get("mau"),
                                it.get("size"),
                                it.get("so_luong", 1),
                            ),
                        )
                    action = "CREATE"

                status, missing = self._refresh_order_status(conn, order_id, now_iso)
                # Kiểm tra màu không tồn tại trong danh mục sản phẩm
                for it in items:
                    if it.get("invalid_color"):
                        avail = ", ".join(it.get("available_colors") or [])
                        msg = f"Màu '{it['invalid_color']}' không có (chỉ có: {avail})"
                        if msg not in missing:
                            missing.append(msg)
                        status = "MISSING_INFO"
                cur.execute(
                    "UPDATE orders SET status = ?, missing_fields = ? WHERE order_id = ?",
                    (status, json.dumps(missing, ensure_ascii=False), order_id),
                )
                cur.execute(
                    "INSERT INTO order_logs (order_id, comment_id, action, created_at) VALUES (?, ?, ?, ?)",
                    (order_id, comment_id, action, now_iso),
                )
                conn.commit()
                return {
                    "comment_id": comment_id,
                    "order_id": order_id,
                    "action": action,
                    "status": status,
                    "thieu": missing,
                    "goi_y_hoi_lai": build_followup_question(missing),
                }

            if intent == "SUA_DON":
                active = cur.execute(
                    """
                    SELECT order_id, phone, address FROM orders
                    WHERE user_id = ? AND status NOT IN ('CANCELLED', 'CONFIRMED')
                    ORDER BY updated_at DESC, order_id DESC LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if not active:
                    conn.commit()
                    return {
                        "comment_id": comment_id,
                        "order_id": None,
                        "action": None,
                        "status": None,
                        "thieu": [],
                        "goi_y_hoi_lai": "Dạ shop chưa tìm thấy đơn hàng trước đó của bạn để sửa ạ.",
                    }

                order_id = active["order_id"]
                if phone or address:
                    cur.execute(
                        "UPDATE orders SET phone = ?, address = ?, updated_at = ? WHERE order_id = ?",
                        (phone or active["phone"], address or active["address"], now_iso, order_id),
                    )

                is_add_more = any(k in raw_text.lower() for k in ["lấy thêm", "thêm ", "mua thêm"])
                last_item = cur.execute(
                    "SELECT * FROM order_items WHERE order_id = ? ORDER BY item_id DESC LIMIT 1",
                    (order_id,),
                ).fetchone()

                for it in items:
                    if is_add_more and (it.get("product_name_raw") or it.get("sku_prefix")):
                        cur.execute(
                            """
                            INSERT INTO order_items (order_id, variant_id, product_name_raw, color, size, quantity)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (
                                order_id,
                                it.get("variant_id"),
                                it.get("product_name_raw") or it.get("product_name") or it.get("sku_prefix") or "unknown",
                                it.get("mau"),
                                it.get("size"),
                                it.get("so_luong", 1),
                            ),
                        )
                    elif last_item:
                        new_color = it.get("mau") or last_item["color"]
                        new_size = it.get("size") or last_item["size"]
                        new_qty = it.get("so_luong") if any(e["label"] == "SL" for e in entities) else last_item["quantity"]
                        re_matched = self.matcher.match_item(
                            {
                                "product_name_raw": last_item["product_name_raw"],
                                "sku_prefix": None,
                                "mau": new_color,
                                "size": new_size,
                                "so_luong": new_qty,
                            }
                        )
                        cur.execute(
                            """
                            UPDATE order_items
                            SET variant_id = ?, color = ?, size = ?, quantity = ?
                            WHERE item_id = ?
                            """,
                            (re_matched.get("variant_id"), new_color, new_size, new_qty, last_item["item_id"]),
                        )

                status, missing = self._refresh_order_status(conn, order_id, now_iso)
                cur.execute(
                    "INSERT INTO order_logs (order_id, comment_id, action, created_at) VALUES (?, ?, ?, ?)",
                    (order_id, comment_id, "MODIFY_ITEM", now_iso),
                )
                conn.commit()
                return {
                    "comment_id": comment_id,
                    "order_id": order_id,
                    "action": "MODIFY_ITEM",
                    "status": status,
                    "thieu": missing,
                    "goi_y_hoi_lai": build_followup_question(missing),
                }

            if intent == "HUY_DON":
                active = cur.execute(
                    """
                    SELECT order_id FROM orders
                    WHERE user_id = ? AND status NOT IN ('CANCELLED', 'CONFIRMED')
                    ORDER BY updated_at DESC, order_id DESC LIMIT 1
                    """,
                    (user_id,),
                ).fetchone()

                if not active:
                    conn.commit()
                    return {
                        "comment_id": comment_id,
                        "order_id": None,
                        "action": None,
                        "status": None,
                        "thieu": [],
                        "goi_y_hoi_lai": None,
                    }

                order_id = active["order_id"]
                cur.execute(
                    "UPDATE orders SET status = 'CANCELLED', updated_at = ? WHERE order_id = ?",
                    (now_iso, order_id),
                )
                cur.execute(
                    "INSERT INTO order_logs (order_id, comment_id, action, created_at) VALUES (?, ?, ?, ?)",
                    (order_id, comment_id, "CANCEL", now_iso),
                )
                conn.commit()
                return {
                    "comment_id": comment_id,
                    "order_id": order_id,
                    "action": "CANCEL",
                    "status": "CANCELLED",
                    "thieu": [],
                    "goi_y_hoi_lai": None,
                }

            conn.commit()
            return {"comment_id": comment_id, "order_id": None, "action": None, "status": None, "thieu": [], "goi_y_hoi_lai": None}
        finally:
            conn.close()
