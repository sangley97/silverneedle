# SilverNeedle: quy ước cho repo

SilverNeedle giải thích một skill, plugin hoặc repo và kiểm tra rủi ro bảo mật trước khi cài. Đang phát triển.

## Cấu trúc

- `core/scanners/`: quét tĩnh (SkillSpector, install_check). Chỉ đọc văn bản, không chạy gì trong mục tiêu.
- `core/harness/`: vòng lặp agent chỉ đọc, điều khiển bằng code (`loop.py`), mỗi lượt là một lệnh `claude -p` (`claude_cli.py`).
- `core/harness/agent.py`: đọc `.claude/agents/investigator.md`. Đây là nguồn duy nhất của system prompt và danh sách công cụ của agent. Thiếu file hoặc frontmatter sai thì báo lỗi rõ và không gọi model.
- `core/verdict/`: quyết định nhãn từ kết quả quét và agent.
- `core/trust/`: số liệu công khai về nguồn (sao, cảnh báo, chứng chỉ, trùng tên). Chạy sau khi có nhãn; không đổi nhãn, không đưa vào agent.
- `core/events/`: nhật ký sự kiện cho giao diện và trace.
- `core/workflow/`: luồng kiểm tra một lượt (tải repo, quét, điều tra, ra nhãn), ghi sự kiện qua `core/events`.
- `apps/api/`: API cục bộ.
- `evals/`: chạy đánh giá trên bộ mẫu. Ngưỡng nằm trong `evals/thresholds.json`.
- `docs/checkpoints/`: ghi chú A01, A03, A04.

## Agent định nghĩa trong `.claude/agents/investigator.md`

- Frontmatter bắt buộc: `name`, `description`, `tools`, `model`. Không có khoá nào khác.
- `tools` chỉ nhận `Read`, `Grep`, `Glob`, ánh xạ sang `read_file`, `grep`, `list_files`. Tên khác bị từ chối.
- `model` phải đúng model đã ghim trong `core/harness/claude_cli.py` (`DEFAULT_MODEL`).
- Phần thân sau frontmatter là system prompt, gửi nguyên văn.
- SHA-256 của file được ghi vào trace (khoá `agent`).

## Lệnh

Tạo môi trường ảo ngoài repo, rồi cài các phụ thuộc:

    python -m venv <thư-mục-ngoài-repo>
    <thư-mục-ngoài-repo>/Scripts/python -m pip install -e ".[dev,api,api-test]"

Chạy toàn bộ test từ gốc repo:

    python -m pytest

Quét một thư mục và chạy agent trên cảnh báo mạnh nhất (chạy từ thư mục ngoài mọi git repo):

    python -m core.harness.run --target <thư-mục> --trace-out <file.jsonl>

Chạy đánh giá (cần biến môi trường `SILVERNEEDLE_SKILLSPECTOR_BIN` hoặc tham số `--skillspector-bin`):

    python evals/run.py --out evals/results/skills-scanner.json
    python evals/run.py --mode agent --out evals/results/skills-agent.json

## Quy tắc cứng

- Không dùng API key. `claude` CLI dùng đăng nhập sẵn có; `ANTHROPIC_API_KEY` bị xoá khỏi môi trường con.
- Không chạy mã của skill đang được quét: không script, không lệnh cài đặt, không lệnh tải. Scanner chỉ đọc văn bản.
- Quyền của agent do code kiểm tra (`check_permission`), không do prompt quyết định. Agent chỉ thêm hoặc nâng mức cảnh báo, không hạ và không xoá cảnh báo.
- Không tạo `prompts/`, `skills/`, `core/agents/`, `.mcp.json`, hooks hoặc file settings ở gốc repo khi chưa có quyết định riêng.
- `docs/checkpoints/A03.md` là báo cáo gắn với commit `9bc43c8`; đừng sửa. Không sửa tay kết quả chấm trong `evals/results/`. Kết quả chỉ do lệnh đánh giá ghi ra.
- Không bỏ hoặc nới test để đạt điểm. Nếu điểm đổi, báo số thật và nguyên nhân.
- Không ghi đường dẫn máy cá nhân, tên người dùng hay khoá API vào repo, commit hoặc PR.

## Quy ước code

- Python 3.12, không phụ thuộc bên thứ ba cho phần lõi (`dependencies = []`). Phụ thuộc chỉ nằm trong các nhóm optional.
- Regex của scanner phải chạy tuyến tính theo độ dài đầu vào. Có test đo thời gian trên mẫu xấu (`tests/test_install_check.py`).
- Mọi lý do dừng của vòng lặp nằm trong `StopReason` (`core/harness/loop.py`). `core/events/models.py` phải khớp, và `tests/test_events.py` kiểm tra điều đó.
- Test mới đi kèm mọi thay đổi hành vi. Test cho fixture trong `tests/` dùng `tmp_path`, không ghi vào repo.
- Tiếng Việt cho tài liệu và ghi chú; tên hàm, biến và chuỗi lỗi trong mã dùng tiếng Anh.
