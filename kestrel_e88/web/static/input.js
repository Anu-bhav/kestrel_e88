(() => {
  "use strict";

  const DEFAULT_BINDINGS = {
    pitch_up: ["w", "ArrowUp"],
    pitch_down: ["s", "ArrowDown"],
    roll_left: ["a", "ArrowLeft"],
    roll_right: ["d", "ArrowRight"],
    yaw_left: ["q"],
    yaw_right: ["e"],
    throttle_up: ["r"],
    throttle_down: ["f"],
  };

  const ALLOWED_COMMANDS = new Set([
    "takeoff",
    "land",
    "estop",
    "emergency_stop",
    "calibrate",
    "toggle_headless",
  ]);

  const clientId =
    (typeof window.e88ClientId === "string" && window.e88ClientId) ||
    (typeof crypto !== "undefined" && crypto.randomUUID
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 16)
      : `ui${Date.now().toString(36)}${Math.floor(Math.random() * 1e6).toString(36)}`);

  const state = {
    keys: new Set(),
    hidden: document.hidden,
    gamepads: [],
    touch: {
      active: false,
      left_x: 0,
      left_y: 0,
      right_x: 0,
      right_y: 0,
    },
    commands: [],
    seq: 0,
    touchPointers: {},
    ws: null,
    reconnectDelay: 500,
    reconnectTimer: null,
    sendTimer: null,
  };

  function clamp(value) {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) return 0;
    return Math.max(-1, Math.min(1, numeric));
  }

  function isTypingTarget(target) {
    if (!target) return false;
    const tag = target.tagName;
    return (
      tag === "INPUT" ||
      tag === "TEXTAREA" ||
      tag === "SELECT" ||
      target.isContentEditable
    );
  }

  function normalizeKey(key) {
    return key.length === 1 ? key.toLowerCase() : key;
  }

  function bindings() {
    const configured = window.e88InputConfig && window.e88InputConfig.key_bindings;
    return configured && typeof configured === "object" ? configured : DEFAULT_BINDINGS;
  }

  function mappedKeys() {
    const result = new Set();
    const config = bindings();
    for (const keys of Object.values(config)) {
      if (!Array.isArray(keys)) continue;
      for (const key of keys) {
        if (typeof key === "string" && key.length > 0) {
          result.add(normalizeKey(key));
        }
      }
    }
    return result;
  }

  function queueCommand(command) {
    if (!ALLOWED_COMMANDS.has(command)) return;
    if (state.commands.length >= 8) state.commands.shift();
    state.commands.push(command);
  }

  window.e88QueueCommand = queueCommand;

  window.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    if (isTypingTarget(event.target)) return;
    if (event.code === "Space" || event.key === " ") {
      event.preventDefault();
      if (!event.repeat) queueCommand("estop");
      return;
    }
    const key = normalizeKey(event.key);
    if (!mappedKeys().has(key)) return;
    event.preventDefault();
    state.keys.add(key);
  });

  window.addEventListener("keyup", (event) => {
    const key = normalizeKey(event.key);
    state.keys.delete(key);
  });

  function resetTouch() {
    state.touchPointers = {};
    state.touch = {
      active: false,
      left_x: 0,
      left_y: 0,
      right_x: 0,
      right_y: 0,
    };
    for (const pad of document.querySelectorAll(".touch-pad")) {
      pad.classList.remove("active");
      const knob = pad.querySelector(".touch-knob");
      if (knob) knob.style.transform = "translate(-50%, -50%)";
    }
  }

  function resetInputs() {
    state.keys.clear();
    resetTouch();
  }

  window.addEventListener("blur", () => {
    resetInputs();
    state.hidden = true;
  });

  window.addEventListener("focus", () => {
    state.hidden = document.hidden;
  });

  document.addEventListener("visibilitychange", () => {
    state.hidden = document.hidden;
    if (document.hidden) resetInputs();
  });

  // ----------------------------------------------------------- touch pads --
  const padIds = { left: "touch-left", right: "touch-right" };

  function updateTouchFromPointer(pad, event) {
    const rect = pad.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const x = clamp(((event.clientX - rect.left) / rect.width) * 2 - 1);
    const y = clamp(-(((event.clientY - rect.top) / rect.height) * 2 - 1));
    const side = pad.dataset.pad;
    if (side === "left") {
      state.touch.left_x = x;
      state.touch.left_y = y;
    } else {
      state.touch.right_x = x;
      state.touch.right_y = y;
    }
    const knob = pad.querySelector(".touch-knob");
    if (knob) {
      knob.style.transform = `translate(calc(-50% + ${x * 62}%), calc(-50% - ${y * 62}%))`;
    }
    state.touch.active = Boolean(
      Object.keys(state.touchPointers).length > 0 || state.touch.left_x || state.touch.right_x
    );
  }

  function sideForPointer(pointerId) {
    for (const side of Object.keys(state.touchPointers)) {
      if (state.touchPointers[side] === pointerId) return side;
    }
    return null;
  }

  function releaseTouchPointer(side, pointerId, pad) {
    if (state.touchPointers[side] !== pointerId) return;
    delete state.touchPointers[side];
    if (side === "left") {
      state.touch.left_x = 0;
      state.touch.left_y = 0;
    } else {
      state.touch.right_x = 0;
      state.touch.right_y = 0;
    }
    if (pad) {
      pad.classList.remove("active");
      const knob = pad.querySelector(".touch-knob");
      if (knob) knob.style.transform = "translate(-50%, -50%)";
    }
    state.touch.active = Object.keys(state.touchPointers).length > 0;
  }

  // NiceGUI mounts the console markup after this script runs, so touch input
  // is delegated from the document instead of bound eagerly to missing nodes.
  document.addEventListener("pointerdown", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const pad = target ? target.closest(".touch-pad") : null;
    if (!pad) return;
    const side = pad.dataset.pad;
    if (!side || !(side in padIds)) return;
    event.preventDefault();
    state.touchPointers[side] = event.pointerId;
    pad.classList.add("active");
    try {
      pad.setPointerCapture(event.pointerId);
    } catch (_err) {
      /* pointer capture is best-effort */
    }
    updateTouchFromPointer(pad, event);
  });

  document.addEventListener("pointermove", (event) => {
    const side = sideForPointer(event.pointerId);
    if (!side) return;
    const pad = document.getElementById(padIds[side]);
    if (!pad) return;
    event.preventDefault();
    updateTouchFromPointer(pad, event);
  });

  function endTouchPointer(event) {
    const side = sideForPointer(event.pointerId);
    if (!side) return;
    releaseTouchPointer(side, event.pointerId, document.getElementById(padIds[side]));
  }

  document.addEventListener("pointerup", endTouchPointer);
  document.addEventListener("pointercancel", endTouchPointer);
  document.addEventListener("lostpointercapture", endTouchPointer);

  // ------------------------------------------------------------- gamepads --
  function readGamepads() {
    if (typeof navigator.getGamepads !== "function") return [];
    return Array.from(navigator.getGamepads()).filter(Boolean);
  }

  function serializeGamepads() {
    state.gamepads = readGamepads();
    return state.gamepads.slice(0, 4).map((pad) => ({
      id: pad.id || null,
      connected: Boolean(pad.connected),
      mapping: pad.mapping || null,
      axes: Array.from(pad.axes ?? [])
        .slice(0, 16)
        .map((value) => clamp(value)),
      buttons: Array.from(pad.buttons ?? [])
        .slice(0, 32)
        .map((button) => ({
          pressed: Boolean(button?.pressed),
          value: Number.isFinite(Number(button?.value)) ? clamp(button.value) : 0,
        })),
    }));
  }

  window.addEventListener("gamepadconnected", () => {
    state.gamepads = readGamepads();
  });
  window.addEventListener("gamepaddisconnected", () => {
    state.gamepads = readGamepads();
  });
  state.gamepads = readGamepads();

  function buildSnapshot() {
    return {
      client_id: clientId,
      hidden: state.hidden,
      keys: Array.from(state.keys).slice(0, 20),
      gamepads: serializeGamepads(),
      touch: {
        active: Boolean(state.touch.active),
        left_x: clamp(state.touch.left_x),
        left_y: clamp(state.touch.left_y),
        right_x: clamp(state.touch.right_x),
        right_y: clamp(state.touch.right_y),
      },
      commands: state.commands.slice(0, 8),
      seq: state.seq++,
      ts: performance.now() / 1000,
    };
  }

  window.e88Snapshot = () => {
    const snapshot = buildSnapshot();
    snapshot.commands = [];
    return snapshot;
  };

  // ------------------------------------------------------------ websocket --
  function wsUrl() {
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    return `${scheme}://${window.location.host}/ws/ui`;
  }

  function fetchInputConfig() {
    if (typeof fetch !== "function") return;
    fetch("/input/config", { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : null))
      .then((config) => {
        if (config && typeof config === "object") {
          window.e88InputConfig = config;
        }
      })
      .catch(() => {});
  }

  function sendSnapshot() {
    const ws = state.ws;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const snapshot = buildSnapshot();
    const sentCommands = snapshot.commands.length;
    try {
      ws.send(JSON.stringify(snapshot));
    } catch (_err) {
      return;
    }
    if (sentCommands > 0) {
      state.commands.splice(0, sentCommands);
    }
  }

  function scheduleSend() {
    if (state.sendTimer !== null) return;
    const tick = () => {
      state.sendTimer = null;
      sendSnapshot();
      const gamepadsActive = state.gamepads.some((pad) => pad && pad.connected);
      const active =
        state.keys.size > 0 ||
        state.touch.active ||
        state.commands.length > 0 ||
        gamepadsActive;
      state.sendTimer = window.setTimeout(tick, active ? 33 : 100);
    };
    state.sendTimer = window.setTimeout(tick, 0);
  }

  function setInputLinkOffline(offline) {
    document.documentElement.classList.toggle("input-offline", offline);
  }

  function connect() {
    if (
      state.ws &&
      (state.ws.readyState === WebSocket.OPEN ||
        state.ws.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }
    let ws;
    try {
      ws = new WebSocket(wsUrl());
    } catch (_err) {
      setInputLinkOffline(true);
      scheduleReconnect();
      return;
    }
    state.ws = ws;
    ws.addEventListener("open", () => {
      state.reconnectDelay = 500;
      setInputLinkOffline(false);
      fetchInputConfig();
      sendSnapshot();
    });
    ws.addEventListener("close", () => {
      if (state.ws === ws) state.ws = null;
      // Drop stale stick/command intent; a reconnect must start from neutral.
      resetInputs();
      state.commands.length = 0;
      setInputLinkOffline(true);
      scheduleReconnect();
    });
    ws.addEventListener("error", () => {
      try {
        ws.close();
      } catch (_err) {
        /* already closed */
      }
    });
  }

  function scheduleReconnect() {
    if (state.reconnectTimer !== null) return;
    const delay = state.reconnectDelay;
    state.reconnectDelay = Math.min(5000, state.reconnectDelay * 2);
    state.reconnectTimer = window.setTimeout(() => {
      state.reconnectTimer = null;
      connect();
    }, delay);
  }

  connect();
  scheduleSend();
})();
