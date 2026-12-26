"""Image-provider configuration and the ``genwal ai`` commands.

Provider selection, credentials and provider settings live only in Gen-Wal's
configuration file (``~/.config/genwal/config.json``). Environment variables
are never consulted::

    "image_provider": "ai",            # "ai" uses ai.backend; a pattern name is local
    "ai": {
        "backend": "openrouter",       # the selected AI image provider
        "providers": {
            "openrouter": {"api_key": "...", "image_model": "..."},
            "pollinations": {"image_model": "flux"}
        }
    }

Each provider keeps its own key and settings, so switching providers never
asks for a key again. Adapters live in ``src/providers/images/ai/<name>.py``
and declare their own authentication requirement (``AUTH``), label, summary
and default settings.
"""
from __future__ import annotations

import difflib
import getpass
import importlib
import json
import sys
import urllib.request
from typing import Any, Callable, Mapping

IMAGE_BACKENDS = ("openrouter", "pollinations", "openai", "openai_compatible", "ollama")
LOCAL = "local"
PROVIDER_CHOICES = IMAGE_BACKENDS + (LOCAL,)
DEFAULT_BACKEND = "openrouter"
LOCAL_IMAGE_PROVIDER = "mesh"
LOCAL_QUOTE_PROVIDER = "csv"
DEFAULT_TEXT_MODEL = "google/gemma-4-31b-it:free"
KEY_SIGNUP_URL = "https://openrouter.ai/keys"
MAX_KEY_LENGTH = 512
MAX_MODEL_LENGTH = 200
SETUP_MENU = ("openrouter", "pollinations", LOCAL)
# Settings in a legacy flat ``ai`` block that always belong to one provider;
# every other flat setting belongs to the flat block's backend.
_LEGACY_OWNED = {"image_model": "openrouter", "pollinations_image_model": "pollinations"}
_LEGACY_RENAMES = {"pollinations_image_model": "image_model"}
_SECRET_FIELDS = frozenset({"api_key", "apikey", "token", "secret", "password"})
_RESOLVED = "__resolved__"


def _usable_key(value: Any) -> str:
    text = str(value or "").strip()
    if not text or text.upper().startswith("YOUR_") or text.upper().endswith("_HERE"):
        return ""
    return text


# ---------------------------------------------------------------- provider metadata

def provider_info(name: str) -> dict[str, Any]:
    """Describe a provider from its adapter module's declarations."""
    if name == LOCAL:
        return {
            "name": LOCAL,
            "label": "Local procedural backgrounds",
            "auth": "none",
            "key_url": "",
            "summary": "no API key; generated on this computer",
            "text": False,
            "images": True,
            "image_model_key": "",
            "defaults": {},
            "known": True,
        }
    module = None
    if name in IMAGE_BACKENDS or name.isidentifier():
        try:
            module = importlib.import_module(f"src.providers.images.ai.{name}")
        except ImportError:
            module = None
    return {
        "name": name,
        "label": getattr(module, "LABEL", name),
        "auth": getattr(module, "AUTH", "optional"),
        "key_url": getattr(module, "KEY_URL", ""),
        "summary": getattr(module, "SUMMARY", ""),
        "text": hasattr(module, "generate_text"),
        "images": hasattr(module, "generate_image"),
        "image_model_key": getattr(module, "IMAGE_MODEL_KEY", "model"),
        "defaults": dict(getattr(module, "DEFAULT_SETTINGS", {})),
        "known": module is not None,
    }


def _ai_block(config: Mapping[str, Any] | None) -> Mapping[str, Any]:
    value = config.get("ai") if isinstance(config, Mapping) else None
    return value if isinstance(value, Mapping) else {}


def active_backend(ai_config: Mapping[str, Any] | None) -> str:
    return str((ai_config or {}).get("backend") or DEFAULT_BACKEND)


def _stored(ai_config: Mapping[str, Any], backend: str) -> Mapping[str, Any]:
    providers = ai_config.get("providers")
    if isinstance(providers, Mapping) and isinstance(providers.get(backend), Mapping):
        return providers[backend]
    return {}


def _legacy_settings(ai_config: Mapping[str, Any], backend: str) -> dict[str, Any]:
    flat_backend = active_backend(ai_config)
    settings: dict[str, Any] = {}
    for key, value in ai_config.items():
        if key in ("backend", "providers") or str(key).startswith("__"):
            continue
        if _LEGACY_OWNED.get(key, flat_backend) == backend:
            settings[_LEGACY_RENAMES.get(key, key)] = value
    return settings


def provider_config(ai_config: Mapping[str, Any] | None, backend: str | None = None) -> dict[str, Any]:
    """The settings an adapter receives: its stored block over legacy flat keys."""
    ai_config = ai_config or {}
    backend = backend or active_backend(ai_config)
    if ai_config.get(_RESOLVED) and active_backend(ai_config) == backend:
        return dict(ai_config)
    effective = _legacy_settings(ai_config, backend)
    effective.update(
        {k: v for k, v in _stored(ai_config, backend).items() if not str(k).startswith("__")}
    )
    effective["backend"] = backend
    effective[_RESOLVED] = True
    return effective


def resolve_api_key(ai_config: Mapping[str, Any] | None, backend: str | None = None) -> str:
    """The stored key for ``backend``; placeholders count as missing."""
    ai_config = ai_config or {}
    backend = backend or active_backend(ai_config)
    key = _usable_key(_stored(ai_config, backend).get("api_key"))
    if key:
        return key
    if active_backend(ai_config) == backend:
        return _usable_key(ai_config.get("api_key"))
    return ""


def adapter_key(settings: Mapping[str, Any]) -> str:
    """The key inside the settings an adapter was given by ``provider_config``."""
    return _usable_key((settings or {}).get("api_key"))


def missing_key_message(backend: str) -> str:
    label = provider_info(backend)["label"]
    return f"no {label} API key is configured. Add one with: genwal ai key set --provider {backend}"


def missing_key_reason(
    ai_config: Mapping[str, Any] | None, backend: str | None = None
) -> str | None:
    """Explain why ``backend`` cannot be called, or return None if it can."""
    ai_config = ai_config or {}
    backend = backend or active_backend(ai_config)
    info = provider_info(backend)
    if not info["known"]:
        return (
            f"unknown image provider {backend!r}. Choose one with: genwal ai provider "
            f"{'|'.join(PROVIDER_CHOICES)}"
        )
    if info["auth"] == "required" and not resolve_api_key(ai_config, backend):
        return missing_key_message(backend)
    return None


# ---------------------------------------------------------------- secrets

def _is_secret_field(name: Any) -> bool:
    name = str(name).lower()
    return name in _SECRET_FIELDS or name.endswith("_api_key") or name.endswith("_token")


def secret_values(config: Any) -> list[str]:
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, Mapping):
            for key, value in node.items():
                if _is_secret_field(key) and isinstance(value, str) and len(value.strip()) >= 4:
                    found.add(value.strip())
                else:
                    walk(value)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item)

    walk(config)
    return sorted(found, key=len, reverse=True)


def redact(text: Any, config: Any) -> str:
    """Replace every credential stored in ``config`` that appears in ``text``."""
    text = str(text)
    for value in secret_values(config):
        text = text.replace(value, "****")
    return text


def mask_secrets(node: Any) -> Any:
    """A copy of ``node`` with credential values replaced by ``<hidden>``."""
    if isinstance(node, Mapping):
        return {
            key: "<hidden>"
            if _is_secret_field(key) and isinstance(value, str) and value.strip()
            else mask_secrets(value)
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [mask_secrets(item) for item in node]
    return node


def validate_key(key: Any) -> str:
    key = str(key or "").strip()
    if not key:
        raise ValueError("The API key is empty")
    if len(key) > MAX_KEY_LENGTH or any(c.isspace() or not c.isprintable() for c in key):
        raise ValueError("That does not look like an API key (it contains spaces or control characters)")
    if not _usable_key(key):
        raise ValueError("That is a placeholder, not an API key")
    return key


# ---------------------------------------------------------------- configuration model

def normalize_ai_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Move legacy flat ``ai`` settings into ``ai.providers.<name>`` in place."""
    ai = dict(_ai_block(cfg))
    raw_providers = ai.get("providers")
    providers = {
        str(name): dict(block)
        for name, block in (raw_providers.items() if isinstance(raw_providers, Mapping) else [])
        if isinstance(block, Mapping)
    }
    flat_backend = active_backend(ai)
    for key in list(ai):
        if key in ("backend", "providers"):
            continue
        if key == "__api_key_note__":
            ai.pop(key)
            continue
        if str(key).startswith("__"):
            continue
        value = ai.pop(key)
        if key == "api_key" and not _usable_key(value):
            continue
        owner = _LEGACY_OWNED.get(key, flat_backend)
        providers.setdefault(owner, {}).setdefault(_LEGACY_RENAMES.get(key, key), value)
    ai["backend"] = flat_backend
    ai["providers"] = providers
    cfg["ai"] = ai
    return cfg


def ai_status(config: Mapping[str, Any]) -> dict[str, Any]:
    from src.config import CONFIG_PATH

    ai = _ai_block(config)
    backend = active_backend(ai)
    image_provider = str(config.get("image_provider", LOCAL_IMAGE_PROVIDER))
    quote_provider = str(config.get("quote_provider", LOCAL_QUOTE_PROVIDER))
    images_ai = image_provider == "ai"
    info = provider_info(backend)
    effective = provider_config(ai, backend)
    key_set = bool(resolve_api_key(ai, backend))
    reason = missing_key_reason(ai, backend)

    providers = []
    for name in IMAGE_BACKENDS:
        pinfo = provider_info(name)
        providers.append(
            {
                "name": name,
                "label": pinfo["label"],
                "auth": pinfo["auth"],
                "key_configured": bool(resolve_api_key(ai, name)),
                "selected": images_ai and name == backend,
                "summary": pinfo["summary"],
            }
        )
    providers.append(
        {
            "name": LOCAL,
            "label": provider_info(LOCAL)["label"],
            "auth": "none",
            "key_configured": False,
            "selected": not images_ai,
            "summary": provider_info(LOCAL)["summary"],
        }
    )

    problems: list[str] = []
    notes: list[str] = []
    if images_ai and reason:
        problems.append(f"{reason}")
    if quote_provider == "ai":
        if reason:
            problems.append(f"AI quotes use {info['label']}, which is not configured; bundled quotes are used")
        elif not info["text"]:
            problems.append(
                f"{info['label']} cannot generate quotes; bundled quotes are used "
                "(set quote_provider back with: genwal config set quote_provider csv)"
            )
    if images_ai and info["auth"] == "optional" and not key_set and backend == "pollinations":
        notes.append(
            "Pollinations is running without a key: the free tier is limited to 1024 px, "
            "adds a watermark and allows about one image every 45 s. Add a key with: "
            "genwal ai key set --provider pollinations"
        )
    if images_ai:
        fallback = {
            "provider": LOCAL_IMAGE_PROVIDER,
            "active": bool(reason),
            "policy": (
                f"Scheduled runs use local '{LOCAL_IMAGE_PROVIDER}' backgrounds when "
                f"{info['label']} is unavailable and record it in the catalog; explicit AI "
                "background requests fail with an error instead."
            ),
        }
    else:
        fallback = {
            "provider": image_provider,
            "active": False,
            "policy": "Local procedural backgrounds are selected; nothing is sent to an image service.",
        }
    model_key = info["image_model_key"]
    return {
        "enabled": images_ai or quote_provider == "ai",
        "image_generation": "ai" if images_ai else "local",
        "active_provider": backend if images_ai else LOCAL,
        "image_provider": image_provider,
        "quote_provider": quote_provider,
        "backend": backend,
        "auth": info["auth"],
        "api_key_set": key_set,
        "key_configured": key_set or info["auth"] != "required",
        "model": effective.get("model"),
        "image_model": (effective.get(model_key) or info["defaults"].get(model_key)) if model_key else None,
        "providers": providers,
        "problems": problems,
        "notes": notes,
        "fallback": fallback,
        "config_path": CONFIG_PATH,
    }


def _mutate(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    from src.config import load_config, mutate_config

    def apply(cfg: dict[str, Any]) -> None:
        normalize_ai_config(cfg)
        change(cfg)

    mutate_config(apply)
    return ai_status(load_config())


def _check_provider(name: str, *, allow_local: bool = True) -> None:
    choices = PROVIDER_CHOICES if allow_local else IMAGE_BACKENDS
    if name not in choices:
        raise ValueError(f"Unknown image provider {name!r}. Choose one of: {', '.join(choices)}")


def set_provider(name: str) -> dict[str, Any]:
    """Select the image provider; stored credentials of every provider are kept."""
    _check_provider(name)

    def change(cfg: dict[str, Any]) -> None:
        if name == LOCAL:
            if cfg.get("image_provider", "ai") == "ai":
                cfg["image_provider"] = LOCAL_IMAGE_PROVIDER
            return
        cfg["ai"]["backend"] = name
        cfg["image_provider"] = "ai"
        stored = cfg["ai"]["providers"].setdefault(name, {})
        for key, value in provider_info(name)["defaults"].items():
            stored.setdefault(key, value)

    return _mutate(change)


def set_key(provider: str, key: str) -> dict[str, Any]:
    _check_provider(provider, allow_local=False)
    info = provider_info(provider)
    if info["auth"] == "none":
        raise ValueError(f"{info['label']} does not use an API key")
    key = validate_key(key)

    def change(cfg: dict[str, Any]) -> None:
        cfg["ai"]["providers"].setdefault(provider, {})["api_key"] = key

    return _mutate(change)


def remove_key(provider: str) -> tuple[dict[str, Any], bool]:
    """Delete one provider's key without changing the selected provider."""
    _check_provider(provider, allow_local=False)
    removed: list[bool] = []

    def change(cfg: dict[str, Any]) -> None:
        stored = cfg["ai"]["providers"].get(provider)
        if isinstance(stored, dict) and "api_key" in stored:
            stored.pop("api_key")
            removed.append(True)

    status = _mutate(change)
    return status, bool(removed)


def list_models(provider: str) -> list[dict[str, Any]] | None:
    """The provider's current image-model catalog, or None if its adapter has none."""
    _check_provider(provider, allow_local=False)
    try:
        module = importlib.import_module(f"src.providers.images.ai.{provider}")
    except ImportError:
        return None
    lister = getattr(module, "list_image_models", None)
    return lister() if lister else None


def current_model(config: Mapping[str, Any], provider: str) -> str:
    key = provider_info(provider)["image_model_key"]
    return str(provider_config(_ai_block(config), provider).get(key) or "")


def find_model(models: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    for model in models:
        if name == model["id"] or name in model.get("aliases", []):
            return model
    return None


def validate_model_name(name: Any) -> str:
    text = str(name or "").strip()
    if not text:
        raise ValueError("The model name is empty")
    if len(text) > MAX_MODEL_LENGTH or any(ch.isspace() or ord(ch) < 32 for ch in text):
        raise ValueError("A model name cannot contain spaces or control characters")
    return text


def set_model(provider: str, name: str | None, *, check: bool = True) -> tuple[dict[str, Any], str]:
    """Set a provider's image model, or with ``name=None`` go back to its default.

    The name is checked against the provider's catalog when it has one; if the
    catalog cannot be fetched the model is saved and the returned note says so.
    """
    _check_provider(provider, allow_local=False)
    info = provider_info(provider)
    field = info["image_model_key"]
    value = info["defaults"].get(field) if name is None else validate_model_name(name)
    note = ""
    if name is not None and check:
        try:
            models = list_models(provider)
        except Exception as exc:  # the catalog is a convenience; never block offline use
            models = None
            note = f"Could not check {info['label']}'s model list ({exc}); saved without checking."
        if models is not None and find_model(models, value) is None:
            close = difflib.get_close_matches(value, [model["id"] for model in models], n=3)
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            raise ValueError(
                f"{value!r} is not in {info['label']}'s current image model list.{hint} "
                f"See 'genwal ai model --list --provider {provider}', or save it anyway with --force"
            )

    def change(cfg: dict[str, Any]) -> None:
        stored = cfg["ai"]["providers"].setdefault(provider, {})
        if value:
            stored[field] = value
        else:
            stored.pop(field, None)

    return _mutate(change), note


def _fetch_model_ids(url: str) -> list[str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "gen-wal"})
        with urllib.request.urlopen(req, timeout=15) as response:
            return [model["id"] for model in json.load(response).get("data", [])]
    except Exception as exc:  # network is optional here
        print(f"  Could not fetch the OpenRouter model list ({exc}); keeping current models.")
        return []


def choose_openrouter_models(settings: dict[str, Any]) -> None:
    """Pick a free text model, and a free image model if one exists."""
    free_text = [
        model for model in _fetch_model_ids("https://openrouter.ai/api/v1/models")
        if model.endswith(":free")
    ]
    if free_text:
        settings["model"] = DEFAULT_TEXT_MODEL if DEFAULT_TEXT_MODEL in free_text else free_text[0]
        print(f"  Text model  : {settings['model']} (free)")
    free_image = [
        model for model in _fetch_model_ids("https://openrouter.ai/api/v1/images/models")
        if model.endswith(":free")
    ]
    if free_image:
        settings["image_model"] = free_image[0]
        print(f"  Image model : {settings['image_model']} (free)")


def enable_ai(
    *,
    key: str | None = None,
    backend: str | None = None,
    images: bool = True,
    quotes: bool = True,
    model_lookup: bool = True,
) -> dict[str, Any]:
    """Use an AI provider for images and/or quotes, optionally storing its key."""
    from src.config import load_config

    ai = _ai_block(load_config())
    target = backend or active_backend(ai)
    _check_provider(target, allow_local=False)
    info = provider_info(target)
    key = validate_key(key) if key is not None and str(key).strip() else None
    if info["auth"] == "required" and not (key or resolve_api_key(ai, target)):
        hint = f" Create one at {info['key_url']}" if info["key_url"] else ""
        raise ValueError(f"Cannot enable AI: {missing_key_message(target)}.{hint}")
    if quotes and not images and not info["text"]:
        raise ValueError(f"{info['label']} cannot generate quotes")
    settings: dict[str, Any] = {}
    if model_lookup and target == "openrouter":
        choose_openrouter_models(settings)

    def change(cfg: dict[str, Any]) -> None:
        cfg["ai"]["backend"] = target
        stored = cfg["ai"]["providers"].setdefault(target, {})
        for name, value in info["defaults"].items():
            stored.setdefault(name, value)
        stored.update(settings)
        if key:
            stored["api_key"] = key
        if images:
            cfg["image_provider"] = "ai"
        if quotes and info["text"]:
            cfg["quote_provider"] = "ai"

    return _mutate(change)


def disable_ai(*, forget_key: bool = False) -> dict[str, Any]:
    """Switch back to the local providers (no network, no key needed)."""

    def change(cfg: dict[str, Any]) -> None:
        if cfg.get("image_provider", "ai") == "ai":
            cfg["image_provider"] = LOCAL_IMAGE_PROVIDER
        if cfg.get("quote_provider", "ai") == "ai":
            cfg["quote_provider"] = LOCAL_QUOTE_PROVIDER
        if forget_key:
            stored = cfg["ai"]["providers"].get(active_backend(cfg["ai"]))
            if isinstance(stored, dict):
                stored.pop("api_key", None)

    return _mutate(change)


# ---------------------------------------------------------------- interactive input

def terminal_available() -> bool:
    try:
        with open("/dev/tty"):
            return True
    except OSError:
        return False


def read_secret(prompt: str) -> str:
    """Read a secret from the terminal without echoing it."""
    try:
        return getpass.getpass(prompt)
    except (EOFError, KeyboardInterrupt):
        print("")
        return ""


def _choose_provider(default: str, input_fn: Callable[[str], str]) -> str:
    print("Image-generation provider:")
    for index, name in enumerate(SETUP_MENU, 1):
        info = provider_info(name)
        tag = " (default)" if name == DEFAULT_BACKEND else ""
        print(f"  {index}) {info['label']}{tag}: {info['summary']}")
    default_index = SETUP_MENU.index(default) + 1
    while True:
        try:
            answer = input_fn(f"Choose an image provider [{default_index}]: ").strip().lower()
        except EOFError:
            answer = ""
        if not answer:
            return default
        if answer.isdigit() and 1 <= int(answer) <= len(SETUP_MENU):
            return SETUP_MENU[int(answer) - 1]
        if answer in PROVIDER_CHOICES:
            return answer
        print(f"  Please enter a number from 1 to {len(SETUP_MENU)}.")


def configure_interactive(
    *,
    provider: str | None = None,
    ask_key: bool = True,
    input_fn: Callable[[str], str] = input,
    secret_fn: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Choose a provider and enter its key; used by the installer too."""
    from src.config import CONFIG_PATH, load_config

    secret_fn = secret_fn or read_secret
    if provider is None:
        current = ai_status(load_config())["active_provider"]
        provider = _choose_provider(current if current in SETUP_MENU else DEFAULT_BACKEND, input_fn)
    _check_provider(provider)
    status = set_provider(provider)
    info = provider_info(provider)
    print(f"✅ Image provider: {info['label']}")
    if provider == LOCAL or not ask_key or info["auth"] == "none":
        return status

    existing = bool(resolve_api_key(_ai_block(load_config()), provider))
    if provider == "pollinations":
        print(
            "   A Pollinations key is optional. Without one, the free tier is limited to "
            "1024 px, adds a watermark and allows about one image every 45 s."
        )
    elif info["key_url"]:
        print(f"   Get a key at {info['key_url']}")
    if existing:
        prompt = f"{info['label']} API key is already set. New key (input hidden, Enter keeps it): "
    else:
        prompt = f"{info['label']} API key (input hidden, Enter to skip): "
    for _attempt in range(3):
        key = secret_fn(prompt).strip()
        if not key:
            break
        try:
            status = set_key(provider, key)
        except ValueError as exc:
            print(f"   ❌ {exc}. Try again or press Enter to skip.")
            continue
        print(f"✅ {info['label']} key saved to {CONFIG_PATH}")
        return status
    if existing:
        print(f"   Keeping the stored {info['label']} key.")
    elif info["auth"] == "required":
        print(
            f"   No key entered. Until one is added, scheduled runs use local backgrounds and "
            f"explicit AI requests fail.\n   Add it later with: genwal ai key set --provider {provider}"
        )
    else:
        print(f"   Using {info['label']} without a key. Add one later with: genwal ai key set --provider {provider}")
    return status


# ---------------------------------------------------------------- CLI

def add_ai_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "ai",
        help="Image-generation provider and credentials",
        description=(
            "Choose the image-generation provider (OpenRouter by default, Pollinations, "
            "other adapters, or local procedural backgrounds) and manage provider API keys. "
            "Everything is stored in Gen-Wal's config file; environment variables are not used."
        ),
    )
    sub = parser.add_subparsers(dest="ai_command")
    status_p = sub.add_parser("status", help="Show the provider, credentials and any problems")
    status_p.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    status_p.add_argument("--short", action="store_true", help="Print a one-line summary")

    configure_p = sub.add_parser("configure", help="Interactively choose a provider and enter its key")
    configure_p.add_argument("--provider", choices=PROVIDER_CHOICES, help="Skip the provider menu")
    configure_p.add_argument("--no-key", action="store_true", help="Do not ask for an API key")

    provider_p = sub.add_parser("provider", help="Show or switch the image provider (keeps all keys)")
    provider_p.add_argument("name", nargs="?", choices=PROVIDER_CHOICES)

    key_p = sub.add_parser("key", help="Add, update or remove a provider API key")
    key_sub = key_p.add_subparsers(dest="key_command")
    for action, text in (("set", "Store a key (prompted without echo)"), ("remove", "Delete a stored key")):
        action_p = key_sub.add_parser(action, help=text)
        action_p.add_argument(
            "--provider", choices=IMAGE_BACKENDS, help="Provider (default: the selected AI provider)"
        )
        if action == "set":
            action_p.add_argument(
                "--stdin", action="store_true", help="Read the key from standard input (for scripts)"
            )

    model_p = sub.add_parser("model", help="Show, set or list a provider's image model")
    model_p.add_argument("name", nargs="?", help="Model to use, e.g. google/gemini-3.1-flash-image")
    model_p.add_argument(
        "--provider", choices=IMAGE_BACKENDS, help="Provider (default: the selected AI provider)"
    )
    model_action = model_p.add_mutually_exclusive_group()
    model_action.add_argument("--list", action="store_true", help="List the provider's current image models")
    model_action.add_argument("--reset", action="store_true", help="Go back to the provider's default model")
    model_p.add_argument("--force", action="store_true", help="Save a model that is not in the provider's list")
    model_p.add_argument("--json", action="store_true", help="With --list, print machine-readable JSON")

    enable_p = sub.add_parser("enable", help="Use the AI provider for images (and quotes when supported)")
    enable_p.add_argument(
        "--provider", "--backend", dest="backend", default=None, choices=IMAGE_BACKENDS,
        help="AI provider (default: the selected one, initially openrouter)",
    )
    enable_p.add_argument(
        "--key", default=None,
        help="'-' reads a key to store from stdin; prefer 'genwal ai key set'",
    )
    scope = enable_p.add_mutually_exclusive_group()
    scope.add_argument("--quotes-only", action="store_true", help="Only generate quotes with AI")
    scope.add_argument("--images-only", action="store_true", help="Only generate images with AI")
    enable_p.add_argument(
        "--no-model-lookup", action="store_true", help="Do not query OpenRouter for current free models"
    )
    disable_p = sub.add_parser("disable", help="Use local backgrounds and bundled quotes (keys are kept)")
    disable_p.add_argument(
        "--forget-key", action="store_true", help="Also remove the selected provider's stored key"
    )


def _key_state(provider: Mapping[str, Any]) -> str:
    if provider["auth"] == "none":
        return "no key needed"
    state = "key set" if provider["key_configured"] else "no key"
    return f"{state} ({provider['auth']})"


def short_summary(status: Mapping[str, Any]) -> str:
    if status["image_generation"] != "ai":
        return f"local procedural backgrounds ({status['image_provider']})"
    label = provider_info(status["backend"])["label"]
    if status["api_key_set"]:
        return f"{label} (API key set)"
    if status["auth"] == "required":
        return f"{label} (API key not set; add it with: genwal ai key set --provider {status['backend']})"
    if status["backend"] == "pollinations":
        return f"{label} (no key: free tier, 1024 px with watermark)"
    return label


def print_status(status: Mapping[str, Any]) -> None:
    label = provider_info(status["backend"])["label"]
    if status["image_generation"] == "ai":
        print(f"  Image generation : AI, {label}")
        if status["auth"] == "none":
            print("  Credentials      : none needed")
        else:
            state = "set" if status["api_key_set"] else "not set"
            print(f"  Credentials      : {label} API key {state} ({status['auth']})")
        if status.get("image_model"):
            print(f"  Image model      : {status['image_model']}")
        fallback = status["fallback"]
        state = "ACTIVE" if fallback["active"] else "available"
        print(f"  Local fallback   : {state}. {fallback['policy']}")
    else:
        print(f"  Image generation : local procedural backgrounds ({status['image_provider']})")
        print(f"  AI provider      : {label} (not in use; switch with: genwal ai provider {status['backend']})")
    print(f"  Quotes           : {status['quote_provider']}")
    print("  Providers:")
    for provider in status["providers"]:
        marker = "*" if provider["selected"] else " "
        print(f"   {marker} {provider['name']:<18} {provider['label']:<30} {_key_state(provider)}")
    for problem in status["problems"]:
        print(f"  ⚠️  {problem}")
    for note in status["notes"]:
        print(f"  ℹ️  {note}")
    print(f"  Config           : {status['config_path']}")


_MODEL_LIST_NOTES = {
    "openrouter": "Prices: https://openrouter.ai/models?output_modalities=image",
    "pollinations": (
        "Without a key Gen-Wal uses the free endpoint, which works with 'flux'. "
        "Models marked 'paid' need a key with credit."
    ),
}


def print_models(provider: str, models: list[dict[str, Any]], current: str) -> None:
    label = provider_info(provider)["label"]
    print(f"{label} image models ({len(models)}). Current: {current or 'provider default'}")
    width = min(48, max((len(model["id"]) for model in models), default=0))
    for model in models:
        selected = current in [model["id"], *model.get("aliases", [])]
        tags = []
        if model.get("ultrawide") is True:
            tags.append("21:9")
        elif model.get("ultrawide") is False:
            tags.append("16:9")
        if model.get("max_resolution"):
            tags.append(f"up to {model['max_resolution']}")
        if provider == "pollinations" and model.get("key_required"):
            tags.append("paid")
        name = model.get("name", "")
        if model.get("aliases"):
            name = f"{name} (also: {', '.join(model['aliases'][:3])})"
        print(f" {'*' if selected else ' '} {model['id']:<{width}}  {'  '.join(tags):<16} {name}")
    if current and find_model(models, current) is None:
        print(f"⚠️  The current model {current!r} is not in this list.")
    if provider in _MODEL_LIST_NOTES:
        print(_MODEL_LIST_NOTES[provider])
    print(f"Set one with: genwal ai model NAME --provider {provider}")


def _run_model_command(args) -> int:
    from src.config import load_config

    config = load_config()
    provider = args.provider or active_backend(_ai_block(config))
    _check_provider(provider, allow_local=False)
    info = provider_info(provider)
    if args.name and (args.list or args.reset):
        raise ValueError("Give a model name, --list or --reset, not several")
    if args.list:
        try:
            models = list_models(provider)
        except Exception as exc:
            raise ValueError(f"Could not fetch {info['label']}'s model list: {exc}") from None
        current = current_model(config, provider)
        if models is None:
            print(f"{info['label']} has no model list Gen-Wal can read. Current: {current or 'none set'}")
            print(f"Set a model with: genwal ai model NAME --provider {provider}")
            return 0
        if args.json:
            print(json.dumps({"provider": provider, "current": current, "models": models}, indent=2))
            return 0
        print_models(provider, models, current)
        return 0
    if args.name or args.reset:
        status, note = set_model(provider, None if args.reset else args.name, check=not args.force)
        value = current_model(load_config(), provider)
        print(f"✅ {info['label']} image model: {value or 'adapter default'}")
        if note:
            print(f"   {note}")
        if status["active_provider"] != provider:
            print(f"   The selected provider is {short_summary(status)}. Switch with: genwal ai provider {provider}")
        return 0
    print(f"{info['label']}: {current_model(config, provider) or 'no model set'}")
    return 0


def _not_ready_warning(status: Mapping[str, Any]) -> None:
    if status["image_generation"] == "ai" and status["problems"]:
        print(f"⚠️  {status['problems'][0]}")
        print("   Until then, scheduled runs use local backgrounds and explicit AI requests fail.")


def run_ai_command(args) -> int:
    from src.config import load_config

    command = getattr(args, "ai_command", None) or "status"
    try:
        if command == "configure":
            if not terminal_available() and not args.no_key:
                raise ValueError(
                    "No terminal to read a key from. Use 'genwal ai provider NAME' and "
                    "pipe the key to 'genwal ai key set --provider NAME --stdin'"
                )
            configure_interactive(provider=args.provider, ask_key=not args.no_key)
            return 0
        if command == "model":
            return _run_model_command(args)
        if command == "provider":
            if not args.name:
                print(short_summary(ai_status(load_config())))
                return 0
            status = set_provider(args.name)
            print(f"✅ Image provider: {provider_info(args.name)['label']}")
            _not_ready_warning(status)
            return 0
        if command == "key":
            key_command = getattr(args, "key_command", None)
            if key_command not in ("set", "remove"):
                raise ValueError("Use 'genwal ai key set' or 'genwal ai key remove'")
            provider = args.provider or active_backend(_ai_block(load_config()))
            label = provider_info(provider)["label"]
            if key_command == "remove":
                status, removed = remove_key(provider)
                print(f"✅ Removed the {label} key." if removed else f"No {label} key was stored.")
                if status["active_provider"] == provider:
                    _not_ready_warning(status)
                return 0
            if args.stdin:
                key = sys.stdin.readline()
            elif terminal_available():
                key = read_secret(f"{label} API key (input hidden): ")
            else:
                raise ValueError("No terminal to read the key from; pipe it with --stdin")
            status = set_key(provider, key)
            print(f"✅ {label} key saved to {status['config_path']}")
            if status["active_provider"] != provider:
                print(f"   The selected provider is still {short_summary(status)}. Switch with: genwal ai provider {provider}")
            return 0
        if command == "enable":
            key = args.key
            if key == "-":
                key = sys.stdin.readline()
            elif key:
                print(
                    "⚠️  A key passed on the command line can end up in your shell history; "
                    "prefer 'genwal ai key set'.",
                    file=sys.stderr,
                )
            status = enable_ai(
                key=key,
                backend=args.backend,
                images=not args.quotes_only,
                quotes=not args.images_only,
                model_lookup=not args.no_model_lookup,
            )
            print(f"✅ AI enabled ({provider_info(status['backend'])['label']}).")
        elif command == "disable":
            status = disable_ai(forget_key=args.forget_key)
            print("✅ AI disabled. Using local backgrounds and bundled quotes; stored keys are kept"
                  + (" except the removed one." if args.forget_key else "."))
        else:
            status = ai_status(load_config())
            if getattr(args, "json", False):
                print(json.dumps(status, indent=2))
                return 0
            if getattr(args, "short", False):
                print(short_summary(status))
                return 0
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    print_status(status)
    return 0
