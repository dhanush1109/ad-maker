"""Render a config + timeline to MP4 (and stills) with headless Chromium and ffmpeg.

The player (templates/player.html) is a pure function of time: for every frame we call
`__setTime(scene, t, duration)` and screenshot. Same input, same frames, every run.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .audio import need_tool
from .config import ASPECTS, AdConfig
from .timing import scene_at

MODES = {"16x9": "landscape", "9x16": "portrait", "1x1": "square"}
TEMPLATE = Path(__file__).resolve().parent / "templates" / "player.html"


def data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    if path.suffix.lower() == ".svg":
        mime = "image/svg+xml"
    elif path.suffix.lower() in {".woff2", ".woff", ".ttf", ".otf"}:
        mime = f"font/{path.suffix.lower().lstrip('.')}"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def build_assets(cfg: AdConfig) -> dict[str, Any]:
    assets: dict[str, Any] = {"images": {}, "logo": "", "fontFaces": []}
    if cfg.brand.logo:
        assets["logo"] = data_uri(cfg.asset(cfg.brand.logo))
    for s in cfg.scenes:
        if s.image and s.image not in assets["images"]:
            assets["images"][s.image] = data_uri(cfg.asset(s.image))
    for f in cfg.brand.fonts.files:
        uri = data_uri(cfg.asset(str(f["path"])))
        assets["fontFaces"].append(
            f"@font-face {{ font-family: '{f['family']}'; src: url('{uri}'); "
            f"font-weight: {f.get('weight', '100 900')}; font-style: {f.get('style', 'normal')}; }}"
        )
    return assets


def build_player(cfg: AdConfig, timeline: dict, work_dir: Path) -> Path:
    html_dir = work_dir / "html"
    html_dir.mkdir(parents=True, exist_ok=True)
    payload = {"config": cfg.to_dict(), "timeline": timeline, "assets": build_assets(cfg)}
    blob = json.dumps(payload).replace("</", "<\\/")
    raw = TEMPLATE.read_text(encoding="utf-8")
    marker = "window.AD = window.AD || { config: null, timeline: null, assets: { images: {} } };"
    if marker not in raw:
        raise RuntimeError("player template is missing its config marker")
    out = html_dir / "player.html"
    out.write_text(raw.replace(marker, f"window.AD = {blob};"), encoding="utf-8")
    return out


def _open(browser, url: str, aspect: str):
    w, h = ASPECTS[aspect]
    page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=1)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url, wait_until="domcontentloaded")
    page.evaluate("([m]) => { window.__setAspect(m); window.__boot(); }", [MODES[aspect]])
    page.evaluate("() => window.__ready()")
    if errors:
        raise RuntimeError(f"player error ({aspect}): {errors[0]}")
    return page


def _launch(p):
    return p.chromium.launch(headless=True, args=["--disable-dev-shm-usage", "--hide-scrollbars", "--font-render-hinting=none"])


def _ffmpeg_video(out: Path, fps: int, log) -> subprocess.Popen:
    args = [need_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps),
            "-vcodec", "mjpeg", "-i", "pipe:0", "-vf", "scale=out_range=tv,format=yuv420p", "-c:v", "libx264",
            "-crf", "19", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-color_range", "tv", "-r", str(fps), str(out)]
    return subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)


def _render_range(url: str, timeline: dict, aspect: str, first: int, last: int, seg: Path, log_path: Path,
                  progress) -> None:
    """Frames [first, last) of one aspect, in its own browser, encoded to a video-only segment."""
    from playwright.sync_api import sync_playwright
    fps = timeline["fps"]
    with sync_playwright() as p, log_path.open("wb") as logf:
        browser = _launch(p)
        try:
            page = _open(browser, url, aspect)
            ff = _ffmpeg_video(seg, fps, logf)
            assert ff.stdin is not None
            try:
                for fi in range(first, last):
                    si, lt, sd = scene_at(timeline, fi / fps)
                    page.evaluate("([a, b, c]) => window.__setTime(a, b, c)", [si, lt, sd])
                    ff.stdin.write(page.screenshot(type="jpeg", quality=92))
                    progress()
            finally:
                ff.stdin.close()
                code = ff.wait()
            if code != 0:
                raise RuntimeError(f"ffmpeg failed on frames {first}-{last}: {log_path.read_text(errors='replace')[-1500:]}")
        finally:
            browser.close()


def _encode(url: str, cfg: AdConfig, timeline: dict, aspect: str, out_mp4: Path, work_dir: Path, workers: int) -> None:
    """Split the frames into chunks, render them in parallel browsers, join them and lay the audio on."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    fps = timeline["fps"]
    n_frames = int(round(timeline["total_duration"] * fps))
    workers = max(1, min(workers, n_frames // (fps * 4) or 1))
    bounds = [round(i * n_frames / workers) for i in range(workers + 1)]
    seg_dir = work_dir / f"segments_{aspect}"
    if seg_dir.exists():
        shutil.rmtree(seg_dir)
    seg_dir.mkdir(parents=True)
    segs = [seg_dir / f"seg_{i:02d}.mp4" for i in range(workers)]
    print(f"[render] {aspect} {ASPECTS[aspect][0]}x{ASPECTS[aspect][1]} · {n_frames} frames · {workers} parallel",
          flush=True)
    done, lock, t0, step = [0], threading.Lock(), time.time(), max(1, n_frames // 10)

    def progress() -> None:
        with lock:
            done[0] += 1
            if done[0] % step == 0 or done[0] == n_frames:
                rate = done[0] / max(time.time() - t0, 0.01)
                print(f"  {done[0]}/{n_frames} frames · {rate:.1f} f/s", flush=True)

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_render_range, url, timeline, aspect, bounds[i], bounds[i + 1], segs[i],
                          seg_dir / f"seg_{i:02d}.log", progress) for i in range(workers)]
        for f in futs:
            f.result()

    listing = seg_dir / "segments.txt"
    listing.write_text("".join(f"file '{s.as_posix()}'\n" for s in segs), encoding="utf-8")
    audio = timeline.get("master_audio") or ""
    args = [need_tool("ffmpeg"), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing)]
    if audio:
        args += ["-i", audio, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-shortest"]
    args += ["-c:v", "copy", "-movflags", "+faststart", str(out_mp4)]
    subprocess.check_call(args)
    shutil.rmtree(seg_dir, ignore_errors=True)
    print(f"  encoded in {time.time() - t0:.0f}s", flush=True)


def write_srt(timeline: dict, out: Path, speed: float = 1.0) -> Path:
    """Subtitles for upload (YouTube, LinkedIn): the spoken words, in short caption groups."""
    from .timing import caption_groups

    def ts(sec: float) -> str:
        ms = int(round(max(0.0, sec / max(speed, 0.01)) * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    rows: list[str] = []
    for sc in timeline["scenes"]:
        words = [{"w": w["w"], "start": w["start"] + sc["start"], "end": w["end"] + sc["start"]} for w in sc.get("words") or []]
        for g in caption_groups(words, max_words=7, max_chars=42):
            rows.append(f"{len(rows) + 1}\n{ts(g['start'])} --> {ts(min(g['end'], sc['start'] + sc['duration']))}\n{g['text']}\n")
    out.write_text("\n".join(rows), encoding="utf-8")
    return out


def _cover_scene(cfg: AdConfig) -> int:
    """1-based index of the scene that makes the best cover: the first hero, else the end card, else scene 1."""
    for want in ("hero", "outro"):
        for i, s in enumerate(cfg.scenes, start=1):
            if s.layout == want:
                return i
    return 1


def apply_speed(src: Path, speed: float) -> Path:
    if abs(speed - 1.0) < 1e-6:
        return src
    tmp = src.with_name(src.stem + f"_x{speed:g}.mp4")
    tempo, filters = speed, []
    while tempo > 2.0:
        filters.append("atempo=2.0")
        tempo /= 2.0
    while tempo < 0.5:
        filters.append("atempo=0.5")
        tempo /= 0.5
    filters.append(f"atempo={tempo:.6f}")
    has_audio = bool(subprocess.run(
        [need_tool("ffprobe"), "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(src)],
        capture_output=True, text=True).stdout.strip())
    if has_audio:
        fc = ["-filter_complex", f"[0:v]setpts=PTS/{speed}[v];[0:a]{','.join(filters)}[a]", "-map", "[v]", "-map", "[a]",
              "-c:a", "aac", "-b:a", "160k"]
    else:
        fc = ["-vf", f"setpts=PTS/{speed}"]
    subprocess.check_call([need_tool("ffmpeg"), "-y", "-loglevel", "error", "-i", str(src), *fc,
                           "-c:v", "libx264", "-crf", "19", "-preset", "medium", "-pix_fmt", "yuv420p",
                           "-movflags", "+faststart", str(tmp)])
    tmp.replace(src)
    return src


def default_workers() -> int:
    return max(1, min(4, (os.cpu_count() or 2) // 2))


def render_ad(cfg: AdConfig, work_dir: Path, timeline: dict, out_dir: Path | None = None,
              workers: int | None = None) -> list[Path]:
    """MP4 per aspect, plus a cover PNG per aspect and one .srt, into out_dir."""
    from playwright.sync_api import sync_playwright

    out_dir = out_dir or (work_dir / "output")
    out_dir.mkdir(parents=True, exist_ok=True)
    html = build_player(cfg, timeline, work_dir)
    url = html.resolve().as_uri()
    outputs: list[Path] = []
    cover = _cover_scene(cfg)
    for aspect in cfg.aspects:
        with sync_playwright() as p:  # one look first: fit report and the cover still
            browser = _launch(p)
            try:
                page = _open(browser, url, aspect)
                for r in page.evaluate("() => window.__report()"):
                    if r["overflow"]:
                        print(f"  [warn] {aspect} scene {r['index']} ({r['id']}): text still overflows after fitting — cut words", flush=True)
                sc = timeline["scenes"][cover - 1]
                page.evaluate("([a, b, c]) => window.__setTime(a, b, c)", [cover, round(sc["duration"] * 0.9, 3), sc["duration"]])
                (out_dir / f"{cfg.name}_{aspect}.png").write_bytes(page.screenshot(type="png"))
            finally:
                browser.close()
        out = out_dir / f"{cfg.name}_{aspect}.mp4"
        _encode(url, cfg, timeline, aspect, out, work_dir, workers or default_workers())
        apply_speed(out, cfg.speed)
        print(f"[ok] {out} ({out.stat().st_size / 1e6:.2f} MB) + cover {out.with_suffix('.png').name}", flush=True)
        outputs.append(out)
    srt = write_srt(timeline, out_dir / f"{cfg.name}.srt", cfg.speed)
    print(f"[ok] subtitles {srt}", flush=True)
    return outputs


def render_stills(cfg: AdConfig, work_dir: Path, timeline: dict, at: float = 0.85,
                  scenes: list[int] | None = None, out_dir: Path | None = None) -> dict[str, Any]:
    """One PNG per scene per aspect at `at` (fraction of each scene), plus a contact sheet.

    Returns {"stills": [paths], "sheets": [paths], "report": {aspect: [...]}}.
    """
    from playwright.sync_api import sync_playwright

    out_dir = out_dir or (work_dir / "preview")
    out_dir.mkdir(parents=True, exist_ok=True)
    html = build_player(cfg, timeline, work_dir)
    stills: list[Path] = []
    sheets: list[Path] = []
    report: dict[str, Any] = {}
    with sync_playwright() as p:
        browser = _launch(p)
        try:
            for aspect in cfg.aspects:
                page = _open(browser, html.resolve().as_uri(), aspect)
                report[aspect] = page.evaluate("() => window.__report()")
                shots = []
                for sc in timeline["scenes"]:
                    if scenes and sc["index"] not in scenes:
                        continue
                    page.evaluate("([a, b, c]) => window.__setTime(a, b, c)",
                                  [sc["index"], round(sc["duration"] * at, 3), sc["duration"]])
                    path = out_dir / f"{aspect}_{sc['index']:02d}_{sc['id']}.png"
                    path.write_bytes(page.screenshot(type="png"))
                    shots.append(path)
                stills += shots
                page.close()
                sheet = _contact_sheet(shots, out_dir / f"sheet_{aspect}.png", aspect)
                if sheet:
                    sheets.append(sheet)
        finally:
            browser.close()
    return {"stills": stills, "sheets": sheets, "report": report}


def _contact_sheet(shots: list[Path], out: Path, aspect: str) -> Path | None:
    if not shots or not shutil.which("ffmpeg"):
        return None
    cols = 3 if aspect == "16x9" else 4
    w = 640 if aspect == "16x9" else 360
    n = len(shots)
    inputs: list[str] = []
    for s in shots:
        inputs += ["-i", str(s)]
    scaled = "".join(f"[{i}:v]scale={w}:-2[s{i}];" for i in range(n))
    if n == 1:
        fc = f"{scaled}[s0]null[out]"
    else:
        # Every tile has the same size, so position i is (col * w0, row * h0).
        layout = "|".join(
            f"{'+'.join(['w0'] * (i % cols)) or '0'}_{'+'.join(['h0'] * (i // cols)) or '0'}" for i in range(n))
        fc = f"{scaled}{''.join(f'[s{i}]' for i in range(n))}xstack=inputs={n}:layout={layout}:fill=0x202020[out]"
    try:
        subprocess.run([need_tool("ffmpeg"), "-y", "-loglevel", "error", *inputs, "-filter_complex", fc,
                        "-map", "[out]", "-frames:v", "1", str(out)], check=True)
    except subprocess.CalledProcessError:
        return None
    return out


def copy_to(paths: list[Path], dest: Path) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for p in paths:
        target = dest / p.name
        shutil.copy2(p, target)
        out.append(target)
    return out


def desktop_dir() -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    for cand in (home / "OneDrive" / "Desktop", home / "Desktop"):
        if cand.exists():
            return cand
    return home
