# TikTok Live Manager – Frontend

HTML/CSS/JS thuần, không cần cài đặt hay build.

```
cd frontend
python -m http.server 5500
```

Mở http://localhost:5500. Chế độ **Demo** tự sinh dữ liệu giả; chọn **Backend thật** ở tab Tài khoản khi đã có backend.

## Backend cần cung cấp

Backend phải bật CORS cho địa chỉ của frontend.

### `GET /api/live/status?username=<id>`

```json
{ "live": 1 }
```

`1` là đang live, `0` là không live.

### `GET /api/live/stream?username=<id>`

Server-Sent Events (`text/event-stream`), mỗi message là một sự kiện JSON:

```
data: {"type":"comment","ts":1765850000000,"user":{"id":"123","nickname":"An"},"text":"chốt A01 x2"}

data: {"type":"purchase","ts":1765850001000,"user":{"id":"123","nickname":"An"},"product_code":"A01","quantity":2,"buyer":{"name":"Nguyễn An","phone":"0900000000","address":"Hà Nội"}}

```

| Trường | Ghi chú |
| --- | --- |
| `type` | `comment`, `purchase`, `like`, `gift`, `join`; loại khác chỉ hiện trong luồng raw |
| `ts` | mili giây hoặc chuỗi ISO 8601 |
| `user.id` | dùng để gộp dữ liệu của một người vào cùng một đơn |
| `text` | nội dung comment |
| `category` | do backend gắn cho `comment`: `DON_HOAN_CHINH` (đơn đủ thông tin), `DON_THIEU` (đơn thiếu dữ liệu), `TIN_NHAN` (tin nhắn thường, gồm cả câu hỏi và huỷ đơn) |
| `nlp.order.items` | các dòng sản phẩm hiện có của đơn: `code`, `name`, `color`, `size`, `quantity`; mỗi mã + màu + size là một dòng |
| `product_code`, `quantity`, `buyer` | chỉ dùng cho `purchase`; trường nào thiếu thì đơn thành nháp |

## Quy tắc xử lý

- **Lượt mua** = sự kiện `purchase` + comment chốt đơn (`chốt A01`, `A01 x2`, `A01`). Câu hỏi như `A01 còn không?` không tính.
- **Tỉ lệ mua / comment** = lượt mua ÷ tổng số comment.
- Mỗi người mua có một đơn trong phiên, có thể gồm nhiều sản phẩm. Chốt lại cùng mã thì số lượng mới thay số cũ.
- Thông tin giao hàng đọc từ comment dạng `Tên: ..., SĐT: ..., ĐC: ...`.
- **Đơn hoàn thiện** có đủ sản phẩm trong danh mục, tên, SĐT hợp lệ và địa chỉ; còn lại là **đơn nháp**.

Danh mục sản phẩm và cấu hình lưu trong `localStorage`. Đơn hàng và thống kê mất khi tải lại trang.

Đơn hoàn thiện có nút **Xuất hóa đơn**: xem trước hóa đơn khổ 80 mm rồi in hoặc lưu PDF. Tên, địa chỉ, điện thoại cửa hàng nhập ở trang Tài khoản.

Tab **Luồng raw** được ẩn; mở trang với `?debug=1` để hiện lại khi cần kiểm thử hoặc nạp JSON thủ công.
