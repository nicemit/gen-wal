"""Optional AI setup: API key detection and ``genwal ai enable|disable|status``.

Gen-Wal works fully without an API key using the local image generators and
the bundled quote list. AI providers are opt-in; when they are selected but no
key is available they fall back to the local providers without contacting the
remote service.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from typing import Any, Mapping

KEY_ENV_VARS = {
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
}
LOCAL_IMAGE_PROVIDER = "mesh"
LOCAL_QUOTE_PROVIDER = "csv"
DEFAULT_TEXT_MODEL = "google/gemma-4-31b-it:free"
KEY_SIGNUP_URL = "https://openrouter.ai/keys"


def _usable_key(value: Any) -> str:
    text = str(value or "").strip()
    if not text or text.upper().startswith("YOUR_") or text.endswith("_HERE"):
        return ""
    return text


def resolve_api_key(ai_config: Mapping[str, Any] | None, backend: str | None = None) -> str:
    """Return the configured API key for ``backend`` (config first, then env).

    Placeholder values such as ``YOUR_OPENROUTER_API_KEY`` count as missing.
    """
    ai_config = ai_config or {}
    backend = backend or str(ai_config.get("backend") or "openrouter")
    key = _usable_key(ai_config.get("api_key"))
    if key:
        return key
    env_var = KEY_ENV_VARS.get(backend)
    return _usable_key(os.environ.get(env_var, "")) if env_var else ""


def missing_key_reason(ai_config: Mapping[str, Any] | None) -> str | None:
    """Explain why an AI call cannot be made, or return None if it can."""
    ai_config = ai_config or {}
    backend = str(ai_config.get("backend") or "openrouter")
    env_var = KEY_ENV_VARS.get(backend)
    if env_var and not resolve_api_key(ai_config, backend):
        return (
            f"no {backend} API key configured (set one with "
            f"'genwal ai enable --key ...' or {env_var})"
        )
    return None


def ai_status(config: Mapping[str, Any]) -> dict[str, Any]:
    ai_config = config.get("ai") if isinstance(config.get("ai"), Mapping) else {}
    backend = str(ai_config.get("backend") or "openrouter")
    image_provider = config.get("image_provider", LOCAL_IMAGE_PROVIDER)
    quote_provider = config.get("quote_provider", LOCAL_QUOTE_PROVIDER)
    has_key = bool(resolve_api_key(ai_config, backend)) or backend not in KEY_ENV_VARS
    return {
        "enabled": image_provider == "ai" or quote_provider == "ai",
        "image_provider": image_provider,
        "quote_provider": quote_provider,
        "backend": backend,
        "key_configured": has_key,
        "model": ai_config.get("model"),
        "image_model": ai_config.get("image_model"),
    }


def _fetch_model_ids(url: str) -> list[str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "gen-wal"})
        with urllib.request.urlopen(req, timeout=15) as response:
            return [model["id"] for model in json.load(response).get("data", [])]
    except Exception as exc:  # network is optional here
        print(f"  Could not fetch the OpenRouter model list ({exc}); keeping current models.")
        return []


def choose_openrouter_models(ai_config: dict[str, Any]) -> None:
    """Pick a free text model, and a free image model if one exists."""
    free_text = [
        model for model in _fetch_model_ids("https://openrouter.ai/api/v1/models")
        if model.endswith(":free")
    ]
    if free_text:
        ai_config["model"] = DEFAULT_TEXT_MODEL if DEFAULT_TEXT_MODEL in free_text else free_text[0]
        print(f"  Text model  : {ai_config['model']} (free)")
    free_image = [
        model for model in _fetch_model_ids("https://openrouter.ai/api/v1/images/models")
        if model.endswith(":free")
    ]
    if free_image:
        ai_config["image_model"] = free_image[0]
        print(f"  Image model : {ai_config['image_model']} (free)")


def enable_ai(
    *,
    key: str | None = None,
    backend: str | None = None,
    images: bool = True,
    quotes: bool = True,
    model_lookup: bool = True,
) -> dict[str, Any]:
    """Switch image and/or quote generation to AI and optionally store a key."""
    from src.config import load_config, mutate_config

    current = load_config()
    current_ai = current.get("ai") if isinstance(current.get("ai"), Mapping) else {}
    target_backend = backend or str(current_ai.get("backend") or "openrouter")
    candidate = dict(current_ai, backend=target_backend)
    if key is not None:
        candidate["api_key"] = key.strip()
    reason = missing_key_reason(candidate)
    if reason:
        raise ValueError(f"Cannot enable AI: {reason}. Create a key at {KEY_SIGNUP_URL}")
    if model_lookup and target_backend == "openrouter":
        choose_openrouter_models(candidate)
    if not _usable_key(candidate.get("api_key")):
        candidate.pop("api_key", None)

    def mutate(cfg: dict[str, Any]) -> None:
        cfg["ai"] = candidate
        if images:
            cfg["image_provider"] = "ai"
        if quotes:
            cfg["quote_provider"] = "ai"

    mutate_config(mutate)
    return ai_status(load_config())


def disable_ai(*, forget_key: bool = False) -> dict[str, Any]:
    """Switch back to the local providers (no network, no key needed)."""
    from src.config import load_config, mutate_config

    def mutate(cfg: dict[str, Any]) -> None:
        if cfg.get("image_provider", "ai") == "ai":
            cfg["image_provider"] = LOCAL_IMAGE_PROVIDER
        if cfg.get("quote_provider", "ai") == "ai":
            cfg["quote_provider"] = LOCAL_QUOTE_PROVIDER
        if forget_key and isinstance(cfg.get("ai"), dict):
            cfg["ai"].pop("api_key", None)

    mutate_config(mutate)
    return ai_status(load_config())


def add_ai_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "ai",
        help="Optional AI quotes and images (works without a key by default)",
        description=(
            "Gen-Wal works without an API key using local image generators and "
            "the bundled quotes. Enable AI to generate quotes and images with "
            "OpenRouter or another backend."
        ),
    )
    sub = parser.add_subparsers(dest="ai_command")
    status_p = sub.add_parser("status", help="Show whether AI is enabled and a key is set")
    status_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    enable_p = sub.add_parser("enable", help="Use AI for quotes and images")
    enable_p.add_argument(
        "--key",
        default=None,
        help="API key to store; '-' reads it from stdin (default: the backend's env var)",
    )
    enable_p.add_argument(
        "--backend",
        default=None,
        choices=("openrouter", "openai", "openai_compatible", "ollama"),
        help="AI backend (default: current backend or openrouter)",
    )
    scope = enable_p.add_mutually_exclusive_group()
    scope.add_argument("--quotes-only", action="store_true", help="Only generate quotes with AI")
    scope.add_argument("--images-only", action="store_true", help="Only generate images with AI")
    enable_p.add_argument(
        "--no-model-lookup",
        action="store_true",
        help="Do not query OpenRouter for current free models",
    )
    disable_p = sub.add_parser("disable", help="Go back to local images and quotes")
    disable_p.add_argument("--forget-key", action="store_true", help="Also remove the stored key")


def run_ai_command(args) -> int:
    from src.config import load_config

    command = getattr(args, "ai_command", None) or "status"
    try:
        if command == "enable":
            key = sys.stdin.readline().strip() if args.key == "-" else args.key
            status = enable_ai(
                key=key,
                backend=args.backend,
                images=not args.quotes_only,
                quotes=not args.images_only,
                model_lookup=not args.no_model_lookup,
            )
            print(f"✅ AI enabled ({status['backend']}).")
        elif command == "disable":
            status = disable_ai(forget_key=args.forget_key)
            print("✅ AI disabled. Using local images and bundled quotes.")
        else:
            status = ai_status(load_config())
            if getattr(args, "json", False):
                print(json.dumps(status, indent=2))
                return 0
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    print(f"  Images : {status['image_provider']}")
    print(f"  Quotes : {status['quote_provider']}")
    if status["enabled"]:
        print(f"  Backend: {status['backend']} (key {'set' if status['key_configured'] else 'missing'})")
    else:
        print(f"  Enable AI later with: genwal ai enable --key <key>  ({KEY_SIGNUP_URL})")
    return 0
