import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import type { LogLine } from "@/state/run-reducer";
import { cn } from "@/lib/utils";

// Dòng mới trượt vào; người dùng bật giảm chuyển động thì không trượt.
export function EventLog({ lines }: { lines: LogLine[] }) {
  const reduce = useReducedMotion();
  return (
    <div className="mono h-80 overflow-y-auto rounded-md border border-[var(--line)] bg-white p-3" aria-live="polite" aria-label="Diễn biến">
      {lines.length === 0 && <p className="text-[var(--muted)]">Chưa có sự kiện nào.</p>}
      <AnimatePresence initial={false}>
        {lines.map((l) => (
          <motion.div
            key={l.seq}
            initial={reduce ? false : { opacity: 0, x: -6 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ duration: 0.2 }}
            className={cn(
              "border-b border-slate-100 py-1",
              l.tone === "warn" && "text-[var(--warn)]",
              l.tone === "bad" && "text-[var(--bad)]",
              l.tone === "ok" && "text-[var(--ok)]",
            )}
          >
            <span className="text-[var(--muted)]">#{l.seq} </span>
            {l.text}
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  );
}
