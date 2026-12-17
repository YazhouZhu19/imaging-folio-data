import { readFileSync } from "node:fs";
import { join } from "node:path";

// City centroids, adapted from GeoNames under CC BY 4.0. See atlas-data/README.md.
export type Place = {
  name: string;
  country: string;
  lat: number;
  lon: number;
};
export type Entry = Place & {
  code: string;
  state: string;
  region: string;
  ascii: string;
  iso3: string;
  population: number;
};

export function key(s: string) {
  return s
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/[^\p{L}\d]/gu, "");
}

const countryAliases: Record<string, string[]> = {
  CN: [
    "China",
    "PR China",
    "PRC",
    "People's Republic of China",
    "The People's Republic of China",
    "Mainland China",
  ],
  GB: ["UK", "GBR", "England", "Scotland", "Wales", "Northern Ireland", "Great Britain"],
  US: ["US", "USA", "United States of America"],
  KR: ["The Republic of Korea", "Korea", "Republic of Korea", "Korea Republic of"],
  TR: ["Türkiye", "Turkey"],
  NL: ["The Netherlands", "Netherlands"],
  CZ: ["Czech Republic"],
  IR: ["Islamic Republic of Iran"],
  VN: ["Viet Nam"],
  RU: ["Russian Federation"],
  IN: ["IND"],
  BR: ["Brasil", "BRA"],
  DE: ["Deutschland"],
  HU: ["Magyarország"],
  GR: ["GRC"],
  TW: ["ROC", "Republic of China", "Taiwan ROC"],
  HK: [
    "Hong Kong Special Administrative Region",
    "Hong Kong Special Administrative Region of China",
    "Hong Kong SAR",
    "Hong Kong SAR China",
    "Hong Kong China",
  ],
  MO: ["Macau"],
  AE: ["UAE"],
  SA: ["Kingdom of Saudi Arabia", "KSA"],
};

const cityAliases: Record<string, string> = {
  "US:newyork": "New York City",
  "US:washingtondc": "Washington",
  "US:saintlouis": "St. Louis",
  "BE:ghent": "Gent",
  "DK:aarhus": "Århus",
  "DE:cologne": "Köln",
  "DE:marburg": "Marburg an der Lahn",
  "DE:freiburgimbreisgau": "Freiburg",
  "EG:mansoura": "Al Mansurah",
  "IL:beersheva": "Beersheba",
  "IT:genova": "Genoa",
  "IT:milano": "Milan",
  "IT:roma": "Rome",
  "IT:napoli": "Naples",
  "IT:torino": "Turin",
  "IT:firenze": "Florence",
  "PT:lisboa": "Lisbon",
  "CN:peking": "Beijing",
  "DE:luebeck": "Lübeck",
  "DE:tuebingen": "Tübingen",
  "DE:muenster": "Münster",
  "DE:muenchen": "Munich",
  "DE:munchen": "Munich",
  "DE:frankfurt": "Frankfurt am Main",
  "CH:zuerich": "Zürich",
  "KR:pusan": "Busan",
  "IN:bangalore": "Bengaluru",
  "IN:gurgaon": "Gurugram",
  "IN:trichy": "Tiruchirappalli",
  "GR:larissa": "Lárisa",
  "SA:jazan": "Jizan",
  "SA:hofuf": "Al Hufūf",
  "PA:panama": "Panama City",
  "CO:bogotadc": "Bogotá",
  "TW:chiayi": "Chiayi City",
  "NP:lalitpur": "Pātan",
  "PL:cracow": "Kraków",
  "MA:fez": "Fes",
  "US:bronx": "The Bronx",
  "DE:garchingbeimunchen": "Garching",
  "UA:kiev": "Kyiv",
};

function addressWord(s: string) {
  // Remove surrounding postcodes, leaving complete tokens (never match "York" inside "New York").
  return key(
    s
      .replace(/\s+P\.?\s*O\.?\s*Box\s+\d+$/i, "")
      .replace(/([a-z])\d{5,6}$/i, "$1")
      .replace(/\s+[A-Z]{1,2}\d[\dA-Z]?\s?\d?[A-Z]{2,3}$/, "")
      .replace(/^[A-Z]{1,2}\d[\dA-Z]?\s?\d[A-Z]{2}\s+/, "")
      .replace(/^([A-Z]{1,3}-)?\d[\d\s-]*(?:[A-Z]{2}\s+)?/u, "")
      .replace(/\s+(?:[A-Z]{1,2}\d[A-Z\d]?\s+|[A-Z]\d[A-Z]\s+)?\d[\d\sA-Z-]*$/u, "")
      .replace(/\s+CEDEX.*$/i, ""),
  );
}

function entries(lines: string[]) {
  return lines.map((line) => {
    const [code, country, name, ascii, state, region, lat, lon, population, iso3] = line.split("\t");
    return { code, country, name, ascii, state, region, iso3, lat: +lat, lon: +lon, population: +population };
  });
}

export const placeFile = new URL("./atlas-data/places.tsv", import.meta.url);

export function readPlaces(directory?: string) {
  if (!directory) return entries(readFileSync(placeFile, "utf8").trimEnd().split("\n"));
  const read = (name: string) =>
    readFileSync(join(directory, name + ".txt"), "utf8")
      .trimEnd()
      .split(/\r?\n/)
      .filter((line) => line && !line.startsWith("#"))
      .map((line) => line.split("\t"));
  const countries = new Map(
    read("countryInfo").map((row) => [row[0], { country: row[4].replace(/^The /, ""), iso3: row[1] }]),
  );
  const regions = new Map(read("admin1CodesASCII").map((row) => [row[0], row[1]]));
  const all = read("cities15000").map((row) => {
    const [, name, ascii, , lat, lon, , , code, , state, , , , population] = row;
    return {
      code,
      ...countries.get(code)!,
      name,
      ascii,
      state,
      region: regions.get(code + "." + state) ?? "",
      lat: +lat,
      lon: +lon,
      population: +population,
    };
  });
  // Stanford is below the size cutoff in the cities15000 extract.
  if (!all.some((c) => c.code === "US" && c.state === "CA" && c.name === "Stanford"))
    all.push({
      code: "US",
      iso3: "USA",
      country: "United States",
      name: "Stanford",
      ascii: "Stanford",
      state: "CA",
      region: "California",
      lat: 37.42411,
      lon: -122.16608,
      population: 13809,
    });
  return all;
}

// Keep the full catalog for future editions, including ambiguous candidates.
export function serializePlaces(places: Iterable<Entry>) {
  return (
    [...places]
      .map(({ code, country, name, ascii, state, region, lat, lon, population, iso3 }) =>
        [code, country, name, ascii, state, region, lat, lon, population, iso3].join("\t"),
      )
      .sort()
      .join("\n") + "\n"
  );
}

export function gazetteer(places: Entry[]) {
  const countries = new Map<string, string>();
  const states = new Map<string, string>();
  const provinces = new Map<string, string>();
  const byName = new Map<string, Entry[]>();
  // The existing builder serializes this collection when explicitly refreshing GeoNames.
  const used = new Set(places);
  for (const p of places) {
    countries.set(key(p.country), p.code);
    countries.set(key(p.iso3), p.code);
    if (p.code === "CN" && p.region) provinces.set(key(p.region), p.state);
    if (p.code === "US") {
      states.set(key(p.state), p.state);
      states.set(key(p.region), p.state);
    }
    for (const name of new Set([key(p.name), key(p.ascii)])) {
      const k = p.code + ":" + name;
      const list = byName.get(k) ?? [];
      list.push(p);
      byName.set(k, list);
    }
  }
  for (const [code, names] of Object.entries(countryAliases))
    for (const name of names) countries.set(key(name), code);

  function choose(code: string, name: string, state?: string) {
    const token = code + ":" + name;
    const alias = cityAliases[token];
    const candidates = byName.get(token) ?? (alias ? byName.get(code + ":" + key(alias)) : undefined);
    if (!candidates) return;

    const choices = candidates
      .filter((c) => !state || state === c.state)
      .sort((a, b) => b.population - a.population);
    if (choices.length > 1 && choices[0].population < 5 * choices[1].population) return;
    return choices[0];
  }

  function locate(parts: string[]) {
    const words = parts.map(addressWord);
    let end = words.length - 1;
    while (end > 0 && !words[end]) end--;
    let code = countries.get(words[end]);
    let state: string | undefined;
    if (!code && states.has(words[end])) code = "US";
    // Some publications put the country immediately before the city.
    if (!code && countries.has(words[end - 1])) {
      const place = choose(countries.get(words[end - 1])!, words[end]);
      return place && { place, end: end - 1 };
    }
    if (!code) return;
    if (code === "CN" && ["HK", "TW", "MO"].includes(countries.get(words[end - 1]) ?? ""))
      code = countries.get(words[--end])!;
    if (code === "CN") {
      const province = words[end - 1]?.replace(/province$/, "");
      if (end > 2) state = provinces.get(province);
    }
    if (code === "US") {
      let at = countries.has(words[end]) ? end - 1 : end;
      while (at > 0 && !words[at]) at--;
      const region = parts[at]?.match(/^(.+?)\s+([A-Z]{2})(?:\s+\d{5}(?:-\d{4})?)?$/);
      if (region && words[at] !== "newyork" && states.has(key(region[2]))) {
        const place = choose(code, addressWord(region[1]), states.get(key(region[2])));
        if (place) return { place, end: at };
      }
      state = states.get(words[at]);
      if (
        state &&
        at > 1 &&
        !(
          /^(?:newyork|washington)$/.test(words[at]) &&
          /(?:university|college|school|clinic|center|hospital|health|institute|medicine)/i.test(
            parts[at - 1],
          )
        )
      )
        end = at;
    }
    if (code === "SG" || code === "HK" || code === "MO") {
      const place = choose(code, { SG: "singapore", HK: "hongkong", MO: "macau" }[code]!);
      return place && { place, end };
    }
    // These names occur in more than one province. Only disambiguate
    // when the affiliation itself supplies the province or a campus whose
    // city and province are both attested in this edition's bylines.
    if (code === "CN" && !state) {
      const address = parts.join(" ");
      if (
        words.includes("suzhou") &&
        /\b(?:Jiangsu|Soochow University|Nanjing Medical University)\b/i.test(address)
      )
        state = provinces.get("jiangsu");
      if (
        words.includes("changsha") &&
        /\b(?:Hunan|Central South University|Xiangya Hospital)\b/i.test(address)
      )
        state = provinces.get("hunan");
      if (words.includes("fuzhou") && /\b(?:Fujian|Fuzhou University)\b/i.test(address))
        state = provinces.get("fujian");
    }
    // Prefer the first matching settlement before a repeated province or state name.
    for (let i = Math.max(1, end - 4); i < end; i++) {
      const word = words[i];
      if (!word || word.length > 54 || word.endsWith("province")) continue;
      const place =
        choose(code, word, state) ??
        (word.endsWith("city") ? choose(code, word.slice(0, -4), state) : undefined) ??
        (code === "KR"
          ? choose(code, word.endsWith("si") ? word.slice(0, -2) : word + "si", state)
          : undefined);
      if (place) return { place, end: i };
    }
  }
  // Recover addresses where a source lost a delimiter before the country,
  // state or city. Require whole fields and parse the result with the same
  // country-specific rules. Never search for place names inside free text.
  function recover(parts: string[]) {
    const fields = [...parts];
    const words = fields.pop()?.split(" ") || [];
    let code: string | undefined;
    let joined = false;
    for (let n = Math.min(5, words.length); n > 0; n--) {
      const tail = words.slice(-n).join(" ");
      code = countries.get(addressWord(tail));
      if (!code) continue;
      const rest = words.slice(0, -n).join(" ");
      if (rest && ["HK", "SG", "MO"].includes(code)) return;
      if (rest) {
        fields.push(rest);
        joined = true;
      }
      fields.push(tail);
      break;
    }
    if (!code || fields.length < 2) return;
    const splitCountry = locate(fields);
    if (splitCountry) return { place: splitCountry.place, labels: fields.slice(0, splitCountry.end) };
    // Work backwards from a known country, allowing a separate region.
    let at = fields.length - 2;
    while (at > 0 && !addressWord(fields[at])) at--;
    const region = code === "US" ? states : code === "CN" ? provinces : undefined;
    if (region) {
      const tokens = fields[at].split(" ");
      for (let n = Math.min(3, tokens.length); n > 0; n--) {
        const tail = tokens.slice(-n).join(" ");
        if (!region.has(addressWord(tail).replace(/province$/, ""))) continue;
        const rest = tokens.slice(0, -n).join(" ");
        if (rest) fields.splice(at, 1, rest, tail);
        else at--;
        const splitState = locate(fields);
        if (splitState) return { place: splitState.place, labels: fields.slice(0, splitState.end) };
        break;
      }
    }
    if (at < 0 || (!joined && !/\d{4,}/.test(fields[at]))) return;
    const tokens = fields[at].split(" ");
    for (let n = Math.min(4, tokens.length - 1); n > 0; n--) {
      const tail = tokens.slice(-n).join(" ");
      if (addressWord(tail).length < 3) continue;
      const prefix = tokens
        .slice(0, -n)
        .join(" ")
        .replace(/[ .-]+$/, "");
      if (
        !/\b(?:universi\S*|institute|hospital|clinic|college|medical|cancer cent(?:re|er)|academy)\b/i.test(
          prefix,
        )
      )
        continue;
      if (/\b(?:of|at|the|in|for|and|de|del|la|di)\s*$/i.test(prefix)) continue;
      if (/^(?:.*\b(?:hospital|college|school|institute) of )?university(?: college)?$/i.test(prefix))
        continue;
      const test = [...fields.slice(0, at), prefix, tail, ...fields.slice(at + 1)];
      const match = locate(test);
      if (match?.end === at + 1) return { place: match.place, labels: test.slice(0, match.end) };
    }
  }

  // Missing-city matches may only agree with a complete city, state, or country
  // token. An unknown locality or a conflicting jurisdiction blocks the fallback.
  function agrees(place: Entry, suffix: string[]) {
    return suffix.every((part) => {
      const word = addressWord(part);
      return (
        !word ||
        countries.get(word) === place.code ||
        (place.code === "US" && states.get(word) === place.state) ||
        word.replace(/province$/, "") === key(place.region) ||
        word === key(place.name) ||
        word === key(place.ascii) ||
        key(cityAliases[place.code + ":" + word] ?? "") === key(place.name)
      );
    });
  }
  return { locate, used, agrees, recover };
}
