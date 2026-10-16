import { useEffect, useId, useRef, type ReactNode } from "react";
import { Button } from "./Button";
import { Icon } from "./Icon";

export function Dialog({ title, onClose, children, sheet = false, busy = false, className = "" }: { title: string; onClose: () => void; children: ReactNode; sheet?: boolean; busy?: boolean; className?: string }) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const close = useRef(onClose); close.current = onClose;
  useEffect(() => {
    const dialog = ref.current!;
    const trigger = document.activeElement;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
    dialog.querySelector<HTMLButtonElement>("[data-close]")?.focus();
    return () => {
      if (typeof dialog.close === "function" && dialog.open) dialog.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus();
    };
  }, []);
  return <dialog ref={ref} className={`dialog ${sheet ? "dialog-sheet" : "dialog-confirm"} ${className}`} aria-labelledby={titleId} onCancel={(event) => { event.preventDefault(); if (!busy) close.current(); }}>
    <header className="dialog-header"><h2 id={titleId}>{title}</h2><Button data-close type="button" className="icon-button" aria-label={`Close ${title}`} onClick={onClose} disabled={busy}><Icon name="close" /></Button></header>
    <div className="dialog-body">{children}</div>
  </dialog>;
}
