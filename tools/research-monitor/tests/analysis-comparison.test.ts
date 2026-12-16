import assert from "node:assert/strict";
import { test } from "node:test";
import { comparisonBounds, compareSource, hasPaperTrail } from "../lib/analysis-comparison";
import { inputSnapshotDay } from "../scripts/analysis-date";

test("periods end yesterday UTC and offline reports use the later input, including timezone offsets", () => {
  assert.deepEqual(comparisonBounds("2026-11-16"), {
    previousStart: "2026-05-20",
    previousEnd: "2026-08-17",
    recentStart: "2026-08-18",
    recentEnd: "2026-11-15",
  });
  for (const dates of [
    ["2026-11-16T12:00:00Z", "2026-12-15T02:00:00+08:00"],
    ["2026-12-14T00:30:00Z", "2026-12-13T23:59:00Z"],
  ])
    assert.equal(inputSnapshotDay(dates[0], dates[1]), "2026-12-14");
  assert.throws(() => inputSnapshotDay("", "2026-12-14T00:30:00Z"));
});

test("compare shares rather than raw counts and suppress deltas for small or missing sources", () => {
  const totals = {
    previous: { paper: 30, github: 29, news: 0 },
    recent: { paper: 100, github: 30, news: 40 },
  };
  const counts = { previous: { paper: 6, github: 0, news: 0 }, recent: { paper: 10, github: 1, news: 2 } };
  assert.deepEqual(compareSource(counts, totals, "paper"), {
    previous: "20.0% (6/30)",
    recent: "10.0% (10/100)",
    change: "-10.0",
  });
  assert.equal(compareSource(counts, totals, "github").change, "—");
  assert.deepEqual(compareSource(counts, totals, "news"), {
    previous: "— (0/0)",
    recent: "5.0% (2/40)",
    change: "—",
  });
});

test("paper trail is a shortlist, independent of the data and code status", () => {
  const sample = { count: 3, years: [2023, 2024, 2025], spanDays: 730, logicPapers: 2 };
  assert.ok(hasPaperTrail(sample));
  for (const patch of [{ count: 2 }, { years: [2024, 2025] }, { spanDays: 729 }, { logicPapers: 1 }])
    assert.equal(hasPaperTrail({ ...sample, ...patch }), false);
});
