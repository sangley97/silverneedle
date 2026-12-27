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

## Các loại sự kiện

| type | data |
|---|---|
| run.created | source_url, commit (có thể trống khi tạo), kind (skill, plugin, repo) |
| run.resumed | from_step, from_turn |
| run.finished | status (done, failed, stopped), reason |
| step.started | step |
| step.finished | step, status (done, failed, skipped), duration_ms |
| scanner.finished | scanner, version, status (ok, error, timeout), duration_ms, scanned_count, gaps |
| finding.added | scanner, rule_id, severity, kind, tier (block, review, note), file, line |
| model.called | model, input_tokens, cache_read_tokens, cache_write_tokens, output_tokens, duration_ms, attempt |
| agent.finished | agent, stop_reason, turns |
| tool.finished | tool, args_summary, status, duration_ms |
| tool.blocked | tool, args_summary, rule |
| approval.requested | approval_id, action, reason |
| approval.resolved | approval_id, action, reason, decision (approve, deny) |
| checkpoint.saved | step, turn, path |
| verdict.decided | label, scanned, not_scanned, errors |

Không ghi nội dung file, prompt đầy đủ hay bí mật. Chỉ ghi đường dẫn, số dòng, số đếm và tóm tắt tối đa 200 ký tự.

## API (chỉ nghe 127.0.0.1, cổng 8765 hoặc `SILVERNEEDLE_PORT`)

| Lệnh | Ý nghĩa |
|---|---|
| `POST /api/runs` `{source_url, kind, commit?}` | Tạo lượt, trả `run_id`, `trace_id`, `last_seq`. Chỉ nhận URL `https://github.com/...` |
| `GET /api/runs/{id}` | Ảnh chụp: `status` (running, done, failed, stopped), `last_seq`, thông tin repo, `pending_approvals` |
| `GET /api/runs/{id}/events?after=N` | SSE. `Last-Event-ID` (nếu có) ưu tiên hơn `after`. Tự đóng sau `run.finished` |
| `POST /api/runs/{id}/stop` | Ghi `run.finished` với `status=stopped`. Đã kết thúc thì không ghi thêm |
| `POST /api/approvals/{approval_id}` `{decision}` | Ghi `approval.resolved`. Đã trả lời thì 409 |

Các lệnh POST kiểm tra header `Origin`: nếu có, phải là `http://localhost` hoặc `http://127.0.0.1`, nếu không trả 403.

Dạng khung SSE: `id: <seq>` và `data: <JSON của một sự kiện>`, không dùng trường `event`, nên một `onmessage` nhận hết.

## Nối lại ở UI

1. Lấy ảnh chụp, rồi mở `EventSource` với `?after=<last_seq>`.
2. Khi rớt mạng, trình duyệt tự gửi `Last-Event-ID`; server đọc lại từ SQLite.
3. UI bỏ qua `seq` đã có.
4. Khi thấy `run.finished`, UI tự gọi `close()`.

## Ranh giới với phần khác

- Runner (A02, chạy tiếp) chưa nối vào API. API chỉ tạo lượt và ghi sự kiện; ai chạy bước nào là việc của runner.
- `POST /stop` ghi `run.finished` ngay để UI thấy. Runner phải kiểm tra sự kiện `run.finished` trước khi ghi kết thúc của mình.
- Không có đọc/ghi tới `core/harness`, `core/scanners`, `core/verdict` và `evals/`. Ví dụ `verdict.label` là chuỗi tự do, không khoá vào nhãn của `core/verdict`.
