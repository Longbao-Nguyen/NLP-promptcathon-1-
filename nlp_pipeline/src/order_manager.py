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
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from entity_matcher import CatalogMatcher, strip_accents

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "database" / "livestream.db"
# Đơn đã đủ thông tin vẫn nhận thêm món trong khoảng này (một buổi live); lâu hơn thì mở đơn mới
OPEN_ORDER_HOURS = 6
PHONE_VALID_RE = re.compile(r"0\d{9}")

# Phân loại mỗi comment sau khi đã cập nhật đơn
DON_HOAN_CHINH = "DON_HOAN_CHINH"
DON_THIEU = "DON_THIEU"
TIN_NHAN = "TIN_NHAN"


def classify_comment(order_res: dict) -> str:
    """Đơn đủ thông tin / đơn còn thiếu / tin nhắn thường (gồm cả hỏi, huỷ đơn, sửa khi chưa có đơn)."""
    status = order_res.get("status")
    if status in ("DRAFT", "CONFIRMED"):
        return DON_HOAN_CHINH
    if status == "MISSING_INFO":
        return DON_THIEU
    return TIN_NHAN


def _within_open_window(updated_at: str, now_iso: str) -> bool:
    try:
        # astimezone(): mốc không ghi múi giờ được hiểu là giờ máy, để so được với mốc "...Z"
        a, b = (datetime.fromisoformat(t).astimezone() for t in (updated_at, now_iso))
    except (TypeError, ValueError):
        return False
    return abs((b - a).total_seconds()) <= OPEN_ORDER_HOURS * 3600


def _same(a: str | None, b: str | None) -> bool:
    return strip_accents(a or "") == strip_accents(b or "")


def _compatible(row: sqlite3.Row, mau: str | None, size: str | None) -> bool:
    """Dòng sản phẩm không mâu thuẫn với màu/size khách vừa nêu."""
    return all(not old or not new or _same(old, new) for old, new in ((row["color"], mau), (row["size"], size)))


def _item_name(it: dict) -> str:
    """Khách gọi bằng mã thì lưu tên chuẩn của mã đó, để lần khớp sau không lệch sang sản phẩm khác."""
    if it.get("matched_by_code"):
        return it["product_name"]
    return it.get("product_name_raw") or it.get("product_name") or it.get("sku_prefix") or "unknown"


def build_followup_question(missing_fields: list[str]) -> str | None:
    if not missing_fields:
        return None
    label_map = {
        "san_pham": "sản phẩm muốn mua",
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
        """
        Liệt kê thông tin còn thiếu. Đơn chỉ hoàn chỉnh khi có SĐT hợp lệ, địa chỉ và ít nhất
        một món, mọi món đều khớp đúng một biến thể (màu + size) trong danh mục.
        Màu/size không tồn tại bị xoá khỏi món để lần sau khách bổ sung lại được.
        """
        order = conn.execute(
            "SELECT phone, address FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        items = conn.execute(
            "SELECT item_id, product_name_raw, color, size FROM order_items WHERE order_id = ? ORDER BY item_id",
            (order_id,),
        ).fetchall()

        missing: list[str] = []

        def add(field: str) -> None:
            if field not in missing:
                missing.append(field)

        if not items:
            add("san_pham")
        if not PHONE_VALID_RE.fullmatch(order["phone"] or ""):
            add("phone")
        if not order["address"]:
            add("address")

        for row in items:
            color, size = row["color"], row["size"]
            matched = self.matcher.match_item(
                {"product_name_raw": row["product_name_raw"], "sku_prefix": None, "mau": color, "size": size}
            )
            if matched["product_id"] is None:
                add(f"Sản phẩm '{row['product_name_raw']}' không có trong danh mục")
            else:
                sizes = matched["available_sizes"]
                if not size and len(sizes) == 1:
                    size = sizes[0]  # Hàng một cỡ (Freesize): không cần hỏi khách
                elif size and strip_accents(size) not in {strip_accents(x) for x in sizes}:
                    add(f"Size '{size}' không có (chỉ có: {', '.join(sizes)})")
                    size = None
                if matched["invalid_color"]:
                    add(f"Màu '{color}' không có (chỉ có: {', '.join(matched['available_colors'])})")
                    color = None
            if not color and row["color"] is None:
                add("mau")
            if not size and row["size"] is None:
                add("size")

            variant_id = None
            if color and size and matched["product_id"] is not None:
                variant_id = self.matcher.match_item(
                    {"product_name_raw": row["product_name_raw"], "sku_prefix": None, "mau": color, "size": size}
                )["variant_id"]
                if variant_id is None:
                    add(f"Không có màu '{color}' size '{size}' cho {matched['product_name']}")
            conn.execute(
                "UPDATE order_items SET color = ?, size = ?, variant_id = ? WHERE item_id = ?",
                (color, size, variant_id, row["item_id"]),
            )
        return missing

    def get_items(self, order_id: int) -> list[dict]:
        """Các dòng sản phẩm hiện có của đơn, để giao diện hiển thị đúng như trong database."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT * FROM order_items WHERE order_id = ? ORDER BY item_id", (order_id,)).fetchall()
        finally:
            conn.close()
        result = []
        for row in rows:
            m = self.matcher.match_item({"product_name_raw": row["product_name_raw"]})
            result.append(
                {
                    "code": m["sku_prefix"] if m["product_id"] is not None else None,
                    "name": m["product_name"] if m["product_id"] is not None else row["product_name_raw"],
                    "color": row["color"],
                    "size": row["size"],
                    "quantity": row["quantity"],
                }
            )
        return result

    def _insert_item(self, cur: sqlite3.Cursor, order_id: int, name: str, it: dict) -> None:
        cur.execute(
            """
            INSERT INTO order_items (order_id, variant_id, product_name_raw, color, size, quantity)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (order_id, it.get("variant_id"), name, it.get("mau"), it.get("size"), it.get("so_luong", 1)),
        )

    def _fill_item(self, cur: sqlite3.Cursor, row: sqlite3.Row, it: dict) -> None:
        """Điền phần còn thiếu của dòng và đổi số lượng nếu khách có nêu (variant_id tính lại ở _compute_missing)."""
        cur.execute(
            "UPDATE order_items SET color = ?, size = ?, quantity = ? WHERE item_id = ?",
            (
                row["color"] or it.get("mau"),
                row["size"] or it.get("size"),
                it["so_luong"] if it.get("co_so_luong") else row["quantity"],
                row["item_id"],
            ),
        )

    def _put_item(self, cur: sqlite3.Cursor, order_id: int, it: dict, add_more: bool = False) -> None:
        """
        Đưa một món vào đơn. Mỗi sản phẩm + màu + size là một dòng riêng:
        - Trùng dòng đã có: bổ sung phần còn thiếu, đổi số lượng nếu có nêu (add_more: cộng thêm).
        - Khác màu hoặc khác size: thêm dòng mới.
        - Không nêu sản phẩm: hiểu là nói về món đang có trong đơn.
        """
        mau, size = it.get("mau"), it.get("size")
        rows = cur.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY item_id DESC", (order_id,)
        ).fetchall()

        if it.get("product_name_raw") or it.get("sku_prefix"):
            name = _item_name(it)
            same = [r for r in rows if self._is_same_product(r, it, name)]
            if add_more:
                exact = next((r for r in same if _same(r["color"], mau) and _same(r["size"], size)), None)
                if exact:
                    cur.execute(
                        "UPDATE order_items SET quantity = quantity + ? WHERE item_id = ?",
                        (it.get("so_luong", 1), exact["item_id"]),
                    )
                    return
            else:
                fits = [r for r in same if _compatible(r, mau, size)]
                if fits:
                    # Ưu tiên dòng trùng màu/size nhất, rồi tới dòng mới nhất
                    best = max(fits, key=lambda r: bool(mau and r["color"]) + bool(size and r["size"]))
                    self._fill_item(cur, best, it)
                    return
            self._insert_item(cur, order_id, name, it)
            return

        if not rows:
            return
        if not mau and not size:
            if it.get("co_so_luong"):  # Chỉ nhắn "x2": đổi số lượng của món cuối
                self._fill_item(cur, rows[0], it)
            return
        if not add_more:
            fits = [r for r in rows if _compatible(r, mau, size)]
            incomplete = [r for r in fits if (mau and not r["color"]) or (size and not r["size"])]
            if incomplete:
                for r in incomplete:
                    self._fill_item(cur, r, it)
                return
            if fits:
                self._fill_item(cur, fits[0], it)
                return
        if mau:
            # "thêm màu tím x2": dòng mới của sản phẩm vừa nói tới, nếu sản phẩm có màu đó
            name = rows[0]["product_name_raw"]
            new = self.matcher.match_item({"product_name_raw": name, "sku_prefix": None, "mau": mau, "size": size})
            if new["product_id"] is not None and not new["invalid_color"]:
                self._put_item(cur, order_id, {**new, "so_luong": it["so_luong"], "co_so_luong": it.get("co_so_luong")}, add_more)

    def _is_same_product(self, row: sqlite3.Row, it: dict, name: str) -> bool:
        product_id = self.matcher.match_item({"product_name_raw": row["product_name_raw"]})["product_id"]
        if product_id is None or it.get("product_id") is None:
            return product_id is None and it.get("product_id") is None and _same(row["product_name_raw"], name)
        return product_id == it["product_id"]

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

                # Đơn đã đủ thông tin trong cùng buổi live: thêm món/màu vào đơn đó, không tạo đơn mới
                only_qty = bool(entities) and all(e.get("sau_mon") for e in entities)
                if not active and entities:
                    draft = cur.execute(
                        """
                        SELECT order_id, phone, address, updated_at FROM orders
                        WHERE user_id = ? AND status = 'DRAFT'
                        ORDER BY updated_at DESC, order_id DESC LIMIT 1
                        """,
                        (user_id,),
                    ).fetchone()
                    if draft and _within_open_window(draft["updated_at"], now_iso):
                        active = draft

                # Bị đoán là đặt hàng nhưng không có thông tin về món hay liên hệ, và cũng chưa có đơn: tin nhắn thường
                if not active and (not entities or only_qty):
                    conn.commit()
                    return {
                        "comment_id": comment_id,
                        "order_id": None,
                        "action": None,
                        "status": None,
                        "thieu": [],
                        "goi_y_hoi_lai": None,
                    }

                if active:
                    order_id = active["order_id"]
                    new_phone = phone or active["phone"]
                    new_address = address or active["address"]
                    cur.execute(
                        "UPDATE orders SET phone = ?, address = ?, updated_at = ? WHERE order_id = ?",
                        (new_phone, new_address, now_iso, order_id),
                    )
                    for it in items:
                        self._put_item(cur, order_id, it)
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
                        self._put_item(cur, order_id, it)
                    action = "CREATE"

                status, missing = self._refresh_order_status(conn, order_id, now_iso)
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
                    if is_add_more and (it.get("product_name_raw") or it.get("sku_prefix") or it.get("mau")):
                        self._put_item(cur, order_id, it, add_more=True)
                    elif last_item:
                        new_color = it.get("mau") or last_item["color"]
                        new_size = it.get("size") or last_item["size"]
                        new_qty = it["so_luong"] if it.get("co_so_luong") else last_item["quantity"]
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
