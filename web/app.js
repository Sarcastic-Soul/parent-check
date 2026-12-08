// Parent Check page. The database lives in worker.js; every answer comes from the .cypher files in queries/.
import { ICONS } from "./icons.js";
import { LABELS, LEI_RE, QUERY_NAMES, VERDICTS, makeApi } from "./pc.js";

const $ = (s, r = document) => r.querySelector(s);
const fmt = new Intl.NumberFormat("en-US");
const ms = (x) => (x < 10 ? x.toFixed(1) : Math.round(x).toString()) + " ms";

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
}
function icon(name) {
  const s = h("span", { class: "icon" });
  s.innerHTML = ICONS[name] || "";
  return s;
}
document.querySelectorAll("[data-icon]").forEach((el) => el.replaceChildren(icon(el.dataset.icon)));

/* ---------- database in a worker ---------- */
const worker = new Worker(new URL("./worker.js", import.meta.url), { type: "module" });
let nextId = 1;
const pending = new Map();
const statusEl = $("#status");
worker.onmessage = (ev) => {
  const m = ev.data;
  if (m.progress) return onProgress(m.progress);
  const p = pending.get(m.id);
  if (!p) return;
  pending.delete(m.id);
  m.ok ? p.resolve(m) : p.reject(new Error(m.error));
};
worker.onerror = (e) => {
  statusEl.textContent = "The database failed to start: " + (e.message || "unknown error");
  statusEl.classList.add("bad");
};
const call = (msg) => new Promise((resolve, reject) => {
  const id = nextId++;
  pending.set(id, { resolve, reject });
  worker.postMessage({ id, ...msg });
});
const exec = (cypher, params = null) => call({ op: "exec", cypher, params });

function onProgress(p) {
  const text = {
    wasm: "Loading the Relate engine (WebAssembly)...",
    data: "Downloading the ownership slice...",
    load: `Loading ${p.what === "nodes" ? "entities" : p.what === "indexes" ? "search index" : "links"} into memory...`,
  }[p.stage];
  if (text) statusEl.textContent = text;
}

/* One user action at a time: a what-if briefly removes edges, so nothing else may query meanwhile. */
let chain = Promise.resolve();
const locked = (fn) => (chain = chain.then(fn, fn));

/* ---------- state ---------- */
let api, meta, nodeBy = new Map(), sliceVerdict = new Map(), sliceCounts = {}, queries = {};
let viewToken = 0;
const realVerdict = { lei: null, verdict: null };
const nameOf = (lei) => nodeBy.get(lei)?.name || lei;

/* ---------- small UI parts ---------- */
const badge = (v, { code = true, small = false } = {}) =>
  h("span", { class: "badge" + (small ? " sm" : ""), "data-v": v },
    h("span", { class: "dot", "aria-hidden": "true" }), LABELS[v] || v,
    code && v in LABELS && v !== "NO_ULTIMATE" && v !== "NO_DIRECT" ? h("code", {}, v) : null);

const RULES = {
  OK: "The direct-parent chain ends exactly at the reported ultimate parent.",
  OVERSHOOT: "The reported ultimate parent is on the chain, but it has a parent of its own. The chain runs past it.",
  BENIGN_GAP: "The chain stops at an owner with no LEI (or non-public). That owner names the same ultimate parent, so the records agree.",
  BRANCH_GAP: "The chain stops at an international branch. Its head office is the reported ultimate parent, or chains up to it, so the records agree.",
  STALE: "The reported ultimate parent is not on the chain, and a record on the path is lapsed or retired. Likely an old record.",
  LIVE_CONFLICT: "Every record is live and nothing explains why the reported ultimate parent is not on the chain. A person should look.",
  CYCLE: "Following direct parents leads back to the same entity.",
};

function cypherBlock(name, text, params, took) {
  const p = Object.entries(params || {}).map(([k, v]) => {
    let s = JSON.stringify(v);
    if (s && s.length > 90) s = s.slice(0, 87) + "...";
    return `$${k} = ${s}`;
  }).join("\n");
  return h("details", { class: "cy" },
    h("summary", {}, icon("code"), h("span", { class: "fname" }, name), took != null ? h("span", { class: "took" }, ms(took)) : null),
    p ? h("pre", { class: "params" }, p) : null,
    h("pre", { class: "src" }, text.trim()));
}

/* ---------- chain tree ---------- */
function buildTrie(paths) {
  const root = { kids: new Map() };
  for (const p of paths) {
    let cur = root;
    for (const n of p.slice(1)) {
      if (!cur.kids.has(n.lei)) cur.kids.set(n.lei, { node: n, kids: new Map() });
      cur = cur.kids.get(n.lei);
    }
  }
  return root;
}

function nodeLine(n, o) {
  const notes = [];
  if (o.isUltimate) notes.push(h("span", { class: "tag ult" }, "Reported ultimate parent"));
  if (o.isTop) notes.push(h("span", { class: "tag top" }, o.top.directException
    ? `Top of chain. Reports no direct parent: ${o.top.directException}`
    : "Top of chain. Reports no direct parent"));
  for (const hq of o.top?.branchOf || []) notes.push(h("span", { class: "tag branch" }, "Branch of ",
    h("button", { class: "linkish", type: "button", onclick: () => navigate(hq.lei) }, hq.name || hq.lei),
    ` (${hq.country || "?"})` + (hq.reachesUltimate ? ", leads to the reported ultimate parent" : "")));
  if (o.top && o.top.category === "BRANCH" && !(o.top.branchOf || []).length)
    notes.push(h("span", { class: "tag warn" }, "Registered as a branch, no head office reported"));
  if (n.regStatus && !["ISSUED", "PENDING_TRANSFER", "PENDING_ARCHIVAL"].includes(n.regStatus))
    notes.push(h("span", { class: "tag warn" }, `Registration ${n.regStatus}`));
  return h("div", { class: "nline" },
    h("div", { class: "nmain" },
      o.root ? h("span", { class: "nname static" }, n.name || n.lei)
        : h("button", { class: "nname", type: "button", onclick: () => navigate(n.lei) }, n.name || n.lei),
      h("span", { class: "meta" }, h("code", {}, n.lei), n.country ? ` ${n.country}` : "")),
    notes.length ? h("div", { class: "tags" }, notes) : null,
    o.removable ? h("button", { class: "ghost cut", type: "button", onclick: () => startWhatIf(n.lei, n.name || n.lei) },
      icon("scissors"), "What if this owner is removed?") : null);
}

function renderTree(res, whatIf) {
  const { row } = res;
  const trie = buildTrie(row.paths);
  const topBy = new Map(row.tops.map((t) => [t.lei, t]));
  const ultLei = row.ultimate?.lei;
  const ul = (m, depth) => h("ul", { class: "tree" }, [...m.values()].map((k) => {
    const isTop = topBy.has(k.node.lei);
    return h("li", {},
      h("span", { class: "step", "aria-hidden": "true" }, `${depth} up`),
      nodeLine(k.node, { isUltimate: k.node.lei === ultLei, isTop, top: topBy.get(k.node.lei), removable: true }),
      k.kids.size ? ul(k.kids, depth + 1) : null);
  }));
  const wrap = h("div", { class: "treewrap" },
    h("div", { class: "root" }, nodeLine(row.entity, { root: true })),
    trie.kids.size ? ul(trie.kids, 1)
      : h("p", { class: "none" }, res.verdict === "CYCLE"
        ? "No top owner: the direct parents lead back to this entity."
        : "No direct parent is reported."));
  return wrap;
}

/* ---------- views ---------- */
const summaryView = $("#summaryView");
const entityView = $("#entityView");

function showSummary() {
  viewToken++;
  entityView.hidden = true;
  summaryView.hidden = false;
  history.replaceState(null, "", location.pathname + location.search);
  document.title = "Parent Check: who really owns this company?";
}

function renderSummary() {
  const reg = meta.register;
  const checked = reg.checked;
  const flagged = ["BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT"].reduce((a, v) => a + reg.verdicts[v], 0);
  const sliceTotal = VERDICTS.reduce((a, v) => a + (sliceCounts[v] || 0), 0);
  const max = Math.max(...VERDICTS.filter((v) => v !== "OK").map((v) => reg.verdicts[v]));
  const same = VERDICTS.every((v) => (sliceCounts[v] || 0) === meta.sliceNative[v]);

  const rows = VERDICTS.map((v) => {
    const ex = [...sliceVerdict].filter(([, r]) => r.verdict === v).map(([k]) => k);
    const list = h("ul", { class: "exlist", hidden: true });
    const fill = () => {
      if (list.childElementCount) return;
      for (const lei of ex.slice(0, 8)) list.append(h("li", {},
        h("button", { class: "linkish", type: "button", onclick: () => navigate(lei) }, nameOf(lei)),
        h("span", { class: "meta" }, ` ${nodeBy.get(lei)?.country || ""}`)));
      if (ex.length > 8) list.append(h("li", { class: "meta" }, `and ${fmt.format(ex.length - 8)} more in this slice. Search for any of them.`));
    };
    const btn = h("button", { class: "ghost sm", type: "button", "aria-expanded": "false", onclick: () => {
      const open = list.hidden;
      if (open) fill();
      list.hidden = !open;
      btn.setAttribute("aria-expanded", String(open));
      btn.firstChild.nodeValue = open ? "Hide examples" : "Show examples";
    } }, "Show examples");
    const pct = v === "OK" ? 0 : (reg.verdicts[v] / max) * 100;
    return h("tr", { "data-v": v },
      h("th", { scope: "row" }, badge(v), h("p", { class: "rule" }, RULES[v]), ex.length ? btn : null, list),
      h("td", { class: "num" }, fmt.format(reg.verdicts[v]),
        h("span", { class: "bar", "aria-hidden": "true" }, h("i", { style: `width:${v === "OK" ? 100 : Math.max(pct, 1.5)}%` }))),
      h("td", { class: "num" }, fmt.format(sliceCounts[v] || 0)));
  });

  summaryView.replaceChildren(
    h("h2", { class: "lede" }, `${fmt.format(flagged)} of ${fmt.format(checked)} companies name an ultimate parent that is not on their own ownership chain.`),
    h("p", { class: "sub" }, "Most gaps are harmless. Parent Check sorts every mismatch into a verdict so a person only reads the ones that need it.",
      " GLEIF data published ", h("strong", {}, meta.publishDate), "."),
    h("table", { class: "verdicts" },
      h("caption", { class: "sr" }, "Verdict counts"),
      h("thead", {}, h("tr", {},
        h("th", { scope: "col" }, "Verdict"),
        h("th", { scope: "col", class: "num" }, "Full register", h("small", {}, `Precomputed with native Relate. ${fmt.format(checked)} checked.`)),
        h("th", { scope: "col", class: "num" }, "This page", h("small", {}, `Computed just now in your browser. ${fmt.format(sliceTotal)} checked.`)))),
      h("tbody", {}, rows)),
    h("p", { class: "note" }, h("strong", {}, "About the two columns. "),
      `The page holds a slice: ${fmt.format(meta.nodes.length)} entities, every one involved in a non-OK verdict plus their full chains, five well-known groups and 300 random OK cases. `,
      same ? "Its counts match the native Relate run on the full register for the same entities." : "Its counts differ from the native run.",
      " The slice is not a sample of the register, so compare the columns by row, not by share."));
  summaryView.hidden = false;
}

async function navigate(lei) {
  location.hash = "#/lei/" + lei;
}

async function openEntity(lei, whatIf = null) {
  const token = ++viewToken;
  summaryView.hidden = true;
  entityView.hidden = false;
  entityView.setAttribute("aria-busy", "true");
  await locked(async () => {
    let res, group, loop = null, wi = whatIf;
    try {
      if (wi) {
        wi.data = await api.whatIf(lei, wi.removed);
        res = wi.data.result;
      } else {
        res = await api.check(lei);
        if (res && res.verdict === "CYCLE") loop = (await api.descendants(lei)).rows[0]?.leis || [];
        else if (res) group = await api.group(lei);
      }
    } catch (err) {
      if (token === viewToken) entityView.replaceChildren(h("p", { class: "err" }, "Could not run the check: " + err.message));
      return;
    }
    if (token !== viewToken) return;
    if (!res) {
      entityView.replaceChildren(h("p", { class: "err" }, `${lei} is not in this slice.`), h("button", { class: "ghost", onclick: showSummary }, "Back to the summary"));
      return;
    }
    renderEntity(res, group, wi, loop);
  });
  entityView.removeAttribute("aria-busy");
}

function renderEntity(res, group, wi, loop) {
  const { row } = res;
  const e = row.entity;
  if (!wi) { realVerdict.lei = e.lei; realVerdict.verdict = res.verdict; }
  document.title = `${e.name || e.lei}: Parent Check`;
  const ult = row.ultimate;
  const kids = [];

  kids.push(h("nav", { class: "crumb" }, h("button", { class: "ghost", type: "button", onclick: showSummary }, icon("arrow-counter-clockwise"), "Back to the summary")));
  kids.push(h("header", { class: "ehead" },
    h("h2", { id: "ename", tabindex: "-1" }, e.name || e.lei),
    h("p", { class: "meta" }, h("code", {}, e.lei), e.country ? ` ${e.country}` : "",
      e.regStatus && e.regStatus !== "ISSUED" ? h("span", { class: "tag warn" }, `Registration ${e.regStatus}`) : null)));

  if (wi) {
    const d = wi.data;
    const before = wi.before;
    kids.push(h("section", { class: "whatif", "aria-labelledby": "wiH" },
      h("h3", { id: "wiH" }, icon("scissors"), `What if ${wi.name} is removed from the chain?`),
      h("p", {}, `Its ${d.removedEdges} direct-parent link${d.removedEdges === 1 ? " was" : "s were"} cut in memory, the checks were run again, and the links were put back. `,
        "The chain and verdict below show the result without it."),
      h("p", { class: "delta" }, badge(before.verdict, { code: false, small: true }), h("span", { "aria-label": "becomes" }, " becomes "), badge(res.verdict, { code: false, small: true })),
      h("p", {}, d.below
        ? `${fmt.format(d.below)} ${d.below === 1 ? "entity sits" : "entities sit"} below it in this slice. ${fmt.format(d.changed.length)} ${d.changed.length === 1 ? "gets" : "get"} a different verdict.`
        : "Nothing else in this slice sits below it."),
      d.changed.length ? h("ul", { class: "exlist" }, d.changed.slice(0, 8).map((c) => h("li", {},
        h("button", { class: "linkish", type: "button", onclick: () => navigate(c.child) }, nameOf(c.child)),
        h("span", { class: "meta" }, ` ${c.from || "?"} to ${c.to}`)))) : null,
      d.changed.length > 8 ? h("p", { class: "meta" }, `and ${d.changed.length - 8} more.`) : null,
      h("button", { class: "ghost", type: "button", onclick: () => openEntity(e.lei) }, icon("arrow-counter-clockwise"), "Show the real data again")));
  }

  kids.push(h("section", { class: "verdict", "data-v": res.verdict, "aria-labelledby": "vH" },
    h("h3", { id: "vH", class: "sr" }, "Verdict"),
    badge(res.verdict),
    h("p", { class: "reason" }, res.reason),
    ult ? h("p", { class: "meta" }, "Reported ultimate parent: ",
      h("button", { class: "linkish", type: "button", onclick: () => navigate(ult.lei) }, ult.name || ult.lei), h("code", {}, ` ${ult.lei}`)) : null));

  kids.push(h("section", { class: "chain", "aria-labelledby": "chH" },
    h("h3", { id: "chH" }, icon("tree-structure"), "Direct-parent chain"),
    h("p", { class: "meta" }, "This entity at the top; each level down is the owner one step up the chain."),
    renderTree(res, wi),
    loop ? h("div", { class: "loop" }, h("h4", {}, "Entities caught in the loop"),
      h("ul", { class: "exlist" }, loop.slice(0, 10).map((l) => h("li", {},
        h("button", { class: "linkish", type: "button", onclick: () => navigate(l) }, nameOf(l)), h("code", {}, ` ${l}`))))) : null,
    ult && !row.ultimateOnChain && res.verdict !== "CYCLE" ? h("div", { class: "offchain" },
      h("span", { class: "gap" }, icon("link-break"), "Not connected to the chain above"),
      nodeLine(ult, { isUltimate: true, removable: false }),
      h("p", { class: "meta" }, "The entity reports this as its ultimate parent, but following the direct parents never reaches it.")) : null));

  if (group && group.rows[0] && (group.rows[0].chainCount || group.rows[0].fieldCount)) {
    const g = group.rows[0];
    const list = (title, leis) => leis.length ? h("div", {}, h("h4", {}, title),
      h("ul", { class: "exlist" }, leis.slice(0, 5).map((l) => h("li", {},
        h("button", { class: "linkish", type: "button", onclick: () => navigate(l) }, nameOf(l)))),
      leis.length > 5 ? h("li", { class: "meta" }, `and ${leis.length - 5} more`) : null)) : null;
    kids.push(h("section", { class: "group", "aria-labelledby": "gH" },
      h("h3", { id: "gH" }, icon("buildings"), "Everything owned below this entity"),
      h("p", {}, `${fmt.format(g.chainCount)} entities reach it by walking direct parents. ${fmt.format(g.fieldCount)} name it as their ultimate parent. Counts cover this slice only.`),
      g.onlyChain.length || g.onlyField.length ? h("div", { class: "cols" },
        list("On the chain, but name someone else as ultimate parent", g.onlyChain),
        list("Name it as ultimate parent, but are not on its chain", g.onlyField)) : null));
  }

  const ran = [
    ["check.cypher", queries.check, wi ? null : { lei: e.lei }, res.ms.check],
    ["verdicts.cypher", queries.verdicts, { live: "[ISSUED, PENDING_TRANSFER, PENDING_ARCHIVAL, '']", leis: [e.lei] }, res.ms.verdicts],
  ];
  if (group) ran.push(["group.cypher", queries.group, { lei: e.lei }, group.ms]);
  if (loop) ran.push(["descendants.cypher", queries.descendants, { lei: e.lei }, null]);
  const blocks = ran.map(([n, t, p, took]) => cypherBlock(n, t, p || { lei: e.lei }, took));
  if (wi) for (const s of wi.data.stmts) blocks.push(cypherBlock("what-if step", s.cypher, null, s.ms));
  kids.push(h("section", { class: "how", "aria-labelledby": "hH" },
    h("h3", { id: "hH" }, icon("code"), "The Cypher behind this answer"),
    h("p", { class: "meta" }, "These are the same files the command line and agent tools use. Open one to read it.",
      wi ? " The what-if has no transaction in the browser build, so it deletes and re-creates the links with plain statements." : ""),
    blocks));

  entityView.replaceChildren(...kids);
  $("#ename").focus({ preventScroll: false });
}

async function startWhatIf(removedLei, name) {
  const lei = currentLei();
  if (!lei) return;
  // The "before" verdict is the real one, not an earlier what-if.
  const before = { verdict: realVerdict.lei === lei ? realVerdict.verdict : "OK" };
  await openEntity(lei, { removed: removedLei, name, before });
}

const currentLei = () => (location.hash.match(/^#\/lei\/([A-Z0-9]{20})$/) || [])[1];

/* ---------- search ---------- */
const input = $("#q");
const resultsEl = $("#results");
const hintEl = $("#searchHint");
let searchSeq = 0, timer = null;

function rank(text, rows) {
  const t = text.trim().toLowerCase();
  return rows
    .map((r) => ({ r, k: [(r.name || "").toLowerCase().startsWith(t) ? 0 : 1, (r.name || "").length] }))
    .sort((a, b) => a.k[0] - b.k[0] || a.k[1] - b.k[1])
    .map((x) => x.r);
}

async function runSearch() {
  const text = input.value.trim();
  const seq = ++searchSeq;
  if (!text) { resultsEl.hidden = true; hintEl.hidden = true; return; }
  if (LEI_RE.test(text.toUpperCase())) {
    resultsEl.hidden = true;
    hintEl.hidden = false;
    hintEl.textContent = nodeBy.has(text.toUpperCase()) ? "Press Enter to open this LEI." : "That LEI is not in this slice.";
    return;
  }
  const res = await locked(() => api.search(text, 60));
  if (seq !== searchSeq) return;
  const rows = rank(text, res.rows).slice(0, 12);
  resultsEl.replaceChildren(...rows.map((r) => {
    const v = sliceVerdict.get(r.lei);
    return h("li", {}, h("button", { type: "button", class: "hit", onclick: () => navigate(r.lei) },
      h("span", { class: "hname" }, r.name || r.lei),
      h("span", { class: "meta" }, h("code", {}, r.lei), r.country ? ` ${r.country}` : ""),
      v ? badge(v.verdict, { code: false, small: true }) : h("span", { class: "meta" }, "No check: no parent pair reported")));
  }));
  resultsEl.hidden = !rows.length;
  hintEl.hidden = !!rows.length;
  hintEl.textContent = rows.length ? "" : `No entity in this slice matches "${text}". The slice holds ${fmt.format(meta.nodes.length)} entities, not the whole register.`;
  hintEl.hidden = !!rows.length;
}

$("#searchForm").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const t = input.value.trim().toUpperCase();
  if (LEI_RE.test(t) && nodeBy.has(t)) return navigate(t);
  const first = resultsEl.querySelector(".hit");
  if (first) first.click();
});
input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(runSearch, 120); });

/* ---------- boot ---------- */
function route() {
  const lei = currentLei();
  if (lei && api) openEntity(lei);
  else if (api) showSummary();
}
window.addEventListener("hashchange", route);

(async function boot() {
  try {
    const init = await call({ op: "init" });
    meta = init.meta;
    const fi = Object.fromEntries(meta.fields.map((f, i) => [f, i]));
    for (const n of meta.nodes) nodeBy.set(n[fi.lei], { lei: n[0], name: n[fi.name], country: n[fi.country], regStatus: n[fi.regStatus] });
    queries = Object.fromEntries(await Promise.all(QUERY_NAMES.map(async (n) => [n, await (await fetch(`queries/${n}.cypher`)).text()])));
    api = makeApi(async (c, p) => exec(c, p), queries);

    const t = performance.now();
    const all = await api.verdicts();
    const verdictMs = performance.now() - t;
    for (const r of all.rows) sliceVerdict.set(r.child, r);
    for (const r of all.rows) sliceCounts[r.verdict] = (sliceCounts[r.verdict] || 0) + 1;

    $("#pubDate").textContent = meta.publishDate;
    const secs = (init.timings.total / 1000).toFixed(1);
    statusEl.replaceChildren(
      h("strong", {}, `${fmt.format(meta.nodes.length)} entities`),
      ` loaded in ${secs} s. All ${fmt.format(all.rows.length)} checks ran in ${(verdictMs / 1000).toFixed(1)} s. ${(init.bytes / 1e6).toFixed(1)} MB of data, in memory, in this tab.`);
    statusEl.dataset.ready = "true";
    window.__pc = { api, loadMs: init.timings.total, verdictMs };

    // examples
    $("#chips").replaceChildren(...meta.chips.map((c) => h("li", {},
      h("button", { type: "button", class: "chip", onclick: () => navigate(c.lei) },
        badge(c.verdict, { code: false, small: true }),
        h("span", { class: "cname" }, c.label),
        h("span", { class: "meta" }, `${c.country}, reports ${c.ultimate} as ultimate parent`)))));
    $("#groups").replaceChildren(...meta.groups.map((g) => h("li", {},
      h("button", { type: "button", class: "chip", onclick: () => navigate(g.lei) },
        h("span", { class: "cname" }, g.name),
        h("span", { class: "meta" }, `${g.country}, ${fmt.format(g.inSlice)} entities below it`)))));

    input.disabled = false;
    renderSummary();
    route();
  } catch (err) {
    statusEl.textContent = "The database failed to start: " + err.message;
    statusEl.classList.add("bad");
    console.error(err);
  }
})();
