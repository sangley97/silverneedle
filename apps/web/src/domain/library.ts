// Thư viện: các lượt đã có kết luận, đọc từ GET /api/runs (apps/api/main.py, _library_rows).
// Dữ liệu đến từ event log nên kiểm tra hình dạng trước khi hiển thị. Chỉ dùng chữ, không HTML.
import { LABELS, type LabelKey } from "@/domain/labels";

export const KIND_TEXT: Record<"skill" | "plugin" | "repo", string> = {
  skill: "Skill",
  plugin: "Plugin",
  repo: "Repo",
};

export interface LibraryRow {
  runId: string;
  sourceUrl: string;
  kind: keyof typeof KIND_TEXT;
  label: LabelKey;
  commit: string;
  checkedAt: string;
}

const LABEL_KEYS = Object.keys(LABELS) as LabelKey[];
const KINDS = Object.keys(KIND_TEXT) as (keyof typeof KIND_TEXT)[];

// Một mục không đúng dạng thì bỏ qua, không để cả thư viện lỗi.
export function parseLibraryRow(value: unknown): LibraryRow | null {
  if (typeof value !== "object" || value === null) return null;
  const v = value as Record<string, unknown>;
  const kind = KINDS.find((k) => k === v.kind);
  const label = LABEL_KEYS.find((k) => k === v.label);
  if (
    typeof v.run_id !== "string" ||
    typeof v.source_url !== "string" ||
    typeof v.commit !== "string" ||
    typeof v.checked_at !== "string" ||
    !kind ||
    !label
  ) {
    return null;
  }
  return {
    runId: v.run_id,
    sourceUrl: v.source_url,
    kind,
    label,
    commit: v.commit,
    checkedAt: v.checked_at,
  };
}

export function parseLibraryRows(body: unknown): LibraryRow[] | null {
  if (!Array.isArray(body)) return null;
  return body.map(parseLibraryRow).filter((r): r is LibraryRow => r !== null);
}

// Commit rút gọn 7 ký tự, như git.
export function shortCommit(commit: string): string {
  return commit.slice(0, 7);
}

// Ngày kiểm tra theo ngày trong dấu thời gian ISO (UTC, như server ghi). Không rõ thì để trống.
export function checkedDate(checkedAt: string): string {
  const match = /^(\d{4}-\d{2}-\d{2})/.exec(checkedAt);
  return match ? match[1] : "";
}

// Chữ hiển thị của link repo hoặc thư mục: bỏ phần đầu github.com, giữ phần sau.
export function linkText(sourceUrl: string): string {
  return sourceUrl.replace(/^https?:\/\/(www\.)?github\.com\//, "");
}
