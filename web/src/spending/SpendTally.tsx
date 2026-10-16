import { useEffect, useState } from "react";
import type { Cost, SpendingTotals } from "../api";
import { costLabel, totalLabel } from "./format";

/**
 * The page's running total in the header. When a reply finishes, its price briefly
 * floats beside the total so you can see what just got added.
 */
export function SpendTally({ spending, lastCost, onOpen }: { spending: SpendingTotals | null; lastCost: { cost: Cost; at: number } | null; onOpen: () => void }) {
  const [recent, setRecent] = useState<string | null>(null);
  useEffect(() => {
    if (!lastCost || lastCost.cost.status === "demo") return;
    setRecent(`+${costLabel(lastCost.cost).replace("≥ ", "≥")}`);
    const timer = setTimeout(() => setRecent(null), 4000);
    return () => clearTimeout(timer);
  }, [lastCost]);
  const total = totalLabel(spending?.conversation, spending?.demo);
  return <button type="button" className="spend-tally" onClick={onOpen} aria-label={`This conversation has cost ${total}. Open spending`}>
    <span className="spend-tally-label">This page</span>
    <span className="spend-tally-value">{total}</span>
    {recent && <span className="spend-tally-delta" aria-hidden="true">{recent}</span>}
  </button>;
}
