#!/usr/bin/env python3
"""
Khởi tạo SQLite database từ database/schema.sql và seed tối thiểu 30 sản phẩm
thời trang/phụ kiện cùng các biến thể (màu sắc, kích cỡ, tồn kho).
Đồng thời xuất ra file data/processed/catalog.csv (và database/catalog.csv).
"""

import csv
import json
import os
import random
import sqlite3
import unicodedata
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = ROOT_DIR / "database" / "livestream.db"
SCHEMA_PATH = ROOT_DIR / "database" / "schema.sql"
CATALOG_CSV_PATHS = [
    ROOT_DIR / "database" / "catalog.csv",
    ROOT_DIR / "data" / "processed" / "catalog.csv",
]

# 43 sản phẩm thời trang & phụ kiện phổ biến trên livestream Việt Nam
# (Bao gồm 3 mã quần Q01-Q03 và 4 mã áo A01-A04 ngắn gọn dễ chốt đơn trên live)
PRODUCTS_DATA = [
    ("Q01", "quần ống rộng lưng cao", ["quần ống rộng", "quần suông", "quan ong rong", "quần"], 249000, ["đen", "be", "trắng", "xám"], ["S", "M", "L", "XL"]),
    ("Q02", "quần jean baggy", ["quần baggy", "jean baggy", "quần bò baggy", "quan baggy"], 269000, ["xanh nhạt", "xanh đậm", "đen"], ["26", "27", "28", "29", "30", "31", "32"]),
    ("Q03", "quần short kaki", ["quần đùi", "quần short", "short kaki", "quan dui"], 159000, ["đen", "be", "xanh rêu", "trắng"], ["S", "M", "L", "XL"]),
    ("A01", "áo thun cotton cổ tròn", ["áo thun", "áo phông", "áo cổ tròn", "ao thun", "áo"], 139000, ["đen", "trắng", "be", "xám"], ["S", "M", "L", "XL"]),
    ("A02", "áo sơ mi form rộng", ["áo sơ mi", "sơ mi rộng", "so mi rong", "sơ mi"], 209000, ["trắng", "xanh dương", "be", "đen"], ["S", "M", "L", "XL"]),
    ("A03", "áo polo thể thao", ["áo polo", "polo", "ao polo", "áo có cổ"], 189000, ["đen", "trắng", "xanh navy", "xám"], ["M", "L", "XL", "XXL"]),
    ("A04", "áo khoác dù chống gió", ["áo khoác dù", "áo khoác", "khoác dù", "ao khoac du"], 289000, ["đen", "xám", "xanh rêu", "be"], ["M", "L", "XL", "XXL"]),
    ("AT01", "áo thun basic", ["áo thun", "áo phông", "thun", "ao thun", "ao phong"], 129000, ["đen", "trắng", "be", "xám", "xanh rêu"], ["S", "M", "L", "XL"]),
    ("AT02", "áo thun oversize", ["áo phông rộng", "thun oversize", "ao thun rong", "oversize"], 159000, ["đen", "trắng", "nâu", "xanh than"], ["M", "L", "XL", "XXL"]),
    ("AT03", "áo polo nam", ["áo polo", "polo", "ao polo", "áo có cổ"], 199000, ["đen", "trắng", "xanh navy", "xám"], ["M", "L", "XL", "XXL"]),
    ("AT04", "áo sơ mi lụa", ["áo sơ mi", "sơ mi", "so mi", "sơ mi lụa"], 219000, ["trắng", "be", "xanh dương", "hồng phấn"], ["S", "M", "L", "XL"]),
    ("AT05", "áo sơ mi kẻ caro", ["sơ mi caro", "áo caro", "so mi ke", "caro"], 189000, ["đỏ đen", "xanh trắng", "nâu be"], ["M", "L", "XL"]),
    ("AT06", "áo croptop gân", ["áo croptop", "croptop", "ao crop", "áo ngắn"], 115000, ["đen", "trắng", "hồng", "xanh bơ"], ["S", "M", "L"]),
    ("AT07", "áo hai dây lụa", ["áo 2 dây", "hai dây", "ao 2 day", "2 dây"], 89000, ["đen", "trắng", "đỏ đô", "be"], ["S", "M", "L"]),
    ("AT08", "áo len tăm", ["áo len", "len tăm", "ao len", "len mỏng"], 179000, ["be", "nâu", "đen", "kem"], ["Freesize", "S", "M", "L"]),
    ("AT09", "áo cardigan len", ["cardigan", "áo khoác len", "ao cardigan"], 249000, ["kem", "nâu đất", "đen", "xám"], ["Freesize", "M", "L"]),
    ("AT10", "áo hoodie nỉ bông", ["hoodie", "áo hoodie", "ao hoodie", "áo nỉ mũ"], 279000, ["đen", "xám tiêu", "xanh rêu", "trắng"], ["M", "L", "XL", "XXL"]),
    ("AT11", "áo sweater nỉ", ["sweater", "áo sweater", "áo nỉ", "ao ni"], 229000, ["đen", "trắng", "be", "xanh navy"], ["M", "L", "XL"]),
    ("AK01", "áo khoác bomber", ["bomber", "áo bomber", "khoác bomber", "ao khoac bomber"], 329000, ["đen", "xanh rêu", "be"], ["M", "L", "XL", "XXL"]),
    ("AK02", "áo khoác jean", ["khoác jean", "áo jean", "ao khoac bo", "khoác bò"], 349000, ["xanh nhạt", "xanh đậm", "đen"], ["S", "M", "L", "XL"]),
    ("AK03", "áo blazer dáng rộng", ["blazer", "áo blazer", "ao vest", "áo vest"], 389000, ["đen", "be", "nâu tây", "xám"], ["S", "M", "L", "XL"]),
    ("AK04", "áo khoác chống nắng", ["áo chống nắng", "chống nắng", "ao nang"], 149000, ["xám", "hồng", "xanh ngọc", "đen"], ["M", "L", "XL"]),
    ("QJ01", "quần jean ống rộng", ["quần jean", "jean ống rộng", "quan bo", "quần bò"], 259000, ["xanh nhạt", "xanh đậm", "đen", "xám khói"], ["26", "27", "28", "29", "30", "31", "32"]),
    ("QJ02", "quần jean skinny", ["jean ôm", "quần bò ôm", "skinny", "quan jean om"], 239000, ["đen", "xanh đậm", "xanh nhạt"], ["26", "27", "28", "29", "30", "31"]),
    ("QJ03", "quần short jean", ["short jean", "quần đùi bò", "sooc jean", "quan sooc"], 169000, ["xanh nhạt", "đen", "trắng"], ["S", "M", "L", "XL"]),
    ("QT01", "quần tây ống suông", ["quần tây", "quần âu", "quan tay", "quần suông"], 249000, ["đen", "be", "xám", "nâu"], ["S", "M", "L", "XL"]),
    ("QT02", "quần kaki túi hộp", ["quần kaki", "kaki túi hộp", "cargo", "quan tui hop"], 269000, ["be", "xanh rêu", "đen", "nâu"], ["28", "29", "30", "31", "32", "34"]),
    ("QT03", "quần jogger nỉ", ["jogger", "quần jogger", "quan ni", "quần thể thao"], 189000, ["đen", "xám", "trắng"], ["M", "L", "XL", "XXL"]),
    ("QT04", "quần legging nâng mông", ["legging", "quần legging", "quan tap"], 139000, ["đen", "xám đậm", "nâu"], ["S", "M", "L", "XL"]),
    ("CV01", "chân váy chữ A", ["chân váy", "váy chữ A", "chan vay", "cv chữ a"], 179000, ["đen", "trắng", "be", "nâu"], ["S", "M", "L", "XL"]),
    ("CV02", "chân váy xếp ly", ["váy xếp ly", "chân váy ly", "xếp ly"], 189000, ["đen", "xám", "trắng", "be"], ["S", "M", "L"]),
    ("VD01", "váy đầm hoa nhí", ["váy hoa", "đầm hoa nhí", "vay hoa nhi", "đầm hoa"], 269000, ["vàng", "hồng", "xanh dương", "trắng"], ["S", "M", "L", "XL"]),
    ("VD02", "váy babydoll", ["babydoll", "đầm babydoll", "vay babydoll"], 219000, ["trắng", "đen", "đỏ", "be"], ["S", "M", "L"]),
    ("VD03", "đầm body dự tiệc", ["đầm body", "váy body", "vay du tiec", "đầm ôm"], 299000, ["đen", "đỏ đô", "trắng", "be"], ["S", "M", "L"]),
    ("ST01", "set bộ đồ ngủ lụa", ["đồ ngủ", "pijama", "bộ lụa", "set ngu"], 199000, ["hồng", "xanh navy", "đỏ đô", "kem"], ["M", "L", "XL"]),
    ("ST02", "set thể thao nữ", ["set thể thao", "bộ thể thao", "bo tap"], 259000, ["đen", "xám", "xanh rêu"], ["S", "M", "L", "XL"]),
    ("GI01", "giày sneaker trắng", ["giày sneaker", "sneaker", "giày thể thao", "giay trang"], 399000, ["trắng", "đen", "be"], ["36", "37", "38", "39", "40", "41", "42", "43"]),
    ("GI02", "dép sandal quai ngang", ["sandal", "dép sandal", "giày sandal", "dep quai ngang"], 189000, ["đen", "be", "nâu"], ["36", "37", "38", "39", "40", "41", "42"]),
    ("GI03", "giày cao gót mũi nhọn", ["cao gót", "giày cao gót", "giay got"], 319000, ["đen", "kem", "đỏ đô"], ["35", "36", "37", "38", "39"]),
    ("TX01", "túi xách đeo chéo", ["túi đeo chéo", "túi xách", "tui cheo", "túi"], 229000, ["đen", "trắng", "nâu", "be"], ["Freesize"]),
    ("TX02", "túi tote vải canvas", ["túi tote", "tote", "tui vai", "túi canvas"], 99000, ["trắng", "đen", "be", "xanh rêu"], ["Freesize"]),
    ("PK01", "mũ lưỡi trai thêu chữ", ["mũ lưỡi trai", "nón kết", "mu luoi trai", "mũ"], 89000, ["đen", "trắng", "be", "xanh navy"], ["Freesize"]),
    ("PK02", "kính râm thời trang", ["kính râm", "kính mát", "kinh ram", "mắt kính"], 129000, ["đen", "nâu trà", "trắng"], ["Freesize"]),
]


DEFAULT_COLOR_PALETTE = [
    "đen", "trắng", "be", "xám", "nâu", "xanh navy", "xanh rêu",
    "xanh dương", "hồng", "đỏ đô", "vàng", "kem", "tím", "xanh bơ",
]


def ensure_five_colors(colors: list[str], rng: random.Random) -> list[str]:
    """Đảm bảo mỗi sản phẩm có đúng 5 màu (giữ màu sẵn có + chọn ngẫu nhiên thêm nếu thiếu)."""
    res = list(dict.fromkeys(colors))
    if len(res) < 5:
        pool = [c for c in DEFAULT_COLOR_PALETTE if c not in res]
        res.extend(rng.sample(pool, min(5 - len(res), len(pool))))
    return res[:5]


def slugify_code(text: str) -> str:
    """Chuyển màu/size thành mã ASCII in hoa không dấu cho SKU."""
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    ascii_str = "".join(c for c in nfkd if not unicodedata.combining(c))
    cleaned = "".join(c if c.isalnum() else "" for c in ascii_str.upper())
    return cleaned[:8] or "STD"


def seed_database() -> None:
    random.seed(42)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    (ROOT_DIR / "data" / "raw").mkdir(parents=True, exist_ok=True)
    (ROOT_DIR / "data" / "processed").mkdir(parents=True, exist_ok=True)

    if DB_PATH.exists():
        DB_PATH.unlink()

    conn = sqlite3.connect(DB_PATH)
    try:
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        conn.executescript(schema_sql)

        catalog_rows = []
        cur = conn.cursor()

        for sku_prefix, name, aliases, base_price, colors, sizes in PRODUCTS_DATA:
            product_colors = ensure_five_colors(colors, random)
            cur.execute(
                """
                INSERT INTO products (sku_prefix, name, aliases, base_price)
                VALUES (?, ?, ?, ?)
                """,
                (sku_prefix, name, json.dumps(aliases, ensure_ascii=False), base_price),
            )
            product_id = cur.lastrowid

            for color in product_colors:
                for size in sizes:
                    sku = f"{sku_prefix}-{slugify_code(color)}-{slugify_code(size)}"
                    # Một số biến thể có tồn kho = 0 để mô phỏng hết hàng
                    stock_qty = 0 if random.random() < 0.08 else random.randint(3, 60)
                    cur.execute(
                        """
                        INSERT INTO product_variants (sku, product_id, color, size, stock_quantity)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (sku, product_id, color, size, stock_qty),
                    )
                    variant_id = cur.lastrowid
                    catalog_rows.append(
                        {
                            "product_id": product_id,
                            "variant_id": variant_id,
                            "sku_prefix": sku_prefix,
                            "sku": sku,
                            "name": name,
                            "aliases": json.dumps(aliases, ensure_ascii=False),
                            "color": color,
                            "size": size,
                            "base_price": base_price,
                            "stock_quantity": stock_qty,
                        }
                    )

        conn.commit()
    finally:
        conn.close()

    fieldnames = [
        "product_id",
        "variant_id",
        "sku_prefix",
        "sku",
        "name",
        "aliases",
        "color",
        "size",
        "base_price",
        "stock_quantity",
    ]
    for csv_path in CATALOG_CSV_PATHS:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(catalog_rows)

    print(f"Created SQLite DB: {DB_PATH}")
    print(f"Seeded {len(PRODUCTS_DATA)} products and {len(catalog_rows)} product variants.")
    for csv_path in CATALOG_CSV_PATHS:
        print(f"Exported catalog CSV: {csv_path}")


if __name__ == "__main__":
    seed_database()
