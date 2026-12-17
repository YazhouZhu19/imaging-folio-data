import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import {
  crossrefCredits,
  missingAddresses,
  openAlexCredits,
  readEnrichment,
  refreshEnrichment,
} from "../scripts/atlas-enrich";

const id = "arxiv:2403.09999";
const paper = { id, paperIds: [id], doi: "10.9999/Journal" };
const url = "https://openalex.org/I456";
const author = {
  raw_author_name: "Smith, Dana",
  affiliations: [{ raw_affiliation_string: "Example University; dana@example.org", institution_ids: [url] }],
  institutions: [{ id: url }],
};

test("preserve confirmed alternate arXiv bylines while migrating repeated v1 addresses", async (t) => {
  const dir = await mkdtemp(join(tmpdir(), "atlas-v1-"));
  t.after(() => rm(dir, { force: true, recursive: true }));
  const cache = join(dir, "cache.json");
  await writeFile(join(dir, "folio-papers.json"), JSON.stringify([paper]));
  await writeFile(join(dir, "paper-overview.json"), JSON.stringify({ records: [] }));
  const old = {
    schema: 1,
    works: {
      [id]: {
        source: "OpenAlex",
        doi: "10.9999/different",
        via: "arxiv",
        checked: "2024-05-01",
        credits: [
          ["Dana Smith", "Example University"],
          ["Alex Lim", "Example University"],
        ],
      },
    },
    places: {},
  };
  await writeFile(cache, JSON.stringify(old));
  const initial = await readEnrichment(cache);
  assert.equal(initial.get(id)?.[0].via, "arxiv");
  let requests = 0;
  await refreshEnrichment(dir, cache, 10, async () => {
    requests++;
    return Response.json({ results: [] });
  });
  assert.equal(requests, 0);
  assert.deepEqual(await readEnrichment(cache), initial);
  const stored = JSON.parse(await readFile(cache, "utf8"));
  assert.deepEqual(stored.affiliations, ["Example University"]);
  stored.works[id].credits[0][1] = 123;
  await writeFile(cache, JSON.stringify(stored));
  await assert.rejects(readEnrichment(cache), /Invalid atlas affiliation index/);
});

test("only missing publication addresses are eligible, with exact arXiv version-independent DOI priority", () => {
  const overview: Parameters<typeof missingAddresses>[1] = {
    records: [[0, { id: "linked", authors: [["Doe", null, [0]]] }]],
  };
  const missing = missingAddresses(
    [
      paper,
      { ...paper, id: "doi:10.9999/journal" },
      { id: "known", doi: "10.9999/linked", paperIds: ["known", "linked"] },
      { id: "malformed", doi: "10.1234/bad|filter", paperIds: ["malformed"] },
    ],
    overview,
  );
  assert.deepEqual(
    [...missing],
    [
      [id, "10.48550/arxiv.2403.09999"],
      ["doi:10.9999/journal", "10.9999/journal"],
    ],
  );
});

test("a full map build can supplement unresolvable addresses but never overwrites mapped papers", () => {
  const papers = [{ id: "unmapped", doi: "10.9999/Missing", paperIds: ["raw"] }, paper];
  const inputs: Parameters<typeof missingAddresses>[1] = {
    records: [[0, { id: "raw", authors: [["Doe", null, [0]]] }]],
  };
  assert.deepEqual([...missingAddresses(papers, inputs, new Set([id]))], [["unmapped", "10.9999/missing"]]);
});

test("require an explicit author–affiliation pair and independently matching institution ID, filtering contacts", () => {
  assert.deepEqual(openAlexCredits([author, author, { ...author, affiliations: [] }]), [
    ["Dana Smith", "Example University", "I456"],
  ]);
  assert.deepEqual(openAlexCredits([{ ...author, institutions: [{ id: "https://openalex.org/I111" }] }]), [
    ["Dana Smith", "Example University"],
  ]);
  assert.deepEqual(
    crossrefCredits([
      {
        given: "Jordan",
        family: "Doe",
        affiliation: [
          { name: "Central Hospital, Paris; electronic address: contact@example.org" },
          { name: "contact@example.org" },
        ],
      },
    ]),
    [["Jordan Doe", "Central Hospital, Paris"]],
  );
});

test("redact telephone numbers and partial grouped mailboxes without losing academic addresses", () => {
  assert.equal(openAlexCredits([{ ...author, raw_author_name: "R{é}my Smith" }])[0][0], "Rémy Smith");
  const labels = [
    "University Clinic, Boston, +12025550112",
    "Example Hospital, Paris, Tél : +33 (0)1 23 45 67 89",
    "Other University, fax: (202) 555-0112",
    "University Clinic, Boston {first, second}@example.org",
    "General Hospital {firstname , secondname , 1234567890",
    "Tel Aviv University, Tel Aviv, Israel",
    "$^{a}$ Example Hospital, Seattle, WA 98101-1234",
  ];
  const rows = openAlexCredits([
    { ...author, affiliations: labels.map((raw_affiliation_string) => ({ raw_affiliation_string })) },
  ]);
  assert.deepEqual(
    rows.map((c) => c[1]),
    [
      "University Clinic, Boston",
      "Example Hospital, Paris",
      "Other University",
      "General Hospital",
      "Tel Aviv University, Tel Aviv, Israel",
      "Example Hospital, Seattle, WA 98101-1234",
    ],
  );
});

test("alternate publication IDs must match uniquely, even when the returned DOI differs", async (t) => {
  const dir = await mkdtemp(join(tmpdir(), "atlas-identifiers-"));
  t.after(() => rm(dir, { force: true, recursive: true }));
  const cache = join(dir, "cache.json");
  const ids = [123, 456, 789].map((n) => "epmc:PMC:PMC" + n);
  await writeFile(
    join(dir, "folio-papers.json"),
    JSON.stringify(ids.map((id) => ({ id, paperIds: [id], doi: "" }))),
  );
  await writeFile(join(dir, "paper-overview.json"), JSON.stringify({ records: [] }));
  let calls = 0;
  const lookup: typeof fetch = async () => {
    calls++;
    return Response.json({
      results: [123, 456, 456, 999].map((n) => ({
        ids: { pmcid: "https://www.ncbi.nlm.nih.gov/pmc/articles/" + n },
        doi: "https://doi.org/10.9999/Returned",
        authorships: [{ ...author, institutions: [] }],
      })),
    });
  };
  await refreshEnrichment(dir, cache, 10, lookup);
  const values = await readEnrichment(cache);
  assert.deepEqual([...values.keys()], [ids[0]]);
  assert.equal(values.get(ids[0])?.[0].doi, "10.9999/returned");
  await refreshEnrichment(dir, cache, 10, lookup);
  assert.equal(calls, 1);
});

test("keep confirmed evidence through rate limits, then resolve pending locations without querying the same work", async (t) => {
  const dir = await mkdtemp(join(tmpdir(), "atlas-enrich-"));
  t.after(() => rm(dir, { force: true, recursive: true }));
  const cache = join(dir, "cache.json");
  await writeFile(join(dir, "folio-papers.json"), JSON.stringify([paper]));
  await writeFile(join(dir, "paper-overview.json"), JSON.stringify({ records: [] }));
  assert.equal((await readEnrichment(cache)).size, 0);
  const calls: string[] = [];
  const lookup: typeof fetch = async (input) => {
    const addr = new URL(String(input));
    calls.push(addr.pathname);
    if (addr.pathname === "/works")
      return Response.json({
        results: [
          { doi: "https://doi.org/10.48550/arXiv.2403.09999", authorships: [author] },
          {
            doi: "https://doi.org/10.48550/arxiv.1234.56789",
            authorships: [{ ...author, raw_author_name: "Wrong Paper" }],
          },
        ],
      });
    if (calls.length === 2) return new Response("", { status: 429 });
    return Response.json({
      results: [
        {
          id: url,
          display_name: "Example University",
          geo: {
            city: "Berlin",
            country: "Germany",
            country_code: "DE",
            latitude: 52.52,
            longitude: 13.41,
          },
        },
      ],
    });
  };
  await refreshEnrichment(dir, cache, 10, lookup);
  assert.equal((await readEnrichment(cache)).get(id)?.[0].city, undefined);
  await refreshEnrichment(dir, cache, 10, lookup);
  assert.deepEqual((await readEnrichment(cache)).get(id), [
    {
      author: "Dana Smith",
      affiliation: "Example University",
      source: "OpenAlex",
      doi: "10.48550/arxiv.2403.09999",
      institution: "Example University",
      openAlexId: "I456",
      city: "Berlin",
      country: "Germany",
      countryCode: "DE",
      lat: 52.52,
      lon: 13.41,
    },
  ]);
  const previous = await readFile(cache, "utf8");
  assert.ok(!previous.includes("@"));
  await refreshEnrichment(dir, cache, 10, lookup);
  await writeFile(
    join(dir, "folio-papers.json"),
    JSON.stringify([paper, { ...paper, id: "arxiv:2403.09998" }]),
  );
  await refreshEnrichment(dir, cache, 0, lookup);
  assert.deepEqual(calls, ["/works", "/institutions", "/institutions"]);
  assert.equal(await readFile(cache, "utf8"), previous);
  await writeFile(cache, "corrupt");
  await assert.rejects(refreshEnrichment(dir, cache, 10, lookup));
  assert.equal(await readFile(cache, "utf8"), "corrupt");
});
