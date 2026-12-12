"""Render config-driven ads via Playwright + ffmpeg."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from .config import AdConfig, write_runtime_json


def scene_at(timeline: dict, global_t: float) -> tuple[int, float, float]:
    for sc in timeline["scenes"]:
        start = sc["start"]
        dur = sc["duration"]
        if global_t < start + dur - 1e-9:
            return sc["index"], max(0.0, global_t - start), dur
    last = timeline["scenes"][-1]
    return last["index"], last["duration"], last["duration"]


def _inject_player(work_dir: Path, cfg: AdConfig) -> Path:
    tpl = Path(__file__).resolve().parent / "templates" / "player.html"
    html_dir = work_dir / "html"
    html_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = html_dir / "ad_config.json"
    write_runtime_json(cfg, cfg_path)
    # Embed config into HTML so file:// works offline
    raw = tpl.read_text(encoding="utf-8")
    blob = json.dumps(cfg.to_dict())
    raw = raw.replace(
        "window.AD_CONFIG = window.AD_CONFIG || { brand: { name: \"Ad Maker\", colors: {} }, scenes: [] };",
        f"window.AD_CONFIG = {blob};",
    )
    out = html_dir / "player.html"
    out.write_text(raw, encoding="utf-8")
    return out


def encode_aspect(
    cfg: AdConfig,
    timeline: dict,
    work_dir: Path,
    aspect: str,
    width: int,
    height: int,
    out_mp4: Path,
) -> None:
    html = _inject_player(work_dir, cfg)
    url = html.as_uri()
    total = timeline["total_duration"]
    fps = timeline.get("fps") or cfg.fps
    n_frames = int(round(total * fps))
    audio = timeline["master_audio"]
    mode = "portrait" if aspect == "9x16" else "landscape"
    log_path = work_dir / f"ffmpeg_{aspect}.log"
    preview = work_dir / "preview_frames"
    preview.mkdir(parents=True, exist_ok=True)

    print(f"[render] {aspect} {width}x{height} · {n_frames} frames", flush=True)
    t0 = time.time()

    with log_path.open("wb") as logf:
        ffmpeg = subprocess.Popen(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "image2pipe", "-framerate", str(fps),
                "-vcodec", "mjpeg", "-i", "pipe:0",
                "-i", audio,
                "-map", "0:v", "-map", "1:a",
                "-vf", "scale=out_range=tv,format=yuv420p",
                "-c:v", "libx264", "-crf", "20", "-preset", "veryfast",
                "-pix_fmt", "yuv420p", "-color_range", "tv",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                "-shortest", "-movflags", "+faststart",
                str(out_mp4),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=logf,
        )
        mid_saved: set[int] = set()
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
            try:
                page.evaluate("() => document.fonts && document.fonts.ready")
                page.wait_for_timeout(400)
            except Exception:
                pass
            page.evaluate(
                "([a]) => { window.__setAspect(a); window.__boot && window.__boot(window.AD_CONFIG); }",
                [mode],
            )
            page.evaluate("() => window.__setTime(1,0,1)")
            page.screenshot(type="jpeg", quality=85)
            assert ffmpeg.stdin is not None
            for fi in range(n_frames):
                global_t = fi / fps
                scene_i, local_t, scene_dur = scene_at(timeline, global_t)
                page.evaluate(
                    "([si, st, sd]) => window.__setTime(si, st, sd)",
                    [scene_i, local_t, scene_dur],
                )
                if scene_i not in mid_saved and local_t >= scene_dur * 0.55:
                    png = page.screenshot(type="png")
                    (preview / f"{aspect}_scene_{scene_i}.png").write_bytes(png)
                    mid_saved.add(scene_i)
                jpeg = page.screenshot(type="jpeg", quality=90)
                ffmpeg.stdin.write(jpeg)
                if fi % 150 == 0 or fi == n_frames - 1:
                    elapsed = time.time() - t0
                    speed = (fi + 1) / max(elapsed, 0.01)
                    print(
                        f"  frame {fi+1}/{n_frames} scene={scene_i} {speed:.1f}f/s",
                        flush=True,
                    )
            browser.close()
            ffmpeg.stdin.close()
            code = ffmpeg.wait()
    if code != 0:
        raise RuntimeError(f"ffmpeg failed ({aspect}): {log_path.read_text(errors='replace')[-2000:]}")
    print(f"[ok] {out_mp4.name} ({out_mp4.stat().st_size/1e6:.2f} MB)", flush=True)


def apply_speed(src: Path, speed: float) -> Path:
    if abs(speed - 1.0) < 1e-6:
        return src
    out = src.with_name(src.stem + f"_x{speed:g}.mp4")
    # atempo only accepts 0.5–2.0; chain if needed
    tempo = speed
    filters = []
    while tempo > 2.0:
        filters.append("atempo=2.0")
        tempo /= 2.0
    while tempo < 0.5:
        filters.append("atempo=0.5")
        tempo /= 0.5
    filters.append(f"atempo={tempo:.6f}")
    af = ",".join(filters)
    subprocess.check_call([
        "ffmpeg", "-y", "-i", str(src),
        "-filter_complex", f"[0:v]setpts=PTS/{speed}[v];[0:a]{af}[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
        "-movflags", "+faststart", str(out),
    ])
    out.replace(src)
    return src


def render_ad(cfg: AdConfig, work_dir: Path, timeline: dict | None = None) -> list[Path]:
    work_dir.mkdir(parents=True, exist_ok=True)
    if timeline is None:
        timeline = json.loads((work_dir / "timeline.json").read_text(encoding="utf-8"))

    out_dir = work_dir / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []

    sizes = {"16x9": (1920, 1080), "9x16": (1080, 1920)}
    for aspect in cfg.aspects:
        w, h = sizes[aspect]
        out = out_dir / f"{cfg.name}_{aspect}.mp4"
        encode_aspect(cfg, timeline, work_dir, aspect, w, h, out)
        apply_speed(out, cfg.speed)
        outputs.append(out)
    return outputs


def copy_to_desktop(paths: list[Path]) -> None:
    import os
    desktop = Path(os.path.join(os.environ["USERPROFILE"], "OneDrive", "Desktop"))
    if not desktop.exists():
        desktop = Path(os.path.join(os.environ["USERPROFILE"], "Desktop"))
    for p in paths:
        dest = desktop / p.name
        shutil.copy2(p, dest)
        print(f"[desktop] {dest}", flush=True)
