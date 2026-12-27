import { Link, useParams } from "react-router";
import { FakeBanner } from "@/components/fake-banner";
import { Alert } from "@/components/ui/alert";
import { LabelBadge } from "@/components/label-badge";
import { Coverage } from "@/components/coverage";
import { useRun } from "@/state/use-run";
import { labelKeyFromText, PARTIAL_STOP_REASONS, STOP_REASON_TEXT } from "@/domain/labels";

// Hướng dẫn đi kèm kết quả. Đây là nội dung giả để thử bố cục.
const GUIDE = {
  useWhen: ["Bạn cần biết người dùng đang nói gì về một chủ đề gần đây"],
  notFor: ["Bạn cần số liệu chính thức"],
};

export function ResultPage() {
  const { runId } = useParams();
  const { state, link } = useRun(runId);

  if (link === "missing") {
    return (
      <>
        <FakeBanner />
        <Alert tone="bad" role="alert">Không tìm thấy lượt {runId}.</Alert>
      </>
    );
  }

  if (state.status === "running") {
    return (
      <>
        <FakeBanner />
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
      <FakeBanner />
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
          <section aria-labelledby="g-use">
            <h2 id="g-use" className="font-bold">Nên dùng khi</h2>
            <ul className="list-disc pl-5">{GUIDE.useWhen.map((t) => <li key={t}>{t}</li>)}</ul>
          </section>
          <section aria-labelledby="g-not">
            <h2 id="g-not" className="font-bold">Không hợp khi</h2>
            <ul className="list-disc pl-5">{GUIDE.notFor.map((t) => <li key={t}>{t}</li>)}</ul>
          </section>
          <p className="text-xs text-[var(--muted)]">Phần hướng dẫn là nội dung giả, không lấy từ README thật.</p>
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
          />
          {v && v.errors.length > 0 && (
            <Alert tone="bad">Lỗi khi quét: {v.errors.join("; ")}</Alert>
          )}
          <p className="mono text-[var(--muted)]">commit {state.commit ?? "không rõ"}</p>
        </aside>
      </div>
    </>
  );
}
