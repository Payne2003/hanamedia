// HanaMedia Automation Assistant — Background Service Worker (Manifest V3)
// Protocol v2.0 over Chrome Native Messaging. Strictly allowlisted actions & origins.

const NATIVE_HOST_NAME = "com.hanamedia.automation_host";
const ALLOWED_HOSTS = new Set(["www.muse.ai", "muse.ai", "flow.google.com"]);
const ALLOWED_ACTIONS = new Set([
  "ping",
  "inspect_dom",
  "discover_models",
  "fill_prompt",
  "click_selector",
  "check_status",
  "trigger_download"
]);

let nativePort = null;

function isAllowedUrl(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "https:" && ALLOWED_HOSTS.has(parsed.hostname.toLowerCase());
  } catch (_) {
    return false;
  }
}

function sendNative(payload) {
  if (!nativePort) return;
  nativePort.postMessage({
    protocol: "hanamedia.ext.v2",
    timestamp: Date.now(),
    ...payload
  });
}

function setBadge(connected) {
  try {
    if (!chrome.action) return;
    chrome.action.setBadgeText({ text: connected ? "ON" : "" });
    if (connected) {
      chrome.action.setBadgeBackgroundColor({ color: "#16A34A" });
    }
  } catch (_) {}
}

function connectNativeHost() {
  if (nativePort) return;
  try {
    nativePort = chrome.runtime.connectNative(NATIVE_HOST_NAME);
    setBadge(true);
  } catch (_) {
    nativePort = null;
    setBadge(false);
    return;
  }

  nativePort.onMessage.addListener(async (msg) => {
    const reqId = String(msg && msg.request_id ? msg.request_id : "");
    const action = String(msg && msg.type ? msg.type : "");
    if (!ALLOWED_ACTIONS.has(action)) {
      sendNative({ request_id: reqId, ok: false, error: "disallowed_action" });
      return;
    }
    if (action === "ping") {
      sendNative({ request_id: reqId, ok: true, type: "pong", version: "2.0.0" });
      return;
    }
    if (action === "trigger_download" && msg.url && isAllowedUrl(msg.url)) {
      chrome.downloads.download({ url: msg.url, conflictAction: "uniquify" }, (downloadId) => {
        sendNative({
          request_id: reqId,
          ok: Boolean(downloadId),
          download_id: downloadId || 0,
          error: chrome.runtime.lastError ? chrome.runtime.lastError.message : ""
        });
      });
      return;
    }

    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    const tab = tabs && tabs[0];
    if (!tab || !tab.id || !isAllowedUrl(tab.url || "")) {
      sendNative({ request_id: reqId, ok: false, error: "active_tab_not_on_allowed_provider" });
      return;
    }

    chrome.tabs.sendMessage(tab.id, { action, payload: msg.payload || {} }, (resp) => {
      if (chrome.runtime.lastError) {
        sendNative({ request_id: reqId, ok: false, error: chrome.runtime.lastError.message });
        return;
      }
      sendNative({ request_id: reqId, origin: new URL(tab.url).origin, ...(resp || { ok: false }) });
    });
  });

  nativePort.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    nativePort = null;
    setBadge(false);
  });
}

chrome.runtime.onInstalled.addListener(() => {
  connectNativeHost();
});

chrome.runtime.onStartup.addListener(() => {
  connectNativeHost();
});

if (chrome.action && chrome.action.onClicked) {
  chrome.action.onClicked.addListener(() => {
    connectNativeHost();
  });
}

chrome.tabs.onUpdated.addListener((_tabId, changeInfo, tab) => {
  if (!nativePort && changeInfo.status === "complete" && tab && isAllowedUrl(tab.url || "")) {
    connectNativeHost();
  }
});

chrome.tabs.onActivated.addListener(async (activeInfo) => {
  if (nativePort) return;
  try {
    const tab = await chrome.tabs.get(activeInfo.tabId);
    if (tab && isAllowedUrl(tab.url || "")) {
      connectNativeHost();
    }
  } catch (_) {}
});

connectNativeHost();

