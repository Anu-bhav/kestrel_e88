(() => {
  "use strict";

  const state = {
    keys: new Set(),
    hidden: document.hidden,
    gamepads: [],
  };

  const mappedKeys = new Set([
    "w", "a", "s", "d", "q", "e", "r", "f",
    "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
  ]);

  function isTypingTarget(target) {
    if (!target) return false;
    const tag = target.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
  }

  function normalizeKey(key) {
    return key.length === 1 ? key.toLowerCase() : key;
  }

  window.addEventListener("keydown", (event) => {
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    if (isTypingTarget(event.target)) return;
    const key = normalizeKey(event.key);
    if (!mappedKeys.has(key)) return;
    event.preventDefault();
    state.keys.add(key);
  });

  window.addEventListener("keyup", (event) => {
    const key = normalizeKey(event.key);
    if (!mappedKeys.has(key)) return;
    state.keys.delete(key);
  });

  window.addEventListener("blur", () => {
    state.keys.clear();
    state.hidden = true;
  });

  window.addEventListener("focus", () => {
    state.hidden = document.hidden;
  });

  document.addEventListener("visibilitychange", () => {
    state.hidden = document.hidden;
    if (document.hidden) state.keys.clear();
  });

  function readGamepads() {
    if (typeof navigator.getGamepads !== "function") return [];
    return Array.from(navigator.getGamepads()).filter(Boolean);
  }

  window.addEventListener("gamepadconnected", () => {
    state.gamepads = readGamepads();
  });
  window.addEventListener("gamepaddisconnected", () => {
    state.gamepads = readGamepads();
  });
  state.gamepads = readGamepads();

  window.e88Snapshot = () => {
    // Browsers only refresh axes/buttons when getGamepads() is called, so
    // re-read every snapshot instead of relying on connect events alone.
    state.gamepads = readGamepads();
    return {
      hidden: state.hidden,
      keys: Array.from(state.keys),
      gamepads: state.gamepads.map((pad) => ({
        id: pad.id,
        connected: pad.connected,
        mapping: pad.mapping,
        axes: Array.from(pad.axes ?? []),
        buttons: Array.from(pad.buttons ?? []).map((button) => ({
          pressed: Boolean(button?.pressed),
          value: Number(button?.value ?? 0),
        })),
      })),
    };
  };
})();
