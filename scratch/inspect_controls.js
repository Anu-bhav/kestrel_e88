/* Dump DOM/CSS facts for the Quasar tuning controls and status pills. */
const { chromium } = require("playwright-core");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const URL = (process.env.KESTREL_URL || "http://localhost:8000").replace(/\/$/, "") + "/";

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
  const page = await context.newPage();
  await page.goto(URL, { waitUntil: "domcontentloaded" });
  await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await page.locator("#controls-toggle").click();
  await page.waitForTimeout(500);
  const info = await page.evaluate(() => {
    const trim = (html) => (html || "").replace(/\s+/g, " ").slice(0, 1400);
    const one = (sel) => trim(document.querySelector(sel)?.outerHTML);
    const rootStyle = getComputedStyle(document.documentElement);
    const bodyStyle = getComputedStyle(document.body);
    return {
      primary: rootStyle.getPropertyValue("--q-primary"),
      bodyPrimary: bodyStyle.getPropertyValue("--q-primary"),
      slider: one(".tuning-slider"),
      sw: one(".tuning-switch"),
      select: one(".binding-select"),
      upload: one(".tuning-upload"),
      notif: one(".q-notification"),
      panelScrollbar: getComputedStyle(document.getElementById("controls-panel")).scrollbarColor,
      brandVar: rootStyle.getPropertyValue("--q-brand-primary"),
      darkVar: rootStyle.getPropertyValue("--q-dark"),
    };
  });
  console.log(JSON.stringify(info, null, 1));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
