// Things the other scripts don't look at. Run on the old build first: every line should fail there.
import * as lib from "./lib.mjs";
import { ok, done, BASE, SHOTS, signedIn, F } from "./lib.mjs";
const browser = await lib[process.env.ENGINE ?? "chromium"].launch();
const A = "aman@alpha.test", P = "priya@alpha.test", M = "meera@alpha.test";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const text = async (page, sel = "main") => (await page.locator(sel).first().innerText()).replace(/\s*\n\s*/g, " | ");
const go = (page, path) => page.goto(BASE + path, { waitUntil: "networkidle" });
const onScreen = (page, want) => page.evaluate((w) => { const n = [...document.querySelectorAll("[role=status], [role=alert]")].find((e) => e.textContent.includes(w)); if (!n) return null;
  const b = n.getBoundingClientRect(), hit = document.elementFromPoint(b.left + 30, b.top + b.height / 2); return { top: Math.round(b.top), bottom: Math.round(b.bottom), h: innerHeight, covered: !n.contains(hit) }; }, want);
const seen = (w) => w && w.top >= 0 && w.bottom <= w.h && !w.covered;
const only = process.env.ONLY?.split(",");
const part = async (name, f) => { if (only && !only.includes(name)) return; console.log(`\n-- ${name}`); try { await f(); } catch (e) { ok(`${name}: the script got through`, false, e.message.split("\n").slice(0, 3).join(" ")); } };

await part("sign out fails", async () => {
  const { ctx, page } = await signedIn(browser, P);
  await page.locator("nav a:has-text('My tasks')").click(); await sleep(400);
  await page.route("**/auth/logout", (r) => r.abort());
  await page.click("text=Sign out"); await sleep(600);
  ok("sign out on a dead line says it didn't work", /sign(ing|ed)? ?out didn't work/i.test(await text(page, "#root")), (await page.locator("[role=alert]").count()) ? await text(page, "[role=alert]") : "no message");
  await page.unroute("**/auth/logout"); await page.click("text=Sign out"); await sleep(900);
  ok("the second try works, without the old message", await page.locator("main.login").count() === 1 && !/didn't work/i.test(await text(page, "#root")));
  for (const n of [1, 2]) {
    await page.evaluate(() => history.back()); await sleep(900);
    const shown = await page.evaluate(() => document.body.innerText.replace(/\s+/g, " "));
    ok(`going back ${n} page(s) after signing out shows no name or meetings`, !/Priya|Sign out/.test(shown), shown.slice(0, 80));
  }
  await ctx.close();
});
await part("server down", async () => {
  const ctx = await browser.newContext(); const page = await ctx.newPage();
  await page.route("**/api/**", (r) => r.abort());
  await go(page, "/").catch(() => {}); await page.waitForSelector("#dev-email");
  let tries = 0; page.on("request", (r) => { if (r.url().endsWith("/api/me")) tries++; });
  await page.fill("#dev-email", "half typed"); await page.evaluate(() => { document.querySelector("main.login").dataset.mark = "1"; });
  for (let i = 0; i < 40 && !tries; i++) await sleep(500);
  await sleep(700);
  ok("a retry every 10 seconds leaves the sign-in page and what was typed alone", tries > 0 && await page.evaluate(() => document.querySelector("main.login")?.dataset.mark === "1" && document.querySelector("#dev-email").value === "half typed"), `${tries} retry seen`);
  await ctx.close();
});
await part("upload date", async () => {
  const { ctx, page } = await signedIn(browser, M);
  await page.click("button:has-text('Upload recording')"); await page.setInputFiles("#file", F + "standup.wav"); await page.check("[name=consent]"); await page.fill("#title", "Odd date");
  let sent = 0; page.on("request", (r) => { if (/PUT|POST/.test(r.method())) sent++; });
  for (const d of ["0026-12-16T10:00", "9999-12-31T23:59"]) {
    await page.fill("#started_at", d); await page.click("button:has-text('Upload and create notes')"); await sleep(700);
    ok(`${d} is stopped in the form`, sent === 0 && await page.locator("form.drawer").count() === 1, `${sent} request(s) sent; browser says: ${await page.evaluate(() => document.querySelector("#started_at")?.validationMessage)}`);
    if (!await page.locator("form.drawer").count()) { await page.click("button:has-text('Upload recording')"); await page.setInputFiles("#file", F + "standup.wav"); await page.check("[name=consent]"); } sent = 0;
  }
  // the server's answer, for what the browser can't know
  await page.evaluate(() => { const n = new Date(); document.querySelector("#started_at").value = `${n.toLocaleDateString("en-CA")}T00:05`; });
  await page.fill("#title", "Outsider"); await page.fill("#participants", "someone@outside.com"); let pieces = 0; page.on("request", (r) => { if (r.method() === "PUT") pieces++; });
  await page.click("button:has-text('Upload and create notes')"); await sleep(1500);
  ok("an outside guest is refused in the form, before sending", pieces === 0 && /not allowed by policy/.test(await text(page, "form.drawer").catch(() => "")), `${pieces} piece(s) sent`);
  await ctx.close();
});
await part("double click on upload", async () => {
  const { ctx, page } = await signedIn(browser, M);
  await page.click("button:has-text('Upload recording')"); await page.setInputFiles("#file", F + "standup.wav"); await page.check("[name=consent]"); await page.fill("#title", "Clicked twice");
  await page.route("**/api/meetings", async (r) => { if (r.request().method() === "POST") await sleep(700); await r.continue(); });
  await page.dblclick("button:has-text('Upload and create notes')").catch(() => {}); await sleep(5000);
  const n = await page.evaluate(() => fetch("/api/meetings").then((r) => r.json()).then((a) => a.filter((m) => m.title === "Clicked twice").length));
  ok("a double click on Upload makes one meeting", n === 1, n);
  await ctx.close();
});
await part("translation, then process again", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/meetings/77"); page.on("dialog", (d) => d.accept());
  await page.route("**/translate", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ title: "t", summary: "SUMMARY Hindi", key_points: [], decisions: [], action_items: [], open_questions: [] }) }));
  await page.route("**/api/meetings/77", async (r) => { if (r.request().method() !== "GET") return r.continue(); const a = await r.fetch(); const j = await a.json(); if (page.again) Object.assign(j, { status: "processing", notes: null }); await r.fulfill({ response: a, json: j }); });
  await page.route("**/reprocess", (r) => { page.again = true; return r.fulfill({ status: 200, contentType: "application/json", body: '{"ok":true}' }); }); // nothing is really processed again
  await page.locator("select[aria-label='Show notes in another language']").selectOption("Hindi"); await sleep(400);
  await page.click("button:has-text('Process again')"); await sleep(900);
  ok("after Process again, the old translation is gone", !/SUMMARY Hindi/.test(await text(page)), (await text(page)).slice(0, 120));
  page.again = false; await sleep(4500);
  ok("and the new notes are shown in their own language", /Summary/.test(await text(page)) && !/SUMMARY Hindi/.test(await text(page)));
  await ctx.close();
});
await part("where messages appear", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/tasks"); await page.route("**/action-items/**", (r) => r.fulfill({ status: 409, contentType: "application/json", body: '{"detail":"These tasks have changed. Reload the page and try again."}' }));
  const boxes = page.locator("section:has(h2:has-text('Assigned to others')) input[type=checkbox]:not([disabled])"), last = (await boxes.count()) ? boxes.last() : page.locator(".tasks input[type=checkbox]:not([disabled])").last();
  await last.scrollIntoViewIfNeeded(); await last.click(); await sleep(500);
  ok("My tasks: the reason for a failed tick is on the screen", seen(await onScreen(page, "These tasks have changed")), JSON.stringify(await onScreen(page, "These tasks have changed")));
  await go(page, "/meetings/1"); const box = page.locator(".notes .task input[type=checkbox]").last(); await box.scrollIntoViewIfNeeded(); await box.click(); await sleep(500);
  ok("meeting: the reason for a failed tick is on the screen and not covered", seen(await onScreen(page, "These tasks have changed")), JSON.stringify(await onScreen(page, "These tasks have changed")));
  await page.screenshot({ path: `${SHOTS}/message-sticky.png` });
  await ctx.close();
});
await part("calendar", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/calendar"); let sent = 0; page.on("request", (r) => { if (r.method() === "POST") sent++; });
  await page.fill("#ct", "Long ago"); await page.fill("#cs", "2020-01-01T10:00"); await page.click("button:has-text('Schedule meeting')"); await sleep(900);
  ok("a meeting in the past is stopped in the form", sent === 0, `${sent} request(s) sent`);
  await ctx.close();
});
await browser.close();
done();
