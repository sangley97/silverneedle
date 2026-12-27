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
  it("nhận thư mục trong repo qua /tree/nhánh/thư-mục", () => {
    expect(checkUrl("https://github.com/a/b/tree/main/skills/x")).toBeNull();
    expect(checkUrl("https://github.com/a/b/tree/main")).toBeNull();
  });
  it("từ chối thư mục có .. hoặc tên nhánh lạ", () => {
    expect(checkUrl("https://github.com/a/b/tree/main/../x")).not.toBeNull();
    expect(checkUrl("https://github.com/a/b/tree/main/a/..")).not.toBeNull();
    expect(checkUrl("https://github.com/a/b/tree/-x/y")).not.toBeNull();
  });
  it("nhận link có đuôi .git, từ chối tên chủ hoặc repo là . hay ..", () => {
    expect(checkUrl("https://github.com/anthropics/skills.git")).toBeNull();
    expect(checkUrl("https://github.com/../skills")).not.toBeNull();
    expect(checkUrl("https://github.com/anthropics/..")).not.toBeNull();
    expect(checkUrl("https://github.com/./skills")).not.toBeNull();
    expect(checkUrl("https://github.com/anthropics/.")).not.toBeNull();
  });
});
