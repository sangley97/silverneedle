import type { EventData, EventType } from "@/domain/types";

// Kịch bản giả cho một lượt kiểm tra. Repo, tên file, số liệu đều là dữ liệu bịa để thử giao diện,
// không liên quan tới repo thật nào.
export type ScriptItem =
  | { kind: "event"; type: EventType; data: unknown; actor: string; delayMs: number }
  | { kind: "await-approval"; approvalId: string; timeoutMs: number };

export const FAKE_COMMIT = "a1b2c3d";
export const FAKE_LATEST_COMMIT = "a1b2c3d";

export const FAKE_APPROVAL_ID = "apr_demo_01";
export const FAKE_FILE = "lib/cookie_helper.py";
export const FAKE_LINE = 42;

const ev = <T extends EventType>(type: T, data: EventData[T], actor: string, delayMs: number): ScriptItem => ({
  kind: "event",
  type,
  data,
  actor,
  delayMs,
});

export function buildScenario(sourceUrl: string, kind: "skill" | "plugin" | "repo", commit: string | null): ScriptItem[] {
  return [
    ev("run.created", { source_url: sourceUrl, commit, kind }, "workflow", 0),
    ev("step.started", { step: "fetch" }, "workflow", 400),
    ev("step.finished", { step: "fetch", status: "done", duration_ms: 1180 }, "workflow", 900),
    ev("step.started", { step: "scan" }, "workflow", 300),
    ev("scanner.finished", {
      scanner: "may-quet-demo",
      version: "0.0",
      status: "ok",
      duration_ms: 4200,
      scanned_count: 18,
      gaps: ["reference_missing: 2 tài liệu tham chiếu không có trong repo"],
    }, "scanner:may-quet-demo", 1100),
    ev("finding.added", {
      scanner: "may-quet-demo",
      rule_id: "E2",
      severity: "MEDIUM",
      kind: "credential_access",
      tier: "review",
      file: FAKE_FILE,
      line: FAKE_LINE,
    }, "scanner:may-quet-demo", 500),
    ev("finding.added", {
      scanner: "may-quet-demo",
      rule_id: "N1",
      severity: "LOW",
      kind: "info",
      tier: "note",
      file: "docs/huong-dan.md",
      line: null,
    }, "scanner:may-quet-demo", 200),
    ev("step.finished", { step: "scan", status: "done", duration_ms: 4900 }, "workflow", 300),
    ev("step.started", { step: "investigate" }, "workflow", 300),
    ev("tool.finished", { tool: "grep", args_summary: "\"cookie\" trong lib/", status: "ok", duration_ms: 22 }, "agent:investigator", 500),
    ev("model.called", {
      model: "mo-hinh-demo",
      input_tokens: 2140,
      cache_read_tokens: 1302,
      cache_write_tokens: 0,
      output_tokens: 186,
      duration_ms: 3100,
      attempt: 1,
    }, "agent:investigator", 900),
    ev("checkpoint.saved", { step: "investigate", turn: 1, path: "runs/demo/agent/turn-001.json" }, "workflow", 300),
    ev("approval.requested", {
      approval_id: FAKE_APPROVAL_ID,
      action: "Hạ mức một cảnh báo",
      reason: `${FAKE_FILE}:${FAKE_LINE} (E2, đọc biến môi trường) đang ở Cần xem kỹ. Duyệt để hạ xuống Lưu ý; nhãn không đổi. Không chạy code.`,
    }, "agent:investigator", 400),
    { kind: "await-approval", approvalId: FAKE_APPROVAL_ID, timeoutMs: 600000 },
    ev("step.finished", { step: "investigate", status: "done", duration_ms: 3650 }, "workflow", 400),
    ev("step.started", { step: "guide" }, "workflow", 300),
    ev("tool.finished", { tool: "read_file", args_summary: "README.md (1-200)", status: "ok", duration_ms: 35 }, "agent:investigator", 700),
    ev("model.called", {
      model: "mo-hinh-demo",
      input_tokens: 1880,
      cache_read_tokens: 1302,
      cache_write_tokens: 0,
      output_tokens: 150,
      duration_ms: 2400,
      attempt: 1,
    }, "agent:investigator", 900),
    ev("step.finished", { step: "guide", status: "done", duration_ms: 2210 }, "workflow", 300),
    ev("step.started", { step: "verdict" }, "workflow", 300),
    ev("agent.finished", { agent: "investigator", stop_reason: "completed", turns: 3 }, "agent:investigator", 700),
    ev("verdict.decided", {
      label: "Cần xem kỹ",
      scanned: ["may-quet-demo 0.0 · 18 file"],
      not_scanned: [
        "Hành vi khi chạy: chưa chạy skill, chỉ đọc mã",
        "Code của thư viện phụ thuộc: không quét",
        "File nhị phân: không quét",
        "Lịch sử commit: không quét",
      ],
      errors: [],
    }, "workflow", 600),
    ev("step.finished", { step: "verdict", status: "done", duration_ms: 1100 }, "workflow", 300),
    ev("run.finished", { status: "done", reason: "completed" }, "workflow", 200),
  ];
}
