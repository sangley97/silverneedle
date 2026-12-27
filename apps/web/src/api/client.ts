// Gọi API cục bộ (apps/api, 127.0.0.1:8765). Vite chuyển tiếp /api tới đó khi chạy dev hoặc preview.
// Mọi lệnh ghi đều đi qua POST; trình duyệt tự gửi header Origin của trang.
import type { SilverNeedleEvent } from "@/domain/types";

export interface Snapshot {
  run_id: string;
  trace_id: string;
  status: "running" | "done" | "failed" | "stopped";
  last_seq: number;
  source_url: string;
  kind: "skill" | "plugin" | "repo";
  commit: string | null;
  pending_approvals: { approval_id: string; action: string; reason: string }[];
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
