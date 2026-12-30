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

function render(): string {
  const state: RunState = {
    ...initialRunState,
    runId: "r1",
    status: "done",
    sourceUrl: "https://github.com/owner/example-skill",
    commit: "0123456789abcdef",
    latestCommit: "0123456789abcdef",
    verdict: { label: "Chưa thấy vấn đề trong phần đã quét", scanned: [], notScanned: [], errors: [] },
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

describe("trang kết quả: khung nhãn đứng trước trong DOM", () => {
  it("khung nhãn bảo mật đứng trước phần hướng dẫn và hỏi đáp, cho cả điện thoại và máy tính", () => {
    const html = render();
    const aside = html.indexOf("<aside");
    const article = html.indexOf("<article");
    expect(aside).toBeGreaterThan(-1);
    expect(article).toBeGreaterThan(aside);
    expect(html.indexOf("Nhãn bảo mật")).toBeLessThan(html.indexOf("Kết quả kiểm tra"));
  });

  it("trên máy tính, lưới vẫn đặt hướng dẫn ở cột trái và nhãn ở cột phải", () => {
    const html = render();
    expect(html).toMatch(/<aside[^>]*md:col-start-2[^>]*md:row-start-1/);
    expect(html).toMatch(/<article[^>]*md:col-start-1[^>]*md:row-start-1/);
    expect(html).toContain("md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]");
  });
});
