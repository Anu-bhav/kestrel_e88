/* Capture status-bar screenshots (calm + all chips) at key widths. */
const { chromium } = require("playwright-core");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const URL = (process.env.KESTREL_URL || "http://localhost:8001").replace(/\/$/, "") + "/";

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  for (const [width, height] of [[1000, 700], [1280, 720], [1440, 900], [768, 1024]]) {
    const context = await browser.newContext({ viewport: { width, height } });
    const page = await context.newPage();
    await page.goto(URL, { waitUntil: "domcontentloaded" });
    await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(600);
    await page.screenshot({ path: `pills-${width}-calm.png` });
    await page.evaluate(() => {
      document.documentElement.classList.add("input-offline");
      document.querySelector(".rec-pill").classList.add("is-active");
      const plugin = document.querySelector(".plugin-pill");
      plugin.textContent = "Plugin: TimedHoverPlugin";
      plugin.classList.add("is-active");
    });
    await page.waitForTimeout(150);
    await page.screenshot({ path: `pills-${width}-chips.png` });
    await context.close();
  }
  await browser.close();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
