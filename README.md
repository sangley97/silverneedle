# SilverNeedle

Test the skill before you trust it: explains a skill, plugin or repository and checks it for security risks before you install it.

Status: in development.

Hướng dẫn cho người mới (dùng làm gì, đọc nhãn thế nào, còn thiếu gì): [docs/huong-dan-nguoi-moi.md](docs/huong-dan-nguoi-moi.md).

## Chạy trên Windows

1. Cài Python 3.12, Node.js (LTS) và git; nếu thiếu, file sẽ báo rõ thiếu gì.
2. Nhấp đúp `start-windows.cmd` ở thư mục gốc. Lần đầu tự tạo `.venv`, cài gói, cài SkillSpector 2.14.0 vào `.skillspector`, tải Gitleaks 8.30.1 vào `.gitleaks` và OSV-Scanner 2.8.1 vào `.osv-scanner` (cả hai kiểm SHA-256) (mất vài phút). Những lần sau chỉ cài lại khi `pyproject.toml` hoặc `apps/web/package-lock.json` đổi (ví dụ sau khi lấy bản mới); nên đóng cửa sổ cũ trước khi chạy lại.
3. Trang mở sau khi API và giao diện đã trả lời. Cổng được chọn tự động (API từ 8765, giao diện từ 5173); cửa sổ ghi cổng đã dùng.
4. Đóng cửa sổ `start-windows.cmd` để tắt API và giao diện do nó bật. Nếu SilverNeedle đã chạy sẵn, file chỉ mở trang đó.
5. Cài SkillSpector hoặc tải Gitleaks lỗi thì file vẫn chạy, nhưng kết quả báo "Chưa đủ thông tin" cho đến khi cài được. OSV-Scanner tải lỗi cũng vậy, nhưng chỉ với repo có file khoá hoặc phiên bản ghim.

Sau khi có nhãn, mỗi lượt còn tra số liệu công khai về nguồn từ `api.github.com`, `api.securityscorecards.dev` và `www.bestpractices.dev`. Chỉ tên chủ, tên repo và số huy hiệu ghi trong README được gửi đi, không kèm token hay thông tin người dùng. Phần này không đổi nhãn.

## Vận hành và góp ý

- Runbook (theo dõi, lỗi thường gặp, kill switch `SILVERNEEDLE_MODEL_OFF`, rollback, ghim model): [docs/runbook.md](docs/runbook.md).
- Góp ý hoặc báo lỗi: mở issue bằng mẫu "Góp ý" trên [GitHub Issues](https://github.com/sangley97/silverneedle/issues).
