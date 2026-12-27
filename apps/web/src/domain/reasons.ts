import { NOT_SCANNED_ALWAYS } from "@/domain/labels";

// Lý do cụ thể khi nhãn là Chưa đủ thông tin: máy quét báo lỗi, hoặc phạm vi quét chưa đầy đủ.
// Dòng luôn có trong mọi repo (NOT_SCANNED_ALWAYS) không phải lý do, nên bị bỏ.
export function insufficientReasons(errors: string[], notScanned: string[]): string[] {
  if (errors.length > 0) return errors;
  const reasons = notScanned.filter((line) => !(NOT_SCANNED_ALWAYS as readonly string[]).includes(line));
  return reasons.length > 0 ? reasons : ["Phạm vi quét chưa đầy đủ, máy quét không nêu chi tiết."];
}
