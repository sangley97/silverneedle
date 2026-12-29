# Thứ tự đọc file

Đọc từ trên xuống. Dừng khi câu hỏi đã có đáp án có trích dẫn.

1. `README.md` ở gốc: mục đích, cách dùng, giới thiệu.
2. `CLAUDE.md` ở gốc, nếu có: quy tắc của repo, lệnh chạy test, luật cứng.
3. File khai báo dự án: `pyproject.toml`, `package.json`, `Cargo.toml` hoặc tương đương. Chỉ đọc tên gói, phiên bản, phụ thuộc và phần lệnh khai báo. Không chạy lệnh nào trong đó.
4. Thư mục `.claude/`, nếu có: `agents/`, `skills/`, `settings.json`. Ghi nhận agent và skill có sẵn.
5. Thư mục mã chính (ví dụ `core/`, `src/`, `apps/`). Chỉ đọc `__init__.py` hoặc file đầu tiên của từng thư mục để biết vai trò.
6. Tài liệu trong `docs/` chỉ đọc khi README trỏ tới.

Không đọc thư mục `node_modules/`, `.venv/`, `dist/`, `evals/results/` và file nhật ký lớn (`*.jsonl`). Nếu cần một ví dụ từ nhật ký, đọc đúng một dòng.
