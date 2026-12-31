/* Inspect uploader header + dropdown menu DOM and capture the open menu. */
const { chromium } = require("playwright-core");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const URL = (process.env.KESTREL_URL || "http://localhost:8001").replace(/\/$/, "") + "/";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  const page = await context.newPage();
  await page.goto(URL, { waitUntil: "domcontentloaded" });
  await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(800);
  await page.locator(".controls-handle").click();
  await sleep(450);
  await page.locator("#controls-panel details summary").first().click();
  await sleep(350);
  const headerHtml = await page.evaluate(() => {
    const h = document.querySelector(".tuning-upload .q-uploader__header");
    return h ? h.outerHTML.replace(/\s+/g, " ").slice(0, 1400) : null;
  });
  console.log("UPLOADER:", headerHtml);
  // Open the first binding select dropdown.
  await page.locator("#controls-panel .binding-select").first().scrollIntoViewIfNeeded();
  await sleep(200);
  const selectInput = page.locator("#controls-panel .binding-select").first();
  await selectInput.click();
  await sleep(450);
  const menuInfo = await page.evaluate(() => {
    const menu = document.querySelector(".q-menu");
    if (!menu) return null;
    const cs = getComputedStyle(menu);
    const item = menu.querySelector(".q-item");
    const r = menu.getBoundingClientRect();
    return {
      html: menu.outerHTML.replace(/\s+/g, " ").slice(0, 700),
      bg: cs.backgroundColor,
      color: cs.color,
      radius: cs.borderRadius,
      itemColor: item ? getComputedStyle(item).color : null,
      itemActive: menu.querySelector(".q-item--active")?.textContent?.trim(),
      itemActiveBg: menu.querySelector(".q-item--active") ? getComputedStyle(menu.querySelector(".q-item--active")).backgroundColor : null,
      rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)],
    };
  });
  console.log("MENU:", JSON.stringify(menuInfo, null, 1));
  await page.screenshot({ path: "detail-menu-open.png", clip: { x: 900, y: 0, width: 540, height: 900 } });
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await context.close();
  await browser.close();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
