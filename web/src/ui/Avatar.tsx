import { useState } from "react";

export function Avatar({ id, name, size = "normal" }: { id: string; name: string; size?: "small" | "normal" | "large" }) {
  const [failedSource, setFailedSource] = useState<string | null>(null);
  const source = `/assets/${id}.webp`;
  return <span className={`avatar avatar-${size} avatar-${id}`} aria-hidden="true">
    {!id || failedSource === source ? name.slice(0, 1) : <img src={source} alt="" width="58" height="58" onError={() => setFailedSource(source)} />}
  </span>;
}
