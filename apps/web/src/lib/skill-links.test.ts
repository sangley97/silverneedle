import { describe, expect, it } from "vitest";
import { isLinkableDir, skillTreeUrl } from "./skill-links";

const SHA = "a".repeat(40);

describe("isLinkableDir", () => {
  it("nhận tên thư mục đúng quy tắc link", () => {
    expect(isLinkableDir("skills/a-b_c.d")).toBe(true);
    expect(isLinkableDir(".")).toBe(true);
  });
  it("từ chối dấu cách, chữ có dấu, '..' và phần rỗng", () => {
    expect(isLinkableDir("my skill")).toBe(false);
    expect(isLinkableDir("kỹ-năng")).toBe(false);
    expect(isLinkableDir("a/../b")).toBe(false);
    expect(isLinkableDir("a//b")).toBe(false);
  });
});

describe("skillTreeUrl", () => {
  it("ghép link thư mục theo commit", () => {
    expect(skillTreeUrl("https://github.com/anthropics/skills", SHA, "skills/a")).toBe(
      `https://github.com/anthropics/skills/tree/${SHA}/skills/a`,
    );
  });
  it("bỏ đuôi .git và dấu / cuối", () => {
    expect(skillTreeUrl("https://github.com/anthropics/skills.git/", SHA, "x")).toBe(
      `https://github.com/anthropics/skills/tree/${SHA}/x`,
    );
  });
  it("thư mục gốc là link repo ở commit đó", () => {
    expect(skillTreeUrl("https://github.com/a/b", SHA, ".")).toBe(`https://github.com/a/b/tree/${SHA}`);
  });
});
