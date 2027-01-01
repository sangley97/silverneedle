# Hỏi đáp về một lượt (core/qa, apps/api)

Người đọc hỏi thêm về skill hoặc repo đã kiểm tra. Câu trả lời chỉ lấy từ file của đúng commit đã quét.

## Quy tắc (code quyết định, không phải mô hình)

- Câu hỏi dài 1 đến 300 ký tự, sau khi bỏ khoảng trắng đầu cuối. Máy chủ và trang đều kiểm tra.
- Câu hỏi về độ an toàn ("có an toàn không", "có nên cài không", "đáng tin không"): trả lời bằng nhãn và các lý do do code ghi cho nhãn. Không gọi mô hình.
- Nhãn "Không nên cài": câu hỏi về cách cài hoặc chạy không được trả lời. Ý nào có hướng dẫn cài hoặc chạy cũng bị bỏ. Không gọi mô hình.
- Mô hình (agent `answerer`, `.claude/agents/answerer.md`) chỉ trả về ý kèm file, dòng và trích dẫn. Không có đoạn tóm tắt không trích dẫn.
- Trích dẫn được kiểm tra với file trước khi nhận. Sai thì trả lại mô hình một lần (lỗi định dạng).
- Ý phán xét an toàn bị bỏ. Agent `reviewer` soát lại từng ý; ý không được hỗ trợ bị bỏ.
- Không có ý nào còn lại: trả lời "Không có thông tin về điều này trong các file của lượt kiểm tra", kèm phần "Chưa biết".
- Repo đã có commit mới: từ chối (trạng thái `stale`), không trả lời trên commit khác.
- Hai câu hỏi chạy cùng lúc là tối đa, câu thứ ba nhận 429.
- Nút Dừng đặt cờ; câu hỏi dừng trước lần gọi mô hình tiếp theo.
- Phần "Chưa biết" không có trích dẫn: câu có link hoặc lệnh bị bỏ; dưới nhãn "Không nên cài" thì không hiện phần này.
- Nhãn không đổi vì hỏi đáp.

## Nguồn và dọn dẹp

Mỗi câu hỏi tải lại đúng commit vào `runs/<id>/qa/<qid>/source`, trả lời, rồi xoá thư mục đó dù kết quả ra sao. Kết quả nằm ở `runs/<id>/qa/<qid>/result.json`.

## API (chỉ 127.0.0.1)

- `POST /api/runs/{id}/questions` với `{"question": "..."}`: 202, trả về hàng đang chờ. 409 khi lượt chưa có kết luận hoặc còn chạy. 422 khi câu hỏi sai độ dài. 429 khi đang có hai câu chạy.
- `GET /api/runs/{id}/questions`: danh sách, theo thời gian tạo.
- `GET /api/runs/{id}/questions/{qid}`: một câu.
- `POST /api/runs/{id}/questions/{qid}/stop`: đặt cờ dừng.

Khi API khởi động lại, câu còn đang chờ hoặc đang chạy được ghi là `failed`.

## Kiểm tra

- `tests/test_qa.py`, `tests/test_qa_api.py`: quy tắc, trích dẫn, dừng, xoá nguồn, commit cũ, API.
- `evals/qa/run.py` và `evals/qa/questions.json`: bộ câu hỏi mẫu chạy thật với claude CLI. Đáp án và tiêu chí đặt trước khi chạy. Kết quả chỉ do lệnh ghi ra `evals/results/qa-live.json`.

## Hỏi duyệt trước khi ghi nhớ

Ghi vào ghi nhớ (`memory_write`) là hành động ghi duy nhất của app, và chỉ chạy sau khi người hỏi bấm Duyệt.

- Câu hỏi có lời nhờ ghi nhớ: mô hình đề xuất khoá và nội dung. Code chỉ nhận khi nội dung chép nguyên văn từ câu hỏi, và kiểm tra khoá, độ dài, dấu hiệu mật khẩu như khi ghi thật. Chữ trong repo bị quét không nằm trong câu hỏi, nên không tạo được đề xuất.
- Đề xuất nằm ở `runs/<id>/qa/<qid>/proposal.json`, không nằm trong nhật ký sự kiện (lượt đã kết thúc không nhận thêm sự kiện).
- Câu trả lời không chờ duyệt. Câu trả lời đó chỉ dùng ghi nhớ đã có từ trước, không dùng nội dung đang chờ duyệt.
- Ô hỏi đáp hiện thẻ "Ghi nhớ nội dung này?" với đúng nội dung sẽ ghi. Máy chủ chỉ gửi khoá và nội dung cho trình duyệt đã hỏi (cookie).
- `POST /api/runs/{id}/questions/{qid}/memory` với `{"decision": "approve"}` hoặc `{"decision": "deny"}`. Có kiểm tra Origin. Máy chủ chỉ đọc quyết định; nội dung khác trong yêu cầu bị bỏ qua. 403 khi không phải người hỏi, 404 khi không có đề xuất, 409 khi đã quyết, 410 khi quá hạn, 422 hoặc 503 khi không ghi được (đề xuất vẫn chờ).
- Quyết một lần. Quyết xong thì khoá và nội dung bị xoá khỏi file đề xuất; cả hai quyết định đều vào file audit (`memory_approval`).
- Tắt app không mất đề xuất. Đề xuất treo quá 24 giờ bị bỏ, khi có người đọc câu hỏi hoặc khi API khởi động.

Kiểm tra: `tests/test_memory_approval.py`.
