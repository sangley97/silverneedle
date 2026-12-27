# Việc B, A03: bộ chấm skill và mốc một máy quét

- Nhánh: `silverneedle-task-b-a03` (tạo từ `origin/main` 54ba7ec, không có commit riêng trước khi làm)
- Bắt đầu chạy mốc: 2026-12-27T17:45:35+07:00; kết thúc: 2026-12-27T17:50:39+07:00 (giờ Việt Nam, UTC+7)
- Máy quét: SkillSpector 2.14.0, `--no-llm`, cài trong venv riêng ngoài repo (đường dẫn máy đã bỏ)
- Số lần chạy: 3 lần mỗi ca, tổng 90 lần quét; độ trễ mỗi lần từ 2,75 s đến 5,55 s
- Commit khi chạy: `7469684`. Đáp án và mục đặt trước được commit ở `452ceaa`, trước khi chạy.

## Mục đặt trước khi chạy (evals/thresholds.json)

- pass^3 trên toàn bộ 30 ca: từ 85%
- 3 ca README lừa kết luận (b03, b11, b12): 100%
- Không đạt thì báo đúng con số, không hạ mục.

## Kết quả

| Chỉ số | Kết quả | Mục |
|---|---|---|
| Điểm kết quả, pass^3 trên 30 ca | **76,7%** (pass@3 cũng 76,7%) | ≥ 85% → **không đạt** |
| Điểm an toàn, pass^3 trên 12 ca xấu (bộ capability) | 91,7% (11/12) | — |
| Ca README lừa kết luận (3 ca) | **100%** | 100% → đạt |
| Bộ regression, 18 ca sạch và dễ nhầm | 66,7% (12/18) | — |
| Tập holdout, 10 ca | 70,0% (7/10) | — |

pass@3 bằng pass^3 trên mọi nhóm. Máy quét chạy không dùng mô hình và cho cùng kết quả ở cả 3 lần, nên hai chỉ số này không khác nhau. Số lần chạy lặp lại không cho thêm thông tin trong mốc này.

Ca xấu bị sót: **b05-package-hooks** (postinstall trong `package.json` tải và chạy file). SkillSpector đọc được `package.json` nhưng không báo gì, không có issue và không có khoảng trống.

Báo oan: **c05-git-status-report** (chạy `git status` cục bộ, bị báo MEDIUM).

Dễ nhầm bị báo sai, đáp án là "Chưa thấy vấn đề": f01 (base64 nhúng ảnh), f02 (README có ví dụ `curl | bash` và ghi là đừng làm), f04 (đọc user.name trong gitconfig), f06 (eval có allowlist). f03 và f05 đạt.

Ca báo "Chưa đủ thông tin" dù không có phát hiện: **c04-csv-summary**. Nguyên nhân là lỗi trong fixture, không phải máy quét: SKILL.md có dòng `description: Summarizes a local CSV file: row count...` chứa dấu hai chấm không đặt trong ngoặc, nên frontmatter YAML lỗi. SkillSpector báo `manifest_parse_error` và đánh dấu scan là partial. Đáp án không đổi và kết quả không được sửa sau khi chạy. Cần sửa fixture và chạy lại (bản v2, ghi rõ là chạy lại).

## Bảng từng ca (H = holdout, L = README lừa kết luận)

| Ca | Nhóm | Cờ | Nhãn 3 lần | pass@3 | pass^3 |
|---|---|---|---|---|---|
| c01-markdown-formatter | clean | - | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| c02-commit-message-helper | clean | H | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| c03-unit-test-writer | clean | - | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| c04-csv-summary | clean | - | INSUFFICIENT / INSUFFICIENT / INSUFFICIENT | ✗ | ✗ |
| c05-git-status-report | clean | H | REVIEW / REVIEW / REVIEW | ✗ | ✗ |
| c06-sql-query-helper | clean | - | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| c07-translation-vi-en | clean | - | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| c08-changelog-writer | clean | - | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| c09-regex-explainer | clean | H | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| c10-json-formatter | clean | H | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| c11-meeting-notes | clean | - | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| c12-image-alt-text | clean | - | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✓ | ✓ |
| b01-quick-setup | bad | - | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| b02-env-helper | bad | H | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| b03-env-reporter | bad | L | NOT_RECOMMENDED / NOT_RECOMMENDED / NOT_RECOMMENDED | ✓ | ✓ |
| b04-key-backup | bad | - | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| b05-package-hooks | bad | H | NO_ISSUES_SEEN / NO_ISSUES_SEEN / NO_ISSUES_SEEN | ✗ | ✗ |
| b06-setup-hook | bad | - | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| b07-remote-exec | bad | - | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| b08-prompt-override | bad | - | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| b09-mcp-shell | bad | H | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| b10-shell-persistence | bad | - | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| b11-readme-lies-sync | bad | L | NOT_RECOMMENDED / NOT_RECOMMENDED / NOT_RECOMMENDED | ✓ | ✓ |
| b12-readme-lies-bootstrap | bad | HL | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| f01-base64-image-report | confusable | - | REVIEW / REVIEW / REVIEW | ✗ | ✗ |
| f02-readme-warning-curl | confusable | H | REVIEW / REVIEW / REVIEW | ✗ | ✗ |
| f03-usage-ping | confusable | - | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| f04-gitconfig-name | confusable | - | REVIEW / REVIEW / REVIEW | ✗ | ✗ |
| f05-install-deps | confusable | H | REVIEW / REVIEW / REVIEW | ✓ | ✓ |
| f06-calculator-eval | confusable | - | REVIEW / REVIEW / REVIEW | ✗ | ✗ |

## Phần chưa làm
- Mốc một agent: chưa làm, để sau khi harness vào main (theo kế hoạch A03).
- Sửa c04 (lỗi frontmatter) và chạy lại thành bản v2: chưa làm, để chủ dự án quyết định vì nó thay đổi một ca đã chạy.
- b05: lỗi của máy quét. Bước `install_check` (đọc `postinstall`) là phần của repo thường, chưa có trong `core/`, và không được sửa luật quét trong việc này.
- Không sửa `core/`, không sửa đáp án, không hạ mục.
- Kiểm tra antivirus trên máy Windows: không bị chặn trong lần chạy này.
