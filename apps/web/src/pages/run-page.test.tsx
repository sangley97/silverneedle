import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router";
import { LABELS } from "@/domain/labels";
import { initialRunState, type RunState } from "@/state/run-reducer";
import type { Link } from "@/state/use-run";
import type { ResumeOffer } from "@/state/resume";
import { RunPage } from "@/pages/run-page";

// Chỉ đọc cấu trúc HTML: hook trả về trạng thái cố định, không gọi API.
const mock = vi.hoisted(() => ({ run: null as unknown }));
vi.mock("@/state/use-run", () => ({ useRun: () => mock.run }));

function render(overrides: Partial<RunState> = {}, link: Link = "open", offer: ResumeOffer = null): string {
  const state: RunState = {
    ...initialRunState,
    runId: "r1",
    sourceUrl: "https://github.com/owner/example-skill",
    ...overrides,
  };
  mock.run = { state, link, actionError: null, stop: () => {}, answer: () => {}, offer, resume: () => {} };
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={["/runs/r1"]}>
      <Routes>
        <Route path="/runs/:runId" element={<RunPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

const h1 = (html: string) => /<h1[^>]*>(.*?)<\/h1>/.exec(html)?.[1];
const verdict = (label: string) => ({ label, scanned: [], notScanned: [], errors: [] });

describe("trang Đang kiểm tra: tiêu đề", () => {
  it.each([
    ["đang chờ tới lượt", {}, "Đang chờ tới lượt"],
    ["tải repo", { steps: { fetch: "started" } }, "Đang tải repo"],
    ["quét", { steps: { fetch: "done", scan: "started" } }, "Đang quét"],
    ["điều tra", { steps: { investigate: "started" } }, "Đang điều tra cảnh báo"],
    ["kết luận", { steps: { verdict: "started" } }, "Đang kết luận"],
    ["viết hướng dẫn", { steps: { verdict: "done", guide: "started" } }, "Đang viết hướng dẫn"],
    ["kiểm tra nguồn", { steps: { verdict: "done", trust: "started" } }, "Đang kiểm tra nguồn"],
    ["giữa hai bước", { steps: { fetch: "done" } }, "Đang kiểm tra"],
    ["xong", { status: "done" }, "Đã kiểm tra xong"],
    ["dừng", { status: "stopped" }, "Đã dừng"],
    ["thất bại", { status: "failed" }, "Lượt thất bại"],
  ] as [string, Partial<RunState>, string][])("%s", (_name, state, title) => {
    expect(h1(render(state))).toBe(title);
  });

  it("chưa đọc được lượt thì không nói là đang chờ tới lượt", () => {
    expect(h1(render({ sourceUrl: "" }, "connecting"))).toBe("Đang tải lượt kiểm tra");
  });
});

describe("trang Đang kiểm tra: nút và dải nhãn", () => {
  it("đang chạy thì có Dừng, chưa có nhãn thì không có Xem kết quả", () => {
    const html = render({ steps: { scan: "started" } });
    expect(html).toContain(">Dừng</button>");
    expect(html).not.toContain("Xem kết quả");
  });

  it("lượt đã kết thúc thì ẩn Dừng", () => {
    for (const status of ["done", "stopped", "failed"] as const) {
      expect(render({ status })).not.toContain(">Dừng</button>");
    }
  });

  it.each(Object.values(LABELS))("có nhãn %s thì hiện đủ chữ trước các bước, kèm Xem kết quả", (label) => {
    const html = render({ verdict: verdict(label), steps: { guide: "started" } });
    const strip = html.indexOf(`Đã có nhãn: ${label}`);
    expect(strip).toBeGreaterThan(html.indexOf("</h1>"));
    expect(strip).toBeLessThan(html.indexOf('aria-label="Các bước"'));
    expect(html).toContain('href="/runs/r1/result"');
    expect(html).toContain("Xem kết quả");
  });
});

describe("trang Đang kiểm tra: các bước và nhật ký", () => {
  it("đủ 6 trạng thái, trạng thái nào cũng có chữ", () => {
    const html =
      render({ steps: { fetch: "done", scan: "skipped", investigate: "failed", verdict: "stopped", guide: "started" } }) +
      render();
    for (const text of ["Xong", "Bỏ qua", "Lỗi", "Đã dừng", "Đang chạy", "Chờ"]) {
      expect(html).toContain(`>${text}</span>`);
    }
  });

  it("nhật ký tên 'Agent đang làm gì', cuộn được bằng bàn phím", () => {
    const html = render({ log: [{ seq: 3, text: "Gọi mô hình", tone: "normal" }], lastSeq: 3 });
    expect(html).toContain("Agent đang làm gì");
    expect(html).toMatch(/tabindex="0"[^>]*aria-label="Diễn biến"/);
    expect(html).toContain("Gọi mô hình");
  });

  it("số lượt gọi và token nằm trong 'Chi tiết kỹ thuật', mặc định đóng", () => {
    const html = render({ modelCalls: 6 });
    expect(html).toMatch(/<details(?![^>]*\sopen)[^>]*><summary[^>]*>Chi tiết kỹ thuật<\/summary>/);
    expect(html.indexOf("Lượt gọi model")).toBeGreaterThan(html.indexOf("<details"));
    expect(html.indexOf("Lượt gọi model")).toBeLessThan(html.indexOf("</details>"));
  });
});

describe("trang Đang kiểm tra: các trạng thái khác", () => {
  it("mất kết nối, thất bại, agent dừng sớm, thẻ duyệt, không tìm thấy lượt", () => {
    expect(render({}, "reconnecting")).toContain("Mất kết nối, đang nối lại");
    expect(render({ status: "failed", finishReason: "lý do X" })).toContain("lý do X");
    expect(render({ status: "done", agentStop: "max_turns" })).toContain("Agent dừng sớm");
    expect(render({ approvals: [{ approvalId: "a1", action: "đọc", reason: "vì", decision: null }] })).toContain(
      "Cần bạn duyệt",
    );
    expect(render({}, "missing")).toContain("Không tìm thấy lượt r1");
  });
});

describe("trang Đang kiểm tra: bước chưa biết", () => {
  it("vẫn hiện nhãn, nút Dừng và nút Xem kết quả", () => {
    const html = render({ verdict: verdict(LABELS.REVIEW), steps: { verdict: "done", later_step: "started" } });
    expect(h1(html)).toBe("Đang kiểm tra");
    expect(html).toContain(">Dừng</button>");
    expect(html).toContain("Xem kết quả");
    expect(html).toContain(LABELS.REVIEW);
  });
});

describe("trang Đang kiểm tra: dòng Kiểm tra nguồn", () => {
  it("có khi lượt đang chạy hoặc đã có bước đó, không có ở lượt cũ đã xong", () => {
    expect(render({ steps: { fetch: "started" } })).toContain("Kiểm tra nguồn");
    expect(render({ status: "done", steps: { trust: "done" } })).toContain("Kiểm tra nguồn");
    expect(render({ status: "done", steps: { verdict: "done", guide: "done" } })).not.toContain("Kiểm tra nguồn");
  });
});

describe("trang Đang kiểm tra: lượt bị ngắt", () => {
  const cut: Partial<RunState> = {
    status: "failed",
    interrupted: true,
    finishReason: "API khởi động lại khi lượt đang chạy",
    steps: { fetch: "done", investigate: "interrupted" },
  };

  it("không hiện như lỗi: tiêu đề, bước đang dở, câu lý do, không màu đỏ", () => {
    const html = render(cut, "ended", { kind: "resume" });
    expect(h1(html)).toBe("Lượt bị ngắt");
    expect(html).toContain("Bị ngắt</span>");
    expect(html).toContain("App bị tắt khi lượt đang chạy. Bấm Chạy tiếp để làm nốt phần còn lại.");
    expect(html).not.toContain("API khởi động lại");
    expect(html).not.toContain("Lỗi</span>");
    expect(html).not.toContain("var(--bad");
    expect(html).toContain(">Chạy tiếp</button>");
  });

  it("không chạy tiếp được thì giữ câu như cũ", () => {
    const html = render(cut, "ended", { kind: "rescan", reason: "agent đã đổi" });
    expect(h1(html)).toBe("Lượt bị ngắt");
    expect(html).toContain("API khởi động lại khi lượt đang chạy");
    expect(html).toContain("Không chạy tiếp được: ");
    expect(html).not.toContain("Bấm Chạy tiếp");
  });

  it("lỗi thật vẫn là lỗi", () => {
    const html = render({ status: "failed", finishReason: "hỏng", steps: { scan: "failed" } }, "ended");
    expect(h1(html)).toBe("Lượt thất bại");
    expect(html).toContain("Lỗi</span>");
    expect(html).toContain("var(--bad");
  });
});
