import { describe, expect, it } from "vitest";
import type { SilverNeedleEvent } from "@/domain/types";
import { groupCounts, initialRunState, isQueued, runReducer, type RunState } from "./run-reducer";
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
      ev(1, "approval.requested", { approval_id: "apr_1", action: "hạ mức cảnh báo", reason: "thử" }, "agent:investigator"),
    ]);
    expect(s.approvals[0].decision).toBeNull();
    const s2 = apply(
      [ev(2, "approval.resolved", { approval_id: "apr_1", action: "hạ mức cảnh báo", reason: "thử", decision: "deny" }, "user")],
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

describe("agent nâng mức phát hiện", () => {
  it("đổi tier và mức của phát hiện đã có, và ghi dòng nhật ký", () => {
    const s = apply([
      ev(1, "finding.added", { scanner: "skillspector", rule_id: "EA2", severity: "MEDIUM", kind: "other", tier: "note", file: "SKILL.md", line: 1 }, "scanner:skillspector"),
      ev(2, "finding.raised", { scanner: "skillspector", rule_id: "EA2", file: "SKILL.md", line: 1, from_severity: "MEDIUM", to_severity: "HIGH", from_tier: "note", to_tier: "review", reason: "agent: đọc biến môi trường" }, "agent:investigator"),
    ]);
    expect(s.findings[0].tier).toBe("review");
    expect(s.findings[0].severity).toBe("HIGH");
    expect(s.log.at(-1)?.text).toContain("Agent nâng EA2 từ MEDIUM lên HIGH");
  });

  it("không có phát hiện khớp thì vẫn ghi dòng nhật ký, không thêm phát hiện", () => {
    const s = apply([
      ev(1, "finding.raised", { scanner: "skillspector", rule_id: "EA9", file: null, line: null, from_severity: "LOW", to_severity: "HIGH", from_tier: "note", to_tier: "note", reason: "x" }, "agent:investigator"),
    ]);
    expect(s.findings).toHaveLength(0);
    expect(s.log).toHaveLength(1);
  });
});

describe("chạy tiếp sau khi đã dừng", () => {
  it("finished, resumed, finished phát lại đúng thứ tự và trạng thái đúng từng bước", () => {
    const events = [
      ev(1, "run.finished", { status: "stopped", reason: "Người dùng bấm dừng" }, "user"),
      ev(2, "run.resumed", { from_step: "investigate", from_turn: null }, "workflow"),
      ev(3, "run.finished", { status: "done", reason: "completed" }, "workflow"),
    ];
    const afterFirst = apply(events.slice(0, 1));
    expect(afterFirst.status).toBe("stopped");
    const afterResume = apply(events.slice(0, 2));
    expect(afterResume.status).toBe("running");
    expect(afterResume.finishReason).toBeNull();
    const end = apply(events);
    expect(end.status).toBe("done");
    expect(end.lastSeq).toBe(3);
    // Phát lại toàn bộ không làm đổi kết quả.
    expect(apply([...events, ...events])).toEqual(end);
  });
});

describe("phát hiện không có file hoặc dòng", () => {
  it("không in null:null trong nhật ký", () => {
    const s = apply([
      ev(1, "finding.added", {
        scanner: "may-quet-demo",
        rule_id: "N1",
        severity: "LOW",
        kind: "info",
        tier: "note",
        file: null,
        line: null,
      }, "scanner:may-quet-demo"),
    ]);
    expect(s.log.at(-1)?.text).not.toContain("null");
    expect(s.findings[0].file).toBeNull();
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

describe("isQueued", () => {
  it("lượt đang chạy chưa có bước nào là đang chờ tới lượt", () => {
    expect(isQueued({ ...initialRunState, status: "running" })).toBe(true);
    expect(isQueued({ ...initialRunState, status: "running", steps: { fetch: "started" } })).toBe(false);
    expect(isQueued({ ...initialRunState, status: "done" })).toBe(false);
  });
});

describe("skills list and scan start", () => {
  it("giữ tổng số skill và thời điểm bắt đầu quét", () => {
    const skills = Array.from({ length: 100 }, (_, i) => `s${i}`);
    const state = apply([
      { ...ev(1, "source.fetched", { commit: "a".repeat(40), files: 3, total_bytes: 9, skills, skills_total: 130 }) },
      { ...ev(2, "step.started", { step: "scan" }), ts: "2026-01-01T00:00:00+00:00" },
    ]);
    expect(state.skills).toHaveLength(100);
    expect(state.skillsTotal).toBe(130);
    expect(state.scanStartedAt).toBe(Date.parse("2026-01-01T00:00:00+00:00"));
  });

  it("khi lượt dừng, bước đang chạy không còn hiện là đang chạy", () => {
    const events = [
      ev(1, "step.started", { step: "scan" }),
      ev(2, "run.finished", { status: "stopped", reason: "bạn đã dừng lượt này" }),
    ];
    const state = apply(events);
    expect(state.steps.scan).toBe("stopped");
    expect(state.status).toBe("stopped");
  });

  it("giữ câu tiếng Việt của lưu ý", () => {
    const note = "PE3 (HIGH) có thể đọc khoá; không đổi nhãn vì độ tin cậy 0,45 thấp hơn ngưỡng 0,7.";
    const state = apply([
      ev(1, "finding.added", { scanner: "skillspector", rule_id: "PE3", severity: "HIGH", kind: "credential_access",
        tier: "note", file: "scripts/a.sh", line: 4, note }, "scanner:skillspector"),
    ]);
    expect(state.findings[0].note).toBe(note);
  });

  it("note mà agent chuyển thì hiện lý do của agent", () => {
    const state = apply([
      ev(1, "finding.added", { scanner: "skillspector", rule_id: "PE3", severity: "MEDIUM", kind: "credential_access",
        tier: "note", file: "a.sh", line: 2, note: "PE3 (MEDIUM): ..." }, "scanner:skillspector"),
      ev(2, "finding.raised", { scanner: "skillspector", rule_id: "PE3", file: "a.sh", line: 2, from_severity: "MEDIUM",
        to_severity: "HIGH", from_tier: "note", to_tier: "note", reason: "đọc khoá SSH trong cùng hàm" }, "agent:investigator"),
    ]);
    expect(state.findings[0].note).toBe("đọc khoá SSH trong cùng hàm");
  });

  it("agent của bước viết hướng dẫn dừng không đổi thanh trạng thái của agent điều tra", () => {
    const state = apply([
      ev(1, "agent.finished", { agent: "guide-writer", stop_reason: "tool_errors", turns: 3 }, "agent:guide-writer"),
    ]);
    expect(state.agentStop).toBeNull();
    expect(state.log.at(-1)?.text).toContain("guide-writer");
  });

  it("agent điều tra dừng vẫn đặt trạng thái dừng", () => {
    const state = apply([
      ev(1, "agent.finished", { agent: "investigator", stop_reason: "max_turns", turns: 12 }, "agent:investigator"),
    ]);
    expect(state.agentStop).toBe("max_turns");
  });

  it("nhiều agent điều tra: agent xong sau không xoá trạng thái dừng sớm, số lượt được cộng", () => {
    const state = apply([
      ev(1, "agent.finished", { agent: "investigator", stop_reason: "budget_exhausted", turns: 4 }, "agent:investigator:1"),
      ev(2, "agent.finished", { agent: "investigator", stop_reason: "completed", turns: 2 }, "agent:investigator:2"),
    ]);
    expect(state.agentStop).toBe("budget_exhausted");
    expect(state.agentTurns).toBe(6);
  });

  it("sự kiện chia việc mới không làm hỏng trạng thái hiện tại", () => {
    const state = apply([
      ev(1, "route.decided", { route: "split", locations: 2, workers: 2, cap: 3, not_investigated: 0, reason: "" }),
      ev(2, "worker.started", { worker: 1, file: "SKILL.md", line: 1, severity: "HIGH" }),
      ev(3, "worker.finished", { worker: 1, status: "completed", stop_reason: "completed", turns: 1, duration_ms: 5 }),
      ev(4, "summary.published", { claims: [], rounds: 1, from_model: 0, deterministic: 0, omitted: 0 }),
    ]);
    expect(state.lastSeq).toBe(4);
    expect(state.agentStop).toBeNull();
  });

  it("agent dừng sớm thì nhật ký nhắc người dùng xem tiếp", () => {
    const state = apply([
      ev(1, "handoff.requested", { to: "human", reason: "agent điều tra dừng sớm (time_limit)" }, "workflow"),
    ]);
    expect(state.log.at(-1)).toMatchObject({ tone: "warn", text: "Cần bạn xem tiếp: agent điều tra dừng sớm (time_limit)" });
  });

  it("lý do làm đổi nhãn cũng có câu giải thích do agent ghi", () => {
    const state = apply([
      ev(1, "finding.added", { scanner: "skillspector", rule_id: "PE3", severity: "HIGH", kind: "credential_access",
        tier: "block", file: "a.sh", line: 2, note: "PE3 (HIGH): ... Đây là một lý do ra nhãn này." }, "scanner:skillspector"),
      ev(2, "finding.raised", { scanner: "skillspector", rule_id: "PE3", file: "a.sh", line: 2, from_severity: "HIGH",
        to_severity: "HIGH", from_tier: "block", to_tier: "block", reason: "đọc khoá SSH" }, "agent:investigator"),
    ]);
    expect(state.findings[0].note).toBe("đọc khoá SSH");
  });
});

describe("màu dòng 'Kết luận'", () => {
  it.each([
    [LABELS.NOT_RECOMMENDED, "bad"],
    [LABELS.REVIEW, "warn"],
    [LABELS.NO_ISSUES_SEEN, "ok"],
    [LABELS.INSUFFICIENT, "normal"],
  ])("%s → %s", (label, tone) => {
    const s = apply([ev(1, "verdict.decided", { label, scanned: [], not_scanned: [], errors: [] })]);
    expect(s.log).toEqual([{ seq: 1, text: `Kết luận: ${label}`, tone }]);
  });
});

describe("bước và sự kiện giao diện chưa biết", () => {
  it("không đổi nhãn, phát hiện hay trạng thái, và sự kiện sau vẫn được nhận", () => {
    const before = [
      ev(1, "step.started", { step: "verdict" }),
      ev(2, "verdict.decided", { label: LABELS.REVIEW, scanned: [], not_scanned: [], errors: [] }),
      ev(3, "step.finished", { step: "verdict", status: "done", duration_ms: 1 }),
    ];
    const known = apply(before);
    const unknown = apply(
      [
        ev(4, "step.started", { step: "later_step" }),
        ev(5, "source.later", { flags: [] }),
        ev(6, "step.finished", { step: "later_step", status: "skipped", duration_ms: 1 }),
      ],
      known,
    );
    expect(unknown.verdict).toEqual(known.verdict);
    expect(unknown.findings).toEqual(known.findings);
    expect(unknown.status).toBe("running");
    expect(unknown.lastSeq).toBe(6);
    const end = apply([ev(7, "run.finished", { status: "done", reason: "" })], unknown);
    expect(end.status).toBe("done");
    expect(end.steps.verdict).toBe("done");
  });
});

describe("bước kiểm tra nguồn", () => {
  it("nhật ký ghi 'Kiểm tra nguồn', kể cả khi phát lại lượt đã lưu; dữ liệu được giữ", () => {
    const s = apply([
      ev(1, "step.started", { step: "trust" }),
      ev(2, "source.trust", { flags: [] }),
      ev(3, "step.finished", { step: "trust", status: "done", duration_ms: 1 }),
    ]);
    expect(s.log.map((l) => l.text)).toEqual(["Bắt đầu: Kiểm tra nguồn", "Xong: Kiểm tra nguồn"]);
    expect(s.trust).toEqual({ flags: [] });
  });
});
