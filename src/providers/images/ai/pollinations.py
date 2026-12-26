"""Pollinations image backend.

With an API key (``ai.providers.pollinations.api_key`` in the Gen-Wal config)
images come from ``gen.pollinations.ai`` at up to 2048 px. Without a key the
free endpoint is used: it needs no account but is limited to about 1024 px,
adds a small Pollinations mark and allows one image every ~45 s.
"""
import time
import urllib.parse
from io import BytesIO

import requests
from PIL import Image

KEYED_URL = "https://gen.pollinations.ai/image/"
FREE_URL = "https://image.pollinations.ai/prompt/"
MODELS_URL = "https://gen.pollinations.ai/image/models"
DEFAULT_MODEL = "flux"
MAX_EDGE = 2048
FREE_MAX_EDGE = 1024
FREE_LIMITATIONS = ["watermark", "max_1024px", "rate_limited"]
MAX_RATE_LIMIT_WAIT = 60

LABEL = "Pollinations"
AUTH = "optional"
KEY_URL = "https://pollinations.ai"
SUMMARY = (
    "works without a key on the free tier (1024 px, watermark, about one image "
    "every 45 s); a key enables up to 2048 px"
)
IMAGE_MODEL_KEY = "image_model"
DEFAULT_SETTINGS = {"image_model": DEFAULT_MODEL}


def _api_key(config: dict) -> str:
    from src.ai_setup import adapter_key

    return adapter_key(config)


def list_image_models() -> list[dict]:
    """Image models in the Pollinations catalog; paid-only models need a key."""
    response = requests.get(MODELS_URL, headers={"User-Agent": "gen-wal"}, timeout=15)
    response.raise_for_status()
    models = []
    for model in response.json():
        if model.get("output_modalities", ["image"]) != ["image"] or model.get("community"):
            continue
        if (model.get("health") or {}).get("listed") is False:
            continue
        models.append({
            "id": model["name"],
            "name": model.get("title", ""),
            "aliases": list(model.get("aliases") or []),
            "ultrawide": None,
            "max_resolution": "",
            "key_required": bool(model.get("paid_only")),
        })
    return models


def _request_size(width: int, height: int, max_edge: int) -> tuple[int, int]:
    scale = min(1.0, max_edge / max(width, height))
    return (
        max(64, int(round(width * scale / 16)) * 16),
        max(64, int(round(height * scale / 16)) * 16),
    )


def request_details(config: dict, width: int, height: int) -> dict:
    keyed = bool(_api_key(config))
    w, h = _request_size(width, height, MAX_EDGE if keyed else FREE_MAX_EDGE)
    details = {
        "model": config.get("image_model") or DEFAULT_MODEL,
        "request_size": [w, h],
        "tier": "api_key" if keyed else "free",
    }
    if not keyed:
        details["limitations"] = list(FREE_LIMITATIONS)
    return details


def _retry_after(response) -> float:
    try:
        return float(response.headers.get("Retry-After", ""))
    except ValueError:
        pass
    try:
        message = response.json().get("error", {}).get("message", "")
    except ValueError:
        message = ""
    for token in message.replace("s,", " ").split():
        if token.rstrip("s.").isdigit():
            return float(token.rstrip("s."))
    return 46.0


def generate_image(prompt: str, seed: int, config: dict, width: int, height: int):
    details = request_details(config, width, height)
    key = _api_key(config)
    w, h = details["request_size"]
    params = {
        "model": details["model"],
        "width": w,
        "height": h,
        "seed": int(seed) % 2147483647,
        "nologo": "true",
        "enhance": "false",
        "safe": "true",
    }
    headers = {"User-Agent": "gen-wal"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = (KEYED_URL if key else FREE_URL) + urllib.parse.quote(prompt, safe="")
    response = requests.get(url, params=params, headers=headers, timeout=180)
    if response.status_code in (402, 429) and not key:
        wait = _retry_after(response)
        if wait > MAX_RATE_LIMIT_WAIT:
            raise RuntimeError("Pollinations free limit reached; try again shortly or add an API key")
        time.sleep(wait + 1)
        response = requests.get(url, params=params, headers=headers, timeout=180)
    content_type = response.headers.get("content-type", "")
    if not response.ok or not content_type.startswith("image/"):
        raise RuntimeError(
            f"Pollinations image API error ({response.status_code}): {response.text[:300]}"
        )
    return Image.open(BytesIO(response.content))
