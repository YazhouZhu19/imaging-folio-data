// Optional, incremental metadata sidecar. Only public publication and institution
// IDs leave this process. Never infer affiliations from an author's other work.
// https://help.openalex.org/api/filtering/ (100 values per OR filter)
// https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/
import { mkdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";
import { z } from "zod";

const defaultCache = fileURLToPath(new URL("./atlas-enrichment/cache.json", import.meta.url));
// Apply the same redaction on import and cache migration. The cache is public.
const clean = z.string().min(1).max(600).transform(text).pipe(z.string().min(1));
const doi = z.string().regex(/^10\.\d{4,9}\/[\w.()/:;-]{1,200}$/);
const inst = z.string().regex(/^I\d+$/);
const location = z.object({
  institution: clean,
  city: clean,
  country: clean,
  countryCode: z.string().regex(/^[A-Z]{2}$/),
  lat: z.number().min(-90).max(90),
  lon: z.number().min(-180).max(180),
});
const work = z.object({
  doi: doi.or(z.literal("")),
  via: z.enum(["pmcid", "pmid", "arxiv"]).optional(),
  source: z.enum(["OpenAlex", "Crossref"]),
  checked: z.iso.date(),
  credits: z.array(z.tuple([clean, clean]).or(z.tuple([clean, clean, inst]))),
});
const schema = z.object({
  schema: z.literal(1),
  works: z.record(z.string(), work),
  places: z.record(inst, location.nullable()),
});
type Cache = z.infer<typeof schema>;
type Entry = z.infer<typeof work>;
type Credit = Entry["credits"][number];
export type Enrichment = Partial<z.infer<typeof location>> & {
  author: string;
  affiliation: string;
  source: Entry["source"];
  doi: string;
  via?: Entry["via"];
  openAlexId?: string;
};

// v2 stores repeated address strings once. v1 remains readable on incremental
// builds, and both formats pass through the same checks after expansion.
function pack(cache: Cache) {
  const labels = new Map<string, number>();
  const works = Object.fromEntries(
    Object.entries(cache.works).map(([id, entry]) => {
      const credits = entry.credits.map(([author, affiliation, org]) => {
        if (!labels.has(affiliation)) labels.set(affiliation, labels.size);
        const index = labels.get(affiliation)!;
        return org ? [author, index, org] : [author, index];
      });
      return [id, { ...entry, credits }];
    }),
  );
  return { schema: 2, affiliations: [...labels.keys()], works, places: cache.places };
}

function unpack(raw: unknown): Cache {
  if (!raw || typeof raw !== "object" || !("schema" in raw) || raw.schema !== 2) return schema.parse(raw);
  const stored = raw as ReturnType<typeof pack>;
  const labels = z.array(clean).parse(stored.affiliations);
  for (const entry of Object.values(stored.works)) {
    for (const credit of entry.credits) {
      const index = credit[1];
      if (typeof index !== "number" || !Number.isInteger(index) || !labels[index])
        throw Error("Invalid atlas affiliation index");
      credit[1] = labels[index];
    }
  }
  return schema.parse({ ...stored, schema: 1 });
}

async function readCache(path: string): Promise<Cache> {
  try {
    return unpack(JSON.parse(await readFile(path, "utf8")));
  } catch (e) {
    if ((e as NodeJS.ErrnoException).code === "ENOENT") return { schema: 1, works: {}, places: {} };
    throw e; // Never overwrite a corrupt cache.
  }
}

export async function readEnrichment(path = defaultCache): Promise<Map<string, Enrichment[]>> {
  const { works, places } = await readCache(path);
  const result = new Map<string, Enrichment[]>();
  for (const [id, { source, doi, via, credits }] of Object.entries(works)) {
    if (credits.length)
      result.set(
        id,
        credits.map(([author, affiliation, openAlexId]) => ({
          author,
          affiliation,
          source,
          doi,
          ...(via ? { via } : {}),
          ...(openAlexId ? { openAlexId, ...places[openAlexId] } : {}),
        })),
      );
  }
  return result;
}

type Paper = { id: string; doi: string; paperIds: string[] };
type Overview = { records: [number, { id: string; authors: [string, unknown, number[]?][] }][] };
export function missingAddresses(papers: Paper[], overview: Overview, mapped?: ReadonlySet<string>) {
  const known = new Set(
    overview.records.filter(([, r]) => r.authors.some((a) => a[2]?.length)).map(([, r]) => r.id),
  );
  const missing = new Map<string, string>();
  for (const paper of papers) {
    if (mapped ? mapped.has(paper.id) : paper.paperIds.some((id) => known.has(id))) continue;
    const key = (
      /^arxiv:\d{4}\.\d{4,5}$/.test(paper.id) ? "10.48550/arxiv." + paper.id.slice(6) : paper.doi
    ).toLowerCase();
    if (doi.safeParse(key).success) missing.set(paper.id, key);
    else if (/^epmc:(?:PMC:PMC|MED:)\d+$/.test(paper.id)) missing.set(paper.id, "");
  }
  return missing;
}

function text(value: string | undefined) {
  const label = value
    ?.normalize("NFC")
    .replace(/\s+/g, " ")
    .replace(/(?:electronic address|e-?mail|correspondence|https?:\/\/|www\.).*$/i, "")
    // Superscript footnotes can precede the institution. Grouped mailbox
    // names such as {first, second}@host can survive as a truncated fragment.
    .replace(/\$?\^\{[a-z\d, ]{1,8}\}\$?/gi, " ")
    .replace(/\{(\p{L})\}/gu, "$1")
    .replace(/\{[^{}]*(?:\}|$)/g, " ")
    .replace(/\S*[@＠]\S*/g, "")
    .replace(
      /(?:\b(?:t[eé]l(?:[eé]phone)?|phone|mobile|fax|cell)\b[\s.:~-]*\+?|\+)(?:[().\s-]*\d){7,}(?:\s*(?:ext\.?|x)\s*\d+)?/giu,
      " ",
    )
    .replace(/\b\d{9,}\b/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/[;, ]+$/, "");
  return label && !/[<>@]/.test(label) && label.length <= 600 && /\p{L}/u.test(label) ? label : "";
}
type Byline = {
  raw_author_name?: string;
  affiliations?: { raw_affiliation_string?: string; institution_ids?: string[] }[];
  institutions?: { id: string }[];
};
function unique(credits: Credit[]) {
  return [...new Map(credits.map((c) => [JSON.stringify(c), c])).values()];
}
export function openAlexCredits(authors: Byline[]): Credit[] {
  const credits: Credit[] = [];
  for (const a of authors) {
    const name = text(a.raw_author_name).replace(/^([^,]+),\s*([^,]+)$/, "$2 $1");
    if (!name) continue;
    const confirmed = new Set(a.institutions?.map((i) => i.id));
    for (const row of a.affiliations ?? []) {
      const raw = text(row.raw_affiliation_string);
      if (!raw) continue;
      const ids = (row.institution_ids ?? []).filter(
        (id) => confirmed.has(id) && /^https:\/\/openalex\.org\/I\d+$/.test(id),
      );
      if (ids.length) for (const id of ids) credits.push([name, raw, id.split("/").at(-1)!]);
      else credits.push([name, raw]);
    }
  }
  return unique(credits);
}
type CrossrefAuthor = { given?: string; family?: string; affiliation?: { name?: string }[] };
export function crossrefCredits(authors: CrossrefAuthor[]): Credit[] {
  const credits: Credit[] = [];
  for (const a of authors) {
    const name = text([a.given, a.family].filter(Boolean).join(" "));
    if (!name) continue;
    for (const row of a.affiliation ?? []) {
      const raw = text(row.name);
      if (raw) credits.push([name, raw]);
    }
  }
  return unique(credits);
}

function openAlexURL(resource: "works" | "institutions", ids: string[]) {
  const filter = resource === "works" ? "doi" : "openalex",
    select = resource === "works" ? "doi,authorships" : "id,display_name,geo";
  return (
    "https://api.openalex.org/" +
    resource +
    "?filter=" +
    filter +
    ":" +
    ids.join("%7C") +
    "&select=" +
    select +
    "&per_page=100"
  );
}
type PlaceResponse = {
  id: string;
  display_name: string;
  geo?: { country: string; city: string; country_code: string; latitude: number; longitude: number };
};
type OpenWork = { doi?: string; ids?: Record<string, string>; authorships?: Byline[] };
type CrossWork = { DOI?: string; author?: CrossrefAuthor[] };

export async function refreshEnrichment(
  dataDir: string,
  path = defaultCache,
  seconds = 90,
  request = fetch,
  candidates?: Map<string, string>,
) {
  const cache = await readCache(path);
  const missing =
    candidates ??
    missingAddresses(
      JSON.parse(await readFile(join(dataDir, "folio-papers.json"), "utf8")),
      JSON.parse(await readFile(join(dataDir, "paper-overview.json"), "utf8")),
    );
  const checked = new Date().toISOString().slice(0, 10);
  const deadline = Date.now() + Math.min(300, Math.max(0, seconds)) * 1000;
  const failed = new Set<string>();
  let calls = 0,
    next = 0;
  async function batches<T>(
    keys: string[],
    size: number,
    origin: "OpenAlex" | "Crossref",
    load: (keys: string[]) => string,
    accept: (keys: string[], payload: T) => void,
  ) {
    for (let i = 0; i < keys.length; i += size) {
      if (failed.has(origin) || Math.max(next, Date.now()) + 1000 > deadline) break;
      const batch = keys.slice(i, i + size);
      if (next > Date.now()) await sleep(next - Date.now());
      try {
        calls++;
        next = Date.now() + (origin === "OpenAlex" ? 500 : 1100);
        const res = await request(load(batch), {
          headers: {
            "User-Agent": "ImagingFolio-ResearchAtlas/1.0 (https://yazhouzhu19.github.io/research-monitor/)",
          },
          signal: AbortSignal.timeout(Math.max(1, Math.min(15000, deadline - Date.now()))),
          redirect: "error",
          credentials: "omit",
        });
        if (!res.ok) {
          await res.body?.cancel();
          throw Error("HTTP " + res.status);
        }
        accept(batch, await res.json());
        if (res.headers.get("x-ratelimit-remaining") === "0") failed.add(origin);
      } catch (error) {
        console.warn(
          "Atlas enrichment stopped for " + origin + "; retaining cached entries.",
          error instanceof Error ? error.message : "Request failed",
        );
        failed.add(origin);
      }
    }
  }
  const pending = [...missing].filter(([id, key]) => {
    const old = cache.works[id];
    return (
      !old ||
      (!old.via && old.doi !== key) ||
      (!old.credits.length && Date.parse(checked) - Date.parse(old.checked) >= 7 * 86400000)
    );
  });
  const identifiers = [...new Set(pending.map(([, key]) => key).filter(Boolean))];
  console.log("Atlas candidates", missing.size, "pending DOI lookups", identifiers.length);
  await batches(
    identifiers,
    90,
    "OpenAlex",
    (keys) => openAlexURL("works", keys),
    (keys, { results }: { results: OpenWork[] }) => {
      const lookup = new Map(
        results.map((row) => [row.doi?.replace(/^https:\/\/doi\.org\//, "").toLowerCase(), row]),
      );
      for (const [id, key] of pending) {
        if (!keys.includes(key)) continue;
        const credits = openAlexCredits(lookup.get(key)?.authorships ?? []);
        cache.works[id] = { source: "OpenAlex", checked, doi: key, credits };
      }
    },
  );
  // Some preprints have been merged with the journal record in OpenAlex.
  // Accept an alternate DOI only with a matching public ID on the work itself.
  const secondary = [
    ["pmcid", "epmc:PMC:PMC", "https://www.ncbi.nlm.nih.gov/pmc/articles/"],
    ["pmid", "epmc:MED:", "https://pubmed.ncbi.nlm.nih.gov/"],
    ["arxiv", "arxiv:", "https://arxiv.org/abs/"],
  ] as const;
  for (const [via, prefix, url] of secondary) {
    const ids = [...missing.keys()]
      .filter((id) => {
        if (!id.startsWith(prefix) || !/^\d+(?:\.\d+)?$/.test(id.slice(prefix.length))) return false;
        const old = cache.works[id];
        return (
          !old?.credits.length &&
          (old?.via !== via || Date.parse(checked) - Date.parse(old.checked) >= 7 * 86400000)
        );
      })
      .map((id) => id.slice(prefix.length));
    await batches(
      ids,
      90,
      "OpenAlex",
      (keys) =>
        "https://api.openalex.org/works?filter=" +
        via +
        ":" +
        keys.map((k) => (via === "pmcid" ? "PMC" + k : k)).join("%7C") +
        "&select=ids,doi,authorships&per_page=100",
      (keys, { results }: { results: OpenWork[] }) => {
        for (const key of keys) {
          const id = prefix + key;
          const candidates = results.filter((row) => row.ids?.[via] === url + key);
          const row = candidates.length === 1 ? candidates[0] : undefined;
          const linked = row?.doi?.replace(/^https:\/\/doi\.org\//, "").toLowerCase();
          const credits = openAlexCredits(row?.authorships ?? []);
          cache.works[id] = {
            source: "OpenAlex",
            via,
            checked,
            doi: doi.safeParse(linked).success ? linked! : "",
            credits,
          };
        }
      },
    );
  }
  const fallback = identifiers.filter(
    (key) =>
      !key.startsWith("10.48550/") &&
      pending.some(([id, k]) => key === k && !cache.works[id]?.credits.length),
  );
  await batches(
    fallback,
    50,
    "Crossref",
    (keys) =>
      "https://api.crossref.org/works?filter=" +
      keys.map((key) => "doi:" + key).join(",") +
      "&select=DOI,author&rows=50",
    (keys, { message }: { message: { items: CrossWork[] } }) => {
      const lookup = new Map(message.items.map((row) => [row.DOI?.toLowerCase(), row]));
      for (const [id, key] of pending) {
        if (!keys.includes(key)) continue;
        const credits = crossrefCredits(lookup.get(key)?.author ?? []);
        if (credits.length) cache.works[id] = { source: "Crossref", checked, doi: key, credits };
      }
    },
  );
  const places = new Set<string>();
  for (const entry of Object.values(cache.works))
    for (const [, , id] of entry.credits) if (id && !Object.hasOwn(cache.places, id)) places.add(id);
  console.log(
    "Atlas metadata hits",
    Object.values(cache.works).filter((e) => e.credits.length).length,
    "new institution IDs",
    places.size,
  );
  await batches(
    [...places],
    100,
    "OpenAlex",
    (ids) => openAlexURL("institutions", ids),
    (ids, { results }: { results: PlaceResponse[] }) => {
      for (const row of results) {
        const id = row.id.replace(/^https:\/\/openalex\.org\//, "");
        if (!ids.includes(id)) continue;
        const geo = row.geo;
        const match = location.safeParse({
          institution: text(row.display_name),
          city: text(geo?.city),
          country: text(geo?.country),
          countryCode: geo?.country_code,
          lat: geo?.latitude,
          lon: geo?.longitude,
        });
        cache.places[id] = match.success ? match.data : null;
      }
    },
  );
  const temp = path + "." + process.pid + ".tmp";
  await mkdir(dirname(path), { recursive: true });
  try {
    await writeFile(temp, JSON.stringify(pack(schema.parse(cache))) + "\n");
    await rename(temp, path);
  } finally {
    await rm(temp, { force: true });
  }
  console.log(
    "Atlas enrichment requests",
    calls,
    "entries with location",
    Object.values(cache.works).filter((e) => e.credits.some((c) => c[2] && cache.places[c[2]])).length,
  );
}
if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  await refreshEnrichment(
    process.argv[2] ?? "dist/data",
    process.argv[3],
    /^\d+$/.test(process.env.ATLAS_ENRICH_SECONDS ?? "") ? Number(process.env.ATLAS_ENRICH_SECONDS) : 90,
  );
}
