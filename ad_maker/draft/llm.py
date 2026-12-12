"""Draft an ad script with Claude.

One structured-output request returns the script as JSON matching SCRIPT_SCHEMA. The
linter then checks it against the facts; if it finds errors, the findings go back in a
second turn and Claude returns a corrected script (the facts prefix is prompt-cached, so
the second turn re-reads it cheaply).

Credentials: `ant auth login` (or ANTHROPIC_API_KEY). Needs `pip install anthropic`.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..scan.project import FactPack
from .lint import Finding, has_errors, lint_script
from .prompt import SYSTEM_PROMPT, Brief, revision_prompt, user_prompt
from .schema import SCRIPT_SCHEMA

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
MAX_IMAGE_BYTES = 4_500_000


class DraftError(RuntimeError):
    pass


@dataclass
class DraftResult:
    script: dict
    findings: list[Finding]
    model: str = ""
    turns: int = 1
    usage: dict = field(default_factory=dict)
    fallback_used: bool = False


def _client():
    try:
        import anthropic
    except ImportError as e:
        raise DraftError("the Claude writer needs the anthropic package: pip install 'ad-maker[ai]' (or pip install anthropic), "
                         "or draft offline with --offline") from e
    return anthropic.Anthropic()


def _image_blocks(pack: FactPack, limit: int = 4) -> list[dict]:
    blocks: list[dict] = []
    for rel in pack.screenshots[:limit]:
        p = Path(pack.root) / rel
        mt = IMAGE_TYPES.get(p.suffix.lower())
        try:
            if not mt or p.stat().st_size > MAX_IMAGE_BYTES:
                continue
            data = base64.standard_b64encode(p.read_bytes()).decode()
        except OSError:
            continue
        blocks.append({"type": "text", "text": f"Screenshot: {rel}"})
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": mt, "data": data}})
    return blocks


def _parse(message: Any) -> tuple[dict, bool]:
    """The JSON script from a final message; text after the last fallback switch wins."""
    stop = getattr(message, "stop_reason", None)
    if stop == "refusal":
        raise DraftError("Claude declined to write this script (stop_reason: refusal). Try a different topic or brief, or --offline.")
    if stop == "max_tokens":
        raise DraftError("the script was cut off at max_tokens; raise --max-tokens or shorten --length")
    text, fallback = "", False
    for block in message.content:
        btype = getattr(block, "type", None)
        if btype == "fallback":
            text, fallback = "", True
        elif btype == "text":
            text += block.text
    if not text.strip():
        raise DraftError(f"Claude returned no script text (stop_reason: {stop})")
    try:
        return json.loads(text), fallback
    except json.JSONDecodeError as e:
        raise DraftError(f"Claude's reply was not valid JSON: {e}") from e


def _usage(message: Any, total: dict) -> None:
    u = getattr(message, "usage", None)
    if not u:
        return
    for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
        total[k] = total.get(k, 0) + int(getattr(u, k, 0) or 0)


def draft_with_claude(pack: FactPack, brief: Brief, *, model: str = DEFAULT_MODEL, effort: str = "high",
                      fallbacks: bool = True, with_images: bool = False, revise: int = 1,
                      max_tokens: int = 32000, client: Any = None, log=print) -> DraftResult:
    """Write a script for `pack` + `brief`. `client` may be any object with the Anthropic client's
    `beta.messages.stream` interface (tests pass a fake)."""
    client = client or _client()
    try:
        import anthropic
        api_errors: tuple = (anthropic.APIError,)
    except ImportError:  # fake client in tests without the SDK
        anthropic = None
        api_errors = ()

    images = _image_blocks(pack) if with_images and pack.screenshots else []
    first_turn: list[dict] = [*images,
                              {"type": "text", "text": user_prompt(pack, brief, screenshots_attached=bool(images)),
                               "cache_control": {"type": "ephemeral"}}]
    messages: list[dict] = [{"role": "user", "content": first_turn}]
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": [{"type": "text", "text": SYSTEM_PROMPT}],
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": SCRIPT_SCHEMA}},
    }
    if fallbacks:
        kwargs["betas"] = [FALLBACK_BETA]
        kwargs["extra_body"] = {"fallbacks": "default"}  # route a policy decline to a fallback model in the same call

    usage: dict = {}
    result: DraftResult | None = None
    for turn in range(1 + max(0, revise)):
        try:
            with client.beta.messages.stream(messages=messages, **kwargs) as stream:
                message = stream.get_final_message()
        except api_errors as e:  # type: ignore[misc]
            raise DraftError(_explain(e, anthropic)) from e
        except TypeError as e:  # the SDK raises this when it finds no credentials at all
            if "auth" in str(e).lower() or "api_key" in str(e).lower():
                raise DraftError("no Claude credentials found. Sign in with `ant auth login` (or set ANTHROPIC_API_KEY), "
                                 "or draft with --offline.") from e
            raise
        _usage(message, usage)
        script, fb = _parse(message)
        findings = lint_script(script, pack, target_seconds=brief.length)
        result = DraftResult(script=script, findings=findings, model=str(getattr(message, "model", model)),
                             turns=turn + 1, usage=usage, fallback_used=(result.fallback_used if result else False) or fb)
        if not has_errors(findings) or turn >= revise:
            break
        log(f"  revising: the checker found {sum(f.level == 'error' for f in findings)} error(s)")
        messages = messages + [{"role": "assistant", "content": message.content},
                               {"role": "user", "content": revision_prompt(findings)}]
    assert result is not None
    return result


def _explain(e: Exception, anthropic: Any) -> str:
    if anthropic is None:
        return str(e)
    if isinstance(e, anthropic.AuthenticationError):
        return "Claude rejected the credentials. Sign in with `ant auth login` (or set ANTHROPIC_API_KEY), or draft with --offline."
    if isinstance(e, anthropic.PermissionDeniedError):
        return f"this account cannot use that model or feature: {e}"
    if isinstance(e, anthropic.NotFoundError):
        return f"model not found: {e}. Pass a valid --model."
    if isinstance(e, anthropic.RateLimitError):
        return "rate limited by the Claude API; wait a minute and retry."
    if isinstance(e, anthropic.BadRequestError):
        return f"the API rejected the request: {e}"
    if isinstance(e, anthropic.APIConnectionError):
        return "could not reach the Claude API (network). Check the connection, or draft with --offline."
    if isinstance(e, anthropic.APIStatusError):
        return f"Claude API error {getattr(e, 'status_code', '')}: {e}"
    return str(e)
