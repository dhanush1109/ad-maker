#!/usr/bin/env python3
"""Frame-accurate Playwright render + ffmpeg encode for PortWhizz videos."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
HTML = (ROOT / "html" / "player.html").as_uri()
TIMELINE = ROOT / "timeline.json"
PREVIEW = ROOT / "preview_frames"
DESKTOP = Path.home() / "Desktop"
FPS = 30


def probe(path: Path) -> dict:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries",
        "format=duration,size:stream=codec_name,codec_type,width,height,pix_fmt,r_frame_rate",
        "-of", "json", str(path),
    ]
    return json.loads(subprocess.check_output(cmd, text=True))


def scene_at(timeline: dict, global_t: float) -> tuple[int, float, float]:
    for sc in timeline["scenes"]:
        start = sc["start"]
        dur = sc["duration"]
        if global_t < start + dur - 1e-9:
            return sc["index"], max(0.0, global_t - start), dur
    last = timeline["scenes"][-1]
    return last["index"], last["duration"], last["duration"]


def encode_from_pipe(timeline: dict, aspect: str, width: int, height: int, out_mp4: Path) -> None:
    total = timeline["total_duration"]
    n_frames = int(round(total * FPS))
    audio = timeline["master_audio"]
    aspect_q = "9x16" if aspect == "portrait" else "16x9"
    url = f"{HTML}?aspect={aspect_q}"
    log_path = ROOT / f"ffmpeg_{aspect_q}.log"

    print(f"[render] {aspect} {width}x{height} · {n_frames} frames · {total:.2f}s", flush=True)
    t0 = time.time()

    with log_path.open("wb") as logf:
        ffmpeg = subprocess.Popen(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "image2pipe", "-framerate", str(FPS),
                "-vcodec", "mjpeg", "-i", "pipe:0",
                "-i", audio,
                "-map", "0:v", "-map", "1:a",
                "-vf", "scale=out_range=tv,format=yuv420p",
                "-c:v", "libx264", "-crf", "20", "-preset", "veryfast",
                "-pix_fmt", "yuv420p",
                "-color_range", "tv",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                "-shortest",
                "-movflags", "+faststart",
                str(out_mp4),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=logf,
        )

        mid_saved: set[int] = set()
        PREVIEW.mkdir(parents=True, exist_ok=True)

        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--disable-dev-shm-usage", "--hide-scrollbars"],
            )
            page = browser.new_page(
                viewport={"width": width, "height": height},
                device_scale_factor=1,
            )
            page.goto(url, wait_until="domcontentloaded")
            page.evaluate("([a]) => window.__setAspect(a)", [aspect])
            # warm-up
            page.evaluate("() => window.__setTime(1, 0, 1)")
            page.screenshot(type="jpeg", quality=85)

            assert ffmpeg.stdin is not None
            for fi in range(n_frames):
                global_t = fi / FPS
                scene_i, local_t, scene_dur = scene_at(timeline, global_t)
                page.evaluate(
                    "([si, st, sd]) => window.__setTime(si, st, sd)",
                    [scene_i, local_t, scene_dur],
                )

                if scene_i not in mid_saved and local_t >= scene_dur * 0.58:
                    png = page.screenshot(type="png")
                    (PREVIEW / f"{aspect_q}_scene_{scene_i}.png").write_bytes(png)
                    mid_saved.add(scene_i)
                    print(f"  [preview] {aspect_q}_scene_{scene_i}.png", flush=True)

                jpeg = page.screenshot(type="jpeg", quality=90)
                ffmpeg.stdin.write(jpeg)

                if fi % 150 == 0 or fi == n_frames - 1:
                    elapsed = time.time() - t0
                    fps_now = (fi + 1) / max(elapsed, 0.01)
                    eta = (n_frames - fi - 1) / max(fps_now, 0.01)
                    print(
                        f"  frame {fi+1}/{n_frames} t={global_t:.1f}s "
                        f"scene={scene_i} speed={fps_now:.1f}f/s eta={eta/60:.1f}m",
                        flush=True,
                    )

            browser.close()
            ffmpeg.stdin.close()
            code = ffmpeg.wait()

    if code != 0:
        print(log_path.read_text(encoding="utf-8", errors="replace")[-4000:], file=sys.stderr)
        raise RuntimeError(f"ffmpeg failed for {out_mp4} code={code}")

    mb = out_mp4.stat().st_size / (1024 * 1024)
    print(f"[ok] {out_mp4.name} · {mb:.2f} MB · {(time.time()-t0)/60:.1f} min", flush=True)


def shrink_if_needed(path: Path, max_mb: float = 14.5) -> None:
    mb = path.stat().st_size / (1024 * 1024)
    if mb < max_mb:
        return
    print(f"[shrink] {path.name} is {mb:.2f} MB — re-encoding…", flush=True)
    tmp = path.with_suffix(".tmp.mp4")
    # Target ~110 KB/s for <15MB on ~131s
    subprocess.check_call([
        "ffmpeg", "-y", "-i", str(path),
        "-c:v", "libx264", "-crf", "24", "-preset", "medium",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k",
        "-movflags", "+faststart",
        str(tmp),
    ])
    tmp.replace(path)
    mb2 = path.stat().st_size / (1024 * 1024)
    if mb2 >= max_mb:
        subprocess.check_call([
            "ffmpeg", "-y", "-i", str(path),
            "-c:v", "libx264", "-b:v", "900k", "-maxrate", "1100k", "-bufsize", "1800k",
            "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k",
            "-movflags", "+faststart",
            str(tmp),
        ])
        tmp.replace(path)


def print_probe(path: Path) -> None:
    info = probe(path)
    fmt = info.get("format", {})
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    a = next((s for s in streams if s.get("codec_type") == "audio"), {})
    mb = path.stat().st_size / (1024 * 1024)
    print("=" * 60)
    print(f"PATH: {path}")
    print(f"SIZE: {mb:.2f} MB")
    print(f"DURATION: {float(fmt.get('duration', 0)):.3f}s")
    print(
        f"VIDEO: {v.get('codec_name')} {v.get('width')}x{v.get('height')} "
        f"pix_fmt={v.get('pix_fmt')} fps={v.get('r_frame_rate')}"
    )
    print(f"AUDIO: {a.get('codec_name')}")
    print("=" * 60)


def main() -> None:
    if not TIMELINE.exists():
        print("Run generate_audio.py first", file=sys.stderr)
        sys.exit(1)
    timeline = json.loads(TIMELINE.read_text(encoding="utf-8"))

    out_16 = ROOT / "portwhizz_smart_planner_16x9.mp4"
    out_9 = ROOT / "portwhizz_smart_planner_9x16.mp4"

    encode_from_pipe(timeline, "landscape", 1920, 1080, out_16)
    encode_from_pipe(timeline, "portrait", 1080, 1920, out_9)

    shrink_if_needed(out_16)
    shrink_if_needed(out_9)

    dest_16 = DESKTOP / "portwhizz_smart_planner_16x9.mp4"
    dest_9 = DESKTOP / "portwhizz_smart_planner_9x16.mp4"
    shutil.copy2(out_16, dest_16)
    shutil.copy2(out_9, dest_9)
    print(f"[desktop] {dest_16}", flush=True)
    print(f"[desktop] {dest_9}", flush=True)

    print(f"[verify] previews: {len(list(PREVIEW.glob('*.png')))} files", flush=True)
    for f in sorted(PREVIEW.glob("*.png")):
        print(f"  {f.name} ({f.stat().st_size // 1024} KB)")

    print_probe(dest_16)
    print_probe(dest_9)


if __name__ == "__main__":
    main()
