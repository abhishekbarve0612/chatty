import type { Cost } from "../api";
import { costLabel, tokens, usd } from "./format";

/** A small price stamp beside a reply's timestamp; it unfolds the reply's receipt. */
export function CostStamp({ cost, open, controls, onToggle }: { cost: Cost; open: boolean; controls: string; onToggle: () => void }) {
  return <button type="button" className="cost-stamp" aria-expanded={open} aria-controls={open ? controls : undefined} aria-label={`This reply cost ${costLabel(cost)}. ${open ? "Hide" : "Show"} receipt`} onClick={onToggle}>
    {costLabel(cost)}
  </button>;
}

export function CostReceipt({ cost, id, background = false }: { cost: Cost; id?: string; background?: boolean }) {
  const parts = cost.parts_usd ?? {};
  const rows: { label: string; hint: string; count: number | null; amount?: number }[] = [
    { label: "Remembered context", hint: "Character notes and earlier turns read from cache", count: cost.cache_read_tokens, amount: parts.cache_read },
    { label: "Newly cached", hint: "Prompt written to cache for the next reply", count: cost.cache_write_tokens, amount: parts.cache_write },
    { label: "New prompt", hint: "Your message and context sent fresh", count: cost.input_tokens, amount: parts.input },
    { label: background ? "Output" : "Reply", hint: "Generated output, including any thinking", count: cost.output_tokens, amount: parts.output },
  ];
  const saved = cost.uncached_usd != null && cost.usd != null ? cost.uncached_usd - cost.usd : 0;
  return <div className="receipt" id={id} role="group" aria-label={background ? "Task receipt" : "Reply receipt"}>
    <div className="receipt-head"><span>Receipt</span>{cost.model && <span>{cost.model}</span>}</div>
    <table className="receipt-lines">
      <thead className="sr-only"><tr><th>Part</th><th>Tokens</th><th>Cost</th></tr></thead>
      <tbody>{rows.filter((row) => row.count !== 0).map((row) => <tr key={row.label} title={row.hint}>
        <th scope="row">{row.label}</th>
        <td>{row.count == null ? "not reported" : `${tokens(row.count)} tok`}</td>
        <td>{(cost.status === "exact" || cost.status === "partial") && row.count != null && row.amount != null ? usd(row.amount) : "—"}</td>
      </tr>)}</tbody>
      <tfoot><tr><th scope="row">{background ? "This task" : "This reply"}</th><td /><td>{costLabel(cost)}</td></tr></tfoot>
    </table>
    {saved > 0.000001 && <p className="receipt-note">Caching saved {usd(saved)} on this {background ? "task" : "reply"}.</p>}
    {cost.status === "partial" && <p className="receipt-note">Stopped before all output usage was reported. This is the least it cost.</p>}
    {cost.status === "unknown" && <p className="receipt-note">The call ended before any usage was reported.</p>}
    {cost.status === "unpriced" && <p className="receipt-note">No list price is known for this model, so only tokens are shown.</p>}
    {cost.status === "demo" && <p className="receipt-note">Demo replies count rough tokens but aren't billed.</p>}
  </div>;
}
