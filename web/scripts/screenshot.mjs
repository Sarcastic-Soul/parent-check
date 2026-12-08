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
const run = async (name, vp, steps) => {
  const ctx = await browser.newContext({ viewport: vp });
  const page = await ctx.newPage();
  page.on("console", (m) => { if (["error", "warning"].includes(m.type())) errors.push(`${name}: ${m.text()}`); });
  page.on("pageerror", (e) => errors.push(`${name}: ${e.message}`));
  const t = Date.now();
  await page.goto(base);
  await page.waitForSelector("#status[data-ready=true]", { timeout: 60000 });
  console.log(name, "ready after", Date.now() - t, "ms;", await page.textContent("#status"));
  await steps(page);
  await ctx.close();
};
await run("desktop", { width: 1440, height: 900 }, async (p) => {
  await p.screenshot({ path: `${out}/summary-1440.png`, fullPage: true });
  await p.fill("#q", "hsbc hold"); await p.waitForSelector(".hit");
  await p.screenshot({ path: `${out}/search-1440.png` });
  await p.click(".chip >> nth=0"); await p.waitForSelector("#ename");
  await p.screenshot({ path: `${out}/live-conflict-1440.png`, fullPage: true });
  await p.click(".cy >> nth=0 >> summary");
  await p.click(".cut >> nth=0"); await p.waitForSelector(".whatif");
  await p.screenshot({ path: `${out}/whatif-1440.png`, fullPage: true });
  await p.goto(base + "#/lei/MLU0ZO3ML4LN2LL2TL39"); await p.waitForSelector("#ename");
  await p.screenshot({ path: `${out}/group-1440.png`, fullPage: true });
  for (let i = 1; i < 6; i++) { await p.click(".chip >> nth=" + i); await p.waitForSelector("#ename"); await p.screenshot({ path: `${out}/chip${i}-1440.png`, fullPage: true }); }
});
await run("mobile", { width: 390, height: 844 }, async (p) => {
  await p.screenshot({ path: `${out}/summary-390.png`, fullPage: true });
  await p.click(".chip >> nth=0"); await p.waitForSelector("#ename");
  await p.screenshot({ path: `${out}/entity-390.png`, fullPage: true });
});
await browser.close();
console.log(errors.length ? "CONSOLE PROBLEMS:\n" + errors.join("\n") : "no console errors");
process.exit(errors.length ? 1 : 0);
