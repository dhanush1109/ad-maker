"""Shared fixtures: a small fake project to scan, with a brand, UI strings, docs and planted secrets."""
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import pytest

SECRET = "sk-live-THIS_IS_A_PLANTED_SECRET_1234567890"


def png_bytes(width: int, height: int, pad: int = 0) -> bytes:
    """A valid PNG of a flat colour, optionally padded with an ancillary chunk to pass size filters."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\xf0\xe8\xda" * width for _ in range(height))
    body = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw))
    if pad:
        body += chunk(b"tEXt", b"pad\x00" + b"x" * pad)
    return b"\x89PNG\r\n\x1a\n" + body + chunk(b"IEND", b"")


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "tidewatch"
    (root / "src" / "components").mkdir(parents=True)
    (root / "src" / "styles").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "public").mkdir()
    (root / "screenshots").mkdir()
    (root / "README.md").write_text(
        "# Tidewatch\n\n"
        "Tidewatch warns harbour pilots before the tide window closes on a berth.\n\n"
        "## Features\n\n"
        "- Tide window alerts for every berth\n"
        "- Pilot rota with fatigue limits\n"
        "- Berth plan shared with the port office\n"
        "- Draft check against the charted depth\n\n"
        "## Quick start\n\n"
        "```bash\npip install tidewatch\ntidewatch serve --port 8080\n```\n",
        encoding="utf-8")
    (root / "package.json").write_text(json.dumps({"name": "tidewatch", "description": "Tide windows for harbour pilots",
                                                   "homepage": "https://tidewatch.example"}), encoding="utf-8")
    (root / "docs" / "tide-window.md").write_text(
        "# Tide window\n\nThe tide window opens 90 minutes before high water and closes 45 minutes after it.\n\n"
        "- A berth turns amber 30 minutes before the window closes\n- A berth turns red when the window has closed\n",
        encoding="utf-8")
    (root / "src" / "components" / "TideWindowBadge.tsx").write_text(
        "// Badge for the tide window on a berth\n"
        "export const AMBER_MINUTES = 30;\n"
        "export function TideWindowBadge({ mins }: { mins: number }) {\n"
        "  if (mins < 0) return <span className=\"badge-red\">Window closed</span>;\n"
        "  if (mins < AMBER_MINUTES) return <span>Closing soon · {mins} min</span>;\n"
        "  return <span title=\"Tide window open\">Window open</span>;\n"
        "}\n", encoding="utf-8")
    (root / "src" / "tide.py").write_text(
        '"""Tide window maths for berth planning."""\n'
        "WINDOW_BEFORE_MIN = 90\nWINDOW_AFTER_MIN = 45\nAPI_KEY = 'not-a-fact'\n\n"
        "def window(high_water):\n"
        '    """Return the open and close of the tide window around ``high_water``."""\n'
        "    # internal note: keep this in sync with docs\n"
        "    raise ValueError('High water time is missing for this berth.')\n", encoding="utf-8")
    (root / "src" / "styles" / "index.css").write_text(
        ":root {\n  --color-bg: #F4F7FA;\n  --color-text: #0B2545;\n  --color-primary: #13315C;\n  --color-accent: #E09F3E;\n"
        "  --color-success: #2E7D32;\n  --color-danger: #C62828;\n  --font-display: 'Space Grotesk', sans-serif;\n"
        "  --font-mono: 'IBM Plex Mono', monospace;\n}\n"
        ".dark {\n  --color-bg: #000000;\n  --color-text: #FFFFFF;\n}\n"
        "body { font-family: 'Inter', system-ui, sans-serif; }\n", encoding="utf-8")
    (root / "public" / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>', encoding="utf-8")
    (root / "screenshots" / "berths.png").write_bytes(png_bytes(800, 500, pad=30_000))
    (root / "screenshots" / "full-page.png").write_bytes(png_bytes(700, 3000, pad=30_000))
    (root / ".env").write_text(f"OPENAI_API_KEY={SECRET}\n", encoding="utf-8")
    (root / "src" / "credentials.json").write_text(json.dumps({"token": SECRET}), encoding="utf-8")
    (root / "docs" / "ops.md").write_text(f"# Ops\n\nThe staging key is {SECRET} for now.\n", encoding="utf-8")
    (root / "node_modules" / "junk").mkdir(parents=True)
    (root / "node_modules" / "junk" / "README.md").write_text("# Junk\n\nShould never be read.\n", encoding="utf-8")
    return root
