from __future__ import annotations

from pathlib import Path

import pytest

from ad_maker.config import ConfigError, config_from_dict, load_config
from ad_maker.timing import build_timeline, caption_groups, estimate_words, match_reveals, scene_at

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.parametrize("path", sorted(EXAMPLES.rglob("*.yaml")), ids=lambda p: p.stem if p.stem != "ad" else p.parent.name)
def test_every_example_loads(path: Path) -> None:
    cfg = load_config(path)
    assert cfg.scenes and cfg.brand.name


def _base(**scene) -> dict:
    return {"name": "t", "brand": {"name": "B"}, "scenes": [{"id": "a", "layout": "hero", "title": "T", **scene}]}


@pytest.mark.parametrize("scene, msg", [
    ({"layout": "nope"}, "unknown layout"),
    ({"layout": "cards", "items": [{"title": str(i)} for i in range(5)]}, "at most 4"),
    ({"layout": "stat"}, "stat.value"),
    ({"layout": "screenshot"}, "needs `image`"),
    ({"layout": "cards", "items": [{"title": "x", "tone": "purple"}]}, "unknown tone"),
    ({"layout": "bullets", "bullets": ["a"], "meter": [{"label": "x", "value": "lots"}]}, "meter values"),
    ({"focus": [{"x": 2}]}, "fraction"),
    ({"layout": "cards", "items": [{"title": "A", "body": "Named", "never shared": None}]}, "unknown field.*quotes"),
    ({"subtitel": "typo"}, "unknown field"),
])
def test_validation_errors(scene: dict, msg: str) -> None:
    with pytest.raises(ConfigError, match=msg):
        config_from_dict(_base(**scene), check_assets=False)


def test_duplicate_ids_and_missing_brand() -> None:
    d = _base()
    d["scenes"].append(dict(d["scenes"][0]))
    with pytest.raises(ConfigError, match="unique"):
        config_from_dict(d, check_assets=False)
    with pytest.raises(ConfigError, match="brand.name"):
        config_from_dict({"scenes": [{"layout": "hero", "title": "x"}]}, check_assets=False)


def test_theme_alias_and_legacy_colour_keys() -> None:
    d = _base()
    d["brand"].update({"theme": "control-tower", "colors": {"gold": "#C6A75E", "navy": "#1F2A44", "bg": "#050505"}})
    cfg = config_from_dict(d, check_assets=False)
    assert cfg.brand.theme == "paper"
    assert cfg.brand.colors["highlight"] == "#C6A75E" and cfg.brand.colors["hero"] == "#1F2A44"
    assert cfg.brand.dark is True                              # a dark bg override flips text handling


def test_missing_asset_is_reported(tmp_path: Path) -> None:
    d = _base()
    d["brand"]["logo"] = "nope.svg"
    with pytest.raises(ConfigError, match="logo not found"):
        config_from_dict(d, base_dir=tmp_path)


def test_caption_groups_split_on_count_and_pause() -> None:
    words = estimate_words("one two three four five six seven", 3.5)
    groups = caption_groups(words, max_words=3)
    assert [len(g["words"]) for g in groups] == [3, 2, 2]          # fewest lines, balanced, no one-word orphan
    words[3]["start"] += 1.0                                   # a long pause before "four"
    groups = caption_groups(words, max_words=5)
    assert groups[0]["text"].split() == ["one", "two", "three"]


def test_match_reveals_follow_the_spoken_words() -> None:
    words = estimate_words("Too tight is the first. Recommended is the second. Safe is the third.", 6.0)
    at = {w["w"].lower().strip("."): w["start"] for w in words}
    times = match_reveals(["Too tight", "Recommended", "Safe"], words, offset=0.0, span=(0.0, 6.0))
    assert times == sorted(times)
    assert abs(times[1] - at["recommended"]) < 0.2 and abs(times[2] - at["safe"]) < 0.2


def test_build_timeline_and_scene_at() -> None:
    cfg = config_from_dict({"name": "t", "brand": {"name": "B"}, "scenes": [
        {"id": "a", "layout": "kinetic", "lines": ["Hello there"], "voiceover": "Hello there."},
        {"id": "b", "layout": "steps", "title": "S", "items": [{"title": "Read"}, {"title": "Act"}],
         "voiceover": "First we read, then we act."}]}, check_assets=False)
    audio = [{"duration": 1.0, "words": estimate_words("Hello there.", 1.0), "file": ""},
             {"duration": 2.0, "words": estimate_words("First we read, then we act.", 2.0), "file": ""}]
    tl = build_timeline(cfg, audio)
    a, b = tl["scenes"]
    assert b["start"] == pytest.approx(a["start"] + a["duration"])
    assert tl["total_duration"] == pytest.approx(b["start"] + b["duration"])
    assert len(b["reveals"]) == 2 and b["reveals"][0] < b["reveals"][1]
    idx, local, _ = scene_at(tl, b["start"] + 0.1)
    assert idx == 2 and local == pytest.approx(0.1)        # timeline indices are 1-based


def test_ground_that_flips_lightness_rebases_text() -> None:
    from ad_maker.config import _is_dark
    d = _base()
    d["brand"]["colors"] = {"bg": "#0B1220", "accent": "#38BDF8"}      # dark ground on the default light theme
    c = config_from_dict(d, check_assets=False).brand
    assert c.dark and not _is_dark(c.colors["text"]) and _is_dark(c.colors["card"])
    d["brand"].update(theme="dark", colors={"bg": "#FFFFFF"})          # and the other way round
    c = config_from_dict(d, check_assets=False).brand
    assert not c.dark and _is_dark(c.colors["text"])
