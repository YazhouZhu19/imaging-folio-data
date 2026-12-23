import { createHash } from "node:crypto";
import { z } from "zod";
import {
  checkIntegrity,
  publicationIdentity,
  validPublicationIndex,
  type PublicationIndex,
} from "../lib/integrity";

const id = z.string().min(1).max(2048);
const count = z.number().int().nonnegative();
const day = z.iso.date();
const pmid = z.string().regex(/^[1-9]\d*$/);
const doi = z.string().regex(/^10\.\d{4,9}\/[^\s]+$/);
const panel = z.object({ id, label: id, source: z.string() });
const reason = z.enum([
  "retracted",
  "withdrawn-duplicate",
  "high-risk",
  "empty-repository",
  "no-implementation",
]);
const slug = z
  .string()
  .regex(/^[a-z0-9][a-z0-9-]{0,38}\/[a-z0-9_.-]{1,100}$/)
  .refine((s) => ![".", ".."].includes(s.split("/")[1]));
export const emptyProof = z
  .object({
    name: slug,
    canonical: slug,
    nodeId: id,
    createdAt: z.iso.datetime({ offset: true }),
    stamp: z.iso.datetime({ offset: true }),
    sig: z.string().regex(/^[a-f0-9]{16}$/),
    status: z.literal("empty"),
    isEmpty: z.literal(true),
    head: z.null(),
    defaultBranch: z.null(),
    release: z.literal(false),
    branches: z.literal(0),
    tags: z.literal(0),
    releases: z.literal(0),
  })
  .strict();
const category = z.enum(["image", "reference", "repro", "publication"]);
const flag = z.object({ family: category, points: count.max(45), detail: id, url: z.string().max(4096) });
// Individually adjudicated case records only. Never infer incompatible dates
// from similarity alone or count the same conflict twice toward the score.
const panelConflict = z
  .object({
    firstLabel: id,
    secondLabel: id,
    finding: id,
    source: z.string().refine((s) => !!link(s)),
    matches: z
      .array(
        z.object({ left: id, right: id, correlation: z.number().min(0.995).max(1), inliers: count.min(100) }),
      )
      .min(3),
  })
  .strict()
  .refine(
    (r) =>
      r.firstLabel !== r.secondLabel &&
      new Set(r.matches.map((m) => m.left)).size === r.matches.length &&
      new Set(r.matches.map((m) => m.right)).size === r.matches.length,
  );
function reviewedImages(flags: z.infer<typeof flag>[]) {
  return (
    flags.length === 2 &&
    flags.every((f) => f.family === "image" && f.points === 0 && link(f.url)) &&
    flags[0].url !== flags[1].url
  );
}
const exclusion = z.object({
  sourceSha: z
    .string()
    .regex(/^[a-f0-9]{64}$/)
    .optional(),
  emptyProof: emptyProof.optional(),
  reviewSha: z
    .string()
    .regex(/^[a-f0-9]{64}$/)
    .optional(),
  panelConflict: panelConflict.optional(),
  id,
  kind: z.enum(["paper", "github"]),
  date: day,
  title: z.string().max(1024).optional(),
  reason,
  doi: doi.or(z.literal("")),
  pmid: pmid.or(z.literal("")),
  score: count.max(100),
  fingerprint: z
    .string()
    .regex(/^[0-9a-f]{64}$/)
    .optional(),
  evidence: z.array(flag).min(1),
});
export const ledgerSchema = z.array(
  exclusion.refine(
    (d) =>
      d.reason === "no-implementation" || d.sourceSha
        ? d.reason === "no-implementation" &&
          !!d.sourceSha &&
          d.kind === "github" &&
          d.id.startsWith("github:") &&
          !d.emptyProof &&
          !d.reviewSha &&
          !d.panelConflict &&
          !!d.fingerprint &&
          !d.doi &&
          !d.pmid &&
          d.score === 0 &&
          d.evidence.length === 2 &&
          d.evidence[0].url !== d.evidence[1].url &&
          d.evidence.every(
            (f) => f.family === "repro" && f.points === 0 && f.url.startsWith("https://github.com/"),
          )
        : d.reason === "empty-repository"
          ? !!d.emptyProof &&
            !d.reviewSha &&
            !d.panelConflict &&
            d.id === "github:" + d.emptyProof.name &&
            d.kind === "github" &&
            !!d.fingerprint &&
            !d.doi &&
            !d.pmid &&
            d.score === 0 &&
            d.evidence.length === 1 &&
            d.evidence[0].family === "repro" &&
            d.evidence[0].points === 0 &&
            d.evidence[0].url === "https://github.com/" + d.emptyProof.canonical &&
            d.date === d.emptyProof.stamp.slice(0, 10)
          : d.emptyProof
            ? false
            : d.reviewSha
              ? d.reason === "high-risk" &&
                !!d.fingerprint &&
                !d.panelConflict &&
                d.score === 0 &&
                d.evidence.length === 2 &&
                d.evidence[0].url !== d.evidence[1].url &&
                d.evidence.every((f) => f.points === 0 && f.family !== "publication" && !!link(f.url))
              : d.reason === "high-risk"
                ? !!d.fingerprint &&
                  (d.panelConflict
                    ? d.kind === "paper" && !!d.doi && d.score === 0 && reviewedImages(d.evidence)
                    : d.score === combine(d.evidence).score && combine(d.evidence).remove)
                : d.kind === "paper" &&
                  !!(d.doi || d.pmid) &&
                  d.score === 0 &&
                  d.evidence.every((f) => f.family === "publication" && f.points === 0 && link(f.url)),
    "Invalid source for exclusion",
  ),
);
export type Exclusion = z.infer<typeof exclusion>;
type Flag = z.infer<typeof flag>;
const refs = z
  .object({
    id,
    checked: day,
    doi: z.string(),
    pmid: z.string(),
    readmeHash: z.string().optional(),
    sampled: count,
    verified: count,
    mismatches: count,
    conflicts: count,
    unresolved: count,
    evidence: z.array(
      z.object({
        kind: id,
        asserted: z.string(),
        title: z.string(),
        doi: z.string(),
        alternativeDoi: z.string(),
        matchedTitle: z.string(),
        alternativeTitle: z.string().optional(),
        url: z.string(),
        eprint: z.string().optional(),
        titleSimilarity: z.number().nullable(),
        authorMatch: z.boolean().nullable(),
        claimedAuthor: z.string().optional(),
        registeredAuthors: z.string().optional(),
      }),
    ),
  })
  .refine(
    (r) => r.verified + r.mismatches + r.conflicts + r.unresolved === r.sampled,
    "Invalid citation counts",
  );
const images = z.object({
  records: z.array(z.object({ id, checked: day, figures: count })),
  matches: z.array(
    z.object({
      left: panel,
      right: panel,
      method: z.enum(["exact", "near", "region"]),
      leftBox: z.array(z.number()).length(4).optional(),
      rightBox: z.array(z.number()).length(4).optional(),
      similarity: z.number().min(0).max(1),
    }),
  ),
});
export const evidenceSchema = z.object({
  pubmed: z.object({
    checked: day,
    examined: count,
    events: z.array(z.object({ pmid, doi: doi.or(z.literal("")), noticePmid: pmid.or(z.literal("")) })),
  }),
  references: z.object({ records: z.array(refs) }),
  images,
  localImages: images.optional(),
  repro: z.object({
    summary: z.record(z.string(), count),
    findings: z.array(
      z.object({
        id,
        kind: z.enum(["paper", "github"]),
        rule: id,
        severity: z.enum(["info", "review", "strong"]),
        evidence: id,
        source: z.string(),
      }),
    ),
  }),
});
export type Evidence = z.infer<typeof evidenceSchema>;
type Row = {
  abstract?: string;
  originalAbstract?: string | null;
  summary?: string | null;
  readmeExcerpt?: string;
  version?: string | number | null;
  pushedAt?: string | null;
  id: string;
  title: string;
  doi?: string | null;
  pmid?: string | null;
  kind?: "github" | "news";
};
export function fingerprint(row: Row) {
  return createHash("sha256")
    .update(
      JSON.stringify([
        row.title,
        row.version,
        row.originalAbstract,
        row.abstract,
        row.summary,
        row.readmeExcerpt,
        row.pushedAt,
        row.doi,
        row.pmid,
      ]),
    )
    .digest("hex");
}
const digest = z.string().regex(/^[0-9a-f]{64}$/);
const sourceLink = z.string().refine((s) => !!link(s));
const caseSchema = z
  .object({
    id,
    fingerprint: digest,
    triggers: digest,
    reviewed: day,
    outcome: z.enum(["retained", "review", "removed"]),
    summary: id,
    fullText: id,
    figures: id,
    citations: id,
    code: id,
    reproduction: id,
    links: z.array(z.object({ label: id, url: sourceLink })).min(1),
    assets: count,
    calculations: count,
    referenceCount: count,
    resolved: count,
    fullTextAvailable: z.boolean(),
    revision: z
      .string()
      .regex(/^[a-f0-9]{40}$/)
      .optional(),
    grounds: z.array(flag).default([]),
    panelConflict: panelConflict.optional(),
  })
  .strict()
  .refine(
    (r) =>
      r.resolved <= r.referenceCount &&
      (r.panelConflict
        ? r.id.startsWith("doi:") &&
          r.outcome === "removed" &&
          r.assets >= 2 &&
          r.fullTextAvailable &&
          reviewedImages(r.grounds)
        : r.outcome === "removed"
          ? combine(r.grounds).remove && r.grounds.every((f) => f.family !== "publication" && link(f.url))
          : r.grounds.length === 0) &&
      (!r.id.startsWith("github:") ||
        (!!r.revision && r.links.some((l) => l.url.includes("/" + r.revision + "/")))),
    "Invalid review evidence or missing revision",
  );
export const caseList = z
  .array(caseSchema)
  .refine((rows) => new Set(rows.map((r) => r.id)).size === rows.length, "Duplicate review");
export type DeepCase = z.infer<typeof caseSchema>;
export function triggerDigest(flags: Flag[]) {
  return createHash("sha256")
    .update(JSON.stringify(flags.map((f) => JSON.stringify([f.family, f.detail, f.url, f.points])).sort()))
    .digest("hex");
}
type Entry = { score: number; remove: boolean; evidence: Flag[]; identityChanged?: boolean };
export function combine(flags: Flag[]): Entry {
  const strongest = new Map<string, Flag>();
  for (const f of flags) if ((strongest.get(f.family)?.points ?? -1) < f.points) strongest.set(f.family, f);
  const evidence = [...strongest.values()];
  const score = Math.min(
    100,
    evidence.reduce((n, f) => n + f.points, 0),
  );
  // A stack of related numerical indicators can never constitute two independent checks.
  return { score, remove: score >= 80 && evidence.filter((f) => f.points >= 35).length >= 2, evidence };
}
function link(raw: string) {
  try {
    const url = new URL(raw);
    if (url.protocol === "https:" && !url.username && !url.password && raw.length <= 4096) return raw;
  } catch {}
  return "";
}
function fresh(date: string, asOf: string) {
  if (date > asOf) throw Error("Future integrity evidence");
  return Date.parse(asOf) - Date.parse(date) <= 90 * 86400000;
}
function assertedReferences(row: z.infer<typeof refs>) {
  const claimed = new Set<string>();
  let verified = 0;
  for (const e of row.evidence) {
    const pair = [e.doi, e.alternativeDoi].map((v) => v.toLowerCase());
    if (
      e.kind !== "conflict" ||
      !["publisher", "explicit"].includes(e.asserted) ||
      e.titleSimilarity === null ||
      e.titleSimilarity >= 0.35 ||
      e.authorMatch !== false ||
      !e.title ||
      !e.matchedTitle ||
      !e.alternativeTitle ||
      pair[0] === pair[1] ||
      pair.some((k) => claimed.has(k) || !doi.safeParse(k).success)
    )
      continue;
    verified++;
    pair.forEach((k) => claimed.add(k));
  }
  return Math.min(row.conflicts, verified);
}
function imageFlags(input: Evidence["images"], asOf: string, add: (id: string, flag: Flag) => void) {
  const days = new Map(input.records.map((r) => [r.id, r.checked]));
  // Publishers supply the same numbered figure as a thumbnail and as
  // a full image. Preserve within-image crop evidence, never count the
  // two renditions as distinct panels or independent figure pairs.
  const canonical = (p: z.infer<typeof panel>) =>
    /^https:\/\/pmc\.ncbi\.nlm\.nih\.gov\/articles\/PMC\d+\/$/.test(p.source)
      ? p.label.replace(/_(?:lr|small)(?=\.(?:webp|png|jpe?g)$)/i, "")
      : p.label;
  const matches = input.matches.filter(
    ({ left, right }) =>
      left.id !== right.id ||
      left.source !== right.source ||
      left.label === right.label ||
      canonical(left) !== canonical(right),
  );
  const groups = new Map<string, Set<string>[]>();
  // Connected pairs originating from one base figure carry only one vote.
  for (const { left, right, method, similarity } of matches) {
    if (left.id !== right.id || left.label === right.label || method === "region" || similarity < 0.995)
      continue;
    const current = groups.get(left.id) ?? [];
    const cluster = new Set([canonical(left), canonical(right)]);
    const others = current.filter((g) => {
      if (!g.has(canonical(left)) && !g.has(canonical(right))) return true;
      for (const v of g) cluster.add(v);
      return false;
    });
    groups.set(left.id, [...others, cluster]);
  }
  for (const { left, right, method, similarity, leftBox, rightBox } of matches) {
    // Shared images, panels in a single figure, and crops alone cannot identify the source of reuse.
    for (const p of left.id === right.id ? [left] : [left, right]) {
      const date = days.get(p.id);
      if (!date) continue;
      const other = p === left ? right : left;
      const box = (b?: number[]) =>
        b ? " [" + b.map((x) => Math.round(x * 100) + "%").join(", ") + "]" : "";
      const location =
        method === "region" && leftBox && rightBox
          ? " Relative bounds (left, top, right, bottom)" +
            box(p === left ? leftBox : rightBox) +
            " /" +
            box(p === left ? rightBox : leftBox) +
            "."
          : "";
      const repeated =
        left.id === right.id &&
        left.label !== right.label &&
        method !== "region" &&
        similarity >= 0.995 &&
        (groups.get(p.id)?.length ?? 0) >= 2 &&
        fresh(date, asOf);
      add(p.id, {
        family: "image",
        points: repeated ? 35 : 10,
        detail:
          (repeated ? "Multiple distinct figure pairs. " : "") +
          `Figure match (${method}, similarity ${similarity}) · ${p.label} / ${other.label}${other.id === p.id ? "" : " in " + other.id}.${location} Check attribution and shared controls.`.slice(
            0,
            800,
          ),
        url: link(p.source),
      });
    }
  }
}
export function decide(
  papers: readonly Row[],
  signals: readonly Row[],
  index: PublicationIndex,
  input: Evidence,
  old: Exclusion[],
  asOf: string,
  cases: DeepCase[] = [],
) {
  if (
    !validPublicationIndex(index) ||
    !day.safeParse(asOf).success ||
    index.checked > asOf ||
    input.pubmed.checked > asOf
  )
    throw Error("Invalid publication evidence or date");
  const items = new Map<string, Row>();
  for (const row of [...papers, ...signals]) {
    if (row.kind === "news") continue;
    if (items.has(row.id)) throw Error("Ambiguous record identity");
    items.set(row.id, row);
  }
  const ledger = new Map(old.map((d) => [d.id, d]));
  if (ledger.size !== old.length || old.some((d) => d.date > asOf) || !ledgerSchema.safeParse(old).success)
    throw Error("Invalid exclusion ledger");
  const flags = new Map<string, Flag[]>();
  const add = (id: string, f: Flag) => {
    if (items.has(id)) {
      const list = flags.get(id) ?? [];
      list.push(f);
      flags.set(id, list);
    }
  };
  const coverage = new Map<string, { figures?: number; sampled?: number; verified?: number }>();
  for (const source of [input.images, input.localImages]) {
    if (!source) continue;
    for (const r of source.records) {
      fresh(r.checked, asOf);
      if (items.has(r.id))
        coverage.set(r.id, {
          ...coverage.get(r.id),
          figures: (coverage.get(r.id)?.figures ?? 0) + r.figures,
        });
    }
    imageFlags(source, asOf, add);
  }
  for (const r of input.references.records) {
    const item = items.get(r.id);
    if (!item) continue;
    if (
      item.kind === "github" &&
      (!r.readmeHash ||
        createHash("sha256")
          .update(item.readmeExcerpt ?? "")
          .digest("hex") !== r.readmeHash)
    )
      continue;
    const { originalDoi, originalPmid } = publicationIdentity(item);
    if (
      !item.kind &&
      ((!originalDoi && !originalPmid) ||
        (r.doi && r.doi !== originalDoi) ||
        (r.pmid && r.pmid !== originalPmid) ||
        (!r.pmid && !r.doi))
    )
      continue;
    const current = fresh(r.checked, asOf);
    coverage.set(r.id, { ...coverage.get(r.id), sampled: r.sampled, verified: r.verified });
    if (!r.mismatches && !r.conflicts) continue;
    const verified = assertedReferences(r);
    const example =
      r.evidence.find((e) => e.kind === "conflict") ??
      r.evidence.find((e) =>
        ["author", "metadata", "shared-identifier", "arxiv-identifier"].includes(e.kind),
      );
    if (!example) continue;
    add(r.id, {
      family: "reference",
      points: verified >= 2 && current ? 45 : 15,
      detail:
        example.kind === "arxiv-identifier"
          ? `The README cites DOI ${example.doi} but lists arXiv:${example.eprint} as its eprint. Check both identifiers.`
          : example.kind === "author"
            ? `Check the author list for “${example.title.slice(0, 160)}” (${example.doi}). Bibliography and registry bylines differ${example.claimedAuthor && example.registeredAuthors ? " (" + example.claimedAuthor.slice(0, 100) + " / " + example.registeredAuthors.slice(0, 140) + ")" : ""}. Check for group authorship or incomplete indexing.`
            : `${r.conflicts + r.mismatches} citation discrepancies among ${r.sampled} checked. Compare “${example.title.slice(0, 160)}” with “${example.matchedTitle.slice(0, 160)}”.`,
      url: link(example.url),
    });
  }
  for (const f of input.repro.findings) {
    if ((items.get(f.id)?.kind ?? "paper") !== f.kind) continue;
    add(f.id, {
      family: "repro",
      points: f.severity === "strong" && f.rule === "repro_fraction" ? 45 : f.severity === "info" ? 0 : 15,
      detail: f.evidence,
      url: link(f.source),
    });
  }
  const deep = new Map(cases.map((r) => [r.id, r]));
  if (cases.some((r) => r.reviewed > asOf)) throw Error("Review is dated in the future");
  const outcomes = new Map<string, DeepCase["outcome"] | "changed">();
  const removed: Exclusion[] = [];
  const reviews = new Map<string, Entry>();
  const pubmed = new Map(input.pubmed.events.map((e) => [e.pmid, e]));
  const prior = old.filter((e) => e.reason !== "high-risk" && e.kind === "paper");
  if (pubmed.size !== input.pubmed.events.length) throw Error("Duplicate PubMed ID");
  for (const row of items.values()) {
    const { originalDoi: doi, originalPmid: pmid } = publicationIdentity(row);
    const kind = row.kind === "github" ? "github" : "paper";
    const direct = ledger.get(row.id);
    const byOriginal = (e: { doi: string; pmid: string }) =>
      Boolean((doi && e.doi === doi) || (pmid && e.pmid === pmid));
    const published = kind === "paper" && (doi || pmid);
    const saved =
      direct?.reason === "high-risk"
        ? direct.fingerprint === fingerprint(row)
          ? direct
          : undefined
        : published
          ? prior.find(byOriginal)
          : undefined;
    const nlmHits = published ? input.pubmed.events.filter(byOriginal) : [];
    const nlm = nlmHits[0];
    const matches = published ? index.events.filter((e) => e.date <= index.checked && byOriginal(e)) : [];
    const rw = matches.length ? checkIntegrity({ ...row, title: "", abstract: "" }, asOf, index) : undefined;
    const reinstated =
      matches.some((e) => e.type === "reinstatement" && e.date <= index.checked) && rw?.state !== "retracted";
    const conflict = !!(
      nlmHits.length > 1 ||
      (nlm?.pmid && pmid && nlm.pmid !== pmid) ||
      (nlm?.doi && doi && nlm.doi !== doi) ||
      matches.some((e) => (e.doi && doi && e.doi !== doi) || (e.pmid && pmid && e.pmid !== pmid)) ||
      (saved &&
        ((saved.doi && doi && saved.doi !== doi) ||
          (saved.pmid && pmid && saved.pmid !== pmid) ||
          saved.kind !== kind))
    );
    const found = rw?.state === "retracted" || !!nlm;
    if (conflict || (found && reinstated)) {
      add(row.id, {
        family: "publication",
        points: 0,
        detail: "Conflicting identifiers or publication status. Verify the current edition.",
        url: nlm ? "https://pubmed.ncbi.nlm.nih.gov/" + nlm.pmid + "/" : "",
      });
    }
    const review = deep.get(row.id);
    if (review) {
      const same = fingerprint(row) === review.fingerprint;
      const current =
        same &&
        rw?.state !== "review" &&
        !found &&
        !conflict &&
        review.triggers === triggerDigest(flags.get(row.id) ?? []);
      outcomes.set(row.id, current ? review.outcome : "changed");
      // Only the exact source version can inherit an evidence-based exclusion.
      // Retention never suppresses new findings or publication actions.
      if (same && review.outcome === "removed") for (const f of review.grounds) add(row.id, f);
    }
    const decision = combine(flags.get(row.id) ?? []);
    let deletion: Exclusion | undefined;
    if (!conflict && found && !reinstated) {
      deletion = {
        id: row.id,
        kind,
        doi,
        pmid,
        date: asOf,
        reason: nlm && /^withdrawn as duplicate:/i.test(row.title) ? "withdrawn-duplicate" : "retracted",
        score: 0,
        evidence: [
          ...(nlm
            ? [
                {
                  family: "publication" as const,
                  points: 0,
                  detail: "PubMed · Retracted Publication",
                  url: "https://pubmed.ncbi.nlm.nih.gov/" + (nlm.noticePmid || nlm.pmid) + "/",
                },
              ]
            : []),
          ...(rw?.state === "retracted"
            ? rw.references
                .filter((r) => matches.some((e) => e.type === "retraction" && r.id === "rw:" + e.record))
                .map((r) => ({
                  family: "publication" as const,
                  points: 0,
                  detail: r.title,
                  url: link(r.url),
                }))
            : []),
        ],
      };
    } else if (
      !conflict &&
      review?.panelConflict &&
      kind === "paper" &&
      doi &&
      row.id === "doi:" + doi &&
      review.fingerprint === fingerprint(row)
    ) {
      deletion = {
        id: row.id,
        kind,
        doi,
        pmid,
        date: asOf,
        reason: "high-risk",
        fingerprint: review.fingerprint,
        score: 0,
        evidence: review.grounds,
        panelConflict: review.panelConflict,
      };
    } else if (!conflict && decision.remove)
      deletion = {
        id: row.id,
        kind,
        doi,
        pmid,
        date: asOf,
        reason: "high-risk",
        fingerprint: fingerprint(row),
        score: decision.score,
        evidence: decision.evidence,
      };
    else if (!conflict && saved && (saved.reason === "high-risk" || !reinstated)) deletion = saved;
    if (deletion) {
      if (saved?.reason === deletion.reason) deletion = saved;
      if (deletion.id !== row.id) deletion = { ...deletion, id: row.id };
      deletion = { ...deletion, title: row.title.slice(0, 1024) };
      ledger.set(row.id, deletion);
      removed.push(deletion);
      coverage.delete(row.id);
    } else {
      if (direct) ledger.delete(row.id);
      if (reinstated && !found && !conflict)
        for (const d of prior.filter(byOriginal)) {
          if ((!d.doi || !doi || d.doi === doi) && (!d.pmid || !pmid || d.pmid === pmid)) ledger.delete(d.id);
        }
      if (decision.evidence.length) reviews.set(row.id, { ...decision, evidence: flags.get(row.id)! });
    }
  }
  for (const item of ledger.values()) if (deep.has(item.id)) outcomes.set(item.id, "removed");
  return { removed, ledger: ledgerSchema.parse([...ledger.values()]), reviews, coverage, deep, outcomes };
}
