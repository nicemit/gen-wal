#!/usr/bin/env python3
"""Render the website example wallpapers through the real Gen-Wal pipeline.

Each example composes realistic content over a clean background from
docs/examples/showcase/backgrounds/ (public-domain or CC0 photographs, see
CREDITS.md there) or from a procedural image provider, whose clean output is
saved back to that directory, with WallpaperService.create_wallpaper, exactly as an agent
or the CLI would. Runs in a throwaway XDG environment so the user's catalog,
content and configuration are never touched.

    python3 scripts/generate_site_examples.py            # site images
    python3 scripts/generate_site_examples.py --review /tmp/review
"""
import argparse
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SHOWCASE = os.path.join(ROOT, "docs", "examples", "showcase")
BACKGROUNDS = os.path.join(SHOWCASE, "backgrounds")

EXAMPLES = [
    {
        "name": "valley",
        "size": (1920, 1080),
        "preset": "editorial",
        "preferences": {
            "show_title": True,
            "position": {"horizontal": "right", "vertical": "top"},
            "typography": {"alignment": "left"},
        },
        "title": "This quarter",
        "items": [
            ("goal", "Ship Gen-Wal 1.2"),
            ("goal", "Run the Kyoto half marathon in March"),
            ("goal", "Read 12 books, four so far"),
            ("intention", "Japanese practice, 20 minutes a day"),
            ("reminder", "Book the Hokkaido trip before Friday"),
        ],
    },
    {
        "name": "jetty",
        "size": (2560, 1440),
        "preset": "minimal",
        "preferences": {
            "show_title": True,
            "position": {"horizontal": "right"},
            "typography": {"alignment": "left"},
        },
        "title": "Today",
        "items": [
            ("reminder", "Call Mom after lunch"),
            ("reminder", "Review Priya's design doc"),
            ("goal", "Finish the onboarding flow"),
            ("reminder", "Water the basil"),
            ("reminder", "Dentist at 4:30"),
        ],
    },
    {
        "name": "ridges",
        "size": (1920, 1080),
        "preset": "artistic",
        "background": {"kind": "image_provider", "image_provider": "waves"},
        "preferences": {"position": {"horizontal": "left", "vertical": "top"}},
        "title": "",
        "items": [
            ("intention", "Slow mornings. No phone before eight."),
            ("intention", "Say no to one thing every week"),
            ("intention", "Walk after dinner"),
        ],
    },
    {
        "name": "dunes",
        "size": (1920, 1080),
        "variants": {"portrait": (1200, 1500)},
        "preset": "photography",
        "preferences": {},
        "title": "",
        "items": [
            ("quote", "The impediment to action advances action. What stands in the way becomes the way."),
        ],
    },
    {
        "name": "mistfield",
        "size": (3440, 1440),
        "preset": "futuristic",
        "preferences": {
            "show_title": True,
            "position": {"horizontal": "left", "vertical": "top"},
        },
        "title": "Focus",
        "items": [
            ("goal", "Thesis draft to Dr. Okafor by Friday"),
            ("goal", "Gym on Monday, Wednesday and Friday"),
            ("reminder", "Renew the passport"),
            ("intention", "Inbox zero before noon"),
        ],
    },
]

REVIEW_SIZES = [(1920, 1080), (2560, 1440), (3440, 1440), (2048, 829)]


def _isolated_environment(tmp):
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
        os.environ[name] = os.path.join(tmp, name.lower())
    config_dir = os.path.join(os.environ["XDG_CONFIG_HOME"], "genwal")
    os.makedirs(config_dir, exist_ok=True)
    with open(os.path.join(config_dir, "config.json"), "w", encoding="utf-8") as handle:
        json.dump(
            {
                "seed": 7,
                "palette_provider": "system_theme",
                "image_provider": "mesh",
                "quote_provider": "csv",
                "wallpaper_backend": "none",
            },
            handle,
        )


def render(example, size, service):
    background = example.get("background") or {
        "kind": "user_file",
        "path": os.path.join(BACKGROUNDS, f"{example['name']}.jpg"),
    }
    result = service.create_wallpaper(
        transient_content={
            "title": example["title"],
            "items": [{"type": kind, "text": text} for kind, text in example["items"]],
        },
        content_mode="transient",
        preset=example["preset"],
        preferences=example["preferences"],
        background=background,
        resolution=size,
        log=False,
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--review", help="Also render every example at the review sizes into DIR")
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="genwal-site-")
    _isolated_environment(tmp)
    sys.path.insert(0, ROOT)
    from PIL import Image, ImageOps

    from src.services.wallpaper_service import WallpaperService

    def save(path, target, thumb=None):
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.save(target, "JPEG", quality=84, optimize=True, progressive=True)
            if thumb:
                ImageOps.fit(image, (480, 270), Image.Resampling.LANCZOS).save(
                    thumb, "JPEG", quality=82, optimize=True, progressive=True
                )

    service = WallpaperService()
    os.makedirs(os.path.join(SHOWCASE, "thumbs"), exist_ok=True)
    try:
        for example in EXAMPLES:
            result = render(example, example["size"], service)
            target = os.path.join(SHOWCASE, f"{example['name']}.jpg")
            save(result.path, target, os.path.join(SHOWCASE, "thumbs", f"{example['name']}.jpg"))
            for variant, size in example.get("variants", {}).items():
                save(
                    render(example, size, service).path,
                    os.path.join(SHOWCASE, f"{example['name']}-{variant}.jpg"),
                )
            generated = service._catalog().background_path_for(result.wallpaper_id)
            if "background" in example and os.path.exists(generated):
                with Image.open(generated) as image:
                    image.convert("RGB").save(
                        os.path.join(BACKGROUNDS, f"{example['name']}.jpg"),
                        "JPEG", quality=86, optimize=True, progressive=True,
                    )
            print(f"{target}  {example['size'][0]}x{example['size'][1]}")
            if args.review:
                os.makedirs(args.review, exist_ok=True)
                for size in REVIEW_SIZES:
                    shutil.copy(
                        render(example, size, service).path,
                        os.path.join(args.review, f"{example['name']}-{size[0]}x{size[1]}.jpg"),
                    )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
