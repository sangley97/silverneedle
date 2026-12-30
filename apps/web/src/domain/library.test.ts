import { describe, expect, it } from "vitest";
import { checkedDate, linkText, parseLibraryRow, parseLibraryRows, shortCommit } from "@/domain/library";

const GOOD = {
  run_id: "c0ffee00000000000000000000000001",
  source_url: "https://github.com/owner/example-skill",
  kind: "skill",
  label: "NO_ISSUES_SEEN",
  commit: "0123456789abcdef0123456789abcdef01234567",
  checked_at: "2026-12-30T15:41:36.960+00:00",
};

describe("parseLibraryRow", () => {
  it("đọc đúng một dòng hợp lệ", () => {
    expect(parseLibraryRow(GOOD)).toEqual({
      runId: GOOD.run_id,
      sourceUrl: GOOD.source_url,
      kind: "skill",
      label: "NO_ISSUES_SEEN",
      commit: GOOD.commit,
      checkedAt: GOOD.checked_at,
    });
  });

  it("bỏ dòng có nhãn lạ, loại lạ, hoặc thiếu trường", () => {
    expect(parseLibraryRow({ ...GOOD, label: "NHAN_LA" })).toBeNull();
    expect(parseLibraryRow({ ...GOOD, kind: "app" })).toBeNull();
    expect(parseLibraryRow({ ...GOOD, commit: undefined })).toBeNull();
    expect(parseLibraryRow(null)).toBeNull();
    expect(parseLibraryRow("chuỗi")).toBeNull();
  });
});

describe("parseLibraryRows", () => {
  it("trả về null khi không phải danh sách, và bỏ các dòng lỗi", () => {
    expect(parseLibraryRows({ runs: [] })).toBeNull();
    const rows = parseLibraryRows([GOOD, { ...GOOD, label: "x" }]);
    expect(rows).toHaveLength(1);
  });
});

describe("hiển thị", () => {
  it("commit rút gọn 7 ký tự, ngày lấy từ dấu thời gian", () => {
    expect(shortCommit(GOOD.commit)).toBe("0123456");
    expect(checkedDate(GOOD.checked_at)).toBe("2026-12-30");
    expect(checkedDate("không rõ")).toBe("");
  });

  it("link hiển thị bỏ phần github.com", () => {
    expect(linkText("https://github.com/owner/example-skill/tree/main/skills/a")).toBe(
      "owner/example-skill/tree/main/skills/a",
    );
  });
});
