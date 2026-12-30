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

## Phạm vi

- Thư viện đọc các lượt đã có kết luận từ API cục bộ (`GET /api/runs`, chỉ đọc event log SQLite). Mỗi dòng mở được `/runs/:id/result`.
- UI luôn mở luồng với `after=0`; `Last-Event-ID` chỉ dùng khi nối lại, và UI bỏ qua `seq` đã có.
- Trạng thái lượt được đọc lại từ server sau khi tải lại trang (snapshot và replay từ `after=0`); trình duyệt không lưu riêng.
- Giao diện không đọc README của repo. README chỉ được đọc bởi skill `explain-repo` trong `.claude/`, không phải phần của app.
