import { LABEL_STYLE, LABELS, labelKeyFromText, type LabelKey } from "@/domain/labels";
import { cn } from "@/lib/utils";

// Nhãn luôn có chữ, biểu tượng và màu; không chỉ dựa vào màu.
export function LabelBadge({ label, size = "md" }: { label: LabelKey | string; size?: "md" | "lg" }) {
  const key = (label in LABELS ? label : labelKeyFromText(label)) as LabelKey;
  const style = LABEL_STYLE[key];
  return (
    <span
      className={cn(
        "inline-flex items-center gap-2 rounded-md border-2 font-bold",
        style.bg,
        style.border,
        style.text,
        size === "lg" ? "px-4 py-2 text-xl" : "px-2.5 py-0.5 text-sm",
      )}
    >
      <span aria-hidden="true">{style.icon}</span>
      <span>{LABELS[key]}</span>
    </span>
  );
}
