const { chromium } = require('playwright-core');

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = (process.env.KESTREL_URL || 'http://localhost:8001').replace(/\/$/, '') + '/';

const sizes = [
  { name: 'phone', width: 390, height: 844, mobile: true },
  { name: 'phone-landscape', width: 844, height: 390, mobile: true },
  { name: 'small-phone', width: 360, height: 740, mobile: true },
  { name: 'tablet-portrait', width: 768, height: 1024, mobile: true },
  { name: 'tablet-landscape', width: 1024, height: 768, mobile: true },
  { name: 'desktop', width: 1440, height: 900, mobile: false },
];

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  for (const size of sizes) {
    const context = await browser.newContext({
      viewport: { width: size.width, height: size.height },
      deviceScaleFactor: size.mobile ? 2 : 1,
      isMobile: size.mobile,
      hasTouch: size.mobile,
    });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto(URL, { waitUntil: 'domcontentloaded' });
    await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(1200);

    const closed = await page.evaluate(() => {
      const rect = (el) => {
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), right: Math.round(r.right), bottom: Math.round(r.bottom) };
      };
      const root = document.querySelector('.console-root');
      const media = document.querySelector('.media-column');
      const placeholder = document.querySelector('.video-placeholder');
      const feed = document.querySelector('.video-feed');
      const panel = document.getElementById('controls-panel');
      const handle = document.getElementById('controls-toggle');
      const axisBox = document.querySelector('.axis-box');
      const axisPair = document.querySelector('.axis-pair');
      const status = document.querySelector('.status-overlay');
      const readout = document.querySelector('.axes-readout');
      const cs = (el) => (el ? getComputedStyle(el) : null);
      return {
        inner: [innerWidth, innerHeight],
        scroll: [document.documentElement.scrollWidth, document.documentElement.scrollHeight],
        root: rect(root),
        media: rect(media),
        placeholder: { ...rect(placeholder), opacity: cs(placeholder)?.opacity, fit: cs(placeholder)?.objectFit, src: placeholder?.getAttribute('src') },
        feed: { ...rect(feed), opacity: cs(feed)?.opacity, fit: cs(feed)?.objectFit, natural: [feed?.naturalWidth, feed?.naturalHeight] },
        liveClass: media?.classList.contains('video-live'),
        panel: { ...rect(panel), inert: panel?.hasAttribute('inert'), ariaHidden: panel?.getAttribute('aria-hidden'), visibility: cs(panel)?.visibility, transform: cs(panel)?.transform },
        handle: rect(handle),
        axisBox: { ...rect(axisBox), bg: cs(axisBox)?.backgroundColor, border: cs(axisBox)?.borderColor },
        axisPair: rect(axisPair),
        status: rect(status),
        statusText: document.querySelector('.status-overlay')?.innerText.replace(/\n+/g, ' | '),
        readout: rect(readout),
        toggleDom: [...document.querySelectorAll('.segmented .q-btn')].slice(0, 3).map((b) => ({ cls: b.className, text: b.innerText.trim(), bg: getComputedStyle(b).backgroundColor, color: getComputedStyle(b).color })),
      };
    });

    await page.screenshot({ path: `new_${size.name}_closed.png` });

    // Open the controls drawer via the edge handle.
    await page.locator('#controls-toggle').click();
    await page.waitForTimeout(450);
    const opened = await page.evaluate(() => {
      const rect = (el) => {
        if (!el) return null;
        const r = el.getBoundingClientRect();
        return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), right: Math.round(r.right), bottom: Math.round(r.bottom) };
      };
      const panel = document.getElementById('controls-panel');
      const btns = [...panel.querySelectorAll('button')].map((b) => {
        const r = b.getBoundingClientRect();
        return { text: b.innerText.trim().replace(/\s+/g, ' '), w: Math.round(r.width), h: Math.round(r.height), right: Math.round(r.right), bottom: Math.round(r.bottom) };
      });
      const p = panel.getBoundingClientRect();
      return {
        panel: rect(panel),
        inert: panel.hasAttribute('inert'),
        ariaHidden: panel.getAttribute('aria-hidden'),
        expanded: document.getElementById('controls-toggle').getAttribute('aria-expanded'),
        scrollH: panel.scrollHeight,
        clientH: panel.clientHeight,
        buttons: btns,
        allInside: btns.every((b) => b.right <= innerWidth + 1),
        minTouchH: Math.min(...btns.filter((b) => b.w > 0 && b.h > 0).map((b) => b.h)),
        panelInViewport: p.left >= 0 && p.right <= innerWidth + 1 && p.top >= -1 && p.bottom <= innerHeight + 1,
      };
    });
    await page.screenshot({ path: `new_${size.name}_open.png` });

    // Close via Escape, then reopen and close via backdrop click.
    await page.keyboard.press('Escape');
    await page.waitForTimeout(350);
    const afterEsc = await page.evaluate(() => {
      const root = document.querySelector('.console-root');
      const panel = document.getElementById('controls-panel');
      return { open: root.classList.contains('panel-open'), inert: panel.hasAttribute('inert') };
    });
    await page.locator('#controls-toggle').click();
    await page.waitForTimeout(400);
    await page.mouse.click(6, Math.round(size.height / 2));
    await page.waitForTimeout(350);
    const afterBackdrop = await page.evaluate(() => document.querySelector('.console-root').classList.contains('panel-open'));

    console.log(`\n=== ${size.name} ${size.width}x${size.height} ===`);
    console.log('closed:', JSON.stringify(closed));
    console.log('opened:', JSON.stringify(opened));
    console.log('afterEsc:', JSON.stringify(afterEsc), 'afterBackdropOpen:', afterBackdrop, 'errors:', JSON.stringify(errors));
    await context.close();
  }
  await browser.close();
})().catch((err) => { console.error(err); process.exit(1); });
