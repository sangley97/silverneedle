import { describe, expect, it } from "vitest";
import { formatLocation, formatOptional } from "./location";

describe("formatLocation", () => {
  it("ghép file và dòng", () => {
    expect(formatLocation("lib/a.py", 42)).toBe("lib/a.py:42");
  });
  it("chỉ có file khi dòng trống", () => {
    expect(formatLocation("docs/a.md", null)).toBe("docs/a.md");
  });
  it("không có file thì không hiện gì, không in null:null", () => {
    expect(formatLocation(null, null)).toBeNull();
    expect(formatLocation(null, 7)).toBeNull();
  });
  it("số trống hiện dấu gạch", () => {
    expect(formatOptional(null)).toBe("—");
    expect(formatOptional(3)).toBe("3");
  });
});
