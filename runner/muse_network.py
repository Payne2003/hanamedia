"""Giao thức Muse Network dùng chung: tạo prompt theo lô cho nhiều đệ, phân tích số thứ tự
nghiêm ngặt (không đoán theo vị trí khi chạy nhiều mục), phân loại hạn mức tài khoản chính / đệ,
bảo vệ chống gửi trùng khi trạng thái gửi chưa rõ, và bộ tải xuống tự động có kiểm chứng & thử lại.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import struct
import time
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# 1. Constants
# ---------------------------------------------------------------------------

IMAGE_SUBDIR = "Anh"
VIDEO_SUBDIR = "Video"
DEFAULT_AGENT_COUNT = 5
MIN_AGENT_COUNT = 1
MAX_AGENT_COUNT = 50
MAX_DOWNLOAD_RETRIES = 3
ALLOWED_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
ALLOWED_VIDEO_EXTS = (".mp4", ".webm", ".mov")

SEND_STATE_NOT_SENT = "not_sent"
SEND_STATE_SENDING = "sending"
SEND_STATE_SENT = "sent"
SEND_STATE_UNCERTAIN = "uncertain"

_DEFAULT_USER_AGENT = "HanaMedia-MuseNetwork/1.0"
_WEBM_EBML_MAGIC = b"\x1a\x45\xdf\xa3"
_WINDOWS_RESERVED_SLUGS = frozenset({
    "con", "prn", "aux", "nul",
    "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
    "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
})
_CONTENT_TYPE_EXT_MAP = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
}


# ---------------------------------------------------------------------------
# 2. Agent count helper
# ---------------------------------------------------------------------------

def clamp_agent_count(value: Any, default: int = DEFAULT_AGENT_COUNT) -> int:
    """Parse agent count safely and clamp to [MIN_AGENT_COUNT, MAX_AGENT_COUNT]."""
    try:
        fallback = int(default)
    except (TypeError, ValueError):
        fallback = DEFAULT_AGENT_COUNT
    fallback = max(MIN_AGENT_COUNT, min(MAX_AGENT_COUNT, fallback))

    if value is None or isinstance(value, bool):
        return fallback
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return fallback
        parsed = int(value)
    else:
        text = str(value).strip()
        if not text:
            return fallback
        try:
            parsed = int(text)
        except ValueError:
            try:
                fval = float(text)
                if math.isnan(fval) or math.isinf(fval):
                    return fallback
                parsed = int(fval)
            except ValueError:
                return fallback
    return max(MIN_AGENT_COUNT, min(MAX_AGENT_COUNT, parsed))


# ---------------------------------------------------------------------------
# 3. Prompt builders
# ---------------------------------------------------------------------------

def _single_line_prompt(prompt: Any) -> str:
    """Preserve prompt text verbatim while stripping outer whitespace and collapsing newlines."""
    text = str(prompt if prompt is not None else "").strip()
    return re.sub(r"(?:\r\n|\r|\n)+", " ", text)


def _format_duration_seconds(duration_s: int | float) -> int | float:
    """Format duration cleanly: whole floats as int, fractional rounded to 1 decimal, default 5."""
    if not duration_s or isinstance(duration_s, bool):
        return 5
    try:
        val = float(duration_s)
    except (TypeError, ValueError):
        return 5
    if math.isnan(val) or math.isinf(val) or val <= 0:
        return 5
    rounded = round(val, 1)
    if rounded.is_integer():
        return int(rounded)
    return rounded


def build_image_batch_prompt(
    items: list[tuple[int, str]],
    agent_count: int,
    aspect: str = "16:9",
) -> str:
    """Build exact Vietnamese Muse Network batch image prompt."""
    n = clamp_agent_count(agent_count)
    tile = str(aspect or "16:9").strip() or "16:9"
    header = (
        f"Bạn có {n} đệ trong Muse Network. Giao cả {n} đệ tạo ảnh CÙNG MỘT LÚC, tỉ lệ {tile}. "
        f"Mỗi dòng là 1 ảnh, giữ nguyên prompt. Trả ảnh ghi rõ Ảnh số mấy. "
        f"Đệ hết lượt thì chuyển cho đệ khác, không làm lại ảnh đã xong."
    )
    lines = [f"{int(idx)}. {_single_line_prompt(prompt)}" for idx, prompt in items]
    if not lines:
        return header
    return header + "\n\n" + "\n".join(lines)


def build_video_batch_prompt(
    items: list[tuple[int, str]],
    agent_count: int,
    duration_s: int | float = 5,
    aspect: str = "16:9",
) -> str:
    """Build exact Vietnamese Muse Network batch video prompt."""
    n = clamp_agent_count(agent_count)
    giay = _format_duration_seconds(duration_s)
    tile = str(aspect or "16:9").strip() or "16:9"
    header = (
        f"Bạn có {n} đệ trong Muse Network. Giao cả {n} đệ tạo video CÙNG MỘT LÚC, "
        f"mỗi video {giay} giây, tỉ lệ {tile}. Mỗi dòng là 1 video, giữ nguyên prompt. "
        f"Trả video ghi rõ Cảnh số mấy. Đệ hết lượt thì chuyển cho đệ khác, không làm lại cảnh đã xong."
    )
    lines = [f"{int(idx)}. {_single_line_prompt(prompt)}" for idx, prompt in items]
    if not lines:
        return header
    return header + "\n\n" + "\n".join(lines)


# ---------------------------------------------------------------------------
# 4. Strict Number & Worker Parser
# ---------------------------------------------------------------------------

_WORKER_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?<![A-Za-zÀ-ỹ])(?:đệ|de)(?:\s+(?:số|so))?\s*#?\s*(\d+)"
            r"(?![A-Za-zÀ-ỹ0-9])(?!\s*(?:giây|giay|sec(?:ond)?s?|phút|phut|mins?|minutes?|px|%)|:\d)",
            re.IGNORECASE,
        ),
        "Đệ",
    ),
    (
        re.compile(
            r"(?<![A-Za-zÀ-ỹ])sub[\s-]?agent\s*(?:#\s*|no\.?\s*)?(\d+)(?![A-Za-zÀ-ỹ0-9])",
            re.IGNORECASE,
        ),
        "Sub-agent",
    ),
    (
        re.compile(
            r"(?<![A-Za-zÀ-ỹ])agent\s*(?:#\s*|no\.?\s*)?(\d+)(?![A-Za-zÀ-ỹ0-9])",
            re.IGNORECASE,
        ),
        "Agent",
    ),
    (
        re.compile(
            r"(?<![A-Za-zÀ-ỹ])worker\s*(?:#\s*|no\.?\s*)?(\d+)(?![A-Za-zÀ-ỹ0-9])",
            re.IGNORECASE,
        ),
        "Worker",
    ),
)

_LEADING_WORKER_PREFIX_RE = re.compile(
    r"^(\s*)[\[\(]?\s*(?:(?:đệ|de)(?:\s+(?:số|so))?\s*#?\s*\d+"
    r"|(?:sub[\s-]?agent|agent|worker)\s*(?:#\s*|no\.?\s*)?\d+)"
    r"\s*[\]\)]?\s*[:\-–—|]*",
    re.IGNORECASE | re.MULTILINE,
)

_NOISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Worker tags anywhere in text
    re.compile(
        r"(?<![A-Za-zÀ-ỹ])(?:đệ|de)(?:\s+(?:số|so))?\s*#?\s*\d+(?![A-Za-zÀ-ỹ0-9])",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<![A-Za-zÀ-ỹ])(?:sub[\s-]?agent|agent|worker)\s*(?:#\s*|no\.?\s*)?\d+(?![A-Za-zÀ-ỹ0-9])",
        re.IGNORECASE,
    ),
    # Agent counts in prompt headers (e.g. "5 đệ", "10 agents")
    re.compile(
        r"(?<![A-Za-zÀ-ỹ0-9])\d+\s*(?:đệ|de|sub[\s-]?agents?|agents?|workers?)(?![A-Za-zÀ-ỹ])",
        re.IGNORECASE,
    ),
    # Durations (e.g. "30 giây", "5.5s", "10 sec", "2 phút")
    re.compile(
        r"(?<![A-Za-zÀ-ỹ0-9])\d+(?:[.,]\d+)?\s*(?:giây|giay|seconds?|secs?|phút|phut|minutes?|mins?)(?![A-Za-zÀ-ỹ])",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<![A-Za-zÀ-ỹ0-9])\d+(?:[.,]\d+)?\s*s(?![A-Za-zÀ-ỹ0-9])",
        re.IGNORECASE,
    ),
    # Aspect ratios & timecodes (e.g. "16:9", "00:05", "01:02:03")
    re.compile(r"(?<![A-Za-zÀ-ỹ0-9])\d+:\d+(?::\d+)?(?![A-Za-zÀ-ỹ0-9])"),
    # Resolutions & dates
    re.compile(r"(?<![A-Za-zÀ-ỹ0-9])\d+\s*[x×]\s*\d+(?![A-Za-zÀ-ỹ0-9])", re.IGNORECASE),
    re.compile(r"(?<![A-Za-zÀ-ỹ0-9])\d{3,4}p(?![A-Za-zÀ-ỹ0-9])", re.IGNORECASE),
    re.compile(r"(?<![A-Za-zÀ-ỹ0-9])\d{4}-\d{1,2}-\d{1,2}(?![A-Za-zÀ-ỹ0-9])"),
    re.compile(r"(?<![A-Za-zÀ-ỹ0-9])\d{1,2}/\d{1,2}/\d{2,4}(?![A-Za-zÀ-ỹ0-9])"),
)

_IMAGE_EXPLICIT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?<![A-Za-zÀ-ỹ])(?:ảnh|anh|hình|hinh)\s*(?:(?:số|so)\s*)?#?\s*(\d+)(?![A-Za-zÀ-ỹ0-9])",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<![A-Za-zÀ-ỹ])image\s*(?:#\s*|no\.?\s*)?(\d+)(?![A-Za-zÀ-ỹ0-9])",
        re.IGNORECASE,
    ),
)

_VIDEO_EXPLICIT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?<![A-Za-zÀ-ỹ])(?:cảnh|canh|video|clip)\s*(?:(?:số|so)\s*)?#?\s*(\d+)(?![A-Za-zÀ-ỹ0-9])",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<![A-Za-zÀ-ỹ])(?:scene|video|clip)\s*(?:#\s*|no\.?\s*)?(\d+)(?![A-Za-zÀ-ỹ0-9])",
        re.IGNORECASE,
    ),
)

_SECONDARY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![A-Za-zÀ-ỹ0-9])#\s*(\d+)(?![A-Za-zÀ-ỹ0-9])"),
    re.compile(r"(?<![A-Za-zÀ-ỹ])số\s*#?\s*(\d+)(?![A-Za-zÀ-ỹ0-9])", re.IGNORECASE),
    re.compile(r"^\s*(?:\*{1,2})?(\d+)(?:\*{1,2})?\s*(?:[\.\:\-](?!\d)|\))", re.MULTILINE),
)


def extract_worker_name(text: str) -> str:
    """Extract normalized worker tag such as 'Đệ 1', 'Agent 2', 'Sub-agent 4', or 'Worker 1'."""
    normalized = unicodedata.normalize("NFC", str(text or ""))
    if not normalized.strip():
        return ""
    for pattern, label in _WORKER_PATTERNS:
        match = pattern.search(normalized)
        if match:
            num = int(match.group(1))
            if num > 0:
                return f"{label} {num}"
    return ""


def _strip_index_noise(text: str) -> str:
    """Remove worker tags, durations, ratios, resolutions, and agent counts before index matching."""
    cleaned = _LEADING_WORKER_PREFIX_RE.sub(r"\1", text)
    for pattern in _NOISE_PATTERNS:
        cleaned = pattern.sub(" ", cleaned)
    return cleaned


def extract_media_index(
    text: str,
    kind: str = "image",
    expected_indices: set[int] | None = None,
) -> tuple[int | None, bool]:
    """Strictly extract a single media index from text.

    Returns ``(index, ambiguous)``. Never confuses worker IDs, durations, ratios, or agent counts
    with image/scene numbers. Flags ambiguous or unexpected explicit indices as ``(None, True)``.
    """
    normalized = unicodedata.normalize("NFC", str(text or ""))
    if not normalized.strip():
        return None, False

    cleaned = _strip_index_noise(normalized)
    media_kind = str(kind or "image").strip().lower()
    explicit_patterns = _IMAGE_EXPLICIT_PATTERNS if media_kind == "image" else _VIDEO_EXPLICIT_PATTERNS
    expected_set = {int(i) for i in expected_indices} if expected_indices is not None else None

    explicit_nums: set[int] = set()
    for pattern in explicit_patterns:
        for match in pattern.finditer(cleaned):
            explicit_nums.add(int(match.group(1)))

    if explicit_nums:
        if expected_set is not None:
            if explicit_nums - expected_set:
                return None, True
            valid = explicit_nums & expected_set
            if len(valid) == 1:
                return next(iter(valid)), False
            return None, True
        positive_explicit = {n for n in explicit_nums if n > 0}
        if len(positive_explicit) == 1 and len(explicit_nums) == 1:
            return next(iter(positive_explicit)), False
        return None, True

    secondary_nums: set[int] = set()
    for pattern in _SECONDARY_PATTERNS:
        for match in pattern.finditer(cleaned):
            secondary_nums.add(int(match.group(1)))

    if secondary_nums:
        if expected_set is not None:
            valid = secondary_nums & expected_set
            if len(valid) == 1:
                return next(iter(valid)), False
            if len(valid) > 1:
                return None, True
            return None, False
        positive_secondary = {n for n in secondary_nums if n > 0}
        if len(positive_secondary) == 1:
            return next(iter(positive_secondary)), False
        if len(positive_secondary) > 1:
            return None, True
        return None, False

    return None, False


def parse_labeled_media_results(
    entries: list[dict],
    expected_indices: list[int],
    kind: str = "image",
) -> dict:
    """Map Muse Network labeled media entries strictly to expected indices.

    Never guesses by position on multi-item waves. Duplicate conflicting indices and ambiguous
    entries are routed to ``unmatched`` for human inspection instead of silently misassigning.
    """
    expected_list = list(dict.fromkeys(int(i) for i in expected_indices))
    expected_set = set(expected_list)
    matched: dict[int, dict[str, Any]] = {}
    unmatched: list[dict[str, Any]] = []
    duplicate_set: set[int] = set()
    duplicate_srcs: dict[int, set[str]] = {}

    allow_single_fallback = len(expected_list) == 1 and len(entries) == 1

    for raw_entry in entries:
        entry = dict(raw_entry or {})
        src = str(entry.get("src") or "").strip()
        label = str(entry.get("label") or "")
        context = str(entry.get("context") or "")
        combined = f"{label}\n{context}".strip()
        worker = str(entry.get("worker") or "").strip() or extract_worker_name(combined)

        enriched: dict[str, Any] = {
            **entry,
            "src": src,
            "label": label,
            "context": context,
            "worker": worker,
        }

        idx, ambiguous = extract_media_index(label, kind=kind, expected_indices=expected_set)
        if idx is None and not ambiguous and context.strip():
            idx, ambiguous = extract_media_index(context, kind=kind, expected_indices=expected_set)

        if idx is None and not ambiguous and allow_single_fallback:
            idx = expected_list[0]

        if idx is None or ambiguous:
            enriched["index"] = None
            enriched["reason"] = "Không rõ số thứ tự (cần kiểm tra)"
            unmatched.append(enriched)
            continue

        enriched["index"] = idx

        if idx in duplicate_set:
            seen_srcs = duplicate_srcs.setdefault(idx, set())
            if src and src in seen_srcs:
                continue
            if src:
                seen_srcs.add(src)
            enriched["reason"] = f"Trùng nhiều kết quả cho số {idx} (cần kiểm tra)"
            unmatched.append(enriched)
            continue

        if idx in matched:
            existing = matched[idx]
            existing_src = str(existing.get("src") or "").strip()
            if src and existing_src and src == existing_src:
                if not existing.get("worker") and worker:
                    existing["worker"] = worker
                continue
            # Conflicting different media sources claiming the same index: move both to unmatched.
            conflict_reason = f"Trùng nhiều kết quả cho số {idx} (cần kiểm tra)"
            prev = matched.pop(idx)
            prev["reason"] = conflict_reason
            enriched["reason"] = conflict_reason
            duplicate_set.add(idx)
            srcs_for_idx = duplicate_srcs.setdefault(idx, set())
            if existing_src:
                srcs_for_idx.add(existing_src)
            if src:
                srcs_for_idx.add(src)
            unmatched.append(prev)
            unmatched.append(enriched)
            continue

        matched[idx] = enriched

    return {
        "matched": matched,
        "unmatched": unmatched,
        "missing": [i for i in expected_list if i not in matched],
        "duplicate_indices": sorted(duplicate_set),
    }


# ---------------------------------------------------------------------------
# 5. Quota Classifier
# ---------------------------------------------------------------------------

_MAIN_QUOTA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"tài khoản chính[^.!?\n]*(?:hết lượt|hết hạn mức|hết credit|hết tín dụng|đã dùng hết|giới hạn|limit|quota)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:hết lượt|hết hạn mức|hết credit|hết tín dụng|đạt (?:tới )?giới hạn|vượt (?:quá )?giới hạn|giới hạn|limit|quota)[^.!?\n]*tài khoản chính",
        re.IGNORECASE,
    ),
    re.compile(
        r"main\s+account[^.!?\n]*(?:limit|quota|exhausted|out of|credits?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:tất cả|toàn bộ|mọi)\s*(?:các\s*)?(?:\d+\s*)?(?:đệ|de)[^.!?\n]*(?:hết lượt|hết hạn mức|hết credit|hết tín dụng|đã dùng hết|giới hạn|limit|quota)",
        re.IGNORECASE,
    ),
    re.compile(
        r"cả\s+\d+\s*(?:đệ|de)[^.!?\n]*(?:hết lượt|hết hạn mức|hết credit|hết tín dụng|đã dùng hết|giới hạn|limit|quota)",
        re.IGNORECASE,
    ),
    re.compile(
        r"all\s+(?:the\s+)?(?:\d+\s+)?(?:sub-?agents?|agents?|workers?)\b[^.!?\n]*(?:limit|quota|exhausted|out of|credits?)",
        re.IGNORECASE,
    ),
    re.compile(r"không còn (?:đệ|de) nào", re.IGNORECASE),
    re.compile(r"no\s+(?:more\s+)?(?:sub-?agents?|workers?)\s+(?:left|available)", re.IGNORECASE),
    re.compile(r"hết toàn bộ lượt", re.IGNORECASE),
)

_SUBAGENT_QUOTA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?<![A-Za-zÀ-ỹ])(?:đệ|de)\s*(?:(?:số|so)\s*)?(?:#?\d+|này|nay|đó|do|kia)?\s*"
        r"(?:(?:hiện|vừa|cũng|đều)\s*)?"
        r"(?:(?:đã|đang|bị|báo(?:\s*lỗi)?|gặp\s*lỗi)\s*)?"
        r"(?:[:\-–—]\s*)?"
        r"(?:(?:đã|đang|bị|you\s+have)\s*)?"
        r"(?:hết lượt|hết hạn mức|hết credit|hết tín dụng|đạt (?:tới )?giới hạn|bị giới hạn|vượt (?:quá )?giới hạn|"
        r"limit|quota|reached (?:your|the|its)? ?(?:\w+ )?limit|daily limit|usage limit|out of credits?)",
        re.IGNORECASE,
    ),
    re.compile(r"chuyển\s*(?:(?:cho|sang)\s*)?(?:đệ|de)\s*khác", re.IGNORECASE),
    re.compile(
        r"(?<![A-Za-zÀ-ỹ])(?:sub-?agent|worker)\s*(?:#\s*|no\.?\s*)?\d*\b[^.,!?\n]{0,40}?"
        r"(?:(?:reached|hit|out of|exhausted)[^.,!?\n]{0,40}?(?:limit|quota|credits?)"
        r"|(?:quota|limit)\s*(?:exceeded|reached)"
        r"|(?:daily|usage)\s+limit)",
        re.IGNORECASE,
    ),
)

_GENERAL_QUOTA_FALLBACK_RE = re.compile(
    r"daily limit|quota exceeded|hết lượt hôm nay|đạt (?:tới )?giới hạn|limit reached|"
    r"out of credits|hết credit|hết hạn mức|usage limit|(?:weekly|monthly|24[- ]?hour) limit|"
    r"hết lượt|no more credits",
    re.IGNORECASE,
)

_QUOTA_SENTENCE_SPLIT_RE = re.compile(
    r"(?<!\bno\.)(?<!\bmr\.)(?<!\bms\.)(?<!\bdr\.)(?<=[.!?;])\s+",
    re.IGNORECASE,
)


def _muse_quota_regex() -> re.Pattern[str] | None:
    try:
        from .muse import QUOTA
        return QUOTA
    except Exception:
        return None


def _split_quota_segments(normalized: str) -> list[str]:
    """Split normalized reply text into ordered non-empty line/sentence segments (oldest to newest)."""
    segments: list[str] = []
    for raw_line in re.split(r"(?:\r\n|\r|\n)+", normalized):
        line = raw_line.strip()
        if not line:
            continue
        parts = [part.strip() for part in _QUOTA_SENTENCE_SPLIT_RE.split(line) if part.strip()]
        if parts:
            segments.extend(parts)
        else:
            segments.append(line)
    return segments


def _classify_quota_segment(segment: str, muse_quota: re.Pattern[str] | None) -> str:
    """Classify a single reply segment as 'main_quota', 'subagent_quota', or ''."""
    for pattern in _MAIN_QUOTA_PATTERNS:
        if pattern.search(segment):
            return "main_quota"

    for pattern in _SUBAGENT_QUOTA_PATTERNS:
        if pattern.search(segment):
            return "subagent_quota"

    if muse_quota is not None and muse_quota.search(segment):
        return "main_quota"

    if _GENERAL_QUOTA_FALLBACK_RE.search(segment):
        return "main_quota"

    return ""


def classify_network_quota_text(text: str) -> str:
    """Classify Muse Network reply text as 'main_quota', 'subagent_quota', or ''.

    Scans non-empty lines/paragraphs from newest (bottom) to oldest (top). Any main-account
    or standalone (non-subagent-scoped) daily/usage quota message returns ``'main_quota'``
    even if another line mentioned a single sub-agent running out of quota.
    """
    normalized = unicodedata.normalize("NFC", str(text or "")).strip()
    if not normalized:
        return ""

    muse_quota = _muse_quota_regex()
    segments = _split_quota_segments(normalized)
    saw_subagent_quota = False

    for segment in reversed(segments):
        cls = _classify_quota_segment(segment, muse_quota)
        if cls == "main_quota":
            return "main_quota"
        if cls == "subagent_quota":
            saw_subagent_quota = True

    return "subagent_quota" if saw_subagent_quota else ""


# ---------------------------------------------------------------------------
# 5b. Send-Uncertainty Guard Helpers
# ---------------------------------------------------------------------------

@dataclass
class SendUncertaintyGuard:
    """Tracks wave/prompt send lifecycle so uncertain sends are NEVER auto-resent."""

    state: str = SEND_STATE_NOT_SENT
    marker: str = ""
    chat_url: str = ""
    error: str = ""
    sent_at: float = 0.0

    def mark_before_send(self, marker: str = "", chat_url: str = "") -> None:
        """Call immediately BEFORE clicking Send / pressing Enter."""
        self.state = SEND_STATE_SENDING
        if marker:
            self.marker = str(marker)
        if chat_url:
            self.chat_url = str(chat_url)
        self.sent_at = time.time()

    def mark_confirmed_sent(self, chat_url: str = "") -> None:
        """Call once chat UI confirms the message turn was accepted."""
        self.state = SEND_STATE_SENT
        if chat_url:
            self.chat_url = str(chat_url)
        if not self.sent_at:
            self.sent_at = time.time()

    def mark_failed(self, error: str = "", confirmed_unsent: bool = False) -> str:
        """Record send error. Any failure after send began becomes SEND_STATE_UNCERTAIN."""
        self.error = str(error or "")
        if confirmed_unsent and self.state == SEND_STATE_NOT_SENT:
            self.state = SEND_STATE_NOT_SENT
        elif self.state in (SEND_STATE_SENDING, SEND_STATE_SENT, SEND_STATE_UNCERTAIN):
            self.state = SEND_STATE_UNCERTAIN
        return self.state

    def can_auto_resend(self) -> bool:
        """Only allow automatic resend when send was never initiated."""
        return self.state == SEND_STATE_NOT_SENT

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "marker": self.marker,
            "chat_url": self.chat_url,
            "error": self.error,
            "sent_at": self.sent_at,
            "can_auto_resend": self.can_auto_resend(),
        }


def should_auto_resend(
    submitted: bool,
    confirmed_unsent: bool = False,
    marker_seen_in_chat: bool = False,
) -> bool:
    """Return True only when it is provably safe to resend without risking duplicate runs."""
    if marker_seen_in_chat:
        return False
    if submitted and not confirmed_unsent:
        return False
    return True


def classify_send_failure(
    submitted: bool,
    error: Exception | str,
    marker_seen_in_chat: bool = False,
) -> dict[str, Any]:
    """Classify a send-time exception into 'uncertain' (do not resend) or 'unsent'."""
    explicit_unsent = bool(getattr(error, "unsent", False))
    explicit_pending = bool(getattr(error, "pending", False))
    can_resend = (
        not explicit_pending
        and should_auto_resend(
            submitted=submitted,
            confirmed_unsent=explicit_unsent,
            marker_seen_in_chat=marker_seen_in_chat,
        )
    )
    if can_resend:
        return {
            "status": "unsent",
            "can_resend": True,
            "reason": str(error or "Chưa gửi được tin nhắn."),
        }
    return {
        "status": "uncertain",
        "can_resend": False,
        "reason": str(error or "Đã bắt đầu gửi nhưng chưa rõ kết quả; không tự gửi lại để tránh trùng."),
    }


# ---------------------------------------------------------------------------
# 6. Auto-download, folder separation, naming, verification & 3-retry engine
# ---------------------------------------------------------------------------

def ensure_media_subdir(save_root: str | Path, kind: str) -> Path:
    """Ensure and return separated media subdirectory ('Anh' for image, 'Video' for video)."""
    media_kind = str(kind or "").strip().lower()
    sub = IMAGE_SUBDIR if media_kind == "image" else VIDEO_SUBDIR
    folder = Path(save_root) / sub
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def slugify_prompt(prompt: str, max_len: int = 40) -> str:
    """Build an ASCII-safe filename slug from Vietnamese/Unicode prompt text."""
    text = str(prompt or "").replace("đ", "d").replace("Đ", "D")
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")
    if max_len > 0 and len(slug) > max_len:
        slug = slug[:max_len].rstrip("_")
    if not slug or slug in _WINDOWS_RESERVED_SLUGS:
        return "media"
    return slug


def _normalize_ext(ext: str) -> str:
    raw = str(ext or "").strip().lower().lstrip(".")
    safe = re.sub(r"[^a-z0-9]+", "", raw)
    return f".{safe}" if safe else ".bin"


def allocate_numbered_path(folder: Path, number: int, prompt: str, ext: str) -> Path:
    """Allocate a non-overwriting numbered path like 001_slug.png (or _2, _3 if taken)."""
    target_dir = Path(folder)
    clean_ext = _normalize_ext(ext)
    slug = slugify_prompt(prompt)
    num = max(0, int(number))
    base = f"{num:03d}_{slug}"
    candidate = target_dir / f"{base}{clean_ext}"
    if not candidate.exists():
        return candidate
    suffix = 2
    while True:
        candidate = target_dir / f"{base}_{suffix}{clean_ext}"
        if not candidate.exists():
            return candidate
        suffix += 1


def sha256_file(path: str | Path) -> str:
    """Compute hex SHA-256 digest of a file in streaming chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _valid_iso_bmff(path: Path) -> bool:
    """Validate complete ISO BMFF container (MP4/MOV) requiring ftyp, moov, and mdat boxes."""
    try:
        end = path.stat().st_size
    except OSError:
        return False
    if end < 1024:
        return False
    pos = 0
    boxes: set[bytes] = set()
    try:
        with path.open("rb") as handle:
            while pos < end:
                if end - pos < 8:
                    return False
                handle.seek(pos)
                size, box_type = struct.unpack(">I4s", handle.read(8))
                header = 8
                if size == 1:
                    if end - pos < 16:
                        return False
                    size = struct.unpack(">Q", handle.read(8))[0]
                    header = 16
                elif size == 0:
                    size = end - pos
                if size < header or pos + size > end:
                    return False
                boxes.add(box_type)
                pos += size
    except OSError:
        return False
    return {b"ftyp", b"moov", b"mdat"}.issubset(boxes)


def _check_image_magic(path: Path, size: int) -> tuple[bool, str]:
    if size < 64:
        return False, f"File ảnh quá nhỏ ({size} byte)"
    try:
        with path.open("rb") as handle:
            header = handle.read(16)
    except OSError as exc:
        return False, f"Không đọc được file ảnh: {exc}"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return True, ""
    if header.startswith(b"\xff\xd8\xff"):
        return True, ""
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return True, ""
    if header.startswith((b"GIF87a", b"GIF89a")):
        return True, ""
    return False, "Header file ảnh không hợp lệ"


def _effective_ext(path: Path) -> str:
    clean_name = re.sub(r"\.part(?:\.\d+)?$", "", path.name, flags=re.IGNORECASE)
    return Path(clean_name).suffix.lower()


def verify_media_file(path: str | Path, kind: str) -> tuple[bool, str]:
    """Verify downloaded image or video file integrity on disk.

    Returns ``(ok, reason)`` where ``reason`` is empty string on success.
    """
    p = Path(path)
    if not p.is_file():
        return False, "File không tồn tại"
    try:
        size = p.stat().st_size
    except OSError as exc:
        return False, f"Không đọc được thông tin file: {exc}"
    if size <= 0:
        return False, "File rỗng (0 byte)"

    media_kind = str(kind or "").strip().lower()
    if media_kind == "image":
        try:
            from PIL import Image
        except ImportError:
            return _check_image_magic(p, size)
        try:
            with Image.open(p) as im:
                im.verify()
            with Image.open(p) as im:
                im.load()
                if im.width <= 0 or im.height <= 0:
                    return False, "Kích thước ảnh không hợp lệ"
        except Exception as exc:
            return False, f"Ảnh bị hỏng hoặc không giải mã được: {exc}"
        return True, ""

    # Video verification
    if size < 1024:
        return False, f"File video quá nhỏ ({size} byte)"

    ext = _effective_ext(p)
    if ext in (".mp4", ".mov"):
        if p.suffix.lower() == ".mp4":
            try:
                from . import muse as _muse
                container_ok = bool(_muse.valid_mp4(p))
            except Exception:
                container_ok = _valid_iso_bmff(p)
        else:
            container_ok = _valid_iso_bmff(p)
        if not container_ok:
            return False, "Container MP4/MOV không hợp lệ (thiếu ftyp/moov/mdat hoặc bị cắt cụt)"
    elif ext == ".webm":
        try:
            with p.open("rb") as handle:
                magic = handle.read(4)
        except OSError as exc:
            return False, f"Không đọc được file WebM: {exc}"
        if magic != _WEBM_EBML_MAGIC:
            return False, "Header WebM không hợp lệ"
    else:
        try:
            with p.open("rb") as handle:
                magic = handle.read(4)
        except OSError as exc:
            return False, f"Không đọc được file video: {exc}"
        if magic != _WEBM_EBML_MAGIC and not _valid_iso_bmff(p):
            return False, "Container video không hợp lệ"

    # Secondary stream verification via video_tools.probe (ffmpeg) when available.
    try:
        from . import video_tools as _video_tools
    except Exception:
        return True, ""

    try:
        info = _video_tools.probe(p)
    except FileNotFoundError:
        return True, ""
    except Exception as exc:
        msg = str(exc)
        if "Không tìm thấy ffmpeg" in msg or "No such file or directory" in msg:
            return True, ""
        return False, f"Stream video hỏng hoặc không đọc được: {msg}"

    duration = float(info.get("duration") or 0)
    width = int(info.get("width") or 0)
    if duration > 0 or width > 0:
        return True, ""
    return False, "Video không có khung hình hoặc thời lượng hợp lệ"


class _SafeHttpRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Restrict HTTP redirects strictly to http:// and https:// schemes."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(str(newurl or "").strip())
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise ValueError("Chuyển hướng URL không hợp lệ (chỉ cho phép http/https).")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _infer_ext_from_response(content_type: str, url: str, data: bytes) -> str:
    mime = str(content_type or "").split(";", 1)[0].strip().lower()
    if mime in _CONTENT_TYPE_EXT_MAP:
        return _CONTENT_TYPE_EXT_MAP[mime]

    parsed = urllib.parse.urlparse(url)
    path_ext = Path(urllib.parse.unquote(parsed.path)).suffix.lower()
    if path_ext in ALLOWED_IMAGE_EXTS or path_ext in ALLOWED_VIDEO_EXTS:
        return path_ext

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith(_WEBM_EBML_MAGIC):
        return ".webm"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        brand = data[8:12]
        return ".mov" if brand == b"qt  " else ".mp4"
    return ""


def fetch_url_bytes(
    url: str,
    headers: dict | None = None,
    timeout: int = 90,
    max_bytes: int = 250_000_000,
) -> tuple[bytes, str]:
    """Safely download bytes from an http:// or https:// URL and infer its file extension."""
    clean_url = str(url or "").strip()
    if not clean_url or any(ord(ch) < 32 for ch in clean_url):
        raise ValueError("URL tải xuống không hợp lệ.")
    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("Chỉ hỗ trợ tải trực tiếp từ URL http:// hoặc https://.")

    req_headers: dict[str, str] = {"User-Agent": _DEFAULT_USER_AGENT}
    if headers:
        for k, v in headers.items():
            key = str(k or "").strip()
            if key and v is not None:
                req_headers[key] = str(v)

    request = urllib.request.Request(clean_url, headers=req_headers)
    redirect_handler = _SafeHttpRedirectHandler()

    try:
        from . import net as _net
        response = _net.urlopen(request, timeout=timeout, handlers=(redirect_handler,))
    except ImportError:
        opener = urllib.request.build_opener(redirect_handler)
        response = opener.open(request, timeout=timeout)

    with response:
        content_length = response.headers.get("Content-Length") if response.headers else None
        if content_length:
            try:
                expected_size = int(content_length)
                if expected_size > max_bytes:
                    raise ValueError(f"Dung lượng file vượt quá giới hạn ({max_bytes} byte).")
            except ValueError as exc:
                if "vượt quá giới hạn" in str(exc):
                    raise

        buf = bytearray()
        while True:
            chunk = response.read(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise ValueError(f"Dung lượng file vượt quá giới hạn ({max_bytes} byte).")

        if not buf:
            raise RuntimeError("Máy chủ trả về dữ liệu rỗng (0 byte).")

        content_type = response.headers.get("Content-Type", "") if response.headers else ""
        final_url = response.geturl() if hasattr(response, "geturl") else clean_url
        data = bytes(buf)
        ext = _infer_ext_from_response(content_type, final_url, data)
        return data, ext


def _resolve_detected_ext(detected_ext: str, fallback_ext: str, kind: str) -> str:
    """Return validated detected extension for kind, otherwise keep fallback_ext."""
    media_kind = str(kind or "").strip().lower()
    allowed = ALLOWED_IMAGE_EXTS if media_kind == "image" else ALLOWED_VIDEO_EXTS
    raw = str(detected_ext or "").strip().lower()
    if raw:
        candidate = raw if raw.startswith(".") else f".{raw}"
        if candidate in allowed:
            return candidate
    return fallback_ext


def _materialize_fetch_result(res: Any, part_path: Path, url_downloader: Callable | None) -> str:
    """Write or copy the result of fetch_fn into part_path and return any detected extension."""
    if isinstance(res, (bytes, bytearray)):
        part_path.write_bytes(bytes(res))
        return ""
    if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], (bytes, bytearray)):
        data_bytes, detected_ext = res
        part_path.write_bytes(bytes(data_bytes))
        return detected_ext.strip() if isinstance(detected_ext, str) else ""
    if isinstance(res, str) and res.strip().lower().startswith(("http://", "https://")):
        url = res.strip()
        if callable(url_downloader):
            dl_res = url_downloader(url, part_path)
            return _materialize_fetch_result(dl_res, part_path, None)
        raw, detected_ext = fetch_url_bytes(url)
        part_path.write_bytes(raw)
        return detected_ext.strip() if isinstance(detected_ext, str) else ""
    if isinstance(res, (str, Path)):
        src_path = Path(res)
        if src_path.is_file():
            try:
                same_file = src_path.resolve() == part_path.resolve()
            except OSError:
                same_file = src_path == part_path
            if not same_file:
                shutil.copy2(src_path, part_path)
        return ""
    # res is None -> fetch_fn is expected to have written directly to part_path.
    return ""


def download_with_retries(
    fetch_fn: Callable[[Path], Any] | str,
    dest_dir: Path,
    number: int,
    prompt: str,
    ext: str,
    kind: str,
    max_attempts: int = MAX_DOWNLOAD_RETRIES,
    retry_delay: float = 0.5,
    existing_path: str = "",
    existing_sha256: str = "",
    url_downloader: Callable | None = None,
) -> dict[str, Any]:
    """Download, verify, and atomically save a numbered media file with up to max_attempts retries.

    Never overwrites existing files and skips re-downloading when an existing verified file matches.
    """
    if existing_path:
        ep = Path(existing_path)
        ok_existing, _ = verify_media_file(ep, kind)
        if ok_existing:
            actual_sha = sha256_file(ep)
            expected_sha = str(existing_sha256 or "").strip().lower()
            if not expected_sha or actual_sha.lower() == expected_sha:
                return {
                    "ok": True,
                    "path": str(ep),
                    "sha256": actual_sha,
                    "attempts": 0,
                    "error": "",
                    "skipped_duplicate": True,
                }

    target_dir = Path(dest_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    fallback_ext = _normalize_ext(ext)
    base_final_path = allocate_numbered_path(target_dir, number, prompt, fallback_ext)
    attempts_limit = max(1, int(max_attempts))
    delay = max(0.0, float(retry_delay))
    last_error = ""

    for attempt in range(1, attempts_limit + 1):
        part_path = base_final_path.with_name(base_final_path.name + f".part.{attempt}")
        try:
            if callable(fetch_fn):
                res = fetch_fn(part_path)
            else:
                res = fetch_fn
            detected_ext = _materialize_fetch_result(res, part_path, url_downloader)
            chosen_ext = _resolve_detected_ext(detected_ext, fallback_ext, kind)

            if not part_path.is_file():
                raise RuntimeError("Không tạo được file tạm sau khi tải xuống.")

            if chosen_ext != fallback_ext:
                final_path = allocate_numbered_path(target_dir, number, prompt, chosen_ext)
                renamed_part = final_path.with_name(final_path.name + f".part.{attempt}")
                if renamed_part != part_path:
                    os.replace(part_path, renamed_part)
                    part_path = renamed_part
            else:
                final_path = base_final_path

            valid, reason = verify_media_file(part_path, kind)
            if not valid:
                raise RuntimeError(reason or "File tải xuống không hợp lệ.")

            digest = sha256_file(part_path)
            if final_path.exists():
                final_path = allocate_numbered_path(target_dir, number, prompt, chosen_ext)

            os.replace(part_path, final_path)
            if not final_path.is_file():
                raise RuntimeError("Không tìm thấy file sau khi lưu.")

            return {
                "ok": True,
                "path": str(final_path),
                "sha256": digest,
                "attempts": attempt,
                "error": "",
                "skipped_duplicate": False,
            }
        except Exception as exc:
            last_error = str(exc) or type(exc).__name__
            if attempt < attempts_limit and delay > 0:
                time.sleep(delay)
        finally:
            try:
                part_path.unlink(missing_ok=True)
            except OSError:
                pass

    return {
        "ok": False,
        "path": "",
        "sha256": "",
        "attempts": attempts_limit,
        "error": last_error,
        "skipped_duplicate": False,
    }
