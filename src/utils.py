import os
import json
import subprocess

def load_config(path="config.json"):
    if not os.path.exists(path):
        # Fallback to looking in parent directory or current directory if path is relative
        pass # Assume explicit path or current dir for now
    with open(path, 'r') as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {}

def set_wallpaper(image_path):
    """Legacy entry point kept for compatibility; delegates to src.wallpaper."""
    from src.wallpaper import set_wallpaper as _set_wallpaper

    return _set_wallpaper(image_path)

def list_profiles(profiles_dir):
    """List available profile files."""
    profiles = []
    if os.path.exists(profiles_dir):
        for root, _, files in os.walk(profiles_dir):
            for file in files:
                if file.endswith(".md"):
                    # Create a relative path prompt name (e.g. examples/stoic)
                    rel_path = os.path.relpath(os.path.join(root, file), profiles_dir)
                    name = os.path.splitext(rel_path)[0]
                    profiles.append(name)
    return sorted(profiles)

def update_config(config_path, key, value):
    """Update a specific key in the config file atomically."""
    if not os.path.exists(config_path):
        print(f"Error: Config not found at {config_path}")
        return False

    from src.services.storage import atomic_write_json, file_lock

    try:
        with file_lock(config_path + ".lock"):
            with open(config_path, 'r') as f:
                try:
                    config = json.load(f)
                except json.JSONDecodeError:
                    config = {}
            config[key] = value
            atomic_write_json(config_path, config)
        return True
    except Exception as e:
        print(f"Error updating config: {e}")
        return False
