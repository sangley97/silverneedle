# SilverNeedle: đề bài một trang

**Understand a skill or repo and test it before you trust it.**
Hiểu một skill hoặc repo làm gì và kiểm tra nó trước khi cài.

## Ai dùng, để làm gì
Người mới dùng công cụ viết code có hỗ trợ skill. Họ thấy một skill hoặc repo nhưng không biết nó làm gì và có nên cài không: README dài, viết tiếng Anh, còn số sao không cho biết nó có đọc dữ liệu riêng hay chạy lệnh trên máy.

## Kết quả người dùng nhận
Dán link GitHub công khai (repo hoặc thư mục trong repo), nhận:
1. **Nhãn**: Không nên cài, Cần xem kỹ, Chưa đủ thông tin, hoặc Chưa thấy vấn đề trong phần đã quét. Kèm hai danh sách: đã quét gì, chưa quét gì.
2. **Bằng chứng**: phát hiện kèm file, dòng và commit đã kiểm tra.
3. **Hướng dẫn tiếng Việt**, mỗi ý trích file và dòng.
4. **Hỏi đáp** có trích nguồn từ file của chính dự án đó.

Khung riêng hiện số liệu công khai về nguồn (sao, tuổi repo...), không đổi nhãn.

## Cách làm đã chọn: workflow cố định, agent ở chỗ không biết trước số bước
Code điều khiển các bước: tải về để đọc → quét → điều tra cảnh báo → ra nhãn → tra nguồn → viết hướng dẫn. Chọn workflow vì thứ tự này giống nhau ở mọi lượt: code kiểm được, chạy tiếp được khi bị ngắt, và mỗi bước có giới hạn riêng.

- **Quét không dùng model**: SkillSpector (chế độ tĩnh), Gitleaks (khoá bí mật), OSV-Scanner (thư viện có lỗ hổng đã biết) và luật riêng đọc lệnh cài đặt, file tự chạy. Cả bốn chạy cho mọi link.
- **Nhãn do code quyết định**, không do model.
- **Đường ra nhãn chỉ dùng agent ở bước điều tra** một cảnh báo, vì không biết trước phải đọc những file nào. Agent chỉ được nâng mức cảnh báo, không được hạ. Viết hướng dẫn và trả lời câu hỏi cũng cho model tự chọn file để đọc, trong giới hạn hẹp, chạy sau nhãn và không đổi nhãn.
- Mọi agent chỉ đọc. Không cài, không chạy code của dự án được kiểm tra.

**Một agent hay nhiều agent.** Trên 30 skill mẫu × 3 lượt (90 lượt), chia việc cho tối đa 3 agent ra **cùng nhãn** với một agent ở cả 90 lượt và tốn khoảng **1,8 lần** lượt model và token ([O01](checkpoints/O01.md)). Vậy nhiều agent không được coi là cho kết quả tốt hơn. Lượt kiểm tra trên web hiện vẫn gửi mỗi vị trí cảnh báo cho một agent (tối đa 3), nên chịu mức tốn thêm đó khi có từ hai vị trí.

## Đã đo
- 30 skill mẫu qua lượt kiểm tra trên web, mỗi ca 3 lượt, hai lần chạy: đạt cả 3 lượt 86,7% và 90,0%; 12/12 skill xấu đều bị gắn cờ; nhóm 18 ca sạch và dễ nhầm chỉ đạt 77,8% và 83,3% (`evals/results/skills-workflow-o04*.json`).
- Hỏi đáp, 52 câu (11 câu không có đáp án), bốn lần chạy: recall@3 97,6%; câu trả lời bám đúng nguồn 88,0–90,2%; từ chối đúng câu không có đáp án 81,8–90,9%, **chưa đạt mục tiêu 100%** ([số đo](checkpoints/DOD-G5-G9.md)).

## Giới hạn
- Quét có thể bỏ sót. "Chưa thấy vấn đề" không có nghĩa là an toàn.
- Chưa xét: hành vi khi chạy thật, code của thư viện phụ thuộc, file nhị phân, lịch sử commit. App chưa nhận biết ngôn ngữ của repo để báo phần chưa hỗ trợ.
- Chưa làm: repo riêng tư, đăng nhập, chạy thử, quét hàng loạt.
- Chưa có bộ repo thường có đáp án, và chưa thử với người mới đọc trang.
