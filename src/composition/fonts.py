"""Font resolution, typography helpers and Unicode fallback for composition.

Pillow is the only rendering dependency.  Fonts are resolved from user font
directories and common system locations by deterministic basename priority,
with explicit paths supported.  Per-character fallback uses the font's cmap
table (parsed with the standard library) so CJK, Indic, Cyrillic, Arabic and
emoji text render instead of tofu when a fallback font is installed.
"""
from __future__ import annotations

import bisect
import os
import struct
import unicodedata
from functools import lru_cache
from typing import Iterable, Iterator

from PIL import ImageFont

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ASSETS_FONTS = os.path.join(_REPO_ROOT, "assets", "fonts")

_WEIGHT_ALIASES = {
    "thin": "thin",
    "hairline": "thin",
    "extralight": "extralight",
    "extra-light": "extralight",
    "ultralight": "extralight",
    "light": "light",
    "regular": "regular",
    "normal": "regular",
    "book": "regular",
    "medium": "medium",
    "semibold": "semibold",
    "semi-bold": "semibold",
    "demibold": "semibold",
    "bold": "bold",
    "extrabold": "extrabold",
    "extra-bold": "extrabold",
    "black": "black",
    "heavy": "black",
}
_WEIGHT_FALLBACKS = {
    "thin": ("thin", "extralight", "light", "regular"),
    "extralight": ("extralight", "light", "regular"),
    "light": ("light", "regular", "medium"),
    "regular": ("regular", "medium", "semibold", "bold", "light"),
    "medium": ("medium", "regular", "semibold", "bold"),
    "semibold": ("semibold", "bold", "medium", "regular"),
    "bold": ("bold", "semibold", "black", "regular"),
    "extrabold": ("extrabold", "bold", "black", "regular"),
    "black": ("black", "extrabold", "bold", "regular"),
}


def _sans_files() -> dict[str, list[str]]:
    regular = [
        "Inter-Regular.ttf",
        "NotoSans-Regular.ttf",
        "RedHatText-Regular.otf",
        "OpenSans-Regular.ttf",
        "Cantarell-Regular.otf",
        "Carlito-Regular.ttf",
        "DejaVuSans.ttf",
        "LiberationSans-Regular.ttf",
        "FreeSans.ttf",
        "DroidSans.ttf",
    ]
    italic = [
        "Inter-Italic.ttf",
        "NotoSans-Italic.ttf",
        "RedHatText-Italic.otf",
        "OpenSans-Italic.ttf",
        "Carlito-Italic.ttf",
        "DejaVuSans-Oblique.ttf",
        "LiberationSans-Italic.ttf",
        "FreeSansOblique.ttf",
    ]
    light = [
        "Inter-Light.ttf",
        "NotoSans-Light.ttf",
        "RedHatText-Light.otf",
        "OpenSans-Light.ttf",
        "Cantarell-Light.otf",
        "Comfortaa-Light.otf",
        "DejaVuSans-ExtraLight.ttf",
    ] + regular
    light_italic = [
        "Inter-LightItalic.ttf",
        "NotoSans-LightItalic.ttf",
        "RedHatText-LightItalic.otf",
        "OpenSans-LightItalic.ttf",
        "DejaVuSans-Oblique.ttf",
    ] + italic
    medium = [
        "Inter-Medium.ttf",
        "NotoSans-Medium.ttf",
        "RedHatText-Medium.otf",
        "Cantarell-Regular.otf",
    ] + regular
    medium_italic = [
        "Inter-MediumItalic.ttf",
        "NotoSans-MediumItalic.ttf",
        "RedHatText-MediumItalic.otf",
    ] + italic
    semibold = [
        "Inter-SemiBold.ttf",
        "NotoSans-SemiBold.ttf",
        "RedHatText-SemiBold.otf",
        "OpenSans-Semibold.ttf",
    ] + medium
    semibold_italic = [
        "Inter-SemiBoldItalic.ttf",
        "NotoSans-SemiBoldItalic.ttf",
        "RedHatText-SemiBoldItalic.otf",
        "OpenSans-SemiboldItalic.ttf",
    ] + medium_italic
    bold = [
        "Inter-Bold.ttf",
        "NotoSans-Bold.ttf",
        "RedHatText-Bold.otf",
        "OpenSans-Bold.ttf",
        "Carlito-Bold.ttf",
        "DejaVuSans-Bold.ttf",
        "LiberationSans-Bold.ttf",
        "FreeSansBold.ttf",
    ] + semibold
    bold_italic = [
        "Inter-BoldItalic.ttf",
        "NotoSans-BoldItalic.ttf",
        "RedHatText-BoldItalic.otf",
        "OpenSans-BoldItalic.ttf",
        "Carlito-BoldItalic.ttf",
        "DejaVuSans-BoldOblique.ttf",
        "LiberationSans-BoldItalic.ttf",
        "FreeSansBoldOblique.ttf",
    ] + semibold_italic
    extrabold = [
        "Inter-ExtraBold.ttf",
        "NotoSans-ExtraBold.ttf",
        "RedHatText-ExtraBold.otf",
        "OpenSans-ExtraBold.ttf",
    ] + bold
    extrabold_italic = [
        "Inter-ExtraBoldItalic.ttf",
        "NotoSans-ExtraBoldItalic.ttf",
        "RedHatText-ExtraBoldItalic.otf",
        "OpenSans-ExtraBoldItalic.ttf",
    ] + bold_italic
    black = [
        "Inter-Black.ttf",
        "NotoSans-Black.ttf",
        "RedHatText-Black.otf",
    ] + extrabold
    black_italic = [
        "Inter-BlackItalic.ttf",
        "NotoSans-BlackItalic.ttf",
        "RedHatText-BlackItalic.otf",
    ] + extrabold_italic
    return {
        "regular": regular,
        "italic": italic,
        "light": light,
        "light_italic": light_italic,
        "medium": medium,
        "medium_italic": medium_italic,
        "semibold": semibold,
        "semibold_italic": semibold_italic,
        "bold": bold,
        "bold_italic": bold_italic,
        "extrabold": extrabold,
        "extrabold_italic": extrabold_italic,
        "black": black,
        "black_italic": black_italic,
    }


def _display_files() -> dict[str, list[str]]:
    display = [
        "InterDisplay-Regular.ttf",
        "InterDisplay-Medium.ttf",
        "RedHatDisplay-Regular.otf",
        "RedHatDisplay-Medium.otf",
    ]
    italic = [
        "InterDisplay-Italic.ttf",
        "InterDisplay-MediumItalic.ttf",
        "RedHatDisplay-Italic.otf",
        "RedHatDisplay-MediumItalic.otf",
    ]
    light = ["InterDisplay-Light.ttf", "RedHatDisplay-Light.otf"] + display
    light_italic = ["InterDisplay-LightItalic.ttf", "RedHatDisplay-LightItalic.otf"] + italic
    medium = ["InterDisplay-Medium.ttf", "RedHatDisplay-Medium.otf"] + display
    medium_italic = ["InterDisplay-MediumItalic.ttf", "RedHatDisplay-MediumItalic.otf"] + italic
    semibold = ["InterDisplay-SemiBold.ttf", "RedHatDisplay-SemiBold.otf"] + medium
    semibold_italic = ["InterDisplay-SemiBoldItalic.ttf", "RedHatDisplay-SemiBoldItalic.otf"] + medium_italic
    bold = ["InterDisplay-Bold.ttf", "RedHatDisplay-Bold.otf"] + semibold
    bold_italic = ["InterDisplay-BoldItalic.ttf", "RedHatDisplay-BoldItalic.otf"] + semibold_italic
    extrabold = ["InterDisplay-ExtraBold.ttf", "RedHatDisplay-ExtraBold.otf"] + bold
    extrabold_italic = ["InterDisplay-ExtraBoldItalic.ttf", "RedHatDisplay-ExtraBoldItalic.otf"] + bold_italic
    black = ["InterDisplay-Black.ttf", "RedHatDisplay-Black.otf"] + extrabold
    black_italic = ["InterDisplay-BlackItalic.ttf", "RedHatDisplay-BlackItalic.otf"] + extrabold_italic
    return {
        "regular": display,
        "italic": italic,
        "light": light,
        "light_italic": light_italic,
        "medium": medium,
        "medium_italic": medium_italic,
        "semibold": semibold,
        "semibold_italic": semibold_italic,
        "bold": bold,
        "bold_italic": bold_italic,
        "extrabold": extrabold,
        "extrabold_italic": extrabold_italic,
        "black": black,
        "black_italic": black_italic,
    }


def _serif_files() -> dict[str, list[str]]:
    regular = [
        "NotoSerif-Regular.ttf",
        "STIXTwoText-Regular.otf",
        "Caladea-Regular.ttf",
        "LiberationSerif-Regular.ttf",
        "DejaVuSerif.ttf",
        "FreeSerif.ttf",
    ]
    italic = [
        "NotoSerif-Italic.ttf",
        "STIXTwoText-Italic.otf",
        "Caladea-Italic.ttf",
        "LiberationSerif-Italic.ttf",
        "DejaVuSerif-Italic.ttf",
        "FreeSerifItalic.ttf",
    ]
    light = [
        "NotoSerif-Light.ttf",
        "STIXTwoText-Regular.otf",
    ] + regular
    light_italic = [
        "NotoSerif-LightItalic.ttf",
        "STIXTwoText-Italic.otf",
    ] + italic
    medium = [
        "NotoSerif-Medium.ttf",
        "STIXTwoText-Medium.otf",
    ] + regular
    medium_italic = [
        "NotoSerif-MediumItalic.ttf",
        "STIXTwoText-MediumItalic.otf",
    ] + italic
    semibold = [
        "NotoSerif-SemiBold.ttf",
        "STIXTwoText-SemiBold.otf",
    ] + medium
    semibold_italic = [
        "NotoSerif-SemiBoldItalic.ttf",
        "STIXTwoText-SemiBoldItalic.otf",
    ] + medium_italic
    bold = [
        "NotoSerif-Bold.ttf",
        "STIXTwoText-Bold.otf",
        "Caladea-Bold.ttf",
        "LiberationSerif-Bold.ttf",
        "DejaVuSerif-Bold.ttf",
        "FreeSerifBold.ttf",
    ] + semibold
    bold_italic = [
        "NotoSerif-BoldItalic.ttf",
        "STIXTwoText-BoldItalic.otf",
        "Caladea-BoldItalic.ttf",
        "LiberationSerif-BoldItalic.ttf",
        "DejaVuSerif-BoldItalic.ttf",
        "FreeSerifBoldItalic.ttf",
    ] + semibold_italic
    extrabold = [
        "NotoSerif-ExtraBold.ttf",
        "STIXTwoText-Bold.otf",
    ] + bold
    extrabold_italic = [
        "NotoSerif-ExtraBoldItalic.ttf",
        "STIXTwoText-BoldItalic.otf",
    ] + bold_italic
    black = ["NotoSerif-Black.ttf"] + extrabold
    black_italic = ["NotoSerif-BlackItalic.ttf"] + extrabold_italic
    return {
        "regular": regular,
        "italic": italic,
        "light": light,
        "light_italic": light_italic,
        "medium": medium,
        "medium_italic": medium_italic,
        "semibold": semibold,
        "semibold_italic": semibold_italic,
        "bold": bold,
        "bold_italic": bold_italic,
        "extrabold": extrabold,
        "extrabold_italic": extrabold_italic,
        "black": black,
        "black_italic": black_italic,
    }


def _mono_files() -> dict[str, list[str]]:
    regular = [
        "JetBrainsMonoNerdFontMono-Regular.ttf",
        "JetBrainsMonoNLNerdFontMono-Regular.ttf",
        "SourceCodePro-Regular.otf",
        "NotoSansMono-Regular.ttf",
        "AdwaitaMono-Regular.ttf",
        "LiberationMono-Regular.ttf",
        "DejaVuSansMono.ttf",
    ]
    italic = [
        "JetBrainsMonoNerdFontMono-Italic.ttf",
        "JetBrainsMonoNLNerdFontMono-Italic.ttf",
        "SourceCodePro-RegularIt.otf",
        "AdwaitaMono-Italic.ttf",
        "LiberationMono-Italic.ttf",
        "DejaVuSansMono-Oblique.ttf",
    ]
    light = [
        "JetBrainsMonoNerdFontMono-Light.ttf",
        "SourceCodePro-Light.otf",
        "NotoSansMono-Light.ttf",
    ] + regular
    light_italic = [
        "JetBrainsMonoNerdFontMono-LightItalic.ttf",
        "SourceCodePro-LightIt.otf",
    ] + italic
    medium = [
        "JetBrainsMonoNerdFontMono-Medium.ttf",
        "SourceCodePro-Medium.otf",
        "NotoSansMono-Medium.ttf",
    ] + regular
    medium_italic = [
        "JetBrainsMonoNerdFontMono-MediumItalic.ttf",
        "SourceCodePro-MediumIt.otf",
    ] + italic
    semibold = [
        "SourceCodePro-Semibold.otf",
        "NotoSansMono-SemiBold.ttf",
        "JetBrainsMonoNerdFontMono-SemiBold.ttf",
        "JetBrainsMonoNerdFontMono-Medium.ttf",
    ] + medium
    semibold_italic = [
        "SourceCodePro-SemiboldIt.otf",
        "JetBrainsMonoNerdFontMono-SemiBoldItalic.ttf",
    ] + medium_italic
    bold = [
        "JetBrainsMonoNerdFontMono-Bold.ttf",
        "SourceCodePro-Bold.otf",
        "NotoSansMono-Bold.ttf",
        "AdwaitaMono-Bold.ttf",
        "LiberationMono-Bold.ttf",
        "DejaVuSansMono-Bold.ttf",
    ] + semibold
    bold_italic = [
        "JetBrainsMonoNerdFontMono-BoldItalic.ttf",
        "SourceCodePro-BoldIt.otf",
        "AdwaitaMono-BoldItalic.ttf",
        "LiberationMono-BoldItalic.ttf",
    ] + semibold_italic
    extrabold = [
        "JetBrainsMonoNerdFontMono-ExtraBold.ttf",
        "JetBrainsMonoNerdFontMono-Bold.ttf",
    ] + bold
    extrabold_italic = ["JetBrainsMonoNerdFontMono-ExtraBoldItalic.ttf"] + bold_italic
    black = ["JetBrainsMonoNerdFontMono-ExtraBold.ttf", "JetBrainsMonoNerdFontMono-Bold.ttf"] + bold
    black_italic = ["JetBrainsMonoNerdFontMono-ExtraBoldItalic.ttf"] + bold_italic
    return {
        "regular": regular,
        "italic": italic,
        "light": light,
        "light_italic": light_italic,
        "medium": medium,
        "medium_italic": medium_italic,
        "semibold": semibold,
        "semibold_italic": semibold_italic,
        "bold": bold,
        "bold_italic": bold_italic,
        "extrabold": extrabold,
        "extrabold_italic": extrabold_italic,
        "black": black,
        "black_italic": black_italic,
    }


def _condensed_files() -> dict[str, list[str]]:
    regular = [
        "NotoSansCondensed-Regular.ttf",
        "NotoSans-Condensed.ttf",
        "DejaVuSansCondensed.ttf",
        "LiberationSansNarrow-Regular.ttf",
        "Inter-Regular.ttf",
        "NotoSans-Regular.ttf",
    ]
    italic = [
        "NotoSansCondensed-Italic.ttf",
        "NotoSans-CondensedItalic.ttf",
        "DejaVuSansCondensed-Oblique.ttf",
        "Inter-Italic.ttf",
    ]
    light = ["NotoSansCondensed-Light.ttf", "NotoSans-CondensedLight.ttf"] + regular
    light_italic = ["NotoSansCondensed-LightItalic.ttf", "NotoSans-CondensedLightItalic.ttf"] + italic
    medium = ["NotoSansCondensed-Medium.ttf", "NotoSans-CondensedMedium.ttf"] + regular
    medium_italic = ["NotoSansCondensed-MediumItalic.ttf", "NotoSans-CondensedMediumItalic.ttf"] + italic
    semibold = ["NotoSansCondensed-SemiBold.ttf", "NotoSans-CondensedSemiBold.ttf"] + medium
    semibold_italic = ["NotoSansCondensed-SemiBoldItalic.ttf"] + medium_italic
    bold = [
        "NotoSansCondensed-Bold.ttf",
        "NotoSans-CondensedBold.ttf",
        "DejaVuSansCondensed-Bold.ttf",
        "LiberationSansNarrow-Bold.ttf",
    ] + semibold
    bold_italic = ["NotoSansCondensed-BoldItalic.ttf"] + semibold_italic
    extrabold = ["NotoSansCondensed-ExtraBold.ttf", "NotoSans-CondensedExtraBold.ttf"] + bold
    extrabold_italic = ["NotoSansCondensed-ExtraBoldItalic.ttf"] + bold_italic
    black = ["NotoSansCondensed-Black.ttf", "NotoSans-CondensedBlack.ttf"] + extrabold
    black_italic = ["NotoSansCondensed-BlackItalic.ttf"] + extrabold_italic
    return {
        "regular": regular,
        "italic": italic,
        "light": light,
        "light_italic": light_italic,
        "medium": medium,
        "medium_italic": medium_italic,
        "semibold": semibold,
        "semibold_italic": semibold_italic,
        "bold": bold,
        "bold_italic": bold_italic,
        "extrabold": extrabold,
        "extrabold_italic": extrabold_italic,
        "black": black,
        "black_italic": black_italic,
    }


def _rounded_files() -> dict[str, list[str]]:
    regular = [
        "Comfortaa-Regular.otf",
        "Cantarell-Regular.otf",
        "Quicksand-Regular.ttf",
    ] + _sans_files()["regular"]
    italic = _sans_files()["italic"]
    light = ["Comfortaa-Light.otf", "Cantarell-Light.otf"] + regular
    light_italic = _sans_files()["light_italic"]
    medium = ["Comfortaa-Medium.otf"] + regular
    medium_italic = _sans_files()["medium_italic"]
    semibold = ["Comfortaa-SemiBold.otf", "Cantarell-Bold.otf"] + medium
    semibold_italic = _sans_files()["semibold_italic"]
    bold = ["Comfortaa-Bold.otf", "Cantarell-Bold.otf"] + _sans_files()["bold"]
    bold_italic = _sans_files()["bold_italic"]
    extrabold = ["Cantarell-ExtraBold.otf"] + bold
    extrabold_italic = bold_italic
    black = bold
    black_italic = bold_italic
    return {
        "regular": regular,
        "italic": italic,
        "light": light,
        "light_italic": light_italic,
        "medium": medium,
        "medium_italic": medium_italic,
        "semibold": semibold,
        "semibold_italic": semibold_italic,
        "bold": bold,
        "bold_italic": bold_italic,
        "extrabold": extrabold,
        "extrabold_italic": extrabold_italic,
        "black": black,
        "black_italic": black_italic,
    }


_FAMILIES = {
    "sans": _sans_files(),
    "display": _display_files(),
    "serif": _serif_files(),
    "mono": _mono_files(),
    "condensed": _condensed_files(),
    "rounded": _rounded_files(),
}

_FAMILY_ALIASES = {
    "sans-serif": "sans",
    "sansserif": "sans",
    "body": "sans",
    "monospace": "mono",
    "code": "mono",
    "headline": "display",
    "title": "display",
    "classic": "serif",
    "narrow": "condensed",
    "futuristic": "condensed",
}

_FALLBACK_NAMES = [
    "DejaVuSans.ttf",
    "NotoSans-Regular.ttf",
    "DroidSansFallbackFull.ttf",
    "DroidSansDevanagari-Regular.ttf",
    "DroidSansArmenian.ttf",
    "DroidSansGeorgian.ttf",
    "DroidSansHebrew-Regular.ttf",
    "DroidSansThai.ttf",
    "DroidSansTamil-Regular.ttf",
    "NotoSansCJK-VF.ttc",
    "NotoSansArabic[wght].ttf",
    "NotoSansHebrew[wght].ttf",
    "NotoSansDevanagari[wght].ttf",
    "NotoSerifCJK-VF.ttc",
    "NotoSansMonoCJK-VF.ttc",
    "NotoSansSymbols2-Regular.ttf",
    "Noto-COLRv1.ttf",
]


def _font_roots() -> list[str]:
    xdg_data = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
    roots = [
        _ASSETS_FONTS,
        os.path.expanduser("~/.fonts"),
        os.path.expanduser("~/.local/share/fonts"),
        os.path.join(xdg_data, "fonts"),
        "/usr/local/share/fonts",
        "/usr/share/fonts",
    ]
    seen: list[str] = []
    for root in roots:
        if root and root not in seen and os.path.isdir(root):
            seen.append(root)
    return seen


@lru_cache(maxsize=1)
def _font_index() -> dict[str, str]:
    """Map lower-case basename -> path using deterministic scan order."""
    index: dict[str, str] = {}
    extensions = (".ttf", ".otf", ".ttc")
    for root in _font_roots():
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            for filename in sorted(filenames):
                if not filename.lower().endswith(extensions):
                    continue
                key = filename.lower()
                if key not in index:
                    index[key] = os.path.join(dirpath, filename)
    return index


def clear_font_cache() -> None:
    """Clear memoized font resolution (useful after environment changes)."""
    _font_index.cache_clear()
    _load_font.cache_clear()
    _load_cmap.cache_clear()
    _glyph_ranges.cache_clear()
    _color_font_renders.cache_clear()
    get_font_stack.cache_clear()


def _normalize_weight(weight: str | None) -> str:
    key = str(weight or "regular").strip().lower()
    return _WEIGHT_ALIASES.get(key, "regular")


def _resolve_family_key(family: str) -> str:
    key = str(family or "sans").strip().lower()
    key = _FAMILY_ALIASES.get(key, key)
    if key in _FAMILIES:
        return key
    # Allow a few common concrete family names.
    if "mono" in key or "code" in key:
        return "mono"
    if "serif" in key and "sans" not in key:
        return "serif"
    if "condensed" in key or "narrow" in key:
        return "condensed"
    if "round" in key or "comfort" in key:
        return "rounded"
    if "display" in key:
        return "display"
    return "sans"


def _lookup_basename(name: str) -> str | None:
    return _font_index().get(name.lower())


def resolve_font_path(
    family: str | None = "sans",
    weight: str | None = "regular",
    italic: bool = False,
) -> str | None:
    """Resolve a family/weight/style to a font file path, or None."""
    raw = str(family or "sans").strip()
    if raw:
        expanded = os.path.expanduser(raw)
        if os.path.isfile(expanded):
            return expanded
        if raw.lower().endswith((".ttf", ".otf", ".ttc")):
            found = _lookup_basename(os.path.basename(expanded))
            if found:
                return found

    family_key = _resolve_family_key(raw)
    family_map = _FAMILIES.get(family_key, _FAMILIES["sans"])
    weight_key = _normalize_weight(weight)
    candidates: list[str] = []
    def italic_key(weight_name: str) -> str:
        return "italic" if weight_name == "regular" else f"{weight_name}_italic"

    for w in _WEIGHT_FALLBACKS.get(weight_key, ("regular",)):
        if italic:
            candidates.extend(family_map.get(italic_key(w), []))
        candidates.extend(family_map.get(w, []))
        if italic and w == weight_key:
            # If an italic face is missing for this family, try another
            # family's italic before silently dropping italics.
            candidates.extend(_FAMILIES["sans"].get(italic_key(w), []))
    if not italic:
        # Keep italic out of upright candidates; some lists already include
        # only upright files.
        pass
    for basename in candidates:
        path = _lookup_basename(basename)
        if path:
            return path
    # Last resort: deterministic Pillow default is handled by callers.
    return None


def default_fallback_paths() -> tuple[str, ...]:
    paths: list[str] = []
    for name in _FALLBACK_NAMES:
        path = _lookup_basename(name)
        if path and path not in paths:
            paths.append(path)
    return tuple(paths)


# --------------------------------------------------------------------------
# cmap coverage parsing (standard library only)
# --------------------------------------------------------------------------

@lru_cache(maxsize=256)
def _load_cmap(path: str) -> bytes | None:
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    return data


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from(">H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from(">I", data, offset)[0]


def _cmap_subtables(data: bytes, base: int) -> list[tuple[int, int]]:
    """Return (priority, offset) for unicode cmap subtables."""
    if data[:4] == b"ttcf":
        try:
            base = _u32(data, 12)
        except struct.error:
            return []
    if len(data) < base + 12 or data[base : base + 4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        return []
    num_tables = _u16(data, base + 4)
    cmap_offset = None
    for i in range(num_tables):
        record = base + 12 + i * 16
        if record + 16 > len(data):
            break
        tag = data[record : record + 4]
        if tag == b"cmap":
            cmap_offset = _u32(data, record + 8)
            break
    if cmap_offset is None or cmap_offset + 4 > len(data):
        return []

    count = _u16(data, cmap_offset + 2)
    subtables: list[tuple[int, int]] = []
    for i in range(count):
        rec = cmap_offset + 4 + i * 8
        if rec + 8 > len(data):
            break
        platform = _u16(data, rec)
        encoding = _u16(data, rec + 2)
        sub_offset = _u32(data, rec + 4)
        if sub_offset + 2 > len(data):
            continue
        fmt = _u16(data, cmap_offset + sub_offset)
        if fmt == 12 and (platform == 0 or (platform == 3 and encoding == 10)):
            priority = 0
        elif fmt == 4 and (platform == 0 or (platform == 3 and encoding == 1)):
            priority = 1
        elif fmt == 4:
            priority = 2
        else:
            continue
        subtables.append((priority, cmap_offset + sub_offset))
    subtables.sort()
    return subtables


def _parse_format4(data: bytes, offset: int) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    seg_count = _u16(data, offset + 6) // 2
    end_codes_at = offset + 14
    start_codes_at = end_codes_at + seg_count * 2 + 2  # + reservedPad
    deltas_at = start_codes_at + seg_count * 2
    range_offsets_at = deltas_at + seg_count * 2
    if range_offsets_at + seg_count * 2 > len(data):
        return ranges
    for i in range(seg_count):
        end = _u16(data, end_codes_at + i * 2)
        start = _u16(data, start_codes_at + i * 2)
        if start == 0xFFFF and end == 0xFFFF:
            continue
        delta = _u16(data, deltas_at + i * 2)
        range_offset = _u16(data, range_offsets_at + i * 2)
        if range_offset == 0:
            # Check the first and last codepoint; if either maps to 0 (missing),
            # keep a conservative subset.  Most segments are contiguous.
            if ((start + delta) & 0xFFFF) == 0 and ((end + delta) & 0xFFFF) == 0:
                continue
            ranges.append((start, end))
        else:
            glyph_addr = range_offsets_at + i * 2
            for cp in range(start, end + 1):
                idx = glyph_addr + range_offset + (cp - start) * 2
                if idx + 2 > len(data):
                    break
                glyph = _u16(data, idx)
                if glyph == 0:
                    continue
                if not ranges or cp != ranges[-1][1] + 1:
                    ranges.append((cp, cp))
                else:
                    ranges[-1] = (ranges[-1][0], cp)
    return ranges


def _parse_format12(data: bytes, offset: int) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    if offset + 16 > len(data):
        return ranges
    groups = _u32(data, offset + 12)
    pos = offset + 16
    for _ in range(groups):
        if pos + 12 > len(data):
            break
        start = _u32(data, pos)
        end = _u32(data, pos + 4)
        start_glyph = _u32(data, pos + 8)
        if start_glyph != 0:
            ranges.append((start, end))
        pos += 12
    return ranges


@lru_cache(maxsize=256)
def _glyph_ranges(path: str) -> tuple[tuple[int, int], ...] | None:
    """Return sorted inclusive codepoint ranges, or None if unparseable."""
    data = _load_cmap(path)
    if not data:
        return None
    try:
        subtables = _cmap_subtables(data, 0)
        if not subtables:
            return None
        ranges: list[tuple[int, int]] = []
        for priority, offset in subtables:
            fmt = _u16(data, offset)
            if fmt == 12:
                ranges.extend(_parse_format12(data, offset))
                if priority == 0:
                    break
            elif fmt == 4:
                ranges.extend(_parse_format4(data, offset))
                if priority == 1:
                    break
        if not ranges:
            return None
        ranges.sort()
        merged: list[tuple[int, int]] = []
        for start, end in ranges:
            if merged and start <= merged[-1][1] + 1:
                if end > merged[-1][1]:
                    merged[-1] = (merged[-1][0], end)
            else:
                merged.append((start, end))
        return tuple(merged)
    except (struct.error, IndexError):
        return None


def path_supports_char(path: str, char: str) -> bool:
    """Return True if the font at *path* appears to contain *char*."""
    if not char:
        return True
    if char.isspace() or unicodedata.category(char) in ("Cc", "Cf"):
        return True
    ranges = _glyph_ranges(path)
    if ranges is None:
        return True
    cp = ord(char)
    starts = [start for start, _ in ranges]
    index = bisect.bisect_right(starts, cp) - 1
    return index >= 0 and ranges[index][0] <= cp <= ranges[index][1]


# --------------------------------------------------------------------------
# Pillow font loading and stacks
# --------------------------------------------------------------------------

@lru_cache(maxsize=512)
def _load_font(path: str | None, size: int):
    size = max(1, int(round(size)))
    if path:
        try:
            layout = getattr(ImageFont, "Layout", None)
            engine = getattr(layout, "RAQM", None) if layout is not None else None
            if engine is not None:
                return ImageFont.truetype(path, size, layout_engine=engine)
            return ImageFont.truetype(path, size)
        except Exception:
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _is_emoji_font(path: str) -> bool:
    name = os.path.basename(path).lower()
    return "emoji" in name or "colrv" in name


@lru_cache(maxsize=32)
def _color_font_renders(path: str) -> bool:
    """Return False for color fonts that load but draw nothing (e.g. COLRv1)."""
    if not _is_emoji_font(path):
        return True
    try:
        from PIL import Image as _Image, ImageChops as _ImageChops, ImageDraw as _ImageDraw

        font = ImageFont.truetype(path, 32)
        canvas = _Image.new("RGB", (96, 96), (0, 0, 0))
        draw = _ImageDraw.Draw(canvas)
        try:
            draw.text((8, 8), "\U0001F3AF", font=font, fill=(255, 255, 255), embedded_color=True)
        except Exception:
            draw.text((8, 8), "\U0001F3AF", font=font, fill=(255, 255, 255))
        blank = _Image.new("RGB", (96, 96), (0, 0, 0))
        return _ImageChops.difference(canvas, blank).getbbox() is not None
    except Exception:
        return False


def _is_complex_text(text: str) -> bool:
    """Detect scripts where per-cluster tracking breaks shaping/bidi."""
    for char in text:
        code = ord(char)
        if (
            0x0590 <= code <= 0x08FF  # Hebrew/Arabic/Syriac/Thaana/NKo
            or 0x0900 <= code <= 0x0DFF  # Indic scripts
            or 0x0E00 <= code <= 0x0EFF  # Thai/Lao
            or 0x1200 <= code <= 0x139F
            or 0x1780 <= code <= 0x18AF
            or 0xFB1D <= code <= 0xFDFF
            or 0xFE70 <= code <= 0xFEFF
        ):
            return True
    return False


def _is_emoji_like(char: str) -> bool:
    code = ord(char)
    if code >= 0x1F000:
        return True
    if 0x2600 <= code <= 0x27BF or 0x2B00 <= code <= 0x2BFF or 0x2300 <= code <= 0x23FF:
        return True
    return False


_EMOJI_FALLBACK_GLYPH = "◆"


def _clusters(text: str) -> Iterator[str]:
    """Yield base characters with their combining marks kept together."""
    buffer = ""
    for char in text:
        if buffer and (
            unicodedata.combining(char)
            or unicodedata.category(char) in ("Mn", "Mc", "Me")
            or char in ("\u200d", "\ufe0e", "\ufe0f")
            or ord(char) >= 0x1F3FB and ord(char) <= 0x1F3FF
        ):
            buffer += char
            continue
        if buffer:
            yield buffer
        buffer = char
    if buffer:
        yield buffer


class FontStack:
    """A primary font plus per-character fallback fonts."""

    def __init__(
        self,
        primary_path: str | None,
        size: int,
        fallback_paths: Iterable[str] | None = None,
    ):
        self.size = max(1, int(round(size)))
        self.primary_path = primary_path
        self.fallback_paths = tuple(
            path
            for path in (
                fallback_paths
                if fallback_paths is not None
                else default_fallback_paths()
            )
            if path and path != primary_path and _color_font_renders(path)
        )
        self._all_paths = tuple(
            ([primary_path] if primary_path else []) + list(self.fallback_paths)
        )
        self._path_cache: dict[str, str | None] = {}

    @property
    def primary(self):
        return _load_font(self.primary_path, self.size)

    def _supporting_path(self, char: str) -> str | None:
        if char in self._path_cache:
            return self._path_cache[char]
        chosen: str | None = None
        for path in self._all_paths:
            if path_supports_char(path, char):
                chosen = path
                break
        self._path_cache[char] = chosen
        return chosen

    def path_for_char(self, char: str) -> str | None:
        chosen = self._supporting_path(char)
        if chosen is not None:
            return chosen
        if _is_emoji_like(char):
            for path in self._all_paths:
                if path_supports_char(path, _EMOJI_FALLBACK_GLYPH):
                    return path
        return self.primary_path

    def cluster_info(self, cluster: str, previous_path: str | None) -> tuple[str, str | None]:
        """Return (display text, font path) for one cluster.

        Color fonts that FreeType/Pillow cannot rasterize (such as COLRv1)
        are filtered out; emoji that no usable font covers are drawn as a
        neutral geometric glyph instead of blank space or a missing-glyph box.
        """
        if not cluster:
            return cluster, previous_path
        base = cluster[0]
        if unicodedata.combining(base) and previous_path is not None:
            return cluster, previous_path
        chosen = self._supporting_path(base)
        if chosen is not None:
            return cluster, chosen
        if _is_emoji_like(base):
            for path in self._all_paths:
                if path_supports_char(path, _EMOJI_FALLBACK_GLYPH):
                    return _EMOJI_FALLBACK_GLYPH, path
        return cluster, self.primary_path

    def _font(self, path: str | None):
        return _load_font(path, self.size)

    def runs(self, text: str) -> list[tuple[str | None, object, str]]:
        """Split *text* into runs that each use a single font."""
        result: list[tuple[str | None, object, str]] = []
        last_path: str | None = None
        current = ""
        for cluster in _clusters(text):
            display, path = self.cluster_info(cluster, last_path)
            if current and path != last_path:
                result.append((last_path, self._font(last_path), current))
                current = ""
            current += display
            last_path = path
        if current:
            result.append((last_path, self._font(last_path), current))
        return result

    def used_paths(self, text: str) -> set[str]:
        paths: set[str] = set()
        for path, _font, _run in self.runs(text):
            if path:
                paths.add(path)
        return paths

    def measure(self, text: str, tracking: float = 0.0) -> float:
        if not text:
            return 0.0
        if tracking and not _is_complex_text(text):
            total = 0.0
            previous: str | None = None
            for cluster in _clusters(text):
                display, path = self.cluster_info(cluster, previous)
                previous = path
                total += self._font(path).getlength(display) + tracking
            return max(0.0, total - tracking)
        total = 0.0
        for _path, font, run in self.runs(text):
            try:
                total += font.getlength(run)
            except Exception:
                total += font.getbbox(run)[2]
        return total

    def metrics(self) -> tuple[int, int]:
        try:
            ascent, descent = self.primary.getmetrics()
            return int(ascent), int(descent)
        except Exception:
            return int(self.size), int(self.size * 0.25)

    def ascent(self) -> int:
        return self.metrics()[0]

    def descent(self) -> int:
        return self.metrics()[1]

    def draw(
        self,
        draw,
        x: float,
        baseline_y: float,
        text: str,
        fill,
        tracking: float = 0.0,
    ) -> None:
        if not text:
            return
        if tracking and not _is_complex_text(text):
            cursor = x
            previous: str | None = None
            for cluster in _clusters(text):
                display, path = self.cluster_info(cluster, previous)
                previous = path
                font = self._font(path)
                embedded = bool(path and _is_emoji_font(path))
                try:
                    if embedded:
                        draw.text(
                            (cursor, baseline_y),
                            display,
                            font=font,
                            fill=fill,
                            anchor="ls",
                            embedded_color=True,
                        )
                    else:
                        draw.text(
                            (cursor, baseline_y),
                            display,
                            font=font,
                            fill=fill,
                            anchor="ls",
                        )
                except Exception:
                    draw.text((cursor, baseline_y), display, font=font, fill=fill, anchor="ls")
                cursor += font.getlength(display) + tracking
            return
        cursor = x
        for path, font, run in self.runs(text):
            embedded = bool(path and _is_emoji_font(path))
            try:
                if embedded:
                    draw.text(
                        (cursor, baseline_y),
                        run,
                        font=font,
                        fill=fill,
                        anchor="ls",
                        embedded_color=True,
                    )
                else:
                    draw.text(
                        (cursor, baseline_y),
                        run,
                        font=font,
                        fill=fill,
                        anchor="ls",
                    )
            except Exception:
                draw.text((cursor, baseline_y), run, font=font, fill=fill, anchor="ls")
            try:
                cursor += font.getlength(run)
            except Exception:
                cursor += font.getbbox(run)[2]


@lru_cache(maxsize=512)
def get_font_stack(
    family: str,
    weight: str = "regular",
    italic: bool = False,
    size: int = 32,
) -> FontStack:
    path = resolve_font_path(family, weight, italic)
    return FontStack(path, size)


def wrap_text(
    text: str,
    stack: FontStack,
    max_width: float,
    *,
    tracking: float = 0.0,
) -> list[str]:
    """Wrap *text* to *max_width* using actual font advance widths.

    Handles explicit newlines, long unbroken words and scripts without spaces
    (breaking at character clusters).  Returns at least one line for non-empty
    input; empty input returns an empty list.
    """
    if text is None:
        return []
    raw = str(text).replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        return []
    max_width = max(1.0, float(max_width))
    lines: list[str] = []

    def fits(candidate: str) -> bool:
        return stack.measure(candidate, tracking) <= max_width + 0.01

    def split_long(token: str) -> list[str]:
        pieces: list[str] = []
        current = ""
        for cluster in _clusters(token):
            candidate = current + cluster
            if current and not fits(candidate):
                pieces.append(current)
                current = cluster
            else:
                current = candidate
        if current:
            pieces.append(current)
        return pieces

    for paragraph in raw.split("\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            if lines:
                lines.append("")
            continue
        # Tokenize into words with trailing whitespace preserved as separators.
        tokens: list[str] = []
        word = ""
        for char in paragraph:
            if char.isspace():
                if word:
                    tokens.append(word)
                    word = ""
                tokens.append(" ")
            else:
                word += char
        if word:
            tokens.append(word)

        current = ""
        for token in tokens:
            if token == " ":
                if current and not current.endswith(" "):
                    if fits(current + " "):
                        current += " "
                continue
            candidate = current + token
            if fits(candidate):
                current = candidate
                continue
            if current.strip():
                lines.append(current.rstrip())
                current = ""
            if fits(token):
                current = token
            else:
                pieces = split_long(token)
                for piece in pieces[:-1]:
                    lines.append(piece)
                current = pieces[-1] if pieces else ""
        if current.strip():
            lines.append(current.rstrip())
        elif not lines:
            lines.append("")
    # Drop purely empty paragraphs at the boundaries while keeping the text.
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def truncate_to_width(
    stack: FontStack,
    text: str,
    max_width: float,
    *,
    tracking: float = 0.0,
    suffix: str = "…",
) -> str:
    """Shorten *text* with *suffix* so it fits in *max_width*."""
    if stack.measure(text, tracking) <= max_width:
        return text
    if stack.measure(suffix, tracking) > max_width:
        return ""
    clusters = list(_clusters(text))
    low, high = 0, len(clusters)
    best = ""
    while low <= high:
        mid = (low + high) // 2
        candidate = "".join(clusters[:mid]).rstrip() + suffix
        if stack.measure(candidate, tracking) <= max_width:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best
