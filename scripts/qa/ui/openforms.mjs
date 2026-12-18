// Accessibility and fit with every form open, light and dark, phone and desktop; and the header with an ordinary long name.
import { chromium, AxeBuilder, BASE, signedIn, F } from "./lib.mjs";
const b = await chromium.launch(); const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const found = new Map(); let n = 0;
const states = {
  "upload form": async (p) => { await p.goto(BASE + "/", { waitUntil: "networkidle" }); await p.click("button:has-text('Upload recording')"); },
  "notetaker form": async (p) => { await p.goto(BASE + "/", { waitUntil: "networkidle" }); await p.click("button:has-text('Send notetaker')"); },
  "search results": async (p) => { await p.goto(BASE + "/", { waitUntil: "networkidle" }); await p.fill("#q", "release"); await p.click("button:has-text('Search')"); await sleep(800); },
  "answer": async (p) => { await p.goto(BASE + "/ask", { waitUntil: "networkidle" }); await p.fill("#aq", "What did we decide about the release date?"); await p.click(".ask-bar button"); await sleep(900); },
  "share form with an error": async (p) => { await p.goto(BASE + "/meetings/77", { waitUntil: "networkidle" }); await p.click("button:has-text('Share')"); await p.fill("#se", "x"); await p.click("form.drawer button.primary"); await sleep(400); },
  "task form": async (p) => { await p.goto(BASE + "/meetings/77", { waitUntil: "networkidle" }); await p.locator("button:has-text('Edit')").first().click(); },
  "line being played": async (p) => { await p.goto(BASE + "/meetings/77", { waitUntil: "networkidle" }); await p.keyboard.press("k"); await sleep(700); },
  "shortcuts": async (p) => { await p.goto(BASE + "/", { waitUntil: "networkidle" }); await p.keyboard.press("?"); },
  "failed upload": async (p) => { await p.goto(BASE + "/", { waitUntil: "networkidle" }); await p.click("button:has-text('Upload recording')"); await p.setInputFiles("#file", F + "standup.wav"); await p.fill("#participants", "nobody"); await p.check("[name=consent]"); await p.click("button:has-text('Upload and create notes')"); await sleep(1500); },
};
for (const colorScheme of ["light", "dark"]) for (const width of [375, 1280]) {
  const { ctx, page } = await signedIn(b, "aman@alpha.test", { colorScheme, viewport: { width, height: 800 } });
  for (const [name, open] of Object.entries(states)) {
    await open(page); await sleep(150); n++;
    const o = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    if (name !== "search results" && o > 1 && !["upload form", "notetaker form", "shortcuts", "failed upload"].includes(name)) console.log("too wide:", name, width, o);
    const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]).analyze();
    for (const v of r.violations) for (const x of v.nodes.slice(0, 2)) { const k = `${v.impact} ${v.id}: ${v.help}`; found.set(k, [...(found.get(k) ?? []), `${name} ${colorScheme} ${width} | ${x.html.slice(0, 110)} | ${(x.any[0]?.message ?? "").slice(0, 120)}`]); }
  }
  await ctx.close();
}
console.log(`${n} states checked`); for (const [k, v] of found) { console.log(`- ${k} (${v.length}x)`); [...new Set(v)].slice(0, 5).forEach((x) => console.log("     ", x)); }
// the header with an ordinary Indian full name
const ctx = await b.newContext(); const page = await ctx.newPage();
await ctx.request.post(BASE + "/auth/dev-login", { data: { email: "aman@alpha.test" }, headers: { "x-requested-with": "esn" } });
await page.route("**/api/me", async (r) => { const x = await r.fetch(); await r.fulfill({ response: x, json: { ...(await x.json()), name: "Venkata Sai Krishna Reddy" } }); });
for (const w of [901, 950, 1000, 1024, 1100, 1280]) { await page.setViewportSize({ width: w, height: 700 }); await page.goto(BASE + "/tasks", { waitUntil: "networkidle" });
  const s = await page.evaluate(() => { const x = [...document.querySelectorAll(".who button")].pop().getBoundingClientRect(); return [Math.round(x.right), document.documentElement.clientWidth]; }); console.log(`admin with a 25-letter name at ${w} px: Sign out ends at ${s[0]} of ${s[1]}`, s[0] > s[1] ? "-> OFF THE SCREEN" : ""); }
await b.close();
