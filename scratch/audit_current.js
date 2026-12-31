/* Snapshot the current console at several viewports for the UI audit. */
const { chromium } = require("playwright-core");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const URL = (process.env.KESTREL_URL || "http://localhost:8001").replace(/\/$/, "") + "/";
const PREFIX = process.env.KESTREL_PREFIX || "cur";

async function openPage(context) {
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(URL, { waitUntil: "domcontentloaded" });
  await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForSelector(".media-column.video-live", { timeout: 10000 }).catch(() => {});
  await page.waitForTimeout(600);
  return { page, errors };
}

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const specs = [
    { name: "desk-1920", width: 1920, height: 1080 },
    { name: "desk-2560", width: 2560, height: 1438 },
    { name: "tablet-768", width: 768, height: 1024, touch: true },
    { name: "phone-land", width: 844, height: 390, touch: true, mobile: true },
    { name: "phone-port", width: 390, height: 844, touch: true, mobile: true },
  ];
  for (const s of specs) {
    const context = await browser.newContext({
      viewport: { width: s.width, height: s.height },
      isMobile: !!s.mobile,
      hasTouch: !!s.touch,
      deviceScaleFactor: s.mobile ? 2 : 1,
    });
    const { page, errors } = await openPage(context);
    await page.screenshot({ path: `${PREFIX}-${s.name}-closed.png` });
    await page.locator("#controls-toggle").click();
    await page.waitForTimeout(450);
    await page.screenshot({ path: `${PREFIX}-${s.name}-open.png` });
    // scroll panel to tuning/diagnostics
    await page.evaluate(() => {
      const panel = document.getElementById("controls-panel");
      panel.scrollTop = panel.scrollHeight * 0.52;
    });
    await page.waitForTimeout(250);
    await page.screenshot({ path: `${PREFIX}-${s.name}-open-mid.png` });
    await page.evaluate(() => {
      const panel = document.getElementById("controls-panel");
      panel.scrollTop = panel.scrollHeight;
    });
    await page.waitForTimeout(250);
    await page.screenshot({ path: `${PREFIX}-${s.name}-open-end.png` });
    // measure overflow of top status groups
    const metrics = await page.evaluate(() => {
      const q = (sel) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
      };
      const left = document.querySelector(".status-left");
      const right = document.querySelector(".status-right");
      const lr = left ? left.getBoundingClientRect() : null;
      const rr = right ? right.getBoundingClientRect() : null;
      const panel = document.getElementById("controls-panel");
      const details = Array.from(document.querySelectorAll(".collapsible")).map((d) => ({
        open: d.open,
        h: Math.round(d.getBoundingClientRect().height),
      }));
      return {
        brand: q(".brand"),
        mode: q(".mode-pill"),
        safety: q(".safety-pill"),
        link: q(".link-pill"),
        gamepad: q(".gamepad-pill"),
        readout: q(".axes-readout"),
        left: lr ? { x: Math.round(lr.x), w: Math.round(lr.width), right: Math.round(lr.right) } : null,
        right: rr ? { x: Math.round(rr.x), w: Math.round(rr.width), left: Math.round(rr.left) } : null,
        pillOverlapPx: lr && rr ? Math.max(0, Math.round(lr.right - rr.left)) : null,
        panelScrollH: panel.scrollHeight,
        panelClientH: panel.clientHeight,
        details,
        docScrollW: document.documentElement.scrollWidth,
        vw: innerWidth,
      };
    });
    console.log(s.name, JSON.stringify(metrics), "errors:", JSON.stringify(errors));
    await context.close();
  }

  // Touch pad wiring test on a phone-sized page
  {
    const context = await browser.newContext({
      viewport: { width: 844, height: 390 },
      isMobile: true,
      hasTouch: true,
      deviceScaleFactor: 2,
    });
    const { page } = await openPage(context);
    await page.locator("#controls-toggle").click();
    await page.waitForTimeout(400);
    await page.locator("#controls-panel button:has-text('Touch')").first().click();
    await page.waitForTimeout(500);
    // Close the drawer: its backdrop covers the touch pads while open.
    await page.locator("#controls-close").click();
    await page.waitForTimeout(400);
    const before = await page.evaluate(() => {
      const pad = document.querySelector("#touch-left");
      const knob = pad ? pad.querySelector(".touch-knob") : null;
      return { exists: !!pad, transform: knob ? knob.style.transform : null, touchMode: document.querySelector(".console-root").classList.contains("touch-mode") };
    });
    let dragged = null;
    if (before.exists) {
      const box = await page.locator("#touch-left").boundingBox();
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.down();
      await page.mouse.move(box.x + box.width * 0.85, box.y + box.height * 0.2, { steps: 4 });
      await page.waitForTimeout(200);
      dragged = await page.evaluate(() => {
        const pad = document.querySelector("#touch-left");
        const knob = pad.querySelector(".touch-knob");
        return { transform: knob.style.transform, active: pad.classList.contains("active") };
      });
      await page.screenshot({ path: `${PREFIX}-touch-drag.png` });
      await page.mouse.up();
    }
    console.log("touch-test", JSON.stringify({ before, dragged }));
    await context.close();
  }
  await browser.close();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
