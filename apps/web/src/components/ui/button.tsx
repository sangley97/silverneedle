// Kiểu theo cách làm của shadcn/ui (MIT): viết tay, không sinh bằng CLI.
import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 rounded-control px-4 py-2 text-sm font-semibold whitespace-nowrap transition-colors disabled:pointer-events-none disabled:opacity-50 cursor-pointer",
  {
    variants: {
      variant: {
        primary: "bg-[var(--gun)] text-[var(--on-gun)] hover:bg-[var(--gun-2)]",
        outline: "border border-[#9fb0bc] bg-transparent text-[var(--ink)] hover:border-[var(--gun)]",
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
