import { forwardRef, type InputHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  ({ className, ...props }, ref) => (
    <input
      ref={ref}
      className={cn(
        "w-full rounded-xl border border-white/10 bg-bg-1/60 px-3 py-2 text-sm text-ink placeholder:text-muted",
        "focus:outline-none focus:border-violet focus:ring-1 focus:ring-violet",
        className,
      )}
      {...props}
    />
  ),
);
Input.displayName = "Input";
