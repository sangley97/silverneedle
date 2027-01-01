import { useState, type ReactNode } from "react";
import type { FindingInfo, ScannerInfo } from "@/state/run-reducer";
import { Places } from "@/components/places";
import { groupFindings, type FindingGroup } from "@/domain/group-findings";
import { describeGaps, insufficientReasons, isMention, summarizeReasons, type GapText } from "@/domain/reasons";
import type { LabelKey } from "@/domain/labels";

// Một câu phát hiện hoặc lưu ý, kèm số lần khi nhiều phát hiện cùng câu, và các vị trí file:dòng.
function FindingItem({ group }: { group: FindingGroup }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="[overflow-wrap:anywhere]">
      <p>
        {group.text}
        {group.count > 1 && <strong className="font-semibold"> ({group.count} lần)</strong>}
      </p>
      <Places places={group.places} open={open} onToggle={() => setOpen(!open)} />
    </li>
  );
}

function FindingList({ items }: { items: FindingInfo[] }) {
  return (
    <ul className="space-y-2">
      {groupFindings(items).map((g) => (
        <FindingItem key={g.text} group={g} />
      ))}
    </ul>
  );
}

function Box({ children }: { children: ReactNode }) {
  return (
    <div className="min-w-0 space-y-5 rounded-frame border border-[var(--line)] bg-[var(--surface)] p-[18px] text-sm">
      {children}
    </div>
  );
}

const TITLE = "mb-2 text-[17px] font-bold";

// Nhiều hơn số này thì các dòng "nhắc tới file không có trong skill" gộp vào một dòng bấm để mở.
const MENTIONS_SHOWN = 3;

const total = (gaps: GapText[]) => gaps.reduce((sum, g) => sum + g.count, 0);

function GapList({ gaps }: { gaps: GapText[] }) {
  return (
    <ul className="mt-1 list-disc pl-5">
      {gaps.map((g) => (
        <li key={g.text} className="[overflow-wrap:anywhere]">
          {g.text}
          {g.count > 1 && <span className="ml-1 text-[var(--soft)]">× {g.count}</span>}
          {g.originals.some((o) => o !== g.text) && (
            <details className="mt-0.5 text-xs text-[var(--soft)]">
              <summary className="cursor-pointer">Câu gốc của máy quét</summary>
              <ul className="mono mt-1 list-disc pl-4">
                {g.originals.map((o) => (
                  <li key={o}>{o}</li>
                ))}
              </ul>
            </details>
          )}
        </li>
      ))}
    </ul>
  );
}

// Khung trái: vì sao ra nhãn (block, review), lỗi khi quét, rồi lưu ý (note).
export function ReasonsBox({
  notScanned,
  findings,
  label,
  errors,
}: {
  notScanned: string[];
  findings: FindingInfo[];
  label: LabelKey | null;
  errors: string[];
}) {
  const reasons = findings.filter((f) => f.tier === "block" || f.tier === "review");
  const notes = findings.filter((f) => f.tier === "note");
  return (
    <Box>
      <section aria-labelledby="cov-reasons">
        <h2 id="cov-reasons" className={TITLE}>Vì sao ra nhãn này</h2>
        {label === "INSUFFICIENT" ? (
          <>
            <p>Chưa đủ để kết luận vì:</p>
            <ul className="mt-1 list-disc pl-5 [overflow-wrap:anywhere]">
              {summarizeReasons(insufficientReasons(errors, notScanned)).map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </>
        ) : reasons.length === 0 ? (
          <p className="text-[var(--soft)]">Không có phát hiện nào làm đổi nhãn.</p>
        ) : (
          <FindingList items={reasons} />
        )}
        {errors.length > 0 && (
          <p className="mt-3 rounded-tag bg-[var(--bad-bg)] px-3 py-2 text-[var(--bad)] [overflow-wrap:anywhere]">
            Lỗi khi quét: {errors.join("; ")}
          </p>
        )}
      </section>

      <section aria-labelledby="cov-notes">
        <h2 id="cov-notes" className={TITLE}>Lưu ý, không đổi nhãn</h2>
        {notes.length === 0 ? <p className="text-[var(--soft)]">Không có lưu ý.</p> : <FindingList items={notes} />}
      </section>
    </Box>
  );
}

// Khung phải: đã quét, rồi chưa quét. Mục "Chưa quét" luôn mở và ghi tổng số; chỉ khi có nhiều dòng
// "nhắc tới file không có trong skill" thì riêng các dòng đó gộp lại, đứng sau các dòng còn lại.
export function ScopeBox({ scanners, notScanned }: { scanners: ScannerInfo[]; notScanned: string[] }) {
  // The verdict's list already holds every scanner gap (prefixed with the scanner name). Use it alone
  // when it exists; the per-scanner gaps are only a fallback for a run that stopped before its verdict.
  // Each line is shown in Vietnamese; the scanner's own words stay in an expandable part under it.
  const gaps = describeGaps(notScanned.length > 0 ? notScanned : scanners.flatMap((s) => s.gaps));
  const mentions = gaps.filter((g) => g.originals.every(isMention));
  const gathered = mentions.length > MENTIONS_SHOWN ? mentions : [];
  const shown = gaps.filter((g) => !gathered.includes(g));
  return (
    <Box>
      <section aria-labelledby="cov-scanned">
        <h2 id="cov-scanned" className={TITLE}>Đã quét</h2>
        {scanners.length === 0 ? (
          <p className="text-[var(--soft)]">Chưa có máy quét nào hoàn tất.</p>
        ) : (
          <ul className="mt-1 list-disc pl-5">
            {scanners.map((s) => (
              <li key={s.scanner}>
                {s.scanner} {s.version}: {s.scannedCount} file, trạng thái {s.status}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="cov-not">
        <h2 id="cov-not" className={TITLE}>{gaps.length === 0 ? "Chưa quét" : `Chưa quét (${total(gaps)} mục)`}</h2>
        {gaps.length === 0 ? (
          <p className="text-[var(--soft)]">Không có mục nào được ghi là chưa quét.</p>
        ) : (
          <>
            <GapList gaps={shown} />
            {gathered.length > 0 && (
              <details className="mt-2">
                <summary className="cursor-pointer font-semibold">
                  {`${total(gathered)} mục nhắc tới file không có trong skill, không quét`}
                </summary>
                <GapList gaps={gathered} />
              </details>
            )}
          </>
        )}
      </section>
    </Box>
  );
}
