// Shared bits for the by-hand browser tests. Playwright comes from QA Nexus's own copy.
import { createRequire } from "node:module";
import { closeSync, copyFileSync, ftruncateSync, mkdirSync, openSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
const require = createRequire(`${process.env.QA_NEXUS ?? homedir() + "/Projects/qa-nexus"}/package.json`);
export const { devices } = require("playwright");
export const { chromium, webkit, firefox } = require("playwright");
export const AxeBuilder = require("@axe-core/playwright").default;
export const BASE = process.env.BASE ?? "http://127.0.0.1:8200";
const WORK = `${homedir()}/.cache/easystepin-qa`;
export const SHOTS = `${WORK}/shots`;
export const F = `${WORK}/files/`; // recordings to upload, made here: two real ones, and one empty, one too large, one no recording
mkdirSync(SHOTS, { recursive: true }); mkdirSync(F, { recursive: true });
for (const name of ["standup.wav", "second.wav"]) copyFileSync(new URL("../../../bench/samples/release_review.wav", import.meta.url), F + name);
writeFileSync(F + "empty.wav", ""); writeFileSync(F + "notes.txt", "some notes");
const huge = openSync(F + "huge.wav", "w"); ftruncateSync(huge, 501 * 2 ** 20); closeSync(huge); // takes no real space

export const results = [];
export const ok = (name, good, extra = "") => {
  results.push([!!good, name]);
  console.log(`${good ? "ok  " : "FAIL"} ${name}${extra !== "" ? `  [${extra}]` : ""}`);
};
export const done = () => console.log(`\n${results.filter(([g]) => g).length} ok, ${results.filter(([g]) => !g).length} failed`);

/** A fresh browser profile signed in through the app's own test sign-in form. */
export async function signedIn(browser, email, opts = {}) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, ...opts });
  const page = await ctx.newPage();
  page.errs = [];
  page.on("pageerror", (e) => page.errs.push("pageerror: " + e.message));
  page.on("console", (m) => m.type() === "error" && page.errs.push("console: " + m.text()));
  await page.goto(BASE + "/", { waitUntil: "networkidle" });
  await page.fill("#dev-email", email);
  await page.click("form button:has-text('Sign in')");
  await page.waitForSelector(".who");
  await page.waitForLoadState("networkidle");
  page.errs.length = 0; // the 401 of the first visit
  return { ctx, page };
}
