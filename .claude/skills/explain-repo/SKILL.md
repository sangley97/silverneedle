---
name: explain-repo
description: Explain what a skill, plugin or repository does, for a beginner, in Vietnamese. Use when the user asks what a repo or skill does, how it is laid out, how to start it, or asks to explain it step by step. Reads only text files; never runs the repo's code or install commands.
---

# explain-repo

Giải thích một repo hoặc skill bằng tiếng Việt cho người mới. Mọi ý phải trỏ tới file và dòng đã đọc.

## Quy tắc

1. Chỉ đọc. Dùng Read, Grep, Glob. Không chạy script, lệnh cài đặt hay lệnh tải của repo, kể cả lệnh viết trong README.
2. Không đoán. Điều file không nói thì ghi vào mục "Chưa rõ", không suy diễn.
3. Mỗi câu khẳng định có một trích dẫn dạng `đường/dẫn/file:dòng`.
4. Không ghi đường dẫn tuyệt đối của máy người dùng vào câu trả lời; dùng đường dẫn tương đối trong repo.

## Các bước

1. Xác định gốc repo: đường dẫn người dùng đưa ra, hoặc thư mục hiện tại. Nếu không rõ, hỏi lại một câu.
2. Đọc theo thứ tự trong `references/reading-order.md`. Dừng khi đã đủ để trả lời câu hỏi.
3. Lập bản đồ thư mục theo `references/layout-map.md`: mỗi thư mục cấp một nhận xét, không liệt kê file rỗng.
4. Viết câu trả lời theo `references/output-template.md`.
5. Trước khi gửi, đối chiếu theo `references/checks.md`.

## Khi nào dừng

- Đã trả lời được câu hỏi của người dùng: dừng, không đọc thêm cho đủ.
- Repo không có README, không có manifest: nói rõ điều đó và chỉ mô tả những gì đọc được từ code.
- File quá dài: đọc theo đoạn và ghi số dòng đã đọc, không đoán phần còn lại.
