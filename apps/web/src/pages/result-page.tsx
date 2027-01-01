import { Link, useParams } from "react-router";
import { Alert } from "@/components/ui/alert";
import { VerdictBand } from "@/components/verdict-band";
import { ReasonsBox, ScopeBox } from "@/components/coverage";
import { SkillList } from "@/components/skill-list";
import { useRun } from "@/state/use-run";
import { useGuide } from "@/state/use-guide";
import { GuideView } from "@/components/guide-view";
import { QaPanel } from "@/components/qa-panel";
import { TrustBox } from "@/components/trust-box";
import { InvestigationBox } from "@/components/investigation";
import { labelKeyFromText, PARTIAL_STOP_REASONS, STOP_REASON_TEXT } from "@/domain/labels";

export function ResultPage() {
  const { runId } = useParams();
  const { state, link, actionError } = useRun(runId);
  const guide = useGuide(runId, state.status);

  if (link === "missing" || link === "unreachable") {
    return (
      <div className="wrap py-8">
        <Alert tone="bad" role="alert">
          {link === "missing" ? `Không tìm thấy lượt ${runId}.` : actionError}
        </Alert>
      </div>
    );
  }

  // Kết luận đã có thì xem được ngay, dù bước hướng dẫn còn đang chạy.
  if (state.status === "running" && !state.verdict) {
    return (
      <div className="wrap py-8">
        <Alert tone="info">
          Lượt này chưa xong, chưa có kết quả. <Link className="font-semibold underline" to={`/runs/${runId}`}>Xem đang kiểm tra</Link>
        </Alert>
      </div>
    );
  }

  const v = state.verdict;
  // Lượt dừng hoặc lỗi chưa có verdict: không gán nhãn "Chưa đủ thông tin".
  const label = v ? labelKeyFromText(v.label) : null;
  // Khi mới mở trang, snapshot có thể đã báo xong trong khi sự kiện chưa được phát lại xong.
  const loading = !v && link !== "ended";
  const stale = state.commit && state.latestCommit && state.commit !== state.latestCommit;
  const partial = state.agentStop !== null && PARTIAL_STOP_REASONS.has(state.agentStop);

  return (
    <>
      <VerdictBand
        label={label}
        loading={loading}
        failure={state.status === "failed" ? state.finishReason : null}
        interrupted={state.interrupted}
        sourceUrl={state.sourceUrl}
        commit={state.commit}
        facts={{
          warnings: state.findings.filter((f) => f.tier !== "note").length,
          notes: state.findings.filter((f) => f.tier === "note").length,
          scannersDone: state.scanners.filter((s) => s.status === "ok").length,
          scanners: state.scanners.length,
        }}
        warnings={
          <>
            {stale && (
              <Alert tone="warn" className="mb-4">
                Repo đã có commit mới ({state.latestCommit}). Kết quả này là cho commit {state.commit}; hãy kiểm tra lại trước khi cài.
              </Alert>
            )}
            {partial && (
              <Alert tone="warn" className="mb-4">
                Agent dừng sớm: {STOP_REASON_TEXT[state.agentStop!]}. Kết luận chỉ dựa trên phần đã kiểm tra.
              </Alert>
            )}
          </>
        }
      />

      <div className="wrap space-y-5 pb-10 pt-5">
        <div className="grid items-start gap-3.5 md:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)]">
          <ReasonsBox notScanned={v?.notScanned ?? []} findings={state.findings} label={label} errors={v?.errors ?? []} />
          <ScopeBox scanners={state.scanners} notScanned={v?.notScanned ?? []} />
        </div>
        <InvestigationBox state={state} link={link} />
        {v && (
          <TrustBox trust={state.trust} step={state.steps.trust} guideStep={state.steps.guide} status={state.status} link={link} />
        )}
        {/* Trên điện thoại hỏi đáp nằm sau hướng dẫn và không dính. */}
        <div className="grid items-start gap-5 md:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
          <article className="min-w-0 space-y-5">
            {state.commit && <SkillList sourceUrl={state.sourceUrl} commit={state.commit} skills={state.skills} total={state.skillsTotal} />}
            {/* Chưa phát lại xong thì chưa biết nhãn, nên chưa hiện hướng dẫn. */}
            <GuideView guide={loading ? null : guide.guide} error={guide.error} label={label} />
          </article>
          <aside className="min-w-0 rounded-frame border border-[var(--line)] bg-[var(--surface)] p-[18px] md:sticky md:top-4 md:max-h-[calc(100vh-2rem)] md:overflow-y-auto">
            <QaPanel runId={runId ?? ""} enabled={Boolean(v) && Boolean(runId)} />
          </aside>
        </div>
      </div>
    </>
  );
}
