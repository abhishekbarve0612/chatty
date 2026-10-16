import { describe, expect, it } from "vitest";
import { costLabel, totalLabel, usd } from "./format";
import type { Cost, SpendTotal } from "../api";

const total: SpendTotal = { calls: 1, usd: 0.0123, uncached_usd: 0.02, incomplete: 0, input_tokens: 10, cache_write_tokens: 0, cache_read_tokens: 0, output_tokens: 2 };
const cost: Cost = { status: "exact", usd: null, model: "new-model", input_tokens: 10, cache_write_tokens: 0, cache_read_tokens: 0, output_tokens: 2, parts_usd: {} };
describe("honest spend labels", () => {
  it("does not represent an unavailable total or missing price as zero", () => {
    expect(totalLabel(undefined)).toBe("—");
    expect(costLabel(cost)).toBe("Cost unknown");
  });
  it("preserves paid history even while the current provider is in demo mode", () => {
    expect(totalLabel(total, true)).toBe("$0.0123");
  });
  it("labels wholly unreported totals and keeps partial amounts as lower bounds", () => {
    expect(totalLabel({ ...total, usd: 0, incomplete: 1 })).toBe("Not fully reported");
    expect(totalLabel({ ...total, incomplete: 1 })).toBe("≥ $0.0123");
  });
  it("keeps tiny costs visible without implying a budget percentage", () => {
    expect(usd(0.00003)).toBe("<$0.0001");
    expect(usd(0.0356)).toBe("$0.0356");
    expect(usd(12.345)).toBe("$12.35");
  });
});
