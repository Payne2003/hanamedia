"""Động cơ Veo trên Google Flow cho tool (Selenium, hồ sơ Chrome google-flow của tool).

Port từ extension HanaMedia Short: PAGE_JS = extension/content.js (bộ chọn Flow kiểm tra 18/11/2026, giao diện tiếng
Việt, có dự phòng tiếng Anh) và trình tự background.js runTask/watchAndDownload. Máy trạng thái chống gửi trùng nằm ở
flow.py: điền form → pre_submit (ghi SUBMITTING TRƯỚC khi bấm Tạo) → bấm Tạo → thấy ô kết quả mới (GENERATING) → tải về
(DOWNLOADED). Mọi bất thường TRƯỚC pre_submit trả cảnh về READY; SAU đó thì BLOCKED unknown_submit, không tự gửi lại.
Gặp đăng nhập / CAPTCHA / hết tín dụng → chặn toàn cục và dừng; tool không giải CAPTCHA, không tự đăng nhập.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import flow
from .jobs import Job, JobError

PAGE_JS = '// HanaMedia Short - Flow page driver (isolated world). Injected by background.js and called through\n// chrome.scripting.executeScript(func: (n, a) => window.__hana[n](...a)).\n// Selectors were checked against flow.google.com on 2026-11-18 (Vietnamese UI). Every lookup tries the\n// Vietnamese label first, then English, then a structural fallback, so a UI language switch still works.\n(() => {\n  if (window.__hana && window.__hana.version === "0.1.2") return;\n\n  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));\n  const waitDomChange = (maxMs) => new Promise((resolve) => {\n    let settled = false;\n    let obs = null;\n    const finish = (v) => {\n      if (settled) return;\n      settled = true;\n      if (obs) { try { obs.disconnect(); } catch (_) {} }\n      clearTimeout(tm);\n      resolve(v);\n    };\n    const tm = setTimeout(() => finish(false), maxMs);\n    const root = document.documentElement || document.body;\n    if (root && typeof MutationObserver !== "undefined") {\n      obs = new MutationObserver(() => finish(true));\n      obs.observe(root, { childList: true, subtree: true, attributes: true, characterData: true });\n    }\n  });\n  const txt = (e) => ((e && (e.innerText || e.textContent)) || "").replace(/\\s+/g, " ").trim();\n  const visible = (e) => {\n    if (!e) return false;\n    const r = e.getBoundingClientRect();\n    return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== "hidden";\n  };\n  const byAria = (labels, root = document) =>\n    [...root.querySelectorAll("button,[role=button],[role=textbox]")].find((b) =>\n      labels.some((l) => (b.getAttribute("aria-label") || "").toLowerCase() === l.toLowerCase()));\n\n  const SEL = {\n    promptBox: () => document.querySelector(\'flow-prompt-box [role="textbox"][contenteditable="true"]\') ||\n      document.querySelector(\'.ProseMirror[contenteditable="true"]\') ||\n      byAria(["Bạn muốn tạo những gì?", "What do you want to create?"]),\n    generateBtn: () => document.querySelector("flow-generate-icon-button button") ||\n      byAria(["Bắt đầu tạo", "Generate", "Create"]),\n    settingsBtn: () => document.querySelector("button.settings-trigger-button") ||\n      byAria(["Điều kiện kích hoạt cài đặt", "Settings trigger"]),\n    addBtn: () => byAria(["Thêm thành phần vào ô nhập câu lệnh", "Add ingredients to prompt", "Add to prompt"]),\n    modelBtn: () => byAria(["Chọn nhóm mô hình", "Select model family", "Choose model"]),\n    overlay: () => [...document.querySelectorAll(".cdk-overlay-pane")].filter(visible).pop() || null,\n    tiles: () => [...document.querySelectorAll("flow-grid-tile-container")],\n    newProjectBtn: () => [...document.querySelectorAll("button,a")].find((b) => /^(\\+|add)?\\s*(Dự án mới|New project)$/i.test(txt(b))),\n    avatar: () => document.querySelector(\'button[aria-label^="Tài khoản Google"], button[aria-label^="Google Account"], flow-header-user-icon\'),\n  };\n  const RX = {\n    quota: /(hết|không đủ|đã dùng hết)\\s+(tín dụng|lượt)|out of credits|not enough credits|insufficient credits|reached (your|the) (daily )?limit|đã đạt (đến )?giới hạn|quota/i,\n    failed: /(tạo|quá trình tạo).{0,20}(không thành công|thất bại)|generation failed|couldn.t generate|không thể tạo|vi phạm|violat|policy|something went wrong|đã xảy ra lỗi/i,\n    signin: /^(Đăng nhập|Sign in)$/i,\n    percent: /\\b\\d{1,3}\\s?%/,\n    download: /^(download\\s+)?(Tải xuống|Download)$/i,\n    addToPrompt: /(Thêm vào câu lệnh|Add to prompt)/i,\n    moreOpts: ["Tuỳ chọn khác", "Tùy chọn khác", "More options"],\n  };\n\n  function alertsText() {\n    return [...document.querySelectorAll(\'mat-snack-bar-container,[role=alert],[role=status],.mat-mdc-snack-bar-label,flow-credit-banner,flow-banner\')]\n      .filter(visible).map(txt).join(" | ");\n  }\n\n  function captchaVisible() {\n    return [...document.querySelectorAll(\'iframe[src*="recaptcha"]\')].some((f) => {\n      const r = f.getBoundingClientRect();\n      return /bframe|challenge/.test(f.src) && r.width > 100 && r.height > 100;\n    });\n  }\n\n  function state() {\n    const host = location.host;\n    const signinBtn = [...document.querySelectorAll("button,a")].find((b) => RX.signin.test(txt(b)) && visible(b));\n    const login = /accounts\\.google\\.com/.test(host) || (!!signinBtn && !SEL.avatar());\n    const alerts = alertsText();\n    return {\n      url: location.href, host,\n      onProject: /\\/project\\//.test(location.pathname),\n      login, captcha: captchaVisible(), quota: RX.quota.test(alerts), alerts: alerts.slice(0, 300),\n      hasPrompt: !!SEL.promptBox(), hasGenerate: !!SEL.generateBtn(), hasSettings: !!SEL.settingsBtn(),\n      tiles: SEL.tiles().length,\n    };\n  }\n\n  async function waitFor(fn, timeout = 15000, step = 250) {\n    const end = Date.now() + timeout;\n    while (Date.now() < end) {\n      const v = fn();\n      if (v) return v;\n      await waitDomChange(step);\n    }\n    return null;\n  }\n\n  function inspect() {\n    const s = state();\n    const settings = SEL.settingsBtn();\n    return {\n      ...s, at: new Date().toISOString(),\n      selectors: {\n        promptBox: !!SEL.promptBox(), generateBtn: !!SEL.generateBtn(), settingsBtn: !!settings,\n        addBtn: !!SEL.addBtn(), modelBtn: !!SEL.modelBtn(), tiles: SEL.tiles().length,\n        flowTags: [...new Set([...document.querySelectorAll("*")].map((e) => e.tagName.toLowerCase()).filter((t) => t.startsWith("flow-")))].slice(0, 80),\n      },\n      settingsText: txt(settings),\n      generateLabel: SEL.generateBtn() && SEL.generateBtn().getAttribute("aria-label"),\n    };\n  }\n\n  async function openNewProject() {\n    const b = await waitFor(SEL.newProjectBtn, 15000);\n    if (!b) return { ok: false, reason: "ui_changed", detail: "Không thấy nút \'Dự án mới\'" };\n    b.click();\n    const ok = await waitFor(() => /\\/project\\//.test(location.pathname) && SEL.promptBox(), 30000);\n    return ok ? { ok: true, url: location.href } : { ok: false, reason: "ui_changed", detail: "Không mở được dự án mới" };\n  }\n\n  // ---------- settings popover ------------------------------------------------------------------\n  function radioByText(root, label) {\n    const want = label.toLowerCase();\n    return [...root.querySelectorAll(\'[role=radio], button.mat-button-toggle-button\')].find((b) => {\n      const t = txt(b).toLowerCase().replace(/^(image|videocam|crop_free|chrome_extension|crop_16_9|crop_9_16|info)\\s*/g, "");\n      return t === want || t.endsWith(" " + want) || t.startsWith(want + " ");\n    });\n  }\n\n  async function ensureRadio(want) {\n    const pane = SEL.overlay();\n    if (!pane) return `không mở được bảng cài đặt`;\n    const label = Array.isArray(want) ? (want.find((l) => radioByText(pane, l)) || want[0]) : want;\n    const b = radioByText(pane, label);\n    if (!b) return `không thấy lựa chọn \'${label}\'`;\n    if (b.getAttribute("aria-checked") !== "true") {\n      b.click();\n      await sleep(350);\n    }\n    const again = radioByText(SEL.overlay() || pane, label);\n    return again && again.getAttribute("aria-checked") === "true" ? null : `không bật được \'${label}\'`;\n  }\n\n  async function applySettings(t) {\n    const trig = SEL.settingsBtn();\n    if (!trig) return { ok: false, reason: "ui_changed", detail: "Không thấy nút cài đặt (Video · 720p ...)" };\n    trig.click();\n    if (!(await waitFor(SEL.overlay, 5000))) return { ok: false, reason: "ui_changed", detail: "Bảng cài đặt không mở" };\n    const aspect = t.aspect_ratio || "9:16";\n    const image = !!t.kind;\n    const steps = [t.kind || "Video", t.mode, aspect, t.duration_label, image ? null : t.outputs].filter(Boolean);\n    const errs = [];\n    for (const label of steps) {\n      const e = await ensureRadio(label);\n      if (e) errs.push(e);\n    }\n    if (image && t.outputs) await ensureRadio(t.outputs); // số ảnh mỗi lần: không có lựa chọn này cũng không sao\n    // model\n    if (t.model) {\n      const mb = SEL.modelBtn();\n      if (!mb) errs.push("không thấy nút chọn mô hình");\n      else if (!txt(mb).toLowerCase().startsWith(t.model.toLowerCase())) {\n        mb.click();\n        const item = await waitFor(() => [...document.querySelectorAll("[role=menuitem]")]\n          .find((m) => txt(m).toLowerCase().startsWith(t.model.toLowerCase())), 4000);\n        if (!item) errs.push(`không có mô hình \'${t.model}\'`);\n        else { item.click(); await sleep(500); }\n        const mb2 = SEL.modelBtn();\n        if (!mb2 || !txt(mb2).toLowerCase().startsWith(t.model.toLowerCase())) errs.push(`chưa chọn được mô hình \'${t.model}\'`);\n      }\n      // a model switch can reset other toggles -> re-check\n      if (!errs.length) for (const label of steps) { const e = await ensureRadio(label); if (e) errs.push(e); }\n    }\n    const pane = SEL.overlay();\n    const cost = pane ? (txt(pane).match(/tốn\\s+(\\d+)\\s+tín dụng|(\\d+)\\s+credits?/i) || [])[0] || "" : "";\n    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));\n    (document.activeElement || document.body).dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));\n    await sleep(400);\n    const summary = txt(SEL.settingsBtn());\n    if (errs.length) return { ok: false, reason: "ui_changed", detail: errs.join("; "), summary };\n    const aspectIcon = aspect === "9:16" ? "crop_9_16" : "crop_16_9";\n    if (!image && !summary.includes(aspectIcon) && !summary.includes(aspect)) {\n      return { ok: false, reason: "ui_changed", detail: `Nút cài đặt không báo ${aspect}: \'${summary}\'`, summary };\n    }\n    return { ok: true, summary, cost };\n  }\n\n  // ---------- prompt & ingredients ---------------------------------------------------------------\n  function promptChips() {\n    const pb = document.querySelector("flow-prompt-box") || SEL.promptBox()?.closest("form") || document;\n    return pb.querySelectorAll("img").length;\n  }\n\n  async function setPrompt(text) {\n    const box = SEL.promptBox();\n    if (!box) return { ok: false, reason: "ui_changed", detail: "Không thấy ô prompt" };\n    box.focus();\n    document.execCommand("selectAll", false, null);\n    document.execCommand("delete", false, null);\n    const lines = text.split("\\n");\n    lines.forEach((line, i) => {\n      if (i > 0) document.execCommand("insertParagraph", false, null);\n      document.execCommand("insertText", false, line);\n    });\n    await sleep(150);\n    const got = txt(box).replace(/\\s+/g, " ");\n    const want = text.replace(/\\s+/g, " ").trim();\n    if (!got.includes(want.slice(0, 60)) || got.length < want.length * 0.95) {\n      return { ok: false, reason: "ui_changed", detail: `Prompt nhập không khớp (${got.length}/${want.length} ký tự)` };\n    }\n    return { ok: true, chars: got.length };\n  }\n\n  function tileKey(t) {\n    const m = t.querySelector("[data-media-id]");\n    return (m && m.getAttribute("data-media-id")) || t.getAttribute("aria-label") || "";\n  }\n\n  function tileInfo(t) {\n    const text = txt(t);\n    const media = t.querySelector("[data-media-id]");\n    const vid = t.querySelector("video");\n    const videoSrc = (vid && (vid.currentSrc || vid.getAttribute("src") || vid.src || (vid.querySelector("source[src]") && vid.querySelector("source[src]").src))) || "";\n    return {\n      key: tileKey(t), label: t.getAttribute("aria-label") || "", mediaId: media && media.getAttribute("data-media-id"),\n      isVideo: !!t.querySelector("video, flow-video-tile, [class*=video]") || /videocam|play_arrow|play_circle/.test(text),\n      videoSrc: String(videoSrc || ""),\n      percent: (text.match(RX.percent) || [null])[0],\n      progress: !!t.querySelector("[role=progressbar], mat-progress-bar, mat-spinner, mat-progress-spinner"),\n      failed: RX.failed.test(text), text: text.slice(0, 160),\n    };\n  }\n\n  function snapshot() {\n    const tiles = SEL.tiles();\n    return { count: tiles.length, keys: tiles.map(tileKey), first: tiles[0] ? tileInfo(tiles[0]) : null };\n  }\n\n  // ---------- generate (point of no return is the click) ------------------------------------------\n  async function clickGenerateAndConfirm(timeoutSec, before) {\n    const btn = SEL.generateBtn();\n    if (!btn) return { ok: false, unknown: false, reason: "ui_changed", detail: "Không thấy nút Tạo" };\n    if (btn.disabled || btn.getAttribute("aria-disabled") === "true") {\n      return { ok: false, unknown: false, reason: "ui_changed", detail: "Nút Tạo đang bị vô hiệu hoá" };\n    }\n    btn.click();\n    const t0 = Date.now();\n    const beforeKeys = new Set(before.keys || []);\n    while (Date.now() - t0 < timeoutSec * 1000) {\n      await waitDomChange(300);\n      if (captchaVisible()) return { ok: false, unknown: true, reason: "captcha", detail: "Hiện reCAPTCHA sau khi bấm Tạo" };\n      const al = alertsText();\n      if (RX.quota.test(al)) return { ok: false, unknown: true, reason: "quota", detail: al.slice(0, 200) };\n      const tiles = SEL.tiles();\n      const fresh = tiles.filter((t) => !beforeKeys.has(tileKey(t)));\n      const pending = fresh.map(tileInfo);\n      const promptCleared = !txt(SEL.promptBox() || document.body).length;\n      if (tiles.length > (before.count || 0) || pending.some((p) => p.percent || p.progress)) {\n        return { ok: true, evidence: { before_count: before.count, after_count: tiles.length, new_tiles: pending.slice(0, 4),\n          prompt_cleared: promptCleared, seconds: Math.round((Date.now() - t0) / 1000), url: location.href } };\n      }\n      if (RX.failed.test(al)) return { ok: false, unknown: true, reason: "rejected", detail: al.slice(0, 200) };\n    }\n    return { ok: false, unknown: true, reason: "no_evidence",\n      detail: `Sau ${timeoutSec}s không thấy ô kết quả mới (trước ${before.count}, giờ ${SEL.tiles().length})` };\n  }\n\n  // ---------- watch ---------------------------------------------------------------------------\n  function findTarget(evidence, beforeKeys) {\n    const tiles = SEL.tiles();\n    const known = new Set(beforeKeys || []);\n    const wantKeys = new Set((evidence.new_tiles || []).map((n) => n.key).filter(Boolean));\n    let t = tiles.find((x) => wantKeys.has(tileKey(x)));\n    if (!t) t = tiles.find((x) => !known.has(tileKey(x)) && (evidence.kind === "image" || tileInfo(x).isVideo));\n    if (!t && evidence.media_id) t = tiles.find((x) => tileKey(x) === evidence.media_id);\n    return t || null;\n  }\n\n  async function watch(evidence, beforeKeys, chunkSec) {\n    const end = Date.now() + chunkSec * 1000;\n    let last = null;\n    while (Date.now() < end) {\n      const al = alertsText();\n      if (RX.quota.test(al)) return { state: "blocked", reason: "quota", detail: al.slice(0, 200) };\n      const t = findTarget(evidence, beforeKeys);\n      if (t) {\n        const info = tileInfo(t);\n        last = info;\n        if (info.failed) return { state: "failed", detail: info.text };\n        const hasMedia = info.mediaId || t.querySelector("video") || (evidence.kind === "image" && t.querySelector("img"));\n        if (hasMedia && !info.percent && !info.progress) return { state: "done", tile: { ...info, key: tileKey(t) } };\n      }\n      await waitDomChange(800);\n    }\n    return { state: "running", tile: last };\n  }\n\n  // ---------- download ------------------------------------------------------------------------\n  async function openTileMenu(tile) {\n    tile.scrollIntoView({ block: "center" });\n    tile.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));\n    await sleep(200);\n    const b = [...tile.querySelectorAll("button")].find((x) => RX.moreOpts.includes(x.getAttribute("aria-label") || ""));\n    if (!b) return null;\n    b.click();\n    return await waitFor(() => [...document.querySelectorAll("[role=menuitem]")].filter(visible), 4000);\n  }\n\n  async function download(key, resIndex) {\n    const tile = SEL.tiles().find((t) => tileKey(t) === key);\n    if (!tile) return { ok: false, detail: "Không còn thấy ô kết quả để tải" };\n    const items = await openTileMenu(tile);\n    if (!items) return { ok: false, detail: "Không mở được menu \'Tuỳ chọn khác\'" };\n    const before = new Set(items.map(txt));\n    const dl = items.find((m) => RX.download.test(txt(m)));\n    if (!dl) return { ok: false, detail: "Menu không có \'Tải xuống\'" };\n    dl.dispatchEvent(new MouseEvent("mouseenter", { bubbles: true }));\n    dl.click();\n    const sub = await waitFor(() => {\n      const all = [...document.querySelectorAll("[role=menuitem]")].filter(visible);\n      const extra = all.filter((m) => !before.has(txt(m)));\n      return extra.length ? extra : null;\n    }, 4000);\n    if (sub) {\n      const pick = sub[Math.min(resIndex || 0, sub.length - 1)];\n      const label = txt(pick);\n      pick.click();\n      return { ok: true, option: label };\n    }\n    return { ok: true, option: "direct" }; // some media download straight from the first click\n  }\n\n  async function addTilesToPrompt(keys) {\n    let added = 0;\n    for (const k of keys) {\n      const tile = SEL.tiles().find((t) => tileKey(t) === k);\n      if (!tile) continue;\n      const items = await openTileMenu(tile);\n      const it = items && items.find((m) => RX.addToPrompt.test(txt(m)));\n      if (it) { it.click(); added++; await sleep(500); }\n      else document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));\n    }\n    return added;\n  }\n\n  window.__hana = {\n    version: "0.1.2", state, inspect, openNewProject, applySettings, setPrompt, snapshot, promptChips,\n    clickGenerateAndConfirm, watch, download, addTilesToPrompt,\n    waitTilesSettled: async (sec) => { await sleep(sec * 1000); return snapshot(); },\n  };\n})();\n'

# Giao diện Flow 12/2026: màn hình đầu có tab Dự án, bảng cài đặt có menu mô hình, 360p/720p, thanh 'Độ dài'.
PAGE_JS_2026 = '// Flow UI 2026-12 (landing "Quy trình nhanh / Dự án / Học viện", settings popover with model dropdown,\n// 360p/720p, "Độ dài" slider, image aspect dropdown, "Cấp độ tư duy"). Overrides openNewProject + applySettings.\n(() => {\n  const H = window.__hana;\n  if (!H || H.flowUi === "2026-12") return;\n  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));\n  const txt = (e) => ((e && (e.innerText || e.textContent)) || "").replace(/\\s+/g, " ").trim();\n  const ICON = /^(image|videocam|crop_free|crop_landscape|crop_portrait|chrome_extension|extension|crop_16_9|crop_9_16|crop_square|info|add|arrow_drop_down|expand_more|check|grid_view|dashboard|school|auto_awesome|smart_display|photo|movie)\\s*/;\n  const clean = (e) => { let t = txt(e).toLowerCase(), o; do { o = t; t = t.replace(ICON, ""); } while (t !== o); return t.replace(/\\s*(arrow_drop_down|expand_more|check)$/, "").trim(); };\n  const norm = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9à-ỹđ]+/g, "");\n  const visible = (e) => { if (!e) return false; const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== "hidden"; };\n  const clickable = (e) => (e && e.closest("button,[role=button],[role=tab],[role=radio],[role=option],[role=menuitem],a")) || e;\n  const overlay = () => [...document.querySelectorAll(".cdk-overlay-pane,[role=dialog],[role=menu],[role=listbox]")].filter(visible).pop() || null;\n  const esc = async () => {\n    for (const t of [document, document.activeElement || document.body]) t.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));\n    await sleep(350);\n  };\n  async function waitFor(fn, ms = 5000) { const end = Date.now() + ms; while (Date.now() < end) { const v = fn(); if (v) return v; await sleep(150); } return null; }\n\n  // ---------- màn hình đầu: tab "Dự án" rồi "Dự án mới" ----------\n  const NEW = /^(\\+\\s*)?(dự án mới|new project)$/i;\n  const newProjectBtn = () => [...document.querySelectorAll("button,[role=button],a,div,span")]\n    .filter((e) => visible(e) && txt(e).length < 40 && NEW.test(clean(e)))\n    .map(clickable).sort((a, b) => a.getBoundingClientRect().width * a.getBoundingClientRect().height - b.getBoundingClientRect().width * b.getBoundingClientRect().height)[0];\n  const projectsTab = () => [...document.querySelectorAll("button,[role=tab],[role=button],a")]\n    .find((e) => visible(e) && /^(dự án|projects)$/i.test(clean(e)));\n  const promptBox = () => document.querySelector(\'flow-prompt-box [role="textbox"][contenteditable="true"]\') ||\n    document.querySelector(\'.ProseMirror[contenteditable="true"]\');\n  async function openNewProject() {\n    let b = newProjectBtn();\n    if (!b) { const tab = projectsTab(); if (tab) { clickable(tab).click(); b = await waitFor(newProjectBtn, 10000); } }\n    if (!b) b = await waitFor(newProjectBtn, 8000);\n    if (!b) return { ok: false, reason: "ui_changed", detail: "Không thấy tab \'Dự án\' / nút \'Dự án mới\' trên màn hình đầu Flow" };\n    b.click();\n    const ok = await waitFor(() => /\\/project\\//.test(location.pathname) && promptBox(), 30000);\n    return ok ? { ok: true, url: location.href } : { ok: false, reason: "ui_changed", detail: "Đã bấm \'Dự án mới\' nhưng không mở được dự án" };\n  }\n\n  // ---------- bảng cài đặt ----------\n  const settingsBtn = () => document.querySelector("button.settings-trigger-button") ||\n    [...document.querySelectorAll("button,[role=button]")].find((b) => /^(Điều kiện kích hoạt cài đặt|Settings trigger|Cài đặt|Settings)$/i.test(b.getAttribute("aria-label") || "")) ||\n    [...document.querySelectorAll("flow-prompt-box button, form button")].find((b) => visible(b) && /(crop_(16_9|9_16|square|portrait|landscape)|\\bx[1-4]\\b|\\b(16:9|9:16)\\b)/i.test(txt(b)));\n  const choices = (root) => [...root.querySelectorAll("[role=radio],[role=tab],button.mat-button-toggle-button,mat-button-toggle button,button")].filter(visible);\n  const isOn = (b) => b.getAttribute("aria-checked") === "true" || b.getAttribute("aria-selected") === "true" || b.getAttribute("aria-pressed") === "true" ||\n    !!(b.closest("mat-button-toggle") && b.closest("mat-button-toggle").classList.contains("mat-button-toggle-checked")) || b.classList.contains("selected") || b.classList.contains("active");\n  function findChoice(root, labels) {\n    for (const l of [].concat(labels)) {\n      const want = String(l).toLowerCase();\n      const b = choices(root).find((x) => { const t = clean(x); return t === want || t.startsWith(want + " ") || t.endsWith(" " + want); });\n      if (b) return b;\n    }\n    return null;\n  }\n  async function choose(labels, optional) {\n    const pane = overlay();\n    if (!pane) return "không mở được bảng cài đặt";\n    let b = findChoice(pane, labels);\n    if (!b) {  // dạng menu thả xuống (vd. tỉ lệ ảnh "9:16 ▾")\n      const dd = await pickFromDropdown(pane, labels, (x) => /^\\d+:\\d+$/.test(clean(x)) || /^(\\d+:\\d+)/.test(clean(x)));\n      if (dd === true) return null;\n      return optional ? null : `không thấy lựa chọn \'${[].concat(labels)[0]}\'`;\n    }\n    if (!isOn(b)) { b.click(); await sleep(350); }\n    const again = findChoice(overlay() || pane, labels);\n    return !again || isOn(again) || optional ? null : `không bật được \'${[].concat(labels)[0]}\'`;\n  }\n  const options = () => [...document.querySelectorAll("[role=menuitem],[role=option],mat-option,[role=menuitemradio]")].filter(visible);\n  async function pickFromDropdown(pane, labels, isTrigger) {\n    const trig = [...pane.querySelectorAll("button,[role=combobox],[role=button],mat-select")].filter(visible)\n      .find((x) => (/arrow_drop_down|expand_more/.test(txt(x)) || x.getAttribute("aria-haspopup") || x.getAttribute("role") === "combobox") && isTrigger(x));\n    if (!trig) return false;\n    const wants = [].concat(labels).map(norm);\n    if (wants.some((w) => norm(clean(trig)).startsWith(w))) return true;\n    trig.click();\n    const items = await waitFor(() => { const o = options(); return o.length ? o : null; }, 4000);\n    const item = items && items.find((m) => wants.some((w) => norm(clean(m)).startsWith(w)));\n    if (!item) { await esc(); return false; }\n    item.click(); await sleep(500);\n    return true;\n  }\n  const MODEL_WORD = /(veo|omni|nano|imagen|gemini|banana|lyria|flash|quality|fast|lite)/i;\n  const modelTrigger = (pane) => [...document.querySelectorAll("button,[role=button],[role=combobox],mat-select")].filter(visible).find((b) =>\n    /^(Chọn nhóm mô hình|Select model family|Choose model|Mô hình|Model)$/i.test(b.getAttribute("aria-label") || "")) ||\n    [...pane.querySelectorAll("button,[role=button],[role=combobox],mat-select")].filter(visible)\n      .find((b) => MODEL_WORD.test(clean(b)) && !/tín dụng|credits/i.test(txt(b)) && clean(b).length < 60);\n  // "Veo 3.1 - Fast" khớp "Veo 3.1 Fast", "Veo 3.1 – Fast", "veo-3.1-fast"...\n  const modelMatch = (have, want) => { const h = norm(have), w = norm(want); return !!w && (h.startsWith(w) || h.includes(w)); };\n  async function chooseModel(want) {\n    const pane = overlay();\n    const trig = pane && modelTrigger(pane);\n    if (!trig) return { err: "không thấy menu chọn mô hình" };\n    if (modelMatch(clean(trig), want)) return { name: clean(trig) };\n    trig.click();\n    const items = await waitFor(() => { const o = options(); return o.length ? o : null; }, 4000);\n    const names = (items || []).map((m) => txt(m).replace(ICON, "")).slice(0, 12);\n    const item = (items || []).find((m) => modelMatch(clean(m), want));\n    if (!item) { await esc(); return { err: `Flow không có mô hình \'${want}\' (đang có: ${names.join(", ") || "không đọc được danh sách"})` }; }\n    item.click(); await sleep(600);\n    const now = modelTrigger(overlay() || pane);\n    return now && modelMatch(clean(now), want) ? { name: clean(now) } : { err: `chưa chọn được mô hình \'${want}\'` };\n  }\n  // "Độ dài 8 giây": thanh kéo (mat-slider / input range / role=slider)\n  async function setDuration(label) {\n    const want = parseInt(String(label).replace(/[^0-9]/g, ""), 10);\n    if (!want) return null;\n    const pane = overlay();\n    if (!pane) return "không mở được bảng cài đặt";\n    const radio = findChoice(pane, [label, `${want}s`, `${want} giây`, `${want} seconds`]);\n    if (radio) { if (!isOn(radio)) { radio.click(); await sleep(300); } return null; }\n    const shown = () => { const m = txt(overlay() || pane).match(/(\\d+)\\s*(giây|seconds?|s)\\b/i); return m ? parseInt(m[1], 10) : null; };\n    const input = pane.querySelector(\'input[type=range]\');\n    if (input) {\n      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;\n      setter.call(input, String(want));\n      for (const ev of ["input", "change"]) input.dispatchEvent(new Event(ev, { bubbles: true }));\n      await sleep(300);\n      return shown() === want || parseInt(input.value, 10) === want ? null : `chưa đặt được độ dài ${want} giây`;\n    }\n    const slider = pane.querySelector("[role=slider]");\n    if (!slider) return shown() === want ? null : `không thấy thanh \'Độ dài\' (đang ${shown() || "?"} giây)`;\n    slider.focus();\n    for (let i = 0; i < 40; i++) {\n      const cur = parseInt(slider.getAttribute("aria-valuenow") || "", 10) || shown();\n      if (cur === want) return null;\n      if (!cur) break;\n      slider.dispatchEvent(new KeyboardEvent("keydown", { key: cur < want ? "ArrowRight" : "ArrowLeft", bubbles: true }));\n      await sleep(120);\n    }\n    return shown() === want ? null : `chưa đặt được độ dài ${want} giây`;\n  }\n\n  async function applySettings(t) {\n    const trig = settingsBtn();\n    if (!trig) return { ok: false, reason: "ui_changed", detail: "Không thấy nút cài đặt (Video · 9:16 · x1 ...)" };\n    if (!overlay()) { trig.click(); if (!(await waitFor(overlay, 5000))) return { ok: false, reason: "ui_changed", detail: "Bảng cài đặt không mở" }; }\n    const image = !!t.kind;\n    const aspect = t.aspect_ratio || "9:16";\n    const errs = [];\n    const push = (e) => { if (e) errs.push(e); };\n    push(await choose(t.kind || ["Video"]));\n    let model = "";\n    if (t.model) {\n      const m = await chooseModel(t.model);\n      if (m.err) { await esc(); return { ok: false, reason: "ui_changed", detail: m.err, summary: txt(settingsBtn()) }; }\n      model = m.name;\n    }\n    if (!image && t.mode) push(await choose([t.mode, t.mode === "Thành phần" ? "Ingredients" : t.mode === "Khung hình" ? "Frames" : t.mode], true));\n    push(await choose([aspect]));\n    if (!image && t.resolution) push(await choose([t.resolution], true));\n    if (!image && t.duration_label) push(await setDuration(t.duration_label));\n    if (t.outputs) push(await choose([t.outputs], image));\n    const pane = overlay();\n    const cost = pane ? (txt(pane).match(/tốn\\s+(\\d+)\\s+tín dụng|(\\d+)\\s+credits?/i) || [])[0] || "" : "";\n    await esc();\n    if (overlay() && settingsBtn()) { settingsBtn().click(); await sleep(300); }\n    const summary = txt(settingsBtn());\n    if (errs.length) return { ok: false, reason: "ui_changed", detail: errs.join("; "), summary, model };\n    const other = aspect === "9:16" ? /crop_16_9|\\b16:9\\b/ : /crop_9_16|\\b9:16\\b/;\n    if (!image && other.test(summary)) return { ok: false, reason: "ui_changed", detail: `Nút cài đặt vẫn báo tỉ lệ khác ${aspect}: \'${summary}\'`, summary };\n    return { ok: true, summary, cost, model };\n  }\n  Object.assign(H, { openNewProject, applySettings, flowUi: "2026-12" });\n})();\n'

UPLOAD_JS = 'async function mainWorldUpload(refs) {\n  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));\n  const vis = (e) => e && e.getBoundingClientRect().width > 0;\n  const add = [...document.querySelectorAll("button")].find((b) =>\n    ["Thêm thành phần vào ô nhập câu lệnh", "Add ingredients to prompt", "Add to prompt"].includes(b.getAttribute("aria-label")));\n  if (!add) return { ok: false, detail: "Không thấy nút + (thêm thành phần)" };\n  add.click();\n  await sleep(700);\n  const up = [...document.querySelectorAll(".cdk-overlay-pane button")].find((b) => /Tải nội dung nghe nhìn lên|Upload media|Upload/i.test(b.innerText) && vis(b));\n  if (!up) return { ok: false, detail: "Không thấy nút \'Tải nội dung nghe nhìn lên\'" };\n  let captured = null;\n  const origClick = HTMLInputElement.prototype.click;\n  const origPicker = HTMLInputElement.prototype.showPicker;\n  HTMLInputElement.prototype.click = function () { if (this.type === "file") { captured = this; return; } return origClick.call(this); };\n  HTMLInputElement.prototype.showPicker = function () { if (this.type === "file") { captured = this; return; } return origPicker && origPicker.call(this); };\n  try { up.click(); await sleep(600); }\n  finally { HTMLInputElement.prototype.click = origClick; HTMLInputElement.prototype.showPicker = origPicker; }\n  captured = captured || document.querySelector(\'input[type=file][accept*=".png"]\');\n  if (!captured) return { ok: false, detail: "Không bắt được input[type=file]" };\n  const dt = new DataTransfer();\n  for (const r of refs) {\n    const bin = Uint8Array.from(atob(r.b64), (c) => c.charCodeAt(0));\n    dt.items.add(new File([bin], r.filename, { type: r.mime }));\n  }\n  captured.files = dt.files;\n  captured.dispatchEvent(new Event("input", { bubbles: true }));\n  captured.dispatchEvent(new Event("change", { bubbles: true }));\n  await sleep(500);\n  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));\n  return { ok: true, files: refs.length };\n}\n'

CALL = PAGE_JS + PAGE_JS_2026 + """
const done = arguments[arguments.length - 1];
const name = arguments[0], args = arguments[1] || [];
Promise.resolve().then(() => window.__hana[name](...args))
  .then(r => done({ok: true, result: r === undefined ? null : r}))
  .catch(e => done({ok: false, error: String(e && e.stack || e)}));
"""

UPLOAD_CALL = UPLOAD_JS + """
const done = arguments[arguments.length - 1];
mainWorldUpload(arguments[0]).then(r => done(r)).catch(e => done({ok: false, detail: String(e)}));
"""


class Stop(Exception):
    """Dừng vòng chạy Flow (đã ghi trạng thái cảnh / chặn toàn cục)."""


class FlowVeo:
    def __init__(self, cfg, open_session, status=lambda text: None, should_stop=lambda: False):
        self.cfg = cfg
        self.open_session = open_session  # () -> FlowImageSession (Chrome, hồ sơ google-flow, thư mục tải)
        self.session = None
        self.status = status
        self.should_stop = should_stop

    # ---- trình duyệt ----
    @property
    def driver(self):
        if self.session is None:
            self.session = self.open_session()
            self.session.driver.set_script_timeout(30 * 60)
        return self.session.driver

    def close(self):
        if self.session is not None:
            try:
                self.session.close()
            except Exception:
                pass
            self.session = None

    def call(self, name, *args):
        r = self.driver.execute_async_script(CALL, name, list(args))
        if not isinstance(r, dict) or not r.get("ok"):
            raise RuntimeError(f"Lỗi trang Flow ({name}): {(r or {}).get('error', r)}"[:500])
        return r["result"]

    def open_project(self, project_url):
        url = self.driver.current_url or ""
        if project_url and not url.startswith(project_url):
            self.driver.get(project_url)
        elif "flow.google" not in url and "labs.google" not in url:
            from ..flow import FLOW_URL
            self.driver.get(FLOW_URL)
        for _ in range(60):
            if self.driver.execute_script("return document.readyState") == "complete":
                break
            time.sleep(.2)

    # ---- một lượt: nhận cảnh READY (hoặc cảnh GENERATING cần theo dõi tiếp) và làm tới khi tải xong ----
    def run_once(self, job_filter=None):
        if flow.global_block(self.cfg) is None and self.session is None:
            try:  # mở Chrome TRƯỚC khi nhận cảnh: lỗi mở Chrome không đụng tới trạng thái cảnh nào
                self.driver
            except Exception as error:
                self.session = None
                raise Stop(f"Không mở được Chrome cho Flow: {error}"[:400])
        claim = flow.claim_task(self.cfg, job_filter)
        if claim.get("blocked"):
            b = claim["blocked"]
            raise Stop(f"Flow đang bị chặn ({b.get('reason')}): {b.get('detail')}")
        task = claim.get("task")
        if not task:
            return None
        try:
            self.run_task(task)
        except Stop:
            raise
        except Exception as error:  # lỗi không lường trước: cảnh đã bấm Tạo → unknown_submit, chưa bấm → READY
            self._crash(task, error)
            raise Stop(f"Lỗi khi chạy Flow: {error}"[:400])
        return task

    def _crash(self, task, error):
        try:
            job, sid = flow._find_token(self.cfg, task["token"])
            st = Job.scene(job.load(), sid)["status"]
            if st == "SUBMITTING":
                flow.submit_unknown(self.cfg, task["token"], f"exception: {error}"[:300])
            else:
                flow.blocked(self.cfg, "ui_changed", f"exception: {error}"[:300], task["token"])
        except JobError:
            pass

    def new_project_fallback(self):
        """Bộ dò nút 'Dự án mới' rộng hơn của tool (runner/flow.py) khi bộ chọn của HMS không thấy."""
        from ..flow import JS_NEW_PROJECT
        try:
            clicked = self.driver.execute_script(JS_NEW_PROJECT)
            if clicked == "tab":  # giao diện mới: mở tab "Dự án" trước
                time.sleep(2)
                clicked = self.driver.execute_script(JS_NEW_PROJECT)
            if not clicked or clicked == "tab":
                return False
        except Exception:
            return False
        for _ in range(60):
            if "/project/" in (self.driver.current_url or "") and self.call("state").get("hasPrompt"):
                return True
            time.sleep(.25)
        return False

    def looks_signed_out(self):
        """Trang giới thiệu / đăng nhập của Flow (chưa đăng nhập): có nút Đăng nhập / Tạo bằng Flow, không có ô prompt."""
        js = r"""
const t = e => (e.innerText || '').replace(/\s+/g, ' ').trim();
const v = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
if (/accounts\.google\./.test(location.hostname)) return true;
return [...document.querySelectorAll('a,button')].some(e => v(e) &&
  /^(đăng nhập|sign in|tạo bằng flow|create with flow|bắt đầu|get started|thử flow|try flow)$/i.test(t(e)));
"""
        try:
            return bool(self.driver.execute_script(js))
        except Exception:
            return False

    def stop_with(self, reason, detail, token):
        flow.blocked(self.cfg, reason, detail, token)
        raise Stop(f"{reason}: {detail}")

    def run_task(self, task):
        tok = task["token"]
        self.open_project(task.get("project_url") or "")
        st = self.call("state")
        if st.get("login"):
            self.stop_with("login", "Flow yêu cầu đăng nhập - đăng nhập trong cửa sổ Chrome của tool rồi bấm Gỡ chặn Flow", tok)
        if st.get("captcha"):
            self.stop_with("captcha", "Flow đang hiện reCAPTCHA - tự xử lý trong cửa sổ Chrome rồi bấm Gỡ chặn Flow", tok)
        if st.get("quota"):
            self.stop_with("quota", "Flow báo hết lượt / tín dụng: " + (st.get("alerts") or ""), tok)
        if task.get("resume"):
            ev = task.get("evidence") or {}
            return self.watch_and_download(task, ev, ev.get("before_keys") or [])
        if not st.get("onProject"):
            self.status("Tạo dự án Flow mới…")
            np = self.call("openNewProject")
            if not np.get("ok") and not self.new_project_fallback():
                if self.looks_signed_out():
                    self.stop_with("login", "Chrome của Flow chưa đăng nhập Google - bấm 'Đăng nhập Google Flow' trong màn "
                                   "hình Short, đăng nhập, ĐÓNG cửa sổ Chrome đó rồi bấm Gỡ chặn Flow", tok)
                self.stop_with(np.get("reason") or "ui_changed", np.get("detail"), tok)
        self.status(f"{task['job_id']}/{task['scene_id']}: chỉnh cài đặt")
        s = self.call("applySettings", task)
        if not s.get("ok"):
            self.stop_with(s.get("reason") or "ui_changed", s.get("detail"), tok)
        Job(self.cfg, task["job_id"]).log("flow_settings", summary=s.get("summary"), cost=s.get("cost"))
        drv = self.driver
        is_pw = getattr(drv, "engine_id", "") == "playwright"
        if task.get("refs"):
            self.status(f"{task['job_id']}/{task['scene_id']}: tải ảnh tham chiếu")
            chips0 = self.call("promptChips")
            up = drv.execute_async_script(UPLOAD_CALL, task["refs"])
            if not up or not up.get("ok"):
                self.stop_with("ui_changed", "Upload ảnh: " + str((up or {}).get("detail")), tok)
            chips = chips0
            for _ in range(120):  # chờ ảnh thành chip trong ô prompt (tải xong)
                if chips >= chips0 + len(task["refs"]):
                    break
                if is_pw and hasattr(drv, "wait_for_page_push"):
                    drv.wait_for_page_push(0.25)
                else:
                    time.sleep(0.25)
                chips = self.call("promptChips")
            if chips < chips0 + len(task["refs"]):
                self.stop_with("ui_changed", f"Ảnh tham chiếu chưa gắn vào ô prompt ({chips - chips0}/{len(task['refs'])})", tok)
        p = self.call("setPrompt", task["prompt"])
        if not p.get("ok"):
            self.stop_with(p.get("reason") or "ui_changed", p.get("detail"), tok)
        before = self.call("snapshot")
        st = self.call("state")
        if st.get("quota"):
            self.stop_with("quota", st.get("alerts"), tok)
        if self.should_stop():
            self.stop_with("stopped", "Người dùng bấm Dừng trước khi gửi", tok)  # chưa bấm Tạo → cảnh về READY
        # ---- điểm không quay lại: ghi SUBMITTING trước khi bấm ----
        pre = flow.pre_submit(self.cfg, tok)
        if not pre.get("ok"):
            raise Stop("Không gửi: " + str(pre.get("error")))
        if is_pw and hasattr(drv, "mark_page_media_baseline"):
            drv.mark_page_media_baseline()
        self.status(f"{task['job_id']}/{task['scene_id']}: đã bấm Tạo, chờ Flow xác nhận")
        g = self.call("clickGenerateAndConfirm", task.get("submit_confirm_timeout_sec") or 60, before)
        if not g.get("ok"):
            if g.get("reason") in ("quota", "captcha", "login"):
                flow.blocked(self.cfg, g["reason"], g.get("detail") or "", tok)
            else:
                flow.submit_unknown(self.cfg, tok, f"{g.get('reason')}: {g.get('detail')}")
            raise Stop(f"KHÔNG RÕ Flow đã nhận cảnh {task['scene_id']} hay chưa ({g.get('reason')}). Xem Flow rồi chọn "
                       "Chờ tải hoặc Tạo lại.")
        evidence = dict(g.get("evidence") or {}, before_keys=before.get("keys") or [])
        flow.submitted(self.cfg, tok, evidence, (g.get("evidence") or {}).get("url") or "")
        return self.watch_and_download(task, evidence, before.get("keys") or [])

    def watch_and_download(self, task, evidence, before_keys):
        tok = task["token"]
        deadline = time.time() + float(task.get("generation_timeout_sec") or 900)
        w = None
        while time.time() < deadline:
            w = self.call("watch", evidence, before_keys, 50)
            pct = (w.get("tile") or {}).get("percent") or ""
            self.status(f"{task['job_id']}/{task['scene_id']}: Veo đang tạo {pct}".strip())
            if w.get("state") != "running":
                break
        if not w or w.get("state") == "running":
            flow.blocked(self.cfg, "generation_timeout", "timeout", tok)  # giữ GENERATING, lần sau theo dõi tiếp
            raise Stop("Quá thời gian chờ Flow tạo xong - cảnh vẫn GENERATING, bấm Chạy để theo dõi tiếp")
        if w.get("state") == "blocked":
            self.stop_with(w.get("reason"), w.get("detail"), tok)
        if w.get("state") == "failed":
            flow.gen_failed(self.cfg, tok, w.get("detail") or "")
            self.status(f"{task['scene_id']}: Flow báo tạo lỗi")
            return
        self.status(f"{task['job_id']}/{task['scene_id']}: tải clip")
        folder = Path(self.cfg["_downloads"])
        folder.mkdir(parents=True, exist_ok=True)
        drv = self.driver
        res_index = int(task.get("download_resolution_index") or 0)
        path = None
        option_label = "direct-stream"
        if res_index == 0 and (evidence or {}).get("kind") != "image":
            path = try_flow_direct_mp4_fetch(drv, w.get("tile") or {}, folder)
        if path is None:
            before = {p.name for p in folder.glob("*")} if folder.is_dir() else set()
            if getattr(drv, "engine_id", "") == "playwright" and hasattr(drv, "clear_page_downloads"):
                drv.clear_page_downloads()
            d = self.call("download", w["tile"]["key"], res_index)
            if not d.get("ok"):
                self.stop_with("ui_changed", "Tải xuống: " + str(d.get("detail")), tok)
            option_label = str(d.get("option") or "direct")
            path = wait_download(folder, before, 300, drv)
        if not path:
            self.stop_with("download_failed", "Không thấy file tải về trong 5 phút", tok)
        r = flow.downloaded(self.cfg, tok, str(path))
        if not r.get("ok"):
            raise Stop("Không nhận được file: " + str(r.get("error")))
        self.status(f"{task['scene_id']}: đã tải ({option_label}) → chờ duyệt")


def try_flow_direct_mp4_fetch(driver, tile: dict, folder: Path, *, allow_intercepted: bool = True) -> Path | None:
    """0-click direct MP4 stream download via Smart Media Download Engine V2 (`GoogleFlowMediaAdapter`)."""
    if getattr(driver, "engine_id", "") != "playwright":
        return None
    from ..muse import valid_mp4
    from ..smart_download import SmartDownloadRequest, get_smart_download_engine

    try:
        page_url = str(getattr(driver, "current_url", "") or "")
    except Exception:
        page_url = ""
    intercepted: list[str] = []
    if allow_intercepted and hasattr(driver, "new_page_media_urls"):
        try:
            intercepted = list(driver.new_page_media_urls() or [])
        except Exception:
            intercepted = []

    engine = get_smart_download_engine()
    media_id = str((tile or {}).get("mediaId") or (tile or {}).get("key") or "")
    cands = engine.adapter_for("google_flow").collect_candidates(
        {
            "page_url": page_url,
            "media_id": media_id,
            "video_src": str((tile or {}).get("videoSrc") or ""),
            "intercepted_urls": intercepted,
            "allow_intercepted": allow_intercepted,
        }
    )
    if not cands:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"flow_direct_{int(time.time() * 1000)}"
    res = engine.download_sync(
        SmartDownloadRequest(
            candidates=cands,
            destination_dir=folder,
            filename_stem=stem,
            media_id=media_id,
            provider="google_flow",
            page_url=page_url,
            browser_driver=driver,
        )
    )
    if res.ok and res.path is not None and res.path.is_file() and valid_mp4(res.path):
        return res.path
    return None


def wait_download(folder: Path, before: set, timeout: int, driver=None):
    end = time.time() + timeout
    has_pw_event = getattr(driver, "engine_id", "") == "playwright" and hasattr(driver, "wait_for_page_download")
    while time.time() < end:
        if has_pw_event:
            pw_path = driver.wait_for_page_download(timeout_s=0.15)
            if pw_path is not None and pw_path.is_file() and pw_path.name not in before and pw_path.stat().st_size > 0:
                return pw_path
        if folder.is_dir():
            for p in folder.iterdir():
                if p.name in before or p.suffix.lower() in (".crdownload", ".tmp", ".part") or not p.is_file():
                    continue
                size = p.stat().st_size
                if size <= 0:
                    continue
                if has_pw_event:
                    return p
                time.sleep(0.15)
                if p.exists() and p.stat().st_size == size:
                    return p
        if not has_pw_event:
            time.sleep(0.15)
    return None
