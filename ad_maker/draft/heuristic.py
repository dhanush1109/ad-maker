"""Offline draft: a rule-based script from the fact pack, no API needed.

It is a starting point with the right structure and real, cited text pulled from the
project (tagline, feature bullets, UI labels, commands, screenshots); the copy wants a
human pass. `ad-maker draft` uses it with --offline or when no Claude credentials exist.
"""
from __future__ import annotations

import re

from ..scan.project import Fact, FactPack
from ..timing import significant
from .prompt import BANNED, Brief
from .schema import slug

_EMPTY_PANE = {"badge": "", "title": "", "body": "", "tone": "default", "bullets": []}


def _blank_scene(sid: str, purpose: str, layout: str) -> dict:
    return {"id": sid, "purpose": purpose, "layout": layout, "eyebrow": "", "title": "", "subtitle": "", "accent_word": "",
            "voiceover": "", "items": [], "highlight": -1, "left": dict(_EMPTY_PANE), "right": dict(_EMPTY_PANE),
            "bullets": [], "lines": [], "meter": [], "stat": {"value": "", "from": "", "label": "", "context": ""},
            "quote": {"text": "", "author": "", "role": ""}, "messages": [], "image": "", "focus": [], "callouts": [],
            "cta": {"label": "", "url": ""}, "footer_note": "", "sources": []}


def _short(text: str, words: int) -> str:
    """First clause of `text`, at most `words` words, without trailing punctuation."""
    t = re.sub(r"^[^:]{1,40}:\s+", "", text.strip())          # drop "Heading: " prefixes
    t = re.split(r"(?<=[.;!?])\s|\s[—–]\s|\s\(", t)[0]
    w = t.split()
    out = " ".join(w[:words])
    return out.rstrip(" .,;:—–-")


def _sentence(text: str) -> str:
    t = text.strip().rstrip(" .;:")
    return (t[:1].upper() + t[1:] + ".") if t else ""


def _clean_ok(text: str) -> bool:
    low = text.lower()
    return not any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low) for w in BANNED) and "http" not in low


GOOD_HEAD = re.compile(r"(feature|what|why|highlight|capabilit|how it works|benefit|overview|smart|key)", re.I)
BAD_HEAD = re.compile(r"(install|setup|set up|require|dependenc|deps|license|contribut|develop|test|build|faq|troubleshoot|"
                      r"config|usage|command|roadmap|changelog|credit|support|deploy|env|migration|known issue|todo|quick ?start|"
                      r"getting started|pipeline|architecture|internals|cheat ?sheet|cli|api reference|reference|example)", re.I)


def _features(pack: FactPack, topic: list[str], n: int) -> list[Fact]:
    """Short, feature-like lines: README/doc bullets under feature-ish headings first, then UI labels, topic-ranked."""
    cands = []
    for f in pack.facts:
        if f.kind not in {"readme", "doc", "ui", "changelog"}:
            continue
        head = f.source.split("#", 1)[1] if "#" in f.source else ""
        if f.kind != "ui" and (BAD_HEAD.search(head) or " · " in f.text):
            continue
        core = re.sub(r"^[^:]{1,40}:\s+", "", f.text)
        wc = len(core.split())
        if f.kind != "ui" and (not core[:1].isupper() or core.count(":") > 0 or '"' in core):
            continue
        if not 2 <= wc <= 16 or not _clean_ok(core) or core.endswith("?") or re.search(r"[`$/\\{}<>]|\.\w{2,4}\b", core):
            continue
        rel = sum(1 for t in significant(core) if t in topic) if topic else 0
        kind_w = {"readme": 3, "ui": 2, "doc": 1, "changelog": 1}[f.kind]
        head_w = 2 if GOOD_HEAD.search(head) else 0
        cands.append((rel * 3 + kind_w + head_w + min(f.score, 20) / 10 - abs(wc - 6) * 0.1, f))
    cands.sort(key=lambda x: -x[0])
    out, seen = [], set()
    for _, f in cands:
        key = _short(f.text, 4).lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
        if len(out) >= n:
            break
    return out


def heuristic_draft(pack: FactPack, brief: Brief) -> dict:
    topic = significant(brief.topic)
    name = pack.name or "This project"
    tagline = pack.tagline or ""
    desc = pack.description or ""
    ident = [f for f in pack.facts if f.kind == "identity"]
    ident_ids = [f.id for f in ident[:2]]
    scenes: list[dict] = []

    # 1 hook: the tagline (or the description's first clause), as big type
    hook = _blank_scene("hook", "hook", "kinetic")
    line_src = tagline or _short(desc, 10) or name
    words = line_src.split()
    if len(words) > 5:
        cut = (len(words) + 1) // 2
        hook["lines"] = [" ".join(words[:cut]), " ".join(words[cut:])]
    else:
        hook["lines"] = [line_src]
    hook["accent_word"] = max((w.strip(".,") for w in words), key=len) if words else ""
    hook["voiceover"] = _sentence(line_src)
    hook["sources"] = ident_ids
    scenes.append(hook)

    # 2 reveal: what it is (never the same words as the hook)
    feats = _features(pack, topic, 6)
    hero = _blank_scene("product", "reveal", "hero")
    hero["eyebrow"] = name
    hero["title"] = _short(brief.topic.title(), 7) if brief.topic else name
    rest = desc if desc and _short(desc, 10) != line_src else (feats[0].text if feats else "")
    hero["subtitle"] = _short(rest, 18) if rest else ""
    said = _short(rest, 22)
    hero["voiceover"] = _sentence(said if said.lower().startswith(name.lower()) else (f"{name}: {said}" if said else name))
    hero["sources"] = ident_ids + ([feats[0].id] if rest and feats and rest == feats[0].text else [])
    scenes.append(hero)

    # 3 proof: three features as steps, the next ones as a checklist
    if len(feats) >= 3:
        st = _blank_scene("how", "proof", "steps")
        st["title"] = f"How {name} handles it" if brief.topic else f"What {name} does"
        st["items"] = [{"title": _short(f.text, 4), "body": _short(f.text, 12) if len(_short(f.text, 12).split()) > 4 else "",
                        "badge": "", "tone": "default", "stamp": "", "value": ""} for f in feats[:3]]
        st["voiceover"] = " ".join(_sentence(_short(f.text, 12)) for f in feats[:3])
        st["sources"] = [f.id for f in feats[:3]]
        scenes.append(st)
    extra = feats[3:6] if len(feats) >= 5 else []
    if extra:
        bl = _blank_scene("checks", "payoff", "bullets")
        bl["title"] = "Also in the box"
        bl["bullets"] = [_short(f.text, 6) for f in extra]
        bl["voiceover"] = "Plus " + ", ".join(_short(f.text, 6).lower() for f in extra[:-1]) + f", and {_short(extra[-1].text, 6).lower()}."
        bl["sources"] = [f.id for f in extra]
        scenes.append(bl)

    # 4 screenshot, when the repo has one
    if pack.screenshots:
        sh = _blank_scene("screen", "proof", "screenshot")
        sh["image"] = pack.screenshots[0]
        sh["title"] = f"{name}, as it runs"
        sh["voiceover"] = f"This is {name} itself, as it runs today."
        sh["sources"] = ident_ids
        scenes.append(sh)

    # 5 commands, when the README has them
    cmds = [f for f in pack.facts if f.kind == "command" and len(f.text) < 70][:3]
    if cmds:
        cd = _blank_scene("setup", "proof", "code")
        cd["title"] = "Get started"
        cd["subtitle"] = "terminal"
        cd["lines"] = [f"$ {c.text}" for c in cmds]
        cd["voiceover"] = f"Getting started takes {len(cmds)} command{'s' if len(cmds) > 1 else ''}."
        cd["sources"] = [c.id for c in cmds]
        scenes.append(cd)

    # 6 end card: the name, three checks named in the voice, the call to action
    end = _blank_scene("end", "end", "outro")
    checks = [_short(f.text, 3) for f in feats[:3]]
    end["title"] = _short(brief.topic.title(), 7) if brief.topic else (_short(tagline, 7) if tagline and tagline != line_src else name)
    end["bullets"] = checks
    end["cta"] = {"label": brief.cta_label or "Learn more", "url": brief.cta_url or pack.url}
    if checks:
        end["voiceover"] = f"{name}. " + ", ".join(c.lower() for c in checks[:-1]) + (f", and {checks[-1].lower()}." if len(checks) > 1 else f"{checks[0].lower()}.")
    else:
        end["voiceover"] = _sentence(name)
    end["sources"] = ident_ids + [f.id for f in feats[:3]]
    scenes.append(end)

    return {
        "name": slug(f"{name} {brief.topic}".strip()),
        "one_thing": _sentence(_short(tagline or desc or name, 20)),
        "viewer": brief.audience or "",
        "brand": {"name": name, "product": brief.topic.title() if brief.topic else "", "url": brief.cta_url or pack.url,
                  "tagline": tagline, "pill": ""},
        "scenes": scenes,
        "notes": ["Offline draft assembled by rules from the scanned facts: keep the structure, rewrite the voiceover in your own words.",
                  "For a written draft that tells a story, run `ad-maker draft` without --offline (uses Claude)."],
    }
