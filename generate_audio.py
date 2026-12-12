#!/usr/bin/env python3
"""Generate scene narration clips + ambient bed for PortWhizz Smart Planner video."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
AUDIO = ROOT / "audio"
AUDIO.mkdir(parents=True, exist_ok=True)

VOICE = "en-IN-PrabhatNeural"
RATE = "+4%"

SCRIPTS = {
    1: (
        "When an export order lands on PortWhizz—like a 40-foot container from Chakan, "
        "Pune to Jebel Ali—Smart Planner checks the client's deadline immediately. "
        "And when no shipping date is given, it builds the safest possible plan automatically."
    ),
    2: (
        "Instead of guessing a flat 24 hours, PortWhizz measures actual truck driving distance—"
        "115 kilometers empty to Chakan and 145 kilometers loaded to JNPT—adds stuffing, customs, "
        "and a mandatory 36-hour delay buffer. So even a one-to-two-day hiccup won't miss the ship. "
        "Total safe time needed: five days before cut-off."
    ),
    3: (
        "Ships don't sail every day. Smart Planner checks only real, available sailings live from the market. "
        "Vessel A on December 12 is impossible—three days too tight. Vessel B on December 16 is the "
        "earliest real ship that clears truck transit plus our full 36-hour buffer, with Vessel C on "
        "December 20 as a safe backup."
    ),
    4: (
        "Working backward from Vessel B's December 14 cut-off, PortWhizz builds an exact day-by-day calendar: "
        "issue the DO and dispatch the empty on December 9, load cargo at Chakan on December 10, clear customs "
        "December 11, and gate in December 12—protecting a full 36-hour safety cushion. And Smart Planner doesn't "
        "stop at the plan—it sends timely reminders to everyone in the process before each deadline and task."
    ),
    5: (
        "When the forwarder books Vessel B from the live list, PortWhizz tags it as Live Freight and syncs the "
        "schedule across CHA, transporter, and shipper instantly—with timed reminders so each person knows what "
        "task is due that day and what cut-off is coming next. If a forwarder ignores live options and types a "
        "manual date like December 13, PortWhizz flags it as Custom Freight and warns immediately if it risks "
        "the cut-off."
    ),
    6: (
        "Real truck distance, real ships, built-in buffers, timely reminders for every stakeholder, "
        "and zero hidden overrides. That's Smart Planning on PortWhizz."
    ),
}

# Short burned-in captions (max 2 lines)
CAPTIONS = {
    1: "No Ship-By date? Smart Planner finds the earliest safe plan automatically.",
    2: "Real truck km + stuffing + customs + 36h buffer = 5.0 days before cut-off.",
    3: "Live vessels only: Vessel A impossible · B recommended · C safe backup.",
    4: "Day-by-day plan + timely reminders before every deadline and task.",
    5: "Live Freight syncs CHA · Transporter · Shipper — with timed task & cut-off reminders.",
    6: "Real distance · 36h buffer · Live vessels · Timely reminders · Full accountability.",
}


def ffprobe_duration(path: Path) -> float:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    return float(subprocess.check_output(cmd, text=True).strip())


def clean_tts_text(text: str) -> str:
    return (
        text.replace("—", " - ")
        .replace("–", "-")
        .replace("·", ",")
        .replace("'", "'")
        .replace("'", "'")
    )


async def synth_edge(text: str, out_path: Path) -> None:
    import edge_tts
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            await edge_tts.Communicate(clean_tts_text(text), VOICE, rate=RATE).save(str(out_path))
            if out_path.exists() and out_path.stat().st_size > 1000:
                return
            raise RuntimeError("edge-tts wrote empty/short file")
        except Exception as e:
            last_err = e
            await asyncio.sleep(1.2 * (attempt + 1))
    raise RuntimeError(str(last_err))


def synth_gtts(text: str, out_path: Path) -> None:
    from gtts import gTTS
    gTTS(text=clean_tts_text(text), lang="en", tld="co.in").save(str(out_path))


async def generate_scene_audio() -> dict[int, dict]:
    meta: dict[int, dict] = {}
    for i, text in SCRIPTS.items():
        mp3 = AUDIO / f"scene_{i}.mp3"
        print(f"[tts] scene_{i} …", flush=True)
        try:
            await synth_edge(text, mp3)
        except Exception as e:
            print(f"[tts] edge-tts failed ({e}); falling back to gTTS", flush=True)
            try:
                synth_gtts(text, mp3)
            except Exception as e2:
                print(f"FATAL: no TTS engine reachable: {e2}", file=sys.stderr)
                sys.exit(1)
        dur = ffprobe_duration(mp3)
        scene_dur = dur + 0.8  # 0.3s lead-in + 0.5s breathing room
        meta[i] = {
            "file": str(mp3),
            "audio_duration": round(dur, 4),
            "scene_duration": round(scene_dur, 4),
            "caption": CAPTIONS[i],
            "script": text,
        }
        print(f"  audio={dur:.3f}s  scene={scene_dur:.3f}s", flush=True)
    return meta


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
    pulse_period = 1.2
    for k in range(int(total_sec / pulse_period) + 1):
        center = k * pulse_period
        env = np.exp(-((t - center) ** 2) / (2 * 0.04**2))
        pulse += env * np.sin(2 * np.pi * 55 * t) * 0.25
    mix = (pad * lfo + pulse) * 0.18
    fade_n = int(min(1.0, total_sec / 2) * sr)
    if fade_n > 0:
        mix[:fade_n] *= np.linspace(0, 1, fade_n)
        mix[-fade_n:] *= np.linspace(1, 0, fade_n)
    write_wav(out_wav, mix, sr)


def build_master_audio(meta: dict[int, dict]) -> Path:
    total = sum(m["scene_duration"] for m in meta.values())
    ambient_wav = AUDIO / "ambient.wav"
    make_ambient(total + 0.5, ambient_wav)

    inputs = ["-i", str(ambient_wav)]
    filter_parts = []
    voice_labels = []
    cursor = 0.0
    for i in range(1, 7):
        inputs += ["-i", meta[i]["file"]]
        delay_ms = int(round((cursor + 0.3) * 1000))
        filter_parts.append(
            f"[{i}:a]adelay={delay_ms}|{delay_ms},asetpts=PTS-STARTPTS[v{i}]"
        )
        voice_labels.append(f"[v{i}]")
        cursor += meta[i]["scene_duration"]

    filter_parts.append(
        "".join(voice_labels)
        + "amix=inputs=6:duration=longest:normalize=0[voice]"
    )
    filter_parts.append("[0:a]volume=-24dB[amb]")
    filter_parts.append(
        "[voice][amb]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[pre]"
    )
    filter_parts.append(
        "[pre]loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=in:st=0:d=1,"
        f"afade=t=out:st={max(0.0, total - 1.0)}:d=1[out]"
    )

    master = AUDIO / "master.m4a"
    cmd = [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", ";".join(filter_parts),
        "-map", "[out]", "-c:a", "aac", "-b:a", "128k",
        "-t", f"{total:.4f}", str(master),
    ]
    print("[mix] building master audio…", flush=True)
    subprocess.check_call(cmd)
    print(f"[mix] wrote {master} ({ffprobe_duration(master):.3f}s)", flush=True)
    return master


def main() -> None:
    meta = asyncio.run(generate_scene_audio())
    master = build_master_audio(meta)
    total = sum(m["scene_duration"] for m in meta.values())
    scenes = []
    t0 = 0.0
    for i in range(1, 7):
        d = meta[i]["scene_duration"]
        scenes.append({
            "index": i,
            "start": round(t0, 4),
            "duration": d,
            "audio_duration": meta[i]["audio_duration"],
            "caption": meta[i]["caption"],
        })
        t0 += d
    payload = {
        "fps": 30,
        "total_duration": round(total, 4),
        "master_audio": str(master),
        "scenes": scenes,
    }
    out = ROOT / "timeline.json"
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"[ok] timeline -> {out}", flush=True)


if __name__ == "__main__":
    main()
