import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { LABELS, type LabelKey } from "@/domain/labels";
import type { LibraryRow } from "@/domain/library";
import type { LibraryState } from "@/state/use-library";
import { LibraryPage } from "@/pages/library-page";

const mock = vi.hoisted(() => ({ library: null as unknown }));
vi.mock("@/state/use-library", () => ({ useLibrary: () => mock.library }));

function render(library: LibraryState): string {
  mock.library = { ...library, reload: () => {} };
  return renderToStaticMarkup(
    <MemoryRouter>
      <LibraryPage />
    </MemoryRouter>,
  );
}

const row = (runId: string, label: LabelKey): LibraryRow => ({
  runId,
  sourceUrl: `https://github.com/owner/${runId}`,
  label,
  commit: "0123456789abcdef",
  checkedAt: "2026-12-30T12:00:00Z",
});

const text = (html: string) => html.replace(/<[^>]+>/g, "");

describe("trang Thư viện", () => {
  const html = () => render({ status: "ok", rows: [row("a", "REVIEW"), row("b", "REVIEW"), row("c", "INSUFFICIENT")] });

  it("nút lọc đủ chữ nhãn, kèm số lượng và aria-pressed", () => {
    const buttons = [...html().matchAll(/<button[^>]*aria-pressed="(true|false)"[^>]*>(.*?)<\/button>/g)].map(
      (m) => [m[1], text(m[2])],
    );
    expect(buttons).toEqual([
      ["true", "Tất cả (3)"],
      ["false", `✕${LABELS.NOT_RECOMMENDED} (0)`],
      ["false", `!${LABELS.REVIEW} (2)`],
      ["false", `✓${LABELS.NO_ISSUES_SEEN} (0)`],
      ["false", `?${LABELS.INSUFFICIENT} (1)`],
    ]);
  });

  it("mỗi lượt một mục danh sách: link kết quả và link GitHub riêng, không lồng nhau", () => {
    const out = html();
    expect(out).not.toContain("<table");
    expect(out.match(/<li/g)).toHaveLength(3);
    expect(out).toContain('href="/runs/a/result"');
    expect(out).toContain('href="https://github.com/owner/a"');
    expect(out).not.toMatch(/<a [^>]*>(?:(?!<\/a>).)*<a /);
    expect(out).toContain("0123456<");
    expect(out).toContain("Kiểm tra repo mới");
  });

  it("thư viện trống, đang tải, lỗi", () => {
    const empty = render({ status: "ok", rows: [] });
    expect(empty).toContain("Chưa có lượt nào có kết luận");
    expect(empty).not.toContain("aria-pressed");
    expect(render({ status: "loading" })).toContain("Đang tải thư viện");
    expect(render({ status: "error", message: "lỗi X" })).toMatch(/role="alert".*lỗi X.*Thử lại/s);
  });
});
