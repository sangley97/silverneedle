import { useEffect, useRef } from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import type { LogLine } from "@/state/run-reducer";
import { cn } from "@/lib/utils";
import { stillFollowing } from "@/lib/follow-scroll";

// Dòng mới trượt vào; người dùng bật giảm chuyển động thì không trượt.
// Khung tự cuộn xuống dòng mới nhất, trừ khi người dùng đã cuộn lên xem dòng cũ.
export function EventLog({ lines, waiting = false }: { lines: LogLine[]; waiting?: boolean }) {
  const reduce = useReducedMotion();
  const box = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const inner = useRef<HTMLDivElement>(null);
  const lastTop = useRef(0);

  useEffect(() => {
    const el = box.current;
    if (el && following.current) el.scrollTop = el.scrollHeight;
  }, [lines.length]);

  // Khi nội dung cao thêm (dòng mới đang trượt vào, hoặc dòng "đang chờ"), giữ đáy nếu đang theo dõi.
  // Chỉ cuộn theo lần đổi số dòng là chưa đủ: dòng cuối có thể vẫn nằm ngoài khung lúc hiệu ứng chạy.
  useEffect(() => {
    const el = box.current;
    const content = inner.current;
    if (!el || !content || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (following.current) el.scrollTop = el.scrollHeight;
    });
    observer.observe(content);
    return () => observer.disconnect();
  }, []);

  function onScroll() {
    const el = box.current;
    if (!el) return;
    following.current = stillFollowing(following.current, lastTop.current, el.scrollTop, el.scrollHeight, el.clientHeight);
    lastTop.current = el.scrollTop;
  }

  return (
    <div
      ref={box}
      onScroll={onScroll}
      className="mono mt-3 h-80 overflow-y-auto rounded-control pr-2 [color-scheme:dark]"
      role="log"
      tabIndex={0}
      aria-live="polite"
      aria-label="Diễn biến"
    >
      <div ref={inner}>
        {waiting && <p className="text-[var(--soft-on-gun)]">Đang chờ tới lượt…</p>}
        {lines.length === 0 && !waiting && <p className="text-[var(--soft-on-gun)]">Chưa có sự kiện nào.</p>}
        <AnimatePresence initial={false}>
          {lines.map((l) => (
            <motion.div
              key={l.seq}
              initial={reduce ? false : { opacity: 0, x: -6 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ duration: 0.2 }}
              className={cn(
                "border-b border-[var(--gun-2)] py-1.5",
                l.tone === "warn" && "text-[var(--warn-on-gun)]",
                l.tone === "bad" && "text-[var(--bad-on-gun)]",
                l.tone === "ok" && "text-[var(--ok-on-gun)]",
              )}
            >
              <span className="text-[var(--soft-on-gun)]">#{l.seq} </span>
              {l.text}
            </motion.div>
          ))}
        </AnimatePresence>
      </div>
    </div>
  );
}
