// Browser + Worker runtime. The only remote input is public catalog data.
// Consumers pin the manifest at their trusted HTTPS origin and provide a
// byte loader. Each gzip payload is verified before bounded decompression.
const SHARDS = 32;
const CJK = /[\u3400-\u9fff]/u;
const digest = /^[a-f0-9]{64}$/;
const token = /^[\p{L}\p{N} ]{1,100}$/u;
const nonnegative = (n) => Number.isSafeInteger(n) && n >= 0;
function requireOk(value) {
  if (!value) throw new Error("Invalid or incomplete catalog");
}

export function validateManifest(m) {
  requireOk(m?.version === 1 && /^\d{4}-\d\d-\d\d$/.test(m.edition) && digest.test(m.deploymentSha256));
  requireOk(m.counts && ["papers", "projects", "excluded"].every((k) => nonnegative(m.counts[k])));
  requireOk(nonnegative(m.indexed) && m.indexed <= m.counts.papers + m.counts.projects);
  requireOk(Array.isArray(m.shards) && m.shards.length === SHARDS);
  let count = 0;
  for (const [i, s] of m.shards.entries()) {
    requireOk(s?.path === String(i).padStart(2, "0") + ".json.gz" && digest.test(s.sha256));
    requireOk(nonnegative(s.bytes) && s.bytes > 0 && s.bytes <= 6 * 1024 ** 2);
    requireOk(nonnegative(s.rawBytes) && s.rawBytes >= 2 && s.rawBytes <= 12 * 1024 ** 2);
    requireOk(nonnegative(s.count));
    count += s.count;
  }
  requireOk(count === m.indexed);
  requireOk(
    Array.isArray(m.evidence) &&
      m.evidence.length <= 100 &&
      m.evidence.every((x) => typeof x === "string" && x.length <= 256),
  );
  requireOk(
    Array.isArray(m.stop) &&
      m.stop.length < 2000 &&
      m.stop.every((x) => typeof x === "string" && token.test(x)),
  );
  requireOk(
    m.aliases &&
      !Array.isArray(m.aliases) &&
      typeof m.aliases === "object" &&
      Object.keys(m.aliases).length < 2000,
  );
  for (const [name, aliases] of Object.entries(m.aliases)) {
    requireOk(
      token.test(name) &&
        Array.isArray(aliases) &&
        aliases.length < 40 &&
        aliases.every((x) => typeof x === "string" && token.test(x)),
    );
  }
  return m;
}

export async function shardFor(id) {
  requireOk(typeof id === "string" && id.length > 0 && id.length <= 512);
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(id));
  return new DataView(hash).getUint32(0, false) % SHARDS;
}

export async function decodeShard(manifest, index, bytes) {
  requireOk(Number.isInteger(index) && index >= 0 && index < SHARDS);
  const s = validateManifest(manifest).shards[index];
  const payload = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  requireOk(payload.byteLength === s.bytes);
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", payload));
  requireOk(Array.from(hash, (b) => b.toString(16).padStart(2, "0")).join("") === s.sha256);
  const reader = new Response(payload).body.pipeThrough(new DecompressionStream("gzip")).getReader();
  const raw = new Uint8Array(s.rawBytes);
  let pos = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      requireOk(pos + value.length <= raw.length);
      raw.set(value, pos);
      pos += value.length;
    }
  } finally {
    await reader.cancel();
  }
  requireOk(pos === raw.length);
  const rows = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(raw));
  requireOk(Array.isArray(rows) && rows.length === s.count);
  return rows;
}

function vocabulary(m) {
  const canonical = new Map();
  const groups = new Map();
  for (const [term, aliases] of Object.entries(m.aliases)) {
    const group = [term, ...aliases];
    groups.set(term, group);
    for (const alias of group) canonical.set(alias, term);
  }
  const stop = new Set(m.stop);
  const words = Array.from(canonical.keys());
  const longest = (a, b) => b.length - a.length;
  // Tokens were restricted to letters, numbers and spaces by validateManifest.
  const chinese = [...words, ...stop].filter((x) => CJK.test(x)).sort(longest);
  const phrases = words.filter((x) => x.includes(" ")).sort(longest);
  const split = chinese.length ? new RegExp(chinese.join("|"), "gu") : null;
  const compound = phrases.length ? new RegExp("(^| )(" + phrases.join("|") + ")(?= |$)", "gu") : null;
  function concepts(raw) {
    let s = raw
      .normalize("NFKC")
      .toLowerCase()
      .replace(/ß/g, "ss")
      .replace(/ς/g, "σ")
      .replace(/[^\p{L}\p{N}]+/gu, " ")
      .trim();
    if (split) s = s.replace(split, " $& ");
    if (compound) s = s.replace(compound, (_, p, v) => p + v.replace(/ /g, "_"));
    const keys = new Set();
    const list = s.split(/ +/);
    if (list.includes("ldct")) {
      keys.add("low dose");
      keys.add("ct");
    }
    for (const t of list) {
      const word = t.replace(/_/g, " ");
      const key = canonical.get(word) ?? word;
      if (!stop.has(key) && (Array.from(key).length > 1 || CJK.test(key))) keys.add(key);
    }
    return [...keys];
  }
  const needles = (k) => (groups.get(k) ?? [k]).map((alias) => (CJK.test(alias) ? alias : " " + alias + " "));
  return { concepts, needles };
}

function evenRound(value) {
  const integer = Math.floor(value);
  return value - integer === 0.5 && integer % 2 === 0 ? integer : Math.round(value);
}
const better = (a, b) =>
  b.score - a.score ||
  b.components.relevance - a.components.relevance ||
  (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
const has = (text, terms) => terms.some((t) => text.includes(t));

// Retain only the top N and one eligible alternate of each kind. Ranking is
// independent of request order, so callers can stream or parallelize shards.
export function createRanker(manifest, topic, terms = [], limit = 10) {
  validateManifest(manifest);
  if (
    typeof topic !== "string" ||
    topic.length > 1024 ||
    Array.from(topic).length > 512 ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > 50 ||
    !Array.isArray(terms) ||
    !terms.every((t) => typeof t === "string")
  )
    throw new Error("Invalid search arguments");
  const { concepts, needles } = vocabulary(manifest);
  const keys = concepts(topic);
  const valid = keys.length > 0 && keys.length <= 24;
  const required = valid ? keys.map(needles) : [];
  const bonus = concepts(
    terms
      .slice(0, 16)
      .map((t) => Array.from(t).slice(0, 100).join(""))
      .join(" "),
  )
    .filter((k) => !keys.includes(k))
    .slice(0, 16)
    .flatMap(needles);
  const minimum = keys.length <= 4 ? keys.length : Math.ceil(keys.length * 0.75);
  const top = [],
    alternate = new Map();
  const counts = { ...manifest.counts, matchedPapers: 0, matchedProjects: 0, underReview: 0 };
  let scanned = 0;

  function record(row) {
    if (!valid) return null;
    requireOk(Array.isArray(row) && row.length === 12 && typeof row[8] === "string");
    const matched = [];
    let inTitle = 0;
    for (let i = 0; i < keys.length; i++) {
      if (has(row[8], required[i])) {
        matched.push(keys[i]);
        if (has(row[7], required[i])) inTitle++;
      }
      if (matched.length + keys.length - i - 1 < minimum) return null;
    }
    const [id, kind, title, url, snippet, date, review, , , codes, evidence, recency] = row;
    requireOk(["paper", "github"].includes(kind) && typeof review === "boolean");
    requireOk(
      [id, title, url, snippet, date].every((x) => typeof x === "string") && url.startsWith("https://"),
    );
    requireOk(nonnegative(evidence) && evidence <= 25 && nonnegative(recency) && recency <= 10);
    requireOk(Array.isArray(codes) && codes.every((i) => nonnegative(i) && i < manifest.evidence.length));
    let relevance = evenRound((35 * matched.length + 25 * inTitle) / keys.length);
    if (bonus.length ? has(row[8], bonus) : inTitle === keys.length) relevance += 5;
    const penalty = review ? 30 : 0;
    return {
      id,
      kind,
      title,
      url,
      date,
      snippet,
      status: review ? "review" : "active",
      matched,
      score: Math.max(0, relevance + evidence + recency - penalty),
      evidence: codes.map((i) => manifest.evidence[i]),
      components: { relevance, evidence, recency, penalty },
    };
  }

  function add(rows) {
    requireOk(Array.isArray(rows) && scanned + rows.length <= manifest.indexed);
    scanned += rows.length;
    for (const row of rows) {
      const item = record(row);
      if (!item) continue;
      counts[item.kind === "paper" ? "matchedPapers" : "matchedProjects"]++;
      if (item.status === "review") counts.underReview++;
      else if (!alternate.has(item.kind) || better(item, alternate.get(item.kind)) < 0)
        alternate.set(item.kind, item);
      if (top.length < limit || better(item, top[limit - 1]) < 0) {
        top.push(item);
        top.sort(better);
        if (top.length > limit) top.pop();
      }
    }
  }

  function finish() {
    requireOk(scanned === manifest.indexed);
    const results = top.slice();
    if (limit > 1 && results.length === limit && results.every((r) => r.kind === results[0].kind)) {
      const other = alternate.get(results[0].kind === "paper" ? "github" : "paper");
      if (other) results[limit - 1] = other;
    }
    return { edition: manifest.edition, counts: { ...counts }, results };
  }
  return { add, finish, record };
}

export async function search(manifest, loadBytes, topic, terms = [], limit = 10) {
  const ranker = createRanker(manifest, topic, terms, limit);
  for (const [i, shard] of manifest.shards.entries()) {
    const bytes = await loadBytes(shard, i);
    ranker.add(await decodeShard(manifest, i, bytes));
  }
  return ranker.finish();
}
