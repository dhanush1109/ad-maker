"""Scan a project folder into a numbered fact pack.

Every fact carries an id (F001…) and its source (file and line or section), so a drafted
script can cite what each scene rests on, and the linter can flag numbers that came
from nowhere. With a `topic`, facts and source files mentioning it are ranked first, so
an ad about one feature is built from that feature's own docs, UI labels and constants.

Never read: secrets (.env, keys, credentials), dependency and build folders.
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import tokenize
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..timing import significant
from .brand import extract_brand, find_logos, find_screenshots, image_size, web_identity

SKIP_DIRS = {".git", "node_modules", "dist", "build", "out", ".next", ".nuxt", ".venv", "venv", "env", "__pycache__",
             ".pytest_cache", ".mypy_cache", "coverage", "vendor", "target", ".idea", ".vscode", "logs", ".ad-maker",
             ".turbo", ".cache", "site-packages", "bower_components", ".gradle", "Pods", ".terraform", "tmp", "temp"}
SECRET_FILE = re.compile(r"(^\.env|\.pem$|\.key$|\.p12$|\.pfx$|id_rsa|id_ed25519|credential|secret|service[-_]?account|"
                         r"\.keystore$|\.jks$|token|\.npmrc$|\.pypirc$|\.netrc$|\.htpasswd$)", re.I)
SECRET_VALUE = re.compile(r"(AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{30,}|sk-[A-Za-z0-9_\-]{20,}|ghp_[A-Za-z0-9]{30,}|"
                          r"xox[bpas]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}|"
                          r"\b[0-9a-f]{40,}\b)")
CODE_EXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".vue", ".svelte",
            ".swift", ".cs", ".dart", ".scala", ".ex", ".exs"}
UI_EXT = {".tsx", ".jsx", ".vue", ".svelte", ".html", ".dart", ".swift", ".kt"}
DOC_EXT = {".md", ".mdx", ".rst", ".txt", ".adoc"}
MAX_FILE = 600_000
GENERIC_NAMES = re.compile(r"^(app|my-?app|frontend|backend|web|client|server|api|site|website|project|monorepo|root|"
                           r"workspace|vite[_-].*|create-react-app|next-app|react-app|template|starter|untitled|test|demo)$", re.I)
DOC_FACTS_PER_FILE = 24


@dataclass
class Fact:
    id: str
    kind: str        # identity | readme | doc | ui | constant | docstring | command | changelog | commit
    text: str
    source: str
    score: float = 0.0


@dataclass
class FactPack:
    root: str
    name: str = ""
    description: str = ""
    url: str = ""
    tagline: str = ""
    topic: str = ""
    facts: list[Fact] = field(default_factory=list)
    brand: dict = field(default_factory=dict)
    logos: list[str] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "FactPack":
        d = json.loads(text)
        d["facts"] = [Fact(**f) for f in d.get("facts", [])]
        return cls(**d)

    def as_prompt(self) -> str:
        lines = [f"PROJECT: {self.name}", f"TAGLINE: {self.tagline}" if self.tagline else "",
                 f"DESCRIPTION: {self.description}" if self.description else "",
                 f"URL: {self.url}" if self.url else "", f"TOPIC: {self.topic}" if self.topic else "", "", "FACTS:"]
        lines += [f"{f.id} [{f.kind} · {f.source}] {f.text}" for f in self.facts]
        if self.screenshots:
            lines += ["", "SCREENSHOTS (real files; a `screenshot` scene may use one of these exact paths):"]
            for s in self.screenshots:
                dims = image_size(Path(self.root) / s)
                lines.append(f"- {s}" + (f" ({dims[0]}x{dims[1]})" if dims else ""))
        return "\n".join(x for x in lines if x is not None)

    def corpus(self) -> str:
        return "\n".join([self.name, self.tagline, self.description, self.url] + [f.text for f in self.facts])

    def ids(self) -> set[str]:
        return {f.id for f in self.facts}


def _redact(text: str) -> str:
    return SECRET_VALUE.sub("[redacted]", text)


def _walk(root: Path, limit: int = 20_000) -> list[Path]:
    out: list[Path] = []
    stack = [root]
    while stack and len(out) < limit:
        d = stack.pop()
        try:
            entries = sorted(d.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for p in entries:
            if p.is_symlink():
                continue
            if p.is_dir():
                if p.name not in SKIP_DIRS and not p.name.startswith("."):
                    stack.append(p)
                elif p.name in {".github"}:
                    stack.append(p)
            elif p.is_file() and not SECRET_FILE.search(p.name):
                out.append(p)
    return out


def _read(p: Path) -> str:
    try:
        if p.stat().st_size > MAX_FILE:
            return ""
        return p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _clean(s: str) -> str:
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)                 # images
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)             # links -> text
    s = re.sub(r"<[^>]+>", "", s)                              # html tags
    s = re.sub(r"[*_`]{1,3}", "", s)
    return " ".join(s.split()).strip()


# ---------------------------------------------------------------- manifests

def _manifest(root: Path) -> dict:
    info: dict = {}
    pj = root / "package.json"
    if pj.exists():
        try:
            d = json.loads(_read(pj))
            info.update({k: d.get(k) for k in ("name", "description", "homepage") if d.get(k)})
            if d.get("keywords"):
                info["keywords"] = d["keywords"]
        except json.JSONDecodeError:
            pass
    pp = root / "pyproject.toml"
    if pp.exists():
        try:
            import tomllib
            d = tomllib.loads(_read(pp))
            proj = d.get("project") or d.get("tool", {}).get("poetry", {})
            info.setdefault("name", proj.get("name"))
            info.setdefault("description", proj.get("description"))
            urls = proj.get("urls") or {}
            if urls:
                info.setdefault("homepage", urls.get("Homepage") or urls.get("homepage") or next(iter(urls.values())))
            if proj.get("keywords"):
                info.setdefault("keywords", proj.get("keywords"))
        except Exception:
            pass
    for name, pat in (("Cargo.toml", r'^description\s*=\s*"([^"]+)"'), ("setup.cfg", r"^description\s*=\s*(.+)$")):
        f = root / name
        if f.exists():
            m = re.search(pat, _read(f), re.M)
            if m:
                info.setdefault("description", m.group(1).strip())
    return {k: v for k, v in info.items() if v}


# ---------------------------------------------------------------- markdown

def _md_sections(text: str) -> list[tuple[str, list[str], list[str], list[str]]]:
    """[(heading, paragraphs, bullets, shell commands)] in document order."""
    out = []
    heading, paras, bullets, cmds, buf = "", [], [], [], []
    in_code, code_lang, code_buf = False, "", []

    def flush_para() -> None:
        if buf:
            p = _clean(" ".join(buf))
            if len(p) > 25:
                paras.append(p)
            buf.clear()

    def flush_section() -> None:
        flush_para()
        if heading or paras or bullets or cmds:
            out.append((heading, list(paras), list(bullets), list(cmds)))

    for line in text.splitlines():
        if line.strip().startswith("```"):
            if in_code:
                if code_lang in {"", "bash", "sh", "shell", "console", "zsh", "powershell", "ps1", "cmd"}:
                    for c in code_buf:
                        c = c.strip()
                        if c and not c.startswith("#") and len(c) < 120:
                            cmds.append(c.lstrip("$> ").strip())
                in_code, code_buf = False, []
            else:
                flush_para()
                in_code, code_lang = True, line.strip()[3:].strip().lower()
            continue
        if in_code:
            code_buf.append(line)
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            flush_section()
            heading, paras, bullets, cmds = _clean(m.group(2)), [], [], []
            continue
        b = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)", line)
        if b:
            flush_para()
            t = _clean(b.group(1))
            if 3 < len(t) < 240:
                bullets.append(t)
            continue
        if line.strip().startswith("|"):
            cells = [_clean(c) for c in line.strip().strip("|").split("|")]
            if cells and not all(set(c) <= set("-: ") for c in cells):
                row = " · ".join(c for c in cells if c)
                if 6 < len(row) < 240:
                    bullets.append(row)
            continue
        if not line.strip():
            flush_para()
            continue
        buf.append(line.strip())
    flush_section()
    return out


# ---------------------------------------------------------------- code

JSX_TEXT = re.compile(r">\s*([A-Za-z0-9₹$€£][^<>{}\n]{2,90}?)\s*<")
STR_LIT = re.compile(r"""(?<![\w])(["'`])((?:(?!\1)[^\\\n]){4,110})\1""")
CONST = re.compile(r"^\s*(?:export\s+)?(?:const\s+|final\s+|static\s+)?([A-Z][A-Z0-9_]{2,})\s*(?::\s*[\w\[\]<>, ]+)?\s*[:=]\s*"
                   r"(Decimal\(\s*['\"][\d.]+['\"]\s*\)|-?[\d][\d_]*(?:\.\d+)?|\"[^\"\n]{1,100}\"|'[^'\n]{1,100}')", re.M)
PY_DOC = re.compile(r'^\s*(?:"""|\'\'\')(.+?)(?:"""|\'\'\')', re.S)
TOP_COMMENT = re.compile(r"^\s*/\*\*?(.*?)\*/", re.S)


_JS_TOKENS = re.compile(r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|(//[^\n]*|/\*[\s\S]*?\*/)""")
_TRIPLE = ('"""', "'''")


def _blank(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)


def _strip_comments(text: str, suffix: str) -> str:
    """Comments and docstrings blanked to spaces (line numbers kept), so only real string literals remain."""
    if suffix == ".py":
        try:
            starts = [0]
            for ln in text.splitlines(keepends=True):
                starts.append(starts[-1] + len(ln))
            out = list(text)
            for tok in tokenize.generate_tokens(io.StringIO(text).readline):
                if tok.type == tokenize.COMMENT or (tok.type == tokenize.STRING and tok.string.lstrip("rbufRBUF").startswith(_TRIPLE)):
                    a = starts[tok.start[0] - 1] + tok.start[1]
                    b = starts[tok.end[0] - 1] + tok.end[1]
                    for i in range(a, min(b, len(out))):
                        if out[i] != "\n":
                            out[i] = " "
            return "".join(out)
        except (tokenize.TokenError, IndentationError, SyntaxError):
            text = re.sub(r"(\"\"\"|''')[\s\S]*?\1", lambda m: _blank(m.group(0)), text)
            return re.sub(r"(?m)^\s*#[^\n]*", lambda m: _blank(m.group(0)), text)
    if suffix in CODE_EXT or suffix in UI_EXT:
        return _JS_TOKENS.sub(lambda m: m.group(1) or _blank(m.group(2)), text)
    return text


def _looks_like_ui(s: str) -> bool:
    if not re.search(r"[A-Za-z]{3,}", s) or " " not in s.strip():
        return False
    if re.search(r"(https?://|\.(tsx?|jsx?|py|css|svg|png)\b|^[\w-]+(\s+[\w:/\[\]-]+-[\w\[\]/-]+){2,}|=>|\$\{|\bimport\b|\breturn\b|\bconst\b|::|\\n|%s|\{\d\})", s):
        return False
    if re.fullmatch(r"[a-z0-9:\[\]/.\-_ ]+", s) and s.count("-") >= 2:  # utility class lists
        return False
    letters = sum(c.isalpha() for c in s)
    return letters >= 0.5 * len(s)


def _code_facts(p: Path, rel: str, text: str) -> list[tuple[str, str, str]]:
    """[(kind, text, source)] from one source file."""
    out: list[tuple[str, str, str]] = []
    if p.suffix == ".py":
        m = PY_DOC.match(text)
        if m:
            doc = " ".join(m.group(1).split())[:420]
            if len(doc) > 30:
                out.append(("docstring", doc, f"{rel}:1"))
    else:
        m = TOP_COMMENT.match(text)
        if m:
            doc = " ".join(re.sub(r"^\s*\*\s?", "", m.group(1), flags=re.M).split())[:420]
            if len(doc) > 30:
                out.append(("docstring", doc, f"{rel}:1"))
    lines = text.splitlines()
    starts = [0]
    for ln in lines:
        starts.append(starts[-1] + len(ln) + 1)

    def line_of(pos: int) -> int:
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    for m in CONST.finditer(text):
        name, val = m.group(1), m.group(2)
        if name.isupper() and not re.search(r"(KEY|TOKEN|SECRET|PASSWORD|DSN|URL|URI|HOST|PATH)$", name):
            out.append(("constant", f"{name} = {val.strip()}", f"{rel}:{line_of(m.start())}"))
    seen: set[str] = set()
    if p.suffix in UI_EXT:
        for m in JSX_TEXT.finditer(text):
            s = " ".join(m.group(1).split())
            if _looks_like_ui(s) and s not in seen:
                seen.add(s)
                out.append(("ui", s, f"{rel}:{line_of(m.start())}"))
    for m in STR_LIT.finditer(_strip_comments(text, p.suffix.lower())):
        s = " ".join(m.group(2).split())
        if s in seen or not _looks_like_ui(s):
            continue
        if p.suffix not in UI_EXT and not re.search(r"[A-Z]", s[:1]):
            continue  # backend: keep only sentence-like messages
        seen.add(s)
        out.append(("ui", s, f"{rel}:{line_of(m.start())}"))
    return out


# ---------------------------------------------------------------- scoring

def _score(text: str, topic_tokens: list[str]) -> float:
    if not topic_tokens:
        return 0.0
    toks = significant(text)
    hits = sum(1 for t in toks if any(t == k or (len(k) > 4 and t.startswith(k[:-1])) for k in topic_tokens))
    return hits / (1 + 0.02 * len(toks))


def scan_project(path: str | Path, topic: str = "", budget_chars: int = 60_000, max_code_files: int = 14,
                 with_git: bool = True) -> FactPack:
    root = Path(path).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"not a folder: {root}")
    files = _walk(root)
    topic_tokens = significant(topic)
    manifest = _manifest(root)
    pack = FactPack(root=str(root), topic=topic)
    raw: list[tuple[str, str, str, float]] = []   # (kind, text, source, base priority)

    def add(kind: str, text: str, source: str, base: float) -> None:
        text = _redact(" ".join(str(text).split()))
        if len(text) >= 3:
            raw.append((kind, text, source, base))

    # identity
    readme = next((f for f in files if f.parent == root and re.match(r"readme(\.|$)", f.name, re.I)), None)
    readme_text = _read(readme) if readme else ""
    h1 = re.search(r"^#\s+(.+)$", readme_text, re.M)
    h1_name = _clean(h1.group(1)) if h1 else ""
    web = web_identity(files, root)
    man_name = str(manifest.get("name") or "")
    if GENERIC_NAMES.match(man_name):
        man_name = ""
    pack.name = next(n for n in (h1_name if 0 < len(h1_name) <= 40 else "", man_name, str(web.get("name") or ""), root.name) if n)
    pack.url = str(manifest.get("homepage") or "")
    pack.tagline = str(web.get("tagline") or "")
    if manifest.get("description"):
        pack.description = str(manifest["description"])
        add("identity", pack.description, "manifest", 10)
    if web.get("title"):
        add("identity", web["title"], f"{web['title_source']} <title>", 10)
    if web.get("description"):
        add("identity", web["description"], web.get("source") or web.get("title_source", "web"), 9)
        pack.description = pack.description or str(web["description"])
    if manifest.get("keywords"):
        add("identity", "Keywords: " + ", ".join(map(str, manifest["keywords"])), "manifest", 6)

    # README
    if readme_text:
        rel = readme.relative_to(root).as_posix()
        for i, (head, paras, bullets, cmds) in enumerate(_md_sections(readme_text)):
            src = f"{rel}#{head or 'intro'}"
            if i == 0 and paras and not pack.description:
                pack.description = paras[0][:300]
            for p in paras[:4]:
                add("readme", (f"{head}: " if head and i else "") + p[:500], src, 8 if i < 2 else 5)
            for b in bullets[:14]:
                add("readme", (f"{head}: " if head else "") + b, src, 7 if i < 3 else 5)
            for c in cmds[:4]:
                add("command", c, src, 4)
        if not pack.url:
            m = re.search(r"https?://(?!img\.shields|github\.com/[^/]+/[^/]+/(?:actions|workflows))[^\s)>\]\"']+", readme_text)
            if m:
                pack.url = m.group(0).rstrip(".,")

    # docs
    docs = [f for f in files if f.suffix.lower() in DOC_EXT and f != readme
            and not re.match(r"(license|licence|copying|notice|changelog|history|requirements|constraints|robots|cmakelists|"
                             r"third[-_]party|authors|code[-_]of[-_]conduct|security)", f.name, re.I)
            and not (f.suffix.lower() == ".txt" and not re.search(r"(^|/)docs?/", f.relative_to(root).as_posix(), re.I))]
    for d in docs[:300]:
        text = _read(d)
        if not text:
            continue
        rel = d.relative_to(root).as_posix()
        per_file: list[tuple[float, str, str]] = []
        for head, paras, bullets, _ in _md_sections(text)[:60]:
            src = f"{rel}#{head or 'intro'}"
            for t in [p[:450] for p in paras[:3]] + bullets[:10]:
                t = (f"{head}: " if head else "") + t
                per_file.append((_score(t + " " + src, topic_tokens), t, src))
        per_file.sort(key=lambda x: -x[0])  # stable: document order among equals
        for _, t, src in per_file[:DOC_FACTS_PER_FILE]:
            add("doc", t, src, 2)

    # changelog
    ch = next((f for f in files if re.match(r"(changelog|history|releases?)(\.|$)", f.name, re.I)), None)
    if ch:
        rel = ch.relative_to(root).as_posix()
        for head, paras, bullets, _ in _md_sections(_read(ch))[:4]:
            for b in (bullets + paras)[:8]:
                add("changelog", (f"{head}: " if head else "") + b, f"{rel}#{head}", 3)

    # topic-relevant source files: docstrings, constants, UI strings
    code = [f for f in files if f.suffix.lower() in CODE_EXT and not re.search(r"(\.min\.|\.d\.ts$|\.test\.|\.spec\.|_test\.|/tests?/|/__tests__/|/fixtures?/|/migrations?/)", f.as_posix(), re.I)]
    ranked: list[tuple[float, Path, str]] = []
    for f in code:
        text = _read(f)
        if not text:
            continue
        rel = f.relative_to(root).as_posix()
        path_hit = _score(rel.replace("/", " ").replace("_", " ").replace("-", " "), topic_tokens) * 4
        body_hit = _score(text[:200_000], topic_tokens) * 25 if topic_tokens else 0
        ui_bonus = 0.5 if f.suffix.lower() in UI_EXT else 0
        ranked.append((path_hit + body_hit + ui_bonus, f, text))
    ranked.sort(key=lambda x: -x[0])
    picked = [r for r in ranked if r[0] > 0.6][:max_code_files] if topic_tokens else ranked[: max(4, max_code_files // 3)]
    for rank_score, f, text in picked:
        rel = f.relative_to(root).as_posix()
        for kind, t, src in _code_facts(f, rel, text)[:60]:
            add(kind, t, src, 4 + min(rank_score, 6) * 0.5)

    # git history
    if with_git and (root / ".git").exists():
        try:
            log = subprocess.run(["git", "-C", str(root), "log", "-n", "60", "--no-merges", "--pretty=%h %s"],
                                 capture_output=True, text=True, timeout=15).stdout
            for line in log.splitlines():
                sha, _, msg = line.partition(" ")
                if msg and not re.match(r"(merge|wip|bump|chore\(deps\))", msg, re.I):
                    add("commit", msg, f"git {sha}", 1.5)
        except (OSError, subprocess.SubprocessError):
            pass

    # rank: base priority + topic relevance; dedupe; fill the budget
    seen: set[str] = set()
    scored = []
    for kind, text, src, base in raw:
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        rel = _score(text + " " + src, topic_tokens)
        scored.append((base + rel * 12, kind, text, src, rel))
    scored.sort(key=lambda x: -x[0])
    used = 0
    kept = []
    for s, kind, text, src, rel in scored:
        cost = len(text) + len(src) + 20
        if used + cost > budget_chars:
            continue
        used += cost
        kept.append((s, kind, text, src))
    order = {"identity": 0, "readme": 1, "doc": 2, "docstring": 3, "ui": 4, "constant": 5, "command": 6, "changelog": 7, "commit": 8}
    kept.sort(key=lambda x: (order.get(x[1], 9), -x[0]))
    pack.facts = [Fact(id=f"F{i + 1:03d}", kind=k, text=t, source=src, score=round(s, 2)) for i, (s, k, t, src) in enumerate(kept)]
    pack.brand = extract_brand(files, root)
    pack.logos = find_logos(files, root)
    pack.screenshots = find_screenshots(files, root)
    pack.stats = {"files_seen": len(files), "facts_found": len(scored), "facts_kept": len(pack.facts),
                  "facts_dropped_for_budget": len(scored) - len(pack.facts), "chars": used,
                  "code_files_used": [r[1].relative_to(root).as_posix() for r in picked]}
    return pack
