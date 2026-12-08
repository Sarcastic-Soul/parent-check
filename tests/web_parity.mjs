// Parity check: load web/data/slice.json into Relate WASM (in Node) and compare every child's verdict
// with the native Relate verdict exported next to it (web/data/parity.json).
// Run: node tests/web_parity.mjs   (needs `npm install && npm run vendor` in web/)
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const web = join(root, "web");
const { default: init, RelateDb } = await import(join(web, "vendor/relate.js"));
const { loadSlice, makeApi, QUERY_NAMES, VERDICTS, editDistance, maxEdits, fuzzyCloseness } = await import(join(web, "pc.js"));

await init({ module_or_path: readFileSync(join(web, "vendor/relate_bg.wasm")) });
const db = new RelateDb();
async function exec(cypher, params = null) {
  const t = performance.now();
  const env = JSON.parse(db.execute(cypher, params ? JSON.stringify(params) : null));
  if (env.error) throw new Error(`${env.error}\n--- ${cypher.slice(0, 200)}`);
  return { columns: env.columns, rows: env.rows, ms: performance.now() - t };
}

const slice = JSON.parse(readFileSync(join(web, "data/slice.json"), "utf8"));
const parity = JSON.parse(readFileSync(join(web, "data/parity.json"), "utf8"));
const queries = Object.fromEntries(QUERY_NAMES.map((n) => [n, readFileSync(join(web, `queries/${n}.cypher`), "utf8")]));

const t0 = performance.now();
await loadSlice(exec, slice);
const loadMs = performance.now() - t0;
const api = makeApi(exec, queries);

const fail = [];
const t1 = performance.now();
const all = (await api.verdicts()).rows;
const verdictMs = performance.now() - t1;
const got = new Map(all.map((r) => [`${r.child}|${r.ultimate}`, r.verdict]));
const want = new Map(parity.rows.map(([c, u, v]) => [`${c}|${u}`, parity.verdicts[v]]));
let mismatches = 0;
for (const [k, v] of want) if (got.get(k) !== v) { mismatches++; if (fail.length < 10) fail.push([k, v, got.get(k)]); }
const extra = [...got.keys()].filter((k) => !want.has(k)).length;

// every slice entity can be checked on its own, and the single-entity verdict equals the bulk one
let singleBad = 0, singleN = 0;
for (const [k, v] of [...want].filter((_, i) => i % 97 === 0)) {
  const [c] = k.split("|");
  const r = await api.check(c);
  singleN++;
  if (!r || r.verdict !== v) { singleBad++; if (fail.length < 10) fail.push([k, v, r && r.verdict]); }
}

// what-if leaves the graph as it was
const cnt = async () => (await exec("MATCH ()-[r:DIRECT_PARENT]->() RETURN count(r) AS n")).rows[0].n;
const edgesBefore = await cnt();
const chip = slice.chips.find((c) => c.verdict === "LIVE_CONFLICT") || slice.chips[0];
const chk = await api.check(chip.lei);
const parent = chk.row.paths[0]?.[1]?.lei;
const wi = parent ? await api.whatIf(chip.lei, parent) : null;
const edgesAfter = await cnt();
const again = (await api.verdicts()).rows.filter((r) => got.get(`${r.child}|${r.ultimate}`) !== r.verdict).length;

// the page's what-if example: cutting the named owner changes several verdicts, and the graph is restored
const ex = slice.whatIf;
const exBefore = await api.check(ex.lei);
const exRun = await api.whatIf(ex.lei, ex.removed);
const edgesAfterExample = await cnt();
const exOk = !!ex && exRun.changed.length >= 3 && exRun.beforeResult.verdict === exBefore.verdict && edgesAfterExample === edgesBefore;

// "One missing link": suggestions and the add-link what-if equal the native suggest.suggest / add_link numbers
const fx = slice.fixExample;
const sug = await api.suggest(fx.lei);
const sugTop = sug.suggestions.find((x) => x.top === fx.top);
const candsOk = !!sugTop && JSON.stringify(sugTop.candidates.map((c) => c.lei)) === JSON.stringify(fx.candidates) && sugTop.total === fx.total;
const fixRun = await api.addLink(fx.lei, fx.top, fx.parent);
const fixOk = candsOk && fixRun.entitiesBelow === fx.below && fixRun.conflictsBefore === fx.before && fixRun.conflictsAfter === fx.after &&
  fixRun.resolved === fx.resolved && fixRun.newConflicts === fx.new && (await cnt()) === edgesBefore;

// fulltext search finds the group tops
const searchMiss = [];
for (const g of slice.groups) {
  const hits = (await api.search(g.name, 50)).rows.map((r) => r.lei);
  if (!hits.includes(g.lei)) searchMiss.push(g.search);
}

// ranking and the fuzzy-hit rule (same vectors as tests/test_search_rank.py)
const rankBad = [];
const top = async (q) => { const r = await api.search(q, 12); return { ...r, names: r.rows.map((x) => x.name) }; };
const hsbc = await top("HSBC");
if (hsbc.fuzzy || hsbc.names[0] !== "HSBC HOLDINGS PLC") rankBad.push(["HSBC first", hsbc.names.slice(0, 3)]);
for (const q of ["HSBCC", "HSBCC typo"]) {
  const r = await top(q);
  if (!r.fuzzy || r.names[0] !== "HSBC HOLDINGS PLC" || r.names.includes("MYRO AS")) rankBad.push([q, r.names.slice(0, 3)]);
}
const gone = await top("xqzvw");
if (gone.names.length) rankBad.push(["xqzvw", gone.names.slice(0, 3)]);
const fz = await top("glenkeri wnd");
if (!fz.fuzzy || fz.names[0] !== "GLENKERIE WIND FARM LIMITED") rankBad.push(["glenkeri wnd", fz.names.slice(0, 3)]);
for (const [a, b, d] of [["hsbcc", "hsbc", 1], ["alpah", "alpha", 1], ["typo", "myro", 2], ["wnd", "wind", 1], ["", "abc", 3], ["same", "same", 0], ["glenkeri", "glenkerie", 1]])
  if (editDistance(a, b) !== d) rankBad.push(["editDistance", a, b]);
for (const [w, n] of [["ab", 0], ["wnd", 0], ["typo", 1], ["hsbcc", 1], ["siemens", 1], ["glenkeri", 2], ["osterich", 2]])
  if (maxEdits(w) !== n) rankBad.push(["maxEdits", w]);
for (const [t, name, want] of [
  [["hsbcc"], "HSBC HOLDINGS PLC", [5, 1]], [["hsbcc", "typo"], "HSBC HOLDINGS PLC", [5, 1]], [["hsbcc", "typo"], "MYRO AS", null],
  [["hsbcc"], "HUBCO", null], [["glenkeri", "wnd"], "GLENKERIE WIND FARM LIMITED", [8, 1]],
  [["osterich"], "Siemens Aktiengesellschaft Österreich", [8, 2]], [["wnd"], "AIR PRODUCTS AND CHEMICALS", null]])
  if (JSON.stringify(fuzzyCloseness(t, name)) !== JSON.stringify(want)) rankBad.push(["fuzzyCloseness", t, name]);

const summary = {
  slice: { nodes: slice.nodes.length, direct: slice.direct.length, ultimate: slice.ultimate.length },
  children: want.size, mismatches, extraChildrenInWasm: extra, singleChecked: singleN, singleBad,
  loadMs: Math.round(loadMs), allVerdictsMs: Math.round(verdictMs),
  whatIf: wi && { removed: parent, edgesRemoved: wi.removedEdges, below: wi.below, changed: wi.changed.length,
                  before: chk.verdict, after: wi.result.verdict },
  whatIfExample: { ...ex, changed: exRun.changed.length, before: exBefore.verdict, after: exRun.result.verdict, ok: exOk },
  addLinkExample: { ...fx, candidates: undefined, wasm: { below: fixRun.entitiesBelow, before: fixRun.conflictsBefore, after: fixRun.conflictsAfter, resolved: fixRun.resolved, new: fixRun.newConflicts, candidatesMatch: candsOk, total: sugTop && sugTop.total }, ok: fixOk },
  edgesRestored: edgesBefore === edgesAfter, verdictsChangedAfterWhatIf: again,
  searchMiss, rankBad, sample: fail,
};
console.log(JSON.stringify(summary, null, 1));
const ok = mismatches === 0 && extra === 0 && singleBad === 0 && edgesBefore === edgesAfter && again === 0 &&
  searchMiss.length === 0 && rankBad.length === 0 && exOk && fixOk && VERDICTS.length === parity.verdicts.length;
process.exit(ok ? 0 : 1);
