/* Capture glassmorphism + axis quadrant screenshots on the isolated server. */
const { chromium } = require("playwright-core");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const BASE = (process.env.KESTREL_URL || "http://localhost:8001").replace(/\/$/, "");
const URL = BASE + "/";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitLive(page) {
  await page.waitForSelector(".media-column.video-live", { timeout: 15000 });
  await page.waitForFunction(() => {
    const feed = document.querySelector(".video-feed");
    return feed && feed.naturalWidth > 100 && getComputedStyle(feed).opacity === "1";
  }, null, { timeout: 15000 });
  await sleep(300);
}

async function api(path, method = "GET") {
  const r = await fetch(BASE + path, { method });
  return { status: r.status, body: await r.text() };
}

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });

  // ---- Desktop 1600x900 ----
  let context = await browser.newContext({ viewport: { width: 1600, height: 900 } });
  let page = await context.newPage();
  await page.goto(URL, { waitUntil: "domcontentloaded" });
  await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await waitLive(page);
  await api("/safety/disarm", "POST");
  // Make sure the console starts in Keyboard mode regardless of prior runs.
  if (!/Keyboard/.test(await page.locator(".mode-pill").textContent())) {
    await page.locator(".controls-handle").click();
    await sleep(450);
    await page.locator("#controls-panel button:has-text('Keyboard')").first().click();
    await sleep(400);
    await page.keyboard.press("Escape");
    await sleep(450);
  }
  await page.screenshot({ path: "glass-1600-calm.png" });

  console.log("arm:", JSON.stringify(await api("/safety/arm", "POST")));
  await page.keyboard.down("d");
  await page.keyboard.down("w");
  await page.keyboard.down("q");
  await page.keyboard.down("r");
  await sleep(900);
  await page.screenshot({ path: "glass-1600-active.png" });
  await page.keyboard.up("d");
  await page.keyboard.up("w");
  await page.keyboard.up("q");
  await page.keyboard.up("r");
  await sleep(300);

  await page.locator(".controls-handle").click();
  await sleep(500);
  await page.screenshot({ path: "glass-1600-drawer.png" });

  await page.locator("#controls-panel button:has-text('Photo')").first().click();
  await page.locator(".q-notification").first().waitFor({ timeout: 5000 });
  await sleep(350);
  await page.screenshot({ path: "glass-1600-toast.png" });
  await page.keyboard.press("Escape");
  await sleep(400);

  // Touch mode: pads visible with drawer closed
  await page.locator(".controls-handle").click();
  await sleep(400);
  await page.locator("#controls-panel button:has-text('Touch')").first().click();
  await sleep(400);
  await page.keyboard.press("Escape");
  await sleep(450);
  await page.screenshot({ path: "glass-1600-touch.png" });
  await page.locator(".controls-handle").click();
  await sleep(400);
  await page.locator("#controls-panel button:has-text('Keyboard')").first().click();
  await sleep(300);
  await page.keyboard.press("Escape");
  await context.close();

  // ---- Desktop 1280x720 ----
  context = await browser.newContext({ viewport: { width: 1280, height: 720 } });
  page = await context.newPage();
  await page.goto(URL, { waitUntil: "domcontentloaded" });
  await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await waitLive(page);
  await page.screenshot({ path: "glass-1280-calm.png" });
  await context.close();

  // ---- Phone landscape 844x390 ----
  context = await browser.newContext({ viewport: { width: 844, height: 390 } });
  page = await context.newPage();
  await page.goto(URL, { waitUntil: "domcontentloaded" });
  await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await waitLive(page);
  await page.screenshot({ path: "glass-844-landscape.png" });
  await context.close();

  // ---- Phone portrait 390x844 ----
  context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  page = await context.newPage();
  await page.goto(URL, { waitUntil: "domcontentloaded" });
  await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await waitLive(page);
  await page.screenshot({ path: "glass-390-portrait.png" });
  await context.close();

  await browser.close();
  console.log("disarm:", JSON.stringify(await api("/safety/disarm", "POST")));
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
