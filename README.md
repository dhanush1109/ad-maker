# Ad Maker

**General-purpose, config-driven ad / explainer video maker.**

Write a YAML file describing your brand, colors, scenes, and voiceover — get WhatsApp-ready **16:9** and **9:16** MP4s with synced narration, captions, and motion graphics.

Not tied to any single product. PortWhizz is just one example under `examples/`.

## Quick start

```bash
git clone https://github.com/dhanush1109/ad-maker.git
cd ad-maker
python -m venv .venv
# Windows
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

System deps: **ffmpeg** + **ffprobe** on your `PATH`.

### 1) Scaffold a new ad

```bash
python -m ad_maker init my-campaign --brand "Acme"
# edit my-campaign/ad.yaml
python -m ad_maker make my-campaign/ad.yaml --desktop
```

### 2) Or run a bundled example

```bash
python -m ad_maker examples
python -m ad_maker validate examples/saas-feature.yaml
python -m ad_maker make examples/saas-feature.yaml --desktop
```

## What you get

| Output | Spec |
|--------|------|
| `{name}_16x9.mp4` | 1920×1080 · 30 fps · H.264 `yuv420p` · AAC |
| `{name}_9x16.mp4` | 1080×1920 · 30 fps · H.264 `yuv420p` · AAC |

Build artifacts (audio, timeline, previews) land in `.ad-maker/<name>/`.

## Config cheat sheet

```yaml
name: my-ad

brand:
  name: Acme
  product: Rocket
  url: acme.com
  colors: { bg: "#0B1220", accent: "#38BDF8", success: "#10B981" }

voice:
  id: en-IN-PrabhatNeural   # any edge-tts voice
  rate: "+4%"
  engine: edge              # or gtts

aspects: [16x9, 9x16]
speed: 1.0                  # try 1.25 for snappier cuts

scenes:
  - id: hook
    layout: hero            # hero | cards | steps | timeline | split | bullets | outro
    progress_label: Hook
    title: ...
    caption: ...            # burned-in subtitles (muted-safe)
    voiceover: ...
    items: [{ title, body, badge, tone, stamp }]
```

### Layouts

| Layout | Best for |
|--------|----------|
| `hero` | Opening hook / order card |
| `cards` | 2–3 options, vessels, pricing tiers |
| `steps` / `timeline` | How-it-works, backward schedules |
| `split` | Before/after, live vs custom |
| `bullets` | Feature laundry → benefit list |
| `outro` | Brand end card + checkmarks + URL |

`tone`: `default` · `success` · `warning` · `danger` · `accent`

## CLI

```text
python -m ad_maker init <dir> [--brand NAME]
python -m ad_maker validate <config.yaml>
python -m ad_maker make <config.yaml> [--aspects 16x9 9x16] [--speed 1.25] [--desktop] [--clean]
python -m ad_maker examples
```

## Pipeline

1. **TTS** — `edge-tts` (fallback `gTTS`) per scene  
2. **Timeline** — scene length = audio + lead-in + breath  
3. **Ambient** — synthesized pad (no copyrighted music)  
4. **Render** — Playwright seeks `window.__setTime(...)` frame-by-frame @ 30 fps → ffmpeg  

## Examples

- `examples/saas-feature.yaml` — generic SaaS explainer  
- `examples/product-launch.yaml` — short launch spot  
- `examples/portwhizz-smart-planner/ad.yaml` — logistics Smart Planner case study  

## Roadmap ideas

- HyperFrames backend for Studio-editable compositions  
- Registry of industry templates (fintech, logistics, HR, D2C)  
- Brand kit import (logo + fonts)

MIT — use it for any project.
