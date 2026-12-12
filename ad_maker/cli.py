"""ad-maker command line.

  scan     PROJECT            what the scanner finds: facts, brand, logo, screenshots
  draft    PROJECT --topic …  write ad.yaml from the project's own facts (Claude, or --offline rules)
  lint     ad.yaml            check copy against the facts and the house rules
  validate ad.yaml            check the config renders
  preview  ad.yaml            still frames + contact sheets, fast, no audio
  make     ad.yaml            narration, music, MP4s
  init     DIR                a commented starter ad.yaml
  examples | layouts | themes
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import shutil
import sys
from pathlib import Path

import yaml

from . import __version__, themes
from .config import ASPECTS, LAYOUTS, ConfigError, load_config

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


# ---------------------------------------------------------------- yaml output

def _repr_list(dumper: yaml.SafeDumper, data: list):
    flat = all(isinstance(x, (str, int, float)) for x in data)
    short = flat and sum(len(str(x)) + 2 for x in data) < 90
    return dumper.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=bool(short))


def _repr_dict(dumper: yaml.SafeDumper, data: dict):
    flat = all(isinstance(v, (str, int, float)) for v in data.values())
    short = flat and sum(len(str(k)) + len(str(v)) + 4 for k, v in data.items()) < 96 and len(data) <= 6
    return dumper.represent_mapping("tag:yaml.org,2002:map", data, flow_style=bool(short) and dumper._depth > 1)  # type: ignore[attr-defined]


def _repr_str(dumper: yaml.SafeDumper, data: str):
    if len(data) > 90 and "\n" not in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=">")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


class _DepthDumper(yaml.SafeDumper):
    _depth = 0

    def represent_mapping(self, tag, mapping, flow_style=None):  # type: ignore[override]
        self._depth += 1
        try:
            return super().represent_mapping(tag, mapping, flow_style)
        finally:
            self._depth -= 1


_DepthDumper.add_representer(list, _repr_list)
_DepthDumper.add_representer(dict, _repr_dict)
_DepthDumper.add_representer(str, _repr_str)


def dump_yaml(data: dict) -> str:
    return yaml.dump(data, Dumper=_DepthDumper, sort_keys=False, allow_unicode=True, width=110)


# ---------------------------------------------------------------- scan

def cmd_scan(args: argparse.Namespace) -> int:
    from .scan import scan_project
    pack = scan_project(args.project, topic=args.topic or "", budget_chars=args.budget, with_git=not args.no_git)
    print(f"{pack.name}" + (f" — {pack.tagline}" if pack.tagline else ""))
    if pack.description:
        print(f"  {pack.description[:160]}")
    st = pack.stats
    print(f"\n{st['files_seen']} files read · {st['facts_found']} facts found · {st['facts_kept']} kept for the writer"
          f" ({st['chars']} chars)" + (f" · topic: {pack.topic}" if pack.topic else ""))
    if st.get("code_files_used"):
        print("source files used:")
        for f in st["code_files_used"][:10]:
            print(f"  {f}")
    b = pack.brand
    if b:
        print("\nbrand:")
        if b.get("colors"):
            print("  colors  " + "  ".join(f"{k} {v}" for k, v in b["colors"].items()))
        if b.get("fonts"):
            print("  fonts   " + ", ".join(f"{k} {v}" for k, v in b["fonts"].items()))
        if b.get("theme"):
            print(f"  theme   {b['theme']}")
    print("\nlogo:        " + (pack.logos[0] if pack.logos else "(none found)"))
    print("screenshots: " + (", ".join(pack.screenshots[:4]) if pack.screenshots else "(none found)"))
    kinds: dict[str, list] = {}
    for f in pack.facts:
        kinds.setdefault(f.kind, []).append(f)
    print("\ntop facts:")
    for kind in ("identity", "readme", "ui", "constant", "docstring", "doc", "command", "changelog", "commit"):
        for f in sorted(kinds.get(kind, []), key=lambda x: -x.score)[: args.show]:
            print(f"  {f.id} {kind:9} {f.text[:96]}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(pack.to_json(), encoding="utf-8")
        print(f"\n[ok] fact pack -> {out}")
    return 0


# ---------------------------------------------------------------- draft

def _copy_asset(src: Path, assets: Path, name: str | None = None) -> str:
    assets.mkdir(parents=True, exist_ok=True)
    target = assets / (name or src.name)
    shutil.copy2(src, target)
    return f"assets/{target.name}"


def cmd_draft(args: argparse.Namespace) -> int:
    from .draft import Brief, add_brief_facts, has_errors, heuristic_draft, lint_script, script_to_config, slug, summarize
    from .draft.prompt import SYSTEM_PROMPT, user_prompt
    from .scan import FactPack, scan_project

    if args.facts:
        pack = FactPack.from_json(Path(args.facts).read_text(encoding="utf-8"))
        print(f"[facts] {args.facts}: {len(pack.facts)} facts")
    else:
        pack = scan_project(args.project, topic=args.topic or "", budget_chars=args.budget)
        print(f"[scan] {pack.name}: {pack.stats['facts_kept']} facts kept of {pack.stats['facts_found']} "
              f"from {pack.stats['files_seen']} files")
    if args.topic:
        pack.topic = args.topic
    brief = Brief(topic=args.topic or "", audience=args.audience or "", goal=args.goal or "", length=args.length,
                  cta_label=args.cta or "", cta_url=args.url or "", instructions=args.instructions or "", facts=args.fact or [])
    add_brief_facts(pack, brief)

    if args.print_prompt:
        print("=" * 30 + " SYSTEM " + "=" * 30)
        print(SYSTEM_PROMPT)
        print("=" * 30 + " USER " + "=" * 32)
        print(user_prompt(pack, brief, screenshots_attached=args.with_images and bool(pack.screenshots)))
        return 0

    writer = "offline rules"
    findings = None
    notes: list[str] = []
    if args.offline:
        script = heuristic_draft(pack, brief)
    else:
        from .draft.llm import DraftError, draft_with_claude
        try:
            print(f"[draft] writing with {args.model} (effort {args.effort}"
                  f"{', refusal fallbacks on' if not args.no_fallbacks else ''}"
                  f"{', screenshots attached' if args.with_images and pack.screenshots else ''}) …", flush=True)
            res = draft_with_claude(pack, brief, model=args.model, effort=args.effort, fallbacks=not args.no_fallbacks,
                                    with_images=args.with_images, revise=args.revise, max_tokens=args.max_tokens,
                                    log=lambda m: print(m, flush=True))
            script, findings = res.script, res.findings
            writer = f"{res.model}, {res.turns} turn{'s' if res.turns > 1 else ''}" + (" (fallback model used)" if res.fallback_used else "")
            u = res.usage
            if u:
                print(f"[draft] tokens: {u.get('input_tokens', 0)} in, {u.get('output_tokens', 0)} out, "
                      f"{u.get('cache_read_input_tokens', 0)} read from cache")
        except DraftError as e:
            msg = str(e)
            if any(k in msg for k in ("credentials", "anthropic package")):
                print(f"[draft] {msg}\n[draft] writing an offline draft instead (rules, not a writer).", file=sys.stderr)
                script = heuristic_draft(pack, brief)
                notes.append("Claude was not available, so this is the offline rules draft.")
            else:
                print(f"[draft] {msg}", file=sys.stderr)
                return 2

    if findings is None:
        findings = lint_script(script, pack, target_seconds=brief.length)  # before asset paths are rewritten

    # assets: logo and any screenshot the script uses, copied next to the config
    out_dir = Path(args.out or Path("ads") / slug(f"{pack.name} {args.topic or ''}"))
    if out_dir.exists() and (out_dir / "ad.yaml").exists() and not args.force:
        print(f"{out_dir / 'ad.yaml'} exists (use --force to overwrite, or --out elsewhere)", file=sys.stderr)
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)
    assets = out_dir / "assets"
    root = Path(pack.root)
    logo_rel = ""
    if pack.logos and not args.no_logo:
        src = root / pack.logos[0]
        if src.exists():
            logo_rel = _copy_asset(src, assets, "logo" + src.suffix.lower())
    for sc in script.get("scenes", []):
        img = sc.get("image") or ""
        if img and (root / img).exists():
            sc["image"] = _copy_asset(root / img, assets)
        elif img:
            sc["image"] = ""
            if sc.get("layout") == "screenshot":
                sc["layout"] = "hero"
                notes.append(f"scene '{sc.get('id')}': screenshot '{img}' not found, shown as a hero card instead")

    facts_file = "facts.json"
    (out_dir / facts_file).write_text(pack.to_json(), encoding="utf-8")
    (out_dir / "script.json").write_text(json.dumps(script, indent=2, ensure_ascii=False), encoding="utf-8")
    aspects = args.aspects or ["16x9", "9x16"]
    cfg = script_to_config(script, brand_extra=pack.brand, aspects=aspects, theme=args.theme, logo=logo_rel,
                           voice={"id": args.voice, "rate": args.rate}, brief=brief.as_dict(), facts_file=facts_file,
                           target=brief.length)

    head = [f"# Drafted by ad-maker {__version__} on {_dt.date.today().isoformat()} from {pack.name}"
            + (f" · topic: {brief.topic}" if brief.topic else ""),
            f"# Writer: {writer}. Checker: {summarize(findings)} (re-run `ad-maker lint` after editing).",
            "# Each scene's `sources` lists the fact ids (facts.json) its words rest on: keep them honest when you edit."]
    if script.get("one_thing"):
        head.append(f"# The one thing: {script['one_thing']}")
    all_notes = list(script.get("notes") or []) + notes
    if all_notes:
        head.append("# Review notes:")
        head += [f"#   - {n}" for n in all_notes]
    text = "\n".join(head) + "\n\n" + dump_yaml(cfg)
    cfg_path = out_dir / "ad.yaml"
    cfg_path.write_text(text, encoding="utf-8")

    print(f"\n[ok] {cfg_path}  ({len(cfg['scenes'])} scenes, writer: {writer})")
    for sc in cfg["scenes"]:
        line = sc.get("title") or " / ".join(sc.get("lines") or []) or sc.get("eyebrow") or ""
        print(f"  {sc['layout']:10} {sc['id']:16} {line[:70]}")
    _print_findings(findings)
    if all_notes:
        print("\nnotes:")
        for n in all_notes:
            print(f"  - {n}")
    print(f"\nnext:  ad-maker preview {cfg_path}    then    ad-maker make {cfg_path}")
    return 1 if has_errors(findings) and args.strict else 0


def _print_findings(findings) -> None:
    from .draft import summarize
    print(f"\nchecker: {summarize(findings)}")
    for f in findings:
        print(f"  {f}")


# ---------------------------------------------------------------- lint / validate

def cmd_lint(args: argparse.Namespace) -> int:
    from .draft import has_errors, lint_script
    from .scan import FactPack
    path = Path(args.config)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    pack = None
    facts = args.facts or data.get("facts")
    if facts:
        fp = Path(facts) if Path(facts).is_absolute() or args.facts else path.parent / facts
        if fp.exists():
            pack = FactPack.from_json(fp.read_text(encoding="utf-8"))
        else:
            print(f"[lint] facts file not found: {fp} (number checks skipped)", file=sys.stderr)
    else:
        print("[lint] no facts file: copy and structure checks only (draft from a project to get number checks)")
    length = args.length or data.get("target") or (data.get("brief") or {}).get("length")
    findings = lint_script(data, pack, target_seconds=float(length) if length else None, is_config=True)
    _print_findings(findings)
    return 1 if has_errors(findings) else 0


def cmd_validate(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    print(f"OK  {cfg.name}: {len(cfg.scenes)} scenes · aspects {', '.join(cfg.aspects)} · theme {cfg.brand.theme}")
    for i, s in enumerate(cfg.scenes, 1):
        print(f"  {i:02d} {s.layout:10} {s.id:16} {s.title or ' / '.join(s.lines) or ''}"[:110])
    return 0


# ---------------------------------------------------------------- preview / make

def _work_dir(cfg, args) -> Path:
    work = Path(args.work_dir) if getattr(args, "work_dir", None) else Path.cwd() / ".ad-maker" / cfg.name
    if getattr(args, "clean", False) and work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    return work


def cmd_preview(args: argparse.Namespace) -> int:
    from .audio import generate_audio, silent_timeline
    from .render import render_stills
    cfg = load_config(args.config)
    if args.aspects:
        cfg.aspects = args.aspects
    if args.target is not None:
        cfg.target = args.target
    work = _work_dir(cfg, args)
    timeline = generate_audio(cfg, work, with_master=False) if args.tts else silent_timeline(cfg)
    print(f"[preview] {len(timeline['scenes'])} scenes, about {timeline['total_duration']:.0f}s"
          + ("" if args.tts else " (timing estimated; --tts for real narration timing)"))
    out = Path(args.out) if args.out else work / "preview"
    res = render_stills(cfg, work, timeline, at=args.at, scenes=args.scenes, out_dir=out)
    bad = 0
    for aspect, rows in res["report"].items():
        for r in rows:
            if r.get("overflow"):
                bad += 1
                print(f"  [overflow] {aspect} scene {r['index']} ({r['id']}): text does not fit — cut words")
            elif float(r.get("fit") or 1) < 0.9:
                print(f"  [tight]    {aspect} scene {r['index']} ({r['id']}): type shrunk to {float(r['fit']):.2f} to fit")
    for s in res["sheets"]:
        print(f"[ok] contact sheet {s}")
    print(f"[ok] {len(res['stills'])} stills in {out}")
    return 1 if bad else 0


def cmd_make(args: argparse.Namespace) -> int:
    from .audio import generate_audio
    from .render import copy_to, desktop_dir, render_ad
    cfg = load_config(args.config)
    if args.aspects:
        cfg.aspects = args.aspects
    if args.speed is not None:
        cfg.speed = args.speed
    if args.target is not None:
        cfg.target = args.target
    if args.no_sfx:
        cfg.sfx = 0.0
    work = _work_dir(cfg, args)
    print(f"[work] {work}")
    timeline = generate_audio(cfg, work)
    out_dir = Path(args.out) if args.out else Path(args.config).resolve().parent / "output"
    outputs = render_ad(cfg, work, timeline, out_dir=out_dir, workers=args.workers)
    if args.desktop:
        copied = copy_to(outputs, desktop_dir())
        print("[ok] copied to " + ", ".join(str(c) for c in copied))
    print(f"done: {len(outputs)} video(s), {timeline['total_duration'] / max(cfg.speed, 0.01):.1f}s each")
    return 0


# ---------------------------------------------------------------- init / lists

INIT_TEMPLATE = """# {brand} — ad config. Every line here is yours to edit.
# Tip: `ad-maker draft <project folder> --topic "<feature>"` writes this file from your project's own facts.
#      `ad-maker layouts` lists every layout; `ad-maker preview ad.yaml` shows stills in seconds.
name: {slug}

brand:
  name: {brand}
  product: Your product or feature
  url: example.com
  tagline: One line that says what it does
  # logo: assets/logo.svg        # svg / png, relative to this file
  theme: light                   # {themes}
  # colors: {{accent: "#2563EB"}}  # override any theme colour
  # fonts: {{display: Inter, body: Inter, mono: JetBrains Mono}}

voice: {{id: en-US-AndrewNeural, rate: "+4%"}}   # any edge-tts voice; engine: gtts | none also work
music: ambient                    # ambient | none | path/to/track.mp3
aspects: [16x9, 9x16]             # also 1x1
captions: words                   # words | line | none

scenes:
  - id: hook
    layout: kinetic
    eyebrow: The moment it hurts
    lines: ["A specific problem,", "in five words."]
    accent_word: specific
    voiceover: Open on the real moment your user feels the problem. Short, concrete, no hype.

  - id: reveal
    layout: hero
    title: What the product does, plainly
    subtitle: One sentence of how.
    accent_word: plainly
    voiceover: Name the feature and say what it does, in the words your product uses on screen.
    items:
      - {{title: A real label, value: A real number, tone: accent}}

  - id: how
    layout: steps
    title: How it works
    voiceover: First it reads, then it decides, then it acts.  # each step appears as it is said
    items:
      - {{title: Reads, body: What it takes in}}
      - {{title: Decides, body: The rule it applies}}
      - {{title: Acts, body: What the user sees, tone: success}}

  - id: end
    layout: outro
    title: The promise, in a few words
    bullets: [First check, Second check, Third check]
    cta: {{label: Try it, url: example.com}}
    voiceover: {brand}. First check, second check, third check.
"""


def cmd_init(args: argparse.Namespace) -> int:
    dest = Path(args.dir)
    dest.mkdir(parents=True, exist_ok=True)
    cfg = dest / "ad.yaml"
    if cfg.exists() and not args.force:
        print(f"Already exists: {cfg} (use --force to overwrite)", file=sys.stderr)
        return 1
    from .draft.schema import slug as _slug
    name = _slug(args.slug or dest.resolve().name)
    brand = args.brand or name.replace("-", " ").title()
    cfg.write_text(INIT_TEMPLATE.format(slug=name, brand=brand, themes=" | ".join(themes.THEMES)), encoding="utf-8")
    print(f"[ok] {cfg}\nnext:  ad-maker preview {cfg}")
    return 0


def cmd_capture(args: argparse.Namespace) -> int:
    from .capture import Target, capture
    targets = [Target("text", t) for t in args.text or []] + [Target("selector", t) for t in args.selector or []]
    out = Path(args.out)
    if out.suffix.lower() not in (".png", ".jpg", ".jpeg"):
        out = out.with_suffix(".png")
    try:
        shot = capture(args.url, out, viewport=args.viewport, scale=args.scale, full_page=args.full_page,
                       targets=targets, crop=args.crop, pad=args.pad, wait_for_text=args.wait_for_text,
                       clicks=args.click, hide=args.hide, dark=args.dark, delay=args.delay,
                       storage_state=args.storage_state, timeout=args.timeout)
    except ValueError as e:
        print(f"capture: {e}", file=sys.stderr)
        return 2
    print(f"[ok] {shot.path}  {shot.width}x{shot.height}")
    for m in shot.missing:
        print(f"[warn] not found: {m}", file=sys.stderr)
    image = args.as_path or (f"assets/{shot.path.name}" if shot.path.parent.name == "assets" else None)
    print("\n# paste into a `layout: screenshot` scene:")
    print(shot.yaml(image))
    return 1 if (targets and not shot.focus and not args.crop) else 0


def cmd_examples(_: argparse.Namespace) -> int:
    print("bundled examples:")
    for p in sorted(EXAMPLES.rglob("*.yaml")):
        print(f"  {p.relative_to(ROOT).as_posix()}")
    return 0


def cmd_layouts(_: argparse.Namespace) -> int:
    from .draft.prompt import LAYOUT_FIELDS
    for k, v in LAYOUTS.items():
        print(f"{k:11} {v}\n{'':11} fields: {LAYOUT_FIELDS[k]}")
    return 0


def cmd_themes(_: argparse.Namespace) -> int:
    for name, t in themes.THEMES.items():
        c = t["colors"]
        print(f"{name:7} {'dark ' if t['dark'] else 'light'}  bg {c['bg']}  text {c['text']}  accent {c['accent']}  "
              f"highlight {c['highlight']}  fonts {t['fonts']['display']} / {t['fonts']['mono']}")
    return 0


# ---------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ad-maker", description="Make ads and explainer videos from a project's own facts.")
    p.add_argument("--version", action="version", version=f"ad-maker {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    aspect_choices = list(ASPECTS)

    sc = sub.add_parser("scan", help="show what the scanner finds in a project")
    sc.add_argument("project")
    sc.add_argument("--topic", help="feature or topic to rank facts by")
    sc.add_argument("--out", help="write the fact pack as JSON")
    sc.add_argument("--show", type=int, default=6, help="facts to print per kind")
    sc.add_argument("--budget", type=int, default=60_000, help="characters of facts to keep")
    sc.add_argument("--no-git", action="store_true", help="skip commit messages")
    sc.set_defaults(func=cmd_scan)

    d = sub.add_parser("draft", help="write ad.yaml from a project's facts")
    d.add_argument("project", nargs="?", default=".", help="project folder (default: current)")
    d.add_argument("--topic", help='what the video is about, e.g. "offline sync" (default: the whole product)')
    d.add_argument("--audience", help='who it speaks to, e.g. "support leads at 50-person SaaS teams"')
    d.add_argument("--goal", help="what the viewer should do or feel after")
    d.add_argument("--length", type=int, default=60, help="target seconds (default 60)")
    d.add_argument("--cta", help="call-to-action label")
    d.add_argument("--url", help="call-to-action url")
    d.add_argument("--fact", action="append", help="a fact you vouch for (repeatable); citable as B01, B02 …")
    d.add_argument("--instructions", help="anything else the writer should know")
    d.add_argument("--out", help="output folder (default ads/<name>-<topic>)")
    d.add_argument("--force", action="store_true", help="overwrite an existing ad.yaml")
    d.add_argument("--facts", help="use a saved fact pack (from `scan --out`) instead of scanning")
    d.add_argument("--budget", type=int, default=60_000, help="characters of facts to send")
    d.add_argument("--offline", action="store_true", help="rule-based draft, no API")
    d.add_argument("--model", default="claude-opus-5-5")
    d.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    d.add_argument("--no-fallbacks", action="store_true", help="do not route a refused request to a fallback model")
    d.add_argument("--with-images", action="store_true", help="attach found screenshots so the writer can place callouts")
    d.add_argument("--revise", type=int, default=1, help="revision turns when the checker finds errors (default 1)")
    d.add_argument("--max-tokens", type=int, default=32000)
    d.add_argument("--print-prompt", action="store_true", help="print exactly what would be sent, then stop")
    d.add_argument("--theme", choices=list(themes.THEMES) + list(themes.ALIASES), help="override the scanned look")
    d.add_argument("--no-logo", action="store_true", help="do not copy the project's logo")
    d.add_argument("--aspects", nargs="+", choices=aspect_choices)
    d.add_argument("--voice", default="en-US-AndrewNeural", help="edge-tts voice id")
    d.add_argument("--rate", default="+4%", help="voice rate, e.g. +4%%")
    d.add_argument("--strict", action="store_true", help="exit 1 when the checker finds errors")
    d.set_defaults(func=cmd_draft)

    li = sub.add_parser("lint", help="check an ad.yaml against its facts and the copy rules")
    li.add_argument("config")
    li.add_argument("--facts", help="fact pack JSON (default: the config's `facts:`)")
    li.add_argument("--length", type=float, help="target seconds")
    li.set_defaults(func=cmd_lint)

    va = sub.add_parser("validate", help="check that a config loads and its assets exist")
    va.add_argument("config")
    va.set_defaults(func=cmd_validate)

    pv = sub.add_parser("preview", help="still frames per scene + contact sheets (fast, no audio)")
    pv.add_argument("config")
    pv.add_argument("--aspects", nargs="+", choices=aspect_choices)
    pv.add_argument("--at", type=float, default=0.85, help="moment in each scene, 0..1 (default 0.85)")
    pv.add_argument("--scenes", nargs="+", type=int, help="scene numbers to shoot (1 = first)")
    pv.add_argument("--tts", action="store_true", help="synthesise narration for exact timing")
    pv.add_argument("--target", type=float, help="with --tts: fit to this many seconds")
    pv.add_argument("--out", help="folder for the stills")
    pv.add_argument("--work-dir")
    pv.set_defaults(func=cmd_preview)

    mk = sub.add_parser("make", help="narration + music + MP4s")
    mk.add_argument("config")
    mk.add_argument("--aspects", nargs="+", choices=aspect_choices)
    mk.add_argument("--speed", type=float, help="playback speed of the export, e.g. 1.1")
    mk.add_argument("--target", type=float, help="target length in seconds: speeds the voice up (to +25%%) to fit")
    mk.add_argument("--workers", type=int, help="parallel browsers per video (default: half the CPUs, max 4)")
    mk.add_argument("--no-sfx", action="store_true", help="no sound effects")
    mk.add_argument("--out", help="output folder (default: output/ next to the config)")
    mk.add_argument("--desktop", action="store_true", help="also copy the MP4s to the Desktop")
    mk.add_argument("--clean", action="store_true", help="wipe the work folder first")
    mk.add_argument("--work-dir")
    mk.set_defaults(func=cmd_make)

    cp = sub.add_parser("capture", help="screenshot a page of a running app, with focus boxes on named elements")
    cp.add_argument("url", help="http(s) URL, file path, or host:port/path")
    cp.add_argument("--out", required=True, help="image path, .png or .jpg (e.g. ads/x/assets/plan.png)")
    cp.add_argument("--viewport", default="1440x900", help="CSS pixels, default 1440x900")
    cp.add_argument("--scale", type=float, default=2.0, help="device pixel ratio (default 2 = crisp at 4K zoom)")
    cp.add_argument("--full-page", action="store_true", help="the whole scrolling page (the layout pans down it)")
    cp.add_argument("--text", action="append", help="focus on the element containing this text (repeatable)")
    cp.add_argument("--selector", action="append", help="focus on this CSS selector (repeatable)")
    cp.add_argument("--crop", action="store_true", help="save only the first --text/--selector element, padded")
    cp.add_argument("--pad", type=int, default=24, help="padding around a cropped or focused element, CSS px")
    cp.add_argument("--wait-for-text", help="wait until this text is visible before shooting")
    cp.add_argument("--click", action="append", help="click this text (or $selector) first, e.g. to open a panel")
    cp.add_argument("--hide", action="append", help="CSS selector to hide (cookie bars, dev badges)")
    cp.add_argument("--dark", action="store_true", help="prefers-color-scheme: dark")
    cp.add_argument("--delay", type=float, default=0.6, help="seconds to settle after load")
    cp.add_argument("--storage-state", help="Playwright storage-state JSON for a signed-in session")
    cp.add_argument("--timeout", type=float, default=30.0, help="seconds")
    cp.add_argument("--as", dest="as_path", help="image path to print in the YAML (default assets/<name>)")
    cp.set_defaults(func=cmd_capture)

    it = sub.add_parser("init", help="write a commented starter ad.yaml")
    it.add_argument("dir")
    it.add_argument("--brand")
    it.add_argument("--slug")
    it.add_argument("--force", action="store_true")
    it.set_defaults(func=cmd_init)

    sub.add_parser("examples", help="list bundled examples").set_defaults(func=cmd_examples)
    sub.add_parser("layouts", help="list layouts and their fields").set_defaults(func=cmd_layouts)
    sub.add_parser("themes", help="list theme presets").set_defaults(func=cmd_themes)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        print(f"not found: {e}", file=sys.stderr)
        return 2
    except RuntimeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
