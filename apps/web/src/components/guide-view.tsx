import { useState, type ReactNode } from "react";
import { Tabs } from "radix-ui";
import { Alert } from "@/components/ui/alert";
import { Citations } from "@/components/citations";
import {
  GUIDE_SECTIONS,
  GUIDE_SECTION_TITLES,
  hasGuideText,
  isGuideMissing,
  type GuideDoc,
  type GuideResponse,
  type GuideSection,
} from "@/domain/guide";
import { startPlan } from "@/domain/guide-plan";
import type { LabelKey } from "@/domain/labels";

// Hướng dẫn cho người mới. Mỗi ý kèm file và dòng trích dẫn. Hướng dẫn không đổi nhãn;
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
  let body: ReactNode;
  if (error) body = <Alert tone="bad">Không tải được hướng dẫn: {error}</Alert>;
  else if (!guide) body = <p className="text-sm text-[var(--soft)]" role="status">Đang tải hướng dẫn…</p>;
  else if (isGuideMissing(guide)) {
    body =
      guide.status === "pending" ? (
        <p className="text-sm text-[var(--soft)]" role="status">Đang viết hướng dẫn… {guide.reason}</p>
      ) : (
        <Alert tone="info">Chưa có hướng dẫn: {guide.reason}</Alert>
      );
  } else body = <GuideBody guide={guide} label={label} />;

  return (
    <section
      aria-labelledby="guide-title"
      className="space-y-4 rounded-frame border border-[var(--line)] bg-[var(--surface)] p-[22px]"
    >
      <h2 id="guide-title" className="text-2xl font-bold">Hướng dẫn</h2>
      {body}
    </section>
  );
}

function GuideBody({ guide, label }: { guide: GuideDoc; label: LabelKey | null }) {
  const plan = startPlan(label);
  const [picked, setPicked] = useState<GuideSection | null>(null);
  const keys = GUIDE_SECTIONS.filter((key) => guide.sections[key].length > 0 && (key !== "start" || plan.showStart));
  const current = picked && keys.includes(picked) ? picked : keys[0];

  return (
    <>
      {guide.status !== "done" && <Alert tone="warn">Chưa có đầy đủ hướng dẫn: {guide.reason}</Alert>}
      {!hasGuideText(guide) && guide.status === "done" && (
        <p className="text-sm text-[var(--soft)]">Không có ý nào để hiện.</p>
      )}
      {guide.sections.start.length > 0 && plan.hiddenReason && <Alert tone="bad">{plan.hiddenReason}</Alert>}
      {keys.length > 0 && (
        <Tabs.Root value={current} onValueChange={(v) => setPicked(v as GuideSection)}>
          <Tabs.List aria-label="Các phần của hướng dẫn" className="flex flex-wrap gap-1.5">
            {keys.map((key) => (
              <Tabs.Trigger
                key={key}
                value={key}
                className="cursor-pointer rounded-tag bg-[var(--background)] px-3 py-1.5 text-sm data-[state=active]:bg-[var(--gun)] data-[state=active]:text-[var(--on-gun)]"
              >
                {GUIDE_SECTION_TITLES[key]}
              </Tabs.Trigger>
            ))}
          </Tabs.List>
          {keys.map((key) => (
            <Tabs.Content key={key} value={key} className="mt-2">
              {key === "start" && plan.warning && <Alert tone="warn" className="mb-2">{plan.warning}</Alert>}
              <ul className="divide-y divide-[var(--line)]">
                {guide.sections[key].map((p, i) => (
                  <li key={`${key}-${i}`} className="max-w-[68ch] py-3 [overflow-wrap:anywhere]">
                    <p>{p.text}</p>
                    <Citations citations={p.citations} />
                  </li>
                ))}
              </ul>
            </Tabs.Content>
          ))}
        </Tabs.Root>
      )}
      {guide.unknown.length > 0 && (
        <div>
          <h3 className="font-bold">Chưa biết</h3>
          <p className="text-xs text-[var(--soft)]">Hướng dẫn này chưa trả lời được.</p>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-sm [overflow-wrap:anywhere]">
            {guide.unknown.map((u, i) => (
              <li key={i}>{u}</li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}
