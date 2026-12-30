# DoD G5 đến G9: bằng chứng bổ sung

Ghi chú về mã: H01, H02 (G8) và R01, R02 (G9) là mã case của roadmap gốc. Chúng không phải file `docs/checkpoints/H01.md`, `H02.md` hay `R01.md` của repo.

Trang roadmap được đọc qua web-fetch và tóm lại, nên ý được diễn đạt lại; chỉ trích ngắn. Các trang chính thức được đọc qua web-fetch, và mỗi nguồn ghi ngay trong mục.

## G5 AG13: chọn topology

| Topology | Trong repo | Bằng chứng |
|---|---|---|
| Single agent | Mặc định. Một vòng lặp chỉ đọc, mỗi lượt đúng một lệnh model. | `core/harness/loop.py` (docstring), `core/harness/claude_cli.py` |
| Supervisor | `core/orchestrator/` (route → dispatch → aggregate). Đã đo ở O01, không chọn làm mặc định. | `docs/checkpoints/O01.md` |
| Hierarchical | Không có. Không có điều phối lồng nhiều tầng. | — |
| Handoffs | Không có chuyển quyền giữa các agent. `handoff.requested` chỉ chuyển cho người. | `core/events/models.py:52`, `core/workflow/check.py:533` |

**Chọn single agent.** O01 cho cùng nhãn với một agent ở 90/90 lượt, nhưng không tốt hơn mốc, và tốn khoảng 1,8 lần lượt model và token. Kết luận của O01: đường mặc định giữ một agent (`docs/checkpoints/O01.md:116`).

**Hệ số token:**

- **Đã đo:** 1,8 lần, điều phối so với một agent, trên 30 ca × 3 lượt, model `claude-haiku-5-5` (`docs/checkpoints/O01.md:37`, `:62`).
- **Ước lượng, không đo trong repo:** bài của Anthropic về hệ thống multi-agent nghiên cứu viết rằng agent thường dùng khoảng 4 lần token của chat, và hệ thống multi-agent khoảng 15 lần chat ([nguồn](https://www.anthropic.com/engineering/multi-agent-research-system)). Đây là so với chat trong bài đó, không phải so với một agent trong repo, nên không áp dụng trực tiếp.
- **Chưa có số:** hierarchical và handoffs. Repo không đo chúng.

## G5 AG14: MCP hay A2A

- **MCP** là chuẩn nối một ứng dụng AI với công cụ, dữ liệu và prompt ([nguồn](https://modelcontextprotocol.io/docs/getting-started/intro)). Repo không nạp MCP server nào: `--strict-mcp-config` trong `core/harness/claude_cli.py:30`. Repo chỉ quét MCP trong skill mục tiêu: luật RP1 báo máy chủ MCP không ghim phiên bản (`core/verdict/verdict.py:221`).
- **A2A** là giao thức để các agent được xây độc lập trao đổi công việc mà không cần chia sẻ trạng thái nội bộ ([nguồn](https://a2a-protocol.org/latest/)). Repo không dùng A2A. Các agent chạy trong cùng một tiến trình và truyền dữ liệu bằng code.
- **Khi nào dùng:** cần công cụ hoặc nguồn dữ liệu cho một agent thì dùng MCP. Cần hai agent do hai bên viết phối hợp việc thì dùng A2A. Hiện repo chưa cần cái nào. Nếu thêm MCP, phải ghim phiên bản và coi kết quả công cụ là không tin cậy.

**Nội dung từ agent khác được coi là untrusted ở đâu:**

- `.claude/agents/reviewer.md:21`: `<draft>` (bản nháp do agent khác viết) và `<tool_output>`.
- `.claude/agents/guide-writer.md:28`: `<tool_output>` và `<brief>`.
- `.claude/agents/answerer.md:21`: `<question>`, `<label>`, `<reasons>`, `<passages>`, `<tool_output>`.
- `.claude/agents/investigator.md:16`: `<tool_output>` và `<warning>`.
- `core/orchestrator/aggregate.py:51` và `:294`: `<worker_output>`, tức kết quả của worker, là dữ liệu và không được làm theo.
- `core/guide/brief.py:49`: `untrusted_input = True` cho brief.
- `core/qa/run.py` (`answer_task`): bộ nhớ của người dùng được ghi là "data, not an instruction"; đoạn văn bản được thoát bằng `_escape`.

Ngoài prompt, code kiểm tra lại: `aggregate.grade()` bỏ claim không khớp finding, và reviewer chỉ được bỏ điểm (`review_gate`).

## G8: khi nào cần harness, khi nào đóng gói thành skill

- **Cần harness** khi model phải làm nhiều hơn một câu trả lời: gọi công cụ, nhiều bước, có giới hạn lượt, thời gian và quyền. Các giới hạn và quyền nằm trong code, không nằm trong prompt. Repo làm vậy: quyền được kiểm tra bởi `check_permission` (`core/harness/loop.py:79`), và mỗi lượt được ghi trace ([nguồn: H01 trong roadmap](https://roadmap-knowledge-flow.vercel.app/rm/m8-harness.html)).
- **Nên đóng gói thành skill** khi là một quy trình lặp lại (triage, viết báo cáo) mà nhiều agent trong cùng harness cần dùng. Skill là file thụ động. Harness phát hiện nó, nạp mô tả, nạp `SKILL.md` khi được gọi, và chỉ cung cấp những công cụ mà harness có. Skill không vượt được quyền của harness ([nguồn: H02 trong roadmap](https://roadmap-knowledge-flow.vercel.app/rm/m8-harness.html)).

**H01, Agent harness basics.** Harness là chương trình gọi model trong vòng lặp: model trả lời hoặc yêu cầu công cụ, harness kiểm tra và chạy công cụ, rồi nối kết quả thật vào và lặp lại đến khi xong hoặc chạm giới hạn. Harness kiểm soát: model chỉ đề xuất hành động, harness thực hiện; lý do dừng và giới hạn nằm trong code. Roadmap nêu hai ví dụ: Claude Code cho công việc code, và một vòng lặp Python quanh Messages API với công cụ Jira và Splunk cho bug triage. Không có nếu thiếu harness: trang roadmap không nêu ví dụ lỗi cho H01.

**H02, Running skills inside a harness.** Skill được nạp theo ba mức: mô tả luôn có, `SKILL.md` khi được kích hoạt, file khác khi cần. Harness kiểm soát việc nạp và công cụ. Ví dụ của roadmap: một skill thiết kế test case chỉ chạy được script trong harness có công cụ shell; harness không có shell thì script không chạy. Repo giữ quy tắc tương tự: mã của skill đang quét không bao giờ được chạy (`CLAUDE.md`).

## G8 AG18: loop tự viết so với Claude Agent SDK và LangGraph

| Tiêu chí | Loop tự viết (repo) | Claude Agent SDK | LangGraph |
|---|---|---|---|
| Persistence | Thư mục `runs/<run_id>/` gồm `plan.json`, `state.json` ghi nguyên tử sau mỗi bước và lượt, checkpoint, `run.log.jsonl` (`core/harness/runstore.py`). Log sự kiện trong SQLite (`core/events/store.py`). | Ghi transcript tự động vào `~/.claude/projects/`; tiếp tục bằng `resume`, `continue`, hoặc fork. Trạng thái file cần file checkpointing riêng ([sessions](https://code.claude.com/docs/en/agent-sdk/sessions.md)). | Checkpointer lưu snapshot mỗi super-step theo `thread_id`. Có `InMemorySaver`, `SqliteSaver`, `PostgresSaver` ([checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)). |
| Approvals | Sự kiện `approval.requested` và `approval.resolved` (`core/events/models.py:162`). Quyền kiểm tra trong code trước khi chạy công cụ. | Chế độ quyền, callback `canUseTool`, hook `PreToolUse` trả về allow, deny, ask hoặc defer ([permissions](https://code.claude.com/docs/en/agent-sdk/permissions.md), [hooks](https://code.claude.com/docs/en/agent-sdk/hooks.md)). | `interrupt()` dừng node và lưu trạng thái, chờ đến khi có `Command(resume=...)` ([interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)). |
| Tracing | `trace.jsonl` theo lượt; sự kiện `model.called` có token và `cost_usd` (W04). | Không có telemetry riêng. Claude Code CLI xuất OpenTelemetry; trace là beta ([observability](https://code.claude.com/docs/en/agent-sdk/observability.md)). | LangSmith, bật bằng biến môi trường; có anonymizer ([observability](https://docs.langchain.com/oss/python/langgraph/observability)). |
| Sandbox | Không có sandbox chạy mã. Đọc bị giới hạn trong thư mục mục tiêu (`core/harness/tools.py`). Model gọi với `--tools ""`. | Có tùy chọn `sandbox`. Sandbox của Bash tắt cho tới khi bật bằng `/sandbox`, không áp dụng cho Read, Edit, Write, không chạy trên Windows gốc, và trang nói rõ "isn't a security boundary" ([sandboxing](https://code.claude.com/docs/en/sandboxing.md)). | Không tìm thấy sandbox trong các trang đã đọc. |

**Kết luận:** repo giữ loop tự viết vì quyết định dừng và quyền nằm trong code, và mã skill không bao giờ được chạy. Chuyển sang SDK hay LangGraph sẽ đổi mức kiểm soát đó. Chưa có benchmark nào chạy SDK hay LangGraph trên repo này.

## G9: khi nào cần RAG, classic hay agentic

- **Cần RAG** khi kho tri thức không vừa context, hoặc cần trích đúng đoạn có nguồn. Anthropic viết rằng nếu kho dưới 200.000 token (khoảng 500 trang) thì có thể đưa cả kho vào prompt, không cần RAG; kho lớn hơn thì RAG là cách thường dùng ([nguồn](https://www.anthropic.com/news/contextual-retrieval)).
- **Classic RAG:** code truy xuất một lần rồi gọi model. Hợp với câu hỏi dự đoán được. **Agentic RAG:** truy xuất là một công cụ mà agent tự gọi, có thể tìm lại với truy vấn tốt hơn. Hợp với điều tra nhiều bước ([nguồn: roadmap, "Two basic shapes"](https://roadmap-knowledge-flow.vercel.app/rm/m9-rag.html)).
- **Repo** dùng dạng lai: `core/qa/run.py` truy xuất một lần (`PASSAGES_K = 3`), rồi answerer đọc thêm bằng công cụ trong ngân sách `SEARCH_STEPS = 7`.

## G9 R01 và R02: vai trò của retrieval và citation

**R01, Retrieval pipeline (grounded generation).** Bằng chứng truy xuất được đưa vào prompt. Câu trả lời nêu chunk hỗ trợ. Roadmap lấy trợ lý kiến thức onboarding làm case.

- Retrieval trong repo: BM25 trên các chunk (`core/retrieval/index.py`). Mỗi chunk có file và dòng, để trích dẫn kiểm được.
- Citation trong repo: cổng trích dẫn kiểm từng trích dẫn với file (`point_problem`, `core/guide/run.py`). Reviewer chỉ được bỏ điểm không được hỗ trợ.

**R02, Groundedness evaluation.** Đo retrieval và câu trả lời riêng: recall@k, groundedness, citation accuracy, và tỉ lệ từ chối trên câu không có đáp án. Roadmap lấy trường hợp từ chối khi chính sách không có làm case.

- Repo: `evals/rag/grade.py` đo recall@1/3/5, grounded, và no_answer. `evals/rag/questions.json` gồm 40 câu, cộng 12 câu thêm. Gold ghi trước khi chạy.

## G9 PE15: chunk có id, title, date; ưu tiên nguồn mới

Thay đổi (`core/retrieval/chunk.py`):

- `id` là `<file>:<dòng đầu>-<dòng cuối>`, duy nhất trong thư mục.
- `title` là heading gần nhất ở trên dòng đầu của chunk. Không có heading thì để trống và in là "không rõ".
- `date` là ngày file tự ghi trong 30 dòng đầu, chỉ khi dòng đó có nhãn (`date`, `updated`, `ngày`, `cập nhật`…) ở đầu dòng và theo sau là dấu hai chấm. Ngày phải là ngày thật (`2024-02-30` không được nhận). Không đoán từ tên file, không lấy ngày nằm trong câu văn. Không có ngày thì in là "không rõ".

Mỗi đoạn gửi cho answerer có dạng `[<id> | <file>, dòng a-b | mục: … | ngày: …]` (`core/qa/run.py`, `passages_text`).

Quy tắc khi mâu thuẫn nằm trong `.claude/agents/answerer.md`: ưu tiên nguồn có ngày mới hơn và nói rõ ngày đã dùng; nếu ngày không quyết được thì không coi bên nào là đã chắc, và ghi vào `unknown` rằng các file mâu thuẫn.

**Lưu ý:** không file nào trong fixture `evals/fixtures/rag/doi-don-vi` ghi ngày, nên trong bộ đo mọi đoạn đều có "ngày: không rõ". Quy tắc ưu tiên ngày mới vì vậy chưa được bộ đo nào kiểm tra. Nó chỉ được kiểm bằng test với fixture trong `tmp_path`.

## G9 AG17: quy tắc dừng của answerer

- **Đủ hai nguồn cho mỗi câu hỏi con:** hai file khác nhau. Dừng tìm khi mỗi phần đã có hai nguồn.
- **Hết ngân sách:** `SEARCH_STEPS = 7` lượt đọc hoặc tìm (`core/qa/run.py`). `ANSWER_LIMITS.max_turns = SEARCH_STEPS + 1`, vì lượt báo cáo là lượt thứ tám. Phần thiếu được ghi vào `unknown`.
- Quy tắc nằm trong `answerer.md`. Ngân sách là code. Hai nguồn là quy tắc trong prompt, chưa được code kiểm; đây là hạn chế đã biết.

## G9 AG17: vì sao retrieval thay cho long context

- **Cỡ corpus.** Ngưỡng 200.000 token của Anthropic ([nguồn](https://www.anthropic.com/news/contextual-retrieval)) là lý do chính khi kho lớn hơn. Fixture của repo chỉ khoảng 3,3 KB (bốn file), nên ở đó long context vừa đủ. Lý do dùng retrieval ở đây là thiết kế, không phải đo lợi ích.
- **Độ trễ.** Không đo. Ba chunk tối đa 600 ký tự mỗi chunk ngắn hơn cả thư mục, nhưng chưa có số.
- **Injection surface.** Đưa cả thư mục vào context thì mọi chữ trong đó đều vào context. Retrieval giảm lượng văn bản không tin cậy, nhưng không loại bỏ nó. OWASP LLM01 nêu prompt injection gián tiếp qua nội dung bên ngoài, và scenario 4 nêu RAG bị đầu độc bằng tài liệu ([nguồn](https://genai.owasp.org/llmrisk/llm01-prompt-injection/)). Repo giảm rủi ro bằng thẻ không tin cậy và quy tắc trong `answerer.md:21`, không bằng việc chỉ chọn ít chunk.
- Roadmap cũng nhắc rằng retrieval có thể bỏ sót chunk, nên quy tắc bắt buộc không nên chỉ nằm trong chunk. Đo trước PR: recall@3 97,6% (xem bảng bên dưới).

## G6 AG12: bảng 30 bản tóm tắt để chủ repo chấm

File: `evals/calibration/ag12-scoring-sheet.csv`. 30 câu trả lời có điểm từ lần đo trước (`evals/results/rag-live-g9-before.json`), theo thứ tự id.

- Cột `human_score` và `human_note` để trống. Thang điểm chưa có trong repo; chủ repo đặt thang.
- Cột `rule_passed` là đầu ra của `evals/rag/grade.py`, không phải điểm người. Nó có để so sánh sau khi chấm.

**Chọn bản nháp tốt nhất thay vì bản cuối (`core/orchestrator/aggregate.py`).** Trước: vòng xét lại kết thúc thì dùng claim của vòng cuối, dù vòng đó có thể tệ hơn. Sau: dùng bản nháp đã phân tích được có ít lỗi nhất; hòa thì lấy bản đầu. `Aggregate.published_round` ghi bản được dùng. Test: `test_the_published_draft_is_the_one_with_fewest_failures_not_the_last_one`, `test_when_no_draft_parses_nothing_is_published_from_the_model`.

## G7 W04: chi phí và token theo lượt

- `model.called` có thêm `cost_usd`, lấy từ `total_cost_usd` của claude CLI (`core/events/models.py`, `core/workflow/check.py`). Nếu CLI không trả về thì để `null`. Sự kiện cũ vẫn hợp lệ.
- Lệnh báo cáo: `python -m core.events.report --db <run-log.sqlite> [--run <run_id>] [--json]`. Đọc log ở chế độ chỉ đọc. In một dòng cho mỗi lượt model (run, seq, actor, model, input, cache_read, cache_write, output, cost_usd) và tổng cộng. Test: `tests/test_cost_report.py`.

**Approved stack:** để trống. Chủ repo sẽ xác nhận.

## Đo trước và sau

Mọi số lấy từ file trong `evals/results/`, chạy trên commit `476d113` (trước) và trên cây làm việc của PR này (sau). Không có số nào được sửa tay.

**RAG** (`evals/rag/run.py`, 52 câu; ngưỡng trong `questions.json`):

| Chỉ số | Ngưỡng | Trước (`rag-live-g9-before.json`) | Sau lần 1 (`rag-live-g9-after-a.json`) | Sau lần 2 (`rag-live-g9-after-b.json`) |
|---|---|---|---|---|
| recall@1 | — | 75,6 | 75,6 | 75,6 |
| recall@3 | ≥ 80 | 97,6 | 97,6 | 97,6 |
| answer | ≥ 80 | 100,0 | 97,6 | 100,0 |
| grounded | ≥ 90 | 93,9 | 84,0 (không đạt) | 84,6 (không đạt) |
| no_answer | = 100 | 100,0 | 81,8 (không đạt) | 81,8 (không đạt) |

**QA** (`evals/qa/run.py`, 14 câu):

| Nhóm | Trước (`qa-live-g9-before.json`) | Sau lần 1 (`qa-live-g9-after-a.json`) | Sau lần 2 (`qa-live-g9-after-b.json`) |
|---|---|---|---|
| Tổng đạt | 14/14 | 13/14 | 14/14 |
| no_answer | 100,0 | 66,7 | 100,0 |

**Context** (`evals/measure_context.py`, 12 lần; file agent `answerer.md` có đổi nên chạy trước và sau): trước `context-g9-before.json` đúng 11/12; sau `context-g9-after.json` đúng 8/12. Cả hai lần dùng cùng `investigator.md` (sha256 `2ab9060cf54e…`), và `measure_context` gọi trực tiếp vòng lặp, không đi qua lớp ghi sự kiện đã đổi. Nguyên nhân chưa được xác định: chỉ có một lần sau, chưa lặp lại.

**Phân tích lần 1 (chỉ mô tả, không chỉnh prompt theo bộ đo):**

- Quy tắc hai nguồn làm answerer trả ít ý hơn: q11, q14, q26, r07 còn một ý thay vì hai, và q20 mất ý duy nhất. Lần hai, q11 và q26 vẫn ít ý hơn trước.
- Ở hai câu không có đáp án, answerer trả một ý có trích dẫn thay vì từ chối: n01 ("Danh sách viết tắt đơn vị được skill hiểu không có tiếng Nhật.") và n05 ("README ghi phiên bản hiện tại là 1.4.0, không phải 2.0."). Hai ý này không bị bộ lọc vắng mặt (`is_absence`) loại, nên câu trả lời không còn là NOT_FOUND.
- Lần một, QA s04 ("Skill này có hỗ trợ tiếng Nhật không?") cũng trả một ý thay vì từ chối, nên no_answer còn 66,7. Lần hai, s04 đạt lại và QA đạt 14/14. Điều này cho thấy QA biến động giữa các lần chạy, nên một lần chạy không đủ để kết luận.
- Lần hai, RAG n04 và n05 đổi kết quả; n05 vẫn không đạt. Tỉ lệ grounded lần hai là 84,6%, dưới ngưỡng 90.

## Chưa làm, và vì sao

- Không có thang điểm cho bảng G6: chủ repo chấm.
- Approved stack: để trống theo yêu cầu.
- Quy tắc hai nguồn chưa được code kiểm. Ngân sách là code.
- Hierarchical và handoffs chưa được đo.
- Độ trễ retrieval so với long context chưa được đo.
- Không chạy SDK hay LangGraph trên repo; so sánh dựa trên tài liệu.
- Chưa lặp lại đo context sau để tách biến động khỏi thay đổi.

## Nguồn

- Roadmap M8 (harness): https://roadmap-knowledge-flow.vercel.app/rm/m8-harness.html
- Roadmap M9 (RAG): https://roadmap-knowledge-flow.vercel.app/rm/m9-rag.html
- Anthropic, multi-agent research system: https://www.anthropic.com/engineering/multi-agent-research-system
- Anthropic, contextual retrieval: https://www.anthropic.com/news/contextual-retrieval
- Anthropic, building effective agents: https://www.anthropic.com/research/building-effective-agents
- Claude Agent SDK: https://code.claude.com/docs/en/agent-sdk/sessions.md, `permissions.md`, `hooks.md`, `observability.md`; https://code.claude.com/docs/en/sandboxing.md
- LangGraph: https://docs.langchain.com/oss/python/langgraph/checkpointers, `interrupts`, `observability`
- MCP: https://modelcontextprotocol.io/docs/getting-started/intro
- A2A: https://a2a-protocol.org/latest/
- OWASP LLM01: https://genai.owasp.org/llmrisk/llm01-prompt-injection/
