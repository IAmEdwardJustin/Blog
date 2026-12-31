#!/usr/bin/env python3
"""Compile the Markdown posts into a deploy-ready static site.

Only Python's standard library and the `markdown` package are used.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import re
import shutil
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

try:
    import markdown
except ImportError as exc:  # pragma: no cover - friendly setup error
    raise SystemExit(
        "缺少 markdown 依赖。请先运行：python -m pip install -r requirements.txt"
    ) from exc


# ---------------------------------------------------------------------------
# Site configuration — edit these values to make the blog your own.
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
POSTS_DIR = BASE_DIR / "posts"
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"
DIST_DIR = BASE_DIR / "dist"

SITE_NAME = "Edward's Notes"
SITE_TAGLINE = "ISLAND NOTES"
SITE_DESCRIPTION = "你好，我是 Edward，现居成都，大概是个习惯把理性与浪漫摆在同一张书桌上的人。"
AUTHOR = "Edward"
SITE_LANGUAGE = "zh-CN"
SITE_URL = "https://edwardjustin.com"

TOKEN_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
FRONT_MATTER_RE = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
SLUG_RE = re.compile(r"[^\w\u3400-\u9fff-]+", re.UNICODE)


class BuildError(RuntimeError):
    """A readable error raised when a post cannot be compiled."""


@dataclass
class Post:
    source: Path
    slug: str
    title: str
    published: date
    tags: list[str]
    summary: str
    cover: str
    draft: bool
    content: str
    body_html: str = ""
    toc_html: str = ""
    reading_minutes: int = 1
    word_count: int = 0

    @property
    def date_iso(self) -> str:
        return self.published.isoformat()

    @property
    def date_pretty(self) -> str:
        return f"{self.published.year} 年 {self.published.month} 月 {self.published.day} 日"

    @property
    def date_short(self) -> str:
        return self.published.strftime("%b %d").upper()

    @property
    def reading_label(self) -> str:
        return f"{self.reading_minutes} 分钟阅读"


@dataclass
class BuildResult:
    posts: int
    drafts: int
    words: int
    files: int
    seconds: float
    output: Path


def sanitize_slug(value: str) -> str:
    """Return a filesystem/URL friendly slug while keeping CJK characters."""

    value = (value or "").strip().lower()
    value = SLUG_RE.sub("-", value)
    value = re.sub(r"-{2,}", "-", value).strip("-._")
    return value[:80]


def _clean_scalar(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        if value[0] == '"':
            try:
                return str(json.loads(value))
            except (ValueError, TypeError):
                pass
        return value[1:-1]
    return value


def _parse_bool(value: object, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "是"}
    return default


def parse_front_matter(text: str) -> tuple[dict[str, object], str]:
    """Parse the small YAML subset used by the posts.

    Supports scalar values, inline lists (``[a, b]``), and indented ``- item``
    lists. It intentionally has no external YAML dependency.
    """

    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    match = FRONT_MATTER_RE.match(text)
    if not match:
        return {}, text

    header = match.group(1)
    body = text[match.end() :].lstrip("\n")
    data: dict[str, object] = {}
    list_key: str | None = None

    for raw_line in header.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if raw_line.startswith((" ", "\t")) and raw_line.lstrip().startswith("- "):
            if list_key:
                values = data.setdefault(list_key, [])
                if isinstance(values, list):
                    values.append(_clean_scalar(raw_line.lstrip()[2:]))
            continue

        key_match = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", raw_line)
        if not key_match:
            continue
        key = key_match.group(1).lower()
        raw_value = key_match.group(2).strip()
        list_key = None

        if not raw_value:
            data[key] = []
            list_key = key
            continue
        if raw_value.startswith("[") and raw_value.endswith("]"):
            inner = raw_value[1:-1].strip()
            items = []
            if inner:
                try:
                    parsed = json.loads(raw_value)
                    if isinstance(parsed, list):
                        items = [str(item).strip() for item in parsed]
                except (ValueError, TypeError):
                    items = [
                        _clean_scalar(part)
                        for part in re.split(r"[,，]", inner)
                        if _clean_scalar(part)
                    ]
            data[key] = items
            continue
        data[key] = _clean_scalar(raw_value)

    return data, body


def _parse_date(value: object, fallback: date) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        raw = value.strip()
        if len(raw) >= 10:
            try:
                return date.fromisoformat(raw[:10])
            except ValueError:
                pass
        for fmt in ("%Y/%m/%d", "%Y.%m.%d", "%Y%m%d"):
            try:
                return datetime.strptime(raw, fmt).date()
            except ValueError:
                continue
    return fallback


def strip_markdown(text: str) -> str:
    """Create readable plain text for summaries, counts, and meta tags."""

    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"^[ \t]{0,3}#{1,6}[ \t]*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^[ \t]*>[ \t]?", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_~>#|]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def count_words(text: str) -> int:
    plain = strip_markdown(text)
    cjk = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", plain))
    latin = len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", plain))
    return cjk + latin


def estimate_reading_minutes(word_count: int, text: str) -> int:
    cjk = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", strip_markdown(text)))
    latin = max(0, word_count - cjk)
    minutes = math.ceil(cjk / 380 + latin / 220)
    return max(1, minutes)


def post_from_payload(payload: dict[str, object]) -> Post:
    """Build a transient Post for the Studio's live preview."""

    title = str(payload.get("title") or "未命名文章").strip()
    slug = sanitize_slug(str(payload.get("slug") or "preview")) or "preview"
    tags_raw = payload.get("tags") or []
    if isinstance(tags_raw, str):
        tags = [part.strip() for part in re.split(r"[,，]", tags_raw) if part.strip()]
    elif isinstance(tags_raw, list):
        tags = [str(part).strip() for part in tags_raw if str(part).strip()]
    else:
        tags = []
    content = str(payload.get("content") or "")
    word_count = count_words(content)
    summary = str(payload.get("summary") or "").strip() or make_summary(content)
    post = Post(
        source=POSTS_DIR / "preview.md",
        slug=slug,
        title=title,
        published=_parse_date(payload.get("date"), date.today()),
        tags=tags,
        summary=summary,
        cover=str(payload.get("cover") or "").strip(),
        draft=_parse_bool(payload.get("draft"), True),
        content=content,
        reading_minutes=estimate_reading_minutes(word_count, content),
        word_count=word_count,
    )
    return post


def read_post(path: Path) -> Post:
    try:
        raw = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise BuildError(f"{path.name}: 不是 UTF-8 编码") from exc

    meta, body = parse_front_matter(raw)
    stem = path.stem
    filename_match = re.match(r"^(\d{4}-\d{2}-\d{2})[-_](.+)$", stem)
    file_date = _parse_date(filename_match.group(1) if filename_match else None, date.today())
    published = _parse_date(meta.get("date"), file_date)
    raw_slug = str(meta.get("slug") or (filename_match.group(2) if filename_match else stem))
    slug = sanitize_slug(raw_slug)
    if not slug:
        slug = f"post-{published.isoformat()}"

    heading_match = re.search(r"^#\s+(.+)$", body, flags=re.MULTILINE)
    fallback_title = heading_match.group(1).strip() if heading_match else slug.replace("-", " ")
    title = str(meta.get("title") or fallback_title).strip() or "未命名文章"
    if heading_match and not meta.get("title"):
        body = re.sub(r"^#\s+.+\n?", "", body, count=1, flags=re.MULTILINE).lstrip("\n")

    tags_value = meta.get("tags") or []
    if isinstance(tags_value, str):
        tags = [part.strip() for part in re.split(r"[,，]", tags_value) if part.strip()]
    else:
        tags = [str(part).strip() for part in tags_value if str(part).strip()]

    content = body.strip()
    word_count = count_words(content)
    summary = str(meta.get("summary") or "").strip() or make_summary(content)
    return Post(
        source=path,
        slug=slug,
        title=title,
        published=published,
        tags=tags,
        summary=summary,
        cover=str(meta.get("cover") or "").strip(),
        draft=_parse_bool(meta.get("draft"), False),
        content=content,
        reading_minutes=estimate_reading_minutes(word_count, content),
        word_count=word_count,
    )


def make_summary(content: str, limit: int = 120) -> str:
    plain = strip_markdown(content)
    if not plain:
        return "这篇手记还在生长中。"
    if len(plain) <= limit:
        return plain
    return plain[:limit].rstrip("，,。.;； ") + "……"


def load_posts(include_drafts: bool = True) -> tuple[list[Post], int]:
    if not POSTS_DIR.exists():
        raise BuildError(f"找不到文章目录：{POSTS_DIR}")

    posts: list[Post] = []
    draft_count = 0
    seen: dict[str, Path] = {}
    for path in sorted(POSTS_DIR.glob("*.md")):
        post = read_post(path)
        if post.draft:
            draft_count += 1
        if post.slug in seen:
            raise BuildError(
                f"重复的 slug「{post.slug}」：{seen[post.slug].name} 与 {path.name}"
            )
        seen[post.slug] = path
        if include_drafts or not post.draft:
            posts.append(post)

    posts.sort(key=lambda item: (item.published, item.title), reverse=True)
    return posts, draft_count


def quote_path(value: str) -> str:
    return quote(value, safe="/-._~")


def resolve_cover(cover: str, root: str) -> str:
    cover = (cover or "").strip()
    if not cover:
        return ""
    if re.match(r"^(?:https?:)?//|^data:", cover, flags=re.IGNORECASE):
        return cover
    clean = cover.lstrip("/")
    if clean.startswith("static/"):
        clean = clean[len("static/") :]
    elif not clean.startswith("images/"):
        clean = f"images/{clean}"
    return f"{root}static/{quote_path(clean)}"


def markdown_to_html(content: str, root: str) -> tuple[str, str]:
    renderer = markdown.Markdown(
        extensions=[
            "extra",
            "sane_lists",
            "smarty",
            "toc",
        ],
        extension_configs={
            "toc": {
                "permalink": False,
                "toc_depth": "2-3",
                "title": "目录",
            }
        },
        output_format="html5",
    )
    body = renderer.convert(content)

    # Posts keep portable authoring paths such as images/photo.jpg. Rewrite
    # them for the actual page depth so the static output works anywhere.
    image_pattern = re.compile(r'(<img\b[^>]*\bsrc=")([^"]+)"', re.IGNORECASE)

    def replace_image(match: re.Match[str]) -> str:
        prefix, url = match.group(1), html.unescape(match.group(2))
        if re.match(r"^(?:https?:)?//|^data:|^/", url, flags=re.IGNORECASE):
            return f'{prefix}{html.escape(url, quote=True)}"'
        clean = url[2:] if url.startswith("./") else url
        if clean.startswith("images/"):
            clean = f"static/{clean}"
        return f'{prefix}{root}{quote_path(clean)}"'

    body = image_pattern.sub(replace_image, body)
    toc_match = re.search(r"<ul>.*?</ul>", renderer.toc, flags=re.DOTALL)
    toc = toc_match.group(0) if toc_match else ""
    return body, toc


def format_count(value: int) -> str:
    return f"{value:,}"


def tags_markup(tags: list[str], class_name: str = "tag-chip") -> str:
    return "".join(
        f'<span class="{class_name}">#{html.escape(tag)}</span>' for tag in tags
    )


def title_markup(title: str) -> str:
    """Keep Chinese title clauses whole and allow a graceful break at punctuation."""

    if len(title) >= 10:
        match = re.search(r"[，,：:]", title)
        if match and 0 < match.start() < len(title) - 1:
            left = html.escape(title[: match.end()])
            right = html.escape(title[match.end() :])
            return (
                f'<span class="title-part">{left}</span>'
                f'<wbr><span class="title-part">{right}</span>'
            )
    return html.escape(title)


def card_markup(post: Post, root: str, index: int, featured: bool = False) -> str:
    cover_url = resolve_cover(post.cover, root)
    tone = (sum(ord(char) for char in post.slug) % 5) + 1
    classes = "post-card"
    if featured:
        classes += " post-card--featured"
    if cover_url:
        cover = (
            f'<div class="card-cover has-image tone-{tone}">'
            f'<img src="{html.escape(cover_url, quote=True)}" alt="" '
            f'loading="{"eager" if featured else "lazy"}" decoding="async">'
            f'<span class="card-index">{index:02d}</span>'
            f'<span class="cover-wash" aria-hidden="true"></span>'
            f"</div>"
        )
    else:
        cover = (
            f'<div class="card-cover tone-{tone}" aria-hidden="true">'
            f'<span class="card-index">{index:02d}</span>'
            f'<span class="cover-orbit"></span>'
            f'<span class="cover-monogram">{html.escape(post.title[:1])}</span>'
            f"</div>"
        )

    heading_tag = "h2" if featured else "h3"
    visible_tags = post.tags[:3]
    tag_html = "".join(
        f'<span class="card-tag">#{html.escape(tag)}</span>' for tag in visible_tags
    )
    search_blob = " ".join([post.title, post.summary, " ".join(post.tags), strip_markdown(post.content)]).lower()
    return f"""
<a class="{classes}" href="{root}posts/{quote(post.slug)}.html"
   data-words="{post.word_count}" data-tags="{html.escape('|'.join(post.tags), quote=True)}"
   data-search="{html.escape(search_blob, quote=True)}"
   data-index="{index}">
  {cover}
  <div class="card-body">
    <div class="card-topline">
      <span class="card-date"><time datetime="{post.date_iso}">{post.date_short}</time></span>
      <span class="card-dot" aria-hidden="true"></span>
      <span class="card-reading">{post.reading_label}</span>
      {('<span class="card-latest">LATEST</span>' if featured else '')}
    </div>
    <{heading_tag} class="card-title">{title_markup(post.title)}</{heading_tag}>
    <p class="card-excerpt">{html.escape(post.summary)}</p>
    <div class="card-bottom">
      <div class="card-tags">{tag_html}</div>
      <span class="card-arrow" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none"><path d="M5 12h13M13 6l6 6-6 6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>
      </span>
    </div>
  </div>
</a>"""


def tag_filters_markup(posts: list[Post]) -> str:
    counts = Counter(tag for post in posts for tag in post.tags)
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    buttons = [
        f'<button class="tag-pill is-active" type="button" data-filter="all" '
        f'aria-pressed="true">全部 <span>{len(posts):02d}</span></button>'
    ]
    for tag, count in ordered:
        buttons.append(
            f'<button class="tag-pill" type="button" data-filter="{html.escape(tag, quote=True)}" '
            f'aria-pressed="false">{html.escape(tag)} <span>{count:02d}</span></button>'
        )
    return "\n".join(buttons)


def post_pager_markup(posts: list[Post], index: int, root: str) -> str:
    older = posts[index + 1] if index + 1 < len(posts) else None
    newer = posts[index - 1] if index > 0 else None

    def link(post: Post | None, direction: str) -> str:
        if not post:
            return (
                f'<span class="pager-link pager-link--empty" aria-hidden="true">'
                f'<small>{direction}</small><span>没有更多了</span></span>'
            )
        arrow = "←" if direction == "上一篇" else "→"
        arrow_pos = "start" if direction == "上一篇" else "end"
        content = (
            f'<small>{direction}</small>'
            f'<strong>{html.escape(post.title)}</strong>'
            f'<span class="pager-date">{post.date_iso}</span>'
        )
        if arrow_pos == "start":
            content = f'<span class="pager-arrow">{arrow}</span><span>{content}</span>'
        else:
            content = f'<span>{content}</span><span class="pager-arrow">{arrow}</span>'
        return (
            f'<a class="pager-link" href="{root}posts/{quote(post.slug)}.html">'
            f"{content}</a>"
        )

    return f"""
<nav class="post-pager" aria-label="文章导航">
  {link(older, "上一篇")}
  {link(newer, "下一篇")}
</nav>"""


def related_markup(post: Post, posts: list[Post], root: str) -> str:
    scored: list[tuple[int, int, Post]] = []
    post_tags = set(post.tags)
    for other in posts:
        if other.slug == post.slug:
            continue
        score = len(post_tags.intersection(other.tags))
        scored.append((score, int(other.published.strftime("%Y%m%d")), other))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    related = [item[2] for item in scored[:3]]
    if not related:
        return ""

    cards = []
    for item in related:
        cards.append(
            f'<a class="related-card" href="{root}posts/{quote(item.slug)}.html">'
            f'<span class="related-date">{item.date_iso}</span>'
            f'<strong>{html.escape(item.title)}</strong>'
            f'<span class="related-arrow" aria-hidden="true">↗</span>'
            f"</a>"
        )
    return f"""
<section class="related-section" aria-label="相关文章">
  <div class="related-head">
    <p class="eyebrow"><span></span> KEEP READING</p>
    <h2>继续读几页</h2>
  </div>
  <div class="related-grid">{"".join(cards)}</div>
</section>"""


THEME_BOOT = """<script>
(function () {
  try {
    var saved = localStorage.getItem("edward-theme");
    var theme = saved || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    document.documentElement.setAttribute("data-theme", theme);
  } catch (error) {}
})();
</script>"""


def preview_boot(theme: str) -> str:
    safe_theme = "dark" if theme == "dark" else "light"
    return f"""<script>
(function () {{
  document.documentElement.setAttribute("data-theme", "{safe_theme}");
  document.addEventListener("click", function (event) {{
    var link = event.target.closest("a");
    if (link) {{ event.preventDefault(); }}
  }});
  window.addEventListener("message", function (event) {{
    if (!event.data || event.data.type !== "studio-theme") return;
    document.documentElement.setAttribute("data-theme", event.data.theme === "dark" ? "dark" : "light");
  }});
}})();
</script>"""


def apply_tokens(template: str, mapping: dict[str, str], source_name: str) -> str:
    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in mapping:
            raise BuildError(f"{source_name}: 模板里存在未知占位符 {{{{{key}}}}}")
        return str(mapping[key])

    return TOKEN_RE.sub(replace, template)


def read_template(name: str) -> str:
    path = TEMPLATES_DIR / name
    if not path.exists():
        raise BuildError(f"缺少模板：{path}")
    return path.read_text(encoding="utf-8")


def deployment_revision() -> str:
    value = os.environ.get("CF_PAGES_COMMIT_SHA", "")
    return value if re.fullmatch("[a-f0-9]{40}", value) else ""


def versioned_asset(path: Path) -> str:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    return f"{path.stem}.{digest}{path.suffix}"


def base_mapping(
    *,
    page_title: str,
    description: str,
    body_class: str,
    root: str,
    content: str,
    theme_script: str = THEME_BOOT,
    html_theme: str = "light",
    html_attrs: str = "",
    og_type: str = "website",
) -> dict[str, str]:
    preview = 'data-preview="true"' in html_attrs
    revision = deployment_revision()
    if revision and not preview:
        html_attrs += f' data-deploy="{revision}"'
    return {
        "STYLE_FILE": "style.css" if preview else versioned_asset(STATIC_DIR / "style.css"),
        "SCRIPT_FILE": "main.js" if preview else versioned_asset(STATIC_DIR / "main.js"),
        "PAGE_TITLE": html.escape(page_title),
        "META_DESCRIPTION": html.escape(description, quote=True),
        "OG_TITLE": html.escape(page_title, quote=True),
        "OG_DESCRIPTION": html.escape(description, quote=True),
        "OG_TYPE": og_type,
        "SITE_NAME": html.escape(SITE_NAME),
        "SITE_TAGLINE": html.escape(SITE_TAGLINE),
        "SITE_DESCRIPTION": html.escape(SITE_DESCRIPTION),
        "AUTHOR": html.escape(AUTHOR),
        "SITE_LANGUAGE": SITE_LANGUAGE,
        "YEAR": str(datetime.now().year),
        "ROOT": root,
        "BODY_CLASS": body_class,
        "CONTENT": content,
        "THEME_SCRIPT": theme_script,
        "HTML_THEME": html_theme,
        "HTML_ATTRS": html_attrs,
    }


def render_index(posts: list[Post]) -> str:
    root = ""
    cards = "\n".join(
        card_markup(post, root, index + 1, featured=(index == 0))
        for index, post in enumerate(posts)
    )
    if not cards:
        cards = """
<div class="empty-posts">
  <p class="eyebrow"><span></span> FIRST PAGE</p>
  <h2>纸页还是空的。</h2>
  <p>在 <code>posts/</code> 里写下第一篇文章，然后运行 <code>python build.py</code>。</p>
</div>"""

    total_words = sum(post.word_count for post in posts)
    tag_count = len({tag for post in posts for tag in post.tags})
    content = apply_tokens(
        read_template("index.html"),
        {
            "POSTS": cards,
            "TAG_FILTERS": tag_filters_markup(posts),
            "POST_COUNT": f"{len(posts):02d}",
            "TAG_COUNT": f"{tag_count:02d}",
            "TOTAL_WORDS": format_count(total_words),
            "ISSUE_DATE": datetime.now().strftime("%Y.%m"),
            "SITE_DESCRIPTION": html.escape(SITE_DESCRIPTION),
            "AUTHOR": html.escape(AUTHOR),
        },
        "index.html",
    )
    mapping = base_mapping(
        page_title=f"{SITE_NAME} — {SITE_DESCRIPTION.split('。')[0]}。",
        description=SITE_DESCRIPTION,
        body_class="page-home",
        root=root,
        content=content,
    )
    return apply_tokens(read_template("base.html"), mapping, "base.html")


def render_post_page(
    post: Post,
    *,
    posts: list[Post] | None = None,
    root: str = "",
    preview: bool = False,
    theme: str = "light",
) -> str:
    posts = posts or [post]
    body_html, toc_html = markdown_to_html(post.content, root)
    cover_url = resolve_cover(post.cover, root)
    cover_block = ""
    if cover_url:
        cover_block = f"""
<figure class="post-cover">
  <img src="{html.escape(cover_url, quote=True)}" alt="" decoding="async">
  <figcaption><span>FIG. {post.published.strftime('%m')}</span><span>{html.escape(SITE_NAME)}</span></figcaption>
</figure>"""

    toc_block = ""
    if toc_html:
        toc_block = f"""
<aside class="toc-panel" aria-label="文章目录">
  <p class="toc-label">ON THIS PAGE</p>
  <div class="toc">{toc_html}</div>
</aside>"""

    pager = ""
    related = ""
    if not preview:
        try:
            index = next(i for i, item in enumerate(posts) if item.slug == post.slug)
        except StopIteration:
            index = 0
        pager = post_pager_markup(posts, index, root)
        related = related_markup(post, posts, root)

    content = apply_tokens(
        read_template("post.html"),
        {
            "TITLE": title_markup(post.title),
            "SUMMARY": html.escape(post.summary),
            "DATE_ISO": post.date_iso,
            "DATE_PRETTY": html.escape(post.date_pretty),
            "READING_MINUTES": str(post.reading_minutes),
            "WORD_COUNT": format_count(post.word_count),
            "TAGS": tags_markup(post.tags),
            "COVER_BLOCK": cover_block,
            "TOC_BLOCK": toc_block,
            "CONTENT": body_html,
            "PREV_NEXT": pager,
            "RELATED": related,
            "AUTHOR": html.escape(AUTHOR),
            "AUTHOR_INITIAL": html.escape(AUTHOR[:1].upper() if AUTHOR else "E"),
            "SLUG": post.slug,
            "ROOT": root,
        },
        "post.html",
    )
    body_class = "page-post is-preview" if preview else "page-post"
    mapping = base_mapping(
        page_title=f"{post.title} · {SITE_NAME}",
        description=post.summary,
        body_class=body_class,
        root=root,
        content=content,
        theme_script=preview_boot(theme) if preview else THEME_BOOT,
        html_theme="dark" if preview and theme == "dark" else "light",
        html_attrs=' data-preview="true"' if preview else "",
        og_type="article",
    )
    return apply_tokens(read_template("base.html"), mapping, "base.html")


def render_preview(payload: dict[str, object], theme: str = "light") -> str:
    post = post_from_payload(payload)
    return render_post_page(post, preview=True, root="/", theme=theme)


def render_404() -> str:
    content = """
<section class="error-page">
  <p class="eyebrow"><span></span> LOST AT SEA</p>
  <div class="error-code" aria-hidden="true">404</div>
  <h1>这一页，漂去了别的海域。</h1>
  <p>你访问的地址不存在，或者这篇文章已经被重新安放。</p>
  <a class="button button--ink" href="index.html">回到首页 <span aria-hidden="true">→</span></a>
</section>"""
    mapping = base_mapping(
        page_title=f"未找到页面 · {SITE_NAME}",
        description="你访问的页面不存在。",
        body_class="page-error",
        root="",
        content=content,
    )
    return apply_tokens(read_template("base.html"), mapping, "base.html")


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def build_site(include_drafts: bool = False) -> BuildResult:
    started = time.perf_counter()
    posts, draft_count = load_posts(include_drafts=include_drafts)

    temp_dir = BASE_DIR / ".dist-build"
    if temp_dir.exists():
        shutil.rmtree(temp_dir)
    temp_dir.mkdir(parents=True)

    try:
        static_target = temp_dir / "static"
        if not STATIC_DIR.exists():
            raise BuildError(f"找不到静态资源目录：{STATIC_DIR}")
        shutil.copytree(STATIC_DIR, static_target)
        # Keep original URLs working for older pages and Studio previews.
        for name in ("style.css", "main.js"):
            asset = static_target / name
            shutil.copyfile(asset, static_target / versioned_asset(asset))

        rendered_posts: list[Post] = []
        for post in posts:
            post.body_html, post.toc_html = markdown_to_html(post.content, "../")
            rendered_posts.append(post)

        index_html = render_index(posts)
        _write(temp_dir / "index.html", index_html)

        for post in posts:
            page = render_post_page(post, posts=posts, root="../")
            _write(temp_dir / "posts" / f"{post.slug}.html", page)

        # Do not distribute uploads belonging only to drafts.
        public_html = "\n".join(p.read_text("utf8") for p in temp_dir.rglob("*.html"))
        for upload in (static_target / "images").glob("upload-*"):
            if upload.is_file() and upload.name not in public_html:
                upload.unlink()
        _write(temp_dir / "404.html", render_404())
        _write(
            temp_dir / "_headers",
            """/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  X-Frame-Options: SAMEORIGIN
  Permissions-Policy: camera=(), microphone=(), geolocation=()

/studio-version.txt
  Cache-Control: no-store

/robots.txt
  Cache-Control: no-cache, must-revalidate

/sitemap.xml
  Cache-Control: no-cache, must-revalidate

/static/*
  Cache-Control: public, max-age=3600
""",
        )
        revision = deployment_revision()
        if revision:
            _write(temp_dir / "studio-version.txt", revision)
        robots = "User-agent: *\nAllow: /\n"
        if SITE_URL.strip():
            site_url = SITE_URL.strip().rstrip("/")
            robots += f"\nSitemap: {site_url}/sitemap.xml\n"
            sitemap_urls = [site_url + "/"] + [
                f"{site_url}/posts/{quote(post.slug)}" for post in posts
            ]
            sitemap = [
                '<?xml version="1.0" encoding="UTF-8"?>',
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
            ]
            for item in sitemap_urls:
                sitemap.append(f"  <url><loc>{html.escape(item)}</loc></url>")
            sitemap.append("</urlset>\n")
            _write(temp_dir / "sitemap.xml", "\n".join(sitemap))
        _write(temp_dir / "robots.txt", robots)
        (temp_dir / ".nojekyll").write_text("", encoding="utf-8")

        # Swap in the new build with a rollback copy. On Windows, a browser or
        # sync client can briefly hold a directory handle; in that case keep
        # the previous dist/ untouched rather than deleting a working site.
        backup_dir = BASE_DIR / ".dist-old"
        if backup_dir.exists():
            if not DIST_DIR.exists():
                backup_dir.rename(DIST_DIR)
            else:
                shutil.rmtree(backup_dir)

        if DIST_DIR.exists():
            DIST_DIR.rename(backup_dir)
        try:
            temp_dir.rename(DIST_DIR)
        except Exception:
            if backup_dir.exists() and not DIST_DIR.exists():
                backup_dir.rename(DIST_DIR)
            raise
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
    except Exception:
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        raise

    files = sum(1 for path in DIST_DIR.rglob("*") if path.is_file())
    return BuildResult(
        posts=len(posts),
        drafts=draft_count,
        words=sum(post.word_count for post in posts),
        files=files,
        seconds=time.perf_counter() - started,
        output=DIST_DIR,
    )


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    parser = argparse.ArgumentParser(description="构建 Edward's Notes 静态博客")
    parser.add_argument(
        "--include-drafts",
        action="store_true",
        help="同时构建标记为 draft: true 的文章（默认跳过）",
    )
    args = parser.parse_args(argv)

    try:
        result = build_site(include_drafts=args.include_drafts)
    except BuildError as exc:
        print(f"构建失败：{exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"文件写入失败：{exc}", file=sys.stderr)
        return 1

    print()
    print("  Edward's Notes  ·  build complete")
    print("  " + "─" * 42)
    print(f"  文章      {result.posts}")
    print(f"  草稿跳过  {result.drafts}")
    print(f"  总字数    {result.words:,}")
    print(f"  输出文件  {result.files}")
    print(f"  耗时      {result.seconds:.2f}s")
    print(f"  目录      {result.output}")
    print()
    print("  本地查看：cd dist && python -m http.server 8001")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
