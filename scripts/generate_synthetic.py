#!/usr/bin/env python3
"""
Sinh bộ dữ liệu comment livestream synthetic (~900 câu) gắn thẻ XML inline
bám sát catalog.csv, kết hợp teencode từ ViLexNorm và bình luận tự nhiên từ ViCTSD.

Đầu ra: data/raw/synthetic_inline.jsonl
"""

import csv
import json
import random
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
CATALOG_PATH = ROOT_DIR / "data" / "processed" / "catalog.csv"
ECOM_COMMENTS_PATH = ROOT_DIR / "data" / "raw" / "ecommerce_comments.json"
OUT_PATH = ROOT_DIR / "data" / "raw" / "synthetic_inline.jsonl"

ADDRESSES = [
    "q1", "q3", "q7", "q10", "q12", "Quận 1", "Quận 7", "Bình Thạnh", "Gò Vấp",
    "Thủ Đức", "Tân Bình", "Cầu Giấy HN", "Đống Đa Hà Nội", "Hai Bà Trưng HN",
    "Hải Châu Đà Nẵng", "123 Lê Lợi Q1", "45 Nguyễn Trãi Q5", "88 Cách Mạng Tháng 8 Q3",
    "số 12 Trần Duy Hưng HN", "256 Phan Xích Long Phú Nhuận", "KĐT Vinhomes Grand Park Q9",
    "Biên Hòa Đồng Nai", "Bình Dương", "Cần Thơ", "Hải Phòng", "Nha Trang",
]

GREETINGS = ["shop ơi", "c ơi", "chị ơi", "em ơi", "ad ơi", "bạn ơi", ""]
ENDINGS = ["nha", "nhé", "ạ", "ak", "nha shop", "giúp e", "nhé c", ""]
ORDER_VERBS = ["lấy e", "cho e", "chốt", "đặt", "lấy", "chốt e", "e lấy", "cho mình"]
QTY_WORDS = ["1", "2", "3", "4", "1 cái", "2 cái", "3 cái", "2 đôi", "3 đôi", "1 bộ", "2 bộ"]

PHONE_PREFIXES = ["090", "091", "093", "094", "096", "097", "098", "032", "035", "038", "070", "079", "083", "086"]

GENERAL_CHAT = [
    "shop live vui quá",
    "hôm nay nhiều mẫu đẹp ghê",
    "chào shop nha",
    "đã chia sẻ live rồi ạ",
    "mẫu mặc xinh quá trời",
    "hóng mã tiếp theo nha c",
    "shop có ship cod không ạ",
    "hàng đẹp lắm lần trước e mua rồi",
    "live rõ nét quá",
    "chúc shop bán đắt hàng nha",
    "mẫu cao bao nhiêu kg vậy ạ",
    "shop ở đâu thế ạ",
    "có freeship không shop ơi",
    "đợi mãi mới thấy shop lên live",
    "nhìn mê quá đi mất",
]


def strip_diacritics(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def random_phone(rng: random.Random) -> str:
    prefix = rng.choice(PHONE_PREFIXES)
    rest = "".join(str(rng.randint(0, 9)) for _ in range(7))
    return prefix + rest


def tag(label: str, text: str) -> str:
    return f"<{label}>{text}</{label}>"


def load_catalog() -> list[dict]:
    products_by_id: dict[str, dict] = {}
    with CATALOG_PATH.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            pid = row["product_id"]
            if pid not in products_by_id:
                products_by_id[pid] = {
                    "product_id": pid,
                    "sku_prefix": row["sku_prefix"],
                    "name": row["name"],
                    "aliases": json.loads(row["aliases"]),
                    "base_price": int(row["base_price"]),
                    "colors": [],
                    "sizes": [],
                }
            if row["color"] not in products_by_id[pid]["colors"]:
                products_by_id[pid]["colors"].append(row["color"])
            if row["size"] not in products_by_id[pid]["sizes"]:
                products_by_id[pid]["sizes"].append(row["size"])
    return list(products_by_id.values())


def pick_product_name(prod: dict, rng: random.Random) -> str:
    choices = [prod["name"]] + prod["aliases"]
    return rng.choice(choices)


def pick_numeric_size_products(products: list[dict]) -> list[dict]:
    return [p for p in products if any(s.isdigit() for s in p["sizes"])]


def make_single_order(products: list[dict], numeric_products: list[dict], rng: random.Random) -> tuple[str, str, list[str]]:
    """Sinh 1 comment DAT_HANG đơn lẻ, trả về (tagged_text, intent, hard_cases)."""
    hard_cases: list[str] = []
    roll = rng.random()

    # Hard case 4: Số dễ nhầm giữa SL và SIZE
    if roll < 0.18 and numeric_products:
        prod = rng.choice(numeric_products)
        num_sizes = [s for s in prod["sizes"] if s.isdigit()]
        sz = rng.choice(num_sizes)
        sl = str(rng.randint(1, 4))
        color = rng.choice(prod["colors"])
        pname = pick_product_name(prod, rng)
        unit = "đôi" if prod["sku_prefix"].startswith("GI") else "cái"
        phone = random_phone(rng)
        addr = rng.choice(ADDRESSES)
        templates = [
            f"{rng.choice(ORDER_VERBS)} {tag('SL', sl)} {unit} {tag('SP', pname)} size {tag('SIZE', sz)} màu {tag('MAU', color)} {tag('SDT', phone)}",
            f"chốt {tag('SL', sl)} {unit} {tag('SP', pname)} {tag('SIZE', sz)} {tag('MAU', color)} ship {tag('DIA_CHI', addr)} {tag('SDT', phone)}",
            f"{tag('SL', sl)} {tag('SP', pname)} {tag('MAU', color)} sz {tag('SIZE', sz)}, sdt {tag('SDT', phone)}",
        ]
        hard_cases.append("sl_size_confusion")
        return rng.choice(templates), "DAT_HANG", hard_cases

    # Hard case 3: Nhiều sản phẩm trong 1 comment
    if roll < 0.36:
        p1, p2 = rng.sample(products, 2)
        sl1, sl2 = str(rng.randint(1, 3)), str(rng.randint(1, 2))
        c1, c2 = rng.choice(p1["colors"]), rng.choice(p2["colors"])
        s1, s2 = rng.choice(p1["sizes"]), rng.choice(p2["sizes"])
        n1, n2 = pick_product_name(p1, rng), pick_product_name(p2, rng)
        phone = random_phone(rng)
        addr = rng.choice(ADDRESSES)
        templates = [
            f"{rng.choice(ORDER_VERBS)} {tag('SL', sl1)} {tag('SP', n1)} {tag('MAU', c1)} {tag('SIZE', s1)} vs {tag('SL', sl2)} {tag('SP', n2)} {tag('MAU', c2)} {tag('SIZE', s2)} {tag('SDT', phone)}",
            f"{tag('SL', sl1)} {tag('SP', n1)} {tag('MAU', c1)} sz {tag('SIZE', s1)} + {tag('SL', sl2)} {tag('SP', n2)} {tag('SIZE', s2)}, ship {tag('DIA_CHI', addr)} {tag('SDT', phone)}",
            f"c ơi chốt {tag('MA', p1['sku_prefix'])} {tag('MAU', c1)} {tag('SIZE', s1)} và {tag('SL', sl2)} {tag('SP', n2)} {tag('MAU', c2)} {tag('SIZE', s2)}",
        ]
        hard_cases.append("multi_product")
        return rng.choice(templates), "DAT_HANG", hard_cases

    # Hard case 1: Không dấu & viết tắt
    if roll < 0.56:
        prod = rng.choice(products)
        pname = strip_diacritics(pick_product_name(prod, rng))
        color = strip_diacritics(rng.choice(prod["colors"]))
        sz = strip_diacritics(rng.choice(prod["sizes"]))
        sl = str(rng.randint(1, 3))
        phone = random_phone(rng)
        addr = strip_diacritics(rng.choice(ADDRESSES)).lower()
        templates = [
            f"{tag('SP', pname)} {tag('MAU', color)} {tag('SIZE', sz)} {tag('SL', sl)} cai {tag('SDT', phone)} {tag('DIA_CHI', addr)}",
            f"chot {tag('MA', prod['sku_prefix'])} {tag('MAU', color)} sz {tag('SIZE', sz)} {tag('SDT', phone)}",
            f"lay e {tag('SL', sl)} {tag('SP', pname)} {tag('MAU', color)} {tag('SIZE', sz)} ship {tag('DIA_CHI', addr)} {tag('SDT', phone)}",
        ]
        hard_cases.append("no_diacritics_abbrev")
        return rng.choice(templates), "DAT_HANG", hard_cases

    # Đặt hàng đơn lẻ thông thường, đảo ngẫu nhiên thứ tự các thành phần
    prod = rng.choice(products)
    pname = pick_product_name(prod, rng)
    color = rng.choice(prod["colors"])
    sz = rng.choice(prod["sizes"])
    sl = str(rng.randint(1, 3))
    phone = random_phone(rng)
    addr = rng.choice(ADDRESSES)
    use_code = rng.random() < 0.35

    parts = []
    if rng.random() < 0.65:
        parts.append(tag("SL", sl))
    if use_code:
        parts.append(f"mã {tag('MA', prod['sku_prefix'])}")
    else:
        parts.append(tag("SP", pname))
    if rng.random() < 0.85:
        parts.append(tag("MAU", color))
    if rng.random() < 0.85:
        sz_prefix = rng.choice(["size ", "sz ", ""])
        parts.append(f"{sz_prefix}{tag('SIZE', sz)}")
    if rng.random() < 0.75:
        parts.append(tag("SDT", phone))
    if rng.random() < 0.60:
        parts.append(f"{rng.choice(['ship ', 'đc ', 'về ', ''])}{tag('DIA_CHI', addr)}")

    rng.shuffle(parts)
    greet = rng.choice(GREETINGS)
    verb = rng.choice(ORDER_VERBS)
    end = rng.choice(ENDINGS)
    text = " ".join(x for x in [greet, verb, " ".join(parts), end] if x)
    return text, "DAT_HANG", hard_cases


def make_session_comments(
    user_id: str,
    start_time: datetime,
    products: list[dict],
    rng: random.Random,
) -> list[dict]:
    """Sinh cụm 2-4 comment liên tiếp cho cùng 1 user_id (vòng đời đơn hàng)."""
    prod = rng.choice(products)
    pname = pick_product_name(prod, rng)
    color1 = rng.choice(prod["colors"])
    color2 = rng.choice([c for c in prod["colors"] if c != color1] or [color1])
    size1 = rng.choice(prod["sizes"])
    size2 = rng.choice([s for s in prod["sizes"] if s != size1] or [size1])
    phone = random_phone(rng)
    addr = rng.choice(ADDRESSES)

    records = []
    t = start_time

    # Comment 1: DAT_HANG thiếu SĐT hoặc thiếu màu/size
    missing_type = rng.choice(["missing_phone", "missing_attr"])
    if missing_type == "missing_phone":
        c1_text = f"{rng.choice(GREETINGS)} {rng.choice(ORDER_VERBS)} {tag('SL', '1')} {tag('SP', pname)} {tag('MAU', color1)} sz {tag('SIZE', size1)} {rng.choice(ENDINGS)}".strip()
    else:
        c1_text = f"chốt {tag('MA', prod['sku_prefix'])} {tag('SP', pname)} {tag('SDT', phone)}"
    records.append(
        {
            "user_id": user_id,
            "timestamp": t.isoformat(),
            "intent": "DAT_HANG",
            "tagged_text": " ".join(c1_text.split()),
            "scenario": "multi_turn",
            "hard_cases": [],
        }
    )

    # Comment 2: Bổ sung thông tin (DAT_HANG) hoặc sửa thuộc tính (SUA_DON)
    t += timedelta(seconds=rng.randint(15, 75))
    if missing_type == "missing_phone" and rng.random() < 0.55:
        c2_text = rng.choice(
            [
                f"sdt e {tag('SDT', phone)} ship {tag('DIA_CHI', addr)} nha",
                f"{tag('SDT', phone)} {tag('DIA_CHI', addr)} c ơi",
                f"gửi về {tag('DIA_CHI', addr)} nhé shop, {tag('SDT', phone)}",
            ]
        )
        records.append(
            {
                "user_id": user_id,
                "timestamp": t.isoformat(),
                "intent": "DAT_HANG",
                "tagged_text": c2_text,
                "scenario": "multi_turn",
                "hard_cases": [],
            }
        )
    else:
        # SUA_DON với phủ định / đổi thuộc tính (Hard case 2)
        c2_text = rng.choice(
            [
                f"không lấy {tag('MAU', color1)} nữa, đổi sang {tag('MAU', color2)} nha shop",
                f"bỏ {tag('SP', pname)} {tag('MAU', color1)} lấy {tag('MAU', color2)} giúp e",
                f"không lấy size {tag('SIZE', size1)} đổi {tag('SIZE', size2)} nha c",
                f"cho e đổi sang sz {tag('SIZE', size2)} màu {tag('MAU', color2)} ạ",
                f"sửa lại {tag('SL', '2')} cái nha shop, vẫn màu {tag('MAU', color1)}",
            ]
        )
        records.append(
            {
                "user_id": user_id,
                "timestamp": t.isoformat(),
                "intent": "SUA_DON",
                "tagged_text": c2_text,
                "scenario": "multi_turn",
                "hard_cases": ["negation_modify"],
            }
        )

    # Comment 3 (tùy chọn): Bổ sung thêm hoặc HUY_DON (~10% tổng số phiên hoặc ~22% phiên multi-turn)
    roll3 = rng.random()
    if roll3 < 0.25:
        t += timedelta(seconds=rng.randint(20, 90))
        c3_text = rng.choice(
            [
                "cho e hủy đơn nãy nha shop",
                "thôi e không lấy nữa ạ, hủy giúp e",
                "shop ơi hủy đơn vừa đặt nha, e đặt nhầm",
                f"hủy {tag('SP', pname)} lúc nãy giúp mình nhé",
                "cancel đơn này giúp e nha c ơi",
            ]
        )
        records.append(
            {
                "user_id": user_id,
                "timestamp": t.isoformat(),
                "intent": "HUY_DON",
                "tagged_text": c3_text,
                "scenario": "multi_turn",
                "hard_cases": [],
            }
        )
    elif roll3 < 0.50:
        t += timedelta(seconds=rng.randint(15, 60))
        c3_text = f"e lấy thêm {tag('SL', '1')} {tag('SP', pname)} {tag('MAU', color2)} sz {tag('SIZE', size2)} nữa nha"
        records.append(
            {
                "user_id": user_id,
                "timestamp": t.isoformat(),
                "intent": "SUA_DON",
                "tagged_text": c3_text,
                "scenario": "multi_turn",
                "hard_cases": [],
            }
        )

    return records


def make_noise_comment(
    products: list[dict],
    ecom_comments: list[dict],
    rng: random.Random,
) -> tuple[str, str, list[str]]:
    """Sinh comment HOI_THONG_TIN hoặc KHAC."""
    roll = rng.random()
    # Hard case 5: Câu hỏi chứa từ khóa sản phẩm nhưng chưa chốt
    if roll < 0.50:
        prod = rng.choice(products)
        pname = pick_product_name(prod, rng)
        color = rng.choice(prod["colors"])
        sz = rng.choice(prod["sizes"])
        templates = [
            f"{tag('SP', pname)} màu {tag('MAU', color)} size {tag('SIZE', sz)} giá bao nhiêu vậy c",
            f"shop ơi {tag('SP', pname)} còn size {tag('SIZE', sz)} không ạ",
            f"mã {tag('MA', prod['sku_prefix'])} có màu {tag('MAU', color)} ko shop",
            f"{tag('SP', pname)} {tag('MAU', color)} bao nhiêu tiền thế ạ",
            f"60kg mặc {tag('SP', pname)} size {tag('SIZE', sz)} vừa không c ơi",
        ]
        return rng.choice(templates), "HOI_THONG_TIN", ["question_with_product"]

    # Lấy từ bình luận tự nhiên đã tải từ Hugging Face (ViCTSD) hoặc chat chung
    if ecom_comments and rng.random() < 0.55:
        item = rng.choice(ecom_comments)
        # Loại bỏ dấu < > nếu có để tránh lỗi XML parser
        clean_txt = item["text"].replace("<", "").replace(">", "")
        return clean_txt, item.get("suggested_intent", "KHAC"), []

    return rng.choice(GENERAL_CHAT), "KHAC", []


def main() -> None:
    rng = random.Random(2026)
    products = load_catalog()
    numeric_products = pick_numeric_size_products(products)

    ecom_comments = []
    if ECOM_COMMENTS_PATH.exists():
        ecom_comments = json.loads(ECOM_COMMENTS_PATH.read_text(encoding="utf-8"))

    target_total = 900
    target_multi = int(target_total * 0.45)   # ~405 comments
    target_single = int(target_total * 0.35)  # ~315 comments
    target_noise = target_total - target_multi - target_single  # ~180 comments

    base_time = datetime(2026, 12, 16, 20, 0, 0)
    all_records: list[dict] = []

    # 1. Multi-turn sessions (45%)
    user_idx = 1
    multi_count = 0
    while multi_count < target_multi:
        uid = f"user_{user_idx:04d}"
        user_idx += 1
        session_start = base_time + timedelta(seconds=rng.randint(0, 7200))
        sess = make_session_comments(uid, session_start, products, rng)
        all_records.extend(sess)
        multi_count += len(sess)

    # 2. Single-turn orders (35%)
    for _ in range(target_single):
        uid = f"user_{user_idx:04d}"
        user_idx += 1
        t = base_time + timedelta(seconds=rng.randint(0, 7200))
        tagged_text, intent, hard_cases = make_single_order(products, numeric_products, rng)
        all_records.append(
            {
                "user_id": uid,
                "timestamp": t.isoformat(),
                "intent": intent,
                "tagged_text": tagged_text,
                "scenario": "single_order",
                "hard_cases": hard_cases,
            }
        )

    # 3. Noise comments (20%)
    for _ in range(target_noise):
        uid = f"user_{user_idx:04d}"
        user_idx += 1
        t = base_time + timedelta(seconds=rng.randint(0, 7200))
        tagged_text, intent, hard_cases = make_noise_comment(products, ecom_comments, rng)
        all_records.append(
            {
                "user_id": uid,
                "timestamp": t.isoformat(),
                "intent": intent,
                "tagged_text": tagged_text,
                "scenario": "noise",
                "hard_cases": hard_cases,
            }
        )

    # Sắp xếp theo thời gian mô phỏng livestream thực tế
    all_records.sort(key=lambda r: r["timestamp"])
    for idx, rec in enumerate(all_records, start=1):
        rec["comment_id"] = idx

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for rec in all_records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"Generated {len(all_records)} synthetic inline-tagged comments -> {OUT_PATH}")


if __name__ == "__main__":
    main()
