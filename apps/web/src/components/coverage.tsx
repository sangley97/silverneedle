import { groupCounts, type FindingInfo, type ScannerInfo } from "@/state/run-reducer";

// Danh sách phủ luôn mở, không giấu sau nút bấm.
export function Coverage({
  scanners,
  notScanned,
  findings,
}: {
  scanners: ScannerInfo[];
  notScanned: string[];
  findings: FindingInfo[];
}) {
  const gaps = groupCounts([...notScanned, ...scanners.flatMap((s) => s.gaps)]);
  return (
    <div className="space-y-5 text-sm">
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
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="cov-notes">
        <h3 id="cov-notes" className="font-bold">Lưu ý</h3>
        <p className="text-xs text-[var(--muted)]">Các phát hiện dưới đây không tự đổi nhãn.</p>
        {findings.length === 0 ? (
          <p className="text-[var(--muted)]">Chưa có phát hiện nào.</p>
        ) : (
          <ul className="mt-1 space-y-1">
            {findings.map((f) => (
              <li key={f.seq} className="mono">
                {f.ruleId} · {f.severity} · {f.file}:{f.line}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
