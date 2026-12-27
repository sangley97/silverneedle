import { describe, expect, it } from "vitest";
import { GUIDE_SECTIONS, hasGuideText, parseGuide, type GuideDoc } from "@/domain/guide";

const point = { text: "Dùng để tóm tắt.", citations: [{ file: "SKILL.md", line: 3, quote: "Dùng để tóm tắt." }] };

describe("parseGuide", () => {
  it("nhận hướng dẫn đã hoàn tất và giữ đúng các mục", () => {
    const doc = parseGuide({
      status: "done",
      reason: "hoàn tất",
      sections: { what: [point], when: [], start: [], features: [], cautions: [] },
      unknown: ["Không biết cách cài."],
    });
    expect(doc).not.toBeNull();
    const done = doc as GuideDoc;
    expect(done.sections.what[0].citations[0].line).toBe(3);
    expect(done.unknown).toEqual(["Không biết cách cài."]);
    expect(hasGuideText(done)).toBe(true);
  });

  it("bỏ ý không có trích dẫn hợp lệ, không để ý không có căn cứ lọt vào trang", () => {
    const doc = parseGuide({
      status: "done",
      sections: { what: [{ text: "Không có căn cứ.", citations: [] }, { text: "Có căn cứ.", citations: [{ file: "a", line: 0, quote: "x" }] }, point] },
    }) as GuideDoc;
    expect(doc.sections.what.map((p) => p.text)).toEqual(["Dùng để tóm tắt."]);
  });

  it("nhận trạng thái đang viết và chưa có hướng dẫn kèm lý do", () => {
    expect(parseGuide({ status: "pending", reason: "Hướng dẫn đang được viết." })).toEqual({
      status: "pending",
      reason: "Hướng dẫn đang được viết.",
    });
    expect(parseGuide({ status: "missing", reason: "Bạn đã dừng trước khi hướng dẫn viết xong." })?.status).toBe("missing");
  });

  it("từ chối dữ liệu sai hình dạng", () => {
    expect(parseGuide(null)).toBeNull();
    expect(parseGuide({ status: "huh" })).toBeNull();
    expect(parseGuide("text")).toBeNull();
  });

  it("có sẵn đủ năm mục", () => {
    expect(GUIDE_SECTIONS).toEqual(["what", "when", "start", "features", "cautions"]);
  });
});
