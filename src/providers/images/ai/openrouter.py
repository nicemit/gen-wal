import base64
import math
from io import BytesIO

import requests
from PIL import Image

BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_TEXT_MODEL = "google/gemma-4-31b-it:free"
DEFAULT_IMAGE_MODEL = "bytedance-seed/seedream-5-0-flash"

def _headers(config: dict) -> dict:
    from src.ai_setup import resolve_api_key

    api_key = resolve_api_key(config, "openrouter")
    if not api_key:
        raise ValueError("OpenRouter requires an 'api_key' in the ai config block or OPENROUTER_API_KEY env var.")
    return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

def _base_url(config: dict) -> str:
    return config.get("base_url", BASE_URL).rstrip("/")

def _aspect_ratio(width: int, height: int) -> str:
    divisor = math.gcd(width, height)
    return f"{width // divisor}:{height // divisor}"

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
    payload = {
        "model": config.get("image_model", DEFAULT_IMAGE_MODEL),
        "prompt": prompt,
        "aspect_ratio": _aspect_ratio(width, height),
        "response_format": "b64_json",
    }
    response = requests.post(f"{_base_url(config)}/images", headers=_headers(config), json=payload, timeout=120)
    if not response.ok:
        raise RuntimeError(f"OpenRouter image API error ({response.status_code}): {response.text}")

    item = response.json()["data"][0]
    if item.get("b64_json"):
        return Image.open(BytesIO(base64.b64decode(item["b64_json"])))
    if item.get("url"):
        return Image.open(BytesIO(requests.get(item["url"], timeout=120).content))
    raise RuntimeError("OpenRouter returned neither b64_json nor url")
