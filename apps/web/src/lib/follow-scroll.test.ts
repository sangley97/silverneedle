import { describe, expect, it } from "vitest";
import { isAtBottom, stillFollowing } from "./follow-scroll";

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

describe("stillFollowing", () => {
  it("sự kiện cuộn tự động tới trễ, sau khi dòng mới đã vào, thì vẫn theo dõi", () => {
    // Đã cuộn tới 94 (đáy lúc đó); trước khi sự kiện tới, khung cao thêm một dòng.
    expect(stillFollowing(true, 61, 94, 446, 320)).toBe(true);
  });

  it("người dùng cuộn lên thì thôi theo dõi", () => {
    expect(stillFollowing(true, 626, 300, 946, 320)).toBe(false);
  });

  it("cuộn xuống nhưng chưa tới đáy khi đang không theo dõi thì vẫn không theo", () => {
    expect(stillFollowing(false, 100, 200, 946, 320)).toBe(false);
  });

  it("cuộn lại tới đáy thì theo dõi tiếp", () => {
    expect(stillFollowing(false, 300, 626, 946, 320)).toBe(true);
  });
});
