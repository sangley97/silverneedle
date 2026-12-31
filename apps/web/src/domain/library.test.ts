import { describe, expect, it } from "vitest";
import {
  checkedDate,
  countByLabel,
  filterByLabel,
  latestRunFor,
  linkText,
  parseLibraryRow,
  parseLibraryRows,
  shortCommit,
  type LibraryRow,
} from "@/domain/library";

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
      label: "NO_ISSUES_SEEN",
      commit: GOOD.commit,
      checkedAt: GOOD.checked_at,
    });
  });

  it("bỏ dòng có nhãn lạ hoặc thiếu trường", () => {
    expect(parseLibraryRow({ ...GOOD, label: "NHAN_LA" })).toBeNull();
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
  it("commit rút gọn 7 ký tự, ngày theo giờ của người xem", () => {
    expect(shortCommit(GOOD.commit)).toBe("0123456");
    expect(checkedDate(GOOD.checked_at, "UTC")).toMatch(/^30\D12\D2026$/);
    // 22:41 giờ UTC là sáng hôm sau ở Việt Nam.
    expect(checkedDate("2026-12-30T22:41:36+00:00", "Asia/Ho_Chi_Minh")).toMatch(/^31\D12\D2026$/);
    expect(checkedDate("không rõ")).toBe("");
  });

  it("link hiển thị bỏ phần github.com", () => {
    expect(linkText("https://github.com/owner/example-skill/tree/main/skills/a")).toBe(
      "owner/example-skill/tree/main/skills/a",
    );
  });
});

describe("latestRunFor", () => {
  const row = (runId: string, sourceUrl: string): LibraryRow => ({
    runId,
    sourceUrl,
    label: "REVIEW",
    commit: "abc",
    checkedAt: "2026-12-30T00:00:00Z",
  });

  it("lấy lượt đầu tiên (mới nhất) có đúng link đó", () => {
    const rows = [row("new", "https://github.com/a/b"), row("old", "https://github.com/a/b")];
    expect(latestRunFor(rows, "https://github.com/a/b")?.runId).toBe("new");
  });

  it("không khớp link gần giống", () => {
    const rows = [row("tree", "https://github.com/a/b/tree/main/x"), row("other", "https://github.com/a/bc")];
    expect(latestRunFor(rows, "https://github.com/a/b")).toBeUndefined();
  });
});

describe("lọc theo nhãn", () => {
  const row = (runId: string, label: LibraryRow["label"]): LibraryRow => ({
    runId,
    sourceUrl: "https://github.com/a/b",
    label,
    commit: "abc",
    checkedAt: "2026-12-30T00:00:00Z",
  });
  const rows = [row("1", "REVIEW"), row("2", "INSUFFICIENT"), row("3", "REVIEW")];

  it("đếm đủ cả bốn nhãn", () => {
    expect(countByLabel(rows)).toEqual({ NOT_RECOMMENDED: 0, REVIEW: 2, NO_ISSUES_SEEN: 0, INSUFFICIENT: 1 });
  });

  it("lọc giữ nguyên thứ tự; 'all' là không lọc", () => {
    expect(filterByLabel(rows, "REVIEW").map((r) => r.runId)).toEqual(["1", "3"]);
    expect(filterByLabel(rows, "NO_ISSUES_SEEN")).toEqual([]);
    expect(filterByLabel(rows, "all")).toEqual(rows);
  });
});
