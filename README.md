# Ad Maker

**Point it at a project. Get an ad that says what the project actually does.**

Ad Maker scans a codebase (README, docs, UI strings, constants, commit messages, CSS brand tokens, logo, screenshots), drafts a short video script from those facts with Claude, checks every number against them, and renders narrated **16:9 / 9:16 / 1:1** MP4s with captions, sound design and motion graphics, plus a cover image and subtitles.

It is not tied to any product. The script is a YAML file you can also write by hand.

```text
ad-maker draft ../my-app --topic "offline sync" --length 45     # scan + write ads/my-app-offline-sync/ad.yaml
ad-maker preview ads/my-app-offline-sync/ad.yaml                # stills + contact sheets in seconds
ad-maker make ads/my-app-offline-sync/ad.yaml                   # narration, music, sound, MP4s
```

## Why the drafts read like your product

- **Facts, not adjectives.** The scanner turns the project into numbered facts (`F001 …`), ranked by your topic. The writer may only use what is in them (or what you pass with `--fact`), and each scene lists the fact ids it rests on.
- **Your own labels.** Status names, badges and messages come from your UI code, so viewers see the words they see in the product.
- **Your own look.** Colours and fonts come from your CSS variables / Tailwind config (`:root` wins over dark or alternate themes), plus your logo and any screenshots in the repo.
- **A checker that knows the facts.** `ad-maker lint` flags numbers no fact contains, unknown fact ids, invented quotes, hype words, long titles, items the voiceover never names, and a script too long for its target length. During `draft`, Claude gets one revision turn to fix what it finds.
- **Story shape.** Hook → tension → reveal → proof → payoff → end card, for one viewer in one concrete moment.

## Install

```bash
git clone https://github.com/dhanush1109/ad-maker.git
cd ad-maker
python -m venv .venv && .venv\Scripts\activate        # macOS/Linux: source .venv/bin/activate
pip install -e ".[ai]"                                 # drop [ai] if you will only draft --offline or by hand
playwright install chromium
```

Also needs **ffmpeg** and **ffprobe** on your `PATH`. Python 3.10+. Without installing, `python -m ad_maker …` runs the same commands.

To draft with Claude, sign in once:

```bash
ant auth login   # or set ANTHROPIC_API_KEY
```

## Workflow

### 1. See what the scanner finds

```bash
ad-maker scan ../my-app --topic "offline sync"
```

It prints the product name, brand colours and fonts, the logo and screenshots it found, and the top facts. It never reads `.env`, key, credential or token files, skips `node_modules` / build folders, and masks anything that looks like a secret.

### 2. Draft

```bash
ad-maker draft ../my-app --topic "offline sync" \
  --audience "field technicians with patchy signal" \
  --length 45 --cta "Try the beta" --url my-app.example \
  --fact "Beta has 140 field teams"            # anything you vouch for; citable as B01
```

This writes `ads/my-app-offline-sync/`:

| file | what |
|---|---|
| `ad.yaml` | the editable script and render config, with the writer's review notes on top |
| `facts.json` | the fact pack the script cites (keep it private: it is your project's content) |
| `script.json` | the raw draft |
| `assets/` | your logo and any screenshot the script uses |

Useful flags:

- `--print-prompt` prints exactly what would be sent, then stops.
- `--offline` drafts with rules instead (no API); you get the structure and real text, not a story.
- `--with-images` attaches the found screenshots so the writer can place zoom boxes and callouts.
- `--model` defaults to `claude-opus-5-5`; `--effort` defaults to `high`.
- `--no-fallbacks`: by default a request the model declines is retried on a fallback model in the same call. This flag turns that off.

Without credentials, `draft` says so and writes the offline draft instead.

**What leaves your machine:** `draft` sends the fact pack (and screenshots with `--with-images`) to the Claude API. `make` sends each scene's voiceover text to the TTS engine (Microsoft Edge TTS by default, Google with `engine: gtts`). Nothing else is uploaded.

### 3. Edit, check, preview

Edit `ad.yaml` freely, then:

```bash
ad-maker lint ads/my-app-offline-sync/ad.yaml       # re-checks numbers against facts.json
ad-maker preview ads/my-app-offline-sync/ad.yaml    # one still per scene per aspect + contact sheets
```

`preview` also reports text that had to shrink to fit, or still does not fit.

**Real screens.** If the app runs locally, shoot its pages instead of using old screenshots:

```bash
ad-maker capture localhost:5173/plans --out ads/my-app-offline-sync/assets/plans.png \
  --text "Recommended" --text "Due 10 am"      # focus boxes + callout pins on these elements
```

It prints a `focus:` / `callouts:` block to paste into a `screenshot` scene. Other flags: `--selector`, `--crop` (save just that element), `--full-page`, `--click "Open details"` before shooting, `--wait-for-text`, `--hide ".cookie-bar"`, `--dark`, `--viewport 1440x900`, `--scale 2`, and `--storage-state auth.json` for a signed-in session (the [Playwright storage-state file](https://playwright.dev/python/docs/auth)).

### 4. Render

```bash
ad-maker make ads/my-app-offline-sync/ad.yaml --aspects 16x9 9x16 1x1 --target 45 --desktop
```

| output | spec |
|---|---|
| `{name}_16x9.mp4` | 1920×1080 · 30 fps · H.264 yuv420p · AAC · −14 LUFS |
| `{name}_9x16.mp4` | 1080×1920, captions and UI kept inside social safe zones |
| `{name}_1x1.mp4` | 1080×1080 |
| `{name}_{aspect}.png` | cover / thumbnail from the opening card |
| `{name}.srt` | subtitles for YouTube, LinkedIn and the like |

- `--target 45` (or `target: 45` in the config; `draft` writes it): if the cut runs long, the narrator is sped up, at most to +25%. If that is not enough, it tells you how many words to cut. `lint` predicts the same before you render.
- Sound design is on by default: a whoosh on each cut, a soft tick as items appear, a low hit when a number lands and on the end card. `sfx: 0.3` turns it down, `sfx: off` or `--no-sfx` turns it off.
- Each video renders in parallel chunks (`--workers`, default half your CPU cores, max 4), then they are joined. A 75-second ad in two aspects takes about 1.5 minutes on an 8-core machine.

## Writing a config by hand

`ad-maker init my-ad` writes a commented starter. `ad-maker layouts` and `ad-maker themes` list the options.

```yaml
name: my-ad
brand:
  name: Acme
  product: Rocket
  url: acme.example
  tagline: Launch checks in one place
  logo: assets/logo.svg
  theme: light                      # paper | light | dark | bold
  colors: {accent: "#2563EB"}       # override any theme colour
  fonts: {display: Inter, body: Inter, mono: JetBrains Mono}   # Google Fonts by name, or fonts.files for local files
voice: {id: en-US-AndrewNeural, rate: "+4%"}                   # any edge-tts voice; engine: gtts | none
music: ambient                      # ambient | none | path/to/track.mp3 (ducked under the voice)
sfx: 0.5                            # sound effects level 0..1, or off
target: 45                          # seconds; speeds the voice up (to +25%) to fit
aspects: [16x9, 9x16]
captions: words                     # words (karaoke) | line | none

scenes:
  - id: plans
    layout: cards
    title: Pick the reply window
    highlight: 1
    voiceover: Same day is too tight. Next morning is recommended. End of week is a safe backup.
    items:
      - {title: Same day, body: Due 6 pm today, stamp: Too tight, tone: danger}
      - {title: Next morning, body: Due 10 am tomorrow, badge: Recommended, tone: success}
      - {title: End of week, body: "Due Friday, 5 pm", badge: Safe, tone: accent}
```

**Reveals follow the voice:** cards, steps, timeline items, bullets and end-card checks appear the moment the voiceover says them. Name them in the voiceover, in order. Items that share a word key on what sets them apart ("Plan B", "too tight", "recommended"), and spelled-out numbers match digits ("seventy three" reveals "73 hours").

**YAML tip:** quote any value that contains a comma or `: ` (`voiceover: "It reads: then it warns."`). A YAML error names the line, and unknown fields are reported, so a stray comma cannot silently drop text.

| layout | for |
|---|---|
| `kinetic` | big type, word by word: hooks, a one-line claim |
| `hero` | opening card with up to 3 stat tiles, optional product image |
| `cards` | 2–4 options side by side; one highlighted, one stamped |
| `steps` | how it works, 2–5 steps |
| `timeline` | dated milestones: schedules, backward plans, roadmaps |
| `split` | before / after, option A vs B |
| `bullets` | a short checklist, optional segmented meter |
| `stat` | one real number, optional from → to count |
| `quote` | a real quote with attribution |
| `screenshot` | a real screenshot with zoom boxes and callouts; tall full-page captures scroll |
| `chat` | messages or notifications arriving on a phone |
| `code` | a terminal typing real commands |
| `outro` | logo lockup, claim, checks, call to action |

Tones: `default` · `success` · `warning` · `danger` · `accent` · `highlight`.

## How it renders

1. **Narration:** edge-tts per scene with word timings (gTTS fallback with estimated timings), cached by text.
2. **Timeline:** scene length = speech + lead-in + breath, re-synthesised faster if it misses `target`. Reveals and karaoke captions are placed on the spoken words; captions break into balanced phrases.
3. **Mix:** ambient pad or your track, side-chain ducked under the voice, plus procedural sound effects on cuts, reveals and numbers, normalised to −14 LUFS.
4. **Frames:** headless Chromium loads one self-contained HTML player and seeks `window.__setTime(...)` frame by frame, so every render is identical. Text auto-fits per scene. Several browsers render chunks in parallel into ffmpeg; the chunks are joined without re-encoding.

## Examples

```bash
ad-maker examples
ad-maker preview examples/layout-tour.yaml      # every layout once, on a fictional brand
```

- `examples/layout-tour.yaml`: all 13 layouts, 16:9 / 9:16 / 1:1.
- `examples/saas-feature.yaml`, `examples/product-launch.yaml`: short generic spots.
- `examples/portwhizz-smart-planner/`: a real logistics product, every number taken from its codebase and tests.

## Development

```bash
pip install -e ".[dev]"
pytest                    # no network; the Claude path is tested against a fake client
pytest -m render          # only the tests that drive Chromium + ffmpeg (skipped when missing)
```

## Roadmap

- HyperFrames export for timeline editing in a studio
- More layouts: chart, map route, before/after slider
- Voice and music libraries per brand
- `capture --flow`: record a short click-through as a video clip for the screenshot layout

MIT. Use it for any project.
