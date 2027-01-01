import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryCard } from "./memory-card";

const render = (replaces: boolean) =>
  renderToStaticMarkup(
    <MemoryCard id="q1" proposal={{ key: "reply-length", text: "<b>trả lời ngắn</b>", replaces }} onDecide={async () => null} />,
  );

describe("thẻ hỏi trước khi ghi nhớ", () => {
  it("hiện câu hỏi, đúng nội dung sẽ ghi dạng chữ, và hai nút", () => {
    const html = render(false);
    expect(html).toContain("Ghi nhớ nội dung này?");
    expect(html).toContain("&lt;b&gt;trả lời ngắn&lt;/b&gt;");
    expect(html).toContain("Khoá: reply-length.");
    expect(html).toContain(">Duyệt</button>");
    expect(html).toContain(">Từ chối</button>");
    expect(html).not.toContain("Sẽ thay mục");
  });

  it("nói rõ khi sẽ thay mục đang có", () => {
    expect(render(true)).toContain("Sẽ thay mục đang có cùng khoá.");
  });
});
