import type { SilverNeedleEvent, StopReason } from "@/domain/types";
import type { SourceTrust } from "@/domain/trust";
import { labelKeyFromText, STEP_TEXT, STOP_REASON_TEXT, type LabelKey } from "@/domain/labels";
import { formatLocation, formatOptional } from "@/lib/location";

export type Tone = "normal" | "ok" | "warn" | "bad";
export type RunStatus = "running" | "done" | "failed" | "stopped";

export interface LogLine {
  seq: number;
  text: string;
  tone: Tone;
}

export interface ScannerInfo {
  scanner: string;
  version: string;
  status: string;
  scannedCount: number;
  gaps: string[];
}

export interface FindingInfo {
  seq: number;
  scanner: string;
  ruleId: string;
  severity: string;
  kind: string;
  tier: "block" | "review" | "note";
  file: string | null;
  line: number | null;
  // Only for a note: one Vietnamese sentence saying what it is and why it does not change the label.
  note: string | null;
}

export interface ApprovalInfo {
  approvalId: string;
  action: string;
  reason: string;
  decision: "approve" | "deny" | null;
}

export interface VerdictInfo {
  label: string;
  scanned: string[];
  notScanned: string[];
  errors: string[];
}

export interface RunState {
  runId: string | null;
  sourceUrl: string;
  kind: "skill" | "plugin" | "repo" | null;
  commit: string | null;
  latestCommit: string | null;
  // Folders with a SKILL.md in the repo ("." is the root). Empty for a folder link.
  skills: string[];
  skillsTotal: number;
  // Lúc bắt đầu quét (ms), để giao diện hiện thời gian đã chạy.
  scanStartedAt: number | null;
  status: RunStatus;
  finishReason: string | null;
  lastSeq: number;
  steps: Record<string, "started" | "done" | "failed" | "skipped" | "stopped">;
  log: LogLine[];
  scanners: ScannerInfo[];
  findings: FindingInfo[];
  modelCalls: number;
  inputTokens: number;
  cacheTokens: number;
  outputTokens: number;
  toolsBlocked: number;
  agentStop: StopReason | null;
  agentTurns: number;
  approvals: ApprovalInfo[];
  verdict: VerdictInfo | null;
  // Số liệu về nguồn (source.trust). Null khi lượt không có sự kiện này.
  trust: SourceTrust | null;
}

export const LOG_LIMIT = 300;

// Màu của dòng "Kết luận" trong nhật ký đi theo nhãn.
const VERDICT_TONE: Record<LabelKey, Tone> = {
  NOT_RECOMMENDED: "bad",
  REVIEW: "warn",
  NO_ISSUES_SEEN: "ok",
  INSUFFICIENT: "normal",
};

// Lượt đang chạy mà chưa có bước nào bắt đầu: nó đang chờ tới lượt (tối đa 2 lượt chạy cùng lúc).
export function isQueued(state: RunState): boolean {
  return state.status === "running" && Object.keys(state.steps).length === 0;
}

export const initialRunState: RunState = {
  runId: null,
  sourceUrl: "",
  kind: null,
  commit: null,
  latestCommit: null,
  skills: [],
  skillsTotal: 0,
  scanStartedAt: null,
  status: "running",
  finishReason: null,
  lastSeq: 0,
  steps: {},
  log: [],
  scanners: [],
  findings: [],
  modelCalls: 0,
  inputTokens: 0,
  cacheTokens: 0,
  outputTokens: 0,
  toolsBlocked: 0,
  agentStop: null,
  agentTurns: 0,
  approvals: [],
  verdict: null,
  trust: null,
};

export type RunAction =
  | { type: "reset"; runId: string; sourceUrl: string }
  | { type: "snapshot"; commit: string | null; latestCommit: string | null; status: RunStatus; kind: RunState["kind"] }
  | { type: "event"; event: SilverNeedleEvent };

export function pendingApprovals(state: RunState): ApprovalInfo[] {
  return state.approvals.filter((a) => a.decision === null);
}

// Gộp các dòng giống nhau kèm số lượng, dùng cho danh sách phủ.
export function groupCounts(lines: string[]): { text: string; count: number }[] {
  const map = new Map<string, number>();
  for (const l of lines) map.set(l, (map.get(l) ?? 0) + 1);
  return [...map.entries()].map(([text, count]) => ({ text, count }));
}

export function runReducer(state: RunState, action: RunAction): RunState {
  switch (action.type) {
    case "reset":
      return { ...initialRunState, runId: action.runId, sourceUrl: action.sourceUrl };
    case "snapshot":
      return {
        ...state,
        commit: action.commit,
        latestCommit: action.latestCommit,
        status: action.status,
        kind: action.kind,
      };
    case "event":
      return applyEvent(state, action.event);
  }
}

// Sự kiện có seq <= lastSeq đã áp dụng rồi (do phát lại khi nối lại) nên bỏ qua.
function findLastIndex<T>(items: T[], pred: (item: T) => boolean): number {
  for (let i = items.length - 1; i >= 0; i--) if (pred(items[i])) return i;
  return -1;
}

function applyEvent(state: RunState, e: SilverNeedleEvent): RunState {
  if (e.seq <= state.lastSeq) return state;
  const base: RunState = { ...state, lastSeq: e.seq };
  const line = (text: string, tone: Tone = "normal"): RunState => ({
    ...base,
    log: [...base.log, { seq: e.seq, text, tone }].slice(-LOG_LIMIT),
  });

  switch (e.type) {
    case "run.created":
      return line(`Tạo lượt kiểm tra cho ${e.data.source_url}`);
    case "source.fetched":
      return {
        ...line(`Đã tải repo ở commit ${e.data.commit.slice(0, 12)}: ${e.data.files} file`),
        commit: e.data.commit,
        skills: e.data.skills ?? [],
        skillsTotal: e.data.skills_total ?? (e.data.skills ?? []).length,
      };
    case "source.trust":
      return { ...base, trust: e.data };
    case "run.resumed":
      // Chạy tiếp mở lại lượt đã thất bại hoặc đã dừng: trạng thái quay về đang chạy.
      return {
        ...line(`Chạy tiếp từ bước ${e.data.from_step}, lượt ${formatOptional(e.data.from_turn)}`, "warn"),
        status: "running",
        finishReason: null,
        agentStop: null,
        agentTurns: 0,
      };
    case "run.finished": {
      const status: RunStatus = e.data.status;
      const text =
        status === "done"
          ? "Xong: đã có kết luận"
          : status === "stopped"
            ? "Đã dừng theo yêu cầu"
            : "Thất bại";
      // A step still marked as started when the run ends did not finish: it is stopped or failed now.
      const ended = status === "stopped" ? "stopped" : status === "failed" ? "failed" : null;
      const steps = ended
        ? Object.fromEntries(Object.entries(base.steps).map(([k, v]) => [k, v === "started" ? ended : v]))
        : base.steps;
      return { ...line(text, status === "done" ? "ok" : "warn"), status, finishReason: e.data.reason, steps };
    }
    case "step.started":
      return {
        ...line(`Bắt đầu: ${STEP_TEXT[e.data.step] ?? e.data.step}`),
        steps: { ...base.steps, [e.data.step]: "started" },
        ...(e.data.step === "scan" ? { scanStartedAt: Date.parse(e.ts) || Date.now() } : {}),
      };
    case "step.finished":
      return {
        ...line(
          `${e.data.status === "done" ? "Xong" : e.data.status === "failed" ? "Lỗi" : "Bỏ qua"}: ${STEP_TEXT[e.data.step] ?? e.data.step}`,
          e.data.status === "failed" ? "bad" : "normal",
        ),
        steps: { ...base.steps, [e.data.step]: e.data.status },
      };
    case "scanner.finished": {
      const info: ScannerInfo = {
        scanner: e.data.scanner,
        version: e.data.version,
        status: e.data.status,
        scannedCount: e.data.scanned_count,
        gaps: e.data.gaps,
      };
      return {
        ...line(`Máy quét ${e.data.scanner} ${e.data.status === "ok" ? "xong" : "không hoàn tất"}: ${e.data.scanned_count} file`, e.data.status === "ok" ? "normal" : "warn"),
        scanners: [...base.scanners, info],
      };
    }
    case "finding.raised": {
      // The agent changed an existing finding. Update the matching entry, the newest one first.
      const d = e.data;
      const idx = findLastIndex(base.findings, (f) => f.scanner === d.scanner && f.ruleId === d.rule_id && f.file === d.file && f.line === d.line);
      const tone: Tone = d.to_tier === "block" ? "bad" : d.to_tier === "review" ? "warn" : "normal";
      const where = formatLocation(d.file, d.line);
      const text = `Agent nâng ${d.rule_id} từ ${d.from_severity} lên ${d.to_severity}${where ? ` ở ${where}` : ""}: ${d.reason}`;
      if (idx < 0) return line(text, tone);
      const findings = base.findings.slice();
      // The reason is already a Vietnamese sentence from core (rule meaning first, then "Agent ghi: ..."),
      // so the reader sees who decided and why without a second prefix.
      const note = d.reason;
      findings[idx] = { ...findings[idx], severity: d.to_severity, tier: d.to_tier, note };
      return { ...line(text, tone), findings };
    }
    case "finding.added": {
      const tone: Tone = e.data.tier === "block" ? "bad" : e.data.tier === "review" ? "warn" : "normal";
      const f: FindingInfo = {
        seq: e.seq,
        scanner: e.data.scanner,
        ruleId: e.data.rule_id,
        severity: e.data.severity,
        kind: e.data.kind,
        tier: e.data.tier,
        file: e.data.file,
        line: e.data.line,
        note: e.data.note,
      };
      const where = formatLocation(e.data.file, e.data.line);
      return {
        ...line(`Phát hiện ${e.data.rule_id} (${e.data.severity})${where ? ` ở ${where}` : ""}`, tone),
        findings: [...base.findings, f],
      };
    }
    case "model.called":
      return {
        ...line(`Gọi mô hình ${e.data.model} (lần thử ${e.data.attempt})`),
        modelCalls: base.modelCalls + 1,
        inputTokens: base.inputTokens + e.data.input_tokens,
        cacheTokens: base.cacheTokens + e.data.cache_read_tokens + e.data.cache_write_tokens,
        outputTokens: base.outputTokens + e.data.output_tokens,
      };
    case "tool.finished":
      return line(`Công cụ ${e.data.tool}: ${e.data.args_summary}`, e.data.status === "error" ? "warn" : "normal");
    case "tool.blocked":
      return { ...line(`Chặn ${e.data.tool}: ${e.data.rule}`, "warn"), toolsBlocked: base.toolsBlocked + 1 };
    case "agent.finished": {
      const stopText = STOP_REASON_TEXT[e.data.stop_reason] ?? e.data.stop_reason;
      const tone: Tone = e.data.stop_reason === "completed" ? "ok" : "warn";
      // Only the investigator's stop changes the verdict's coverage. The guide agents stop without affecting it.
      if (e.data.agent !== "investigator") return line(`Viết hướng dẫn, ${e.data.agent}: ${stopText}`, tone);
      return {
        ...line(`Agent dừng: ${stopText}`, tone),
        // Several investigators can finish. One that stopped early stays visible after a later one completes.
        agentStop: base.agentStop && base.agentStop !== "completed" ? base.agentStop : e.data.stop_reason,
        agentTurns: base.agentTurns + e.data.turns,
      };
    }
    case "handoff.requested":
      return line(`Cần bạn xem tiếp: ${e.data.reason}`, "warn");
    case "approval.requested":
      return {
        ...line(`Chờ bạn duyệt: ${e.data.action}`, "warn"),
        approvals: [
          ...base.approvals,
          { approvalId: e.data.approval_id, action: e.data.action, reason: e.data.reason, decision: null },
        ],
      };
    case "approval.resolved":
      return {
        ...line(`Bạn đã ${e.data.decision === "approve" ? "duyệt" : "từ chối"}: ${e.data.action}`),
        approvals: base.approvals.map((a) =>
          a.approvalId === e.data.approval_id ? { ...a, decision: e.data.decision } : a,
        ),
      };
    case "checkpoint.saved":
      return line(`Đã lưu điểm chạy tiếp (bước ${e.data.step}, lượt ${formatOptional(e.data.turn)})`);
    case "verdict.decided":
      return {
        ...line(`Kết luận: ${e.data.label}`, VERDICT_TONE[labelKeyFromText(e.data.label)]),
        verdict: {
          label: e.data.label,
          scanned: e.data.scanned,
          notScanned: e.data.not_scanned,
          errors: e.data.errors,
        },
      };
    default:
      return base;
  }
}
