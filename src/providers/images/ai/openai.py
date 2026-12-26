from .openai_compatible import generate_image as compat_generate_image
from .openai_compatible import generate_text as compat_generate_text

LABEL = "OpenAI"
AUTH = "required"
KEY_URL = "https://platform.openai.com/api-keys"
SUMMARY = "needs an API key; uses the configured OpenAI image model"
IMAGE_MODEL_KEY = "model"
DEFAULT_SETTINGS = {"model": "dall-e-3"}


def _official(config: dict, model: str) -> dict:
    from src.ai_setup import adapter_key, missing_key_message

    cfg = config.copy()
    cfg.setdefault("base_url", "https://api.openai.com/v1")
    cfg.setdefault("model", model)
    cfg["api_key"] = adapter_key(config)
    if not cfg["api_key"]:
        raise ValueError(missing_key_message("openai"))
    return cfg


def generate_image(prompt: str, seed: int, config: dict, width: int, height: int):
    return compat_generate_image(prompt, seed, _official(config, "dall-e-3"), width, height)


def generate_text(prompt: str, seed: int, config: dict):
    return compat_generate_text(prompt, seed, _official(config, "gpt-4o-mini"))
