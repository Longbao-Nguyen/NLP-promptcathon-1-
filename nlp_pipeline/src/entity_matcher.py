#!/usr/bin/env python3
"""
Hậu xử lý thực thể NER:
1. Regex bổ sung/hậu kiểm cho SDT và MA (SKU prefix).
2. Ghép thuộc tính (SP/MA, SL, MAU, SIZE) thành danh sách `items` theo thứ tự trái -> phải.
3. Khớp danh mục sản phẩm trong SQLite (products + product_variants) bằng RapidFuzz (score >= 80).
"""

import json
import re
import sqlite3
import unicodedata
from pathlib import Path

from rapidfuzz import fuzz, process

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "database" / "livestream.db"

PHONE_RE = re.compile(r"\b(0[35789][0-9]{8})\b")
SKU_PREFIX_RE = re.compile(r"\b([A-Za-z]{1,2}\d{2})\b")


def strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


def merge_regex_entities(raw_text: str, crf_entities: list[dict], valid_sku_prefixes: set[str] | None = None) -> list[dict]:
    """Bổ sung/hậu kiểm thực thể SDT và MA bằng Regex nếu CRF bỏ sót."""
    entities = list(crf_entities)

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= ent["start"] or s >= ent["end"]) for ent in entities)

    for m in PHONE_RE.finditer(raw_text):
        if not _overlaps(m.start(), m.end()):
            entities.append({"label": "SDT", "text": m.group(1), "start": m.start(), "end": m.end()})

    for m in SKU_PREFIX_RE.finditer(raw_text):
        code = m.group(1).upper()
        if valid_sku_prefixes and code not in valid_sku_prefixes:
            continue
        if not _overlaps(m.start(), m.end()):
            entities.append({"label": "MA", "text": code, "start": m.start(), "end": m.end()})

    entities.sort(key=lambda x: x["start"])
    return entities


def parse_quantity(sl_text: str) -> int:
    m = re.search(r"\d+", sl_text)
    if m:
        val = int(m.group(0))
        return max(1, val)
    return 1


def group_entities_to_items(entities: list[dict]) -> dict:
    """
    Ghép thuộc tính theo thứ tự từ trái sang phải:
    - Khi gặp SP hoặc MA -> tạo item mới (nếu liền kề MA + SP cho cùng 1 món thì gộp).
    - Nếu ngay trước SP có SL chưa gán -> gán cho item đó (mặc định 1).
    - MAU, SIZE sau SP (trước SP tiếp theo) -> gán cho item hiện tại.
    - Nếu câu không có SP/MA (vd: SUA_DON "đổi sang size L màu trắng") -> gom vào 1 item cập nhật thuộc tính.
    """
    sorted_ents = sorted(entities, key=lambda x: x["start"])
    phone = None
    address = None
    items: list[dict] = []

    pending_qty: int | None = None
    current_item: dict | None = None
    orphan_attrs: dict = {"mau": None, "size": None, "so_luong": None}

    for ent in sorted_ents:
        label = ent["label"]
        text = ent["text"].strip()

        if label == "SDT":
            if phone is None:
                phone = re.sub(r"\D", "", text)
        elif label == "DIA_CHI":
            address = text if address is None else f"{address}, {text}"
        elif label == "SL":
            qty = parse_quantity(text)
            if current_item is not None and current_item["so_luong_explicit"] is False and current_item["mau"] is None and current_item["size"] is None:
                # Một số câu viết "<SP> 2 cái"
                current_item["so_luong"] = qty
                current_item["so_luong_explicit"] = True
            else:
                pending_qty = qty
                orphan_attrs["so_luong"] = qty
        elif label in ("SP", "MA"):
            # Nếu vừa tạo item bằng MA và ngay sau đó gặp SP (chưa có màu/size) -> gộp vào cùng item
            if (
                label == "SP"
                and current_item is not None
                and current_item["sku_prefix"] is not None
                and current_item["product_name_raw"] is None
                and current_item["mau"] is None
                and current_item["size"] is None
            ):
                current_item["product_name_raw"] = text
                continue

            current_item = {
                "product_name_raw": text if label == "SP" else None,
                "sku_prefix": text.upper() if label == "MA" else None,
                "mau": None,
                "size": None,
                "so_luong": pending_qty if pending_qty is not None else 1,
                "so_luong_explicit": pending_qty is not None,
            }
            pending_qty = None
            items.append(current_item)
        elif label == "MAU":
            if current_item is not None:
                current_item["mau"] = text
            else:
                orphan_attrs["mau"] = text
        elif label == "SIZE":
            if current_item is not None:
                current_item["size"] = text
            else:
                orphan_attrs["size"] = text

    # Nếu không có SP/MA nhưng có thuộc tính sửa đổi (MAU/SIZE/SL)
    if not items and any(v is not None for v in orphan_attrs.values()):
        items.append(
            {
                "product_name_raw": None,
                "sku_prefix": None,
                "mau": orphan_attrs["mau"],
                "size": orphan_attrs["size"],
                "so_luong": orphan_attrs["so_luong"] or 1,
                "so_luong_explicit": orphan_attrs["so_luong"] is not None,
            }
        )

    for it in items:
        it.pop("so_luong_explicit", None)

    return {"phone": phone, "address": address, "items": items}


class CatalogMatcher:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH):
        self.db_path = db_path
        self.products: list[dict] = []
        self.sku_prefix_map: dict[str, dict] = {}
        self.search_choices: dict[str, dict] = {}
        self._load_catalog()

    def _load_catalog(self) -> None:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT product_id, sku_prefix, name, aliases, base_price FROM products").fetchall()
            for r in rows:
                prod = {
                    "product_id": r["product_id"],
                    "sku_prefix": r["sku_prefix"].upper(),
                    "name": r["name"],
                    "aliases": json.loads(r["aliases"] or "[]"),
                    "base_price": r["base_price"],
                }
                self.products.append(prod)
                self.sku_prefix_map[prod["sku_prefix"]] = prod
                self.search_choices[strip_accents(prod["name"])] = prod
                for alias in prod["aliases"]:
                    self.search_choices[strip_accents(alias)] = prod
        finally:
            conn.close()

    @property
    def valid_sku_prefixes(self) -> set[str]:
        return set(self.sku_prefix_map.keys())

    def match_item(self, item: dict) -> dict:
        """Khớp product_id bằng SKU prefix hoặc RapidFuzz (score >= 80), sau đó tìm variant_id & sku."""
        matched_prod = None
        if item.get("sku_prefix") and item["sku_prefix"].upper() in self.sku_prefix_map:
            matched_prod = self.sku_prefix_map[item["sku_prefix"].upper()]
        elif item.get("product_name_raw"):
            query = strip_accents(item["product_name_raw"])
            if query in self.search_choices:
                matched_prod = self.search_choices[query]
            else:
                best = process.extractOne(query, list(self.search_choices.keys()), scorer=fuzz.WRatio)
                if best and best[1] >= 80:
                    matched_prod = self.search_choices[best[0]]

        enriched = dict(item)
        enriched["product_id"] = matched_prod["product_id"] if matched_prod else None
        enriched["sku_prefix"] = matched_prod["sku_prefix"] if matched_prod else item.get("sku_prefix")
        enriched["product_name"] = matched_prod["name"] if matched_prod else item.get("product_name_raw")
        enriched["variant_id"] = None
        enriched["ma"] = None
        enriched["invalid_color"] = None
        enriched["available_colors"] = []

        if matched_prod:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            try:
                variants = conn.execute(
                    "SELECT variant_id, sku, color, size FROM product_variants WHERE product_id = ?",
                    (matched_prod["product_id"],),
                ).fetchall()
                avail_colors = list(dict.fromkeys(v["color"] for v in variants))
                enriched["available_colors"] = avail_colors
                avail_colors_norm = {strip_accents(c) for c in avail_colors}

                if item.get("mau"):
                    target_color = strip_accents(item["mau"])
                    if target_color not in avail_colors_norm:
                        enriched["invalid_color"] = item["mau"]
                    elif item.get("size"):
                        target_size = strip_accents(item["size"])
                        exact_matches = [
                            v
                            for v in variants
                            if strip_accents(v["color"]) == target_color
                            and strip_accents(v["size"]) == target_size
                        ]
                        if len(exact_matches) == 1:
                            enriched["variant_id"] = exact_matches[0]["variant_id"]
                            enriched["ma"] = exact_matches[0]["sku"]
            finally:
                conn.close()

        return enriched
