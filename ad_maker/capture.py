"""Screenshot real pages of a running app, and work out focus boxes for the screenshot layout.

    ad-maker capture http://localhost:5173/plan --out assets/plan.png --text "Recommended" --text "CY cut-off"

prints the image path plus a ready-to-paste `focus:` / `callouts:` block whose boxes sit on those
elements, as fractions of the image (what the screenshot layout expects).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

NO_MOTION = """*, *::before, *::after { animation-duration: 0s !important; animation-delay: 0s !important;
  transition: none !important; caret-color: transparent !important; scroll-behavior: auto !important; }"""


@dataclass
class Target:
    kind: str          # "text" or "selector"
    value: str


@dataclass
class Shot:
    path: Path
    width: int                     # image pixels
    height: int
    focus: list[dict] = field(default_factory=list)      # [{x,y,w,h}] fractions of the image
    callouts: list[dict] = field(default_factory=list)   # [{x,y,text}]
    missing: list[str] = field(default_factory=list)     # targets not found on the page

    def yaml(self, image: str | None = None) -> str:
        def row(d: dict) -> str:
            return "{" + ", ".join(f"{k}: {_yaml_value(v)}" for k, v in d.items()) + "}"
        lines = [f"image: {image or self.path.as_posix()}"]
        if self.focus:
            lines.append("focus: [" + ", ".join(row(f) for f in self.focus) + "]")
        if self.callouts:
            lines.append("callouts: [" + ", ".join(row(c) for c in self.callouts) + "]")
        return "\n".join(lines)


def _yaml_value(v) -> str:
    if isinstance(v, float):
        return f"{v:.3f}".rstrip("0").rstrip(".") if v else "0"
    s = str(v)
    return '"' + s.replace('"', '\\"') + '"' if re.search(r"[,:{}\[\]#&*!|>'\"%@`]", s) or s != s.strip() else s


def parse_viewport(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d{3,5})\s*[x×,]\s*(\d{3,5})\s*", text or "")
    if not m:
        raise ValueError(f"viewport must look like 1440x900, got {text!r}")
    return int(m.group(1)), int(m.group(2))


def to_url(target: str) -> str:
    if re.match(r"^[a-z][a-z0-9+.-]*://", target, re.I) or target.startswith("about:"):
        return target
    p = Path(target)
    if p.exists():
        return p.resolve().as_uri()
    return "http://" + target   # "localhost:5173/plan"


def _box_js() -> str:
    # page coordinates (document, not viewport) of an element, so full-page shots line up too
    return """el => { const r = el.getBoundingClientRect();
      return { x: r.left + window.scrollX, y: r.top + window.scrollY, w: r.width, h: r.height }; }"""


def _frac(box: dict, pad: float, page_w: float, page_h: float, origin: tuple[float, float] = (0, 0)) -> dict:
    x0 = max(0.0, box["x"] - pad - origin[0]); y0 = max(0.0, box["y"] - pad - origin[1])
    x1 = min(page_w, box["x"] + box["w"] + pad - origin[0]); y1 = min(page_h, box["y"] + box["h"] + pad - origin[1])
    r = lambda v: round(max(0.0, min(1.0, v)), 3)
    return {"x": r(x0 / page_w), "y": r(y0 / page_h), "w": r((x1 - x0) / page_w), "h": r((y1 - y0) / page_h)}


def capture(url: str, out: str | Path, *, viewport: str | tuple[int, int] = "1440x900", scale: float = 2.0,
            full_page: bool = False, targets: list[Target] | None = None, crop: bool = False, pad: int = 24,
            wait_for_text: str | None = None, clicks: list[str] | None = None, hide: list[str] | None = None,
            dark: bool = False, delay: float = 0.6, storage_state: str | None = None, timeout: float = 30.0,
            quality: int = 92) -> Shot:
    """Load `url`, settle it, and save one screenshot to `out`.

    With `crop`, the image is just the first target (plus `pad`); otherwise the whole viewport (or page) is kept
    and every target becomes a focus box and a callout pin on it.
    """
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

    vw, vh = parse_viewport(viewport) if isinstance(viewport, str) else viewport
    out = Path(out); out.parent.mkdir(parents=True, exist_ok=True)
    targets = targets or []
    if crop and not targets:
        raise ValueError("--crop needs a --text or --selector to crop to")
    ms = int(timeout * 1000)
    shot = Shot(path=out, width=0, height=0)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            ctx = browser.new_context(viewport={"width": vw, "height": vh}, device_scale_factor=scale,
                                      color_scheme="dark" if dark else "light", reduced_motion="reduce",
                                      storage_state=storage_state or None)
            page = ctx.new_page()
            page.set_default_timeout(ms)
            try:
                page.goto(to_url(url), wait_until="networkidle", timeout=ms)
            except PWTimeout:
                # apps that keep a socket or poll open never go idle; settle for "loaded"
                page.wait_for_load_state("load")
            page.add_style_tag(content=NO_MOTION)
            for c in clicks or []:
                _locate(page, Target("selector", c[1:]) if c.startswith("$") else Target("text", c)).click()
                page.wait_for_timeout(350)
            if wait_for_text:
                page.get_by_text(wait_for_text).first.wait_for(state="visible")
            if hide:
                page.add_style_tag(content=",".join(hide) + " { visibility: hidden !important; }")
            try:
                page.evaluate("document.fonts && document.fonts.ready")
            except Exception:
                pass
            page.wait_for_timeout(int(delay * 1000))

            boxes: list[tuple[Target, dict]] = []
            for t in targets:
                loc = _locate(page, t)
                try:
                    loc.wait_for(state="visible", timeout=min(ms, 5000))
                    boxes.append((t, loc.evaluate(_box_js())))
                except PWTimeout:
                    shot.missing.append(f"{t.kind} {t.value!r}")

            fmt = "jpeg" if out.suffix.lower() in (".jpg", ".jpeg") else "png"
            extra = {"quality": quality} if fmt == "jpeg" else {}
            if crop:
                if not boxes:
                    raise RuntimeError(f"nothing to crop: {', '.join(shot.missing)} not found")
                b = boxes[0][1]
                page_w, page_h = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.scrollHeight]")
                x0, y0 = max(0, b["x"] - pad), max(0, b["y"] - pad)
                clip = {"x": x0, "y": y0, "width": min(page_w, b["x"] + b["w"] + pad) - x0,
                        "height": min(page_h, b["y"] + b["h"] + pad) - y0}
                page.screenshot(path=str(out), type=fmt, clip=clip, full_page=True, animations="disabled", **extra)
                rest = [(t, bx) for t, bx in boxes[1:]
                        if bx["x"] >= x0 and bx["y"] >= y0 and bx["x"] + bx["w"] <= x0 + clip["width"]
                        and bx["y"] + bx["h"] <= y0 + clip["height"]]
                frame_w, frame_h, origin, focus_boxes = clip["width"], clip["height"], (x0, y0), rest
            else:
                page.screenshot(path=str(out), type=fmt, full_page=full_page, animations="disabled", **extra)
                if full_page:
                    frame_w, frame_h = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.scrollHeight]")
                    origin = (0, 0)
                else:
                    frame_w, frame_h = vw, vh
                    origin = page.evaluate("[window.scrollX, window.scrollY]")
                focus_boxes = boxes
            for t, b in focus_boxes:
                f = _frac(b, min(pad, 16), frame_w, frame_h, tuple(origin))
                if f["w"] <= 0 or f["h"] <= 0:
                    shot.missing.append(f"{t.kind} {t.value!r} (outside the image)")
                    continue
                shot.focus.append(f)
                right = f["x"] + f["w"]
                cx = right if right < 0.9 else f["x"]
                pin = {"x": round(cx, 3), "y": round(f["y"] + f["h"] / 2, 3)}
                if t.kind == "text":
                    pin["text"] = t.value
                shot.callouts.append(pin)
            ctx.close()
        finally:
            browser.close()

    from .scan.brand import image_size
    size = image_size(out)
    if size:
        shot.width, shot.height = size
    return shot


def _locate(page, t: Target):
    if t.kind == "selector":
        return page.locator(t.value).first
    return page.get_by_text(t.value, exact=False).first
