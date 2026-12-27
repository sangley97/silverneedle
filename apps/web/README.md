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

- Dữ liệu trên mọi màn hình là giả, có dòng "Dữ liệu giả" ở đầu trang.
- `src/fake/` thay cho API theo `docs/events-api.md` (PR 4) cho đến khi API thật vào main. Không đọc code của PR 4; chỉ bám hợp đồng sự kiện trong `src/domain/types.ts`.
- UI luôn mở luồng với `after=0`; `Last-Event-ID` chỉ dùng khi nối lại, và UI bỏ qua `seq` đã có.
- Trạng thái lượt không giữ sau khi tải lại trang (chỉ trong bộ nhớ của phiên).
- Chưa có: hỏi đáp với mô hình, lưu thư viện thật, đọc README thật.
