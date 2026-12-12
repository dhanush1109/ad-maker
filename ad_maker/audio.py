"""Generate per-scene TTS + ambient bed + master mix from AdConfig."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

from .config import AdConfig


def ffprobe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def clean_tts_text(text: str) -> str:
    return (
        text.replace("—", " - ")
        .replace("–", "-")
        .replace("·", ",")
        .replace("'", "'")
        .replace("'", "'")
    )


async def _edge(text: str, voice: str, rate: str, out: Path) -> None:
    import edge_tts

    last: Exception | None = None
    for attempt in range(3):
        try:
            await edge_tts.Communicate(clean_tts_text(text), voice, rate=rate).save(str(out))
            if out.exists() and out.stat().st_size > 1000:
                return
            raise RuntimeError("edge-tts wrote empty file")
        except Exception as e:
            last = e
            await asyncio.sleep(1.2 * (attempt + 1))
    raise RuntimeError(str(last))


def _gtts(text: str, out: Path) -> None:
    from gtts import gTTS

    gTTS(text=clean_tts_text(text), lang="en", tld="co.in").save(str(out))


def write_wav(path: Path, samples: np.ndarray, sr: int = 44100) -> None:
    samples = np.clip(samples, -1.0, 1.0)
    pcm = (samples * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def make_ambient(total_sec: float, out_wav: Path, sr: int = 44100) -> None:
    n = int(total_sec * sr)
    t = np.arange(n) / sr
    pad = (
        0.35 * np.sin(2 * np.pi * 110 * t)
        + 0.22 * np.sin(2 * np.pi * 164.81 * t)
        + 0.18 * np.sin(2 * np.pi * 220 * t)
        + 0.12 * np.sin(2 * np.pi * 329.63 * t)
    )
    lfo = 0.55 + 0.45 * np.sin(2 * np.pi * 0.08 * t)
    pulse = np.zeros_like(t)
    for k in range(int(total_sec / 1.2) + 1):
        center = k * 1.2
        env = np.exp(-((t - center) ** 2) / (2 * 0.04**2))
        pulse += env * np.sin(2 * np.pi * 55 * t) * 0.25
    mix = (pad * lfo + pulse) * 0.18
    fade_n = int(min(1.0, total_sec / 2) * sr)
    if fade_n > 0:
        mix[:fade_n] *= np.linspace(0, 1, fade_n)
        mix[-fade_n:] *= np.linspace(1, 0, fade_n)
    write_wav(out_wav, mix, sr)


async def _synth_scenes(cfg: AdConfig, audio_dir: Path) -> list[dict]:
    meta = []
    for i, scene in enumerate(cfg.scenes, start=1):
        text = scene.voiceover.strip() or scene.caption.strip() or scene.title
        if not text:
            raise ValueError(f"Scene '{scene.id}' needs voiceover, caption, or title")
        mp3 = audio_dir / f"scene_{i}.mp3"
        print(f"[tts] {scene.id} …", flush=True)
        try:
            if cfg.voice.engine == "gtts":
                _gtts(text, mp3)
            else:
                await _edge(text, cfg.voice.id, cfg.voice.rate, mp3)
        except Exception as e:
            print(f"[tts] primary failed ({e}); trying gTTS", flush=True)
            try:
                _gtts(text, mp3)
            except Exception as e2:
                print(f"FATAL: no TTS reachable: {e2}", file=sys.stderr)
                sys.exit(1)
        dur = ffprobe_duration(mp3)
        scene_dur = dur + cfg.lead_in + cfg.breath
        meta.append(
            {
                "index": i,
                "id": scene.id,
                "file": str(mp3),
                "audio_duration": round(dur, 4),
                "duration": round(scene_dur, 4),
                "caption": scene.caption or scene.title,
            }
        )
        print(f"  audio={dur:.3f}s scene={scene_dur:.3f}s", flush=True)
    return meta


def build_master(cfg: AdConfig, meta: list[dict], audio_dir: Path) -> Path:
    total = sum(m["duration"] for m in meta)
    ambient = audio_dir / "ambient.wav"
    make_ambient(total + 0.5, ambient)

    inputs = ["-i", str(ambient)]
    parts = []
    labels = []
    cursor = 0.0
    for i, m in enumerate(meta, start=1):
        inputs += ["-i", m["file"]]
        delay_ms = int(round((cursor + cfg.lead_in) * 1000))
        parts.append(f"[{i}:a]adelay={delay_ms}|{delay_ms},asetpts=PTS-STARTPTS[v{i}]")
        labels.append(f"[v{i}]")
        cursor += m["duration"]

    n = len(meta)
    parts.append("".join(labels) + f"amix=inputs={n}:duration=longest:normalize=0[voice]")
    parts.append(f"[0:a]volume={cfg.ambient_db}dB[amb]")
    parts.append(
        "[voice][amb]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[pre]"
    )
    parts.append(
        "[pre]loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=in:st=0:d=1,"
        f"afade=t=out:st={max(0.0, total - 1.0)}:d=1[out]"
    )

    master = audio_dir / "master.m4a"
    cmd = [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", ";".join(parts),
        "-map", "[out]", "-c:a", "aac", "-b:a", "128k",
        "-t", f"{total:.4f}", str(master),
    ]
    print("[mix] master audio…", flush=True)
    subprocess.check_call(cmd)
    return master


def generate_audio(cfg: AdConfig, work_dir: Path) -> dict:
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    meta = asyncio.run(_synth_scenes(cfg, audio_dir))
    master = build_master(cfg, meta, audio_dir)

    scenes = []
    t0 = 0.0
    for m in meta:
        scenes.append(
            {
                "index": m["index"],
                "id": m["id"],
                "start": round(t0, 4),
                "duration": m["duration"],
                "audio_duration": m["audio_duration"],
                "caption": m["caption"],
            }
        )
        t0 += m["duration"]

    timeline = {
        "fps": cfg.fps,
        "total_duration": round(sum(m["duration"] for m in meta), 4),
        "master_audio": str(master),
        "speed": cfg.speed,
        "scenes": scenes,
        "ad_name": cfg.name,
    }
    out = work_dir / "timeline.json"
    out.write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    print(f"[ok] timeline -> {out}", flush=True)
    return timeline
