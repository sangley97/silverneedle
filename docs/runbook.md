# Runbook: SilverNeedle chạy trên máy cục bộ

Tài liệu cho người phụ trách. Ứng dụng chạy trên máy của chủ repo, không deploy ra ngoài. Người phụ trách: chủ repo (tài khoản GitHub `sangley97`). Góp ý: mục "Kênh góp ý" bên dưới.

## 1. Khởi động

1. Nhấp đúp `start-windows.cmd` ở thư mục gốc. Cửa sổ này chạy cả API và giao diện; đóng cửa sổ là tắt cả hai.
2. Trang mở ở `http://127.0.0.1:<cổng giao diện>` (mặc định từ 5173). API ở `http://127.0.0.1:<cổng API>` (mặc định từ 8765). Launcher chọn cổng trống và ghi ra cửa sổ; luôn đọc cổng từ đó.
3. Thiếu Python 3.12, Node, npm hoặc git thì file báo rõ thiếu gì và dừng.

## 2. Theo dõi

### Health

    GET http://127.0.0.1:<cổng API>/api/health

Kết quả đúng: `{"app":"silverneedle","version":"0.1.0"}`. Nếu nhận `{"error": "missing or wrong token"}` hoặc không có phản hồi, cổng đang do chương trình khác giữ. Đừng tắt chương trình đó; đặt `SILVERNEEDLE_PORT` sang cổng khác rồi chạy lại.

### Log

- Lượt bị ngắt do tắt app: mở lại lượt, bấm "Chạy tiếp". App tải lại đúng commit đã quét, che khoá lại, đọc lại bước đã xong và làm phần còn lại. Lần chạy lại đã dùng và ngân sách đã tiêu vẫn tính. Trạng thái nằm ở `runs/<id>/state.json` (không chứa giá trị khoá), xoá khi lượt kết thúc.
- Log chạy: cửa sổ `start-windows.cmd` (đầu ra của API). Khi API khởi động lại, các lượt đang chạy bị đánh dấu `failed` với lý do "API khởi động lại khi lượt đang chạy".
- Log sự kiện: bảng `events` trong file SQLite. Mặc định là `runs/events.sqlite3`, tính từ thư mục làm việc khi API khởi động (thư mục gốc repo khi chạy bằng `start-windows.cmd`). Đổi bằng `SILVERNEEDLE_DB`.
- Trace của agent: `runs/<run_id>/agent/worker-<số>-trace.jsonl`, mỗi agent điều tra một file. Mỗi dòng là một lượt gọi model hoặc tool, có `trace_id` của lượt.

### Trạng thái một lượt

    GET http://127.0.0.1:<cổng API>/api/runs/<run_id>
    GET http://127.0.0.1:<cổng API>/api/runs/<run_id>/events      (luồng SSE)

Trạng thái: `running`, `done`, `failed`, `stopped`. Snapshot có `commit` đã quét và `trace_id`.

### Sự kiện cần nhìn

| Sự kiện | Ý nghĩa khi xem log |
|---|---|
| `run.created` | Lượt bắt đầu, có `source_url`, `commit`, `kind` |
| `step.finished` | Mỗi bước (`fetch`, `scan`, `investigate`, `verdict`, `trust`, `guide`) có `status` (`done`, `failed`, `skipped`) và `duration_ms` |
| `scanner.finished` | Máy quét xong; `status` là `ok`, `error` hoặc `timeout` (hết giờ) |
| `route.decided`, `worker.started`, `worker.finished` | Số agent điều tra của lượt (tối đa 3), mỗi agent xem file và dòng nào, kết thúc thế nào |
| `plan.replanned` | Một bước được chạy lại một lần với hạn gấp đôi: máy quét hết giờ, hoặc agent hết lượt hoặc hết giờ. Máy quét hết giờ rồi chạy lại có thể kéo lượt quét lên khoảng 15 phút; bấm Dừng vẫn dừng được |
| `summary.published` | Bản tóm tắt khi có từ hai agent; chỉ để đọc, không đổi nhãn |
| `agent.finished` | Agent xong, `stop_reason`: `completed`, `model_failed`, `time_limit`, ... |
| `model.called` | Một lượt gọi model, có `model` (phải là `claude-haiku-5-5`) và số token |
| `handoff.requested` | Bước dừng sớm, chuyển cho người xem; có lý do |
| `source.trust` | Thông tin tham khảo về nguồn. Phần `unavailable` kèm "máy chủ báo hết lượt gọi" nghĩa là đã hết lượt GitHub: 60 lượt mỗi giờ, riêng tìm repo trùng tên 10 lượt mỗi phút; chờ rồi chạy lại. Nhãn không bị ảnh hưởng |
| `verdict.decided` | Nhãn cuối và danh sách "chưa quét" |
| `run.finished` | Kết thúc; `status` là `done`, `failed` hoặc `stopped` |

Kiểm tra nhanh một lượt: `verdict.decided` có mặt, `run.finished` là `done`, và `model.called` chỉ ghi `claude-haiku-5-5`.

### Lỗi thường gặp

| Triệu chứng | Nơi thấy | Nguyên nhân và việc cần làm |
|---|---|---|
| API không lên, cửa sổ báo "Cổng ... đang được dùng" | Cửa sổ khởi động | Cổng do chương trình khác giữ. Đóng chương trình đó hoặc đặt `SILVERNEEDLE_PORT`. |
| Lý do nêu OSV-Scanner hoặc api.osv.dev | `scanner.finished`, `not_scanned` | Thiếu chương trình: chạy lại `start-windows.cmd`, hoặc đặt `SILVERNEEDLE_OSV_BIN`. Mất mạng tới api.osv.dev: kiểm tra mạng rồi chạy lại lượt. |
| Nhãn "Chưa đủ thông tin" với lý do máy quét lỗi | `scanner.finished`, `not_scanned` | SkillSpector chưa cài. Chạy lại `start-windows.cmd`; nếu vẫn lỗi, đặt `SILVERNEEDLE_SKILLSPECTOR_BIN` trỏ tới `skillspector.exe`. |
| Nhãn "Chưa đủ thông tin" vì Gitleaks | `scanner.finished`, `not_scanned` | Gitleaks chưa tải được hoặc chạy lỗi. Chạy lại `start-windows.cmd`, hoặc đặt `SILVERNEEDLE_GITLEAKS_BIN` trỏ tới `gitleaks.exe` 8.30.1. |
| `agent điều tra: không chạy, chưa cài claude CLI` | `handoff.requested` | Không tìm thấy lệnh `claude`. Cài Claude Code CLI và đăng nhập. |
| `agent.finished` với `stop_reason: model_failed` | `agent.finished`, `model.called` | Lệnh `claude` lỗi, hết ngân sách, chưa đăng nhập, hoặc đang bật kill switch. Xem `SILVERNEEDLE_MODEL_OFF` ở mục 4. |
| `... dừng sớm (budget_exhausted)` hoặc `hết ngân sách chung của lượt` | `handoff.requested` | Các agent của lượt đã dùng hết 36 câu trả lời hoặc 300.000 token. Nhãn giữ ít nhất "Chưa đủ thông tin". Không tăng số mà không đo. |
| `agent điều tra dừng sớm (time_limit)` (có nhiều agent thì kèm số, ví dụ `agent điều tra 2`) | `agent.finished` | Agent hết giờ. Nhãn giữ ít nhất "Chưa đủ thông tin". Chạy lại; không tăng giới hạn mà không đo. |
| Lượt `failed`: "tải repo quá N giây" | `step.finished` (fetch) | Mạng chậm hoặc repo lớn. Thử lại sau. |
| Lượt `failed`: "không tìm thấy git trên máy" | `step.finished` (fetch) | Git chưa có trên PATH. Cài git. |
| Lượt `failed`: "thư mục trong link không có trong repo" | `step.finished` (fetch) | Link trỏ tới thư mục không có. Kiểm tra link. |
| Lượt `failed`: "bước scan trả kết quả sai" | `run.finished` | Máy quét trả dữ liệu không đúng luật. Đây là lỗi cần báo; xem mục góp ý. |
| Lượt `failed`: "lỗi nội bộ: <tên loại lỗi>" | `run.finished` | Lỗi trong mã. Nhật ký chỉ ghi tên loại lỗi, không có đường dẫn. Chạy lại đúng link để tái hiện, rồi báo kèm tên loại lỗi. |
| HTTP 403 "origin not allowed" | Phản hồi API | Yêu cầu gửi từ trang không phải localhost. Mở trang từ `http://127.0.0.1`. |
| HTTP 422 khi tạo lượt | Phản hồi API | Link không phải GitHub công khai hoặc quá dài. Chỉ nhận repo GitHub công khai. |

## 3. Ghim model

- Model được ghim tại `core/harness/claude_cli.py`, hằng `DEFAULT_MODEL = "claude-haiku-5-5"`.
- Mọi file agent trong `.claude/agents/*.md` phải có `model: claude-haiku-5-5` trong frontmatter. `core/harness/agent.py` từ chối agent có model khác và không gọi model.
- Mỗi lượt gọi ghi `model` trong `model.called` và trong trace. Kiểm tra bằng cách đếm các giá trị `model` trong bảng `events` của lượt.
- Đổi model là một PR riêng, kèm chạy lại đánh giá trong `evals/`. Không đổi model trên máy đang chạy.

## 4. Kill switch

Đặt biến môi trường `SILVERNEEDLE_MODEL_OFF` thành `1` (hoặc `true`, `yes`, `on`) rồi khởi động lại API. Khi bật:

- Không lệnh `claude` nào được khởi động. Mọi lượt gọi model thất bại ngay với lỗi không thử lại.
- Máy quét vẫn chạy, và kết quả máy quét vẫn giữ nguyên. Agent điều tra dừng với `model_failed`, bước hướng dẫn ghi `failed`, và lượt vẫn kết thúc `done`.
- Trí nhớ ghi nhận "refused: model call failed" và không lưu gì. Hỏi đáp: câu hỏi về nhãn vẫn được trả lời vì do code trả lời; câu hỏi khác ghi `failed` với lý do "Chưa trả lời được câu hỏi này", không treo.

Phải đóng cửa sổ `start-windows.cmd` cũ trước: nếu API cũ còn chạy, launcher dùng lại API đó và biến mới không có hiệu lực.

Tắt: xoá biến, rồi khởi động lại. Các lần thử thật ở `docs/checkpoints/W03.md`.

## 5. Rollback

Mốc quay lại là commit ngay trước thay đổi: `7ebb91b` (đã có trên `main` trước W03). Mỗi bản chạy cần ghi lại `git rev-parse HEAD` trước khi nâng cấp; repo chưa đặt tag phát hành.

1. Đóng cửa sổ `start-windows.cmd` để dừng API và giao diện.
2. Quay về commit cũ: `git switch --detach <commit cũ>` (hoặc `git revert <commit>` trên một nhánh riêng nếu thay đổi đã gộp vào `main`).
3. Chạy lại `start-windows.cmd`, rồi kiểm tra `/api/health`.
4. Dữ liệu: cơ sở sự kiện không đổi định dạng giữa hai bản; một lượt ghi bởi bản mới vẫn đọc được bằng bản cũ (đã thử ở mục 6).

Sau khi rollback, ghi lại trong issue hoặc PR lý do và commit đã dùng.

## 6. Thử rollback thật

Ngày thử: 29/12/2026, trên máy chủ repo. Thử thật: tạo worktree tạm ở `7ebb91b` ngoài repo, chạy API từ đó trên cổng khác, đọc lượt đã ghi bởi bản mới (`666cbae3...`, xem `docs/checkpoints/W03.md`). Kết quả: `/api/health` trả `{"app":"silverneedle","version":"0.1.0"}`; `GET /api/runs/666cbae30bde4561ad12541f9dd3a67d` trả `"status":"done"` với `last_seq` 52; và trong mã bản cũ không có `model_calls_off` (kill switch không tồn tại ở bản này). Worktree tạm đã được xoá.

## 7. Kênh góp ý

- GitHub Issues của repo: https://github.com/sangley97/silverneedle/issues
- Dùng mẫu "Góp ý" (`.github/ISSUE_TEMPLATE/feedback.yml`). Mẫu hỏi: việc đang làm, link đã thử, nhãn nhận được, cảm nhận, và cách tái hiện.
- Không dán khoá API, token, nội dung trí nhớ, hay đường dẫn trên máy. Nếu cần, mô tả thay vì dán.
- Chưa cam kết thời hạn phản hồi. Ghi nhận issue là đủ để theo dõi; ưu tiên lỗi làm sai nhãn.

## 8. Bí mật và chi phí

- Không dùng API key. Lệnh `claude` dùng đăng nhập sẵn có; `ANTHROPIC_API_KEY` bị xoá khỏi môi trường của tiến trình con.
- Chi phí: nhật ký lượt chạy thật không có khoá `cost_usd` trong `model.called`, nên chi phí chưa được đo. Đo được: số token vào và ra theo từng lượt gọi.
