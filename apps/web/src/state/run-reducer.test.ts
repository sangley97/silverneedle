import { describe, expect, it } from "vitest";
import type { SilverNeedleEvent } from "@/domain/types";
import { groupCounts, initialRunState, runReducer, type RunState } from "./run-reducer";
import { labelKeyFromText, LABELS } from "@/domain/labels";

const base = { run_id: "run_t", trace_id: "a".repeat(32), span_id: "b".repeat(16), parent_span_id: null, ts: "2026-12-27T00:00:00Z", schema_version: 1 as const };
const ev = (seq: number, type: string, data: unknown, actor = "workflow") =>
  ({ ...base, seq, type, actor, data }) as unknown as SilverNeedleEvent;

function apply(events: SilverNeedleEvent[], start: RunState = initialRunState): RunState {
  return events.reduce((s, e) => runReducer(s, { type: "event", event: e }), start);
}

describe("runReducer", () => {
  it("bỏ qua sự kiện có seq đã áp dụng (phát lại sau khi nối lại)", () => {
    const events = [
      ev(1, "step.started", { step: "fetch" }),
      ev(2, "step.finished", { step: "fetch", status: "done", duration_ms: 10 }),
    ];
    const once = apply(events);
    const twice = apply([...events, ...events]);
    expect(twice.log).toEqual(once.log);
    expect(twice.lastSeq).toBe(2);
    expect(twice.steps.fetch).toBe("done");
  });

  it("đếm token gồm cache vào đúng ô", () => {
    const s = apply([
      ev(1, "model.called", { model: "m", input_tokens: 10, cache_read_tokens: 5, cache_write_tokens: 2, output_tokens: 7, duration_ms: 1, attempt: 1 }, "agent:investigator"),
    ]);
    expect(s.modelCalls).toBe(1);
    expect(s.inputTokens).toBe(10);
    expect(s.cacheTokens).toBe(7);
    expect(s.outputTokens).toBe(7);
  });

  it("theo dõi yêu cầu duyệt cho tới khi được trả lời", () => {
    const s = apply([
      ev(1, "approval.requested", { approval_id: "apr_1", action: "đọc cookie", reason: "thử" }, "agent:investigator"),
    ]);
    expect(s.approvals[0].decision).toBeNull();
    const s2 = apply(
      [ev(2, "approval.resolved", { approval_id: "apr_1", action: "đọc cookie", reason: "thử", decision: "deny" }, "user")],
      s,
    );
    expect(s2.approvals[0].decision).toBe("deny");
  });

  it("run.finished đặt trạng thái và lý do", () => {
    const s = apply([ev(1, "run.finished", { status: "stopped", reason: "Người dùng bấm dừng" }, "user")]);
    expect(s.status).toBe("stopped");
    expect(s.finishReason).toBe("Người dùng bấm dừng");
  });
});

describe("tiện ích", () => {
  it("groupCounts gộp dòng giống nhau", () => {
    expect(groupCounts(["a", "b", "a"])).toEqual([
      { text: "a", count: 2 },
      { text: "b", count: 1 },
    ]);
  });

  it("labelKeyFromText nhận đúng bốn nhãn và rơi về Chưa đủ thông tin khi lạ", () => {
    expect(labelKeyFromText(LABELS.REVIEW)).toBe("REVIEW");
    expect(labelKeyFromText(LABELS.NOT_RECOMMENDED)).toBe("NOT_RECOMMENDED");
    expect(labelKeyFromText(LABELS.NO_ISSUES_SEEN)).toBe("NO_ISSUES_SEEN");
    expect(labelKeyFromText("nhãn lạ")).toBe("INSUFFICIENT");
  });
});
