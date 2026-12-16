import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { HISTORY_THRESHOLDS as limits } from "../lib/longitudinal-analysis";
import original from "../data/analysis-history.json";
import earlier from "../public/folio/history-2026-11-17.json";
import topics from "../public/folio/review-2026-12-16.json";

const cutoff = "2026-12-16";
const originalCount = 8260;
const day = 86_400_000;
const years = (dates: string[]) => [...new Set(dates.map((d) => d.slice(0, 4)))].sort();
function days(dates: string[]) {
  // Month-only publication dates supply year evidence, never an inferred day.
  const timestamps = dates.filter((d) => d.length === 10).map(Date.parse);
  return timestamps.length ? (Math.max(...timestamps) - Math.min(...timestamps)) / day : 0;
}

test("published Folio editions preserve the reviewed links and contain only public English metadata", () => {
  const editions = [
    ["history-2026-11-17", "d84eacee808711f573dff8f5b98b51f619d4986bca58ec204084aacb08f5675d"],
    ["review-2026-12-16", "3d9da809a389beba30b3f65c1914ab1d5f5495f236ae7ad0910b590fcacb85dd"],
  ];
  for (const [file, hash] of editions) {
    const raw = readFileSync(`public/folio/${file}.json`, "utf8");
    assert.equal(createHash("sha256").update(raw).digest("hex"), hash);
    assert.doesNotMatch(raw, /\p{Script=Han}|rawAbstract|rawFile|\/Users\/|file:\/\/|\{\{SECRET_/u);
    JSON.parse(raw, (key, value) => {
      if (key === "url" || (key === "readme" && value)) {
        const url = new URL(value);
        assert.equal(url.protocol, "https:");
        assert.equal(url.username + url.password + url.port, "");
        assert.match(url.hostname, /\.[a-z]+$/i);
      }
      return value;
    });
  }
});

test("the November archive remains separate and preserves all original checks, papers and releases", () => {
  assert.equal(earlier.length, 3);
  assert.equal(earlier.length, original.directions.length);
  for (const [i, row] of earlier.entries()) {
    const src = original.directions[i];
    assert.equal(row.count, src.archiveCount);
    assert.equal(row.ok, src.evidenceStatus === "sufficient");
    assert.deepEqual(
      row.flags,
      src.checks.map((check) => check.passed),
    );
    assert.deepEqual(
      row.papers,
      src.papers.map(({ title, date, url }) => ({ title, date, url })),
    );
    assert.deepEqual(
      row.datasets,
      src.datasets.map(({ title, url, versions }) => ({
        title,
        url,
        events: versions.map(({ version, date, url }) => ({ version, date, url })),
      })),
    );
    assert.deepEqual(
      row.repos,
      src.repositories.map(({ repository, url, events }) => ({
        title: repository,
        url,
        events: events.map(({ label, date, url }) => ({ version: label, date, url })),
      })),
    );
  }
});

test("the December dossier replays six checks from publication dates, cues and shared work IDs", () => {
  assert.deepEqual(
    topics.map((t) => t.id),
    Array.from({ length: 14 }, (_, i) => i + 1),
  );
  assert.equal(new Set(topics.map((t) => t.key)).size, topics.length);
  assert.equal(new Set(topics.flatMap((t) => t.papers.map((p) => p.key))).size, 910);
  for (const t of topics) {
    const ids = new Set(t.papers.map((p) => p.key));
    const dates = t.papers.map((p) => p.date);
    assert.equal(ids.size, t.papers.length);
    assert.equal(t.share, Number(((100 * t.orig) / originalCount).toFixed(2)));
    assert.equal(t.reused, t.papers.filter((p) => p.local).length);
    assert.equal(t.span, days(dates));
    assert.deepEqual(
      t.years,
      Object.fromEntries(years(dates).map((year) => [year, dates.filter((d) => d.startsWith(year)).length])),
    );
    for (const p of t.papers) {
      assert.ok(p.date <= cutoff && p.date >= "2015");
      assert.equal(p.logic, Boolean(p.problemInAbstract && !p.fullCue && p.method && p.test && p.value));
    }
    assert.equal(t.logic, t.papers.filter((p) => p.logic).length);
    for (const resources of [t.data, t.code]) {
      assert.equal(new Set(resources.map((v) => v.key)).size, resources.length);
      for (const v of resources) {
        assert.ok(v.linked.every((k) => ids.has(k)));
        assert.ok(v.events.every((e) => e.date <= cutoff));
      }
    }
    const datasets = t.data.filter((v) => {
      const pair = v.pair ?? [];
      assert.ok(pair.every((d) => v.events.some((e) => e.date === d)));
      assert.equal(v.history, days(pair) >= limits.datasetSpanDays);
      return v.history && v.linked.length > 0;
    });
    const repos = t.code.filter((v) => {
      const events = v.events.map((e) => e.date);
      assert.equal(v.url, "https://github.com/" + v.name);
      assert.ok(
        v.events.every((e) => ["commit", "release"].includes(e.kind) && e.url.startsWith(v.url + "/")),
      );
      assert.deepEqual(v.years, years(events));
      assert.equal(v.days, days(events));
      const recent = events.some((d) => Date.parse(cutoff) - Date.parse(d) <= limits.recentCodeDays * day);
      assert.equal(
        v.history,
        v.status === 200 &&
          v.archived === false &&
          v.days >= limits.codeSpanDays &&
          v.years.length >= limits.codeYears &&
          recent,
      );
      return v.history && v.linked.length > 0;
    });
    const pairs = datasets.flatMap((d) =>
      repos.flatMap((c) =>
        d.linked.filter((p) => c.linked.some((id) => id === p)).map((p) => ({ p, d: d.key, c: c.key })),
      ),
    );
    assert.deepEqual(t.pairs, pairs);
    assert.deepEqual(t.flags, [
      t.orig / originalCount < limits.maxArchiveShare,
      ids.size >= limits.papers && years(dates).length >= limits.paperYears && t.span >= limits.paperSpanDays,
      t.logic >= limits.logicPapers,
      datasets.length > 0,
      repos.length > 0,
      pairs.length > 0,
    ]);
    assert.equal(t.passAll, t.flags.every(Boolean));
  }
  assert.deepEqual(
    topics.filter((t) => t.passAll).map((t) => t.id),
    [3, 4, 5],
  );
  assert.deepEqual(topics[10].flags, [true, true, true, true, true, false]);
  assert.deepEqual(topics[2].pairs[0], topics[4].pairs[0]);
  assert.equal(new Set(topics.flatMap((t) => t.pairs.map((x) => x.c))).size, 2);
});
