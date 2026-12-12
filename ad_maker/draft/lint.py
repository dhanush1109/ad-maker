"""Check an ad script (or a config) against the project's facts and the house rules.

Errors: things that are wrong (a number no fact contains, an unknown fact id, a config
the renderer rejects). Warnings: things that make the ad weaker (hype words, long titles,
reading speed off target, voice repeating the screen). `ad-maker lint` prints them;
`ad-maker draft` feeds them back to the writer once.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import ConfigError, config_from_dict
from ..scan.project import FactPack
from ..timing import match_units, significant
from .prompt import BANNED, BANNED_OPENERS, WORDS_PER_SECOND

SLOW_WORDS_PER_SECOND = 2.0   # slower neural voices (measured: en-IN-PrabhatNeural at +3%)
SCENE_OVERHEAD = 0.9          # lead-in + breath per scene, seconds
FIT_SPEEDUP = 1.2             # how much `make --target` can speed the voice up

NUM = re.compile(r"(?<![\w.])[₹$€£]?\s?[-−+]?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|[kKmMbB]\b|h\b|hrs?\b|hours?\b|min\b|mins\b|minutes?\b|km\b|kms\b|days?\b|x\b))?")
WORD_NUMBERS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
                "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
                "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


@dataclass
class Finding:
    level: str      # error | warning
    rule: str
    scene: str
    message: str

    def __str__(self) -> str:
        return f"{self.level:7} {self.rule:18} {self.scene or '-':16} {self.message}"


def _scene_text(sc: dict) -> list[tuple[str, str]]:
    """[(field, text)] of everything shown on screen."""
    out: list[tuple[str, str]] = []
    for k in ("eyebrow", "title", "subtitle", "footer_note", "image"):
        if sc.get(k):
            out.append((k, str(sc[k])))
    for i, ln in enumerate(sc.get("lines") or []):
        out.append((f"lines[{i}]", str(ln)))
    for i, b in enumerate(sc.get("bullets") or []):
        out.append((f"bullets[{i}]", str(b)))
    for i, it in enumerate(sc.get("items") or []):
        it = it if isinstance(it, dict) else {"title": str(it)}
        for k in ("title", "body", "badge", "stamp", "value"):
            if it.get(k):
                out.append((f"items[{i}].{k}", str(it[k])))
    for side in ("left", "right"):
        p = sc.get(side) or {}
        for k in ("badge", "title", "body"):
            if p.get(k):
                out.append((f"{side}.{k}", str(p[k])))
        for i, b in enumerate(p.get("bullets") or []):
            out.append((f"{side}.bullets[{i}]", str(b)))
    for i, m in enumerate(sc.get("meter") or []):
        if m.get("label"):
            out.append((f"meter[{i}].label", str(m["label"])))
    for k, v in (sc.get("stat") or {}).items():
        if v not in ("", None):
            out.append((f"stat.{k}", str(v)))
    for k, v in (sc.get("quote") or {}).items():
        if v:
            out.append((f"quote.{k}", str(v)))
    for i, m in enumerate(sc.get("messages") or []):
        for k in ("from", "text", "time"):
            if m.get(k):
                out.append((f"messages[{i}].{k}", str(m[k])))
    for i, c in enumerate(sc.get("callouts") or []):
        if c.get("text"):
            out.append((f"callouts[{i}]", str(c["text"])))
    cta = sc.get("cta") or {}
    for k in ("label",):
        if cta.get(k):
            out.append((f"cta.{k}", str(cta[k])))
    return out


def _norm_num(s: str) -> str:
    s = s.replace("−", "-").replace(",", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return ""
    v = m.group(0).lstrip("+")
    if "." in v:
        v = v.rstrip("0").rstrip(".")
    return v.lstrip("-") or "0"


def numbers_in(text: str) -> list[tuple[str, str]]:
    """[(as written, normalised digits)] for each number in the text; times / dates split into parts."""
    out = []
    for m in NUM.finditer(text):
        raw = m.group(0).strip()
        n = _norm_num(raw)
        if n:
            out.append((raw, n))
    return out


def corpus_numbers(text: str) -> set[str]:
    nums: set[str] = set()
    for _, n in numbers_in(text):
        nums.add(n)
        if "." in n:
            f = float(n)
            nums.update({str(round(f)), str(int(f))})
    # numbers spelled out in prose ("thirty six hours")
    for w in re.findall(r"[a-z]+", text.lower()):
        if w in WORD_NUMBERS:
            nums.add(str(WORD_NUMBERS[w]))
    return nums


def _is_trivial(n: str, raw: str) -> bool:
    try:
        v = float(n)
    except ValueError:
        return True
    has_unit = bool(re.search(r"[%₹$€£]|\d\s?(h|hrs?|hours?|min|mins|minutes?|km|kms|days?|x|k|m|b)\b", raw, re.I))
    return v <= 10 and not has_unit


def lint_script(script: dict, pack: FactPack | None = None, target_seconds: float | None = None,
                is_config: bool = False) -> list[Finding]:
    """Findings for a draft script (or, with is_config, an ad.yaml dict)."""
    F: list[Finding] = []
    scenes = list(script.get("scenes") or [])
    if not scenes:
        return [Finding("error", "structure", "", "the script has no scenes")]

    # 1. does the renderer accept it?
    if not is_config:
        from .schema import script_to_config
        cfg = script_to_config(script)
    else:
        cfg = script
    try:
        config_from_dict(cfg, check_assets=False)
    except ConfigError as e:
        F.append(Finding("error", "config", "", str(e)))

    ids = pack.ids() if pack else set()
    corpus = pack.corpus() if pack else ""
    if pack:
        corpus += "\n" + "\n".join(str(v) for v in (script.get("brief") or {}).values() if isinstance(v, (str, int, float)))
    cnums = corpus_numbers(corpus) if pack else set()
    corpus_low = corpus.lower()

    total_words = 0
    layouts = [str(sc.get("layout", "")) for sc in scenes]
    for i, sc in enumerate(scenes):
        sid = str(sc.get("id") or f"scene {i + 1}")
        layout = str(sc.get("layout", ""))
        vo = str(sc.get("voiceover") or "")
        words = len(vo.split())
        total_words += words
        shown = _scene_text(sc)

        # sources
        srcs = [str(s) for s in (sc.get("sources") or [])]
        if pack:
            unknown = [s for s in srcs if s not in ids]
            if unknown:
                F.append(Finding("error", "unknown-source", sid, f"cites fact ids that do not exist: {', '.join(unknown)}"))
            if not srcs and layout not in {"kinetic", "outro"}:
                F.append(Finding("warning", "no-sources", sid, "cites no facts; say which facts this scene rests on"))

        # numbers on screen and in the voice must exist in the facts
        if pack:
            for field, text in shown + [("voiceover", vo)]:
                if field == "image":
                    continue
                for raw, n in numbers_in(text):
                    if _is_trivial(n, raw) or n in cnums:
                        continue
                    F.append(Finding("error", "unsourced-number", sid, f"{field}: '{raw}' is not in any fact; source it, mark it as an example, or remove it"))

        # hype words / openers
        for field, text in shown + [("voiceover", vo)]:
            low = text.lower()
            for w in BANNED:
                if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low) and w not in corpus_low:
                    F.append(Finding("warning", "hype-word", sid, f"{field}: '{w}' reads as ad filler; say the specific thing"))
            if "!" in text:
                F.append(Finding("warning", "exclamation", sid, f"{field}: drop the exclamation mark"))
        if i == 0:
            first = (vo or " ".join(t for _, t in shown)).lower().lstrip()
            for o in BANNED_OPENERS:
                if first.startswith(o):
                    F.append(Finding("warning", "weak-opener", sid, f"opens with '{o.strip()}'; open on the concrete moment instead"))

        # lengths
        title = str(sc.get("title") or "")
        if len(title.split()) > 9:
            F.append(Finding("warning", "long-title", sid, f"title has {len(title.split())} words; keep it to 7 or fewer"))
        for j, it in enumerate(sc.get("items") or []):
            if isinstance(it, dict) and len(str(it.get("body") or "").split()) > 16:
                F.append(Finding("warning", "long-text", sid, f"items[{j}].body has {len(str(it['body']).split())} words; keep it to 12 or fewer"))
        for j, b in enumerate(sc.get("bullets") or []):
            if len(str(b).split()) > 9:
                F.append(Finding("warning", "long-text", sid, f"bullets[{j}] has {len(str(b).split())} words; keep it to 6 or fewer"))
        if words == 0 and not sc.get("duration"):
            F.append(Finding("warning", "no-voiceover", sid, "has no voiceover; it will hold for a fixed few seconds"))
        if words > 40:
            F.append(Finding("warning", "long-voiceover", sid, f"{words} spoken words; split the scene or cut to about 30"))

        # voice repeating the screen word for word
        if title and vo and len(title.split()) >= 4 and title.lower().strip(" .") in vo.lower():
            F.append(Finding("warning", "voice-repeats", sid, "the voiceover reads the title word for word; let the voice add something"))

        # reveal sync: items should be named in the voice
        units = []
        if layout in {"cards", "steps", "timeline"}:  # same text the renderer matches on
            units = [" ".join(str(it.get(k) or "") for k in ("title", "value", "badge", "body"))
                     for it in (sc.get("items") or []) if isinstance(it, dict)]
        elif layout in {"bullets", "outro"}:
            units = [str(b) for b in (sc.get("bullets") or [])]
        if units and vo:
            hits = match_units(units, vo.split())
            if len(units) > 1 and not any(h is not None for h in hits):
                F.append(Finding("warning", "reveal-sync", sid, "none of the items is spoken, so they reveal on a timer; name them in the voiceover"))

        # accent word
        aw = str(sc.get("accent_word") or "")
        if aw and aw.lower() not in (title + " " + " ".join(map(str, sc.get("lines") or [])) + " " + str((sc.get("stat") or {}).get("label", "")) + " " + str((sc.get("quote") or {}).get("text", ""))).lower():
            F.append(Finding("warning", "accent-word", sid, f"accent_word '{aw}' is not in the title or lines"))

        # layout-specific honesty checks
        if layout == "screenshot" and pack and sc.get("image") and str(sc["image"]) not in pack.screenshots and not is_config:
            F.append(Finding("error", "unknown-image", sid, f"image '{sc['image']}' is not one of the scanned screenshots"))
        if layout == "quote" and pack:
            q = str((sc.get("quote") or {}).get("text") or "")
            if q and q.lower()[:40] not in corpus_low:
                F.append(Finding("error", "invented-quote", sid, "the quote text is not in the facts; use a real quote or another layout"))
        if sc.get("meter"):
            tot = sum(float(m.get("value") or 0) for m in sc.get("meter") or [])
            if tot and abs(tot - 100) > 1:
                F.append(Finding("warning", "meter-total", sid, f"meter values add to {tot:g}, not 100"))

    # whole-script checks
    for i in range(1, len(layouts)):
        if layouts[i] == layouts[i - 1] and layouts[i] not in {"screenshot"}:
            F.append(Finding("warning", "repeat-layout", str(scenes[i].get("id") or i + 1), f"same layout as the scene before ({layouts[i]})"))
    if layouts[-1] != "outro":
        F.append(Finding("warning", "no-outro", "", "the last scene is not an outro end card"))
    else:
        cta = scenes[-1].get("cta") or {}
        if not (cta.get("label") or cta.get("url")):
            brand = script.get("brand") or {}
            if not brand.get("url"):
                F.append(Finding("warning", "no-cta", str(scenes[-1].get("id") or ""), "the end card has no call to action or url"))
    if target_seconds:
        est = total_words / WORDS_PER_SECOND + SCENE_OVERHEAD * len(scenes)
        # `make --target` speeds the voice up by at most ~1.2x; judge with a slow voice so the warning is not optimistic
        slow = total_words / SLOW_WORDS_PER_SECOND
        fastest = slow / FIT_SPEEDUP + SCENE_OVERHEAD * len(scenes)
        if fastest > target_seconds * 1.03:
            cut = int((fastest - target_seconds) * SLOW_WORDS_PER_SECOND * FIT_SPEEDUP) + 1
            F.append(Finding("warning", "too-long", "",
                             f"about {est:.0f}-{slow + SCENE_OVERHEAD * len(scenes):.0f}s of video for a {target_seconds:.0f}s target "
                             f"({total_words} words); even with the voice sped up it runs ~{fastest:.0f}s: cut about {cut} words"))
        elif est < target_seconds * 0.7:
            F.append(Finding("warning", "too-short", "", f"about {est:.0f}s of video for a {target_seconds:.0f}s target ({total_words} words)"))
    return F


def has_errors(findings: list[Finding]) -> bool:
    return any(f.level == "error" for f in findings)


def summarize(findings: list[Finding]) -> str:
    e = sum(f.level == "error" for f in findings)
    w = sum(f.level == "warning" for f in findings)
    return f"{e} error(s), {w} warning(s)"


__all__ = ["Finding", "lint_script", "has_errors", "summarize", "numbers_in", "corpus_numbers"]
