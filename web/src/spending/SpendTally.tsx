import { useEffect, useState } from "react";
import type { Cost, SpendingTotals, UsageSummary } from "../api";
import { costLabel, latestTotal, totalLabel } from "./format";
import type { SpendScope } from "./useUsage";
import { Icon } from "../ui/Icon";

/** Three quiet ledger entries; the chat stays the main event. */
export function SpendTally({ spending, summary, personaName, lastCost, replying, onOpen }: {
  spending: SpendingTotals | null;
  summary: UsageSummary | null;
  personaName: string;
  lastCost: { cost: Cost; at: number } | null;
  replying: boolean;
  onOpen: (scope: SpendScope) => void;
}) {
  const [recent, setRecent] = useState<string | null>(null);
  useEffect(() => {
    setRecent(lastCost ? costLabel(lastCost.cost) : null);
    const timer = setTimeout(() => setRecent(null), 5000);
    return () => clearTimeout(timer);
  }, [lastCost]);
  const entries = [
    { scope: "conversation" as const, label: "This conversation", total: spending?.conversation },
    { scope: "character" as const, label: `With ${personaName}`, total: spending?.character },
    { scope: "app" as const, label: "All time", total: latestTotal(spending?.all_time, summary?.overall) },
  ];
  return <div className="spend-overview" aria-label="Spending overview">
    <div className="spend-overview-totals">{entries.map((entry) => {
      const value = totalLabel(entry.total, summary?.demo ?? spending?.demo);
      return <button key={entry.scope} type="button" className="spend-tally" onClick={() => onOpen(entry.scope)} aria-label={`${entry.label} has cost ${value}. Open spending`}>
        <span className="spend-tally-label">{entry.label}</span>
        <span className="spend-tally-value">{value}<Icon name="chevron" size={12} /></span>
      </button>;
    })}</div>
    <span className="spend-last-reply">{replying ? "Reply in progress · cost arrives when it finishes" : recent ? <>Last reply <span>· {recent}</span></> : "Estimated USD"}</span>
  </div>;
}
