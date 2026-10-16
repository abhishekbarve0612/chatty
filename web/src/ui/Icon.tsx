import type { CSSProperties } from "react";

const paths = {
  send: <><path d="m21 3-6 18-4-8-8-4Z" /><path d="m11 13 10-10" /></>,
  stop: <rect x="6" y="6" width="12" height="12" rx="2" />,
  plus: <><path d="M12 5v14M5 12h14" /><circle cx="12" cy="12" r="10" /></>,
  settings: <><path d="M4 6h7m5 0h4M4 12h2m5 0h9M4 18h10m5 0h1" /><circle cx="13" cy="6" r="2" /><circle cx="8" cy="12" r="2" /><circle cx="16" cy="18" r="2" /></>,
  chevron: <path d="m6 9 6 6 6-6" />,
  close: <path d="m6 6 12 12M6 18 18 6" />,
  aside: <><path d="M5 3h12l3 3v15H5Z" /><path d="M16 3v5h4M8 12h9M8 16h6" /></>,
  arrow: <><path d="M12 4v16m-6-6 6 6 6-6" /></>,
  menu: <><path d="M4 6h16M4 12h16M4 18h16" /></>,
  check: <path d="m5 12 4 4L19 6" />,
  leaf: <><path d="M20 4C8 2 2 9 6 16c7 5 15-1 14-12Z" /><path d="M4 21 15 10" /></>,
} as const;
export function Icon({ name, size = 20, style }: { name: keyof typeof paths; size?: number; style?: CSSProperties }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={style}>{paths[name]}</svg>;
}
export function BrandMark() {
  return <svg className="brand-mark" width="34" height="34" viewBox="0 0 40 40" aria-hidden="true"><path fill="#91a66b" d="M3 3h8a9 9 0 0 1 9 9v8h-8a9 9 0 0 1-9-9Z"/><path fill="#6f8648" d="M37 3h-8a9 9 0 0 0-9 9v8h8a9 9 0 0 0 9-9Z"/><path fill="#adbc91" d="M3 37h8a9 9 0 0 0 9-9v-8h-8a9 9 0 0 0-9 9Z"/><path fill="#839855" d="M37 37h-8a9 9 0 0 1-9-9v-8h8a9 9 0 0 1 9 9Z"/></svg>;
}
