// Parent Check page. The database lives in worker.js; every answer comes from the .cypher files in queries/.
import { ICONS } from "./icons.js";
import { chainGraph, cycleGraph, groupGraph, historyGraph, historyLayout } from "./graph.js";
import { GROUPS, LABELS, LEI_RE, QUERY_NAMES, VERDICTS, exc, makeApi, searchTokens } from "./pc.js";

const $ = (s, r = document) => r.querySelector(s);
const fmt = new Intl.NumberFormat("en-US");
const ms = (x) => (x < 10 ? x.toFixed(1) : Math.round(x).toString()) + " ms";
const cap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : t);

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
worker.onerror = (e) => fail(e.message || "unknown error");
function fail(msg) {
  statusEl.textContent = "The database failed to start: " + msg;
  statusEl.classList.add("bad");
  $("#loadTitle").textContent = "The database could not start.";
}
const call = (msg) => new Promise((resolve, reject) => {
  const id = nextId++;
  pending.set(id, { resolve, reject });
  worker.postMessage({ id, ...msg });
});
const exec = (cypher, params = null) => call({ op: "exec", cypher, params });

/* ---------- loading card ---------- */
const STEP_ORDER = ["wasm", "data", "nodes", "links", "indexes", "checks"];
const relTotals = {};
function setStep(key, detail = "") {
  const at = STEP_ORDER.indexOf(key);
  document.querySelectorAll("#steps li").forEach((li) => {
    const i = STEP_ORDER.indexOf(li.dataset.k);
    li.className = i < at ? "done" : i === at ? "active" : "";
    if (i === at) li.querySelector(".dt").textContent = detail;
    else if (i < at && !li.querySelector(".dt").dataset.keep) li.querySelector(".dt").textContent = "";
  });
}
function onProgress(p) {
  if (p.stage === "wasm") setStep("wasm");
  else if (p.stage === "data") {
    setStep("data", p.bytes ? `${(p.bytes / 1e6).toFixed(1)} MB` : "");
    if (p.bytes) $("#loadTitle").textContent = `Loading ${(p.bytes / 1e6).toFixed(1)} MB of ownership data into your browser...`;
  } else if (p.stage === "meta") {
    earlyMeta = p.early;
    renderEarly();
  } else if (p.stage === "load") {
    if (p.what === "nodes") setStep("nodes", `${fmt.format(p.done)} of ${fmt.format(p.total)}`);
    else if (p.what === "indexes") setStep("indexes");
    else {
      relTotals[p.what] = [p.done, p.total];
      const [d, t] = Object.values(relTotals).reduce((a, x) => [a[0] + x[0], a[1] + x[1]], [0, 0]);
      setStep("links", `${fmt.format(d)} links`);
    }
  }
}

/* One user action at a time: a what-if briefly removes edges, so nothing else may query meanwhile. */
let chain = Promise.resolve();
const locked = (fn) => (chain = chain.then(fn, fn));

/* ---------- state ---------- */
let api, meta, earlyMeta = null, nodeBy = new Map(), sliceVerdict = new Map(), sliceCounts = {}, queries = {};
let upMap = new Map(), downMap = new Map();
let viewToken = 0, ready = false;
const nameOf = (lei) => nodeBy.get(lei)?.name || lei;
const plainV = (v) => LABELS[v] || v;
const lowerFirst = (t) => (t ? t[0].toLowerCase() + t.slice(1) : t);

/* ---------- small UI parts ---------- */
const badge = (v, { code = false, small = false } = {}) =>
  h("span", { class: "badge" + (small ? " sm" : ""), "data-v": v },
    h("span", { class: "dot", "aria-hidden": "true" }), LABELS[v] || v,
    code && v in LABELS && v !== "NO_ULTIMATE" && v !== "NO_DIRECT" ? h("code", {}, v) : null);

const RULES = {
  OK: "The chain of direct parents ends exactly at the ultimate parent the company reports.",
  OVERSHOOT: "The reported ultimate parent is on the chain, but it has a parent of its own, so the chain runs past it.",
  BENIGN_GAP: "The chain stops at an owner with no ID, or one that keeps its parent private. That owner names the same ultimate parent, so the records agree.",
  BRANCH_GAP: "The chain stops at a branch in another country. Its head office is the reported ultimate parent, or leads up to it, so the records agree.",
  STALE: "The reported ultimate parent is not on the chain, and a record on the way is lapsed or retired. Most likely an old record.",
  LIVE_CONFLICT: "Every record is current and nothing explains why the reported ultimate parent is not on the chain. A person should look.",
  CYCLE: "Following the direct parents leads back to the same company.",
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

const leiTerm = () => h("abbr", { title: "Legal Entity Identifier: the 20-character global company ID" }, "LEI");

/* ---------- text version of the chain (fallback for the picture) ---------- */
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
    ? `Top of chain: ${exc(o.top.directException)}`
    : "Top of chain: reports no parent"));
  for (const hq of o.top?.branchOf || []) notes.push(h("span", { class: "tag branch" }, "Branch of ",
    h("a", { class: "linkish", href: "#/lei/" + hq.lei }, hq.name || hq.lei),
    ` (${hq.country || "?"})` + (hq.reachesUltimate ? ", leads to the reported ultimate parent" : "")));
  if (o.top && o.top.category === "BRANCH" && !(o.top.branchOf || []).length)
    notes.push(h("span", { class: "tag warn" }, "Registered as a branch, no head office reported"));
  if (n.regStatus && !["ISSUED", "PENDING_TRANSFER", "PENDING_ARCHIVAL"].includes(n.regStatus))
    notes.push(h("span", { class: "tag warn" }, `Registration ${n.regStatus}`));
  return h("div", { class: "nline" },
    h("div", { class: "nmain" },
      o.root ? h("span", { class: "nname static" }, n.name || n.lei)
        : h("a", { class: "nname", href: "#/lei/" + n.lei }, n.name || n.lei),
      h("span", { class: "meta" }, h("code", {}, n.lei), n.country ? ` ${n.country}` : "")),
    notes.length ? h("div", { class: "tags" }, notes) : null);
}

function renderTree(res) {
  const { row } = res;
  const trie = buildTrie(row.paths);
  const topBy = new Map(row.tops.map((t) => [t.lei, t]));
  const ultLei = row.ultimate?.lei;
  const ul = (m, depth) => h("ul", { class: "tree" }, [...m.values()].map((k) => {
    const isTop = topBy.has(k.node.lei);
    return h("li", {},
      h("span", { class: "step", "aria-hidden": "true" }, `${depth} up`),
      nodeLine(k.node, { isUltimate: k.node.lei === ultLei, isTop, top: topBy.get(k.node.lei) }),
      k.kids.size ? ul(k.kids, depth + 1) : null);
  }));
  return h("div", { class: "treewrap" },
    h("div", { class: "root" }, nodeLine(row.entity, { root: true })),
    trie.kids.size ? ul(trie.kids, 1)
      : h("p", { class: "none" }, res.verdict === "CYCLE"
        ? "No top owner: the direct parents lead back to this company."
        : "No direct parent is reported."),
    row.ultimate && !row.ultimateOnChain && res.verdict !== "CYCLE" ? h("div", { class: "offchain" },
      h("span", { class: "gap" }, icon("link-break"), "Reported, but not connected to the chain"),
      nodeLine(row.ultimate, { isUltimate: true }),
      h("p", { class: "meta" }, "The company reports this as its ultimate parent, but following the direct parents never reaches it.")) : null);
}

/* ---------- search box lives in the hero on the start page and in the header elsewhere ---------- */
const form = $("#searchForm");
function mountSearch(where) {
  const slot = where === "head" ? $("#slotHead") : $("#slotHero");
  if (form.parentElement !== slot) slot.append(form);
  form.classList.toggle("compact", where === "head");
}

/* ---------- views ---------- */
const summaryView = $("#summaryView");
const entityView = $("#entityView");

function showSummary() {
  viewToken++;
  entityView.hidden = true;
  summaryView.hidden = false;
  mountSearch("hero");
  document.title = "Parent Check: who really owns this company?";
  resultsEl.hidden = true;
  window.scrollTo(0, 0);
}

/** Things we can show once the page has read the data file, before the database is ready. */
function renderEarly() {
  const m = earlyMeta;
  $("#pubDate").textContent = m.publishDate;
  renderDemos(m);
  renderStats();
  renderMore(m);
}

const chipFor = (m, v) => m.chips.find((c) => c.verdict === v);
const DEMOS = [
  { v: "LIVE_CONFLICT", title: "An unexplained conflict", text: (c) => `Reports ${c.ultimate} as its top owner, but its chain of owners never gets there.` },
  { v: "BRANCH_GAP", title: "A branch gap", text: (c) => `Reports ${c.ultimate} as its top owner. Its chain stops at a branch, and the branch's head office explains the gap.` },
  { v: "CYCLE", title: "An ownership loop", text: () => "Following its owners leads back to the company itself. The chain goes round in a circle." },
];

function renderDemos(m) {
  const fx = m.fixExample;
  const fixDemo = fx ? h("li", {}, h("a", { class: "demo", href: `#/lei/${fx.lei}/link/${fx.top}/${fx.parent}`, "data-v": "OK" },
    h("span", { class: "dtitle" }, h("span", { class: "dot", "aria-hidden": "true" }), "One missing link, " + fx.resolved + " fixes"),
    h("span", { class: "dname" }, fx.name),
    h("span", { class: "dtext" }, `Its chain stops at ${fx.topName}. Link that one company to ${fx.parentName} and ${fx.resolved} of the ${fx.before} conflicts below it go away.`),
    h("span", { class: "dgo" }, "Test the link", icon("arrow-right")))) : null;
  $("#demoList").replaceChildren(...DEMOS.map((d) => {
    const c = chipFor(m, d.v);
    if (!c) return null;
    return h("li", {}, h("a", { class: "demo", href: "#/lei/" + c.lei, "data-v": d.v },
      h("span", { class: "dtitle" }, h("span", { class: "dot", "aria-hidden": "true" }), d.title),
      h("span", { class: "dname" }, c.label),
      h("span", { class: "dtext" }, d.text(c)),
      h("span", { class: "dgo" }, "Open this case", icon("arrow-right"))));
  }), fixDemo);
}

function renderMore(m) {
  const more = $("#more");
  const others = m.chips.filter((c) => !DEMOS.some((d) => d.v === c.verdict));
  const w = m.whatIf;
  more.replaceChildren(
    h("h2", { id: "moreH" }, "More to try"),
    h("div", { class: "morecols" },
      h("div", {},
        h("h3", {}, "More kinds of gap"),
        h("ul", { class: "plain" }, others.map((c) => h("li", {},
          h("a", { class: "chip", href: "#/lei/" + c.lei },
            badge(c.verdict, { small: true }),
            h("span", { class: "cname" }, c.label),
            h("span", { class: "meta" }, `${c.country}. Reports ${c.ultimate} as top owner.`)))))),
      h("div", {},
        h("h3", {}, "Big groups"),
        h("ul", { class: "plain" }, m.groups.map((g) => h("li", {},
          h("a", { class: "chip", href: "#/lei/" + g.lei },
            h("span", { class: "cname" }, g.name),
            h("span", { class: "meta" }, `${g.country}. ${fmt.format(g.inSlice)} companies below it.`)))))),
      w ? h("div", {},
        h("h3", {}, "A what-if test"),
        h("p", { class: "meta" }, "Cut one owner out of a chain and watch the checks run again."),
        h("a", { class: "chip whatif-chip", href: `#/lei/${w.lei}/without/${w.removed}` },
          h("span", { class: "cname" }, icon("scissors"), "Cut an owner out of HSBC's chain"),
          h("span", { class: "meta" }, "See how many companies below it change verdict."))) : null));
  more.hidden = false;
}

function renderStats() {
  const reg = (earlyMeta || meta).register;
  const checked = reg.checked;
  const rv = reg.verdicts;
  const flagged = ["BENIGN_GAP", "BRANCH_GAP", "STALE", "LIVE_CONFLICT"].reduce((a, v) => a + rv[v], 0);
  const explained = flagged - rv.LIVE_CONFLICT;
  const sliceTotal = VERDICTS.reduce((a, v) => a + (sliceCounts[v] || 0), 0);
  const loaded = !!sliceTotal;
  const entities = (earlyMeta || meta).entities ?? meta?.nodes.length;
  const sum = (src, vs) => vs.reduce((a, v) => a + (src[v] || 0), 0);

  const groups = GROUPS.map((g) => {
    const rows = g.verdicts.map((v) => {
      const ex = [...sliceVerdict].filter(([, r]) => r.verdict === v).map(([k]) => k);
      const list = h("ul", { class: "exlist" });
      const det = h("details", { class: "vrow", "data-v": v });
      det.addEventListener("toggle", () => {
        if (!det.open || list.childElementCount) return;
        if (!ex.length) { list.append(h("li", { class: "meta" }, loaded ? "None in this demo." : "Still loading.")); return; }
        for (const lei of ex.slice(0, 8)) list.append(h("li", {},
          h("a", { class: "linkish", href: "#/lei/" + lei }, nameOf(lei)),
          h("span", { class: "meta" }, ` ${nodeBy.get(lei)?.country || ""}`)));
        if (ex.length > 8) list.append(h("li", { class: "meta" }, `and ${fmt.format(ex.length - 8)} more in this demo. Search for any of them.`));
      });
      det.append(
        h("summary", {}, badge(v),
          h("span", { class: "n", "data-col": "full" }, fmt.format(rv[v])),
          h("span", { class: "n dn" + (loaded ? "" : " wait"), "data-col": "demo" }, loaded ? fmt.format(sliceCounts[v] || 0) : "...")),
        h("div", { class: "vbody" },
          h("p", { class: "rule" }, RULES[v]),
          h("p", { class: "meta" }, "Technical name: ", h("code", {}, v)),
          ex.length || !loaded ? h("p", { class: "meta" }, "Examples in this demo:") : null, list));
      return det;
    });
    const demoSum = sum(sliceCounts, g.verdicts);
    return h("section", { class: "grp", "data-g": g.id, "aria-labelledby": "g-" + g.id },
      h("header", {},
        h("h3", { id: "g-" + g.id }, g.title),
        h("p", { class: "gb" }, g.blurb),
        h("p", { class: "big" }, fmt.format(sum(rv, g.verdicts)), h("small", {}, ` of ${fmt.format(checked)}`))),
      h("div", { class: "colhead", "aria-hidden": "true" }, h("span", {}, "Case"), h("span", {}, "Full register"), h("span", {}, "In this demo")),
      rows);
  });

  const same = loaded && meta && VERDICTS.every((v) => (sliceCounts[v] || 0) === meta.sliceNative[v]);
  $("#stats").replaceChildren(
    h("h2", { class: "lede", id: "statsH" }, `${fmt.format(flagged)} of ${fmt.format(checked)} companies name an ultimate parent that is not on their own chain. Most of those gaps are explained.`),
    h("p", { class: "sub" }, `${fmt.format(explained)} have a clear reason, such as a parent that is not made public or a branch abroad. Only ${fmt.format(rv.LIVE_CONFLICT + rv.CYCLE)} need a person to look: ${fmt.format(rv.LIVE_CONFLICT)} unexplained conflicts and ${fmt.format(rv.CYCLE)} ownership loops. ` ,
      "Data from GLEIF, published ", h("strong", {}, (earlyMeta || meta).publishDate), "."),
    h("p", { class: "colnote" }, h("strong", {}, "Two sets of numbers. "),
      `Full register: all ${fmt.format(checked)} companies, checked ahead of time. In this demo: the ${loaded ? fmt.format(sliceTotal) : "smaller set of"} companies loaded into this page, checked just now in your browser.`),
    h("div", { class: "tri" }, groups),
    h("p", { class: "note" },
      `This page holds ${fmt.format(entities)} of the register's ${fmt.format(reg.entities)} entities: everyone involved in a gap, their whole chains, five big groups and 300 random matching cases. `,
      loaded ? (same ? "For those companies every verdict matches the full run exactly. " : "Some verdicts differ from the full run. ") : "",
      "It is not a fair sample, so compare the columns row by row, not as shares."));
}

function unknownCard(raw) {
  const m = earlyMeta || meta;
  const shown = raw.length > 40 ? raw.slice(0, 40) + "..." : raw;
  const looksRight = LEI_RE.test(raw);
  entityView.replaceChildren(
    h("nav", { class: "crumb" }, h("a", { class: "ghost", href: "#/" }, icon("arrow-counter-clockwise"), "Back to the start")),
    h("section", { class: "unknown" },
      h("h2", { tabindex: "-1", id: "ename" }, "We do not have that company here"),
      h("p", { class: "big-p" }, h("code", {}, shown), looksRight
        ? " looks like a valid LEI, but it is not among the companies loaded in this demo."
        : " does not look like a LEI. A LEI is 20 letters and digits."),
      h("p", {}, `This demo holds ${fmt.format(m.entities ?? meta.nodes.length)} of the register's ${fmt.format(m.register.entities)} companies, the ones involved in gaps plus a few big groups. Search by name above, or open a case:`),
      h("ul", { class: "plain unk-list" }, DEMOS.map((d) => chipFor(m, d.v)).filter(Boolean).map((c) => h("li", {},
        h("a", { class: "chip", href: "#/lei/" + c.lei }, badge(c.verdict, { small: true }), h("span", { class: "cname" }, c.label),
          h("span", { class: "meta" }, `${c.country}`)))))));
  entityView.hidden = false;
  summaryView.hidden = true;
  mountSearch("head");
  $("#ename").focus({ preventScroll: true });
}

async function openEntity(lei, whatIf = null, link = null) {
  const token = ++viewToken;
  summaryView.hidden = true;
  entityView.hidden = false;
  mountSearch("head");
  entityView.setAttribute("aria-busy", "true");
  if (!nodeBy.has(lei)) { unknownCard(lei); entityView.removeAttribute("aria-busy"); return; }
  await locked(async () => {
    let res, group, loop = null, below = null, wi = whatIf, sug = null, lt = link;
    try {
      if (lt) {
        lt.data = await api.addLink(lei, lt.top, lt.parent);
        res = lt.data.beforeResult;
        if (res.verdict === "LIVE_CONFLICT") sug = await api.suggest(lei);
      } else if (wi) {
        wi.data = await api.whatIf(lei, wi.removed);
        res = wi.data.result;
      } else {
        res = await api.check(lei);
        if (res && res.verdict === "CYCLE") loop = (await api.descendants(lei)).rows[0]?.leis || [];
        else if (res) {
          group = await api.group(lei);
          const g = group.rows[0];
          if (g && g.chainCount > 1) below = (await api.descendants(lei)).rows[0]?.leis || [];
          if (res.verdict === "LIVE_CONFLICT") sug = await api.suggest(lei);
        }
      }
    } catch (err) {
      if (token === viewToken) entityView.replaceChildren(h("p", { class: "err" }, "Could not run the check: " + err.message));
      return;
    }
    if (token !== viewToken) return;
    if (!res) { unknownCard(lei); return; }
    const hist = await histPromise;
    renderEntity(res, group, wi, loop, below, { sug, lt, hist });
  });
  entityView.removeAttribute("aria-busy");
}

/* pictures */
function figure(g, caption, extra) {
  return h("figure", { class: "pic" + (extra ? " " + extra : "") },
    h("div", { class: "scroll", tabindex: "0", role: "group", "aria-label": caption }, g.svg), h("figcaption", {}, caption));
}

function legend(res) {
  if (res.verdict === "CYCLE") return h("ul", { class: "legend", "aria-label": "How to read the picture" },
    h("li", { class: "lg-company" }, h("i", { "aria-hidden": "true" }), "The company you are checking"),
    h("li", {}, h("i", { "aria-hidden": "true" }), "A company in the loop"),
    h("li", { class: "lg-loop" }, h("i", { "aria-hidden": "true" }), "Each arrow points to a direct parent. Following them leads back to the start."));
  const items = [
    ["lg-company", "The company you are checking"],
    ["lg-owner", "An owner on its chain. Arrows point at the owner."],
    ["lg-ult", "The ultimate parent the company reports"],
  ];
  if (res.row.tops.some((t) => (t.branchOf || []).length)) items.push(["lg-branch", "A branch's head office, in another country"]);
  if (res.row.ultimate && !res.row.ultimateOnChain && res.verdict !== "CYCLE") items.push(["lg-miss", "Reported, but no chain of owners reaches it"]);
  return h("ul", { class: "legend", "aria-label": "How to read the picture" }, items.map(([c, t]) => h("li", { class: c }, h("i", { "aria-hidden": "true" }), t)));
}

function cutButtons(res, lei, onlyNames = true) {
  const owners = [];
  const seen = new Set();
  for (const p of res.row.paths) for (const n of p.slice(1)) if (!seen.has(n.lei)) { seen.add(n.lei); owners.push(n); }
  if (!owners.length) return null;
  return h("div", { class: "cutbox" },
    h("h4", {}, icon("scissors"), "What if one owner dropped out?"),
    h("p", { class: "meta" }, "Cut an owner out of the chain, re-run the checks, and see who else changes."),
    h("ul", { class: "plain" }, owners.slice(0, 6).map((n) => h("li", {},
      h("a", { class: "ghost sm", href: `#/lei/${lei}/without/${n.lei}` }, "Cut ", h("strong", {}, n.name || n.lei))))));
}

function whatIfSection(res, wi, lei) {
  const d = wi.data;
  const before = d.beforeResult;
  const removed = nodeBy.get(wi.removed);
  const layoutPaths = before.row.paths;
  const gb = chainGraph(before, { layoutPaths, removed: wi.removed, showVerdict: true });
  const ga = chainGraph(res, { layoutPaths, removed: wi.removed, ghost: true, showVerdict: true });
  const pairs = new Map();
  for (const c of d.changed) { const k = `${c.from}|${c.to}`; pairs.set(k, (pairs.get(k) || 0) + 1); }
  const top = [...pairs].sort((a, b) => b[1] - a[1]);
  const sec = h("section", { class: "whatif", "aria-labelledby": "wiH" },
    h("h3", { id: "wiH" }, icon("scissors"), `What if ${wi.name} dropped out?`),
    h("p", { class: "wi-lead" }, d.changed.length
      ? [h("strong", {}, fmt.format(d.changed.length)), ` ${d.changed.length === 1 ? "company" : "companies"} below ${wi.name} would get a different verdict.`]
      : `No other company below ${wi.name} would get a different verdict.`),
    top.length ? h("ul", { class: "wi-sum" }, top.slice(0, 4).map(([k, n]) => {
      const [from, to] = k.split("|");
      return h("li", {}, h("strong", {}, fmt.format(n)), " go from ", badge(from, { small: true }), " to ", badge(to, { small: true }));
    })) : null,
    h("div", { class: "wi-pair" },
      figure(gb, "Before: the real chain", "wi-fig"),
      figure(ga, "After: the owner is cut", "wi-fig")),
    h("p", { class: "meta wi-how" }, `We cut ${d.removedEdges} direct-parent ${d.removedEdges === 1 ? "link" : "links"} in memory, ran the checks again on the ${fmt.format(d.below)} ${d.below === 1 ? "company" : "companies"} below it, then put the links back.`),
    d.changed.length ? h("details", { class: "wi-list" },
      h("summary", {}, `See the first ${Math.min(d.changed.length, 12)} of ${fmt.format(d.changed.length)} that change`),
      h("ul", { class: "exlist" }, d.changed.slice(0, 12).map((c) => h("li", {},
        h("a", { class: "linkish", href: "#/lei/" + c.child }, nameOf(c.child)),
        h("span", { class: "meta" }, ` ${plainV(c.from)}, then ${lowerFirst(plainV(c.to))}`))))) : null,
    h("a", { class: "ghost", href: "#/lei/" + lei }, icon("arrow-counter-clockwise"), "Show the real data again"));
  return sec;
}


/* ---------- suggested fixes ---------- */
function fixSection(sug, e) {
  return h("section", { class: "fix", "aria-labelledby": "fixH" },
    h("h3", { id: "fixH" }, icon("link-break"), "How could this be fixed?"),
    h("p", { class: "meta fix-note" }, "These are candidates, not answers. \"Test this link\" adds the link in memory, re-runs the checks, and takes it out again. Nothing is saved."),
    sug.suggestions.map((s) => h("div", { class: "fixblock" },
      h("p", { class: "fix-lead" }, "The chain stops at ", h("a", { class: "linkish", href: "#/lei/" + s.top }, s.topName || s.top),
        s.topException ? ` (${exc(s.topException)})` : "", ". It could be linked to a company in the group of ",
        h("a", { class: "linkish", href: "#/lei/" + s.ultimate }, s.ultimateName || s.ultimate), "."),
      h("p", { class: "meta" }, `${fmt.format(s.total)} ${s.total === 1 ? "candidate" : "candidates"} among the companies in this demo; the first ${s.candidates.length} are listed. ` +
        "Order: the ultimate parent first, then fewest steps up to it, then name. That order is a tie-break, not a ranking of how likely each one is."),
      h("ol", { class: "cands" }, s.candidates.map((c) => h("li", {},
        h("div", {}, h("a", { class: "cname linkish", href: "#/lei/" + c.lei }, c.name || c.lei), h("span", { class: "meta" }, ` ${c.country || ""}`),
          h("p", { class: "meta" }, c.depth_to_U === 0 ? "This is the reported ultimate parent. Link the chain top straight to it."
            : `Reports ${s.ultimateName || "it"} as ultimate parent and chains up to it in ${c.depth_to_U} ${c.depth_to_U === 1 ? "step" : "steps"}.`)),
        h("a", { class: "ghost sm", href: `#/lei/${e.lei}/link/${s.top}/${c.lei}` }, icon("tree-structure"), "Test this link")))))));
}

function linkSection(lt, lei) {
  const d = lt.data;
  const top = nodeBy.get(lt.top), parent = nodeBy.get(lt.parent);
  const layoutPaths = d.afterResult.row.paths;
  const gb = chainGraph(d.beforeResult, { layoutPaths, ghost: true, showVerdict: true });
  const ga = chainGraph(d.afterResult, { layoutPaths, newEdge: { from: lt.top, to: lt.parent }, showVerdict: true });
  const topName = top?.name || lt.top, parentName = parent?.name || lt.parent;
  return h("section", { class: "whatif linktest", "aria-labelledby": "ltH" },
    h("h3", { id: "ltH" }, icon("tree-structure"), "Testing one link"),
    h("p", { class: "wi-lead" }, `Link ${topName} to ${parentName}: it resolves `, h("strong", {}, fmt.format(d.resolved)),
      ` of ${fmt.format(d.conflictsBefore)} ${d.conflictsBefore === 1 ? "conflict" : "conflicts"} below ${topName}, `, h("strong", {}, fmt.format(d.newConflicts)), " new."),
    h("p", { class: "wi-sum2" }, `${fmt.format(d.conflictsAfter)} ${d.conflictsAfter === 1 ? "conflict is" : "conflicts are"} left. This company goes from `,
      badge(d.beforeResult.verdict, { small: true }), " to ", badge(d.afterResult.verdict, { small: true }), "."),
    h("div", { class: "wi-pair" },
      figure(gb, "Before: the real chain", "wi-fig"),
      figure(ga, "After: with the new link", "wi-fig")),
    h("p", { class: "meta wi-how" }, `We added one direct-parent link in memory, re-ran the checks on ${fmt.format(d.entitiesBelow + 1)} companies (${topName} and everything below it), then took the link out again.`),
    d.changed.length ? h("details", { class: "wi-list" },
      h("summary", {}, `See the first ${Math.min(d.changed.length, 12)} of ${fmt.format(d.changed.length)} companies whose verdict changes`),
      h("ul", { class: "exlist" }, d.changed.slice(0, 12).map((c) => h("li", {},
        h("a", { class: "linkish", href: "#/lei/" + c.child }, nameOf(c.child)),
        h("span", { class: "meta" }, ` ${plainV(c.from)}, then ${lowerFirst(plainV(c.to))}`))))) : null,
    h("a", { class: "ghost", href: "#/lei/" + lei }, icon("arrow-counter-clockwise"), "Show the real data again"));
}

/* ---------- what changed between publishes ---------- */
function historySection(hist, lei) {
  const g = hist?.groups?.[lei];
  if (!g) return null;
  const snaps = hist.snapshots;
  const first = snaps[0], last = snaps[snaps.length - 1];
  const d = g.diff;
  const date = (k) => snaps.find((s) => s.key === k)?.date || k;
  const L = historyLayout(g, lei, first.key, last.key);
  const count = (k, vs) => Object.values(g.verdicts[k] || {}).filter((v) => vs.includes(v)).length;
  const rows = [
    ["Companies on its chain", (k) => fmt.format((g.chain[k] || []).length)],
    ["Companies naming it ultimate parent", (k) => fmt.format((g.field[k] || []).length)],
    ["Chain matches", (k) => fmt.format(count(k, ["OK", "OVERSHOOT"]))],
    ["Gap, but explained", (k) => fmt.format(count(k, ["BENIGN_GAP", "BRANCH_GAP", "STALE"]))],
    ["Needs a human", (k) => fmt.format(count(k, ["LIVE_CONFLICT", "CYCLE"]))],
  ];
  const where = (e) => {
    const present = snaps.filter((s) => e[2].includes(s.key)).map((s) => s.date);
    return `there on ${present.join(" and ")}, not on ${snaps.filter((s) => !e[2].includes(s.key)).map((s) => s.date).join(" or ")}`;
  };
  const changedEdges = g.edges.filter((e) => e[2].includes(first.key) !== e[2].includes(last.key));
  const nmOf = (l) => g.nodes.find((n) => n[0] === l)?.[1] || l;
  return h("section", { class: "history", "aria-labelledby": "histH" },
    h("h3", { id: "histH" }, icon("clock"), `What changed since ${first.date}`),
    h("p", {}, `GLEIF published the register on ${snaps.length} dates: ${snaps.map((s) => s.date).join(", ")}. This compares the first with the latest, and shows the middle date in the table.`),
    h("div", { class: "tablewrap" }, h("table", { class: "hist" },
      h("caption", { class: "sr" }, `${g.name} on each publish date`),
      h("thead", {}, h("tr", {}, h("th", { scope: "col" }, ""), snaps.map((s) => h("th", { scope: "col", class: "num" }, s.date)))),
      h("tbody", {}, rows.map(([t, f]) => h("tr", {}, h("th", { scope: "row" }, t), snaps.map((s) => h("td", { class: "num" }, f(s.key)))))))),
    changedEdges.length ? h("div", {}, h("h4", {}, `${changedEdges.length === 1 ? "A direct-parent link" : "Direct-parent links"} that changed`),
      h("ul", { class: "exlist" }, changedEdges.map((e) => h("li", {},
        h("a", { class: "linkish", href: "#/lei/" + e[0] }, nmOf(e[0])), " to ", nmOf(e[1]),
        h("span", { class: "meta" }, `: ${where(e)}`))))) : h("p", { class: "meta" }, "No direct-parent link changed."),
    d.verdict_changes.length ? h("div", {}, h("h4", {}, `${fmt.format(d.verdict_changes.length)} ${d.verdict_changes.length === 1 ? "verdict changed" : "verdicts changed"}, ${first.date} to ${last.date}`),
      h("ul", { class: "exlist" }, d.verdict_changes.map((c) => h("li", {},
        h("a", { class: "linkish", href: "#/lei/" + c.child }, c.name || c.child), " ",
        c.from ? badge(c.from, { small: true }) : h("span", { class: "meta" }, "not checked"), h("span", { class: "meta" }, " to "),
        c.to ? badge(c.to, { small: true }) : h("span", { class: "meta" }, "no longer checked (it stopped naming this group as ultimate parent)"))))) : null,
    h("div", { class: "wi-pair" },
      figure(historyGraph(g, L, first.key, first.key, `${g.name} on ${first.date}`), `As published on ${first.date}`, "wi-fig"),
      figure(historyGraph(g, L, last.key, first.key, `${g.name} on ${last.date}`), `As published on ${last.date}`, "wi-fig")),
    h("p", { class: "scrollhint" }, "Swipe sideways to see all of each picture."),
    h("p", { class: "meta" }, "Only the changed part of the group is drawn: owners that changed verdict or lost a link, and the owners above them. Same numbers as ",
      h("code", {}, `pc history diff ${lei} --from ${first.date}`), ".",
      last.hasBranch && !first.hasBranch ? ` GLEIF branch links exist only in the ${last.date} publish, so a branch gap can only be judged on that date.` : ""));
}

function renderEntity(res, group, wi, loop, below, ex = {}) {
  const { sug, lt, hist } = ex;
  const { row } = res;
  const e = row.entity;
  document.title = `${e.name || e.lei}: Parent Check`;
  const ult = row.ultimate;
  const kids = [];

  kids.push(h("nav", { class: "crumb" }, h("a", { class: "ghost", href: "#/" }, icon("arrow-counter-clockwise"), "Back to the start")));
  const realRes = wi ? wi.data.beforeResult : res;  // for a link test, res is already the real (before) result
  kids.push(h("header", { class: "ehead" },
    h("h2", { id: "ename", tabindex: "-1" }, e.name || e.lei),
    h("p", { class: "meta" }, leiTerm(), " ", h("code", {}, e.lei), e.country ? `  ${e.country}` : "",
      e.regStatus && e.regStatus !== "ISSUED" ? h("span", { class: "tag warn" }, `Registration ${e.regStatus}`) : null)));

  if (wi) kids.push(whatIfSection(res, wi, e.lei));
  if (lt) kids.push(linkSection(lt, e.lei));

  kids.push(h("section", { class: "verdict", "data-v": realRes.verdict, "aria-labelledby": "vH" },
    h("h3", { id: "vH", class: "sr" }, "Verdict"),
    badge(realRes.verdict, { code: true }),
    h("p", { class: "reason" }, realRes.reason),
    wi ? h("p", { class: "meta" }, "This is the real verdict, before any cut.") : null,
    ult ? h("p", { class: "meta" }, "Reported ultimate parent: ",
      h("a", { class: "linkish", href: "#/lei/" + ult.lei }, ult.name || ult.lei), h("code", {}, ` ${ult.lei}`)) : null));

  // the chain: picture, then the same thing as text
  const shown = wi ? realRes : res;
  let pic;
  if (shown.verdict === "CYCLE") {
    const ents = new Set([e.lei, ...(loop || [])]);
    const anc = new Set();
    const st = [e.lei];
    while (st.length) { const x = st.pop(); for (const p of upMap.get(x) || []) if (!anc.has(p)) { anc.add(p); st.push(p); } }
    const members = [...anc].filter((l) => ents.has(l) && l !== e.lei);
    const set = new Set([e.lei, ...members]);
    const pairs = [];
    for (const l of set) for (const p of upMap.get(l) || []) if (set.has(p)) pairs.push([l, p]);
    pic = figure(cycleGraph(shown, members, pairs, nameOf), "Ownership loop. Each arrow points from a company to its direct parent.", "loop-fig");
  } else {
    pic = figure(chainGraph(shown), `Ownership chain of ${e.name || e.lei}. Each arrow points from a company up to its direct parent.`);
  }
  const chainSec = h("section", { class: "chain", "aria-labelledby": "chH" },
    h("h3", { id: "chH" }, icon("tree-structure"), wi ? "The real chain, as text" : "Ownership chain"),
    wi ? null : h("p", { class: "meta" }, "The company is at the bottom. Each arrow leads to the owner one step up."),
    wi ? null : h("div", { class: "chain-grid" }, pic, h("div", { class: "side" }, legend(shown), shown.verdict === "CYCLE" ? null : cutButtons(shown, e.lei))),
    !wi && loop ? h("div", { class: "loop" }, h("h4", {}, `Companies caught in the loop or below it: ${fmt.format(loop.length)}`),
      h("ul", { class: "exlist" }, loop.slice(0, 8).map((l) => h("li", {}, h("a", { class: "linkish", href: "#/lei/" + l }, nameOf(l)), h("code", {}, ` ${l}`))))) : null,
    h("details", { class: "astext" },
      h("summary", {}, "Show the chain as a text list"),
      renderTree(shown)));
  const bare = !wi && !loop && !row.paths.length && !ult;
  if (!bare) kids.push(chainSec);
  if (sug && sug.suggestions.length) kids.push(fixSection(sug, e));

  if (group && group.rows[0] && (group.rows[0].chainCount || group.rows[0].fieldCount)) {
    const g = group.rows[0];
    const list = (title, leis) => leis.length ? h("div", {}, h("h4", {}, title),
      h("ul", { class: "exlist" }, leis.slice(0, 5).map((l) => h("li", {}, h("a", { class: "linkish", href: "#/lei/" + l }, nameOf(l)))),
      leis.length > 5 ? h("li", { class: "meta" }, `and ${leis.length - 5} more`) : null)) : null;
    let gpic = null;
    if (below && below.length) {
      const inSet = new Set(below);
      const kidsMap = new Map();
      const seen = new Set([e.lei]);
      const q = [e.lei];
      while (q.length) {
        const x = q.shift();
        for (const c of downMap.get(x) || []) if (!seen.has(c) && inSet.has(c)) { seen.add(c); q.push(c); (kidsMap.get(x) || kidsMap.set(x, []).get(x)).push(c); }
      }
      const fieldSet = new Set();
      const otherName = new Set(g.onlyChain);
      const gg = groupGraph({ root: { lei: e.lei, name: e.name || e.lei }, kids: kidsMap, otherName, onlyField: g.onlyField, nameOf });
      gpic = h("figure", { class: "pic group-fig" },
        h("div", { class: "scroll", tabindex: "0", role: "group", "aria-label": "Picture of the group" }, gg.svg),
        h("p", { class: "scrollhint" }, "Swipe sideways to see all of it."),
        h("figcaption", {}, `Showing ${fmt.format(gg.shown)} of ${fmt.format(gg.total)} companies below it` +
          (gg.total > gg.shown ? `. The ${fmt.format(gg.total - gg.shown)} not drawn are counted as +N under their owner.` : ".") +
          " Lines run from a company up to its direct parent."),
        h("ul", { class: "legend inline", "aria-label": "Key" },
          h("li", { class: "lg-sq" }, h("i", { "aria-hidden": "true" }), "On the chain, and names this group as ultimate parent"),
          g.onlyChain.length ? h("li", { class: "lg-dia" }, h("i", { "aria-hidden": "true" }), "On the chain, but names someone else as ultimate parent") : null,
          g.onlyField.length ? h("li", { class: "lg-dot" }, h("i", { "aria-hidden": "true" }), "Names it as ultimate parent, but not on its chain") : null));
    }
    kids.push(h("section", { class: "group", "aria-labelledby": "gH" },
      h("h3", { id: "gH" }, icon("buildings"), "Everything owned below this company"),
      h("p", {}, `${fmt.format(g.chainCount)} ${g.chainCount === 1 ? "company reaches" : "companies reach"} it by following direct parents. ${fmt.format(g.fieldCount)} name${g.fieldCount === 1 ? "s" : ""} it as their ultimate parent. Counts cover this demo's data only.`),
      gpic,
      g.onlyChain.length || g.onlyField.length ? h("div", { class: "cols" },
        list("On the chain, but name someone else as ultimate parent", g.onlyChain),
        list("Name it as ultimate parent, but are not on its chain", g.onlyField)) : null));
  }

  const hs = historySection(hist, e.lei);
  if (hs) kids.push(hs);

  const ran = [
    ["check.cypher", queries.check, wi ? null : { lei: e.lei }, res.ms.check],
    ["verdicts.cypher", queries.verdicts, { live: "[ISSUED, PENDING_TRANSFER, PENDING_ARCHIVAL, '']", leis: [e.lei] }, res.ms.verdicts],
  ];
  if (group) ran.push(["group.cypher", queries.group, { lei: e.lei }, group.ms]);
  if (loop || below) ran.push(["descendants.cypher", queries.descendants, { lei: e.lei }, null]);
  if (sug) ran.push(["suggest_candidates.cypher", queries.suggest_candidates, { lei: e.lei, ultimate: ult?.lei, cap: 10 }, sug.ms]);
  const blocks = ran.map(([n, t, p, took]) => cypherBlock(n, t, p || { lei: e.lei }, took));
  for (const x of [wi, lt]) if (x) for (const s of x.data.stmts) blocks.push(cypherBlock(s.label, s.cypher, null, s.ms));
  kids.push(h("section", { class: "how", "aria-labelledby": "hH" },
    h("h3", { id: "hH" }, icon("code"), "The Cypher behind this answer"),
    h("p", { class: "meta" }, "These are the same files the command line and agent tools use. Open one to read it.",
      wi || lt ? " The what-if has no transaction in the browser build, so it changes the links with plain statements and puts them back." : ""),
    blocks));

  entityView.replaceChildren(...kids);
  window.scrollTo(0, 0);
  $("#ename").focus({ preventScroll: true });
}

/* ---------- search ---------- */
const input = $("#q");
const resultsEl = $("#results");
const hintEl = $("#searchHint");
const HINT = "The ID is the LEI, the 20-character global company ID.";
let searchSeq = 0, timer = null;

function rank(text, rows) {
  const t = text.trim().toLowerCase();
  return rows
    .map((r) => ({ r, k: [(r.name || "").toLowerCase().startsWith(t) ? 0 : 1, (r.name || "").length] }))
    .sort((a, b) => a.k[0] - b.k[0] || a.k[1] - b.k[1])
    .map((x) => x.r);
}
const setHint = (text, bad = false, note = false) => { hintEl.textContent = text; hintEl.classList.toggle("bad", bad); hintEl.classList.toggle("note-on", note); };

async function runSearch() {
  const text = input.value.trim();
  const seq = ++searchSeq;
  if (!text) { resultsEl.hidden = true; setHint(HINT); return; }
  if (!searchTokens(text).length && !LEI_RE.test(text.toUpperCase())) { resultsEl.hidden = true; setHint("Type part of a company name, for example \"HSBC\".", true); return; }
  if (LEI_RE.test(text.toUpperCase())) {
    resultsEl.hidden = true;
    const up = text.toUpperCase();
    setHint(nodeBy.has(up) ? "Press Enter to open this company." : "That LEI is not among the companies loaded in this demo. Try searching by name.", !nodeBy.has(up));
    return;
  }
  const res = await locked(() => api.search(text, 60));
  if (seq !== searchSeq) return;
  const rows = (res.fuzzy ? res.rows : rank(text, res.rows)).slice(0, 12);
  const tokens = searchTokens(text);
  resultsEl.replaceChildren(...(res.fuzzy && rows.length ? [h("li", { class: "fznote" }, `No exact match for "${text}". Closest matches:`)] : []), ...rows.map((r) => {
    const v = sliceVerdict.get(r.lei);
    return h("li", {}, h("a", { class: "hit", href: "#/lei/" + r.lei },
      h("span", { class: "hname" }, r.name || r.lei),
      h("span", { class: "meta" }, h("code", {}, r.lei), r.country ? ` ${r.country}` : ""),
      v ? badge(v.verdict, { small: true }) : h("span", { class: "meta" }, "Not checked: it reports no parent pair")));
  }));
  resultsEl.hidden = !rows.length;
  if (rows.length && res.fuzzy) setHint(`No exact match for "${text}". These are the closest matches.`, false, true);
  else if (rows.length) setHint(HINT);
  else if (!tokens.length) setHint("Type part of a company name, for example \"HSBC\".", true);
  else setHint(`Nothing in this demo matches "${text}". It holds ${fmt.format(meta.nodes.length)} companies, not the whole register. Try a shorter name, such as "HSBC", "Tata" or "Siemens".`, true);
}

form.addEventListener("submit", (ev) => {
  ev.preventDefault();
  const t = input.value.trim().toUpperCase();
  if (LEI_RE.test(t)) { location.hash = "#/lei/" + t; return; }
  const first = resultsEl.querySelector(".hit");
  if (first) first.click();
});
input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(runSearch, 120); });
document.addEventListener("click", (ev) => { if (!form.contains(ev.target)) resultsEl.hidden = true; });
resultsEl.addEventListener("click", () => { resultsEl.hidden = true; input.value = ""; setHint(HINT); });
input.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { resultsEl.hidden = true; } });

/* ---------- routes: #/  #/lei/ID  #/lei/ID/without/ID ---------- */
function route() {
  if (!ready) return;
  const lk = location.hash.match(/^#\/lei\/([^/]+)\/link\/([^/]+)\/([^/]+)$/);
  if (lk) {
    const [lei, top, parent] = lk.slice(1).map((x) => decodeURIComponent(x).toUpperCase());
    if (nodeBy.has(top) && nodeBy.has(parent)) return openEntity(lei, null, { top, parent });
  }
  const m = location.hash.match(/^#\/lei\/([^/]+)(?:\/without\/([^/]+))?$/);
  if (!m) return showSummary();
  const lei = decodeURIComponent(m[1]).toUpperCase();
  if (m[2] && nodeBy.has(m[2].toUpperCase())) {
    const removed = m[2].toUpperCase();
    return openEntity(lei, { removed, name: nameOf(removed) });
  }
  openEntity(lei);
}
window.addEventListener("hashchange", route);

/* ---------- boot ---------- */
const histPromise = fetch("data/history.json").then((r) => (r.ok ? r.json() : null)).catch(() => null);
(async function boot() {
  mountSearch(/^#\/lei\//.test(location.hash) ? "head" : "hero");
  try {
    const init = await call({ op: "init" });
    meta = init.meta;
    const fi = Object.fromEntries(meta.fields.map((f, i) => [f, i]));
    for (const n of meta.nodes) nodeBy.set(n[fi.lei], { lei: n[0], name: n[fi.name], country: n[fi.country], regStatus: n[fi.regStatus] });
    for (const [c, p] of init.direct) {
      (upMap.get(c) || upMap.set(c, []).get(c)).push(p);
      (downMap.get(p) || downMap.set(p, []).get(p)).push(c);
    }
    queries = Object.fromEntries(await Promise.all(QUERY_NAMES.map(async (n) => [n, await (await fetch(`queries/${n}.cypher`)).text()])));
    api = makeApi(async (c, p) => exec(c, p), queries);

    setStep("checks", `${fmt.format(init.edges.direct + init.edges.ultimate)} links ready`);
    const t = performance.now();
    const all = await api.verdicts();
    const verdictMs = performance.now() - t;
    for (const r of all.rows) sliceVerdict.set(r.child, r);
    for (const r of all.rows) sliceCounts[r.verdict] = (sliceCounts[r.verdict] || 0) + 1;

    earlyMeta = earlyMeta || { publishDate: meta.publishDate, register: meta.register, chips: meta.chips, groups: meta.groups, whatIf: meta.whatIf, entities: meta.nodes.length };
    $("#pubDate").textContent = meta.publishDate;
    const secs = (init.timings.total / 1000).toFixed(1);
    statusEl.replaceChildren(h("strong", {}, "Ready."), ` ${fmt.format(meta.nodes.length)} companies are in memory in this tab.`);
    $("#loadFacts").append(h("span", { class: "perf" }, ` Loaded in ${secs} s; all ${fmt.format(all.rows.length)} checks ran in ${(verdictMs / 1000).toFixed(1)} s. ${(init.bytes / 1e6).toFixed(1)} MB of data.`));
    statusEl.dataset.ready = "true";
    window.__pc = { api, loadMs: init.timings.total, verdictMs };

    input.disabled = false;
    ready = true;
    renderEarly();
    $("#loadCard").hidden = true;
    heroFigure();
    route();
  } catch (err) {
    fail(err.message);
    console.error(err);
  }
})();

/** The start page shows a real drawing: the first demo case. */
async function heroFigure() {
  const c = chipFor(earlyMeta, "LIVE_CONFLICT");
  if (!c) return;
  const res = await locked(() => api.check(c.lei));
  if (!res) return;
  const g = chainGraph(res);
  $("#heroFig").replaceChildren(
    h("a", { class: "pic hero-pic", href: "#/lei/" + c.lei, "aria-label": `Open ${c.label}` }, g.svg),
    h("figcaption", {}, h("strong", {}, "A real case: "), `${c.label}. The red dashed line is the missing link between the company and the parent it reports.`));
  $("#heroFig").classList.add("has-pic");
}
