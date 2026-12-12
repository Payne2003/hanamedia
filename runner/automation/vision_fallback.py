"""AI Vision Fallback & Optional OpenCV/Pillow Visual State Detector (Sections XIII & XIV).

Strict Guardrails:
1. Vision is NEVER the primary interaction path — only Level-5 fallback after Semantic/Attribute/DOM/AX fail.
2. NEVER solves, clicks, or interacts with CAPTCHAs, anti-bot gates, login passwords, or OTP screens.
3. NEVER clicks unconfirmed payment, billing, subscription, upgrade, account deletion, or credit-spending actions.
4. Enforces `ActionValidator` bounds check `(0 <= x < viewport_w, 0 <= y < viewport_h)`, action allowlist,
   confidence floor (`>= 0.80`), and `max_vision_steps = 3` per task to prevent runaway loops.
5. Requires explicit user opt-in (`automation_allow_cloud_vision = True`) before sending any screenshot to a cloud model.
6. OpenCV (`cv2`) is completely optional (lazy-imported); falls back cleanly to Pillow pixel/region analysis.
"""
from __future__ import annotations

import importlib.util
import io
from typing import Any

from .interfaces import BrowserAutomationEngine

ALLOWED_VISION_ACTIONS = frozenset({"click", "fill", "select", "wait", "abort"})

BLOCKED_FINANCIAL_KEYWORDS = (
    "purchase",
    "buy",
    "checkout",
    "billing",
    "upgrade",
    "subscribe",
    "payment",
    "pay",
    "delete account",
    "mua",
    "thanh toán",
    "nâng cấp",
    "xóa tài khoản",
    "trừ tín dụng",
    "spend credit",
)

BLOCKED_CAPTCHA_KEYWORDS = (
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
    "i am not a robot",
    "xác minh bạn là con người",
)


def is_opencv_available() -> bool:
    try:
        return importlib.util.find_spec("cv2") is not None
    except Exception:  # noqa: BLE001
        return False


class ActionValidator:
    """Validates every AI Vision action proposal before any browser execution can occur."""

    def __init__(self, *, min_confidence: float = 0.80, max_steps_per_job: int = 3):
        self.min_confidence = float(min_confidence)
        self.max_steps_per_job = int(max_steps_per_job)

    def validate(
        self,
        proposal: dict[str, Any],
        *,
        viewport_width: int,
        viewport_height: int,
        step_index: int = 0,
        allow_credit_action: bool = False,
    ) -> dict[str, Any]:
        if step_index >= self.max_steps_per_job:
            return {
                "ok": False,
                "manual_intervention_required": True,
                "reason": f"Đã vượt giới hạn {self.max_steps_per_job} bước AI Vision cho một tác vụ.",
            }

        action = str(proposal.get("action") or "").strip().lower()
        if action not in ALLOWED_VISION_ACTIONS:
            return {"ok": False, "reason": f"Hành động Vision '{action}' không nằm trong danh sách cho phép."}

        target_desc = (
            f"{proposal.get('target', '')} {proposal.get('reason', '')} {proposal.get('label', '')}"
        ).lower()

        if any(kw in target_desc for kw in BLOCKED_CAPTCHA_KEYWORDS):
            return {
                "ok": False,
                "captcha_blocked": True,
                "manual_intervention_required": True,
                "reason": "Chính sách bảo mật cấm AI tự động tương tác với CAPTCHA / xác minh con người.",
            }

        if not allow_credit_action and any(kw in target_desc for kw in BLOCKED_FINANCIAL_KEYWORDS):
            return {
                "ok": False,
                "financial_blocked": True,
                "manual_intervention_required": True,
                "reason": "Chặn thao tác Vision liên quan đến thanh toán / nâng cấp / tiêu tốn tín dụng chưa xác nhận.",
            }

        if action == "abort":
            return {"ok": True, "action": "abort"}

        confidence = float(proposal.get("confidence") or 0.0)
        if confidence < self.min_confidence:
            return {
                "ok": False,
                "manual_intervention_required": True,
                "reason": f"Độ tin cậy Vision ({confidence:.2f}) thấp hơn ngưỡng an toàn ({self.min_confidence:.2f}).",
            }

        if action in ("click", "fill", "select"):
            coords = proposal.get("coordinates")
            if not isinstance(coords, (list, tuple)) or len(coords) != 2:
                return {"ok": False, "reason": "Thiếu tọa độ [x, y] hợp lệ."}
            x, y = float(coords[0]), float(coords[1])
            if not (0 < x < viewport_width and 0 < y < viewport_height):
                return {
                    "ok": False,
                    "reason": f"Tọa độ ({x}, {y}) nằm ngoài vùng hiển thị ({viewport_width}x{viewport_height}).",
                }

        return {"ok": True, "validated_proposal": proposal}


class VisualStateDetector:
    """DPI-aware visual helper using optional OpenCV (`cv2`) with pure Pillow fallback."""

    @staticmethod
    def frame_motion_ratio(png_a: bytes, png_b: bytes) -> float:
        """Measure normalized visual change [0.0, 1.0] between two screenshots (detects active spinners/progress)."""
        from PIL import Image, ImageChops

        with Image.open(io.BytesIO(png_a)) as ia, Image.open(io.BytesIO(png_b)) as ib:
            ga = ia.convert("L").resize((160, 90))
            gb = ib.convert("L").resize((160, 90))
            diff = ImageChops.difference(ga, gb)
            hist = diff.histogram()
            changed = sum(count for val, count in enumerate(hist) if val > 12)
            return round(changed / (160.0 * 90.0), 4)

    @staticmethod
    def match_template(
        screenshot_png: bytes,
        template_png: bytes,
        *,
        dpi_scales: tuple[float, ...] = (1.0, 1.25, 1.5, 2.0),
        threshold: float = 0.86,
    ) -> dict[str, Any]:
        """Optional OpenCV multi-scale DPI template match; degrades cleanly when `cv2` is not installed."""
        if not is_opencv_available():
            return {"ok": False, "opencv_available": False, "reason": "OpenCV (cv2) không cài đặt; bỏ qua template matching."}
        import cv2
        import numpy as np

        hay_arr = np.frombuffer(screenshot_png, dtype=np.uint8)
        ndl_arr = np.frombuffer(template_png, dtype=np.uint8)
        hay = cv2.imdecode(hay_arr, cv2.IMREAD_GRAYSCALE)
        ndl_orig = cv2.imdecode(ndl_arr, cv2.IMREAD_GRAYSCALE)
        if hay is None or ndl_orig is None:
            return {"ok": False, "reason": "Không đọc được ảnh screenshot/template."}

        best_score = -1.0
        best_center = (0, 0)
        for scale in dpi_scales:
            tw = max(8, int(round(ndl_orig.shape[1] * scale)))
            th = max(8, int(round(ndl_orig.shape[0] * scale)))
            if tw >= hay.shape[1] or th >= hay.shape[0]:
                continue
            resized = cv2.resize(ndl_orig, (tw, th), interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(hay, resized, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            if float(max_val) > best_score:
                best_score = float(max_val)
                best_center = (int(max_loc[0] + tw // 2), int(max_loc[1] + th // 2))

        if best_score >= threshold:
            return {"ok": True, "confidence": round(best_score, 4), "coordinates": list(best_center)}
        return {"ok": False, "confidence": round(max(0.0, best_score), 4), "reason": "Không khớp ngưỡng template."}


class VisionAutomationService:
    """Bounded Level-5 Visual Fallback coordinator."""

    def __init__(self, store, validator: ActionValidator | None = None, ai_callable=None):
        self.store = store
        self.validator = validator or ActionValidator()
        self._ai_callable = ai_callable
        self._step_counters: dict[str, int] = {}

    def is_cloud_vision_consented(self) -> bool:
        try:
            val = self.store.get_setting("automation_allow_cloud_vision")
            return str(val or "").strip().lower() in ("1", "true", "yes")
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def mask_sensitive_top_bar(screenshot_png: bytes) -> bytes:
        """Mask top browser bar / account avatar strip before sending screenshot to any external vision model."""
        from PIL import Image, ImageDraw

        with Image.open(io.BytesIO(screenshot_png)) as img:
            rgb = img.convert("RGB")
            draw = ImageDraw.Draw(rgb)
            # Redact topright account/email badge region
            w, h = rgb.size
            draw.rectangle([int(w * 0.72), 0, w, min(68, int(h * 0.1))], fill=(24, 26, 32))
            buf = io.BytesIO()
            rgb.save(buf, format="PNG")
            return buf.getvalue()

    def propose_for_element(
        self,
        engine: BrowserAutomationEngine,
        *,
        provider: str,
        element_key: str,
        job_id: str = "adhoc",
    ) -> dict[str, Any]:
        # Never allow vision fallback to click generate/credit buttons without human confirmation
        if "generate" in element_key.lower() or "submit" in element_key.lower() or "pay" in element_key.lower():
            return {
                "ok": False,
                "manual_intervention_required": True,
                "reason": f"Không dùng AI Vision tự động bấm nút tiêu tốn tín dụng ('{element_key}').",
            }
        if self._ai_callable is None or not self.is_cloud_vision_consented():
            return {
                "ok": False,
                "consent_required": not self.is_cloud_vision_consented(),
                "reason": "AI Vision cloud chưa được người dùng bật đồng ý hoặc chưa cấu hình adapter.",
            }

        step = self._step_counters.get(job_id, 0)
        self._step_counters[job_id] = step + 1

        vp = engine.evaluate_js("return {w: window.innerWidth || 1280, h: window.innerHeight || 800};") or {"w": 1280, "h": 800}
        raw_png = engine.screenshot()
        safe_png = self.mask_sensitive_top_bar(raw_png)

        proposal = self._ai_callable(safe_png, provider=provider, element_key=element_key) or {}
        checked = self.validator.validate(
            proposal,
            viewport_width=int(vp.get("w") or 1280),
            viewport_height=int(vp.get("h") or 800),
            step_index=step,
            allow_credit_action=False,
        )
        if not checked.get("ok"):
            return checked
        return {"ok": True, "action": checked["validated_proposal"]}
