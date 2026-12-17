import assert from "node:assert/strict";
import test from "node:test";
import { buildIndex, parseAffiliation } from "../scripts/atlas-affiliations";
import { gazetteer, readPlaces } from "../scripts/atlas-places";

const lookup = gazetteer(readPlaces());
const parse = (s: string) => parseAffiliation(s, lookup);
const beijing = "Department of Imaging, Peking University, Beijing 100000, People's Republic of China.";

test("affiliation parsing requires a named institution and a matching place", () => {
  assert.equal(parse("Peking University, China.").length, 0);
  assert.equal(parse("Department of Imaging, London, United Kingdom.").length, 0);
  assert.equal(parse("Example University, New York, United Kingdom.").length, 0);
  assert.equal(parse("Example University, Unknown City, USA.").length, 0);
  const [row] = parse(beijing + " Electronic address: abc@example.org");
  assert.equal(row.name, "Peking University");
  assert.equal(row.place.name, "Beijing");
  assert.equal(row.place.country, "China");
  assert.equal(parse("Institute of Science, 80333 München, Germany.")[0]?.place.name, "Munich");
  assert.equal(
    parse("Great Ormond Street Hospital for Children, London, UK.")[0].place.country,
    "United Kingdom",
  );
});

test("resolve homonyms by region and skip unresolved collisions", () => {
  assert.equal(parse("Sample University, Rochester, USA.").length, 0);
  assert.equal(parse("Sample University, Rochester, Minnesota, USA.")[0].place.state, "MN");
  assert.equal(parse("Sample University, Rochester, NY 14642, United States.")[0].place.state, "NY");
  assert.equal(parse("Sample University, Suzhou, Anhui, China.")[0].place.region, "Anhui");
  assert.equal(parse("Sample University, Suzhou, Jiangsu Province, China.")[0].place.region, "Jiangsu");
  assert.equal(parse("Sample University, Suzhou, China.").length, 0);
  assert.equal(parse("Soochow University, Suzhou, China.")[0].place.region, "Jiangsu");
});

test("do not spread a multi-author byline across institutions", () => {
  const one = "University College London, London, UK";
  const two = "Harvard Medical School, Boston, MA, USA";
  assert.equal(parse(one + "; " + two).length, 2);
  assert.deepEqual(parse(one + " (A.B., C.D.); " + two + " (E.F.)"), []);
});

test("merge aliases of one work, deduplicate author links, ignore unknown or unrelated affiliations", () => {
  const edition = { asOf: "2026-12-16", generatedAt: "2026-12-16T00:00:00Z" };
  const work = {
    id: "paper",
    paperIds: ["paper", "alias"],
    title: "A study",
    url: "https://example.org/p",
    date: "2026-12-01",
    source: "Europe PMC",
    directions: ["diagnosis"],
  };
  const works = [work, { ...work, id: "unmapped", paperIds: ["unmapped"] }];
  const author = {
    name: "Alex Kim",
    affiliations: [beijing, beijing + " Electronic address: abc@example.org"],
  };
  const archive = [
    { id: "paper", authors: [author, { name: "Unknown author", affiliations: [] }] },
    { id: "alias", authors: [author, { name: "Grace Smith", affiliations: [beijing] }] },
    { id: "unmapped", authors: [{ name: "Another author", affiliations: ["University of Atlantis"] }] },
    { id: "outside", authors: [{ name: "Unrelated author", affiliations: [beijing] }] },
  ];
  const result = buildIndex(edition, works, archive, lookup);
  assert.equal(result.total, 2);
  assert.equal(result.papers.length, 1);
  assert.deepEqual(result.institutions, [{ name: "Peking University", city: 0 }]);
  assert.deepEqual(result.papers[0].groups, [{ institution: 0, authors: ["Alex Kim", "Grace Smith"] }]);
  assert.doesNotMatch(JSON.stringify(result), /@/);
  assert.throws(() => buildIndex(edition, works, archive.slice(1), lookup), /Missing Folio work member/);
});

test("retain the complete gazetteer and recover missing delimiters without matching substrings", () => {
  assert.ok(lookup.used.size > 30000);
  assert.equal(parse("University of Alaska, Fairbanks, AK, USA.")[0].place.region, "Alaska");
  assert.equal(parse("Department of Medicine, Jazan University, Jazan 45142, SAU.")[0].place.name, "Jizan");
  assert.equal(parse("Oregon Health & Science University Portland United States.")[0].place.name, "Portland");
  assert.equal(
    parse("Oregon Health & Science University Portland Oregon United States.")[0].place.region,
    "Oregon",
  );
  assert.equal(parse("The Ohio State University, Columbus, OH, 43210, USA.")[0].place.state, "OH");
  assert.equal(
    parse("University of Pennsylvania, Philadelphia PA 19104, USA.")[0].place.name,
    "Philadelphia",
  );
  assert.equal(parse("The Ohio State University, Philadelphia OH 19104, USA.").length, 0);
  assert.equal(parse("Hospital of Beijing, China.").length, 0);
  assert.equal(parse("University College London, United Kingdom.").length, 0);
  assert.equal(parse("National University of Singapore.").length, 0);
  assert.equal(parse("Beijing University, China, +86 12 345 6789.").length, 0);
});

const metadata = { asOf: "2026-12-16", generatedAt: "2026-12-16T23:00:00Z" };
function catalog(id: string) {
  return {
    id,
    paperIds: [id],
    title: "Title " + id,
    date: "2026-11-01",
    url: "https://example.org/" + id,
    source: "Europe PMC",
    directions: ["segmentation"],
  };
}
function byline(id: string, affiliation: string, author = "Research Author") {
  return { id, authors: [{ name: author, affiliations: [affiliation] }] };
}

test("support must come from three distinct works and consistent places, regardless of input order", () => {
  const rows = ["target", "a", "b", "c"].map(catalog);
  const entries = [
    byline("target", "Department of Imaging, THE PEKING UNIVERSITY, China."),
    byline("a", beijing),
    byline("b", beijing),
    byline("c", beijing),
  ];
  const audit: unknown[] = [];
  const result = buildIndex(metadata, rows, entries, lookup, (row) => audit.push(row));
  assert.deepEqual(result.papers[0].groups, [
    { institution: 0, authors: ["Research Author"], inferred: true },
  ]);
  assert.deepEqual(audit, [
    {
      paper: "target",
      institution: "Peking University",
      city: "Beijing",
      country: "China",
      supportingPapers: ["a", "b", "c"],
    },
  ]);
  const alias = { ...catalog("a"), paperIds: ["a", "c"] };
  const insufficient = buildIndex(
    metadata,
    [catalog("target"), alias, catalog("b")],
    [...entries, byline("b", beijing, "Second Author")],
    lookup,
  );
  assert.deepEqual(
    insufficient.papers.map((p) => p.id),
    ["a", "b"],
  );
  const conflict = buildIndex(
    metadata,
    [...rows, catalog("d")],
    [...entries, byline("d", "Peking University, Shenzhen, China.")],
    lookup,
  );
  assert.equal(
    conflict.papers.find((p) => p.id === "target"),
    undefined,
  );
  for (const raw of [
    "Peking University, UK",
    "Peking University, Unknown City",
    "Peking University, Jiangsu, China",
    "Peking University Hospital",
    "Peking University Health Science Center",
  ]) {
    const records = [byline("target", raw), ...entries.slice(1)];
    assert.equal(
      buildIndex(metadata, rows, records, lookup).papers.find((p) => p.id === "target"),
      undefined,
      raw,
    );
  }
});

test("supplemental authors merge by record ID, direct evidence wins and unsupported affiliations stay absent", () => {
  const rows = ["a", "b", "c", "d"].map(catalog);
  const entries = [
    byline("a", beijing),
    byline("b", beijing),
    byline("c", beijing),
    byline("d", "Peking University", "A Person"),
    byline("d", beijing, "B Person"),
    byline("d", "Peking University Hospital", "C Person"),
    byline("d", "Peking University", "test@example.com"),
  ];
  const index = buildIndex(metadata, rows, entries, lookup, () =>
    assert.fail("direct evidence should take precedence"),
  );
  assert.deepEqual(index.papers.at(-1)?.groups, [{ institution: 0, authors: ["A Person", "B Person"] }]);
  assert.deepEqual(
    entries[3].authors.map((a) => a.name),
    ["A Person"],
  );
});

test("structured external locations are credited without becoming training examples", () => {
  const rows = ["a", "b", "c", "d"].map(catalog);
  const place = parse(beijing)[0].place;
  const records = ["a", "b", "c"].map((id) => ({
    id,
    authors: [{ name: "Author " + id, affiliations: [], located: [{ name: "Peking University", place }] }],
  }));
  const index = buildIndex(metadata, rows, [...records, byline("d", "Peking University")], lookup);
  assert.deepEqual(
    index.papers.map((p) => p.id),
    ["a", "b", "c"],
  );
  assert.deepEqual(index.papers[0].groups, [{ institution: 0, authors: ["Author a"] }]);
  assert.deepEqual(index.institutions, [{ name: "Peking University", city: 0 }]);
});
