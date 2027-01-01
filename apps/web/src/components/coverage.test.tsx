import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ScopeBox } from "@/components/coverage";

const mention = (i: number) => `install_check: docs/f${i}.md: nhắc tới a${i}.md nhưng file không có trong skill; không quét`;
// Dòng dài bị core cắt ở 200 ký tự, mất đoạn "file không có trong skill".
const CUT = "install_check: CHANGELOG.md: nhắc tới SKILL.md, index.md, CONTEXT.md, agen…";
const IMPORTANT = [
  "skillspector: các phân tích bằng LLM: đang tắt nên không chạy: meta_analyzer",
  "skillspector: docs/h.md: lý do static_parse_limit: A security-relevant expression could not be fully resolved…",
  "install_check: SKILL.md: chạy install.sh nhưng file không có trong skill",
  "skillspector: SKILL.md: nhắc tới ../x.md nằm ngoài skill dòng 3",
  "osv-scanner: requirements.txt: không ghim phiên bản nên không tra",
  "scan: chỉ quét thư mục pkg; phần còn lại của repo chưa xem",
  "chạy thử: không chạy mã của dự án",
  "lịch sử commit: không quét",
];
const render = (notScanned: string[]) => renderToStaticMarkup(<ScopeBox scanners={[]} notScanned={notScanned} />);
// Phần nhìn thấy khi chưa bấm gì: bỏ mọi thân <details>, giữ dòng <summary>.
const visible = (html: string) => {
  let out = html;
  let before = "";
  while (out !== before) {
    before = out;
    out = out.replace(/<details[^>]*>(<summary[^>]*>(?:(?!<\/summary>).)*<\/summary>)(?:(?!<\/?details).)*<\/details>/g, "$1");
  }
  return out;
};

describe("Chưa quét: repo nhiều dòng", () => {
  const lines = [...Array.from({ length: 50 }, (_, i) => mention(i)), CUT, ...IMPORTANT];
  const html = render(lines);

  it("dòng quan trọng luôn thấy, đứng trước dòng gộp", () => {
    const seen = visible(html);
    const gathered = seen.indexOf("51 mục nhắc tới file không có trong skill");
    expect(gathered).toBeGreaterThan(-1);
    for (const text of [
      "đang tắt nên không chạy",
      "Máy quét không phân giải hết",
      "chạy install.sh nhưng file không có trong skill",
      "nằm ngoài skill",
      "không ghim phiên bản",
      "chỉ quét thư mục pkg",
      "chạy thử: không chạy mã của dự án",
      "lịch sử commit: không quét",
    ]) {
      expect(seen.indexOf(text), text).toBeGreaterThan(-1);
      expect(seen.indexOf(text), text).toBeLessThan(gathered);
    }
  });

  it("dòng nhắc tới nằm trong phần mở được, kể cả dòng bị cắt, không bỏ dòng nào", () => {
    const seen = visible(html);
    expect(seen).not.toContain("nhắc tới a0.md");
    expect(seen).not.toContain("agen…");
    for (let i = 0; i < 50; i++) expect(html).toContain(mention(i));
    expect(html).toContain(CUT);
    expect(html).toContain("Câu gốc của máy quét");
  });

  it("tổng số thấy ngay khi thu gọn", () => {
    expect(visible(html)).toContain("Chưa quét (59 mục)");
  });
});

describe("Chưa quét: repo ít dòng", () => {
  it("không gộp, mọi dòng hiện như trước", () => {
    const html = render([mention(1), mention(2), "lịch sử commit: không quét"]);
    const seen = visible(html);
    expect(seen).toContain("nhắc tới a1.md");
    expect(seen).toContain("nhắc tới a2.md");
    expect(html).not.toContain("mục nhắc tới file");
    expect(seen).toContain("Chưa quét (3 mục)");
  });

  it("tên file trùng mẫu câu khác không đổi nghĩa dòng nhắc tới", () => {
    const html = render(["install_check: a.md: nhắc tới in-depth.md nhưng file không có trong skill; không quét"]);
    expect(html).toContain("nhắc tới in-depth.md");
    expect(html).not.toContain("Thư mục lồng nhau quá sâu");
  });
});
