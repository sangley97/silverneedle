import { Link, useParams } from "react-router";
import { Alert } from "@/components/ui/alert";
import { LabelBadge } from "@/components/label-badge";
import { Coverage } from "@/components/coverage";
import { SkillList } from "@/components/skill-list";
import { useRun } from "@/state/use-run";
import { useGuide } from "@/state/use-guide";
import { GuideView } from "@/components/guide-view";
import { labelKeyFromText, PARTIAL_STOP_REASONS, STOP_REASON_TEXT } from "@/domain/labels";

export function ResultPage() {
  const { runId } = useParams();
  const { state, link, actionError } = useRun(runId);
  const guide = useGuide(runId, state.status);

  if (link === "missing" || link === "unreachable") {
    return (
      <Alert tone="bad" role="alert">
        {link === "missing" ? `Không tìm thấy lượt ${runId}.` : actionError}
      </Alert>
    );
  }

  // Kết luận đã có thì xem được ngay, dù bước hướng dẫn còn đang chạy.
  if (state.status === "running" && !state.verdict) {
    return (
      <>
        <Alert tone="info">
          Lượt này chưa xong, chưa có kết quả. <Link className="text-[var(--blue)] underline" to={`/runs/${runId}`}>Xem đang kiểm tra</Link>
        </Alert>
      </>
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

      <div className="grid gap-8 md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        <article className="space-y-5">
          <h1 className="text-3xl font-extrabold">Kết quả kiểm tra</h1>
          <p className="mono text-[var(--soft)]">{state.sourceUrl}</p>
          {state.commit && <SkillList sourceUrl={state.sourceUrl} commit={state.commit} skills={state.skills} total={state.skillsTotal} />}
          <GuideView guide={guide.guide} error={guide.error} label={label} />
          <div>
            <label htmlFor="qa" className="mb-1 block font-bold">Hỏi thêm về skill này</label>
            <input
              id="qa"
              disabled
              placeholder="Hỏi đáp chưa nối với mô hình trong bản này"
              className="w-full rounded-md border border-[var(--line)] bg-slate-100 px-3 py-2 text-sm"
            />
          </div>
        </article>

        <aside aria-labelledby="verdict-title" className="space-y-5 rounded-md border-2 border-[var(--ink)] bg-white p-5">
          <h2 id="verdict-title" className="text-sm font-bold text-[var(--soft)]">Nhãn bảo mật</h2>
          {label ? (
            <LabelBadge label={label} size="lg" />
          ) : loading ? (
            <p className="text-lg font-bold text-[var(--muted)]" role="status">Đang tải kết quả…</p>
          ) : (
            <p className="text-lg font-bold text-[var(--muted)]">Chưa có kết luận</p>
          )}
          <p className="text-sm text-[var(--soft)]">
            {label
              ? "Nhãn chỉ nói về phần đã quét ở dưới. Đây không phải lời cam kết về mọi rủi ro."
              : loading
                ? ""
                : "Lượt này không hoàn tất nên chưa có nhãn."}
          </p>
          <Coverage
            scanners={state.scanners}
            notScanned={v?.notScanned ?? []}
            findings={state.findings}
            label={label}
            errors={v?.errors ?? []}
          />
          {v && v.errors.length > 0 && (
            <Alert tone="bad">Lỗi khi quét: {v.errors.join("; ")}</Alert>
          )}
          {!label && state.status === "failed" && state.finishReason && (
            <Alert tone="bad">Lượt thất bại: {state.finishReason}</Alert>
          )}
          <p className="mono text-[var(--muted)]">commit {state.commit ?? "không rõ"}</p>
        </aside>
      </div>
    </>
  );
}
