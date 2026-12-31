import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { TrustBox } from "./trust-box";
import { report } from "@/domain/trust.fixture";
import type { SourceTrust } from "@/domain/trust";

const render = (props: Partial<Parameters<typeof TrustBox>[0]> = {}) =>
  renderToStaticMarkup(<TrustBox trust={report()} step="done" guideStep="done" status="done" link="ended" {...props} />);
const withReport = (overrides: Partial<SourceTrust>) => render({ trust: report(overrides) });

describe("khung Độ tin cậy của nguồn", () => {
  it("tiêu đề, dòng phụ, bốn phần, thu gọn sẵn", () => {
    const html = render();
    expect(html).toContain("Độ tin cậy của nguồn");
    expect(html).toContain("Thông tin tham khảo, không ảnh hưởng tới nhãn bảo mật.");
    for (const title of ["Sao", "Cảnh báo chính thức", "Chứng chỉ", "Trùng tên"]) expect(html).toContain(`>${title}</h3>`);
    expect(html).toMatch(/<details(?![^>]*\sopen)/);
    expect(html).toContain("Quá ít sao để nhận xét");
    expect(html).toContain("Không tìm thấy cảnh báo nào trên GitHub cho repo này. Không có nghĩa là không có rủi ro.");
    expect(html).toContain("Chưa được chấm");
    expect(html).toContain("GitHub đã xác minh tên miền của tổ chức này");
    expect(html).toContain("MIT");
  });

  it("không dùng màu của bốn nhãn", () => {
    const html = withReport({
      flags: [{ code: "same_name", section: "same_name", text: "Trùng tên với a/b" }],
      same_name: { status: "flagged", other: "a/b", url: "https://github.com/a/b" },
    });
    expect(html).not.toMatch(/--(ok|warn|bad|unk)(-bg|-on-gun)?\b/);
    expect(html).toContain("Trùng tên với a/b");
    expect(html).toContain("Có 1 điểm nên xem.");
  });

  it("biểu đồ sao có bản chữ", () => {
    const weeks = [
      { start: "2026-12-14", count: 4 },
      { start: "2026-12-21", count: 30 },
    ];
    const html = withReport({ stars: { status: "ok", weeks, truncated: true, peak_7d: 25 } });
    expect(html).toContain('aria-hidden="true"');
    expect(html).toContain("<table");
    expect(html).toContain("2026-12-21");
    expect(html).toContain("Tuần nhiều nhất: 30 sao");
    expect(html).toContain("120 tuần gần nhất");
  });

  it("phần không lấy được ghi là không lấy được, không ghi là không có", () => {
    const down = { status: "unavailable" as const, reason: "máy chủ báo hết lượt gọi" };
    const html = withReport({
      advisories: { ...down, items: [] },
      certificates: { ...down, items: [] },
      scorecard: down,
      same_name: down,
      stars: { ...down, weeks: [] },
    });
    expect(html).toContain("Không lấy được: máy chủ báo hết lượt gọi");
    expect(html).not.toContain("Không tìm thấy cảnh báo nào");
    expect(html).not.toContain("Chưa được chấm");
    expect(html).not.toContain("không có hồ sơ");
  });

  it("phần thông tin cuối khung nêu tên khi không lấy được", () => {
    const html = withReport({ repo: { status: "unavailable", reason: "không kết nối được" } });
    expect(html).toContain("Thông tin repo không lấy được: không kết nối được");
  });

  it("cảnh báo, chứng chỉ, repo lưu trữ và chuyển chủ", () => {
    const base = report().repo;
    const html = withReport({
      repo: { ...base, archived: true, moved_to: "new/name", license: "NOASSERTION" },
      advisories: {
        status: "ok",
        more: true,
        items: [
          { id: "GHSA-1", severity: "high", published_at: "2026-02-01T00:00:00Z", url: "https://github.com/a/b/security/advisories/GHSA-1" },
          { id: "GHSA-2", severity: null, published_at: null, url: "https://evil.example/x" },
        ],
      },
      certificates: {
        status: "ok",
        items: [{ name: "OpenSSF Best Practices", result: "mismatch", detail: "Khác repo.", url: "https://www.bestpractices.dev/projects/7" }],
      },
    });
    expect(html).toContain('href="https://github.com/a/b/security/advisories/GHSA-1"');
    expect(html).not.toContain("evil.example");
    expect(html).toContain("Đây là lỗ hổng chủ repo đã công bố.");
    expect(html).toContain("Không khớp");
    expect(html).toContain("Repo đã lưu trữ");
    expect(html).toContain("new/name");
    expect(html).toContain("GitHub không nhận ra giấy phép");
    expect(html).not.toContain("không có giấy phép");
  });

  it("chữ từ GitHub là văn bản thường", () => {
    const html = withReport({ repo: { ...report().repo, license: "<img src=x>" } });
    expect(html).not.toContain("<img");
  });

  it.each([
    ["lượt cũ", { trust: null, step: undefined }, "Lượt này chạy trước khi có phần kiểm nguồn"],
    ["lượt cũ chỉ tới nhãn", { trust: null, step: undefined, guideStep: undefined }, "Lượt này chạy trước khi có phần kiểm nguồn"],
    ["đang tra", { trust: null, step: "started", guideStep: undefined, status: "running", link: "open" }, "Đang kiểm tra nguồn"],
    ["chưa tới bước", { trust: null, step: undefined, guideStep: undefined, status: "running", link: "open" }, "Đang kiểm tra nguồn"],
    ["đang phát lại", { trust: null, step: undefined, guideStep: undefined, link: "open" }, "Đang tải"],
    ["bước lỗi", { trust: null, step: "skipped" }, "Lượt này không tra được nguồn"],
    ["đã dừng", { trust: null, step: "stopped", guideStep: undefined, status: "stopped" }, "Lượt dừng trước khi kiểm tra xong nguồn"],
    ["dừng trước bước", { trust: null, step: undefined, guideStep: undefined, status: "stopped" }, "Lượt dừng trước khi kiểm tra xong nguồn"],
  ] as [string, Partial<Parameters<typeof TrustBox>[0]>, string][])("%s", (_name, props, text) => {
    expect(render(props)).toContain(text);
  });
});
