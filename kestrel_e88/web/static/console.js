(() => {
  "use strict";

  // Side-tucked controls drawer. The panel lives in the same DOM as the video
  // so it can stay hidden (inert) until the edge handle, a tap on the dimmed
  // backdrop, or Escape asks for it.

  function elements() {
    return {
      root: document.querySelector(".console-root"),
      panel: document.getElementById("controls-panel"),
      toggle: document.getElementById("controls-toggle"),
      backdrop: document.querySelector(".panel-backdrop"),
    };
  }

  function isOpen() {
    const { root } = elements();
    return Boolean(root && root.classList.contains("panel-open"));
  }

  function sync() {
    const { root, panel, toggle } = elements();
    if (!root || !panel || !toggle) return;
    const open = root.classList.contains("panel-open");
    panel.toggleAttribute("inert", !open);
    panel.setAttribute("aria-hidden", open ? "false" : "true");
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }

  function setOpen(open, { moveFocus = true } = {}) {
    const { root, panel, toggle } = elements();
    if (!root || !panel || !toggle) return;
    const wasOpen = root.classList.contains("panel-open");
    root.classList.toggle("panel-open", open);
    sync();
    if (open === wasOpen || !moveFocus) return;
    if (open) {
      const close = panel.querySelector("#controls-close");
      if (close) close.focus({ preventScroll: true });
    } else if (panel.contains(document.activeElement)) {
      toggle.focus({ preventScroll: true });
    }
  }

  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    if (target.closest("#controls-toggle")) {
      setOpen(!isOpen());
      return;
    }
    if (target.closest("#controls-close") || target.closest(".panel-backdrop")) {
      setOpen(false);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && isOpen()) {
      setOpen(false);
    }
  });

  // NiceGUI renders the page after this script loads, so keep the panel
  // marked inert/closed whenever the markup appears or changes.
  const observer = new MutationObserver(() => sync());
  observer.observe(document.documentElement, { childList: true, subtree: true });
  sync();
})();
