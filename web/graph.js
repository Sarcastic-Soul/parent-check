// Hand-written SVG pictures: one company's ownership chain, an ownership loop, and a whole group.
// No library. Chains are small trees or paths, so a simple layered layout is enough.
// Colours, fonts and line styles live in style.css (classes gn, ge, gl ...), not here.
import { LABELS, LIVE, exc } from "./pc.js";

const NS = "http://www.w3.org/2000/svg";
let uid = 0;

export function s(tag, attrs = {}, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null && v !== false) el.setAttribute(k, v === true ? "" : v);
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
}

const cap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : t);
const live = (st) => !st || LIVE.includes(st);

/** Rough text width in px for the 15px serif used in boxes (capitals are wide). */
const cw = (ch) => (/[A-Z0-9&@%]/.test(ch) ? 10.4 : /[ilIjt.,;:'()\-\/!|]/.test(ch) ? 4.6 : /[mwMW]/.test(ch) ? 12 : /\s/.test(ch) ? 4 : 7.6);
const tw = (t) => [...t].reduce((a, ch) => a + cw(ch), 0);

/** Break a name into at most `lines` lines that fit `maxPx` pixels. */
export function wrap(text, maxPx, lines) {
  const words = String(text || "").split(/\s+/).filter(Boolean);
  const out = [];
  let cur = "";
  for (let w of words) {
    while (tw(w) > maxPx) {  // very long word: cut it
      if (cur) { out.push(cur); cur = ""; }
      let i = 1;
      while (i < w.length && tw(w.slice(0, i + 1)) <= maxPx) i++;
      out.push(w.slice(0, i));
      w = w.slice(i);
    }
    if (!cur) cur = w;
    else if (tw(cur + " " + w) <= maxPx) cur += " " + w;
    else { out.push(cur); cur = w; }
  }
  if (cur) out.push(cur);
  if (out.length > lines) {
    const keep = out.slice(0, lines);
    let last = keep[lines - 1];
    while (last.length > 1 && tw(last + "…") > maxPx) last = last.slice(0, -1);
    keep[lines - 1] = last.replace(/[\s,.;-]+$/, "") + "…";
    return keep;
  }
  return out.length ? out : [""];
}

const W = 224;       // box width
const GAP = 28;      // gap between boxes in a row
const VGAP = 50;     // gap between rows (arrows live here)
const NAME_MAX = 198;

function defs(id) {
  return s("defs", {},
    s("marker", { id: `${id}-a`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 8, markerHeight: 8, orient: "auto" },
      s("path", { d: "M0 1L10 5L0 9z", class: "mk" })),
    s("marker", { id: `${id}-v`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 8, markerHeight: 8, orient: "auto" },
      s("path", { d: "M0 1L10 5L0 9z", class: "mk mk-v" })),
    s("marker", { id: `${id}-g`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 8, markerHeight: 8, orient: "auto" },
      s("path", { d: "M0 1L10 5L0 9z", class: "mk mk-g" })),
    s("marker", { id: `${id}-b`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 8, markerHeight: 8, orient: "auto" },
      s("path", { d: "M0 1L10 5L0 9z", class: "mk mk-b" })));
}

/** Describe what a node box holds (lines of text, so its height is known before drawing). */
function boxModel(n, o) {
  const name = wrap(n.name || n.lei, NAME_MAX, o.label && /ultimate/i.test(o.label) ? 3 : 2);
  const tags = (o.tags || []).slice(0, 2);
  const label = o.label ? 1 : 0;
  const h = 17 + label * 15 + name.length * 18 + (tags.length ? tags.length * 17 + 6 : 14);
  return { name, tags, label: o.label || "", h };
}

/** One node box: name, country, optional label above the name, and tag lines at the bottom. */
function drawBox(n, m, x, y, cls, href, title) {
  const g = s("g", { class: "gn " + cls });
  const body = [
    s("title", {}, title || `${n.name || n.lei}${n.country ? ", " + n.country : ""} (${n.lei})`),
    s("rect", { class: "box", x, y, width: W, height: m.h, rx: 2 }),
    cls.includes("root") ? s("rect", { class: "bar", x, y, width: 6, height: m.h }) : null,
  ];
  let ty = y + 17;
  if (m.label) { body.push(s("text", { class: "lb", x: x + 12, y: ty - 1 }, m.label)); ty += 15; }
  for (const line of m.name) { body.push(s("text", { class: "nm", x: x + 12, y: ty + 2 }, line)); ty += 18; }
  const meta = [n.country, !live(n.regStatus) ? `registration ${n.regStatus}` : ""].filter(Boolean).join("  ·  ");
  body.push(s("text", { class: "mt" + (!live(n.regStatus) ? " warn" : ""), x: x + 12, y: ty + 0 }, meta || n.lei));
  ty += 6;
  for (const t of m.tags) { ty += 17; body.push(s("text", { class: "tg " + (t.kind || ""), x: x + 12, y: ty - 6 }, t.text)); }
  g.append(...body);
  if (!href) return g;
  const a = s("a", { href, class: "gl", "aria-label": `Open ${n.name || n.lei}` });
  a.append(g);
  return a;
}

/** Elbow arrow from the top-centre of a child box up to the bottom-centre of its parent box. */
function elbow(c, p, cls, marker, id) {
  const x1 = c.cx, y1 = c.y, x2 = p.cx, y2 = p.y + p.h;
  const ym = y2 + (y1 - y2) / 2;
  const d = x1 === x2 ? `M${x1} ${y1} V${y2 + 1}` : `M${x1} ${y1} V${ym} H${x2} V${y2 + 1}`;
  return s("path", { d, class: "ge " + cls, "marker-end": marker ? `url(#${id}-${marker})` : null, fill: "none" });
}

/**
 * The ownership chain of one entity as a picture. Arrows point up: from a company to its direct parent.
 * res    result of api.check(lei)
 * o      { layoutPaths  paths that fix the layout (default: res.row.paths),
 *          removed      lei of the owner being cut (struck through),
 *          verdict      verdict to colour the company with (default: res.verdict),
 *          ghost        true: draw owners that are no longer on the chain faded }
 */
export function chainGraph(res, o = {}) {
  const id = "cg" + ++uid;
  const { row } = res;
  const verdict = o.verdict || res.verdict;
  const ent = row.entity;
  const ult = row.ultimate;
  const topBy = new Map(row.tops.map((t) => [t.lei, t]));
  const layoutPaths = o.layoutPaths || row.paths;
  const onChain = new Set(row.paths.flat().map((n) => n.lei));
  onChain.add(ent.lei);

  // trie of the paths: each node is placed once per route
  const MAXN = 36;
  let count = 1, hidden = 0;
  const root = { n: ent, kids: [], depth: 0 };
  const byKey = new Map([["", root]]);
  for (const p of layoutPaths) {
    let cur = root, key = "";
    for (let i = 1; i < p.length; i++) {
      key += "/" + p[i].lei;
      let nx = byKey.get(key);
      if (!nx) {
        if (count >= MAXN) { hidden += p.length - i; break; }
        nx = { n: p[i], kids: [], depth: i };
        cur.kids.push(nx); byKey.set(key, nx); count++;
      }
      cur = nx;
    }
  }
  const all = [...byKey.values()];
  let slot = 0;
  (function place(t) {
    if (!t.kids.length) t.slot = slot++;
    else { t.kids.forEach(place); t.slot = (t.kids[0].slot + t.kids[t.kids.length - 1].slot) / 2; }
  })(root);
  const chainW = Math.max(1, slot) * (W + GAP) - GAP;

  // content of every box
  for (const t of all) {
    const n = t.n, top = topBy.get(n.lei);
    const isLeaf = !t.kids.length;
    const tags = [];
    if (t === root && o.showVerdict) tags.push({ text: LABELS[verdict] || verdict, kind: "verd" });
    if (o.removed === n.lei) tags.push({ text: "Cut for this test", kind: "cut" });
    // Not on the reported ultimate parent: there the exception explains nothing and reads as a warning.
    if (isLeaf && top && top.directException && onChain.has(n.lei) && !(ult && n.lei === ult.lei)) tags.push({ text: cap(exc(top.directException)), kind: "top" });
    if (isLeaf && top && top.category === "BRANCH" && !(top.branchOf || []).length && onChain.has(n.lei))
      tags.push({ text: "Branch, no head office reported", kind: "warn" });
    t.isUlt = !!ult && n.lei === ult.lei;
    t.ghost = !!o.ghost && !onChain.has(n.lei) && !t.isUlt;
    t.m = boxModel(n, { tags, label: t.isUlt ? "Reported ultimate parent" : (t === root ? "" : "") });
  }

  // heads of branch tops (BRANCH_OF), and the reported ultimate parent if it is off the chain
  const heads = [];
  const inLayout = new Set(all.map((t) => t.n.lei));
  const offChainUlt = ult && !row.ultimateOnChain && verdict !== "CYCLE";
  for (const t of all) {
    const top = topBy.get(t.n.lei);
    if (!top || t.kids.length || !onChain.has(t.n.lei)) continue;
    for (const h of top.branchOf || []) {
      if (heads.find((x) => x.n.lei === h.lei)) continue;
      const isUlt = !!ult && h.lei === ult.lei;
      heads.push({ n: h, from: t, isUlt, reaches: h.reachesUltimate,
        m: boxModel(h, { label: isUlt ? "Reported ultimate parent" : "Head office of the branch", tags: [] }) });
    }
  }
  let ultNode = null;
  if (ult) {
    ultNode = all.find((t) => t.n.lei === ult.lei) || heads.find((x) => x.n.lei === ult.lei) || null;
    if (!ultNode && offChainUlt) {
      ultNode = { n: ult, isUlt: true, off: true,
        m: boxModel(ult, { label: "Reported ultimate parent", tags: [{ text: "Not on the chain below", kind: "miss" }] }) };
    }
  }

  // rows, top to bottom: [reported ultimate parent, if separate] [head offices] chain from the oldest owner down to the company
  const maxD = Math.max(...all.map((t) => t.depth));
  const rowsTop = [];
  if (ultNode && ultNode.off) rowsTop.push("ult");
  if (heads.length) rowsTop.push("head");
  const order = [...rowsTop, ...Array.from({ length: maxD + 1 }, (_, i) => maxD - i)];
  const rowH = new Map();
  const bump = (r, h) => rowH.set(r, Math.max(rowH.get(r) || 0, h));
  for (const t of all) bump(t.depth, t.m.h);
  for (const h of heads) bump("head", h.m.h);
  if (ultNode && ultNode.off) bump("ult", ultNode.m.h);
  const rowY = new Map();
  let y = 8;
  for (const r of order) { rowY.set(r, y); y += rowH.get(r) + VGAP; }
  const bottom = y - VGAP + 8;

  // positions (box left edge x, top y, centre cx); a row keeps its boxes top-aligned
  const gutter = ultNode && verdict !== "CYCLE" && !row.ultimateOnChain ? 44 : 6;
  for (const t of all) { t.x = gutter + t.slot * (W + GAP); t.y = rowY.get(t.depth); t.h = t.m.h; t.cx = t.x + W / 2; }
  let nextFree = -Infinity;
  for (const h of heads.sort((a, b) => a.from.cx - b.from.cx)) {
    h.x = Math.max(h.from.x, nextFree); h.y = rowY.get("head"); h.h = h.m.h; h.cx = h.x + W / 2; nextFree = h.x + W + GAP;
  }
  const spanR = Math.max(gutter + chainW, ...heads.map((h) => h.x + W));
  if (ultNode && ultNode.off) {
    ultNode.x = gutter + Math.max(0, (spanR - gutter - W) / 2); ultNode.y = rowY.get("ult"); ultNode.h = ultNode.m.h; ultNode.cx = ultNode.x + W / 2;
  }
  const ultPos = ultNode;
  const width = spanR + 6;

  const svg = s("svg", {
    class: "chart chain", "data-v": verdict, viewBox: `0 0 ${width} ${bottom}`, role: "img",
    "aria-labelledby": `${id}-t ${id}-d`, style: `--w:${width}`,
  }, s("title", { id: `${id}-t` }, `Ownership chain of ${ent.name || ent.lei}`),
    s("desc", { id: `${id}-d` }, res.reason), defs(id));

  // edges
  const edges = s("g", { class: "edges" });
  for (const t of all) for (const k of t.kids) {
    const gh = o.ghost && !(onChain.has(k.n.lei) && onChain.has(t.n.lei));
    const isNew = o.newEdge && t.n.lei === o.newEdge.from && k.n.lei === o.newEdge.to;
    edges.append(elbow(t, k, isNew ? "add" : gh ? "ghost" : "", isNew ? "g" : gh ? null : "a", id));
    if (isNew) edges.append(s("text", { class: "el g", x: Math.min(t.cx, k.cx) + 8, y: k.y + k.h + VGAP / 2 + 4 }, "new link"));
  }
  for (const h of heads) {
    const e = elbow(h.from, h, "branch", "b", id);
    edges.append(e);
    edges.append(s("text", { class: "el b", x: h.from.cx + 8, y: h.y + h.h + VGAP / 2 + 4 }, "branch of"));
    if (h.reaches && !h.isUlt && ultNode && ultNode.off) {
      edges.append(elbow(h, ultNode, "branch soft", null, id));
      edges.append(s("text", { class: "el b", x: ((h.cx + ultNode.cx) / 2) + 8, y: ultNode.y + ultNode.h + VGAP / 2 + 4 }, "chains up to"));
    }
  }
  // the missing link: the company reports an ultimate parent that the chain does not reach
  if (ultPos && !row.ultimateOnChain && verdict !== "CYCLE") {
    const gx = 18, ey = root.y + root.h / 2, uy = ultPos.y + ultPos.h / 2;
    const d = `M${root.x} ${ey} H${gx} V${uy} H${ultPos.x - 1}`;
    edges.append(s("path", { d, class: "ge miss", fill: "none", "marker-end": `url(#${id}-v)` }));
    const mid = (ey + uy) / 2;
    edges.append(s("text", { class: "el v", transform: `translate(${gx - 7} ${mid}) rotate(-90)`, "text-anchor": "middle" },
      ey - uy < 110 ? "no link" : ["BENIGN_GAP", "BRANCH_GAP", "OVERSHOOT"].includes(verdict) ? "gap, explained" : "missing link"));
  }
  svg.append(edges);

  // boxes
  const boxes = s("g", { class: "boxes" });
  const href = (n) => `#/lei/${n.lei}`;
  for (const t of all) {
    const cls = [t === root ? "root" : "", t.isUlt ? "ult" : "", t.ghost ? "ghost" : "", o.removed === t.n.lei ? "cut" : "",
      !t.kids.length && t !== root && topBy.has(t.n.lei) ? "top" : ""].filter(Boolean).join(" ");
    boxes.append(drawBox(t.n, t.m, t.x, t.y, cls, t === root ? null : href(t.n)));
  }
  for (const h of heads) boxes.append(drawBox(h.n, h.m, h.x, h.y, "head" + (h.isUlt ? " ult" : ""), href(h.n)));
  if (ultNode && ultNode.off) boxes.append(drawBox(ultNode.n, ultNode.m, ultNode.x, ultNode.y, "ult off", href(ultNode.n)));
  svg.append(boxes);
  if (hidden) svg.append(s("text", { class: "el", x: gutter, y: bottom + 14 }, `+${hidden} more owners not drawn`));
  return { svg, width, height: bottom, hidden, nodes: all.length + heads.length };
}

/** An ownership loop: the companies that own each other in a ring. Arrows point at the direct parent. */
export function cycleGraph(res, members, edgePairs, nameOf) {
  const id = "cy" + ++uid;
  const ent = res.row.entity;
  const list = [ent.lei, ...members.filter((l) => l !== ent.lei)].slice(0, 10);
  const n = list.length;
  const rx = n <= 2 ? 0 : Math.min(230, 120 + n * 14), ry = n <= 2 ? 110 : 80 + n * 9;
  const boxes = list.map((lei, i) => {
    const th = Math.PI / 2 + (2 * Math.PI * i) / n;           // the company sits at the bottom
    const node = { lei, name: nameOf(lei), country: "" };
    const m = boxModel(node, { tags: [] });
    return { lei, node, m, cx: rx * Math.cos(th), cy: ry * Math.sin(th) * (n <= 2 ? 1.0 : 1) };
  });
  const minX = Math.min(...boxes.map((b) => b.cx)) - W / 2, minY = Math.min(...boxes.map((b) => b.cy)) - boxes[0].m.h / 2;
  const maxX = Math.max(...boxes.map((b) => b.cx)) + W / 2, maxY = Math.max(...boxes.map((b) => b.cy)) + boxes[0].m.h / 2;
  const pad = 28;
  const padL = n <= 2 ? 150 : pad;
  for (const b of boxes) { b.cx += padL - minX; b.cy += pad - minY; b.x = b.cx - W / 2; b.y = b.cy - b.m.h / 2; b.h = b.m.h; }
  const width = maxX - minX + padL + pad, height = maxY - minY + pad * 2;
  const by = new Map(boxes.map((b) => [b.lei, b]));
  const svg = s("svg", { class: "chart cycle", "data-v": "CYCLE", viewBox: `0 0 ${width} ${height}`, role: "img",
    "aria-labelledby": `${id}-t ${id}-d`, style: `--w:${width}` },
    s("title", { id: `${id}-t` }, `Ownership loop through ${ent.name || ent.lei}`),
    s("desc", { id: `${id}-d` }, res.reason), defs(id));
  const cx = width / 2, cy = height / 2;
  const clip = (from, b) => {  // point where the line from `from` into box `b` meets its edge
    const dx = from.x - b.cx, dy = from.y - b.cy;
    const t = Math.min(dx ? (W / 2 + 4) / Math.abs(dx) : Infinity, dy ? (b.h / 2 + 4) / Math.abs(dy) : Infinity);
    return { x: b.cx + dx * t, y: b.cy + dy * t };
  };
  const edges = s("g", { class: "edges" });
  for (const [c, p] of edgePairs) {
    const a = by.get(c), b = by.get(p);
    if (!a || !b) continue;
    const mx = (a.cx + b.cx) / 2, my = (a.cy + b.cy) / 2;
    let ox = mx - cx, oy = my - cy;
    const L = Math.hypot(ox, oy) || 1;
    const bend = n <= 2 ? (a.lei === ent.lei ? 46 : -46) : 34;
    const nx = n <= 2 ? 1 : ox / L, ny = n <= 2 ? 0 : oy / L;
    const ctrl = { x: mx + nx * bend, y: my + ny * bend };
    const p0 = clip(ctrl, a), p1 = clip(ctrl, b);
    edges.append(s("path", { d: `M${p0.x} ${p0.y} Q${ctrl.x} ${ctrl.y} ${p1.x} ${p1.y}`, class: "ge loop", fill: "none", "marker-end": `url(#${id}-v)` }));
    if (p === ent.lei)
      edges.append(s("text", { class: "el v", x: ctrl.x + (n <= 2 ? -16 : 0), y: ctrl.y + (n <= 2 ? 4 : 14), "text-anchor": n <= 2 ? "end" : "middle" }, "loops back here"));
  }
  svg.append(edges);
  const g = s("g", { class: "boxes" });
  for (const b of boxes) g.append(drawBox(b.node, b.m, b.x, b.y, b.lei === ent.lei ? "root" : "", b.lei === ent.lei ? null : `#/lei/${b.lei}`));
  svg.append(g);
  return { svg, width, height };
}

/**
 * A whole group at a glance. Small squares are companies, lines are direct-parent links (owner above).
 * g = { root: {lei,name,country}, kids: Map(lei -> [lei]) walking down from the root,
 *       otherName: Set of lei on the chain that name someone else as ultimate parent,
 *       onlyField: [lei] that name the root as ultimate parent but are not on its chain,
 *       nameOf, cap }
 */
export function groupGraph(g) {
  const id = "gg" + ++uid;
  const CAP = g.cap || 60;
  // subtree sizes
  const size = new Map();
  (function sz(l) { let t = 1; for (const k of g.kids.get(l) || []) t += sz(k); size.set(l, t); return t; })(g.root.lei);
  // best-first: always draw the biggest undrawn branch next
  const drawn = new Map([[g.root.lei, { lei: g.root.lei, kids: [], depth: 0 }]]);
  let frontier = (g.kids.get(g.root.lei) || []).map((l) => [l, g.root.lei]);
  while (drawn.size < CAP && frontier.length) {
    let bi = 0;
    for (let i = 1; i < frontier.length; i++) if (size.get(frontier[i][0]) > size.get(frontier[bi][0])) bi = i;
    const [l, p] = frontier.splice(bi, 1)[0];
    const node = { lei: l, kids: [], depth: drawn.get(p).depth + 1 };
    drawn.get(p).kids.push(node); drawn.set(l, node);
    for (const k of g.kids.get(l) || []) frontier.push([k, l]);
  }
  const total = size.get(g.root.lei) - 1;
  const shown = drawn.size - 1;
  const SLOT = 25, ROW = 54, R = 7;
  let slot = 0;
  const root = drawn.get(g.root.lei);
  (function place(t) {
    if (!t.kids.length) t.slot = slot++;
    else { t.kids.forEach(place); t.slot = (t.kids[0].slot + t.kids[t.kids.length - 1].slot) / 2; }
  })(root);
  const maxD = Math.max(...[...drawn.values()].map((t) => t.depth));
  const treeW = Math.max(slot, 1) * SLOT;
  const fieldN = g.onlyField.length;
  const fieldShown = g.onlyField.slice(0, 40);
  const cols = Math.max(8, Math.floor(treeW / SLOT));
  const fieldRows = Math.ceil(fieldShown.length / cols);
  const width = Math.max(treeW, 360) + 40;
  const rootBoxH = 46, top = 10;
  const treeTop = top + rootBoxH + 34;
  const treeBottom = treeTop + (maxD - 1) * ROW + 40;
  const fieldTop = treeBottom + 18;
  const height = fieldN ? fieldTop + 62 + fieldRows * SLOT + 18 : treeBottom + 10;
  const svg = s("svg", { class: "chart group", viewBox: `0 0 ${width} ${height}`, role: "img", style: `--w:${width}`,
    "aria-labelledby": `${id}-t` },
    s("title", { id: `${id}-t` }, `${g.root.name}: ${shown} of ${total} companies below it drawn`));
  const xOf = (t) => 20 + (t.slot + 0.5) * SLOT + (width - 40 - treeW) / 2;
  const yOf = (t) => (t.depth === 0 ? top + rootBoxH / 2 : treeTop + (t.depth - 1) * ROW + R);
  const rx0 = xOf(root);
  const lines = s("g", { class: "edges" }), dots = s("g", {});
  const kindOf = (l) => (g.otherName.has(l) ? "other" : "agree");
  for (const t of drawn.values()) {
    const x = xOf(t), y = yOf(t);
    for (const k of t.kids) {
      const kx = xOf(k), ky = yOf(k);
      const fromY = t.depth === 0 ? top + rootBoxH : y + R;
      const ym = fromY + (ky - R - fromY) / 2;
      lines.append(s("path", { d: `M${x} ${fromY} V${ym} H${kx} V${ky - R}`, class: "ge tree", fill: "none" }));
    }
    if (t.depth === 0) continue;
    const hid = size.get(t.lei) - 1 - [...drawn.values()].filter((d) => d !== t && isBelow(g.kids, t.lei, d.lei)).length;
    const k = kindOf(t.lei);
    const a = s("a", { href: `#/lei/${t.lei}`, class: "gl", "aria-label": `Open ${g.nameOf(t.lei)}` },
      s("title", {}, g.nameOf(t.lei) + (k === "other" ? " (names someone else as ultimate parent)" : "")),
      k === "other" ? s("path", { class: "dot other", d: `M${x} ${y - R - 1} L${x + R + 1} ${y} L${x} ${y + R + 1} L${x - R - 1} ${y} Z` })
        : s("rect", { class: "dot agree", x: x - R + 1, y: y - R + 1, width: 2 * R - 2, height: 2 * R - 2 }));
    dots.append(a);
    if (hid > 0) dots.append(s("text", { class: "el", x, y: y + R + 14, "text-anchor": "middle" }, `+${hid}`));
  }
  svg.append(lines, dots);
  // the group's head
  const rb = s("a", { href: `#/lei/${g.root.lei}`, class: "gl" });
  const rname = wrap(g.root.name, 232, 2);
  const bw = 250;
  rb.append(s("g", { class: "gn root group-root" },
    s("rect", { class: "box", x: rx0 - bw / 2, y: top, width: bw, height: rootBoxH, rx: 2 }),
    ...rname.map((line, i) => s("text", { class: "nm", x: rx0, y: top + 20 + i * 17 - (rname.length === 1 ? -6 : 0), "text-anchor": "middle" }, line))));
  svg.append(rb);
  // members that name the head as ultimate parent but are not on its chain: set apart
  if (fieldN) {
    svg.append(s("rect", { class: "apart", x: 14, y: fieldTop, width: width - 28, height: 62 + fieldRows * SLOT - 6, rx: 2 }));
    svg.append(s("text", { class: "lb miss", x: 28, y: fieldTop + 22 }, `${fieldN} name ${g.root.name.length > 30 ? "the head" : g.root.name} as ultimate parent but are not on its chain`));
    svg.append(s("text", { class: "el", x: 28, y: fieldTop + 40 }, "No line links them to it. That gap is what this tool looks for."));
    fieldShown.forEach((l, i) => {
      const cx = 28 + R + (i % cols) * SLOT, cy = fieldTop + 62 + Math.floor(i / cols) * SLOT;
      svg.append(s("a", { href: `#/lei/${l}`, class: "gl", "aria-label": `Open ${g.nameOf(l)}` },
        s("title", {}, g.nameOf(l) + " (names the group head as ultimate parent, not on its chain)"),
        s("circle", { class: "dot field", cx, cy, r: R - 1 })));
    });
    if (fieldN > fieldShown.length)
      svg.append(s("text", { class: "el", x: width - 28, y: fieldTop + 22, "text-anchor": "end" }, `+${fieldN - fieldShown.length} more`));
  }
  return { svg, shown, total, width, height };
}

/**
 * History picture. g = one entry of data/history.json (nodes, edges with the publishes they appear in,
 * verdicts per publish). Shows the changed part of the group: owners that changed verdict or lost/gained a
 * link, plus the owners above them. Same layout for every date, so two dates can sit side by side.
 */
export function historyLayout(g, root, firstKey, lastKey) {
  const nm = new Map(g.nodes.map((n) => [n[0], n]));
  const pres = (e, k) => e[2].includes(k);
  const changed = new Set();
  const vf = g.verdicts[firstKey] || {}, vl = g.verdicts[lastKey] || {};
  for (const c of new Set([...Object.keys(vf), ...Object.keys(vl)])) if (vf[c] !== vl[c]) changed.add(c);
  for (const e of g.edges) if (pres(e, firstKey) !== pres(e, lastKey)) { changed.add(e[0]); changed.add(e[1]); }
  const parentsOf = new Map();
  for (const [c, p] of g.edges) (parentsOf.get(c) || parentsOf.set(c, []).get(c)).push(p);
  const keep = new Set([root]);
  const st = [...changed];
  while (st.length) {
    const x = st.pop();
    if (keep.has(x)) continue;
    keep.add(x);
    for (const p of parentsOf.get(x) || []) st.push(p);
  }
  const kids = new Map();
  for (const [c, p] of g.edges) if (keep.has(c) && keep.has(p)) (kids.get(p) || kids.set(p, []).get(p)).push(c);
  const placed = new Map();
  const walk = (lei, depth) => {
    const t = { lei, depth, kids: [] };
    placed.set(lei, t);
    for (const c of (kids.get(lei) || []).sort()) if (!placed.has(c)) t.kids.push(walk(c, depth + 1));
    return t;
  };
  const tree = walk(root, 0);
  let slot = 0;
  (function place(t) {
    if (!t.kids.length) t.slot = slot++;
    else { t.kids.forEach(place); t.slot = (t.kids[0].slot + t.kids[t.kids.length - 1].slot) / 2; }
  })(tree);
  const HW = 196, HG = 22, HH = 66, VG = 52;
  const maxD = Math.max(...[...placed.values()].map((t) => t.depth));
  for (const t of placed.values()) {
    t.x = 6 + t.slot * (HW + HG); t.y = 8 + t.depth * (HH + VG); t.cx = t.x + HW / 2; t.h = HH;
    const n = nm.get(t.lei) || [t.lei, t.lei, ""];
    t.name = n[1] || n[0]; t.country = n[2];
  }
  const edges = g.edges.filter(([c, p]) => placed.has(c) && placed.has(p));
  return { placed, edges, changed, HW, HH, width: Math.max(1, slot) * (HW + HG) - HG + 12, height: 8 + (maxD + 1) * (HH + VG) - VG + 8 };
}

export function historyGraph(g, L, key, firstKey, title) {
  const id = "hg" + ++uid;
  const inGroup = new Set([...(g.chain[key] || []), ...(g.field[key] || [])]);
  const svg = s("svg", { class: "chart history", viewBox: `0 0 ${L.width} ${L.height}`, role: "img", style: `--w:${L.width}`,
    "aria-labelledby": `${id}-t` }, s("title", { id: `${id}-t` }, title), defs(id));
  const edges = s("g", { class: "edges" });
  for (const [c, p, snaps] of L.edges) {
    const a = L.placed.get(c), b = L.placed.get(p);
    const here = snaps.includes(key);
    let cls = "", marker = "a", label = null;
    if (!here) {
      const earlier = snaps.some((k) => k < key);
      cls = earlier ? "gone" : "ghost";
      marker = null;
      label = earlier ? "link gone" : "link not there yet";
    }
    edges.append(elbow(a, b, cls, marker, id));
    if (label) edges.append(s("text", { class: "el " + (cls === "gone" ? "v" : ""), x: a.cx + 8, y: b.y + b.h + 30 }, label));
  }
  svg.append(edges);
  const boxes = s("g", { class: "boxes" });
  for (const t of L.placed.values()) {
    const v = (g.verdicts[key] || {})[t.lei];
    const isRoot = t.depth === 0;
    const was = (g.verdicts[firstKey] || {})[t.lei];
    const changed = L.changed.has(t.lei);
    const cls = ["gn", "hn", isRoot ? "head" : "", !isRoot && !inGroup.has(t.lei) ? "ghost" : "", changed && v !== was ? "flip" : ""].filter(Boolean).join(" ");
    const lines = wrap(t.name, L.HW - 22, 2);
    const kids = [s("title", {}, `${t.name} (${t.lei})`), s("rect", { class: "box", x: t.x, y: t.y, width: L.HW, height: L.HH, rx: 2 })];
    lines.forEach((ln, i) => kids.push(s("text", { class: "nm", x: t.x + 11, y: t.y + 20 + i * 18 }, ln)));
    const status = isRoot ? "Group top" : v ? LABELS[v] || v : inGroup.has(t.lei) ? "Not checked" : "Not in the group";
    kids.push(s("text", { class: "tg verd hv", x: t.x + 11, y: t.y + L.HH - 9, "data-v": v || "" }, status));
    const grp = s("g", { class: cls, "data-v": v || "" }, kids);
    boxes.append(isRoot ? grp : s("a", { href: `#/lei/${t.lei}`, class: "gl", "aria-label": `Open ${t.name}` }, grp));
  }
  svg.append(boxes);
  return { svg, width: L.width, height: L.height };
}

function isBelow(kids, top, lei) {
  const st = [top];
  while (st.length) {
    const x = st.pop();
    for (const k of kids.get(x) || []) { if (k === lei) return true; st.push(k); }
  }
  return false;
}

export { LABELS };
