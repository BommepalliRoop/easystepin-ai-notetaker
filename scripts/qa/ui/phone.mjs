// The main jobs on a phone with a finger, the keyboard-only path, the print page, and a person in New York.
import { chromium, webkit, devices, AxeBuilder, ok, done, BASE, SHOTS, signedIn, F } from "./lib.mjs";
const A = "aman@alpha.test", P = "priya@alpha.test", M = "meera@alpha.test";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const text = async (page, sel = "main") => (await page.locator(sel).first().innerText()).replace(/\s*\n\s*/g, " | ");
const go = (page, path) => page.goto(BASE + path, { waitUntil: "networkidle" });

{ // an iPhone, in Safari's engine
  const b = await webkit.launch(); const { ctx, page } = await signedIn(b, M, devices["iPhone 15"]);
  ok("phone: no sideways scrolling on the first page", await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.tap("button:has-text('Upload recording')"); await page.setInputFiles("#file", F + "standup.wav"); await page.fill("#title", "From my phone"); await page.tap("[name=consent]");
  await page.screenshot({ path: `${SHOTS}/phone-upload.png`, fullPage: true });
  await page.tap("button:has-text('Upload and create notes')"); await sleep(3000);
  ok("phone: an upload works", await page.locator(".mtitle:has-text('From my phone')").count() === 1);
  await page.locator(".mrow:has-text('From my phone')").tap(); await sleep(6000); await page.reload({ waitUntil: "networkidle" });
  ok("phone: the notes are there", /Summary/.test(await text(page)), (await text(page)).slice(0, 160));
  await page.tap("button:has-text('Share')"); await sleep(200); const box = await page.locator("form.drawer").boundingBox();
  ok("phone: the share form opens inside the screen", box && box.x >= 0 && box.x + box.width <= 394, JSON.stringify(box)); await page.screenshot({ path: `${SHOTS}/phone-share.png` });
  for (const [l, p] of [["My tasks", "/tasks"], ["Ask", "/ask"], ["Calendar", "/calendar"], ["Meetings", "/"]]) { await page.locator("nav a", { hasText: new RegExp(`^${l}$`) }).tap(); await sleep(400); ok(`phone: the ${l} button at the bottom works`, new URL(page.url()).pathname === p); }
  // small targets: everything a finger has to hit, with the invisible space around it counted
  const { ctx: c2, page: p2 } = await signedIn(b, A, devices["iPhone 15"]); await go(p2, "/meetings/77");
  const small = await p2.evaluate(() => [...document.querySelectorAll("button, a, input, select")].filter((e) => e.offsetParent).map((e) => { const r = e.getBoundingClientRect(), a = getComputedStyle(e, "::after"); const grow = a.position === "absolute" && a.content !== "none" && !e.matches(".pin") ? [-parseFloat(a.left) * 2 || 0, -parseFloat(a.top) * 2 || 0] : [0, 0]; return { t: (e.getAttribute("aria-label") || e.textContent || e.id).trim().slice(0, 30), w: Math.round(r.width + grow[0]), h: Math.round(r.height + grow[1]) }; }).filter((x) => x.w && (x.w < 24 || x.h < 24)));
  ok("phone: nothing to tap is smaller than 24 by 24", small.length === 0, JSON.stringify(small).slice(0, 300));
  await b.close();
}
{ // only the keyboard: sign in, open a meeting, tick a task, share it
  const b = await chromium.launch(); const ctx = await b.newContext({ viewport: { width: 1280, height: 800 } }); const page = await ctx.newPage();
  const at = () => page.evaluate(() => { const e = document.activeElement; return (e.getAttribute("aria-label") || e.textContent || e.id || e.tagName).trim().slice(0, 60); });
  const tabTo = async (want, max = 80) => { for (let i = 0; i < max; i++) { await page.keyboard.press("Tab"); if (want.test(await at())) return i + 1; } return null; };
  const ring = () => page.evaluate(() => { const s = getComputedStyle(document.activeElement); return s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2; });
  await go(page, "/"); await tabTo(/dev-email/i, 20); await page.locator("#dev-email").focus(); await page.keyboard.type(A); await page.keyboard.press("Enter"); await page.waitForSelector(".who"); await page.waitForLoadState("networkidle");
  await page.evaluate(() => document.activeElement.blur()); await page.keyboard.press("Tab"); ok("keyboard: the first Tab offers Skip to content", /Skip to content/.test(await at())); await page.keyboard.press("Enter");
  let n = await tabTo(/Mobile app release review/, 120); ok("keyboard: the meeting can be reached", n !== null, `${n} presses`); ok("keyboard: the focused item has a visible ring", await ring()); await page.keyboard.press("Enter"); await sleep(900);
  ok("keyboard: Enter opens it", /\/meetings\/77/.test(page.url()));
  n = await tabTo(/^Share$/, 30); ok("keyboard: Share can be reached", n !== null, `${n} presses`); await page.keyboard.press("Enter"); await sleep(200);
  n = await tabTo(/^se$/, 40); ok("keyboard: the address box in the share form can be reached", n !== null, `${n} presses after the button`);
  await page.keyboard.press("Escape"); await page.evaluate(() => document.activeElement.blur()); await sleep(100);
  await go(page, "/tasks"); n = await tabTo(/^Mark /, 30); await page.keyboard.press("Space"); await sleep(500); ok("keyboard: Space ticks a task", await page.locator(".task.done").count() === 1, `${n} presses`); await page.keyboard.press("Space"); await sleep(300);
  await go(page, "/admin"); n = await tabTo(/^Policy$/, 30); await page.keyboard.press("Enter"); await sleep(400); ok("keyboard: the admin tabs can be reached and opened", await page.locator("#cm").count() === 1, `${n} presses`);
  await page.setViewportSize({ width: 375, height: 800 }); await go(page, "/admin"); await sleep(300);
  const wide = await page.evaluate(() => [...document.querySelectorAll(".list")].map((e) => [e.scrollWidth > e.clientWidth, e.tabIndex]));
  console.log("   phone-width usage table: scrolls sideways / can take the keyboard:", JSON.stringify(wide));
  await b.close();
}
{ // print
  const b = await chromium.launch(); const { ctx, page } = await signedIn(b, A); await go(page, "/meetings/77"); await page.emulateMedia({ media: "print" }); await page.setViewportSize({ width: 794, height: 1123 });
  const t = await text(page, "body"); ok("print: buttons and menus are left out, notes and transcript stay", !/Sign out|Print or PDF|Delete meeting|Ask about this meeting/.test(t) && /Summary/.test(t) && /Transcript/.test(t), t.slice(0, 140));
  await page.screenshot({ path: `${SHOTS}/print.png`, fullPage: true }); await page.pdf({ path: `${SHOTS}/print.pdf` }); await b.close();
}
{ // the same task seen from New York: the same calendar day
  const b = await chromium.launch(); const a = await signedIn(b, A, { timezoneId: "Asia/Kolkata", locale: "en-GB" }), n = await signedIn(b, A, { timezoneId: "America/New_York", locale: "en-GB" });
  const due = async (p) => { await go(p, "/meetings/77"); return (await text(p, ".tasks")).match(/(due|Due) \d+ \w+ \d+/g)?.join(", "); };
  const x = await due(a.page), y = await due(n.page); ok("a deadline is the same day in India and New York", x && x === y, `${x} / ${y}`); await b.close();
}
{ // a long name and company in the header
  const b = await chromium.launch(); const ctx = await b.newContext({ viewport: { width: 1024, height: 800 } }); const page = await ctx.newPage();
  await ctx.request.post(BASE + "/auth/dev-login", { data: { email: "lakshmi@alpha.test", name: "Lakshmi Venkataramanan-Subrahmanyam Krishnamurthy Iyer of Thiruvananthapuram" }, headers: { "x-requested-with": "esn" } });
  await go(page, "/"); const o = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]); ok("a very long name fits in the header at 1024 px", o[0] <= o[1], o.join(" of ")); await page.screenshot({ path: `${SHOTS}/longname.png` }); await b.close();
}
done();
