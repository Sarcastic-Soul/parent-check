// Dedicated worker: owns the Relate WASM instance (in memory) and runs Cypher for the page.
// Messages in:  {id, op: "init"} | {id, op: "exec", cypher, params}
// Messages out: {id, ok, ...} per request, and {progress: {...}} while loading.
import init, { RelateDb } from "./vendor/relate.js";
import { loadSlice } from "./pc.js";

let db = null;

function exec(cypher, params = null) {
  const t = performance.now();
  const env = JSON.parse(db.execute(cypher, params ? JSON.stringify(params) : null));
  const ms = performance.now() - t;
  if (env.error) throw new Error(env.error);
  return { columns: env.columns, rows: env.rows, ms };
}

async function start() {
  const t0 = performance.now();
  const say = (stage, extra = {}) => postMessage({ progress: { stage, t: performance.now() - t0, ...extra } });
  say("wasm");
  await init({ module_or_path: new URL("./vendor/relate_bg.wasm", import.meta.url) });
  const tWasm = performance.now() - t0;
  say("data");
  const res = await fetch("./data/slice.json");
  const bytes = Number(res.headers.get("content-length")) || 0;
  say("data", { bytes });
  const slice = await res.json();
  const tData = performance.now() - t0;
  // Early peek so the page can show the examples and the full-register numbers while the database loads.
  say("meta", { bytes, early: { publishDate: slice.publishDate, register: slice.register, chips: slice.chips,
    groups: slice.groups, whatIf: slice.whatIf, fixExample: slice.fixExample, entities: slice.nodes.length } });
  db = new RelateDb();
  await loadSlice(async (c, p) => exec(c, p), slice, (what, done, total) => say("load", { what, done, total }));
  const tLoad = performance.now() - t0;
  const { direct, ultimate, ...meta } = slice;
  return { meta, direct, edges: { direct: direct.length, ultimate: ultimate.length }, timings: { wasm: tWasm, data: tData, total: tLoad }, bytes };
}

self.onmessage = async (ev) => {
  const { id, op, cypher, params } = ev.data;
  try {
    if (op === "init") postMessage({ id, ok: true, ...(await start()) });
    else if (op === "exec") postMessage({ id, ok: true, ...exec(cypher, params) });
  } catch (err) {
    postMessage({ id, ok: false, error: String(err && err.message || err) });
  }
};
