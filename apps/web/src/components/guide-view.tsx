import { Alert } from "@/components/ui/alert";
import { GUIDE_SECTIONS, GUIDE_SECTION_TITLES, hasGuideText, isGuideMissing, type GuideResponse } from "@/domain/guide";
import { startPlan } from "@/domain/guide-plan";
import type { LabelKey } from "@/domain/labels";

// Hướng dẫn cho người mới. Mỗi ý kèm file và dòng trích dẫn. Hướng dẫn không đổi nhãn bên phải;
// nhãn quyết định có hiện phần Cách bắt đầu hay không.
export function GuideView({
  guide,
  error,
  label,
}: {
  guide: GuideResponse | null;
  error: string | null;
  label: LabelKey | null;
}) {
  if (error) return <Alert tone="bad">Không tải được hướng dẫn: {error}</Alert>;
  if (!guide) return <p className="text-sm text-[var(--muted)]" role="status">Đang tải hướng dẫn…</p>;
  if (isGuideMissing(guide)) {
    if (guide.status === "pending") {
      return (
        <p className="text-sm text-[var(--muted)]" role="status">
          Đang viết hướng dẫn… {guide.reason}
        </p>
      );
    }
    return <Alert tone="info">Chưa có hướng dẫn: {guide.reason}</Alert>;
  }

  const plan = startPlan(label);
  const hasText = hasGuideText(guide);
  return (
    <section aria-labelledby="guide-title" className="space-y-4">
      <h2 id="guide-title" className="text-lg font-bold">Hướng dẫn</h2>
      {guide.status !== "done" && (
        <Alert tone="warn">Chưa có đầy đủ hướng dẫn: {guide.reason}</Alert>
      )}
      {!hasText && guide.status === "done" && <p className="text-sm text-[var(--muted)]">Không có ý nào để hiện.</p>}
      {GUIDE_SECTIONS.map((key) => {
        const points = guide.sections[key];
        if (points.length === 0) return null;
        if (key === "start" && !plan.showStart) {
          return plan.hiddenReason ? <Alert key={key} tone="bad">{plan.hiddenReason}</Alert> : null;
        }
        return (
          <div key={key}>
            {key === "start" && plan.warning && <Alert tone="warn" className="mb-2">{plan.warning}</Alert>}
            <h3 className="font-bold">{GUIDE_SECTION_TITLES[key]}</h3>
            <ul className="mt-1 space-y-3 text-sm">
              {points.map((p, i) => (
                <li key={`${key}-${i}`}>
                  <p>{p.text}</p>
                  <ul className="mono mt-1 space-y-0.5 text-xs text-[var(--muted)]">
                    {p.citations.map((c, j) => (
                      <li key={j}>
                        {c.file}:{c.line} · “{c.quote}”
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      {guide.unknown.length > 0 && (
        <div>
          <h3 className="font-bold">Chưa biết</h3>
          <p className="text-xs text-[var(--muted)]">Hướng dẫn này chưa trả lời được.</p>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-sm">
            {guide.unknown.map((u, i) => (
              <li key={i}>{u}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
