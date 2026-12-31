import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

// Đọc thẳng các biến màu trong index.css để giữ tương phản chữ thường ít nhất 4,5:1.
const css = readFileSync(path.resolve(__dirname, "index.css"), "utf8");
const color = (name: string) => {
  const found = new RegExp(`--${name}:\\s*(#[0-9a-f]{6})`, "i").exec(css);
  if (!found) throw new Error(`index.css không có --${name}`);
  return found[1];
};
const luminance = (hex: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a: string, b: string) => {
  const [hi, lo] = [luminance(color(a)), luminance(color(b))].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

describe("tương phản màu", () => {
  it.each([
    ["ink", "background"],
    ["ink", "surface"],
    ["soft", "background"],
    ["soft", "surface"],
    ["ok", "ok-bg"],
    ["warn", "warn-bg"],
    ["bad", "bad-bg"],
    ["unk", "unk-bg"],
    ["bad", "surface"],
    ["on-gun", "gun"],
    ["on-gun", "gun-2"],
    ["soft-on-gun", "gun"],
    ["ok-on-gun", "gun"],
    ["warn-on-gun", "gun"],
    ["bad-on-gun", "gun"],
  ])("--%s trên --%s đạt 4,5:1", (fg, bg) => {
    expect(contrast(fg, bg)).toBeGreaterThanOrEqual(4.5);
  });
});
