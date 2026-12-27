import type { FindingInfo, ScannerInfo } from "@/state/run-reducer";
import { formatLocation } from "@/lib/location";
import { describeGaps, insufficientReasons, summarizeReasons } from "@/domain/reasons";
import type { LabelKey } from "@/domain/labels";

function FindingList({ items }: { items: FindingInfo[] }) {
  return (
    <ul className="mt-1 space-y-1">
      {items.map((f) => {
        const where = formatLocation(f.file, f.line);
        return (
          <li key={f.seq}>
            <p>{f.note ?? `${f.ruleId} · ${f.severity}`}</p>
            {where && <p className="mono text-xs text-[var(--muted)]">{where}</p>}
          </li>
        );
      })}
    </ul>
  );
}

// Mỗi lưu ý có một câu tiếng Việt: phát hiện là gì và vì sao không đổi nhãn.
function NoteList({ items }: { items: FindingInfo[] }) {
  return (
    <ul className="mt-1 space-y-2">
      {items.map((f) => {
        const where = formatLocation(f.file, f.line);
        return (
          <li key={f.seq}>
            <p>{f.note ?? `${f.ruleId} · ${f.severity}`}</p>
            {where && <p className="mono text-xs text-[var(--muted)]">{where}</p>}
          </li>
        );
      })}
    </ul>
  );
}

// Danh sách phủ luôn mở, không giấu sau nút bấm. Ba phần: vì sao ra nhãn (block, review), chưa quét, lưu ý (note).
export function Coverage({
  scanners,
  notScanned,
  findings,
  label,
  errors,
}: {
  scanners: ScannerInfo[];
  notScanned: string[];
  findings: FindingInfo[];
  label: LabelKey | null;
  errors: string[];
}) {
  const reasons = findings.filter((f) => f.tier === "block" || f.tier === "review");
  const notes = findings.filter((f) => f.tier === "note");
  // The verdict's list already holds every scanner gap (prefixed with the scanner name). Use it alone
  // when it exists; the per-scanner gaps are only a fallback for a run that stopped before its verdict.
  // Each line is shown in Vietnamese; the scanner's own words stay in an expandable part under it.
  const gaps = describeGaps(notScanned.length > 0 ? notScanned : scanners.flatMap((s) => s.gaps));
  return (
    <div className="space-y-5 text-sm">
      <section aria-labelledby="cov-reasons">
        <h3 id="cov-reasons" className="font-bold">Vì sao ra nhãn này</h3>
        {label === "INSUFFICIENT" ? (
          <>
            <p>Chưa đủ để kết luận vì:</p>
            <ul className="mt-1 list-disc pl-5">
              {summarizeReasons(insufficientReasons(errors, notScanned)).map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          </>
        ) : reasons.length === 0 ? (
          <p className="text-[var(--muted)]">Không có phát hiện nào làm đổi nhãn.</p>
        ) : (
          <FindingList items={reasons} />
        )}
      </section>

      <section aria-labelledby="cov-scanned">
        <h3 id="cov-scanned" className="font-bold">Đã quét</h3>
        {scanners.length === 0 ? (
          <p className="text-[var(--muted)]">Chưa có máy quét nào hoàn tất.</p>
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
        <h3 id="cov-not" className="font-bold">Chưa quét</h3>
        {gaps.length === 0 ? (
          <p className="text-[var(--muted)]">Không có mục nào được ghi là chưa quét.</p>
        ) : (
          <ul className="mt-1 list-disc pl-5">
            {gaps.map((g) => (
              <li key={g.text}>
                {g.text}
                {g.count > 1 && <span className="ml-1 text-[var(--muted)]">× {g.count}</span>}
                {g.originals.some((o) => o !== g.text) && (
                  <details className="mt-0.5 text-xs text-[var(--muted)]">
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
        )}
      </section>

      <section aria-labelledby="cov-notes">
        <h3 id="cov-notes" className="font-bold">Lưu ý</h3>
        <p className="text-xs text-[var(--muted)]">Các mục này không đổi nhãn.</p>
        {notes.length === 0 ? <p className="text-[var(--muted)]">Không có lưu ý.</p> : <NoteList items={notes} />}
      </section>
    </div>
  );
}
