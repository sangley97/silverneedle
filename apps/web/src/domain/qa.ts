// Hỏi đáp về một lượt, đọc từ /api/runs/{id}/questions (core/qa/run.py). Dữ liệu đến từ repo nên kiểm tra hình dạng.
// Hiển thị dạng chữ, không HTML.
import { parseCitation, type GuideCitation } from "@/domain/guide";

export const QA_MAX_CHARS = 300;
export const QA_POLL_MS = 2000;

export const QA_STATUSES = ["queued", "running", "done", "failed", "stopped", "stale"] as const;
export type QaStatus = (typeof QA_STATUSES)[number];

export const QA_STATUS_TEXT: Record<QaStatus, string> = {
  queued: "Đang chờ",
  running: "Đang trả lời…",
  done: "Đã trả lời",
  failed: "Không trả lời được",
  stopped: "Đã dừng",
  stale: "Repo đã có commit mới",
};

export interface QaPoint {
  text: string;
  citations: GuideCitation[];
}

// Việc đã xảy ra với ghi nhớ của câu hỏi: kết quả lưu (không có nội dung ghi nhớ) và số dòng ghi nhớ đã đọc.
export interface QaMemory {
  saved: string;
  linesRead: number;
  // Đề xuất đang chờ duyệt; máy chủ chỉ gửi cho đúng trình duyệt đã hỏi.
  proposal: QaProposal | null;
}

export interface QaProposal {
  key: string;
  text: string;
  replaces: boolean;
}

export interface QaRow {
  qid: string;
  question: string;
  status: QaStatus;
  reason: string;
  answer: string;
  points: QaPoint[];
  unknown: string[];
  commit: string;
  label: string;
  createdAt: string;
  memory: QaMemory | null;
}

// Lý do từ máy chủ viết bằng tiếng Anh cho nhật ký; trang hiện câu tiếng Việt tương ứng.
const REFUSED_TEXT: [string, string][] = [
  ["credential", "nội dung giống mật khẩu hoặc khoá truy cập"],
  ["model call failed", "chưa gọi được model"],
  ["memory is full", "ghi nhớ đã đầy"],
  ["verbatim", "không xác định được phần cần nhớ trong câu hỏi"],
];

// Một dòng cho người đọc về ghi nhớ của câu hỏi, hoặc null khi không có gì để nói.
export function memoryNote(memory: QaMemory | null): string | null {
  if (!memory) return null;
  if (memory.saved === "proposed") return memory.proposal ? null : "Đề xuất ghi nhớ đang chờ người hỏi duyệt.";
  if (memory.saved === "rejected") return "Đã từ chối, không ghi nhớ nội dung này.";
  if (memory.saved === "expired") return "Đề xuất ghi nhớ đã quá 24 giờ nên đã bỏ.";
  if (memory.saved.startsWith("saved ")) {
    const key = memory.saved.slice("saved ".length).split(":")[0].trim();
    return `Đã lưu vào ghi nhớ: «${key}».`;
  }
  if (memory.saved.startsWith("refused")) {
    const known = REFUSED_TEXT.find(([part]) => memory.saved.includes(part));
    return `Chưa lưu vào ghi nhớ: ${known ? known[1] : "nội dung này không lưu được"}.`;
  }
  return memory.linesRead > 0 ? "Đã dùng ghi nhớ để chọn cách trả lời." : null;
}

// Đếm ký tự theo điểm mã, như máy chủ đếm, để hai bên cùng giới hạn 300.
export function questionLength(text: string): number {
  return [...text].length;
}

// Lỗi của câu hỏi trước khi gửi, hoặc null khi gửi được.
export function questionProblem(text: string): string | null {
  const trimmed = text.trim();
  if (trimmed.length === 0) return "Nhập câu hỏi trước khi gửi.";
  if (questionLength(trimmed) > QA_MAX_CHARS) return `Câu hỏi dài quá ${QA_MAX_CHARS} ký tự.`;
  return null;
}

export function isActive(status: QaStatus): boolean {
  return status === "queued" || status === "running";
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function parsePoint(v: unknown): QaPoint | null {
  if (!isObject(v) || typeof v.text !== "string" || !Array.isArray(v.citations)) return null;
  const valid = v.citations.map(parseCitation).filter((c): c is GuideCitation => c !== null);
  // Mỗi ý phải có ít nhất một trích dẫn hợp lệ; ý nào hỏng thì bỏ, không hiện ý không có căn cứ.
  return valid.length === 0 ? null : { text: v.text, citations: valid };
}

function parseProposal(v: unknown): QaProposal | null {
  if (!isObject(v) || typeof v.key !== "string" || typeof v.text !== "string") return null;
  return { key: v.key, text: v.text, replaces: v.replaces === true };
}

function parseMemory(v: unknown): QaMemory | null {
  if (!isObject(v) || typeof v.saved !== "string" || typeof v.lines_read !== "number") return null;
  return { saved: v.saved, linesRead: v.lines_read, proposal: parseProposal(v.proposal) };
}

export function parseQaRow(value: unknown): QaRow | null {
  if (!isObject(value)) return null;
  const { qid, question, status, reason, answer, commit, label, created_at: createdAt } = value;
  if (typeof qid !== "string" || typeof question !== "string") return null;
  if (typeof status !== "string" || !(QA_STATUSES as readonly string[]).includes(status)) return null;
  const points = Array.isArray(value.points) ? value.points.map(parsePoint).filter((p): p is QaPoint => p !== null) : [];
  const unknown = Array.isArray(value.unknown) ? value.unknown.filter((u): u is string => typeof u === "string") : [];
  return {
    qid,
    question,
    status: status as QaStatus,
    reason: typeof reason === "string" ? reason : "",
    answer: typeof answer === "string" ? answer : "",
    points,
    unknown,
    commit: typeof commit === "string" ? commit : "",
    label: typeof label === "string" ? label : "",
    createdAt: typeof createdAt === "string" ? createdAt : "",
    memory: parseMemory(value.memory),
  };
}
