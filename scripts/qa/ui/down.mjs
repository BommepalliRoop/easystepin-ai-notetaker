// The server is down on the first visit and comes back. Times come from the browser's own clock: the Mac may nap.
import { chromium, ok, done, BASE } from "./lib.mjs";
const browser = await chromium.launch();
for (let round = 1; round <= 3; round++) {
  const ctx = await browser.newContext(); const page = await ctx.newPage();
  const block = (r) => r.abort();
  await page.route("**/api/**", block); await page.route("**/auth/**", block);
  await page.goto(BASE + "/", { waitUntil: "load" }); await page.waitForTimeout(1200);
  const before = await page.locator("main.login [role=alert]").allInnerTexts();
  const t0 = await page.evaluate(() => performance.now());
  await page.unroute("**/api/**"); await page.unroute("**/auth/**");
  const back = await page.waitForSelector("#dev-email", { timeout: 60000 }).then(() => true, () => false);
  const t1 = await page.evaluate(() => performance.now());
  ok(`round ${round}: says the server can't be reached`, before.length === 1 && /Can't reach the server/.test(before[0]), JSON.stringify(before));
  ok(`round ${round}: the sign-in buttons come back by themselves`, back && t1 < 11500, `${Math.round(t1 - t0)} ms after the server was back, ${Math.round(t1)} ms after the page opened`);
  ok(`round ${round}: and the message goes away`, (await page.locator("main.login [role=alert]").count()) === 0);
  await ctx.close();
}
await browser.close(); done();
