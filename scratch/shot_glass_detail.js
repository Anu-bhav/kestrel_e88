/* High-DPI close-ups of the glass surfaces + redesigned axis dock. */
const { chromium } = require("playwright-core");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const BASE = (process.env.KESTREL_URL || "http://localhost:8001").replace(/\/$/, "");
const URL = BASE + "/";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function api(path, method = "GET") {
  const r = await fetch(BASE + path, { method });
  return r.status;
}

async function waitLive(page) {
  await page.waitForSelector(".media-column.video-live", { timeout: 15000 });
  await page.waitForFunction(() => {
    const feed = document.querySelector(".video-feed");
    return feed && feed.naturalWidth > 100 && getComputedStyle(feed).opacity === "1";
  }, null, { timeout: 15000 });
  await sleep(350);
}

(async () => {
  await api("/safety/disarm", "POST");
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 2,
  });
  const page = await context.newPage();
  await page.goto(URL, { waitUntil: "domcontentloaded" });
  await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await waitLive(page);

  await page.locator(".axis-pair").screenshot({ path: "detail-axis-calm.png" });
  await page.locator(".status-overlay").screenshot({ path: "detail-status-calm.png" });

  await api("/safety/arm", "POST");
  await page.keyboard.down("d");
  await page.keyboard.down("w");
  await page.keyboard.down("q");
  await page.keyboard.down("r");
  await sleep(900);
  await page.locator(".axis-pair").screenshot({ path: "detail-axis-active.png" });
  await page.locator(".status-overlay").screenshot({ path: "detail-status-active.png" });
  await page.keyboard.up("d");
  await page.keyboard.up("w");
  await page.keyboard.up("q");
  await page.keyboard.up("r");
  await sleep(250);

  await page.locator(".controls-handle").click();
  await sleep(550);
  await page.locator("#controls-panel").screenshot({ path: "detail-drawer.png" });
  await page.locator("#controls-panel details").first().evaluate((d) => (d.open = true));
  await sleep(300);
  await page.evaluate(() => {
    const panel = document.getElementById("controls-panel");
    panel.scrollTop = 620;
  });
  await sleep(250);
  await page.screenshot({ path: "detail-drawer-tuning.png", clip: { x: 1050, y: 0, width: 390, height: 900 } });
  await page.evaluate(() => {
    const panel = document.getElementById("controls-panel");
    panel.scrollTop = panel.scrollHeight;
  });
  await sleep(250);
  await page.screenshot({ path: "detail-drawer-bottom.png", clip: { x: 1050, y: 0, width: 390, height: 900 } });
  await page.keyboard.press("Escape");
  await context.close();

  // Phone portrait status legibility
  const c2 = await browser.newContext({
    viewport: { width: 390, height: 844 },
    deviceScaleFactor: 2,
  });
  const p2 = await c2.newPage();
  await p2.goto(URL, { waitUntil: "domcontentloaded" });
  await p2.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await waitLive(p2);
  await p2.locator(".status-overlay").screenshot({ path: "detail-status-phone.png" });
  await c2.close();

  await browser.close();
  await api("/safety/disarm", "POST");
})().catch(async (e) => {
  console.error(e);
  try { await api("/safety/disarm", "POST"); } catch (_) {}
  process.exit(1);
});
