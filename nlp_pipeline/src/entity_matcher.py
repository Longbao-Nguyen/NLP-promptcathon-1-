#!/usr/bin/env python3
"""
Hậu xử lý thực thể NER:
1. Regex bổ sung/hậu kiểm cho SDT và MA (SKU prefix).
2. Ghép thuộc tính (SP/MA, SL, MAU, SIZE) thành danh sách `items` theo thứ tự trái -> phải.
3. Khớp danh mục sản phẩm trong SQLite (products + product_variants) bằng RapidFuzz (xem fuzzy_name_score).
"""

import json
import re
import sqlite3
import unicodedata
from pathlib import Path

from rapidfuzz import fuzz

from address_rules import restore_house_numbers

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "database" / "livestream.db"

PHONE_RE = re.compile(r"\b(0[35789][0-9]{8})\b")
# Mã có thể viết dính với số lượng: "A01x2"
SKU_PREFIX_RE = re.compile(r"\b([A-Za-z]{1,2}\d{2})(?=[xX×]\d|\b)")
# "x2", "x 2", "A01x2", "sl 2", "số lượng: 2". Không nhận "x199k", "x50kg", "2XL", "x 1.5".
QTY_RE = re.compile(
    r"(?:(?<![^\W\d_])[x×]|(?<!\w)(?:sl|số lượng|so luong)\s*[:=]?)\s*(\d{1,2})(?!\w|[.,]\d)", re.IGNORECASE
)
COLOR_GAP_RE = re.compile(r"\s*(?:[,;+&/]|và|va|với|voi)?\s*(?:thêm|them)?\s*(?:màu|mau)?\s*", re.IGNORECASE)
CODE_QTY_RE = re.compile(r"([A-Za-z]{1,2}\d{2})\s*[xX×]\s*\d{1,2}")


def strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


# Màu thông dụng khách hay hỏi dù danh mục có thể không có: vẫn cần nhận ra để báo "màu này không có"
COMMON_COLORS = {"đen", "trắng", "đỏ", "hồng", "tím", "vàng", "cam", "xanh", "nâu", "xám", "be", "kem"}


def add_missing_colors(raw_text: str, entities: list[dict], colors: set[str]) -> list[dict]:
    """
    Bổ sung màu CRF bỏ sót ("A01 tím x2", "đen x2, trắng x3").
    Nhiều màu cũng là từ thường ("kem", "be", "cam") nên chỉ nhận khi đứng ngay sau món, màu, size,
    số lượng, hoặc sau chữ "màu".
    """
    result = sorted(entities, key=lambda x: x["start"])
    names = sorted(colors | COMMON_COLORS, key=len, reverse=True)
    pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(c) for c in names) + r")(?!\w)", re.IGNORECASE)
    for m in pattern.finditer(raw_text):
        s, e = m.span(1)
        if any(not (e <= ent["start"] or s >= ent["end"]) for ent in result):
            continue
        before = [ent for ent in result if ent["end"] <= s]
        prev = before[-1] if before else None
        near_item = (
            prev is not None
            and prev["label"] in ("SP", "MA", "MAU", "SIZE", "SL")
            and COLOR_GAP_RE.fullmatch(raw_text[prev["end"] : s])
        )
        if near_item or re.search(r"(?<!\w)(?:màu|mau)\s+$", raw_text[:s], re.IGNORECASE):
            result.append({"label": "MAU", "text": m.group(1), "start": s, "end": e})
            result.sort(key=lambda x: x["start"])
    return result


def merge_regex_entities(
    raw_text: str,
    crf_entities: list[dict],
    valid_sku_prefixes: set[str] | None = None,
    colors: set[str] | None = None,
) -> list[dict]:
    """Bổ sung/hậu kiểm thực thể SDT, MA, SL (và MAU nếu có `colors`) bằng Regex nếu CRF bỏ sót."""
    entities = list(crf_entities)
    if valid_sku_prefixes:
        # CRF hay đọc cả cụm "A01 X2" (mã + số lượng) thành địa chỉ
        entities = [
            ent
            for ent in entities
            if not (
                ent["label"] == "DIA_CHI"
                and (m := CODE_QTY_RE.fullmatch(ent["text"].strip()))
                and m.group(1).upper() in valid_sku_prefixes
            )
        ]

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= ent["start"] or s >= ent["end"]) for ent in entities)

    for m in PHONE_RE.finditer(raw_text):
        if not _overlaps(m.start(), m.end()):
            entities.append({"label": "SDT", "text": m.group(1), "start": m.start(), "end": m.end()})

    for m in SKU_PREFIX_RE.finditer(raw_text):
        code = m.group(1).upper()
        if valid_sku_prefixes and code not in valid_sku_prefixes:
            continue
        # CRF chưa từng thấy mã 1 chữ cái (A01, Q01...) nên hay gán nhầm thành SIZE.
        # Mã có trong danh mục thì tin danh mục, trừ khi nó là một phần của địa chỉ.
        if valid_sku_prefixes:
            entities = [
                ent
                for ent in entities
                if ent["label"] in ("MA", "DIA_CHI") or (ent["start"], ent["end"]) != (m.start(), m.end())
            ]
        if not _overlaps(m.start(), m.end()):
            entities.append({"label": "MA", "text": code, "start": m.start(), "end": m.end()})

    # Làm trước bước số lượng để "x2, 3 Lê Lợi" không lẫn số nhà với số lượng
    entities = restore_house_numbers(raw_text, entities)

    for m in QTY_RE.finditer(raw_text):
        s, e = m.span(1)
        # Nhãn CRF gán nhầm lên chính cụm "x2" thì bỏ; nằm trong SĐT, địa chỉ, mã thì không đụng tới.
        entities = [
            ent
            for ent in entities
            if ent["label"] in ("SDT", "DIA_CHI", "MA") or not (m.start() <= ent["start"] and ent["end"] <= m.end())
        ]
        # CRF gộp số lượng vào màu/size/tên ("đen x4") thì cắt phần số lượng ra
        for i, ent in enumerate(entities):
            if ent["label"] in ("MAU", "SIZE", "SP") and ent["start"] < m.start() and ent["end"] == m.end():
                head = raw_text[ent["start"] : m.start()].rstrip(" ,")
                entities[i] = {**ent, "text": head, "end": ent["start"] + len(head)}
        if not _overlaps(s, e):
            # sau_mon: số lượng viết sau món hàng, khác với "2 áo thun" viết trước
            entities.append({"label": "SL", "text": m.group(1), "start": s, "end": e, "sau_mon": True})

    entities.sort(key=lambda x: x["start"])
    return add_missing_colors(raw_text, entities, colors) if colors else entities


# Từ chỉ loại hàng (đã bỏ dấu). Hai tên khác loại thì không khớp: "đầm sơ mi" không phải "áo sơ mi".
PRODUCT_TYPES = {
    "ao": "ao", "quan": "quan", "vay": "vay", "dam": "vay", "giay": "giay", "dep": "giay",
    "tui": "tui", "vi": "vi", "mu": "mu", "non": "mu", "kinh": "kinh",
}


def _product_type(name: str) -> str | None:
    return next((PRODUCT_TYPES[t] for t in name.split() if t in PRODUCT_TYPES), None)


def _contains_phrase(short: list[str], long: list[str]) -> bool:
    """`short` là một cụm từ liền nhau trong `long` (cho phép sai chính tả nhẹ ở từng từ)."""
    n = len(short)
    return any(
        all(fuzz.ratio(a, b) >= 80 for a, b in zip(short, long[k : k + n])) for k in range(len(long) - n + 1)
    )


def fuzzy_name_score(query: str, choice: str) -> float:
    """
    Điểm khớp tên gần đúng (đã bỏ dấu), 0 nếu không đủ căn cứ.
    Không dùng WRatio vì nó chấm cao chỉ nhờ một từ chung: "boot co thap" ~ "ao thun cotton co tron".
    Khớp khi viết gần giống hệt, hoặc tên ngắn hơn (từ 2 từ trở lên) là một cụm liền nhau trong tên dài hơn.
    """
    ratio = fuzz.ratio(query, choice)
    if ratio >= 90:
        return ratio
    short, long = sorted((query.split(), choice.split()), key=len)
    if len(short) >= 2 and _contains_phrase(short, long):
        return 80 + ratio / 10
    return 0


def parse_quantity(sl_text: str) -> int:
    m = re.search(r"\d+", sl_text)
    if m:
        val = int(m.group(0))
        return max(1, val)
    return 1


COLOR_JOIN_RE = re.compile(r"\s*(?:,|;|\+|&|/|và|va|với|voi)\s*(?:thêm|them)?\s*(?:màu|mau)?\s*", re.IGNORECASE)


def group_entities_to_items(entities: list[dict], raw_text: str = "") -> dict:
    """
    Ghép thuộc tính theo thứ tự từ trái sang phải:
    - Khi gặp SP hoặc MA -> tạo item mới (nếu liền kề MA + SP cho cùng 1 món thì gộp).
    - Nếu ngay trước SP có SL chưa gán -> gán cho item đó (mặc định 1).
    - MAU, SIZE sau SP (trước SP tiếp theo) -> gán cho item hiện tại.
    - Một món nêu nhiều màu ("A01 đen x2, tím x3") -> mỗi màu là một item riêng; size nêu một lần thì dùng chung.
    - Nếu câu không có SP/MA (vd: SUA_DON "đổi sang size L màu trắng") -> gom vào 1 item cập nhật thuộc tính.
    """
    sorted_ents = sorted(entities, key=lambda x: x["start"])
    phone = None
    address = None
    items: list[dict] = []

    pending_qty: int | None = None
    current_item: dict | None = None
    orphan_attrs: dict = {"mau": None, "size": None, "so_luong": None}

    for idx, ent in enumerate(sorted_ents):
        label = ent["label"]
        text = ent["text"].strip()

        if label == "SDT":
            if phone is None:
                phone = re.sub(r"\D", "", text)
        elif label == "DIA_CHI":
            address = text if address is None else f"{address}, {text}"
        elif label == "SL":
            qty = parse_quantity(text)
            if (
                current_item is not None
                and current_item["so_luong_explicit"] is False
                and (ent.get("sau_mon") or (current_item["mau"] is None and current_item["size"] is None))
            ):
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
                "nhom": len(items),
            }
            pending_qty = None
            items.append(current_item)
        elif label == "MAU":
            if current_item is not None and current_item["mau"] is not None:
                gap = raw_text[sorted_ents[idx - 1]["end"] : ent["start"]] if raw_text else ""
                prev_label = sorted_ents[idx - 1]["label"]
                # Màu thứ hai là lựa chọn thêm khi được nối bằng dấu phẩy, "và"... hoặc có số lượng riêng.
                # Các trường hợp khác ("đỏ à không vàng đi") là khách đổi ý: lấy màu sau.
                if COLOR_JOIN_RE.fullmatch(gap) or prev_label == "SL":
                    current_item = {
                        **current_item,
                        "size": None,
                        "so_luong": pending_qty if pending_qty is not None else 1,
                        "so_luong_explicit": pending_qty is not None,
                    }
                    pending_qty = None
                    items.append(current_item)
            if current_item is not None:
                current_item["mau"] = text
            else:
                orphan_attrs["mau"] = text
        elif label == "SIZE":
            if current_item is not None:
                current_item["size"] = text
            else:
                orphan_attrs["size"] = text

    # Số lượng ở cuối câu, không có món nào theo sau ("A01 đen M 2") -> thuộc về món cuối
    if pending_qty is not None and current_item is not None and not current_item["so_luong_explicit"]:
        current_item["so_luong"] = pending_qty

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
        if it["size"] is None and "nhom" in it:
            sizes = {o["size"] for o in items if o.get("nhom") == it["nhom"] and o["size"]}
            if len(sizes) == 1:
                it["size"] = sizes.pop()
    for it in items:
        it.pop("nhom", None)
        it["co_so_luong"] = it.pop("so_luong_explicit")

    return {"phone": phone, "address": address, "items": items}


class CatalogMatcher:
    def __init__(self, db_path: Path = DEFAULT_DB_PATH):
        self.db_path = db_path
        self.products: list[dict] = []
        self.sku_prefix_map: dict[str, dict] = {}
        self.search_choices: dict[str, dict] = {}
        self.valid_colors: set[str] = set()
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
            self.valid_colors = {r["color"].lower() for r in conn.execute("SELECT DISTINCT color FROM product_variants")}
        finally:
            conn.close()

    @property
    def valid_sku_prefixes(self) -> set[str]:
        return set(self.sku_prefix_map.keys())

    def match_item(self, item: dict) -> dict:
        """Khớp product_id bằng SKU prefix hoặc RapidFuzz (score >= 80), sau đó tìm variant_id & sku."""
        matched_prod = None
        matched_by_code = False
        if item.get("sku_prefix") and item["sku_prefix"].upper() in self.sku_prefix_map:
            matched_prod = self.sku_prefix_map[item["sku_prefix"].upper()]
            matched_by_code = True
        elif item.get("product_name_raw"):
            query = strip_accents(item["product_name_raw"])
            if query in self.search_choices:
                matched_prod = self.search_choices[query]
            else:
                q_type = _product_type(query)
                best_score = 0.0
                for name, prod in self.search_choices.items():
                    p_type = _product_type(strip_accents(prod["name"]))
                    if q_type and p_type and q_type != p_type:
                        continue
                    score = fuzzy_name_score(query, name)
                    if score > best_score:
                        best_score, matched_prod = score, prod

        enriched = dict(item)
        enriched["product_id"] = matched_prod["product_id"] if matched_prod else None
        enriched["sku_prefix"] = matched_prod["sku_prefix"] if matched_prod else item.get("sku_prefix")
        enriched["product_name"] = matched_prod["name"] if matched_prod else item.get("product_name_raw")
        enriched["matched_by_code"] = matched_by_code
        enriched["variant_id"] = None
        enriched["ma"] = None
        enriched["invalid_color"] = None
        enriched["available_colors"] = []
        enriched["available_sizes"] = []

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
                enriched["available_sizes"] = list(dict.fromkeys(v["size"] for v in variants))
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
