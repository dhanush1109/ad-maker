# PortWhizz Smart Planner Explainer Video

Frame-accurate explainer videos for **PortWhizz Smart Planner** (16:9 + 9:16), built with HTML motion graphics, `edge-tts` narration, Playwright headless capture, and ffmpeg encode.

## Deliverables

| File | Format |
|------|--------|
| `output/portwhizz_smart_planner_16x9.mp4` | 1920×1080 · 30 fps · H.264 `yuv420p` · AAC |
| `output/portwhizz_smart_planner_9x16.mp4` | 1080×1920 · 30 fps · H.264 `yuv420p` · AAC |

Current exports are **1.25×** speed versions of the original narration timeline.

## Pipeline

1. **`generate_audio.py`** — synthesizes 6 scene voiceovers (`en-IN-PrabhatNeural`), measures exact durations with `ffprobe`, builds a soft ambient bed, mixes + loudnorm → `audio/master.m4a` + `timeline.json`
2. **`html/player.html`** — time-driven scenes via `window.__setTime(sceneIndex, sceneTimeSec, sceneDurationSec)`
3. **`render.py`** — Playwright screenshots at 30 fps piped into ffmpeg for both aspect ratios

## Requirements

- Python 3.11+
- [ffmpeg](https://ffmpeg.org/) + ffprobe on `PATH`
- Chromium for Playwright

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

## Generate

```bash
python generate_audio.py
python render.py
```

Outputs land next to the scripts (and are copied to Desktop by `render.py`). Final shareable copies for this repo live under `output/`.

## Storyboard (6 scenes)

1. Order intake & smart trigger (no Ship-By → earliest safe plan)
2. Real truck distance + 36h delay buffer → 5.0 days before cut-off
3. Live available sailings only (impossible / recommended / backup)
4. Backward schedule → recommended cargo loading date + reminders
5. Live Freight sync vs Custom Freight flag + timed stakeholder reminders
6. Brand outro

## Notes

- No third-party stock video or copyrighted music — ambient pad is synthesized.
- Preview mid-scene stills: `preview_frames/`
- Brand site: [portwhizz.web.app](https://portwhizz.web.app)
