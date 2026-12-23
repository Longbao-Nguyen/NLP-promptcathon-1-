# HƯỚNG DẪN TRIỂN KHAI MODULE 2: PIPELINE NLP & LẬP ĐƠN HÀNG

## 1. Mục tiêu & Kiến trúc tổng quan
Giai đoạn này xây dựng lõi xử lý ngôn ngữ tự nhiên (NLP) và logic quản lý vòng đời đơn hàng, hoạt động độc lập với nguồn thu thập comment (sau này chỉ cần nối đầu ra của công cụ crawl realtime vào hàm `process_comment()`).

### Luồng xử lý cho mỗi comment đầu vào:
`Raw Comment` $\rightarrow$ **1. Tiền xử lý & POS** $\rightarrow$ **2. Phân loại Ý định (Intent)** $\rightarrow$ **3. Trích xuất Thực thể (NER)** $\rightarrow$ **4. Ghép thuộc tính & Khớp Catalog** $\rightarrow$ **5. Cập nhật Vòng đời Đơn (DB)** $\rightarrow$ `JSON Output`

---

## 2. Cấu trúc thư mục đề xuất
```text
nlp_pipeline/
├── models/                  # Lưu file mô hình đã huấn luyện (.pkl, .crfsuite)
├── src/
│   ├── preprocess.py        # Chuẩn hóa Unicode, teencode, tách từ, POS tag
│   ├── train_intent.py      # Huấn luyện & đánh giá TF-IDF + Logistic Regression
│   ├── train_ner.py         # Huấn luyện & đánh giá CRF (có/không dùng POS tag)
│   ├── entity_matcher.py    # Regex (SDT, MA) + ghép thuộc tính + RapidFuzz
│   ├── order_manager.py     # Logic State Machine cập nhật Database
│   └── pipeline.py          # Ghép trọn luồng: hàm process_comment()
└── evaluate_e2e.py          # Chạy giả lập tập val/demo và xuất báo cáo đánh giá
```

---

## 3. Chi tiết triển khai từng bước

### Bước 1: Tiền xử lý & Tách từ (`src/preprocess.py`)
* **Chuẩn hóa:** Dùng `unicodedata.normalize("NFC", text)`. Lưu ý giữ nguyên `raw_text` gốc để tính chỉ số ký tự `start`/`end`.
* **Xử lý teencode:** Đọc `teencode_dict.json` (từ Module 1) để ánh xạ các từ viết tắt phổ biến (`sz` $\rightarrow$ `size`, `ko` $\rightarrow$ `không`, `q7` $\rightarrow$ `quận 7`, `e` $\rightarrow$ `em`).
* **Tách từ & POS tag:** Sử dụng `underthesea.pos_tag(text)` để trả về danh sách cặp `(token, pos_tag)`.

### Bước 2: Phân loại Ý định (`src/train_intent.py`)
* **Đặc trưng:** `TfidfVectorizer(ngram_range=(1, 2), min_df=2)` trên văn bản đã chuẩn hóa.
* **Mô hình:** `LogisticRegression(class_weight="balanced", max_iter=1000)` (hoặc `LinearSVC`).
* **Đánh giá trên `val.json`:** Xuất `classification_report` (tập trung vào **Macro-F1** cho 5 nhãn: `DAT_HANG`, `SUA_DON`, `HUY_DON`, `HOI_THONG_TIN`, `KHAC`).
* **Lưu mô hình:** Lưu `vectorizer` và `classifier` bằng `joblib` vào `models/intent_model.pkl`.

### Bước 3: Trích xuất Thực thể NER (`src/train_ner.py`)
Kết hợp **Regex** cho thực thể có định dạng cố định và **CRF (`sklearn-crfsuite`)** cho thực thể ngữ cảnh.

1. **Regex (chạy trước hoặc hậu kiểm):**
   * `SDT`: `r"\b(0[3|5|7|8|9])[0-9]{8}\b"`
   * `MA`: Khớp theo định dạng mã SKU trong `catalog.csv` (VD: `r"\b[A-Z]{2}\d{2}\b"`).
2. **Đặc trưng cho CRF (tại mỗi token vị trí `i`):**
   * Cơ bản: `word.lower()`, `word.isdigit()`, `word.isupper()`, từ đứng trước (`i-1`), từ đứng sau (`i+1`), vị trí đầu/cuối câu (`BOS`, `EOS`).
   * **Cờ bật/tắt POS tag (`use_pos=True/False`):** Khi `use_pos=True`, thêm đặc trưng `pos_tag` của từ hiện tại, từ trước và từ sau.
3. **So sánh bắt buộc:**
   * Huấn luyện 2 phiên bản: `crf_no_pos.pkl` (`use_pos=False`) và `crf_with_pos.pkl` (`use_pos=True`).
   * Dùng thư viện `seqeval` để tính **Entity-level F1** trên tập `val.json` và ghi lại bảng so sánh cho báo cáo.

### Bước 4: Ghép thuộc tính & Khớp Catalog (`src/entity_matcher.py`)
* **Ghép thuộc tính thành danh sách `items` (Heuristic theo thứ tự xuất hiện):**
  * Duyệt danh sách thực thể theo thứ tự từ trái sang phải.
  * Khi gặp `SP` (hoặc `MA`), tạo một item mới.
  * Nếu ngay trước `SP` có `SL` chưa được gán, gán `SL` đó cho item này (mặc định `so_luong = 1`).
  * Các thực thể `MAU`, `SIZE` xuất hiện sau `SP` (và trước `SP` tiếp theo) được gán vào item hiện tại.
* **Khớp danh mục hàng (Database):**
  * Dùng `rapidfuzz.process.extractOne` để so khớp `product_name_raw` với cột `name` và `aliases` trong bảng `products` (đặt ngưỡng `score >= 80`).
  * Sau khi có `product_id`, truy vấn bảng `product_variants` theo `color` và `size` để lấy `variant_id` và `sku` (nếu không khớp được đúng 1 biến thể thì để `ma = null`).

### Bước 5: Quản lý Vòng đời Đơn hàng (`src/order_manager.py`)
Viết hàm cập nhật trực tiếp vào các bảng `comments`, `orders`, `order_items`, `order_logs` theo `user_id`:
* **Nếu Intent là `HOI_THONG_TIN` hoặc `KHAC`:** Chỉ lưu vào bảng `comments`, không tạo/sửa đơn.
* **Nếu Intent là `DAT_HANG`:**
  * Kiểm tra xem `user_id` có đơn nào đang ở trạng thái `MISSING_INFO` hay không.
  * Nếu chưa có: Tạo bản ghi mới trong `orders` và `order_items`, ghi log `CREATE`.
  * Nếu đã có: Bổ sung các trường còn thiếu (`phone`, `address`, hoặc thêm `order_items` mới), ghi log `UPDATE_INFO`.
* **Nếu Intent là `SUA_DON`:**
  * Tìm đơn gần nhất chưa `CANCELLED`/`CONFIRMED` của `user_id`. Cập nhật lại `color`, `size` hoặc `quantity` cho món hàng tương ứng, ghi log `MODIFY_ITEM`.
* **Nếu Intent là `HUY_DON`:**
  * Đổi trạng thái đơn gần nhất thành `CANCELLED`, ghi log `CANCEL`.
* **Kiểm tra trạng thái đơn & Gợi ý hỏi lại:**
  * Kiểm tra các trường bắt buộc (`phone`, `address`, và `mau`/`size` của từng item).
  * Nếu đủ: đặt `status = 'DRAFT'`, `thieu = []`.
  * Nếu thiếu: đặt `status = 'MISSING_INFO'`, liệt kê vào mảng `thieu` và sinh câu hỏi gợi ý theo template.

---

## 4. Kịch bản Kiểm thử End-to-End (`evaluate_e2e.py`)

Trước khi ghép giao diện web (Module 3) hoặc crawler Facebook, chạy kiểm thử toàn bộ pipeline qua 2 bài test:

1. **Đánh giá mô hình trên `val.json`:**
   * In Macro-F1 của mô hình phân loại Intent.
   * In bảng so sánh Entity-level F1 của CRF khi **không dùng POS** vs **có dùng POS**.
   * In ra 5–10 ví dụ dự đoán sai tiêu biểu để phân tích lỗi.
2. **Mô phỏng luồng livestream từ `comments_demo.csv` (hoặc `val.json` sắp xếp theo thời gian):**
   * Đọc từng dòng và gọi `pipeline.process_comment(row)`.
   * Kiểm tra dữ liệu thực tế sinh ra trong các bảng `orders`, `order_items`, `order_logs` xem vòng đời đơn hàng (đặt $\rightarrow$ bổ sung SĐT $\rightarrow$ đổi size $\rightarrow$ hủy) có cập nhật chính xác theo `user_id` hay không.

---

## 5. Danh sách thư viện cài đặt (`requirements.txt`)
```text
underthesea
scikit-learn
sklearn-crfsuite
seqeval
rapidfuzz
pandas
joblib
```