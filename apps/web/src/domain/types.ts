import type { SourceTrust } from "./trust";

// Hợp đồng sự kiện theo docs/events-api.md (PR 4). Đây là bản sao kiểu để UI
// biết hình dạng dữ liệu; không import code từ PR 4 và không đọc core/ ở đây.

export type EventType =
  | "run.created"
  | "run.resumed"
  | "run.finished"
  | "source.fetched"
  | "source.trust"
  | "step.started"
  | "step.finished"
  | "scanner.finished"
  | "finding.added"
  | "finding.raised"
  | "model.called"
  | "agent.finished"
  | "route.decided"
  | "worker.started"
  | "worker.finished"
  | "plan.replanned"
  | "summary.published"
  | "handoff.requested"
  | "tool.finished"
  | "tool.blocked"
  | "approval.requested"
  | "approval.resolved"
  | "checkpoint.saved"
  | "verdict.decided";

// 13 giá trị của StopReason trong core/harness/loop.py.
export type StopReason =
  | "completed"
  | "max_turns"
  | "repeated_action"
  | "time_limit"
  | "token_limit"
  | "no_progress"
  | "model_failed"
  | "format_failed"
  | "output_truncated"
  | "tool_errors"
  | "paused_too_long"
  | "budget_exhausted"
  | "refused";

export interface EventData {
  "run.created": { source_url: string; commit: string | null; kind: "skill" | "plugin" | "repo" };
  "run.resumed": { from_step: string; from_turn: number | null };
  "run.finished": { status: "done" | "failed" | "stopped"; reason: string };
  "source.fetched": { commit: string; files: number; total_bytes: number; skills: string[]; skills_total?: number };
  "source.trust": SourceTrust;
  "step.started": { step: string };
  "step.finished": { step: string; status: "done" | "failed" | "skipped"; duration_ms: number };
  "scanner.finished": {
    scanner: string;
    version: string;
    status: "ok" | "error" | "timeout";
    duration_ms: number;
    scanned_count: number;
    gaps: string[];
  };
  "finding.raised": {
    scanner: string;
    rule_id: string;
    file: string | null;
    line: number | null;
    from_severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW" | "UNKNOWN";
    to_severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW" | "UNKNOWN";
    from_tier: "block" | "review" | "note";
    to_tier: "block" | "review" | "note";
    reason: string;
  };
  "finding.added": {
    scanner: string;
    rule_id: string;
    severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW" | "UNKNOWN";
    kind: string;
    tier: "block" | "review" | "note";
    // Có thể trống theo API (ví dụ phát hiện không gắn với file).
    file: string | null;
    line: number | null;
    // Chỉ có khi tier là note: một câu tiếng Việt, nêu phát hiện là gì và vì sao không đổi nhãn.
    note: string | null;
  };
  "model.called": {
    model: string;
    input_tokens: number;
    cache_read_tokens: number;
    cache_write_tokens: number;
    output_tokens: number;
    duration_ms: number;
    attempt: number;
  };
  "agent.finished": { agent: string; stop_reason: StopReason; turns: number };
  "route.decided": {
    route: "none" | "single" | "split" | "fallback";
    locations: number;
    workers: number;
    cap: number;
    not_investigated: number;
    reason: string;
  };
  "worker.started": { worker: number; file: string | null; line: number | null; severity: string };
  "worker.finished": {
    worker: number;
    status: "completed" | "partial" | "error" | "not_run" | "skipped";
    stop_reason: StopReason | null;
    turns: number;
    duration_ms: number;
  };
  "plan.replanned": {
    step: "scan" | "investigate";
    scanner: string | null;
    worker: number | null;
    reason: "timeout" | "max_turns" | "time_limit";
    limit: "scan_timeout" | "max_turns" | "max_seconds";
    old_limit: number;
    new_limit: number;
  };
  "summary.published": {
    claims: { file: string; line: number; severity: string; text: string }[];
    rounds: number;
    from_model: number;
    deterministic: number;
    omitted: number;
  };
  "handoff.requested": { to: "human"; reason: string };
  "tool.finished": { tool: string; args_summary: string; status: "ok" | "error"; duration_ms: number };
  "tool.blocked": { tool: string; args_summary: string; rule: string };
  "approval.requested": { approval_id: string; action: string; reason: string };
  "approval.resolved": {
    approval_id: string;
    action: string;
    reason: string;
    decision: "approve" | "deny";
  };
  "checkpoint.saved": { step: string; turn: number | null; path: string };
  "verdict.decided": {
    label: string;
    scanned: string[];
    not_scanned: string[];
    errors: string[];
  };
}

export type SilverNeedleEvent = {
  [K in EventType]: {
    seq: number;
    run_id: string;
    trace_id: string;
    span_id: string;
    parent_span_id: string | null;
    ts: string;
    type: K;
    actor: string;
    schema_version: 1;
    data: EventData[K];
  };
}[EventType];
