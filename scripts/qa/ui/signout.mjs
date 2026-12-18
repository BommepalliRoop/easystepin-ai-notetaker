import { chromium, signedIn, ok, done, BASE, SHOTS } from "./lib.mjs";
const browser = await chromium.launch();

// 1. Sign out: the sign-in page must appear.
{
  const { ctx, page } = await signedIn(browser, "priya@alpha.test");
  const name = await page.locator(".who span").innerText();
  await page.click("text=Sign out");
  await page.waitForTimeout(1500);
  const still = await page.locator(".who").count();
  ok("Sign out shows the sign-in page", still === 0 && await page.locator("main.login").count() === 1, `signed in as ${name}; header still there: ${still === 1}`);
  await page.screenshot({ path: `${SHOTS}/after-signout.png` });
  const me = await ctx.request.get(BASE + "/api/me");
  ok("the server did end the session", me.status() === 401, `GET /api/me -> ${me.status()}`);
  await ctx.close();
}

// 2. The session ends while a page is open (expired, or an admin turned the account off).
for (const [path, act, what] of [
  ["/meetings/13", async (p) => { await p.locator("nav a:has-text('Meetings')").click(); }, "open meeting, then the meeting list"],
  ["/tasks", async (p) => { await p.locator("main input[type=checkbox]").first().click(); }, "tick a task"],
  ["/calendar", async (p) => { await p.locator("nav a:has-text('My tasks')").click(); }, "calendar, then tasks"],
]) {
  const { ctx, page } = await signedIn(browser, "priya@alpha.test");
  await page.goto(BASE + path, { waitUntil: "networkidle" });
  await ctx.clearCookies();
  await act(page).catch((e) => console.log("  (couldn't do it:", e.message.split("\n")[0] + ")"));
  await page.waitForTimeout(1500);
  const login = await page.locator("main.login").count();
  ok(`session ended, ${what}: shows the sign-in page`, login === 1, (await page.locator("main").innerText()).slice(0, 120).replace(/\n/g, " | "));
  await page.screenshot({ path: `${SHOTS}/ended-${path.replace(/\W+/g, "")}.png` });
  await ctx.close();
}

// 3. The server is down on the first visit.
{
  const ctx = await browser.newContext();
  const page = await ctx.newPage();
  await page.route("**/api/**", (r) => r.abort());
  await page.route("**/auth/**", (r) => r.abort());
  await page.goto(BASE + "/", { waitUntil: "load" });
  await page.waitForTimeout(1200);
  const text = (await page.locator("#root").innerText()).replace(/\n/g, " | ").slice(0, 260);
  ok("server down on the first visit: says so", /reach|server|connection/i.test(text), text);
  await page.screenshot({ path: `${SHOTS}/server-down.png` });
  await page.unroute("**/api/**"); await page.unroute("**/auth/**");
  await page.waitForTimeout(11500);
  ok("and recovers by itself when the server is back", await page.locator("#dev-email").count() === 1, (await page.locator("#root").innerText()).replace(/\n/g, " | ").slice(0, 160));
  await ctx.close();
}

// 4. The tab's title.
{
  const { ctx, page } = await signedIn(browser, "aman@alpha.test");
  const titles = {};
  for (const p of ["/", "/meetings/77", "/tasks", "/ask", "/calendar", "/admin"]) {
    await page.goto(BASE + p, { waitUntil: "networkidle" });
    titles[p] = await page.title();
  }
  ok("each page has its own tab title", new Set(Object.values(titles)).size === 6, JSON.stringify(titles));
  await ctx.close();
}
await browser.close();
done();
