import type { Cost, SpendTotal } from "../api";

const tokenFormat = new Intl.NumberFormat(undefined);

/** Small amounts keep enough digits to be meaningful: $0.0005, $0.0123, $1.24. */
export function usd(value: number): string {
  if (value === 0) return "$0";
  if (value < 0.0001) return "<$0.0001";
  if (value < 1) return `$${value.toFixed(4)}`;
  return `$${value.toFixed(2)}`;
}

export const tokens = (value: number) => tokenFormat.format(value);

/** The ledger only appends: the snapshot with more calls is the newer total. */
export function latestTotal(receipt?: SpendTotal, summary?: SpendTotal): SpendTotal | undefined {
  if (!receipt) return summary;
  return !summary || receipt.calls >= summary.calls ? receipt : summary;
}

/** A reply's cost as one short label, honest about what is and isn't known. */
export function costLabel(cost: Cost): string {
  switch (cost.status) {
    case "demo":
      return "Demo · free";
    case "unknown":
      return "Cost unknown";
    case "unpriced":
      return `${tokens(promptTokens(cost) + (cost.output_tokens ?? 0))} tokens`;
    case "partial":
      return cost.usd == null ? "Cost unknown" : `≥ ${usd(cost.usd)}`;
    default:
      return cost.usd == null ? "Cost unknown" : usd(cost.usd);
  }
}

/** A running total, marked as a lower bound when some calls were cut short. */
export function totalLabel(total: SpendTotal | undefined, demo = false): string {
  if (!total) return "—";
  if (total.incomplete && !total.usd) return "Not fully reported";
  if (demo && !total.usd) return "Demo · free";
  return `${total.incomplete ? "≥ " : ""}${usd(total.usd)}`;
}

export const promptTokens = (c: { input_tokens: number; cache_write_tokens: number; cache_read_tokens: number }) =>
  c.input_tokens + c.cache_write_tokens + c.cache_read_tokens;
