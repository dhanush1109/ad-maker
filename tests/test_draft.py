from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ad_maker.config import config_from_dict
from ad_maker.draft import (SCRIPT_SCHEMA, SYSTEM_PROMPT, Brief, add_brief_facts, has_errors, heuristic_draft, lint_script,
                            script_to_config, user_prompt)
from ad_maker.draft.heuristic import _blank_scene
from ad_maker.draft.lint import corpus_numbers, numbers_in
from ad_maker.scan import scan_project


@pytest.fixture()
def pack(project: Path):
    return scan_project(project, topic="tide window", with_git=False)


def _fid(pack, needle: str) -> str:
    return next(f.id for f in pack.facts if needle in f.text)


def good_script(pack) -> dict:
    """A hand-written script that obeys every rule, citing real fact ids."""
    alerts, window = _fid(pack, "Tide window alerts"), _fid(pack, "90 minutes before high water")
    closed = _fid(pack, "Window closed")
    hook = _blank_scene("hook", "hook", "kinetic")
    hook.update(lines=["The tide window closes.", "The pilot is still ashore."], accent_word="ashore",
                voiceover="The tide window closes, and the pilot is still ashore.", sources=[window])
    how = _blank_scene("how", "proof", "steps")
    how.update(title="How the window is watched", voiceover="It opens the window, turns the berth amber, then marks it closed.",
               items=[{"title": "Opens", "body": "90 minutes before high water", "badge": "", "tone": "default", "stamp": "", "value": ""},
                      {"title": "Amber", "body": "30 minutes before it closes", "badge": "", "tone": "warning", "stamp": "", "value": ""},
                      {"title": "Closed", "body": "Window closed", "badge": "", "tone": "danger", "stamp": "", "value": ""}],
               sources=[window, closed])
    end = _blank_scene("end", "end", "outro")
    end.update(title="No berth misses its tide", bullets=["Tide alerts", "Pilot rota", "Berth plan"],
               cta={"label": "Try Tidewatch", "url": "tidewatch.example"},
               voiceover="Tidewatch. Tide alerts, a pilot rota, and one berth plan.", sources=[alerts])
    return {"name": "tidewatch-window", "one_thing": "Tidewatch warns pilots before a tide window closes.",
            "viewer": "harbour pilots", "brand": {"name": "Tidewatch", "product": "Tide window", "url": "tidewatch.example",
                                                 "tagline": "", "pill": ""},
            "scenes": [hook, how, end], "notes": []}


# ---------------------------------------------------------------- schema

def _walk(node: dict, path: str = "$") -> list[str]:
    bad = []
    if node.get("type") == "object":
        props = node.get("properties", {})
        if node.get("additionalProperties") is not False:
            bad.append(f"{path}: additionalProperties must be false")
        if sorted(node.get("required", [])) != sorted(props):
            bad.append(f"{path}: every property must be required")
        for k, v in props.items():
            bad += _walk(v, f"{path}.{k}")
    if node.get("type") == "array":
        bad += _walk(node["items"], f"{path}[]")
    for banned in ("minItems", "maxItems", "minLength", "maxLength", "minimum", "maximum"):
        if banned in node:
            bad.append(f"{path}: {banned} is not supported by structured outputs")
    return bad


def test_schema_is_structured_output_safe() -> None:
    assert _walk(SCRIPT_SCHEMA) == []


def test_good_script_lints_clean_and_renders(pack) -> None:
    s = good_script(pack)
    findings = lint_script(s, pack, target_seconds=12)
    assert not has_errors(findings), [str(f) for f in findings]
    cfg = script_to_config(s, brand_extra=pack.brand)
    loaded = config_from_dict(cfg, check_assets=False)
    assert [sc.layout for sc in loaded.scenes] == ["kinetic", "steps", "outro"]
    steps = cfg["scenes"][1]
    assert "left" not in steps and "stat" not in steps and "tone" not in steps["items"][0]   # unused fields dropped
    assert cfg["brand"]["colors"]["bg"] == "#F4F7FA"                                      # scanned brand carried over


# ---------------------------------------------------------------- lint rules

def _rules(findings) -> set[str]:
    return {f.rule for f in findings}


def test_lint_catches_invented_numbers(pack) -> None:
    s = good_script(pack)
    s["scenes"][1]["items"][0]["body"] = "Saves 47% of pilot hours"
    s["scenes"][1]["voiceover"] += " It cuts delays by 3 hours."
    f = lint_script(s, pack)
    msgs = [x.message for x in f if x.rule == "unsourced-number"]
    assert any("47%" in m for m in msgs) and any("3 hours" in m for m in msgs)


def test_lint_accepts_sourced_and_brief_numbers(pack) -> None:
    s = good_script(pack)
    s["scenes"][1]["items"][0]["value"] = "90 min"                # in the docs
    s["scenes"][1]["voiceover"] += " Ninety minutes of warning."   # spelled out
    brief = Brief(facts=["Pilots at Port Ennore handle 140 berthings a month"])
    add_brief_facts(pack, brief)
    s["scenes"][1]["items"][1]["value"] = "140"
    assert "unsourced-number" not in _rules(lint_script(s, pack))


def test_lint_rules_fire(pack) -> None:
    s = good_script(pack)
    s["scenes"][0]["voiceover"] = "Introducing a seamless way to unlock berth planning!"
    s["scenes"][1]["sources"] = ["F999"]
    s["scenes"][1]["title"] = "A title that runs on for far too many words to read"
    again = copy.deepcopy(s["scenes"][1])
    again["id"] = "how-again"
    s["scenes"].insert(2, again)
    q = _blank_scene("proof", "proof", "quote")
    q["quote"] = {"text": "Tidewatch saved our harbour a fortune", "author": "A. Pilot", "role": "Pilot"}
    s["scenes"].append(q)
    rules = _rules(lint_script(s, pack, target_seconds=120))
    assert {"weak-opener", "hype-word", "exclamation", "unknown-source", "long-title", "repeat-layout", "no-outro",
            "invented-quote", "too-short"} <= rules


def test_lint_reveal_sync_and_meter(pack) -> None:
    s = good_script(pack)
    s["scenes"][1]["voiceover"] = "Here is how it works, start to finish."
    b = _blank_scene("mix", "payoff", "bullets")
    b.update(title="Berths today", bullets=["On time", "At risk"], voiceover="Most berths are on time, some at risk.",
             meter=[{"label": "On time", "value": 70, "tone": "success"}, {"label": "At risk", "value": 20, "tone": "warning"}],
             sources=[_fid(pack, "Tide window alerts")])
    s["scenes"].insert(2, b)
    rules = _rules(lint_script(s, pack))
    assert "reveal-sync" in rules and "meter-total" in rules


def test_number_helpers() -> None:
    assert [n for _, n in numbers_in("₹20,300 at +36h and -2h, 111.5 km")] == ["20300", "36", "2", "111.5"]
    nums = corpus_numbers("Empty 111.5 km; thirty six hours")
    assert {"111.5", "112", "111", "30"} <= nums


# ---------------------------------------------------------------- prompts

def test_prompts_carry_brief_and_facts(pack) -> None:
    brief = Brief(topic="tide window", audience="harbour pilots", length=45, cta_label="Try it", cta_url="tidewatch.example",
                  facts=["Used at two ports"])
    add_brief_facts(pack, brief)
    up = user_prompt(pack, brief)
    assert "Topic of this video: tide window" in up and "about 99 spoken words" in up
    assert "B01 [brief" in up and _fid(pack, "Window closed") in up
    for layout in ("kinetic", "screenshot", "outro"):
        assert f"- {layout}:" in SYSTEM_PROMPT
    assert "seamless" in SYSTEM_PROMPT  # listed as banned


def test_heuristic_draft_is_valid_and_clean(pack) -> None:
    s = heuristic_draft(pack, Brief(topic="tide window", length=40))
    assert s["scenes"][0]["layout"] == "kinetic" and s["scenes"][-1]["layout"] == "outro"
    assert not has_errors(lint_script(s, pack, target_seconds=40))
    config_from_dict(script_to_config(s), check_assets=False)
    assert all(src in pack.ids() for sc in s["scenes"] for src in sc["sources"])


# ---------------------------------------------------------------- Claude writer (fake client, no network)

class _FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


class FakeClient:
    def __init__(self, *messages):
        self.calls: list[dict] = []
        self._messages = list(messages)
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(copy.deepcopy({k: v for k, v in kwargs.items() if k != "messages"}) | {"messages": kwargs["messages"]})
        return _FakeStream(self._messages.pop(0))


def _msg(script: dict | None = None, *, stop: str = "end_turn", blocks: list | None = None):
    content = blocks if blocks is not None else [SimpleNamespace(type="thinking", thinking=""),
                                                 SimpleNamespace(type="text", text=json.dumps(script))]
    usage = SimpleNamespace(input_tokens=1000, output_tokens=500, cache_read_input_tokens=0, cache_creation_input_tokens=800)
    return SimpleNamespace(content=content, stop_reason=stop, model="claude-opus-5-5", usage=usage)


def test_claude_request_shape(pack) -> None:
    from ad_maker.draft.llm import draft_with_claude
    client = FakeClient(_msg(good_script(pack)))
    res = draft_with_claude(pack, Brief(topic="tide window", length=12), client=client)
    assert res.turns == 1 and not has_errors(res.findings)
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["thinking"] == {"type": "adaptive"}
    assert call["output_config"]["effort"] == "high"
    assert call["output_config"]["format"] == {"type": "json_schema", "schema": SCRIPT_SCHEMA}
    assert call["betas"] == ["server-side-fallback-2026-07-01"] and call["extra_body"] == {"fallbacks": "default"}
    assert call["system"][0]["text"] == SYSTEM_PROMPT
    user_block = call["messages"][0]["content"][-1]
    assert user_block["cache_control"] == {"type": "ephemeral"} and "tide window" in user_block["text"]
    assert res.usage["input_tokens"] == 1000


def test_claude_no_fallbacks_flag(pack) -> None:
    from ad_maker.draft.llm import draft_with_claude
    client = FakeClient(_msg(good_script(pack)))
    draft_with_claude(pack, Brief(), client=client, fallbacks=False, effort="medium")
    assert "betas" not in client.calls[0] and "extra_body" not in client.calls[0]
    assert client.calls[0]["output_config"]["effort"] == "medium"


def test_claude_revises_once_on_errors(pack) -> None:
    from ad_maker.draft.llm import draft_with_claude
    bad = good_script(pack)
    bad["scenes"][1]["items"][0]["body"] = "Cuts delays by 63%"
    client = FakeClient(_msg(bad), _msg(good_script(pack)))
    res = draft_with_claude(pack, Brief(length=12), client=client, log=lambda m: None)
    assert res.turns == 2 and not has_errors(res.findings)
    second = client.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assert "63%" in second[2]["content"] and "not in any fact" in second[2]["content"]


def test_claude_refusal_and_fallback_blocks(pack) -> None:
    from ad_maker.draft.llm import DraftError, draft_with_claude
    with pytest.raises(DraftError, match="declined"):
        draft_with_claude(pack, Brief(), client=FakeClient(_msg(stop="refusal", blocks=[])))
    with pytest.raises(DraftError, match="max_tokens"):
        draft_with_claude(pack, Brief(), client=FakeClient(_msg(stop="max_tokens", blocks=[])))
    good = json.dumps(good_script(pack))
    blocks = [SimpleNamespace(type="text", text='{"partial": '), SimpleNamespace(type="fallback"),
              SimpleNamespace(type="text", text=good)]
    res = draft_with_claude(pack, Brief(length=12), client=FakeClient(_msg(blocks=blocks)))
    assert res.fallback_used and res.script["name"] == "tidewatch-window"


def test_screenshots_attached_as_images(pack) -> None:
    from ad_maker.draft.llm import draft_with_claude
    client = FakeClient(_msg(good_script(pack)))
    draft_with_claude(pack, Brief(), client=client, with_images=True)
    content = client.calls[0]["messages"][0]["content"]
    images = [b for b in content if b["type"] == "image"]
    assert images and images[0]["source"]["media_type"] == "image/png"
    assert "attached as images" in content[-1]["text"]
