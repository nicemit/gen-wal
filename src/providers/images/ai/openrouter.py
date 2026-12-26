import base64
import math
from io import BytesIO

import requests
from PIL import Image

BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_TEXT_MODEL = "google/gemma-4-31b-it:free"
DEFAULT_IMAGE_MODEL = "bytedance-seed/seedream-5-0-flash"
# Image models accept a fixed set of ratios; these are supported by all of
# the common ones. The canvas is cover-cropped from the nearest ratio.
DEFAULT_ASPECT_RATIOS = ("1:1", "4:3", "3:4", "3:2", "2:3", "16:9", "9:16", "21:9")

LABEL = "OpenRouter"
AUTH = "required"
KEY_URL = "https://openrouter.ai/keys"
SUMMARY = "needs an API key; uses the configured image model (up to 2K, nearest supported aspect ratio)"
IMAGE_MODEL_KEY = "image_model"
TEXT_MODEL_KEY = "model"
DEFAULT_SETTINGS = {"image_model": DEFAULT_IMAGE_MODEL, "model": DEFAULT_TEXT_MODEL}


def _headers(config: dict) -> dict:
    from src.ai_setup import adapter_key, missing_key_message

    api_key = adapter_key(config)
    if not api_key:
        raise ValueError(missing_key_message("openrouter"))
    return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}


def _base_url(config: dict) -> str:
    return config.get("base_url", BASE_URL).rstrip("/")


def list_image_models() -> list[dict]:
    """Text-to-image models from OpenRouter's public catalog that can fill a 16:9 canvas."""
    response = requests.get(f"{BASE_URL}/images/models", headers={"User-Agent": "gen-wal"}, timeout=15)
    response.raise_for_status()
    models = []
    for model in response.json().get("data", []):
        inputs = (model.get("architecture") or {}).get("input_modalities") or []
        params = model.get("supported_parameters") or {}
        ratios = (params.get("aspect_ratio") or {}).get("values") or []
        if "text" not in inputs or "16:9" not in ratios:
            continue
        tiers = (params.get("resolution") or {}).get("values") or []
        models.append({
            "id": model["id"],
            "name": model.get("name", ""),
            "aliases": [],
            "ultrawide": "21:9" in ratios,
            "max_resolution": tiers[-1] if tiers else "",
            "key_required": True,
        })
    return models


def list_text_models() -> list[dict]:
    """Chat models from OpenRouter's public catalog (used for legacy AI quotes)."""
    response = requests.get(f"{BASE_URL}/models", headers={"User-Agent": "gen-wal"}, timeout=15)
    response.raise_for_status()
    models = []
    for model in response.json().get("data", []):
        outputs = (model.get("architecture") or {}).get("output_modalities") or ["text"]
        if "text" not in outputs:
            continue
        models.append({
            "id": model["id"],
            "name": model.get("name", ""),
            "aliases": [],
            "free": model["id"].endswith(":free"),
            "key_required": True,
        })
    return models


def _ratio_value(label: str) -> float:
    left, _, right = str(label).partition(":")
    return float(left) / float(right)


def _aspect_ratio(width: int, height: int, choices=DEFAULT_ASPECT_RATIOS) -> str:
    """Nearest supported aspect ratio, compared on a log scale."""
    target = math.log(width / height)
    return min(choices, key=lambda label: abs(math.log(_ratio_value(label)) - target))


def _resolution_tier(width: int, height: int) -> str:
    return "2K" if max(width, height) > 1400 else "1K"


def request_details(config: dict, width: int, height: int) -> dict:
    choices = config.get("aspect_ratios") or DEFAULT_ASPECT_RATIOS
    return {
        "model": config.get("image_model", DEFAULT_IMAGE_MODEL),
        "aspect_ratio": _aspect_ratio(width, height, tuple(choices)),
        "resolution": config.get("image_resolution") or _resolution_tier(width, height),
    }


def generate_text(prompt: str, seed: int, config: dict):
    payload = {
        "model": config.get("model", DEFAULT_TEXT_MODEL),
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.7,
        "max_tokens": 100,
    }
    response = requests.post(f"{_base_url(config)}/chat/completions", headers=_headers(config), json=payload, timeout=60)
    if not response.ok:
        raise RuntimeError(f"OpenRouter text API error ({response.status_code}): {response.text}")
    return response.json()["choices"][0]["message"]["content"].strip('"\' \n')


def generate_image(prompt: str, seed: int, config: dict, width: int, height: int):
    details = request_details(config, width, height)
    payload = {
        "model": details["model"],
        "prompt": prompt,
        "aspect_ratio": details["aspect_ratio"],
        "resolution": details["resolution"],
        "response_format": "b64_json",
    }
    url = f"{_base_url(config)}/images"
    response = requests.post(url, headers=_headers(config), json=payload, timeout=180)
    if response.status_code == 400 and "resolution" in response.text.lower():
        payload.pop("resolution")
        response = requests.post(url, headers=_headers(config), json=payload, timeout=180)
    if not response.ok:
        raise RuntimeError(f"OpenRouter image API error ({response.status_code}): {response.text[:500]}")

    item = response.json()["data"][0]
    if item.get("b64_json"):
        return Image.open(BytesIO(base64.b64decode(item["b64_json"])))
    if item.get("url"):
        return Image.open(BytesIO(requests.get(item["url"], timeout=120).content))
    raise RuntimeError("OpenRouter returned neither b64_json nor url")
