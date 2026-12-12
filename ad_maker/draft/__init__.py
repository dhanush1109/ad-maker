"""Turn a project's fact pack into an ad script, check it, and write it as a config."""
from .heuristic import heuristic_draft
from .lint import Finding, has_errors, lint_script, summarize
from .prompt import SYSTEM_PROMPT, Brief, add_brief_facts, user_prompt
from .schema import SCRIPT_SCHEMA, script_to_config, slug

__all__ = ["Brief", "Finding", "SCRIPT_SCHEMA", "SYSTEM_PROMPT", "add_brief_facts", "has_errors", "heuristic_draft",
           "lint_script", "script_to_config", "slug", "summarize", "user_prompt"]
