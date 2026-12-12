from __future__ import annotations

from pathlib import Path

from ad_maker.scan import FactPack, scan_project
from ad_maker.scan.brand import css_vars, image_size, parse_color

from .conftest import SECRET


def test_identity_from_readme_and_manifest(project: Path) -> None:
    pack = scan_project(project, with_git=False)
    assert pack.name == "Tidewatch"
    assert pack.url == "https://tidewatch.example"
    assert pack.description == "Tide windows for harbour pilots"
    texts = [f.text for f in pack.facts]
    assert any("Tide window alerts for every berth" in t for t in texts)
    assert any(f.kind == "command" and f.text == "pip install tidewatch" for f in pack.facts)


def test_secrets_are_never_read_or_are_redacted(project: Path) -> None:
    pack = scan_project(project, with_git=False)
    blob = pack.to_json()
    assert SECRET not in blob
    assert "OPENAI_API_KEY" not in blob                     # .env never read
    assert "credentials.json" not in blob                    # secret-named file never read
    assert "[redacted]" in blob                              # the key pasted into a doc is masked
    assert "not-a-fact" not in blob                          # *_KEY constants are skipped
    assert "Should never be read" not in blob                # node_modules skipped


def test_code_facts_skip_comments_and_docstrings(project: Path) -> None:
    pack = scan_project(project, topic="tide window", with_git=False)
    ui = {f.text for f in pack.facts if f.kind == "ui"}
    assert "Window closed" in ui and "Window open" in ui
    assert "High water time is missing for this berth." in ui
    assert not any("internal note" in t for t in ui)
    assert not any("Return the open and close" in t for t in ui)
    consts = {f.text for f in pack.facts if f.kind == "constant"}
    assert "WINDOW_BEFORE_MIN = 90" in consts and "AMBER_MINUTES = 30" in consts


def test_topic_ranks_relevant_files_first(project: Path) -> None:
    pack = scan_project(project, topic="tide window badge", with_git=False)
    assert pack.stats["code_files_used"][0].endswith("TideWindowBadge.tsx")


def test_fact_ids_and_roundtrip(project: Path) -> None:
    pack = scan_project(project, with_git=False)
    assert [f.id for f in pack.facts] == [f"F{i + 1:03d}" for i in range(len(pack.facts))]
    again = FactPack.from_json(pack.to_json())
    assert again.ids() == pack.ids() and again.name == pack.name
    prompt = pack.as_prompt()
    assert "F001" in prompt and "screenshots/berths.png (800x500)" in prompt


def test_brand_prefers_root_scope_over_dark(project: Path) -> None:
    brand = scan_project(project, with_git=False).brand
    c = brand["colors"]
    assert c["bg"] == "#F4F7FA" and c["text"] == "#0B2545"
    assert c["accent"] == "#13315C" and c["highlight"] == "#E09F3E"
    assert c["success"] == "#2E7D32" and c["danger"] == "#C62828"
    assert "theme" not in brand                               # light ground
    assert brand["fonts"]["display"] == "Space Grotesk" and brand["fonts"]["mono"] == "IBM Plex Mono"


def test_logo_and_screenshots(project: Path) -> None:
    pack = scan_project(project, with_git=False)
    assert pack.logos[0] == "public/logo.svg"
    assert pack.screenshots[0] == "screenshots/berths.png"   # the full-page capture ranks last
    assert pack.screenshots[-1] == "screenshots/full-page.png"


def test_parse_color_forms() -> None:
    assert parse_color("#abc") == "#AABBCC"
    assert parse_color("#1F2A44") == "#1F2A44"
    assert parse_color("rgb(31, 42, 68)") == "#1F2A44"
    assert parse_color("222 37% 19%") == "#1F2942"           # shadcn bare HSL triplet
    assert parse_color("hsl(0, 100%, 50%)") == "#FF0000"
    assert parse_color("var(--x)") is None


def test_css_vars_scope() -> None:
    rows = css_vars(":root{--a:#111111;} @media (prefers-color-scheme: dark){ :root{--a:#222222;} } .x{--b: 1px}")
    assert (":root", "a", "#111111") in rows
    assert any(scope.startswith("@media") and v == "#222222" for scope, _, v in rows)


def test_image_size(tmp_path: Path) -> None:
    from .conftest import png_bytes
    p = tmp_path / "a.png"
    p.write_bytes(png_bytes(37, 21))
    assert image_size(p) == (37, 21)
