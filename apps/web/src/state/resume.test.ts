import { describe, expect, it } from "vitest";
import { closesStream, resumeOffer } from "./resume";
import { initialRunState, runReducer, type RunState } from "./run-reducer";
import type { SilverNeedleEvent } from "@/domain/types";

const ev = (seq: number, type: string, data: unknown) =>
  ({ seq, type, actor: "workflow", data, run_id: "r", trace_id: "t", span_id: "s", parent_span_id: null, ts: "2027-01-02T00:00:00Z", schema_version: 1 }) as unknown as SilverNeedleEvent;
const apply = (events: SilverNeedleEvent[], from: RunState = initialRunState) =>
  events.reduce((state, event) => runReducer(state, { type: "event", event }), from);

const finding = (scanner: string, line = 1) =>
  ({ scanner, rule_id: "R", severity: "HIGH", kind: "other", tier: "review", file: "SKILL.md", line, note: null });
const step = (name: string) => ({ step: name, status: "done", duration_ms: 1 });
const scanned = { scanner: "skillspector", version: "1", status: "ok", duration_ms: 1, scanned_count: 1, gaps: [] };
const cut = { status: "failed", reason: "API khởi động lại khi lượt đang chạy" };

describe("nút chạy tiếp", () => {
  it("chỉ có ở lượt bị ngắt; không chạy tiếp được thì mời quét lại", () => {
    expect(resumeOffer({})).toBeNull();
    expect(resumeOffer({ interrupted: false, resumable: false })).toBeNull();
    expect(resumeOffer({ interrupted: true, resumable: true })).toEqual({ kind: "resume" });
    expect(resumeOffer({ interrupted: true, resumable: false, resume_blocked: "agent đã đổi" }))
      .toEqual({ kind: "rescan", reason: "agent đã đổi" });
  });

  it("run.finished cũ giữa nhật ký không đóng luồng; cái cuối thì đóng", () => {
    expect(closesStream({ type: "run.finished", seq: 5 }, 9)).toBe(false);
    expect(closesStream({ type: "run.finished", seq: 9 }, 9)).toBe(true);
    expect(closesStream({ type: "run.finished", seq: 20 }, 9)).toBe(true);
    expect(closesStream({ type: "step.finished", seq: 20 }, 9)).toBe(false);
  });
});

describe("chạy tiếp: bước làm lại bỏ kết quả cũ của nó", () => {
  it("làm lại bước quét thì phát hiện không hiện hai lần", () => {
    const state = apply([
      ev(1, "step.started", { step: "scan" }), ev(2, "scanner.finished", scanned), ev(3, "finding.added", finding("skillspector")),
      ev(4, "run.finished", cut), ev(5, "run.resumed", { from_step: "scan", from_turn: null }),
      ev(6, "step.started", { step: "scan" }), ev(7, "scanner.finished", scanned), ev(8, "finding.added", finding("skillspector")),
    ]);
    expect([state.status, state.findings.length, state.scanners.length, state.steps.scan]).toEqual(["running", 1, 1, "started"]);
  });

  it("làm lại bước điều tra thì giữ phát hiện của máy quét, bỏ phần agent đã thêm", () => {
    const state = apply([
      ev(1, "step.finished", step("scan")), ev(2, "finding.added", finding("skillspector")),
      ev(3, "step.started", { step: "investigate" }), ev(4, "finding.added", finding("agent", 2)), ev(5, "run.finished", cut),
      ev(6, "run.resumed", { from_step: "investigate", from_turn: null }),
    ]);
    expect(state.findings.map((f) => f.scanner)).toEqual(["skillspector"]);
    expect([state.steps.scan, state.steps.investigate]).toEqual(["done", undefined]);
  });

  it("làm tiếp từ bước sau nhãn thì nhãn và phát hiện giữ nguyên", () => {
    const state = apply([
      ev(1, "finding.added", finding("skillspector")),
      ev(2, "verdict.decided", { label: "Cần xem kỹ", scanned: [], not_scanned: [], errors: [] }),
      ev(3, "step.finished", step("verdict")), ev(4, "run.finished", cut),
      ev(5, "run.resumed", { from_step: "guide", from_turn: null }),
    ]);
    expect([state.verdict?.label, state.findings.length, state.status]).toEqual(["Cần xem kỹ", 1, "running"]);
  });
});

describe("lượt bị ngắt", () => {
  const closed = (seq: number, actor: string) => ({ ...ev(seq, "run.finished", cut), actor }) as SilverNeedleEvent;
  const started = ev(1, "step.started", { step: "investigate" });

  it("run.finished của system là bị ngắt, nhật ký giữ nguyên chữ", () => {
    const state = apply([started, closed(2, "system")]);
    expect(state.interrupted).toBe(true);
    expect(state.steps.investigate).toBe("interrupted");
    expect(state.log.at(-1)?.text).toBe("Thất bại");
  });

  it("run.finished của workflow là lỗi", () => {
    const state = apply([started, closed(2, "workflow")]);
    expect(state.interrupted).toBe(false);
    expect(state.steps.investigate).toBe("failed");
  });

  it("chạy tiếp thì hết bị ngắt", () => {
    const state = apply([started, closed(2, "system"), ev(3, "run.resumed", { from_step: "investigate", from_turn: null })]);
    expect(state.interrupted).toBe(false);
    expect(state.steps.investigate).toBeUndefined();
  });
});
