// HanaMedia Automation Assistant — Content Script (Muse AI & Google Flow only)
// Zero cookie/storage access, zero eval(), structured DOM inspection only.

(function () {
  "use strict";

  function isVisible(el) {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 && getComputedStyle(el).visibility !== "hidden";
  }

  function inspectDom() {
    const controls = [...document.querySelectorAll("button,textarea,input,select,[role='textbox'],[role='button']")]
      .filter(isVisible)
      .slice(0, 80)
      .map((el) => ({
        tag: el.tagName.toLowerCase(),
        role: el.getAttribute("role") || "",
        aria_label: el.getAttribute("aria-label") || "",
        placeholder: el.getAttribute("placeholder") || "",
        testid: el.getAttribute("data-testid") || "",
        text: (el.innerText || "").replace(/\s+/g, " ").trim().slice(0, 60)
      }));
    return { ok: true, host: location.hostname, controls };
  }

  function discoverModels() {
    const options = [...document.querySelectorAll("[role='option'],[role='menuitem'],[data-model-id],select option")]
      .filter(isVisible)
      .map((el) => (el.getAttribute("data-model-id") || el.innerText || el.value || "").trim())
      .filter(Boolean);
    return { ok: true, host: location.hostname, models: [...new Set(options)].slice(0, 30) };
  }

  function fillPrompt(text) {
    const target =
      document.querySelector("flow-prompt-box [role='textbox'][contenteditable='true']") ||
      document.querySelector(".ProseMirror[contenteditable='true']") ||
      document.querySelector("textarea") ||
      document.querySelector("[role='textbox'][contenteditable='true']");
    if (!target || !isVisible(target)) {
      return { ok: false, error: "prompt_box_not_found" };
    }
    target.focus();
    if (target.getAttribute("contenteditable") === "true") {
      target.textContent = String(text || "");
    } else {
      target.value = String(text || "");
    }
    target.dispatchEvent(new Event("input", { bubbles: true }));
    target.dispatchEvent(new Event("change", { bubbles: true }));
    return { ok: true };
  }

  function clickSelector(selector) {
    if (!selector || typeof selector !== "string") {
      return { ok: false, error: "invalid_selector" };
    }
    const el = document.querySelector(selector);
    if (!el || !isVisible(el)) {
      return { ok: false, error: "element_not_visible" };
    }
    el.scrollIntoView({ block: "center" });
    el.click();
    return { ok: true };
  }

  function checkStatus() {
    const videos = [...document.querySelectorAll("video[src]")].map((v) => v.src).filter(Boolean);
    const busy = Boolean(
      document.querySelector("[aria-busy='true'],[role='progressbar'],button[aria-label='Stop'],button[aria-label='Dừng']")
    );
    return { ok: true, busy, video_count: videos.length };
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    const action = msg && msg.action;
    const payload = (msg && msg.payload) || {};
    if (action === "inspect_dom") sendResponse(inspectDom());
    else if (action === "discover_models") sendResponse(discoverModels());
    else if (action === "fill_prompt") sendResponse(fillPrompt(payload.prompt || ""));
    else if (action === "click_selector") sendResponse(clickSelector(payload.selector || ""));
    else if (action === "check_status") sendResponse(checkStatus());
    else sendResponse({ ok: false, error: "unsupported_content_action" });
    return false;
  });
})();
