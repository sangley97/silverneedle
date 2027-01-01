// Gọi API cục bộ (apps/api, 127.0.0.1:8765). Vite chuyển tiếp /api tới đó khi chạy dev hoặc preview.
// Mọi lệnh ghi đều đi qua POST; trình duyệt tự gửi header Origin của trang.
import type { SilverNeedleEvent } from "@/domain/types";
import { parseGuide, type GuideResponse } from "@/domain/guide";
import { parseQaRow, type QaRow } from "@/domain/qa";
import { parseLibraryRows, type LibraryRow } from "@/domain/library";

export interface Snapshot {
  run_id: string;
  trace_id: string;
  status: "running" | "done" | "failed" | "stopped";
  last_seq: number;
  source_url: string;
  kind: "skill" | "plugin" | "repo";
  commit: string | null;
  pending_approvals: { approval_id: string; action: string; reason: string }[];
  // Lượt bị ngắt do tắt app; chỉ lấy được ở GET /api/runs/{id}.
  interrupted?: boolean;
  resumable?: boolean;
  resume_blocked?: string | null;
}

export type SnapshotResult = { kind: "ok"; snapshot: Snapshot } | { kind: "missing" } | { kind: "error"; message: string };

const NOT_CONNECTED =
  "Không kết nối được tới API cục bộ. Chạy: python -m apps.api.main (từ thư mục repo), rồi tải lại trang.";

async function readError(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
  } catch {
    // không phải JSON: dùng mã HTTP
  }
  return `API trả lỗi HTTP ${res.status}`;
}

export async function createRun(
  sourceUrl: string,
  kind: "skill" | "plugin" | "repo",
): Promise<{ ok: true; runId: string } | { ok: false; message: string }> {
  let res: Response;
  try {
    res = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source_url: sourceUrl, kind }),
    });
  } catch {
    return { ok: false, message: NOT_CONNECTED };
  }
  if (!res.ok) return { ok: false, message: await readError(res) };
  const body = (await res.json()) as { run_id: string };
  return { ok: true, runId: body.run_id };
}

export async function getSnapshot(runId: string): Promise<SnapshotResult> {
  let res: Response;
  try {
    res = await fetch(`/api/runs/${encodeURIComponent(runId)}`);
  } catch {
    return { kind: "error", message: NOT_CONNECTED };
  }
  if (res.status === 404) return { kind: "missing" };
  if (!res.ok) return { kind: "error", message: await readError(res) };
  return { kind: "ok", snapshot: (await res.json()) as Snapshot };
}

export async function resumeRun(runId: string): Promise<{ ok: true } | { ok: false; message: string }> {
  try {
    const res = await fetch(`/api/runs/${encodeURIComponent(runId)}/resume`, { method: "POST" });
    return res.ok ? { ok: true } : { ok: false, message: await readError(res) };
  } catch {
    return { ok: false, message: NOT_CONNECTED };
  }
}

// Mở luồng SSE từ đầu (after=0). Trình duyệt tự nối lại và gửi Last-Event-ID khi rớt mạng.
export function openEventStream(
  runId: string,
  onEvent: (event: SilverNeedleEvent) => void,
  onError: (closed: boolean) => void,
): EventSource {
  const es = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events?after=0`);
  es.onmessage = (msg) => {
    onEvent(JSON.parse(msg.data) as SilverNeedleEvent);
  };
  es.onerror = () => {
    onError(es.readyState === EventSource.CLOSED);
  };
  return es;
}

export type StopResult = "stopped" | "already-finished" | "not-found" | "error";
export async function stopRun(runId: string): Promise<StopResult> {
  let res: Response;
  try {
    res = await fetch(`/api/runs/${encodeURIComponent(runId)}/stop`, { method: "POST" });
  } catch {
    return "error";
  }
  if (res.status === 404) return "not-found";
  if (!res.ok) return "error";
  const body = (await res.json()) as { changed: boolean };
  return body.changed ? "stopped" : "already-finished";
}

export type ApprovalResult = "ok" | "already-answered" | "not-found" | "error";
export async function resolveApproval(approvalId: string, decision: "approve" | "deny"): Promise<ApprovalResult> {
  let res: Response;
  try {
    res = await fetch(`/api/approvals/${encodeURIComponent(approvalId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    });
  } catch {
    return "error";
  }
  if (res.status === 404) return "not-found";
  if (res.status === 409) return "already-answered";
  if (!res.ok) return "error";
  return "ok";
}

// Hướng dẫn của lượt: đang viết, không có, hoặc đã có. Lỗi mạng hoặc dữ liệu sai được báo, không đoán.
export async function getGuide(
  runId: string,
): Promise<{ kind: "ok"; guide: GuideResponse } | { kind: "error"; message: string }> {
  let res: Response;
  try {
    res = await fetch(`/api/runs/${encodeURIComponent(runId)}/guide`);
  } catch {
    return { kind: "error", message: NOT_CONNECTED };
  }
  if (!res.ok) return { kind: "error", message: await readError(res) };
  const guide = parseGuide(await res.json());
  if (!guide) return { kind: "error", message: "Hướng dẫn trả về không đúng dạng." };
  return { kind: "ok", guide };
}

// Hỏi đáp của một lượt. Câu hỏi và câu trả lời là dữ liệu, không phải lệnh; kết quả được kiểm tra hình dạng.
export async function askQuestion(
  runId: string,
  question: string,
): Promise<{ ok: true; row: QaRow } | { ok: false; message: string }> {
  let res: Response;
  try {
    res = await fetch(`/api/runs/${encodeURIComponent(runId)}/questions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
  } catch {
    return { ok: false, message: NOT_CONNECTED };
  }
  if (!res.ok) return { ok: false, message: await readError(res) };
  const row = parseQaRow(await res.json());
  if (!row) return { ok: false, message: "Câu hỏi trả về không đúng dạng." };
  return { ok: true, row };
}

export async function listQuestions(
  runId: string,
): Promise<{ ok: true; rows: QaRow[] } | { ok: false; message: string }> {
  let res: Response;
  try {
    res = await fetch(`/api/runs/${encodeURIComponent(runId)}/questions`);
  } catch {
    return { ok: false, message: NOT_CONNECTED };
  }
  if (!res.ok) return { ok: false, message: await readError(res) };
  const body: unknown = await res.json();
  if (!Array.isArray(body)) return { ok: false, message: "Danh sách câu hỏi không đúng dạng." };
  return { ok: true, rows: body.map(parseQaRow).filter((r): r is QaRow => r !== null) };
}

export async function stopQuestion(runId: string, qid: string): Promise<"ok" | "error"> {
  try {
    const res = await fetch(`/api/runs/${encodeURIComponent(runId)}/questions/${encodeURIComponent(qid)}/stop`, {
      method: "POST",
    });
    return res.ok ? "ok" : "error";
  } catch {
    return "error";
  }
}

export async function decideMemory(
  runId: string,
  qid: string,
  decision: "approve" | "deny",
): Promise<{ ok: true } | { ok: false; message: string }> {
  try {
    const res = await fetch(`/api/runs/${encodeURIComponent(runId)}/questions/${encodeURIComponent(qid)}/memory`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    });
    return res.ok ? { ok: true } : { ok: false, message: await readError(res) };
  } catch {
    return { ok: false, message: NOT_CONNECTED };
  }
}

// Thư viện: các lượt đã có kết luận, chỉ đọc (GET /api/runs).
export async function listLibrary(): Promise<{ ok: true; rows: LibraryRow[] } | { ok: false; message: string }> {
  let res: Response;
  try {
    res = await fetch("/api/runs");
  } catch {
    return { ok: false, message: NOT_CONNECTED };
  }
  if (!res.ok) return { ok: false, message: await readError(res) };
  const rows = parseLibraryRows(await res.json());
  if (!rows) return { ok: false, message: "Thư viện trả về không đúng dạng." };
  return { ok: true, rows };
}
