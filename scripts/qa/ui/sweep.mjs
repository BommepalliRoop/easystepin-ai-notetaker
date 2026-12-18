// Every page, as admin and member, at phone to desktop widths, light and dark: layout, accessibility (axe), console errors, hostile text.
import { chromium, AxeBuilder, SHOTS } from "./lib.mjs";
const browser = await chromium.launch();
const ADMIN = "http://127.0.0.1:8201", MEMBER = "http://127.0.0.1:8202", OUT = "http://127.0.0.1:8200";
const pages = [
  [OUT, "/"], [OUT, "/meetings/1"],
  ...["/", "/tasks", "/ask", "/calendar", "/admin", "/nothing-here", "/meetings/999999", ...[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 77].map((n) => `/meetings/${n}`)].map((p) => [ADMIN, p]),
  ...["/", "/tasks", "/calendar", "/admin", "/meetings/1", "/meetings/2", "/meetings/3"].map((p) => [MEMBER, p]),
];
const who = { [OUT]: "signed out", [ADMIN]: "admin", [MEMBER]: "member" };
const wide = new Map(), axe = new Map(), noise = new Map(), small = new Map();
const add = (map, k, v) => map.set(k, [...(map.get(k) ?? []), v]);
const adminTabs = async (page) => (await page.locator(".tabs button, .tabs a").allInnerTexts()).map((t) => t.trim());

async function check(page, where, scheme, w) {
  const r = await page.evaluate(() => {
    const W = document.documentElement.clientWidth, out = { sw: document.documentElement.scrollWidth, W, bad: [], title: document.title, small: [] };
    const scrolls = (e) => { for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) if (/auto|scroll|hidden|clip/.test(getComputedStyle(p).overflowX)) return true; return false; };
    if (out.sw > W + 1) for (const e of document.querySelectorAll("body *")) {
      const b = e.getBoundingClientRect();
      if (b.width && b.right > W + 1 && !scrolls(e) && ![...e.children].some((c) => c.getBoundingClientRect().right > W + 1)) out.bad.push(`${e.tagName.toLowerCase()}.${String(e.className).slice(0, 30)} +${Math.round(b.right - W)}px "${(e.textContent ?? "").trim().slice(0, 24)}"`);
    }
    return out;
  });
  if (r.sw > r.W + 1) add(wide, `${where}`, `${w}px: ${r.sw - r.W}px too wide: ${[...new Set(r.bad)].slice(0, 3).join(" ; ")}`);
  const planted = await page.evaluate(() => document.querySelectorAll("#root script, #root iframe, #root [onerror], #root [onload], #root a[href^='javascript' i]").length);
  if (r.title === "XSS" || planted) add(noise, "HOSTILE TEXT RAN", `${where} ${w} title ${r.title.slice(0, 20)} planted ${planted}`);
}
let n = 0;
for (const scheme of ["light", "dark"]) {
  for (const [base, path] of pages) {
    const ctx = await browser.newContext({ colorScheme: scheme, viewport: { width: 1280, height: 800 } });
    const page = await ctx.newPage();
    const where = `${who[base]} ${path}`;
    page.on("pageerror", (e) => add(noise, "page error: " + e.message.slice(0, 120), where));
    page.on("console", (m) => m.type() === "error" && !/401|404/.test(m.text()) && add(noise, "console: " + m.text().slice(0, 160), where));
    page.on("dialog", (d) => { add(noise, "DIALOG " + d.message(), where); d.dismiss(); });
    await page.goto(base + path, { waitUntil: "networkidle" });
    const tabs = path === "/admin" && base === ADMIN ? await adminTabs(page) : [null];
    for (const tab of tabs) {
      const here = where + (tab ? ` > ${tab}` : "");
      if (tab) { await page.locator(".tabs button, .tabs a", { hasText: tab }).first().click(); await page.waitForLoadState("networkidle"); await page.waitForTimeout(250); }
      for (const w of scheme === "light" ? [320, 375, 768, 1024, 1280, 1920] : [375, 1280]) {
        await page.setViewportSize({ width: w, height: 800 }); await page.waitForTimeout(60);
        await check(page, here, scheme, w); n++;
        if ([375, 1280].includes(w)) {
          if (scheme === "light" || /\/(77|1)?$/.test(path)) await page.screenshot({ path: `${SHOTS}/${scheme}-${w}-${here.replace(/\W+/g, "_")}.png` });
          const ax = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]).analyze();
          for (const v of ax.violations) for (const node of v.nodes.slice(0, 3)) add(axe, `${v.impact} ${v.id}: ${v.help}`, `${here} ${scheme} ${w} | ${node.html.slice(0, 130)}`);
        }
      }
    }
    await ctx.close();
  }
}
await browser.close();
const print = (t, m, k = 4) => { console.log(`\n=== ${t}: ${m.size}`); for (const [a, b] of m) { console.log(`- ${a}  (${b.length}x)`); [...new Set(b)].slice(0, k).forEach((x) => console.log("     ", x)); } };
console.log(`${n} page views checked`);
print("pages wider than the screen", wide, 6); print("accessibility (axe)", axe); print("errors", noise);
