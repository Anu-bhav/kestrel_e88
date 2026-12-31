/* UI verification for the Kestrel E88 page (no Sentinel).
 * Full-screen raw video display by default with quadrant indicators overlay;
 * the drawer's Video toggle switches between Raw and Enhanced (/mjpeg/enhanced).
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

async function dotRel(page, index) {
  return page.evaluate((i) => {
    const box = document.querySelectorAll('.axis-box')[i].getBoundingClientRect();
    const dot = document.querySelectorAll('.axis-dot')[i].getBoundingClientRect();
    return {
      x: ((dot.left + dot.width / 2 - box.left) / box.width) * 100,
      y: ((dot.top + dot.height / 2 - box.top) / box.height) * 100,
    };
  }, index);
}

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext({ viewport: { width: 1680, height: 980 } });
  const page = await context.newPage();
  const pageErrors = [];
  const consoleErrors = [];
  page.on('pageerror', (err) => pageErrors.push(err.message));
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });

  await page.goto(PAGE_URL, { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });
  await page.waitForFunction(() => typeof window.e88Snapshot === 'function', null, { timeout: 15000 });

  // ---- Raw live feed is the default view, full-screen ----
  const img = page.locator('img.video-feed').first();
  const initialSrc = await img.getAttribute('src');
  check('default video feed is the untouched raw stream', initialSrc === '/mjpeg', initialSrc);
  const feedInfo = await waitFor(async () => {
    const info = await img.evaluate((i) => ({
      src: i.getAttribute('src'),
      complete: i.complete,
      naturalWidth: i.naturalWidth,
      naturalHeight: i.naturalHeight,
      clientWidth: i.clientWidth,
      clientHeight: i.clientHeight,
    }));
    return info.naturalWidth > 100 && info.naturalHeight > 50 ? info : null;
  }, 20000, 'raw mjpeg frame');
  check('single video image element displays raw JPEG frames',
    feedInfo.src === '/mjpeg' && feedInfo.naturalWidth > 100, JSON.stringify(feedInfo));

  // Wait for the 0.2 s status timer to notice live frames and populate pills,
  // then for the standby frame -> live feed fade to finish.
  await page.waitForSelector('.media-column.video-live', { timeout: 5000 });
  await waitFor(async () => page.evaluate(() => {
    const ph = document.querySelector('.video-placeholder');
    const feed = document.querySelector('.video-feed');
    return getComputedStyle(ph).opacity === '0' && getComputedStyle(feed).opacity === '1';
  }), 8000, 'live feed fade-in');
  await page.waitForTimeout(100);

  // Full-screen: video fills available container
  const layout = await page.evaluate(() => {
    const body = document.body;
    const img = document.querySelector('img.video-feed');
    const imgStyle = img ? getComputedStyle(img) : null;
    return {
      bodyHeight: body.scrollHeight,
      viewportHeight: innerHeight,
      imgWidth: img ? img.getBoundingClientRect().width : 0,
      imgHeight: img ? img.getBoundingClientRect().height : 0,
      imgWidthStyle: imgStyle?.width,
      imgHeightStyle: imgStyle?.height,
      objectFit: imgStyle?.objectFit,
    };
  });
  check('video fills viewport width (full-screen horizontal)',
    layout.imgWidth >= layout.viewportHeight * 0.9, JSON.stringify(layout));

  // ---- Standby placeholder hides once live frames arrive ----
  const liveState = await page.evaluate(() => {
    const media = document.querySelector('.media-column');
    const ph = document.querySelector('.video-placeholder');
    const feed = document.querySelector('.video-feed');
    return {
      live: media.classList.contains('video-live'),
      placeholderOpacity: getComputedStyle(ph).opacity,
      feedOpacity: getComputedStyle(feed).opacity,
      placeholderSrc: ph.getAttribute('src'),
      feedFit: getComputedStyle(feed).objectFit,
    };
  });
  check('live video hides the standby frame and shows full-bleed raw feed on desktop',
    liveState.live && liveState.placeholderOpacity === '0' && liveState.feedOpacity === '1' &&
    liveState.placeholderSrc === '/static/fake_frame.svg' && liveState.feedFit === 'contain',
    JSON.stringify(liveState));

  // ---- Status pills: Receiver/FPS/Gamepad ----
  await page.locator('.link-pill').waitFor({ timeout: 10000 });
  const lineText = await page.locator('.link-pill').textContent();
  check('status pill shows live video FPS', /Receiver: up \| Video: \d+(\.\d+)? fps/i.test(lineText), lineText);
  const padText = await page.locator('.gamepad-pill').textContent();
  check('status pill shows gamepad state', /Gamepad: not detected/i.test(padText), padText);

  // ---- Sentinel removed ----
  check('no Sentinel text in page', (await page.locator('text=Sentinel').count()) === 0);
  const st = await waitFor(async () => {
    const s = await getStatus();
    return s.video.mjpeg_clients_raw >= 1 && s.video.link.fps >= 20 ? s : null;
  }, 5000, 'raw feed stats');
  // The fake drone streams 25 fps to match the real E88 (~22 fps live, 25 Hz control).
  check('status shows raw default feed with live FPS',
    st.video.mjpeg_clients_raw >= 1 && st.video.mjpeg_clients_enhanced === 0 &&
    st.video.link.fps >= 20 && st.video.enhancement.enabled === true &&
    st.video.enhancement.fallback === false,
    JSON.stringify(st.video));

  // ---- Axis quadrants visible on screen ----
  const boxes = await page.locator('.axis-box').count();
  check('two axis quadrant boxes rendered', boxes === 2);

  const p0 = await dotRel(page, 0);
  const p1 = await dotRel(page, 1);
  check('quadrant dots start centred',
    Math.abs(p0.x - 50) < 1 && Math.abs(p0.y - 50) < 1 &&
    Math.abs(p1.x - 50) < 1 && Math.abs(p1.y - 50) < 1,
    JSON.stringify({ p0, p1 }));

  // ---- Keyboard quadrant movement ----
  await page.keyboard.down('d');
  await waitFor(async () => ((await dotRel(page, 0)).x > 78), 3000, 'roll dot right');
  const held = await getStatus();
  check('holding D moves roll dot right, backend roll=1',
    held.control.axes.roll === 1 && held.control.axes.pitch === 0,
    JSON.stringify(held.control.axes));
  await page.keyboard.up('d');
  await waitFor(async () => Math.abs((await dotRel(page, 0)).x - 50) < 2, 3000, 'roll dot centre');
  check('releasing D springs dot to centre', true);

  await page.keyboard.down('w');
  await waitFor(async () => ((await dotRel(page, 0)).y < 22), 3000, 'pitch dot up');
  await page.keyboard.up('w');
  await waitFor(async () => Math.abs((await dotRel(page, 0)).y - 50) < 2, 3000, 'pitch dot centre');
  check('pitch dot moves up and returns to centre', true);

  // ---- Throttle latched (R up, F down) ----
  await page.keyboard.down('r');
  await sleep(1100);
  await page.keyboard.up('r');
  const dotAfterLatched = await waitFor(async () => {
    const p = await dotRel(page, 1);
    return p.y < 40 ? p : null;
  }, 2000, 'throttle dot up');
  const dotAfterRelease = await dotRel(page, 1);
  check('R latches throttle dot up',
    dotAfterLatched.y < 40 && dotAfterRelease.y < 40,
    JSON.stringify({ after: dotAfterLatched, still: dotAfterRelease }));

  await page.keyboard.down('f');
  await waitFor(async () => Math.abs((await dotRel(page, 1)).y - 50) < 2, 4000, 'throttle dot centre');
  check('F lowers throttle dot to centre', true);

  // ---- Side-tucked controls drawer ----
  const tucked = await page.evaluate(() => {
    const panel = document.getElementById('controls-panel');
    const r = panel.getBoundingClientRect();
    return { inert: panel.hasAttribute('inert'), left: Math.round(r.left), vw: innerWidth };
  });
  check('controls drawer starts tucked off-screen and inert', tucked.inert && tucked.left >= tucked.vw, JSON.stringify(tucked));

  await page.locator('#controls-toggle').click();
  await page.waitForTimeout(450);
  const drawer = await page.evaluate(() => {
    const panel = document.getElementById('controls-panel');
    const r = panel.getBoundingClientRect();
    const labels = [...panel.querySelectorAll('button')].map((b) => b.innerText.trim()).filter(Boolean);
    return {
      inert: panel.hasAttribute('inert'),
      inViewport: r.left >= 0 && r.right <= innerWidth + 1,
      expanded: document.getElementById('controls-toggle').getAttribute('aria-expanded'),
      labels,
    };
  });
  const wanted = ['Takeoff', 'Land', 'E-STOP', 'Headless', 'Calibrate', 'Photo', 'Record', 'Enhanced', 'Raw'];
  const upper = drawer.labels.map((t) => t.toUpperCase());
  check('edge handle opens controls drawer with all flight actions and video toggle',
    !drawer.inert && drawer.inViewport && drawer.expanded === 'true' &&
    wanted.every((w) => upper.includes(w.toUpperCase())), JSON.stringify(drawer));

  // ---- Video toggle: Enhanced opts in, Raw returns to the untouched default ----
  await page.locator('#controls-panel button:has-text("Enhanced")').first().click();
  await waitFor(async () => {
    const info = await page.evaluate(() => {
      const feed = document.querySelector('.video-feed');
      return { src: feed.getAttribute('src'), nw: feed.naturalWidth, nh: feed.naturalHeight };
    });
    return info.src === '/mjpeg/enhanced' && info.nw > 100 && info.nh > 50 ? info : null;
  }, 10000, 'enhanced feed after toggle');
  const enhancedOn = await waitFor(async () => {
    const s = await getStatus();
    const e = s.video.enhancement;
    return s.video.mjpeg_clients_enhanced >= 1 && e.active && e.processed_total > 0 &&
      e.processing_ms > 0 && e.p95_ms > 0 && e.samples > 0 ? s : null;
  }, 10000, 'enhanced client and stats');
  check('Enhanced toggle switches the console image to /mjpeg/enhanced',
    enhancedOn.video.display === 'enhanced' && enhancedOn.video.enhancement.active === true,
    JSON.stringify(enhancedOn.video));
  check('enhancement reports processing ms, p95 and fps',
    enhancedOn.video.enhancement.p95_ms > 0 && enhancedOn.video.enhancement.processing_fps > 0 &&
    enhancedOn.video.enhancement.samples > 0,
    JSON.stringify(enhancedOn.video.enhancement));

  await page.locator('#controls-panel button:has-text("Raw")').first().click();
  await waitFor(async () => {
    const info = await page.evaluate(() => {
      const feed = document.querySelector('.video-feed');
      return { src: feed.getAttribute('src'), nw: feed.naturalWidth, nh: feed.naturalHeight };
    });
    return info.src === '/mjpeg' && info.nw > 100 && info.nh > 50 ? info : null;
  }, 10000, 'raw feed after toggle');
  const rawAgain = await waitFor(async () => {
    const s = await getStatus();
    return s.video.mjpeg_clients_raw >= 1 && s.video.mjpeg_clients_enhanced === 0 ? s : null;
  }, 5000, 'raw client back');
  check('Raw toggle switches the console image back to untouched /mjpeg',
    rawAgain.video.mjpeg_clients_raw >= 1 && rawAgain.video.link.fps >= 20,
    JSON.stringify({ raw: rawAgain.video.mjpeg_clients_raw, fps: rawAgain.video.link.fps }));

  await page.locator('#controls-panel button:has-text("Photo")').first().click();
  // Capture filenames include milliseconds: photo_YYYYMMDD_HHMMSS_mmm.jpg.
  await page.getByText(/Saved photo_\d{8}_\d{6}_\d{3}\.jpg/).first().waitFor({ timeout: 5000 });
  check('Photo button inside drawer saves a live frame', true);

  await page.keyboard.press('Escape');
  await page.waitForTimeout(400);
  const closedAgain = await page.evaluate(() => ({
    open: document.querySelector('.console-root').classList.contains('panel-open'),
    inert: document.getElementById('controls-panel').hasAttribute('inert'),
  }));
  check('Escape tucks the controls drawer away again', !closedAgain.open && closedAgain.inert, JSON.stringify(closedAgain));

  await page.screenshot({ path: 'kestrel_ui_live.png', fullPage: false });

  check('no page errors', pageErrors.length === 0, pageErrors.join(' | '));
  check('no console errors', consoleErrors.length === 0, consoleErrors.join(' | '));

  await browser.close();
  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  process.exit(failed.length ? 1 : 0);
})().catch((err) => {
  console.error('UI check crashed:', err);
  process.exit(2);
});