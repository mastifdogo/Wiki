// The capture app in a real browser, against a real wiki server:
// photograph, reorder, send while the wiki is down, reopen the app with no
// wiki (service worker), send when it is back, follow the draft to "ready".
//   node tests/e2e/capture.e2e.cjs        (needs Playwright's Chromium)
const { chromium } = require("playwright");
const { spawn, execFileSync } = require("child_process");
const fs = require("fs"), os = require("os"), path = require("path"), assert = require("assert/strict");

const PORT = 8137, URL_ = `http://127.0.0.1:${PORT}`;
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wiki-e2e-"));
const env = { ...process.env, WIKI_DEV: "1", WIKI_DATA_DIR: dir, ANTHROPIC_API_KEY: "test-key-never-used", NO_PROXY: "127.0.0.1" };
const py = process.env.PYTHON || "python3";
const helper = path.join(__dirname, "helper.py");
let server;

async function up() {
  for (let i = 0; i < 100; i++) {
    try { if ((await fetch(URL_ + "/healthz")).ok) return; } catch (e) { /* not yet */ }
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error("the wiki did not start");
}
function start() {
  server = spawn(py, ["-m", "wiki.cli", "serve", "--port", String(PORT)], { env, stdio: "ignore" });
  return up();
}
function stop() { return new Promise((r) => { server.once("exit", r); server.kill(); }); }
const step = (name) => console.log("ok  " + name);

(async () => {
  const big = path.join(dir, "big.jpg"), small = path.join(dir, "small.jpg");
  execFileSync(py, [helper, "photo", big, "4000", "3000"], { env });
  execFileSync(py, [helper, "photo", small, "900", "1200"], { env });
  // What first boot does: a generated password, to be changed at the first sign-in.
  const first = execFileSync(py, ["-m", "wiki.cli", "set-password", "--generate", "--if-unset"], { env }).toString().trim();
  await start();
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 390, height: 800 }, hasTouch: true, isMobile: true });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("dialog", (d) => d.accept());
  try {
    // A new wiki: sign in with first boot's password, choose your own, then the app.
    await page.goto(URL_ + "/capture");
    await page.waitForURL(/\/login/);
    await page.fill("input[name=password]", first);
    await page.check("input[name=trusted]");
    await page.click("button.primary");
    await page.waitForURL(/\/account\/password/);
    await page.fill("input[name=current]", first);
    await page.fill("input[name=new]", "a long test password");
    await page.fill("input[name=again]", "a long test password");
    await page.click("button.primary");
    await page.goto(URL_ + "/capture");
    await page.evaluate(() => navigator.serviceWorker.ready);
    await page.waitForFunction(() => navigator.serviceWorker.controller || navigator.serviceWorker.ready.then((r) => !!r.active));
    assert.equal(await page.locator("input#camera").getAttribute("capture"), "environment");
    assert.equal(await page.locator("input#camera").getAttribute("accept"), "image/*");
    step("the app opens and its service worker is installed");

    await page.click("#new");
    await page.setInputFiles("#camera", big);
    await page.waitForSelector(".cap-photo:nth-child(1) img");
    await page.setInputFiles("#camera", small);
    await page.waitForSelector(".cap-photo:nth-child(2) img");
    assert.match(await page.textContent("#count"), /2 of 12/);
    const sizes = () => page.evaluate(async () => {
      const db = await new Promise((res) => { const r = indexedDB.open("wiki-capture"); r.onsuccess = () => res(r.result); });
      const all = await new Promise((res) => { const r = db.transaction("recipes").objectStore("recipes").getAll(); r.onsuccess = () => res(r.result); });
      const out = [];
      for (const p of all[0].photos) { const b = await createImageBitmap(p.blob); out.push([b.width, b.height]); }
      return out;
    });
    assert.deepEqual(await sizes(), [[2000, 1500], [900, 1200]]);
    step("photos are shrunk to 2000 px on the phone and kept in its storage");

    await page.click(".cap-photo:nth-child(2) button:has-text('Earlier')");
    assert.deepEqual(await sizes(), [[900, 1200], [2000, 1500]]);
    await page.locator(".cap-photo:nth-child(1) button:has-text('Retake')").click();
    await page.setInputFiles("#retake", small);
    await page.waitForFunction(() => document.getElementById("working").hidden);
    assert.equal((await sizes()).length, 2);
    step("reorder and retake");
    if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, "m4-draft.png") });

    // The camera pushed the page out of memory: the recipe is still open.
    await page.reload();
    await page.waitForSelector("#draft:not([hidden]) .cap-photo:nth-child(2)");
    step("a reload comes back to the recipe being photographed");

    // The wiki goes away; send anyway.
    await stop();
    await page.click("#send");
    await page.waitForSelector("#waiting .cap-item[data-state=queued]");
    await page.waitForFunction(() => /No connection/.test(document.getElementById("waiting").textContent));
    step("with the wiki unreachable the recipe waits on the phone");
    if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, "m4-waiting.png") });

    await page.reload();
    await page.waitForSelector("#waiting .cap-item[data-state=queued]");
    step("the app opens with no wiki at all, and still shows the queue");

    await start();
    await page.click("button:has-text('Try now')");
    await page.waitForSelector("#sent .cap-item");
    assert.equal(await page.locator("#waiting .cap-item").count(), 0);
    assert.match(await page.textContent("#sent .cap-steps li.now"), /Uploaded/);
    step("when the wiki is back the recipe is sent and shown as uploaded");
    if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, "m4-sent.png") });

    execFileSync(py, [helper, "read"], { env });
    const link = page.locator("#sent a:has-text('Check the draft')");
    await link.waitFor({ timeout: 15000 });
    assert.equal(await page.locator("#sent .cap-steps li.done").count(), 3);
    await link.click();
    await page.waitForSelector("text=Check this draft");
    assert.equal(await page.locator("img[src^='/media/recipe-photos/']").count() >= 2, true);
    step("progress reaches ready, and the link opens the draft with both photos");

    // Accept the draft, then read the recipe in the app, with and without the wiki.
    await page.click("text=Accept and publish");
    await page.waitForURL(/\/r\/oat-biscuits/);
    await page.goto(URL_ + "/capture#recipes");
    await page.waitForSelector("#recipe-list a:has-text('Oat biscuits')");
    assert.match(await page.textContent("#cook-status"), /1 recipe on this phone/);
    await page.fill("#find", "zucchini");
    assert.equal(await page.locator("#recipe-list a").count(), 0);
    await page.fill("#find", "butter");                       // found by an ingredient
    await page.click("#recipe-list a");
    await page.waitForSelector("#reading:not([hidden]) #recipe .qty");
    assert.equal(await page.textContent("#reading-title"), "Oat biscuits");
    assert.match(await page.textContent("#recipe"), /1\[\?\] minutes/);   // [?] stays visible
    assert.equal((await page.textContent("#recipe .qty")).trim(), "½ cup");
    for (let i = 0; i < 4; i++) await page.click("#rs-plus");
    assert.equal((await page.textContent("#recipe .qty")).trim(), "1 cup");
    assert.match(await page.textContent("#rs-out"), /2× · 48 biscuits/);
    if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, "m4-recipe.png") });
    step("recipes are listed, searched, opened and scaled in the app");

    await stop();
    await page.reload();
    await page.waitForSelector("#reading:not([hidden]) #recipe .qty");
    assert.equal((await page.textContent("#recipe .qty")).trim(), "1 cup");          // the size is remembered
    await page.click("text=All recipes");
    await page.waitForSelector("#recipe-list a:has-text('Oat biscuits')");
    await page.waitForFunction(() => /cannot be reached: this is the copy from/.test(document.getElementById("cook-status").textContent));
    if (process.env.SHOTS) await page.screenshot({ path: path.join(process.env.SHOTS, "m4-recipes-offline.png") });
    step("with no wiki the recipes are still there, and the app says the copy may be old");
    await start();

    await page.goto(URL_ + "/capture");
    await page.waitForFunction(() => /Wiki version/.test(document.getElementById("version").textContent));
    await page.click("#update");
    await page.waitForFunction(() => /not set up on this wiki/.test(document.getElementById("update-note").textContent));
    step("the update button asks the wiki (here: a wiki with no updater says so)");

    // Logged out: the next recipe waits and the app says to log in.
    await page.goto(URL_ + "/capture");
    await ctx.clearCookies();
    await page.click("#new");
    await page.setInputFiles("#camera", small);
    await page.waitForSelector(".cap-photo img");
    await page.click("#send");
    await page.waitForSelector("#login:not([hidden])");
    await page.click("#login a");
    await page.waitForURL(/\/login\?next=%2Fcapture|\/login\?next=\/capture/);
    assert.equal(await page.isChecked("input[name=trusted]"), true);
    await page.fill("input[name=password]", "a long test password");
    await page.click("button.primary");
    await page.waitForURL(/\/capture$/);
    await page.waitForSelector("#sent .cap-item:nth-child(2)", { timeout: 20000 });
    step("logged out: the recipe waits, and is sent after logging in again");

    if (process.env.SHOTS) {
      await page.screenshot({ path: path.join(process.env.SHOTS, "m4-home.png") });
    }
    assert.deepEqual(errors, []);
    console.log("all passed");
  } finally {
    await browser.close();
    await stop().catch(() => {});
    fs.rmSync(dir, { recursive: true, force: true });
  }
})().catch((e) => { console.error(e); process.exit(1); });
