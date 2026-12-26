import hashlib
import importlib
import json
import os
from typing import Any, Mapping

from PIL import Image

from src.ai_prompt import ImagePromptSpec, build_image_prompt, palette_hints
from src.providers.base import ImageProvider, get_provider, register_provider

MIN_IMAGE_EDGE = 256


class AIImageProvider(ImageProvider):
    def __init__(self, config):
        self.config = config

    @classmethod
    def name(cls):
        return "ai"

    def generate(self, seed: int, env: dict, theme_hints: dict, width: int, height: int):
        image, _ = self.generate_detailed(
            seed, width, height, palette=env.get("palette"), strict=False
        )
        return image

    def _ai_config(self, request: Mapping[str, Any]) -> dict:
        from src.ai_setup import provider_config, provider_info

        base = self.config.get("ai", {}) if "ai" in self.config else self.config
        ai_config = provider_config(
            base if isinstance(base, Mapping) else {}, str(request.get("backend") or "") or None
        )
        if request.get("model"):
            key = provider_info(ai_config["backend"])["image_model_key"]
            ai_config[key] = str(request["model"])
        return ai_config

    def generate_detailed(
        self,
        seed: int,
        width: int,
        height: int,
        *,
        request: Mapping[str, Any] | None = None,
        palette: Mapping[str, Any] | None = None,
        strict: bool = False,
    ) -> tuple[Image.Image, dict[str, Any]]:
        """Generate a background and describe how it was produced.

        The prompt is built only from *request* visual fields and the canvas
        shape. With *strict*, failures raise ``BackgroundError`` instead of
        falling back to the local generator.
        """
        from src.ai_setup import missing_key_reason, redact
        from src.backgrounds.models import BackgroundError

        request = dict(request or {})
        ai_config = self._ai_config(request)
        backend = ai_config["backend"]
        spec = ImagePromptSpec(
            width=int(width),
            height=int(height),
            description=str(request.get("prompt") or ""),
            style=str(request.get("style") or ""),
            text_side=str(request.get("text_side") or "left"),
            text_vertical=str(request.get("text_vertical") or "center"),
            tone=str(request.get("tone") or "auto"),
            palette=tuple(palette_hints(palette)) if request.get("use_palette", True) else (),
            seed=int(seed),
        )
        prompt = build_image_prompt(spec)
        meta: dict[str, Any] = {
            "generator": "ai",
            "backend": backend,
            "style": spec.resolved_style(),
            "description": spec.subject(),
            "prompt": prompt,
            "seed": int(seed),
            "text_side": spec.text_side,
        }

        def fallback(reason: str, code: str):
            reason = redact(reason, [self.config, ai_config])
            if strict:
                raise BackgroundError(code, reason, details={"provider": backend, "reason": reason})
            print(f"⚠️ AI image unavailable ({reason}). Using the local 'mesh' generator.")
            meta["fallback"] = {"provider": "mesh", "reason": reason, "code": code}
            image = get_provider("image", "mesh", self.config).generate(
                seed, {"palette": dict(palette or {})}, self.config, width, height
            )
            return image, meta

        reason = missing_key_reason(ai_config)
        if reason:
            return fallback(reason, "image_provider_unavailable")
        try:
            module = importlib.import_module(f"src.providers.images.ai.{backend}")
        except ImportError:
            return fallback(f"unknown AI backend {backend!r}", "image_provider_unavailable")
        if not hasattr(module, "generate_image"):
            return fallback(f"AI backend {backend!r} cannot generate images", "image_provider_unavailable")
        details = {}
        if hasattr(module, "request_details"):
            details = dict(module.request_details(ai_config, int(width), int(height)))
        meta.update(details)

        cache_path = _cache_path(backend, details, prompt, seed)
        if os.path.exists(cache_path):
            try:
                image = Image.open(cache_path)
                image.load()
                meta["cached"] = True
                meta["source_size"] = list(image.size)
                return image.convert("RGB"), meta
            except Exception:
                pass

        try:
            image = module.generate_image(prompt, seed, ai_config, int(width), int(height))
            image.load()
            image = image.convert("RGB")
        except Exception as exc:
            return fallback(f"{backend} image generation failed: {exc}", "image_generation_failed")
        if min(image.size) < MIN_IMAGE_EDGE:
            return fallback(
                f"{backend} returned an unusably small image {image.size}",
                "image_generation_failed",
            )
        try:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            image.save(cache_path, "JPEG", quality=95)
        except OSError:
            pass
        meta["cached"] = False
        meta["source_size"] = list(image.size)
        return image, meta


def _cache_path(backend: str, details: Mapping[str, Any], prompt: str, seed: int) -> str:
    from src.config import XDG_CACHE_HOME

    key = json.dumps(
        {"backend": backend, "details": details, "prompt": prompt, "seed": int(seed)},
        sort_keys=True,
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]
    return os.path.join(XDG_CACHE_HOME, "genwal", "ai", f"{digest}.jpg")


register_provider("image", AIImageProvider, origin="ai")
