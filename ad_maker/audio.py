"""Narration, music bed and master mix.

Per scene: synthesise the voiceover (edge-tts with word timings, gTTS fallback with
estimated timings), cache it by content hash, then lay every clip onto one master track
over a music bed that ducks under the voice.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

from .config import AdConfig
from .timing import build_timeline, estimate_words


def need_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"`{name}` was not found on PATH. Install ffmpeg (it ships ffprobe too).")
    return path


def ffprobe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [need_tool("ffprobe"), "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        text=True,
    ).strip()
    return float(out)


def clean_tts_text(text: str) -> str:
    return (
        text.replace("—", ", ").replace("–", "-").replace("·", ",")
        .replace("→", " to ").replace("×", " times ").replace("&", " and ")
        .replace("’", "'").replace("‘", "'")
    )


async def _edge(text: str, voice: str, rate: str, out: Path) -> list[dict[str, Any]]:
    import edge_tts

    last: Exception | None = None
    for attempt in range(3):
        words: list[dict[str, Any]] = []
        try:
            comm = edge_tts.Communicate(clean_tts_text(text), voice, rate=rate, boundary="WordBoundary")
            with out.open("wb") as f:
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        f.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        start = chunk["offset"] / 1e7
                        words.append({"w": chunk["text"], "start": round(start, 3),
                                      "end": round(start + chunk["duration"] / 1e7, 3)})
            if out.stat().st_size > 1000:
                return words
            raise RuntimeError("edge-tts returned no audio")
        except Exception as e:  # network hiccups are common; retry
            last = e
            await asyncio.sleep(1.2 * (attempt + 1))
    raise RuntimeError(str(last))


def _gtts(text: str, out: Path) -> None:
    from gtts import gTTS

    gTTS(text=clean_tts_text(text), lang="en").save(str(out))


def write_wav(path: Path, samples: np.ndarray, sr: int = 44100) -> None:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def make_ambient(total_sec: float, out_wav: Path, sr: int = 44100) -> None:
    """A soft synthesized pad: royalty-free, deterministic. Use `music: file` for real music."""
    n = int(total_sec * sr)
    t = np.arange(n) / sr
    pad = (0.35 * np.sin(2 * np.pi * 110 * t) + 0.22 * np.sin(2 * np.pi * 164.81 * t)
           + 0.18 * np.sin(2 * np.pi * 220 * t) + 0.12 * np.sin(2 * np.pi * 329.63 * t))
    lfo = 0.55 + 0.45 * np.sin(2 * np.pi * 0.08 * t)
    pulse = np.zeros_like(t)
    for k in range(int(total_sec / 1.2) + 1):
        env = np.exp(-((t - k * 1.2) ** 2) / (2 * 0.04 ** 2))
        pulse += env * np.sin(2 * np.pi * 55 * t) * 0.25
    mix = (pad * lfo + pulse) * 0.5
    fade = int(min(1.0, total_sec / 2) * sr)
    if fade > 0:
        mix[:fade] *= np.linspace(0, 1, fade)
        mix[-fade:] *= np.linspace(1, 0, fade)
    write_wav(out_wav, mix, sr)


# ---------------------------------------------------------------- sound effects

SR = 44100
SFX_LAYOUT_TICKS = {"hero", "cards", "steps", "timeline", "split", "bullets", "chat", "screenshot", "outro"}


def _one_pole(x: np.ndarray, cutoff: np.ndarray) -> np.ndarray:
    """Low-pass `x` with a time-varying cutoff (Hz); a plain loop is fast enough for short one-shots."""
    a = 1.0 - np.exp(-2.0 * np.pi * cutoff / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc += a[i] * (x[i] - acc)
        y[i] = acc
    return y


def sfx_whoosh(rng: np.random.Generator, dur: float = 0.55) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    rise = t / (dur * 0.62)
    env = np.where(rise < 1, rise ** 2, np.exp(-(t - dur * 0.62) / (dur * 0.12)))
    sweep = 400 + 5200 * np.where(rise < 1, rise, np.exp(-(t - dur * 0.62) / (dur * 0.2)))
    w = _one_pole(rng.standard_normal(n), sweep) * env
    return w / (np.abs(w).max() + 1e-9)


def sfx_tick(dur: float = 0.07) -> np.ndarray:
    t = np.arange(int(dur * SR)) / SR
    f = 1900 - 600 * (t / dur)
    s = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.011)
    return s / (np.abs(s).max() + 1e-9)


def sfx_hit(rng: np.random.Generator, dur: float = 0.8) -> np.ndarray:
    t = np.arange(int(dur * SR)) / SR
    f = 48 + 70 * np.exp(-t / 0.045)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.24)
    snap = _one_pole(rng.standard_normal(len(t)), np.full(len(t), 2500.0)) * np.exp(-t / 0.018) * 0.8
    s = body + snap
    return s / (np.abs(s).max() + 1e-9)


def sfx_events(cfg: AdConfig, timeline: dict) -> list[tuple[str, float]]:
    """(kind, global time of the sound's peak) for every cut, reveal and landing number."""
    events: list[tuple[str, float]] = []
    for i, sc in enumerate(timeline["scenes"]):
        scene = cfg.scenes[i]
        start = sc["start"]
        if i > 0:
            events.append(("whoosh", start))
        if scene.layout == "stat":
            at = max(0.35, sc["reveals"][0]) if sc.get("reveals") else 0.35
            events.append(("hit", start + at + 0.05))
        elif scene.layout == "outro":
            events.append(("hit", start + 0.25))
        if scene.layout in SFX_LAYOUT_TICKS:
            for r in sc.get("reveals") or []:
                events.append(("tick", start + max(0.35, r) + 0.06))
    events.sort(key=lambda e: e[1])
    out: list[tuple[str, float]] = []
    for kind, t in events:  # keep ticks clear of cuts and of each other
        if kind == "tick" and any(abs(t - t2) < 0.22 for k2, t2 in out if k2 in {"tick", "whoosh", "hit"}):
            continue
        out.append((kind, t))
    return out


def make_sfx(cfg: AdConfig, timeline: dict, out_wav: Path) -> int:
    """One track holding every sound effect, placed on the timeline. Returns how many were placed."""
    total = timeline["total_duration"]
    buf = np.zeros(int((total + 1.0) * SR))
    rng = np.random.default_rng(7)
    shots = {"whoosh": (sfx_whoosh(rng), 0.62, 0.55), "tick": (sfx_tick(), 0.0, 0.32), "hit": (sfx_hit(rng), 0.0, 0.9)}
    events = sfx_events(cfg, timeline)
    for kind, t in events:
        clip, peak_at, gain = shots[kind]
        i0 = int((t - peak_at * len(clip) / SR) * SR)
        if i0 < 0:
            clip, i0 = clip[-i0:], 0
        seg = buf[i0:i0 + len(clip)]
        seg += clip[:len(seg)] * gain
    write_wav(out_wav, buf * 0.9 / max(1.0, np.abs(buf).max()))
    return len(events)


def _cache_key(cfg: AdConfig, text: str) -> str:
    h = hashlib.sha1(f"{cfg.voice.engine}|{cfg.voice.id}|{cfg.voice.rate}|{text}".encode("utf-8"))
    return h.hexdigest()[:16]


async def _synth_scenes(cfg: AdConfig, audio_dir: Path) -> list[dict[str, Any]]:
    cache = audio_dir / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    out: list[dict[str, Any]] = []
    for i, scene in enumerate(cfg.scenes, start=1):
        text = scene.voiceover.strip()
        if cfg.voice.engine == "none" or not text:
            out.append({"duration": 0.0, "words": [], "file": ""})
            continue
        key = _cache_key(cfg, text)
        mp3, meta = cache / f"{key}.mp3", cache / f"{key}.json"
        if mp3.exists() and meta.exists():
            data = json.loads(meta.read_text(encoding="utf-8"))
            print(f"[tts] {i:02d} {scene.id}: cached ({data['duration']:.2f}s)", flush=True)
            out.append({**data, "file": str(mp3)})
            continue
        print(f"[tts] {i:02d} {scene.id} …", flush=True)
        words: list[dict[str, Any]] = []
        try:
            if cfg.voice.engine == "gtts":
                _gtts(text, mp3)
            else:
                words = await _edge(text, cfg.voice.id, cfg.voice.rate, mp3)
        except Exception as e:
            print(f"[tts] edge-tts failed ({e}); falling back to gTTS", flush=True)
            try:
                _gtts(text, mp3)
            except Exception as e2:
                raise RuntimeError(f"No text-to-speech engine reachable: {e2}") from e2
        dur = ffprobe_duration(mp3)
        if not words:
            words = estimate_words(text, max(dur - 0.15, 0.1), start=0.05)
        data = {"duration": round(dur, 3), "words": words}
        meta.write_text(json.dumps(data), encoding="utf-8")
        out.append({**data, "file": str(mp3)})
        print(f"      {dur:.2f}s, {len(words)} words", flush=True)
    return out


def build_master(cfg: AdConfig, timeline: dict, audio_dir: Path) -> Path:
    total = timeline["total_duration"]
    inputs: list[str] = []
    parts: list[str] = []
    voice_labels: list[str] = []
    idx = 0
    for sc in timeline["scenes"]:
        if not sc.get("audio_file"):
            continue
        inputs += ["-i", sc["audio_file"]]
        delay = int(round((sc["start"] + cfg.lead_in) * 1000))
        parts.append(f"[{idx}:a]aresample=44100,adelay={delay}|{delay},asetpts=PTS-STARTPTS[v{idx}]")
        voice_labels.append(f"[v{idx}]")
        idx += 1

    music_label = None
    if cfg.music.mode != "none":
        if cfg.music.mode == "file":
            inputs += ["-stream_loop", "-1", "-i", str(cfg.asset(cfg.music.file))]
        else:
            amb = audio_dir / "ambient.wav"
            make_ambient(total + 0.5, amb)
            inputs += ["-i", str(amb)]
        parts.append(f"[{idx}:a]aresample=44100,atrim=0:{total:.3f},volume={cfg.music.volume:.3f}[bed]")
        music_label = "[bed]"
        idx += 1

    sfx_label = None
    if cfg.sfx > 0:
        fx = audio_dir / "sfx.wav"
        count = make_sfx(cfg, timeline, fx)
        if count:
            inputs += ["-i", str(fx)]
            parts.append(f"[{idx}:a]aresample=44100,atrim=0:{total:.3f},volume={0.42 * cfg.sfx:.3f}[sfx]")
            sfx_label = "[sfx]"
            idx += 1
            print(f"[mix] {count} sound effects", flush=True)

    if voice_labels:
        parts.append("".join(voice_labels) + f"amix=inputs={len(voice_labels)}:duration=longest:normalize=0,"
                     f"apad=whole_dur={total:.3f}[voice]")
    if voice_labels and music_label:
        if cfg.music.duck:
            parts.append("[voice]asplit=2[vk][vm]")
            parts.append(f"{music_label}[vk]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=400[ducked]")
            parts.append("[vm][ducked]amix=inputs=2:duration=first:normalize=0[pre]")
        else:
            parts.append(f"[voice]{music_label}amix=inputs=2:duration=first:normalize=0[pre]")
    elif voice_labels:
        parts.append("[voice]anull[pre]")
    elif music_label:
        parts.append(f"{music_label}apad=whole_dur={total:.3f}[pre]")
    else:
        parts.append(f"anullsrc=r=44100:cl=mono,atrim=0:{total:.3f}[pre]")
    if sfx_label:
        parts.append(f"[pre]{sfx_label}amix=inputs=2:duration=first:normalize=0[pre2]")
        pre = "[pre2]"
    else:
        pre = "[pre]"

    fade_out = max(0.0, total - 1.0)
    parts.append(f"{pre}loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=in:st=0:d=0.6,"
                 f"afade=t=out:st={fade_out:.3f}:d=1[out]")
    master = audio_dir / "master.m4a"
    cmd = [need_tool("ffmpeg"), "-y", "-loglevel", "error", *inputs,
           "-filter_complex", ";".join(parts), "-map", "[out]",
           "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-t", f"{total:.3f}", str(master)]
    print("[mix] master audio …", flush=True)
    subprocess.check_call(cmd)
    return master


MAX_RATE = 25.0   # fastest voice rate (percent) that still sounds natural


def rate_pct(rate: str) -> float:
    try:
        return float(str(rate).strip().rstrip("%") or 0)
    except ValueError:
        return 0.0


def fit_to_target(cfg: AdConfig, per_scene: list[dict], timeline: dict, audio_dir: Path,
                  target: float) -> tuple[list[dict], dict]:
    """Raise the voice rate (up to MAX_RATE) until the video fits `target` seconds; say what to cut if it can't."""
    speed = max(cfg.speed, 0.01)
    for _ in range(3):
        total = timeline["total_duration"] / speed
        if total <= target * 1.02 or cfg.voice.engine != "edge":
            break
        speech = sum(a["duration"] for a in per_scene) / speed
        room = target - (total - speech)
        cur = rate_pct(cfg.voice.rate)
        new = MAX_RATE if room <= 0 else min(MAX_RATE, (100 + cur) * speech / room - 100 + 1)
        if new <= cur + 0.5:
            break
        cfg.voice.rate = f"{new:+.0f}%"
        print(f"[fit] {total:.1f}s for a {target:.0f}s target: voice rate {cur:+.0f}% -> {cfg.voice.rate}", flush=True)
        per_scene = asyncio.run(_synth_scenes(cfg, audio_dir))
        timeline = build_timeline(cfg, per_scene)
    total = timeline["total_duration"] / speed
    if total > target * 1.03:
        words = sum(len(s.voiceover.split()) for s in cfg.scenes)
        speech = sum(a["duration"] for a in per_scene) / speed or 1
        print(f"[fit] still {total - target:.0f}s over the {target:.0f}s target at voice rate {cfg.voice.rate}: "
              f"cut about {int((total - target) * words / speech) + 1} words", flush=True)
    else:
        print(f"[fit] {total:.1f}s (target {target:.0f}s) at voice rate {cfg.voice.rate}", flush=True)
    return per_scene, timeline


def generate_audio(cfg: AdConfig, work_dir: Path, with_master: bool = True) -> dict:
    """Synthesise narration, build the timeline (fitted to cfg.target when set) and mix the master track."""
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    per_scene = asyncio.run(_synth_scenes(cfg, audio_dir))
    timeline = build_timeline(cfg, per_scene)
    if cfg.target > 0:
        per_scene, timeline = fit_to_target(cfg, per_scene, timeline, audio_dir, cfg.target)
    timeline["voice_rate"] = cfg.voice.rate
    if with_master:
        timeline["master_audio"] = str(build_master(cfg, timeline, audio_dir))
    out = work_dir / "timeline.json"
    out.write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    print(f"[ok] timeline {timeline['total_duration']:.1f}s -> {out}", flush=True)
    return timeline


def silent_timeline(cfg: AdConfig) -> dict:
    """Timeline without any TTS: words estimated from the voiceover at ~2.2 words/s.

    Used by `preview` so layouts can be inspected offline and fast.
    """
    per_scene = []
    for s in cfg.scenes:
        n = len(s.voiceover.split())
        dur = n / 2.2 if n else 0.0
        per_scene.append({"duration": dur, "words": estimate_words(s.voiceover, dur, 0.05), "file": ""})
    return build_timeline(cfg, per_scene)
