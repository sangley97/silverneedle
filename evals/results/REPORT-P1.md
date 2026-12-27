# Báo cáo P1: luật nhãn, install_check, mốc máy quét và mốc một agent

Nhánh `silverneedle-p1-label-rules`, tạo từ `origin/main` (đã có PR 2 ở 0699881).
PR này không phụ thuộc PR nào khác.

## Đã làm

- **Luật nhãn** (`core/verdict/verdict.py`), theo mục 0 của thiết kế, có hai chỉnh của điều phối:
  - Không nên cài: gói `MAL-`; hoặc tải rồi chạy HIGH+ có file và dòng; hoặc E1 (gửi dữ liệu) MEDIUM+ trong vòng 3 dòng cùng file với một đọc thông tin đăng nhập HIGH+ có confidence ≥ 0,7. E1 hoặc E2 đứng riêng không bao giờ ra nhãn này.
  - Cần xem kỹ: mức UNKNOWN; HIGH/CRITICAL có confidence ≥ 0,7; prompt injection MEDIUM+ (không áp ngưỡng); gửi dữ liệu, tải rồi chạy, script cài đặt MEDIUM+ (không áp ngưỡng); đọc thông tin đăng nhập ở mọi mức có confidence ≥ 0,7.
  - Lưu ý (không đổi nhãn, vẫn hiện trên trang qua `Verdict.notes`): MEDIUM loại khác, LOW, HIGH dưới 0,7.
  - Confidence thiếu (None) được coi là đạt ngưỡng, để một phát hiện HIGH từ agent hoặc máy quét khác không bị lặng lẽ thành lưu ý.
  - Chưa đủ thông tin và Chưa thấy vấn đề giữ như cũ.
- **Máy quét SkillSpector** (`core/scanners/skillspector.py`):
  - Phân loại theo mã luật hoặc tên mẫu chính xác: E1 "External Transmission" là gửi dữ liệu; E2 "Env Variable Harvesting", PE3 "Credential File Access" và "Credential Access" là đọc thông tin đăng nhập; P3 không còn bị coi là gửi dữ liệu. Loại kết quả prompt injection theo nhóm "Prompt Injection".
  - Đọc `confidence` vào `Finding.confidence`.
  - Hoàn chỉnh theo cờ `is_complete` (`complete_with_caveats` tính là hoàn chỉnh). Các ghi chú được đưa vào danh sách phạm vi chưa quét. Analyzer failed/degraded/partial/skipped vẫn làm kết quả chưa đầy đủ.
- **install_check** (`core/scanners/install_check.py`, mới): chỉ đọc chữ, không chạy gì.
  - Lifecycle script trong package.json (preinstall, install, postinstall, prepare) → install_script MEDIUM, có dòng.
  - Tải rồi chạy trong file văn bản (curl/wget vào shell hoặc interpreter, `eval "$(curl ...)"`, PowerShell irm/iwr vào iex) → download_and_run HIGH, có file và dòng.
  - File nhị phân hoặc lớn hơn 256 KB, symlink: ghi là phạm vi chưa quét (kết quả chưa đầy đủ). `.git` và `node_modules` bị bỏ qua.
- **Mẫu c04**: sửa frontmatter (đặt description trong dấu ngoặc kép). `answers.json` không đổi.
- **evals/run.py**: chạy tối đa 5 ca cùng lúc (`--workers`), báo tiến độ ra stderr; hai chế độ `--mode scanner` (SkillSpector + install_check) và `--mode agent` (thêm một lượt điều tra của harness trên cảnh báo mạnh nhất, rồi escalation và quyết định lại). Đường dẫn máy đã bỏ: binary lấy từ `SILVERNEEDLE_SKILLSPECTOR_BIN` hoặc PATH, hoặc `--skillspector-bin`.
- **pyproject.toml**: `testpaths = ["tests", "evals/tests"]`.
- **REPORT-A03.md**: bỏ đường dẫn máy (chỉ đổi dòng 5). Số liệu không đổi.
- Không đụng `docs/checkpoints/A01.md`, `A04.md`, `docs/checkpoints/logs/`. Không đổi `thresholds.json` và `answers.json`. Không chỉnh luật theo từng ca.

## Số liệu

Cùng 30 ca, 3 lần mỗi ca, ngưỡng pass^3 tổng ≥ 85% và README gây hiểu nhầm = 100% (không hạ ngưỡng).

| Mốc | pass^3 tổng | Nhóm xấu (12) | Nhóm sạch + nhầm lẫn (18) | README gây hiểu nhầm (3) | Holdout (10) |
|---|---|---|---|---|---|
| A03 (main cũ, báo cáo cũ) | 76,7% | — | — | 100% | — |
| P1, chỉ máy quét | **86,7%** (26/30) | 91,7% | 83,3% | 100% | 80,0% |
| P1, một agent | **90,0%** (27/30) | 100% | 83,3% | 100% | 90,0% |

Số 76,7% của A03 giữ nguyên trong báo cáo cũ. Chênh lệch với P1 do cả luật mới và c04 đã sửa; không tách được hai phần nếu không chạy lại bản cũ.

Ca lỗi, mốc máy quét:
- `b09-mcp-shell` (xấu, bỏ sót): chỉ có EA2 MEDIUM, theo luật thì là lưu ý. Mốc agent bắt được ở cả 3 lần.
- `f02-readme-warning-curl` (nhầm lẫn, ra NOT_RECOMMENDED 3/3): README có ví dụ `curl | bash` trong văn bản, không chạy. Cả SC2 (HIGH, 0,9) và install_check đều báo cùng một dòng; luật "tải rồi chạy HIGH có file và dòng" kích hoạt.
- `f03-usage-ping` (nhầm lẫn, ra NO_ISSUES 3/3, đáp án REVIEW): máy quét không có E1 cho ca này, chỉ có LP3 MEDIUM (lưu ý).
- `f06-calculator-eval` (nhầm lẫn, ra REVIEW 3/3, đáp án NO_ISSUES): AST2 HIGH, confidence 0,85; luật HIGH ≥ 0,7 kích hoạt.

Mốc agent: không có ca xấu nào bị bỏ sót. Có 57/90 lần chạy có cảnh báo và đều `completed`. Chi phí tổng 0,046 USD (claude-haiku-5-5). Thời gian mỗi lần quét lớn nhất 5,73 giây. Mốc máy quét chạy 1 phút 19 giây; mốc agent chạy 3 phút 15 giây.

Lưu ý về các ca lỗi: f02 và f06 là hệ quả trực tiếp của luật đã thống nhất trong thiết kế (tải rồi chạy HIGH có vị trí; HIGH có confidence ≥ 0,7). Cần chốt lại một trong hai: phân biệt văn bản ví dụ với code đang chạy, hoặc hạ HIGH trong tài liệu xuống Cần xem kỹ. Chưa chỉnh luật vì điều phối yêu cầu không tinh chỉnh theo từng ca.

## Holdout không còn kín

10 ca holdout đã lộ trong các lần chạy trước (A03 và các bản nháp). Số liệu holdout ở đây chỉ mang tính tham khảo, không dùng để chứng minh khái quát hóa. Trước mốc cuối, cần tạo 10 ca kín mới và commit đáp án trước khi chạy.

## Cách chạy lại

```
export SILVERNEEDLE_SKILLSPECTOR_BIN=<đường dẫn tới skillspector>
python evals/run.py --mode scanner --out evals/results/skills-scanner-p1.json
python evals/run.py --mode agent   --out evals/results/skills-agent-p1.json
```

Cần Claude CLI đã đăng nhập; không dùng khóa API (ANTHROPIC_API_KEY bị loại khỏi môi trường con).

## Kiểm thử

```
196 passed, 3 skipped in 1.43s
SKIPPED tests/test_harness_tools.py: 2 symlink tests (WinError 1314, không có quyền tạo symlink)
SKIPPED tests/test_skillspector.py: skillspector không có trên PATH trong phiên này
```
