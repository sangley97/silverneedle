import { describe, expect, it } from "vitest";
import { isAtBottom } from "./follow-scroll";

describe("isAtBottom", () => {
  it("đáy khung: theo dòng mới", () => {
    expect(isAtBottom(700, 1000, 300)).toBe(true);
    expect(isAtBottom(690, 1000, 300)).toBe(true); // trong sai số 24 px
  });
  it("người dùng đã cuộn lên: không kéo xuống", () => {
    expect(isAtBottom(400, 1000, 300)).toBe(false);
  });
  it("khung chưa có nội dung cuộn được", () => {
    expect(isAtBottom(0, 200, 300)).toBe(true);
  });
});
