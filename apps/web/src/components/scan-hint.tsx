import { useEffect, useState } from "react";

// Khi đang quét: hiện số giây đã chạy, và sau 60 giây gợi ý cách nhanh hơn với repo lớn.
export function ScanHint({ startedAt }: { startedAt: number | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (startedAt === null) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [startedAt]);
  if (startedAt === null) return null;
  const seconds = Math.max(0, Math.floor((now - startedAt) / 1000));
  return (
    <div className="mt-2 text-sm text-[var(--soft-on-gun)]" role="status">
      <p>Đang quét: {seconds} giây đã chạy.</p>
      {seconds >= 60 && (
        <p>Repo lớn có thể mất vài phút, hoặc dán link một thư mục skill để nhanh hơn.</p>
      )}
    </div>
  );
}
