import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { InvestigationDetail, ReplanLines } from "@/components/investigation";
import { initialRunState, runReducer, type RunState } from "@/state/run-reducer";
import type { SilverNeedleEvent } from "@/domain/types";

const ev = (seq: number, type: string, data: unknown) =>
  ({ seq, type, actor: "workflow", data, run_id: "r", trace_id: "t", span_id: "s", parent_span_id: null, ts: "2027-01-02T00:00:00Z", schema_version: 1 }) as unknown as SilverNeedleEvent;
const apply = (events: SilverNeedleEvent[], from: RunState = initialRunState) =>
  events.reduce((state, event) => runReducer(state, { type: "event", event }), from);

const scan = (scanner: string) =>
  ({ step: "scan", scanner, worker: null, reason: "timeout", limit: "scan_timeout", old_limit: 300, new_limit: 600 });
const lines = (state: RunState, step: "scan" | "investigate") => renderToStaticMarkup(<ReplanLines state={state} step={step} />);

describe("thử lại với hạn dài hơn", () => {
  const scanning = apply([ev(1, "step.started", { step: "scan" }), ev(2, "plan.replanned", scan("skillspector"))]);

  it("đang chạy lại thì nói đang thử lại, vì sao và hạn cũ, mới", () => {
    expect(lines(scanning, "scan")).toContain("Đang thử lại với hạn dài hơn vì SkillSpector hết giờ (300 → 600 giây).");
    expect(lines(scanning, "investigate")).toBe("");
  });

  it("lần chạy lại sau bắt đầu thì lần trước không còn đang chạy", () => {
    const html = lines(apply([ev(3, "plan.replanned", scan("gitleaks"))], scanning), "scan");
    expect(html).toContain(">Thử lại với hạn dài hơn vì SkillSpector");
    expect(html).toContain("Đang thử lại với hạn dài hơn vì Gitleaks");
  });

  it("bước quét xong, hoặc người dùng dừng, thì không còn chữ Đang", () => {
    for (const end of [
      ev(3, "step.finished", { step: "scan", status: "done", duration_ms: 1 }),
      ev(3, "run.finished", { status: "stopped", reason: "x" }),
    ]) {
      const html = lines(apply([end], scanning), "scan");
      expect(html).toContain("Thử lại với hạn dài hơn");
      expect(html).not.toContain("Đang thử lại");
    }
  });

  it("agent chạy lại: cột của nó ghi Đang thử lại, số lượt tính lại từ đầu", () => {
    const state = apply([
      ev(1, "route.decided", { route: "single", locations: 1, workers: 1, cap: 3, not_investigated: 0, reason: "" }),
      ev(2, "worker.started", { worker: 1, file: "SKILL.md", line: 1, severity: "HIGH" }),
      ev(3, "plan.replanned", { step: "investigate", scanner: null, worker: 1, reason: "max_turns", limit: "max_turns", old_limit: 20, new_limit: 40 }),
    ]);
    const html = renderToStaticMarkup(<InvestigationDetail state={state} />);
    expect(html).toContain("Đang thử lại với hạn dài hơn vì agent 1 hết số lượt (20 → 40 lượt).");
    expect(html).toMatch(/<\/span>Đang thử lại<\/p>/);
    expect(state.workers[0].turns).toBe(0);
    const done = apply([ev(4, "worker.finished", { worker: 1, status: "completed", stop_reason: "completed", turns: 3, duration_ms: 1 })], state);
    expect(renderToStaticMarkup(<InvestigationDetail state={done} />)).not.toContain("Đang thử lại");
  });
});
