"""HTML -> normalized Article.

Steps: read title/breadcrumbs/dates -> drop scripts, nav, hidden text -> pick the main
container -> walk it into sections (by heading) of blocks (paragraph, list, table, code,
quote, image) -> add context around each screenshot -> hash the normalized content.

Everything on the page is untrusted text. Hidden elements are removed (a common place to
hide prompt injections), zero-width characters are stripped, sizes are capped, and
instruction-like phrases only set a flag; they are never acted on here.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

from ingestion.models import (
    PARSER_VERSION, Article, Block, Heading, ImageRef, ParseResult, Section, article_id_for,
)

MAX_TEXT_CHARS = 400_000
MAX_IMAGES = 100
MIN_WORDS = 10
CONTEXT_CHARS = 400
LINK_DENSITY_LIMIT = 0.6

_DROP_TAGS = ("script", "style", "noscript", "template", "iframe", "svg", "canvas", "object",
              "embed", "form", "button", "select", "textarea", "input", "nav", "aside",
              "dialog", "audio", "video", "map", "footer")
_MAIN_SELECTORS = ("[itemprop=articleBody]", ".article-body", ".article-content", "#article-body",
                   "article", "main", "[role=main]", "#main-content", "#content", ".content")
_TITLE_SELECTORS = ("article h1", "main h1", "[role=main] h1", ".article-title",
                    "[itemprop=headline]")
_BOILERPLATE_TOKENS = {"breadcrumb", "breadcrumbs", "sidebar", "related", "feedback", "share",
                       "social", "cookie", "cookies", "newsletter", "toc", "comments", "comment",
                       "vote", "helpful", "pagination", "advert", "ads", "navbar", "menu"}
_BREADCRUMB_SELECTORS = ("nav[aria-label*=breadcrumb i]", "[class*=breadcrumb]",
                         "[itemtype*=BreadcrumbList]")
_INLINE_TAGS = {"a", "span", "strong", "b", "em", "i", "u", "code", "small", "sub", "sup", "mark",
                "abbr", "kbd", "label", "time", "font", "cite", "q", "s", "del", "ins", "var",
                "samp", "bdi", "bdo", "wbr", "tt", "big"}
_BOILERPLATE_LINE = re.compile(
    r"^(was this (article|answer|page) helpful\??|did this answer your question\??|"
    r"yes|no|print|share|back to top|helpful|not helpful)$", re.I)
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(px|em|rem|%)?\s*(;|$)|"
    r"opacity\s*:\s*0(\.0+)?\s*(;|$)", re.I)
_INJECTION = re.compile(
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|prompts?|rules)|"
    r"disregard (all |any |the )?(previous|prior|above|earlier)|"
    r"reveal (your|the) (system )?(prompt|instructions)|system prompt\b", re.I)
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_WS = re.compile(r"\s+")
_PLACEHOLDER_IMG = re.compile(r"^(pixel|spacer|blank|clear|1x1|transparent)\.(gif|png)$", re.I)


def clean(text: str) -> str:
    text = text.translate(_ZERO_WIDTH).replace("\xa0", " ")
    return _WS.sub(" ", text).strip()


def _tokens(value: str) -> set[str]:
    return {t for t in re.split(r"[\s_\-]+", value.lower()) if t}


def _int(value: str | None) -> int | None:
    if not value:
        return None
    m = re.match(r"^\s*(\d+)\s*(px)?\s*$", value)
    return int(m.group(1)) if m else None


def _attr(node: LexborNode, name: str) -> str:
    return node.attributes.get(name) or ""


class _Walker:
    """Turns a cleaned container node into sections of blocks."""

    def __init__(self, base_url: str, title: str) -> None:
        self.base_url = base_url
        self.title = title
        self.title_skipped = False
        self.sections: list[Section] = [Section(heading=None, level=0, path=[])]
        self.stack: list[tuple[int, str]] = []
        self.chars = 0
        self.truncated = False
        self.image_urls: set[str] = set()
        self.image_count = 0

    # --- building ---
    def add(self, block: Block) -> None:
        if self.chars > MAX_TEXT_CHARS:
            self.truncated = True
            return
        self.chars += len(block.text) + sum(map(len, block.items)) + sum(
            len(c) for r in block.rows for c in r)
        self.sections[-1].blocks.append(block)

    def heading(self, level: int, text: str) -> None:
        text = text.strip(" \u00b6#")
        if not text:
            return
        if level == 1 and not self.title_skipped and text.lower() == self.title.lower():
            self.title_skipped = True  # the page title is metadata, not a section
            return
        while self.stack and self.stack[-1][0] >= level:
            self.stack.pop()
        self.stack.append((level, text))
        self.sections.append(Section(heading=text, level=level, path=[t for _, t in self.stack]))

    def paragraph(self, text: str) -> None:
        text = clean(text)
        if text and not _BOILERPLATE_LINE.match(text):
            self.add(Block(kind="paragraph", text=text))

    # --- text helpers ---
    def inline_text(self, node: LexborNode, skip: tuple[str, ...] = ()) -> str:
        parts: list[str] = []

        def rec(n: LexborNode) -> None:
            c = n.child
            while c is not None:
                tag = c.tag
                if tag == "-text":
                    parts.append(c.text_content or "")
                elif tag in ("-comment", "img") or tag in skip:
                    pass
                elif tag in ("br", "wbr"):
                    parts.append(" ")
                else:
                    if tag not in _INLINE_TAGS:
                        parts.append(" ")
                    rec(c)
                    if tag not in _INLINE_TAGS:
                        parts.append(" ")
                c = c.next

        rec(node)
        return clean("".join(parts))

    def image(self, node: LexborNode) -> Block | None:
        if self.image_count >= MAX_IMAGES:
            return None
        src = ""
        for name in ("data-src", "data-original", "data-lazy-src", "src"):
            val = _attr(node, name).strip()
            if val and not val.startswith("data:"):
                src = val
                break
        if not src:
            src = self._from_srcset(_attr(node, "srcset") or _attr(node, "data-srcset"))
        if not src:
            return None
        url = urljoin(self.base_url, src)
        if urlsplit(url).scheme not in ("http", "https"):
            return None
        width, height = _int(_attr(node, "width")), _int(_attr(node, "height"))
        if (width is not None and width <= 2) or (height is not None and height <= 2):
            return None
        if _PLACEHOLDER_IMG.match(urlsplit(url).path.rsplit("/", 1)[-1]):
            return None
        if url in self.image_urls:
            return None
        self.image_urls.add(url)
        self.image_count += 1
        ref = ImageRef(image_id=hashlib.sha1(url.encode()).hexdigest()[:12], url=url,
                       alt=clean(_attr(node, "alt")), title=clean(_attr(node, "title")),
                       width=width, height=height)
        return Block(kind="image", image=ref)

    @staticmethod
    def _from_srcset(srcset: str) -> str:
        best, best_w = "", -1
        for cand in srcset.split(","):
            bits = cand.strip().split()
            if not bits:
                continue
            m = re.match(r"^(\d+)w$", bits[1]) if len(bits) > 1 else None
            w = int(m.group(1)) if m else 0
            if w > best_w:
                best, best_w = bits[0], w
        return best

    def images_in(self, node: LexborNode) -> None:
        for img in node.css("img"):
            block = self.image(img)
            if block:
                self.add(block)

    # --- structural walk ---
    def walk(self, node: LexborNode) -> None:
        buf: list[str] = []

        def flush() -> None:
            if buf:
                self.paragraph("".join(buf))
                buf.clear()

        child = node.child
        while child is not None:
            tag = child.tag
            if tag == "-text":
                buf.append(child.text_content or "")
            elif tag == "-comment":
                pass
            elif tag in ("br", "wbr"):
                buf.append(" ")
            elif tag in _INLINE_TAGS and not child.css_first("img"):
                buf.append(self.inline_text(child))
            elif tag == "img":
                flush()
                block = self.image(child)
                if block:
                    self.add(block)
            elif tag and len(tag) == 2 and tag[0] == "h" and tag[1] in "123456":
                flush()
                self.heading(int(tag[1]), self.inline_text(child))
                self.images_in(child)
            elif tag in ("ul", "ol"):
                flush()
                self.list_block(child)
            elif tag == "dl":
                flush()
                self.definition_list(child)
            elif tag == "table":
                flush()
                self.table_block(child)
            elif tag == "pre":
                flush()
                code = (child.text(deep=True, strip=False) or "").strip("\n")
                code = code.translate(_ZERO_WIDTH)
                if code.strip():
                    self.add(Block(kind="code", text=code))
            elif tag == "blockquote":
                flush()
                text = self.inline_text(child)
                if text:
                    self.add(Block(kind="quote", text=text))
                self.images_in(child)
            elif tag == "figure":
                flush()
                self.figure(child)
            elif tag == "hr":
                flush()
            else:  # div, section, p, span-with-images, custom elements...
                flush()
                self.walk(child)
            child = child.next
        flush()

    def figure(self, node: LexborNode) -> None:
        caption_node = node.css_first("figcaption")
        caption = self.inline_text(caption_node) if caption_node else ""
        added = 0
        for img in node.css("img"):
            block = self.image(img)
            if block and block.image:
                block.image.caption = caption
                self.add(block)
                added += 1
        if caption and not added:
            self.add(Block(kind="paragraph", text=caption))

    def list_block(self, node: LexborNode) -> None:
        items: list[str] = []
        pictures: list[Block] = []

        def rec(lst: LexborNode, depth: int) -> None:
            li = lst.child
            while li is not None:
                if li.tag == "li":
                    text = self.inline_text(li, skip=("ul", "ol"))
                    if text:
                        items.append("  " * depth + text)
                    for img in li.css("img"):
                        if _inside_nested_list(img, li):
                            continue
                        block = self.image(img)
                        if block and block.image:
                            block.image.context_before = text  # the step the screenshot belongs to
                            pictures.append(block)
                    for sub in (c for c in _children(li) if c.tag in ("ul", "ol")):
                        rec(sub, depth + 1)
                li = li.next

        rec(node, 0)
        if items:
            self.add(Block(kind="list", ordered=node.tag == "ol", items=items))
        for block in pictures:
            self.add(block)

    def definition_list(self, node: LexborNode) -> None:
        items: list[str] = []
        term = ""
        for c in _children(node):
            if c.tag == "dt":
                term = self.inline_text(c)
            elif c.tag == "dd":
                items.append(f"{term}: {self.inline_text(c)}".strip(": "))
        if items:
            self.add(Block(kind="list", ordered=False, items=items))

    def table_block(self, node: LexborNode) -> None:
        rows: list[list[str]] = []
        header: list[str] = []
        for tr in node.css("tr"):
            cells = [self.inline_text(c) for c in _children(tr) if c.tag in ("th", "td")]
            if not any(cells):
                continue
            only_th = all(c.tag == "th" for c in _children(tr) if c.tag in ("th", "td"))
            if not header and only_th:
                header = cells
            else:
                rows.append(cells)
        if header or rows:
            self.add(Block(kind="table", header=header, rows=rows))
        self.images_in(node)


def _children(node: LexborNode) -> list[LexborNode]:
    out, c = [], node.child
    while c is not None:
        if c.tag not in ("-text", "-comment"):
            out.append(c)
        c = c.next
    return out


def _inside_nested_list(img: LexborNode, li: LexborNode) -> bool:
    p = img.parent
    while p is not None and p.mem_id != li.mem_id:
        if p.tag in ("ul", "ol"):
            return True
        p = p.parent
    return False


def _remove(nodes: list[LexborNode]) -> None:
    """Decompose only outermost nodes (children go with their parent)."""
    ids = {n.mem_id for n in nodes}
    for n in nodes:
        p, nested = n.parent, False
        while p is not None:
            if p.mem_id in ids:
                nested = True
                break
            p = p.parent
        if not nested:
            n.decompose()


def _ancestor_tags(node: LexborNode) -> set[str]:
    tags, p = set(), node.parent
    while p is not None:
        if p.tag:
            tags.add(p.tag)
        p = p.parent
    return tags


def _meta(tree: LexborHTMLParser, *names: str) -> str:
    for name in names:
        node = tree.css_first(f'meta[property="{name}"], meta[name="{name}"]')
        if node and _attr(node, "content").strip():
            return clean(_attr(node, "content"))
    return ""


def _json_ld(tree: LexborHTMLParser) -> list[dict]:
    out: list[dict] = []
    for node in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(node.text(deep=True, strip=False) or "")
        except ValueError:
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                out.append(item)
                if isinstance(item.get("@graph"), list):
                    stack.extend(item["@graph"])
    return out


def _breadcrumbs(tree: LexborHTMLParser, ld: list[dict]) -> list[str]:
    for item in ld:
        if item.get("@type") == "BreadcrumbList" and isinstance(item.get("itemListElement"), list):
            names = []
            for el in sorted((e for e in item["itemListElement"] if isinstance(e, dict)),
                             key=lambda e: e.get("position") or 0):
                item_obj = el.get("item")
                name = el.get("name") or (item_obj.get("name") if isinstance(item_obj, dict) else None)
                if name:
                    names.append(clean(str(name)))
            if names:
                return names
    for sel in _BREADCRUMB_SELECTORS:
        node = tree.css_first(sel)
        if node is None:
            continue
        crumbs = [clean(li.text(deep=True, separator=" ", strip=True)) for li in node.css("li")]
        if not crumbs:
            crumbs = [clean(a.text(deep=True, strip=True)) for a in node.css("a")]
        crumbs = [c for c in crumbs if c]
        if crumbs:
            return crumbs
    return []


def _hidden(node: LexborNode) -> bool:
    attrs = node.attributes
    if "hidden" in attrs or (attrs.get("aria-hidden") or "").lower() == "true":
        return True
    return bool(_HIDDEN_STYLE.search(attrs.get("style") or ""))


def _word_count(blocks: list[Block], headings: list[Heading]) -> int:
    n = sum(len(h.text.split()) for h in headings)
    for b in blocks:
        n += len(b.text.split()) + sum(len(i.split()) for i in b.items)
        n += sum(len(c.split()) for c in b.header) + sum(len(c.split()) for r in b.rows for c in r)
    return n


def _summary(block: Block) -> str:
    if block.kind == "list":
        return "; ".join(i.strip() for i in block.items)
    if block.kind == "table":
        return " | ".join(block.header) if block.header else " | ".join(block.rows[0] if block.rows else [])
    return block.text


def _add_image_context(sections: list[Section]) -> None:
    flat = [(s, b) for s in sections for b in s.blocks]
    for i, (section, block) in enumerate(flat):
        if block.kind != "image" or block.image is None:
            continue
        block.image.section = section.path
        before = next((_summary(b) for _, b in reversed(flat[:i]) if b.kind != "image"), "")
        after = next((_summary(b) for _, b in flat[i + 1:] if b.kind != "image"), "")
        block.image.context_before = (block.image.context_before or before)[-CONTEXT_CHARS:]
        block.image.context_after = after[:CONTEXT_CHARS]


def parse_page(html: str, *, url: str, base_url: str | None = None,
               sitemap_lastmod: datetime | None = None,
               fetched_at: datetime | None = None) -> ParseResult:
    base = base_url or url
    tree = LexborHTMLParser(html)
    if tree.body is None:
        return ParseResult(kind="thin", reason="no <body>")

    # 1. metadata, read before anything is stripped
    ld = _json_ld(tree)
    crumbs = _breadcrumbs(tree, ld)
    title = ""
    for sel in _TITLE_SELECTORS:
        node = tree.css_first(sel)
        if node and clean(node.text(deep=True, separator=" ", strip=True)):
            title = clean(node.text(deep=True, separator=" ", strip=True))
            break
    if not title:
        title = _meta(tree, "og:title", "twitter:title")
    if not title:
        h1 = tree.css_first("h1")
        title = clean(h1.text(deep=True, separator=" ", strip=True)) if h1 else ""
    if not title:
        t = tree.css_first("title")
        title = clean((t.text(strip=True) if t else "").split(" | ")[0])
    modified = _meta(tree, "article:modified_time", "og:updated_time") or next(
        (str(i["dateModified"]) for i in ld if i.get("dateModified")), "") or None
    canon_node = tree.css_first('link[rel="canonical"]')
    canonical = _attr(canon_node, "href").strip() if canon_node else ""
    canonical = urljoin(base, canonical) if canonical else None

    # 2. strip boilerplate and hidden content
    tree.strip_tags(["script", "style", "noscript", "template"])
    doomed = [n for n in tree.css("*") if n.tag in _DROP_TAGS]
    doomed += [h for h in tree.css("header") if not ({"article", "main"} & _ancestor_tags(h))]
    doomed += [n for n in tree.css("*") if n.tag not in ("html", "body", "head") and _hidden(n)]
    _remove(doomed)

    # 3. main container
    container = None
    for sel in _MAIN_SELECTORS:
        for cand in tree.css(sel):
            if len(clean(cand.text(deep=True, separator=" ", strip=True)).split()) >= MIN_WORDS:
                container = cand
                break
        if container is not None:
            break
    container = container or tree.body

    # 4. class/id boilerplate inside the container; never remove a wrapper that holds the content
    marked: list[LexborNode] = []
    for n in container.css("*"):
        if n.tag in ("html", "body", "article", "main", "h1", "h2", "h3", "p", "li", "td", "img"):
            continue
        toks = _tokens(_attr(n, "class")) | _tokens(_attr(n, "id"))
        if toks & _BOILERPLATE_TOKENS and not (n.css_first("h1") or n.css_first("article")
                                               or n.css_first("main")):
            marked.append(n)
    _remove(marked)

    # 5. walk into sections
    walker = _Walker(base, title)
    walker.walk(container)
    sections = [s for s in walker.sections if s.blocks or s.heading]
    blocks = [b for s in sections for b in s.blocks]
    headings = [Heading(level=s.level, text=s.heading) for s in sections if s.heading]
    if not title:
        title = headings[0].text if headings else (crumbs[-1] if crumbs else "")
    words = _word_count(blocks, headings)
    images = [b.image for b in blocks if b.kind == "image" and b.image]
    if words < MIN_WORDS and not images:
        return ParseResult(kind="thin", reason=f"thin content ({words} words, no images)")
    total_text = len(clean(container.text(deep=True, separator=" ", strip=True)))
    link_text = sum(len(clean(a.text(deep=True, strip=True))) for a in container.css("a"))
    if total_text and link_text / total_text > LINK_DENSITY_LIMIT and words < 400:
        return ParseResult(kind="thin", reason="listing page (mostly links)")
    if not title:
        return ParseResult(kind="thin", reason="no title found")

    _add_image_context(sections)
    if crumbs and crumbs[-1].lower() == title.lower():
        crumbs = crumbs[:-1]
    same_host = bool(canonical) and (urlsplit(canonical or "").hostname or "").lower() == (
        urlsplit(url).hostname or "").lower()
    canonical = canonical if same_host else None

    all_text = " ".join([title] + [b.text for b in blocks] + [i for b in blocks for i in b.items])
    content = {"title": title, "breadcrumbs": crumbs,
               "sections": [s.model_dump(mode="json") for s in sections]}
    digest = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False,
                                       separators=(",", ":")).encode("utf-8")).hexdigest()
    article = Article(
        parser_version=PARSER_VERSION, article_id=article_id_for(url), url=url,
        canonical_url=canonical, title=title, breadcrumbs=crumbs,
        sitemap_lastmod=sitemap_lastmod, page_modified=modified,
        fetched_at=fetched_at or datetime.now().astimezone(), content_hash=digest,
        word_count=words, truncated=walker.truncated,
        injection_suspected=bool(_INJECTION.search(all_text)),
        headings=headings, sections=sections, images=images)
    return ParseResult(kind="article", article=article)
