import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { Places } from "@/components/places";

const places = Array.from({ length: 20 }, (_, i) => `README.md:${i + 1}`);
const render = (list: string[], open: boolean) =>
  renderToStaticMarkup(<Places places={list} open={open} onToggle={() => {}} />);
const shown = (html: string) => [...html.matchAll(/<li[^>]*>([^<]*)<\/li>/g)].map((m) => m[1]);

describe("Places", () => {
  it("đóng: 3 vị trí đầu và nút 'Xem thêm N vị trí'", () => {
    const html = render(places, false);
    expect(shown(html)).toEqual(places.slice(0, 3));
    expect(html).toMatch(/<button[^>]*aria-expanded="false"[^>]*>Xem thêm 17 vị trí<\/button>/);
  });

  it("mở: đủ mọi vị trí và nút thu gọn", () => {
    const html = render(places, true);
    expect(shown(html)).toEqual(places);
    expect(html).toMatch(/<button[^>]*aria-expanded="true"[^>]*>Thu gọn<\/button>/);
  });

  it("từ 3 vị trí trở xuống thì không có nút", () => {
    expect(render(places.slice(0, 3), false)).not.toContain("<button");
    expect(render([], false)).toBe("");
  });
});
