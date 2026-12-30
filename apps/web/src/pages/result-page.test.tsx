import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router";
import { initialRunState, type RunState } from "@/state/run-reducer";
import { ResultPage } from "@/pages/result-page";

// Chỉ đọc cấu trúc HTML: hook trả về trạng thái cố định, không gọi API.
const mock = vi.hoisted(() => ({ state: null as unknown }));
vi.mock("@/state/use-run", () => ({
  useRun: () => ({ state: mock.state, link: "ended", actionError: null }),
}));
vi.mock("@/state/use-guide", () => ({ useGuide: () => ({ guide: null, error: null }) }));

function render(overrides: Partial<RunState> = {}): string {
  const state: RunState = {
    ...initialRunState,
    runId: "r1",
    status: "done",
    sourceUrl: "https://github.com/owner/example-skill",
    commit: "0123456789abcdef",
    latestCommit: "0123456789abcdef",
    verdict: { label: "Chưa thấy vấn đề trong phần đã quét", scanned: [], notScanned: [], errors: [] },
    ...overrides,
  };
  mock.state = state;
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={["/runs/r1/result"]}>
      <Routes>
        <Route path="/runs/:runId/result" element={<ResultPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("trang kết quả: thứ tự đọc", () => {
  it("tiêu đề h1 và link repo đứng trước, rồi đến khung 'Nhãn bảo mật', rồi đến phần hướng dẫn và hỏi đáp", () => {
    const html = render();
    const h1 = html.indexOf("<h1");
    const url = html.indexOf("https://github.com/owner/example-skill");
    const aside = html.indexOf("<aside");
    const label = html.indexOf("Nhãn bảo mật");
    const article = html.indexOf("<article");
    expect(h1).toBeGreaterThan(-1);
    expect(url).toBeGreaterThan(h1);
    expect(label).toBeGreaterThan(url);
    expect(aside).toBeLessThan(article);
    expect(article).toBeGreaterThan(label);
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

  it("trên máy tính, lưới vẫn đặt hướng dẫn ở cột trái và nhãn ở cột phải", () => {
    const html = render();
    expect(html).toMatch(/<aside[^>]*md:col-start-2[^>]*md:row-start-1/);
    expect(html).toMatch(/<article[^>]*md:col-start-1[^>]*md:row-start-1/);
    expect(html).toContain("md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]");
  });
});
