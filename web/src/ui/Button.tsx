import type { ButtonHTMLAttributes } from "react";

export function Button({ className = "", variant = "ghost", busy = false, children, disabled, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "ghost" | "primary" | "outline"; busy?: boolean }) {
  return <button {...props} disabled={disabled || busy} aria-busy={busy || undefined} className={`button button-${variant} ${className}`}>
    {busy && <span className="button-spinner" aria-hidden="true" />}{children}
  </button>;
}
