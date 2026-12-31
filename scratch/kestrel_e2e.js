/* Live browser check of the Kestrel E88 (NiceGUI) UI with an injected PS4 pad.
 * Uses real Chrome (Windows) + playwright-core and a fake standard-mapped
 * DualShock 4 exposed via navigator.getGamepads. No physical pad needed.
 * Run against the isolated localhost test server (default :8001).
 */
const { chromium } = require('playwright-core');

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PAGE_URL = (process.env.KESTREL_URL || 'http://localhost:8001').replace(/\/$/, '') + '/';
const STATUS_URL = (process.env.KESTREL_STATUS_URL || 'http://127.0.0.1:8001/status');

const results = [];
function check(name, cond, detail = '') {
  results.push({ name, ok: !!cond });
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail && !cond ? ' :: ' + detail : ''}`);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function getStatus() {
  const r = await fetch(STATUS_URL);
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
    await sleep(80);
  }
  throw new Error(`timeout waiting for ${label} (last=${JSON.stringify(last)})`);
}

async function dotPos(page, index) {
  return page.evaluate((i) => {
    const box = document.querySelectorAll('.axis-box')[i].getBoundingClientRect();
    const dot = document.querySelectorAll('.axis-dot')[i].getBoundingClientRect();
    return {
      x: ((dot.left + dot.width / 2 - box.left) / box.width) * 100,
      y: ((dot.top + dot.height / 2 - box.top) / box.height) * 100,
    };
  }, index);
}

const allZero = (a) => ['throttle', 'yaw', 'pitch', 'roll'].every((k) => Math.abs(a[k]) < 1e-6);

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

  await page.addInitScript(() => {
    const freshButtons = () =>
      Array.from({ length: 17 }, () => ({ pressed: false, touched: false, value: 0 }));
    window.__fakePad = {
      id: 'Wireless Controller (STANDARD GAMEPAD Vendor: 054c Product: 09cc)',
      index: 0,
      connected: true,
      mapping: 'standard',
      timestamp: 0,
      axes: [0, 0, 0, 0],
      buttons: freshButtons(),
    };
    window.__padPresent = true;
    window.__pollCount = 0;
    Object.defineProperty(navigator, 'getGamepads', {
      configurable: true,
      value: () => {
        window.__pollCount += 1;
        return [window.__padPresent ? window.__fakePad : null, null, null, null];
      },
    });
  });

  await page.goto(PAGE_URL, { waitUntil: 'domcontentloaded' });
  await page.getByText('Kestrel E88', { exact: true }).first().waitFor({ timeout: 20000 });

  // The static input bridge must be loaded and callable.
  await page.waitForFunction(() => typeof window.e88Snapshot === 'function', null, { timeout: 15000 });
  check('input.js bridge loaded (window.e88Snapshot)', true);

  // The UI should report the injected PS4 pad as connected.
  await page.getByText('Gamepad: PS4 connected', { exact: true }).waitFor({ timeout: 15000 });
  check('UI status shows "Gamepad: PS4 connected"', true);

  // Auto-detect: no click on the Gamepad toggle, the backend must switch on its own.
  const autoStatus = await waitFor(async () => {
    const s = await getStatus();
    return s.control.mode === 'abs' ? s : null;
  }, 5000, 'auto-switch to abs');
  check('PS4 auto-detected and switched to Gamepad input (abs)', autoStatus.control.mode === 'abs');
  await page.getByText('Gamepad · Precise', { exact: true }).first().waitFor({ timeout: 5000 });
  check('UI mode pill shows Gamepad after auto-switch', true);

  // R1 arms the drone through the safety preflight, even from disarmed.
  await page.evaluate(async () => {
    const r = await fetch('/safety/disarm', { method: 'POST' });
    if (!r.ok) throw new Error(`disarm failed: ${r.status}`);
  });
  await waitFor(async () => !(await getStatus()).safety.armed, 3000, 'disarmed');
  await page.evaluate(() => {
    const b = window.__fakePad.buttons[5]; // R1
    b.pressed = true;
    b.value = 1;
  });
  const r1Armed = await waitFor(async () => {
    const s = await getStatus();
    return s.safety.armed ? s : null;
  }, 4000, 'R1 arms the drone');
  check('R1 on PS4 arms the drone (preflight-gated)', r1Armed.safety.armed === true);
  await page.getByText('ARMED', { exact: true }).first().waitFor({ timeout: 5000 });
  check('safety pill shows ARMED after R1', true);
  await page.evaluate(() => {
    const b = window.__fakePad.buttons[5];
    b.pressed = false;
    b.value = 0;
  });
  await sleep(150);

  // getGamepads() must be re-read continuously (not just on connect events).
  const poll1 = await page.evaluate(() => window.__pollCount);
  await sleep(500);
  const poll2 = await page.evaluate(() => window.__pollCount);
  check('getGamepads() polled continuously', poll2 - poll1 >= 5, `delta=${poll2 - poll1}`);

  const snap = await page.evaluate(() => window.e88Snapshot());
  check('snapshot exposes the pad axes/buttons',
    snap.gamepads.length === 1 && snap.gamepads[0].axes.length === 4 && snap.gamepads[0].buttons.length === 17);

  // Move sticks: LX=+0.5 (yaw), LY=-0.5 (throttle), RX=+0.5 (roll), RY=-0.5 (pitch).
  await page.evaluate(() => { window.__fakePad.axes = [0.5, -0.5, 0.5, -0.5]; });
  const expected = (0.5 - 0.08) / (1 - 0.08);
  // The HUD puck travels 32% of the pad from centre at full deflection.
  const expX = 50 + expected * 32;
  const expY = 50 - expected * 32;
  const axisStatus = await waitFor(async () => {
    const s = await getStatus();
    const a = s.control.axes;
    const ok = ['throttle', 'yaw', 'pitch', 'roll'].every(
      (k) => Math.abs(a[k] - expected) < 0.01
    );
    return ok ? s : null;
  }, 5000, 'axes propagated');
  check('analog sticks propagate to backend (deadzone-rescaled)', true,
    JSON.stringify(axisStatus.control.axes));
  check('control source is the NiceGUI client ("ui:<id>")',
    String(axisStatus.control.source).startsWith('ui:'),
    axisStatus.control.source);

  // Quadrant cursors must follow the gamepad sticks (not just numeric values).
  const leftDot = await waitFor(async () => {
    const p = await dotPos(page, 0);
    return Math.abs(p.x - expX) < 2 && Math.abs(p.y - expY) < 2 ? p : null;
  }, 5000, 'roll/pitch quadrant dot follows right stick');
  check('right stick moves roll/pitch quadrant cursor', true, JSON.stringify(leftDot));
  const rightDot = await waitFor(async () => {
    const p = await dotPos(page, 1);
    return Math.abs(p.x - expX) < 2 && Math.abs(p.y - expY) < 2 ? p : null;
  }, 5000, 'yaw/throttle quadrant dot follows left stick');
  check('left stick moves yaw/throttle quadrant cursor', true, JSON.stringify(rightDot));
  const axesText = await page.getByText(/T [+-]\d\.\d\d/).first().textContent();
  check('numeric axes readout still shown alongside quadrants', /T \+0\.46/.test(axesText), axesText);

  // Move sticks back to neutral; axes and cursors should return to centre/zero.
  await page.evaluate(() => { window.__fakePad.axes = [0, 0, 0, 0]; });
  await waitFor(async () => {
    const s = await getStatus();
    return allZero(s.control.axes) ? s : null;
  }, 5000, 'axes zeroed');
  await waitFor(async () => {
    const p0 = await dotPos(page, 0);
    const p1 = await dotPos(page, 1);
    return Math.abs(p0.x - 50) < 1 && Math.abs(p0.y - 50) < 1 &&
      Math.abs(p1.x - 50) < 1 && Math.abs(p1.y - 50) < 1;
  }, 5000, 'cursors back to centre');
  check('sticks returned to neutral zeroes backend and re-centres cursors', true);

  // Manual Keyboard selection must stick while the pad remains connected.
  await page.locator('#controls-toggle').click();
  await page.waitForTimeout(400);
  await page.locator('#controls-panel button:has-text("Keyboard")').first().click();
  await waitFor(async () => (await getStatus()).control.mode === 'latched', 5000, 'manual latched');
  await page.evaluate(() => { window.__fakePad.axes = [0.5, -0.5, 0.5, -0.5]; });
  await sleep(600);
  const kbStatus = await getStatus();
  check('manual Keyboard selection sticks while pad stays connected',
    kbStatus.control.mode === 'latched', kbStatus.control.mode);
  check('manual Keyboard ignores gamepad sticks (no auto-switch back)',
    allZero(kbStatus.control.axes), JSON.stringify(kbStatus.control.axes));
  const kbDot = await dotPos(page, 0);
  check('quadrant cursor stays centred while Keyboard is selected',
    Math.abs(kbDot.x - 50) < 1 && Math.abs(kbDot.y - 50) < 1, JSON.stringify(kbDot));
  await page.evaluate(() => { window.__fakePad.axes = [0, 0, 0, 0]; });

  // Manual toggle back to Gamepad still works.
  await page.locator('#controls-panel button:has-text("Gamepad")').first().click();
  await waitFor(async () => (await getStatus()).control.mode === 'abs', 5000, 'manual abs');
  check('clicking "Gamepad" switches backend to abs mode', true);
  await page.locator('#controls-close').click();
  await page.waitForTimeout(350);

  // Simulate pad disconnect: after grace period the UI must fall back to Keyboard.
  await page.evaluate(() => { window.__padPresent = false; });
  await waitFor(async () => (await getStatus()).control.mode === 'latched', 5000, 'fallback latched');
  await page.getByText(/Gamepad: not detected/).first().waitFor({ timeout: 5000 });
  const afterDisc = await getStatus();
  check('disconnect falls back to Keyboard mode', afterDisc.control.mode === 'latched');
  check('UI status shows "Gamepad: not detected" after disconnect', true);
  check('axes are neutral after fallback', allZero(afterDisc.control.axes),
    JSON.stringify(afterDisc.control.axes));

  // Reconnect: auto-switch back to Gamepad input without clicking anything.
  await page.evaluate(() => { window.__padPresent = true; });
  await waitFor(async () => (await getStatus()).control.mode === 'abs', 5000, 'auto-switch on reconnect');
  check('reconnected PS4 auto-switches back to Gamepad input', true);

  check('no page errors', pageErrors.length === 0, pageErrors.join(' | '));
  check('no console errors', consoleErrors.length === 0, consoleErrors.join(' | '));

  await browser.close();
  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  process.exit(failed.length ? 1 : 0);
})().catch((err) => {
  console.error('E2E crashed:', err);
  process.exit(2);
});
