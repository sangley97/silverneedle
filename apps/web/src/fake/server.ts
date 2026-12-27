// Máy chủ giả trong trình duyệt. Thay cho API ở docs/events-api.md khi PR 4 chưa vào main.
// Dữ liệu chỉ tồn tại trong phiên trang này, tải lại trang là mất.
import type { EventType, SilverNeedleEvent } from "@/domain/types";
import { buildScenario, FAKE_COMMIT, FAKE_LATEST_COMMIT, type ScriptItem } from "./scenario";

export interface Snapshot {
  run_id: string;
  status: "running" | "done" | "failed" | "stopped";
  last_seq: number;
  source_url: string;
  kind: "skill" | "plugin" | "repo";
  commit: string | null;
  latest_commit: string;
  pending_approvals: { approval_id: string; action: string; reason: string }[];
}

export interface StreamHandlers {
  onEvent: (e: SilverNeedleEvent) => void;
  onError: () => void;
}

export interface StreamOptions {
  // Quy ước ở UI: luôn mở với after=0. lastEventId chỉ dùng khi rớt mạng (ưu tiên hơn after).
  after?: number;
  lastEventId?: number;
  // Chỉ để demo: cắt kết nối sau seq này, như khi mạng rớt.
  dropAfterSeq?: number;
}

export interface Connection {
  close: () => void;
}

interface FakeRun {
  runId: string;
  traceId: string;
  kind: "skill" | "plugin" | "repo";
  sourceUrl: string;
  commit: string | null;
  events: SilverNeedleEvent[];
  subscribers: Set<{ handlers: StreamHandlers; dropAfterSeq?: number; alive: boolean }>;
  finished: boolean;
  status: Snapshot["status"];
  pending: Map<string, { action: string; reason: string }>;
  resolvedApprovals: Set<string>;
  timers: ReturnType<typeof setTimeout>[];
  script: ScriptItem[];
  cursor: number;
  waitingApproval: string | null;
}

const runs = new Map<string, FakeRun>();
const approvalToRun = new Map<string, string>();

const hex = (n: number) => Array.from({ length: n }, () => Math.floor(Math.random() * 16).toString(16)).join("");

function append(run: FakeRun, type: EventType, data: unknown, actor: string): SilverNeedleEvent {
  const e = {
    seq: run.events.length + 1,
    run_id: run.runId,
    trace_id: run.traceId,
    span_id: hex(16),
    parent_span_id: null,
    ts: new Date().toISOString(),
    type,
    actor,
    schema_version: 1,
    data,
  } as unknown as SilverNeedleEvent;
  run.events.push(e);
  for (const s of run.subscribers) {
    if (!s.alive) continue;
    s.handlers.onEvent(e);
    if (s.dropAfterSeq !== undefined && e.seq === s.dropAfterSeq) {
      s.alive = false;
      run.subscribers.delete(s);
      s.handlers.onError();
    }
  }
  if (type === "run.finished") {
    run.finished = true;
    run.status = (data as { status: Snapshot["status"] }).status;
    for (const s of run.subscribers) s.handlers.onError();
    run.subscribers.clear();
  }
  return e;
}

export function createRun(sourceUrl: string, kind: "skill" | "plugin" | "repo"): { run_id: string; trace_id: string; last_seq: number } {
  const runId = `run_${hex(8)}`;
  const run: FakeRun = {
    runId,
    traceId: hex(32),
    kind,
    sourceUrl,
    commit: FAKE_COMMIT,
    events: [],
    subscribers: new Set(),
    finished: false,
    status: "running",
    pending: new Map(),
    resolvedApprovals: new Set(),
    timers: [],
    script: [],
    cursor: 0,
    waitingApproval: null,
  };
  runs.set(runId, run);
  run.script = buildScenario(sourceUrl, kind, run.commit);
  advance(run);
  return { run_id: runId, trace_id: run.traceId, last_seq: 0 };
}

// Chạy kịch bản theo cursor. Gặp await-approval thì dừng cho đến khi người dùng trả lời.
function advance(run: FakeRun) {
  if (run.finished || run.cursor >= run.script.length) return;
  const item = run.script[run.cursor];
  if (item.kind === "await-approval") {
    run.waitingApproval = item.approvalId;
    return;
  }
  run.timers.push(
    setTimeout(() => {
      if (run.finished) return;
      run.cursor += 1;
      append(run, item.type, item.data, item.actor);
      if (item.type === "approval.requested") {
        const d = item.data as { approval_id: string; action: string; reason: string };
        run.pending.set(d.approval_id, { action: d.action, reason: d.reason });
        approvalToRun.set(d.approval_id, run.runId);
      }
      advance(run);
    }, item.delayMs),
  );
}

export function getSnapshot(runId: string): Snapshot | null {
  const run = runs.get(runId);
  if (!run) return null;
  return {
    run_id: run.runId,
    status: run.status,
    last_seq: run.events.length,
    source_url: run.sourceUrl,
    kind: run.kind,
    commit: run.commit,
    latest_commit: FAKE_LATEST_COMMIT,
    pending_approvals: [...run.pending.entries()]
      .filter(([id]) => !run.resolvedApprovals.has(id))
      .map(([approval_id, v]) => ({ approval_id, ...v })),
  };
}

// Mở luồng sự kiện. Phát lại mọi seq > after (hoặc > lastEventId), rồi phát trực tiếp.
export function openEvents(runId: string, opts: StreamOptions, handlers: StreamHandlers): Connection {
  const run = runs.get(runId);
  if (!run) {
    queueMicrotask(handlers.onError);
    return { close: () => {} };
  }
  const from = opts.lastEventId ?? opts.after ?? 0;
  const sub = { handlers, dropAfterSeq: opts.dropAfterSeq, alive: true };
  // Phát lại lịch sử trước, rồi đăng ký nhận sự kiện mới.
  for (const e of run.events) {
    if (e.seq <= from) continue;
    handlers.onEvent(e);
    if (opts.dropAfterSeq !== undefined && e.seq === opts.dropAfterSeq) {
      queueMicrotask(handlers.onError);
      return { close: () => {} };
    }
  }
  if (run.finished) {
    queueMicrotask(handlers.onError);
    return { close: () => {} };
  }
  run.subscribers.add(sub);
  return {
    close: () => {
      sub.alive = false;
      run.subscribers.delete(sub);
    },
  };
}

export type StopResult = "stopped" | "already-finished" | "not-found";
export function stopRun(runId: string): StopResult {
  const run = runs.get(runId);
  if (!run) return "not-found";
  if (run.finished) return "already-finished";
  for (const t of run.timers) clearTimeout(t);
  append(run, "run.finished", { status: "stopped", reason: "Người dùng bấm dừng" }, "user");
  return "stopped";
}

export type ApprovalResult = "ok" | "already-answered" | "not-found";
export function resolveApproval(approvalId: string, decision: "approve" | "deny"): ApprovalResult {
  const runId = approvalToRun.get(approvalId);
  const run = runId ? runs.get(runId) : undefined;
  if (!run) return "not-found";
  if (run.resolvedApprovals.has(approvalId)) return "already-answered";
  const req = run.pending.get(approvalId);
  if (!req) return "not-found";
  run.resolvedApprovals.add(approvalId);
  run.pending.delete(approvalId);
  append(run, "approval.resolved", { approval_id: approvalId, ...req, decision }, "user");
  // Bỏ qua mốc await-approval rồi chạy tiếp kịch bản.
  if (run.waitingApproval === approvalId) {
    run.waitingApproval = null;
    run.cursor += 1;
    advance(run);
  }
  return "ok";
}
