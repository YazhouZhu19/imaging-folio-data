import { createHash } from "node:crypto";
import { readFile, writeFile, copyFile } from "node:fs/promises";
import { join } from "node:path";
import assert from "node:assert/strict";
import { parsePaperOverview } from "../lib/paper-overview";
import type { FolioPaper } from "../lib/folio-adapter";
import { buildIndex, parseAffiliation, type Byline } from "./atlas-affiliations";
import { gazetteer, key, readPlaces, type Entry } from "./atlas-places";
import { missingAddresses, refreshEnrichment, readEnrichment, type Enrichment } from "./atlas-enrich";

const sha = (value: Buffer | string) => createHash("sha256").update(value).digest("hex");
type Work = Pick<FolioPaper, "id" | "paperIds" | "title" | "url" | "date" | "source" | "directions" | "doi">;
type Edition = { asOf: string; generatedAt: string; counts: { papers: number }; hashes: { papers: string } };
const seed = new URL("./atlas-enrichment/cache.json", import.meta.url);

// Campus coordinates and city centroids can differ. Resolve a named city
// only when the same country has a unique nearby match, else require 1 km.
export function creditResolver(places: Entry[], locator: gazetteerType) {
  const bins = new Map<string, Entry[]>();
  const external = new Map<string, Entry[]>();
  const countries = new Map<string, string>();
  const byName = new Map<string, Entry[]>();
  for (const p of places) {
    countries.set(p.code, p.country);
    for (const name of new Set([key(p.name), key(p.ascii)])) {
      const id = p.code + ":" + name;
      const rows = byName.get(id) ?? [];
      rows.push(p);
      byName.set(id, rows);
    }
  }
  for (const p of places) {
    const key = p.code + ":" + Math.floor(p.lat * 10);
    const list = bins.get(key) ?? [];
    list.push(p);
    bins.set(key, list);
  }
  function lookup(c: Enrichment) {
    if (!c.countryCode || !c.country || !c.city || c.lon == null || c.lat == null) return;
    const { lat, lon } = c;
    const distance = (p: Entry) =>
      111.2 * Math.hypot(lat - p.lat, (lon - p.lon) * Math.cos((lat * Math.PI) / 180));
    const label = c.countryCode === "US" && key(c.city) === "newyork" ? "newyorkcity" : key(c.city);
    const id = c.countryCode + ":" + label;
    const same = (byName.get(id) ?? []).filter((p) => distance(p) <= 60);
    if (same.length === 1) return same[0];
    const bin = Math.floor(c.lat * 10);
    let best: Entry | undefined,
      min = 1;
    for (let i = bin - 1; i <= bin + 1; i++)
      for (const p of bins.get(c.countryCode + ":" + i) ?? []) {
        const km = distance(p);
        if (km < min) {
          best = p;
          min = km;
        }
      }
    if (best) return best;
    const rows = external.get(id) ?? [];
    const nearby = rows.find((row) => distance(row) < 1);
    if (nearby) return nearby;
    const extra: Entry = {
      code: c.countryCode,
      country: countries.get(c.countryCode) ?? c.country,
      name: c.city,
      lat: c.lat,
      lon: c.lon,
      state: "",
      region: "",
      ascii: c.city,
      iso3: "",
      population: 0,
    };
    rows.push(extra);
    external.set(id, rows);
    return extra;
  }
  return (entries: Enrichment[]): Byline["authors"] => {
    const out: Byline["authors"] = [];
    const used = new Set<string>();
    for (const c of entries) {
      // Prefer a specific city stated by the author over an organization's headquarters.
      const key = JSON.stringify([c.author, c.affiliation]);
      if (used.has(key)) continue;
      const explicit = parseAffiliation(c.affiliation, locator);
      if (explicit.length) {
        out.push({ name: c.author, affiliations: [], located: explicit });
        used.add(key);
        continue;
      }
      const place = lookup(c);
      if (place && c.institution) {
        out.push({ name: c.author, affiliations: [], located: [{ name: c.institution, place }] });
      } else if (
        !c.openAlexId ||
        !entries.some((row) => row.author === c.author && row.affiliation === c.affiliation && row.city)
      ) {
        out.push({ name: c.author, affiliations: [c.affiliation] });
      }
    }
    return out;
  };
}
type gazetteerType = ReturnType<typeof gazetteer>;

export function buildAtlas(
  edition: Edition,
  digest: string,
  works: Work[],
  overview: Byline[],
  missing: Map<string, string>,
  cache: Map<string, Enrichment[]>,
  places = readPlaces(),
) {
  const locator = gazetteer(places);
  const additions: Byline[] = [];
  const sources = new Map<string, string>();
  const resolve = creditResolver(places, locator);
  const byline = new Map(overview.map((row) => [row.id, row.authors]));
  const words = (name: string) =>
    name
      .normalize("NFKD")
      .replace(/\p{M}/gu, "")
      .split(/[^\p{L}]+/u)
      .map(key)
      .filter((w) => w.length >= 3 && w !== "unknown" && w !== "author");
  for (const [id, doi] of missing) {
    // An alternate identifier may point to a later version. Require both
    // the correct namespace and independent name overlap with this byline.
    const via = /^arxiv:\d{4}\.\d{4,5}$/.test(id)
      ? "arxiv"
      : /^epmc:PMC:PMC\d+$/.test(id)
        ? "pmcid"
        : /^epmc:MED:\d+$/.test(id)
          ? "pmid"
          : null;
    const entries = cache.get(id)?.filter((e) => (e.via ? e.via === via : doi.length > 0 && e.doi === doi));
    if (entries?.some((e) => e.via)) {
      const names = new Set((byline.get(id) ?? []).flatMap((a) => words(a.name)));
      if (!entries.some((e) => words(e.author).some((w) => names.has(w)))) continue;
    }
    if (!entries?.length) continue;
    const authors = resolve(entries);
    if (!authors.length) continue;
    sources.set(id, entries[0].source);
    additions.push({ id, authors });
  }
  const index = buildIndex(edition, works, [...overview, ...additions], locator);
  const papers = index.papers.map((p) => (sources.has(p.id) ? { ...p, enrichment: sources.get(p.id) } : p));
  const external = papers.filter((p) => "enrichment" in p).length;
  const inferred = papers.filter((p) => p.groups.every((g) => g.inferred)).length;
  return {
    ...index,
    schema: "folio-atlas-v1",
    folioEditionSha256: digest,
    papers,
    coverage: { external, inferred },
  };
}

export async function writeAtlas(directory: string, folioEditionSha256: string): Promise<string> {
  const dir = join(directory, "data");
  const read = async (name: string, digest?: string) => {
    const bytes = await readFile(join(dir, name));
    if (digest) assert.equal(sha(bytes), digest, "Atlas input changed: " + name);
    return JSON.parse(bytes.toString("utf8"));
  };
  const edition: Edition = await read("folio-edition.json", folioEditionSha256);
  const works: Work[] = await read("folio-papers.json", edition.hashes.papers);
  assert.equal(works.length, edition.counts.papers);
  assert.equal(works.length, new Set(works.map((w) => w.id)).size);
  const raw = await read("paper-overview.json");
  const overview = parsePaperOverview(raw);
  // Run the local matcher first. Only unresolved works qualify for an
  // external lookup, including bylines with an incomplete postal address.
  const places = readPlaces();
  const baseline = buildIndex(edition, works, overview.papers, gazetteer(places));
  const missing = missingAddresses(works, raw, new Set(baseline.papers.map((p) => p.id)));
  const cacheName = "atlas-enrichment.json";
  const previous = join(process.env.MONITOR_PREVIOUS_DATA_DIR ?? "../../published/data", cacheName);
  const path = join(dir, cacheName);
  try {
    await copyFile(previous, path);
  } catch (e) {
    if ((e as NodeJS.ErrnoException).code !== "ENOENT") throw e;
    await copyFile(seed, path);
  }
  if (process.env.COLLECT === "true" || process.env.ATLAS_REFRESH === "1") {
    // The provider is optional. A failed batch keeps the last usable cache.
    try {
      await refreshEnrichment(dir, path, 90, fetch, missing);
    } catch (error) {
      console.warn("Atlas supplement unavailable. Keeping previous metadata.", error);
    }
  }
  const atlas = buildAtlas(
    edition,
    folioEditionSha256,
    works,
    overview.papers,
    missing,
    await readEnrichment(path),
    places,
  );
  assert.ok(atlas.papers.length > 0 && atlas.cities.length > 0 && atlas.institutions.length > 0);
  const text = JSON.stringify(atlas) + "\n";
  await writeFile(join(dir, "atlas-index.json"), text);
  console.log(
    "Atlas",
    atlas.asOf,
    atlas.papers.length,
    "of",
    atlas.total,
    "mapped,",
    atlas.coverage,
    atlas.cities.length,
    "cities",
  );
  return sha(text);
}
