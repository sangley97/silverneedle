import { STEP_ORDER, STEP_TEXT } from "@/domain/labels";
import type { RunState } from "@/state/run-reducer";
import { cn } from "@/lib/utils";

export function StepsList({ steps }: { steps: RunState["steps"] }) {
  return (
    <ol className="divide-y divide-[var(--line)] rounded-frame border border-[var(--line)] bg-white" aria-label="Các bước">
      {STEP_ORDER.map((id, i) => {
        const st = steps[id];
        const done = st === "done" || st === "skipped";
        const running = st === "started";
        const failed = st === "failed";
        const stopped = st === "stopped";
        return (
          <li
            key={id}
            className={cn(
              "grid grid-cols-[28px_1fr_auto] items-center gap-3 px-4 py-3 text-sm",
              running ? "font-semibold text-[var(--ink)]" : done ? "text-[var(--ink)]" : "text-[var(--muted)]",
            )}
          >
            <span aria-hidden="true" className={cn(failed && "text-[var(--bad)]", done && "text-[var(--ok)]")}>
              {failed ? "✕" : done ? "✓" : stopped ? "■" : running ? "▶" : i + 1}
            </span>
            <span>{STEP_TEXT[id]}</span>
            <span className="text-xs">
              {failed
                ? "Lỗi"
                : stopped
                  ? "Đã dừng"
                  : done
                    ? st === "skipped" ? "Bỏ qua" : "Xong"
                    : running
                      ? "Đang chạy"
                      : "Chờ"}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
