# SilverNeedle web

Giao diện Vite + React + shadcn-style + Motion. Chạy ở `127.0.0.1`; `/api` được chuyển tiếp tới API cục bộ (`apps/api`, mặc định cổng 8765).

## Lệnh

```sh
cd apps/web
npm ci
npm run typecheck
npm test
npm run build
npm run dev        # http://127.0.0.1:5173
```

## Các trang

Ảnh chụp từ lượt quét thật trên máy chạy API cục bộ, có SkillSpector 2.14.0. Nhãn và nội dung trong ảnh gắn với commit được quét lúc chụp.

| Đường dẫn | Trang | Có gì |
|---|---|---|
| `/` | Kiểm tra | Ô dán link, ba repo mẫu (nhãn lấy từ Thư viện), "Bạn nhận được gì". |
| `/runs/:id` | Đang kiểm tra | Tiêu đề theo bước đang chạy, dải nhãn khi đã có kết luận, các bước dọc thân kim, nhật ký "Agent đang làm gì". |
| `/runs/:id/result` | Kết quả | Dải nhãn, "Vì sao ra nhãn này" và "Chưa quét", danh sách skill, hướng dẫn chia tab, hỏi đáp. |
| `/library` | Thư viện | Lượt đã có kết luận, lọc theo nhãn. |

### Kiểm tra

![Trang Kiểm tra: ô dán link và ba repo mẫu có nhãn](evidence/01-kiem-tra.png)

### Đang kiểm tra

![Lượt đang viết hướng dẫn: đã có nhãn, nút Dừng và Xem kết quả](evidence/09-dang-chay-giua-chung.png)

![Lượt đã kiểm tra xong](evidence/04-dang-chay-xong.png)

### Kết quả

![Trang Kết quả của một repo nhãn Cần xem kỹ, lưu ý cùng câu được gộp](evidence/05-ket-qua.png)

Trên điện thoại (rộng 390px):

<img src="evidence/10-ket-qua-dien-thoai.png" alt="Trang Kết quả trên điện thoại, nhãn Chưa thấy vấn đề trong phần đã quét" width="375">

### Thư viện

![Thư viện với các nút lọc theo nhãn](evidence/06-thu-vien.png)

## Phạm vi

- Thư viện đọc các lượt đã có kết luận từ API cục bộ (`GET /api/runs`, chỉ đọc event log SQLite). Mỗi dòng mở được `/runs/:id/result`.
- UI luôn mở luồng với `after=0`; `Last-Event-ID` chỉ dùng khi nối lại, và UI bỏ qua `seq` đã có.
- Trạng thái lượt được đọc lại từ server sau khi tải lại trang (snapshot và replay từ `after=0`); trình duyệt không lưu riêng.
- Giao diện không đọc README của repo. README chỉ được đọc bởi skill `explain-repo` trong `.claude/`, không phải phần của app.
