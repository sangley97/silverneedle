import type { ReactNode } from "react";
import { NeedleVerdict } from "@/components/needle";
import { LABEL_STYLE, LABELS, type LabelKey } from "@/domain/labels";
import { shortCommit } from "@/domain/library";
import { cn } from "@/lib/utils";

const SENTENCE: Record<LabelKey, string> = {
  NOT_RECOMMENDED: "Có dấu hiệu nghiêm trọng. Xem lý do ở dưới trước khi làm gì tiếp.",
  REVIEW: "Có chỗ cần bạn đọc lại trước khi cài.",
  INSUFFICIENT: "Có phần chưa quét được nên chưa thể kết luận. Đây không phải kết quả tốt.",
  NO_ISSUES_SEEN: "Nhãn chỉ nói về phần đã quét, không cam kết cho phần còn lại.",
};

export interface VerdictFacts {
  warnings: number;
  notes: number;
  scannersDone: number;
  scanners: number;
}

function Fact({ value, children }: { value: ReactNode; children: ReactNode }) {
  return (
    <li>
      <strong className="mr-1.5 font-[family-name:var(--font-heading)] text-[21px] tabular-nums">{value}</strong> {children}
    </li>
  );
}

// Dải nhãn rộng hết trang. Chưa có nhãn (đang tải, hoặc lượt không hoàn tất) thì dải màu xám, không gán nhãn.
export function VerdictBand({
  label,
  loading,
  failure,
  interrupted = false,
  sourceUrl,
  commit,
  facts,
  warnings,
}: {
  label: LabelKey | null;
  loading: boolean;
  failure: string | null;
  interrupted?: boolean;
  sourceUrl: string;
  commit: string | null;
  facts: VerdictFacts;
  warnings: ReactNode;
}) {
  const style = label ? LABEL_STYLE[label] : null;
  return (
    <section aria-labelledby="verdict-title" className={style ? style.className : "bg-[var(--unk-bg)]"}>
      <div className="wrap grid grid-cols-[34px_minmax(0,1fr)] gap-5 pb-7">
        <NeedleVerdict label={label} />
        <div className="min-w-0 pt-6 text-[var(--ink)]">
          {warnings}
          <h1 className="text-lg font-bold">Kết quả kiểm tra</h1>
          <p className="mono mt-1 flex flex-wrap gap-x-4 text-[var(--soft)]">
            {sourceUrl.startsWith("https://") ? (
              <a href={sourceUrl} target="_blank" rel="noopener noreferrer" className="underline">
                {sourceUrl}
              </a>
            ) : (
              <span>{sourceUrl}</span>
            )}
            {commit ? <span title={commit}>commit {shortCommit(commit)}</span> : <span>commit không rõ</span>}
          </p>
          <h2 id="verdict-title" className="sr-only">Nhãn bảo mật</h2>
          {label && style ? (
            <>
              <p
                className={cn(
                  "my-3 flex items-baseline gap-3 font-[family-name:var(--font-heading)] text-[clamp(28px,5.6vw,50px)] font-bold leading-tight tracking-tight",
                  style.className,
                )}
              >
                <span aria-hidden="true">{style.icon}</span>
                <span>{LABELS[label]}</span>
              </p>
              <p className="max-w-[62ch] text-base">{SENTENCE[label]}</p>
              <ul className="mt-4 flex flex-wrap gap-x-7 gap-y-2 text-sm">
                <Fact value={facts.warnings}>cảnh báo</Fact>
                <Fact value={facts.notes}>lưu ý</Fact>
                <Fact value={`${facts.scannersDone}/${facts.scanners}`}>máy quét hoàn tất</Fact>
              </ul>
            </>
          ) : loading ? (
            <p className="my-3 text-2xl font-bold text-[var(--unk)]" role="status">Đang tải kết quả…</p>
          ) : (
            <>
              <p className="my-3 text-2xl font-bold text-[var(--unk)]">Chưa có kết luận</p>
              <p>Lượt này không hoàn tất nên chưa có nhãn.</p>
              {interrupted ? (
                <p className="mt-2 font-semibold">Lượt bị ngắt: app bị tắt khi lượt đang chạy.</p>
              ) : (
                failure && <p className="mt-2 font-semibold text-[var(--bad)]">Lượt thất bại: {failure}</p>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
