/* Verify the frontend polish: themed Quasar controls, collapsible sections,
 * semantic status pills, on-stage chips, touch pads, drawer focus/inert and
 * (optionally) the /ws/ui offline warning. Runs against the isolated server. */
const { chromium } = require("playwright-core");
const CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const URL = (process.env.KESTREL_URL || "http://localhost:8001").replace(/\/$/, "") + "/";
const API_BASE = process.env.KESTREL_API || "http://127.0.0.1:8001";

const results = [];
function check(name, cond, detail = "") {
  results.push({ name, ok: !!cond });
  console.log(`${cond ? "PASS" : "FAIL"}  ${name}${detail ? " :: " + detail : ""}`);
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true });

  // ---------------------------------------------------------- desktop 1920
  {
    const context = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto(URL, { waitUntil: "domcontentloaded" });
    await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForSelector(".media-column.video-live", { timeout: 10000 }).catch(() => {});
    await page.waitForTimeout(700);

    // Status pills: mode pill carries mode/profile only; safety pill carries state.
    const pills = await page.evaluate(() => ({
      mode: document.querySelector(".mode-pill")?.textContent,
      safety: document.querySelector(".safety-pill")?.textContent,
      safetyClasses: document.querySelector(".safety-pill")?.className,
      recVisible: getComputedStyle(document.querySelector(".rec-pill")).display,
      inputOfflineVisible: getComputedStyle(document.querySelector(".input-pill")).display,
      scrim: getComputedStyle(document.querySelector(".media-column"), "::after").backgroundImage,
    }));
    check("mode pill omits duplicate armed state", !/ARMED|DISARMED/.test(pills.mode || ""), pills.mode);
    check("safety pill states DISARMED", pills.safety === "DISARMED", pills.safety);
    check("disarmed safety pill is not armed-styled", !/is-armed/.test(pills.safetyClasses || ""), pills.safetyClasses);
    check("REC chip hidden when idle", pills.recVisible === "none", pills.recVisible);
    check("input offline chip hidden when online", pills.inputOfflineVisible === "none", pills.inputOfflineVisible);
    check("video scrim present", /linear-gradient/.test(pills.scrim || ""));

    // Glassmorphism surfaces + redesigned axis dock.
    const glass = await page.evaluate(() => {
      const bf = (sel) => {
        const el = document.querySelector(sel);
        return el ? getComputedStyle(el).backdropFilter : null;
      };
      const boxes = [...document.querySelectorAll(".axis-box")];
      return {
        pillBlur: bf(".status-pill"),
        dockBlur: bf(".axis-pair"),
        handleBlur: bf(".controls-handle"),
        chevrons: document.querySelectorAll(".axis-chevron").length,
        rings: document.querySelectorAll(".axis-ring").length,
        kinds: boxes.map((b) => b.className),
        moveHue: boxes[0] ? getComputedStyle(boxes[0]).getPropertyValue("--axis-rgb").trim() : "",
        turnHue: boxes[1] ? getComputedStyle(boxes[1]).getPropertyValue("--axis-rgb").trim() : "",
      };
    });
    check("status pills use backdrop-filter glass", /blur/.test(glass.pillBlur || ""), glass.pillBlur);
    check("axis dock + handle use backdrop-filter glass",
      /blur/.test(glass.dockBlur || "") && /blur/.test(glass.handleBlur || ""),
      JSON.stringify({ dock: glass.dockBlur, handle: glass.handleBlur }));
    check("axis pads render reticle, chevrons and dual accents",
      glass.rings === 2 && glass.chevrons === 8 &&
      glass.kinds.join().includes("axis-box--move") && glass.kinds.join().includes("axis-box--turn") &&
      glass.moveHue !== glass.turnHue,
      JSON.stringify(glass));

    // Open drawer; check closed sections + theme.
    await page.locator("#controls-toggle").click();
    await page.waitForTimeout(400);
    const drawer = await page.evaluate(() => {
      const panel = document.getElementById("controls-panel");
      const details = Array.from(document.querySelectorAll(".collapsible"));
      const selection = getComputedStyle(document.querySelector(".tuning-slider .q-slider__selection") || document.body);
      const toggleTrack = getComputedStyle(document.querySelector(".tuning-switch .q-toggle__track") || document.body);
      return {
        inert: panel.hasAttribute("inert"),
        ariaHidden: panel.getAttribute("aria-hidden"),
        detailsOpen: details.map((d) => d.open),
        detailsCount: details.length,
        detailsClosedHeight: details.reduce((sum, d) => sum + d.getBoundingClientRect().height, 0),
        panelScrollH: panel.scrollHeight,
        panelClientH: panel.clientHeight,
        bodyPrimary: getComputedStyle(document.body).getPropertyValue("--q-primary").trim(),
        selectionBg: selection.backgroundColor,
        knobFill: getComputedStyle(document.querySelector(".selection-test") || document.body).color,
        legend: document.querySelector(".shortcut-legend")?.textContent,
        toggleTrackColor: toggleTrack.backgroundColor,
      };
    });
    check("open drawer is not inert", drawer.inert === false && drawer.ariaHidden === "false");
    check("tuning + diagnostics collapsed by default", drawer.detailsCount === 2 && drawer.detailsOpen.every((o) => !o), JSON.stringify(drawer.detailsOpen));
    check("collapsed tuning + diagnostics rows stay compact", drawer.detailsClosedHeight < 120, `${Math.round(drawer.detailsClosedHeight)}px total`);
    check("Quasar primary themed emerald", drawer.bodyPrimary.toLowerCase() === "#34d399", drawer.bodyPrimary);
    check("slider selection uses emerald theme", drawer.selectionBg === "rgb(52, 211, 153)", drawer.selectionBg);
    check("shortcut legend lists default bindings", /Move WASD/.test(drawer.legend || "") && /Space E-Stop/.test(drawer.legend || ""), drawer.legend);

    // Expand Input tuning; verify content and themed uploader; screenshot.
    await page.locator(".collapsible summary").first().click();
    await page.waitForTimeout(350);
    const expanded = await page.evaluate(() => {
      const d = document.querySelector(".collapsible");
      const header = document.querySelector(".tuning-upload .q-uploader__header");
      const selection = document.querySelector(".tuning-slider .q-slider__selection");
      return {
        open: d.open,
        height: Math.round(d.getBoundingClientRect().height),
        uploaderBg: header ? getComputedStyle(header).backgroundColor : null,
        selectionBg: selection ? getComputedStyle(selection).backgroundColor : null,
        pluginButtons: Array.from(document.querySelectorAll(".plugin-grid .q-btn")).map((b) => ({
          text: b.textContent.trim(),
          transform: getComputedStyle(b).textTransform,
          overflow: b.scrollWidth - b.clientWidth,
        })),
      };
    });
    check("tuning section expands on summary click", expanded.open === true && expanded.height > 200, JSON.stringify({ open: expanded.open, h: expanded.height }));
    check("uploader header restyled (not default blue)", expanded.uploaderBg === "rgba(30, 41, 59, 0.42)", expanded.uploaderBg);
    check("plugin buttons show CamelCase without overflow", expanded.pluginButtons.every((b) => b.transform === "none" && b.overflow <= 1), JSON.stringify(expanded.pluginButtons));
    await page.evaluate(() => {
      const panel = document.getElementById("controls-panel");
      panel.scrollTop = panel.scrollHeight;
    });
    await page.waitForTimeout(250);
    await page.screenshot({ path: "polish-desk-tuning-open-end.png" });
    await page.locator(".collapsible summary").first().click();
    await page.waitForTimeout(200);

    // Cycle Arm/Disarm through API while page is open; verify pill classes.
    const armResp = await page.evaluate(async () => (await fetch("/safety/arm", { method: "POST" })).status);
    await page.waitForTimeout(500);
    const armedState = await page.evaluate(() => ({
      safety: document.querySelector(".safety-pill")?.textContent,
      safetyClasses: document.querySelector(".safety-pill")?.className,
      drawerState: document.querySelector(".safety-state")?.textContent,
      drawerClasses: document.querySelector(".safety-state")?.className,
      mode: document.querySelector(".mode-pill")?.textContent,
    }));
    check("arm API accepted", armResp === 200, String(armResp));
    check("armed safety pill gets is-armed style", armedState.safety === "ARMED" && /is-armed/.test(armedState.safetyClasses || "") && !/is-ready/.test(armedState.safetyClasses || ""), JSON.stringify(armedState));
    check("drawer safety state mirrors armed", armedState.drawerState === "Armed" && /is-armed/.test(armedState.drawerClasses || ""), JSON.stringify(armedState));
    await page.screenshot({ path: "polish-desk-armed.png" });
    await page.evaluate(async () => fetch("/safety/disarm", { method: "POST" }));
    await page.waitForTimeout(500);
    const disarmed = await page.evaluate(() => ({
      safety: document.querySelector(".safety-pill")?.textContent,
      safetyClasses: document.querySelector(".safety-pill")?.className,
    }));
    check("disarm clears is-armed and restores ready state", disarmed.safety === "DISARMED" && !/is-armed/.test(disarmed.safetyClasses || ""), JSON.stringify(disarmed));

    // Start recording via the drawer button; REC chip should appear on stage.
    await page.locator("#controls-panel button:has-text('Record')").first().click();
    await page.waitForTimeout(700);
    const rec = await page.evaluate(() => ({
      display: getComputedStyle(document.querySelector(".rec-pill")).display,
      active: document.querySelector(".rec-pill")?.classList.contains("is-active"),
      text: document.querySelector(".rec-pill")?.textContent,
      buttonText: document.querySelector(".record-btn")?.textContent?.trim(),
    }));
    check("REC chip appears while recording", rec.display !== "none" && rec.active === true, JSON.stringify(rec));
    // Close the drawer so the on-stage chip is visible over the video.
    await page.locator("#controls-close").click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: "polish-desk-recording.png" });
    // Stop recording via the record button (not E-Stop, which also contains "Stop").
    await page.locator("#controls-toggle").click();
    await page.waitForTimeout(350);
    await page.locator(".record-btn").click();
    await page.waitForTimeout(800);
    const recOff = await page.evaluate(() => ({
      display: getComputedStyle(document.querySelector(".rec-pill")).display,
    }));
    check("REC chip hides after stopping", recOff.display === "none", JSON.stringify(recOff));
    // Return input mode / profile to defaults if changed (none changed here).
    check("no page errors (desktop)", errors.length === 0, JSON.stringify(errors));
    await context.close();
  }

  // ------------------------------------------------------ phone portrait
  {
    const context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      isMobile: true,
      hasTouch: true,
      deviceScaleFactor: 2,
    });
    const page = await context.newPage();
    await page.goto(URL, { waitUntil: "domcontentloaded" });
    await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(700);
    // Simulate active REC + plugin + offline chips to check layout fit.
    const layout = await page.evaluate(() => {
      document.querySelector(".rec-pill").classList.add("is-active");
      const plugin = document.querySelector(".plugin-pill");
      plugin.textContent = "Plugin: TimedHoverPlugin";
      plugin.classList.add("is-active");
      document.documentElement.classList.add("input-offline");
      const left = document.querySelector(".status-left").getBoundingClientRect();
      const right = document.querySelector(".status-right").getBoundingClientRect();
      const pills = Array.from(document.querySelectorAll(".status-overlay .status-pill")).filter((el) => getComputedStyle(el).display !== "none").map((el) => {
        const r = el.getBoundingClientRect();
        return { cls: el.className, x: Math.round(r.x), y: Math.round(r.y), r: Math.round(r.right), b: Math.round(r.bottom) };
      });
      const inputPill = document.querySelector(".input-pill");
      return {
        leftRight: Math.round(left.right),
        rightLeft: Math.round(right.left),
        leftBottom: Math.round(left.bottom),
        rightBottom: Math.round(right.bottom),
        pills,
        offscreen: pills.filter((p) => p.r > innerWidth - 2 || p.x < 2).map((p) => p.cls),
        pillCollisions: pills.filter((a, i) => pills.some((b, j) => j > i && a.x < b.r && b.x < a.r && a.y < b.b && b.y < a.b)).map((p) => p.cls),
        inputVisible: getComputedStyle(inputPill).display !== "none",
        docW: document.documentElement.scrollWidth,
        vw: innerWidth,
      };
    });
    check("offline chip shows when html.input-offline", layout.inputVisible === true);
    check("phone portrait: all chips stay on-screen with no collisions", layout.offscreen.length === 0 && layout.pillCollisions.length === 0 && layout.docW === layout.vw, JSON.stringify(layout));
    await page.screenshot({ path: "polish-phone-port-all-chips.png" });
    await context.close();
  }

  // ------------------------------------------------------ phone landscape: touch
  {
    const context = await browser.newContext({
      viewport: { width: 844, height: 390 },
      isMobile: true,
      hasTouch: true,
      deviceScaleFactor: 2,
    });
    const page = await context.newPage();
    await page.goto(URL, { waitUntil: "domcontentloaded" });
    await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(700);
    // Ensure touch mode via the API-equivalent UI toggle.
    await page.locator("#controls-toggle").click();
    await page.waitForTimeout(400);
    const touchBtn = page.locator("#controls-panel button:has-text('Touch')").first();
    if ((await touchBtn.getAttribute("aria-pressed")) !== "true") {
      await touchBtn.click();
      await page.waitForTimeout(500);
    }
    await page.locator("#controls-close").click();
    await page.waitForTimeout(350);
    const before = await page.evaluate(() => {
      const knob = document.querySelector("#touch-left .touch-knob");
      return { transform: knob.style.transform, caption: document.querySelector("#touch-left .touch-caption").textContent };
    });
    const box = await page.locator("#touch-left").boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.88, box.y + box.height * 0.18, { steps: 5 });
    await page.waitForTimeout(250);
    const dragged = await page.evaluate(() => {
      const pad = document.querySelector("#touch-left");
      const knob = pad.querySelector(".touch-knob");
      const kr = knob.getBoundingClientRect();
      const pr = pad.getBoundingClientRect();
      return {
        transform: knob.style.transform,
        active: pad.classList.contains("active"),
        insidePad: kr.left >= pr.left - 1 && kr.right <= pr.right + 1 && kr.top >= pr.top - 1 && kr.bottom <= pr.bottom + 1,
        knobCenterX: (kr.left + kr.right) / 2,
        padCenterX: (pr.left + pr.right) / 2,
        knobCenterY: (kr.top + kr.bottom) / 2,
        padCenterY: (pr.top + pr.bottom) / 2,
      };
    });
    await page.screenshot({ path: "polish-touch-drag.png" });
    await page.mouse.up();
    await page.waitForTimeout(250);
    const released = await page.evaluate(() => {
      const pad = document.querySelector("#touch-left");
      return { active: pad.classList.contains("active"), transform: pad.querySelector(".touch-knob").style.transform };
    });
    check("touch pad knob moves up-right on drag", dragged.active && dragged.knobCenterX > dragged.padCenterX + 10 && dragged.knobCenterY < dragged.padCenterY - 10, JSON.stringify(dragged));
    check("touch knob stays inside the pad", dragged.insidePad === true, JSON.stringify(dragged));
    check("touch knob recentres on release", released.active === false && released.transform === "translate(-50%, -50%)", JSON.stringify(released));
    // Return input mode to keyboard.
    await page.locator("#controls-toggle").click();
    await page.waitForTimeout(350);
    await page.locator("#controls-panel button:has-text('Keyboard')").first().click();
    await page.waitForTimeout(400);
    await page.locator("#controls-close").click();
    await context.close();
  }

  // ---------------------------------------------- input socket offline warning
  {
    const context = await browser.newContext({ viewport: { width: 1280, height: 720 } });
    const page = await context.newPage();
    // Track WebSocket instances so the test can force the /ws/ui close path.
    await page.addInitScript(() => {
      const Native = window.WebSocket;
      window.__e88Sockets = [];
      function Wrapped(...args) {
        const ws = new Native(...args);
        window.__e88Sockets.push(ws);
        return ws;
      }
      Wrapped.prototype = Native.prototype;
      Wrapped.CONNECTING = Native.CONNECTING;
      Wrapped.OPEN = Native.OPEN;
      Wrapped.CLOSING = Native.CLOSING;
      Wrapped.CLOSED = Native.CLOSED;
      window.WebSocket = Wrapped;
    });
    await page.goto(URL, { waitUntil: "domcontentloaded" });
    await page.getByText("Kestrel E88", { exact: true }).first().waitFor({ timeout: 20000 });
    await page.waitForTimeout(900);
    const initial = await page.evaluate(() => ({
      sockets: window.__e88Sockets.length,
      htmlClass: document.documentElement.classList.contains("input-offline"),
    }));
    await page.evaluate(() => {
      for (const ws of window.__e88Sockets) ws.close();
    });
    await page.waitForTimeout(150);
    const offline = await page.evaluate(() => ({
      htmlClass: document.documentElement.classList.contains("input-offline"),
      pillDisplay: getComputedStyle(document.querySelector(".input-pill")).display,
      pillText: document.querySelector(".input-pill")?.textContent,
      sockets: window.__e88Sockets.length,
    }));
    check("closed /ws/ui adds html.input-offline and shows warning", offline.htmlClass === true && offline.pillDisplay !== "none" && /Input offline/.test(offline.pillText || ""), JSON.stringify({ initial, offline }));
    await page.screenshot({ path: "polish-input-offline.png" });
    // Wait for the reconnect backoff (500 ms) and handshake.
    await page.waitForTimeout(1500);
    const back = await page.evaluate(() => ({
      htmlClass: document.documentElement.classList.contains("input-offline"),
      pillDisplay: getComputedStyle(document.querySelector(".input-pill")).display,
      sockets: window.__e88Sockets.length,
      openSockets: window.__e88Sockets.filter((ws) => ws.readyState === 1).length,
    }));
    check("input warning clears after reconnect", back.htmlClass === false && back.pillDisplay === "none" && back.openSockets >= 1, JSON.stringify(back));
    await context.close();
  }

  await browser.close();
  const failed = results.filter((r) => !r.ok);
  console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
  if (failed.length) process.exitCode = 1;
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
