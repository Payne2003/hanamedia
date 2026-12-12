"""Image Generation Studio backend: Provider Capability Registry & AI Prompt Assistant.

Honest capability reporting: only exposes controls actually supported by real HanaMedia
image providers (Muse & Veo/Google Flow/Imagen). Never invents fake CFG/seed/inpainting
controls that the underlying provider does not accept.
"""
from __future__ import annotations

from typing import Any

PROMPT_MODES: tuple[dict[str, str], ...] = (
    {"id": "keep_idea", "vi": "Giữ nguyên ý tưởng", "en": "Keep Idea"},
    {"id": "enhance_details", "vi": "Nâng cao chi tiết", "en": "Enhance Details"},
    {"id": "cinematic", "vi": "Điện ảnh (Cinematic)", "en": "Cinematic"},
    {"id": "photorealistic", "vi": "Siêu thực (Photorealistic)", "en": "Photorealistic"},
    {"id": "optimize_model", "vi": "Tối ưu cho Model đang chọn", "en": "Optimize for Active Model"},
    {"id": "rewrite", "vi": "Viết lại chuyên nghiệp", "en": "Professional Rewrite"},
)

CAMERA_ANGLES = ("", "Eye-level", "Low Angle", "High Angle", "Over-the-shoulder", "Close-up", "Wide Establishing", "Bird's-eye View", "Dutch Angle")
LIGHTING_STYLES = ("", "Golden Hour", "Soft Natural Daylight", "Volumetric Cinematic", "Rim Backlighting", "Dramatic Low-key", "Studio Softbox", "Blue Hour")
COMPOSITIONS = ("", "Rule of Thirds", "Centered Symmetry", "Leading Lines", "Shallow Depth of Field", "Foreground Framing", "Wide Environmental Scale")
LENS_STYLES = ("", "35mm Anamorphic", "50mm Prime f/1.4", "85mm Portrait", "24mm Wide Cinema", "100mm Macro", "200mm Telephoto Wildlife")


def provider_capabilities(store, key_vault=None) -> list[dict[str, Any]]:
    """Return real, verified capabilities for every image provider currently integrated in HanaMedia."""
    with store.connect() as db:
        muse_accounts = db.execute("SELECT COUNT(*) FROM accounts WHERE enabled=1").fetchone()[0]
    google_key = ""
    if key_vault is not None:
        try:
            google_key = key_vault.credential("gemini")[0]
        except Exception:  # noqa: BLE001
            google_key = ""
    flow_ready = bool(store.setting("veo_flow_ready") or store.setting("veo_mode") == "flow")

    return [
        {
            "id": "muse",
            "name": "Muse Image (Reference Studio)",
            "available": int(muse_accounts) > 0,
            "status_note": f"{muse_accounts} tài khoản Muse đang bật" if muse_accounts else "Chưa có tài khoản Muse nào được bật",
            "aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4"],
            "supports_reference_image": True,
            "max_reference_images": 10,
            "supports_negative_prompt": False,
            "supports_seed": False,
            "supports_batch_count": True,
            "max_batch_count": 4,
            "supports_resolution": False,
        },
        {
            "id": "veo",
            "name": "Google Flow / Imagen (Veo Engine)",
            "available": bool(google_key or flow_ready),
            "status_note": "Google API Key đã cấu hình" if google_key else ("Google Flow sẵn sàng" if flow_ready else "Chưa cấu hình Google API Key hoặc đăng nhập Flow"),
            "aspect_ratios": ["16:9", "9:16", "1:1", "4:3", "3:4"],
            "supports_reference_image": True,
            "max_reference_images": 4,
            "supports_negative_prompt": True,
            "supports_seed": False,
            "supports_batch_count": True,
            "max_batch_count": 4,
            "supports_resolution": False,
        },
    ]


class ImagePromptAssistant:
    """Optimizes image prompts via configured AI Provider (or honest structured cinematographic builder fallback)."""

    def __init__(self, ai_providers=None):
        self.ai_providers = ai_providers

    def optimize(
        self,
        prompt: str,
        *,
        mode: str = "enhance_details",
        model: str = "muse",
        aspect_ratio: str = "16:9",
        camera: str = "",
        lighting: str = "",
        composition: str = "",
        lens: str = "",
        target_language: str = "en",
        character_context: str = "",
    ) -> dict[str, Any]:
        base = str(prompt or "").strip()
        if not base:
            raise ValueError("Nhập mô tả ý tưởng hoặc prompt trước khi tối ưu.")

        # Try real LLM provider first if available
        if self.ai_providers is not None and hasattr(self.ai_providers, "invoke_structured"):
            sys_prompt = (
                "You are a Principal AI Image Prompt Engineer. Return ONLY the single final optimized image prompt "
                "(no markdown quotes or preamble). Preserve the core subject and intent while making lighting, framing, "
                "texture, and visual clarity concrete."
            )
            user_prompt = (
                f"Mode: {mode}\nTarget Model: {model}\nAspect Ratio: {aspect_ratio}\n"
                f"Output Language: {target_language}\n"
                f"Camera Angle: {camera or 'auto'}\nLighting: {lighting or 'auto'}\n"
                f"Composition: {composition or 'auto'}\nLens: {lens or 'auto'}\n"
                f"Character Consistency Anchor: {character_context or 'none'}\n"
                f"User Input:\n{base}"
            )
            try:
                res = self.ai_providers.invoke_structured(
                    "planning",
                    system_prompt=sys_prompt,
                    user_prompt=user_prompt,
                    timeout_sec=45,
                    allow_network=True,
                )
                pid = str(res.get("provider_id") or res.get("provider") or "")
                out = str(res.get("content") or "").strip()
                if res.get("ok") and out and pid != "local_deterministic":
                    return {
                        "prompt": out,
                        "engine": pid,
                        "mode": mode,
                        "model": model,
                        "language": target_language,
                    }
            except Exception:  # noqa: BLE001
                pass

        # Deterministic cinematographic prompt builder (explicitly tagged as structured_builder, never fakes LLM)
        parts = [base]
        if character_context.strip():
            parts.append(f"consistent character: {character_context.strip()}")
        if mode == "cinematic":
            parts.append("cinematic film still, atmospheric depth, rich dynamic range, 35mm film color grading")
        elif mode == "photorealistic":
            parts.append("photorealistic photography, natural skin and surface micro-textures, crisp focus, authentic optics")
        elif mode == "enhance_details":
            parts.append("highly detailed textures, clear subject separation, natural environmental storytelling")
        elif mode == "optimize_model":
            if model == "veo":
                parts.append("clean photographic framing optimized for Google Imagen / Flow, coherent anatomy, sharp subject")
            else:
                parts.append("high-coherence visual framing optimized for Muse reference continuity, crisp focal subject")
        elif mode == "rewrite":
            parts.append("masterpiece visual composition, balanced foreground-midground-background hierarchy, lifelike lighting")

        if camera:
            parts.append(f"{camera} camera angle")
        if composition:
            parts.append(f"{composition} composition")
        if lighting:
            parts.append(f"{lighting} lighting")
        if lens:
            parts.append(f"shot on {lens}")
        parts.append(f"aspect ratio {aspect_ratio}")

        return {
            "prompt": ", ".join(p.strip(" ,.") for p in parts if p.strip()),
            "engine": "structured_builder",
            "mode": mode,
            "model": model,
            "language": target_language,
        }
