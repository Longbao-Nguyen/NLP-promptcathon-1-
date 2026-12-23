#!/usr/bin/env python3
"""
Test hồi quy: phân loại 3 nhóm, nhận mã sản phẩm và khớp tên gần đúng.
Chạy: python -m unittest discover -s nlp_pipeline/tests
Dùng bản sao tạm của database, không ghi vào livestream.db.
"""

import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "nlp_pipeline" / "src"))

from entity_matcher import CatalogMatcher, group_entities_to_items
from order_manager import OrderManager, classify_comment
from pipeline import LivestreamPipeline


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db = Path(cls.tmp.name) / "test.db"
        shutil.copy2(ROOT / "database" / "livestream.db", cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        conn = sqlite3.connect(self.db)
        conn.executescript("DELETE FROM order_logs; DELETE FROM order_items; DELETE FROM orders; DELETE FROM comments;")
        conn.close()
        self.matcher = CatalogMatcher(self.db)
        self.orders = OrderManager(self.db, self.matcher)

    def send(self, intent, *ents, user="u"):
        """Gửi comment với nhãn cho sẵn, để kiểm tra riêng phần xử lý đơn."""
        text, entities = "", []
        for label, value in ents:
            entities.append({"label": label, "text": value, "start": len(text), "end": len(text) + len(value)})
            text += value + " "
        parsed = group_entities_to_items(entities)
        parsed["items"] = [self.matcher.match_item(it) for it in parsed["items"]]
        res = self.orders.apply(user, text, intent, entities, parsed)
        return classify_comment(res), res["thieu"]

    def items(self):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute("SELECT product_name_raw, color, size, variant_id FROM order_items ORDER BY item_id").fetchall()
        finally:
            conn.close()


CONTACT = (("SDT", "0912345678"), ("DIA_CHI", "Hà Nội"))


class PhanLoai(Base):
    def test_don_hoan_chinh(self):
        self.assertEqual(self.send("DAT_HANG", ("MA", "A01"), ("MAU", "đen"), ("SIZE", "M"), *CONTACT), ("DON_HOAN_CHINH", []))

    def test_don_thieu_roi_bo_sung(self):
        self.assertEqual(self.send("DAT_HANG", ("MA", "A01"), ("MAU", "đen"), ("SIZE", "M")), ("DON_THIEU", ["phone", "address"]))
        self.assertEqual(self.send("DAT_HANG", *CONTACT), ("DON_HOAN_CHINH", []))

    def test_tin_nhan(self):
        for intent in ("KHAC", "HOI_THONG_TIN", "SUA_DON", "HUY_DON", "DAT_HANG"):
            self.assertEqual(self.send(intent)[0], "TIN_NHAN", intent)

    def test_huy_don(self):
        self.send("DAT_HANG", ("MA", "A01"))
        self.assertEqual(self.send("HUY_DON")[0], "TIN_NHAN")

    def test_chi_co_lien_he_la_don_thieu(self):
        self.assertEqual(self.send("DAT_HANG", *CONTACT), ("DON_THIEU", ["san_pham"]))

    def test_mau_sai_khong_thanh_don_hoan_chinh(self):
        kind, missing = self.send("DAT_HANG", ("MA", "A01"), ("MAU", "bảy màu"), ("SIZE", "M"), ("SDT", "0912345678"))
        self.assertEqual(kind, "DON_THIEU")
        self.assertTrue(any("bảy màu" in m for m in missing))
        self.assertEqual(self.send("DAT_HANG", ("DIA_CHI", "Hà Nội")), ("DON_THIEU", ["mau"]))
        self.assertEqual(self.send("DAT_HANG", ("MAU", "đen")), ("DON_HOAN_CHINH", []))
        self.assertIsNotNone(self.items()[0][3])

    def test_san_pham_ngoai_danh_muc(self):
        self.assertEqual(self.send("DAT_HANG", ("SP", "boot cổ thấp"), ("MAU", "đen"), ("SIZE", "37"), *CONTACT)[0], "DON_THIEU")

    def test_sdt_khong_hop_le(self):
        self.assertEqual(self.send("DAT_HANG", ("MA", "A01"), ("MAU", "đen"), ("SIZE", "M"), ("SDT", "0912"), ("DIA_CHI", "Hà Nội")), ("DON_THIEU", ["phone"]))

    def test_hang_mot_co_khong_hoi_size(self):
        self.assertEqual(self.send("DAT_HANG", ("MA", "TX02"), ("MAU", self.matcher.match_item({"sku_prefix": "TX02"})["available_colors"][0]), *CONTACT), ("DON_HOAN_CHINH", []))

    def test_mon_moi_khong_dien_nham_mon_cu(self):
        self.send("DAT_HANG", ("MA", "A01"))
        self.send("DAT_HANG", ("MA", "QJ02"), ("MAU", "đen"), ("SIZE", "29"))
        self.assertEqual([r[1:3] for r in self.items()], [(None, None), ("đen", "29")])


class KhopSanPham(Base):
    def test_khong_khop_nham(self):
        for name in ("boot cổ thấp", "áo gile len", "thắt lưng", "áo phao", "quần ống loe", "tất cổ ngắn", "đầm sơ mi", "quần lửng"):
            self.assertIsNone(self.matcher.match_item({"product_name_raw": name})["product_id"], name)

    def test_van_khop_ten_gan_dung(self):
        for name, code in (("áo khoác dù", "A04"), ("ao khoac du", "A04"), ("aó hoodie", "AT10"), ("quần legging", "QT04"), ("ao croptopp", "AT06")):
            self.assertEqual(self.matcher.match_item({"product_name_raw": name})["sku_prefix"], code, name)


    def test_ten_chuan_khop_lai_dung_ma(self):
        for code, prod in self.matcher.sku_prefix_map.items():
            self.assertEqual(self.matcher.match_item({"product_name_raw": prod["name"]})["sku_prefix"], code)


class NhanMa(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pipe = LivestreamPipeline(db_path=cls.db)

    def test_moi_ma_trong_danh_muc(self):
        for code in sorted(self.matcher.valid_sku_prefixes):
            for tpl in ("chốt {} x2", "{}", "lấy {} đen size M", "chốt {} nha"):
                for shown in (code, code.lower()):
                    ents = self.pipe.predict_entities(tpl.format(shown))
                    items = [self.matcher.match_item(i) for i in group_entities_to_items(ents)["items"]]
                    self.assertEqual([i["sku_prefix"] for i in items], [code], tpl.format(shown))

    def test_dia_chi_khong_thanh_ma(self):
        self.assertNotIn("MA", [e["label"] for e in self.pipe.predict_entities("ship Q12 nha shop")])


class SoLuong(NhanMa):
    test_moi_ma_trong_danh_muc = None
    test_dia_chi_khong_thanh_ma = None

    def parse(self, text):
        return group_entities_to_items(self.pipe.predict_entities(text), text)["items"]

    def comment(self, text):
        entities = self.pipe.predict_entities(text)
        res = self.orders.apply("u", text, "DAT_HANG", entities, {"phone": None, "address": None, "items": self.parse(text)})
        return classify_comment(res), res["thieu"]

    def test_x2(self):
        for text in (
            "chốt A01 x2", "chốt AT01 x2", "chốt A01 x 2", "chốt A01 X2", "chốt Q03 X2", "chốt a01x2", "chốt AT01x2 đen M",
            "chốt A01 đen size M x2", "chốt AT01 đen XL x2", "chốt GI01 trắng 39 x2", "chốt x2 A01 đen M",
            "chốt A01 đen M sl 2", "chốt A01 đen M số lượng: 2", "chốt áo hoodie đen size M x2", "lấy 2 A01 đen M",
            "chốt A01 đen size M x2, 0912345678, 12 Lê Lợi Đà Nẵng",
        ):
            self.assertEqual([i["so_luong"] for i in self.parse(text)], [2], text)

    def test_nhieu_mon(self):
        for text in ("chốt A01 đen M x2, Q01 đen L x3", "chốt x2 A01 đen M, x3 Q01 đen L"):
            self.assertEqual([(i["sku_prefix"], i["so_luong"]) for i in self.parse(text)], [("A01", 2), ("Q01", 3)], text)

    def test_khong_phai_so_luong(self):
        for text in ("chốt A01 đen 2XL", "chốt A01 x199k", "chốt A01 đen M", "chốt A01 đen M 0912345678"):
            self.assertEqual([i["so_luong"] for i in self.parse(text)], [1], text)

    def test_luu_vao_don(self):
        def qty():
            conn = sqlite3.connect(self.db)
            try:
                return [r[0] for r in conn.execute("SELECT quantity FROM order_items ORDER BY item_id")]
            finally:
                conn.close()

        self.send("DAT_HANG", ("MA", "A01"))
        self.send("DAT_HANG", ("MAU", "đen"), ("SIZE", "M"), ("SL", "2"))
        self.assertEqual(qty(), [2])
        self.send("DAT_HANG", *CONTACT)
        self.assertEqual(qty(), [2])
        self.assertEqual(self.comment("x3"), ("DON_HOAN_CHINH", []))
        self.assertEqual(qty(), [3])

    def test_chi_co_so_luong_khi_chua_co_don(self):
        self.assertEqual(self.comment("x2")[0], "TIN_NHAN")

    def test_so_luong_dinh_vao_mau(self):
        ents = [(e["label"], e["text"]) for e in self.pipe.predict_entities("đen x4 nha")]
        self.assertEqual(ents, [("MAU", "đen"), ("SL", "4")])


class NhieuMau(SoLuong):
    """Mỗi màu của một sản phẩm là một dòng riêng, tính trên cả pipeline thật."""

    test_x2 = test_nhieu_mon = test_khong_phai_so_luong = test_luu_vao_don = None
    test_chi_co_so_luong_khi_chua_co_don = test_so_luong_dinh_vao_mau = None

    def lines(self, *msgs):
        """msgs: (intent, câu). Trả về các dòng của đơn cuối: mã, màu, size, số lượng."""
        for intent, text in msgs:
            entities = self.pipe.predict_entities(text)
            parsed = group_entities_to_items(entities, text)
            parsed["items"] = [self.matcher.match_item(i) for i in parsed["items"]]
            res = self.orders.apply("u", text, intent, entities, parsed)
        self.last = res
        return [(i["code"], i["color"], i["size"], i["quantity"]) for i in self.orders.get_items(res["order_id"])]

    def test_vi_du(self):
        got = self.lines(
            ("DAT_HANG", "chốt A02 trắng size L x3"),
            ("DAT_HANG", "chốt A01 đen size M x2"),
            ("DAT_HANG", "sdt 0987654321 giao về 5 Trần Phú Hà Nội nha"),
            ("DAT_HANG", "chốt A01 trắng size M x2"),
        )
        self.assertEqual(got, [("A02", "trắng", "L", 3), ("A01", "đen", "M", 2), ("A01", "trắng", "M", 2)])
        self.assertEqual(classify_comment(self.last), "DON_HOAN_CHINH")

    def test_nhieu_mau_mot_cau(self):
        self.assertEqual(self.lines(("DAT_HANG", "chốt A01 đen x2, trắng x3 size M")), [("A01", "đen", "M", 2), ("A01", "trắng", "M", 3)])

    def test_mau_mo_hinh_bo_sot(self):
        for text, want in (
            ("A01 tím x2", ["tím"]), ("thêm màu tím x2", ["tím"]), ("chốt AT01 đen x2 trắng x1 size L", ["đen", "trắng"]),
            ("chốt A01 đen, trắng size M", ["đen", "trắng"]), ("chốt TX02 kem", ["kem"]),
        ):
            self.assertEqual([i["mau"] for i in self.parse(text)], want, text)
        for text in ("mặt hàng kem chống nắng có không shop", "be ơi ship Cam Ranh nha"):
            self.assertNotIn("MAU", [e["label"] for e in self.pipe.predict_entities(text)], text)

    def test_doi_y_khong_tach_dong(self):
        ents = [("MA", "A01"), ("MAU", "đen"), ("MAU", "trắng")]
        text = "A01 đen à không trắng đi"
        entities = [{"label": l, "text": t, "start": text.index(t), "end": text.index(t) + len(t)} for l, t in ents]
        self.assertEqual([i["mau"] for i in group_entities_to_items(entities, text)["items"]], ["trắng"])

    def test_bo_sung_mau_thi_dien_vao_dong_cu(self):
        self.assertEqual(self.lines(("DAT_HANG", "chốt A01 x2"), ("DAT_HANG", "chốt A01 đen size M")), [("A01", "đen", "M", 2)])

    def test_nhac_lai_khong_nhan_doi(self):
        self.assertEqual(self.lines(*[("DAT_HANG", "chốt A01 đen size M x2")] * 3), [("A01", "đen", "M", 2)])

    def test_khac_size_la_dong_rieng(self):
        self.assertEqual(self.lines(("DAT_HANG", "chốt A01 đen size M"), ("DAT_HANG", "chốt A01 đen size L x2")), [("A01", "đen", "M", 1), ("A01", "đen", "L", 2)])

    def test_them_mau_khong_neu_ma(self):
        self.assertEqual(self.lines(("DAT_HANG", "chốt A01 đen size M"), ("SUA_DON", "thêm màu trắng size M x2")), [("A01", "đen", "M", 1), ("A01", "trắng", "M", 2)])

    def test_doi_mau_van_la_sua(self):
        self.assertEqual(self.lines(("DAT_HANG", "chốt A01 đen size M x2"), ("SUA_DON", "đổi sang màu trắng nha")), [("A01", "trắng", "M", 2)])

    def test_don_cu_khong_nhan_them_mon(self):
        self.send("DAT_HANG", ("MA", "A01"), ("MAU", "đen"), ("SIZE", "M"), *CONTACT)
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE orders SET updated_at = '2020-01-01T08:00:00'")
        conn.commit()
        conn.close()
        self.assertEqual(self.lines(("DAT_HANG", "chốt Q01 đen size M")), [("Q01", "đen", "M", 1)])


class DiaChi(NhieuMau):
    """Số nhà không bị cắt khỏi địa chỉ, và số lượng/size không bị nhập vào địa chỉ."""

    test_vi_du = test_nhieu_mau_mot_cau = test_mau_mo_hinh_bo_sot = test_doi_y_khong_tach_dong = None
    test_bo_sung_mau_thi_dien_vao_dong_cu = test_nhac_lai_khong_nhan_doi = test_khac_size_la_dong_rieng = None
    test_them_mau_khong_neu_ma = test_doi_mau_van_la_sua = test_don_cu_khong_nhan_them_mon = None

    def address(self, text):
        return group_entities_to_items(self.pipe.predict_entities(text), text)["address"]

    def test_giu_so_nha(self):
        for text, want in (
            ("chốt A01 đen size M, 0912345679, 3 Lê Lợi Huế", "3 Lê Lợi Huế"),
            ("chốt A01 đen size M x2, 0912345678, 12 Lê Lợi Đà Nẵng", "12 Lê Lợi Đà Nẵng"),
            ("giao 12A Lý Thường Kiệt Huế, sdt 0912345678", "12A Lý Thường Kiệt Huế"),
            ("địa chỉ 123 Lê Lợi, phường 4, Đà Lạt", "123 Lê Lợi, phường 4, Đà Lạt"),
            ("lấy 2 A01 đen M ship 15 ngõ 3 Cầu Giấy", "15 ngõ 3 Cầu Giấy"),
            ("ship 45/12 Nguyễn Trãi Q5 nha", "45/12 Nguyễn Trãi Q5"),
            ("A01 x2 đen M, hẻm 27 Lý Thường Kiệt Rạch Giá", "hẻm 27 Lý Thường Kiệt Rạch Giá"),
            ("A01 đen M 0912345678, 250 Trần Phú, phường 4, Đà Lạt", "250 Trần Phú, phường 4, Đà Lạt"),
        ):
            self.assertEqual(self.address(text), want, text)

    def test_khong_nhap_so_luong_vao_dia_chi(self):
        for text in ("A01 đen M 2 Hà Nội", "chốt A01 đen M 2 Biên Hòa Đồng Nai"):
            self.assertEqual([i["so_luong"] for i in self.parse(text)], [2], text)
            self.assertNotIn("2", self.address(text) or "", text)
        for text in ("gửi 2 Áo Thun đen", "gửi 2 áo thun đen size M", "về 2 A01 đen M"):
            self.assertIsNone(self.address(text), text)


if __name__ == "__main__":
    unittest.main()
