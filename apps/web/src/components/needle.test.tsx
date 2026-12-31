import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { NeedleLogo, NeedleScene, NeedleVerdict } from "@/components/needle";

describe("cây kim", () => {
  it.each([
    ["logo", <NeedleLogo key="l" />],
    ["scene", <NeedleScene key="s" />],
    ["verdict", <NeedleVerdict key="v" />],
  ])("%s là hình trang trí (aria-hidden)", (_name, node) => {
    expect(renderToStaticMarkup(node)).toMatch(/^<svg[^>]*aria-hidden="true"/);
  });

  it("scene xuyên qua ba lớp file", () => {
    const html = renderToStaticMarkup(<NeedleScene />);
    for (const name of ["SKILL.md", "scripts/", "README.md"]) expect(html).toContain(name);
  });

  it("chưa có nhãn thì đầu kim màu bạc", () => {
    expect(renderToStaticMarkup(<NeedleVerdict />)).toContain("fill:var(--silver)");
    expect(renderToStaticMarkup(<NeedleVerdict label={null} />)).toContain("fill:var(--silver)");
  });

  it.each([
    ["NOT_RECOMMENDED", "bad"],
    ["REVIEW", "warn"],
    ["NO_ISSUES_SEEN", "ok"],
    ["INSUFFICIENT", "unk"],
  ] as const)("đầu kim mang màu nhãn %s", (label, token) => {
    expect(renderToStaticMarkup(<NeedleVerdict label={label} />)).toContain(`fill:var(--${token})`);
  });
});
