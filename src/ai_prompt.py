"""Image-generation prompts for wallpaper backgrounds.

Prompts are built only from visual requirements: a short visual description,
a style direction, the canvas shape and where the text will later be placed.
Wallpaper content (goals, reminders, quotes) is never an input here; it is
rendered locally with Pillow after the background exists.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

MAX_DESCRIPTION_LENGTH = 600

STYLES: dict[str, dict[str, str]] = {
    "landscape": {
        "medium": "Cinematic landscape photograph, shot on a full-frame camera with a wide prime lens, natural colour grading",
        "lighting": "soft directional natural light with gentle atmospheric haze",
        "depth": "clear foreground, midground and distant layers with atmospheric perspective",
    },
    "architecture": {
        "medium": "Architectural photograph of real built forms, precise lines, restrained composition",
        "lighting": "low raking light that reveals material texture and long soft shadows",
        "depth": "strong perspective lines leading into depth",
    },
    "abstract": {
        "medium": "Abstract fine-art piece with physical depth: layered translucent forms, paint, glass or fabric texture, gallery quality",
        "lighting": "soft studio light with subtle highlights that reveal surface texture",
        "depth": "overlapping planes with real depth of field",
    },
    "scifi": {
        "medium": "Dark cinematic science-fiction concept art, matte painting realism, film still",
        "lighting": "moody low-key light with a few restrained glowing accents",
        "depth": "vast scale with layered silhouettes receding into haze",
    },
    "minimal": {
        "medium": "Minimalist fine-art photograph, one simple subject, generous empty space",
        "lighting": "even, quiet light with smooth tonal gradation",
        "depth": "shallow, calm depth with a soft horizon",
    },
}

STYLE_ALIASES = {
    "photo": "landscape",
    "photography": "landscape",
    "nature": "landscape",
    "cinematic": "landscape",
    "architectural": "architecture",
    "geometric": "architecture",
    "art": "abstract",
    "artistic": "abstract",
    "sci-fi": "scifi",
    "sci_fi": "scifi",
    "futuristic": "scifi",
    "cyberpunk": "scifi",
    "minimalist": "minimal",
    "editorial": "minimal",
}

# Concrete subjects used when no description is given, so an unattended
# wallpaper is still a real scene rather than "abstract shapes".
DEFAULT_SUBJECTS: dict[str, tuple[str, ...]] = {
    "landscape": (
        "a high alpine lake beneath granite peaks at blue hour",
        "a misty pine forest valley at dawn",
        "rolling sand dunes at first light with long shadows",
        "a rugged ocean coastline with sea stacks under a soft overcast sky",
        "layered mountain ridges fading into morning fog",
    ),
    "architecture": (
        "a curved white concrete stairwell seen from below",
        "a brutalist courtyard with deep shadows and a strip of sky",
        "a quiet modernist gallery corridor with light falling across stone",
    ),
    "abstract": (
        "folded translucent glass planes refracting warm and cool light",
        "slow ink clouds blooming in dark water",
        "layered torn paper landscape with soft cast shadows",
    ),
    "scifi": (
        "a lone observatory on a dark ridge under an immense ringed planet",
        "a monolithic megastructure fading into night fog with a few distant lights",
        "an alien desert at dusk with twin moons low over the horizon",
    ),
    "minimal": (
        "a single wooden pier stretching into a calm misty lake",
        "a lone tree on a snowy field under a pale sky",
        "soft shadows of leaves on a plain plaster wall",
    ),
}

_TONE_PHRASES = {
    "dark": "an overall low-key, darker exposure",
    "light": "an overall bright, high-key exposure",
}

_NEGATIVE = (
    "Background artwork only. Absolutely no text, letters, words, numbers, "
    "captions, signage, logos, watermarks, signatures, user-interface elements, "
    "frames or borders."
)


def normalize_style(value: Any) -> str:
    """Return a known style key, or '' when *value* is empty."""
    text = str(value or "").strip().lower()
    if not text:
        return ""
    text = STYLE_ALIASES.get(text, text)
    if text not in STYLES:
        raise ValueError(
            f"Unknown image style {value!r}; expected one of: {', '.join(sorted(STYLES))}"
        )
    return text


def clean_description(value: Any) -> str:
    """Collapse whitespace and bound the length of a visual description."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:MAX_DESCRIPTION_LENGTH].rstrip()


def aspect_label(width: int, height: int) -> str:
    ratio = width / max(1, height)
    if ratio >= 2.2:
        return "ultrawide panoramic"
    if ratio >= 1.55:
        return "wide"
    if ratio >= 1.15:
        return "landscape"
    if ratio > 0.87:
        return "square"
    return "tall portrait"


@dataclass(frozen=True)
class ImagePromptSpec:
    """Visual requirements for one background. Contains no wallpaper content."""

    width: int
    height: int
    description: str = ""
    style: str = ""
    text_side: str = "left"
    text_vertical: str = "center"
    tone: str = "auto"
    palette: Sequence[str] = field(default_factory=tuple)
    seed: int = 0

    def resolved_style(self) -> str:
        if self.style:
            return normalize_style(self.style)
        return "landscape"

    def subject(self) -> str:
        description = clean_description(self.description)
        if description:
            return description
        options = DEFAULT_SUBJECTS[self.resolved_style()]
        return random.Random(self.seed).choice(options)


def _space_sentence(side: str, vertical: str, label: str) -> str:
    if side == "center":
        area = "a calm, uncluttered central area"
        focus = {
            "top": "in the lower half of the frame",
            "bottom": "in the upper half of the frame",
        }.get(vertical, "toward the edges of the frame")
    else:
        opposite = "right" if side == "left" else "left"
        third = "outer third" if label == "ultrawide panoramic" else "third"
        area = f"a calm, uncluttered {side} {third}"
        focus = f"in the {opposite} part of the frame"
    if vertical == "top":
        area += " toward the top"
    elif vertical == "bottom":
        area += " toward the bottom"
    return (
        f"Composition: keep the main subject and focal point {focus}; leave {area} "
        "with soft, low-detail tones (sky, mist, water, shadow or smooth surface) "
        "as negative space for text that will be added later. The negative space "
        "must still look natural and part of the scene."
    )


def build_image_prompt(spec: ImagePromptSpec) -> str:
    """Expand visual requirements into a complete image-generation prompt."""
    style = STYLES[spec.resolved_style()]
    label = aspect_label(spec.width, spec.height)
    parts = [f"{spec.subject().rstrip('.')}."]
    parts.append(f"{style['medium']}.")
    parts.append(f"Lighting: {style['lighting']}.")
    tone = _TONE_PHRASES.get(spec.tone)
    colours = [str(c) for c in spec.palette if str(c).strip()][:4]
    if colours:
        palette = f"Colour palette harmonised around {', '.join(colours)}"
        parts.append(f"{palette}{', with ' + tone if tone else ''}.")
    elif tone:
        parts.append(f"{tone[0].upper()}{tone[1:]}.")
    parts.append(f"Depth: {style['depth']}.")
    parts.append(_space_sentence(spec.text_side, spec.text_vertical, label))
    parts.append(
        f"A {label} desktop wallpaper composition for a {spec.width}x{spec.height} "
        "screen, sharp fine detail, no vignette, no heavy noise."
    )
    parts.append(_NEGATIVE)
    return " ".join(parts)


def palette_hints(palette: Mapping[str, Any] | None) -> list[str]:
    """Hex colours from a palette snapshot, in a stable order."""
    palette = palette or {}
    colours = []
    for key in ("background", "primary", "secondary", "accent"):
        value = palette.get(key)
        if isinstance(value, (list, tuple)) and len(value) >= 3:
            colours.append("#{:02x}{:02x}{:02x}".format(*[int(c) for c in value[:3]]))
        elif isinstance(value, str) and value.startswith("#"):
            colours.append(value)
    return colours
