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
| actor | TEXT | `workflow`, `user`, `scanner:<tên>`, `agent:<tên>`, `agent:<tên>:<số>` |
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
| source.fetched | commit (40 ký tự hex, commit thật đã tải và quét), files, total_bytes, skills (tối đa 100 thư mục có SKILL.md), skills_total (tổng số). Ghi sau bước tải; snapshot lấy `commit` từ đây |
| source.trust | Thông tin tham khảo về nguồn, ghi sau `verdict.decided`; không đổi nhãn và không agent nào đọc. Gồm `repo`, `owner`, `stars`, `advisories`, `scorecard`, `certificates`, `same_name`, `flags`, `fetched_at`, `cached`. Mỗi phần có `status`; `unavailable` (không lấy được, có `reason`) khác `none` (nơi cấp trả lời là không có). Xem mục "Độ tin cậy của nguồn" |
| step.started | step |
| step.finished | step, status (done, failed, skipped), duration_ms |
| scanner.finished | scanner, version, status (ok, error, timeout), duration_ms, scanned_count, gaps (mỗi dòng tối đa 200 ký tự) |
| finding.added | scanner, rule_id, severity, kind, tier (block, review, note), file, line; khi là note thêm note (một câu tiếng Việt: phát hiện là gì và vì sao không đổi nhãn) |
| finding.raised | scanner, rule_id, file, line, from_severity, to_severity, from_tier, to_tier, reason (tóm tắt ngắn). Agent nâng một phát hiện đã có; UI đổi dòng cũ theo đây |
| model.called | model, input_tokens (không tính cache), cache_read_tokens, cache_write_tokens, output_tokens, duration_ms, attempt. Ghi sau mỗi lần gọi thành công; attempt là số lần thử trước đó cộng một |
| route.decided | route (none, single, split, fallback), locations (số vị trí cảnh báo), workers (0 đến 3), cap, not_investigated (số vị trí vượt trần), reason (chỉ có với fallback). Ghi ở đầu bước điều tra, cả khi không có worker |
| worker.started | worker (1 đến 3), file, line, severity |
| worker.finished | worker, status (completed, partial, error, not_run, skipped), stop_reason (trống khi không có kết quả), turns, duration_ms. `not_run`: không có claude CLI hoặc file agent sai; `skipped`: ngân sách chung đã hết trước khi chạy |
| plan.replanned | step (scan, investigate), scanner (chỉ khi step là scan), worker (1 đến 3, chỉ khi step là investigate), reason (timeout, max_turns, time_limit), limit (scan_timeout, max_turns, max_seconds), old_limit, new_limit (giây hoặc lượt). Ghi trước khi chạy lại |
| summary.published | claims (tối đa 20: file, line, severity, text tối đa 300 ký tự), rounds (số bản nháp đã chấm, 0 đến 4), from_model, deterministic (số câu do code dựng), omitted (số phát hiện ngoài 20). Chỉ có khi route là split; chỉ để đọc, không đổi nhãn |
| agent.finished | agent, stop_reason (13 giá trị của `StopReason` trong `core/harness/loop.py`), turns |
| handoff.requested | to (luôn là `human`), reason; ghi khi bước điều tra không hoàn thành |
| tool.finished | tool, args_summary, status (ok, error), duration_ms. Ghi sau mỗi lần agent đọc, liệt kê hoặc tìm |
| tool.blocked | tool, args_summary, rule |
| approval.requested | approval_id, action, reason |
| approval.resolved | approval_id, action, reason, decision (approve, deny) |
| checkpoint.saved | step, turn, path |
| verdict.decided | label (chuỗi), scanned, not_scanned, errors (mỗi cái là danh sách chuỗi, tối đa 200 dòng, mỗi dòng tối đa 200 ký tự) |

Không ghi nội dung file, prompt đầy đủ hay bí mật. Chỉ ghi đường dẫn, số dòng, số đếm và tóm tắt tối đa 200 ký tự.

## API (chỉ nghe 127.0.0.1, cổng 8765 hoặc `SILVERNEEDLE_PORT`)

| Lệnh | Ý nghĩa |
|---|---|
| `POST /api/runs` `{source_url, kind, commit?}` | Tạo lượt, trả `run_id`, `trace_id`, `last_seq`. Chỉ nhận `https://github.com/<chủ>/<repo>` hoặc `https://github.com/<chủ>/<repo>/tree/<nhánh>/<thư mục>` (quy tắc chung với lúc tải, `core/workflow/fetch.py`); link khác, `..` hoặc đường dẫn tuyệt đối bị 422 ngay |
| `GET /api/runs/{id}` | Ảnh chụp: `status` (running, done, failed, stopped), `last_seq`, thông tin repo, `pending_approvals` |
| `GET /api/runs/{id}/guide` | Hướng dẫn cho người mới, đọc từ `runs/<id>/guide/result.json`. Trả `pending` khi lượt đang chạy và chưa có, `missing` khi lượt không có bước này. Không ảnh hưởng nhãn |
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

## Workflow kiểm tra (core/workflow)

`POST /api/runs` ghi `run.created`, rồi chạy `core.workflow.check.run_check` trên một luồng nền. Lượt bị ngắt do tắt app (`run.finished` của `system`) chạy tiếp bằng `POST /api/runs/{id}/resume` (có kiểm tra Origin): 202, ghi `run.resumed` với `from_step` là bước đầu tiên chưa xong. 409 khi lượt không phải bị ngắt, không có trạng thái đã lưu (lượt cũ), file agent hoặc model đã đổi, hoặc đã có người bấm trước. `GET /api/runs/{id}` có thêm `interrupted`, `resumable`, `resume_blocked`. Khi đọc nhật ký, phát hiện của bước được làm lại trước `run.resumed` thì bỏ. Máy quét hết giờ, và agent điều tra dừng vì hết lượt hoặc hết giờ, được chạy lại đúng một lần với giới hạn đó gấp đôi (luật ở `core/harness/runstore.py`). `plan.replanned` ghi trước khi chạy lại; chỉ lần chạy cuối tính vào kết quả; agent chạy lại dùng phần ngân sách chung còn lại, hết ngân sách thì không chạy lại; lỗi khác không chạy lại; đã bấm Dừng thì không chạy lại. Các bước: `fetch` (tải repo công khai bằng `git clone --depth 1` vào `runs/<run_id>/source`, bỏ `.git`, giới hạn 5000 file, 100 MB, 120 giây), `scan` (install_check và SkillSpector), `investigate` (chỉ khi có cảnh báo; chạy `claude` CLI nếu đã cài, không thì ghi `skipped` và nêu trong "chưa quét"), rồi `verdict.decided`, `summary.published` (chỉ khi route là split), `trust` (mục dưới), `guide` và `run.finished`.

- git chạy với môi trường riêng: không đọc cấu hình global và hệ thống, không dùng credential helper hay askpass, không tải file Git LFS (`GIT_LFS_SKIP_SMUDGE=1`; file còn là con trỏ được ghi vào "chưa quét"), chỉ cho giao thức https.
- Repo không tải được hoặc vượt trần: `run.finished` với `status=failed` và lý do tiếng Việt.
- Lỗi bất ngờ: `run.finished failed` với `lỗi nội bộ: <tên lớp lỗi>`, không có đường dẫn hay traceback.
- Người dùng bấm dừng trước: workflow thoát ngay ở lần ghi kế tiếp, không ghi thêm gì.
- Link repo: luôn quét cả repo, kể cả repo có nhiều skill. `source.fetched` có `skills` (các thư mục có `SKILL.md`, `.` là gốc); trang kết quả liệt kê chúng, mỗi skill có nút "Kiểm tra skill này" mở lượt mới với link `/tree/<commit>/<thư mục>`.
- Link thư mục `/tree/<commit hoặc nhánh>/<thư mục>`: chỉ quét thư mục đó; "chưa quét" ghi rõ phần còn lại của repo chưa xem. Commit trong link được tải riêng (`git fetch --depth 1 <commit>`), không qua `clone --branch`.
- Dừng: kiểm tra trạng thái trước mỗi lần gọi model, mỗi lần gọi công cụ, trước mỗi máy quét; máy quét đang chạy được dừng ngay (cây tiến trình bị kết thúc). Một lần gọi `claude` đang chạy chỉ dừng khi nó hết thời gian.
- Tối đa 2 lượt chạy cùng lúc; lượt thứ ba trở đi chờ trong hàng đợi. Khi chờ, giao diện hiện "Đang chờ tới lượt" (suy ra từ việc chưa có bước nào, không thêm loại sự kiện). Dừng khi đang chờ thì không ghi gì thêm.
- Xong (kể cả lỗi): xóa `runs/<run_id>/source`. Giữ nhật ký sự kiện và `runs/<run_id>/agent/worker-<số>-trace.jsonl`.
- API giữ cổng trước (`bind_port`), rồi mới chạy startup. Bản thứ hai không giữ được cổng thì dừng ngay và không đụng tới lượt nào. Khi giữ được cổng, mọi lượt còn `running` được ghi `run.finished failed` với lý do "API khởi động lại khi lượt đang chạy" (actor `system`), và xóa `source` còn sót của lượt đó.
- Test dùng `create_app(store, start=None)` để không chạy workflow nền.
- Chưa có: chạy tiếp sau lỗi (A02), hỏi đáp, hướng dẫn, duyệt từ UI (agent chưa xin duyệt ghi).

## Bước điều tra nhiều agent (core/orchestrator)

- Code chọn đường từ phát hiện của máy quét: mỗi vị trí (file và dòng) một worker, tối đa 3, vị trí nặng nhất trước. Một vị trí thì một worker. Máy quét chưa xong thì chỉ một worker (`fallback`). Vị trí vượt trần được ghi vào "chưa quét", không làm nhãn thành "Chưa đủ thông tin".
- Chỉ worker `completed` được gộp, và chỉ được nâng mức. Mỗi worker lỗi hoặc dừng sớm có một câu trong "chưa quét" và một `handoff.requested`.
- `model.called`, `tool.finished`, `agent.finished` của worker có actor `agent:investigator:<số>`; bản tóm tắt có actor `agent:aggregator`.
- Cả tiến trình tối đa 3 lệnh gọi `claude` của worker và bản tóm tắt cùng lúc (hướng dẫn và hỏi đáp không tính). Lệnh đang chờ vẫn dừng được.
- Mỗi lượt có một ngân sách chung: 36 câu trả lời của model và 300.000 token, không giới hạn tiền. Hết ngân sách thì kết luận được coi là chưa đầy đủ.

## Độ tin cậy của nguồn (core/trust)

Bước `trust` chạy sau khi nhãn đã ghi. Nó chỉ nêu số liệu và dấu hiệu, không kết luận sao thật hay ảo và không kết luận về repo. Bước lỗi thì `step.finished` là `skipped` và lượt đi tiếp.

- Chỉ gọi `api.github.com`, `api.securityscorecards.dev` và `www.bestpractices.dev`, không đăng nhập, không token, User-Agent `silverneedle`. Chỉ đi theo chuyển hướng cùng máy chủ. Mỗi câu trả lời tối đa 2 MB.
- Mỗi lần gọi tối đa 5 giây, cả bước tối đa 15 giây, các lần gọi chạy song song và dừng được.
- GitHub cho 60 lượt một giờ khi không đăng nhập, riêng tìm kiếm (phần trùng tên) 10 lượt một phút; một repo tốn tối đa khoảng 8 lượt. Câu trả lời thành công được giữ 24 giờ trong `runs/_trust-cache`; lỗi không được giữ. `fetched_at` là giờ của câu trả lời cũ nhất được dùng.
- `stars.status`: `too_few` dưới 50 sao. `weeks` cũ trước, tối đa 120 tuần; `truncated` nghĩa là còn tuần cũ hơn.
- `flags[].code`: `stars_burst` (repo trên 30 ngày tuổi, 7 ngày liên tiếp nhiều nhất từ 50% tổng sao), `few_forks` (từ 1.000 sao, fork dưới 1%), `owner_lookalike` (tên chủ từ 5 ký tự, lệch 1–2 ký tự so với chủ một repo cùng tên từ 1.000 sao và nhiều sao hơn), `same_name` (đúng một repo cùng tên từ 1.000 sao, repo này dưới 1% số sao đó), `certificate_mismatch`.
- `certificates.items[].result`: `matches`, `mismatch`, `parent` (huy hiệu của repo gốc), `unverified`. `mismatch` chỉ khi huy hiệu là ảnh ở phần đầu README, ngoài danh sách, bảng và khối code.
- Repo đã chuyển chủ (`repo.moved_to`): phần `owner` là `unavailable`, vì chỉ tra tên lấy từ link.

## Ranh giới với phần khác

- `POST /stop` ghi `run.finished` ngay để UI thấy. Workflow không ghi kết thúc của mình khi đã thấy lượt đã kết thúc (ConflictError).
- `verdict.label` là chuỗi nhãn của `core/verdict` (`Label.value`), UI ánh xạ về khoá nhãn.
