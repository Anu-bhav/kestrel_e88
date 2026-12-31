/* Audit status-pill layout across widths, with calm and all-chips states. */
const { chromium } = require("playwright-core");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const URL = (process.env.KESTREL_URL || "http://localhost:8001").replace(/\/$/, "") + "/";

async function measure(page, extras) {
  return page.evaluate((extras) => {
    const root = document.documentElement;
    root.classList.toggle("input-offline", extras);
    const rec = document.querySelector(".rec-pill");
    const plugin = document.querySelector(".plugin-pill");
    rec.classList.toggle("is-active", extras);
    plugin.textContent = extras ? "Plugin: TimedHoverPlugin" : "";
    plugin.classList.toggle("is-active", extras);
    const sel = ".status-overlay .status-pill";
    const pills = Array.from(document.querySelectorAll(sel))
      .filter((el) => getComputedStyle(el).display !== "none")
      .map((el) => {
        const r = el.getBoundingClientRect();
        return { name: el.textContent.trim().slice(0, 18), x: Math.round(r.x), y: Math.round(r.y), r: Math.round(r.right), b: Math.round(r.bottom) };
      });
    const readout = document.querySelector(".axes-readout");
    const rr = readout ? readout.getBoundingClientRect() : null;
    const readoutRect = rr && rr.width ? { x: Math.round(rr.x), y: Math.round(rr.y), r: Math.round(rr.right), b: Math.round(rr.bottom) } : null;
    const collisions = [];
    for (let i = 0; i < pills.length; i++) {
      for (let j = i + 1; j < pills.length; j++) {
        const a = pills[i], b = pills[j];
        if (a.x < b.r && b.x < a.r && a.y < b.b && b.y < a.b) collisions.push(`${a.name} x ${b.name}`);
      }
    }
    const readoutCollisions = readoutRect
      ? pills.filter((p) => p.x < readoutRect.r && readoutRect.x < p.r && p.y < readoutRect.b && readoutRect.y < p.b).map((p) => p.name)
      : [];
    const offscreen = pills.filter((p) => p.r > innerWidth - 2 || p.x < 2 || p.y < 0).map((p) => p.name);
    return { pills, collisions, readoutCollisions, offscreen, docW: root.scrollWidth, vw: innerWidth };
  }, extras);
}

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const sizes = [
    [700, 900],
    [768, 1024],
    [844, 390],
    [900, 600],
    [1000, 700],
    [1100, 700],
    [1180, 720],
    [1280, 720],
    [1366, 768],
    [1440, 900],
    [1600, 900],
    [1920, 1080],
    [2560, 1440],
  ];
  for (const [width, height] of sizes) {
    const context = await browser.newContext({ viewport: { width, height } });
    const page = await context.newPage();
    await page.goto(URL, { waitUntil: "domcontentloaded" });
    await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(500);
    for (const extras of [false, true]) {
      const m = await measure(page, extras);
      const bad = m.collisions.length || m.readoutCollisions.length || m.offscreen.length || m.docW !== m.vw;
      console.log(
        `${bad ? "BAD " : "OK  "} ${width}x${height} ${extras ? "all-chips" : "calm     "} ` +
          `docW=${m.docW} off=${JSON.stringify(m.offscreen)} col=${JSON.stringify(m.collisions)} ` +
          `readoutCol=${JSON.stringify(m.readoutCollisions)} ` +
          `rows=${new Set(m.pills.map((p) => p.y)).size} maxRight=${Math.max(...m.pills.map((p) => p.r))}`
      );
      if (bad && extras) console.log("    pills:", JSON.stringify(m.pills));
    }
    await context.close();
  }
  await browser.close();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
