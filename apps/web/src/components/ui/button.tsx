// Kiểu theo cách làm của shadcn/ui (MIT): viết tay, không sinh bằng CLI.
import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 rounded-md px-4 py-2 text-sm font-semibold whitespace-nowrap transition-colors disabled:pointer-events-none disabled:opacity-50 cursor-pointer",
  {
    variants: {
      variant: {
        primary: "bg-[var(--blue)] text-white hover:brightness-110",
        outline: "border border-[var(--line)] bg-white text-[var(--ink)] hover:bg-slate-50",
        danger: "bg-[var(--bad)] text-white hover:brightness-110",
        ghost: "text-[var(--soft)] hover:text-[var(--ink)]",
      },
    },
    defaultVariants: { variant: "primary" },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { className, variant, type = "button", ...props },
  ref,
) {
  return <button ref={ref} type={type} className={cn(buttonVariants({ variant }), className)} {...props} />;
});
