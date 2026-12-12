from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from ad_maker.cli import main
from ad_maker.config import load_config


def test_scan_command(project: Path, tmp_path: Path, capsys) -> None:
    out = tmp_path / "facts.json"
    assert main(["scan", str(project), "--topic", "tide window", "--out", str(out), "--no-git"]) == 0
    text = capsys.readouterr().out
    assert "Tidewatch" in text and "public/logo.svg" in text and "#F4F7FA" in text
    assert out.exists()


def test_draft_offline_end_to_end(project: Path, tmp_path: Path, capsys) -> None:
    out = tmp_path / "ad"
    assert main(["draft", str(project), "--topic", "tide window", "--offline", "--out", str(out), "--length", "40",
                 "--aspects", "16x9", "1x1"]) == 0
    cfg_path = out / "ad.yaml"
    text = cfg_path.read_text(encoding="utf-8")
    assert text.startswith("# Drafted by ad-maker") and "Writer: offline rules" in text
    cfg = load_config(cfg_path)                                       # assets were copied next to it
    assert cfg.brand.logo == "assets/logo.svg" and (out / "assets" / "logo.svg").exists()
    assert cfg.aspects == ["16x9", "1x1"] and cfg.target == 40     # --length carries into the render
    assert (out / "facts.json").exists() and (out / "script.json").exists()
    shots = [s for s in cfg.scenes if s.layout == "screenshot"]
    assert shots and shots[0].image == "assets/berths.png"
    capsys.readouterr()
    assert main(["lint", str(cfg_path)]) == 0
    assert "0 error(s)" in capsys.readouterr().out
    # refuses to overwrite without --force
    assert main(["draft", str(project), "--offline", "--out", str(out)]) == 1


def test_lint_flags_an_edit_that_adds_a_number(project: Path, tmp_path: Path, capsys) -> None:
    out = tmp_path / "ad"
    main(["draft", str(project), "--offline", "--out", str(out)])
    data = yaml.safe_load((out / "ad.yaml").read_text(encoding="utf-8"))
    data["scenes"][1]["subtitle"] = "Trusted by 4,000 pilots"
    (out / "ad.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    capsys.readouterr()
    assert main(["lint", str(out / "ad.yaml")]) == 1
    assert "4,000" in capsys.readouterr().out


def test_print_prompt_sends_nothing_and_writes_nothing(project: Path, tmp_path: Path, capsys) -> None:
    assert main(["draft", str(project), "--topic", "tide window", "--print-prompt", "--out", str(tmp_path / "x")]) == 0
    out = capsys.readouterr().out
    assert "SYSTEM" in out and "Topic of this video: tide window" in out
    assert not (tmp_path / "x").exists()


def test_draft_without_credentials_falls_back_to_offline(project: Path, tmp_path: Path, monkeypatch, capsys) -> None:
    from ad_maker.draft import llm

    def no_creds(*a, **k):
        raise llm.DraftError("no Claude credentials found. Sign in with `ant auth login` (or set ANTHROPIC_API_KEY).")
    monkeypatch.setattr(llm, "draft_with_claude", no_creds)
    out = tmp_path / "ad"
    assert main(["draft", str(project), "--out", str(out)]) == 0
    captured = capsys.readouterr()
    assert "offline draft instead" in captured.err
    assert "Claude was not available" in (out / "ad.yaml").read_text(encoding="utf-8")


def test_init_validate_and_lists(tmp_path: Path, capsys) -> None:
    assert main(["init", str(tmp_path / "new-ad"), "--brand", "Acme"]) == 0
    cfg = load_config(tmp_path / "new-ad" / "ad.yaml")
    assert cfg.brand.name == "Acme" and cfg.scenes[-1].layout == "outro"
    assert main(["validate", str(tmp_path / "new-ad" / "ad.yaml")]) == 0
    assert main(["layouts"]) == 0 and main(["themes"]) == 0 and main(["examples"]) == 0
    assert "screenshot" in capsys.readouterr().out


def _can_render() -> bool:
    if not shutil.which("ffmpeg"):
        return False
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


@pytest.mark.render
def test_preview_renders_stills(project: Path, tmp_path: Path) -> None:
    if not _can_render():
        pytest.skip("Playwright Chromium or ffmpeg not available")
    out = tmp_path / "ad"
    main(["draft", str(project), "--offline", "--out", str(out), "--aspects", "16x9"])
    stills = tmp_path / "stills"
    assert main(["preview", str(out / "ad.yaml"), "--out", str(stills), "--work-dir", str(tmp_path / "work")]) == 0
    pngs = sorted(stills.glob("16x9_*.png"))
    assert len(pngs) == len(load_config(out / "ad.yaml").scenes)
    assert (stills / "sheet_16x9.png").exists()
