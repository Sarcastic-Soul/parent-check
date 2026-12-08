// Parent Check engine. Runs unchanged in the browser worker, on the page and in Node (tests/web_parity.mjs).
//
// It talks to Relate only through `exec(cypher, params) -> {columns, rows, ms}` and runs the same
// .cypher files as the Python CLI (copied into web/queries/ by `python -m parent_check.export_web`).

export const QUERY_NAMES = ["check", "verdicts", "group", "search", "descendants", "suggest_candidates"];
export const VERDICTS = ["OK", "OVERSHOOT", "BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT", "CYCLE"];
export const LIVE = ["ISSUED", "PENDING_TRANSFER", "PENDING_ARCHIVAL", ""];
export const BATCH = 2000;

const nul = (s) => (s === "" || s === undefined ? null : s);

/** Load the slice into an empty in-memory Relate database. Mirrors the store layout built by build.py. */
export async function loadSlice(exec, slice, progress = () => {}) {
  await exec("CREATE INDEX entity_lei IF NOT EXISTS FOR (e:Entity) ON (e.lei)");
  const nodes = slice.nodes.map((n) => n.map(nul));
  for (let i = 0; i < nodes.length; i += BATCH) {
    await exec(
      `UNWIND $rows AS r CREATE (:Entity {lei: r[0], name: r[1], country: r[2], regStatus: r[3],
         directException: r[4], ultimateException: r[5], category: r[6]})`,
      { rows: nodes.slice(i, i + BATCH) });
    progress("nodes", Math.min(i + BATCH, nodes.length), nodes.length);
  }
  for (const [rel, edges] of [["DIRECT_PARENT", slice.direct], ["ULTIMATE_PARENT", slice.ultimate],
                              ["BRANCH_OF", slice.branch || []]]) {
    for (let i = 0; i < edges.length; i += BATCH) {
      await exec(
        `UNWIND $rows AS r MATCH (a:Entity {lei: r[0]}), (b:Entity {lei: r[1]}) CREATE (a)-[:${rel}]->(b)`,
        { rows: edges.slice(i, i + BATCH) });
      progress(rel, Math.min(i + BATCH, edges.length), edges.length);
    }
  }
  // Accent folding, same as the store: "osterreich" finds "Österreich".
  await exec("CREATE FULLTEXT INDEX entity_name IF NOT EXISTS FOR (e:Entity) ON EACH [e.name] " +
             "OPTIONS {indexConfig: {`fulltext.analyzer`: 'standard-folding'}}");
  progress("indexes", 1, 1);
}

/** Plain-English labels. The verdict codes are the product's own names; the page shows them only in detail views. */
export const LABELS = {
  OK: "Chain matches",
  OVERSHOOT: "Chain goes past the reported parent",
  BENIGN_GAP: "Gap explained: top owner has no ID",
  BRANCH_GAP: "Gap explained: branch of a foreign head office",
  STALE: "Out-of-date record",
  LIVE_CONFLICT: "Unexplained conflict",
  CYCLE: "Ownership loop",
  NO_ULTIMATE: "No ultimate parent reported",
  NO_DIRECT: "No direct parent reported",
};

/** The three groups the summary uses. */
export const GROUPS = [
  { id: "fine", title: "Chain matches", blurb: "The reported ultimate parent is on the chain.", verdicts: ["OK", "OVERSHOOT"] },
  { id: "explained", title: "Gap, but explained", blurb: "The two disagree, and a known reason covers it.", verdicts: ["BENIGN_GAP", "BRANCH_GAP", "STALE"] },
  { id: "human", title: "Needs a human", blurb: "Nothing explains it. A person should look.", verdicts: ["LIVE_CONFLICT", "CYCLE"] },
];

/** GLEIF "reporting exception" codes in plain words (used in labels and tags). */
export const EXCEPTIONS = {
  NON_PUBLIC: "parent not made public",
  NON_CONSOLIDATING: "parent does not consolidate it",
  NATURAL_PERSONS: "owned by individuals",
  NO_LEI: "owner has no ID",
  NO_KNOWN_PERSON: "no known owner",
  LEGAL_OBSTACLES: "law blocks reporting the parent",
  CONSENT_NOT_OBTAINED: "parent did not consent",
  DETRIMENT_NOT_EXCLUDED: "disclosure could cause harm",
  BINDING_LEGAL_COMMITMENTS: "legal commitments block reporting",
};
export const exc = (code) => EXCEPTIONS[code] || String(code || "").toLowerCase().replace(/_/g, " ");

/** One-line reason for a check.cypher row and its verdict. Mirrors audit.explain() in Python, in plain words. */
export function explain(r, verdict) {
  const { entity: e, ultimate: u, tops, paths } = r;
  const nm = (x) => x.name || x.lei;
  if (!u && !r.hasDirect) return ["NO_ULTIMATE", "This company reports no parent at all, so it is the top of its group" +
    (e.directException || e.ultimateException ? ` (${exc(e.directException || e.ultimateException)}).` : ".")];
  if (!u) return ["NO_ULTIMATE", "No ultimate parent is reported for this company" +
    (e.ultimateException ? ` (${exc(e.ultimateException)}).` : ".")];
  if (!r.hasDirect) return ["NO_DIRECT", "No direct parent is reported for this company" +
    (e.directException ? ` (${exc(e.directException)}).` : ".")];
  switch (verdict) {
    case "CYCLE":
      return [verdict, "Following the direct parents leads back to this company. The register contains an ownership loop."];
    case "OK":
      return [verdict, `The direct-parent chain ends at ${nm(u)}, which is the reported ultimate parent.`];
    case "OVERSHOOT":
      return [verdict, `${nm(u)} is the reported ultimate parent, but it reports a direct parent of its own, so the chain keeps going above it.`];
    case "BENIGN_GAP": {
      const t = (tops || []).find((x) => x.directException && (x.ultimate || []).includes(u.lei));
      return [verdict, t
        ? `The chain stops at ${nm(t)}, which reports no direct parent (${exc(t.directException)}) but names the same ultimate parent, ${nm(u)}.`
        : "The chain stops at an owner that reports no direct parent but names the same ultimate parent."];
    }
    case "BRANCH_GAP": {
      for (const t of tops || []) {
        const h = (t.branchOf || []).find((x) => x.reachesUltimate);
        if (h) return [verdict, `The chain stops at ${nm(t)}, an international branch of ${nm(h)} (${h.country || "?"}), which ` +
          (h.lei === u.lei ? "is the reported ultimate parent." : "itself chains up to the reported ultimate parent.")];
      }
      return [verdict, "The chain stops at an international branch whose head office leads to the reported ultimate parent."];
    }
    case "STALE": {
      const all = [e, u, ...(paths || []).flat(), ...(tops || [])];
      const s = all.find((x) => x.regStatus && !LIVE.includes(x.regStatus));
      return [verdict, s
        ? `${nm(s)} has registration status ${s.regStatus}, so the mismatch may just be an old record.`
        : "A record on the path is not live, so the mismatch may just be an old record."];
    }
    default: {
      const hints = [];
      for (const t of tops || []) {
        if (t.directException) hints.push(`the chain stops at ${nm(t)}, which says ${exc(t.directException)}, but it does not name the same ultimate parent`);
        if (t.category === "BRANCH" && !(t.branchOf || []).length) hints.push(`${nm(t)} is registered as a branch but reports no head office`);
      }
      return ["LIVE_CONFLICT", `Every record is live, yet ${nm(u)} is not on the direct-parent chain and no reporting exception explains it` +
        (hints.length ? ` (${hints.join("; ")}).` : ".")];
    }
  }
}

export const MAX_LIMIT = 1000;
const OPERATORS = new Set(["AND", "OR", "NOT"]);

/** Safe search words. Mirrors audit.sanitize_query in Python: Lucene special characters become
 *  spaces and bare AND / OR / NOT are dropped. Returns [] when nothing searchable is left. */
export function searchTokens(text) {
  return (String(text || "").match(/[\p{L}\p{N}_]+/gu) || []).filter((t) => !OPERATORS.has(t)).map((t) => t.toLowerCase());
}

/** Turn the free-text box into a fulltext query: every word as a prefix, all words required. */
export function toFulltext(text) {
  return searchTokens(text).map((w) => `${w}*`).join(" AND ");
}

/** If nothing matches, retry every word as a fuzzy term so one typo still finds something. */
export function toFuzzy(text) {
  return searchTokens(text).map((w) => (w.length >= 3 ? `${w}~` : `${w}*`)).join(" ");
}

/** Fulltext hits ranked by search.cypher before the list is cut to `limit`. Same as SEARCH_POOL in audit.py. */
export const SEARCH_POOL = 500;

/** Lower case, accents removed: the same folding the name index uses. Mirrors audit._fold. */
export const fold = (s) => String(s || "").toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");

/** Edits to turn a into b: insert, delete, replace, or swap two neighbours (each counts 1). Mirrors audit.edit_distance. */
export function editDistance(a, b) {
  let prev2 = null, prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const cur = [i];
    for (let j = 1; j <= b.length; j++) {
      cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] !== b[j - 1] ? 1 : 0));
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) cur[j] = Math.min(cur[j], prev2[j - 2] + 1);
    }
    prev2 = prev; prev = cur;
  }
  return prev[b.length];
}

/** Typos allowed in a query word: none up to 3 letters, 1 for 4 to 7 letters, 2 for 8 or more. */
export const maxEdits = (w) => (w.length <= 3 ? 0 : w.length <= 7 ? 1 : 2);

/** Fuzzy-hit rule, same as audit.fuzzy_closeness. A hit stays only if at least one query word is
 *  within its allowed typos of some word in the name. Returns [matched letters, total edits], or null to drop it. */
export function fuzzyCloseness(tokens, name) {
  const words = fold((String(name || "").match(/[\p{L}\p{N}_]+/gu) || []).join(" ")).split(" ").filter(Boolean);
  let letters = 0, edits = 0;
  for (const t of tokens.map(fold)) {
    const best = Math.min(99, ...words.map((w) => editDistance(t, w)));
    if (best <= maxEdits(t)) { letters += t.length; edits += best; }
  }
  return letters ? [letters, edits] : null;
}

export const clampLimit = (n, dflt = 12) => {
  const v = Number.parseInt(n, 10);
  return Number.isFinite(v) ? Math.max(1, Math.min(v, MAX_LIMIT)) : dflt;
};

export const LEI_RE = /^[A-Z0-9]{18}[0-9]{2}$/;

export function makeApi(exec, queries) {
  const run = (name, params) => exec(queries[name], params);
  const api = {
    queries,
    run,
    /** Returns {rows, ms, fuzzy}. Rows come ranked by search.cypher. fuzzy is true when the exact search found
     *  nothing and the typo-tolerant retry ran; its hits are kept only if one query word is close to a word in
     *  the name, and ordered by matched letters, fewer typos, bigger group (same as audit.search_ex). */
    async search(text, limit = 12) {
      const q = toFulltext(text);
      if (!q) return { rows: [], ms: 0, fuzzy: false };
      limit = clampLimit(limit);
      const pool = Math.max(SEARCH_POOL, limit);
      const plain = searchTokens(text).join(" ");
      const exact = await run("search", { q, text: plain, pool, limit });
      if (exact.rows.length) return { ...exact, fuzzy: false };
      const fz = await run("search", { q: toFuzzy(text), text: plain, pool, limit: pool });
      const tokens = searchTokens(text);
      const close = fz.rows.map((r, i) => ({ r, i, c: fuzzyCloseness(tokens, r.name) })).filter((x) => x.c);
      close.sort((a, b) => b.c[0] - a.c[0] || a.c[1] - b.c[1] || (b.r.members || 0) - (a.r.members || 0) || a.i - b.i);
      return { ...fz, rows: close.map((x) => x.r).slice(0, limit), ms: exact.ms + fz.ms, fuzzy: true };
    },
    /** Verdicts for the given children (or all, if leis is null). Rows: {child, ultimate, verdict}. */
    verdicts(leis = null) {
      return run("verdicts", { live: LIVE, leis });
    },
    /** check.cypher + verdicts.cypher for one entity. */
    async check(lei) {
      const c = await run("check", { lei });
      if (!c.rows.length) return null;
      const row = c.rows[0];
      const v = await run("verdicts", { live: LIVE, leis: [lei] });
      const hit = v.rows[0];
      const [code, reason] = explain(row, hit ? hit.verdict : null);
      return { lei, row, verdict: code, reason, ms: { check: c.ms, verdicts: v.ms } };
    },
    group(lei) {
      return run("group", { lei });
    },
    descendants(lei) {
      return run("descendants", { lei });
    },
    /**
     * Likely missing parent links for a LIVE_CONFLICT entity. Same shape as suggest.suggest in Python:
     * one entry per chain top and reported ultimate parent, with a capped, ordered candidate list.
     */
    async suggest(lei, cap = 10) {
      const v = await api.verdicts([lei]);
      const conflicts = v.rows.filter((r) => r.verdict === "LIVE_CONFLICT").map((r) => r.ultimate).sort();
      const out = [];
      let took = v.ms;
      for (const u of conflicts) {
        const r = await run("suggest_candidates", { lei, ultimate: u, live: LIVE, cap });
        took += r.ms;
        for (const x of r.rows) out.push({ top: x.top, topName: x.topName, topCountry: x.topCountry, topException: x.topException,
          topReportsU: !!x.topReportsU, ultimate: x.ultimate, ultimateName: x.ultimateName, ultimateCountry: x.ultimateCountry,
          total: x.total, candidates: x.candidates || [] });
      }
      return { suggestions: out, ms: took };
    },
    /**
     * "What if `top` reported `parent` as its direct parent?" Relate WASM has no transactions, so: add the
     * DIRECT_PARENT edge, re-check `top` and everything below it, delete the edge. Same numbers as
     * suggest.add_link_conn. `lei` (the entity on the page) is checked before and after for the pictures.
     */
    async addLink(lei, top, parent) {
      if (top === parent) throw new Error("an entity cannot be its own direct parent");
      const stmts = [];
      const keep = async (label, cypher, params) => {
        const r = await exec(cypher, params);
        stmts.push({ label, cypher, ms: r.ms });
        return r;
      };
      const count = "MATCH (:Entity {lei: $a})-[r:DIRECT_PARENT]->(:Entity {lei: $b}) RETURN count(r) AS n";
      if ((await exec(count, { a: top, b: parent })).rows[0].n > 0) throw new Error("that link already exists");
      const below = ((await api.descendants(top)).rows[0]?.leis) || [];
      const scope = [top, ...below];
      const before = (await api.verdicts(scope)).rows;
      const beforeResult = await api.check(lei);
      let after = [], afterResult = null;
      try {
        await keep("1. add the link", "MATCH (a:Entity {lei: $a}), (b:Entity {lei: $b}) CREATE (a)-[:DIRECT_PARENT]->(b)", { a: top, b: parent });
        after = (await api.verdicts(scope)).rows;
        afterResult = await api.check(lei);
      } finally {
        await keep("2. take the link out again", "MATCH (:Entity {lei: $a})-[r:DIRECT_PARENT]->(:Entity {lei: $b}) DELETE r", { a: top, b: parent });
      }
      const was = new Map(before.map((r) => [r.child + "|" + r.ultimate, r.verdict]));
      const now = new Map(after.map((r) => [r.child + "|" + r.ultimate, r.verdict]));
      const AGREE = ["OK", "OVERSHOOT"];
      const resolved = [...was].filter(([k, v]) => v === "LIVE_CONFLICT" && AGREE.includes(now.get(k))).map(([k]) => k);
      const newConflicts = [...now].filter(([k, v]) => v === "LIVE_CONFLICT" && was.get(k) !== "LIVE_CONFLICT").map(([k]) => k);
      const remaining = [...now].filter(([, v]) => v === "LIVE_CONFLICT").length;
      const changed = [...new Set([...was.keys(), ...now.keys()])].filter((k) => was.get(k) !== now.get(k))
        .map((k) => ({ child: k.split("|")[0], ultimate: k.split("|")[1], from: was.get(k), to: now.get(k) }));
      return {
        top, parent, entitiesBelow: below.length,
        conflictsBefore: [...was.values()].filter((v) => v === "LIVE_CONFLICT").length, conflictsAfter: remaining,
        resolved: resolved.length, newConflicts: newConflicts.length, changed,
        beforeResult, afterResult, stmts,
      };
    },
    /**
     * "What if this owner drops out of the chain?" Relate WASM has no transactions, so: save the
     * DIRECT_PARENT edges that touch `removed`, delete them, re-run the checks, then put them back.
     * Entities below `removed` are re-checked too, to show who else changes.
     */
    async whatIf(lei, removed) {
      const stmts = [];
      const keep = async (label, cypher, params) => {
        const r = await exec(cypher, params);
        stmts.push({ label, cypher, ms: r.ms });
        return r;
      };
      const beforeResult = await api.check(lei);
      const edges = await keep("1. save the links that touch the owner",
        "MATCH (a:Entity)-[:DIRECT_PARENT]->(b:Entity) WHERE a.lei = $lei OR b.lei = $lei RETURN a.lei AS a, b.lei AS b",
        { lei: removed });
      const below = await api.descendants(removed);
      const leisBelow = below.rows[0]?.leis || [];
      const before = leisBelow.length ? (await api.verdicts(leisBelow)).rows : [];
      let after = [], res = null;
      try {
        await keep("2. cut the links (then re-run the checks)", "MATCH (:Entity {lei: $lei})-[r:DIRECT_PARENT]-(:Entity) DELETE r", { lei: removed });
        res = await api.check(lei);
        after = leisBelow.length ? (await api.verdicts(leisBelow)).rows : [];
      } finally {
        await keep("3. put the links back",
          "UNWIND $rows AS r MATCH (a:Entity {lei: r[0]}), (b:Entity {lei: r[1]}) CREATE (a)-[:DIRECT_PARENT]->(b)",
          { rows: edges.rows.map((x) => [x.a, x.b]) });
      }
      const was = new Map(before.map((r) => [r.child + "|" + r.ultimate, r.verdict]));
      const changed = after
        .map((r) => ({ child: r.child, ultimate: r.ultimate, from: was.get(r.child + "|" + r.ultimate), to: r.verdict }))
        .filter((r) => r.from !== r.to);
      return { beforeResult, result: res, removedEdges: edges.rows.length, below: leisBelow.length, checkedBelow: after.length, changed, stmts };
    },
  };
  return api;
}
