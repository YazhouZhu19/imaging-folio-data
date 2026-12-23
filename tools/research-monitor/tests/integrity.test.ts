import assert from "node:assert/strict";
import test from "node:test";
import {
  catalogIntegrity,
  checkIntegrity,
  publicationIdentity,
  validPublicationIndex,
  type PublicationEvent,
  type PublicationIndex,
} from "../lib/integrity";

const cutoff = "2026-10-14";
const paper = {
  id: "original",
  doi: "10.1000/original",
  pmid: "101",
  title: "Retinal vessel segmentation",
  abstract: "We evaluated segmentation on fundus images.",
};
const retraction: PublicationEvent = {
  record: "1",
  doi: paper.doi,
  pmid: paper.pmid,
  noticeDoi: "10.1000/editorial",
  noticePmid: "202",
  date: "2026-09-02",
  type: "retraction",
};
const restored: PublicationEvent = {
  ...retraction,
  record: "2",
  type: "reinstatement",
  date: "2026-10-09",
  noticeDoi: "10.1000/restored",
  noticePmid: "303",
};
const index = (...events: PublicationEvent[]): PublicationIndex => ({ checked: cutoff, total: 10, events });
const source = index(retraction);

test("only direct original identifiers establish publication status", () => {
  for (const doi of [
    " DOI: 10.1000/OriginaL ",
    "https://doi.org/10.1000/ORIGINAL",
    "http://dx.doi.org/10.1000/original",
  ]) {
    const hit = checkIntegrity({ ...paper, doi, pmid: null }, cutoff, source);
    assert.equal(hit.state, "retracted");
    assert.match(hit.references[0].basis.en, /DOI 10\.1000\/original/);
    assert.equal(hit.references[0].url, "https://doi.org/" + retraction.noticeDoi);
  }
  const byPmid = checkIntegrity({ ...paper, doi: null }, cutoff, source);
  assert.equal(byPmid.state, "retracted");
  assert.match(byPmid.references[0].basis.zh, /PMID 101/);
  assert.equal(checkIntegrity(paper, cutoff, source).references.length, 1);
  assert.equal(checkIntegrity(paper, cutoff, index({ ...retraction, pmid: "" })).state, "retracted");
  assert.equal(checkIntegrity(paper, cutoff, index({ ...retraction, doi: "" })).state, "retracted");
});

test("a notice cannot retract itself, a citing work, a similar title or a separate version", () => {
  const editorial = checkIntegrity(
    {
      ...paper,
      title: 'Retraction notice to "Retinal vessel segmentation"',
      doi: retraction.noticeDoi,
      pmid: retraction.noticePmid,
      abstract: "",
    },
    cutoff,
    source,
  );
  assert.equal(editorial.state, "notice");
  assert.deepEqual(editorial.references, []);
  const cited = {
    ...paper,
    doi: "10.1000/original.v2",
    pmid: "1010",
    relatedDoi: paper.doi,
    abstract: "This study builds on https://doi.org/10.1000/original (PMID 101).",
  };
  const preprint = { ...paper, id: "arXiv:2610.12345" };
  assert.deepEqual(publicationIdentity(preprint), { originalDoi: "", originalPmid: "" });
  for (const row of [cited, preprint]) {
    const result = checkIntegrity(row, cutoff, source);
    assert.deepEqual(result.references, []);
    assert.equal(result.state, "unflagged");
  }
});

test("conflicting DOI or PMID requires review even if a separate event is an exact match", () => {
  for (const conflict of [{ pmid: "404" }, { doi: "10.1000/another" }]) {
    const other = { ...retraction, record: "3", ...conflict };
    for (const events of [[other], [other, retraction], [retraction, other]]) {
      const result = checkIntegrity(paper, cutoff, index(...events));
      assert.equal(result.state, "review");
      assert.equal(result.references.length, events.length);
      assert.ok(result.references.some((r) => r.id === "rw:3" && /conflict/i.test(r.basis.en)));
      assert.ok(result.findings.some((f) => f.id === "publication" && f.status === "review"));
    }
  }
});

test("most recent reinstatement or retraction governs regardless of input order, same-day ties need review", () => {
  for (const events of [
    [restored, retraction],
    [retraction, restored],
  ]) {
    const result = checkIntegrity(paper, cutoff, index(...events));
    assert.equal(result.state, "notice");
    assert.equal(result.references.length, 2);
    assert.ok(result.findings.some((f) => /恢复发表/.test(f.message.zh)));
  }
  const newer = { ...retraction, record: "3", date: cutoff };
  assert.equal(checkIntegrity(paper, cutoff, index(newer, retraction, restored)).state, "retracted");
  const sameDay = { ...restored, date: retraction.date };
  assert.equal(checkIntegrity(paper, cutoff, index(sameDay, retraction)).state, "review");
  assert.equal(checkIntegrity(paper, cutoff, index(retraction, sameDay)).state, "review");
});

test("corrections are informational and concerns warrant review, neither reverses a retraction", () => {
  const correction: PublicationEvent = { ...retraction, record: "3", type: "correction", date: cutoff };
  const concern: PublicationEvent = { ...retraction, record: "4", type: "concern", date: "2026-10-05" };
  const corrected = checkIntegrity(paper, cutoff, index(correction));
  assert.equal(corrected.state, "notice");
  assert.match(corrected.references[0].basis.zh, /更正/);
  const concerned = checkIntegrity(paper, cutoff, index(concern, correction));
  assert.equal(concerned.state, "review");
  assert.ok(concerned.references.some((ref) => /Expression of concern/.test(ref.basis.en)));
  assert.equal(checkIntegrity(paper, cutoff, index(retraction, correction, concern)).state, "retracted");
  assert.equal(checkIntegrity(paper, cutoff, index(concern, restored)).state, "notice");
  assert.equal(checkIntegrity(paper, cutoff, index(restored, { ...concern, date: cutoff })).state, "review");
});

test("cutoffs apply both to the index and the notice date, including the check day", () => {
  const boundary = index({ ...retraction, date: cutoff });
  assert.equal(checkIntegrity(paper, cutoff, boundary).state, "retracted");
  const historical = checkIntegrity(paper, "2026-10-13", source);
  assert.deepEqual(historical, checkIntegrity(paper, "2026-10-13"));
  const future = index({ ...retraction, date: "2026-10-15" });
  assert.deepEqual(checkIntegrity(paper, "2026-10-16", future), checkIntegrity(paper, "2026-10-16", index()));
  assert.equal(
    checkIntegrity(paper, cutoff, index(retraction, { ...restored, date: "2026-10-15" })).state,
    "retracted",
  );
});

test("missing identifiers, missing index and an unmatched original give distinct coverage messages", () => {
  const anonymous = { ...paper, doi: "unavailable", pmid: "0" };
  assert.deepEqual(publicationIdentity(anonymous), { originalDoi: "", originalPmid: "" });
  const noId = checkIntegrity(anonymous, cutoff, source);
  const offline = checkIntegrity(paper, cutoff);
  const unmatched = checkIntegrity(paper, cutoff, index());
  for (const result of [noId, offline, unmatched]) {
    assert.equal(result.state, "unflagged");
    assert.deepEqual(result.references, []);
    assert.equal(result.findings[0].status, "unknown");
    assert.match(result.findings[0].message.zh, /未命中不能证明可靠/);
    assert.equal(catalogIntegrity(result), undefined);
  }
  assert.match(noId.findings[0].message.en, /No original DOI or PMID/);
  assert.match(offline.findings[0].message.en, /No publication index/);
  assert.match(unmatched.findings[0].message.en, /2026-10-14.*no matching notice/);
});

test("missing abstracts preserve positive evidence without fabricating a negative screen", () => {
  const empty = { ...paper, abstract: "  " };
  const unknown = checkIntegrity(empty, cutoff, index());
  assert.equal(unknown.state, "unknown");
  assert.ok(unknown.findings.some((f) => f.id === "missing" && f.status === "unknown"));
  assert.deepEqual(catalogIntegrity(unknown), { state: "unknown" });
  const matched = checkIntegrity(empty, cutoff, source);
  assert.equal(matched.state, "retracted");
  assert.ok(matched.findings.some((f) => f.id === "missing"));
  assert.equal(checkIntegrity({ ...empty, title: "RETRACTED: Example" }, cutoff, index()).state, "notice");
});

test("catalog evidence keeps excerpts and notice links but omits unknown details and unused fields", () => {
  const abstract = "We achieved an accuracy of 110%.";
  const result = checkIntegrity({ ...paper, abstract }, cutoff, source);
  const ref = result.references[0];
  assert.equal(result.state, "retracted");
  assert.deepEqual(catalogIntegrity(result), {
    state: "retracted",
    reasons: [
      { kind: "publication", message: result.findings[0].message.en },
      { kind: "metric", message: result.findings[1].message.en, excerpt: abstract },
    ],
    links: [{ title: ref.title, url: ref.url, basis: ref.basis.en }],
  });
  const local = checkIntegrity({ ...paper, abstract, doi: null, pmid: null }, cutoff, source);
  assert.equal(local.state, "review");
  assert.deepEqual(catalogIntegrity(local), {
    state: "review",
    reasons: [{ kind: "metric", message: local.findings[0].message.en, excerpt: abstract }],
  });
});

test("notice URLs escape reserved DOI characters and fall back to PMID then source documentation", () => {
  const link = (noticeDoi: string, noticePmid: string) =>
    checkIntegrity(paper, cutoff, index({ ...retraction, noticeDoi, noticePmid })).references[0].url;
  assert.equal(link("10.1000/a/b#c?d", "202"), "https://doi.org/10.1000/a/b%23c%3Fd");
  assert.equal(link("", "202"), "https://pubmed.ncbi.nlm.nih.gov/202/");
  assert.equal(link("", ""), "https://www.crossref.org/documentation/retrieve-metadata/retraction-watch/");
});

test("index validation enforces calendar days, canonical IDs, record uniqueness and known event types", () => {
  for (const good of [
    index(),
    source,
    index(restored, retraction),
    index({ ...retraction, pmid: "", noticeDoi: "", noticePmid: "" }),
  ])
    assert.equal(validPublicationIndex(good), true);
  for (const bad of [
    null,
    undefined,
    {},
    { ...source, checked: "2026-02-29" },
    { ...source, checked: "2026-10-14T00:00:00Z" },
    { ...source, total: 0 },
    { ...source, total: 1.5 },
    { ...index(restored, retraction), total: 1 },
    { ...source, events: null },
    { ...source, events: [null] },
    index(retraction, retraction),
  ])
    assert.equal(validPublicationIndex(bad), false);
  for (const patch of [
    { date: "2026-04-31" },
    { date: "invalid" },
    { record: "0" },
    { record: 1 },
    { type: "__proto__" },
    { type: "unknown" },
    { doi: "", pmid: "" },
    { doi: "https://doi.org/10.1000/original" },
    { doi: "10.1000/MixedCase" },
    { doi: "10.1000/a b" },
    { pmid: "001" },
    { noticePmid: "unavailable" },
    { noticeDoi: "javascript:void(0)" },
    { noticeDoi: null },
  ])
    assert.equal(
      validPublicationIndex({ ...source, events: [{ ...retraction, ...patch }] }),
      false,
      JSON.stringify(patch),
    );
});

test("a full-text note can only explain the same split on the same work and date", () => {
  const quote = "Images were randomly assigned to training and test sets.";
  const candidate = { ...paper, abstract: quote };
  const note = {
    doi: paper.doi,
    checked: cutoff,
    kind: "split" as const,
    quote,
    url: "https://example.org/article",
    note: { zh: "患者互斥。", en: "Patient groups were disjoint." },
  };
  const reviewed = { ...index(), reviews: [note] };
  assert.ok(validPublicationIndex(reviewed));
  const context = checkIntegrity(candidate, cutoff, reviewed);
  assert.equal(context.state, "context");
  assert.equal(context.references[0].url, note.url);
  assert.equal(checkIntegrity(candidate, cutoff, { ...source, reviews: [note] }).state, "retracted");
  for (const patch of [{ doi: "10.1000/other" }, { checked: "2026-12-30" }, { quote: quote.slice(0, -1) }]) {
    assert.equal(
      checkIntegrity(candidate, cutoff, { ...index(), reviews: [{ ...note, ...patch }] }).state,
      "review",
    );
  }
  assert.equal(
    checkIntegrity({ ...candidate, abstract: quote + " We achieved accuracy of 120%." }, cutoff, reviewed)
      .state,
    "review",
  );
  assert.equal(
    validPublicationIndex({ ...index(), reviews: [{ ...note, url: "javascript:void(0)" }] }),
    false,
  );
  assert.equal(validPublicationIndex({ ...index(), checked: { toString: null } }), false);
  assert.equal(checkIntegrity({ ...paper, doi: null, pmid: " 101 " }, cutoff, source).state, "retracted");
});
