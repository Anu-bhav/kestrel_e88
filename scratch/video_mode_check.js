/* Focused check for the raw-default video view and the Video toggle.
 * Runs against the isolated test server (:8001) with a fake drone streaming.
 * Covers: fresh load stays on untouched /mjpeg (no enhancement CPU), the
 * Enhanced toggle opts into /mjpeg/enhanced with live stats, Raw returns,
 * reload keeps raw as default, plus phone-landscape drawer scrolling.
 */
const { chromium } = require('playwright-core');

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PAGE_URL = (process.env.KESTREL_URL || 'http://localhost:8001').replace(/\/$/, '') + '/';
const API_BASE = process.env.KESTREL_API || 'http://127.0.0.1:8001';

const results = [];
function check(name, cond, detail = '') {
  results.push({ name, ok: !!cond });
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail && !cond ? ' :: ' + detail : ''}`);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function getStatus() {
  const r = await fetch(`${API_BASE}/status`);
  return r.json();
}

async function feedState(page) {
  return page.evaluate(() => {
    const feed = document.querySelector('.video-feed');
    return { src: feed.getAttribute('src'), nw: feed.naturalWidth, nh: feed.naturalHeight };
  });
}

async function waitFor(fn, timeoutMs, label) {
  const start = Date.now();
  let last;
  while (Date.now() - start < timeoutMs) {
    try {
      last = await fn();
      if (last) return last;
    } catch (err) {
      last = err.message;
    }
    await sleep(100);
  }
  throw new Error(`timeout waiting for ${label} (last=${JSON.stringify(last)})`);
}

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const baseline = await getStatus();
  const processedBaseline = baseline.video.enhancement.processed_total;

  // ---- Desktop: fresh load defaults to untouched raw ----
  const context = await browser.newContext({ viewport: { width: 1680, height: 980 } });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (err) => errors.push(err.message));
  page.on('console', (msg) => { if (msg.type() === 'error') errors.push(msg.text()); });
  await page.goto(PAGE_URL, { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });

  const first = await waitFor(async () => {
    const f = await feedState(page);
    return f.src === '/mjpeg' && f.nw > 100 && f.nh > 50 ? f : null;
  }, 15000, 'raw first frame');
  check('fresh page load shows /mjpeg', first.src === '/mjpeg', JSON.stringify(first));

  const rawDefault = await waitFor(async () => {
    const s = await getStatus();
    return s.video.mjpeg_clients_raw >= 1 && s.video.link.fps >= 20 ? s : null;
  }, 5000, 'raw default status');
  check('raw default uses the raw hub and live FPS',
    rawDefault.video.mjpeg_clients_raw === 1 && rawDefault.video.mjpeg_clients_enhanced === 0 &&
    rawDefault.video.link.fps >= 20,
    JSON.stringify({ total: rawDefault.video.mjpeg_clients, raw: rawDefault.video.mjpeg_clients_raw, enh: rawDefault.video.mjpeg_clients_enhanced, fps: rawDefault.video.link.fps }));

  await sleep(500);
  const idle = await getStatus();
  check('enhancement stays idle while the raw default is shown',
    idle.video.enhancement.processed_total === processedBaseline &&
    idle.video.enhancement.clients === 0,
    JSON.stringify({ baseline: processedBaseline, now: idle.video.enhancement.processed_total, clients: idle.video.enhancement.clients }));

  // ---- Drawer: Enhanced opts in, Raw returns to default ----
  await page.locator('#controls-toggle').click();
  await page.waitForTimeout(450);

  await page.locator('#controls-panel button:has-text("Enhanced")').first().click();
  const enhanced = await waitFor(async () => {
    const f = await feedState(page);
    return f.src === '/mjpeg/enhanced' && f.nw > 100 && f.nh > 50 ? f : null;
  }, 15000, 'enhanced frame after toggle');
  check('Enhanced toggle switches the console to /mjpeg/enhanced',
    enhanced.src === '/mjpeg/enhanced', JSON.stringify(enhanced));

  const live = await waitFor(async () => {
    const s = await getStatus();
    return s.video.mjpeg_clients_enhanced === 1 && s.video.mjpeg_clients_raw === 0 &&
      s.video.enhancement.active && s.video.enhancement.processed_total > processedBaseline &&
      s.video.enhancement.processing_ms > 0 ? s : null;
  }, 8000, 'enhancement active');
  check('server reports enhanced display with live processing stats',
    live.video.display === 'enhanced' && live.video.enhancement.processing_ms > 0 &&
    live.video.enhancement.p95_ms > 0 && live.video.enhancement.processing_fps > 20,
    JSON.stringify(live.video.enhancement));
  check('enhanced hub holds the only video client',
    live.video.mjpeg_clients_enhanced === 1 && live.video.mjpeg_clients_raw === 0,
    JSON.stringify({ total: live.video.mjpeg_clients, raw: live.video.mjpeg_clients_raw, enh: live.video.mjpeg_clients_enhanced }));

  // Raw /mjpeg still serves JPEG frames alongside enhanced.
  const rawRes = await fetch(`${API_BASE}/mjpeg`, { signal: AbortSignal.timeout(5000) });
  const reader = rawRes.body.getReader();
  const { value: rawChunk } = await reader.read();
  await reader.cancel();
  const rawHasJpeg = Buffer.from(rawChunk).includes(Buffer.from([0xff, 0xd8, 0xff]));
  check('raw /mjpeg still serves JPEG frames alongside enhanced', rawHasJpeg);

  await page.locator('#controls-panel button:has-text("Raw")').first().click();
  const rawBack = await waitFor(async () => {
    const f = await feedState(page);
    return f.src === '/mjpeg' && f.nw > 100 && f.nh > 50 ? f : null;
  }, 15000, 'raw frame after toggle');
  check('Raw toggle returns the console to untouched /mjpeg',
    rawBack.src === '/mjpeg', JSON.stringify(rawBack));

  // Reload returns to raw (no sticky enhanced view).
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  const reloaded = await waitFor(async () => {
    const f = await feedState(page);
    return f.src === '/mjpeg' && f.nw > 100 ? f : null;
  }, 15000, 'raw after reload');
  check('reload keeps raw as the default', reloaded.src === '/mjpeg', JSON.stringify(reloaded));
  await context.close();

  // ---- Phone landscape: drawer 844x390 scrolls to Video toggle, both feeds work ----
  const mobile = await browser.newContext({
    viewport: { width: 844, height: 390 },
    isMobile: true,
    hasTouch: true,
    deviceScaleFactor: 2,
  });
  const phone = await mobile.newPage();
  const phoneErrors = [];
  phone.on('pageerror', (err) => phoneErrors.push(err.message));
  phone.on('console', (msg) => { if (msg.type() === 'error') phoneErrors.push(msg.text()); });
  await phone.goto(PAGE_URL, { waitUntil: 'domcontentloaded' });
  await phone.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  const phoneFeed = await waitFor(async () => {
    const f = await feedState(phone);
    return f.src === '/mjpeg' && f.nw > 100 ? f : null;
  }, 15000, 'phone raw frame');
  check('phone landscape defaults to raw stream', phoneFeed.src === '/mjpeg', JSON.stringify(phoneFeed));

  await phone.locator('#controls-toggle').click();
  await phone.waitForTimeout(450);
  const drawer = await phone.evaluate(() => {
    const panel = document.getElementById('controls-panel');
    const r = panel.getBoundingClientRect();
    const style = getComputedStyle(panel);
    return {
      inViewport: r.left >= 0 && r.right <= innerWidth + 1,
      overflowY: style.overflowY,
      scrollHeight: panel.scrollHeight,
      clientHeight: panel.clientHeight,
    };
  });
  check('phone drawer fits viewport and stays vertically scrollable',
    drawer.inViewport && drawer.overflowY === 'auto' && drawer.scrollHeight >= drawer.clientHeight,
    JSON.stringify(drawer));

  await phone.locator('#controls-panel button:has-text("Enhanced")').first().click();
  const enhPhone = await waitFor(async () => {
    const f = await feedState(phone);
    return f.src === '/mjpeg/enhanced' && f.nw > 100 ? f : null;
  }, 10000, 'phone enhanced feed');
  check('phone Enhanced toggle loads /mjpeg/enhanced', enhPhone.src === '/mjpeg/enhanced', JSON.stringify(enhPhone));

  await phone.locator('#controls-panel button:has-text("Raw")').first().click();
  const rawPhone = await waitFor(async () => {
    const f = await feedState(phone);
    return f.src === '/mjpeg' && f.nw > 100 ? f : null;
  }, 10000, 'phone raw feed');
  check('phone Raw toggle restores untouched /mjpeg feed', rawPhone.src === '/mjpeg', JSON.stringify(rawPhone));

  await phone.screenshot({ path: 'phone_drawer_video_toggle.png' });
  await phone.locator('#controls-close').click();
  await phone.waitForTimeout(400);
  await phone.screenshot({ path: 'phone_raw_closed.png' });

  check('no page or console errors (desktop)', errors.length === 0, errors.join(' | '));
  check('no page or console errors (phone)', phoneErrors.length === 0, phoneErrors.join(' | '));

  await mobile.close();
  await browser.close();
  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  process.exit(failed.length ? 1 : 0);
})().catch((err) => {
  console.error('video mode check crashed:', err);
  process.exit(2);
});
