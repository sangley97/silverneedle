import { describe, expect, it } from "vitest";
import { startPlan } from "@/domain/guide-plan";
import { insufficientReasons } from "@/domain/reasons";
import { NOT_SCANNED_ALWAYS } from "@/domain/labels";

describe("startPlan (bốn nhãn)", () => {
  it("Không nên cài: ẩn Cách bắt đầu và nói vì sao", () => {
    const plan = startPlan("NOT_RECOMMENDED");
    expect(plan.showStart).toBe(false);
    expect(plan.warning).toBeNull();
    expect(plan.hiddenReason).toContain("Đã ẩn phần Cách bắt đầu");
  });
  it("Cần xem kỹ: hiện Cách bắt đầu với cảnh báo ngay trên", () => {
    const plan = startPlan("REVIEW");
    expect(plan.showStart).toBe(true);
    expect(plan.warning).toMatch(/^Cần xem kỹ/);
    expect(plan.hiddenReason).toBeNull();
  });
  it("Chưa đủ thông tin: hiện Cách bắt đầu với cảnh báo ngay trên", () => {
    const plan = startPlan("INSUFFICIENT");
    expect(plan.showStart).toBe(true);
    expect(plan.warning).toMatch(/^Chưa đủ thông tin/);
  });
  it("Chưa thấy vấn đề: hiện bình thường, không cảnh báo", () => {
    const plan = startPlan("NO_ISSUES_SEEN");
    expect(plan).toEqual({ showStart: true, warning: null, hiddenReason: null });
  });
  it("chưa có nhãn: hiện bình thường", () => {
    expect(startPlan(null).showStart).toBe(true);
  });
});

describe("insufficientReasons", () => {
  it("ưu tiên lỗi máy quét", () => {
    expect(insufficientReasons(["skillspector: program not found"], [])).toEqual(["skillspector: program not found"]);
  });
  it("bỏ các dòng luôn có, chỉ giữ lý do thật", () => {
    const notScanned = [...NOT_SCANNED_ALWAYS, "skillspector: skill: scanner failed; nothing reliable scanned"];
    expect(insufficientReasons([], notScanned)).toEqual(["skillspector: skill: scanner failed; nothing reliable scanned"]);
  });
  it("không có lý do cụ thể thì nói rõ là phạm vi chưa đầy đủ", () => {
    expect(insufficientReasons([], [...NOT_SCANNED_ALWAYS])).toEqual([
      "Phạm vi quét chưa đầy đủ, máy quét không nêu chi tiết.",
    ]);
  });
});
