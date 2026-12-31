import type { ReactNode } from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const alertVariants = cva("rounded-frame border px-4 py-3 text-sm", {
  variants: {
    tone: {
      info: "border-[var(--line)] bg-[var(--surface)] text-[var(--ink)]",
      warn: "border-[var(--warn)] bg-[var(--warn-bg)] text-[var(--ink)]",
      bad: "border-[var(--bad)] bg-[var(--bad-bg)] text-[var(--ink)]",
    },
  },
  defaultVariants: { tone: "info" },
});

export function Alert({
  tone,
  className,
  children,
  role,
}: VariantProps<typeof alertVariants> & { className?: string; children: ReactNode; role?: "alert" | "status" }) {
  return (
    <div role={role} className={cn(alertVariants({ tone }), className)}>
      {children}
    </div>
  );
}
