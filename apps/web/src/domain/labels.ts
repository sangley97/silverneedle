// Bốn nhãn theo core/verdict/verdict.py. Chữ hiển thị giữ nguyên từ core.
export const LABELS = {
  NOT_RECOMMENDED: "Không nên cài",
  REVIEW: "Cần xem kỹ",
  NO_ISSUES_SEEN: "Chưa thấy vấn đề trong phần đã quét",
  INSUFFICIENT: "Chưa đủ thông tin",
} as const;

export type LabelKey = keyof typeof LABELS;

export const LABEL_STYLE: Record<LabelKey, { icon: string; className: string }> = {
  NOT_RECOMMENDED: { icon: "✕", className: "bg-[var(--bad-bg)] text-[var(--bad)]" },
  REVIEW: { icon: "!", className: "bg-[var(--warn-bg)] text-[var(--warn)]" },
  NO_ISSUES_SEEN: { icon: "✓", className: "bg-[var(--ok-bg)] text-[var(--ok)]" },
  INSUFFICIENT: { icon: "?", className: "bg-[var(--unk-bg)] text-[var(--unk)]" },
};

// Chuỗi nhãn từ mô hình/verdict.decided có thể khác chữ; so khớp theo chữ đầy đủ.
export function labelKeyFromText(text: string): LabelKey {
  const found = (Object.keys(LABELS) as LabelKey[]).find((k) => LABELS[k] === text);
  return found ?? "INSUFFICIENT";
}

export const STOP_REASON_TEXT: Record<string, string> = {
  completed: "Hoàn tất",
  max_turns: "Đã hết số lượt cho phép",
  repeated_action: "Lặp lại cùng một hành động",
  time_limit: "Hết thời gian cho phép",
  token_limit: "Hết ngân sách token",
  no_progress: "Không có tiến triển",
  model_failed: "Mô hình gặp lỗi",
  format_failed: "Mô hình trả lời sai định dạng",
  output_truncated: "Câu trả lời bị cắt ngang",
  tool_errors: "Công cụ lỗi quá nhiều lần",
  paused_too_long: "Mô hình tạm dừng quá nhiều lần",
  refused: "Mô hình từ chối",
  budget_exhausted: "Hết ngân sách chung của lượt",
};

// Các lý do dừng cho thấy kết luận chỉ dựa trên phần đã kiểm tra.
export const PARTIAL_STOP_REASONS = new Set(Object.keys(STOP_REASON_TEXT).filter((k) => k !== "completed"));

export const STEP_TEXT: Record<string, string> = {
  fetch: "Tải về, không chạy code",
  scan: "Quét",
  investigate: "Điều tra cảnh báo",
  guide: "Viết hướng dẫn",
  verdict: "Kết luận",
  trust: "Kiểm tra nguồn",
};

// "trust" (kiểm tra nguồn) và "guide" (hướng dẫn) chạy sau nhãn.
export const STEP_ORDER = ["fetch", "scan", "investigate", "verdict", "trust", "guide"] as const;

// Mẫu gốc: NOT_SCANNED_ALWAYS trong core/workflow/check.py. Các dòng này luôn có trong "Chưa quét" của mọi repo,
// nên không phải lý do vì sao kết luận là Chưa đủ thông tin.
export const NOT_SCANNED_ALWAYS = [
  "chạy thử: không chạy mã của dự án",
  "thư viện phụ thuộc: chỉ tra phiên bản ghi trong file, không cài và không đọc mã thư viện",
  // Câu cũ: các lượt đã lưu trong Thư viện vẫn mang dòng này.
  "thư viện phụ thuộc: không cài và không quét",
  "file nhị phân: không đọc nội dung",
  "lịch sử commit: không quét",
] as const;
