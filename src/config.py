import copy
import os
import json

from src.services.storage import atomic_write_json, file_lock

# XDG Paths
XDG_CONFIG_HOME = os.environ.get('XDG_CONFIG_HOME', os.path.expanduser('~/.config'))
CONFIG_DIR = os.path.join(XDG_CONFIG_HOME, 'genwal')
CONFIG_PATH = os.path.join(CONFIG_DIR, 'config.json')

XDG_DATA_HOME = os.environ.get('XDG_DATA_HOME', os.path.expanduser('~/.local/share'))
THEMES_DIR = os.path.join(XDG_DATA_HOME, 'genwal', 'themes')
CONTENT_PATH = os.path.join(XDG_DATA_HOME, 'genwal', 'content.json')

XDG_CACHE_HOME = os.environ.get('XDG_CACHE_HOME', os.path.expanduser('~/.cache'))
HISTORY_DIR = os.path.join(XDG_CACHE_HOME, 'genwal', 'history')

XDG_STATE_HOME = os.environ.get('XDG_STATE_HOME', os.path.expanduser('~/.local/state'))
STATE_DIR = os.path.join(XDG_STATE_HOME, 'genwal')
STATE_PATH = os.path.join(STATE_DIR, 'state.json')
RESTORE_DIR = os.path.join(XDG_STATE_HOME, 'genwal-restore')

PROVIDERS_DIR = os.path.join(XDG_DATA_HOME, 'genwal', 'providers')
# PROFILES_DIR deprecated and merged into THEMES_DIR

FALLBACK_DEFAULTS = {
    "theme": "minimal",
    "layout": "minimal",
    "seed": "auto",
    "resolution": "auto",
    "palette_provider": "system_theme",
    "image_provider": "mesh",
    "quote_provider": "csv",
    "ai": {"backend": "openrouter"},
}

def ensure_provider_dirs():
    os.makedirs(os.path.join(PROVIDERS_DIR, 'images'), exist_ok=True)
    os.makedirs(os.path.join(PROVIDERS_DIR, 'palettes'), exist_ok=True)
    os.makedirs(os.path.join(PROVIDERS_DIR, 'quotes'), exist_ok=True)

def secure_config_permissions():
    """The config holds provider API keys: keep it private to the user."""
    for path, mode in ((CONFIG_DIR, 0o700), (CONFIG_PATH, 0o600), (CONFIG_PATH + ".lock", 0o600)):
        try:
            if os.path.exists(path) and (os.stat(path).st_mode & 0o777) != mode:
                os.chmod(path, mode)
        except OSError:
            pass

def ensure_xdg_dirs():
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    secure_config_permissions()
    os.makedirs(THEMES_DIR, exist_ok=True)
    os.makedirs(HISTORY_DIR, exist_ok=True)
    os.makedirs(STATE_DIR, exist_ok=True)
    # PROFILES_DIR makedirs removed
    ensure_provider_dirs()

def _fallback_defaults():
    return copy.deepcopy(FALLBACK_DEFAULTS)

def _read_config_unlocked():
    if not os.path.exists(CONFIG_PATH):
        return _fallback_defaults()
    with open(CONFIG_PATH, 'r') as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {}

def _config_lock():
    return file_lock(CONFIG_PATH + ".lock")

def load_config():
    ensure_xdg_dirs()
    return _read_config_unlocked()

def save_config(config):
    """Atomically write the full config under the config lock."""
    ensure_xdg_dirs()
    with _config_lock():
        atomic_write_json(CONFIG_PATH, config)
    secure_config_permissions()
    return True

def mutate_config(mutator):
    """Run ``mutator(config)`` under the config lock and atomically persist it.

    The mutator may modify the dict in place and/or return a value; that return
    value is passed back to the caller. If the mutator raises, nothing is
    written.
    """
    ensure_xdg_dirs()
    with _config_lock():
        config = _read_config_unlocked()
        result = mutator(config)
        atomic_write_json(CONFIG_PATH, config)
    secure_config_permissions()
    return result

def update_config(key, value):
    ensure_xdg_dirs()
    def _set(config):
        config[key] = value
    mutate_config(_set)
    return True

def _validate_composition(config):
    """Reject invalid composition values before they are written."""
    from src.composition.preferences import CompositionPreferences

    CompositionPreferences.from_config(config)


def update_config_path(key_path, value):
    """Set a dot-notation key atomically."""
    keys = key_path.split('.')
    def _set(config):
        curr = config
        for key in keys[:-1]:
            if key not in curr or not isinstance(curr[key], dict):
                curr[key] = {}
            curr = curr[key]
        curr[keys[-1]] = value
        if keys[0] in ("composition", "content", "layout", "theme"):
            _validate_composition(config)
    mutate_config(_set)
    return True

def merge_config(new_data):
    def _merge(d, u):
        for k, v in u.items():
            if isinstance(v, dict):
                d[k] = _merge(d.get(k, {}), v)
            else:
                d[k] = v
        return d

    def _apply(config):
        _merge(config, new_data)
        if any(key in new_data for key in ("composition", "content", "layout", "theme")):
            _validate_composition(config)

    mutate_config(_apply)
    return True
