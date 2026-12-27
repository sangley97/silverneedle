import { describe, expect, it } from "vitest";
import { checkUrl } from "./check-url";

describe("checkUrl", () => {
  it("nhận link repo GitHub công khai", () => {
    expect(checkUrl("https://github.com/vi--du/tom-tat-nhanh-skill")).toBeNull();
    expect(checkUrl("  https://github.com/a/b/  ")).toBeNull();
  });
  it("từ chối link khác host hoặc thiếu repo", () => {
    expect(checkUrl("http://github.com/a/b")).not.toBeNull();
    expect(checkUrl("https://gitlab.com/a/b")).not.toBeNull();
    expect(checkUrl("https://github.com/a")).not.toBeNull();
  });
  it("báo repo riêng tư", () => {
    expect(checkUrl("https://github.com/a/private-repo")).toMatch(/riêng tư/);
  });
});
