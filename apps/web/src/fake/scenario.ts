import type { EventData, EventType } from "@/domain/types";

// Kịch bản giả cho một lượt kiểm tra. Mọi số liệu đều là dữ liệu minh hoạ.
export type ScriptItem =
  | { kind: "event"; type: EventType; data: unknown; actor: string; delayMs: number }
  | { kind: "await-approval"; approvalId: string; timeoutMs: number };

export const FAKE_COMMIT = "d95277f";
export const FAKE_LATEST_COMMIT = "d95277f";

export const SCENARIO_SOURCE_URL = "https://github.com/mvanhorn/last30days-skill";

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
    ev("step.started", { step: "scan_security" }, "workflow", 300),
    ev("scanner.finished", {
      scanner: "skillspector",
      version: "demo-0.0",
      status: "ok",
      duration_ms: 4200,
      scanned_count: 18,
      gaps: ["reference_missing: 2 tài liệu tham chiếu không có trong repo"],
    }, "scanner:skillspector", 1100),
    ev("finding.added", {
      scanner: "skillspector",
      rule_id: "E2",
      severity: "MEDIUM",
      kind: "credential_access",
      tier: "review",
      file: "lib/chrome_cookies.py",
      line: 42,
    }, "scanner:skillspector", 500),
    ev("step.finished", { step: "scan_security", status: "done", duration_ms: 4900 }, "workflow", 300),
    ev("step.started", { step: "read_docs" }, "workflow", 500),
    ev("tool.finished", { tool: "read_file", args_summary: "README.md (1-200)", status: "ok", duration_ms: 35 }, "agent:investigator", 700),
    ev("model.called", {
      model: "mo-hinh-demo",
      input_tokens: 2140,
      cache_read_tokens: 1302,
      cache_write_tokens: 0,
      output_tokens: 186,
      duration_ms: 3100,
      attempt: 1,
    }, "agent:investigator", 900),
    ev("tool.finished", { tool: "grep", args_summary: "\"cookie\" trong lib/", status: "ok", duration_ms: 22 }, "agent:investigator", 500),
    ev("step.finished", { step: "read_docs", status: "done", duration_ms: 2210 }, "workflow", 300),
    ev("step.started", { step: "compare" }, "workflow", 300),
    ev("tool.blocked", { tool: "run_shell", args_summary: "chạy lệnh đọc cookie", rule: "cần duyệt" }, "agent:investigator", 500),
    ev("approval.requested", {
      approval_id: "apr_cookie_01",
      action: "Chạy lệnh đọc cookie trình duyệt",
      reason: "Cần biết phần đọc cookie có chạy khi người dùng không đồng ý không",
    }, "agent:investigator", 400),
    { kind: "await-approval", approvalId: "apr_cookie_01", timeoutMs: 600000 },
    ev("step.finished", { step: "compare", status: "done", duration_ms: 3650 }, "workflow", 400),
    ev("step.started", { step: "verify" }, "workflow", 300),
    ev("agent.finished", { agent: "investigator", stop_reason: "completed", turns: 3 }, "agent:investigator", 700),
    ev("verdict.decided", {
      label: "Cần xem kỹ",
      scanned: ["skillspector 0.0 · 18 file"],
      not_scanned: [
        "Hành vi khi chạy: chưa chạy skill, chỉ đọc mã",
        "Code của thư viện phụ thuộc: không quét",
        "File nhị phân: không quét",
        "Lịch sử commit: không quét",
      ],
      errors: [],
    }, "workflow", 600),
    ev("step.finished", { step: "verify", status: "done", duration_ms: 1100 }, "workflow", 300),
    ev("run.finished", { status: "done", reason: "completed" }, "workflow", 200),
  ];
}
