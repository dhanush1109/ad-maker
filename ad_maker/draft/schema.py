"""The ad *script*: what a writer (Claude, or the offline heuristic) returns, before it
becomes a render config. One flat scene shape covers every layout; unused fields are
empty, so the JSON schema stays simple enough for structured outputs (every property
required, `additionalProperties: false`, no length/number constraints).
"""
from __future__ import annotations

import re
from typing import Any

from ..config import LAYOUTS

PURPOSES = ["hook", "tension", "reveal", "proof", "payoff", "claim", "end"]
TONE_ENUM = ["default", "success", "warning", "danger", "accent", "highlight"]


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_S = {"type": "string"}
_N = {"type": "number"}
_STRS = {"type": "array", "items": _S}

ITEM = _obj({"title": _S, "body": _S, "badge": _S, "tone": {"type": "string", "enum": TONE_ENUM}, "stamp": _S, "value": _S})
PANE = _obj({"badge": _S, "title": _S, "body": _S, "tone": {"type": "string", "enum": TONE_ENUM}, "bullets": _STRS})
METER = _obj({"label": _S, "value": _N, "tone": {"type": "string", "enum": TONE_ENUM}})
STAT = _obj({"value": _S, "from": _S, "label": _S, "context": _S})
QUOTE = _obj({"text": _S, "author": _S, "role": _S})
MESSAGE = _obj({"from": _S, "text": _S, "side": {"type": "string", "enum": ["left", "right"]}, "channel": _S, "time": _S})
CALLOUT = _obj({"x": _N, "y": _N, "text": _S})
FOCUS = _obj({"x": _N, "y": _N, "w": _N, "h": _N})
CTA = _obj({"label": _S, "url": _S})

SCENE = _obj({
    "id": _S,
    "purpose": {"type": "string", "enum": PURPOSES},
    "layout": {"type": "string", "enum": list(LAYOUTS)},
    "eyebrow": _S,
    "title": _S,
    "subtitle": _S,
    "accent_word": _S,
    "voiceover": _S,
    "items": {"type": "array", "items": ITEM},
    "highlight": {"type": "integer"},
    "left": PANE,
    "right": PANE,
    "bullets": _STRS,
    "lines": _STRS,
    "meter": {"type": "array", "items": METER},
    "stat": STAT,
    "quote": QUOTE,
    "messages": {"type": "array", "items": MESSAGE},
    "image": _S,
    "focus": {"type": "array", "items": FOCUS},
    "callouts": {"type": "array", "items": CALLOUT},
    "cta": CTA,
    "footer_note": _S,
    "sources": _STRS,
})

SCRIPT_SCHEMA = _obj({
    "name": _S,
    "one_thing": _S,
    "viewer": _S,
    "brand": _obj({"name": _S, "product": _S, "url": _S, "tagline": _S, "pill": _S}),
    "scenes": {"type": "array", "items": SCENE},
    "notes": _STRS,
})


# ---------------------------------------------------------------- script -> config

def slug(text: str, fallback: str = "ad") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:48].strip("-") or fallback


def _clean(v: Any) -> Any:
    """Drop empty strings / lists / dicts and placeholder values, recursively."""
    if isinstance(v, dict):
        out = {k: _clean(x) for k, x in v.items()}
        return {k: x for k, x in out.items() if x not in ("", None, [], {})}
    if isinstance(v, list):
        out = [_clean(x) for x in v]
        return [x for x in out if x not in ("", None, [], {})]
    if isinstance(v, str):
        return v.strip()
    return v


def scene_to_config(sc: dict) -> dict:
    """One script scene -> one config scene (only the fields its layout uses)."""
    layout = sc.get("layout", "hero")
    keep = {"id", "layout", "eyebrow", "title", "subtitle", "accent_word", "voiceover", "footer_note", "sources"}
    keep |= {
        "kinetic": {"lines"},
        "hero": {"items", "image"},
        "cards": {"items", "highlight"},
        "steps": {"items"},
        "timeline": {"items"},
        "split": {"left", "right"},
        "bullets": {"bullets", "meter"},
        "stat": {"stat"},
        "quote": {"quote"},
        "screenshot": {"image", "focus", "callouts"},
        "chat": {"messages"},
        "code": {"lines"},
        "outro": {"bullets", "cta"},
    }.get(layout, set())
    out: dict[str, Any] = {}
    for k in ["id", "layout", "eyebrow", "title", "subtitle", "accent_word", "lines", "items", "highlight", "left", "right",
              "bullets", "meter", "stat", "quote", "messages", "image", "focus", "callouts", "cta", "footer_note",
              "voiceover", "sources"]:
        if k not in keep or k not in sc:
            continue
        v = sc[k]
        if k == "highlight":
            if isinstance(v, int) and 0 <= v < len(sc.get("items") or []):
                out[k] = v
            continue
        if k == "items":
            v = [{kk: vv for kk, vv in it.items() if not (kk == "tone" and vv == "default")} for it in (v or [])]
        if k in {"left", "right"} and isinstance(v, dict) and v.get("tone") == "default":
            v = {kk: vv for kk, vv in v.items() if kk != "tone"}
        v = _clean(v)
        if v not in ("", None, [], {}):
            out[k] = v
    if out.get("meter"):
        out["meter"] = [{**m, "value": float(m.get("value") or 0)} for m in out["meter"]]
    return out


def script_to_config(script: dict, *, brand_extra: dict | None = None, aspects: list[str] | None = None,
                     voice: dict | None = None, music: Any = None, theme: str | None = None,
                     logo: str = "", brief: dict | None = None, facts_file: str = "", target: float = 0) -> dict:
    """A drafted script -> a config dict (what `ad.yaml` holds)."""
    b = _clean(dict(script.get("brand") or {}))
    extra = brand_extra or {}
    brand: dict[str, Any] = {"name": b.get("name") or "Product"}
    for k in ("product", "url", "tagline", "pill"):
        if b.get(k):
            brand[k] = b[k]
    if logo:
        brand["logo"] = logo
    brand["theme"] = theme or extra.get("theme") or "light"
    if extra.get("colors"):
        brand["colors"] = dict(extra["colors"])
    if extra.get("fonts"):
        brand["fonts"] = dict(extra["fonts"])
    used: set[str] = set()
    scenes = []
    for i, sc in enumerate(script.get("scenes") or []):
        c = scene_to_config(sc)
        sid = slug(c.get("id") or sc.get("purpose") or f"scene-{i + 1}", f"scene-{i + 1}")
        while sid in used:
            sid = f"{sid}-{i + 1}"
        used.add(sid)
        c["id"] = sid
        scenes.append(c)
    cfg: dict[str, Any] = {"name": slug(script.get("name") or brand["name"])}
    if brief:
        cfg["brief"] = _clean(dict(brief))
    if facts_file:
        cfg["facts"] = facts_file
    cfg["brand"] = brand
    cfg["voice"] = voice or {"id": "en-US-AndrewNeural", "rate": "+4%"}
    if music is not None:
        cfg["music"] = music
    if target:
        cfg["target"] = target
    cfg["aspects"] = aspects or ["16x9", "9x16"]
    cfg["captions"] = "words"
    cfg["chrome"] = "minimal"
    cfg["scenes"] = scenes
    return cfg
