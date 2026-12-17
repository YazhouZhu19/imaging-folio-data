import assert from "node:assert/strict";
import test from "node:test";
import { buildAtlas, creditResolver } from "../scripts/atlas-build";
import type { Byline } from "../scripts/atlas-affiliations";
import { missingAddresses, type Enrichment } from "../scripts/atlas-enrich";
import { gazetteer, type Entry } from "../scripts/atlas-places";

const city = (name: string, code: string, country: string, lat: number, lon: number): Entry => ({
  code,
  country,
  name,
  ascii: name,
  lat,
  lon,
  state: "",
  region: "",
  iso3: code === "FR" ? "FRA" : "CHE",
  population: 100000,
});
const paris = city("Paris", "FR", "France", 48.8999, 2.35);
const lyon = city("Lyon", "FR", "France", 45.76, 4.84);
const places = [paris, lyon, city("Geneva", "CH", "Switzerland", 46.2, 6.14)];
const digest = "1".repeat(64);
const work = (id: string, authors = ["Elena García"]) => ({
  id,
  paperIds: [id],
  title: "Study " + id,
  url: "https://example.org/" + id,
  date: "2026-11-01",
  source: "Europe PMC",
  directions: ["diagnosis"],
  doi: "10.1234/" + id,
  authors,
});
const credit = (patch: Partial<Enrichment> = {}): Enrichment => ({
  author: "Elena Garcia",
  affiliation: "Example University",
  source: "OpenAlex",
  doi: "10.1234/test",
  openAlexId: "I101",
  institution: "Example University",
  city: "Paris",
  country: "France",
  countryCode: "FR",
  lat: paris.lat,
  lon: paris.lon,
  ...patch,
});
const overview = (row: ReturnType<typeof work>, affiliations: string[] = []): Byline => ({
  id: row.id,
  authors: row.authors.map((name) => ({ name, affiliations })),
});
function build(works: ReturnType<typeof work>[], archive: Byline[], cache: Map<string, Enrichment[]>) {
  const edition = {
    asOf: "2026-12-16",
    generatedAt: "2026-12-16T01:00:00Z",
    counts: { papers: works.length },
    hashes: { papers: "2".repeat(64) },
  };
  const raw: Parameters<typeof missingAddresses>[1] = {
    records: archive.map(({ id, authors }) => [
      0,
      { id, authors: authors.map((a) => [a.name, null, a.affiliations.map((_, i) => i)]) },
    ]),
  };
  return buildAtlas(edition, digest, works, archive, missingAddresses(works, raw), cache, places);
}

test("explicit branch address overrides provider headquarters without duplicating the author or dropping a coauthor", () => {
  const resolve = creditResolver(places, gazetteer(places));
  const first = credit({ affiliation: "Department of Imaging, Riverside Hospital, Lyon, France" });
  const result = resolve([first, { ...first, openAlexId: "I202" }, { ...first, author: "Dana Smith" }]);
  assert.deepEqual(
    result.map((a) => a.name),
    ["Elena Garcia", "Dana Smith"],
  );
  for (const author of result)
    assert.deepEqual(author.located, [{ name: "Riverside Hospital", place: lyon }]);
});

test("match only a unique nearby homonym or a same-country centroid within one kilometre", () => {
  const resolve = creditResolver(places, gazetteer(places));
  const locate = (patch: Partial<Enrichment>) => resolve([credit(patch)])[0].located?.[0].place;
  assert.deepEqual(locate({ city: "Páris", lat: 48.75 }), paris);
  // The closest centroid falls across an index bin boundary.
  assert.deepEqual(locate({ city: "Campus district", lat: 48.9001 }), paris);
  assert.equal(locate({ city: "Paris", lat: 47.5 })?.lat, 47.5);
  const abroad = locate({ countryCode: "CH", country: "Swiss Confederation" });
  assert.equal(abroad?.country, "Switzerland");
  assert.equal(abroad?.code, "CH");
  const ambiguous = [...places, { ...paris, lat: 48.7 }];
  const alternate = creditResolver(ambiguous, gazetteer(ambiguous))([credit({ lat: 48.8 })]);
  assert.equal(alternate[0].located?.[0].place.lat, 48.8);
});

test("ignore stale DOI entries, unlocatable credits and supplemental data when an alias already has bylines", () => {
  const known = { ...work("known"), paperIds: ["known", "alias"] };
  const stale = work("stale"),
    missing = work("missing"),
    empty = work("empty");
  const works = [known, stale, missing, empty];
  const archive = [
    ...works.map((row) => overview(row)),
    overview(work("alias"), ["Central University, Lyon, France"]),
  ];
  const cache = new Map<string, Enrichment[]>([
    [known.id, [credit({ doi: known.doi })]],
    [stale.id, [credit({ doi: "10.1234/previous" })]],
    [
      missing.id,
      [
        credit({ doi: missing.doi }),
        credit({ doi: missing.doi }),
        credit({ doi: missing.doi, institution: "The Example University", author: "Dana Smith" }),
      ],
    ],
    [
      empty.id,
      [{ doi: empty.doi, source: "Crossref", author: "Elena García", affiliation: "Department of Imaging" }],
    ],
  ]);
  const result = build(works, archive, cache);
  assert.equal(result.schema, "folio-atlas-v1");
  assert.equal(result.folioEditionSha256, digest);
  assert.equal(result.total, 4);
  assert.deepEqual(
    result.papers.map((p) => p.id),
    ["known", "missing"],
  );
  assert.equal("enrichment" in result.papers[0], false);
  assert.equal("enrichment" in result.papers[1] && result.papers[1].enrichment, "OpenAlex");
  assert.deepEqual(result.coverage, { external: 1, inferred: 0 });
  assert.deepEqual(
    result.institutions.map((i) => i.name),
    ["Central University", "Example University"],
  );
  assert.deepEqual(result.papers[1].groups, [{ institution: 1, authors: ["Elena Garcia", "Dana Smith"] }]);
});

test("alternate identifiers require the right namespace and a meaningful author token on the original work", () => {
  const works = [
    work("arxiv:2601.10001", ["GARCÍA, E."]),
    work("arxiv:2601.10002", ["Wrong Person"]),
    work("arxiv:2601.10003", ["Li Bo"]),
    work("arxiv:2601.10004", ["Unknown Author"]),
    work("arxiv:2601.10005", []),
    work("arxiv:2601.10006"),
    work("ordinary"),
  ];
  const cache = new Map<string, Enrichment[]>(
    works.map((row, i) => [
      row.id,
      [
        credit({
          via: i === 5 ? "pmid" : "arxiv",
          doi: "10.1234/later",
          author: i === 2 ? "Li An" : i === 3 ? "Unknown Author" : "Elena Garcia",
        }),
      ],
    ]),
  );
  const result = build(
    works,
    works.map((row) => overview(row)),
    cache,
  );
  assert.deepEqual(
    result.papers.map((p) => p.id),
    [works[0].id],
  );
  assert.equal(result.coverage.external, 1);
});

test("PubMed and PMC records without a DOI require a matching alternate ID, never two empty DOI strings", () => {
  const rows = ["epmc:MED:101", "epmc:PMC:PMC202", "epmc:PMC:PMC303", "epmc:MED:404"].map((id) => ({
    ...work(id),
    doi: "",
  }));
  const cache = new Map<string, Enrichment[]>([
    [rows[0].id, [credit({ doi: "", via: "pmid" })]],
    [rows[1].id, [credit({ doi: "10.1234/article", via: "pmcid" })]],
    [rows[2].id, [credit({ doi: "", via: "pmid" })]],
    [rows[3].id, [credit({ doi: "" })]],
  ]);
  const result = build(
    rows,
    rows.map((row) => overview(row)),
    cache,
  );
  assert.deepEqual(
    result.papers.map((p) => p.id),
    ["epmc:MED:101", "epmc:PMC:PMC202"],
  );
  assert.equal(result.coverage.external, 2);
});

test("coverage counts mapped works once and allows external and inferred evidence to overlap", () => {
  const works = ["one", "two", "three", "local", "crossref", "openalex", "absent"].map((k) => work(k));
  const archive = works.map((row, i) =>
    overview(row, i < 3 ? ["Example University, Paris, France"] : i === 3 ? ["Example University"] : []),
  );
  const parisCredit = credit({ doi: works[5].doi });
  const cache = new Map<string, Enrichment[]>([
    [
      "crossref",
      [{ source: "Crossref", author: "Elena Garcia", affiliation: "Example University", doi: works[4].doi }],
    ],
    [
      "openalex",
      [
        parisCredit,
        { ...parisCredit, author: "Dana Smith" },
        {
          ...parisCredit,
          openAlexId: "I202",
          institution: "West Institute",
          city: "Lyon",
          lat: lyon.lat,
          lon: lyon.lon,
        },
      ],
    ],
  ]);
  const result = build(works, archive, cache);
  assert.equal(result.total, 7);
  assert.equal(result.papers.length, 6);
  assert.equal(result.coverage.external, 2);
  assert.equal(result.coverage.inferred, 2);
  const crossref = result.papers.find((p) => p.id === "crossref")!;
  assert.equal("enrichment" in crossref && crossref.enrichment, "Crossref");
  assert.equal(crossref.groups[0].inferred, true);
  assert.deepEqual(result.papers.find((p) => p.id === "openalex")!.groups, [
    { institution: 0, authors: ["Elena Garcia", "Dana Smith"] },
    { institution: 1, authors: ["Elena Garcia"] },
  ]);
});
