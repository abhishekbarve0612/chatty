import { useState } from "react";

export function Avatar({ id, name, size = "normal" }: { id: string; name: string; size?: "small" | "normal" | "large" }) {
  const [failed, setFailed] = useState(false);
  return <span className={`avatar avatar-${size} avatar-${id}`} aria-hidden="true">
    {failed ? name.slice(0, 1) : <img src={`/assets/${id}.webp`} alt="" width="58" height="58" onError={() => setFailed(true)} />}
  </span>;
}
