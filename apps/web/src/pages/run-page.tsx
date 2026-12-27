import { Link, useParams } from "react-router";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { StepsList } from "@/components/steps-list";
import { EventLog } from "@/components/event-log";
import { ScanHint } from "@/components/scan-hint";
import { ApprovalCard } from "@/components/approval-card";
import { useRun } from "@/state/use-run";
import { isQueued, pendingApprovals } from "@/state/run-reducer";
import { STOP_REASON_TEXT } from "@/domain/labels";

const LINK_TEXT = {
  connecting: "Đang kết nối",
  open: "Đang nhận sự kiện",
  reconnecting: "Mất kết nối, đang nối lại. Sự kiện đã nhận không bị lặp.",
  ended: "Lượt đã kết thúc",
  missing: "Không tìm thấy lượt này",
  unreachable: "Không kết nối được tới API",
} as const;

const fmt = (n: number) => n.toLocaleString("vi-VN");

export function RunPage() {
  const { runId } = useParams();
  const { state, link, actionError, stop, answer } = useRun(runId);

  if (link === "missing" || link === "unreachable") {
    return (
      <>
        <Alert tone="bad" role="alert">
          {link === "missing" ? `Không tìm thấy lượt ${runId}.` : actionError}
        </Alert>
        <p className="mt-4"><Link className="text-[var(--blue)] underline" to="/">Quay lại trang kiểm tra</Link></p>
      </>
    );
  }

  const running = state.status === "running";
  const pending = pendingApprovals(state);
  const stopLabel = state.agentStop && state.agentStop !== "completed" ? STOP_REASON_TEXT[state.agentStop] : null;

  return (
    <>
      <div className="mb-2 flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-extrabold">Đang kiểm tra</h1>
        <span className="rounded-md bg-white px-2 py-0.5 text-sm" aria-live="polite">
          {running ? "Đang chạy" : state.status === "done" ? "Xong" : state.status === "stopped" ? "Đã dừng" : "Thất bại"}
        </span>
      </div>
      <p className="mono mb-4 text-[var(--soft)]">{state.sourceUrl || "…"}</p>
      {(state.status === "failed" || state.status === "stopped") && state.finishReason && (
        <Alert tone="bad" role="status" className="mb-4">
          Lý do: {state.finishReason}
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

      <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]">
        <div className="space-y-4">
          <p className="text-sm text-[var(--soft)]">
            {state.verdict
              ? `Đã có kết luận: ${state.verdict.label}. ${running ? "Hướng dẫn vẫn đang được viết." : "Mở kết quả để xem nhãn."}`
              : running
                ? "Bạn có thể rời trang; lượt vẫn chạy."
                : state.status === "done"
                  ? "Đã xong. Mở kết quả để xem nhãn."
                  : "Lượt không còn chạy."}
          </p>
          <StepsList steps={state.steps} />

          <dl className="grid grid-cols-2 gap-3 rounded-md border border-[var(--line)] bg-white p-4 text-sm">
            <div><dt className="text-[var(--muted)]">Lượt mô hình</dt><dd className="font-bold">{fmt(state.modelCalls)}</dd></div>
            <div><dt className="text-[var(--muted)]">Lượt agent</dt><dd className="font-bold">{fmt(state.agentTurns)}</dd></div>
            <div><dt className="text-[var(--muted)]">Token vào (kể cả cache)</dt><dd className="font-bold">{fmt(state.inputTokens + state.cacheTokens)}</dd></div>
            <div><dt className="text-[var(--muted)]">Token ra</dt><dd className="font-bold">{fmt(state.outputTokens)}</dd></div>
          </dl>

          {pending.map((a) => (
            <ApprovalCard key={a.approvalId} approval={a} onAnswer={answer} />
          ))}

          <div className="flex flex-wrap gap-3">
            <Button variant="danger" onClick={stop} disabled={!running}>
              Dừng
            </Button>
            {state.verdict && (
              <Link
                to={`/runs/${runId}/result`}
                className="inline-flex items-center rounded-md bg-[var(--blue)] px-4 py-2 text-sm font-semibold text-white"
              >
                Xem kết quả
              </Link>
            )}
          </div>
        </div>

        <section aria-labelledby="log-title">
          <div className="mb-2 flex items-baseline justify-between">
            <h2 id="log-title" className="text-base font-bold">Diễn biến</h2>
            <span className="text-xs text-[var(--muted)]">
              {LINK_TEXT[link]} · seq {state.lastSeq}
            </span>
          </div>
          {state.steps.scan === "started" && <ScanHint startedAt={state.scanStartedAt} />}
          <EventLog lines={state.log} waiting={isQueued(state)} />
        </section>
      </div>
    </>
  );
}
