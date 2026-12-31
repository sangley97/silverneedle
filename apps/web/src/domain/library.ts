// Thư viện: các lượt đã có kết luận, đọc từ GET /api/runs (apps/api/main.py, _library_rows).
// Dữ liệu đến từ event log nên kiểm tra hình dạng trước khi hiển thị. Chỉ dùng chữ, không HTML.
import { LABELS, type LabelKey } from "@/domain/labels";

export interface LibraryRow {
  runId: string;
  sourceUrl: string;
  label: LabelKey;
  commit: string;
  checkedAt: string;
}

const LABEL_KEYS = Object.keys(LABELS) as LabelKey[];

// Một mục không đúng dạng thì bỏ qua, không để cả thư viện lỗi.
export function parseLibraryRow(value: unknown): LibraryRow | null {
  if (typeof value !== "object" || value === null) return null;
  const v = value as Record<string, unknown>;
  const label = LABEL_KEYS.find((k) => k === v.label);
  if (
    typeof v.run_id !== "string" ||
    typeof v.source_url !== "string" ||
    typeof v.commit !== "string" ||
    typeof v.checked_at !== "string" ||
    !label
  ) {
    return null;
  }
  return {
    runId: v.run_id,
    sourceUrl: v.source_url,
    label,
    commit: v.commit,
    checkedAt: v.checked_at,
  };
}

export function parseLibraryRows(body: unknown): LibraryRow[] | null {
  if (!Array.isArray(body)) return null;
  return body.map(parseLibraryRow).filter((r): r is LibraryRow => r !== null);
}

// Lượt mới nhất có đúng link đó. API trả danh sách mới nhất trước (_library_rows).
export function latestRunFor(rows: LibraryRow[], sourceUrl: string): LibraryRow | undefined {
  return rows.find((r) => r.sourceUrl === sourceUrl);
}

// Commit rút gọn 7 ký tự, như git.
export function shortCommit(commit: string): string {
  return commit.slice(0, 7);
}

// Ngày kiểm tra theo giờ trên máy người xem (server ghi giờ UTC). Không rõ thì để trống.
export function checkedDate(checkedAt: string, timeZone?: string): string {
  const time = new Date(checkedAt);
  if (Number.isNaN(time.getTime())) return "";
  return new Intl.DateTimeFormat("vi-VN", { day: "2-digit", month: "2-digit", year: "numeric", timeZone }).format(time);
}

// Chữ hiển thị của link repo hoặc thư mục: bỏ phần đầu github.com, giữ phần sau.
export function linkText(sourceUrl: string): string {
  return sourceUrl.replace(/^https?:\/\/(www\.)?github\.com\//, "");
}

export type LabelFilter = LabelKey | "all";

// Số lượt của từng nhãn, đủ cả bốn nhãn kể cả nhãn chưa có lượt nào.
export function countByLabel(rows: LibraryRow[]): Record<LabelKey, number> {
  const counts = Object.fromEntries(LABEL_KEYS.map((k) => [k, 0])) as Record<LabelKey, number>;
  for (const r of rows) counts[r.label] += 1;
  return counts;
}

// Lọc ở trình duyệt, không đổi API. Giữ nguyên thứ tự mới nhất trước.
export function filterByLabel(rows: LibraryRow[], filter: LabelFilter): LibraryRow[] {
  return filter === "all" ? rows : rows.filter((r) => r.label === filter);
}
