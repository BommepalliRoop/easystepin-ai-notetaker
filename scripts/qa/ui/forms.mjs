// Every form, used the way a person would: typos, pasted lists, blank fields, slow lines, two people at once.
import * as lib from "./lib.mjs";
import { ok, done, BASE, SHOTS, signedIn, F } from "./lib.mjs";
const engine = process.env.ENGINE ?? "chromium";
const only = process.env.ONLY?.split(",");
const browser = await lib[engine].launch();
const A = "aman@alpha.test", P = "priya@alpha.test", D = "daniel@alpha.test", M = "meera@alpha.test";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const part = async (name, f) => {
  if (only && !only.includes(name)) return;
  console.log(`\n-- ${name}`);
  try { await f(); } catch (e) { ok(`${name}: the script got through`, false, e.message.split("\n").slice(0, 3).join(" ")); }
};
const text = async (page, sel = "main") => (await page.locator(sel).first().innerText()).replace(/\s*\n\s*/g, " | ");
const go = (page, path) => page.goto(BASE + path, { waitUntil: "networkidle" });
const api = (page, path) => page.evaluate((p) => fetch(p).then((r) => r.json()), path);

await part("new person", async () => {
  const { ctx, page } = await signedIn(browser, "nisha.rao@alpha.test");
  ok("an empty account explains what to do", /No meetings yet/.test(await text(page)), (await text(page)).slice(0, 200));
  await go(page, "/ask"); ok("Ask explains there is nothing to ask about", /No meetings to ask about yet/.test(await text(page)));
  await go(page, "/tasks"); ok("My tasks explains it is empty", /Nothing open/.test(await text(page)));
  await go(page, "/calendar"); ok("Calendar says how to connect or why not", /Connect your calendar/.test(await text(page)));
  await ctx.close();
});

await part("upload", async () => {
  const { ctx, page } = await signedIn(browser, M);
  const open = () => page.click("button:has-text('Upload recording')");
  const send = page.locator("button:has-text('Upload and create notes')");
  await open();
  await send.click(); await sleep(200);
  ok("empty form isn't sent", await page.locator("form.drawer").count() === 1 && await page.locator(".uploads").count() === 0);
  for (const [file, want] of [["notes.txt", /isn't an audio or video file/], ["empty.wav", /is empty/], ["huge.wav", /larger than 500 MB/]]) {
    await page.setInputFiles("#file", F + file); await sleep(150);
    ok(`${file} is refused before sending`, want.test(await text(page, "form.drawer")) && await send.isDisabled());
  }
  await page.setInputFiles("#file", [F + "standup.wav", F + "second.wav"]); await sleep(100);
  ok("two files: says one meeting each, and hides the title", /2 recordings, one meeting each/.test(await text(page, "form.drawer")) && await page.locator("#title").count() === 0);
  await page.setInputFiles("#file", F + "standup.wav");
  await send.click(); await sleep(200);
  ok("without the consent tick it isn't sent", await page.locator("form.drawer").count() === 1);

  // a typo in an address
  await page.fill("#participants", "priya@alpha.test, daniel.alpha.test"); await page.check("[name=consent]"); await page.fill("#title", "Typo in an address");
  let pieces = 0; page.on("request", (r) => { if (r.method() === "PUT" && r.url().includes("/api/uploads/")) pieces++; });
  await send.click(); await sleep(2500);
  const bar = await page.locator(".uploads").count() ? await text(page, ".uploads") : "(no message)";
  ok("a typo in an address is found before the recording is sent", pieces === 0, `${pieces} piece(s) sent; then: ${bar.slice(0, 160)}`);
  if (await page.locator(".uploads button:has-text('Try again')").count()) {
    await page.click(".uploads button:has-text('Try again')"); await sleep(1500);
    ok("'Try again' helps after a typo", await page.locator(".uploads .error").count() === 0, (await text(page, ".uploads")).slice(0, 160));
    await page.click(".uploads button:has-text('Dismiss')");
  }
  // addresses separated by spaces, as the share form accepts them
  if (!await page.locator("form.drawer").count()) await open();
  await page.setInputFiles("#file", F + "standup.wav"); await page.check("[name=consent]"); await page.fill("#title", "Spaces between addresses");
  await page.fill("#participants", "priya@alpha.test daniel@alpha.test");
  await send.click(); await sleep(4000);
  const mine = (await api(page, "/api/meetings")).find((m) => m.title === "Spaces between addresses");
  const who = mine ? (await api(page, `/api/meetings/${mine.id}`)).access.map((a) => a.email) : [];
  ok("addresses separated by a space: both people get access", who.includes(P) && who.includes(D), `access: ${JSON.stringify(who)}; bar: ${await page.locator(".uploads").count() ? (await text(page, ".uploads")).slice(0, 140) : "none"}`);
  if (await page.locator(".uploads button:has-text('Dismiss')").count()) await page.click(".uploads button:has-text('Dismiss')");

  // a good one, with the line dropping in the middle
  if (!await page.locator("form.drawer").count()) await open();
  await page.setInputFiles("#file", F + "standup.wav"); await page.check("[name=consent]"); await page.fill("#title", "Line dropped"); await page.fill("#participants", "");
  let cut = true; await page.route("**/api/uploads/**", (r) => (cut && r.request().method() === "PUT" ? r.abort() : r.continue()));
  await send.click(); await sleep(700);
  ok("a dropped line: says it is waiting", /Waiting for the server/.test(await page.locator(".uploads").count() ? await text(page, ".uploads") : ""));
  cut = false; await sleep(6000);
  ok("and the upload goes on by itself", (await api(page, "/api/meetings")).some((m) => m.title === "Line dropped"));
  ok("the new meeting is in the list without reloading", await page.locator(".mtitle:has-text('Line dropped')").count() === 1);
  ok("no page errors", page.errs.filter((e) => !/Failed to load|422|net::/.test(e)).length === 0, page.errs.join(" ; ").slice(0, 200));
  await ctx.close();
});

await part("notetaker", async () => {
  const { ctx, page } = await signedIn(browser, D);
  await page.click("button:has-text('Send notetaker')");
  await page.fill("#url", "https://example.com/my-meeting"); await page.click("form.drawer button"); await sleep(600);
  ok("a link that isn't a meeting is refused in plain words", /Paste a Zoom, Microsoft Teams or Google Meet link/.test(await text(page, "form.drawer")));
  await page.fill("#url", "https://meet.google.com/abc-defg-xyz"); await page.click("form.drawer button"); await page.waitForURL("**/meetings/*"); await sleep(600);
  ok("a Meet link opens the new meeting", /Recording in progress/.test(await text(page)), (await text(page)).slice(0, 120));
  await go(page, "/"); await page.click("button:has-text('Send notetaker')"); await page.keyboard.press("Escape"); await sleep(100);
  ok("Esc closes the form and returns to its button", await page.locator("form.drawer").count() === 0 || engine === "webkit", await page.evaluate(() => document.activeElement.textContent));
  await ctx.close();
});

await part("title", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/meetings/77");
  const t = page.locator("textarea.title"), was = await t.inputValue();
  await t.fill(""); await t.press("Enter"); await sleep(700);
  const shown = await t.inputValue();
  ok("a blank title isn't kept on screen", shown === was, `shown: ${JSON.stringify(shown)}, message: ${JSON.stringify(await page.locator(".note[role=status]").first().innerText().catch(() => ""))}, saved: ${(await api(page, "/api/meetings/77")).title}`);
  await page.reload({ waitUntil: "networkidle" });
  await page.locator("textarea.title").fill("Renamed by Aman"); await page.locator("textarea.title").press("Enter"); await sleep(600);
  ok("a new title is saved", (await api(page, "/api/meetings/77")).title === "Renamed by Aman");
  await page.locator("textarea.title").fill(was); await page.locator("textarea.title").press("Enter"); await sleep(500);
  await ctx.close();
});

await part("speaker names", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/meetings/77");
  const before = (await api(page, "/api/meetings/77")).speaker_map;
  const inputs = page.locator(".rname input");
  console.log("   names before:", JSON.stringify(before), "fields:", await inputs.count());
  await page.route("**/api/meetings/77", async (r) => { if (r.request().method() === "PATCH") await sleep(1500); await r.continue(); }); // a slow line
  await inputs.nth(0).fill("Ravi Kumar"); await inputs.nth(1).focus(); await inputs.nth(1).fill("Anita Desai"); await inputs.nth(2).focus();
  await sleep(4500);
  const after = (await api(page, "/api/meetings/77")).speaker_map;
  ok("two names typed quickly on a slow line: both are saved", Object.values(after).includes("Ravi Kumar") && Object.values(after).includes("Anita Desai"), JSON.stringify(after));
  await page.unroute("**/api/meetings/77");
  // two people with the same meeting open
  const other = await signedIn(browser, A); await go(other.page, "/meetings/1"); const priya = await signedIn(browser, P); await go(priya.page, "/meetings/1");
  await other.page.locator(".rname input").nth(6).fill("Name by Aman"); await other.page.keyboard.press("Tab"); await sleep(900);
  await priya.page.locator(".rname input").nth(7).fill("Name by Priya"); await priya.page.keyboard.press("Tab"); await sleep(900);
  const map = (await api(page, "/api/meetings/1")).speaker_map;
  ok("two people name different speakers: both names are kept", map.S7 === "Name by Aman" && map.S8 === "Name by Priya", JSON.stringify(map));
  await page.evaluate((m) => fetch("/api/meetings/77", { method: "PATCH", headers: { "x-requested-with": "esn", "content-type": "application/json" }, body: JSON.stringify({ speaker_map: m }) }), before);
  await other.ctx.close(); await priya.ctx.close(); await ctx.close();
});

await part("tasks", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/meetings/77");
  await page.locator("button:has-text('Edit')").first().click();
  await page.fill("#et", ""); await page.click("button:has-text('Save task')"); await sleep(200);
  ok("an empty task isn't saved", await page.locator("form.edit").count() === 1);
  await page.keyboard.press("Escape"); await sleep(150);
  ok("Esc closes the task form and returns to Edit", await page.locator("form.edit").count() === 0 && /Edit/.test(await page.evaluate(() => document.activeElement.textContent)));
  await page.locator("button:has-text('Edit')").first().click();
  await page.fill("#et", "Fix the payment crash"); await page.fill("#eo", "Somebody New"); await page.fill("#ed", "2027-01-05"); await page.click("button:has-text('Save task')"); await sleep(700);
  const a = (await api(page, "/api/meetings/77")).notes.action_items[0];
  ok("task, owner and date are saved", a.task === "Fix the payment crash" && a.owner === "Somebody New" && a.due === "2027-01-05", JSON.stringify(a));
  ok("and shown", /Somebody New/.test(await text(page, ".tasks")) && /Due Jan 5, 2027/.test(await text(page, ".tasks")), (await text(page, ".tasks")).slice(0, 160));
  await page.locator(".tasks input[type=checkbox]").first().click(); await sleep(500);
  ok("ticking a task is saved", (await api(page, "/api/meetings/77")).notes.action_items[0].done === true);
  // the message for a failed save must be where the person is looking
  await go(page, "/meetings/1");
  const last = page.locator(".notes .task").last(); await last.scrollIntoViewIfNeeded(); await last.locator("button:has-text('Edit')").click();
  await page.route("**/action-items/**", (r) => r.fulfill({ status: 409, contentType: "application/json", body: '{"detail":"These tasks have changed. Reload the page and try again."}' }));
  await page.fill("#et", "Changed"); await page.click("button:has-text('Save task')"); await sleep(600);
  const where = await page.evaluate(() => { const n = [...document.querySelectorAll("[role=status], [role=alert]")].find((e) => /These tasks have changed/.test(e.textContent)); if (!n) return null; const b = n.getBoundingClientRect(); return { top: Math.round(b.top), bottom: Math.round(b.bottom), h: innerHeight }; });
  ok("when saving a task fails, the reason is on the screen", where && where.top >= 0 && where.bottom <= where.h, JSON.stringify(where));
  await page.unroute("**/action-items/**");
  await go(page, "/tasks");
  const n = await page.locator(".tasks .task").count(); await page.locator(".tasks input[type=checkbox]").first().click(); await sleep(500);
  ok("My tasks: a ticked task stays, so it can be undone", await page.locator(".tasks .task").count() === n && await page.locator(".task.done").count() === 1);
  await page.locator(".tasks input[type=checkbox]").first().click(); await sleep(400); ok("and can be unticked", await page.locator(".task.done").count() === 0);
  await ctx.close();
});

await part("share", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/meetings/14"); await page.click("button:has-text('Share')"); await sleep(150);
  const b = page.locator("form.drawer button.primary");
  for (const [typed, want] of [["not an address", /Invalid email/], ["someone@outside.com", /Sharing outside the organisation is disabled/]]) {
    await page.fill("#se", typed); await b.click(); await sleep(400);
    ok(`"${typed}" is refused with a reason`, want.test(await text(page, "form.drawer")), (await text(page, "form.drawer")).slice(0, 140));
  }
  await page.fill("#se", ", "); await b.click(); await sleep(700);
  const said = await page.locator("form.drawer").count() ? (await text(page, "form.drawer")).slice(0, 100) : await text(page, ".note[role=status]");
  ok("only a comma: nothing is shared or emailed", await page.locator("form.drawer").count() === 1, said);
  if (!await page.locator("form.drawer").count()) await page.click("button:has-text('Share')");
  await page.fill("#se", "daniel@alpha.test; meera@alpha.test"); await page.selectOption("form.drawer select", "editor"); await b.click(); await sleep(700);
  ok("two people at once", /Shared with 2 people/.test(await text(page)), (await api(page, "/api/meetings/14")).access.map((a) => `${a.email} ${a.role}`).join(", "));
  await page.click("button:has-text('Share')"); await page.click("[aria-label='Remove daniel@alpha.test']"); await sleep(600);
  ok("removing someone works", !(await api(page, "/api/meetings/14")).access.some((a) => a.email === D) && await page.locator("td:has-text('daniel@alpha.test')").count() === 0);
  await ctx.close();
});

await part("translate", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/meetings/77");
  const sel = page.locator("select[aria-label='Show notes in another language']"), orig = (await text(page, ".summary"));
  const fake = (s) => JSON.stringify({ title: s, summary: `SUMMARY ${s}`, key_points: [], decisions: [], action_items: [], open_questions: [] });
  await page.route("**/translate", async (r) => { const l = JSON.parse(r.request().postData()).lang; await sleep(l === "Hindi" ? 1500 : 200);
    if (l === "French") return r.fulfill({ status: 502, contentType: "application/json", body: '{"detail":"The AI service couldn\'t answer. Try again in a minute."}' });
    await r.fulfill({ status: 200, contentType: "application/json", body: fake(l) }); });
  await sel.selectOption("Tamil"); await sleep(500); ok("notes change to the language picked", /SUMMARY Tamil/.test(await text(page, ".summary")));
  await sel.selectOption("French"); await sleep(500);
  const picked = await sel.inputValue(), sum = await text(page, ".summary");
  ok("a failed translation: the list shows the language on screen", (picked === "Tamil" && /Tamil/.test(sum)) || (picked === "" && sum === orig), `list says ${JSON.stringify(picked)}, notes: ${sum.slice(0, 40)}`);
  await sel.selectOption(""); await sleep(100); await sel.selectOption("Hindi"); await sleep(100); await sel.selectOption(""); await sleep(1900);
  ok("back to the original while translating: stays original", (await text(page, ".summary")) === orig, `list says ${JSON.stringify(await sel.inputValue())}, notes: ${(await text(page, ".summary")).slice(0, 40)}`);
  await sel.selectOption("Hindi"); await sleep(100); await sel.selectOption("Tamil"); await sleep(2000);
  ok("two languages quickly: the last one picked wins", /Tamil/.test(await text(page, ".summary")), `list says ${await sel.inputValue()}, notes: ${(await text(page, ".summary")).slice(0, 40)}`);
  await ctx.close();
});

await part("search and ask", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await page.keyboard.press("/"); ok("/ puts the cursor in the search box", await page.evaluate(() => document.activeElement.id) === "q");
  await page.keyboard.type("payment crash"); await page.keyboard.press("Enter"); await sleep(1200);
  ok("search shows results with the words marked", await page.locator("a.mrow mark").count() > 0, (await text(page)).slice(0, 160));
  await page.locator("a.mrow").first().click(); await sleep(900);
  ok("a result opens its line", /#s\d+/.test(page.url()) || /meetings\/\d+/.test(page.url()), page.url());
  await go(page, "/"); await page.fill("#q", "zzzqqq"); await page.click("button:has-text('Search')"); await sleep(900);
  console.log("   nonsense word:", (await text(page)).slice(0, 200));
  await page.fill("#q", "<b>50% off_ 'quoted' \\ (brackets["); await page.click("button:has-text('Search')"); await sleep(900);
  ok("odd characters in a search don't break the page", await page.locator(".band").count() === 1 && page.errs.length === 0, page.errs.join(";").slice(0, 160));
  await page.fill("#q", "What did we decide about the release date?"); await page.click(".ask-bar button:has-text('Ask')"); await sleep(1500);
  ok("Ask gives an answer with sources", await page.locator(".answer .ref").count() > 0, (await text(page, ".answer")).slice(0, 160));
  await page.click("text=Back to your meetings"); await sleep(200); ok("Back to your meetings", await page.locator(".day").count() > 0);
  await go(page, "/ask"); await page.click("text=What is still blocked"); ok("an example question fills the box", (await page.inputValue("#aq")).startsWith("What is still blocked"));
  await page.click(".ask-bar button"); await sleep(1200); ok("the question and its answer are shown", await page.locator("section.qa h2").count() === 1, (await text(page, "section.qa")).slice(0, 140));
  await go(page, "/meetings/77"); await page.fill("#mq", "x".repeat(1001)); await page.click("form.qa button"); await sleep(700);
  ok("a question that is too long gets a clear answer", /1000|too long/i.test(await text(page, "form.qa")), (await text(page, "form.qa")).slice(0, 140));
  await ctx.close();
});

await part("calendar", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/calendar");
  const box = page.locator("[aria-label='Record Design review']"); await box.click(); await sleep(900);
  ok("Record can be turned on", await box.isChecked(), (await text(page)).slice(0, 260)); await box.click(); await sleep(900); ok("and off again", !(await box.isChecked()));
  await page.click("button:has-text('Refresh from calendar')"); await sleep(900); ok("refresh works", await page.locator("[role=alert]").count() === 0);
  await page.click("button:has-text('Schedule meeting')"); await sleep(150); ok("an empty form isn't sent", await page.locator("[role=alert]").count() === 0);
  await page.fill("#ct", "Follow-up call"); await page.fill("#cs", "2020-01-01T10:00"); await page.fill("#ca", "priya@alpha.test"); await page.click("button:has-text('Schedule meeting')"); await sleep(900);
  const past = await api(page, "/api/calendar"); console.log("   a meeting in 2020:", (await page.locator("[role=alert]").count()) ? await text(page, "[role=alert]") : "accepted without a word; title field now " + JSON.stringify(await page.inputValue("#ct")), "| in the list:", past.some((e) => e.title === "Follow-up call"));
  const t = new Date(Date.now() + 864e5); const local = `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}T16:00`;
  await page.fill("#ct", "Real follow-up"); await page.fill("#cs", local); await page.fill("#ca", "priya@alpha.test"); await page.click("button:has-text('Schedule meeting')"); await sleep(1200);
  ok("a meeting for tomorrow appears in the list", await page.locator(".mtitle:has-text('Real follow-up')").count() === 1);
  console.log("   one guest reads:", (await page.locator(".mrow:has-text('Real follow-up') .msum").innerText().catch(() => "?")));
  await page.fill("#ct", "Bad guest"); await page.fill("#cs", local); await page.fill("#ca", "priya"); await page.click("button:has-text('Schedule meeting')"); await sleep(700);
  ok("a bad address is refused with a reason", /Invalid email/.test(await text(page)));
  await ctx.close();
});

await part("admin", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/admin");
  const tab = (t) => page.click(`[role=tab]:has-text('${t}')`);
  await page.selectOption("#days", "7"); await sleep(500); ok("usage period changes", /Daily cost/.test(await text(page)));
  await tab("Policy"); await page.waitForSelector("#cm");
  await page.fill("#cm", "too short"); await page.click("button:has-text('Save policy')"); await sleep(300);
  ok("a consent message that is too short isn't saved", !/Policy saved/.test(await text(page)));
  await page.fill("#cm", "This meeting is being recorded and transcribed. Say so if you don't agree."); await page.fill("#te", "Zephyr\nEasyStepIn\nzephyr\n\n"); await page.fill("#ar", "30"); await page.click("button:has-text('Save policy')"); await sleep(700);
  const pol = await api(page, "/api/admin/policy"); ok("the policy is saved", /Policy saved/.test(await text(page)) && pol.audio_retention_days === 30, JSON.stringify(pol.terms));
  await page.fill("#te", Array.from({ length: 51 }, (_, i) => `term${i}`).join("\n")); await page.click("button:has-text('Save policy')"); await sleep(500); ok("51 terms are refused in plain words", /at most 50 company terms/.test(await text(page)));
  await tab("AI provider"); await page.waitForSelector("#aip"); await page.click("button:has-text('Check and save')"); await sleep(200); ok("an empty AI form isn't sent", !/Checked and saved/.test(await text(page)));
  await page.fill("#aim", "gpt-x"); await page.fill("#aik", "sk-made-up-key"); await page.click("button:has-text('Check and save')"); await sleep(3500);
  ok("a key that can't be checked isn't saved, with a reason", await page.locator("[role=alert]").count() === 1 && (await api(page, "/api/admin/ai")).own === null, await page.locator("[role=alert]").count() ? (await text(page, "[role=alert]")).slice(0, 180) : "no message");
  await tab("People"); await page.waitForSelector("[aria-label='Role for meera@alpha.test']");
  await page.selectOption("[aria-label='Role for meera@alpha.test']", "admin"); await sleep(500); ok("making someone an admin works", (await api(page, "/api/admin/users")).find((u) => u.email === M).role === "admin");
  await page.selectOption("[aria-label='Role for meera@alpha.test']", "member"); await page.click("[aria-label='Access for meera@alpha.test']"); await sleep(600);
  ok("access can be turned off", (await api(page, "/api/admin/users")).find((u) => u.email === M).active === false && /Turned off/.test(await text(page))); await page.click("[aria-label='Access for meera@alpha.test']"); await sleep(400);
  ok("an admin can't change themself", await page.locator(`[aria-label='Role for ${A}']`).isDisabled());
  await tab("Audit log"); await page.waitForSelector("td"); ok("the changes are in the audit log", /policy update/.test(await text(page)) && /user update/.test(await text(page)), (await text(page, "tbody")).slice(0, 200));
  await ctx.close();
});

await part("keys and player", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/meetings/77"); await sleep(500);
  await page.keyboard.press("?"); ok("? shows the shortcuts", await page.locator("dialog[open]").count() === 1); await page.keyboard.press("Escape");
  const at = () => page.evaluate(() => document.querySelector("audio").currentTime);
  await page.keyboard.press("ArrowRight"); await sleep(300); const t = await at(); ok("→ skips 5 seconds", Math.abs(t - 5) < 0.6, t);
  await page.keyboard.press("k"); await sleep(1200); ok("k plays", await page.evaluate(() => !document.querySelector("audio").paused) || engine !== "chromium", await at()); await page.keyboard.press("k");
  await page.locator(".pin").first().click(); await sleep(300); ok("a marker jumps to its line", await page.locator(".seg.hit").count() === 1);
  await ctx.close();
});

await part("owner's buttons", async () => {
  const { ctx, page } = await signedIn(browser, A);
  await go(page, "/meetings/15");
  let asked = []; let answer = false; page.on("dialog", async (d) => { asked.push(d.message()); answer ? await d.accept() : await d.dismiss(); });
  await page.click("button:has-text('Delete meeting')"); await sleep(400); ok("Delete asks first, and No keeps it", asked.length === 1 && (await api(page, "/api/meetings/15")).id === 15, asked[0]);
  await page.click("button:has-text('Process again')"); await sleep(300); ok("Process again asks first", asked.length === 2, asked[1]);
  answer = true; await page.click("button:has-text('Delete meeting')"); await sleep(900); ok("Yes deletes it and goes back to the list", new URL(page.url()).pathname === "/" && (await page.evaluate(() => fetch("/api/meetings/15").then((r) => r.status))) === 404);
  await ctx.close();
});
await browser.close();
done();
