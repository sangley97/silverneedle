# SilverNeedle web (P3, giao diện với sự kiện giả)

Giao diện Vite + React + shadcn-style + Motion. Chạy ở `127.0.0.1` và chỉ dùng sự kiện giả trong trình duyệt.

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
- Trạng thái lượt không giữ sau khi tải lại trang (chỉ trong bộ nhớ của phiên).
- Chưa có: đọc README thật.
