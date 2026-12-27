import { describe, expect, it } from "vitest";
import { skillTreeUrl } from "./skill-links";

const SHA = "a".repeat(40);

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
