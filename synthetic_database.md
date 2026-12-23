# HƯỚNG DẪN AGENT: THIẾT KẾ DATABASE & SINH DỮ LIỆU COMMENT LIVESTREAM

## 1. Bối cảnh & Mục tiêu
Bạn là kỹ sư dữ liệu phụ trách **Module 1** cho hệ thống tự động chốt đơn livestream Facebook tiếng Việt. Nhiệm vụ của bạn gồm 2 phần:
1. Thiết kế cấu trúc Database (SQLite/PostgreSQL) quản lý danh mục sản phẩm, luồng comment và vòng đời đơn hàng.
2. Xây dựng pipeline Python tải dữ liệu nền (teencode, văn phong mạng xã hội) và sinh bộ dữ liệu comment livestream synthetic đã gán nhãn chuẩn **Intent + NER (BIO & JSON offset)** để phục vụ huấn luyện mô hình ở Module 2.

---

## 2. Phần 1: Thiết kế Database & Dữ liệu sản phẩm mẫu

Tạo file `schema.sql` và script `seed_catalog.py` sinh tối thiểu **30 sản phẩm thời trang/phụ kiện** (có nhiều biến thể màu sắc, kích cỡ, giá và tồn kho) kèm xuất ra file `catalog.csv`.

### Cấu trúc bảng bắt buộc:
1. **`products`** (Danh mục sản phẩm gốc)
   - `product_id` (PK)
   - `sku_prefix` (VD: `AT`, `QJ`)
   - `name` (VD: `áo thun`, `quần jean`)
   - `aliases` (JSON/TEXT chứa tên gọi tắt hay dùng trên live: `["áo phông", "thun", "ao thun"]`)
   - `base_price`
2. **`product_variants`** (Biến thể thực tế để khớp đơn)
   - `variant_id` (PK)
   - `sku` (UNIQUE, VD: `AT01-DEN-M`)
   - `product_id` (FK)
   - `color` (VD: `đen`, `trắng`, `be`)
   - `size` (VD: `S`, `M`, `L`, `XL`, `29`, `30`)
   - `stock_quantity`
3. **`comments`** (Lưu luồng comment mô phỏng livestream)
   - `comment_id` (PK)
   - `user_id` (VARCHAR)
   - `created_at` (TIMESTAMP)
   - `raw_text` (TEXT)
   - `intent` (VARCHAR)
   - `extracted_json` (JSONB/TEXT)
4. **`orders`** (Quản lý vòng đời đơn hàng theo `user_id`)
   - `order_id` (PK)
   - `user_id` (VARCHAR)
   - `phone` (VARCHAR, nullable)
   - `address` (TEXT, nullable)
   - `status` (ENUM: `MISSING_INFO`, `DRAFT`, `CONFIRMED`, `CANCELLED`)
   - `missing_fields` (JSON)
   - `updated_at` (TIMESTAMP)
5. **`order_items`** (Chi tiết từng món trong đơn)
   - `item_id` (PK)
   - `order_id` (FK)
   - `variant_id` (FK, nullable nếu chưa khớp được mã)
   - `product_name_raw`
   - `color`
   - `size`
   - `quantity` (DEFAULT 1)
6. **`order_logs`** (Lịch sử cập nhật vòng đời đơn)
   - `log_id` (PK)
   - `order_id` (FK)
   - `comment_id` (FK)
   - `action` (`CREATE`, `UPDATE_INFO`, `MODIFY_ITEM`, `CANCEL`)
   - `created_at`

---

## 3. Phần 2: Thu thập chất liệu văn phong từ Dataset Public

Viết script `fetch_reference_data.py` tải dữ liệu từ Hugging Face / GitHub về thư mục `data/raw/` để làm nguồn tham khảo:
1. **ViLexNorm (`uit-nlp/ViLexNorm`)**: Trích xuất thành file từ điển `teencode_dict.json` (VD: `ko` -> `không`, `sz` -> `size`, `dc` -> `được`, `e` -> `em`, `c` -> `chị`, `q7` -> `Quận 7`).
2. **Dữ liệu bình luận TMĐT/MXH** (chọn 1 nguồn có sẵn trên Hugging Face như `aivivn 2019`, `UIT-ViSFD` hoặc `vietnamese-shopee-reviews`): Lọc lấy khoảng 100–150 câu tự nhiên mang tính hỏi đáp (`HOI_THONG_TIN`) hoặc bình luận ngoài lề (`KHAC`) để trộn vào tập dữ liệu.

---

## 4. Phần 3: Quy tắc sinh dữ liệu Synthetic

Viết script `generate_synthetic.py` sinh tối thiểu **600–1.000 comment** bám sát danh sách sản phẩm trong `catalog.csv`.

### 4.1. Bộ nhãn bắt buộc
* **Intent (5 nhãn):** `DAT_HANG`, `SUA_DON`, `HUY_DON`, `HOI_THONG_TIN`, `KHAC`.
* **Entities (7 nhãn):** `SP` (tên sản phẩm), `MA` (mã SP), `MAU` (màu sắc), `SIZE` (kích cỡ), `SL` (số lượng), `SDT` (số điện thoại giả lập dạng `09xxxxxxxx`), `DIA_CHI` (địa chỉ giao hàng).

### 4.2. Quy tắc gắn thẻ Inline (BẮT BUỘC)
**Tuyệt đối không** để LLM tự tính toán chỉ số `start`/`end` hay tự xuất định dạng BIO. Yêu cầu LLM chỉ sinh chuỗi văn bản có bọc thẻ XML inline như sau:

```text
c ơi lấy e <SL>2</SL> <SP>áo thun</SP> <MAU>đen</MAU> sz <SIZE>M</SIZE> vs <SL>1</SL> <SP>quần jean</SP> <SIZE>L</SIZE>, ship <DIA_CHI>q7</DIA_CHI> nha <SDT>0901234567</SDT>
```

### 4.3. Phân bổ kịch bản & Vòng đời đơn (Session-based)
Không sinh toàn bộ câu rời rạc. Hãy chia dữ liệu theo tỷ lệ:
* **45% - Luồng vòng đời đơn (Multi-turn theo cùng `user_id`):** Sinh theo cụm 2–4 comment liên tiếp cách nhau vài chục giây của cùng 1 khách:
  * Comment 1 (`DAT_HANG`): Đặt hàng nhưng thiếu SĐT hoặc thiếu màu/size.
  * Comment 2 (`DAT_HANG` hoặc `SUA_DON`): Bổ sung SĐT + địa chỉ, hoặc đổi size/màu (`"đổi sang size L nha"`, `"không lấy áo đen nữa, lấy trắng"`).
  * Comment 3 (`HUY_DON` - tỷ lệ khoảng 10%): Hủy đơn (`"cho e hủy đơn nãy nha shop"`).
* **35% - Comment đặt hàng đơn lẻ (`DAT_HANG`):** Đủ thông tin hoặc thiếu 1–2 trường, đảo lộn ngẫu nhiên thứ tự các thành phần (SĐT đứng đầu câu, địa chỉ đứng giữa, size đứng cuối...).
* **20% - Comment nhiễu (`HOI_THONG_TIN`, `KHAC`):** Hỏi giá, hỏi tồn kho (`"áo này còn size M không"`), khen shop, chào hỏi.

### 4.4. Các ca khó bắt buộc phải phủ (tối thiểu 25% tổng số mẫu)
1. **Không dấu & viết tắt:** `"ao den m 2 cai 0912345678 q1"`.
2. **Phủ định / Sửa thuộc tính:** `"bỏ áo đen lấy trắng nha shop"`, `"không lấy size M đổi L"`.
3. **Nhiều sản phẩm trong 1 comment:** `"1 áo thun đen M 2 quần jean L"`.
4. **Số dễ nhầm giữa `SL` và `SIZE`:** `"lấy 2 cái quần size 29"`, `"chốt 3 đôi giày 42"`.
5. **Câu hỏi chứa từ khóa sản phẩm nhưng chưa chốt:** `"váy đỏ size S giá bao nhiêu vậy c"`.

---

## 5. Phần 4: Script hậu xử lý & Kiểm định (Post-processing)

Viết script `build_dataset.py` thực hiện các bước sau trên dữ liệu inline-tagged vừa sinh:
1. **Chuẩn hóa Unicode NFC** cho toàn bộ chuỗi văn bản.
2. **Bóc thẻ XML tự động:** Tách ra `raw_text` sạch (không còn thẻ), tính chính xác vị trí ký tự `start` và `end` (đếm từ 0, không bao gồm `end`) cho từng thực thể.
3. **Xuất định dạng BIO:** Tách token (bằng `underthesea` hoặc `pyvi`/whitespace) và map nhãn `B-<NHAN>`, `I-<NHAN>`, `O` khớp hoàn toàn với span `start`/`end`.
4. **Kiểm tra lỗi tự động (Unit test):**
   - Báo lỗi và loại bỏ nếu có thẻ XML mở không đóng, thẻ lồng nhau hoặc nhãn nằm ngoài bộ 7 nhãn quy định.
   - Kiểm tra lại: `raw_text[start:end] == entity["text"]` phải đúng 100%.
5. **Xuất file đầu ra chuẩn:**
   - `data/processed/train.json` & `data/processed/val.json` (chia theo `user_id` để tránh data leakage giữa các comment cùng 1 phiên).
   - `data/processed/train_bio.txt` (dùng trực tiếp cho huấn luyện CRF / PhoBERT).
   - `data/processed/comments_demo.csv` (gồm cột `comment_id, user_id, timestamp, content` sắp xếp theo thời gian để Module 2 & 3 phát lại giả lập livestream).

---

## 6. Thứ tự thực thi yêu cầu Agent
1. Tạo cấu trúc thư mục dự án (`database/`, `data/raw/`, `data/processed/`, `scripts/`).
2. Viết và chạy `schema.sql` + `seed_catalog.py` để tạo database mẫu và `catalog.csv`.
3. Viết `fetch_reference_data.py` để lấy từ điển teencode từ ViLexNorm.
4. Viết và chạy `generate_synthetic.py` + `build_dataset.py`, sau đó in ra bảng thống kê phân bố số lượng nhãn Intent, số lượng Entity và tỷ lệ các ca khó để kiểm tra.