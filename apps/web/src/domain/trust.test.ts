import { describe, expect, it } from "vitest";
import { age, licenseText, safeUrl, summaryLine, type SourceTrust } from "./trust";
import { report } from "./trust.fixture";

const down = (reason: string) => ({ status: "unavailable" as const, reason });
const RATE = "máy chủ báo hết lượt gọi";

describe("dòng thu gọn", () => {
  it("tra đủ, không có dấu hiệu", () => {
    expect(summaryLine(report())).toBe("Chưa thấy điểm bất thường trong phần đã tra.");
  });

  it("có dấu hiệu thì đếm", () => {
    const flag = { code: "few_forks", section: "stars", text: "x" } as const;
    expect(summaryLine(report({ flags: [flag, flag] }))).toBe("Có 2 điểm nên xem.");
  });

  it("GitHub hết lượt: không nói là chưa thấy gì bất thường", () => {
    const line = summaryLine(
      report({
        repo: down(RATE),
        owner: down(RATE),
        stars: { ...down(RATE), weeks: [] },
        advisories: { ...down(RATE), items: [] },
        same_name: down(RATE),
      }),
    );
    expect(line).toBe(
      "Chưa tra được thông tin repo, sao, cảnh báo, trùng tên, chủ repo: GitHub tạm hết lượt gọi, hãy thử lại sau.",
    );
  });

  it.each([
    ["repo", "thông tin repo"],
    ["stars", "sao"],
    ["advisories", "cảnh báo"],
    ["same_name", "trùng tên"],
  ] as const)("thiếu phần chính %s thì không có câu trấn an", (key, name) => {
    const line = summaryLine(report({ [key]: { ...down("không kết nối được"), weeks: [], items: [] } } as Partial<SourceTrust>));
    expect(line).not.toContain("Chưa thấy điểm bất thường");
    expect(line).toBe(`Chưa tra được ${name}: không kết nối được.`);
  });

  it("thiếu vài phần chính mà vẫn có dấu hiệu: nêu cả hai", () => {
    const flags = [{ code: "few_forks", section: "stars", text: "x" } as const];
    const line = summaryLine(report({ flags, same_name: down("không kết nối được") }));
    expect(line).toBe("Có 1 điểm nên xem. Chưa tra được trùng tên: không kết nối được.");
  });

  it("chỉ thiếu phần phụ thì nêu tên ngay trên dòng", () => {
    const line = summaryLine(report({ owner: down("x"), scorecard: down("y") }));
    expect(line).toBe("Chưa thấy điểm bất thường trong phần đã tra. Chưa lấy được: chủ repo, Scorecard.");
  });

  it("nơi cấp chứng chỉ không gọi được cũng là phần thiếu", () => {
    const item = { name: "OpenSSF Best Practices", result: "unverified", detail: "Không tra được ở nơi cấp: x.", url: null } as const;
    const line = summaryLine(report({ certificates: { status: "ok", items: [item] } }));
    expect(line).toContain("Chưa lấy được: chứng chỉ.");
  });
});

describe("giấy phép, link, tuổi", () => {
  it.each([null, undefined, "NOASSERTION"])("%s: GitHub không nhận ra", (value) => {
    expect(licenseText(value)).toBe("GitHub không nhận ra giấy phép");
  });

  it("tên giấy phép giữ nguyên", () => {
    expect(licenseText("MIT")).toBe("MIT");
  });

  it("chỉ nhận ba đầu link", () => {
    for (const ok of ["https://github.com/a/b", "https://www.bestpractices.dev/projects/1", "https://scorecard.dev/viewer/?uri=x"]) {
      expect(safeUrl(ok)).toBe(ok);
    }
    for (const bad of ["http://github.com/a", "https://github.com.evil.io/a", "javascript:alert(1)", null, undefined]) {
      expect(safeUrl(bad)).toBeNull();
    }
  });

  it("tuổi tính tới lúc lấy dữ liệu", () => {
    const at = "2027-01-01T00:00:00+00:00";
    expect(age("2026-12-22T00:00:00Z", at)).toBe("10 ngày");
    expect(age("2025-01-01T00:00:00Z", "2026-01-01T00:00:00Z")).toBe("11 tháng");
    expect(age("2025-01-01T00:00:00Z", "2026-01-02T00:00:00Z")).toBe("1 năm");
    expect(age("2026-08-01T00:00:00Z", at)).toBe("5 tháng");
    expect(age("2020-12-19T00:00:00Z", at)).toBe("6 năm");
    expect(age(null, at)).toBe("không rõ");
  });
});
