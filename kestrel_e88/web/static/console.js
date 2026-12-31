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
    if (!root || !panel || !toggle) return false;
    const open = root.classList.contains("panel-open");
    const inert = !open;
    if (panel.hasAttribute("inert") !== inert) panel.toggleAttribute("inert", inert);
    const hidden = open ? "false" : "true";
    if (panel.getAttribute("aria-hidden") !== hidden) {
      panel.setAttribute("aria-hidden", hidden);
    }
    const expanded = open ? "true" : "false";
    if (toggle.getAttribute("aria-expanded") !== expanded) {
      toggle.setAttribute("aria-expanded", expanded);
    }
    return true;
  }

  function setOpen(open, { moveFocus = true } = {}) {
    const { root, panel, toggle } = elements();
    if (!root || !panel || !toggle) return;
    const wasOpen = root.classList.contains("panel-open");
    root.classList.toggle("panel-open", open);
    sync();
    if (open === wasOpen || !moveFocus) return;
    if (open) {
      panel.scrollTop = 0;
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

  // NiceGUI renders the page after this script loads. Watch only until the
  // drawer markup exists, then disconnect so status updates don't trigger
  // sync() on every DOM mutation.
  if (!sync()) {
    const observer = new MutationObserver(() => {
      if (sync()) observer.disconnect();
    });
    observer.observe(document.documentElement, { childList: true, subtree: true });
  }
})();
