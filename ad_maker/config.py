"""Load, validate and normalise ad configs (YAML or JSON).

The config is the single source of truth for a film: brand, voice, music and an ordered
list of scenes. Every scene picks one layout; each layout reads only the fields it needs.
Older (v0.2) configs keep loading: legacy colour keys and the `control-tower` theme are mapped.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import themes

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


LAYOUTS: dict[str, str] = {
    "kinetic": "Big type, word by word. Hooks, a claim, a one-line punch.",
    "hero": "Opening card: eyebrow, title, chips and 1-3 stat tiles (optional product image).",
    "cards": "2-4 options side by side (plans, routes, tiers); one can be highlighted or stamped.",
    "steps": "How it works: 2-5 numbered steps that reveal as they are named.",
    "timeline": "Dated or ordered milestones on a rail (schedules, roadmaps, backward plans).",
    "split": "Before/after or option A vs B, two panes.",
    "bullets": "A short checklist that ticks off; optional segmented meter.",
    "stat": "One real number lands big (optional from->to).",
    "quote": "A real quote or testimonial with attribution.",
    "screenshot": "A real product screenshot with pan/zoom to a region and callouts.",
    "chat": "Messages or notifications arriving on a phone (WhatsApp, Slack, SMS, email).",
    "code": "A terminal or code window typing real commands and output.",
    "outro": "End card: logo lockup, name, checks, call to action, URL.",
}
ALLOWED_LAYOUTS = set(LAYOUTS)

# Known fields, so a typo or an unquoted comma in `{title: A, b}` is reported instead of silently dropped.
TOP_KEYS = {"name", "brand", "voice", "music", "aspects", "captions", "chrome", "fps", "lead_in", "breath", "end_hold",
            "speed", "scenes", "theme", "brief", "facts", "target", "sfx"}
SCENE_KEYS = {"id", "layout", "title", "subtitle", "eyebrow", "caption", "voiceover", "progress_label", "duration", "items",
              "left", "right", "bullets", "lines", "meter", "stat", "quote", "messages", "image", "frame", "focus", "callouts",
              "cta", "highlight", "accent_word", "footer_note", "sources", "purpose"}
SUB_KEYS = {
    "items": {"title", "body", "badge", "tone", "stamp", "value"},
    "left": {"badge", "title", "body", "tone", "bullets"},
    "right": {"badge", "title", "body", "tone", "bullets"},
    "meter": {"label", "value", "tone"},
    "stat": {"value", "from", "label", "context"},
    "quote": {"text", "author", "role"},
    "messages": {"from", "text", "side", "channel", "time", "tone"},
    "callouts": {"x", "y", "text"},
    "focus": {"x", "y", "w", "h"},
    "cta": {"label", "url"},
}
QUOTE_HINT = "if a value contains a comma or ': ', put it in quotes"


def _check_keys(raw: Any, allowed: set[str], where: str) -> None:
    if isinstance(raw, dict):
        extra = [str(k) for k in raw if str(k) not in allowed]
        if extra:
            raise ConfigError(f"{where}: unknown field(s) {', '.join(repr(e) for e in extra)} ({QUOTE_HINT})")
TONES = {"default", "success", "warning", "danger", "accent", "highlight", "gold"}
ASPECTS = {"16x9": (1920, 1080), "9x16": (1080, 1920), "1x1": (1080, 1080)}
CAPTION_MODES = {"words", "line", "none"}
CHROME_MODES = {"minimal", "progress", "none"}
FRAMES = {"browser", "phone", "none"}


@dataclass
class Fonts:
    display: str = ""
    body: str = ""
    mono: str = ""
    files: list[dict[str, Any]] = field(default_factory=list)  # [{family, path, weight?, style?}]


@dataclass
class Brand:
    name: str
    product: str = ""
    url: str = ""
    tagline: str = ""
    pill: str = ""
    logo: str = ""          # path (relative to the config) to an svg/png/jpg/webp
    mark: str = ""          # 1-2 letters used when there is no logo
    theme: str = "paper"
    colors: dict[str, str] = field(default_factory=dict)
    fonts: Fonts = field(default_factory=Fonts)
    dark: bool = False

    def chrome_label(self) -> str:
        if self.pill:
            return self.pill
        return f"{self.name} · {self.product}" if self.product else self.name


@dataclass
class Voice:
    id: str = "en-US-AndrewNeural"
    rate: str = "+0%"
    engine: str = "edge"  # edge | gtts | none


@dataclass
class Music:
    mode: str = "ambient"   # ambient | file | none
    file: str = ""
    volume: float = 0.16    # linear gain under the voice (0..1)
    duck: bool = True       # lower the music while the voice speaks


@dataclass
class CardItem:
    title: str
    body: str = ""
    badge: str = ""
    tone: str = "default"
    stamp: str = ""
    value: str = ""         # optional figure shown large on the item


@dataclass
class Scene:
    id: str
    layout: str = "hero"
    title: str = ""
    subtitle: str = ""
    eyebrow: str = ""
    caption: str = ""
    voiceover: str = ""
    progress_label: str = ""
    duration: float = 0.0   # fixed length in seconds; 0 = follow the voiceover
    items: list[CardItem] = field(default_factory=list)
    left: dict[str, Any] = field(default_factory=dict)
    right: dict[str, Any] = field(default_factory=dict)
    bullets: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)          # kinetic lines / code lines
    meter: list[dict[str, Any]] = field(default_factory=list)  # [{label, value, tone}]
    stat: dict[str, Any] = field(default_factory=dict)      # {value, label, from, context}
    quote: dict[str, Any] = field(default_factory=dict)     # {text, author, role}
    messages: list[dict[str, Any]] = field(default_factory=list)  # [{from, text, side, time}]
    image: str = ""
    frame: str = "browser"
    focus: list[dict[str, Any]] = field(default_factory=list)     # [{x,y,w,h}] in 0..1
    callouts: list[dict[str, Any]] = field(default_factory=list)  # [{x,y,text}] in 0..1
    cta: dict[str, Any] = field(default_factory=dict)       # {label, url}
    highlight: int = -1
    accent_word: str = ""
    footer_note: str = ""
    sources: list[str] = field(default_factory=list)        # fact ids this scene relies on


@dataclass
class AdConfig:
    name: str
    brand: Brand
    scenes: list[Scene]
    voice: Voice = field(default_factory=Voice)
    music: Music = field(default_factory=Music)
    aspects: list[str] = field(default_factory=lambda: ["16x9", "9x16"])
    captions: str = "words"
    chrome: str = "minimal"
    fps: int = 30
    lead_in: float = 0.35
    breath: float = 0.45
    end_hold: float = 1.2
    speed: float = 1.0
    target: float = 0.0     # target length in seconds; 0 = whatever the voiceover takes
    sfx: float = 0.5        # sound effects level (0 = off): whoosh on cuts, tick on reveals, hit on numbers
    base_dir: str = ""      # folder the config was loaded from (for relative assets)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def asset(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else Path(self.base_dir or ".") / p


class ConfigError(ValueError):
    pass


def _str(v: Any) -> str:
    return "" if v is None else str(v)


def _card(raw: Any) -> CardItem:
    if isinstance(raw, str):
        return CardItem(title=raw)
    if not isinstance(raw, dict):
        raise ConfigError(f"item must be a string or mapping, got {type(raw).__name__}")
    tone = _str(raw.get("tone") or "default")
    if tone not in TONES:
        raise ConfigError(f"unknown tone '{tone}' (use one of {sorted(TONES)})")
    return CardItem(
        title=_str(raw.get("title")),
        body=_str(raw.get("body")),
        badge=_str(raw.get("badge")),
        tone=tone,
        stamp=_str(raw.get("stamp")),
        value=_str(raw.get("value")),
    )


def _focus(raw: Any) -> list[dict[str, Any]]:
    if not raw:
        return []
    items = raw if isinstance(raw, list) else [raw]
    out = []
    for f in items:
        box = {k: float(f.get(k, d)) for k, d in (("x", 0), ("y", 0), ("w", 1), ("h", 1))}
        for k, v in box.items():
            if not 0.0 <= v <= 1.0:
                raise ConfigError(f"focus.{k}={v} must be a fraction between 0 and 1")
        out.append(box)
    return out


def _scene(raw: dict, index: int) -> Scene:
    if not isinstance(raw, dict):
        raise ConfigError(f"scene {index + 1} must be a mapping")
    layout = _str(raw.get("layout") or "hero")
    where = f"scene {index + 1} ({raw.get('id') or layout})"
    _check_keys(raw, SCENE_KEYS, where)
    for key, allowed in SUB_KEYS.items():
        val = raw.get(key)
        for j, part in enumerate(val if isinstance(val, list) else [val]):
            _check_keys(part, allowed, f"{where} {key}" + (f"[{j}]" if isinstance(val, list) else ""))
    if layout not in ALLOWED_LAYOUTS:
        raise ConfigError(f"{where}: unknown layout '{layout}'. Allowed: {sorted(ALLOWED_LAYOUTS)}")
    frame = _str(raw.get("frame") or "browser")
    if frame not in FRAMES:
        raise ConfigError(f"{where}: frame must be one of {sorted(FRAMES)}")
    try:
        items = [_card(x) for x in (raw.get("items") or [])]
    except ConfigError as e:
        raise ConfigError(f"{where}: {e}") from None
    sid = _str(raw.get("id") or f"scene_{index + 1}")
    highlight = raw.get("highlight")
    scene = Scene(
        id=sid,
        layout=layout,
        title=_str(raw.get("title")),
        subtitle=_str(raw.get("subtitle")),
        eyebrow=_str(raw.get("eyebrow")),
        caption=_str(raw.get("caption")),
        voiceover=" ".join(_str(raw.get("voiceover")).split()),
        progress_label=_str(raw.get("progress_label") or raw.get("title") or sid),
        duration=float(raw.get("duration") or 0),
        items=items,
        left=dict(raw.get("left") or {}),
        right=dict(raw.get("right") or {}),
        bullets=[_str(b) for b in (raw.get("bullets") or [])],
        lines=[_str(b) for b in (raw.get("lines") or [])],
        meter=[dict(m) for m in (raw.get("meter") or [])],
        stat=dict(raw.get("stat") or {}),
        quote=dict(raw.get("quote") or {}),
        messages=[dict(m) for m in (raw.get("messages") or [])],
        image=_str(raw.get("image")),
        frame=frame,
        focus=_focus(raw.get("focus")),
        callouts=[dict(c) for c in (raw.get("callouts") or [])],
        cta=dict(raw.get("cta") or {}),
        highlight=int(highlight) if highlight is not None else -1,
        accent_word=_str(raw.get("accent_word")),
        footer_note=_str(raw.get("footer_note")),
        sources=[_str(s) for s in (raw.get("sources") or [])],
    )
    _check_layout_fields(scene, where)
    return scene


def _check_layout_fields(s: Scene, where: str) -> None:
    need = {
        "cards": (bool(s.items), "needs 1-4 `items`"),
        "steps": (bool(s.items), "needs `items`"),
        "timeline": (bool(s.items), "needs `items`"),
        "stat": (bool(_str(s.stat.get("value"))), "needs `stat.value`"),
        "quote": (bool(_str(s.quote.get("text"))), "needs `quote.text`"),
        "screenshot": (bool(s.image), "needs `image` (a real screenshot path)"),
        "chat": (bool(s.messages), "needs `messages`"),
        "code": (bool(s.lines), "needs `lines`"),
        "split": (bool(s.left or s.right), "needs `left` and/or `right`"),
        "kinetic": (bool(s.lines or s.title), "needs `title` or `lines`"),
    }
    ok, msg = need.get(s.layout, (True, ""))
    if not ok:
        raise ConfigError(f"{where}: layout '{s.layout}' {msg}")
    if s.layout == "cards" and len(s.items) > 4:
        raise ConfigError(f"{where}: cards shows at most 4 items (got {len(s.items)})")
    for m in s.meter:
        try:
            float(m.get("value", 0))
        except (TypeError, ValueError):
            raise ConfigError(f"{where}: meter values must be numbers") from None


def _brand(raw: dict, theme_override: str | None) -> Brand:
    if not raw.get("name"):
        raise ConfigError("brand.name is required")
    try:
        theme_name, preset = themes.resolve(raw.get("theme") or theme_override)
    except ValueError as e:
        raise ConfigError(str(e)) from None
    user_colors = {themes.LEGACY_COLOR_KEYS.get(k, k): str(v) for k, v in (raw.get("colors") or {}).items() if v is not None}
    base = preset
    bg = user_colors.get("bg", "")
    if bg and _is_dark(bg) != bool(preset["dark"]):
        # A ground that flips light/dark: take the unset surfaces and text from a preset that matches it,
        # so a dark `bg` on a light theme never leaves dark text on it (and the other way round).
        base = themes.THEMES["dark"] if _is_dark(bg) else themes.THEMES["light"]
    colors = dict(base["colors"])
    colors.update(user_colors)
    fonts_raw = raw.get("fonts") or {}
    base_fonts = preset["fonts"]
    fonts = Fonts(
        display=_str(fonts_raw.get("display") or base_fonts["display"]),
        body=_str(fonts_raw.get("body") or base_fonts["body"]),
        mono=_str(fonts_raw.get("mono") or base_fonts["mono"]),
        files=[dict(f) for f in (fonts_raw.get("files") or [])],
    )
    # A dark ground given as a colour override flips the theme to dark text handling.
    dark = bool(raw.get("dark", _is_dark(colors["bg"]) if bg else base["dark"]))
    return Brand(
        name=_str(raw["name"]),
        product=_str(raw.get("product")),
        url=_str(raw.get("url")),
        tagline=_str(raw.get("tagline")),
        pill=_str(raw.get("pill")),
        logo=_str(raw.get("logo")),
        mark=_str(raw.get("mark")),
        theme=theme_name,
        colors=colors,
        fonts=fonts,
        dark=dark,
    )


def _is_dark(hex_color: str) -> bool:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return False
    try:
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return False
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) < 90


def _music(raw: Any) -> Music:
    if raw in (None, "", "ambient"):
        return Music()
    if raw in ("none", False):
        return Music(mode="none")
    if isinstance(raw, str):
        return Music(mode="file", file=raw)
    if isinstance(raw, dict):
        mode = _str(raw.get("mode") or ("file" if raw.get("file") else "ambient"))
        if mode not in {"ambient", "file", "none"}:
            raise ConfigError("music.mode must be ambient, file or none")
        return Music(
            mode=mode,
            file=_str(raw.get("file")),
            volume=float(raw.get("volume", 0.16)),
            duck=bool(raw.get("duck", True)),
        )
    raise ConfigError("music must be 'ambient', 'none', a file path or a mapping")


def _sfx(raw: Any) -> float:
    if raw is True or raw is None:
        return 0.5
    if raw is False or raw in ("none", "off"):
        return 0.0
    try:
        v = float(raw)
    except (TypeError, ValueError):
        raise ConfigError("sfx must be true, false or a level between 0 and 1") from None
    if not 0.0 <= v <= 1.0:
        raise ConfigError("sfx level must be between 0 and 1")
    return v


def config_from_dict(data: dict, base_dir: str | Path = ".", fallback_name: str = "ad",
                     check_assets: bool = True) -> AdConfig:
    if not isinstance(data, dict):
        raise ConfigError("config root must be a mapping")
    _check_keys(data, TOP_KEYS, "config")
    scenes_raw = data.get("scenes") or []
    if not scenes_raw:
        raise ConfigError("at least one scene is required")
    aspects = list(data.get("aspects") or ["16x9", "9x16"])
    for a in aspects:
        if a not in ASPECTS:
            raise ConfigError(f"unsupported aspect '{a}' (use {', '.join(ASPECTS)})")
    captions = _str(data.get("captions") or "words")
    if captions not in CAPTION_MODES:
        raise ConfigError(f"captions must be one of {sorted(CAPTION_MODES)}")
    chrome = _str(data.get("chrome") or "minimal")
    if chrome not in CHROME_MODES:
        raise ConfigError(f"chrome must be one of {sorted(CHROME_MODES)}")
    voice_raw = data.get("voice") or {}
    voice = Voice(
        id=_str(voice_raw.get("id") or Voice.id),
        rate=_str(voice_raw.get("rate") or Voice.rate),
        engine=_str(voice_raw.get("engine") or "edge"),
    )
    if voice.engine not in {"edge", "gtts", "none"}:
        raise ConfigError("voice.engine must be edge, gtts or none")
    scenes = [_scene(s, i) for i, s in enumerate(scenes_raw)]
    ids = [s.id for s in scenes]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ConfigError(f"scene ids must be unique: {sorted(dupes)}")
    if voice.engine == "none":
        for s in scenes:
            if s.duration <= 0:
                s.duration = 4.0
    cfg = AdConfig(
        name=_str(data.get("name") or fallback_name),
        brand=_brand(data.get("brand") or {}, data.get("theme")),
        scenes=scenes,
        voice=voice,
        music=_music(data.get("music")),
        aspects=aspects,
        captions=captions,
        chrome=chrome,
        fps=int(data.get("fps", 30)),
        lead_in=float(data.get("lead_in", 0.35)),
        breath=float(data.get("breath", 0.45)),
        end_hold=float(data.get("end_hold", 1.2)),
        speed=float(data.get("speed", 1.0)),
        target=float(data.get("target") or 0),
        sfx=_sfx(data.get("sfx", True)),
        base_dir=str(base_dir),
    )
    if check_assets:
        for s in cfg.scenes:
            if s.image and not cfg.asset(s.image).exists():
                raise ConfigError(f"scene '{s.id}': image not found: {cfg.asset(s.image)}")
        if cfg.brand.logo and not cfg.asset(cfg.brand.logo).exists():
            raise ConfigError(f"brand.logo not found: {cfg.asset(cfg.brand.logo)}")
        if cfg.music.mode == "file" and not cfg.asset(cfg.music.file).exists():
            raise ConfigError(f"music file not found: {cfg.asset(cfg.music.file)}")
        for f in cfg.brand.fonts.files:
            if not cfg.asset(_str(f.get("path"))).exists():
                raise ConfigError(f"font file not found: {cfg.asset(_str(f.get('path')))}")
    return cfg


def load_config(path: str | Path) -> AdConfig:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        if yaml is None:
            raise RuntimeError("PyYAML is required for .yaml configs: pip install pyyaml")
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as e:
            mark = getattr(e, "problem_mark", None)
            where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
            line = text.splitlines()[mark.line].strip() if mark and mark.line < len(text.splitlines()) else ""
            raise ConfigError(f"{path.name}: YAML can't be read{where}: {getattr(e, 'problem', e)}\n  {line}\n"
                              f"  hint: {QUOTE_HINT} (\"...\")") from None
    else:
        data = json.loads(text)
    return config_from_dict(data, base_dir=path.resolve().parent, fallback_name=path.stem)


def write_runtime_json(cfg: AdConfig, out: Path) -> None:
    out.write_text(json.dumps(cfg.to_dict(), indent=2), encoding="utf-8")
