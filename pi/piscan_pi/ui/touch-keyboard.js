// Touchscreen on-screen keyboard for piScan kiosk/Pi UIs.
// Disabled on phones/tablets that already provide their own OS keyboard.
(function () {
  "use strict";
  const isHandheld =
    /iPad|iPhone|Android|Mobile/i.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const touchCapable = (navigator.maxTouchPoints || 0) > 0 || "ontouchstart" in window;
  if (!touchCapable || isHandheld) return;

  const LETTER_ROWS = [
    ["q", "w", "e", "r", "t", "y", "u", "i", "o", "p"],
    ["a", "s", "d", "f", "g", "h", "j", "k", "l"],
    [
      { key: "shift", label: "⇧", cls: "wide" },
      "z", "x", "c", "v", "b", "n", "m",
      { key: "backspace", label: "⌫", cls: "wide" },
    ],
    [
      { key: "mode", label: "123", cls: "wide" },
      { key: " ", label: "space", cls: "space" },
      { key: "hide", label: "⌨", cls: "wide" },
      { key: "enter", label: "↵", cls: "wide" },
    ],
  ];
  const SYMBOL_ROWS = [
    ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"],
    ["-", "_", ".", "/", ":", ";", "(", ")", "'", "\""],
    ["#", "$", "%", "&", "@", "?", "!", "+", "=", { key: "backspace", label: "⌫", cls: "wide" }],
    [
      { key: "mode", label: "abc", cls: "wide" },
      { key: " ", label: "space", cls: "space" },
      { key: "hide", label: "⌨", cls: "wide" },
      { key: "enter", label: "↵", cls: "wide" },
    ],
  ];

  const keyboard = document.createElement("div");
  keyboard.id = "touchKeyboard";
  keyboard.className = "touch-keyboard";
  keyboard.setAttribute("role", "group");
  keyboard.setAttribute("aria-label", "On-screen keyboard");
  try {
    keyboard.setAttribute("popover", "manual");
  } catch (_error) {
    keyboard.hidden = true;
  }
  document.body.append(keyboard);

  let activeInput = null;
  let shift = false;
  let mode = "letters";
  let visible = false;
  let lastPointerAt = 0;

  function isEditable(element) {
    if (!element || !element.matches) return false;
    if (element.disabled || element.readOnly) return false;
    if (element.tagName === "TEXTAREA") return true;
    if (element.tagName !== "INPUT") return false;
    const type = (element.getAttribute("type") || "text").toLowerCase();
    return !["checkbox", "radio", "file", "range", "button", "submit", "reset", "hidden", "color", "image"].includes(type);
  }

  function show() {
    if (visible) return;
    visible = true;
    render();
    keyboard.classList.add("tk-open");
    keyboard.hidden = false;
    if (typeof keyboard.showPopover === "function" && keyboard.hasAttribute("popover")) {
      try {
        keyboard.showPopover();
      } catch (_error) {
        /* class tk-open keeps it visible as a fixed panel */
      }
    }
    document.documentElement.classList.add("touch-keyboard-open");
  }

  function hide({ blur = true } = {}) {
    const target = activeInput;
    activeInput = null;
    visible = false;
    keyboard.classList.remove("tk-open");
    if (typeof keyboard.hidePopover === "function" && keyboard.hasAttribute("popover")) {
      try {
        keyboard.hidePopover();
      } catch (_error) {
        keyboard.hidden = true;
      }
    } else {
      keyboard.hidden = true;
    }
    document.documentElement.classList.remove("touch-keyboard-open");
    if (blur && target && document.activeElement === target) {
      try {
        target.blur();
      } catch (_error) {
        /* non-fatal */
      }
    }
  }

  function insideKeyboard(event) {
    const target = event.target;
    if (target && target.closest && target.closest("#touchKeyboard")) return true;
    const point =
      (event.touches && event.touches[0]) ||
      (event.changedTouches && event.changedTouches[0]) ||
      event;
    const x = Number(point && point.clientX);
    const y = Number(point && point.clientY);
    if (Number.isFinite(x) && Number.isFinite(y)) {
      const rect = keyboard.getBoundingClientRect();
      if (
        rect.width > 0 &&
        rect.height > 0 &&
        x >= rect.left - 2 &&
        x <= rect.right + 2 &&
        y >= rect.top - 2 &&
        y <= rect.bottom + 2
      ) {
        return true;
      }
    }
    return false;
  }

  function dismissIfOutside(event) {
    if (!visible) return;
    if (insideKeyboard(event)) return;
    if (isEditable(event.target)) return;
    hide();
  }

  function displayText(key) {
    if (mode === "letters" && key.length === 1 && shift) return key.toUpperCase();
    return key;
  }

  function insertText(text) {
    const element = activeInput;
    if (!element) return;
    element.focus({ preventScroll: true });
    const type = (element.getAttribute("type") || "text").toLowerCase();
    if (type === "number") {
      if (!/^[0-9.eE+-]+$/.test(text) && text !== " ") return;
      const next = (element.value || "") + text;
      if (element.value !== next) {
        element.value = next;
        element.dispatchEvent(new Event("input", { bubbles: true }));
      }
      return;
    }
    let start = null;
    let end = null;
    try {
      start = element.selectionStart;
      end = element.selectionEnd;
    } catch (_error) {
      start = null;
    }
    if (typeof start === "number" && typeof element.setRangeText === "function") {
      const from = typeof end === "number" ? end : start;
      element.setRangeText(text, start, from, "end");
    } else {
      element.value = (element.value || "") + text;
    }
    element.dispatchEvent(new InputEvent("input", {
      bubbles: true,
      inputType: "insertText",
      data: text,
    }));
  }

  function backspace() {
    const element = activeInput;
    if (!element) return;
    element.focus({ preventScroll: true });
    const type = (element.getAttribute("type") || "text").toLowerCase();
    try {
      if (type === "number" || typeof element.selectionStart !== "number") {
        element.value = (element.value || "").slice(0, -1);
      } else if (element.selectionStart !== element.selectionEnd) {
        element.setRangeText("", element.selectionStart, element.selectionEnd, "end");
      } else if (element.selectionStart > 0) {
        element.setRangeText("", element.selectionStart - 1, element.selectionStart, "end");
      } else {
        return;
      }
    } catch (_error) {
      element.value = (element.value || "").slice(0, -1);
    }
    element.dispatchEvent(new InputEvent("input", {
      bubbles: true,
      inputType: "deleteContentBackward",
    }));
  }

  function press(key) {
    if (!activeInput) return;
    if (key === "shift") {
      shift = !shift;
      render();
      return;
    }
    if (key === "mode") {
      mode = mode === "letters" ? "symbols" : "letters";
      shift = false;
      render();
      return;
    }
    if (key === "backspace") {
      backspace();
      return;
    }
    if (key === "hide") {
      hide({ blur: true });
      return;
    }
    if (key === "enter") {
      if (activeInput.tagName === "TEXTAREA") insertText("\n");
      else hide({ blur: true });
      return;
    }
    const text = mode === "letters" && key.length === 1 && shift ? key.toUpperCase() : key;
    insertText(text);
    if (mode === "letters" && shift) {
      shift = false;
      render();
    }
  }

  function makeKey(spec) {
    const key = typeof spec === "string" ? spec : spec.key;
    const label = typeof spec === "string" ? spec : spec.label;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "tk-key" + (spec && spec.cls ? ` tk-${spec.cls}` : "");
    if (key.length === 1 && mode === "letters" && shift) {
      button.textContent = key.toUpperCase();
    } else {
      button.textContent = label;
    }
    button.dataset.key = key;
    if (key === "shift") button.classList.toggle("tk-active", shift);
    if (spec && spec.label && key.length === 1) {
      button.textContent = label;
    }
    const trigger = (event) => {
      event.preventDefault();
      event.stopPropagation();
      lastPointerAt = Date.now();
      press(key);
      window.setTimeout(() => {
        if (activeInput) {
          try {
            activeInput.focus({ preventScroll: true });
          } catch (_error) {
            /* non-fatal */
          }
        }
      }, 0);
    };
    button.addEventListener("pointerdown", trigger);
    button.addEventListener("focus", () => {
      // Touch focus must never pull focus off the input (that used to dismiss
      // the keyboard on the first key press).
      if (activeInput) {
        try {
          activeInput.focus({ preventScroll: true });
        } catch (_error) {
          /* non-fatal */
        }
      }
    });
    button.addEventListener("click", (event) => {
      if (Date.now() - lastPointerAt < 500) {
        event.preventDefault();
        return;
      }
      trigger(event);
    });
    return button;
  }

  function render() {
    keyboard.replaceChildren();
    const rows = mode === "letters" ? LETTER_ROWS : SYMBOL_ROWS;
    for (const row of rows) {
      const rowNode = document.createElement("div");
      rowNode.className = "tk-row";
      for (const spec of row) rowNode.append(makeKey(spec));
      keyboard.append(rowNode);
    }
  }

  document.addEventListener("focusin", (event) => {
    if (!isEditable(event.target)) return;
    activeInput = event.target;
    show();
    const element = event.target;
    window.setTimeout(() => {
      try {
        element.scrollIntoView({ block: "center", inline: "nearest", behavior: "smooth" });
      } catch (_error) {
        /* non-fatal */
      }
    }, 120);
  });

  document.addEventListener("pointerdown", dismissIfOutside, true);
  document.addEventListener("touchstart", dismissIfOutside, { capture: true, passive: true });
  document.addEventListener("mousedown", dismissIfOutside, true);

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && visible) hide();
  });
  window.addEventListener("blur", () => {
    if (visible) hide();
  });

  keyboard.addEventListener("contextmenu", (event) => event.preventDefault());
})();
