import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router";
import { LABELS } from "@/domain/labels";
import type { GuideResponse } from "@/domain/guide";
import { initialRunState, type FindingInfo, type RunState } from "@/state/run-reducer";
import { ResultPage } from "@/pages/result-page";

// Chỉ đọc cấu trúc HTML: hook trả về trạng thái cố định, không gọi API.
const mock = vi.hoisted(() => ({ state: null as unknown, link: "ended", guide: null as unknown }));
vi.mock("@/state/use-run", () => ({
  useRun: () => ({ state: mock.state, link: mock.link, actionError: "API không trả lời" }),
}));
vi.mock("@/state/use-guide", () => ({ useGuide: () => ({ guide: mock.guide, error: null }) }));

const point = (text: string) => ({ text, citations: [{ file: "SKILL.md", line: 3, quote: "câu trích gốc" }] });
const GUIDE: GuideResponse = {
  status: "done",
  reason: "",
  sections: {
    what: [point("Ý làm gì")],
    when: [],
    start: [point("Ý bắt đầu")],
    features: [],
    cautions: [point("Ý lưu ý")],
  },
  unknown: ["Điều chưa biết"],
};

const verdict = (label: string) => ({ label, scanned: [], notScanned: ["lịch sử commit: không quét"], errors: [] });

function render(overrides: Partial<RunState> = {}, guide: GuideResponse | null = GUIDE, link = "ended"): string {
  const state: RunState = {
    ...initialRunState,
    runId: "r1",
    status: "done",
    sourceUrl: "https://github.com/owner/example-skill",
    commit: "0123456789abcdef",
    latestCommit: "0123456789abcdef",
    verdict: verdict(LABELS.NO_ISSUES_SEEN),
    ...overrides,
  };
  mock.state = state;
  mock.guide = guide;
  mock.link = link;
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={["/runs/r1/result"]}>
      <Routes>
        <Route path="/runs/:runId/result" element={<ResultPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

const count = (html: string, text: string) => html.split(text).length - 1;
const tabs = (html: string) => [...html.matchAll(/role="tab"[^>]*>([^<]*)</g)].map((m) => m[1]);

describe("trang kết quả: thứ tự đọc", () => {
  it("h1, link repo, nhãn, rồi hai khung bằng chứng, rồi hướng dẫn và hỏi đáp", () => {
    const html = render();
    const order = [
      "<h1",
      "https://github.com/owner/example-skill",
      "Nhãn bảo mật",
      "Vì sao ra nhãn này",
      "Lưu ý, không đổi nhãn",
      "Đã quét",
      "Chưa quét",
      "Độ tin cậy của nguồn",
      "<article",
      "Hỏi thêm về skill này",
    ].map((text) => html.indexOf(text));
    expect(order.every((at) => at > -1)).toBe(true);
    expect([...order].sort((a, b) => a - b)).toEqual(order);
  });

  it("cảnh báo 'repo có commit mới' vẫn đứng trên cùng, trước h1", () => {
    const html = render({ latestCommit: "fedcba9876543210" });
    expect(html.indexOf("Repo đã có commit mới")).toBeGreaterThan(-1);
    expect(html.indexOf("Repo đã có commit mới")).toBeLessThan(html.indexOf("<h1"));
  });

  it("cảnh báo 'agent dừng sớm' vẫn đứng trên cùng, trước h1", () => {
    const html = render({ agentStop: "max_turns" });
    expect(html.indexOf("Agent dừng sớm")).toBeGreaterThan(-1);
    expect(html.indexOf("Agent dừng sớm")).toBeLessThan(html.indexOf("<h1"));
  });

  it("trên máy tính, lưới hai cột 1,6 và 1: hướng dẫn trái, hỏi đáp phải và dính", () => {
    const html = render();
    expect(html).toContain("md:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]");
    expect(html).toMatch(/<aside[^>]*md:sticky/);
    expect(html.indexOf("<article")).toBeLessThan(html.indexOf("<aside"));
  });

  it("commit rút gọn, commit đầy đủ trong title", () => {
    expect(render()).toMatch(/title="0123456789abcdef"[^>]*>commit 0123456</);
  });
});

describe("trang kết quả: nhãn", () => {
  it.each([
    ["NOT_RECOMMENDED", "Có dấu hiệu nghiêm trọng. Xem lý do ở dưới trước khi làm gì tiếp."],
    ["REVIEW", "Có chỗ cần bạn đọc lại trước khi cài."],
    ["INSUFFICIENT", "Có phần chưa quét được nên chưa thể kết luận. Đây không phải kết quả tốt."],
    ["NO_ISSUES_SEEN", "Nhãn chỉ nói về phần đã quét, không cam kết cho phần còn lại."],
  ] as const)("%s hiện đủ chữ nhãn và câu giải thích", (key, sentence) => {
    const html = render({ verdict: verdict(LABELS[key]) });
    expect(html).toContain(`<span>${LABELS[key]}</span>`);
    expect(html).toContain(sentence);
  });

  it("đếm cảnh báo, lưu ý và máy quét hoàn tất, không cộng số file", () => {
    const finding = (seq: number, tier: FindingInfo["tier"]) => ({
      seq, tier, scanner: "a", ruleId: "R", severity: "HIGH", kind: "k", file: null, line: null, note: `n${seq}`,
    });
    const scanner = (name: string, status: string) => ({ scanner: name, version: "1", status, scannedCount: 4, gaps: [] });
    const html = render({
      findings: [finding(1, "block"), finding(2, "review"), finding(3, "note")],
      scanners: [scanner("a", "ok"), scanner("b", "error")],
    });
    expect(html).toMatch(/>2<\/strong> cảnh báo/);
    expect(html).toMatch(/>1<\/strong> lưu ý/);
    expect(html).toMatch(/>1\/2<\/strong> máy quét hoàn tất/);
    expect(html).not.toContain("8 file");
  });

  it("phát hiện cùng câu hiện một lần kèm số lần, cả ở lý do và lưu ý; số ở dải nhãn giữ nguyên", () => {
    const finding = (seq: number, tier: FindingInfo["tier"], note: string) => ({
      seq, tier, note, scanner: "a", ruleId: "AS3", severity: "HIGH", kind: "k", file: "README.md", line: seq,
    });
    const notes = Array.from({ length: 20 }, (_, i) => finding(i + 1, "note", "Câu lưu ý AS3"));
    const html = render({ findings: [...notes, finding(21, "review", "Câu lý do"), finding(22, "review", "Câu lý do")] });
    expect(count(html, "Câu lưu ý AS3")).toBe(1);
    expect(count(html, "Câu lý do")).toBe(1);
    expect(html).toContain("(20 lần)");
    expect(html).toContain("(2 lần)");
    expect(html).toContain("Xem thêm 17 vị trí");
    expect(html).toMatch(/>20<\/strong> lưu ý/);
  });

  it("đang tải: không gán nhãn nào", () => {
    const html = render({ verdict: null }, null, "open");
    expect(html).toContain("Đang tải kết quả…");
    for (const text of Object.values(LABELS)) expect(html).not.toContain(text);
  });

  it("lượt thất bại: chưa có kết luận, có lý do, không gán nhãn", () => {
    const html = render({ verdict: null, status: "failed", finishReason: "fetch failed" });
    expect(html).toContain("Chưa có kết luận");
    expect(html).toContain("Lượt thất bại: fetch failed");
    for (const text of Object.values(LABELS)) expect(html).not.toContain(text);
  });

  it("không tìm thấy lượt và lỗi API vẫn báo", () => {
    expect(render({}, null, "missing")).toContain("Không tìm thấy lượt r1.");
    expect(render({}, null, "unreachable")).toContain("API không trả lời");
  });

  it("'Chưa quét' có trong HTML mà không cần bấm", () => {
    const html = render();
    const at = html.indexOf("lịch sử commit: không quét");
    expect(at).toBeGreaterThan(-1);
    const before = html.slice(0, at);
    expect(count(before, "<details")).toBe(count(before, "</details>"));
    expect(before).not.toContain('role="tab"');
  });
});

describe("trang kết quả: hướng dẫn", () => {
  it("chia tab theo GUIDE_SECTIONS, bỏ tab trống, mở sẵn tab đầu", () => {
    const html = render();
    expect(tabs(html)).toEqual(["Dùng để làm gì", "Cách bắt đầu", "Giới hạn và lưu ý"]);
    expect(html).toContain("Ý làm gì");
    expect(html).toContain("Điều chưa biết");
  });

  it("'Không nên cài' không có tab 'Cách bắt đầu', câu giải thích đứng trên các tab", () => {
    const html = render({ verdict: verdict(LABELS.NOT_RECOMMENDED) });
    expect(tabs(html)).toEqual(["Dùng để làm gì", "Giới hạn và lưu ý"]);
    expect(html.indexOf("Đã ẩn phần Cách bắt đầu")).toBeGreaterThan(-1);
    expect(html.indexOf("Đã ẩn phần Cách bắt đầu")).toBeLessThan(html.indexOf('role="tablist"'));
    expect(html).not.toContain("Ý bắt đầu");
  });

  it("trích dẫn: file:dòng luôn hiện, câu trích đóng sẵn", () => {
    const html = render();
    expect(html).toMatch(/<button[^>]*aria-expanded="false"[^>]*>SKILL.md:3</);
    expect(html).not.toContain("câu trích gốc");
  });
});

describe("trang kết quả: skill và hỏi đáp", () => {
  const skills = Array.from({ length: 23 }, (_, i) => `skills/s${i + 1}`);

  it("trên 5 skill thì hiện 5 và nút xem tất cả", () => {
    const html = render({ skills, skillsTotal: 23 });
    expect(html).toContain("skills/s5<");
    expect(html).not.toContain("skills/s6<");
    expect(html).toContain("Xem tất cả 23 skill");
    expect(html.indexOf("Repo có 23 skill")).toBeLessThan(html.indexOf("Hướng dẫn</h2>"));
  });

  it("từ 2 đến 5 skill thì hiện hết, không có nút xem tất cả", () => {
    const html = render({ skills: skills.slice(0, 2), skillsTotal: 2 });
    expect(html).toContain("skills/s2<");
    expect(html).not.toContain("Xem tất cả");
  });

  it("có ba câu gợi ý khi chưa có câu hỏi", () => {
    const html = render();
    for (const q of ["Skill này dùng khi nào?", "Skill này đọc hoặc sửa file nào?", "Skill này có giới hạn gì?"]) {
      expect(html).toContain(`>${q}</button>`);
    }
  });
});

describe("trang kết quả: bước chưa biết", () => {
  it("trang giống hệt khi lượt có thêm một bước giao diện chưa biết", () => {
    const steps = { verdict: "done", guide: "done" } as const;
    expect(render({ steps: { ...steps, later_step: "done" } })).toBe(render({ steps }));
  });
});
