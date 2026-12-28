const { chromium } = require('playwright-core');
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({ viewport: { width: 844, height: 390 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2 });
  const page = await context.newPage();
  await page.goto('http://localhost:8001/', { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1200);
  const info = await page.evaluate(() => {
    const seg = document.querySelector('.segmented');
    const handleContent = document.querySelector('.handle-content');
    const icon = document.querySelector('.handle-icon');
    const spans = [...document.querySelectorAll('.handle-icon span')].map((s) => {
      const cs = getComputedStyle(s);
      const r = s.getBoundingClientRect();
      return { w: r.width, h: r.height, cssW: cs.width, cssH: cs.height, display: cs.display };
    });
    const hc = handleContent ? getComputedStyle(handleContent) : null;
    const hi = icon ? getComputedStyle(icon) : null;
    // element at top right corner of landscape viewport
    const topRight = [];
    for (const [x, y] of [[843, 5], [843, 20], [840, 40], [842, 100]]) {
      const el = document.elementFromPoint(x, y);
      topRight.push({ x, y, tag: el?.tagName, cls: el?.className, id: el?.id });
    }
    // find any visible elements with fixed/absolute at right edge near top
    const suspects = [...document.querySelectorAll('.console-root *')].filter((el) => {
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && r.right > innerWidth - 6 && r.top < 120 && cs.visibility !== 'hidden';
    }).map((el) => ({ tag: el.tagName, cls: String(el.className).slice(0, 80), r: (() => { const r = el.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]; })() }));
    return {
      segTag: seg?.tagName, segCls: seg?.className,
      segHTML: seg ? seg.outerHTML.slice(0, 1200) : null,
      handleHTML: handleContent ? handleContent.outerHTML.slice(0, 600) : null,
      handleClasses: handleContent?.className,
      hcDisplay: hc?.display, hcFlexDir: hc?.flexDirection, hcWM: hc?.writingMode,
      hiDisplay: hi?.display, hiFlexDir: hi?.flexDirection, hiWM: hi?.writingMode, hiW: icon?.getBoundingClientRect().width, hiH: icon?.getBoundingClientRect().height,
      spans, topRight, suspects,
    };
  });
  console.log(JSON.stringify(info, null, 2));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
