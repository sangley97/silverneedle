import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { LABELS } from "@/domain/labels";
import type { LibraryState } from "@/state/use-library";
import { EXAMPLE_LINKS } from "@/lib/examples";
import { CheckPage } from "@/pages/check-page";

// Chỉ đọc cấu trúc HTML: thư viện là trạng thái cố định, không gọi API.
const mock = vi.hoisted(() => ({ library: null as unknown }));
vi.mock("@/state/use-library", () => ({ useLibrary: () => mock.library }));

function render(library: LibraryState): string {
  mock.library = { ...library, reload: () => {} };
  return renderToStaticMarkup(
    <MemoryRouter>
      <CheckPage />
    </MemoryRouter>,
  );
}

const count = (html: string, text: string) => html.split(text).length - 1;

describe("trang Kiểm tra", () => {
  it("có tiêu đề, ba thẻ repo mẫu và ba cột 'Bạn nhận được gì', theo thứ tự đó", () => {
    const html = render({ status: "ok", rows: [] });
    const title = html.indexOf("Biết rõ skill trước khi cài");
    const examples = html.indexOf("Thử với repo đã kiểm tra");
    const get = html.indexOf("Bạn nhận được gì");
    expect(title).toBeGreaterThan(-1);
    expect(examples).toBeGreaterThan(title);
    expect(get).toBeGreaterThan(examples);
    expect(count(html, "Dùng link này")).toBe(EXAMPLE_LINKS.length);
    expect(html).toContain("Chỉ đọc, không chạy mã trong repo.");
  });

  it.each([
    ["thư viện trống", { status: "ok", rows: [] }],
    ["thư viện lỗi", { status: "error", message: "lỗi" }],
    ["đang tải", { status: "loading" }],
  ] as [string, LibraryState][])("thẻ mẫu không có nhãn khi %s", (_name, library) => {
    const html = render(library);
    for (const text of Object.values(LABELS)) expect(html).not.toContain(text);
    expect(html).not.toContain("Xem kết quả");
  });

  it.each(Object.entries(LABELS))("thẻ có lượt đúng link thì hiện đủ chữ nhãn %s và 'Xem kết quả'", (key, text) => {
    const html = render({
      status: "ok",
      rows: [
        {
          runId: "r 1",
          sourceUrl: EXAMPLE_LINKS[1],
          label: key as keyof typeof LABELS,
          commit: "abc",
          checkedAt: "2026-12-30T00:00:00Z",
        },
      ],
    });
    expect(count(html, text)).toBe(1);
    expect(count(html, "Xem kết quả")).toBe(1);
    expect(html).toContain('href="/runs/r%201/result"');
  });
});
