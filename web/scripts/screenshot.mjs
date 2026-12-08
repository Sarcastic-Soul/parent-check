// Headless-browser smoke test + screenshots. Usage: node scripts/screenshot.mjs [baseUrl] [outDir]
// Needs a Chrome/Chromium: set CHROME=/path/to/chrome or install Playwright browsers.
import { chromium } from "playwright";
import { mkdirSync } from "node:fs";

const base = process.argv[2] || "http://localhost:8765/";
const out = process.argv[3] || "screenshots";
mkdirSync(out, { recursive: true });
const exe = process.env.CHROME || (process.platform === "linux" ? "/usr/bin/google-chrome" : undefined);
const browser = await chromium.launch({ executablePath: exe, headless: true });
const errors = [];
const CASES = {
  "live-conflict": "635400NEKI3GVELG6678",
  "branch-gap": "549300RL1RRI2KDVNN22",
  "cycle": "549300GQIS1PNPSKCJ58",
  "benign-gap": "254900Q363XBNDB4T381",
  "stale": "2MBRRF3MRSL4LVGQEW34",
  "overshoot": "254900IEQ8586NMY0F81",
  "group-hsbc": "MLU0ZO3ML4LN2LL2TL39",
  "group-tata": "335800YLT7FVL71YN622",
  "fix-list": "21380018R31CY58TNW27",
  "history-anz": "JHE42UYNWWTJB8YTTU19",
};
const FIXLINK = "#/lei/21380018R31CY58TNW27/link/8945002Q8CO1BE22YD65/9845009C87FD8753EC91";
const WHATIF = "#/lei/213800ERO439T4OK4R61/without/213800T2FNIBQHLJ2U02";
const run = async (name, vp, steps, loadingShot) => {
  const ctx = await browser.newContext({ viewport: vp });
  const page = await ctx.newPage();
  page.on("console", (m) => { if (["error", "warning"].includes(m.type())) errors.push(`${name}: ${m.text()}`); });
  page.on("pageerror", (e) => errors.push(`${name}: ${e.message}`));
  const t = Date.now();
  await page.goto(base);
  if (loadingShot) { await page.waitForTimeout(700); await page.screenshot({ path: `${out}/${loadingShot}` }); }
  await page.waitForSelector("#status[data-ready=true]", { timeout: 60000 });
  console.log(name, "ready after", Date.now() - t, "ms;", await page.textContent("#status"));
  await steps(page);
  await ctx.close();
};
const open = async (p, hash, file, full = true) => {
  await p.evaluate((h) => { location.hash = h; }, hash);
  await p.waitForTimeout(500);
  await p.waitForFunction(() => !document.querySelector("#entityView").hasAttribute("aria-busy") && document.querySelector("#ename"));
  await p.screenshot({ path: `${out}/${file}`, fullPage: full });
};
await run("desktop", { width: 1440, height: 900 }, async (p) => {
  await p.waitForTimeout(400);
  await p.screenshot({ path: `${out}/home-fold-1440.png` });
  await p.screenshot({ path: `${out}/home-full-1440.png`, fullPage: true });
  await p.fill("#q", "hsbc hold"); await p.waitForSelector(".hit");
  await p.screenshot({ path: `${out}/search-1440.png` });
  await p.fill("#q", "hsbk holdngs"); await p.waitForSelector(".fznote"); await p.waitForTimeout(300);
  await p.screenshot({ path: `${out}/search-fuzzy-1440.png` });
  const fz = await p.textContent("#searchHint"); console.log("fuzzy hint:", fz);
  await p.fill("#q", "osterreich"); await p.waitForTimeout(500);
  console.log("accent search hits:", await p.$$eval(".hit .hname", (e) => e.map((x) => x.textContent).slice(0, 3)));
  await p.fill("#q", "ZZZZZZZZZZZZZZZZZZ00"); await p.waitForTimeout(400);
  await p.screenshot({ path: `${out}/search-unknown-lei-1440.png` });
  await p.fill("#q", ""); 
  for (const [k, lei] of Object.entries(CASES)) await open(p, "#/lei/" + lei, `${k}-1440.png`);
  await open(p, "#/lei/AAAAAAAAAAAAAAAAAA00", "unknown-lei-1440.png", false);
  await open(p, WHATIF, "whatif-1440.png");
  await open(p, FIXLINK, "link-test-1440.png");
  await p.click(".cy >> nth=0 >> summary");
}, "loading-1440.png");
await run("mobile", { width: 390, height: 844 }, async (p) => {
  await p.waitForTimeout(400);
  const sw = await p.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
  console.log("mobile home scrollWidth", sw.join(" / "));
  await p.screenshot({ path: `${out}/home-fold-390.png` });
  await p.screenshot({ path: `${out}/home-full-390.png`, fullPage: true });
  for (const k of ["live-conflict", "branch-gap", "cycle", "group-hsbc"]) {
    await open(p, "#/lei/" + CASES[k], `${k}-390.png`);
    console.log("mobile", k, "scrollWidth", (await p.evaluate(() => [document.documentElement.scrollWidth, innerWidth])).join(" / "));
  }
  await open(p, WHATIF, "whatif-390.png");
  await open(p, FIXLINK, "link-test-390.png");
  await open(p, "#/lei/" + CASES["history-anz"], "history-anz-390.png");
  console.log("mobile whatif scrollWidth", (await p.evaluate(() => [document.documentElement.scrollWidth, innerWidth])).join(" / "));
}, "loading-390.png");
await browser.close();
console.log(errors.length ? "CONSOLE PROBLEMS:\n" + errors.join("\n") : "no console errors");
process.exit(errors.length ? 1 : 0);
