"""Find a project's own brand: logo file, colours and fonts.

Colours come from CSS custom properties, read with their selector so `:root` / `@theme`
values win over alternate themes (`.dark`, `[data-theme=dark]`, `.royal-dark` …), which are
ignored. Hex, `rgb()`, `hsl()` and shadcn-style bare HSL triplets (`222 37% 19%`) are read.
"""
from __future__ import annotations

import colorsys
import json
import re
from collections import Counter
from pathlib import Path

GENERIC_FONTS = {"sans-serif", "serif", "monospace", "system-ui", "ui-sans-serif", "ui-monospace", "ui-serif",
                 "-apple-system", "blinkmacsystemfont", "segoe ui", "roboto", "helvetica", "arial", "inherit",
                 "sfmono-regular", "menlo", "consolas", "courier new", "apple color emoji", "segoe ui emoji",
                 "initial", "noto color emoji", "helvetica neue", "liberation mono", "monaco", "sf pro display",
                 "sf pro text", "sf mono", "segoe ui symbol", "cursive", "fantasy", "math", "emoji", "fangsong",
                 "ui-rounded", "courier", "times new roman", "georgia", "unset", "revert"}

LOGO_NAMES = re.compile(r"(^|[-_./])(logo|brand|wordmark|logotype|mark)([-_.]|$)", re.I)
LOGO_EXT = {".svg", ".png", ".webp", ".jpg", ".jpeg"}
SHOT_NAMES = re.compile(r"(screen|screenshot|shot|demo|hero|preview|ui|dashboard|app)", re.I)
SHOT_EXT = {".png", ".jpg", ".jpeg", ".webp"}
STYLE_EXT = {".css", ".scss", ".sass", ".less", ".html", ".vue", ".svelte"}
CONFIG_EXT = {".ts", ".js", ".mjs", ".cjs", ".json"}

# role -> name hints, most specific first
ROLE_HINTS: dict[str, tuple[str, ...]] = {
    "bg": ("bg", "background", "canvas", "page", "base"),
    "bg2": ("surface-2", "bg-2", "bg2", "surface-alt", "bg-subtle", "bg-alt", "wash"),
    "card": ("card", "surface", "panel", "surface-1", "paper"),
    "border": ("border", "line", "divider", "stroke", "hairline"),
    "text": ("text", "foreground", "ink", "fg"),
    "muted": ("muted-foreground", "text-muted", "muted", "text-secondary", "text-2", "subtle"),
    "accent": ("primary", "brand", "accent", "cta", "link", "action"),
    "highlight": ("gold", "highlight", "accent", "secondary", "tertiary"),
    "hero": ("hero", "navy", "brand", "ink"),
    "success": ("success", "ok", "positive", "green"),
    "warning": ("warning", "warn", "amber", "caution", "orange"),
    "danger": ("danger", "error", "destructive", "critical", "red"),
}
QUALIFIERS = ("dark", "hover", "active", "pressed", "light", "inverse", "disabled", "focus", "foreground", "fg",
              "soft", "strong", "subtle", "muted", "ring", "shadow", "glow", "border", "bg", "background", "text",
              "deep", "tint", "alpha", "overlay", "selection", "contrast", "on")
DARK_SCOPE = re.compile(r"(dark|night|black|midnight|contrast|prefers-color-scheme:\s*dark)", re.I)
ROOT_SCOPE = re.compile(r"^(:root|html|body|:host|@theme|\[data-theme=[\"']?light[\"']?\]|\.light)\b", re.I)


# ---------------------------------------------------------------- colour parsing

def _hex(r: float, g: float, b: float) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(max(0, min(255, round(v))) for v in (r, g, b)))


def parse_color(value: str) -> str | None:
    v = value.strip().rstrip(";").strip()
    v = re.split(r"\s*/\*", v)[0].strip()
    m = re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?", v)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return "#" + h.upper()
    m = re.fullmatch(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+).*\)", v)
    if m:
        return _hex(*(int(x) for x in m.groups()))
    m = re.fullmatch(r"(?:hsla?\()?\s*(-?[\d.]+)(?:deg)?[\s,]+([\d.]+)%[\s,]+([\d.]+)%\s*(?:[,/][^)]*)?\)?", v)
    if m:
        h, s, l = float(m.group(1)) % 360, float(m.group(2)) / 100, float(m.group(3)) / 100
        r, g, b = colorsys.hls_to_rgb(h / 360, l, s)
        return _hex(r * 255, g * 255, b * 255)
    return None


def _luma(h: str) -> float:
    r, g, b = (int(h[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _sat(h: str) -> float:
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
    mx, mn = max(r, g, b), min(r, g, b)
    return 0.0 if mx == 0 else (mx - mn) / mx


# ---------------------------------------------------------------- CSS scanning

def css_vars(text: str) -> list[tuple[str, str, str]]:
    """[(selector, var name, raw value)] with the innermost selector each var is declared under."""
    text = re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)), text, flags=re.S)
    out: list[tuple[str, str, str]] = []
    stack: list[str] = []
    i, start = 0, 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == "{":
            stack.append(" ".join(text[start:i].split(";")[-1].split()))
            start = i + 1
        elif c == "}":
            if stack:
                stack.pop()
            start = i + 1
        elif c == ";":
            decl = text[start:i]
            m = re.match(r"\s*--([a-zA-Z0-9_-]+)\s*:\s*(.+)$", decl, re.S)
            if m:
                scope = " ".join(stack) if stack else ":root"
                out.append((scope, m.group(1).lower(), " ".join(m.group(2).split())))
            start = i + 1
        i += 1
    return out


def _norm(var: str) -> str:
    return re.sub(r"^(color|colors|clr|c|theme|tw|ds|pw)-", "", var)


def _role_score(var: str, role: str) -> float:
    norm = _norm(var)
    hints = ROLE_HINTS[role]
    best = 0.0
    for idx, h in enumerate(hints):
        if norm == h:
            s = 3.0
        elif re.fullmatch(re.escape(h) + r"-(default|base|main|500|600|1|primary)", norm):
            s = 2.5
        elif norm.startswith(h + "-") or norm.endswith("-" + h):
            s = 1.5
        elif f"-{h}-" in norm:
            s = 1.0
        else:
            continue
        extra = [q for q in QUALIFIERS if re.search(rf"(^|-){q}(-|$)", norm) and q not in h.split("-")]
        if role in {"text", "muted"} and extra == ["foreground"]:
            extra = []
        s -= 1.3 * len(extra)
        if re.search(r"-\d{2,3}$", norm) and not h[-1].isdigit():
            s -= 1.0
        s += (len(hints) - idx) * 0.08
        best = max(best, s)
    return best


def _file_weight(rel: str) -> float:
    w = 0.0
    if re.search(r"(^|/)(index|globals?|app|main|theme|tokens|variables|base|styles?|tailwind)\.(css|scss|less)$", rel, re.I):
        w += 1.5
    if re.search(r"(^|/)src/", rel):
        w += 0.5
    if re.search(r"(^|/)(video|examples?|demos?|tests?|fixtures?|storybook|stories|emails?|docs?|mocks?|playground|vendor|legacy|archive)/", rel, re.I):
        w -= 3.0
    return w


def extract_brand(files: list[Path], root: Path) -> dict:
    """Best-effort brand tokens from CSS / Tailwind / theme files. Returns a dict for `brand:`."""
    cands: dict[str, list[tuple[float, str, str]]] = {r: [] for r in ROLE_HINTS}
    font_roles: dict[str, Counter] = {"display": Counter(), "body": Counter(), "mono": Counter()}
    fonts: Counter = Counter()
    for f in files:
        suf = f.suffix.lower()
        name = f.name.lower()
        if suf in CONFIG_EXT and not re.search(r"(tailwind|theme|tokens|colors|brand)", name):
            continue
        if suf not in STYLE_EXT and suf not in CONFIG_EXT:
            continue
        rel = f.relative_to(root).as_posix()
        fw = _file_weight(rel)
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")[:400_000]
        except OSError:
            continue
        if suf in STYLE_EXT:
            for scope, var, raw in css_vars(text):
                if DARK_SCOPE.search(scope):
                    continue
                if var.startswith("font"):
                    fam = _first_font(raw)
                    if fam:
                        role = "mono" if re.search(r"mono|code", var) else "display" if re.search(r"display|head|title", var) else "body" if re.search(r"body|sans|text|base", var) else ""
                        if role:
                            font_roles[role][fam] += 2 + fw
                    continue
                hx = parse_color(raw)
                if not hx:
                    continue
                scope_w = 2.0 if ROOT_SCOPE.search(scope.split(" ")[-1]) or ROOT_SCOPE.search(scope) else 0.0
                for role in ROLE_HINTS:
                    rs = _role_score(var, role)
                    if rs > 0.4:
                        cands[role].append((rs * 10 + scope_w + fw, hx, var))
        for fam in re.findall(r"font-family\s*:\s*([^;}{]+)", text, re.I):
            n = _first_font(fam)
            if n:
                fonts[n] += 1 + max(fw, 0)
        for key, arr in re.findall(r"['\"]?(\w+)['\"]?\s*:\s*\[([^\]]*)\]", text) if "fontFamily" in text else []:
            n = _first_font(arr)
            if n:
                role = "mono" if key == "mono" else "display" if key in {"display", "heading", "headings", "title"} else "body" if key in {"sans", "body", "base", "text"} else ""
                if role:
                    font_roles[role][n] += 3
                fonts[n] += 2

    colors: dict[str, str] = {}
    used_vars: set[str] = set()
    for role in ("bg", "text", "accent", "highlight", "card", "bg2", "border", "muted", "hero", "success", "warning", "danger"):
        ranked = sorted(cands[role], key=lambda x: -x[0])
        pick = next((c for c in ranked if c[2] not in used_vars or role == "hero"), None)
        if pick:
            colors[role] = pick[1]
            used_vars.add(pick[2])
    if "highlight" in colors and colors.get("highlight") == colors.get("accent"):
        colors.pop("highlight")
    if "bg" in colors and "text" in colors and abs(_luma(colors["bg"]) - _luma(colors["text"])) < 90:
        colors.pop("text")  # a wrong guess is worse than the theme default
    if "bg" in colors and "muted" in colors and abs(_luma(colors["bg"]) - _luma(colors["muted"])) < 60:
        colors.pop("muted")
    if "hero" in colors and "bg" in colors and abs(_luma(colors["hero"]) - _luma(colors["bg"])) < 80:
        colors.pop("hero")

    fam = [f for f, _ in fonts.most_common(8)]
    mono = _top(font_roles["mono"]) or next((f for f in fam if re.search(r"mono|code|courier", f, re.I)), "")
    sans = [f for f in fam if f != mono and not re.search(r"mono|code", f, re.I)]
    display = _top(font_roles["display"]) or (sans[0] if sans else "")
    body = _top(font_roles["body"]) or next((s for s in sans if s != display), display)
    out: dict = {}
    if colors:
        out["colors"] = colors
        if "bg" in colors and _luma(colors["bg"]) < 90:
            out["theme"] = "dark"
    font_out = {k: v for k, v in {"display": display, "body": body, "mono": mono}.items() if v}
    if font_out:
        out["fonts"] = font_out
    return out


def _first_font(value: str) -> str:
    for part in re.split(r",", value):
        n = part.strip().strip("'\"` ").strip()
        n = n.strip("'\"")
        if not n or n.lower() in GENERIC_FONTS or n.lower().startswith(("var(", "theme(")) or not re.match(r"[A-Za-z]", n):
            continue
        return n
    return ""


def _top(c: Counter) -> str:
    return c.most_common(1)[0][0] if c else ""


# ---------------------------------------------------------------- identity hints

def web_identity(files: list[Path], root: Path) -> dict:
    """Product name / tagline from a web app manifest, capacitor config or index.html <title>."""
    out: dict = {}
    shallow = sorted(files, key=lambda p: (len(p.parts), p.as_posix()))
    for f in shallow:
        if f.name in {"manifest.webmanifest", "site.webmanifest", "manifest.json"} and "public" in f.as_posix().lower() + "/public":
            try:
                d = json.loads(f.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(d, dict) and (d.get("name") or d.get("short_name")):
                out.setdefault("name", d.get("short_name") or d.get("name"))
                if d.get("description"):
                    out.setdefault("description", d["description"])
                out.setdefault("source", f.relative_to(root).as_posix())
                break
    for f in shallow:
        if f.name.lower() == "index.html" and not re.search(r"(node_modules|dist|build|test|fixture|example|video)", f.as_posix(), re.I):
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")[:50_000]
            except OSError:
                continue
            m = re.search(r"<title>\s*([^<]{2,160}?)\s*</title>", text, re.I)
            if m:
                title = " ".join(m.group(1).split())
                out["title"] = title
                out["title_source"] = f.relative_to(root).as_posix()
                parts = re.split(r"\s+[—–|·:-]\s+", title, maxsplit=1)
                out.setdefault("name", parts[0])
                if len(parts) > 1:
                    out.setdefault("tagline", parts[1])
                md = re.search(r'<meta\s+name=["\']description["\']\s+content=["\']([^"\']{10,300})', text, re.I)
                if md:
                    out.setdefault("description", md.group(1))
                break
    return out


# ---------------------------------------------------------------- assets

def find_logos(files: list[Path], root: Path) -> list[str]:
    cands = []
    for f in files:
        if f.suffix.lower() in LOGO_EXT and (LOGO_NAMES.search(f.stem) or f.stem.lower() in {"favicon", "icon", "app-icon"}):
            rel = f.relative_to(root).as_posix()
            score = 0
            score += 5 if "logo" in f.stem.lower() else 0
            score += 3 if f.suffix.lower() == ".svg" else 0
            score -= 4 if "favicon" in f.stem.lower() or "icon" in f.stem.lower() else 0
            score += 2 if re.search(r"(public|assets|static|brand|images|img)/", rel, re.I) else 0
            score -= 3 if re.search(r"(node_modules|test|fixture|example|video|demo)", rel, re.I) else 0
            cands.append((score, len(rel), rel))
    cands.sort(key=lambda x: (-x[0], x[1]))
    return [c[2] for c in cands[:5]]


def image_size(path: Path) -> tuple[int, int] | None:
    """(width, height) of a PNG / JPEG / WebP from its header, without an imaging library."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(64 * 1024)
    except OSError:
        return None
    if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
        return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        if head[12:16] == b"VP8X" and len(head) >= 30:
            return 1 + int.from_bytes(head[24:27], "little"), 1 + int.from_bytes(head[27:30], "little")
        if head[12:16] == b"VP8 " and len(head) >= 30:
            return int.from_bytes(head[26:28], "little") & 0x3FFF, int.from_bytes(head[28:30], "little") & 0x3FFF
        return None
    if head[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(head):
            if head[i] != 0xFF:
                i += 1
                continue
            marker = head[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                return int.from_bytes(head[i + 7:i + 9], "big"), int.from_bytes(head[i + 5:i + 7], "big")
            i += 2 + int.from_bytes(head[i + 2:i + 4], "big")
    return None


def find_screenshots(files: list[Path], root: Path) -> list[str]:
    out = []
    for f in files:
        if f.suffix.lower() not in SHOT_EXT:
            continue
        rel = f.relative_to(root).as_posix()
        if re.search(r"(node_modules|fixture|test|icons?/|favicon|logo|sprite|\.ad-maker|(^|/)_)", rel, re.I):
            continue
        in_docs = re.search(r"(^|/)(docs?|screenshots?|\.github|media|images|img|assets|public|marketing)/", rel, re.I)
        if in_docs or SHOT_NAMES.search(f.stem):
            try:
                size = f.stat().st_size
            except OSError:
                continue
            if size > 20_000:  # skip tiny icons
                rank = 0 if re.search(r"(^|/)screenshots?/", rel, re.I) else 1 if SHOT_NAMES.search(f.stem) else 2
                dims = image_size(f)
                if dims and dims[0] and (dims[1] / dims[0] > 1.5 or dims[0] < 600):
                    rank += 3  # full-page captures and small images last
                out.append((rank, -size, rel))
    out.sort()
    return [o[2] for o in out[:12]]


__all__ = ["extract_brand", "find_logos", "find_screenshots", "image_size", "web_identity", "parse_color", "css_vars"]
