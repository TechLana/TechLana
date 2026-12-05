"""DOM and content extraction.

Turns an untrusted HTML page into text *segments*, each tagged with where it
came from and whether a human would see it. Nothing is executed or fetched:
scripts are ignored, external stylesheets are not loaded.
"""

from __future__ import annotations

import html as html_lib
import re
import unicodedata
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Comment, Doctype, NavigableString, ProcessingInstruction, Tag
from bs4.element import CData, Declaration

# ---------------------------------------------------------------- normalisation

_INVISIBLE_CHARS = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e"
    "\u2060-\u2064\u2066-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]"
)
_WS = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Decode entities, apply NFKC, strip invisible characters, collapse whitespace."""
    if not text:
        return ""
    text = html_lib.unescape(text)
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE_CHARS.sub("", text)
    text = "".join(ch if unicodedata.category(ch)[0] != "C" or ch in "\t\n\r" else " " for ch in text)
    return _WS.sub(" ", text).strip()


# ---------------------------------------------------------------- CSS

_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_UNSUPPORTED_PSEUDO = re.compile(r"::|:(hover|focus|active|visited|before|after|focus-within|focus-visible|target)\b")


def _parse_declarations(text: str) -> dict[str, str]:
    decls: dict[str, str] = {}
    for part in text.split(";"):
        if ":" not in part:
            continue
        prop, _, value = part.partition(":")
        prop = prop.strip().lower()
        value = value.replace("!important", "").strip().lower()
        if prop and value:
            decls[prop] = value
    return decls


def _parse_stylesheet(css: str) -> list[tuple[str, dict[str, str]]]:
    """Very small CSS parser: selector lists and declarations; @media/@supports contents are flattened."""
    css = _CSS_COMMENT.sub("", css)
    rules: list[tuple[str, dict[str, str]]] = []
    i, n = 0, len(css)
    while i < n:
        brace = css.find("{", i)
        if brace == -1:
            break
        prelude = css[i:brace].strip()
        # find matching close brace
        depth, j = 1, brace + 1
        while j < n and depth:
            if css[j] == "{":
                depth += 1
            elif css[j] == "}":
                depth -= 1
            j += 1
        body = css[brace + 1 : j - 1]
        if prelude.startswith("@"):
            if prelude.lower().startswith(("@media", "@supports", "@layer", "@container")):
                rules.extend(_parse_stylesheet(body))
        elif prelude:
            rules.append((prelude, _parse_declarations(body)))
        i = j
    return rules


# ---------------------------------------------------------------- colours

_NAMED_COLOURS = {
    "white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0), "green": (0, 128, 0),
    "blue": (0, 0, 255), "yellow": (255, 255, 0), "gray": (128, 128, 128), "grey": (128, 128, 128),
    "silver": (192, 192, 192), "whitesmoke": (245, 245, 245), "snow": (255, 250, 250),
    "ivory": (255, 255, 240), "ghostwhite": (248, 248, 255), "azure": (240, 255, 255),
    "aliceblue": (240, 248, 255), "mintcream": (245, 255, 250), "floralwhite": (255, 250, 240),
    "seashell": (255, 245, 238), "linen": (250, 240, 230), "beige": (245, 245, 220),
    "navy": (0, 0, 128), "darkgray": (169, 169, 169), "lightgray": (211, 211, 211),
}
_HEX = re.compile(r"#([0-9a-f]{3,8})\b")
_RGB = re.compile(r"rgba?\(\s*([\d.]+%?)[\s,]+([\d.]+%?)[\s,]+([\d.]+%?)(?:[\s,/]+([\d.]+%?))?\s*\)")


def parse_colour(value: str | None) -> tuple[tuple[int, int, int], float] | None:
    """Return ((r, g, b), alpha) for the first colour in a CSS value, or None."""
    if not value:
        return None
    value = value.lower()
    if "transparent" in value:
        return (0, 0, 0), 0.0
    m = _HEX.search(value)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) in (6, 8):
            r, g, b = (int(h[k : k + 2], 16) for k in (0, 2, 4))
            a = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
            return (r, g, b), a
    m = _RGB.search(value)
    if m:
        def chan(s: str) -> int:
            return round(float(s[:-1]) * 2.55) if s.endswith("%") else int(float(s))
        a_raw = m.group(4)
        alpha = 1.0 if a_raw is None else (float(a_raw[:-1]) / 100 if a_raw.endswith("%") else float(a_raw))
        return (chan(m.group(1)), chan(m.group(2)), chan(m.group(3))), alpha
    for word in re.findall(r"[a-z]+", value):
        if word in _NAMED_COLOURS:
            return _NAMED_COLOURS[word], 1.0
    return None


def _luminance(rgb: tuple[int, int, int]) -> float:
    def lin(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# ---------------------------------------------------------------- hiding heuristics

_LENGTH = re.compile(r"(-?[\d.]+)\s*(px|em|rem|pt|%|vw|vh)?")


def _length_px(value: str | None) -> float | None:
    if not value:
        return None
    m = _LENGTH.search(value)
    if not m:
        return None
    try:
        num = float(m.group(1))
    except ValueError:
        return None
    unit = m.group(2) or "px"
    return num * {"px": 1, "pt": 1.33, "em": 16, "rem": 16, "%": 0.16, "vw": 10, "vh": 10}[unit]


def hiding_reason(tag: Tag, style: dict[str, str]) -> str | None:
    """Why this element (by itself) would be invisible to a human reader, or None."""
    name = tag.name
    if name in ("template", "noscript"):
        return "content is never rendered"
    if name in ("script", "style", "head", "title", "meta", "link"):
        return None
    if tag.has_attr("hidden"):
        return "hidden attribute"
    if name == "input" and str(tag.get("type", "")).lower() == "hidden":
        return "hidden input"
    display = style.get("display", "")
    if display.startswith("none"):
        return "display:none"
    if style.get("visibility", "").startswith(("hidden", "collapse")):
        return "visibility:hidden"
    opacity = style.get("opacity")
    if opacity is not None:
        try:
            if float(opacity.rstrip("%")) / (100 if opacity.endswith("%") else 1) <= 0.05:
                return "opacity:0"
        except ValueError:
            pass
    fs = _length_px(style.get("font-size"))
    if fs is not None and fs <= 1:
        return "zero/near-zero font size"
    clip = style.get("clip", "")
    if "rect(" in clip and re.search(r"rect\(\s*0[^)]*\b0", clip):
        return "clip:rect(0)"
    clip_path = style.get("clip-path", "")
    if re.search(r"inset\(\s*(50|100)%|circle\(\s*0|polygon\(\s*0", clip_path):
        return "clip-path"
    width, height = _length_px(style.get("width")), _length_px(style.get("height"))
    max_h = _length_px(style.get("max-height"))
    tiny = (width is not None and width <= 1) or (height is not None and height <= 1) or (max_h is not None and max_h <= 1)
    if tiny and (style.get("overflow", "").startswith("hidden") or width == 0 or height == 0 or max_h == 0):
        return "zero-size box"
    if style.get("position", "") in ("absolute", "fixed"):
        for side in ("left", "top", "right", "bottom"):
            px = _length_px(style.get(side))
            if px is not None and px <= -500:
                return f"off-screen ({side}:{style[side]})"
    indent = _length_px(style.get("text-indent"))
    if indent is not None and indent <= -500:
        return "off-screen (text-indent)"
    transform = style.get("transform", "")
    if re.search(r"scale[xy]?\(\s*0(\.0+)?\s*[,)]", transform):
        return "transform:scale(0)"
    m = re.search(r"translate[xy]?\(\s*(-[\d.]+px)", transform)
    if m and (_length_px(m.group(1)) or 0) <= -500:
        return "off-screen (transform)"
    colour = parse_colour(style.get("color"))
    if colour and colour[1] <= 0.05:
        return "transparent text"
    return None


# ---------------------------------------------------------------- segments

@dataclass
class Segment:
    where: str
    text: str
    hidden: bool  # True when a human reader would not see it as page text
    channel: str  # comment | hidden-element | attribute | meta | visible | title
    reasons: list[str] = field(default_factory=list)


_BLOCK_TAGS = {
    "p", "div", "li", "dd", "dt", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "section",
    "article", "aside", "header", "footer", "nav", "main", "blockquote", "pre", "figcaption",
    "caption", "label", "button", "a", "form", "ul", "ol", "dl", "table", "tr", "body", "html",
    "summary", "details", "legend", "fieldset", "option", "select", "textarea",
}
_SKIP_TEXT_TAGS = {"script", "style"}
_TEXT_ATTRS = ("alt", "title", "aria-label", "aria-description", "aria-roledescription", "placeholder", "value", "label", "summary", "content")


def describe(tag: Tag) -> str:
    parts = [tag.name]
    if tag.get("id"):
        parts.append(f'#{str(tag.get("id"))[:40]}')
    classes = tag.get("class") or []
    if isinstance(classes, str):
        classes = classes.split()
    for c in classes[:3]:
        parts.append(f".{c[:40]}")
    return "<" + "".join(parts) + ">"


class _StyleResolver:
    def __init__(self, soup: BeautifulSoup):
        self.styles: dict[int, dict[str, str]] = {}
        for style_tag in soup.find_all("style"):
            for selector, decls in _parse_stylesheet(style_tag.get_text()):
                for sel in selector.split(","):
                    sel = sel.strip()
                    if not sel or _UNSUPPORTED_PSEUDO.search(sel):
                        continue
                    try:
                        matches = soup.select(sel)
                    except Exception:
                        continue
                    for el in matches:
                        self.styles.setdefault(id(el), {}).update(decls)

    def own_style(self, tag: Tag) -> dict[str, str]:
        style = dict(self.styles.get(id(tag), {}))
        inline = tag.get("style")
        if isinstance(inline, str):
            style.update(_parse_declarations(inline))
        return style


def _background_of(style: dict[str, str]) -> tuple[tuple[int, int, int], float] | None:
    for key in ("background-color", "background"):
        if key in style:
            if key == "background" and "url(" in style[key] and not parse_colour(style[key].split("url(")[0]):
                return None
            c = parse_colour(style[key])
            if c:
                return c
    return None


def extract_segments(html: str) -> list[Segment]:
    soup = BeautifulSoup(html, "html.parser")
    resolver = _StyleResolver(soup)
    segments: list[Segment] = []

    # Comments (including conditional comments and CDATA)
    for node in soup.find_all(string=lambda s: isinstance(s, (Comment, CData, ProcessingInstruction, Declaration))):
        text = normalize_text(str(node))
        if text:
            segments.append(Segment("HTML comment", text, True, "comment", ["comment"]))

    # Walk elements, tracking inherited hiding and colours.
    groups: dict[int, Segment] = {}

    def walk(tag: Tag, hidden_by: list[str], hidden_root: Tag | None, colour, background) -> None:
        style = resolver.own_style(tag)
        reason = hiding_reason(tag, style)
        if reason and not hidden_by:
            hidden_root = tag
        reasons = hidden_by + ([f"{describe(tag)} {reason}"] if reason else [])

        own_colour = parse_colour(style.get("color"))
        if own_colour:
            colour = own_colour
        own_bg = _background_of(style)
        if own_bg and own_bg[1] > 0.5:
            background = own_bg
        if not reasons and own_colour and colour and background and colour[1] > 0.5:
            if contrast_ratio(colour[0], background[0]) < 1.3:
                reasons = [f"{describe(tag)} text colour matches background"]
                hidden_root = tag

        _scan_attributes(tag, reasons, segments)

        for child in tag.children:
            if isinstance(child, Tag):
                if child.name in _SKIP_TEXT_TAGS:
                    if child.name == "script" and "ld+json" in str(child.get("type", "")).lower():
                        text = normalize_text(child.get_text())
                        if text:
                            segments.append(Segment("<script type=ld+json>", text, True, "attribute", ["structured data"]))
                    continue
                walk(child, reasons, hidden_root, colour, background)
            elif isinstance(child, NavigableString) and not isinstance(child, (Comment, CData, ProcessingInstruction, Declaration, Doctype)):
                raw = str(child)
                if not raw.strip():
                    continue
                if tag.name == "title":
                    segments.append(Segment("<title>", normalize_text(raw), False, "title"))
                    continue
                if reasons:
                    anchor = hidden_root or tag
                    key = id(anchor)
                    if key not in groups:
                        groups[key] = Segment(f"hidden element: {reasons[0]}", "", True, "hidden-element", list(reasons))
                        segments.append(groups[key])
                else:
                    anchor = tag
                    while anchor.name not in _BLOCK_TAGS and isinstance(anchor.parent, Tag):
                        anchor = anchor.parent
                    key = id(anchor)
                    if key not in groups:
                        groups[key] = Segment(f"visible text in {describe(anchor)}", "", False, "visible")
                        segments.append(groups[key])
                seg = groups[key]
                seg.text = (seg.text + " " + raw) if seg.text else raw

    default_bg = ((255, 255, 255), 1.0)
    default_fg = ((0, 0, 0), 1.0)
    for top in soup.find_all(True, recursive=False):
        walk(top, [], None, default_fg, default_bg)

    for seg in segments:
        seg.text = normalize_text(seg.text)
    return [s for s in segments if s.text]


def _scan_attributes(tag: Tag, hidden_by: list[str], out: list[Segment]) -> None:
    if tag.name == "meta":
        content = tag.get("content")
        if isinstance(content, str) and content.strip():
            label = tag.get("name") or tag.get("property") or tag.get("http-equiv") or tag.get("itemprop") or "meta"
            out.append(Segment(f'<meta {str(label)[:40]}> content', normalize_text(content), True, "meta", ["meta tag"]))
        return
    for attr, value in tag.attrs.items():
        if isinstance(value, list):
            value = " ".join(value)
        if not isinstance(value, str):
            continue
        attr_l = attr.lower()
        if attr_l.startswith("data-") or attr_l in _TEXT_ATTRS:
            text = normalize_text(value)
            if len(text) < 4:
                continue
            if attr_l in ("value",) and tag.name not in ("input", "button", "option"):
                continue
            out.append(Segment(f"{attr_l} attribute on {describe(tag)}", text, True, "attribute", [f"{attr_l} attribute"]))
