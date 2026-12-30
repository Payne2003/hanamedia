"""Muse Video Network Runner — tạo video hàng loạt theo mạng lưới đệ (1..50 đệ) trong Đoạn chat chính của Muse.

Luồng an toàn theo đợt ("xong đợt này mới gửi đợt tiếp"):
- Luôn chạy trong Đoạn chat chính (`tab.side_chat = False`, `browser.new_chat()`).
- Cho phép thời lượng 30 giây DUY NHẤT ở chế độ Muse Network (qua `video_tools.valid_duration(..., muse_network=True)`).
- Chống gửi trùng tuyệt đối (Send-Uncertainty Guard): ghi `submitted=1, send_state='uncertain'` NGAY TRƯỚC khi bấm
  Enter; lỗi sau điểm đó KHÔNG BAO GIỜ tự gửi lại mà chuyển `needs_review`.
- Phân biệt hạn mức đệ (`subagent_quota`: giữ nguyên tài khoản chính, tiếp tục chờ đệ khác xử lý) với hạn mức tài khoản
  chính (`main_quota`: đánh dấu `limited` và chuyển các cảnh chưa xong sang tài khoản khác).
- Tải video NGAY khi từng cảnh sẵn sàng vào `<output_folder>/Video/001_<slug>.mp4` (tách biệt hoàn toàn với `Anh/`),
  không ghi đè, không nhân bản, thử tải tối đa 3 lần KHÔNG gửi lại prompt, và chỉ đánh dấu `done` ("Xong") sau khi
  `muse_network.verify_media_file(path, "video")` xác nhận file tồn tại và mở được.
- Tự động khôi phục các file video bị thiếu/lỗi tải khi mở lại app (`resume_missing_downloads`) mà không gửi lại prompt.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import inspect
import json
import logging
import re
import shutil
import tempfile
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import muse_network, video_tools
from .muse import MuseFailure, prompt_marker, quota_reset, reply_problem

_LOG = logging.getLogger(__name__)

SETTINGS_KEY = "muse_network_settings"
DEFAULT_AGENT_COUNT = 5
DEFAULT_DURATION = 5
MAX_DOWNLOAD_ATTEMPTS = 3

ERR_NO_WAITING = "Không có cảnh nào đang chờ để tạo bằng Muse Network."
ERR_ALREADY_RUNNING = "Đợt Muse Network đang chạy — chờ xong đợt này rồi gửi tiếp."
PHASE_SENDING = "Đang gửi Muse Network..."
PHASE_GENERATING = "Đệ đang tạo video..."
PHASE_APPROVAL_WAIT = "Muse chờ bấm Chấp nhận file video — đang tự duyệt..."
LAST_WAVE_SETTING = "muse_network_last_wave"
ERR_NOTHING_TO_RESUME = "Không có đợt Muse Network nào đang dở để nhận lại video."
NOTE_WAVE_NOT_FOUND = "Không thấy tin nhắn của đợt này trong Đoạn chat chính nên chưa nhận lại được video (không gửi lại prompt)."
ERR_HAS_IMAGES = (
    "Muse Network chưa gửi được ảnh kèm prompt. Các cảnh đang chờ đều có ảnh tham chiếu — bấm «Chạy» để tạo từng cảnh."
)
ERR_SEND_UNCERTAIN = "Chưa rõ tin đã gửi tới Muse chưa — không tự gửi lại."
NOTE_SUBAGENT_QUOTA = "Một đệ hết lượt — Muse đang chuyển cho đệ khác"
NOTE_AMBIGUOUS_SCENE = "Không rõ Cảnh số mấy — cần kiểm tra"
NOTE_MISSING_VIDEO = "Không thấy video trả về cho cảnh này — cần kiểm tra"

_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

_WORKER_RE = re.compile(
    r"\b(?:đệ(?:\s*tử)?|de(?:\s*tu)?|agent|sub[- ]?agent|worker)\s*#?\s*(\d{1,3})\b",
    re.IGNORECASE,
)

# Trích xuất TẤT CẢ thẻ video đã tạo trong câu trả lời của Muse nằm sau lượt tin nhắn chứa `marker`
# trong Đoạn chat chính (`[role="log"]`), kèm ngữ cảnh nhãn ("Cảnh số 1", "Đệ 1"...) ngay phía trước mỗi video,
# toàn bộ đoạn chữ trả lời sau `marker` (`tail`) và trạng thái nút Dừng (`working`).
JS_RESULT_VIDEOS_LABELED = r"""
const marker = String(arguments[0] || '');
const replyTag = String(arguments[1] || '');
const itemMarker = String(arguments[2] || '');
const flat = t => String(t || '').replace(/\s+/g, ' ').trim();
const vis = e => {
  if (!e || !e.getBoundingClientRect) return false;
  const r = e.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden';
};
const accName = el => {
  const aria = flat(el.getAttribute && el.getAttribute('aria-label'));
  if (aria) return aria;
  const title = flat(el.getAttribute && el.getAttribute('title'));
  if (title) return title;
  return flat(el.innerText || el.textContent || '');
};

let working = false;
for (const b of document.querySelectorAll("button,[role='button']")) {
  if (!vis(b)) continue;
  const lbl = accName(b);
  if (/^(dừng|dừng tạo|dừng phản hồi|stop|stop generating|stop response)$/i.test(lbl)) {
    working = true;
    break;
  }
}

const alerts = [...document.querySelectorAll("[role='alert'],[role='status']")]
  .filter(vis)
  .map(e => e.innerText || e.textContent || '')
  .join(' ')
  .slice(0, 2000);

const quotaText = [...document.querySelectorAll('[role="alert"],[role="dialog"],[role="status"],[aria-live="assertive"]')]
  .filter(e => !e.closest('[role="log"]'))
  .map(e => e.innerText || e.textContent || '')
  .join(' ')
  .slice(0, 3000);

const root = document.querySelector('[role="log"][aria-label="Tin nhắn chat"]')
  || document.querySelector('[role="log"]')
  || document.querySelector('main')
  || document.body;

const normMarker = flat(marker);
const shortMarker = normMarker.slice(0, 48);
const normItem = flat(itemMarker);
const hasVideo = el => Boolean(
  el && el.querySelector && el.querySelector("video,[data-testid='hatch-chat-attachment-presentation-video']")
);
const inVideoTurn = el => {
  const turn = el && el.closest ? el.closest('[data-message-turn-id]') : null;
  return Boolean(turn && hasVideo(turn));
};
const lastOf = arr => (arr && arr.length ? arr[arr.length - 1] : null);
const matchPair = txt => (txt.includes(normMarker) || (shortMarker && txt.includes(shortMarker)))
  && normItem.length >= 6 && txt.includes(normItem);
let own = null;
if (root && normMarker) {
  const nonVideoTurns = [...root.querySelectorAll('[data-message-turn-id]')]
    .filter(t => !hasVideo(t));
  if (normItem.length >= 6) {
    const pairTurns = nonVideoTurns.filter(t => matchPair(flat(t.innerText || t.textContent)));
    if (pairTurns.length) {
      const userPair = pairTurns.filter(t => String(t.getAttribute('data-message-role') || '').toLowerCase() === 'user');
      own = lastOf(userPair) || lastOf(pairTurns);
    }
    if (!own) {
      const pairAny = [...root.querySelectorAll('p,div,span')]
        .filter(e => !inVideoTurn(e) && !hasVideo(e) && matchPair(flat(e.innerText || e.textContent)));
      const deepestPair = pairAny.filter((el, _, arr) => !arr.some(other => other !== el && el.contains(other)));
      own = lastOf(deepestPair) || lastOf(pairAny);
    }
  }
  if (!own) {
    let matches = nonVideoTurns.filter(t => flat(t.innerText || t.textContent).includes(normMarker));
    if (!matches.length && shortMarker) {
      matches = nonVideoTurns.filter(t => flat(t.innerText || t.textContent).includes(shortMarker));
    }
    if (matches.length) {
      const userMatches = matches.filter(t => String(t.getAttribute('data-message-role') || '').toLowerCase() === 'user');
      own = lastOf(userMatches) || lastOf(matches);
    }
  }
  if (!own) {
    const leafMatches = [...root.querySelectorAll('p,div,span')]
      .filter(e => e.childElementCount === 0 && !inVideoTurn(e) && flat(e.innerText || e.textContent).includes(normMarker));
    own = lastOf(leafMatches);
  }
  if (!own && shortMarker) {
    const shortMatches = [...root.querySelectorAll('p,div,span')]
      .filter(e => e.childElementCount === 0 && !inVideoTurn(e) && flat(e.innerText || e.textContent).includes(shortMarker));
    own = lastOf(shortMatches);
  }
  if (!own) {
    const anyMatches = [...root.querySelectorAll('p,div,span')]
      .filter(e => {
        if (inVideoTurn(e) || hasVideo(e)) return false;
        const txt = flat(e.innerText || e.textContent);
        return txt.includes(normMarker) || (shortMarker && txt.includes(shortMarker));
      });
    const deepest = anyMatches.filter((el, _, arr) => !arr.some(other => other !== el && el.contains(other)));
    own = lastOf(deepest) || lastOf(anyMatches);
  }
}

if (!own) {
  return {found: false, videos: [], tail: '', working, quotaText, alerts};
}

const follows = (a, b) => Boolean(a && b && (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING));
const allTurns = root ? [...root.querySelectorAll('[data-message-turn-id]')] : [];
const myTurn = own.closest ? own.closest('[data-message-turn-id]') : null;
const myRole = myTurn ? String(myTurn.getAttribute('data-message-role') || '').toLowerCase() : '';
const myClass = myTurn ? String(myTurn.className || '') : '';
const myId = myTurn ? myTurn.getAttribute('data-message-turn-id') : null;
const isUserTurn = t => {
  if (!t || !t.getAttribute) return false;
  const role = String(t.getAttribute('data-message-role') || '').toLowerCase();
  if (role) return role === 'user' || role === 'human';
  return Boolean(myTurn && !myRole && myClass && String(t.className || '') === myClass);
};
let nextTurn = null;
if (myTurn && root) {
  nextTurn = allTurns.find(t => {
    if (t === myTurn || !follows(myTurn, t)) return false;
    if (myId && t.getAttribute('data-message-turn-id') === myId) return false;
    if (hasVideo(t)) return false;
    const sameRole = myRole
      ? String(t.getAttribute('data-message-role') || '').toLowerCase() === myRole
      : String(t.className || '') === myClass;
    if (!sameRole) return false;
    const txt = flat(t.innerText || t.textContent || '');
    if (replyTag && txt.includes(replyTag)) return false;
    if (txt.includes('Đồng ý, hãy tạo video ngay')) return false;
    // Chỉ cắt đợt khi xuất hiện một prompt lô Muse Network MỚI, KHÔNG cắt ở lượt bấm gợi ý / phản hồi ngắn!
    return /đệ\s+trong\s+muse\s+network/i.test(txt);
  }) || null;
}

const inside = e => {
  if (!e || !follows(own, e)) return false;
  if (myTurn && myTurn.contains(e)) return false;
  if (nextTurn && (nextTurn.contains(e) || follows(nextTurn, e))) return false;
  return true;
};

// Thu thập toàn bộ thẻ video trong phần trả lời sau lượt người dùng, tránh trùng lặp khi <video> nằm bên trong card.
const rawList = [];
const addCard = el => {
  if (!el || !inside(el)) return;
  if (rawList.some(prev => prev === el || prev.contains(el) || el.contains(prev))) return;
  rawList.push(el);
};
for (const c of root.querySelectorAll("[data-testid='hatch-chat-attachment-presentation-video']")) addCard(c);
for (const v of root.querySelectorAll('video')) addCard(v);
if (!rawList.length) {
  for (const v of document.querySelectorAll("[role='log'] video, main video")) addCard(v);
}
rawList.sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING) ? -1 : 1);

const cardCountInside = container => {
  if (!container || !container.contains) return 0;
  let cnt = 0;
  for (const c of rawList) {
    if (container.contains(c)) cnt += 1;
  }
  return cnt;
};

const prioKeys = /^(download_url|browser_native_hd_url|playable_url_quality_hd|hd_src_no_ratelimit|hd_src|video_delivery_url|original_url)$/i;
const mediaKeys = /^(playable_url|browser_native_sd_url|sd_src|video_url|progressive_url|media_url|src|uri|url)$/i;
const isFiberMediaUrl = (k, val) => {
  if (typeof val !== 'string' || !/^https?:\/\//i.test(val) || /\s/.test(val)) return false;
  if (/\/(sticker|emoji|avatar|onboarding)\b/i.test(val)) return false;
  if (prioKeys.test(k)) return 'hd';
  if (/\.(mp4|webm|m3u8)($|[?#])/i.test(val) || /mime_type=video_mp4|mime=video/i.test(val)) {
    return /hd|1080|4k|download/i.test(k + ' ' + val) ? 'hd' : 'sd';
  }
  if (mediaKeys.test(k) && /fbcdn\.net|cdninstagram\.com|muse\.ai|scontent|video/i.test(val)
      && !/\.(png|jpe?g|webp|gif|svg)($|[?#])/i.test(val)) {
    return 'sd';
  }
  return false;
};

const extractFiberUrls = card => {
  const hd = [], sd = [], seen = new Set();
  try {
    const visited = new WeakSet();
    let visits = 0;
    const scanObj = (obj, depth) => {
      if (!obj || typeof obj !== 'object' || depth > 5 || visits > 220 || visited.has(obj)) return;
      if (obj.nodeType) return;
      visited.add(obj);
      visits += 1;
      const keys = Object.keys(obj);
      for (let i = 0; i < keys.length && i < 40; i++) {
        const k = keys[i];
        if (k === 'children' || k === '_owner' || k === 'stateNode' || k === 'return' || k === 'alternate') continue;
        let v;
        try { v = obj[k]; } catch (_) { continue; }
        const kind = isFiberMediaUrl(k, v);
        if (kind && !seen.has(v)) {
          seen.add(v);
          if (kind === 'hd') hd.push(v); else sd.push(v);
        } else if (v && typeof v === 'object') {
          scanObj(v, depth + 1);
        }
      }
    };
    const vEl = (card.tagName || '').toLowerCase() === 'video' ? card : (card.querySelector ? card.querySelector('video') : null);
    let el = vEl || card;
    for (let lv = 0; lv < 8 && el && el !== root && el !== document.body; lv++) {
      if (lv > 0 && cardCountInside(el) > 1) break;
      for (const pk of Object.keys(el)) {
        if (pk.startsWith('__reactProps$') || pk.startsWith('__reactEventHandlers$')) {
          scanObj(el[pk], 0);
        } else if (pk.startsWith('__reactFiber$')) {
          let fib = el[pk];
          for (let f = 0; f < 5 && fib && visits <= 220; f++) {
            if (fib.memoizedProps) scanObj(fib.memoizedProps, 0);
            fib = fib.return;
          }
        }
      }
      el = el.parentElement;
    }
  } catch (_) {}
  return {hd: hd.slice(0, 4), sd: sd.slice(0, 4)};
};

const isControlLabel = lbl => {
  const s = flat(lbl);
  return !s
    || /^(phát|play|tạm dừng|pause|tắt tiếng|bật tiếng|mute|unmute|toàn màn hình|fullscreen|trả lời|reply|chia sẻ|share|lưu|save|tải xuống|download|tùy chọn|tuỳ chọn|xem thêm|more|cảm xúc|react|\d{1,2}:\d{2})$/i.test(s)
    || /^[☺😊🙂👍👎❤️🔥↑↓←→•·…⋮⋯.\-–—+×✕✖✓✔\s]+$/.test(s);
};

const extractLabel = (card, videoEl) => {
  const candidates = [];
  if (card.getAttribute) {
    candidates.push(card.getAttribute('aria-label'), card.getAttribute('title'), card.getAttribute('data-filename'));
  }
  if (videoEl && videoEl.getAttribute) {
    candidates.push(videoEl.getAttribute('aria-label'), videoEl.getAttribute('title'));
  }
  if (card.querySelectorAll) {
    for (const a of card.querySelectorAll('a[download]')) {
      candidates.push(a.getAttribute('download'), a.getAttribute('aria-label'), a.getAttribute('title'));
    }
    for (const b of card.querySelectorAll("button[aria-label],[role='button'][aria-label]")) {
      candidates.push(b.getAttribute('aria-label'), b.getAttribute('title'));
    }
  }
  const cleanList = candidates.map(flat).filter(Boolean);
  const mp4 = cleanList.find(s => /\.(mp4|webm|mov)($|[?#\s])/i.test(s));
  if (mp4) return mp4;
  return cleanList.find(s => !isControlLabel(s)) || '';
};

const extractDomDownloadUrls = card => {
  const urls = [];
  const seen = new Set();
  let host = card;
  for (let lv = 0; lv < 5 && host && host !== root && host !== document.body; lv++) {
    if (lv > 0 && cardCountInside(host) > 1) break;
    if (host.querySelectorAll) {
      for (const a of host.querySelectorAll('a[href]')) {
        const h = flat(a.href || a.getAttribute('href') || '');
        if (/^https?:\/\//i.test(h) && !seen.has(h) && (a.hasAttribute('download') || /\.(mp4|webm|mov|m3u8)($|[?#])/i.test(h))) {
          seen.add(h);
          urls.push(h);
        }
      }
    }
    host = host.parentElement;
  }
  return urls.slice(0, 4);
};

// Gom các khối chữ của Muse (bỏ qua lượt người dùng / nút điều khiển) để đọc ngữ cảnh và nội dung phản hồi.
const textBlocks = [...root.querySelectorAll('h1,h2,h3,h4,h5,h6,p,li,figcaption,div[dir="auto"],span[dir="auto"]')]
  .filter(el => {
    if (!inside(el)) return false;
    const turn = el.closest ? el.closest('[data-message-turn-id]') : null;
    if (turn && isUserTurn(turn)) return false;
    if (el.closest('button,[role="button"],video,script,style')) return false;
    if (rawList.some(c => c.contains(el) || el.contains(c))) return false;
    const txt = flat(el.innerText || el.textContent || '');
    if (!txt || isControlLabel(txt)) return false;
    return true;
  })
  .filter((el, _, arr) => !arr.some(other => other !== el && el.contains(other)));

const hasIndex = s => /(?:cảnh|canh|scene|video|clip)\s*(?:(?:số|so)\s*)?#?\s*\d+|(?:^|\s)#\s*\d+|^\s*\d{1,3}\s*[\.\)\:\-](?!\d)/i.test(String(s || ''));
const hasWorker = s => /(?:đệ|de|sub[\s-]?agent|agent|worker)\s*(?:(?:số|so)\s*)?#?\s*\d+/i.test(String(s || ''));

const clipRelevant = (s, maxLen) => {
  const t = flat(s);
  if (t.length <= maxLen) return t;
  const m = t.match(/(?:cảnh|canh|scene|video|clip)\s*(?:(?:số|so)\s*)?#?\s*\d+|(?:^|\s)#\s*\d+/i);
  if (m && typeof m.index === 'number') {
    const start = Math.max(0, m.index - Math.floor(maxLen / 2));
    return t.slice(start, start + maxLen).trim();
  }
  return t.slice(-maxLen).trim();
};

const cleanNodeText = container => {
  if (!container) return '';
  const pieces = [];
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const p = node.parentElement;
    if (!p) continue;
    if (p.closest && p.closest('button,[role="button"],video,script,style,noscript')) continue;
    const t = flat(node.nodeValue || '');
    if (!t || isControlLabel(t)) continue;
    pieces.push(t);
  }
  return flat(pieces.join(' '));
};

const extractContext = (card, idx, label) => {
  const prevCard = idx > 0 ? rawList[idx - 1] : null;
  const ownTurn = card.closest ? card.closest('[data-message-turn-id]') : null;

  // 1. Đi ngược từ thẻ video lên khối bao độc quyền (KHÔNG đòi childElementCount === 1
  // vì Muse đặt thanh biểu tượng ☺ ↑ ••• ngay cạnh media).
  let box = card;
  let cur = card.parentElement;
  for (let depth = 0; depth < 12 && cur && cur !== root && cur !== document.body && cur !== document.documentElement; depth++) {
    if (!inside(cur)) break;
    if (cardCountInside(cur) !== 1) break;
    box = cur;
    if (cur === ownTurn || (cur.hasAttribute && (cur.hasAttribute('data-message-turn-id') || cur.hasAttribute('data-message-role')))) {
      break;
    }
    cur = cur.parentElement;
  }

  const ownText = cleanNodeText(box);
  const prevParts = [];
  let prevLen = 0;
  let foundIdx = hasIndex(label) || hasIndex(ownText);
  let foundWorker = hasWorker(label) || hasWorker(ownText);

  // 2. Nếu chưa đủ nhãn trong khối của video, kiểm tra các khối anh em đứng ngay phía trước cùng lượt
  // (đi lên mà KHÔNG yêu cầu childElementCount === 1, miễn chỉ chứa 1 video).
  if (!ownTurn || box !== ownTurn) {
    let sibBase = box;
    let up = sibBase.parentElement;
    for (let depth = 0; depth < 4 && !sibBase.previousElementSibling && up && up !== root && up !== document.body && up !== ownTurn; depth++) {
      if (!inside(up) || cardCountInside(up) !== 1) break;
      sibBase = up;
      up = sibBase.parentElement;
    }
    let sib = sibBase.previousElementSibling;
    for (let steps = 0; steps < 6 && sib; steps++, sib = sib.previousElementSibling) {
      if (!inside(sib) || cardCountInside(sib) > 0 || hasVideo(sib)) break;
      if (isUserTurn(sib)) continue;
      const txt = cleanNodeText(sib);
      if (!txt) continue;
      if (foundIdx) {
        if (!foundWorker && hasWorker(txt) && !hasIndex(txt) && txt.length <= 80) {
          prevParts.unshift(txt);
          foundWorker = true;
        }
        break;
      }
      const clipped = clipRelevant(txt, 180);
      prevParts.unshift(clipped);
      prevLen += clipped.length + 3;
      if (hasIndex(txt)) foundIdx = true;
      if (hasWorker(txt)) foundWorker = true;
      if (prevLen >= 260) break;
    }
  }

  // 3. Dự phòng trong cùng lượt (hoặc DOM không chia lượt): lấy textBlocks nằm giữa video trước và video hiện tại.
  if (!foundIdx) {
    const preceding = textBlocks.filter(el => {
      if (!follows(el, card)) return false;
      if (prevCard && !follows(prevCard, el)) return false;
      if (ownTurn && !ownTurn.contains(el)) return false;
      return true;
    });
    if (preceding.length) {
      const picked = [];
      let totalLen = 0;
      for (let i = preceding.length - 1; i >= 0 && picked.length < 4 && totalLen < 260; i--) {
        const el = preceding[i];
        const txt = flat(el.innerText || el.textContent || '');
        if (!txt) continue;
        const clipped = clipRelevant(txt, 180);
        picked.unshift(clipped);
        totalLen += clipped.length + 3;
        if (hasIndex(txt)) {
          foundIdx = true;
          if (!foundWorker && hasWorker(txt)) foundWorker = true;
          if (!foundWorker && i > 0 && picked.length < 2) {
            const above = preceding[i - 1];
            const aboveTxt = flat(above.innerText || above.textContent || '');
            const isHead = /^H[1-6]$/.test(above.tagName || '') || aboveTxt.length <= 64;
            if (aboveTxt && isHead && hasWorker(aboveTxt) && !hasIndex(aboveTxt) && totalLen + aboveTxt.length <= 280) {
              picked.unshift(aboveTxt);
              foundWorker = true;
            }
          }
          break;
        }
        if (hasWorker(txt)) foundWorker = true;
      }
      for (let i = picked.length - 1; i >= 0; i--) {
        if (!prevParts.includes(picked[i])) prevParts.unshift(picked[i]);
      }
    }
  }

  // 4. Nếu lượt chứa thẻ video vẫn chưa có nhãn "Cảnh số X", nhìn ngược tối đa 2 lượt assistant
  // không chứa video liền trước rồi dừng (tuyệt đối không vượt qua lượt chứa video khác).
  if (ownTurn && !foundIdx) {
    const turnIdx = allTurns.indexOf(ownTurn);
    if (turnIdx > 0) {
      let peekedAssistant = 0;
      for (let k = turnIdx - 1; k >= 0 && peekedAssistant < 2; k--) {
        const prevT = allTurns[k];
        if (prevT === myTurn || !inside(prevT)) break;
        if (hasVideo(prevT) || cardCountInside(prevT) > 0) break;
        if (isUserTurn(prevT)) continue;
        const tTxt = cleanNodeText(prevT);
        if (!tTxt) continue;
        peekedAssistant += 1;
        const clipped = clipRelevant(tTxt, 180);
        if (!prevParts.includes(clipped)) {
          prevParts.unshift(clipped);
          prevLen += clipped.length + 3;
        }
        if (hasIndex(tTxt)) {
          foundIdx = true;
          if (!foundWorker && hasWorker(tTxt)) foundWorker = true;
          if (!foundWorker && peekedAssistant < 2 && k - 1 >= 0) {
            const aboveT = allTurns[k - 1];
            if (aboveT && aboveT !== myTurn && inside(aboveT) && !hasVideo(aboveT) && cardCountInside(aboveT) === 0 && !isUserTurn(aboveT)) {
              const aboveTxt = cleanNodeText(aboveT);
              if (aboveTxt && hasWorker(aboveTxt) && !hasIndex(aboveTxt) && aboveTxt.length <= 80) {
                prevParts.unshift(aboveTxt);
                foundWorker = true;
              }
            }
          }
          break;
        }
        if (hasWorker(tTxt)) foundWorker = true;
        if (prevLen >= 280) break;
      }
    }
  }

  const combined = [];
  const prevJoined = flat(prevParts.join(' | '));
  if (prevJoined) combined.push(prevJoined.length > 260 ? clipRelevant(prevJoined, 260) : prevJoined);
  if (ownText) {
    const ownClip = ownText.length > 240 ? clipRelevant(ownText, 240) : ownText;
    if (!prevJoined || !prevJoined.includes(ownClip)) combined.push(ownClip);
  }
  let out = flat(combined.join(' | '));
  if (out.length > 320) out = clipRelevant(out, 320);
  return out;
};

const videos = rawList.map((card, idx) => {
  const videoEl = (card.tagName || '').toLowerCase() === 'video'
    ? card
    : (card.querySelector ? card.querySelector('video') : null);
  let vSrc = '';
  if (videoEl) {
    vSrc = flat(videoEl.currentSrc || videoEl.getAttribute('src') || videoEl.src || '');
    if (!vSrc) {
      const sourceEl = videoEl.querySelector('source[src]');
      if (sourceEl) vSrc = flat(sourceEl.getAttribute('src') || sourceEl.src || '');
    }
  }
  const label = extractLabel(card, videoEl);
  const domUrls = extractDomDownloadUrls(card);
  const fiber = extractFiberUrls(card);
  const fiberUrls = [...fiber.hd, ...fiber.sd];

  const isHttp = u => /^https?:\/\//i.test(String(u || ''));
  const src = (fiber.hd[0] || domUrls[0] || (isHttp(vSrc) ? vSrc : '') || fiber.sd[0] || vSrc || '');
  const turn = card.closest ? card.closest('[data-message-turn-id]') : null;
  const turnId = (turn && turn.getAttribute('data-message-turn-id')) || '';
  let key = '';
  if (/\.mp4($|[?#\s])/i.test(label)) key = label;
  else if (vSrc) key = vSrc;
  else if (src) key = src;
  else if (label) key = label;
  else key = (turnId ? turnId + '::' : '') + 'video_' + idx;

  const ready = Boolean(
    (videoEl && (videoEl.readyState >= 2 || (Number.isFinite(videoEl.duration) && videoEl.duration > 0)))
    || Boolean(src)
  );
  const context = extractContext(card, idx, label);
  return {
    index: idx,
    key: String(key),
    src: String(src),
    videoSrc: String(vSrc),
    fiberUrls,
    domUrls,
    ready,
    label: String(label),
    context: String(context),
  };
});

// Toàn bộ văn bản câu trả lời của Muse sau `marker` (tối đa 6000 ký tự cuối để luôn giữ thông báo hạn mức / hoàn tất).
const assistantTurns = allTurns.filter(t => inside(t) && !isUserTurn(t));
let tailText = '';
if (assistantTurns.length) {
  const turnLines = [];
  for (const t of assistantTurns) {
    const blocks = textBlocks.filter(el => t.contains(el));
    if (blocks.length) {
      turnLines.push(blocks.map(el => flat(el.innerText || el.textContent || '')).filter(Boolean).join('\n'));
    } else {
      const tClean = cleanNodeText(t);
      if (tClean) turnLines.push(tClean);
    }
  }
  tailText = turnLines.filter(Boolean).join('\n');
}
if (!tailText) {
  tailText = textBlocks.map(el => flat(el.innerText || el.textContent || '')).filter(Boolean).join('\n');
}
const tail = tailText.length > 6000 ? tailText.slice(-6000) : tailText;

return {found: true, videos, tail, working, quotaText, alerts};
"""

# Dự phòng đọc bytes video ngay trong tab trình duyệt (dùng cookie phiên hiện tại / blob URL).
JS_FETCH_VIDEO_B64 = r"""
const targetUrl = String(arguments[0] || '');
const done = arguments[arguments.length - 1];
if (!targetUrl) {
  done({ok: false, error: 'Thiếu URL video'});
  return;
}
const ctrl = new AbortController();
const timer = setTimeout(() => ctrl.abort(), 120000);
(async () => {
  try {
    let blob = null;
    if (/^blob:/i.test(targetUrl) && window.__hanaBlobRegistry && window.__hanaBlobRegistry.has(targetUrl)) {
      blob = window.__hanaBlobRegistry.get(targetUrl);
    }
    if (!blob) {
      const r = await fetch(targetUrl, {credentials: 'include', signal: ctrl.signal});
      if (!r.ok) {
        done({ok: false, error: 'HTTP ' + r.status});
        return;
      }
      const ct = String(r.headers.get('content-type') || '').toLowerCase();
      if (ct.includes('text/html')) {
        done({ok: false, error: 'Phản hồi HTML thay vì video'});
        return;
      }
      blob = await r.blob();
    }
    if (!blob || blob.size < 1024) {
      done({ok: false, error: 'Dữ liệu video rỗng hoặc quá nhỏ'});
      return;
    }
    if (blob.size > 160 * 1024 * 1024) {
      done({ok: false, error: 'Video vượt quá giới hạn đọc trực tiếp 160 MB'});
      return;
    }
    const fr = new FileReader();
    fr.onloadend = () => {
      const s = String(fr.result || '');
      const comma = s.indexOf(',');
      done({ok: true, data: comma >= 0 ? s.slice(comma + 1) : '', type: blob.type || ''});
    };
    fr.onerror = () => done({ok: false, error: 'Không đọc được blob video'});
    fr.readAsDataURL(blob);
  } catch (err) {
    done({ok: false, error: String(err)});
  } finally {
    clearTimeout(timer);
  }
})();
"""


def _has_images(job: dict[str, Any]) -> bool:
    """Cảnh có ảnh tham chiếu: tin nhắn gộp của Muse Network không gắn ảnh theo từng cảnh được."""
    raw = job.get("images")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError:
            return False
    return bool(raw)


def _is_http_url(url: Any) -> bool:
    text = str(url or "").strip()
    if not text:
        return False
    parsed = urlparse(text)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _slugify_prompt(text: Any, max_len: int = 40) -> str:
    """Chuyển đoạn prompt / nhãn thành slug ASCII an toàn cho tên file `<001>_<slug>.mp4`."""
    raw = str(text or "").strip()
    raw = re.sub(r"^\s*(?:scene|cảnh)\s*\d+\s*(?:\|[^|]*)*[:|\-]\s*", "", raw, flags=re.IGNORECASE)
    slug_fn = getattr(muse_network, "slugify_prompt", None)
    if callable(slug_fn):
        try:
            candidate = str(slug_fn(raw, max_len=max_len) or "").strip("._- ")
            if candidate and candidate.upper() not in _WINDOWS_RESERVED:
                return candidate
        except Exception:
            pass
    folded = raw.replace("đ", "d").replace("Đ", "D")
    folded = unicodedata.normalize("NFKD", folded).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", folded.lower()).strip("_")[:max_len].strip("_")
    if not slug or slug.upper() in _WINDOWS_RESERVED:
        return "canh"
    return slug


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _extract_worker_from_text(text: Any) -> str:
    match = _WORKER_RE.search(str(text or ""))
    if not match:
        return ""
    return f"Đệ {int(match.group(1))}"


def _parse_failed_accounts(raw: Any) -> set[str]:
    if isinstance(raw, (list, tuple, set)):
        return {str(x).strip() for x in raw if str(x).strip()}
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, list):
                return {str(x).strip() for x in loaded if str(x).strip()}
        except (ValueError, TypeError):
            pass
    return set()


def _validate_network_duration(val: Any) -> int | float:
    """Xác thực thời lượng cho Muse Network (CHỈ ở đây mới cho phép 30 giây)."""
    return video_tools.valid_duration(val, muse_network=True)


def _safe_normal_duration(val: Any) -> int | float:
    """Chuẩn hóa thời lượng về chế độ thường (0 hoặc <= 10 giây), không bao giờ rò rỉ 30 giây."""
    if val is None or val == "" or isinstance(val, bool):
        return 0
    try:
        num = float(val)
    except (TypeError, ValueError):
        return 0
    if num <= 0:
        return 0
    max_norm = float(getattr(video_tools, "NORMAL_MAX_DURATION", 10))
    if num > max_norm:
        return int(max_norm) if max_norm.is_integer() else max_norm
    return int(num) if num.is_integer() else round(num, 1)


def _normalize_quota_kind(result: Any) -> str:
    if isinstance(result, dict):
        raw = result.get("kind") or result.get("status") or result.get("type") or ""
    elif isinstance(result, (tuple, list)) and result:
        raw = result[0]
    else:
        raw = result or ""
    norm = str(raw).strip().lower()
    if norm in ("subagent_quota", "main_quota"):
        return norm
    return ""


def _unpack_labeled_results(
    parsed: Any,
    expected_scene_nums: list[int],
) -> tuple[dict[int, dict[str, Any]], dict[int, str], set[int], list[dict[str, Any]], list[dict[str, Any]]]:
    """Chuẩn hóa kết quả trả về từ `muse_network.parse_labeled_media_results(...)`.

    Trả về `(matched, workers, ambiguous_scenes, unmatched_entries, ambiguous_entries)`.
    """
    expected_set = {int(n) for n in expected_scene_nums}
    matched: dict[int, dict[str, Any]] = {}
    workers: dict[int, str] = {}
    ambiguous_scenes: set[int] = set()
    unmatched_entries: list[dict[str, Any]] = []
    ambiguous_entries: list[dict[str, Any]] = []

    def _add_matched(scene_raw: Any, item: Any) -> None:
        try:
            scene_num = int(scene_raw)
        except (TypeError, ValueError):
            return
        if scene_num not in expected_set:
            return
        worker = ""
        entry: dict[str, Any]
        if isinstance(item, dict):
            if isinstance(item.get("entry"), dict):
                entry = dict(item["entry"])
                worker = str(item.get("worker") or item.get("network_worker") or item.get("agent") or "").strip()
            else:
                entry = dict(item)
                worker = str(entry.get("worker") or entry.get("network_worker") or entry.get("agent") or "").strip()
        else:
            return
        if not worker:
            worker = _extract_worker_from_text(entry.get("context")) or _extract_worker_from_text(entry.get("label"))
        matched[scene_num] = entry
        if worker:
            workers[scene_num] = worker

    def _collect_ambiguous(items: Any) -> None:
        if not items:
            return
        if isinstance(items, dict):
            for k, v in items.items():
                try:
                    num = int(k)
                    if num in expected_set:
                        ambiguous_scenes.add(num)
                except (TypeError, ValueError):
                    pass
                if isinstance(v, list):
                    for sub in v:
                        if isinstance(sub, dict):
                            ambiguous_entries.append(sub)
                elif isinstance(v, dict):
                    ambiguous_entries.append(v)
            return
        if isinstance(items, (list, tuple, set)):
            for it in items:
                if isinstance(it, int) and not isinstance(it, bool):
                    if it in expected_set:
                        ambiguous_scenes.add(it)
                elif isinstance(it, dict):
                    ambiguous_entries.append(it)
                    for key in ("scene", "scene_num", "scene_number"):
                        if key in it:
                            try:
                                num = int(it[key])
                                if num in expected_set:
                                    ambiguous_scenes.add(num)
                            except (TypeError, ValueError):
                                pass
                    for key in ("scenes", "scene_nums", "candidates"):
                        if isinstance(it.get(key), (list, tuple, set)):
                            for cand in it[key]:
                                try:
                                    num = int(cand)
                                    if num in expected_set:
                                        ambiguous_scenes.add(num)
                                except (TypeError, ValueError):
                                    pass

    if isinstance(parsed, dict):
        structured_keys = {
            "matched", "unmatched", "missing", "ambiguous", "conflicts",
            "ambiguous_scenes", "duplicate_scenes", "duplicate_indices",
        }
        if any(k in parsed for k in structured_keys):
            raw_matched = parsed.get("matched")
            if isinstance(raw_matched, dict):
                for k, v in raw_matched.items():
                    _add_matched(k, v)
            elif isinstance(raw_matched, (list, tuple)):
                for pair in raw_matched:
                    if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                        _add_matched(pair[0], pair[1])
                    elif isinstance(pair, dict) and ("scene" in pair or "scene_num" in pair):
                        s_num = pair.get("scene_num", pair.get("scene"))
                        _add_matched(s_num, pair)
            if isinstance(parsed.get("workers"), dict):
                for k, v in parsed["workers"].items():
                    try:
                        s_num = int(k)
                        if s_num in expected_set and str(v or "").strip():
                            workers[s_num] = str(v).strip()
                    except (TypeError, ValueError):
                        pass
            for item in parsed.get("unmatched") or []:
                if isinstance(item, dict):
                    unmatched_entries.append(item)
            _collect_ambiguous(parsed.get("ambiguous"))
            _collect_ambiguous(parsed.get("conflicts"))
            _collect_ambiguous(parsed.get("ambiguous_scenes"))
            _collect_ambiguous(parsed.get("duplicate_scenes"))
            _collect_ambiguous(parsed.get("duplicate_indices"))
        else:
            for k, v in parsed.items():
                _add_matched(k, v)
    elif isinstance(parsed, (tuple, list)):
        if parsed and isinstance(parsed[0], dict):
            for k, v in parsed[0].items():
                _add_matched(k, v)
        if len(parsed) >= 2 and isinstance(parsed[1], (list, tuple)):
            for item in parsed[1]:
                if isinstance(item, dict):
                    unmatched_entries.append(item)
        if len(parsed) >= 3:
            _collect_ambiguous(parsed[2])

    return matched, workers, ambiguous_scenes, unmatched_entries, ambiguous_entries


def _browser_cookies_and_referer(browser: Any) -> tuple[str, list[dict[str, Any]], str]:
    """Đọc cookie phiên hiện tại và URL trang từ trình duyệt để tải thẳng link media có xác thực."""
    if browser is None:
        return "", [], ""
    driver = getattr(browser, "driver", None)
    referer = ""
    if driver is not None:
        try:
            url = str(getattr(driver, "current_url", "") or "").strip()
            if _is_http_url(url):
                referer = url
        except Exception:
            referer = ""

    cookie_list: list[dict[str, Any]] = []
    if driver is not None:
        get_cookies = getattr(driver, "get_cookies", None)
        if callable(get_cookies):
            try:
                raw_cookies = get_cookies() or []
                if isinstance(raw_cookies, list):
                    cookie_list = [c for c in raw_cookies if isinstance(c, dict) and c.get("name")]
            except Exception:
                cookie_list = []
        if not cookie_list:
            # Dự phòng đọc cookies từ Playwright BrowserContext nếu driver không lộ `get_cookies()`.
            ctx = getattr(driver, "_context", None)
            loop_runner = getattr(driver, "_loop", None)
            if ctx is not None and loop_runner is not None and hasattr(ctx, "cookies"):
                try:
                    raw_cookies = loop_runner.run(ctx.cookies(), timeout_s=5.0) or []
                    if isinstance(raw_cookies, list):
                        cookie_list = [c for c in raw_cookies if isinstance(c, dict) and c.get("name")]
                except Exception:
                    cookie_list = []
    parts = [f"{c['name']}={c.get('value', '')}" for c in cookie_list if c.get("name")]
    return "; ".join(parts), cookie_list, referer


class MuseVideoNetworkRunner:
    """Bộ điều phối tạo video theo mạng lưới đệ Muse (1..50 đệ, chạy theo từng đợt, tải ngay vào `Video/`)."""

    POLL_INTERVAL_SECONDS = 2.0
    DOWNLOAD_RETRY_DELAY = 0.5
    STABLE_TICKS_DONE = 6
    WAVE_TIMEOUT_SECONDS = 1800
    WAVE_TIMEOUT_30S_SECONDS = 2700
    RESUME_FIND_SECONDS = 60.0  # nhận lại đợt cũ: chờ đoạn chat tải xong tối đa chừng này
    REMIND_EVERY_SECONDS = 45.0  # còn thiếu video thì cứ mỗi 45 giây giục các đệ một lần

    def __init__(self, store: Any, engine: Any, data_dir: str | Path, browser_factory: Any = None) -> None:
        self.store = store
        self.engine = engine
        self.data_dir = Path(data_dir)
        self.browser_factory = browser_factory

        self._lock = threading.RLock()
        self._file_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._resume_thread: threading.Thread | None = None

        self._running = False
        self._closing = False
        self._current_wave_id = ""
        self._current_job_ids: list[str] = []
        self._active_job_ids: list[str] = []
        self._wave_duration: int | float = 0
        self._prev_durations: dict[str, int | float] = {}
        self._pool_ids: list[str] | None = None  # danh sách cảnh của lần chạy này (None: lấy từ hàng đợi chung)
        self._follow_allowed = True
        self._reminder_count = 0
        self._deducted_costs: dict[str, tuple[str, float]] = {}
        self._current_account_id = ""
        self._current_account_email = ""
        self._phase = ""
        self._last_error = ""
        self._last_note = ""
        self._wave_count = 0
        self._completed_count = 0
        self._failed_count = 0
        self._needs_review_count = 0
        self._subagent_quota_events = 0
        self._main_quota_failovers = 0
        self._started_at = 0.0
        self._updated_at = 0.0

    # ---- Cài đặt & thư mục Video ------------------------------------------------------------------------------------

    def get_settings(self) -> dict[str, Any]:
        """Đọc cài đặt Muse Network (`agent_count` 1..50 mặc định 5; `duration` cho phép 30s riêng ở đây)."""
        raw = self.store.setting(SETTINGS_KEY, {})
        saved = dict(raw) if isinstance(raw, dict) else {}
        agent_count = int(muse_network.clamp_agent_count(saved.get("agent_count", DEFAULT_AGENT_COUNT)))
        raw_dur = saved.get("duration", DEFAULT_DURATION)
        try:
            duration = _validate_network_duration(raw_dur)
        except ValueError:
            duration = DEFAULT_DURATION
        return {
            **saved,
            "agent_count": agent_count,
            "duration": duration,
        }

    def save_settings(self, agent_count: Any = None, duration: Any = None, **extra: Any) -> dict[str, Any]:
        """Lưu cài đặt Muse Network sau khi kẹp `agent_count` (1..50) và kiểm tra `duration` (cho phép 30s)."""
        raw = self.store.setting(SETTINGS_KEY, {})
        saved = dict(raw) if isinstance(raw, dict) else {}
        if agent_count is not None:
            saved["agent_count"] = int(muse_network.clamp_agent_count(agent_count))
        else:
            saved["agent_count"] = int(muse_network.clamp_agent_count(saved.get("agent_count", DEFAULT_AGENT_COUNT)))
        if duration is not None:
            saved["duration"] = _validate_network_duration(duration)
        else:
            try:
                saved["duration"] = _validate_network_duration(saved.get("duration", DEFAULT_DURATION))
            except ValueError:
                saved["duration"] = DEFAULT_DURATION
        for k, v in extra.items():
            saved[k] = v
        self.store.save_setting(SETTINGS_KEY, saved)
        return dict(saved)

    def _video_dir(self) -> Path:
        output_folder = str(self.store.setting("output_folder", "") or "").strip() or str(self.data_dir / "output")
        return Path(muse_network.ensure_media_subdir(output_folder, "video"))

    def open_video_folder(self) -> str:
        """Tự tạo (nếu chưa có) và trả về đường dẫn `<output_folder>/Video/` (không bao giờ trộn với `Anh/`)."""
        return str(self._video_dir())

    # ---- Điều khiển công khai ---------------------------------------------------------------------------------------

    def is_running(self) -> bool:
        with self._lock:
            return bool(self._running and self._thread is not None and self._thread.is_alive())

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            if self._running:
                self._phase = "Đang dừng đợt Muse Network..."
            self._updated_at = time.time()
        self._notify_changed()

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._closing = True
            worker = self._thread
            resumer = self._resume_thread
        self._stop.set()
        for th in (worker, resumer):
            if th is not None and th.is_alive() and th is not threading.current_thread():
                th.join(timeout=max(0.1, float(timeout)))

    def snapshot(self) -> dict[str, Any]:
        settings = self.get_settings()
        with self._lock:
            running = self.is_running()
            stopping = bool(self._stop.is_set() and running)
            active_count = len(self._active_job_ids)
            return {
                "running": running,
                "stopping": stopping,
                "active_workers": active_count,
                "running_count": active_count,
                "wave_id": self._current_wave_id,
                "agent_count": settings["agent_count"],
                "duration": settings["duration"],
                "queue_per_worker": bool(settings.get("queue_per_worker")),
                "reminder_count": self._reminder_count,
                "resumable_count": 0 if self._running else len(self._resumable_scenes(self._last_wave())),
                "current_job_ids": list(self._current_job_ids),
                "current_account_id": self._current_account_id,
                "current_account_email": self._current_account_email,
                "phase": self._phase,
                "last_error": self._last_error,
                "last_note": self._last_note,
                "wave_count": self._wave_count,
                "completed_count": self._completed_count,
                "failed_count": self._failed_count,
                "needs_review_count": self._needs_review_count,
                "subagent_quota_events": self._subagent_quota_events,
                "main_quota_failovers": self._main_quota_failovers,
                "started_at": self._started_at,
                "updated_at": self._updated_at,
                "video_folder": self.open_video_folder(),
            }

    def start_batch(
        self,
        agent_count: Any = None,
        job_ids: list[str] | tuple[str, ...] | None = None,
        duration: Any = None,
        aspect: str | None = None,
        headless: bool = False,
        automatic: bool = True,
        batch: str | None = None,
        run_all: bool = False,
    ) -> dict[str, Any]:
        """Khởi chạy đợt tạo video Muse Network (xong đợt này mới gửi đợt tiếp).

        `batch`: chạy hết các cảnh đang chờ của lượt thêm này. `run_all`: chạy hết `job_ids` theo nhiều đợt N cảnh
        (mặc định `job_ids` chỉ chạy một đợt)."""
        if batch:
            job_ids = self._batch_waiting_ids(str(batch))
            if not job_ids:
                raise ValueError(ERR_NO_WAITING)
            run_all = True
        try:
            return self._start_batch(agent_count, job_ids, duration, aspect, headless, automatic, run_all)
        except Exception:
            if run_all and job_ids:  # không chạy được: trả cảnh đã giữ chỗ về hàng đợi thường
                self._reserve([i for i in job_ids if i not in (self._pool_ids or ())], False)
            raise

    def _last_wave(self) -> dict[str, Any]:
        """Thông tin đợt đã gửi gần nhất, đủ để tìm lại đúng phần trả lời trong đoạn chat."""
        info = self.store.setting(LAST_WAVE_SETTING) if hasattr(self.store, "setting") else None
        return info if isinstance(info, dict) else {}

    def _save_last_wave(self, info: dict[str, Any]) -> None:
        if hasattr(self.store, "save_setting"):
            self.store.save_setting(LAST_WAVE_SETTING, info)

    def _resumable_scenes(self, info: dict[str, Any]) -> dict[int, dict[str, Any]]:
        """Cảnh của đợt gần nhất đã gửi cho đệ mà tool chưa nhận được video."""
        found = {int(num): self._get_job(str(job_id)) for num, job_id in (info.get("scenes") or {}).items()}
        return {num: job for num, job in sorted(found.items())
                if job and job.get("status") == "needs_review" and job.get("submitted")}

    def resume_batch(self, headless: bool = False, automatic: bool = True) -> dict[str, Any]:
        """Theo dõi tiếp đợt đang dở (đóng app / bấm Dừng / hết giờ): tải video đệ đã làm, KHÔNG gửi lại prompt."""
        with self._lock:
            if self.is_running():
                raise ValueError(ERR_ALREADY_RUNNING)
            info = self._last_wave()
            jobs = self._resumable_scenes(info)
            if not jobs:
                raise ValueError(ERR_NOTHING_TO_RESUME)
            wave = [dict(j) for j in jobs.values()]
            for job in wave:  # lượt gửi đầu đã trừ hạn mức, không trừ lần nữa
                self._deducted_costs[str(job["id"])] = (str(info.get("account_id") or ""), 0.0)
            self._pool_ids, self._follow_allowed, self._reminder_count = None, False, 0
            self._launch(wave, int(info.get("agent_count") or len(wave)), info.get("duration") or DEFAULT_DURATION,
                         str(info.get("aspect") or ""), headless, automatic, True,
                         f"Đang nhận lại video của đợt trước ({len(wave)} cảnh)",
                         {**info, "jobs": {num: str(j["id"]) for num, j in jobs.items()}})
            return {"ok": True, "count": len(wave), "scenes": list(jobs)}

    def _launch(
        self, wave: list[dict[str, Any]], agents: int, duration: int | float, aspect: str, headless: bool,
        automatic: bool, restricted: bool, phase: str, resume: dict[str, Any] | None = None,
    ) -> str:
        """Bật luồng chạy đợt (gọi khi đang giữ `_lock`). Trả mã đợt."""
        self._wave_duration = duration
        for job in wave:
            self._prev_durations[str(job["id"])] = job.get("duration", 0)
        wave_id = uuid.uuid4().hex[:12]
        now = time.time()
        self._stop.clear()
        self._closing = False
        self._running = True
        self._current_wave_id = wave_id
        self._current_job_ids = [j["id"] for j in wave]
        self._active_job_ids = [j["id"] for j in wave]
        self._started_at = now
        self._updated_at = now
        self._last_error = ""
        self._last_note = ""
        self._phase = phase
        self._thread = threading.Thread(
            target=self._worker_loop,
            args=(wave, agents, duration, aspect, bool(headless), bool(automatic), restricted, resume),
            name=f"muse-video-network-{wave_id[:6]}",
            daemon=True,
        )
        self._thread.start()
        return wave_id

    def _batch_waiting_ids(self, batch: str) -> list[str]:
        with self.store.connect() as db:
            return [r["id"] for r in db.execute(
                "SELECT id FROM jobs WHERE batch=? AND status='waiting' ORDER BY ordinal, rowid", (batch,))]

    def _reserve(self, job_ids: list[str] | None, on: bool) -> None:
        """Giữ chỗ cảnh đang chờ cho Muse Network để bộ chạy thường không lấy mất giữa các đợt (hoặc trả lại)."""
        if not job_ids or not hasattr(self.store, "connect"):
            return
        with self.store.connect() as db:
            db.executemany("UPDATE jobs SET network_mode=? WHERE id=? AND status='waiting'",
                           [(int(on), str(i)) for i in job_ids])

    def _start_batch(
        self,
        agent_count: Any,
        job_ids: list[str] | tuple[str, ...] | None,
        duration: Any,
        aspect: str | None,
        headless: bool,
        automatic: bool,
        run_all: bool,
    ) -> dict[str, Any]:
        with self._lock:
            if self.is_running():
                raise ValueError(ERR_ALREADY_RUNNING)

            saved = self.get_settings()
            raw_agents = saved["agent_count"] if (agent_count is None or agent_count == "") else agent_count
            n = int(muse_network.clamp_agent_count(raw_agents))
            raw_dur = duration if duration is not None else saved.get("duration", 0)
            dur = _validate_network_duration(raw_dur)
            self.save_settings(agent_count=n, duration=dur)

            clean_ids: list[str] | None = None
            if job_ids is not None:
                extracted = list(dict.fromkeys(str(jid).strip() for jid in job_ids if str(jid).strip()))
                if extracted:
                    clean_ids = extracted
            pool = clean_ids if run_all else None
            restricted = clean_ids is not None and pool is None

            wave = self._pick_waiting_jobs(n, job_ids=clean_ids)
            if not wave:
                raise ValueError(ERR_HAS_IMAGES if self._pick_waiting_jobs(1, clean_ids, with_images=True) else ERR_NO_WAITING)
            self._pool_ids = pool
            self._follow_allowed = not restricted
            self._reserve(pool, True)
            self._reminder_count = 0

            # Không ghi sớm `duration=30` hay `network_mode=1` lên tác vụ `waiting` trước khi claim trong `_mark_wave_running`.
            wave_scenes = self._wave_scene_numbers(wave)
            wave_id = self._launch(
                wave, n, dur, str(aspect or "").strip(), headless, automatic, restricted,
                f"Đang chạy đợt Muse Network ({len(wave)} cảnh / {n} đệ)",
            )

            return {
                "ok": True,
                "wave_id": wave_id,
                "agent_count": n,
                "duration": dur,
                "aspect": str(aspect or "").strip(),
                "count": len(wave),
                "total": len(self._pick_waiting_jobs(len(pool), pool)) if pool else len(wave),
                "job_ids": [j["id"] for j in wave],
                "scenes": [s for s, _ in wave_scenes],
                "continuous": not restricted,
                "video_folder": self.open_video_folder(),
            }

    def redownload_job(self, job_id: str, sync: bool = False) -> dict[str, Any]:
        """Tải lại CHỈ file video từ `download_url` / `source_url` đã lưu (tối đa 3 lần), KHÔNG BAO GIỜ gửi lại prompt."""
        job = self._get_job(job_id)
        if not job:
            raise ValueError("Không tìm thấy tác vụ cần tải lại.")
        dl_url = str(job.get("download_url") or "").strip()
        source_url = str(job.get("source_url") or "").strip()
        if not dl_url and not source_url.startswith("https://"):
            raise ValueError("Tác vụ chưa có liên kết video hoặc cuộc trò chuyện Muse để tải lại (không gửi lại prompt).")

        def _execute() -> dict[str, Any]:
            current = self._get_job(job_id) or job
            existing_out = str(current.get("output") or "").strip()
            if existing_out and Path(existing_out).is_file() and self._verify_video(existing_out)[0]:
                attempts_prev = int(current.get("download_attempts") or 1)
                self._mark_job_done(
                    job_id,
                    existing_out,
                    attempts=attempts_prev,
                    download_url=str(current.get("download_url") or dl_url),
                    source_url=str(current.get("source_url") or source_url),
                    network_worker=str(current.get("network_worker") or ""),
                    was_running=(current.get("status") == "running"),
                )
                self._notify_changed()
                return {
                    "ok": True,
                    "job_id": job_id,
                    "status": "done",
                    "path": existing_out,
                    "attempts": attempts_prev,
                    "error": "",
                    "reused": True,
                }

            self._set_network_fields(
                job_id,
                status="downloading",
                phase="Đang tải lại video (không gửi lại prompt)...",
                download_error="",
            )
            self._notify_changed()

            cur_dl_url = str(current.get("download_url") or dl_url).strip()
            cur_source_url = str(current.get("source_url") or source_url).strip()
            result: dict[str, Any] = {"ok": False, "path": "", "attempts": 0, "error": ""}

            # Bước 1: Thử tải thẳng qua HTTP từ `download_url` đã lưu (không cần mở trình duyệt).
            if _is_http_url(cur_dl_url):
                result = self._download_video_for_job(
                    current,
                    {"src": cur_dl_url, "key": cur_dl_url, "label": f"scene_{int(current.get('ordinal', 0)) + 1:03d}.mp4"},
                    browser=None,
                )

            # Bước 2: Nếu tải thẳng thất bại hoặc chỉ còn `source_url` (link đoạn chat Muse), mở lại cuộc trò chuyện
            # để lấy video đã có (TUYỆT ĐỐI không gửi lại prompt).
            if not result.get("ok") and (cur_source_url.startswith("https://") or cur_dl_url):
                browser_res = self._redownload_via_browser(current, cur_dl_url, cur_source_url)
                if browser_res is not None:
                    result = browser_res

            final_path = str(result.get("path") or "").strip()
            attempts = int(result.get("attempts") or MAX_DOWNLOAD_ATTEMPTS)
            if result.get("ok") and final_path and self._verify_video(final_path)[0]:
                self._mark_job_done(
                    job_id,
                    final_path,
                    attempts=attempts,
                    download_url=str(result.get("download_url") or cur_dl_url),
                    source_url=cur_source_url,
                    network_worker=str(current.get("network_worker") or ""),
                    was_running=(current.get("status") == "running"),
                )
                self._notify_changed()
                return {
                    "ok": True,
                    "job_id": job_id,
                    "status": "done",
                    "path": final_path,
                    "attempts": attempts,
                    "error": "",
                }

            err = str(result.get("error") or "Không tải lại được video sau 3 lần thử.")[:400]
            self._set_network_fields(
                job_id,
                status="download_failed",
                download_attempts=max(attempts, MAX_DOWNLOAD_ATTEMPTS),
                download_error=err,
                phase="Tải video thất bại — bấm Tải lại",
                error=err,
            )
            self._notify_changed()
            return {
                "ok": False,
                "job_id": job_id,
                "status": "download_failed",
                "path": "",
                "attempts": max(attempts, MAX_DOWNLOAD_ATTEMPTS),
                "error": err,
            }

        if sync:
            return _execute()

        def _guarded() -> None:
            try:
                _execute()
            except Exception as error:  # lỗi lạ ở luồng nền: không để cảnh kẹt mãi ở "đang tải lại"
                message = f"Không tải lại được video ({type(error).__name__}). Bấm Tải lại để thử lần nữa."
                self._set_network_fields(job_id, status="download_failed", download_error=message, error=message,
                                         phase="Tải video thất bại — bấm Tải lại")
                self._notify_changed()

        th = threading.Thread(target=_guarded, name=f"muse-net-redl-{job_id[:8]}", daemon=True)
        th.start()
        return {"ok": True, "started": True, "job_id": job_id, "status": "downloading"}

    def resume_missing_downloads(self, background: bool = True) -> dict[str, Any]:
        """Khôi phục các video Muse Network bị thiếu/lỗi tải khi khởi động lại app (KHÔNG gửi lại prompt)."""
        targets = self._find_missing_downloads()
        if not targets:
            return {"ok": True, "started": False, "checked": 0, "count": 0, "restored": [], "failed": []}

        def _run() -> dict[str, Any]:
            restored: list[str] = []
            failed: list[dict[str, str]] = []
            for job in targets:
                if self._stop.is_set() or self._closing:
                    break
                try:
                    res = self.redownload_job(job["id"], sync=True)
                    if res.get("ok"):
                        restored.append(job["id"])
                    else:
                        failed.append({"job_id": job["id"], "error": str(res.get("error") or "")})
                except Exception as exc:
                    failed.append({"job_id": job["id"], "error": str(exc)})
            self._notify_changed()
            return {
                "ok": True,
                "started": False,
                "checked": len(targets),
                "count": len(restored),
                "restored": restored,
                "failed": failed,
            }

        if not background:
            return _run()
        th = threading.Thread(target=_run, name="muse-video-network-resume", daemon=True)
        with self._lock:
            self._resume_thread = th
        th.start()
        return {
            "ok": True,
            "started": True,
            "queued": len(targets),
            "job_ids": [j["id"] for j in targets],
        }

    # ---- Vòng lặp đợt & thực thi từng đợt ---------------------------------------------------------------------------

    def _worker_loop(
        self,
        initial_wave: list[dict[str, Any]],
        agent_count: int,
        duration: int | float,
        aspect: str,
        headless: bool,
        automatic: bool,
        restricted: bool,
        resume: dict[str, Any] | None = None,
    ) -> None:
        current_wave = initial_wave
        final_phase = ""
        wave_target_total = len(initial_wave)
        wave_done_total = 0
        wave_had_incomplete = False
        try:
            while current_wave and not self._stop.is_set() and not self._closing:
                with self._lock:
                    self._wave_count += 1
                    self._current_job_ids = [j["id"] for j in current_wave]
                    self._active_job_ids = [j["id"] for j in current_wave]
                    self._updated_at = time.time()
                self._notify_changed()

                outcome = self._run_wave(
                    current_wave,
                    agent_count=agent_count,
                    duration=duration,
                    aspect=aspect,
                    headless=headless,
                    automatic=automatic,
                    **({"resume": resume} if resume else {}),
                )
                self._notify_changed()

                if self._stop.is_set() or self._closing:
                    break

                # Xong hoàn toàn đợt hiện tại rồi mới quyết định đợt tiếp theo ("khi nào đủ N video tải về rồi thì mới sang cái mới").
                status = outcome.get("status", "")
                if status == "no_account":
                    break

                done_count = len(outcome.get("done") or [])
                wave_done_total += done_count
                failover_ids = list(outcome.get("failover_ids") or [])

                if status == "main_quota" and failover_ids:
                    if outcome.get("needs_review") or outcome.get("download_failed"):
                        wave_had_incomplete = True
                    next_wave = self._pick_waiting_jobs(agent_count, job_ids=failover_ids)
                    if next_wave and self._pick_account(next_wave) is not None:
                        with self._lock:
                            for j in next_wave:
                                jid = str(j["id"])
                                if jid not in self._prev_durations:
                                    self._prev_durations[jid] = j.get("duration", 0)
                        current_wave = next_wave
                        continue
                    note = (
                        f"Đợt hiện tại mới tải xong {wave_done_total}/{wave_target_total} video — "
                        "không còn tài khoản Muse khả dụng để chuyển tiếp, dừng lại để bạn kiểm tra."
                    )
                    final_phase = note
                    with self._lock:
                        self._last_note = note
                        self._phase = note
                        self._updated_at = time.time()
                    break

                all_downloaded = (
                    status == "done"
                    and done_count == len(current_wave)
                    and not outcome.get("needs_review")
                    and not outcome.get("download_failed")
                    and not wave_had_incomplete
                )
                if not all_downloaded:
                    shown_done = wave_done_total if wave_had_incomplete else done_count
                    shown_total = wave_target_total if wave_had_incomplete else len(current_wave)
                    note = (
                        f"Đợt hiện tại mới tải xong {shown_done}/{shown_total} video — "
                        "dừng lại, chưa chuyển sang đợt mới để bạn kiểm tra."
                    )
                    final_phase = note
                    with self._lock:
                        self._last_note = note
                        self._phase = note
                        self._updated_at = time.time()
                    break

                if restricted:
                    break

                # Chế độ tự động liên tục: CHỈ lấy đợt kế tiếp SAU KHI đủ 100% video đợt hiện tại đã tải về & xác minh.
                next_wave = self._pick_waiting_jobs(agent_count, job_ids=self._pool_ids)
                if not next_wave:
                    break
                if self._pick_account(next_wave) is None:
                    with self._lock:
                        self._last_note = "Không còn tài khoản Muse khả dụng cho đợt tiếp theo."
                        self._updated_at = time.time()
                    break
                with self._lock:
                    for j in next_wave:
                        jid = str(j["id"])
                        if jid not in self._prev_durations:
                            self._prev_durations[jid] = j.get("duration", 0)
                current_wave = next_wave
                wave_target_total = len(next_wave)
                wave_done_total = 0
                wave_had_incomplete = False
        except Exception as exc:
            _LOG.exception("MuseVideoNetworkRunner worker loop failed: %s", exc)
            with self._lock:
                self._last_error = str(exc)[:400]
                self._updated_at = time.time()
        finally:
            try:
                self._reserve(self._pool_ids, False)
            except Exception as exc:
                _LOG.warning("Không trả được cảnh về hàng đợi: %s", exc)
            with self._lock:
                self._pool_ids = None
                self._running = False
                self._current_job_ids = []
                self._active_job_ids = []
                self._wave_duration = 0
                self._current_account_id = ""
                self._current_account_email = ""
                if self._stop.is_set():
                    self._phase = "Đã dừng Muse Network"
                elif final_phase:
                    self._phase = final_phase
                else:
                    self._phase = "Đã xong đợt Muse Network"
                self._updated_at = time.time()
            self._notify_changed()

    def _run_wave(
        self,
        wave: list[dict[str, Any]],
        agent_count: int,
        duration: int | float = 0,
        aspect: str = "",
        headless: bool = False,
        automatic: bool = True,
        resume: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Thực thi trọn vẹn MỘT đợt Muse Network trên một tài khoản Muse trong Đoạn chat chính.

        `resume`: đợt đã gửi từ trước (xem `resume_batch`) — chỉ theo dõi và tải video, không gửi prompt."""
        if not wave:
            return {"status": "empty", "done": [], "download_failed": [], "needs_review": [], "failover_ids": []}

        eff_duration = duration if duration else self._wave_duration
        with self._lock:
            if eff_duration:
                self._wave_duration = eff_duration
            for j in wave:
                jid = str(j["id"])
                if jid not in self._prev_durations:
                    self._prev_durations[jid] = j.get("duration", 0)

        account = self._account_for_job(wave[0]) if resume else self._pick_account(wave)
        if account is None:
            msg = "Không có tài khoản Muse khả dụng (hết lượt, bị chặn tạo video hoặc đang tắt)."
            refunds_by_account: dict[str, float] = {}
            restored_durations: dict[str, int | float] = {}
            with self._lock:
                self._last_error = msg
                self._phase = msg
                self._active_job_ids = []
                self._updated_at = time.time()
                for j in wave:
                    jid = str(j["id"])
                    deducted = self._deducted_costs.pop(jid, None)
                    if deducted is not None:
                        acc_id, cost = deducted
                        if acc_id and cost:
                            refunds_by_account[acc_id] = refunds_by_account.get(acc_id, 0.0) + float(cost)
                    prev_dur = self._prev_durations.pop(jid, j.get("duration", 0))
                    restored_durations[jid] = _safe_normal_duration(prev_dur)
            for j in wave:
                jid = str(j["id"])
                restored_dur = restored_durations[jid]
                self._set_network_fields(
                    jid,
                    network_mode=0,
                    duration=restored_dur,
                    phase="Chờ tài khoản Muse khả dụng",
                )
                j["network_mode"] = 0
                j["duration"] = restored_dur
            if refunds_by_account and hasattr(self.store, "connect"):
                with self.store.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for acc_id, refund_amount in refunds_by_account.items():
                        db.execute("UPDATE accounts SET budget=budget+? WHERE id=?", (refund_amount, acc_id))
            return {"status": "no_account", "done": [], "download_failed": [], "needs_review": [], "failover_ids": []}

        with self._lock:
            self._current_account_id = str(account["id"])
            self._current_account_email = str(account.get("email") or "")
            self._phase = f"Mở Đoạn chat chính ({self._current_account_email or account['id'][:8]})"
            self._updated_at = time.time()

        self._mark_wave_running(wave, account, duration=eff_duration)
        with self._lock:
            self._active_job_ids = [str(j["id"]) for j in wave]

        eff_aspect = str(aspect or "").strip()
        if not eff_aspect:
            eff_aspect = next((str(j.get("aspect") or "").strip() for j in wave if str(j.get("aspect") or "").strip()), "")

        wave_scenes = self._wave_scene_numbers(wave)
        scenes_spec = [(scene_num, muse_network.strip_prompt_spec(j.get("prompt"))) for scene_num, j in wave_scenes]
        batch_prompt = muse_network.build_video_batch_prompt(
            scenes_spec, agent_count, eff_duration or DEFAULT_DURATION, eff_aspect
        )
        marker = prompt_marker(batch_prompt)
        item_marker = re.sub(r"\s+", " ", str(scenes_spec[0][1] if scenes_spec else "")).strip()[:40]

        scene_to_job = {scene_num: j for scene_num, j in wave_scenes}
        expected_scene_nums = [scene_num for scene_num, _ in wave_scenes]
        resolved_scenes: set[int] = set()
        resolved_job_ids: set[str] = set()
        downloaded_keys: set[str] = set()
        if resume:
            marker, item_marker = str(resume.get("marker") or ""), str(resume.get("item_marker") or "")
            by_id = {str(j["id"]): j for j in wave}
            scene_to_job = {int(num): by_id[job_id] for num, job_id in resume["jobs"].items()}
            # Giữ đủ số cảnh của cả đợt để thẻ video của cảnh đã xong không bị tính nhầm cho cảnh còn thiếu.
            expected_scene_nums = sorted(int(num) for num in resume["scenes"])
            resolved_scenes.update(num for num in expected_scene_nums if num not in scene_to_job)
        done_ids: list[str] = []
        download_failed_ids: list[str] = []
        needs_review_ids: list[str] = []
        failover_ids: list[str] = []

        browser = None
        browser_alive = True
        temp_dir = Path(tempfile.mkdtemp(prefix="muse_net_wave_"))

        try:
            # 1. Mở Đoạn chat chính (side_chat=False, browser.new_chat())
            try:
                browser = self._acquire_browser(wave, account, headless=headless, temp_dir=temp_dir)
            except MuseFailure as err:
                if getattr(err, "unsent", False):
                    self._revert_wave_unsent(wave, str(err))
                    return {
                        "status": "unsent",
                        "account_id": account["id"],
                        "done": [],
                        "download_failed": [],
                        "needs_review": [],
                        "failover_ids": [],
                    }
                self._revert_wave_unsent(wave, f"Không mở được trình duyệt Muse: {err}")
                return {
                    "status": "browser_error",
                    "account_id": account["id"],
                    "done": [],
                    "download_failed": [],
                    "needs_review": [],
                    "failover_ids": [],
                }
            except Exception as exc:
                self._revert_wave_unsent(wave, f"Lỗi mở phiên Muse trước khi gửi: {exc}")
                return {
                    "status": "browser_error",
                    "account_id": account["id"],
                    "done": [],
                    "download_failed": [],
                    "needs_review": [],
                    "failover_ids": [],
                }

            # 2. Kiểm tra trước khi gửi (chỉ chặn captcha/xác minh & ô nhập; KHÔNG kiểm tra hạn mức/credit để N đệ vẫn chạy)
            try:
                if hasattr(browser, "guard"):
                    try:
                        browser.guard()
                    except MuseFailure as guard_err:
                        if guard_err.state == "attention":
                            raise
                        _LOG.info(
                            "Muse Network bỏ qua cảnh báo hạn mức/credit trước khi gửi (%s): %s",
                            account.get("email") or account["id"],
                            guard_err,
                        )
                if hasattr(browser, "named") and browser.named("button", {"Dừng", "Stop"}):
                    if hasattr(browser, "wait_previous"):
                        browser.wait_previous()
                box = browser.composer() if hasattr(browser, "composer") else None
                if hasattr(browser, "composer") and box is None:
                    raise MuseFailure(
                        "Phiên đăng nhập đã hết hạn hoặc ô nhập Muse thay đổi. Chưa gửi.",
                        state="attention",
                        unsent=True,
                    )
                if hasattr(browser, "clear_attachments"):
                    browser.clear_attachments()
                drv = getattr(browser, "driver", None)
                if drv is not None and hasattr(drv, "mark_page_media_baseline"):
                    drv.mark_page_media_baseline()
            except MuseFailure as err:
                self._revert_wave_unsent(wave, str(err))
                return {
                    "status": "unsent",
                    "account_id": account["id"],
                    "done": [],
                    "download_failed": [],
                    "needs_review": [],
                    "failover_ids": [],
                }
            except Exception as exc:
                self._revert_wave_unsent(wave, f"Lỗi chuẩn bị gửi Muse Network: {exc}")
                return {
                    "status": "unsent",
                    "account_id": account["id"],
                    "done": [],
                    "download_failed": [],
                    "needs_review": [],
                    "failover_ids": [],
                }

            # 3. Send-Uncertainty Guard: đánh dấu `submitted=1, send_state='uncertain'` NGAY TRƯỚC khi bấm Enter.
            submit_started = False

            def before_submit() -> None:
                nonlocal submit_started
                submit_started = True
                for j in wave:
                    self._set_network_fields(
                        j["id"],
                        submitted=1,
                        send_state="uncertain",
                        phase=PHASE_SENDING,
                        error="",
                        review_note="",
                    )
                with self._lock:
                    self._phase = PHASE_SENDING
                    self._updated_at = time.time()

            try:
                if resume:
                    submit_started = True
                else:
                    with self._exclusive_ctx(browser):
                        browser.type_and_send(box, batch_prompt, batch_prompt, marker, [], before_submit, automatic)
            except MuseFailure as err:
                if getattr(err, "unsent", False):
                    self._revert_wave_unsent(wave, str(err))
                    return {
                        "status": "unsent",
                        "account_id": account["id"],
                        "done": [],
                        "download_failed": [],
                        "needs_review": [],
                        "failover_ids": [],
                    }
                if submit_started:
                    # ĐÃ vượt qua `before_submit()` → TUYỆT ĐỐI không gửi lại!
                    needs_review_ids = self._mark_wave_send_uncertain(wave, browser)
                    return {
                        "status": "uncertain",
                        "account_id": account["id"],
                        "done": [],
                        "download_failed": [],
                        "needs_review": needs_review_ids,
                        "failover_ids": [],
                    }
                # Lỗi khi gõ TRƯỚC `before_submit()` → chắc chắn chưa gửi.
                self._revert_wave_unsent(wave, str(err))
                return {
                    "status": "unsent",
                    "account_id": account["id"],
                    "done": [],
                    "download_failed": [],
                    "needs_review": [],
                    "failover_ids": [],
                }
            except Exception as exc:
                browser_alive = False
                if submit_started:
                    needs_review_ids = self._mark_wave_send_uncertain(wave, browser)
                    return {
                        "status": "uncertain",
                        "account_id": account["id"],
                        "done": [],
                        "download_failed": [],
                        "needs_review": needs_review_ids,
                        "failover_ids": [],
                    }
                self._revert_wave_unsent(wave, f"Lỗi trước khi gửi: {exc}")
                return {
                    "status": "unsent",
                    "account_id": account["id"],
                    "done": [],
                    "download_failed": [],
                    "needs_review": [],
                    "failover_ids": [],
                }

            # Xác nhận đã gửi thành công!
            seen_chat_url = self._current_url(browser)
            for j in wave:
                sent_fields: dict[str, Any] = {
                    "submitted": 1,
                    "send_state": "sent",
                    "phase": PHASE_GENERATING,
                    "error": "",
                }
                if seen_chat_url.startswith("https://"):
                    sent_fields["source_url"] = seen_chat_url
                    j["source_url"] = seen_chat_url
                self._set_network_fields(j["id"], **sent_fields)
            with self._lock:
                self._phase = PHASE_GENERATING
                self._updated_at = time.time()
            self._notify_changed()

            wave_info = {k: v for k, v in resume.items() if k != "jobs"} if resume else {
                "marker": marker, "item_marker": item_marker, "account_id": str(account["id"]), "agent_count": agent_count,
                "duration": eff_duration, "aspect": eff_aspect,
                "scenes": {str(num): str(j["id"]) for num, j in scene_to_job.items()},
            }
            self._save_last_wave(wave_info)

            # 4. Theo dõi kết quả, kiểm tra hạn mức đệ vs tài khoản chính, và TẢI NGAY từng video sẵn sàng.
            try:
                eff_dur_val = float(eff_duration or DEFAULT_DURATION)
            except (TypeError, ValueError):
                eff_dur_val = float(DEFAULT_DURATION)
            wave_timeout = float(
                self.WAVE_TIMEOUT_30S_SECONDS if eff_dur_val >= 15 else self.WAVE_TIMEOUT_SECONDS
            )
            deadline = time.monotonic() + wave_timeout
            stable_ticks = 0
            last_sig: Any = None
            last_wait_phase = ""
            latest_unmatched_entries: list[dict[str, Any]] = []
            latest_ambiguous_entries: list[dict[str, Any]] = []
            latest_ambiguous_scenes: set[int] = set()
            subagent_logged = False
            reply_finished = False

            # Chế độ xếp hàng theo đệ (mặc định tắt): đệ nào xong và tải xong thì giao ngay cảnh kế tiếp
            # cùng thời lượng & tỉ lệ, gửi vào cùng đoạn chat. Đợt vẫn kết thúc khi đủ mọi cảnh.
            queue_on = bool(self.get_settings().get("queue_per_worker"))

            def _send_follow(worker_label: str) -> None:
                nonlocal deadline
                if not queue_on or not self._follow_allowed or self._stop.is_set() or self._closing:
                    return
                # Thời lượng theo lựa chọn Muse Network như cả đợt, nên không so với thời lượng thường lưu ở cảnh.
                picks = [
                    j for j in self._pick_waiting_jobs(50, job_ids=self._pool_ids)
                    if str(j.get("aspect") or "").strip() in ("", eff_aspect)
                ]
                if not picks:
                    return
                job_f = picks[0]
                self._mark_wave_running([job_f], account, duration=eff_duration)
                scene_no = max(expected_scene_nums) + 1
                text = muse_network.build_followup_prompt(
                    "video", (scene_no, muse_network.strip_prompt_spec(job_f.get("prompt"))), worker_label, eff_aspect,
                    eff_duration or DEFAULT_DURATION,
                )
                wave.append(job_f)
                scene_to_job[scene_no] = job_f
                expected_scene_nums.append(scene_no)
                box_f = browser.composer()
                sent_f = {"v": False}

                def _before_f() -> None:
                    sent_f["v"] = True
                    self._set_network_fields(
                        str(job_f["id"]), submitted=1, send_state="uncertain", phase=PHASE_SENDING, error=""
                    )

                try:
                    if not box_f:
                        raise MuseFailure("Không thấy ô nhập Muse để giao việc tiếp.", unsent=True)
                    with self._exclusive_ctx(browser):
                        browser.type_and_send(box_f, text, text, prompt_marker(text), [], _before_f, automatic)
                except Exception as exc:
                    if not sent_f["v"]:
                        # Chưa bấm gửi: trả cảnh về hàng đợi, không tính là cảnh của đợt này.
                        wave.remove(job_f)
                        scene_to_job.pop(scene_no, None)
                        expected_scene_nums.remove(scene_no)
                        self._revert_wave_unsent([job_f], str(exc)[:200])
                    else:
                        # Đã bấm gửi nhưng chưa rõ: KHÔNG gửi lại, đánh dấu cần kiểm tra.
                        expected_scene_nums.remove(scene_no)
                        self._mark_wave_send_uncertain([job_f], browser)
                    return
                self._set_network_fields(
                    str(job_f["id"]), submitted=1, send_state="sent", phase=PHASE_GENERATING, error=""
                )
                wave_info["scenes"][str(scene_no)] = str(job_f["id"])
                self._save_last_wave(wave_info)
                with self._lock:
                    self._active_job_ids.append(str(job_f["id"]))
                deadline = max(deadline, time.monotonic() + wave_timeout)
                self._notify_changed()

            last_remind = watch_started = time.monotonic()
            wave_seen = not resume

            def _remind(missing: list[int]) -> bool:
                """Giục các đệ trong đúng đoạn chat của đợt. Lỗi thì bỏ qua, nhịp sau giục lại."""
                text = muse_network.build_video_reminder(missing)
                try:
                    with self._exclusive_ctx(browser):
                        box_r = browser.composer()
                        if not box_r:
                            return False
                        browser.type_and_send(box_r, text, text, prompt_marker(text), [], lambda: None, True)
                    return True
                except Exception as exc:
                    _LOG.info("Muse Network chưa giục được đệ: %s", exc)
                    return False

            while time.monotonic() < deadline and not self._stop.is_set() and not self._closing:
                cur_url = self._current_url(browser)
                if cur_url.startswith("https://") and cur_url != seen_chat_url:
                    seen_chat_url = cur_url
                    for s_num, j in scene_to_job.items():
                        if s_num not in resolved_scenes:
                            j["source_url"] = seen_chat_url
                            self._set_network_fields(j["id"], source_url=seen_chat_url)

                clicked_approvals = self._click_network_approvals(browser)
                interacted = False
                if clicked_approvals > 0:
                    stable_ticks = 0
                    interacted = True
                    _LOG.info("Muse Network tự bấm Chấp nhận (%d thẻ video)", clicked_approvals)

                polled = self._poll_video_wave(browser, marker, item_marker)
                wave_seen = wave_seen or bool(polled.get("found"))
                if not wave_seen and time.monotonic() - watch_started >= self.RESUME_FIND_SECONDS:
                    break
                videos = [v for v in (polled.get("videos") or []) if isinstance(v, dict)]
                tail = str(polled.get("tail") or "")
                working = bool(polled.get("working", False))
                async_active = self._is_async_network_in_progress(tail)
                waiting_choice = muse_network.scenes_waiting_choice(tail) - resolved_scenes
                handoff_wait = bool(waiting_choice) or self._mentions_handoff_confirmation(tail)
                approval_wait = self._mentions_main_chat_approval(tail)

                # 4a. Tải ngay mọi video đã sẵn sàng khớp đúng Cảnh số N trước khi xét hạn mức cho các cảnh còn lại.
                ready_entries = [v for v in videos if v.get("ready")]
                if ready_entries:
                    parsed = muse_network.parse_labeled_media_results(
                        ready_entries, expected_scene_nums, kind="video"
                    )
                    matched, workers, amb_scenes, unmatched_list, amb_list = _unpack_labeled_results(
                        parsed, expected_scene_nums
                    )
                    latest_unmatched_entries = unmatched_list
                    latest_ambiguous_entries = amb_list
                    latest_ambiguous_scenes = amb_scenes

                    for scene_num, entry in matched.items():
                        if scene_num in resolved_scenes or scene_num not in scene_to_job:
                            continue
                        if scene_num in amb_scenes:
                            continue
                        card_key = str(entry.get("key") or entry.get("src") or "").strip()
                        if card_key and card_key in downloaded_keys:
                            continue

                        job = scene_to_job[scene_num]
                        worker_label = workers.get(scene_num) or _extract_worker_from_text(
                            f"{entry.get('context', '')} {entry.get('label', '')}"
                        )
                        dl_url = self._best_download_url(entry)
                        persist_source = seen_chat_url if seen_chat_url.startswith("https://") else str(job.get("source_url") or "")

                        # Lưu ngay `download_url`, `source_url` (`chat_url`), `network_worker` trước khi tải!
                        self._set_network_fields(
                            job["id"],
                            network_mode=1,
                            network_worker=worker_label,
                            download_url=dl_url,
                            source_url=persist_source,
                            phase=f"Đang tải video Cảnh {scene_num:03d}...",
                            download_error="",
                        )
                        job["download_url"] = dl_url
                        job["source_url"] = persist_source
                        job["network_worker"] = worker_label

                        entry_with_marker = {**entry, "marker": marker}
                        dl_res = self._download_video_for_job(
                            job, entry_with_marker, browser=browser, scene_num=scene_num
                        )
                        attempts = int(dl_res.get("attempts") or 1)
                        final_path = str(dl_res.get("path") or "").strip()
                        job_id = str(job["id"])

                        if dl_res.get("ok") and final_path and self._verify_video(final_path)[0]:
                            self._mark_job_done(
                                job_id,
                                final_path,
                                attempts=attempts,
                                download_url=str(dl_res.get("download_url") or dl_url),
                                source_url=persist_source,
                                network_worker=worker_label,
                                was_running=True,
                            )
                            resolved_scenes.add(scene_num)
                            resolved_job_ids.add(job_id)
                            if card_key:
                                downloaded_keys.add(card_key)
                            done_ids.append(job_id)
                            with self._lock:
                                self._completed_count += 1
                                self._active_job_ids = [jid for jid in self._active_job_ids if jid != job_id]
                                self._updated_at = time.time()
                        else:
                            dl_err = str(dl_res.get("error") or "Không tải được video sau 3 lần thử.")[:400]
                            self._set_network_fields(
                                job_id,
                                status="download_failed",
                                download_attempts=max(attempts, MAX_DOWNLOAD_ATTEMPTS),
                                download_error=dl_err,
                                phase="Tải video thất bại — bấm Tải lại",
                                error=dl_err,
                            )
                            resolved_scenes.add(scene_num)
                            resolved_job_ids.add(job_id)
                            if card_key:
                                downloaded_keys.add(card_key)
                            download_failed_ids.append(job_id)
                            with self._lock:
                                self._failed_count += 1
                                self._deducted_costs.pop(job_id, None)
                                self._prev_durations.pop(job_id, None)
                                self._active_job_ids = [jid for jid in self._active_job_ids if jid != job_id]
                                self._updated_at = time.time()
                        self._notify_changed()
                        _send_follow(worker_label)

                # Tất cả cảnh trong đợt đã có kết quả rõ ràng!
                if len(resolved_scenes) >= len(expected_scene_nums):
                    reply_finished = True
                    break

                # 4b. Kiểm tra hạn mức CHỈ khi Muse khẳng định RÕ RÀNG tài khoản chính hoặc toàn bộ đệ đã hết lượt
                # (`is_explicit_main_quota_text`) và không còn đang chạy / chờ xác nhận đổi đệ; KHÔNG dùng banner/quota_notice!
                tail_quota = _normalize_quota_kind(muse_network.classify_network_quota_text(tail))
                explicit_main_quota = (
                    tail_quota == "main_quota"
                    and not resume  # đợt cũ đã gửi: không chuyển sang tài khoản khác vì sẽ tạo lại lần nữa
                    and not working
                    and not async_active
                    and not handoff_wait
                    and muse_network.is_explicit_main_quota_text(tail)
                )

                if explicit_main_quota:
                    q_until = float(quota_reset(tail) or 0.0)
                    when = time.strftime("%d/%m", time.localtime(q_until)) if q_until else ""
                    q_msg = (
                        f"Tài khoản Muse chính hết hạn mức tạo video{f' (đặt lại {when})' if when else ''}. "
                        "Chuyển các cảnh chưa xong sang tài khoản khác."
                    )
                    self.store.mark_limited(account["id"], q_until, q_msg)
                    failover_ids = self._failover_unfinished(
                        wave,
                        resolved_job_ids,
                        account,
                        q_msg,
                        rejected_before_gen=(len(done_ids) == 0 and len(download_failed_ids) == 0),
                    )
                    with self._lock:
                        self._main_quota_failovers += 1
                        self._last_note = q_msg
                        self._phase = q_msg
                        self._updated_at = time.time()
                    return {
                        "status": "main_quota",
                        "account_id": account["id"],
                        "done": done_ids,
                        "download_failed": download_failed_ids,
                        "needs_review": needs_review_ids,
                        "failover_ids": failover_ids,
                    }

                if tail_quota == "subagent_quota":
                    # Một đệ hết lượt: TUYỆT ĐỐI KHÔNG gọi `store.mark_limited(account["id"])`, tiếp tục chờ Muse!
                    if not subagent_logged:
                        _LOG.info("%s (tài khoản %s)", NOTE_SUBAGENT_QUOTA, account.get("email") or account["id"])
                        subagent_logged = True
                        with self._lock:
                            self._subagent_quota_events += 1
                    if working:
                        stable_ticks = 0

                # Cập nhật trạng thái chờ rõ ràng cho người dùng.
                # KHÔNG tự bấm câu hỏi đổi đệ — để người dùng tự xác nhận trong Chrome!
                update_note = False
                if handoff_wait:
                    wait_phase = (
                        "Muse đang hỏi xác nhận đổi đệ — hãy bấm xác nhận trong Chrome "
                        f"(đã tải {len(done_ids)}/{len(expected_scene_nums)} video)..."
                    )
                    update_note = True
                elif approval_wait:
                    wait_phase = PHASE_APPROVAL_WAIT
                    update_note = True
                elif tail_quota == "subagent_quota":
                    wait_phase = NOTE_SUBAGENT_QUOTA
                    update_note = True
                else:
                    wait_phase = (
                        f"Đang chờ các đệ trả video ({len(done_ids)}/{len(expected_scene_nums)} đã tải)..."
                    )

                if wait_phase != last_wait_phase:
                    last_wait_phase = wait_phase
                    with self._lock:
                        self._phase = wait_phase
                        if update_note:
                            self._last_note = wait_phase
                        self._updated_at = time.time()
                    for s_num, j in scene_to_job.items():
                        if s_num not in resolved_scenes:
                            self._set_network_fields(j["id"], phase=wait_phase)
                    self._notify_changed()

                # 4c. TUYỆT ĐỐI KHÔNG thoát sớm khi chưa thấy đủ N thẻ video (`len(ready_entries) < len(expected_scene_nums)`),
                # kể cả khi chữ Muse nhắc "chưa tạo được video" / "lỗi đệ lẻ" — giữ nguyên phiên chờ các đệ sản xuất xong!
                # Chỉ kết thúc trước khi đủ `resolved_scenes` khi ĐÃ xuất hiện đủ >= N thẻ video thật trên DOM,
                # không còn đang chạy/chờ duyệt/chờ đổi đệ, và đứng yên đủ `STABLE_TICKS_DONE` nhịp liên tiếp.
                all_cards_appeared = (
                    len(ready_entries) >= len(expected_scene_nums)
                    and not async_active
                    and not handoff_wait
                    and not approval_wait
                )
                sig = (
                    len(videos),
                    tuple((str(v.get("key") or ""), bool(v.get("ready")), str(v.get("src") or "")) for v in videos),
                    tail,
                )
                if interacted or working:
                    stable_ticks = 0
                    last_sig = None if interacted else sig
                elif all_cards_appeared:
                    if sig == last_sig:
                        stable_ticks += 1
                    else:
                        stable_ticks = 1
                        last_sig = sig
                    if stable_ticks >= self.STABLE_TICKS_DONE:
                        reply_finished = True
                        break
                else:
                    # Chưa đủ N thẻ video thật trên DOM -> tiếp tục kiên nhẫn chờ trên cùng đoạn chat!
                    stable_ticks = 0
                    last_sig = sig

                # Giục đệ đều đặn. Bỏ qua lúc Muse đang trả lời (gửi chen vào sẽ cắt câu trả lời) hoặc đang chờ người dùng.
                if (
                    automatic
                    and wave_seen
                    and not working
                    and not all_cards_appeared
                    and time.monotonic() - last_remind >= self.REMIND_EVERY_SECONDS
                ):
                    # Cảnh đang chờ người dùng bấm chọn đệ thì giục vô ích. `tail` là cả đoạn trả lời nên
                    # câu hỏi đổi đệ chung chỉ xét ở phần cuối, kẻo một câu cũ chặn giục mãi.
                    missing = [s for s in expected_scene_nums if s not in resolved_scenes and s not in waiting_choice]
                    asking = not waiting_choice and self._mentions_handoff_confirmation(tail[-400:])
                    sent = bool(missing) and not asking and _remind(missing)
                    last_remind = time.monotonic()
                    if sent:
                        with self._lock:
                            self._reminder_count += 1
                            self._last_note = f"Đã giục đệ {self._reminder_count} lần — còn thiếu {len(missing)} video."
                            self._updated_at = time.time()
                        self._notify_changed()

                self._sleep_poll(browser)

            # 5. Xử lý các cảnh còn lại chưa có video hợp lệ sau khi câu trả lời kết thúc (hoặc dừng/hết giờ).
            remaining_scenes = [s for s in expected_scene_nums if s not in resolved_scenes]
            if remaining_scenes:
                has_unmatched_or_ambiguous = bool(latest_unmatched_entries or latest_ambiguous_entries)
                for scene_num in remaining_scenes:
                    job = scene_to_job[scene_num]
                    job_id = str(job["id"])
                    if self._stop.is_set() or self._closing:
                        note = "Đã dừng theo dõi sau khi gửi — bấm «Nhận lại video» để tải video đệ đã làm, không gửi lại."
                    elif not wave_seen:
                        note = NOTE_WAVE_NOT_FOUND
                    elif scene_num in latest_ambiguous_scenes or (reply_finished and has_unmatched_or_ambiguous):
                        note = NOTE_AMBIGUOUS_SCENE
                    else:
                        note = NOTE_MISSING_VIDEO
                    self._set_network_fields(
                        job_id,
                        status="needs_review",
                        phase="Cần kiểm tra",
                        review_note=note,
                        error=note,
                        source_url=seen_chat_url if seen_chat_url.startswith("https://") else str(job.get("source_url") or ""),
                    )
                    needs_review_ids.append(job_id)
                    with self._lock:
                        self._needs_review_count += 1
                        self._deducted_costs.pop(job_id, None)
                        self._prev_durations.pop(job_id, None)
                        self._active_job_ids = [jid for jid in self._active_job_ids if jid != job_id]
                        self._updated_at = time.time()

            return {
                "status": "stopped" if (self._stop.is_set() or self._closing) else "done",
                "account_id": account["id"],
                "done": done_ids,
                "download_failed": download_failed_ids,
                "needs_review": needs_review_ids,
                "failover_ids": failover_ids,
            }
        finally:
            with self._lock:
                self._active_job_ids = []
            self._release_browser(browser, account["id"], alive=browser_alive)
            self._release_account_if_idle(account["id"])
            shutil.rmtree(temp_dir, ignore_errors=True)

    # ---- Tải từng video & xác minh file -----------------------------------------------------------------------------

    def _download_video_for_job(
        self,
        job: dict[str, Any],
        entry: dict[str, Any] | None,
        browser: Any = None,
        scene_num: int | None = None,
    ) -> dict[str, Any]:
        """Tải một video của cảnh vào `<output_folder>/Video/001_<slug>.mp4` (tối đa 3 lần, không ghi đè, không trùng).

        Hỗ trợ:
        1. Tải trực tiếp qua `muse_network.fetch_url_bytes(url)` (kèm cookie trình duyệt nếu có) khi URL là `http(s)://`.
        2. Tải qua trình duyệt (`fetch_blob_to_file` / `fetch_url_to_file` / in-page fetch / `browser.download_card(...)`)
           vào thư mục tạm rồi xác minh bằng `muse_network.verify_media_file(path, "video")` và chuyển vào `Video/`.
        """
        video_dir = self._video_dir()
        eff_scene_num = int(scene_num) if scene_num is not None else int(job.get("ordinal", 0)) + 1
        scene_num = eff_scene_num
        entry = dict(entry or {})
        prompt_text = str(job.get("prompt") or entry.get("label") or f"canh_{scene_num}")
        slug = _slugify_prompt(prompt_text)

        # Không nhân bản nếu tác vụ đã có sẵn file hợp lệ trong thư mục Video/.
        existing_out = str(job.get("output") or "").strip()
        if existing_out:
            existing_path = Path(existing_out)
            try:
                same_dir = existing_path.is_file() and existing_path.parent.resolve() == video_dir.resolve()
            except OSError:
                same_dir = False
            if same_dir and self._verify_video(existing_path)[0]:
                return {
                    "ok": True,
                    "path": str(existing_path),
                    "attempts": int(job.get("download_attempts") or 1),
                    "error": "",
                    "download_url": str(job.get("download_url") or self._best_download_url(entry)),
                    "reused": True,
                }

        candidate_urls = self._collect_candidate_urls(job, entry)
        raw_src = str(entry.get("src") or entry.get("videoSrc") or "").strip()
        blob_url = raw_src if raw_src.lower().startswith("blob:") else ""
        best_url = candidate_urls[0] if candidate_urls else str(job.get("download_url") or "")

        tmp_root = Path(tempfile.mkdtemp(prefix=f"muse_net_dl_{scene_num:03d}_"))
        attempt_counter = [0]
        last_error = [""]

        def _attempt_fetch(part_path: Path | None = None) -> Any:
            attempt_counter[0] += 1
            cur_attempt = attempt_counter[0]
            try:
                self._set_network_fields(job["id"], download_attempts=cur_attempt)
            except Exception:
                pass

            attempt_dir = tmp_root / f"try_{cur_attempt}_{uuid.uuid4().hex[:6]}"
            attempt_dir.mkdir(parents=True, exist_ok=True)

            # Chiến lược 1: Direct HTTP qua `muse_network.fetch_url_bytes(url)` (kèm cookie trình duyệt nếu có).
            cookie_hdr, cookie_list, referer = _browser_cookies_and_referer(browser)
            for url in candidate_urls:
                try:
                    payload = self._call_fetch_url_bytes(
                        url,
                        cookie_header=cookie_hdr,
                        cookie_list=cookie_list,
                        referer=referer,
                    )
                    if isinstance(payload, tuple) and payload and isinstance(payload[0], (bytes, bytearray)):
                        raw_bytes = bytes(payload[0])
                        if raw_bytes:
                            return raw_bytes
                    elif isinstance(payload, (bytes, bytearray)) and len(payload) > 0:
                        return bytes(payload)
                    elif isinstance(payload, (str, Path)) and Path(payload).is_file():
                        return Path(payload)
                except Exception as exc:
                    last_error[0] = f"HTTP {url[:60]}: {exc}"

            # Chiến lược 2: Trình duyệt tải trực tiếp (Playwright authenticated fetch / blob fetch / in-page fetch).
            if browser is not None:
                drv = getattr(browser, "driver", None)
                if drv is not None:
                    if blob_url and hasattr(drv, "fetch_blob_to_file"):
                        try:
                            blob_tmp = attempt_dir / f"blob_{scene_num:03d}.mp4"
                            if drv.fetch_blob_to_file(blob_url, blob_tmp) and blob_tmp.is_file() and blob_tmp.stat().st_size > 0:
                                return blob_tmp
                        except Exception as exc:
                            last_error[0] = f"Blob fetch: {exc}"

                    if hasattr(drv, "fetch_url_to_file"):
                        for url in candidate_urls:
                            try:
                                pw_tmp = attempt_dir / f"pw_{scene_num:03d}.mp4"
                                if drv.fetch_url_to_file(url, pw_tmp) and pw_tmp.is_file() and pw_tmp.stat().st_size > 0:
                                    return pw_tmp
                            except Exception as exc:
                                last_error[0] = f"Browser fetch: {exc}"

                    in_page_urls = ([blob_url] if blob_url else []) + candidate_urls
                    if in_page_urls and hasattr(drv, "execute_async_script"):
                        for url in in_page_urls:
                            try:
                                fetched = drv.execute_async_script(JS_FETCH_VIDEO_B64, url) or {}
                                if isinstance(fetched, dict) and fetched.get("ok") and fetched.get("data"):
                                    raw_bytes = base64.b64decode(fetched["data"])
                                    if raw_bytes:
                                        return raw_bytes
                                if isinstance(fetched, dict) and fetched.get("error"):
                                    last_error[0] = f"In-page fetch: {fetched['error']}"
                            except Exception as exc:
                                last_error[0] = f"In-page fetch: {exc}"

                # Chiến lược 3: Gọi `browser.download_card(...)` tải vào thư mục tạm rồi chuyển vào `Video/`.
                if hasattr(browser, "download_card"):
                    dl_file = self._download_via_browser_card(browser, entry, attempt_dir, last_error)
                    if dl_file is not None and dl_file.is_file() and dl_file.stat().st_size > 0:
                        return dl_file

            raise RuntimeError(last_error[0] or "Không tải được dữ liệu video từ Muse.")

        try:
            # Dùng `muse_network.download_with_retries` tải & xác minh tối đa 3 lần trực tiếp vào `<output_folder>/Video/`,
            # sau đó khử trùng lặp theo nội dung SHA-256 (không ghi đè, không nhân bản).
            dl_outcome = self._invoke_download_with_retries(
                video_dir=video_dir,
                scene_num=scene_num,
                prompt_text=prompt_text,
                attempt_fetch=_attempt_fetch,
                existing_path=existing_out,
            )
            if not dl_outcome.get("ok"):
                return {
                    "ok": False,
                    "path": "",
                    "attempts": max(int(dl_outcome.get("attempts") or attempt_counter[0]), MAX_DOWNLOAD_ATTEMPTS),
                    "error": str(dl_outcome.get("error") or last_error[0] or "Tải video thất bại sau 3 lần thử."),
                    "download_url": best_url,
                }

            produced_path = Path(str(dl_outcome["path"]))
            ok, reason = self._verify_video(produced_path)
            if not ok:
                return {
                    "ok": False,
                    "path": "",
                    "attempts": max(int(dl_outcome.get("attempts") or attempt_counter[0]), MAX_DOWNLOAD_ATTEMPTS),
                    "error": reason or "File video tải về không mở được.",
                    "download_url": best_url,
                }

            final_path = self._place_verified_video(produced_path, video_dir, scene_num, slug)
            ok_final, reason_final = self._verify_video(final_path)
            if not ok_final:
                return {
                    "ok": False,
                    "path": "",
                    "attempts": max(int(dl_outcome.get("attempts") or attempt_counter[0]), MAX_DOWNLOAD_ATTEMPTS),
                    "error": reason_final or "File video đích không mở được.",
                    "download_url": best_url,
                }

            return {
                "ok": True,
                "path": str(final_path),
                "attempts": max(1, int(dl_outcome.get("attempts") or attempt_counter[0] or 1)),
                "error": "",
                "download_url": best_url,
            }
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    def _download_via_browser_card(
        self,
        browser: Any,
        entry: dict[str, Any],
        temp_dir: Path,
        last_error: list[str],
    ) -> Path | None:
        card = entry.get("card")
        if card is None and hasattr(browser, "video_cards"):
            try:
                cards = list(browser.video_cards() or [])
            except Exception:
                cards = []
            want_key = str(entry.get("key") or "").strip()
            want_src = str(entry.get("src") or entry.get("videoSrc") or "").strip()
            for cand in cards:
                try:
                    c_key = str(browser.card_key(cand) or "").strip() if hasattr(browser, "card_key") else ""
                    if want_key and c_key == want_key:
                        card = cand
                        break
                    if want_src and c_key == want_src:
                        card = cand
                        break
                except Exception:
                    continue
            if card is None and cards:
                idx = entry.get("index")
                if isinstance(idx, int) and 0 <= idx < len(cards):
                    card = cards[idx]
        if card is None:
            return None

        prev_dl = getattr(browser, "downloads", None)
        try:
            if hasattr(browser, "set_download_directory"):
                browser.set_download_directory(temp_dir)
            files_before = set(temp_dir.iterdir())
            dl_path = browser.download_card(card, files_before, automatic=True, marker=entry.get("marker"))
            if dl_path and Path(dl_path).is_file():
                return Path(dl_path)
        except Exception as exc:
            last_error[0] = f"download_card: {exc}"
        finally:
            if prev_dl is not None and hasattr(browser, "set_download_directory"):
                try:
                    browser.set_download_directory(prev_dl)
                except Exception:
                    pass
        return None

    def _call_fetch_url_bytes(
        self,
        url: str,
        cookie_header: str = "",
        cookie_list: list[dict[str, Any]] | None = None,
        referer: str = "",
    ) -> Any:
        fetch_fn = muse_network.fetch_url_bytes
        headers: dict[str, str] = {
            "Accept": "video/mp4,video/*;q=0.9,application/octet-stream;q=0.8,*/*;q=0.7",
        }
        if referer:
            headers["Referer"] = referer
        if cookie_header:
            headers["Cookie"] = cookie_header

        kwargs: dict[str, Any] = {}
        try:
            sig = inspect.signature(fetch_fn)
            params = sig.parameters
            has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            if "headers" in params or has_varkw:
                kwargs["headers"] = headers
            if "cookies" in params:
                kwargs["cookies"] = cookie_header if cookie_header else (cookie_list or {})
            elif "cookie_header" in params:
                kwargs["cookie_header"] = cookie_header
            if "referer" in params and referer:
                kwargs["referer"] = referer
        except (TypeError, ValueError):
            kwargs = {}
        return fetch_fn(url, **kwargs) if kwargs else fetch_fn(url)

    def _invoke_download_with_retries(
        self,
        *,
        video_dir: Path,
        scene_num: int,
        prompt_text: str,
        attempt_fetch: Any,
        existing_path: str = "",
    ) -> dict[str, Any]:
        """Gọi `muse_network.download_with_retries(..., max_attempts=3, kind='video')` vào `<output_folder>/Video/`."""
        raw_res = muse_network.download_with_retries(
            fetch_fn=attempt_fetch,
            dest_dir=video_dir,
            number=scene_num,
            prompt=prompt_text,
            ext=".mp4",
            kind="video",
            max_attempts=MAX_DOWNLOAD_ATTEMPTS,
            retry_delay=self.DOWNLOAD_RETRY_DELAY,
            existing_path=existing_path,
        )
        return self._normalize_download_result(raw_res, video_dir / f"{scene_num:03d}_{_slugify_prompt(prompt_text)}.mp4")

    def _normalize_download_result(self, raw_res: Any, fallback_path: Path) -> dict[str, Any]:
        if isinstance(raw_res, dict):
            ok = bool(raw_res.get("ok", raw_res.get("success", False)))
            path_val = raw_res.get("path") or raw_res.get("output") or raw_res.get("file") or ""
            if ok and not path_val and fallback_path.is_file():
                path_val = str(fallback_path)
            return {
                "ok": ok and bool(path_val),
                "path": str(path_val or ""),
                "attempts": int(raw_res.get("attempts") or 1),
                "error": str(raw_res.get("error") or raw_res.get("reason") or ""),
            }
        if isinstance(raw_res, (str, Path)):
            p = Path(raw_res)
            return {"ok": p.is_file(), "path": str(p) if p.is_file() else "", "attempts": 1, "error": ""}
        if isinstance(raw_res, tuple):
            if len(raw_res) >= 2 and isinstance(raw_res[0], bool):
                ok = bool(raw_res[0])
                p = str(raw_res[1] or "")
                attempts = int(raw_res[2]) if len(raw_res) >= 3 and isinstance(raw_res[2], int) else 1
                err = str(raw_res[3]) if len(raw_res) >= 4 else ("" if ok else p)
                return {"ok": ok, "path": p if ok else "", "attempts": attempts, "error": err}
            if len(raw_res) >= 2 and isinstance(raw_res[0], (str, Path)):
                p = Path(raw_res[0])
                attempts = int(raw_res[1]) if isinstance(raw_res[1], int) else 1
                return {"ok": p.is_file(), "path": str(p) if p.is_file() else "", "attempts": attempts, "error": ""}
        if fallback_path.is_file():
            return {"ok": True, "path": str(fallback_path), "attempts": 1, "error": ""}
        return {"ok": False, "path": "", "attempts": MAX_DOWNLOAD_ATTEMPTS, "error": "Tải video thất bại."}

    def _place_verified_video(self, staged_path: Path, video_dir: Path, scene_num: int, slug: str) -> Path:
        """Di chuyển file video đã xác minh vào `<output_folder>/Video/001_<slug>.mp4` — KHÔNG ghi đè, KHÔNG trùng."""
        video_dir.mkdir(parents=True, exist_ok=True)
        staged_path = Path(staged_path)
        prefix = f"{scene_num:03d}_"
        staged_size = staged_path.stat().st_size
        staged_hash = _sha256_file(staged_path)

        with self._file_lock:
            # 1. Nếu `staged_path` đã nằm sẵn trong `video_dir` với đúng tiền tố 3 chữ số (vd. do helper tự ghi).
            try:
                already_in_dir = staged_path.parent.resolve() == video_dir.resolve()
            except OSError:
                already_in_dir = False

            # 2. Chống nhân bản: nếu trong `Video/` đã có file cùng tiền tố cảnh & giống hệt từng byte và mở được -> giữ nguyên!
            for existing in sorted(video_dir.glob(f"{prefix}*.mp4")):
                try:
                    if existing.resolve() == staged_path.resolve():
                        continue
                    if not existing.is_file() or existing.stat().st_size != staged_size:
                        continue
                    if _sha256_file(existing) == staged_hash and self._verify_video(existing)[0]:
                        if staged_path.is_file():
                            staged_path.unlink(missing_ok=True)
                        return existing
                except OSError:
                    continue

            if already_in_dir and staged_path.name.startswith(prefix) and staged_path.suffix.lower() == ".mp4":
                return staged_path

            # 3. Cấp phát tên mới bắt đầu bằng `001_<slug>.mp4`, KHÔNG BAO GIỜ ghi đè file đã có.
            candidate = video_dir / f"{scene_num:03d}_{slug}.mp4"
            copy_idx = 2
            while candidate.exists():
                candidate = video_dir / f"{scene_num:03d}_{slug}_{copy_idx}.mp4"
                copy_idx += 1

            shutil.move(str(staged_path), str(candidate))
            return candidate

    def _verify_video(self, path: str | Path) -> tuple[bool, str]:
        p = Path(path)
        if not p.is_file():
            return False, "File video không tồn tại trên đĩa."
        try:
            res = muse_network.verify_media_file(p, "video")
        except Exception as exc:
            return False, str(exc)
        if isinstance(res, tuple):
            ok = bool(res[0])
            err = str(res[1] if len(res) > 1 else "")
            return ok, err
        if isinstance(res, dict):
            ok = bool(res.get("ok"))
            err = str(res.get("error") or res.get("reason") or "")
            return ok, err
        return bool(res), "" if res else "File video bị lỗi hoặc không mở được."

    # ---- Khôi phục tải video qua trình duyệt (không gửi lại prompt) ------------------------------------------------

    def _redownload_via_browser(
        self,
        job: dict[str, Any],
        dl_url: str,
        source_url: str,
    ) -> dict[str, Any] | None:
        account = self._account_for_job(job)
        if account is None and self.browser_factory is None:
            return None

        temp_dir = Path(tempfile.mkdtemp(prefix="muse_net_redl_"))
        browser = None
        browser_alive = True
        try:
            if account is None:
                account = {"id": str(job.get("account_id") or "redownload"), "email": "", "chat_mode": "main"}
            browser = self._acquire_browser([job], account, headless=False, temp_dir=temp_dir, open_new_chat=False)
            entry: dict[str, Any] = {
                "src": dl_url,
                "key": dl_url,
                "label": f"scene_{int(job.get('ordinal', 0)) + 1:03d}.mp4",
            }
            if source_url.startswith("https://") and getattr(browser, "driver", None) is not None:
                try:
                    browser.driver.get(source_url)
                    time.sleep(min(2.0, max(0.05, self.POLL_INTERVAL_SECONDS)))
                except Exception as exc:
                    _LOG.debug("Could not navigate to source_url %s: %s", source_url, exc)
                # Quét lại thẻ video trên trang đã lưu để lấy URL mới nhất nếu link cũ hết hạn (KHÔNG gửi lại prompt!).
                scene_num = int(job.get("ordinal", 0)) + 1
                polled = self._poll_video_wave(browser, prompt_marker(job.get("prompt") or ""))
                ready_entries = [v for v in (polled.get("videos") or []) if isinstance(v, dict) and v.get("ready")]
                if ready_entries:
                    parsed = muse_network.parse_labeled_media_results(ready_entries, [scene_num], kind="video")
                    matched, _, _, _, _ = _unpack_labeled_results(parsed, [scene_num])
                    if scene_num in matched:
                        entry = dict(matched[scene_num])
                        fresh_url = self._best_download_url(entry)
                        if fresh_url:
                            self._set_network_fields(job["id"], download_url=fresh_url)
                            job["download_url"] = fresh_url
            return self._download_video_for_job(job, entry, browser=browser)
        except Exception as exc:
            browser_alive = False
            return {"ok": False, "path": "", "attempts": MAX_DOWNLOAD_ATTEMPTS, "error": str(exc)}
        finally:
            self._release_browser(browser, str(account["id"]) if account else "", alive=browser_alive)
            shutil.rmtree(temp_dir, ignore_errors=True)

    # ---- Truy vấn DOM & trình duyệt ---------------------------------------------------------------------------------

    def _poll_video_wave(self, browser: Any, marker: str, item_marker: str = "") -> dict[str, Any]:
        """Hàm đọc trạng thái đợt video từ DOM Muse (tách riêng để dễ kiểm thử/mock)."""
        driver = getattr(browser, "driver", None)
        if driver is None:
            return {"found": False, "videos": [], "tail": "", "working": False, "quotaText": "", "alerts": ""}
        try:
            if item_marker:
                raw = driver.execute_script(JS_RESULT_VIDEOS_LABELED, marker, "", item_marker) or {}
            else:
                raw = driver.execute_script(JS_RESULT_VIDEOS_LABELED, marker, "") or {}
        except Exception as exc:
            _LOG.debug("JS_RESULT_VIDEOS_LABELED failed: %s", exc)
            return {"found": False, "videos": [], "tail": "", "working": False, "quotaText": "", "alerts": ""}
        if not isinstance(raw, dict):
            return {"found": False, "videos": [], "tail": "", "working": False, "quotaText": "", "alerts": ""}
        videos = list(raw.get("videos") or [])
        tail = str(raw.get("tail") or "")
        return {
            "found": bool(raw.get("found", bool(videos or tail))),
            "videos": videos,
            "tail": tail,
            "working": bool(raw.get("working", False)),
            "quotaText": str(raw.get("quotaText") or ""),
            "alerts": str(raw.get("alerts") or ""),
        }

    def _acquire_browser(
        self,
        wave: list[dict[str, Any]],
        account: dict[str, Any],
        headless: bool,
        temp_dir: Path,
        open_new_chat: bool = True,
    ) -> Any:
        if self.browser_factory is not None:
            browser = self._call_browser_factory(account, headless, temp_dir)
            browser.side_chat = False
            if hasattr(browser, "set_download_directory"):
                try:
                    browser.set_download_directory(temp_dir)
                except Exception:
                    pass
            if open_new_chat and hasattr(browser, "new_chat"):
                browser.new_chat()
            return browser

        if self.engine is None:
            raise MuseFailure("Chưa có bộ điều khiển trình duyệt Muse.", unsent=True)

        # Ép `chat_mode='main'` khi lấy phiên từ Engine để luôn mở Đoạn chat chính (`tab.side_chat = False`).
        main_account = {**account, "chat_mode": "main"}
        tab = self.engine.session(wave[0], main_account, headless, temp_dir)
        tab.side_chat = False
        if hasattr(tab, "set_download_directory"):
            tab.set_download_directory(temp_dir)
        tab.phase = lambda value, w=wave: self._set_wave_phase(w, value)
        tab.url_seen = lambda url, w=wave: self._record_wave_url(w, url)
        if open_new_chat and hasattr(tab, "new_chat"):
            tab.new_chat()
            if hasattr(tab, "session_ready") and not tab.session_ready() and hasattr(tab, "login"):
                tab.login(account)
        return tab

    def _call_browser_factory(self, account: dict[str, Any], headless: bool, temp_dir: Path) -> Any:
        factory = self.browser_factory
        try:
            sig = inspect.signature(factory)
            pos_params = [
                p for p in sig.parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            has_varpos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
            if has_varpos or len(pos_params) >= 3:
                return factory(account, headless, temp_dir)
            if len(pos_params) == 2:
                return factory(account, headless)
            if len(pos_params) == 1:
                return factory(account)
            return factory()
        except (TypeError, ValueError):
            return factory(account, headless, temp_dir)

    def _release_browser(self, browser: Any, account_id: str, alive: bool = True) -> None:
        if browser is None:
            return
        if self.browser_factory is not None:
            if hasattr(browser, "clear_download_directory"):
                try:
                    browser.clear_download_directory()
                except Exception:
                    pass
            return
        if self.engine is None:
            return
        try:
            if not alive and account_id and hasattr(self.engine, "drop_browser"):
                self.engine.drop_browser(account_id, browser)
            elif hasattr(self.engine, "release_tab"):
                self.engine.release_tab(browser)
        except Exception:
            pass

    @staticmethod
    def _exclusive_ctx(browser: Any) -> Any:
        fn = getattr(browser, "exclusive", None)
        if callable(fn):
            return fn()
        return contextlib.nullcontext()

    @staticmethod
    def _current_url(browser: Any) -> str:
        driver = getattr(browser, "driver", None)
        if driver is None:
            return ""
        try:
            return str(getattr(driver, "current_url", "") or "").strip()
        except Exception:
            return ""

    @staticmethod
    def _safe_quota_notice(browser: Any) -> Any:
        fn = getattr(browser, "quota_notice", None)
        if not callable(fn):
            return None
        try:
            return fn()
        except Exception:
            return None

    @staticmethod
    def _click_network_approvals(browser: Any) -> int:
        fn = getattr(muse_network, "click_network_approvals", None)
        if not callable(fn):
            return 0
        try:
            res = fn(browser)
        except Exception as exc:
            _LOG.debug("click_network_approvals failed: %s", exc)
            return 0
        if isinstance(res, dict):
            raw_clicked = res.get("clicked", 0)
            if isinstance(raw_clicked, bool):
                return 1 if raw_clicked else 0
            if isinstance(raw_clicked, (int, float)):
                return max(0, int(raw_clicked))
            return 0
        if isinstance(res, bool):
            return 1 if res else 0
        if isinstance(res, (int, float)):
            return max(0, int(res))
        return 0

    @staticmethod
    def _is_async_network_in_progress(tail: str) -> bool:
        fn = getattr(muse_network, "is_async_network_in_progress", None)
        if not callable(fn):
            return False
        try:
            return bool(fn(tail))
        except Exception as exc:
            _LOG.debug("is_async_network_in_progress failed: %s", exc)
            return False

    @staticmethod
    def _mentions_handoff_confirmation(tail: str) -> bool:
        fn = getattr(muse_network, "mentions_handoff_confirmation", lambda _t: False)
        if not callable(fn):
            return False
        try:
            return bool(fn(tail))
        except Exception as exc:
            _LOG.debug("mentions_handoff_confirmation failed: %s", exc)
            return False

    @staticmethod
    def _is_explicit_refusal(tail: str) -> bool:
        if not str(tail or "").strip():
            return False
        try:
            prob = reply_problem(tail)
        except Exception as exc:
            _LOG.debug("reply_problem failed: %s", exc)
            return False
        if not prob:
            return False
        if isinstance(prob, (tuple, list)):
            region = bool(prob[3]) if len(prob) > 3 else False
            kind = str(prob[5]) if len(prob) > 5 else ""
            return kind in ("refusal",) or region
        if isinstance(prob, dict):
            region = bool(prob.get("region", False))
            kind = str(prob.get("kind") or "")
            return kind in ("refusal",) or region
        region = bool(getattr(prob, "region", False))
        kind = str(getattr(prob, "kind", "") or "")
        return kind in ("refusal",) or region

    @staticmethod
    def _mentions_main_chat_approval(tail: str) -> bool:
        fn = getattr(muse_network, "mentions_main_chat_approval", None)
        if not callable(fn):
            return False
        try:
            return bool(fn(tail))
        except Exception as exc:
            _LOG.debug("mentions_main_chat_approval failed: %s", exc)
            return False

    def _sleep_poll(self, browser: Any) -> None:
        interval = max(0.0, float(self.POLL_INTERVAL_SECONDS))
        if interval <= 0:
            return
        drv = getattr(browser, "driver", None)
        if drv is not None and hasattr(drv, "wait_for_page_push"):
            try:
                if hasattr(drv, "clear_page_push"):
                    drv.clear_page_push()
                drv.wait_for_page_push(min(interval, 1.0))
                return
            except Exception:
                pass
        self._stop.wait(interval)

    # ---- Helpers đọc/ghi Store & chọn tài khoản --------------------------------------------------------------------

    def _get_job(self, job_id: str) -> dict[str, Any] | None:
        getter = getattr(self.store, "get_job", None)
        if callable(getter):
            return getter(job_id)
        detail = getattr(self.store, "job_detail", None)
        if callable(detail):
            try:
                return detail(job_id)
            except ValueError:
                return None
        if hasattr(self.store, "connect"):
            with self.store.connect() as db:
                row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                return dict(row) if row else None
        return None

    def _set_network_fields(self, job_id: str, **fields: Any) -> None:
        setter = getattr(self.store, "set_job_network_fields", None)
        if callable(setter):
            setter(job_id, **fields)
            return
        if not hasattr(self.store, "connect") or not fields:
            return
        allowed = {
            "network_mode", "network_worker", "send_state", "download_url",
            "download_attempts", "download_error", "review_note", "status",
            "phase", "error", "source_url", "submitted", "duration", "output",
        }
        clean = {k: v for k, v in fields.items() if k in allowed}
        if not clean:
            return
        with self.store.connect() as db:
            cols = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
            filtered = {k: v for k, v in clean.items() if k in cols}
            if not filtered:
                return
            filtered["updated"] = time.time()
            assignments = ", ".join(f"{k}=?" for k in filtered)
            db.execute(f"UPDATE jobs SET {assignments} WHERE id=?", (*filtered.values(), job_id))

    def _pick_waiting_jobs(
        self, limit: int, job_ids: list[str] | None = None, with_images: bool = False
    ) -> list[dict[str, Any]]:
        """Cảnh đang chờ theo thứ tự; bỏ cảnh có ảnh tham chiếu (trừ khi `with_images`) vì tin gộp không gửi kèm ảnh được."""
        wanted = max(1, int(limit))
        limit = 10_000  # lọc ảnh trước rồi mới cắt theo số đệ
        picker = getattr(self.store, "network_waiting_jobs", None)
        if callable(picker):
            rows = list(picker(limit, job_ids=job_ids) or [])
        elif hasattr(self.store, "connect"):
            with self.store.connect() as db:
                cols = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
                has_send_state = "send_state" in cols
                guard_sql = " AND COALESCE(send_state,'')!='uncertain'" if has_send_state else ""
                if job_ids:
                    placeholders = ",".join("?" for _ in job_ids)
                    rows = [
                        dict(r)
                        for r in db.execute(
                            f"SELECT * FROM jobs WHERE status='waiting'{guard_sql} AND id IN ({placeholders}) "
                            "ORDER BY ordinal ASC, created ASC, rowid ASC LIMIT ?",
                            (*job_ids, limit),
                        ).fetchall()
                    ]
                else:
                    rows = [
                        dict(r)
                        for r in db.execute(
                            f"SELECT * FROM jobs WHERE status='waiting'{guard_sql} "
                            "ORDER BY created ASC, ordinal ASC, rowid ASC LIMIT ?",
                            (limit,),
                        ).fetchall()
                    ]
        else:
            rows = []

        # Lọc chặt lần cuối: CHỈ nhận `status == 'waiting'` và `send_state != 'uncertain'`.
        filtered = [
            dict(j)
            for j in rows
            if str(j.get("status") or "") == "waiting" and str(j.get("send_state") or "") != "uncertain"
        ]
        if job_ids:
            want_set = set(job_ids)
            filtered = [j for j in filtered if j.get("id") in want_set]
            filtered.sort(key=lambda j: (int(j.get("ordinal", 0)), float(j.get("created", 0.0))))
        if not with_images:
            filtered = [j for j in filtered if not _has_images(j)]
        return filtered[:wanted]

    def _find_missing_downloads(self) -> list[dict[str, Any]]:
        finder = getattr(self.store, "missing_network_video_downloads", None)
        if callable(finder):
            rows = [dict(r) for r in (finder() or [])]
        elif hasattr(self.store, "connect"):
            with self.store.connect() as db:
                cols = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
                if "network_mode" not in cols:
                    return []
                rows = [
                    dict(r)
                    for r in db.execute(
                        """SELECT * FROM jobs
                           WHERE network_mode=1
                             AND (COALESCE(download_url,'')!='' OR source_url LIKE 'https://%')
                             AND status IN ('download_failed','downloading','done')
                           ORDER BY created ASC, ordinal ASC"""
                    ).fetchall()
                ]
        else:
            rows = []

        missing: list[dict[str, Any]] = []
        for job in rows:
            if not int(job.get("network_mode") or 0):
                continue
            dl_url = str(job.get("download_url") or "").strip()
            src_url = str(job.get("source_url") or "").strip()
            if not dl_url and not src_url.startswith("https://"):
                continue
            status = str(job.get("status") or "")
            if status in ("download_failed", "downloading"):
                missing.append(job)
            elif status == "done":
                out = str(job.get("output") or "").strip()
                if not out or not Path(out).is_file() or not self._verify_video(out)[0]:
                    missing.append(job)
        return missing

    def _pick_account(self, wave: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Chọn tài khoản Muse hợp lệ (ưu tiên tài khoản chưa `limited`; nếu hết thì vẫn cho chạy tài khoản `limited` đang bật)."""
        release_fn = getattr(self.store, "release_limits", None)
        if callable(release_fn):
            try:
                release_fn()
            except Exception:
                pass

        failed_ids: set[str] = set()
        for job in wave:
            failed_ids |= _parse_failed_accounts(job.get("failed_accounts"))

        accounts = self._list_accounts()
        preferred: list[dict[str, Any]] = []
        limited_fallback: list[dict[str, Any]] = []
        for acc in accounts:
            acc_id = str(acc.get("id") or "").strip()
            if not acc_id or acc_id in failed_ids:
                continue
            if not bool(acc.get("enabled", 1)):
                continue
            if bool(acc.get("video_blocked", 0)):
                continue
            state = str(acc.get("state") or "ready").strip().lower()
            if state in ("attention", "disabled", "authenticating", "reviewing"):
                continue
            proxy_mode = str(acc.get("proxy_mode") or "default").strip().lower()
            if proxy_mode in ("standby", "briefing"):
                continue
            health = str(acc.get("health") or "").strip().upper()
            if state == "limited" or health == "QUOTA_LIMITED":
                limited_fallback.append(acc)
            else:
                preferred.append(acc)

        candidates = preferred or limited_fallback
        if not candidates:
            return None

        state_rank = {"ready": 0, "new": 1, "checking": 2, "busy": 3, "limited": 4}
        candidates.sort(
            key=lambda a: (
                state_rank.get(str(a.get("state") or "ready").lower(), 5),
                0 if str(a.get("health") or "") == "LIVE" else 1,
                float(a.get("last_used") or 0.0),
            )
        )
        return dict(candidates[0])

    def _account_for_job(self, job: dict[str, Any]) -> dict[str, Any] | None:
        acc_id = str(job.get("account_id") or "").strip()
        if acc_id:
            getter = getattr(self.store, "account", None)
            if callable(getter):
                try:
                    return dict(getter(acc_id))
                except Exception:
                    pass
            for acc in self._list_accounts():
                if str(acc.get("id") or "") == acc_id:
                    return dict(acc)
        return self._pick_account([job])

    def _list_accounts(self) -> list[dict[str, Any]]:
        if hasattr(self.store, "connect"):
            with self.store.connect() as db:
                return [dict(r) for r in db.execute("SELECT * FROM accounts ORDER BY last_used ASC, rowid ASC").fetchall()]
        snap_fn = getattr(self.store, "snapshot", None)
        if callable(snap_fn):
            try:
                snap = snap_fn() or {}
                return [dict(a) for a in (snap.get("accounts") or [])]
            except Exception:
                return []
        return []

    @staticmethod
    def _wave_scene_numbers(wave: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
        """Gán số thứ tự Cảnh (1-based) duy nhất cho mọi tác vụ trong đợt.

        - Nếu mọi `int(j.get("ordinal", 0)) + 1` trong đợt đều khác nhau (và >= 1): giữ nguyên số cảnh thật.
        - Nếu trùng `ordinal` (vd. chọn tác vụ từ nhiều lô khác nhau đều có `ordinal=0`): đánh số tuần tự 1..len(wave)
          để `scene_to_job` luôn ánh xạ đủ 1-1 mọi tác vụ, không bao giờ bị ghi đè hay kẹt ở trạng thái `running`.
        """
        raw_nums = [int(j.get("ordinal", 0)) + 1 for j in wave]
        if len(set(raw_nums)) == len(wave) and all(n >= 1 for n in raw_nums):
            return list(zip(raw_nums, wave))
        return [(idx + 1, job) for idx, job in enumerate(wave)]

    def _mark_wave_running(self, wave: list[dict[str, Any]], account: dict[str, Any], duration: int | float = 0) -> None:
        now = time.time()
        acc_id = str(account["id"])
        eff_dur = duration if duration else self._wave_duration

        if hasattr(self.store, "connect"):
            deducted: list[tuple[str, float]] = []
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                cols = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
                has_net_mode = "network_mode" in cols
                has_review_note = "review_note" in cols
                has_duration = "duration" in cols
                total_cost = 0.0
                for j in wave:
                    job_id = str(j["id"])
                    row = db.execute("SELECT status, cost, duration FROM jobs WHERE id=?", (job_id,)).fetchone()
                    if row is None:
                        continue
                    cur_status = str(row["status"] or "")
                    cur_dur = row["duration"]
                    job_cost = float(row["cost"] if row["cost"] is not None else j.get("cost") or 0.0)
                    with self._lock:
                        if job_id not in self._prev_durations:
                            self._prev_durations[job_id] = cur_dur
                        already_deducted = job_id in self._deducted_costs

                    set_parts = [
                        "status='running'",
                        "account_id=?",
                        "phase=?",
                        "error=''",
                        "updated=?",
                    ]
                    params: list[Any] = [acc_id, "Chuẩn bị gửi Muse Network...", now]
                    if has_net_mode:
                        set_parts.append("network_mode=1")
                    if has_review_note:
                        set_parts.append("review_note=''")
                    if eff_dur and has_duration:
                        set_parts.append("duration=?")
                        params.append(eff_dur)
                    params.append(job_id)
                    db.execute(f"UPDATE jobs SET {', '.join(set_parts)} WHERE id=?", params)

                    if cur_status != "running" and not already_deducted:
                        total_cost += job_cost
                        deducted.append((job_id, job_cost))
                    j["status"] = "running"
                    j["account_id"] = acc_id
                    j["network_mode"] = 1
                    j["cost"] = job_cost
                    if eff_dur:
                        j["duration"] = eff_dur

                cur = db.execute(
                    "UPDATE accounts SET state='busy', detail='Đang chạy Muse Network', budget=budget-?, last_used=? "
                    "WHERE id=? AND state IN ('new','ready','busy','checking','limited')",
                    (total_cost, now, acc_id),
                )
                account_updated = cur.rowcount > 0
            if account_updated and deducted:
                with self._lock:
                    for job_id, job_cost in deducted:
                        self._deducted_costs[job_id] = (acc_id, job_cost)
            return

        for j in wave:
            job_id = str(j["id"])
            with self._lock:
                if job_id not in self._prev_durations:
                    self._prev_durations[job_id] = j.get("duration", 0)
            fields: dict[str, Any] = {
                "status": "running",
                "network_mode": 1,
                "phase": "Chuẩn bị gửi Muse Network...",
                "error": "",
                "review_note": "",
            }
            if eff_dur:
                fields["duration"] = eff_dur
                j["duration"] = eff_dur
            self._set_network_fields(job_id, **fields)
            j["status"] = "running"
            j["account_id"] = acc_id
            j["network_mode"] = 1

    def _revert_wave_unsent(self, wave: list[dict[str, Any]], reason: str) -> None:
        phase = f"Chưa gửi được — đã đưa lại hàng đợi: {reason}"[:300]
        now = time.time()
        refunds_by_account: dict[str, float] = {}
        restored_durations: dict[str, int | float] = {}

        with self._lock:
            for j in wave:
                job_id = str(j["id"])
                deducted = self._deducted_costs.pop(job_id, None)
                if deducted is not None:
                    acc_id, cost = deducted
                    if acc_id and cost:
                        refunds_by_account[acc_id] = refunds_by_account.get(acc_id, 0.0) + float(cost)
                prev_dur = self._prev_durations.pop(job_id, j.get("duration", 0))
                restored_durations[job_id] = _safe_normal_duration(prev_dur)

        if hasattr(self.store, "connect"):
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                cols = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
                has_send_state = "send_state" in cols
                has_net_mode = "network_mode" in cols
                has_duration = "duration" in cols
                has_review_note = "review_note" in cols
                for j in wave:
                    job_id = str(j["id"])
                    restored_dur = restored_durations[job_id]
                    set_parts = [
                        "status='waiting'",
                        "submitted=0",
                        "account_id=NULL",
                        "phase=?",
                        "error=''",
                        "updated=?",
                    ]
                    params: list[Any] = [phase, now]
                    if has_send_state:
                        set_parts.append("send_state='unsent'")
                    if has_net_mode:
                        set_parts.append("network_mode=0")
                    if has_duration:
                        set_parts.append("duration=?")
                        params.append(restored_dur)
                    if has_review_note:
                        set_parts.append("review_note=''")
                    params.append(job_id)
                    db.execute(f"UPDATE jobs SET {', '.join(set_parts)} WHERE id=?", params)
                for acc_id, refund_amount in refunds_by_account.items():
                    db.execute(
                        "UPDATE accounts SET budget=budget+? WHERE id=?",
                        (refund_amount, acc_id),
                    )
            for j in wave:
                job_id = str(j["id"])
                restored_dur = restored_durations[job_id]
                j["status"] = "waiting"
                j["submitted"] = 0
                j["send_state"] = "unsent"
                j["network_mode"] = 0
                j["duration"] = restored_dur
                j["account_id"] = None
            return

        for j in wave:
            job_id = str(j["id"])
            restored_dur = restored_durations[job_id]
            self._set_network_fields(
                job_id,
                status="waiting",
                submitted=0,
                send_state="unsent",
                network_mode=0,
                duration=restored_dur,
                phase=phase,
                error="",
                review_note="",
            )
            j["status"] = "waiting"
            j["submitted"] = 0
            j["send_state"] = "unsent"
            j["network_mode"] = 0
            j["duration"] = restored_dur
            j["account_id"] = None

    def _mark_wave_send_uncertain(self, wave: list[dict[str, Any]], browser: Any) -> list[str]:
        chat_url = self._current_url(browser)
        ids: list[str] = []
        for j in wave:
            job_id = str(j["id"])
            fields: dict[str, Any] = {
                "status": "needs_review",
                "submitted": 1,
                "send_state": "uncertain",
                "phase": "Cần kiểm tra",
                "error": ERR_SEND_UNCERTAIN,
                "review_note": ERR_SEND_UNCERTAIN,
            }
            if chat_url.startswith("https://"):
                fields["source_url"] = chat_url
            self._set_network_fields(job_id, **fields)
            ids.append(job_id)
        with self._lock:
            for job_id in ids:
                self._deducted_costs.pop(job_id, None)
                self._prev_durations.pop(job_id, None)
            self._needs_review_count += len(ids)
            self._last_error = ERR_SEND_UNCERTAIN
            self._updated_at = time.time()
        return ids

    def _failover_unfinished(
        self,
        wave: list[dict[str, Any]],
        resolved_job_ids: set[str],
        account: dict[str, Any],
        quota_msg: str,
        rejected_before_gen: bool = True,
    ) -> list[str]:
        """Chuyển mọi cảnh chưa xong sang tài khoản khả dụng khác khi tài khoản chính hết lượt (`main_quota`)."""
        resolved_ids = {str(x) for x in (resolved_job_ids or ())}
        moved_ids: list[str] = []
        for job in wave:
            job_id = str(job["id"])
            if job_id in resolved_ids:
                continue
            with self._lock:
                self._deducted_costs.pop(job_id, None)
                prev_dur = self._prev_durations.pop(job_id, job.get("duration", 0))
            restored_dur = _safe_normal_duration(prev_dur)
            moved = bool(
                self.store.failover_to_other_account(
                    job_id,
                    account["id"],
                    quota_msg,
                    account_state="limited",
                    refund=True,
                )
            )
            if moved:
                moved_ids.append(job_id)
                # Chỉ đưa `send_state='unsent'` cho các cảnh xác nhận chưa tạo ra video do tài khoản chính bị từ chối hạn mức.
                next_fields: dict[str, Any] = {
                    "download_error": "",
                    "review_note": "",
                    "network_mode": 0,
                    "duration": restored_dur,
                }
                if rejected_before_gen or job_id not in resolved_ids:
                    next_fields["send_state"] = "unsent"
                    next_fields["submitted"] = 0
                self._set_network_fields(job_id, **next_fields)
                job["status"] = "waiting"
                job["network_mode"] = 0
                job["duration"] = restored_dur
            else:
                self.store.finish(job_id, error=quota_msg, account_state="limited")
                self._set_network_fields(job_id, error=quota_msg, review_note=quota_msg)
        return moved_ids

    def _mark_job_done(
        self,
        job_id: str,
        final_path: str,
        *,
        attempts: int,
        download_url: str,
        source_url: str,
        network_worker: str,
        was_running: bool,
    ) -> None:
        """Ghi trạng thái `done` ('Xong') CHỈ sau khi đã xác minh file tồn tại và mở được."""
        with self._lock:
            self._deducted_costs.pop(str(job_id), None)
            self._prev_durations.pop(str(job_id), None)
        if was_running:
            self.store.finish(job_id, output=final_path)
        fields: dict[str, Any] = {
            "status": "done",
            "output": final_path,
            "phase": "Đã tải MP4",
            "download_attempts": max(1, int(attempts)),
            "download_error": "",
            "error": "",
            "review_note": "",
        }
        if download_url:
            fields["download_url"] = download_url
        if source_url.startswith("https://"):
            fields["source_url"] = source_url
        if network_worker:
            fields["network_worker"] = network_worker
        self._set_network_fields(job_id, **fields)
        if not was_running:
            sync_fn = getattr(getattr(self.store, "media", None), "sync_generated", None)
            if callable(sync_fn):
                try:
                    sync_fn()
                except Exception:
                    pass

    def _release_account_if_idle(self, account_id: str) -> None:
        if not account_id or not hasattr(self.store, "connect"):
            return
        try:
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                running = db.execute(
                    "SELECT count(*) FROM jobs WHERE status='running' AND account_id=?",
                    (account_id,),
                ).fetchone()[0]
                if running == 0:
                    db.execute(
                        "UPDATE accounts SET state='ready', detail='' WHERE id=? AND state='busy'",
                        (account_id,),
                    )
        except Exception:
            pass

    def _set_wave_phase(self, wave: list[dict[str, Any]], value: str) -> None:
        text = str(value or "")[:300]
        with self._lock:
            self._phase = text
            self._updated_at = time.time()
        for j in wave:
            if j.get("status") == "running":
                self._set_network_fields(j["id"], phase=text)

    def _record_wave_url(self, wave: list[dict[str, Any]], url: str) -> None:
        clean = str(url or "").strip()
        if not clean.startswith("https://"):
            return
        for j in wave:
            j["source_url"] = clean
            self._set_network_fields(j["id"], source_url=clean)

    @staticmethod
    def _best_download_url(entry: dict[str, Any]) -> str:
        for cand in [
            *(entry.get("fiberUrls") or ()),
            *(entry.get("domUrls") or ()),
            entry.get("src"),
            entry.get("videoSrc"),
        ]:
            if _is_http_url(cand):
                return str(cand).strip()
        return ""

    @staticmethod
    def _collect_candidate_urls(job: dict[str, Any], entry: dict[str, Any]) -> list[str]:
        ordered: list[str] = []
        seen: set[str] = set()
        raw_list = [
            *(entry.get("fiberUrls") or ()),
            *(entry.get("domUrls") or ()),
            entry.get("src"),
            entry.get("videoSrc"),
            job.get("download_url"),
        ]
        for cand in raw_list:
            text = str(cand or "").strip()
            if _is_http_url(text) and text not in seen:
                seen.add(text)
                ordered.append(text)
        return ordered

    def _notify_changed(self) -> None:
        changed = getattr(self.engine, "changed", None)
        if changed is not None and hasattr(changed, "set"):
            try:
                changed.set()
            except Exception:
                pass
