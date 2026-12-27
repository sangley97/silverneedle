import type { ReactNode } from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const alertVariants = cva("rounded-md border px-4 py-3 text-sm", {
  variants: {
    tone: {
      info: "border-[var(--line)] bg-white text-[var(--ink)]",
      warn: "border-[var(--warn)] bg-amber-50 text-[var(--ink)]",
      bad: "border-[var(--bad)] bg-red-50 text-[var(--ink)]",
      fake: "border-[var(--blue)] bg-blue-50 text-[var(--ink)]",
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
