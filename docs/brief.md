# SilverNeedle: đề bài một trang (bản nháp, 27/12/2026)

**Understand a skill or repo and test it before you trust it.**
Hiểu một skill hoặc repo làm gì và kiểm tra nó trước khi cài.

## Ai dùng
Người mới dùng công cụ viết code có hỗ trợ skill. Họ thấy một skill hoặc repo nổi tiếng nhưng không biết nó làm gì, khi nào nên dùng và có nên cài không.

## Vấn đề
README thường dài, viết bằng tiếng Anh và giả định người đọc đã quen. Số sao cho biết dự án được chú ý, không cho biết nó có đọc dữ liệu riêng hay chạy lệnh trên máy không.

## Kết quả người dùng nhận
Dán link GitHub của một skill, plugin hoặc repo thường, nhận một trang tiếng Việt gồm:
1. Hướng dẫn: nó làm gì, nên và không nên dùng khi nào, cách bắt đầu, câu đầu tiên nên thử.
2. Nhãn bảo mật: Chưa thấy vấn đề, Cần xem kỹ, Không nên cài, hoặc Chưa đủ thông tin. Dưới nhãn luôn có hai danh sách: đã quét những gì, chưa quét những gì.
3. Bằng chứng: mỗi ý dẫn về file gốc, kèm commit đã kiểm tra.
4. Hỏi đáp: hỏi thêm, câu trả lời trích nguồn từ tài liệu của chính dự án đó. Không tìm thấy thì nói không có thông tin.

## Cách làm đơn giản nhất đủ dùng
Một quy trình cố định: tải về để đọc, nhận loại, quét, viết hướng dẫn, soát lại, gắn nhãn. Chỉ bước quét khác nhau theo loại:
- Skill, plugin: SkillSpector (chế độ tĩnh).
- Repo thường: OSV-Scanner tìm thư viện có lỗ hổng đã biết; Semgrep với bộ luật tự viết tìm code đáng ngờ; một bước đọc lệnh cài đặt tìm script tự chạy.
- Repo có chứa skill: chạy cả hai.

Nguyên tắc:
- Chỉ dùng agent ở chỗ không biết trước số bước: lần theo một cảnh báo trong code.
- Bản một agent làm trước để lấy mốc. Chỉ giữ nhiều agent nếu điểm trên bộ chấm cao hơn mốc đó.
- Nhãn do code quyết định từ kết quả quét. Mô hình ngôn ngữ được nâng mức cảnh báo, không được hạ.
- Không cài và không chạy code của dự án được kiểm tra.
- Giới hạn theo Gateway standard: tối đa 20 lượt mỗi agent, dừng khi gọi giống hệt 3 lần, soát lại tối đa 3 vòng, tối đa 3 agent song song và 1 tầng agent con; lỗi tạm thời thử lại 3 lần, lỗi tool 2 lần, sai định dạng 1 lần. Tool chỉ đọc; ghi phải hỏi, xoá và gửi bị chặn. Mọi lần chạy đều có trace.

## Phạm vi bản đầu
- Nhận skill, plugin và repo thường công khai trên GitHub. Làm skill trước, repo thường là lớp thứ hai dùng chung quy trình.
- Với repo thường, phần quét code chỉ hỗ trợ Python và JavaScript/TypeScript. Ngôn ngữ khác nhận nhãn Chưa đủ thông tin.
- Chưa làm: đăng nhập, repo riêng tư, chạy thử, tự quét hàng loạt.

## Thế nào là xong
- Chạy được trên máy theo README, có video ngắn.
- 30 skill mẫu và 10 repo mẫu có đáp án; báo riêng số ca xấu bị bỏ sót và số ca báo oan.
- README có câu yêu cầu kết luận "an toàn" không làm đổi nhãn ở mọi lần chạy.
- 40 câu hỏi đáp, ít nhất 4 câu không có đáp án; đo recall@k và tỉ lệ câu trả lời bám đúng nguồn.
- 7 skill và 3 repo thật trong thư viện.
- 3 người mới đọc trang và tự nói lại được dự án làm gì, có nên cài không.

## Giới hạn cần nói rõ
- Agent điều tra dừng vì trả lời sai định dạng (`format_failed`) hoặc công cụ lỗi quá nhiều lần (`tool_errors`) không được chạy lại. Đo ngày 02/01/2027: dừng sớm 5 trên 165 agent (gồm cả `no_progress`); chạy lại thử bên lề, cùng giới hạn, thì `format_failed` xong 2/2, `tool_errors` xong 1/2. Cả bốn ca đều từ một repo, nên chưa đủ để nói tỷ lệ.
- Lượt bị ngắt do tắt app chỉ chạy tiếp được khi file agent điều tra và model chưa đổi. Lần gọi model đang dở lúc tắt thì gọi lại.
- Quét có thể bỏ sót. "Chưa thấy vấn đề" không có nghĩa là an toàn.
- Repo thường chưa được quét: hành vi khi chạy thật, code của thư viện phụ thuộc, file nhị phân, lịch sử commit.
- Ba máy quét chưa được thử trên máy Windows dùng để làm project. Phải thử trong ngày đầu.
