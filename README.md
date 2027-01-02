# SilverNeedle

Test the skill before you trust it: explains a skill, plugin or repository and checks it for security risks before you install it.

Dán link GitHub của một skill, plugin hoặc repo; SilverNeedle quét file, gắn nhãn kèm bằng chứng, viết hướng dẫn tiếng Việt và trả lời câu hỏi có trích nguồn. Đề bài một trang: [docs/brief.md](docs/brief.md).

Hướng dẫn cho người mới (dùng làm gì, đọc nhãn thế nào, còn thiếu gì): [docs/huong-dan-nguoi-moi.md](docs/huong-dan-nguoi-moi.md).

## Chạy trên Windows

1. Cài Python 3.12, Node.js (LTS) và git; nếu thiếu, file sẽ báo rõ thiếu gì. Cài thêm [Claude Code](https://code.claude.com/docs/en/setup) và đăng nhập (`claude auth login`). Không cần API key. Thiếu Claude Code thì app vẫn mở và quét, nhưng điều tra, hướng dẫn và hỏi đáp không chạy.

   Lấy mã: `git clone https://github.com/sangley97/silverneedle.git`.
2. Nhấp đúp `start-windows.cmd` ở thư mục gốc. Lần đầu tự tạo `.venv`, cài gói, cài SkillSpector 2.14.0 vào `.skillspector`, tải Gitleaks 8.30.1 vào `.gitleaks` và OSV-Scanner 2.8.1 vào `.osv-scanner` (cả hai kiểm SHA-256) (mất vài phút). Những lần sau chỉ cài lại khi `pyproject.toml` hoặc `apps/web/package-lock.json` đổi (ví dụ sau khi lấy bản mới); nên đóng cửa sổ cũ trước khi chạy lại.
3. Trang mở sau khi API và giao diện đã trả lời. Cổng được chọn tự động (API từ 8765, giao diện từ 5173); cửa sổ ghi cổng đã dùng.
4. Đóng cửa sổ `start-windows.cmd` để tắt API và giao diện do nó bật. Nếu SilverNeedle đã chạy sẵn, file chỉ mở trang đó.
5. Cài SkillSpector hoặc tải Gitleaks lỗi thì file vẫn chạy, nhưng kết quả báo "Chưa đủ thông tin" cho đến khi cài được. OSV-Scanner tải lỗi cũng vậy, nhưng chỉ với repo có file khoá hoặc phiên bản ghim.

Sau khi có nhãn, mỗi lượt còn tra số liệu công khai về nguồn từ `api.github.com`, `api.securityscorecards.dev` và `www.bestpractices.dev`. Chỉ tên chủ, tên repo và số huy hiệu ghi trong README được gửi đi, không kèm token hay thông tin người dùng. Phần này không đổi nhãn.

## Bốn nhóm nội dung nằm ở đâu

| Nhóm | Trong repo | Mức đã làm |
|---|---|---|
| Prompt & Skill | System prompt của bốn agent: [investigator](.claude/agents/investigator.md), [guide-writer](.claude/agents/guide-writer.md), [reviewer](.claude/agents/reviewer.md), [answerer](.claude/agents/answerer.md); brief giao việc [core/guide/brief.py](core/guide/brief.py); skill [explain-repo](.claude/skills/explain-repo/SKILL.md) | Agent của app đọc prompt từ bốn file trên. `explain-repo` là skill cho Claude Code khi làm việc với repo này, app không gọi nó. |
| Tool & MCP | Tool chỉ đọc [core/harness/tools.py](core/harness/tools.py); kiểm quyền `check_permission` trong [core/harness/loop.py](core/harness/loop.py); tool ghi nhớ [core/memory/tools.py](core/memory/tools.py) | Tool: đã làm. **MCP: chỉ một phần.** App không có MCP server và không nạp server nào (`--strict-mcp-config`); nó chỉ báo một số rủi ro liên quan MCP trong dự án được quét. |
| Agent | Vòng lặp [core/harness/loop.py](core/harness/loop.py), chia việc [core/orchestrator/](core/orchestrator/), ngân sách chung [core/harness/budget.py](core/harness/budget.py) | Vòng lặp một agent và chia tối đa 3 agent. Không có agent con, không có A2A. Đo 90 lượt: nhiều agent ra cùng nhãn với một agent, tốn khoảng 1,8 lần ([O01](docs/checkpoints/O01.md)). |
| Workflow & RAG | Luồng kiểm tra [core/workflow/check.py](core/workflow/check.py), chạy tiếp [core/workflow/resume.py](core/workflow/resume.py), tìm đoạn [core/retrieval/](core/retrieval/), hỏi đáp [core/qa/run.py](core/qa/run.py), chấm [evals/](evals/) | Workflow: đã làm. **RAG: tìm theo từ khoá (BM25)**, không dùng embedding hay vector database. |

## Giới hạn vòng lặp, retry và quyền

Số lấy từ mã.

| Vòng lặp | Giới hạn | Nguồn |
|---|---|---|
| Agent điều tra | 20 lượt, 600 giây, 400.000 token; một lần gọi model 180 giây | `core/workflow/check.py`, `core/harness/loop.py` |
| Dừng sớm | lần gọi tool giống hệt thứ 3; 4 lượt liền không có gì mới; lần tool từ chối thứ 3 | `Limits` trong `core/harness/loop.py` |
| Cả một lượt kiểm tra | 36 câu trả lời model và 300.000 token cho điều tra và tóm tắt; tối đa 3 agent; 3 lệnh gọi model cùng lúc; 2 lượt chạy cùng lúc | `core/workflow/check.py` |
| Bản tóm tắt nhiều agent | soát lại tối đa 3 vòng | `core/orchestrator/aggregate.py` |
| Hướng dẫn | người viết 12 lượt, 300 giây; người soát 8 lượt, 240 giây | `core/guide/run.py` |
| Hỏi đáp | câu hỏi 300 ký tự; trả lời 8 lượt, 240 giây; soát 8 lượt, 180 giây | `core/qa/run.py` |
| Tải repo | 120 giây, 5.000 file, 100 MB | `core/workflow/fetch.py` |

| Retry | Giới hạn | Nguồn |
|---|---|---|
| Lỗi model tạm thời | thử lại tối đa 3 lần, chờ 2, 4, 8 giây (±25%); lỗi đăng nhập, ngân sách, sai tên model thì không thử lại | `core/harness/loop.py`, `core/harness/claude_cli.py` |
| Đọc file lỗi tạm thời | thử lại 2 lần | `core/harness/loop.py` |
| Model trả sai định dạng | điều tra sửa 1 lần; hướng dẫn và hỏi đáp sửa 2 lần | `core/harness/loop.py`, `core/guide/run.py`, `core/qa/run.py` |
| Máy quét hết giờ (300 giây), hoặc agent điều tra hết lượt hay hết giờ | chạy lại 1 lần với giới hạn đó gấp đôi | `core/workflow/check.py` |

| Quyền | Cách chặn | Nguồn |
|---|---|---|
| Agent đọc dự án | chỉ `read_file`, `grep`, `list_files` trong thư mục đã tải; code kiểm quyền trước khi chạy tool | `core/harness/loop.py`, `core/harness/tools.py` |
| Tool có sẵn của Claude Code | tắt hết (`--tools ""`), không nạp settings hay MCP của máy | `core/harness/claude_cli.py` |
| Ghi | chỉ ghi nhớ của người dùng, phải bấm duyệt; agent không có tool xoá hay gửi | `core/memory/` |
| Nhãn | code quyết định; agent chỉ thêm hoặc nâng cảnh báo | `core/verdict/verdict.py`, `core/harness/escalation.py` |
| Mạng và khoá | API chỉ mở ở 127.0.0.1; không dùng API key | `apps/api/main.py`, `core/harness/claude_cli.py` |

Code của dự án được kiểm tra không bao giờ được cài hay chạy.

## Vận hành và góp ý

- Runbook (theo dõi, lỗi thường gặp, kill switch `SILVERNEEDLE_MODEL_OFF`, rollback, ghim model): [docs/runbook.md](docs/runbook.md).
- Góp ý hoặc báo lỗi: mở issue bằng mẫu "Góp ý" trên [GitHub Issues](https://github.com/sangley97/silverneedle/issues).
