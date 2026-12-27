import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SilverNeedleEvent } from "@/domain/types";
import { createRun, getSnapshot, openEvents, resolveApproval, stopRun, type Connection } from "./server";
import { FAKE_APPROVAL_ID } from "./scenario";
import { runReducer, initialRunState, type RunState } from "@/state/run-reducer";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("máy chủ giả", () => {
  it("nối lại bằng Last-Event-ID không mất và không lặp sự kiện", () => {
    const { run_id } = createRun("https://github.com/a/b", "skill");
    const got: SilverNeedleEvent[] = [];
    let state: RunState = initialRunState;
    let errors = 0;
    let conn: Connection | null = null;
    let lastSeq = 0;

    const sink = (e: SilverNeedleEvent) => {
      got.push(e);
      lastSeq = Math.max(lastSeq, e.seq);
      state = runReducer(state, { type: "event", event: e });
    };
    conn = openEvents(run_id, { after: 0, dropAfterSeq: 5 }, {
      onEvent: sink,
      onError: () => errors++,
    });
    vi.runAllTimers();
    expect(errors).toBe(1);
    expect(got.map((e) => e.seq)).toEqual([1, 2, 3, 4, 5]);
    conn.close();

    openEvents(run_id, { after: 0, lastEventId: lastSeq }, {
      onEvent: sink,
      onError: () => errors++,
    });
    vi.runAllTimers();
    // Kịch bản dừng ở bước duyệt cookie; trả lời rồi mới chạy tiếp tới run.finished.
    expect(state.approvals.some((a) => a.decision === null)).toBe(true);
    expect(resolveApproval(FAKE_APPROVAL_ID, "approve")).toBe("ok");
    vi.runAllTimers();

    const seqs = got.map((e) => e.seq);
    expect(new Set(seqs).size).toBe(seqs.length);
    expect(seqs).toEqual(seqs.map((_, i) => i + 1));
    expect(state.lastSeq).toBe(getSnapshot(run_id)!.last_seq);
    expect(state.status).toBe("done");
  });

  it("chờ duyệt thì dừng, trả lời xong mới chạy tiếp; trả lời lần hai bị từ chối", () => {
    const { run_id } = createRun("https://github.com/a/b", "skill");
    vi.runAllTimers();
    const snap = getSnapshot(run_id)!;
    expect(snap.status).toBe("running");
    expect(snap.pending_approvals.map((a) => a.approval_id)).toEqual([FAKE_APPROVAL_ID]);

    expect(resolveApproval(FAKE_APPROVAL_ID, "approve")).toBe("ok");
    expect(resolveApproval(FAKE_APPROVAL_ID, "deny")).toBe("already-answered");
    vi.runAllTimers();
    expect(getSnapshot(run_id)!.status).toBe("done");
  });

  it("dừng ghi run.finished một lần; dừng lần hai báo đã kết thúc", () => {
    const { run_id } = createRun("https://github.com/a/b", "skill");
    vi.runAllTimers();
    expect(stopRun(run_id)).toBe("stopped");
    expect(getSnapshot(run_id)!.status).toBe("stopped");
    expect(stopRun(run_id)).toBe("already-finished");
  });

  it("run không tồn tại trả null", () => {
    expect(getSnapshot("run_khong_co")).toBeNull();
  });
});
