import { key, type Place, type Entry, type gazetteer } from "./atlas-places";
import type { FolioPaper } from "../lib/folio-adapter";

type Work = Pick<FolioPaper, "id" | "paperIds" | "title" | "url" | "date" | "source" | "directions">;
export type Byline = {
  id: string;
  authors: {
    name: string;
    affiliations: string[];
    displayName?: string;
    orcid?: string | null;
    located?: { name: string; place: Entry }[];
  }[];
};
export type InferenceAudit = {
  paper: string;
  institution: string;
  city: string;
  country: string;
  supportingPapers: string[];
};
type Group = { institution: number; authors: string[]; inferred?: true };
type Affiliation = { name: string; place: Entry };
type Geocoder = ReturnType<typeof gazetteer>;

function organization(parts: string[]) {
  // Keep a named parent over a department. A single address contributes at most
  // one affiliation so children and parents do not inflate the collaboration graph.
  let best = "",
    score = 0;
  for (const [i, part] of parts.entries()) {
    let s = part
      .replace(/\s+Ringgold standard institution.*$/i, "")
      .replace(/\s+[A-Z]\d{2} [A-Z]{2}\d{2}$/, "")
      .replace(
        /^(?:(?:respiratory|cardiology|radiology|biostatistics) department |obstetrics and gynecology |gynecology and reproductive sciences |president of (?:the )?)/i,
        "",
      )
      .replace(/\s+\d+ .{1,45}\b(?:Ave|Avenue|Street|Rd|Road|Drive)\.?$/i, "")
      .replace(/^(?:from\s+)?the\s+/i, "")
      .replace(/^(?:[a-z]|location)\s+(?=[A-Z])/, "")
      .replace(/(?: and)? department of .+$/i, "")
      .replace(/(hospital|medical cent(?:er|re)) (?:of|and)$/i, "$1")
      .trim();
    if (
      /^(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:th|st|nd|rd)) affiliated hospital$/i.test(
        s,
      )
    ) {
      const parent = parts[i + 1];
      if (!parent || !/\b(?:university|college)\b/i.test(parent)) continue;
      s += " of " + parent.replace(/^the /i, "");
    }
    if (
      /^(?:GmbH|Imaging|Corp|Hospital|Cardiac Imaging|Graduate School of Medicine|Fondazione|research|research and development|technology|radiological technology|IRCCS"?|medical imaging|(?:eye|faculty|rehabilitation|cardiology) (?:hospital|clinic)|AI center|cancer center|research center|medical school|research institute|health sciences|medical sciences)$/i.test(
        s,
      )
    )
      continue;
    if (
      (s.length < 4 && !["KCL", "VIT"].includes(s)) ||
      s.length > 135 ||
      /[@<>:;]|\d{5}|^(?:Piazza |Partnership Between )|https?|\b(?:av|boulevard|drive|suite|rue|platz|p\.?\s*o\.? box|fax|email|address)\b|platz \d+|^\d+-\d+|\b(?:street|road|avenue)\s*(?:No\.? )?\d*$|\d+ .*(?:street|road|avenue)/i.test(
        s,
      )
    )
      continue;
    if (
      /^(?:(?:from |and )?(?:department|division|unit|service|centre|center|faculty|school|laboratory|section|dept)s? (?:of|for|de|at) |(?:from )?the department|(?:and |of |a joint |corporate member |affiliated with |a partnership |an institute of )|\d+\s)/i.test(
        s,
      )
    )
      continue;
    if (
      /^(?:university |general |affiliated |teaching |medical school )?(?:hospital|medical cent(?:er|re)|clinic|school of medicine|college of medicine|university|health science cent(?:er|re))$/i.test(
        s,
      )
    )
      continue;
    let priority = 0;
    if (
      /\b(?:hospital\w*|hôpital|clinic|klinikum|ospedale|IRCCS|medical cent(?:er|re)|cancer cent(?:er|re)|NHS|policlinico)\b/i.test(
        s,
      )
    )
      priority = 4;
    else if (/\buniversi\S*|Üniversitesi/i.test(s)) priority = 3;
    else if (
      /\b(?:VIT|UPES|Society of|NovinoAI|Hochschule|Universitesi|Erasmus MC|UMC Utrecht|Radboudumc|Egyetem|KCL|AIIMS|Fondazione|AbbVie|Biospective|Vidyapith|Polytechnic|Clario|Montefiore-Einstein|MedTech|Eli Lilly|Vidyapeetham|KU Leuven|Weill Cornell Medicine|Penn Medicine|Healthineers|GmbH|Politecnic\w*|Centro|Ecole|École|Bundesanstalt|Corp|Kaiser Permanente|NVIDIA|Icometrix|institut\S*|college|academy|medical school|school of medicine|healthcare|foundation|hospices|health|health system|inserm|CNRS|technologies|co\.|ltd)\b/i.test(
        s,
      )
    )
      priority = 2;
    else if (
      /\b(?:lab(?:orator(?:y|ies))?|cent(?:er|re)|research|medical|technology|AI|sciences|health sciences|biotech|imaging)\b/i.test(
        s,
      )
    )
      priority = 1;
    if (/\b(?:of|the|and|in|at|for|de)\s*$/i.test(s)) continue;
    if (priority >= score && priority > 0) {
      best = s;
      score = priority;
    }
  }
  return best;
}

function addressParts(raw: string): string[][] {
  // Remove trailing lists of initials attached to a single address.
  raw = raw.replace(/(?:;\s*\([\p{Lu}., -]+\)\s*)+;?\s*$/u, "");
  // A few providers repeat the entire byline's address list on one or all
  // authors. Do not assign those affiliations by guessing whose initials match.
  const byline = raw.match(/\(\s*[A-Z]\.?[-. ]?[A-Z]\./g)?.length ?? 0;
  if ((byline && raw.includes(";")) || byline > 1 || raw.length > 650) return [];
  const entries: string[][] = [];
  for (const entry of raw.split(/\s*;\s*/)) {
    const parts = entry
      .replace(/Hong Kong,\s*SAR/gi, "Hong Kong SAR")
      .replace(
        /(?:electronic address|e-?mail|phone\s*:|\+\d{1,4}[- \d]{5,}|tel(?:ephone)?\s*:|fax\s*:|https?:|\S+@).*$/i,
        "",
      )
      .replace(/\([^()]*\)/g, " ")
      .replace(/(?:,?\s+)\b(?:[a-z0-9-]+\.)+[a-z]{2,}\.?$/, "")
      .replace(/Korea,\s*Republic of/gi, "Republic of Korea")
      .replace(/[’‘]/g, "'")
      .replace(/\s+/g, " ")
      .split(/[,，]/)
      .map((s) => s.trim().replace(/[.\s]+$/, ""))
      .filter(Boolean);
    if (parts.length) entries.push(parts);
  }
  return entries;
}

export function parseAffiliation(raw: string, geocoder: Geocoder): Affiliation[] {
  const entries: Affiliation[] = [];
  for (const parts of addressParts(raw)) {
    const found = geocoder.locate(parts);
    const match = found ? { place: found.place, labels: parts.slice(0, found.end) } : geocoder.recover(parts);
    if (!match) continue;
    const name = organization(match.labels);
    if (name) entries.push({ name, place: match.place });
  }
  return entries;
}

const organizationKey = (name: string) =>
  name
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/&/g, " and ")
    .replace(/[‘’']/g, "")
    .replace(/[^\p{L}\d]+/gu, " ")
    .trim()
    .replace(/^the /, "");
const cityKey = (place: Place) => [place.country, place.lat, place.lon].join("|");

// Learn only from direct evidence. No propagation through previously inferred
// affiliations, duplicated bylines or aliases of one work.
function evidenceIndex() {
  const records = new Map<string, { entry: Affiliation; ids: Set<string>; conflict: boolean }>();
  function observe(id: string, entry: Affiliation) {
    const k = organizationKey(entry.name);
    if (
      k.length < 12 ||
      !/\b(?:universi\S*|hospital|college|institut\S*|medical (?:school|cent(?:er|re))|cancer cent(?:er|re)|clinic)\b/i.test(
        k,
      )
    )
      return;
    if (
      !k
        .split(" ")
        .some(
          (t) =>
            t.length >= 3 &&
            !/^(?:university|hospital|general|medical|school|center|centre|of|health|science|sciences|cancer|academy|institute|for|national|research|clinical|clinic|children|childrens|city|college|teaching|central|and|first|second|third|affiliated|people|peoples|technology|engineering|state|faculty|regional|provincial)$/.test(
              t,
            ),
        )
    )
      return;
    const existing = records.get(k);
    if (!existing) records.set(k, { entry, ids: new Set([id]), conflict: false });
    else if (cityKey(existing.entry.place) !== cityKey(entry.place)) existing.conflict = true;
    else existing.ids.add(id);
  }
  function resolve(parts: string[], id: string, geocoder: Geocoder) {
    // Only a complete, comma-delimited institution token is eligible.
    const name = organization(parts);
    if (!name) return;
    const k = organizationKey(name),
      evidence = records.get(k);
    if (!evidence || evidence.conflict || evidence.ids.size - Number(evidence.ids.has(id)) < 3) return;
    const i = parts.findIndex((part) => organizationKey(part) === k);
    if (i < 0 || !geocoder.agrees(evidence.entry.place, parts.slice(i + 1))) return;
    return evidence;
  }
  return { observe, resolve };
}

export function buildIndex(
  edition: { asOf: string; generatedAt: string },
  rows: Work[],
  archive: Byline[],
  geocoder: Geocoder,
  onInference?: (entry: InferenceAudit) => void,
) {
  const cities: Place[] = [];
  const regions: string[] = [];
  const institutions: { name: string; city: number }[] = [];
  const papers: (Omit<Work, "paperIds"> & { groups: Group[] })[] = [];
  const cityKeys = new Map<string, number>();
  const institutionKeys = new Map<string, number>();
  const records = new Map<string, Byline["authors"]>();
  for (const { id, authors } of archive) {
    const named = authors.filter((author) => author.name.trim() && !/[@<>]|https?:|\d{5}/i.test(author.name));
    const known = records.get(id);
    if (known) known.push(...named);
    else records.set(id, named);
  }
  const evidence = evidenceIndex();
  const cache = new Map<string, Affiliation[]>();
  const eligible = rows.filter((p) => /^https:\/\//i.test(p.url) && p.date <= edition.asOf);
  for (const { id, paperIds } of eligible)
    for (const member of paperIds) {
      const authors = records.get(member);
      if (!authors) throw new Error("Missing Folio work member: " + member);
      for (const author of authors)
        for (const raw of author.affiliations) {
          if (!cache.has(raw)) cache.set(raw, parseAffiliation(raw, geocoder));
          for (const entry of cache.get(raw)!) evidence.observe(id, entry);
        }
    }
  function register({ name, place }: Affiliation) {
    const { name: label, country, lat, lon, region, code, state } = place;
    const location = cityKey(place);
    if (!cityKeys.has(location)) {
      cityKeys.set(location, cities.length);
      regions.push(code === "US" ? state : region);
      cities.push({ name: label, country, lat, lon });
    }
    const city = cityKeys.get(location)!;
    const k = city + "|" + key(name.replace(/^the\s+/i, "").replace(/&/g, " and "));
    if (!institutionKeys.has(k)) {
      institutionKeys.set(k, institutions.length);
      institutions.push({ name, city });
    }
    return institutionKeys.get(k)!;
  }
  for (const { id, paperIds, title, url, date, source, directions } of eligible) {
    const groups = new Map<number, Set<string>>();
    const direct = new Set<number>();
    const inferred = new Map<number, Set<string>>();
    function credit(entry: Affiliation, author: string, support?: Set<string>) {
      const inst = register(entry);
      if (support) inferred.set(inst, support);
      else direct.add(inst);
      if (!groups.has(inst)) groups.set(inst, new Set());
      groups.get(inst)!.add(author);
    }
    for (const member of paperIds) {
      for (const author of records.get(member)!) {
        const authorName = author.name.trim().replace(/\s+/g, " ");
        // Structured locations already have direct evidence. They are credited
        // here and deliberately excluded from the institutional inference model.
        for (const entry of author.located ?? []) credit(entry, authorName);
        for (const raw of author.affiliations) {
          const matches = cache.get(raw)!;
          if (matches.length) for (const entry of matches) credit(entry, authorName);
          else
            for (const parts of addressParts(raw)) {
              const inferredLocation = evidence.resolve(parts, id, geocoder);
              if (inferredLocation) credit(inferredLocation.entry, authorName, inferredLocation.ids);
            }
        }
      }
    }
    if (groups.size)
      papers.push({
        id,
        title,
        url,
        date,
        source,
        directions,
        groups: [...groups].map(([institution, authors]): Group => {
          const group = { institution, authors: [...authors] };
          if (direct.has(institution)) return group;
          const label = institutions[institution],
            place = cities[label.city];
          onInference?.({
            paper: id,
            institution: label.name,
            city: place.name,
            country: place.country,
            supportingPapers: [...inferred.get(institution)!].filter((s) => s !== id).sort(),
          });
          return { ...group, inferred: true };
        }),
      });
  }
  const labels = cities.map((c) => c.country + "|" + c.name);
  const seen = new Set<string>();
  const duplicates = new Set<string>();
  for (const label of labels) {
    if (seen.has(label)) duplicates.add(label);
    seen.add(label);
  }
  for (const [i, label] of labels.entries())
    if (duplicates.has(label) && regions[i]) cities[i].name += ", " + regions[i];
  return {
    asOf: edition.asOf,
    generatedAt: edition.generatedAt,
    total: rows.length,
    cities,
    institutions,
    papers,
  };
}
