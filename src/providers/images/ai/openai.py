from .openai_compatible import generate_image as compat_generate_image
from .openai_compatible import generate_text as compat_generate_text

LABEL = "OpenAI"
AUTH = "required"
KEY_URL = "https://platform.openai.com/api-keys"
SUMMARY = "needs an API key; uses the configured OpenAI image model"
IMAGE_MODEL_KEY = "model"
TEXT_MODEL_KEY = "text_model"
DEFAULT_IMAGE_MODEL = "dall-e-3"
DEFAULT_TEXT_MODEL = "gpt-4o-mini"
DEFAULT_SETTINGS = {"model": DEFAULT_IMAGE_MODEL, "text_model": DEFAULT_TEXT_MODEL}


def _official(config: dict, model: str) -> dict:
    from src.ai_setup import adapter_key, missing_key_message

    cfg = config.copy()
    cfg.setdefault("base_url", "https://api.openai.com/v1")
    cfg["model"] = model
    cfg["api_key"] = adapter_key(config)
    if not cfg["api_key"]:
        raise ValueError(missing_key_message("openai"))
    return cfg


def generate_image(prompt: str, seed: int, config: dict, width: int, height: int):
    model = config.get("model") or DEFAULT_IMAGE_MODEL
    return compat_generate_image(prompt, seed, _official(config, model), width, height)


def generate_text(prompt: str, seed: int, config: dict):
    model = config.get("text_model") or DEFAULT_TEXT_MODEL
    return compat_generate_text(prompt, seed, _official(config, model))
