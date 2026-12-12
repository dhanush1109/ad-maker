"""CLI: ad-maker init | make | validate."""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from . import __version__
from .audio import generate_audio
from .config import load_config
from .render import copy_to_desktop, render_ad

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


INIT_TEMPLATE = """# Ad Maker config — edit for your product
name: {slug}

brand:
  name: "{brand}"
  product: "Product"
  url: "example.com"
  # pill: "Brand · Product"   # optional chrome label
  colors:
    bg: "#0B1220"
    accent: "#38BDF8"
    success: "#10B981"
    warning: "#F59E0B"
    danger: "#EF4444"
    text: "#F8FAFC"
    muted: "#94A3B8"

voice:
  id: en-IN-PrabhatNeural   # any edge-tts voice
  rate: "+4%"
  engine: edge              # edge | gtts

aspects: [16x9, 9x16]
fps: 30
speed: 1.0                  # 1.25 = faster export
lead_in: 0.3
breath: 0.5

scenes:
  - id: hook
    layout: hero
    progress_label: Hook
    title: The problem in one line
    subtitle: Context
    caption: Hook your viewer in under two seconds.
    voiceover: >
      Start with the pain your customer already feels,
      then promise a clearer way forward.
    items:
      - title: Pain point
        body: What is broken today?
        tone: warning
      - title: Promise
        body: What becomes easy?
        tone: success
        badge: Active

  - id: how
    layout: steps
    progress_label: How
    title: How it works
    caption: Three clear steps — no jargon.
    voiceover: >
      Walk through three concrete steps so the viewer can picture using your product.
    items:
      - title: Step one
        body: Connect or import their data.
      - title: Step two
        body: Automate the tedious part.
      - title: Step three
        body: Ship the result with confidence.

  - id: proof
    layout: cards
    progress_label: Proof
    title: Why it wins
    subtitle: Outcomes that matter
    caption: Proof beats features — show outcomes.
    voiceover: >
      Highlight three outcomes your buyer cares about, not a feature laundry list.
    items:
      - title: Faster
        body: Cut cycle time dramatically.
        badge: Speed
        tone: accent
      - title: Safer
        body: Guardrails that prevent costly mistakes.
        badge: Safety
        tone: success
      - title: Clearer
        body: Everyone sees the same plan.
        badge: Alignment
        tone: accent

  - id: compare
    layout: split
    progress_label: Compare
    title: Old way vs new way
    caption: Make the trade-off obvious.
    voiceover: >
      Contrast the old manual scramble with your guided workflow so the upgrade feels obvious.
    left:
      badge: With you
      title: Guided workflow
      body: Synced milestones for every role.
      bullets: ["Clear owners", "Timed reminders", "Audit trail"]
    right:
      badge: Old way
      title: Spreadsheet chaos
      body: Missed handoffs and silent risks.
      bullets: ["No reminders", "Hidden overrides", "Surprise cut-offs"]

  - id: outro
    layout: outro
    progress_label: CTA
    title: "{brand}"
    subtitle: example.com
    caption: One brand line. One URL. Done.
    voiceover: >
      Close on the brand promise and a single place to go next.
    bullets:
      - Clear story
      - Real outcomes
      - Ready to share
"""


def cmd_init(args: argparse.Namespace) -> int:
    dest = Path(args.dir)
    dest.mkdir(parents=True, exist_ok=True)
    cfg = dest / "ad.yaml"
    if cfg.exists() and not args.force:
        print(f"Already exists: {cfg} (use --force to overwrite)", file=sys.stderr)
        return 1
    slug = args.slug or dest.name.replace(" ", "-").lower()
    brand = args.brand or slug.replace("-", " ").title()
    cfg.write_text(INIT_TEMPLATE.format(slug=slug, brand=brand), encoding="utf-8")
    print(f"Created {cfg}")
    print("Edit the YAML, then run:")
    print(f"  python -m ad_maker make {cfg}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    print(f"OK  name={cfg.name} scenes={len(cfg.scenes)} aspects={cfg.aspects}")
    for i, s in enumerate(cfg.scenes, 1):
        print(f"  {i:02d} [{s.layout}] {s.id} — {s.title or '(no title)'}")
    return 0


def cmd_make(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    work = Path(args.work_dir) if args.work_dir else Path.cwd() / ".ad-maker" / cfg.name
    if args.clean and work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    print(f"[work] {work}")

    if args.aspects:
        cfg.aspects = args.aspects
    if args.speed is not None:
        cfg.speed = args.speed

    timeline = generate_audio(cfg, work)
    outputs = render_ad(cfg, work, timeline)
    if args.desktop:
        copy_to_desktop(outputs)
    print("Outputs:")
    for p in outputs:
        print(f"  {p} ({p.stat().st_size/1e6:.2f} MB)")
    return 0


def cmd_examples(_: argparse.Namespace) -> int:
    print("Bundled examples:")
    for p in sorted(EXAMPLES.rglob("*.yaml")):
        print(f"  {p.relative_to(ROOT)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ad-maker",
        description="General-purpose config-driven ad / explainer video maker",
    )
    p.add_argument("--version", action="version", version=f"ad-maker {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    init = sub.add_parser("init", help="Scaffold a new ad.yaml")
    init.add_argument("dir", help="Project folder to create")
    init.add_argument("--brand", default=None)
    init.add_argument("--slug", default=None)
    init.add_argument("--force", action="store_true")
    init.set_defaults(func=cmd_init)

    val = sub.add_parser("validate", help="Validate a config file")
    val.add_argument("config")
    val.set_defaults(func=cmd_validate)

    make = sub.add_parser("make", help="Generate audio + render MP4s from config")
    make.add_argument("config", help="Path to ad.yaml / ad.json")
    make.add_argument("--work-dir", default=None, help="Build directory (default .ad-maker/<name>)")
    make.add_argument("--aspects", nargs="+", choices=["16x9", "9x16"], default=None)
    make.add_argument("--speed", type=float, default=None)
    make.add_argument("--desktop", action="store_true", help="Also copy MP4s to Desktop")
    make.add_argument("--clean", action="store_true", help="Wipe work dir first")
    make.set_defaults(func=cmd_make)

    ex = sub.add_parser("examples", help="List bundled example configs")
    ex.set_defaults(func=cmd_examples)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
