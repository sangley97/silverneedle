import { Link, useParams } from "react-router";
import { Alert } from "@/components/ui/alert";
import { Button, buttonVariants } from "@/components/ui/button";
import { StepsList } from "@/components/steps-list";
import { InvestigationDetail, ReplanLines } from "@/components/investigation";
import { EventLog } from "@/components/event-log";
import { ScanHint } from "@/components/scan-hint";
import { ApprovalCard } from "@/components/approval-card";
import { useRun, type Link as Connection } from "@/state/use-run";
import { isQueued, pendingApprovals, type RunState } from "@/state/run-reducer";
import { LABEL_STYLE, labelKeyFromText, STEP_ORDER, STOP_REASON_TEXT } from "@/domain/labels";
import { linkText } from "@/domain/library";
import { cn } from "@/lib/utils";

const LINK_TEXT = {
  connecting: "Đang kết nối",
  open: "Đang nhận sự kiện",
  reconnecting: "Mất kết nối, đang nối lại. Sự kiện đã nhận không bị lặp.",
  ended: "Lượt đã kết thúc",
  missing: "Không tìm thấy lượt này",
  unreachable: "Không kết nối được tới API",
} as const;

const RESUME_REASON = "App bị tắt khi lượt đang chạy. Bấm Chạy tiếp để làm nốt phần còn lại.";

const fmt = (n: number) => n.toLocaleString("vi-VN");

const STEP_TITLE: Record<string, string> = {
  fetch: "Đang tải repo",
  scan: "Đang quét",
  investigate: "Đang điều tra cảnh báo",
  verdict: "Đang kết luận",
  trust: "Đang kiểm tra nguồn",
  guide: "Đang viết hướng dẫn",
};

function runTitle(state: RunState, link: Connection): string {
  // Chưa đọc được gì về lượt thì chưa biết nó đang chờ hay đã xong.
  if (!state.sourceUrl && link === "connecting") return "Đang tải lượt kiểm tra";
  if (state.status === "done") return "Đã kiểm tra xong";
  if (state.status === "stopped") return "Đã dừng";
  if (state.status === "failed") return state.interrupted ? "Lượt bị ngắt" : "Lượt thất bại";
  if (isQueued(state)) return "Đang chờ tới lượt";
  const current = STEP_ORDER.find((id) => state.steps[id] === "started");
  return current ? STEP_TITLE[current] : "Đang kiểm tra";
}

export function RunPage() {
  const { runId } = useParams();
  const { state, link, actionError, stop, answer, offer, resume } = useRun(runId);

  if (link === "missing" || link === "unreachable") {
    return (
      <>
        <Alert tone="bad" role="alert">
          {link === "missing" ? `Không tìm thấy lượt ${runId}.` : actionError}
        </Alert>
        <p className="mt-4"><Link className="font-semibold underline" to="/">Quay lại trang kiểm tra</Link></p>
      </>
    );
  }

  const running = state.status === "running";
  const pending = pendingApprovals(state);
  const stopLabel = state.agentStop && state.agentStop !== "completed" ? STOP_REASON_TEXT[state.agentStop] : null;

  const verdictStyle = state.verdict ? LABEL_STYLE[labelKeyFromText(state.verdict.label)] : null;

  return (
    <>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-[clamp(26px,4.4vw,38px)] font-bold tracking-tight" aria-live="polite">
            {runTitle(state, link)}
          </h1>
          <p className="mono mt-1 text-[var(--soft)]" title={state.sourceUrl || undefined}>
            {state.sourceUrl ? linkText(state.sourceUrl) : "…"}
          </p>
        </div>
        <div className="flex w-full gap-2 min-[480px]:w-auto">
          {running && (
            <Button variant="outline" onClick={stop} className="flex-1">
              Dừng
            </Button>
          )}
          {offer?.kind === "resume" && state.status === "failed" && (
            <Button onClick={resume} className="flex-1">
              Chạy tiếp
            </Button>
          )}
          {state.verdict && (
            <Link to={`/runs/${runId}/result`} className={cn(buttonVariants(), "flex-1")}>
              Xem kết quả
            </Link>
          )}
        </div>
      </div>

      {/* Khung luôn có sẵn để trình đọc màn hình đọc được dải nhãn lúc nó xuất hiện. */}
      <div role="status">
        {state.verdict && verdictStyle && (
          <p className={cn("mb-4 flex gap-2 rounded-frame px-4 py-3 font-medium", verdictStyle.className)}>
            <span aria-hidden="true">{verdictStyle.icon}</span>
            <span>
              Đã có nhãn: {state.verdict.label}.
              {running && " Bạn xem được ngay, hướng dẫn sẽ hiện sau."}
            </span>
          </p>
        )}
      </div>
      {(state.status === "failed" || state.status === "stopped") && state.finishReason && (
        <Alert tone={state.interrupted ? "warn" : "bad"} role="status" className="mb-4">
          Lý do: {state.interrupted && offer?.kind === "resume" ? RESUME_REASON : state.finishReason}
        </Alert>
      )}

      {offer?.kind === "rescan" && state.status === "failed" && (
        <Alert tone="warn" role="status" className="mb-4">
          Không chạy tiếp được: {offer.reason}. <Link to="/" className="underline">Kiểm tra lại từ đầu</Link>
        </Alert>
      )}

      {link === "reconnecting" && (
        <Alert tone="warn" role="status" className="mb-4">
          {LINK_TEXT.reconnecting}
        </Alert>
      )}
      {actionError && (
        <Alert tone="bad" role="alert" className="mb-4">
          {actionError}
        </Alert>
      )}
      {stopLabel && !running && (
        <Alert tone="warn" className="mb-4">
          Agent dừng sớm: {stopLabel}. Kết luận chỉ dựa trên phần đã kiểm tra.
        </Alert>
      )}
      {pending.map((a) => (
        <div key={a.approvalId} className="mb-4">
          <ApprovalCard approval={a} onAnswer={answer} />
        </div>
      ))}

      {/* Có từ 2 agent thì cột các bước rộng hơn để mỗi agent có một cột đọc được. */}
      <div
        className={cn(
          "grid items-start gap-5",
          state.workers.length > 1 ? "md:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]" : "md:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]",
        )}
      >
        <StepsList
          steps={state.steps}
          running={running}
          details={{
            scan: state.replans.some((r) => r.step === "scan") && <ReplanLines state={state} step="scan" />,
            investigate: state.route && <InvestigationDetail state={state} />,
          }}
        />

        <section aria-labelledby="log-title" className="min-w-0 rounded-frame bg-[var(--gun)] p-[18px] text-[var(--on-gun)]">
          <h2 id="log-title" className="text-[17px] font-bold">Agent đang làm gì</h2>
          <p className="mt-1 text-sm text-[var(--soft-on-gun)]">
            {running
              ? "Bạn có thể rời trang, lượt vẫn chạy."
              : state.verdict
                ? "Mở kết quả để xem nhãn và bằng chứng."
                : state.status === "done"
                  ? "Đã xong. Mở kết quả để xem nhãn."
                  : "Lượt không còn chạy."}
          </p>
          <p className="mt-1 text-xs text-[var(--soft-on-gun)]">
            {LINK_TEXT[link]} · seq {state.lastSeq}
          </p>
          {state.steps.scan === "started" && <ScanHint startedAt={state.scanStartedAt} />}
          <EventLog lines={state.log} waiting={isQueued(state)} />

          <details className="mt-4 text-sm">
            <summary className="cursor-pointer rounded-tag">Chi tiết kỹ thuật</summary>
            <dl className="mt-3 grid grid-cols-2 gap-3">
              <div><dt className="text-[var(--soft-on-gun)]">Lượt gọi model</dt><dd className="font-semibold tabular-nums">{fmt(state.modelCalls)}</dd></div>
              <div><dt className="text-[var(--soft-on-gun)]">Lượt agent</dt><dd className="font-semibold tabular-nums">{fmt(state.agentTurns)}</dd></div>
              <div><dt className="text-[var(--soft-on-gun)]">Token vào (kể cả cache)</dt><dd className="font-semibold tabular-nums">{fmt(state.inputTokens + state.cacheTokens)}</dd></div>
              <div><dt className="text-[var(--soft-on-gun)]">Token ra</dt><dd className="font-semibold tabular-nums">{fmt(state.outputTokens)}</dd></div>
            </dl>
          </details>
        </section>
      </div>
    </>
  );
}
