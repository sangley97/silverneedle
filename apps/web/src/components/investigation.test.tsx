import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { InvestigationBox, InvestigationDetail } from "@/components/investigation";
import { initialRunState, runReducer, type RunState } from "@/state/run-reducer";
import type { SilverNeedleEvent } from "@/domain/types";

const ev = (seq: number, type: string, data: unknown, actor = "workflow") =>
  ({ seq, type, actor, data, run_id: "r", trace_id: "t", span_id: "s", parent_span_id: null, ts: "2027-01-02T00:00:00Z", schema_version: 1 }) as unknown as SilverNeedleEvent;
const apply = (events: SilverNeedleEvent[], from: RunState = initialRunState) =>
  events.reduce((state, event) => runReducer(state, { type: "event", event }), from);

const route = (kind: string, locations: number, workers: number, notInvestigated = 0) =>
  ({ route: kind, locations, workers, cap: 3, not_investigated: notInvestigated, reason: "" });
const started = (worker: number, line: number) => ({ worker, file: "SKILL.md", line, severity: "HIGH" });
const finished = (worker: number, status: string, stop: string | null, turns = 2) =>
  ({ worker, status, stop_reason: stop, turns, duration_ms: 5 });
const finding = (tier: string, scanner = "skillspector", line = 1) =>
  ({ scanner, rule_id: "R", severity: "HIGH", kind: "other", tier, file: "SKILL.md", line, note: null });
const call = { model: "m", input_tokens: 1, cache_read_tokens: 0, cache_write_tokens: 0, output_tokens: 1, duration_ms: 1, attempt: 1 };

const split = apply([
  ev(1, "step.started", { step: "investigate" }),
  ev(2, "route.decided", route("split", 5, 3, 2)),
  ev(3, "worker.started", started(1, 1)),
  ev(4, "worker.started", started(2, 2)),
  ev(5, "worker.started", started(3, 3)),
  ev(6, "model.called", call, "agent:investigator:2"),
  ev(7, "tool.finished", { tool: "read_file", args_summary: "đọc SKILL.md", status: "ok", duration_ms: 1 }, "agent:investigator:2"),
  ev(8, "worker.finished", finished(1, "partial", "max_turns", 20)),
  ev(9, "worker.finished", finished(3, "completed", "completed", 1)),
]);

const detail = (state: RunState) => renderToStaticMarkup(<InvestigationDetail state={state} />);
const box = (state: RunState, link: "open" | "ended" = "ended") =>
  renderToStaticMarkup(<InvestigationBox state={state} link={link} />);

describe("reducer: mỗi agent một trạng thái", () => {
  it("lượt gọi model và thao tác gần nhất đi vào đúng agent, agent xong sau không đè agent trước", () => {
    expect(split.workers.map((w) => [w.worker, w.status, w.turns, w.lastAction])).toEqual([
      [1, "partial", 20, null],
      [2, "running", 1, "đọc SKILL.md"],
      [3, "completed", 1, null],
    ]);
    expect(split.workers[0].stopReason).toBe("max_turns");
  });

  it("chạy tiếp lượt thì bỏ dữ liệu điều tra cũ", () => {
    const resumed = apply([ev(10, "run.resumed", { from_step: "investigate", from_turn: null })], split);
    expect([resumed.route, resumed.workers, resumed.summary, resumed.raised]).toEqual([null, [], null, 0]);
  });
});

describe("trang Đang kiểm tra: dưới bước điều tra", () => {
  it("split: nói chia cho mấy agent, số chỗ chưa xem, và một cột cho mỗi agent", () => {
    const html = detail(split);
    expect(html).toContain("5 chỗ cần xem, chia cho 3 agent");
    expect(html).toContain("2 chỗ còn lại chưa được agent xem");
    for (const text of ["SKILL.md:1", "SKILL.md:2", "SKILL.md:3", "Dừng sớm", "Đã hết số lượt cho phép", "Đang chạy", "đọc SKILL.md"])
      expect(html).toContain(text);
    expect(html.match(/<li/g)).toHaveLength(3);
  });

  it("none và single nói đúng như vậy, không vẽ cột trống", () => {
    const none = detail(apply([ev(1, "route.decided", route("none", 0, 0))]));
    expect(none).toContain("Không có chỗ nào cần agent đọc thêm");
    expect(none).not.toContain("<li");
    const single = detail(apply([ev(1, "route.decided", route("single", 1, 1)), ev(2, "worker.started", started(1, 4))]));
    expect(single).toContain("1 chỗ cần xem, giao cho 1 agent");
    expect(single.match(/<li/g)).toHaveLength(1);
  });

  it("lượt đã dừng thì agent chưa xong không còn ghi là đang chạy", () => {
    const html = detail(apply([ev(10, "run.finished", { status: "stopped", reason: "dừng" })], split));
    expect(html).not.toContain("Đang chạy");
    expect(html).toContain("Đã dừng");
  });

  it("dòng gộp đếm mục giữ nguyên, thêm và nâng mức, chỉ sau khi bước điều tra xong", () => {
    const state = apply([
      ev(1, "route.decided", route("split", 2, 2)),
      ev(2, "finding.added", finding("review")),
      ev(3, "finding.added", finding("note", "skillspector", 2)),
      ev(4, "finding.raised", { scanner: "skillspector", rule_id: "R", file: "SKILL.md", line: 2, from_severity: "MEDIUM", to_severity: "HIGH", from_tier: "note", to_tier: "review", reason: "x" }),
      ev(5, "finding.added", finding("review", "agent", 3)),
    ]);
    expect(detail(state)).not.toContain("Sau khi gộp");
    const done = apply([ev(6, "step.finished", { step: "investigate", status: "done", duration_ms: 1 })], state);
    expect(detail(done)).toContain("Sau khi gộp: giữ nguyên 1 mục, thêm 1, nâng mức 1.");
  });

  it("lượt cũ không có route thì không hiện gì", () => {
    expect(detail(initialRunState)).toBe("");
    expect(box(initialRunState)).toBe("");
  });
});

const claims = (n: number) =>
  Array.from({ length: n }, (_, i) => ({ file: "SKILL.md", line: i + 1, severity: "HIGH", text: `Câu số ${i + 1}.` }));
const summary = (n: number, extra = {}) => ({ claims: claims(n), rounds: 1, from_model: n, deterministic: 0, omitted: 0, ...extra });

describe("trang Kết quả: khung Điều tra", () => {
  it("đếm agent đã chạy, xong, chỗ chưa điều tra, và ghi rõ ai viết tóm tắt", () => {
    const html = box(apply([ev(10, "summary.published", summary(2))], split));
    expect(html).toMatch(/Agent đã chạy<\/dt><dd[^>]*>3</);
    expect(html).toMatch(/Chạy xong<\/dt><dd[^>]*>1</);
    expect(html).toMatch(/Chỗ chưa được agent xem<\/dt><dd[^>]*>2</);
    expect(html).toContain("Tóm tắt do model viết, code đã đối chiếu; không quyết định nhãn");
    expect(html).toContain("Câu số 2.");
    expect(html).not.toContain("<details");
  });

  it("nhiều câu thì hiện vài câu đầu, phần còn lại mở thêm", () => {
    const html = box(apply([ev(10, "summary.published", summary(18, { omitted: 4 }))], split));
    const more = html.slice(html.indexOf("<details"));
    expect(more).toContain("Xem thêm 14 câu");
    expect(more).toContain("Câu số 18.");
    expect(more).not.toContain("Câu số 4.");
    expect(html).toContain("Còn 4 phát hiện không nằm trong bản tóm tắt");
  });

  it("chữ của model là văn bản thường", () => {
    const html = box(apply([ev(10, "summary.published", {
      claims: [{ file: "a.md", line: 1, severity: "HIGH", text: "<img src=x> [link](https://x.invalid)" }],
      rounds: 1, from_model: 1, deterministic: 0, omitted: 0 })], split));
    expect(html).toContain("&lt;img src=x&gt;");
    expect(html).not.toContain("<a ");
  });

  it("câu do code dựng không lặp lại vị trí đã ghi ở đầu dòng", () => {
    const html = box(apply([ev(10, "summary.published", {
      claims: [{ file: "a.md", line: 1, severity: "HIGH", text: "HIGH tại a.md:1: R (HIGH): lý do." }],
      rounds: 4, from_model: 0, deterministic: 1, omitted: 0 })], split));
    expect(html).not.toContain("HIGH tại a.md:1");
    expect(html).toContain("1 câu do code dựng");
  });

  it("split chỉ có lưu ý thì nói vì sao không có tóm tắt", () => {
    const state = apply([ev(10, "finding.added", finding("note")), ev(11, "step.started", { step: "trust" })], split);
    expect(box(state)).toContain("Không có bản tóm tắt: các phát hiện đều là lưu ý, không đổi nhãn");
  });

  it.each([
    ["đang viết", [], "open", "Đang viết bản tóm tắt"],
    ["không viết được", [ev(11, "step.started", { step: "trust" })], "open", "Không có bản tóm tắt: lượt này không tạo được"],
    ["dừng trước", [ev(11, "run.finished", { status: "stopped", reason: "x" })], "ended", "lượt dừng hoặc lỗi trước khi viết xong"],
  ] as const)("split có phát hiện đổi nhãn, %s", (_name, more, link, sentence) => {
    const state = apply([ev(10, "finding.added", finding("review")), ...more], split);
    expect(box(state, link)).toContain(sentence);
  });

  it("một agent hoặc không agent thì nói vì sao không có tóm tắt", () => {
    expect(box(apply([ev(1, "route.decided", route("single", 1, 1))]))).toContain("chỉ viết khi có từ 2 agent");
    expect(box(apply([ev(1, "route.decided", route("none", 0, 0))]))).toContain("Không có chỗ nào cần agent đọc thêm");
  });
});
