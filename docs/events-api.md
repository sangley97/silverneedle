# Nhật ký sự kiện và API SSE (core/events, apps/api)

Nguồn chung cho UI, trace và chạy tiếp. Một bảng SQLite `events`, chỉ thêm, WAL.

## Bảng `events`

| Cột | Kiểu | Ý nghĩa |
|---|---|---|
| seq | INTEGER, khoá chính tự tăng | Thứ tự; cũng là `id` của SSE |
| run_id | TEXT | Một lượt kiểm tra |
| trace_id | TEXT, 32 ký tự hex | Một trace cho mỗi lượt |
| span_id, parent_span_id | TEXT, 16 ký tự hex | Bước cha con; parent có thể trống |
| ts | TEXT, UTC ISO 8601 | |
| type | TEXT | Xem bảng dưới |
| actor | TEXT | `workflow`, `user`, `scanner:<tên>`, `agent:<tên>` |
| schema_version | INTEGER | Hiện là 1 |
| data | TEXT, JSON | Theo `type`, kiểm tra bằng Pydantic khi ghi |

Ghi sai kiểu, thiếu trường, thừa trường, tóm tắt quá 200 ký tự, id sai định dạng hoặc `type` lạ đều bị từ chối (`EventError`), không ghi gì.

Quy tắc trạng thái, kiểm tra và ghi nằm trong cùng một giao dịch `BEGIN IMMEDIATE` ở store, nên hai yêu cầu đồng thời không thể cùng thắng:
- Sau `run.finished`, chỉ `run.resumed` được ghi tiếp. Mọi loại khác bị từ chối (`ConflictError`).
- `run.created` chỉ ghi được một lần cho mỗi lượt.
- Duyệt (approval) chỉ được trả lời một lần; lượt đã kết thúc thì không duyệt được nữa.

## Các loại sự kiện

| type | data |
|---|---|
| run.created | source_url, commit (có thể trống khi tạo), kind (skill, plugin, repo) |
| run.resumed | from_step, from_turn. Chỉ hợp lệ khi lượt đang `failed` hoặc `stopped`; mở lại lượt về `running` |
| run.finished | status (done, failed, stopped), reason |
| step.started | step |
| step.finished | step, status (done, failed, skipped), duration_ms |
| scanner.finished | scanner, version, status (ok, error, timeout), duration_ms, scanned_count, gaps (mỗi dòng tối đa 200 ký tự) |
| finding.added | scanner, rule_id, severity, kind, tier (block, review, note), file, line |
| model.called | model, input_tokens, cache_read_tokens, cache_write_tokens, output_tokens, duration_ms, attempt |
| agent.finished | agent, stop_reason (12 giá trị của `StopReason` trong `core/harness/loop.py`), turns |
| tool.finished | tool, args_summary, status, duration_ms |
| tool.blocked | tool, args_summary, rule |
| approval.requested | approval_id, action, reason |
| approval.resolved | approval_id, action, reason, decision (approve, deny) |
| checkpoint.saved | step, turn, path |
| verdict.decided | label (chuỗi), scanned, not_scanned, errors (mỗi cái là danh sách chuỗi, tối đa 200 dòng, mỗi dòng tối đa 200 ký tự) |

Không ghi nội dung file, prompt đầy đủ hay bí mật. Chỉ ghi đường dẫn, số dòng, số đếm và tóm tắt tối đa 200 ký tự.

## API (chỉ nghe 127.0.0.1, cổng 8765 hoặc `SILVERNEEDLE_PORT`)

| Lệnh | Ý nghĩa |
|---|---|
| `POST /api/runs` `{source_url, kind, commit?}` | Tạo lượt, trả `run_id`, `trace_id`, `last_seq`. Chỉ nhận URL `https://github.com/...` |
| `GET /api/runs/{id}` | Ảnh chụp: `status` (running, done, failed, stopped), `last_seq`, thông tin repo, `pending_approvals` |
| `GET /api/runs/{id}/events?after=N` | SSE. Mặc định `after=0`: phát lại toàn bộ lượt. Xem mục "Đóng luồng" |
| `POST /api/runs/{id}/stop` | Ghi `run.finished` với `status=stopped` nếu lượt đang chạy. Trả `changed=false` nếu đã kết thúc (kể cả khi hai yêu cầu đồng thời, chỉ một cái được `changed=true`) |
| `POST /api/approvals/{approval_id}` `{decision}` | Ghi `approval.resolved`. Trả 409 nếu đã được trả lời hoặc lượt đã kết thúc; 404 nếu không có yêu cầu duyệt |

Mã lỗi: 400 khi `after` hoặc `Last-Event-ID` ngoài khoảng `0` đến `2^63-1` hoặc không phải số; 404 khi không có lượt; 409 khi xung đột trạng thái; 422 khi dữ liệu sai; 403 khi `Origin` không phải localhost.

Các lệnh POST kiểm tra header `Origin`: nếu có, phải là `http://localhost` hoặc `http://127.0.0.1`, nếu không trả 403.

Dạng khung SSE: `id: <seq>` và `data: <JSON của một sự kiện>`, không dùng trường `event`, nên một `onmessage` nhận hết.

### Đóng luồng

Luồng đóng khi lượt đã kết thúc và đã gửi hết sự kiện. Một `run.finished` ở giữa log không đóng luồng, vì lượt có thể được mở lại bằng `run.resumed`. Vì vậy `after=<last_seq>` trên lượt đã xong trả về ngay luồng rỗng và đóng.

## Dựng UI và nối lại

Quy tắc cho UI:
1. Khi mở trang lượt, luôn mở `EventSource` với `?after=0` để dựng lại từ đầu. Không dùng `last_seq` làm điểm bắt đầu.
2. `Last-Event-ID` chỉ dùng khi rớt mạng: trình duyệt tự gửi giá trị `id` cuối cùng nhận được, và server đọc lại từ SQLite. Header này ưu tiên hơn `after`.
3. UI bỏ qua `seq` đã có để không hiển thị trùng.
4. Khi `run.finished` xuất hiện và trang đã bắt kịp, luồng sẽ tự đóng. UI không cần gọi `close()`, nhưng nếu muốn nối lại khi lượt được mở lại, hãy đọc `status` từ ảnh chụp.

Lưu ý: nếu gọi `after=<last_seq>` thì UI sẽ không thấy các sự kiện trước đó; đó là cách dùng sai cho lần mở trang đầu.

## Cài đặt API

```
python -m venv <thư mục ngoài repo>
<thư mục ngoài repo>/Scripts/python -m pip install ".[api,api-test]"
```

Các phiên bản được ghim trong `pyproject.toml`. Chạy: `python -m apps.api.main`.

## Ranh giới với phần khác

- Runner (A02, chạy tiếp) chưa nối vào API. API chỉ tạo lượt và ghi sự kiện; ai chạy bước nào là việc của runner.
- `POST /stop` ghi `run.finished` ngay để UI thấy. Runner phải kiểm tra sự kiện `run.finished` trước khi ghi kết thúc của mình.
- Không có đọc/ghi tới `core/harness`, `core/scanners`, `core/verdict` và `evals/`. Ví dụ `verdict.label` là chuỗi tự do, không khoá vào nhãn của `core/verdict`.
