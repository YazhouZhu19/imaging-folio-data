import type { Kind, Niche } from "./integrated-analysis";

export type PeriodCounts = Record<"previous" | "recent", Record<Kind, number>>;

// Exclude the partial calculation day. Use the same snapshot and eligibility
// rules for both periods, even for a source that supplied no matching rows.
export function comparisonBounds(asOf: string) {
  const before = (days: number) => new Date(Date.parse(asOf) - days * 86400000).toISOString().slice(0, 10);
  return {
    previousStart: before(180),
    previousEnd: before(91),
    recentStart: before(90),
    recentEnd: before(1),
  };
}

export function compareSource(counts: PeriodCounts, totals: PeriodCounts, kind: Kind) {
  const share = (period: keyof PeriodCounts) => {
    const n = counts[period][kind],
      total = totals[period][kind];
    return total ? ((n / total) * 100).toFixed(1) + "% (" + n + "/" + total + ")" : "— (0/0)";
  };
  const a = totals.previous[kind],
    b = totals.recent[kind];
  // A display guard only, never used in ranking or eligibility.
  const delta = a >= 30 && b >= 30 ? 100 * (counts.recent[kind] / b - counts.previous[kind] / a) : null;
  const rounded = delta === null ? null : Number(delta.toFixed(1));
  return {
    previous: share("previous"),
    recent: share("recent"),
    change: rounded === null ? "—" : (rounded > 0 ? "+" : "") + rounded.toFixed(1),
  };
}

export function hasPaperTrail(n: Pick<Niche, "count" | "years" | "spanDays" | "logicPapers">) {
  return n.count >= 3 && n.years.length >= 3 && n.spanDays >= 730 && n.logicPapers >= 2;
}
