"""Target length, sound effects, subtitles, parallel render and page capture."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from ad_maker import audio
from ad_maker.cli import main
from ad_maker.config import ConfigError, config_from_dict
from ad_maker.render import _cover_scene, write_srt
from ad_maker.timing import build_timeline


def _cfg(**top) -> object:
    data = {
        "name": "fx", "brand": {"name": "B"}, "aspects": ["1x1"],
        "scenes": [
            {"id": "open", "layout": "hero", "title": "Open", "voiceover": "Every berth has a window."},
            {"id": "how", "layout": "steps", "title": "How",
             "items": [{"title": "Reads"}, {"title": "Warns"}, {"title": "Shares"}],
             "voiceover": "It reads the tide, warns the pilot, and shares the plan."},
            {"id": "num", "layout": "stat", "title": "Minutes", "stat": {"value": "45", "label": "after high water"},
             "voiceover": "The window closes 45 minutes after high water."},
            {"id": "end", "layout": "outro", "title": "Tidewatch", "voiceover": "Tidewatch."},
        ],
        **top,
    }
    return config_from_dict(data, check_assets=False)


def _per_scene(cfg, rate: float = 0.0) -> list[dict]:
    out = []
    for s in cfg.scenes:
        words = s.voiceover.split()
        dur = len(words) / 2.2 * 100 / (100 + rate)
        step = dur / max(len(words), 1)
        out.append({"duration": dur, "file": "",
                    "words": [{"w": w, "start": i * step, "end": (i + 1) * step} for i, w in enumerate(words)]})
    return out


# ------------------------------------------------------------------ config

@pytest.mark.parametrize("raw, want", [(None, 0.5), (True, 0.5), (False, 0.0), ("off", 0.0), ("none", 0.0), (0.3, 0.3)])
def test_sfx_setting(raw, want) -> None:
    extra = {} if raw is None else {"sfx": raw}
    assert _cfg(**extra).sfx == pytest.approx(want)


def test_sfx_out_of_range_and_target_parse() -> None:
    with pytest.raises(ConfigError):
        _cfg(sfx=3)
    assert _cfg(target=75).target == 75.0
    assert _cfg().target == 0.0


# ------------------------------------------------------------------ sound effects

def test_sfx_events_follow_cuts_reveals_and_numbers() -> None:
    cfg = _cfg()
    tl = build_timeline(cfg, _per_scene(cfg))
    ev = audio.sfx_events(cfg, tl)
    starts = [s["start"] for s in tl["scenes"]]
    whooshes = [t for k, t in ev if k == "whoosh"]
    assert whooshes == pytest.approx(starts[1:])                     # one per cut, none before the first scene
    hits = [t for k, t in ev if k == "hit"]
    assert len(hits) == 2 and starts[2] < hits[0] < starts[3] and hits[1] > starts[3]   # the number lands, the end card
    ticks = [t for k, t in ev if k == "tick"]
    assert ticks, "step reveals should tick"
    every = sorted(t for _, t in ev)
    for t in ticks:                                                  # ticks never pile onto another sound
        assert min(abs(t - u) for u in every if u != t) >= 0.22


def test_make_sfx_writes_a_track_as_long_as_the_video(tmp_path: Path) -> None:
    cfg = _cfg()
    tl = build_timeline(cfg, _per_scene(cfg))
    out = tmp_path / "sfx.wav"
    n = audio.make_sfx(cfg, tl, out)
    assert n == len(audio.sfx_events(cfg, tl)) > 0
    with wave.open(str(out)) as w:
        secs = w.getnframes() / w.getframerate()
    assert tl["total_duration"] <= secs <= tl["total_duration"] + 1.1


# ------------------------------------------------------------------ fitting a target length

def _fake_synth(calls: list[str]):
    async def synth(cfg, audio_dir):
        rate = audio.rate_pct(cfg.voice.rate)
        calls.append(cfg.voice.rate)
        return _per_scene(cfg, rate)
    return synth


def test_fit_to_target_speeds_the_voice_up(tmp_path: Path, monkeypatch, capsys) -> None:
    cfg = _cfg()
    cfg.voice.rate = "+0%"
    per = _per_scene(cfg)
    tl = build_timeline(cfg, per)
    goal = tl["total_duration"] * 0.92
    calls: list[str] = []
    monkeypatch.setattr(audio, "_synth_scenes", _fake_synth(calls))
    per2, tl2 = audio.fit_to_target(cfg, per, tl, tmp_path, goal)
    assert calls and audio.rate_pct(cfg.voice.rate) > 0
    assert tl2["total_duration"] <= goal * 1.03
    assert "voice rate" in capsys.readouterr().out


def test_fit_to_target_says_what_to_cut_when_it_cannot(tmp_path: Path, monkeypatch, capsys) -> None:
    cfg = _cfg()
    per = _per_scene(cfg)
    tl = build_timeline(cfg, per)
    monkeypatch.setattr(audio, "_synth_scenes", _fake_synth([]))
    audio.fit_to_target(cfg, per, tl, tmp_path, tl["total_duration"] * 0.4)
    assert audio.rate_pct(cfg.voice.rate) <= audio.MAX_RATE
    assert re.search(r"cut about \d+ words", capsys.readouterr().out)


def test_fit_leaves_a_short_ad_alone(tmp_path: Path, monkeypatch) -> None:
    cfg = _cfg()
    per = _per_scene(cfg)
    tl = build_timeline(cfg, per)
    calls: list[str] = []
    monkeypatch.setattr(audio, "_synth_scenes", _fake_synth(calls))
    audio.fit_to_target(cfg, per, tl, tmp_path, tl["total_duration"] + 10)
    assert not calls


# ------------------------------------------------------------------ subtitles and cover

def test_srt_has_every_word_in_order_on_the_global_clock(tmp_path: Path) -> None:
    cfg = _cfg()
    tl = build_timeline(cfg, _per_scene(cfg))
    srt = write_srt(tl, tmp_path / "x.srt").read_text(encoding="utf-8")
    blocks = [b.splitlines() for b in srt.strip().split("\n\n")]
    assert [int(b[0]) for b in blocks] == list(range(1, len(blocks) + 1))
    spoken = " ".join(s.voiceover for s in cfg.scenes).split()
    assert " ".join(b[2] for b in blocks).split() == spoken

    def secs(ts: str) -> float:
        h, m, rest = ts.split(":")
        s, ms = rest.split(",")
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000
    times = [tuple(map(secs, b[1].split(" --> "))) for b in blocks]
    assert all(a < b for a, b in times)
    assert all(times[i][1] <= times[i + 1][0] + 1e-6 for i in range(len(times) - 1))
    last_scene = tl["scenes"][-1]
    assert times[-1][0] >= last_scene["start"]                       # the end-card word is placed in its own scene
    fast = write_srt(tl, tmp_path / "y.srt", speed=2.0).read_text(encoding="utf-8")
    assert secs(fast.split("\n\n")[-1].splitlines()[1].split(" --> ")[0]) == pytest.approx(times[-1][0] / 2, abs=0.002)


def test_cover_prefers_hero_then_outro() -> None:
    cfg = _cfg()
    assert _cover_scene(cfg) == 1
    cfg.scenes[0].layout = "kinetic"
    assert _cover_scene(cfg) == 4


# ------------------------------------------------------------------ browser + ffmpeg

def _can_render() -> bool:
    if not shutil.which("ffmpeg"):
        return False
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


PAGE = """<!doctype html><html><body style="margin:0;font:16px sans-serif">
<div id="card" style="position:absolute;left:100px;top:100px;width:300px;height:120px">Window open · 45 min</div>
<div class="cookie" style="position:fixed;left:0;right:0;bottom:0;height:50px;background:red">cookies</div>
<button onclick="document.getElementById('later').style.display='block'">Show berth</button>
<div id="later" style="display:none;position:absolute;left:600px;top:400px;width:100px;height:40px">Berth 4</div>
</body></html>"""


@pytest.mark.render
def test_capture_finds_boxes_and_crops(tmp_path: Path, capsys) -> None:
    if not _can_render():
        pytest.skip("Playwright Chromium or ffmpeg not available")
    page = tmp_path / "page.html"
    page.write_text(PAGE, encoding="utf-8")
    out = tmp_path / "assets" / "shot.png"
    code = main(["capture", str(page), "--out", str(out), "--viewport", "1000x800", "--scale", "1",
                 "--text", "Window open", "--selector", "#later", "--click", "Show berth", "--hide", ".cookie",
                 "--delay", "0"])
    assert code == 0
    printed = capsys.readouterr().out
    assert "1000x800" in printed and "image: assets/shot.png" in printed
    focus = re.search(r"focus: \[(.*)\]", printed).group(1)
    boxes = [dict((k, float(v)) for k, v in re.findall(r"(\w): ([\d.]+)", b)) for b in focus.split("}, {")]
    assert boxes[0]["x"] == pytest.approx((100 - 16) / 1000, abs=0.002)
    assert boxes[1]["x"] == pytest.approx((600 - 16) / 1000, abs=0.002)        # appeared only after the click
    assert boxes[1]["y"] == pytest.approx((400 - 16) / 800, abs=0.002)
    assert "text: Window open" in printed

    crop = tmp_path / "card.png"
    assert main(["capture", str(page), "--out", str(crop), "--scale", "1", "--selector", "#card", "--crop",
                 "--pad", "10", "--delay", "0"]) == 0
    from ad_maker.scan.brand import image_size
    assert image_size(crop) == (320, 140)


@pytest.mark.render
def test_capture_reports_a_missing_target(tmp_path: Path, capsys) -> None:
    if not _can_render():
        pytest.skip("Playwright Chromium or ffmpeg not available")
    page = tmp_path / "page.html"
    page.write_text(PAGE, encoding="utf-8")
    code = main(["capture", str(page), "--out", str(tmp_path / "a.png"), "--text", "No such words",
                 "--delay", "0", "--timeout", "6"])
    assert code == 1
    assert "not found" in capsys.readouterr().err


@pytest.mark.render
def test_make_renders_in_parallel_with_cover_and_subtitles(tmp_path: Path) -> None:
    if not _can_render():
        pytest.skip("Playwright Chromium or ffmpeg not available")
    import yaml
    cfg = {
        "name": "par", "brand": {"name": "Tidewatch"}, "aspects": ["1x1"], "fps": 12,
        "voice": {"engine": "none"}, "music": {"mode": "ambient"},
        "scenes": [
            {"id": "a", "layout": "hero", "title": "Every berth has a window"},
            {"id": "b", "layout": "stat", "title": "Closes", "stat": {"value": "45", "label": "minutes after high water"}},
            {"id": "c", "layout": "outro", "title": "Tidewatch", "cta": {"label": "Try it", "url": "tidewatch.example"}},
        ],
    }
    path = tmp_path / "ad.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    out = tmp_path / "out"
    assert main(["make", str(path), "--out", str(out), "--workers", "2", "--work-dir", str(tmp_path / "work")]) == 0
    mp4 = out / "par_1x1.mp4"
    assert mp4.exists() and (out / "par_1x1.png").exists() and (out / "par.srt").exists()
    timeline = json.loads((tmp_path / "work" / "timeline.json").read_text(encoding="utf-8"))
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,nb_frames:format=duration",
                            "-of", "json", str(mp4)], capture_output=True, text=True, check=True)
    info = json.loads(probe.stdout)
    kinds = {s["codec_type"] for s in info["streams"]}
    assert kinds == {"video", "audio"}
    assert float(info["format"]["duration"]) == pytest.approx(timeline["total_duration"], abs=0.25)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert int(video["nb_frames"]) == int(round(timeline["total_duration"] * 12))
    assert not (tmp_path / "work" / "segments_1x1").exists()


# ------------------------------------------------------------------ matching, lint, YAML errors

def test_spoken_numbers_and_tokens() -> None:
    from ad_maker.timing import spoken_numbers, tokens
    words = "add one hundred and nine hours then thirty six more and ten".split()
    assert spoken_numbers(words) == {1: "109", 7: "36", 11: "10"}
    assert tokens("36h · 1×40HC · 4,618 km") == ["36", "h", "1", "40", "hc", "4618", "km"]


def test_items_sharing_a_word_key_on_what_sets_them_apart() -> None:
    from ad_maker.timing import match_units
    vo = "Then it checks live sailings. Sailing A is too tight. Sailing B is recommended. Sailing C is the backup.".split()
    units = ["Sailing A Too tight", "Sailing B Recommended", "Sailing C Backup"]
    assert [" ".join(vo[h:h + 2]) for h in match_units(units, vo)] == ["Sailing A", "Sailing B", "Sailing C"]  # not "sailings"
    plain = "Then it checks live sailings. The first is too tight. The next is recommended. The last is a backup.".split()
    assert [plain[h] for h in match_units(units, plain)] == ["too", "recommended.", "backup."]   # on what sets them apart
    nums = "That's seventy three hours, then one hundred and nine.".split()
    assert [nums[h] for h in match_units(["73 ground hours", "109h before cut-off"], nums)] == ["seventy", "one"]


def test_lint_length_predicts_what_fitting_can_reach() -> None:
    from ad_maker.draft import lint_script
    scene = {"layout": "hero", "title": "T", "voiceover": " ".join(["word"] * 30)}
    script = {"brand": {"name": "B", "url": "b.example"}, "scenes": [dict(scene, id=f"s{i}") for i in range(6)]}
    # 180 words: ~90s at a slow voice, ~80s even sped up -> too long for 60s, fine for 85s
    long = [f for f in lint_script(script, target_seconds=60, is_config=True) if f.rule == "too-long"]
    assert long and re.search(r"cut about \d+ words", long[0].message)
    assert not [f for f in lint_script(script, target_seconds=85, is_config=True) if f.rule == "too-long"]


def test_yaml_syntax_error_names_the_line_and_the_fix(tmp_path: Path) -> None:
    from ad_maker.config import load_config
    bad = tmp_path / "ad.yaml"
    bad.write_text("name: x\nbrand: {name: B}\nscenes:\n  - id: a\n    layout: hero\n    title: T\n"
                   "    voiceover: It reads: then it warns.\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"line 7.*\n.*It reads: then it warns.*\n.*quotes"):
        load_config(bad)
