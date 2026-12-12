"""Timeline maths: scene lengths, caption groups, and narration-synced reveals.

Everything here is pure (no I/O) so it can be unit-tested. Times are seconds.

The key idea: a card, step or bullet should appear when the narrator *says* it, not at
an arbitrary fraction of the scene. We match each unit's words against the spoken word
timings (from edge-tts WordBoundary events, or an estimate) and reveal it just before.
"""
from __future__ import annotations

import re
from typing import Any

from .config import AdConfig, Scene

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "are", "was", "were",
    "into", "onto", "over", "under", "then", "than", "when", "what", "which", "will", "can",
    "its", "it's", "our", "their", "they", "them", "have", "has", "had", "not", "but", "all",
    "any", "each", "every", "just", "only", "also", "more", "most", "less", "one", "via",
    "per", "out", "off", "get", "gets", "got", "now", "new", "way", "who", "how", "why",
}
SENTENCE_END = re.compile(r"[.!?;:]$")
REVEAL_LEAD = 0.12          # appear slightly before the word is heard
MIN_SCENE = 2.4             # shortest scene, seconds


def tokens(text: str) -> list[str]:
    """Lower-case alphanumeric tokens; keeps numbers like 36 and 4,618 -> 4618, and splits 36h -> 36 h."""
    text = text.replace(",", "") if re.search(r"\d,\d", text) else text
    text = re.sub(r"(?<=\d)(?=[a-zA-Z])|(?<=[a-zA-Z])(?=\d)", " ", text)
    return [t for t in re.split(r"[^0-9a-zA-ZÀ-ÖØ-öø-ɏऀ-ॿ]+", text.lower()) if t]


_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                     "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}


def spoken_numbers(words: list[str]) -> dict[int, str]:
    """Index of the first word of each spelled-out number -> its digits: "one hundred and nine" -> "109"."""
    out: dict[int, str] = {}
    i = 0
    while i < len(words):
        j, total, cur, seen = i, 0, 0, False
        while j < len(words):
            w = words[j]
            if w in _UNITS:
                cur += _UNITS[w]
            elif w in _TENS:
                cur += _TENS[w]
            elif w == "hundred" and seen:
                cur *= 100
            elif w == "thousand" and seen:
                total, cur = total + cur * 1000, 0
            elif w == "and" and seen and j + 1 < len(words) and (words[j + 1] in _UNITS or words[j + 1] in _TENS):
                pass
            else:
                break
            seen, j = True, j + 1
        if seen:
            out[i] = str(total + cur)
            i = j
        else:
            i += 1
    return out


def significant(text: str) -> list[str]:
    return [t for t in tokens(text) if (t.isdigit() or len(t) >= 3) and t not in STOPWORDS]


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    if a.isdigit() or b.isdigit():
        return False
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 4 and long_.startswith(short)


def estimate_words(text: str, duration: float, start: float = 0.0) -> list[dict[str, Any]]:
    """Spread words over `duration` by character weight (for TTS engines without timings)."""
    words = text.split()
    if not words or duration <= 0:
        return []
    weights = [len(w) + 2.0 + (4.0 if SENTENCE_END.search(w) else 0.0) for w in words]
    total = sum(weights)
    out, t = [], start
    for w, wt in zip(words, weights):
        d = duration * wt / total
        out.append({"w": w, "start": round(t, 3), "end": round(t + d * 0.85, 3)})
        t += d
    return out


GLUE_WORDS = {"a", "an", "the", "of", "to", "for", "and", "or", "at", "in", "on", "with", "from", "by", "is", "its"}


def _split_phrase(ws: list[dict[str, Any]], max_words: int, max_chars: int) -> list[list[dict[str, Any]]]:
    """Fewest lines that fit, then the most even ones: no one-word orphans, breaks after commas preferred."""
    n = len(ws)
    best = [0.0] + [float("inf")] * n
    prev = [0] * (n + 1)
    for j in range(1, n + 1):
        chars = -1
        for i in range(j - 1, -1, -1):
            chars += len(ws[i]["w"]) + 1
            size = j - i
            if size > max_words or (chars > max_chars and size > 1):
                break
            cost = best[i] + 10_000 + chars * chars
            if size == 1 and n > 1:
                cost += 5_000
            if j < n:
                last, nxt = ws[j - 1]["w"].lower(), ws[j]["w"].lower().strip(".,;:!?")
                if last.endswith((",", ";", ":", "—")):
                    cost -= 300
                elif last in GLUE_WORDS:
                    cost += 600                  # never end a line on "a", "the", "of" …
                elif last in _UNITS or last in _TENS or last == "hundred":
                    if nxt in _UNITS or nxt in _TENS or nxt in {"hundred", "thousand", "and"}:
                        cost += 900              # keep "thirty six" together
            if cost < best[j]:
                best[j], prev[j] = cost, i
    out, j = [], n
    while j > 0:
        out.append(ws[prev[j]:j])
        j = prev[j]
    return out[::-1]


def caption_groups(words: list[dict[str, Any]], max_words: int = 5, pause: float = 0.18,
                   max_chars: int = 34) -> list[dict[str, Any]]:
    """Break spoken words into short on-screen groups (one visible at a time).

    Phrases end at a sentence end or a pause; a long phrase is cut into balanced lines.
    """
    phrases: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for w in words:
        if cur and w["start"] - cur[-1]["end"] >= pause:
            phrases.append(cur)
            cur = []
        cur.append(w)
        if SENTENCE_END.search(w["w"]):
            phrases.append(cur)
            cur = []
    if cur:
        phrases.append(cur)
    groups: list[dict[str, Any]] = []
    for ph in phrases:
        for g in _split_phrase(ph, max_words, max_chars):
            groups.append({"text": " ".join(w["w"] for w in g), "start": g[0]["start"], "end": g[-1]["end"],
                           "words": [dict(w) for w in g]})
    # Hold each group until the next starts (no flicker), capped so stale text clears.
    for a, b in zip(groups, groups[1:]):
        a["end"] = round(min(max(a["end"], b["start"] - 0.02), a["end"] + 0.6), 3)
    if groups:
        groups[-1]["end"] = round(groups[-1]["end"] + 0.4, 3)
    return groups


def reveal_units(scene: Scene) -> list[str]:
    """The texts that appear one by one in a layout, in reading order."""
    L = scene.layout
    if L in ("hero", "cards", "steps", "timeline"):
        return [" ".join(filter(None, [i.title, i.value, i.badge, i.body])) for i in scene.items]
    if L in ("bullets", "outro"):
        return list(scene.bullets) or [i.title for i in scene.items]
    if L == "split":
        return [" ".join(str(p.get(k, "")) for k in ("badge", "title", "body"))
                for p in (scene.left, scene.right) if p]
    if L == "chat":
        return [str(m.get("text", "")) for m in scene.messages]
    if L == "code":
        return list(scene.lines)
    if L == "screenshot":
        return [str(c.get("text", "")) for c in scene.callouts]
    if L == "stat":
        return [" ".join(str(scene.stat.get(k, "")) for k in ("value", "label"))]
    if L == "kinetic":
        return (scene.lines or [scene.title])
    return []


def match_units(units: list[str], spoken_words: list[str]) -> list[int | None]:
    """Index of the spoken word that names each unit, in order, or None.

    A unit is matched on the words only it has (so "Sailing A / B / C" key on "tight", "recommended",
    "backup" rather than all on "sailing"), then on any of its words; spelled-out numbers match digits.
    """
    spoken = [tokens(w) for w in spoken_words]
    flat = [t[0] if t else "" for t in spoken]
    for i, digits in spoken_numbers(flat).items():
        spoken[i] = spoken[i] + [digits]
    wants = [significant(u) for u in units]
    counts: dict[str, int] = {}
    for want in wants:
        for t in set(want):
            counts[t] = counts.get(t, 0) + 1
    out: list[int | None] = [None] * len(units)
    cursor = 0
    for ui, want in enumerate(wants):
        if not want:
            continue
        hit = None
        lead = tokens(units[ui])[:2]
        if len(lead) == 2 and len(lead[1]) < 3 and not lead[1].isdigit():
            # "Sailing C", "Plan B": the letter is what tells them apart, so match the spoken pair
            hit = next((wi for wi in range(cursor, len(flat) - 1)
                        if _same(flat[wi], lead[0]) and flat[wi + 1] == lead[1]), None)
            if hit is not None:
                out[ui] = hit
                cursor = hit + 1
                continue
        own = [t for t in want if counts[t] == 1]
        for keys in ([own, want] if own and len(own) < len(want) else [want]):
            hit = next((wi for wi in range(cursor, len(spoken)) if any(_same(s, t) for s in spoken[wi] for t in keys)), None)
            if hit is not None:
                break
        if hit is not None:
            out[ui] = hit
            cursor = hit + 1
    return out


def match_reveals(units: list[str], words: list[dict[str, Any]], offset: float,
                  span: tuple[float, float]) -> list[float]:
    """For each unit, the scene-local time it should appear.

    Matched units reveal at their first spoken mention (monotonic, in order). Unmatched
    units are interpolated between their matched neighbours, or spread across `span`.
    """
    n = len(units)
    if n == 0:
        return []
    hits = match_units(units, [w["w"] for w in words])
    times: list[float | None] = [None if h is None else max(0.0, offset + words[h]["start"] - REVEAL_LEAD) for h in hits]

    lo, hi = span
    # Fill gaps by interpolation between known anchors (or the span ends).
    anchors = [(-1, lo)] + [(i, t) for i, t in enumerate(times) if t is not None] + [(n, hi)]
    for (ia, ta), (ib, tb) in zip(anchors, anchors[1:]):
        gap = ib - ia
        for k in range(ia + 1, ib):
            times[k] = ta + (tb - ta) * (k - ia) / gap
    out: list[float] = []
    prev = -1.0
    for t in times:
        t = float(t if t is not None else lo)
        t = max(t, prev + 0.18) if prev >= 0 else t
        out.append(round(t, 3))
        prev = t
    return out


def word_reveals(text: str, words: list[dict[str, Any]], offset: float,
                 span: tuple[float, float]) -> list[float]:
    """Per-word reveal times for kinetic type, matched to the narration where possible."""
    units = text.split()
    return match_reveals(units, words, offset, span)


def scene_duration(cfg: AdConfig, scene: Scene, audio_duration: float) -> float:
    if cfg.voice.engine == "none" or audio_duration <= 0:
        base = scene.duration or 4.0
    else:
        base = audio_duration + cfg.lead_in + cfg.breath
        if scene.duration > base:
            base = scene.duration
    floor = {"stat": 3.2, "outro": 3.6, "screenshot": 4.0, "code": 3.6}.get(scene.layout, MIN_SCENE)
    return round(max(base, floor), 3)


def build_timeline(cfg: AdConfig, audio: list[dict[str, Any]], master_audio: str = "") -> dict:
    """Combine per-scene audio facts into the timeline the player and renderer read.

    `audio[i]` = {"duration": seconds of speech, "words": [{w,start,end}] (audio-relative),
                  "file": path or ""} for scene i.
    """
    scenes_out = []
    t0 = 0.0
    for i, (scene, a) in enumerate(zip(cfg.scenes, audio), start=1):
        dur = scene_duration(cfg, scene, a.get("duration", 0.0))
        if i == len(cfg.scenes):
            dur = round(dur + cfg.end_hold, 3)
        words = a.get("words") or []
        local_words = [{"w": w["w"], "start": round(w["start"] + cfg.lead_in, 3),
                        "end": round(w["end"] + cfg.lead_in, 3)} for w in words]
        span = (min(0.45, dur * 0.15), max(dur * 0.72, 0.6))
        units = reveal_units(scene)
        reveals = match_reveals(units, words, cfg.lead_in, span)
        kinetic = []
        if scene.layout == "kinetic":
            text = " ".join(scene.lines or [scene.title])
            kinetic = word_reveals(text, words, cfg.lead_in, (0.15, max(dur * 0.55, 0.5)))
        if cfg.captions == "words" and local_words:
            caps = caption_groups(local_words, max_words=5)
        elif cfg.captions != "none" and (scene.caption or scene.title):
            caps = [{"text": scene.caption or scene.title, "start": 0.15,
                     "end": round(dur - 0.1, 3), "words": []}]
        else:
            caps = []
        scenes_out.append({
            "index": i,
            "id": scene.id,
            "start": round(t0, 3),
            "duration": dur,
            "audio_duration": round(a.get("duration", 0.0), 3),
            "audio_file": a.get("file", ""),
            "words": local_words,
            "reveals": reveals,
            "kinetic": kinetic,
            "captions": caps,
        })
        t0 += dur
    return {
        "fps": cfg.fps,
        "total_duration": round(t0, 3),
        "master_audio": master_audio,
        "speed": cfg.speed,
        "scenes": scenes_out,
        "ad_name": cfg.name,
    }


def scene_at(timeline: dict, global_t: float) -> tuple[int, float, float]:
    for sc in timeline["scenes"]:
        if global_t < sc["start"] + sc["duration"] - 1e-9:
            return sc["index"], max(0.0, global_t - sc["start"]), sc["duration"]
    last = timeline["scenes"][-1]
    return last["index"], last["duration"], last["duration"]
