// Parent Check engine. Runs unchanged in the browser worker, on the page and in Node (tests/web_parity.mjs).
//
// It talks to Relate only through `exec(cypher, params) -> {columns, rows, ms}` and runs the same
// .cypher files as the Python CLI (copied into web/queries/ by `python -m parent_check.export_web`).

export const QUERY_NAMES = ["check", "verdicts", "group", "search", "descendants"];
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
  await exec("CREATE FULLTEXT INDEX entity_name IF NOT EXISTS FOR (e:Entity) ON EACH [e.name]");
  progress("indexes", 1, 1);
}

/** Plain-English labels. Codes are the product's own verdict names and stay as they are. */
export const LABELS = {
  OK: "Chain matches",
  OVERSHOOT: "Chain goes past the reported parent",
  BENIGN_GAP: "Gap explained by an owner with no LEI",
  BRANCH_GAP: "Gap explained by a branch and its head office",
  STALE: "Out-of-date record",
  LIVE_CONFLICT: "Unexplained conflict",
  CYCLE: "Ownership loop",
  NO_ULTIMATE: "No ultimate parent reported",
  NO_DIRECT: "No direct parent reported",
};

/** One-line reason for a check.cypher row and its verdict. Mirrors audit.explain() in Python. */
export function explain(r, verdict) {
  const { entity: e, ultimate: u, tops, paths } = r;
  const nm = (x) => x.name || x.lei;
  if (!u && !r.hasDirect) return ["NO_ULTIMATE", "This entity reports no parent at all, so it is the top of its group" +
    (e.directException || e.ultimateException ? ` (exception: ${e.directException || e.ultimateException}).` : ".")];
  if (!u) return ["NO_ULTIMATE", "No ultimate parent is reported for this entity" +
    (e.ultimateException ? ` (exception: ${e.ultimateException}).` : ".")];
  if (!r.hasDirect) return ["NO_DIRECT", "No direct parent is reported for this entity" +
    (e.directException ? ` (exception: ${e.directException}).` : ".")];
  switch (verdict) {
    case "CYCLE":
      return [verdict, "Following direct parents leads back to this entity. The register contains an ownership loop."];
    case "OK":
      return [verdict, `The direct-parent chain ends at ${nm(u)}, which is the reported ultimate parent.`];
    case "OVERSHOOT":
      return [verdict, `${nm(u)} is the reported ultimate parent, but it reports a direct parent of its own, so the chain keeps going above it.`];
    case "BENIGN_GAP": {
      const t = (tops || []).find((x) => x.directException && (x.ultimate || []).includes(u.lei));
      return [verdict, t
        ? `The chain stops at ${nm(t)}, which reports no direct parent (${t.directException}) but names the same ultimate parent, ${nm(u)}.`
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
        if (t.directException) hints.push(`the chain stops at ${nm(t)}, which reports ${t.directException} for its own parent but does not name the same ultimate parent`);
        if (t.category === "BRANCH" && !(t.branchOf || []).length) hints.push(`${nm(t)} is registered as a branch but reports no head office`);
      }
      return ["LIVE_CONFLICT", `Every record is live, yet ${nm(u)} is not on the direct-parent chain and no reporting exception explains it` +
        (hints.length ? ` (${hints.join("; ")}).` : ".")];
    }
  }
}

/** Turn the free-text box into a fulltext query: every word as a prefix, all words required. */
export function toFulltext(text) {
  const words = text.toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
  return words.map((w) => `${w}*`).join(" AND ");
}

export const LEI_RE = /^[A-Z0-9]{18}[0-9]{2}$/;

export function makeApi(exec, queries) {
  const run = (name, params) => exec(queries[name], params);
  const api = {
    queries,
    run,
    async search(text, limit = 12) {
      const q = toFulltext(text);
      if (!q) return { rows: [], ms: 0 };
      return run("search", { q, limit });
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
     * "What if this owner drops out of the chain?" Relate WASM has no transactions, so: save the
     * DIRECT_PARENT edges that touch `removed`, delete them, re-run the checks, then put them back.
     * Entities below `removed` are re-checked too, to show who else changes.
     */
    async whatIf(lei, removed) {
      const stmts = [];
      const keep = async (cypher, params) => {
        const r = await exec(cypher, params);
        stmts.push({ cypher, ms: r.ms });
        return r;
      };
      const edges = await keep(
        "MATCH (a:Entity)-[:DIRECT_PARENT]->(b:Entity) WHERE a.lei = $lei OR b.lei = $lei RETURN a.lei AS a, b.lei AS b",
        { lei: removed });
      const below = await api.descendants(removed);
      const leisBelow = below.rows[0]?.leis || [];
      const before = leisBelow.length ? (await api.verdicts(leisBelow)).rows : [];
      let after = [], res = null;
      try {
        await keep("MATCH (:Entity {lei: $lei})-[r:DIRECT_PARENT]-(:Entity) DELETE r", { lei: removed });
        res = await api.check(lei);
        after = leisBelow.length ? (await api.verdicts(leisBelow)).rows : [];
      } finally {
        await keep(
          "UNWIND $rows AS r MATCH (a:Entity {lei: r[0]}), (b:Entity {lei: r[1]}) CREATE (a)-[:DIRECT_PARENT]->(b)",
          { rows: edges.rows.map((x) => [x.a, x.b]) });
      }
      const was = new Map(before.map((r) => [r.child + "|" + r.ultimate, r.verdict]));
      const changed = after
        .map((r) => ({ child: r.child, ultimate: r.ultimate, from: was.get(r.child + "|" + r.ultimate), to: r.verdict }))
        .filter((r) => r.from !== r.to);
      return { result: res, removedEdges: edges.rows.length, below: leisBelow.length, checkedBelow: after.length, changed, stmts };
    },
  };
  return api;
}
