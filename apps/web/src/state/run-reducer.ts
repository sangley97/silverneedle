import type { SilverNeedleEvent, StopReason } from "@/domain/types";
import type { SourceTrust } from "@/domain/trust";
import { labelKeyFromText, STEP_ORDER, STEP_TEXT, STOP_REASON_TEXT, type LabelKey } from "@/domain/labels";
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

export interface RouteInfo {
  kind: "none" | "single" | "split" | "fallback";
  locations: number;
  workers: number;
  cap: number;
  notInvestigated: number;
}

export interface WorkerInfo {
  worker: number;
  file: string | null;
  line: number | null;
  status: "running" | "completed" | "partial" | "error" | "not_run" | "skipped";
  stopReason: StopReason | null;
  // Khi đang chạy: số lần gọi model đã thấy. Khi xong: số lượt agent báo.
  turns: number;
  lastAction: string | null;
  // Đang hoặc đã chạy lại từ đầu; số lượt và thao tác là của lần chạy lại.
  retried: boolean;
}

// Một lần chạy lại với hạn gấp đôi (plan.replanned).
export interface ReplanInfo {
  step: "scan" | "investigate";
  scanner: string | null;
  worker: number | null;
  reason: "timeout" | "max_turns" | "time_limit";
  oldLimit: number;
  newLimit: number;
}

export interface SummaryInfo {
  claims: { file: string; line: number; severity: string; text: string }[];
  deterministic: number;
  omitted: number;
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
  // Lượt bị ngắt vì app tắt: không phải lỗi, giao diện không hiện như lỗi.
  interrupted: boolean;
  lastSeq: number;
  steps: Record<string, "started" | "done" | "failed" | "skipped" | "stopped" | "interrupted">;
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
  // Bước điều tra nhiều agent. Lượt cũ không có các sự kiện này: route là null.
  route: RouteInfo | null;
  workers: WorkerInfo[];
  raised: number;
  replans: ReplanInfo[];
  summary: SummaryInfo | null;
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

// Lần chạy lại này còn đang diễn ra không. Máy quét chạy lại lần lượt sau khi cả bốn đã chạy một lần,
// nên chỉ lần chạy lại mới nhất của bước quét là đang chạy.
export function isRetrying(state: RunState, replan: ReplanInfo): boolean {
  if (state.status !== "running") return false;
  if (replan.step === "investigate") return state.workers.some((w) => w.worker === replan.worker && w.status === "running");
  const scans = state.replans.filter((r) => r.step === "scan");
  return state.steps.scan === "started" && scans[scans.length - 1] === replan;
}

const SCANNER_NAMES: Record<string, string> = {
  skillspector: "SkillSpector",
  gitleaks: "Gitleaks",
  "osv-scanner": "OSV-Scanner",
  install_check: "bộ kiểm tra lệnh cài đặt",
};

// "Đang thử lại với hạn dài hơn vì ..." khi lần chạy lại chưa xong.
export function replanText(replan: ReplanInfo, active: boolean): string {
  const who =
    replan.step === "scan" ? `${SCANNER_NAMES[replan.scanner ?? ""] ?? replan.scanner} hết giờ` :
    `agent ${replan.worker} ${replan.reason === "max_turns" ? "hết số lượt" : "hết giờ"}`;
  const unit = replan.reason === "max_turns" ? "lượt" : "giây";
  return `${active ? "Đang thử lại" : "Thử lại"} với hạn dài hơn vì ${who} (${replan.oldLimit} → ${replan.newLimit} ${unit}).`;
}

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
  interrupted: false,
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
  route: null,
  workers: [],
  raised: 0,
  replans: [],
  summary: null,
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

// Số của agent điều tra trong actor "agent:investigator:<n>", hoặc null.
function workerOf(actor: string): number | null {
  const found = /^agent:investigator:(\d+)$/.exec(actor);
  return found ? Number(found[1]) : null;
}

function updateWorker(workers: WorkerInfo[], worker: number | null, change: (w: WorkerInfo) => WorkerInfo): WorkerInfo[] {
  return worker === null ? workers : workers.map((w) => (w.worker === worker ? change(w) : w));
}

const newWorker = (worker: number, file: string | null = null, line: number | null = null): WorkerInfo => ({
  worker, file, line, status: "running", stopReason: null, turns: 0, lastAction: null, retried: false,
});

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
    case "run.resumed": {
      // Chạy tiếp mở lại lượt đã thất bại hoặc đã dừng: trạng thái quay về đang chạy. Bước được làm lại sẽ ghi
      // lại sự kiện của nó, nên bỏ kết quả cũ của các bước đó để không hiện hai lần.
      const from = STEP_ORDER.indexOf(e.data.from_step as (typeof STEP_ORDER)[number]);
      const redo = (step: (typeof STEP_ORDER)[number]) => from >= 0 && from <= STEP_ORDER.indexOf(step);
      const at = e.data.from_turn === null ? "" : `, lượt ${e.data.from_turn}`;
      const steps = Object.fromEntries(
        Object.entries(base.steps).filter(([step]) => !redo(step as (typeof STEP_ORDER)[number])),
      );
      return {
        ...line(`Chạy tiếp từ bước ${STEP_TEXT[e.data.from_step] ?? e.data.from_step}${at}`, "warn"),
        status: "running",
        finishReason: null,
        interrupted: false,
        steps,
        ...(redo("scan") ? { scanners: [], findings: [] } : {}),
        ...(redo("investigate")
          ? {
              findings: redo("scan") ? [] : base.findings.filter((f) => f.scanner !== "agent"),
              agentStop: null,
              agentTurns: 0,
              route: null,
              workers: [],
              raised: 0,
            }
          : {}),
        ...(redo("verdict") ? { verdict: null, summary: null } : {}),
        ...(redo("trust") ? { trust: null } : {}),
      };
    }
    case "run.finished": {
      const status: RunStatus = e.data.status;
      const text =
        status === "done"
          ? "Xong: đã có kết luận"
          : status === "stopped"
            ? "Đã dừng theo yêu cầu"
            : "Thất bại";
      // Only the API closes a run as "system", when it finds it still running at startup.
      const interrupted = status === "failed" && e.actor === "system";
      // A step still marked as started when the run ends did not finish: it is stopped, cut off or failed now.
      const ended = status === "stopped" ? "stopped" : interrupted ? "interrupted" : status === "failed" ? "failed" : null;
      const steps = ended
        ? Object.fromEntries(Object.entries(base.steps).map(([k, v]) => [k, v === "started" ? ended : v]))
        : base.steps;
      return { ...line(text, status === "done" ? "ok" : "warn"), status, finishReason: e.data.reason, interrupted, steps };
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
    case "route.decided": {
      const d = e.data;
      return {
        ...line(d.workers > 0 ? `Giao việc cho ${d.workers} agent điều tra` : "Không cần agent điều tra"),
        route: { kind: d.route, locations: d.locations, workers: d.workers, cap: d.cap, notInvestigated: d.not_investigated },
        workers: [],
      };
    }
    case "worker.started": {
      const d = e.data;
      const where = formatLocation(d.file, d.line);
      return {
        ...line(`Agent ${d.worker} bắt đầu${where ? ` ở ${where}` : ""}`),
        workers: [
          ...base.workers,
          { ...newWorker(d.worker, d.file, d.line), retried: base.replans.some((r) => r.worker === d.worker) },
        ].sort((a, b) => a.worker - b.worker),
      };
    }
    case "worker.finished": {
      const d = e.data;
      const known = base.workers.some((w) => w.worker === d.worker);
      const workers = known ? base.workers : [...base.workers, newWorker(d.worker)];
      const ok = d.status === "completed";
      return {
        ...line(`Agent ${d.worker} ${ok ? "xong" : "không hoàn tất"} sau ${d.turns} lượt`, ok ? "ok" : "warn"),
        workers: updateWorker(workers, d.worker, (w) => ({ ...w, status: d.status, stopReason: d.stop_reason, turns: d.turns })),
      };
    }
    case "plan.replanned": {
      const d = e.data;
      const replan: ReplanInfo = {
        step: d.step, scanner: d.scanner, worker: d.worker, reason: d.reason, oldLimit: d.old_limit, newLimit: d.new_limit,
      };
      return {
        ...line(replanText(replan, false), "warn"),
        replans: [...base.replans, replan],
        workers: updateWorker(base.workers, d.worker, (w) => ({ ...w, retried: true, turns: 0, lastAction: null })),
      };
    }
    case "summary.published":
      return {
        ...line("Đã có bản tóm tắt điều tra"),
        summary: { claims: e.data.claims, deterministic: e.data.deterministic, omitted: e.data.omitted },
      };
    case "finding.raised": {
      // The agent changed an existing finding. Update the matching entry, the newest one first.
      const d = e.data;
      base.raised = state.raised + 1;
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
        workers: updateWorker(base.workers, workerOf(e.actor), (w) => ({ ...w, turns: w.turns + 1 })),
      };
    case "tool.finished":
      return {
        ...line(`Công cụ ${e.data.tool}: ${e.data.args_summary}`, e.data.status === "error" ? "warn" : "normal"),
        workers: updateWorker(base.workers, workerOf(e.actor), (w) => ({ ...w, lastAction: e.data.args_summary })),
      };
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
