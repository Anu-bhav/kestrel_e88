/* Inspect where Quasar's accent colours come from so overrides are precise. */
const { chromium } = require("playwright-core");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const URL = (process.env.KESTREL_URL || "http://localhost:8001").replace(/\/$/, "") + "/";

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  await page.goto(URL, { waitUntil: "domcontentloaded" });
  await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await page.locator("#controls-toggle").click();
  await page.waitForTimeout(400);
  const info = await page.evaluate(() => {
    const cs = (sel) => {
      const el = document.querySelector(sel);
      if (!el) return null;
      const s = getComputedStyle(el);
      return {
        color: s.color,
        bg: s.backgroundColor,
        backgroundImage: s.backgroundImage,
        border: s.borderColor,
        fill: s.fill,
        varPrimary: s.getPropertyValue("--q-primary"),
      };
    };
    const rules = [];
    for (const sheet of document.styleSheets) {
      let list;
      try { list = sheet.cssRules; } catch { continue; }
      for (const rule of list) {
        const text = rule.cssText || "";
        if (text.includes("--q-primary") && rules.length < 12) rules.push(text.slice(0, 220));
      }
    }
    return {
      bodyStyle: document.body.getAttribute("style"),
      htmlStyle: document.documentElement.getAttribute("style"),
      bodyClass: document.body.className,
      rootPrimary: getComputedStyle(document.documentElement).getPropertyValue("--q-primary"),
      bodyPrimary: getComputedStyle(document.body).getPropertyValue("--q-primary"),
      consolePrimary: getComputedStyle(document.querySelector(".console-root")).getPropertyValue("--q-primary"),
      rules,
      selection: cs(".tuning-slider .q-slider__selection"),
      thumbPath: cs(".tuning-slider .q-slider__thumb-shape path"),
      thumb: cs(".tuning-slider .q-slider__thumb"),
      toggleTrack: cs(".tuning-switch .q-toggle__track"),
      toggleThumb: cs(".tuning-switch .q-toggle__thumb"),
      uploaderHeader: cs(".tuning-upload .q-uploader__header"),
      selectValue: cs(".binding-select .q-select__selected-value"),
    };
  });
  console.log(JSON.stringify(info, null, 1));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
