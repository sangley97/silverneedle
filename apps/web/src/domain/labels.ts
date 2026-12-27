// Bốn nhãn theo core/verdict/verdict.py. Chữ hiển thị giữ nguyên từ core.
export const LABELS = {
  NOT_RECOMMENDED: "Không nên cài",
  REVIEW: "Cần xem kỹ",
  NO_ISSUES_SEEN: "Chưa thấy vấn đề trong phần đã quét",
  INSUFFICIENT: "Chưa đủ thông tin",
} as const;

export type LabelKey = keyof typeof LABELS;

export const LABEL_STYLE: Record<LabelKey, { icon: string; text: string; bg: string; border: string }> = {
  NOT_RECOMMENDED: { icon: "✕", text: "text-[var(--bad)]", bg: "bg-red-50", border: "border-[var(--bad)]" },
  REVIEW: { icon: "!", text: "text-[var(--warn)]", bg: "bg-amber-50", border: "border-[var(--warn)]" },
  NO_ISSUES_SEEN: { icon: "✓", text: "text-[var(--ok)]", bg: "bg-emerald-50", border: "border-[var(--ok)]" },
  INSUFFICIENT: { icon: "?", text: "text-[var(--muted)]", bg: "bg-slate-100", border: "border-[var(--muted)]" },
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
};

// Các lý do dừng cho thấy kết luận chỉ dựa trên phần đã kiểm tra.
export const PARTIAL_STOP_REASONS = new Set(Object.keys(STOP_REASON_TEXT).filter((k) => k !== "completed"));

export const STEP_TEXT: Record<string, string> = {
  fetch: "Tải về, không chạy code",
  scan: "Quét",
  investigate: "Điều tra cảnh báo",
  guide: "Viết hướng dẫn",
  verdict: "Kết luận",
};

// "guide" (hướng dẫn) chưa có trong workflow; không hiện như một bước.
export const STEP_ORDER = ["fetch", "scan", "investigate", "verdict", "guide"] as const;

// Mẫu gốc: NOT_SCANNED_ALWAYS trong core/workflow/check.py. Các dòng này luôn có trong "Chưa quét" của mọi repo,
// nên không phải lý do vì sao kết luận là Chưa đủ thông tin.
export const NOT_SCANNED_ALWAYS = [
  "chạy thử: không chạy mã của dự án",
  "thư viện phụ thuộc: không cài và không quét",
  "file nhị phân: không đọc nội dung",
  "lịch sử commit: không quét",
] as const;
