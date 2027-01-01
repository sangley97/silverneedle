import type { ReactNode } from "react";
import { STEP_ORDER, STEP_TEXT } from "@/domain/labels";
import type { RunState } from "@/state/run-reducer";
import { cn } from "@/lib/utils";

type Step = RunState["steps"][string] | undefined;

const STATUS_TEXT = {
  started: "Đang chạy",
  done: "Xong",
  skipped: "Bỏ qua",
  failed: "Lỗi",
  stopped: "Đã dừng",
  interrupted: "Bị ngắt",
} as const;

// Đoạn kim của một bước, cao theo đúng dòng đó. Đã qua thì bạc đậm, chưa tới thì nhạt.
function Segment({ step, last }: { step: Step; last: boolean }) {
  const passed = step === "done" || step === "skipped";
  return (
    <span aria-hidden="true" className="relative w-6 self-stretch">
      <span
        className={cn(
          "absolute inset-y-0 left-[9.5px] w-[5px]",
          passed ? "bg-[linear-gradient(90deg,#5c6e7c,#aab8c3_45%,#4f606d)]" : "bg-[#dde4e9]",
          last && "[clip-path:polygon(0_0,100%_0,100%_40%,50%_100%,0_40%)]",
        )}
      />
      {step === "started" && (
        <span className="absolute left-[5px] top-1/2 size-3.5 -translate-y-1/2 animate-pulse rounded-full bg-[var(--blue)] ring-4 ring-[#3b82c433]" />
      )}
      {(step === "failed" || step === "stopped" || step === "interrupted") && (
        <span
          className={cn(
            "absolute left-0.5 top-1/2 grid size-5 -translate-y-1/2 place-items-center rounded-full text-[11px] text-white",
            step === "failed" ? "bg-[var(--bad)]" : "bg-[var(--unk)]",
          )}
        >
          {step === "failed" ? "✕" : "■"}
        </span>
      )}
    </span>
  );
}

export function StepsList({
  steps,
  running,
  details = {},
}: {
  steps: RunState["steps"];
  running: boolean;
  // Nội dung thêm nằm ngay dưới một bước, theo tên bước.
  details?: Partial<Record<string, ReactNode>>;
}) {
  // Lượt lưu từ trước khi có bước kiểm tra nguồn thì không hiện dòng đó.
  const order = STEP_ORDER.filter((id) => id !== "trust" || running || steps[id] !== undefined);
  return (
    <ol className="rounded-frame border border-[var(--line)] bg-[var(--surface)] px-4 py-3" aria-label="Các bước">
      {order.map((id, i) => {
        const st: Step = steps[id];
        return (
          <li key={id} className="grid grid-cols-[24px_minmax(0,1fr)_auto] items-center gap-x-3">
            <Segment step={st} last={i === order.length - 1} />
            <span
              className={cn(
                "py-3.5",
                st === "started" ? "text-lg font-semibold" : st ? "font-semibold" : "text-[var(--soft)]",
              )}
            >
              {STEP_TEXT[id]}
            </span>
            <span className={cn("text-xs", st === "failed" ? "font-semibold text-[var(--bad)]" : "text-[var(--soft)]")}>
              {st ? STATUS_TEXT[st] : "Chờ"}
            </span>
            {details[id] && <div className="col-start-2 col-end-4 min-w-0">{details[id]}</div>}
          </li>
        );
      })}
    </ol>
  );
}
