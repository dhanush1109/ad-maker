"""Prompts for drafting an ad script from a project's fact pack.

The system prompt is fixed text (it is prompt-cached); everything project-specific goes
in the user turn: the brief first, then the numbered facts.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import LAYOUTS
from ..scan.project import FactPack

WORDS_PER_SECOND = 2.2   # measured: edge-tts neural voices speak ad copy at ~2.0-2.4 words/s
BANNED = ["unlock", "unleash", "seamless", "seamlessly", "supercharge", "game-changer", "game changer", "revolutionize",
          "revolutionise", "revolutionary", "effortless", "effortlessly", "cutting-edge", "next-level", "next-gen",
          "world-class", "best-in-class", "leverage", "synergy", "empower", "skyrocket", "10x", "magic", "magical",
          "in seconds", "like never before", "say goodbye", "look no further", "the future of", "elevate"]
BANNED_OPENERS = ["introducing", "meet ", "imagine", "what if", "say goodbye", "are you tired", "tired of", "ever wondered"]

LAYOUT_FIELDS = {
    "kinetic": "lines (1-3 lines, <=5 words each) or title; accent_word = one word to colour",
    "hero": "eyebrow, title, subtitle; items = 0-3 tiles {title, value, body, tone}; image only from SCREENSHOTS",
    "cards": "title; items = 2-4 options {title, body, badge, tone, stamp, value}; highlight = index of the chosen one or -1",
    "steps": "title; items = 2-5 steps {title, body, badge, tone}",
    "timeline": "title; items = 3-6 milestones {title = the time/date or order label, body = what happens, badge, tone}",
    "split": "title (optional); left and right panes {badge, title, body, tone, bullets <=4}; left is the better side",
    "bullets": "title; bullets = 2-5 short checks; meter = optional 2-4 segments {label, value, tone} whose values add to 100",
    "stat": "eyebrow; stat {value, from (optional), label, context}; value must be a real figure from the facts",
    "quote": "quote {text, author, role}: ONLY a real quote that appears in the facts, never invented",
    "screenshot": "title; image = an exact path from SCREENSHOTS; focus <=1 box and callouts <=2 in 0..1 image coordinates, only if you can see the image",
    "chat": "title; messages 2-4 {from, text, side, channel, time}: real notification / message text the product sends",
    "code": "title; subtitle = window label; lines = real commands ('$ ' prefix) and their real output, from the facts",
    "outro": "title (the claim, <=7 words); bullets = 2-4 short checks; cta {label, url}",
}

SYSTEM_PROMPT = f"""You write short product videos — ads and explainers — for software projects. You are given facts scanned out of the project's own repository (README, docs, UI strings, constants, commit messages), each with an id like F012, plus a brief. You return one JSON script. A renderer turns it into an animated video with a synthetic voiceover, using a fixed set of layouts.

# What makes the video good
The viewer should come away knowing one specific thing this product does for them, shown in the product's own words. Generic software-ad copy ("streamline your workflow", "all in one place") is the failure mode: if a line would fit any product, rewrite it with this project's real nouns, labels and numbers.

1. **Truth comes first.** Every claim, number, label, name, price, integration, date and status in the script must come from the FACTS or the BRIEF. List the ids a scene relies on in its `sources`. Never invent metrics, customers, testimonials, prices, percentages, time savings or integrations. A worked example (a sample job, sample values) helps a lot when the facts contain its numbers; label it as an example on screen (eyebrow "Example" or a footer_note). If you need a figure the facts don't have, leave it out and say so in `notes`.
2. **Use the product's own words.** Status names, badges, buttons, headings and messages from `ui` facts should appear verbatim on screen. Viewers recognise a product by its real labels. Prefer domain terms the facts use over generic ones.
3. **One viewer, one moment.** Pick the person the brief (or the facts) points at and one concrete situation where the topic matters. Shape: hook (the concrete moment or problem) → tension (what goes wrong or what it costs today) → reveal (the feature, by its real name) → proof (how it works: the mechanism, with real labels and values) → payoff (what the viewer gets) → end card (name and call to action). Merge beats when the length is short. Typically 5-9 scenes.
4. **Show the mechanism.** The middle of the video should show *how* it works — the real steps, states or rules from the facts — not adjectives about it.
5. **Voiceover is spoken English.** Short sentences. Each scene 8-30 words; the whole script near the word budget in the brief. Write units as words in the voiceover ("36 hours", "112 kilometres", "rupees") while on-screen text stays compact ("36h", "112 km", "₹"). The voice is not the screen: don't repeat a title word for word as the voiceover.
6. **Reveals follow the voice.** For cards, steps, timeline, bullets, split and outro, say each item's title (or its most distinctive word) in the voiceover, in item order: it appears on screen the moment it is spoken.
7. **On-screen text is short.** Titles <= 7 words. Item titles <= 4 words. Item bodies <= 12 words. Bullets <= 6 words. Badges 1-3 words. accent_word: one word that appears in the title (or lines), the one to colour.
8. **Voice of the copy:** plain, specific, confident, calm. No exclamation marks, no emoji, no rhetorical questions. Never use: {", ".join(BANNED)}. Never open with: {", ".join(o.strip() for o in BANNED_OPENERS)}.
9. **Vary the layouts** to fit the content: no layout twice in a row, and the last scene is `outro`. Use `quote` only for a real quote, `code` only for real commands, `chat` only for real message text, `screenshot` only with a path listed under SCREENSHOTS, `stat` only for a real figure.

# Layouts
{chr(10).join(f"- {k}: {v} Fields: {LAYOUT_FIELDS[k]}." for k, v in LAYOUTS.items())}

# Output rules
- Every field is required by the JSON schema. Fill the fields the scene's layout uses; set every other field empty: "" for strings, [] for lists, -1 for highlight, and objects with empty strings (and [] bullets) for left, right, stat, quote, cta.
- Tones: success = good / safe / done, warning = at risk, danger = failed / missed / blocked, accent = the product's own action, highlight = the recommended pick, default = neutral.
- `id`: short kebab-case, unique. `purpose`: the beat the scene plays.
- `brand`: the product name exactly as the facts write it; tagline only if the facts have one; url from the brief or facts, else "".
- `one_thing`: the single idea the viewer should remember, in one sentence. `viewer`: who the video speaks to.
- `notes`: up to 6 short lines for the human who will review the script — what to verify, what you assumed, what you left out for lack of facts.
"""


@dataclass
class Brief:
    topic: str = ""
    audience: str = ""
    goal: str = ""
    length: int = 60              # target seconds
    cta_label: str = ""
    cta_url: str = ""
    instructions: str = ""
    facts: list[str] = field(default_factory=list)   # extra facts the user vouches for

    @property
    def word_budget(self) -> int:
        return int(round(self.length * WORDS_PER_SECOND))

    def as_dict(self) -> dict:
        return {"topic": self.topic, "audience": self.audience, "goal": self.goal, "length": self.length,
                "cta": {"label": self.cta_label, "url": self.cta_url}, "instructions": self.instructions}


def add_brief_facts(pack: FactPack, brief: Brief) -> None:
    """User-supplied facts join the pack as B01, B02 … so they can be cited like scanned ones."""
    from ..scan.project import Fact
    have = {f.id for f in pack.facts}
    n = 0
    for text in brief.facts:
        text = " ".join(text.split())
        if not text:
            continue
        n += 1
        fid = f"B{n:02d}"
        if fid not in have:
            pack.facts.append(Fact(id=fid, kind="brief", text=text, source="brief (supplied by the user)", score=99))


def user_prompt(pack: FactPack, brief: Brief, screenshots_attached: bool = False) -> str:
    lines = ["# BRIEF"]
    lines.append(f"Topic of this video: {brief.topic or '(the product as a whole)'}")
    lines.append(f"Viewer: {brief.audience or '(infer from the facts: the person who would use this feature)'}")
    lines.append(f"Goal: {brief.goal or 'make the viewer understand what this does for them and want to try it'}")
    lines.append(f"Target length: about {brief.length} seconds, so about {brief.word_budget} spoken words in total.")
    if brief.cta_label or brief.cta_url:
        lines.append(f"Call to action: label '{brief.cta_label or 'Learn more'}', url '{brief.cta_url or pack.url}'")
    elif pack.url:
        lines.append(f"Call to action: pick a fitting label; url '{pack.url}'")
    if brief.instructions:
        lines.append(f"Extra instructions from the user: {brief.instructions}")
    if screenshots_attached:
        lines.append("The screenshots listed below are attached as images, in the same order: you may place focus boxes and callouts on them.")
    else:
        lines.append("Screenshots are not attached: if you use one, leave focus and callouts empty.")
    lines.append("")
    lines.append(pack.as_prompt())
    lines.append("")
    lines.append("Write the script now. Facts marked [brief] were supplied by the user and are true.")
    return "\n".join(lines)


def revision_prompt(findings: list) -> str:
    rows = "\n".join(f"- [{f.level}] {f.scene or 'script'}: {f.message}" for f in findings)
    return ("A checker read your script against the facts and found these problems:\n" + rows +
            "\n\nReturn the whole script again with every error fixed and the warnings fixed where you can. "
            "If a number cannot be sourced, remove it rather than guess. Keep everything that was fine.")
