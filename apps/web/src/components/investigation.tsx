import type { ReactNode } from "react";
import { STOP_REASON_TEXT } from "@/domain/labels";
import { formatLocation } from "@/lib/location";
import { isRetrying, replanText, type RunState, type SummaryInfo, type WorkerInfo } from "@/state/run-reducer";
import type { Link } from "@/state/use-run";
import { cn } from "@/lib/utils";

// Khung này nói agent đã làm gì. Nó không quyết định nhãn, nên không dùng màu của bốn nhãn.

// Số câu tóm tắt hiện sẵn; nhiều hơn thì phần còn lại nằm trong khung bấm để mở.
const CLAIMS_SHOWN = 4;

function routeText(route: NonNullable<RunState["route"]>): string {
  const rest =
    route.notInvestigated > 0
      ? ` ${route.notInvestigated} chỗ còn lại chưa được agent xem (tối đa ${route.cap} agent mỗi lượt).`
      : "";
  if (route.kind === "none") return "Không có chỗ nào cần agent đọc thêm, nên không chạy agent điều tra.";
  if (route.kind === "single") return "1 chỗ cần xem, giao cho 1 agent.";
  if (route.kind === "fallback")
    return `Máy quét chưa xong nên chưa chắc đủ chỗ cần xem: chỉ giao chỗ nặng nhất cho 1 agent.${rest}`;
  return `${route.locations} chỗ cần xem, chia cho ${route.workers} agent.${rest}`;
}

const STATUS_TEXT: Record<WorkerInfo["status"], string> = {
  running: "Đang chạy",
  completed: "Xong",
  partial: "Dừng sớm",
  error: "Lỗi",
  not_run: "Không chạy",
  skipped: "Không chạy: hết ngân sách",
};

function WorkerColumn({ worker, running }: { worker: WorkerInfo; running: boolean }) {
  // Lượt đã kết thúc thì agent chưa báo xong không còn chạy nữa.
  const stopped = worker.status === "running" && !running;
  const retrying = worker.retried && worker.status === "running" && !stopped;
  const status = stopped ? "Đã dừng" : retrying ? "Đang thử lại" : STATUS_TEXT[worker.status];
  const bad = worker.status === "partial" || worker.status === "error";
  return (
    <li className="min-w-0 space-y-1 rounded-tag border border-[var(--line)] p-2.5">
      <p className="text-sm font-bold">Agent {worker.worker}</p>
      <p className="mono" title={formatLocation(worker.file, worker.line) ?? undefined}>
        {formatLocation(worker.file, worker.line) ?? "không gắn với file"}
      </p>
      <p className={cn("text-sm font-semibold", bad && "text-[var(--warn)]")}>
        {worker.status === "running" && !stopped && (
          <span aria-hidden="true" className="mr-1.5 inline-block size-2 animate-pulse rounded-full bg-[var(--blue)]" />
        )}
        {status}
        {worker.status === "partial" && worker.stopReason && (
          <span className="block font-normal">{STOP_REASON_TEXT[worker.stopReason] ?? worker.stopReason}</span>
        )}
      </p>
      <p className="text-xs text-[var(--soft)]">Số lượt: {worker.turns}</p>
      {worker.lastAction && (
        <p className="text-xs text-[var(--soft)] [overflow-wrap:anywhere]">Gần nhất: {worker.lastAction}</p>
      )}
    </li>
  );
}

// Mỗi lần chạy lại của một bước là một dòng.
export function ReplanLines({ state, step }: { state: RunState; step: "scan" | "investigate" }) {
  const replans = state.replans.filter((r) => r.step === step);
  if (replans.length === 0) return null;
  return (
    <ul className="space-y-1 pb-2" role="status">
      {replans.map((r, i) => (
        <li key={i} className={cn("text-sm", isRetrying(state, r) && "font-semibold text-[var(--warn)]")}>
          {replanText(r, isRetrying(state, r))}
        </li>
      ))}
    </ul>
  );
}

// Số mục sau khi gộp: phát hiện của máy quét giữ nguyên, mục agent thêm, mục agent nâng mức.
function mergeCounts(state: RunState) {
  const added = state.findings.filter((f) => f.scanner === "agent").length;
  const raised = state.raised;
  return { kept: Math.max(state.findings.length - added - raised, 0), added, raised };
}

// Nằm dưới bước điều tra ở trang Đang kiểm tra.
export function InvestigationDetail({ state }: { state: RunState }) {
  const { route, workers } = state;
  if (!route) return null;
  const merged = route.kind !== "none" && state.steps.investigate === "done" ? mergeCounts(state) : null;
  return (
    <div className="space-y-2 pb-3">
      <p className="text-sm">{routeText(route)}</p>
      <ReplanLines state={state} step="investigate" />
      {workers.length > 0 && (
        <ul
          className="grid gap-2"
          style={{ gridTemplateColumns: `repeat(${workers.length}, minmax(0, 1fr))` }}
          aria-label="Agent điều tra"
        >
          {workers.map((w) => (
            <WorkerColumn key={w.worker} worker={w} running={state.status === "running"} />
          ))}
        </ul>
      )}
      {merged && (
        <p className="text-sm">
          Sau khi gộp: giữ nguyên {merged.kept} mục, thêm {merged.added}, nâng mức {merged.raised}.
        </p>
      )}
    </div>
  );
}

function Claim({ claim }: { claim: SummaryInfo["claims"][number] }) {
  const where = `${claim.file}:${claim.line}`;
  // Câu do code dựng mở đầu bằng đúng mức và vị trí đã ghi ở dòng trên.
  const prefix = `${claim.severity} tại ${where}: `;
  const text = claim.text.startsWith(prefix) ? claim.text.slice(prefix.length) : claim.text;
  return (
    <li className="[overflow-wrap:anywhere]">
      <span className="mono block text-[var(--soft)]">
        {where} · {claim.severity}
      </span>
      {text}
    </li>
  );
}

const Claims = ({ claims }: { claims: SummaryInfo["claims"] }) => (
  <ul className="space-y-2">
    {claims.map((c) => (
      <Claim key={`${c.file}:${c.line}:${c.severity}`} claim={c} />
    ))}
  </ul>
);

function Summary({ summary }: { summary: SummaryInfo }) {
  const rest = summary.claims.slice(CLAIMS_SHOWN);
  return (
    <div className="space-y-2">
      <p className="text-xs text-[var(--soft)]">Tóm tắt do model viết, code đã đối chiếu; không quyết định nhãn.</p>
      <Claims claims={summary.claims.slice(0, CLAIMS_SHOWN)} />
      {rest.length > 0 && (
        <details>
          <summary className="cursor-pointer rounded-tag font-semibold">Xem thêm {rest.length} câu</summary>
          <div className="mt-2">
            <Claims claims={rest} />
          </div>
        </details>
      )}
      {summary.deterministic > 0 && (
        <p className="text-xs text-[var(--soft)]">
          {summary.deterministic} câu do code dựng vì không có câu của model đạt đối chiếu.
        </p>
      )}
      {summary.omitted > 0 && (
        <p className="text-xs text-[var(--soft)]">Còn {summary.omitted} phát hiện không nằm trong bản tóm tắt.</p>
      )}
    </div>
  );
}

// Vì sao lượt này không có bản tóm tắt. Không bao giờ để khung trống.
function noSummary(state: RunState, link: Link): string | null {
  const route = state.route!;
  if (route.kind === "none") return null; // câu về route đã nói đủ
  if (route.kind !== "split") return "Bản tóm tắt chỉ viết khi có từ 2 agent.";
  // Tóm tắt ghi trước bước kiểm tra nguồn, nên bước đó đã bắt đầu thì không còn gì để chờ.
  const passed = state.steps.trust !== undefined || state.steps.guide !== undefined;
  if (!passed && (state.status === "stopped" || state.status === "failed"))
    return state.interrupted
      ? "Không có bản tóm tắt: lượt bị ngắt trước khi viết xong."
      : "Không có bản tóm tắt: lượt dừng hoặc lỗi trước khi viết xong.";
  const verdictSeen = state.verdict !== null;
  const changesLabel = state.findings.some((f) => f.tier !== "note" && f.file !== null && f.line !== null);
  if (verdictSeen && !changesLabel)
    return "Không có bản tóm tắt: các phát hiện đều là lưu ý, không đổi nhãn, nên không có gì để tóm tắt.";
  if (!passed && (state.status === "running" || link !== "ended")) return "Đang viết bản tóm tắt…";
  if (!changesLabel)
    return "Không có bản tóm tắt: các phát hiện đều là lưu ý, không đổi nhãn, nên không có gì để tóm tắt.";
  return "Không có bản tóm tắt: lượt này không tạo được.";
}

const Fact = ({ term, children }: { term: string; children: ReactNode }) => (
  <div>
    <dt className="text-xs text-[var(--soft)]">{term}</dt>
    <dd className="text-lg font-bold tabular-nums">{children}</dd>
  </div>
);

// Khung "Điều tra" ở trang Kết quả. Lượt cũ không có sự kiện route.decided thì không có khung.
export function InvestigationBox({ state, link }: { state: RunState; link: Link }) {
  const { route, workers, summary } = state;
  if (!route) return null;
  const ran = workers.filter((w) => w.status !== "not_run" && w.status !== "skipped").length;
  const reason = summary ? null : noSummary(state, link);
  return (
    <section
      aria-labelledby="investigation-title"
      className="min-w-0 space-y-3 rounded-frame border border-[var(--line)] bg-[var(--surface)] p-[18px] text-sm"
    >
      <h2 id="investigation-title" className="text-[17px] font-bold">Điều tra</h2>
      <p>{routeText(route)}</p>
      {route.kind !== "none" && (
        <dl className="flex flex-wrap gap-x-8 gap-y-2">
          <Fact term="Agent đã chạy">{ran}</Fact>
          <Fact term="Chạy xong">{workers.filter((w) => w.status === "completed").length}</Fact>
          <Fact term="Chỗ chưa được agent xem">{route.notInvestigated}</Fact>
        </dl>
      )}
      {summary && <Summary summary={summary} />}
      {reason && <p>{reason}</p>}
    </section>
  );
}
