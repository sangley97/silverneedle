# Bản đồ thư mục

Cách đọc một repo SilverNeedle hoặc repo tương tự. Các mục dưới đây là gợi ý; đối chiếu với cây thư mục thật trước khi viết, và bỏ mục nào repo không có.

| Thư mục hoặc file | Thường chứa | Đọc khi nào |
|---|---|---|
| `README.md` | Mục đích, cách chạy | Luôn luôn, đầu tiên |
| `CLAUDE.md` | Quy tắc repo, lệnh test, luật cứng | Luôn luôn, sau README |
| `pyproject.toml`, `package.json` | Tên gói, phiên bản, phụ thuộc | Khi cần biết cách cài hoặc ngôn ngữ |
| `.claude/agents/` | Định nghĩa agent: frontmatter và system prompt | Khi repo có agent |
| `.claude/skills/` | Skill: `SKILL.md` và `references/` | Khi repo có skill |
| `.claude/settings.json`, `.claude/hooks/` | Quyền và hook chạy trước công cụ | Khi câu hỏi về an toàn hoặc quyền |
| `core/` | Lõi xử lý, thường chia theo module | Khi cần luồng chính |
| `apps/` | Ứng dụng bên ngoài: API, giao diện | Khi cần biết cách người dùng tương tác |
| `evals/` | Bộ đánh giá: mẫu, ngưỡng, kết quả | Khi hỏi về chất lượng hoặc đo đạc |
| `tests/` | Test tự động | Khi hỏi về cách kiểm tra |
| `docs/` | Tài liệu, báo cáo theo bài | Chỉ khi README trỏ tới |

Mỗi dòng trong bảng trả lời của bạn cần một trích dẫn `file:dòng` cho vai trò được nêu. Nếu chỉ thấy tên thư mục mà không đọc được file nào trong đó, ghi vai trò là "Chưa rõ, chưa đọc" thay vì đoán từ tên.
