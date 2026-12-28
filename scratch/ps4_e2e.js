/* End-to-end browser check of the PS4 controller support in e88pilot.
 * Uses real Chrome (Windows) + playwright-core with an injected fake
 * standard-mapped DualShock 4 via navigator.getGamepads, and records the
 * frontend's outgoing WebSocket frames. No physical controller or drone needed.
 */
const { chromium } = require('playwright-core');

const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const URL = 'http://localhost:5173/';
const STATUS_URL = 'http://127.0.0.1:8000/status';

const results = [];
function check(name, cond, detail = '') {
  results.push({ name, ok: !!cond, detail });
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail && !cond ? ' :: ' + detail : ''}`);
}
function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function getStatus() {
  const r = await fetch(STATUS_URL);
  return r.json();
}

(async () => {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });
  const context = await browser.newContext();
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
    window.__wsSent = [];
    const OrigWS = window.WebSocket;
    class RecordingWebSocket extends OrigWS {
      send(data) {
        try {
          window.__wsSent.push(JSON.parse(data));
        } catch {
          /* ignore non-JSON */
        }
        return super.send(data);
      }
    }
    window.WebSocket = RecordingWebSocket;
  });

  const lastAxes = () =>
    page.evaluate(() => {
      const sent = window.__wsSent || [];
      for (let i = sent.length - 1; i >= 0; i -= 1) {
        if (sent[i].type === 'axes') return sent[i];
      }
      return null;
    });
  const countSent = (type) =>
    page.evaluate((t) => (window.__wsSent || []).filter((m) => m.type === t).length, type);
  const bodyText = () => page.evaluate(() => document.body.innerText);
  const setPad = (patch) =>
    page.evaluate((p) => {
      const pad = window.__fakePad;
      if (p.axes) pad.axes = p.axes.slice();
      if (p.buttons) {
        for (const [idx, val] of Object.entries(p.buttons)) {
          pad.buttons[Number(idx)] = {
            pressed: val >= 0.5,
            touched: val > 0,
            value: val,
          };
        }
      }
      if (p.allButtons !== undefined) {
        pad.buttons = Array.from({ length: 17 }, () => ({
          pressed: p.allButtons >= 0.5,
          touched: p.allButtons > 0,
          value: p.allButtons,
        }));
      }
      pad.timestamp = performance.now();
    }, patch);
  const resetPad = () =>
    page.evaluate(() => {
      const pad = window.__fakePad;
      pad.axes = [0, 0, 0, 0];
      pad.buttons = Array.from({ length: 17 }, () => ({
        pressed: false,
        touched: false,
        value: 0,
      }));
      pad.timestamp = performance.now();
    });
  const press = (idx, value = 1) => setPad({ buttons: { [idx]: value } });
  const release = (idx) => setPad({ buttons: { [idx]: 0 } });
  async function waitFor(fn, label, timeout = 3000) {
    const t0 = Date.now();
    let last;
    while (Date.now() - t0 < timeout) {
      last = await fn();
      if (last) return last;
      await sleep(30);
    }
    throw new Error(`timeout waiting for ${label}; last=${JSON.stringify(last)}`);
  }
  const waitAxes = (pred, label, timeout = 3000) =>
    waitFor(async () => {
      const f = await lastAxes();
      return f && pred(f) ? f : null;
    }, label, timeout);
  const waitText = (text, label, timeout = 3000) =>
    waitFor(async () => ((await bodyText()).includes(text) ? true : null), label || text, timeout);
  const waitStatus = (pred, label, timeout = 3000) =>
    waitFor(async () => {
      const s = await getStatus();
      return pred(s) ? s : null;
    }, label, timeout);

  try {
    await page.goto(URL, { waitUntil: 'domcontentloaded' });
    await page.waitForFunction(
      () => window.__wsSent && window.__wsSent.some((m) => m.type === 'axes'),
      null,
      { timeout: 10000 },
    );

    /* 1. Connection detection / UI */
    const gamepadBtn = page.getByRole('button', { name: /^Gamepad/ });
    await waitFor(
      async () => ((await gamepadBtn.innerText()).includes('PS4') ? true : null),
      'Gamepad (PS4) button label',
    );
    check('toggle button shows "Gamepad (PS4)"', (await gamepadBtn.innerText()).includes('Gamepad (PS4)'));
    check('toggle button enabled when PS4 pad detected', await gamepadBtn.isEnabled());
    await waitText('PS4 controller connected — click Gamepad to fly with it', 'connect toast');
    check('connect toast shown', true);
    let text = await bodyText();
    check('keyboard hints still shown while in Keyboard mode', text.includes('Move: W A S D or arrow keys'));
    check('PS4 detected hint shown in toggle', text.includes('Gamepad (PS4) detected — click Gamepad (PS4) to fly with it'));

    /* 2. Enter Gamepad mode */
    const before = await countSent('axes');
    await gamepadBtn.click();
    await waitAxes((f) => f.mode === 'abs', 'abs frame after selecting Gamepad');
    const pollCount0 = await page.evaluate(() => window.__pollCount);
    await sleep(300);
    const pollCount1 = await page.evaluate(() => window.__pollCount);
    check('gamepad polling runs in Gamepad mode', pollCount1 - pollCount0 > 5, `${pollCount0} -> ${pollCount1}`);
    let f = await lastAxes();
    check(
      'neutral PS4 pad sends abs frame with all axes 0',
      f.mode === 'abs' && f.throttle === 0 && f.yaw === 0 && f.pitch === 0 && f.roll === 0,
      JSON.stringify(f),
    );
    let st = await waitStatus((s) => s.control.strategy === 'DirectStrategy', 'DirectStrategy');
    check('backend uses DirectStrategy in Gamepad mode', st.control.strategy === 'DirectStrategy');
    check('neutral gamepad axes reach backend as 0', st.control.axes.throttle === 0 && st.control.axes.yaw === 0);
    check('frontend sent new axes frames after mode switch', (await countSent('axes')) > before);
    await waitText('Left stick ↕ throttle (progressive)', 'PS4 overlay hints');
    text = await bodyText();
    check('PS4 overlay hints shown', text.includes('Left stick ↕ throttle (progressive) / ↔ yaw · Right stick ←→ roll / ↕ pitch'));
    check('PS4 button hints shown', text.includes('△ takeoff · □ land · ○ E-STOP · L1 calibrate · R1 headless'));
    check('hover gauge shown at 50%', text.includes('hover 50% · now 50%'));

    /* 3. Progressive left-stick throttle (stick down = idle, centre = hover, up = full) */
    const pressR2L2 = async () => {
      await setPad({ buttons: { 6: 1, 7: 1 } });
      await sleep(150);
    };
    await setPad({ axes: [0, -1, 0, 0] }); // left stick full up
    await waitAxes((x) => x.mode === 'abs' && x.throttle === 1, 'left stick up -> throttle +1');
    await waitStatus((s) => s.control.axes.throttle === 1, 'backend throttle +1');
    await waitText('now 100%', 'gauge 100%');
    check('left stick up -> throttle +1 (byte 255 on backend)', true);
    await setPad({ axes: [0, 1, 0, 0] }); // left stick full down
    await waitAxes((x) => x.mode === 'abs' && x.throttle === -1, 'left stick down -> throttle -1');
    await waitStatus((s) => s.control.axes.throttle === -1, 'backend throttle -1');
    await waitText('now 0%', 'gauge 0%');
    check('left stick down -> throttle -1 (byte 0 on backend)', true);
    await setPad({ axes: [0, -0.54, 0, 0] }); // half up after 0.08 deadzone
    await waitAxes((x) => x.mode === 'abs' && Math.abs(x.throttle - 0.5) < 1e-6, 'left stick half up -> throttle +0.5');
    await waitStatus((s) => Math.abs(s.control.axes.throttle - 0.5) < 1e-6, 'backend throttle +0.5');
    await waitText('now 75%', 'gauge 75%');
    check('left stick half up -> throttle +0.5 (progressive, byte ~192)', true);
    await setPad({ axes: [0, 0.31, 0, 0] }); // quarter down after 0.08 deadzone
    await waitAxes((x) => x.mode === 'abs' && Math.abs(x.throttle + 0.25) < 1e-6, 'left stick quarter down -> throttle -0.25');
    await waitStatus((s) => Math.abs(s.control.axes.throttle + 0.25) < 1e-6, 'backend throttle -0.25');
    check('left stick quarter down -> throttle -0.25 (progressive)', true);
    await setPad({ axes: [0, 0, 0, 0] });
    await waitAxes((x) => x.mode === 'abs' && x.throttle === 0, 'stick centred -> throttle 0');
    await waitStatus((s) => s.control.axes.throttle === 0, 'backend throttle 0');
    await pressR2L2();
    f = await lastAxes();
    check('R2/L2 no longer affect throttle', f.throttle === 0, JSON.stringify(f));
    await resetPad();
    await sleep(80);

    /* 4. Both sticks' axes together */
    await setPad({ axes: [-0.54, -0.54, 0.54, -0.54] });
    let sf = await waitAxes(
      (x) =>
        x.mode === 'abs' &&
        Math.abs(x.yaw + 0.5) < 1e-6 &&
        Math.abs(x.roll - 0.5) < 1e-6 &&
        Math.abs(x.pitch - 0.5) < 1e-6 &&
        Math.abs(x.throttle - 0.5) < 1e-6,
      'PS4 sticks frame',
    );
    check(
      'left X -> yaw -0.5, left Y up -> throttle +0.5, right X -> roll +0.5, right Y up -> pitch +0.5',
      !!sf,
      JSON.stringify(sf),
    );
    st = await waitStatus(
      (s) =>
        Math.abs(s.control.axes.yaw + 0.5) < 1e-6 &&
        Math.abs(s.control.axes.roll - 0.5) < 1e-6 &&
        Math.abs(s.control.axes.pitch - 0.5) < 1e-6 &&
        Math.abs(s.control.axes.throttle - 0.5) < 1e-6,
      'backend stick axes',
    );
    const rawNow = st.control.axes;
    check(
      '/status reflects the PS4 stick axes (both sticks, all 4 axes)',
      rawNow.yaw === -0.5 && rawNow.roll === 0.5 && rawNow.pitch === 0.5 && rawNow.throttle === 0.5,
    );
    await resetPad();
    await waitAxes((x) => x.mode === 'abs' && x.yaw === 0 && x.roll === 0 && x.pitch === 0 && x.throttle === 0, 'neutral after sticks');

    /* 5. Button commands (edge-triggered, mapped like TFSM00) */
    for (const [name, btn, cmd, toast] of [
      ['Triangle -> takeoff', 3, 'takeoff', 'Takeoff sent — throttle neutral (hover while the left stick is centred)'],
      ['Square -> land', 2, 'land', 'Landing requested — throttle neutral'],
      ['Circle -> estop', 1, 'estop', 'E-STOP sent — motors cut'],
      ['L1 -> calibrate', 4, 'calibrate', 'Gyro calibration sent — keep the drone level'],
    ]) {
      const c0 = await countSent(cmd);
      await press(btn, 1);
      await waitFor(async () => ((await countSent(cmd)) === c0 + 1 ? true : null), `${cmd} WS command`);
      await waitText(toast, `toast for ${cmd}`);
      check(`${name} sends "${cmd}" + toast`, true);
      // Hold: no repeat.
      await sleep(350);
      check(`${cmd} does not repeat while button held`, (await countSent(cmd)) === c0 + 1);
      await release(btn);
      await sleep(80);
    }
    // R1 toggles headless and uses the fresh state (not a stale closure).
    const h0 = await countSent('toggle_headless');
    await press(5, 1);
    await waitFor(async () => ((await countSent('toggle_headless')) === h0 + 1 ? true : null), 'headless ON');
    await waitText('Headless mode ON', 'headless ON toast');
    await release(5);
    await sleep(120);
    await press(5, 1);
    await waitFor(async () => ((await countSent('toggle_headless')) === h0 + 2 ? true : null), 'headless OFF');
    await waitText('Headless mode OFF', 'headless OFF toast');
    check('R1 toggles headless ON then OFF with fresh state', true);
    await release(5);
    // Unmapped buttons do nothing.
    await sleep(80);
    const nonAxes0 = await page.evaluate(() => window.__wsSent.filter((m) => m.type !== 'axes').length);
    await press(0, 1); // cross
    await press(9, 1); // options (camera mode in TFSM00)
    await press(16, 1); // PS
    await sleep(250);
    const nonAxes1 = await page.evaluate(() => window.__wsSent.filter((m) => m.type !== 'axes').length);
    check('cross / options / PS send no commands', nonAxes0 === nonAxes1, `${nonAxes0} -> ${nonAxes1}`);
    await resetPad();
    await sleep(80);

    /* 6. Controller disconnect (>0.5 s grace) -> neutral + fallback to Keyboard */
    await page.evaluate(() => {
      window.__padPresent = false;
    });
    await waitText('Controller disconnected — switched to Keyboard (throttle reset)', 'disconnect toast', 2500);
    await waitAxes((x) => x.mode === 'latched', 'latched frame after disconnect fallback', 2000);
    f = await lastAxes();
    check(
      'controller disconnect switches to Keyboard (latched, all axes 0)',
      f.mode === 'latched' && f.throttle === 0 && f.yaw === 0 && f.pitch === 0 && f.roll === 0,
      JSON.stringify(f),
    );
    await waitStatus((s) => s.control.strategy === 'LatchedThrottleStrategy', 'LatchedThrottleStrategy after fallback');
    text = await bodyText();
    check('toggle shows Keyboard mode after disconnect', /Current\s+Keyboard/.test(text.replace(/\s+/g, ' ')));
    check('gamepad button disabled after disconnect', !(await gamepadBtn.isEnabled()));

    /* 7. Reconnect pad -> toast + selectable again; then blur -> fallback */
    await page.evaluate(() => {
      window.__padPresent = true;
      window.dispatchEvent(new Event('gamepadconnected'));
    });
    await waitFor(async () => ((await gamepadBtn.isEnabled()) ? true : null), 'gamepad button re-enabled');
    await waitText('PS4 controller connected — click Gamepad to fly with it', 'reconnect toast');
    await gamepadBtn.click();
    await waitAxes((x) => x.mode === 'abs', 'abs frame after reconnect');
    await setPad({ axes: [0, -0.54, 0, 0] });
    await waitAxes((x) => x.mode === 'abs' && x.throttle > 0.4, 'left stick half up before blur');
    await page.evaluate(() => window.dispatchEvent(new Event('blur')));
    await waitText('Window blur / tab hidden — controls reset, switched to Keyboard', 'blur toast');
    await waitAxes((x) => x.mode === 'latched' && x.throttle === 0 && x.yaw === 0 && x.roll === 0 && x.pitch === 0, 'latched zero after blur', 2000);
    await waitText('Tab hidden / window blur — controls reset (failsafe)', 'blur banner');
    check('window blur zeroes axes and switches to Keyboard (latched idle)', true);
    await page.evaluate(() => window.dispatchEvent(new Event('focus')));
    await waitFor(
      async () => {
        const t = await bodyText();
        return !t.includes('Tab hidden / window blur — controls reset (failsafe)') ? true : null;
      },
      'banner cleared on focus',
    );
    check('blur banner clears on focus', true);

    check('no uncaught page errors', pageErrors.length === 0, pageErrors.join(' | '));
  } finally {
    await browser.close();
  }

  if (consoleErrors.length) {
    console.log('console errors seen:', consoleErrors.slice(0, 5));
  }
  const failed = results.filter((r) => !r.ok);
  console.log(`\nSUMMARY: ${results.length - failed.length}/${results.length} passed`);
  if (failed.length) {
    console.log('FAILED:', failed.map((r) => `${r.name} :: ${r.detail}`).join('\n'));
    process.exit(1);
  }
})().catch((err) => {
  console.error('E2E ERROR:', err);
  process.exit(2);
});
