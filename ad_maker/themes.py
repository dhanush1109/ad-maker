"""Built-in colour/type presets. A brand's own `colors` / `fonts` override any of these."""
from __future__ import annotations

# Every preset defines every token, so a config can pick a preset and override only a few.
THEMES: dict[str, dict] = {
    # Warm off-white ground, deep navy ink, one gold highlight. Calm, operational.
    "paper": {
        "dark": False,
        "colors": {
            "bg": "#FAF7F1", "bg2": "#F1E9DA", "card": "#FFFFFF", "border": "#DFD3BC",
            "text": "#1F2A44", "muted": "#5C6478", "accent": "#0EA5E9", "highlight": "#C6A75E",
            "hero": "#1F2A44", "hero_text": "#F8FAFC",
            "success": "#166534", "warning": "#B4491F", "danger": "#B91C1C",
        },
        "fonts": {"display": "Plus Jakarta Sans", "body": "Plus Jakarta Sans", "mono": "IBM Plex Mono"},
    },
    # Neutral white product look, one blue accent.
    "light": {
        "dark": False,
        "colors": {
            "bg": "#F8FAFC", "bg2": "#EEF2F7", "card": "#FFFFFF", "border": "#D9E1EC",
            "text": "#0F172A", "muted": "#526077", "accent": "#2563EB", "highlight": "#2563EB",
            "hero": "#0F172A", "hero_text": "#F8FAFC",
            "success": "#15803D", "warning": "#B45309", "danger": "#B91C1C",
        },
        "fonts": {"display": "Inter", "body": "Inter", "mono": "JetBrains Mono"},
    },
    # Slate ground for products whose own UI is dark.
    "dark": {
        "dark": True,
        "colors": {
            "bg": "#0B1220", "bg2": "#131C2E", "card": "#151F33", "border": "#2A3650",
            "text": "#F1F5F9", "muted": "#9AA8BF", "accent": "#38BDF8", "highlight": "#FBBF24",
            "hero": "#E2E8F0", "hero_text": "#0B1220",
            "success": "#34D399", "warning": "#FBBF24", "danger": "#F87171",
        },
        "fonts": {"display": "Inter", "body": "Inter", "mono": "JetBrains Mono"},
    },
    # Loud: saturated accent planes and heavy type, for launches and social cuts.
    "bold": {
        "dark": False,
        "colors": {
            "bg": "#FFF8E7", "bg2": "#FFE9B8", "card": "#FFFFFF", "border": "#1A1A1A",
            "text": "#141414", "muted": "#4A4A4A", "accent": "#FF4D2E", "highlight": "#FF4D2E",
            "hero": "#141414", "hero_text": "#FFF8E7",
            "success": "#0F7B3F", "warning": "#B45309", "danger": "#C81E1E",
        },
        "fonts": {"display": "Archivo Black", "body": "Inter", "mono": "JetBrains Mono"},
    },
}

# Names used by earlier ad-maker versions.
ALIASES = {"control-tower": "paper"}

# Colour keys older configs used, mapped onto current tokens.
LEGACY_COLOR_KEYS = {"gold": "highlight", "navy": "hero"}


def resolve(name: str | None) -> tuple[str, dict]:
    key = (name or "paper").strip().lower()
    key = ALIASES.get(key, key)
    if key not in THEMES:
        raise ValueError(f"Unknown theme '{name}'. Built-in themes: {', '.join(sorted(THEMES))}")
    return key, THEMES[key]
