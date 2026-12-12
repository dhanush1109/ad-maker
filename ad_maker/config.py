"""Load and validate ad YAML/JSON configs."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


ALLOWED_LAYOUTS = {
    "hero",
    "cards",
    "steps",
    "split",
    "timeline",
    "outro",
    "bullets",
}


@dataclass
class Colors:
    bg: str = "#FAF7F1"
    bg2: str = "#F1E9DA"
    card: str = "#FFFFFF"
    border: str = "#DFD3BC"
    text: str = "#1F2A44"
    muted: str = "#5C6478"
    accent: str = "#0EA5E9"
    gold: str = "#C6A75E"
    navy: str = "#1F2A44"
    success: str = "#166534"
    warning: str = "#B4491F"
    danger: str = "#B91C1C"


@dataclass
class Brand:
    name: str
    product: str = ""
    url: str = ""
    pill: str = ""  # top-left chrome text; defaults to "name · product"
    theme: str = "control-tower"  # control-tower (light) | dark
    colors: Colors = field(default_factory=Colors)

    def chrome_label(self) -> str:
        if self.pill:
            return self.pill
        if self.product:
            return f"{self.name} · {self.product}"
        return self.name


@dataclass
class Voice:
    id: str = "en-IN-PrabhatNeural"
    rate: str = "+4%"
    engine: str = "edge"  # edge | gtts


@dataclass
class CardItem:
    title: str
    body: str = ""
    badge: str = ""
    tone: str = "default"  # default|success|warning|danger|accent
    stamp: str = ""


@dataclass
class Scene:
    id: str
    title: str = ""
    subtitle: str = ""
    caption: str = ""
    voiceover: str = ""
    layout: str = "hero"
    # layout-specific
    items: list[CardItem] = field(default_factory=list)
    left: dict[str, Any] = field(default_factory=dict)
    right: dict[str, Any] = field(default_factory=dict)
    bullets: list[str] = field(default_factory=list)
    footer_note: str = ""
    progress_label: str = ""  # shown in top progress bar; defaults to title


@dataclass
class AdConfig:
    name: str
    brand: Brand
    scenes: list[Scene]
    voice: Voice = field(default_factory=Voice)
    aspects: list[str] = field(default_factory=lambda: ["16x9", "9x16"])
    fps: int = 30
    lead_in: float = 0.3
    breath: float = 0.5
    speed: float = 1.0  # post-render speed (1.0 = normal, 1.25 = faster)
    ambient_db: float = -24.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _colors(raw: dict | None) -> Colors:
    raw = raw or {}
    base = Colors()
    for k, v in raw.items():
        if hasattr(base, k) and v is not None:
            setattr(base, k, v)
    return base


def _card(raw: dict | str) -> CardItem:
    if isinstance(raw, str):
        return CardItem(title=raw)
    return CardItem(
        title=str(raw.get("title", "")),
        body=str(raw.get("body", "")),
        badge=str(raw.get("badge", "")),
        tone=str(raw.get("tone", "default")),
        stamp=str(raw.get("stamp", "")),
    )


def _scene(raw: dict, index: int) -> Scene:
    layout = str(raw.get("layout", "hero"))
    if layout not in ALLOWED_LAYOUTS:
        raise ValueError(
            f"Scene {index+1}: unknown layout '{layout}'. "
            f"Allowed: {sorted(ALLOWED_LAYOUTS)}"
        )
    sid = str(raw.get("id") or f"scene_{index+1}")
    items = [_card(x) for x in (raw.get("items") or [])]
    return Scene(
        id=sid,
        title=str(raw.get("title", "")),
        subtitle=str(raw.get("subtitle", "")),
        caption=str(raw.get("caption", "")),
        voiceover=str(raw.get("voiceover", "")),
        layout=layout,
        items=items,
        left=dict(raw.get("left") or {}),
        right=dict(raw.get("right") or {}),
        bullets=[str(b) for b in (raw.get("bullets") or [])],
        footer_note=str(raw.get("footer_note", "")),
        progress_label=str(raw.get("progress_label") or raw.get("title") or sid),
    )


def load_config(path: str | Path) -> AdConfig:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        if yaml is None:
            raise RuntimeError("PyYAML is required for .yaml configs. pip install pyyaml")
        data = yaml.safe_load(text)
    else:
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Config root must be a mapping")

    brand_raw = data.get("brand") or {}
    if not brand_raw.get("name"):
        raise ValueError("brand.name is required")

    scenes_raw = data.get("scenes") or []
    if not scenes_raw:
        raise ValueError("At least one scene is required")

    voice_raw = data.get("voice") or {}
    aspects = list(data.get("aspects") or ["16x9", "9x16"])
    for a in aspects:
        if a not in {"16x9", "9x16"}:
            raise ValueError(f"Unsupported aspect '{a}' (use 16x9 or 9x16)")

    return AdConfig(
        name=str(data.get("name") or path.stem),
        brand=Brand(
            name=str(brand_raw["name"]),
            product=str(brand_raw.get("product", "")),
            url=str(brand_raw.get("url", "")),
            pill=str(brand_raw.get("pill", "")),
            theme=str(brand_raw.get("theme") or data.get("theme") or "control-tower"),
            colors=_colors(brand_raw.get("colors")),
        ),
        scenes=[_scene(s, i) for i, s in enumerate(scenes_raw)],
        voice=Voice(
            id=str(voice_raw.get("id", "en-IN-PrabhatNeural")),
            rate=str(voice_raw.get("rate", "+4%")),
            engine=str(voice_raw.get("engine", "edge")),
        ),
        aspects=aspects,
        fps=int(data.get("fps", 30)),
        lead_in=float(data.get("lead_in", 0.3)),
        breath=float(data.get("breath", 0.5)),
        speed=float(data.get("speed", 1.0)),
        ambient_db=float(data.get("ambient_db", -24.0)),
    )


def write_runtime_json(cfg: AdConfig, out: Path) -> None:
    out.write_text(json.dumps(cfg.to_dict(), indent=2), encoding="utf-8")
