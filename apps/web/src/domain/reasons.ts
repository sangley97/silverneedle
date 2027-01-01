import { NOT_SCANNED_ALWAYS } from "@/domain/labels";

// Lý do cụ thể khi nhãn là Chưa đủ thông tin: máy quét báo lỗi, hoặc phạm vi quét chưa đầy đủ.
// Dòng luôn có trong mọi repo (NOT_SCANNED_ALWAYS) không phải lý do, nên bị bỏ.
export function insufficientReasons(errors: string[], notScanned: string[]): string[] {
  if (errors.length > 0) return errors;
  const reasons = notScanned.filter((line) => !(NOT_SCANNED_ALWAYS as readonly string[]).includes(line));
  return reasons.length > 0 ? reasons : ["Phạm vi quét chưa đầy đủ, máy quét không nêu chi tiết."];
}

// Số dòng tối đa hiện ra; phần còn lại gom thành một dòng "và N lý do khác".
export const MAX_REASON_LINES = 5;

// Dòng không phải lý do làm đổi nhãn: chúng đã có ở phần khác của trang.
const NOT_A_REASON = ["các phân tích bằng LLM", "chỉ quét thư mục"];

// Hai câu tiếng Việt khi máy quét không chạy được (giống hệt bản trong core/scanners/skillspector.py).
export const NOT_FOUND_TEXT =
  "Chưa chạy được SkillSpector vì không tìm thấy chương trình. Cài SkillSpector 2.14.0 (start-windows.cmd), hoặc đặt SILVERNEEDLE_SKILLSPECTOR_BIN, rồi chạy lại lượt.";
export const FAILED_TEXT =
  "SkillSpector chạy lỗi nên chưa quét được skill này. Kiểm tra SkillSpector 2.14.0 rồi chạy lại lượt.";

// Hai câu của Gitleaks (giống hệt bản trong core/scanners/gitleaks.py).
export const GITLEAKS_NOT_FOUND_TEXT =
  "Chưa chạy được Gitleaks vì không tìm thấy chương trình. Chạy lại start-windows.cmd để tải Gitleaks 8.30.1, hoặc đặt SILVERNEEDLE_GITLEAKS_BIN, rồi chạy lại lượt.";
export const GITLEAKS_FAILED_TEXT =
  "Gitleaks chạy lỗi nên chưa tìm được khoá bí mật trong repo này. Kiểm tra Gitleaks 8.30.1 rồi chạy lại lượt.";

// Câu của OSV-Scanner (giống hệt bản trong core/scanners/osv.py).
export const OSV_NOT_FOUND_TEXT =
  "Chưa tra được lỗ hổng thư viện vì không tìm thấy chương trình OSV-Scanner. Chạy lại start-windows.cmd để tải bản 2.8.1, hoặc đặt SILVERNEEDLE_OSV_BIN, rồi chạy lại lượt.";
export const OSV_NETWORK_TEXT =
  "Chưa tra được lỗ hổng thư viện vì không kết nối được tới api.osv.dev. Kiểm tra mạng rồi chạy lại lượt.";
export const OSV_FAILED_TEXT =
  "OSV-Scanner chạy lỗi nên chưa tra được lỗ hổng thư viện. Kiểm tra OSV-Scanner 2.8.1 rồi chạy lại lượt.";

// Câu tiếng Việt cho các thông điệp máy quét hay gặp. Thông điệp khác giữ nguyên.
const KNOWN_MESSAGES: Array<[RegExp, string]> = [
  // Câu OSV đứng trước, vì mẫu của SkillSpector cũng khớp "không tìm thấy chương trình".
  [/không tìm thấy chương trình OSV-Scanner/i, OSV_NOT_FOUND_TEXT],
  [/không kết nối được tới api\.osv\.dev/i, OSV_NETWORK_TEXT],
  [/OSV-Scanner chạy lỗi/i, OSV_FAILED_TEXT],
  [/without declared permissions/i, "Skill không khai báo quyền nên khó biết ý định của nó"],
  [/path-like reference does not match/i, "Một đường dẫn trong SKILL.md không khớp file nào trong skill, nên không kiểm tra được"],
  [/referenced artifact was not completely inspected/i, "Một file được tham chiếu chưa được kiểm tra đầy đủ"],
  [/could not be fully resolved/i, "Máy quét không phân giải hết một biểu thức trong file, nên chưa rõ ý nghĩa"],
  [/not read as text/i, "File nhị phân (như font) nên không đọc nội dung"],
  [/status:?\s*(degraded|failed|partial|skipped)/i, "Một phân tích của máy quét chạy chưa đầy đủ"],
  [/could not be fully evaluated/i, "Một đoạn văn bản bị làm rối chưa được đánh giá đầy đủ"],
  [/not fully inspected/i, "Một phần file chưa được đọc đầy đủ"],
  // Đặt trước hai mẫu của SkillSpector, vì câu của Gitleaks cũng có "không tìm thấy chương trình".
  [/chưa chạy được gitleaks/i, GITLEAKS_NOT_FOUND_TEXT],
  [/gitleaks chạy lỗi/i, GITLEAKS_FAILED_TEXT],
  // Máy quét không chạy được: câu này khớp với NOT_FOUND_SENTENCE / FAILED_SENTENCE trong core/scanners/skillspector.py.
  [/không tìm thấy chương trình|chưa chạy được skillspector/i, NOT_FOUND_TEXT],
  [/scanner failed; nothing reliable scanned|chạy lỗi nên chưa quét được/i, FAILED_TEXT],
  [/size_limit|too large|file size/i, "File quá lớn để máy quét đọc hết"],
  [/read_error|could not read|cannot read/i, "Không đọc được một file"],
  [/traversal_depth_limit|depth/i, "Thư mục lồng nhau quá sâu để máy quét đi hết"],
  [/artifact_count_limit|total_bytes_limit|runtime_limit|output_limit/i, "Máy quét chạm giới hạn về số file, dung lượng hoặc thời gian"],
];

// "máy quét: đường dẫn: thông điệp" -> thông điệp. Dòng không có đường dẫn giữ nguyên.
function messageOf(line: string): string {
  const match = /^[^:]+: .+?: (.+)$/.exec(line);
  return match ? match[1] : line;
}

function sentenceFor(message: string): string {
  for (const [pattern, text] of KNOWN_MESSAGES) {
    if (pattern.test(message)) return text;
  }
  return message;
}

// Dòng "nhắc tới ... nhưng file không có trong skill": tài liệu trỏ tới file không đi kèm, không làm đổi nhãn.
// Dòng quá dài bị core cắt bằng "…" nên mất đoạn cuối; trong install_check chỉ loại dòng này mở đầu bằng "nhắc tới".
export function isMention(line: string): boolean {
  const message = messageOf(line);
  if (!message.startsWith("nhắc tới ")) return false;
  return message.includes("file không có trong skill") || (line.startsWith("install_check: ") && message.endsWith("…"));
}

// Câu tiếng Việt của một dòng. Dòng lỗi cũ "skillspector: program not found: skillspector" có hai dấu hai chấm
// nên messageOf sẽ cắt mất chữ; với dòng này đọc cả dòng.
function textOf(line: string): string {
  if (/program not found/i.test(line)) return NOT_FOUND_TEXT;
  // Dòng nhắc tới chứa tên file bất kỳ (in-depth.md...), không đem so với các mẫu câu.
  return isMention(line) ? messageOf(line) : sentenceFor(messageOf(line));
}

// Gom các dòng giống nhau thành một dòng kèm số lần, tối đa MAX_REASON_LINES dòng.
export function summarizeReasons(lines: string[]): string[] {
  const counts = new Map<string, number>();
  for (const line of lines) {
    if (NOT_A_REASON.some((skip) => line.includes(skip))) continue;
    const text = textOf(line);
    counts.set(text, (counts.get(text) ?? 0) + 1);
  }
  const items = [...counts].map(([text, count]) => (count > 1 ? `${text} (${count} lần)` : text));
  if (items.length <= MAX_REASON_LINES) return items;
  return [...items.slice(0, MAX_REASON_LINES), `và ${items.length - MAX_REASON_LINES} lý do khác`];
}

// Một dòng "Chưa quét" để hiện: câu tiếng Việt, và câu gốc của máy quét (để trong phần mở rộng).
export interface GapText {
  text: string;
  count: number;
  originals: string[];
}

// Gom các dòng "Chưa quét" theo câu. Hai máy quét cùng báo một file thiếu thì hai dòng thành một dòng
// (đếm 2 lần, cả hai câu gốc ở phần mở rộng). Dòng không có câu tiếng Việt hiện phần thông điệp sau tên máy quét.
export function describeGaps(lines: string[]): GapText[] {
  const groups = new Map<string, GapText>();
  for (const line of lines) {
    const text = textOf(line);
    const group = groups.get(text) ?? { text, count: 0, originals: [] };
    group.count += 1;
    if (!group.originals.includes(line)) group.originals.push(line);
    groups.set(text, group);
  }
  return [...groups.values()];
}
