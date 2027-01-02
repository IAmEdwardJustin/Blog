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
from dataclasses import dataclass, field, replace
from functools import lru_cache
from languages import en, language, ui, template, BIO, TAGS, SUBTITLES
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
import charts
import research
import revisions as revisions_mod
import library
import export_tools
import media_meta
import references as references_mod
import portfolio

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
BEIJING_TIME = timezone(timedelta(hours=8))
SECTIONS = {
    "math": ("数学", "Mathematics", "竞赛题、证明与解题笔记"),
    "music": ("音乐", "Music", "钢琴练习、聆听与创作"),
    "photography": ("摄影", "Photography", "胶片、数码与城市光影"),
    "code": ("编程", "Code", "从代码到工具的实践记录"),
    "economics": ("经济与金融", "Economics & Finance", "市场、政策与资本的流动"),
    "commentary": ("时评", "Commentary", "时事观察与公共议题"),
    "essays": ("随笔", "Essays", "旧书、生活与岁末手记"),
}
# Preserve the original six source files. Explicit section metadata takes priority.
ORIGINAL_SECTIONS = {
    "reading-notes": "essays", "attention": "essays", "hello-world": "essays",
    "2027": "essays", "python-static-site": "code", "css-variables": "code",
}


def section_key(value):
    name = str(value or "").strip()
    if not name or name == "none":
        return ""
    for key, (label, _, _) in SECTIONS.items():
        if name in (label, key):
            return key
    raise BuildError(f"未知栏目：{name}")


def section_name(key):
    return SECTIONS[key][int(en())] if key else ui("未分类", "Uncategorized")

SITE_URL = "https://edwardjustin.com"
DEFAULT_SHARE_IMAGE = "static/images/journal-river.jpg"
# 社交平台只稳定渲染位图；SVG/TIFF 之类的封面统一退回默认插画。
SHARE_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}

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
    section: str = ""
    pinned: bool = False
    raw_summary: str = ""
    title_en: str = ""
    summary_en: str = ""
    content_en: str = ""
    fallback: bool = False
    body_html: str = ""
    toc_html: str = ""
    reading_minutes: int = 1
    word_count: int = 0
    # 栏目写作字段：数据截止日、所属系列与顺序、来源清单。旧文章没有这些字段时保持默认。
    as_of: str = ""
    series: str = ""
    series_order: int = 0
    sources: list[dict[str, str]] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    revisions: list[dict] = field(default_factory=list)
    album_meta: dict[str, str] = field(default_factory=dict)
    music_meta: dict[str, str] = field(default_factory=dict)
    reading_mode: str = ""
    key_points: list[str] = field(default_factory=list)
    references: list[dict[str, str]] = field(default_factory=list)

    @property
    def date_iso(self) -> str:
        return self.published.isoformat()

    @property
    def date_pretty(self) -> str:
        if en():
            return self.published.strftime("%B %d, %Y")
        return f"{self.published.year} 年 {self.published.month} 月 {self.published.day} 日"

    @property
    def date_short(self) -> str:
        return self.published.strftime("%b %d").upper()

    @property
    def reading_label(self) -> str:
        return f"{self.reading_minutes} " + ui("分钟阅读", "min read")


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


def normalize_as_of(value: object) -> str:
    """把 `as_of` 规整成 YYYY-MM-DD；无法识别时返回空串（不阻断构建）。"""

    if isinstance(value, (date, datetime)):
        return value.isoformat()[:10]
    raw = str(value or "").strip()
    if not raw:
        return ""
    parsed = _parse_date(raw, None)  # type: ignore[arg-type]
    return parsed.isoformat() if parsed else ""


def parse_topics(value: object) -> list[str]:
    """文章关联的研究专题 id 列表；兼容行内列表、逗号分隔字符串与缺失。"""

    if isinstance(value, str):
        value = [part.strip() for part in re.split(r"[,，\s]+", value) if part.strip()]
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        text = str(item).strip()
        if text and text not in result:
            result.append(text)
    return result


def parse_series_order(value: object) -> int:
    """系列内序号；非数字或缺失时记为 0（排序时排到末尾）。"""

    if isinstance(value, bool):
        return 0
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return number if 0 < number <= 9999 else 0


SOURCE_URL_RE = re.compile(r"^https?://[^\s\"'<>]+$", re.IGNORECASE)


def parse_sources(value: object) -> list[dict[str, str]]:
    """解析来源清单。每条形如 `机构 | 链接 | 截止日 | 口径说明`，缺字段可省略。

    只接受 http(s) 链接；其余内容按纯文本保留。永远不抛错，避免一条坏来源
    阻断整站构建。
    """

    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    sources: list[dict[str, str]] = []
    for raw in value:
        text = str(raw).strip()
        if not text:
            continue
        parts = [part.strip() for part in text.split("|", 3)]
        parts += [""] * (4 - len(parts))
        org, url, when, note = parts[0], parts[1], parts[2], parts[3]
        if not SOURCE_URL_RE.match(url):
            # 链接缺失或不合法时，把原始内容留在说明里，不丢信息也不生成坏链接。
            if url:
                note = (url + ("；" + note if note else ""))
            url = ""
        sources.append({
            "org": org or "来源",
            "url": url,
            "as_of": normalize_as_of(when) or when,
            "note": note,
        })
    return sources


def strip_markdown(text: str) -> str:
    """Create readable plain text for summaries, counts, and meta tags."""

    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"!\[[^\]]*]\([^)]*\)", " ", text)
    text = re.sub(r"\[([^\]]+)]\([^)]*\)", r"\1", text)
    text = re.sub(TEX_PATTERN, " ", text)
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


EN_MARKER = "<!-- edward:en -->"


def split_translation(body):
    chunks = re.split(r"(?m)^<!-- edward:en -->[ \t]*$", body)
    if len(chunks) > 2:
        raise BuildError("文章中存在多个英文分隔标记")
    return chunks[0], chunks[1].strip() if len(chunks) == 2 else ""


def localized(post):
    use_en = bool(post.content_en and (en() or not post.content))
    content = post.content_en if use_en else post.content
    title = (post.title_en or post.title) if use_en else (post.title or post.title_en)
    summary = post.summary_en if use_en else post.summary
    words = count_words(content)
    return replace(post, title=title or post.slug, summary=summary or make_summary(content),
                   content=content, fallback=bool(content) and use_en != en(),
                   tags=[TAGS.get(t, t) for t in post.tags] if en() else post.tags,
                   word_count=words, reading_minutes=estimate_reading_minutes(words, content))


def fallback_label(post):
    if not post.fallback:
        return ""
    return '<span class="source-lang">' + ui("英文原文", "Chinese original") + '</span>'


def asset_root(root):
    return root + "../" if en() and root != "/" else root


def post_from_payload(payload: dict[str, object]) -> Post:
    """Build a transient Post for the Studio's live preview."""

    title = str(payload.get("title") or payload.get("title_en") or "未命名文章").strip()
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
        section=section_key(payload.get("section")),
        pinned=_parse_bool(payload.get("pinned"), False),
        title_en=str(payload.get("title_en") or "").strip(),
        summary_en=str(payload.get("summary_en") or "").strip(),
        content_en=str(payload.get("content_en") or "").strip(),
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
        as_of=normalize_as_of(payload.get("as_of")),
        series=str(payload.get("series") or "").strip(),
        series_order=parse_series_order(payload.get("series_order")),
        sources=parse_sources(payload.get("sources")),
        topics=parse_topics(payload.get("topics")),
        revisions=revisions_mod.parse_revisions(payload.get("revisions")),
        album_meta=media_meta.parse_album_meta(payload.get("album_meta")),
        music_meta=media_meta.parse_music_meta(payload.get("music_meta")),
        reading_mode=str(payload.get("reading_mode") or "").strip(),
        key_points=parse_topics(payload.get("key_points")),
        references=references_mod.parse_references(payload.get("references")),
    )
    return post


def read_post(path: Path) -> Post:
    try:
        raw = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise BuildError(f"{path.name}: 不是 UTF-8 编码") from exc

    meta, body = parse_front_matter(raw)
    body, english_body = split_translation(body)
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
    if not meta.get("title") and (english_body or meta.get("title_en")) and not heading_match:
        title = ""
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
        pinned=_parse_bool(meta.get("pinned"), False),
        raw_summary=str(meta.get("summary") or "").strip(),
        title_en=str(meta.get("title_en") or "").strip(),
        summary_en=str(meta.get("summary_en") or "").strip(),
        content_en=english_body,
        section=section_key(meta.get("section", ORIGINAL_SECTIONS.get(slug))),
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
        as_of=normalize_as_of(meta.get("as_of")),
        series=str(meta.get("series") or "").strip(),
        series_order=parse_series_order(meta.get("series_order")),
        sources=parse_sources(meta.get("sources")),
        topics=parse_topics(meta.get("topics")),
        revisions=revisions_mod.parse_revisions(meta.get("revisions")),
        album_meta=media_meta.parse_album_meta(meta.get("album")),
        music_meta=media_meta.parse_music_meta(meta.get("music")),
        reading_mode=str(meta.get("reading_mode") or "").strip(),
        key_points=parse_topics(meta.get("key_points")),
        references=references_mod.parse_references(meta.get("references")),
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


def cover_relative(post: Post) -> str:
    """作者手选的封面优先，其次是《致2027》的默认冬夜插画。"""

    return portfolio.post_cover(post)


def article_cover(post: Post, root: str) -> str:
    # The author's own cover always takes precedence over the journal artwork.
    return resolve_cover(cover_relative(post), asset_root(root))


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


# ---------------------------------------------------------------------------
# 站点元数据：绝对地址、分享图与 hreflang 替代链接
# ---------------------------------------------------------------------------


def page_path(route: str) -> str:
    """把当前语言的路由（index.html、posts/x.html）归一成不带 .html 的路径。"""

    route = (route or "").strip().lstrip("/")
    if route.endswith("index.html"):
        return route[: -len("index.html")]
    if route.endswith(".html"):
        return route[: -len(".html")]
    return route


def page_url(route: str, english: bool) -> str:
    """同一篇文章/页面在指定语言下的绝对地址；两种语言 slug 与栏目键一致。"""

    return SITE_URL + ("/en/" if english else "/") + page_path(route)


def original_image(cover: str) -> str:
    """封面若指向 WebP/AVIF 变体，换回原始 JPG/PNG，社交平台抓取更稳。"""

    match = re.match(r"^(?P<stem>.+)-w\d+\.(?:webp|avif)$", cover, flags=re.IGNORECASE)
    if not match:
        return cover
    stem = match.group("stem")
    relative = stem.lstrip("/")
    if relative.startswith("static/"):
        relative = relative[len("static/") :]
    for suffix in (".jpg", ".jpeg", ".png"):
        if (STATIC_DIR / f"{relative}{suffix}").is_file():
            return f"{stem}{suffix}"
    return cover


def share_cover_url(post: Post | None) -> str:
    """文章分享图的绝对地址；没有封面或封面不是位图时退回默认插画。"""

    if post is None:
        return ""
    cover = cover_relative(post)
    if not cover:
        return ""
    extension = Path(cover.split("?")[0].split("#")[0]).suffix.lower()
    if extension and extension not in SHARE_IMAGE_SUFFIXES:
        # SVG/TIFF 等非位图封面不会被社交平台渲染，直接用插画兜底。
        return SITE_URL + "/" + DEFAULT_SHARE_IMAGE
    if re.match(r"^(?:https?:)?//|^data:", cover, flags=re.IGNORECASE):
        return cover
    return SITE_URL + resolve_cover(original_image(cover), "/")


# ---------------------------------------------------------------------------
# 图片：内在尺寸、WebP 变体和响应式标记
# ---------------------------------------------------------------------------

WEBP_SOURCE_SUFFIXES = {".jpg", ".jpeg", ".png"}
VARIANT_NAME_RE = re.compile(r"-w(\d+)$")
BODY_IMAGE_SIZES = "(max-width: 820px) 100vw, 760px"
CARD_IMAGE_SIZES = "(max-width: 760px) 92vw, (max-width: 1180px) 44vw, 560px"
POST_COVER_SIZES = "(max-width: 1240px) 100vw, 1180px"
ALBUM_IMAGE_SIZES = "(max-width: 760px) 45vw, 280px"
IMG_TAG_RE = re.compile(r"<img\b([^>]*?)/?>", re.IGNORECASE)
IMG_ATTR_RE = re.compile(r'([\w-]+)\s*=\s*"([^"]*)"')


def _jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    """扫描 JPEG 标记段，找到 SOFn 帧头里的宽高。"""

    if data[:2] != b"\xff\xd8":
        return None
    index, total = 2, len(data)
    while index + 9 <= total:
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            index += 2
            continue
        if marker == 0xDA:  # 进入压缩数据前仍未见到帧头
            return None
        length = int.from_bytes(data[index + 2 : index + 4], "big")
        if length < 2:
            return None
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height = int.from_bytes(data[index + 5 : index + 7], "big")
            width = int.from_bytes(data[index + 7 : index + 9], "big")
            return (width, height) if width and height else None
        index += 2 + length
    return None


def _webp_dimensions(data: bytes) -> tuple[int, int] | None:
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    chunk = data[12:16]
    if chunk == b"VP8X":
        return (
            int.from_bytes(data[24:27], "little") + 1,
            int.from_bytes(data[27:30], "little") + 1,
        )
    if chunk == b"VP8 ":
        return (
            int.from_bytes(data[26:28], "little") & 0x3FFF,
            int.from_bytes(data[28:30], "little") & 0x3FFF,
        )
    if chunk == b"VP8L":
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return None


@lru_cache(maxsize=256)
def image_dimensions(rel: str) -> tuple[int, int] | None:
    """只解析文件头取像素尺寸；失败时返回 None，页面会省略宽高属性。"""

    path = STATIC_DIR / rel
    if not path.is_file():
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    suffix = path.suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        return _jpeg_dimensions(data)
    if suffix == ".png":
        if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
            return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        return None
    if suffix == ".gif":
        if data[:3] == b"GIF" and len(data) >= 10:
            return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
        return None
    if suffix == ".webp":
        return _webp_dimensions(data)
    return None


@lru_cache(maxsize=512)
def image_variants(rel: str, suffix: str = ".webp") -> tuple[tuple[int, str], ...]:
    """发现 `<stem>-w<宽度><suffix>` 变体，按宽度升序返回 (宽度, 相对 static/ 路径)。

    `suffix` 用来区分 WebP 与 AVIF；默认仍为 .webp，既有调用点无需改动。
    """

    path = STATIC_DIR / rel
    if path.suffix.lower() not in WEBP_SOURCE_SUFFIXES or not path.parent.is_dir():
        return ()
    found: list[tuple[int, str]] = []
    for candidate in path.parent.glob(f"{path.stem}-w*{suffix}"):
        match = VARIANT_NAME_RE.search(candidate.stem)
        if match:
            found.append((int(match.group(1)), candidate.relative_to(STATIC_DIR).as_posix()))
    return tuple(sorted(found))


def picture_markup(
    rel: str,
    root: str,
    *,
    alt: str = "",
    title: str = "",
    sizes: str = "",
    loading: str = "lazy",
    decoding: str = "async",
    priority: bool = False,
) -> str:
    """生成 <picture>：有 AVIF/WebP 变体时提供 srcset，否则退回单张 <img>。

    `rel` 是相对 static/ 的路径（如 images/journal-river.jpg），也接受已带
    static/ 前缀的写法或外链。`alt` 传入未转义文本，这里统一转义。
    `<source>` 顺序为 AVIF → WebP → 原图兜底，浏览器取第一个能解码的格式。
    """

    rel = (rel or "").strip()
    if not rel:
        return ""
    title_attr = f' title="{html.escape(title, quote=True)}"' if title else ""
    if re.match(r"^(?:https?:)?//|^data:", rel, flags=re.IGNORECASE):
        attrs = f' src="{html.escape(rel, quote=True)}" alt="{html.escape(alt, quote=True)}"'
        attrs += title_attr
        if loading:
            attrs += f' loading="{loading}"'
        if decoding:
            attrs += f' decoding="{decoding}"'
        if priority:
            attrs += ' fetchpriority="high"'
        return f"<img{attrs}>"

    clean = rel.lstrip("/")
    if clean.startswith("static/"):
        clean = clean[len("static/") :]
    elif not clean.startswith(("images/", "media/")):
        clean = f"images/{clean}"

    attrs = f' src="{root}static/{quote_path(clean)}" alt="{html.escape(alt, quote=True)}"'
    attrs += title_attr
    dimensions = image_dimensions(clean)
    if dimensions:
        attrs += f' width="{dimensions[0]}" height="{dimensions[1]}"'
    if loading:
        attrs += f' loading="{loading}"'
    if decoding:
        attrs += f' decoding="{decoding}"'
    if priority:
        attrs += ' fetchpriority="high"'
    img = f"<img{attrs}>"

    sources: list[str] = []
    for mime, suffix in (("image/avif", ".avif"), ("image/webp", ".webp")):
        variants = image_variants(clean, suffix)
        if not variants:
            continue
        srcset = ", ".join(
            f"{root}static/{quote_path(name)} {width}w" for width, name in variants
        )
        source = f'<source type="{mime}" srcset="{srcset}"'
        if sizes:
            source += f' sizes="{html.escape(sizes, quote=True)}"'
        sources.append(source + ">")
    if not sources:
        return img
    return f"<picture>{''.join(sources)}{img}</picture>"


def responsiveize_body_images(body: str, root: str) -> str:
    """把正文里的本地图片换成响应式 <picture>；远程图片与绝对路径保持原样。"""

    def replace(match: re.Match[str]) -> str:
        attrs = dict(IMG_ATTR_RE.findall(match.group(1)))
        src = html.unescape(attrs.get("src", ""))
        if not src or re.match(r"^(?:https?:)?//|^data:|^/", src, flags=re.IGNORECASE):
            return match.group(0)
        clean = src[2:] if src.startswith("./") else src
        return picture_markup(
            clean,
            root,
            alt=html.unescape(attrs.get("alt", "")),
            title=html.unescape(attrs.get("title", "")),
            sizes=BODY_IMAGE_SIZES,
        )

    return IMG_TAG_RE.sub(replace, body)


# Between code spans and Markdown escapes, so TeX retains backslashes, * and _.
class FormulaInline(markdown.inlinepatterns.InlineProcessor):
    ANCESTOR_EXCLUDES = ("code", "pre")

    def handleMatch(self, match, data):
        from xml.etree import ElementTree
        block = match.group(1) is not None or match.group(2) is not None
        tex = next(part for part in match.groups() if part is not None).strip()
        element = ElementTree.Element("span", {"class": "formula formula-block" if block else "formula"})
        element.text = markdown.util.AtomicString(tex)
        return element, match.start(), match.end()


TEX_PATTERN = (
    r"(?<!\\)(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|"
    r"\\\((.+?)\\\)|(?<!\$)\$(?![\s$])((?:\\\$|[^$\n])+?)(?<![\s\\])\$(?![\d$]))"
)


CHART_BLOCK_RE = re.compile(
    r'<pre><code class="language-chart">(.*?)</code></pre>\s*', re.DOTALL
)


def _chart_number(value: float) -> str:
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    if abs(value) >= 10:
        return f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{value:.2f}".rstrip("0").rstrip(".")


def chart_figure(spec: str) -> str:
    """把 ~~~chart 代码块渲染成内联 SVG 折线图或柱状图。

    规格：开头若干行 `键: 值`（title / unit / source / as_of / type），随后每行
    `标签, 数值`。全部由标准库生成，不加载任何脚本，打印与 RSS 都能保留。
    """

    meta: dict[str, str] = {}
    rows: list[tuple[str, float]] = []
    for raw in spec.splitlines():
        line = raw.strip()
        if not line:
            continue
        if not rows:
            header = re.match(r"^([A-Za-z_]+)\s*:\s*(.*)$", line)
            if header:
                meta[header.group(1).lower()] = header.group(2).strip()
                continue
        cells = [cell.strip() for cell in re.split(r"[,\t]", line)]
        if len(cells) < 2 or not cells[0]:
            raise BuildError(f"图表数据行应为「标签, 数值」：{line[:40]}")
        try:
            value = float(cells[1].replace(",", ""))
        except ValueError as exc:
            raise BuildError(f"图表数值无法识别：{cells[1][:24]}") from exc
        if not math.isfinite(value):
            raise BuildError("图表数值不能是无穷大或 NaN")
        rows.append((cells[0], value))
    if len(rows) < 2:
        raise BuildError("图表至少需要两行数据（标签, 数值）")

    kind = (meta.get("type") or "line").strip().lower()
    if kind not in {"line", "bar"}:
        raise BuildError("图表 type 只支持 line 或 bar")

    width, height = 720, 300
    left, right, top, bottom = 64, 18, 20, 46
    plot_w = width - left - right
    plot_h = height - top - bottom
    values = [value for _, value in rows]
    low, high = min(values), max(values)
    if kind == "bar":
        low = min(low, 0.0)
        high = max(high, 0.0)
    if high == low:
        pad = abs(high) * 0.1 or 1.0
        low, high = low - pad, high + pad
    else:
        pad = (high - low) * 0.08
        if kind == "line":
            low, high = low - pad, high + pad
        else:
            high = high + pad if high > 0 else high
            low = low - pad if low < 0 else low
    span = high - low or 1.0

    def y_of(value: float) -> float:
        return top + (high - value) / span * plot_h

    count = len(rows)
    if kind == "line":
        xs = [left + plot_w * i / (count - 1) for i in range(count)]
    else:
        slot = plot_w / count
        xs = [left + slot * (i + 0.5) for i in range(count)]

    title = meta.get("title", "").strip()
    label = html.escape(title or "数据图表", quote=True)
    parts: list[str] = [
        f'<figure class="chart-figure">',
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{label}" '
        f'preserveAspectRatio="xMidYMid meet">',
    ]
    # 横向网格与纵轴刻度
    ticks = 4
    for tick in range(ticks + 1):
        value = high - span * tick / ticks
        y = top + plot_h * tick / ticks
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" '
            f'stroke="currentColor" stroke-opacity="0.14" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" font-size="11" '
            f'fill="currentColor" fill-opacity="0.68">{html.escape(_chart_number(value))}</text>'
        )
    # 横轴基线
    parts.append(
        f'<line x1="{left}" y1="{top + plot_h}" x2="{width - right}" y2="{top + plot_h}" '
        f'stroke="currentColor" stroke-opacity="0.35" stroke-width="1"/>'
    )
    if kind == "line":
        points = " ".join(f"{x:.1f},{y_of(v):.1f}" for x, (_, v) in zip(xs, rows))
        parts.append(
            f'<polyline points="{points}" fill="none" stroke="currentColor" '
            f'stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>'
        )
        for x, (_, v) in zip(xs, rows):
            parts.append(f'<circle cx="{x:.1f}" cy="{y_of(v):.1f}" r="2.6" fill="currentColor"/>')
    else:
        slot = plot_w / count
        bar_w = max(2.0, slot * 0.62)
        base = y_of(0.0)
        for x, (_, v) in zip(xs, rows):
            y = y_of(v)
            parts.append(
                f'<rect x="{x - bar_w / 2:.1f}" y="{min(y, base):.1f}" width="{bar_w:.1f}" '
                f'height="{abs(base - y):.1f}" fill="currentColor" fill-opacity="0.55" rx="2"/>'
            )
    # 横轴标签：首尾与均匀抽样的中间点
    if count <= 8:
        indexes = list(range(count))
    else:
        indexes = sorted({0, count - 1, *[round(i * (count - 1) / 5) for i in range(1, 5)]})
    for index in indexes:
        anchor = "middle"
        if index == 0 and kind == "line":
            anchor = "start"
        if index == count - 1 and kind == "line":
            anchor = "end"
        parts.append(
            f'<text x="{xs[index]:.1f}" y="{height - 22}" text-anchor="{anchor}" font-size="11" '
            f'fill="currentColor" fill-opacity="0.68">{html.escape(rows[index][0])}</text>'
        )
    parts.append("</svg>")
    caption_bits: list[str] = []
    if meta.get("unit"):
        caption_bits.append(f'{ui("单位", "Unit")}：{html.escape(meta["unit"])}')
    if meta.get("source"):
        caption_bits.append(f'{ui("来源", "Source")}：{html.escape(meta["source"])}')
    if meta.get("as_of"):
        caption_bits.append(f'{ui("数据截至", "Data as of")} {html.escape(meta["as_of"])}')
    if meta.get("note"):
        caption_bits.append(html.escape(meta["note"]))
    caption = " · ".join(caption_bits)
    parts.append(
        "<figcaption>"
        + (f"<strong>{html.escape(title)}</strong>" if title else "")
        + (f"<span>{caption}</span>" if caption else "")
        + "</figcaption>"
    )
    parts.append("</figure>")
    return "".join(parts)


def as_of_markup(post: Post) -> str:
    """标题上方的数据截止日徽标。没有 as_of 的文章不输出任何东西。"""

    if not post.as_of:
        return ""
    return (
        f'<span class="as-of" data-as-of="{html.escape(post.as_of, quote=True)}">'
        f'{ui("数据截至", "Data as of")} <time datetime="{post.as_of}">{post.as_of}</time></span>'
    )


def topics_markup(post: Post, root: str = "") -> str:
    """文章关联的研究专题入口；没有 topics 字段时返回空串。"""

    if not post.topics:
        return ""
    try:
        known = {str(t.get("id")): t for t in research.load_topics(BASE_DIR)}
    except research.ResearchError:
        known = {}
    chips = []
    for topic_id in post.topics:
        slug = sanitize_slug(topic_id)
        if not slug:
            continue
        topic = known.get(topic_id) or {}
        title = (topic.get("title_en") if en() and topic.get("title_en") else topic.get("title")) or topic_id
        chips.append(f'<a class="topic-chip" href="{root}topics/{slug}.html">{html.escape(str(title))}</a>')
    if not chips:
        return ""
    return f'<div class="post-topics" aria-label="{ui("研究专题", "Research topics")}">{"".join(chips)}</div>'


def series_members(post: Post, posts: list[Post]) -> list[Post]:
    """同一系列的非草稿文章，按 series_order 升序，未编号的排在后面。"""

    if not post.series:
        return []
    members = [item for item in posts if item.series == post.series and not item.draft]
    members.sort(key=lambda item: (item.series_order or 10**6, item.published, item.title))
    return members


def series_nav_markup(post: Post, posts: list[Post], root: str) -> str:
    """系列内的位置与前后篇导航；单篇或非系列文章返回空串。"""

    members = series_members(post, posts)
    if not members:
        return ""
    index = next((i for i, item in enumerate(members) if item.slug == post.slug), 0)
    total = len(members)
    previous = members[index - 1] if index > 0 else None
    following = members[index + 1] if index + 1 < total else None
    if total == 1 and not previous and not following:
        return ""
    label = ui("系列", "Series")
    position = ui(f"第 {index + 1} 篇 / 共 {total} 篇", f"No. {index + 1} of {total}")
    parts = [
        f'<nav class="post-series" aria-label="{ui("同系列文章", "More in this series")}">',
        f'<p class="series-label"><span>{label}</span> <strong>{html.escape(post.series)}</strong>'
        f' <small>{position}</small></p>',
    ]
    links: list[str] = []
    if previous:
        links.append(
            f'<a class="series-prev" href="{root}posts/{quote(previous.slug)}.html">'
            f'<small>{ui("上一篇", "Previous")}</small> {html.escape(previous.title)}</a>'
        )
    if following:
        links.append(
            f'<a class="series-next" href="{root}posts/{quote(following.slug)}.html">'
            f'<small>{ui("下一篇", "Next")}</small> {html.escape(following.title)}</a>'
        )
    if links:
        parts.append('<div class="series-links">' + "".join(links) + "</div>")
    parts.append("</nav>")
    return "".join(parts)


def sources_markup(post: Post) -> str:
    """文末「资料来源」卡片：机构、原文链接、数据截止与口径说明。"""

    if not post.sources:
        return ""
    items: list[str] = []
    for source in post.sources:
        org = html.escape(source.get("org") or ui("来源", "Source"))
        if source.get("url"):
            title = f'<a href="{html.escape(source["url"], quote=True)}" target="_blank" rel="noopener noreferrer">{org} ↗</a>'
        else:
            title = f"<span>{org}</span>"
        details: list[str] = []
        if source.get("as_of"):
            details.append(f'{ui("数据截至", "as of")} {html.escape(source["as_of"])}')
        if source.get("note"):
            details.append(html.escape(source["note"]))
        tail = f'<small>{" · ".join(details)}</small>' if details else ""
        items.append(f"<li>{title}{tail}</li>")
    return (
        f'<section class="post-sources" aria-labelledby="sources-title">'
        f'<h2 id="sources-title">{ui("资料来源", "Sources")}</h2>'
        f'<ol>{"".join(items)}</ol></section>'
    )


def _research_blocks(body: str) -> str:
    """把 ~~~chart / ~~~backtest / ~~~review / ~~~snapshot 代码块渲染成静态 HTML。"""

    lang = "en" if en() else "zh"

    def chart(match: re.Match[str]) -> str:
        try:
            return charts.render(html.unescape(match.group(1)), lang=lang)
        except charts.ChartError as exc:
            raise BuildError(str(exc)) from exc

    body = re.sub(r'<pre><code class="language-chart">(.*?)</code></pre>\s*', chart, body, flags=re.DOTALL)
    for kind, render in (("backtest", research.backtest_report),
                         ("review", research.review_block),
                         ("snapshot", research.snapshot_block)):
        pattern = re.compile(r'<pre><code class="language-' + kind + r'">(.*?)</code></pre>\s*', re.DOTALL)

        def replace(match: re.Match[str], render=render) -> str:
            try:
                return render(html.unescape(match.group(1)))
            except research.ResearchError as exc:
                raise BuildError(str(exc)) from exc

        body = pattern.sub(replace, body)
    return body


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
    renderer.inlinePatterns.register(FormulaInline(TEX_PATTERN, renderer), "journal-math", 185)
    body = renderer.convert(content)
    # ~~~chart / ~~~backtest / ~~~review / ~~~snapshot 在 Markdown 之后渲染为静态 HTML。
    if any(tag in body for tag in ("language-chart", "language-backtest", "language-review", "language-snapshot")):
        body = _research_blocks(body)
    # Orphan definitions still have readable text but no reference to jump to.
    if 'class="footnote-backref"' in body:
        targets = set(re.findall(r'\bid="(fnref[^"]+)"', body))
        body = re.sub(r'(?:&#160;)?<a class="footnote-backref" href="#(fnref[^"]+)"[^>]*>.*?</a>',
                      lambda match: match[0] if match[1] in targets else "", body)

    # 正文图片写成 images/photo.jpg 这样的可移植路径，这里按页面深度改写成
    # 响应式 <picture>，顺带补齐 WebP 变体与内在宽高，减少首屏抖动。
    body = responsiveize_body_images(body, root)
    def media(match):
        name=match.group(1)
        src=f'{root}static/media/{name}'
        link=f'<a href="{src}" download>{ui("下载","Download")} · {name.rsplit(".",1)[-1].upper()}</a>'
        if name.endswith(".mp3"):
            return f'<figure class="score"><audio controls preload="none" src="{src}"></audio>{link}</figure>'
        if name.endswith(".pdf"):
            return f'<figure class="score"><a href="{src}" target="_blank" rel="noopener">{ui("打开乐谱","Open score")} ↗</a>　{link}</figure>'
        return f'<figure class="score">{link}</figure>'
    body=re.sub(r'<p>\[work:(asset-[a-f0-9]{24}\.(?:mp3|pdf|mid|musicxml))\]</p>',media,body)
    body=re.sub(r'<p><strong>(定理|引理|定义|推论|证明|Theorem|Lemma|Definition|Proof|Corollary)</strong>',r'<p class="math-note"><strong>\1</strong>',body)
    body=re.sub(r'<p>\[solution\]</p>(.*?)<p>\[/solution\]</p>',
                lambda m:f'<details class="solution"><summary>{ui("展开解答","Show solution")}</summary>{m[1]}</details>',body,flags=re.S)
    toc_match = re.search(r"<ul>.*?</ul>", renderer.toc, flags=re.DOTALL)
    toc = toc_match.group(0) if toc_match else ""
    return body, toc


def format_count(value: int) -> str:
    return f"{value:,}"


def tag_slug(tag: str) -> str:
    return sanitize_slug(TAGS.get(tag, tag)) or "tag"


def tags_markup(tags: list[str], class_name: str = "tag-chip", root: str = "") -> str:
    return "".join(
        f'<a class="{class_name}" href="{root}tags/{quote(tag_slug(tag))}.html">#{html.escape(tag)}</a>' for tag in tags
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


def is_demo(post: Post) -> bool:
    return any(tag.strip().lstrip("#").lower() in {"示例", "demo", "sample", "合成数据", "演示"}
               for tag in post.tags)


def card_markup(post: Post, root: str, index: int, featured: bool = False) -> str:
    cover_url = article_cover(post, root)
    tone = (sum(ord(char) for char in post.slug) % 5) + 1
    classes = "post-card"
    if featured:
        classes += " post-card--featured"
    if cover_url:
        cover = (
            f'<div class="card-cover has-image tone-{tone}">'
            + picture_markup(
                cover_relative(post),
                asset_root(root),
                alt="",
                sizes=CARD_IMAGE_SIZES,
                loading="eager" if featured else "lazy",
                priority=featured,
            )
            +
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
    search_blob = " ".join([post.title, post.summary, section_name(post.section), " ".join(post.tags)]).lower()
    return f"""
<a class="{classes}" href="{root}posts/{quote(post.slug)}.html"
   data-demo="{str(is_demo(post)).lower()}" data-pinned="{int(post.pinned)}" data-slug="{post.slug}" data-language="{text_language(post)}" data-translated="{str(not post.fallback).lower()}" data-words="{post.word_count}" data-tags="{html.escape('|'.join(post.tags), quote=True)}"
   data-search="{html.escape(search_blob, quote=True)}"
   data-index="{index}">
  {cover}
  <div class="card-body">
    <div class="card-topline">
      {(f'<span class="column-label">{section_name(post.section)}</span>' if post.section else "")}
      {fallback_label(post)}
      <span class="card-date"><time datetime="{post.date_iso}">{post.date_short}</time></span>
      <span class="card-dot" aria-hidden="true"></span>
      <span class="card-reading">{post.reading_label}</span>
      {('<span class="demo-badge">' + ui("示例 · 合成数据","Demo · synthetic data") + '</span>') if is_demo(post) else pin_badge(post) or ('<span class="card-latest">LATEST</span>' if featured and index == 1 else '')}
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
        f'aria-pressed="true">{ui("全部", "All")} <span>{len(posts):02d}</span></button>'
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
        older_link = direction == "上一篇"
        if en():
            direction = "Older" if older_link else "Newer"
        if not post:
            return (
                f'<span class="pager-link pager-link--empty" aria-hidden="true">'
                f'<small>{direction}</small><span>{ui("没有更多了","No more posts")}</span></span>'
            )
        arrow = "←" if older_link else "→"
        arrow_pos = "start" if older_link else "end"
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
<nav class="post-pager" aria-label="{ui("文章导航","Post navigation")}">
  {link(older, "上一篇")}
  {link(newer, "下一篇")}
</nav>"""


def related_markup(post: Post, posts: list[Post], root: str) -> str:
    scored: list[tuple[int, int, Post]] = []
    post_tags = set(post.tags)
    for other in posts:
        if other.slug == post.slug:
            continue
        score = len(post_tags.intersection(other.tags)) + (5 if post.section and post.section == other.section else 0)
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
<section class="related-section" aria-label="{ui("相关文章","Related posts")}">
  <div class="related-head">
    <p class="eyebrow"><span></span> KEEP READING</p>
    <h2>{ui("继续读几页","Keep reading")}</h2>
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
    if (event.source !== parent || !event.data) return;
    if (event.data.type === "studio-heading") {{
      const items = document.querySelectorAll(".prose h1,.prose h2,.prose h3,.prose h4,.prose h5,.prose h6");
      const target = items[event.data.index];
      if (!target) {{ window.scrollTo({{top:0,behavior:"instant"}}); return; }}
      const next = items[event.data.index + 1];
      const rect = target.getBoundingClientRect();
      const end = next ? next.getBoundingClientRect().top : document.querySelector(".prose").getBoundingClientRect().bottom;
      const offset = Math.max(0,(end - rect.top) * event.data.fraction - innerHeight * .33);
      window.scrollBy({{top:rect.top + offset - 24,behavior:"instant"}});
      return;
    }}
    if (event.data.type !== "studio-theme") return;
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
    return template(path.read_text(encoding="utf-8"))


def deployment_revision() -> str:
    value = os.environ.get("CF_PAGES_COMMIT_SHA", "")
    return value if re.fullmatch("[a-f0-9]{40}", value) else ""


def versioned_asset(path: Path) -> str:
    # Windows 检出是 CRLF、Pages 构建是 LF，按原始字节取哈希会让本地与线上
    # 生成不同的指纹文件名。先归一化换行再取哈希，两边就必须一致。
    data = path.read_bytes().replace(b"\r\n", b"\n")
    digest = hashlib.sha256(data).hexdigest()[:16]
    return f"{path.stem}.{digest}{path.suffix}"


def metadata(route, title, description, kind, *, post=None, image=""):
    """生成 canonical、分享卡片、hreflang 与 JSON-LD；`route` 是当前语言的路由。

    `post` 用于文章页：分享图取该文封面，结构化数据补日期、字数与所属页面。
    其余调用点（首页、栏目、404）不传也能正常工作。
    """

    zh_url, en_url = page_url(route, False), page_url(route, True)
    english_page = bool(en())
    url = en_url if english_page else zh_url
    share_image = ((image or "").strip() or share_cover_url(post)
                   or SITE_URL + "/" + DEFAULT_SHARE_IMAGE)
    escaped_image = html.escape(share_image, quote=True)
    locale, alternate_locale = ("en_US", "zh_CN") if english_page else ("zh_CN", "en_US")
    language_tag = "en" if english_page else "zh-CN"
    graph = {
        "@context": "https://schema.org",
        "@type": "BlogPosting" if kind == "article" else "WebPage",
        "headline": title,
        "description": description,
        "url": url,
        "image": share_image,
        "inLanguage": language_tag,
    }
    if kind == "article":
        graph["mainEntityOfPage"] = {"@type": "WebPage", "@id": url}
        graph["author"] = {"@type": "Person", "name": AUTHOR, "url": SITE_URL + "/"}
        if post is not None:
            # 英文版暂无译文时正文回退成中文，inLanguage 要跟实际正文一致。
            graph["inLanguage"] = text_language(post)
            graph["datePublished"] = post.date_iso
            graph["dateModified"] = post.date_iso
            graph["wordCount"] = post.word_count
            if post.as_of:
                graph["temporalCoverage"] = post.as_of
            if post.sources:
                graph["citation"] = [
                    {"@type": "CreativeWork", "name": source.get("org", ""), "url": source.get("url", "")}
                    for source in post.sources
                ]
            if post.series:
                graph["isPartOf"] = {"@type": "CreativeWorkSeries", "name": post.series}
    else:
        graph["author"] = {"@type": "Person", "name": AUTHOR}
    data = json.dumps(graph, ensure_ascii=False).replace("<", r"\u003c")
    alternates = (
        f'<link rel="alternate" hreflang="zh-CN" href="{zh_url}">'
        f'<link rel="alternate" hreflang="en" href="{en_url}">'
        f'<link rel="alternate" hreflang="x-default" href="{zh_url}">'
    )
    return (
        f'<link rel="canonical" href="{url}">'
        f'<meta property="og:url" content="{url}">'
        f'{alternates}'
        f'<meta property="og:locale" content="{locale}">'
        f'<meta property="og:locale:alternate" content="{alternate_locale}">'
        f'<meta property="og:image" content="{escaped_image}">'
        f'<meta name="twitter:image" content="{escaped_image}">'
        f'<script type="application/ld+json">{data}</script>'
    )


def feed(posts, *, title_suffix: str = "", channel_path: str = "", channel_description: str | None = None):
    from xml.etree import ElementTree as xml
    from email.utils import format_datetime
    rss = xml.Element("rss",version="2.0")
    channel = xml.SubElement(rss,"channel")
    base = SITE_URL + ("/en/" if en() else "/")
    channel_title = SITE_NAME + (" · " + title_suffix if title_suffix else "")
    channel_link = base + channel_path.lstrip("/")
    channel_description = channel_description or ui(SITE_DESCRIPTION, BIO)
    for key,value in dict(title=channel_title,link=channel_link,language=ui("zh-CN","en"),description=channel_description).items():
        xml.SubElement(channel,key).text=value
    for post in sorted(posts,key=lambda p:p.published,reverse=True)[:50]:
        item=xml.SubElement(channel,"item")
        url=base+"posts/"+quote(post.slug)
        date=format_datetime(datetime.combine(post.published,datetime.min.time(),tzinfo=BEIJING_TIME))
        for name,value in dict(title=post.title,link=url,guid=url,description=post.summary,pubDate=date).items():
            xml.SubElement(item,name).text=value
    return xml.tostring(rss,encoding="unicode",xml_declaration=True)


def absolutize_static_urls(markup: str) -> str:
    """把正文里的 /static/... 换成绝对地址，全文 RSS 的图片才能在阅读器里加载。"""

    base = SITE_URL.rstrip("/")

    def attribute(match: re.Match[str]) -> str:
        name, value = match.group(1), match.group(2)
        if value.startswith("/static/"):
            value = base + value
        return f'{name}="{value}"'

    def srcset(match: re.Match[str]) -> str:
        candidates: list[str] = []
        for candidate in match.group(1).split(","):
            candidate = candidate.strip()
            if not candidate:
                continue
            url, _, descriptor = candidate.partition(" ")
            if url.startswith("/static/"):
                url = base + url
            candidates.append(f"{url} {descriptor}".strip())
        return 'srcset="' + ", ".join(candidates) + '"'

    markup = re.sub(r'\b(src|href)="([^"]*)"', attribute, markup)
    return re.sub(r'\bsrcset="([^"]*)"', srcset, markup)


def feed_full(posts, *, title_suffix: str = "", channel_path: str = "", channel_description: str | None = None):
    """全文 RSS：description 里放渲染后的正文，条目数与已发布文章一致。"""

    from xml.etree import ElementTree as xml
    from email.utils import format_datetime
    rss = xml.Element("rss", version="2.0")
    channel = xml.SubElement(rss, "channel")
    base = SITE_URL + ("/en/" if en() else "/")
    channel_title = SITE_NAME + (" · " + title_suffix if title_suffix else "")
    channel_link = base + channel_path.lstrip("/")
    channel_description = channel_description or ui(SITE_DESCRIPTION, BIO)
    for key, value in dict(title=channel_title, link=channel_link, language=ui("zh-CN", "en"),
                           description=channel_description).items():
        xml.SubElement(channel, key).text = value
    for post in sorted(posts, key=lambda item: item.published, reverse=True):
        if post.draft:
            continue
        item = xml.SubElement(channel, "item")
        url = base + "posts/" + quote(post.slug)
        date = format_datetime(datetime.combine(post.published, datetime.min.time(), tzinfo=BEIJING_TIME))
        body = absolutize_static_urls(markdown_to_html(post.content, "/")[0])
        for name, value in dict(title=post.title, link=url, guid=url,
                                description=body, pubDate=date).items():
            xml.SubElement(item, name).text = value
    return xml.tostring(rss, encoding="unicode", xml_declaration=True)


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
    route: str = "index.html",
    post: Post | None = None,
) -> dict[str, str]:
    preview = 'data-preview="true"' in html_attrs
    revision = deployment_revision()
    if revision and not preview:
        html_attrs += f' data-deploy="{revision}"'
    return {
        "BOOK_LABEL": ui("书架", "Shelf"),
        "STUDY_LABEL": ui("阅读中心", "Reading hub"),
        "WORKS_LABEL": ui("作品集", "Portfolio"),
        "SEO": metadata(route,page_title,description,og_type,post=post) if not preview and body_class!="page-error" else "",
        "STYLE_FILE": "style.css" if preview else versioned_asset(STATIC_DIR / "style.css"),
        "SEARCH_INDEX_URL": asset_root(root) + "static/search-global." + ("en" if en() else "zh") + ".json",
        "PORTFOLIO_CSS": portfolio.portfolio_css(root) if post is not None else "",
        "I18N_FILE": "i18n.js" if preview else versioned_asset(STATIC_DIR / "i18n.js"),
        "PLOT_SCRIPT": (f'<script defer src="{asset_root(root)}static/{("plot.js" if preview else versioned_asset(STATIC_DIR / "plot.js"))}"></script>'
                        if 'class="language-plot"' in content else ""),
        "FORMULA_SCRIPT": (f'<script defer src="{asset_root(root)}static/formula.js"></script>'
                           if 'class="formula' in content else ""),
        "SCRIPT_FILE": "main.js" if preview else versioned_asset(STATIC_DIR / "main.js"),
        "PAGE_TITLE": html.escape(page_title),
        "META_DESCRIPTION": html.escape(description, quote=True),
        "OG_TITLE": html.escape(page_title, quote=True),
        "OG_DESCRIPTION": html.escape(description, quote=True),
        "OG_TYPE": og_type,
        "SITE_NAME": html.escape(SITE_NAME),
        "SITE_TAGLINE": html.escape(SITE_TAGLINE),
        "SITE_DESCRIPTION": html.escape(ui(SITE_DESCRIPTION, BIO)),
        "AUTHOR": html.escape(AUTHOR),
        "SITE_LANGUAGE": ui(SITE_LANGUAGE, "en"),
        "ASSET_ROOT": asset_root(root),
        "LANG_SWITCH": "" if preview else (
            f'<a class="lang-switch" href="{root}{"../" if en() else "en/"}{route}" '
            f'hreflang="{ui("en", "zh-CN")}" lang="{ui("en", "zh-CN")}" '
            f'aria-label="{ui("Switch to English", "切换到中文")}">{ui("EN","中文")}</a>'
        ),
        "YEAR": str(datetime.now(BEIJING_TIME).year),
        "ROOT": root,
        "HOME_URL": root + "index.html",
        "SECTIONS_URL": root + "sections.html",
        "BOOKSHELF_URL": root + "bookshelf.html",
        "TRACKING_URL": root + "tracking.html",
        "LIBRARY_URL": root + "library.html",
        "WORKS_URL": root + "works.html",
        "WORKS_CURRENT": ' aria-current="page"' if body_class == "page-portfolio" else "",
        "STUDY_URL": root + "index.html#study",
        "TRACKING_LABEL": ui("追踪", "Tracking"),
        "BOOKSHELF_CURRENT": ' aria-current="page"' if body_class == "page-bookshelf" else "",
        "LIBRARY_CURRENT": ' aria-current="page"' if body_class in ("page-library", "page-bookshelf") else "",
        "TRACKING_CURRENT": ' aria-current="page"' if body_class == "page-tracking" else "",
        "SECTION_CURRENT": ' aria-current="page"' if body_class == "page-sections" else "",
        "BODY_CLASS": body_class,
        "CONTENT": content,
        "THEME_SCRIPT": theme_script,
        "HTML_THEME": html_theme,
        "HTML_ATTRS": html_attrs,
    }


def pin_badge(post: Post) -> str:
    return f'<span class="pin-badge">{ui("置顶", "Pinned")}</span>' if post.pinned else ""


def text_language(post: Post) -> str:
    return "en" if en() != post.fallback else "zh-CN"


def render_writing(posts: list[Post], root: str, heading: str, search_file: str) -> str:
    ordered = sorted(posts, key=lambda p: (is_demo(p), not p.pinned))
    cards = "\n".join(card_markup(post, root, i + 1, featured=(i == 0 and not is_demo(post)))
                      for i, post in enumerate(ordered))
    if not cards:
        return f'<div class="shelf-empty"><p>{ui("本栏暂无公开文章","No posts in this section yet")}</p><a class="text-link" href="{root}works.html">{ui("浏览作品集","Browse portfolio")} →</a></div>'
    translated = sum(not post.fallback for post in posts)
    translation_notice = ""
    if en() and any(post.fallback for post in posts):
        toggle = ""
        if translated:
            toggle = (
                '<label class="translation-only">'
                f'<input type="checkbox" data-translated-only> '
                f'<span>{ui("仅看已翻译", "Translated only")} · {translated}</span>'
                '</label>'
            )
        translation_notice = (
            '<aside class="translation-summary" data-translation-summary>'
            '<div><span class="translation-summary-label">TRANSLATION STATUS</span>'
            '<p>' + f"{translated} of {len(posts)} posts have complete English text. Cards marked “Chinese original” currently show the Chinese text." + '</p></div>'
            f'{toggle}</aside>'
        )
    return apply_tokens(read_template("writing.html"), {
        "SEARCH_FILE": root + search_file,
        "TRANSLATION_NOTICE": translation_notice,
        "LIST_HEADING": heading, "POSTS": cards, "TAG_FILTERS": tag_filters_markup(posts),
        "POST_COUNT": f"{len(posts):02d}",
        "TOTAL_WORDS": format_count(sum(post.word_count for post in posts)),
    }, "writing.html")


def tag_page_markup(tag: str, posts: list[Post], root: str, search_file: str) -> str:
    safe_tag = html.escape(tag)
    heading = (
        '<header class="tag-page-head">'
        f'<p class="eyebrow">{ui("标签归档", "Tag archive")}</p>'
        f'<h1>#{safe_tag}</h1>'
        f'<p>{len(posts)} {ui("篇文章", "posts")}</p>'
        f'<a class="text-link" href="{root}sections.html">{ui("浏览全部栏目", "Browse all collections")} →</a>'
        '</header>'
    )
    return heading + render_writing(posts, root, f"#{tag}", search_file)

def render_sections(posts: list[Post], key: str = "", search_file: str = "") -> str:
    root = "../" if key else ""
    groups = {k: [p for p in posts if p.section == k] for k in SECTIONS}
    name, en_title, description = SECTIONS.get(key, ("栏目", "Collections", "按主题翻阅文章"))
    if en():
        name, description = en_title, SUBTITLES.get(key, "Browse by subject")
    tiles = []
    for i, (k, (label, english, subtitle)) in enumerate(SECTIONS.items(), 1):
        group = groups[k]
        if en():
            label, english, subtitle = english, f"NO. {i:02}", SUBTITLES[k]
        current = ' aria-current="page"' if key == k else ""
        tiles.append(f"""
<a class="volume v-{k}" href="{root}sections/{k}.html"{current}>
  <span class="volume-id">VOL. {i:02} <span>↗</span></span>
  <span class="volume-art" aria-hidden="true"><svg viewBox="0 0 160 112"><use href="#art-{k}"/></svg></span>
  <strong>{html.escape(label)}</strong><small>{html.escape(english)}</small>
  <span class="volume-sub">{subtitle}</span>
  <span class="volume-total">{len(group)} {ui("篇","post" if len(group)==1 else "posts")}</span>
</a>""")
    if key:
        lang = "en" if en() else "zh"
        category = {"economics": "research", "code": "interactive"}.get(key, key)
        featured = [e for e in portfolio.build_catalog(BASE_DIR, posts, lang, tolerate_errors=True)
                    if e["source"] == "work" and e["category"] == category]
        linked = {e.get("post") for e in featured}
        body = render_writing([p for p in groups[key] if p.slug not in linked], root,
                              ui("本栏文章", "Posts"), search_file)
        if featured:
            cards = "".join(portfolio._card_markup(e, lang, root, portfolio._static_root(root, lang), index=i)
                            for i, e in enumerate(featured))
            body = (portfolio.portfolio_css(root) + '<section class="portfolio-section"><h2>'
                    + ui("本栏作品", "Works") + '</h2><div class="portfolio-grid">'
                    + cards + '</div></section>' + body)
    else:
        rows = []
        year = None
        for post in sorted(posts,key=lambda p:p.published,reverse=True):
            if year != post.published.year:
                year = post.published.year
                rows.append(f'<h3>{year}</h3>')
            terms = html.escape(" ".join([post.date_iso, post.title, section_name(post.section), *post.tags]), quote=True)
            rows.append(f'<a class="archive-row" data-section="{html.escape(post.section, quote=True)}" data-terms="{terms}" href="posts/{quote(post.slug)}.html">'
                        f'<time datetime="{post.date_iso}">{post.published:%m.%d}</time>'
                        f'<strong>{html.escape(post.title)} {fallback_label(post)}</strong>'
                        f'<span>{section_name(post.section)}</span><i aria-hidden="true">↗</i></a>')
        options = "".join(f'<option value="{k}">{html.escape(section_name(k))}</option>'
                          for k in SECTIONS if groups[k])
        body = f"""
<section class="year-list" id="archive">
  <header class="archive-head">
    <h2>{ui("按年归档","Archive")}</h2><span aria-live="polite" data-archive-count>{len(posts)} {ui("篇","posts")}</span>
    <select data-month hidden aria-label="{ui("按月筛选","Month")}"><option value="">{ui("全部月份","All months")}</option></select>
    <select data-archive-section hidden aria-label="{ui("按栏目筛选","Collection")}"><option value="">{ui("全部栏目","All collections")}</option>{options}</select>
    <input type="search" data-archive-search hidden aria-label="{ui("搜索归档","Search archive")}" placeholder="{ui("搜索年份、标题、栏目或标签","Year, title, collection or tag")}">
  </header>
  {"".join(rows)}
  <p data-archive-empty hidden>{ui("没有匹配的文章。","No matching posts. ")}<button type="button" class="reset-filter" data-archive-reset>{ui("清除搜索","Clear search")}</button></p>
</section>"""
    if key in ("music","photography","math"):
        title,desc={
            "music":(ui("音乐作品馆","Music room"),ui("作品、乐谱与聆听笔记","Recordings, scores and listening notes")),
            "photography":(ui("摄影画廊","Photo gallery"),ui("按相册浏览 · 点击照片放大","Browse albums · Select a photograph to enlarge")),
            "math":(ui("数学手记","Mathematical notes"),ui("定义、证明与竞赛题解","Definitions, proofs and problems"))}[key]
        pieces=[]
        for post in groups[key]:
            root_prefix=asset_root(root)
            rendered=markdown_to_html(post.content,root_prefix)[0]
            link=f'<a href="../posts/{quote(post.slug)}.html">{html.escape(post.title)} ↗</a>'
            if key=="music":
                scores=re.findall(r'<figure class="score">.*?</figure>',rendered)
                if scores: pieces.append(f'<article>{link}{"".join(scores)}</article>')
            elif key=="photography":
                urls=re.findall(r'<img [^>]*src="([^"]+)"',rendered)
                local_prefix=root_prefix+"static/"
                photos="".join(
                    picture_markup(u[len(local_prefix):],root_prefix,alt=post.title,sizes=ALBUM_IMAGE_SIZES)
                    for u in urls
                    if u.startswith(local_prefix+"images/")
                )
                if photos:pieces.append(f'<article>{link}<div class="album">{photos}</div></article>')
        body=f'<section class="exhibit v-{key}"><header><svg viewBox="0 0 160 112" aria-hidden="true"><use href="#art-{key}"/></svg><div><h2>{title}</h2><p>{desc}</p></div></header>{"".join(pieces)}</section>'+body
    if key == "economics":
        body = (
            '<aside class="collection-feature">'
            f'<div><p class="eyebrow">MARKET WATCH</p><h2>{ui("市场追踪", "Market Watch")}</h2>'
            f'<p>{ui("集中查看经济与金融栏目的连续观察、研究专题与数据截止日。", "Follow ongoing market notes, research topics and data cut-off dates in one place.")}</p></div>'
            f'<a class="button button--line" href="../tracking.html">{ui("进入市场追踪", "Open Market Watch")} ↗</a>'
            '</aside>' + body
        )
    content = apply_tokens(read_template("sections.html"), {
        "NAME": html.escape(name), "EN": "FIELD NOTES" if en() else html.escape(en_title.upper()), "DESCRIPTION": description,
        "BACK": f'<a class="text-link" href="../sections.html">← {ui("全部栏目","All collections")}</a>' if key else "",
        "FEED": (f'<p class="section-feed"><a href="{root}sections/{key}/feed.xml">RSS ↗</a><a href="{root}sections/{key}/feed-full.xml">FULL TEXT ↗</a></p>' if key and groups[key] else ""),        "MODE": "bar" if key else "shelf", "VOLUMES": "".join(tiles), "LIST": body,
    }, "sections.html")
    mapping = base_mapping(page_title=f"{name} · {SITE_NAME}", description=description,
                           body_class="page-sections", root=root, content=content,
                           route=f"sections/{key}.html" if key else "sections.html")
    return apply_tokens(read_template("base.html"), mapping, "base.html")


def home_library(posts):
    icons = read_template("sections.html").split("</svg>",1)[0] + "</svg>"
    links = []
    for key,(label,english,_) in SECTIONS.items():
        count = sum(p.section == key for p in posts)
        # 空栏目不显示 00：七个栏目里常年有空位，摆一排「00」会让人以为站点没建完。
        # 用一枚淡破折号保留卡片节奏，同时标 is-empty 供样式微调。
        if count:
            badge = f'<small>{count:02}</small>'
            extra = ""
        else:
            badge = '<small class="is-empty" aria-hidden="true">—</small>'
            extra = " is-empty"
        links.append(f'<a class="v-{key}{extra}" href="sections/{key}.html"><svg aria-hidden="true" viewBox="0 0 160 112"><use href="#art-{key}"/></svg><span>{ui(label,english)}</span>{badge}</a>')
    random = f'<button type="button" data-shuffle>{ui("随便翻翻","Surprise me")} ↗</button>' if posts else ""
    return f'{icons}<nav class="home-library" aria-label="{ui("栏目","Collections")}"><div><a href="sections.html">{ui("按栏目阅读","Collections")} →</a>{random}</div><section>{"".join(links)}</section></nav>'


def study(posts):
    visible = [p for p in posts if not p.draft]
    rows = []
    for year in sorted({p.published.year for p in visible},reverse=True):
        group = sorted((p for p in visible if p.published.year==year),key=lambda p:p.published,reverse=True)
        items = "".join(f'<a href="posts/{quote(p.slug)}.html"><time>{p.published:%m.%d}</time>{html.escape(p.title)}</a>' for p in group)
        words = sum(p.word_count for p in group)
        rows.append(f'<details><summary>{year} <small>{len(group)} {ui("篇","post" if len(group)==1 else "posts")} · {words:,} {ui("字","words")}</small></summary>{items}</details>')
    collections = []
    for zh,english,tag in [("近况","Now","Now"),("阅读书单","Reading list","Books"),("唱片收藏","Records","Records")]:
        matches = [p for p in visible if {zh,tag}.intersection(p.tags)]
        if matches:
            links = "".join(f'<a href="posts/{quote(p.slug)}.html">{html.escape(p.title)} ↗</a>' for p in matches)
            collections.append(f'<details><summary>{ui(zh,english)}</summary>{links}</details>')
    return f"""
    <section class="study" id="study">
      <div><p class="eyebrow">THE STUDY</p><h2>{ui("书房","Study")}</h2>
        <p>{ui("按年份重读，或翻看自己的笔记。","Browse the years or revisit your notes.")}</p>
        <a href="sections.html#archive">{ui("查看归档","Full archive")} ↗</a>
      </div>
      <div>{"".join(collections+rows)}<details data-my-notes hidden><summary>{ui("我的读书笔记","My notebook")}</summary></details></div>
    </section>"""


def bookshelf(posts, root: str = "", works: list[dict] | None = None):
    """Keep chapter links on the original article and share its comment thread."""
    books=[]
    for post in sorted(posts,key=lambda p:p.published,reverse=True):
        if post.draft or (post.reading_minutes < 15 and not {"书架","Bookshelf"}.intersection(post.tags)):
            continue
        body,_=markdown_to_html(post.content,asset_root(root))
        chapters=re.findall(r'<h2\b[^>]* id="([^"]+)"[^>]*>(.*?)</h2>',body,re.S)
        url=f"{root}posts/{quote(post.slug)}.html"
        links=[]
        for i,(anchor,title) in enumerate(chapters,1):
            title=html.escape(html.unescape(re.sub("<[^>]+>","",title)))
            links.append(f'<a href="{url}#{anchor}"><small>{i:02}</small>{title}</a>')
        cover=html.escape(article_cover(post,root) or asset_root(root)+"static/images/journal-desk.jpg",quote=True)
        title=html.escape(post.title)
        work = next((item for item in (works or []) if item.get("post") == post.slug), None)
        work_id = sanitize_slug(str(work.get("id") or "")) if work else ""
        actions = ""
        if work_id:
            actions = (
                f'<a class="folio-detail" href="{root}works/{work_id}.html">{ui("作品详情", "Details")} ↗</a>'
                f'<a class="folio-epub" href="{root}works/{work_id}.epub" download>{ui("下载 EPUB", "Download EPUB")} ↓</a>'
            )
        books.append(f"""
        <article class="folio" data-book="{post.slug}" data-lang="{text_language(post)}">
          <a class="folio-cover" href="{url}" lang="{text_language(post)}">
            <img src="{cover}" alt="" loading="lazy" decoding="async">
            <span>{title}</span><small>{html.escape(AUTHOR)}　·　{post.published.year}</small>
          </a>
          <div class="folio-info">
            <small>VOL. {len(books)+1:02}　 /　 {post.reading_label}</small>
            <h3 lang="{text_language(post)}">{title}</h3>{fallback_label(post)}
            <p>{html.escape(post.summary)}</p>
            <a class="folio-open" href="{url}">{ui("开始阅读","Read")} ↗</a>
            {actions}
            <a data-book-resume hidden></a>
          </div>
          <div class="folio-toc">{f'<strong>{ui("章节目录","Chapters")}</strong>' if links else ""}{"".join(links)}</div>
        </article>""")
    return f"""
    <section id="bookshelf" class="bookroom" aria-labelledby="shelf-title">
      <p class="eyebrow">EDWARD’S LIBRARY</p>
      <h2 id="shelf-title">{ui("书架","Bookshelf")}</h2>
      {"".join(books)}
      <div class="my-shelf" hidden>
        <h3>{ui("我的收藏","Saved here")}</h3>
        <p>{ui("仅保存在当前浏览器","Saved in this browser only")}</p>
        <div data-saved-list></div>
      </div>
      {"" if books else '<p>'+ui("暂无长篇作品。","No long reads yet.")+'</p>'}
    </section>"""


def shelf_catalog(posts, root: str = "") -> str:
    """书架独立页没有首页卡片，这里放一份隐藏目录供 main.js 显示「我的收藏」。"""

    rows = []
    for post in posts:
        if post.draft:
            continue
        rows.append(
            f'<a data-slug="{html.escape(post.slug, quote=True)}" data-language="{text_language(post)}" '
            f'href="{root}posts/{quote(post.slug)}.html"><span class="card-title">{html.escape(post.title)}</span></a>'
        )
    return '<div data-shelf-catalog hidden>' + "".join(rows) + "</div>"


def render_bookshelf_page(posts) -> str:
    try:
        works = library.load_works(BASE_DIR)
    except ValueError:
        works = []
    content = bookshelf(posts, "", works=works) + shelf_catalog(posts, "") + (
        f'<p class="folio-more"><a class="text-link" href="works.html">'
        f'{ui("浏览全部作品集", "Browse the full portfolio")} →</a></p>'
    )
    return render_simple_page(
        content,
        page_title=f"{ui('书架','Bookshelf')} · {SITE_NAME}",
        description=ui("长篇与连载作品的书架，带章节目录与续读进度。", "Long reads with chapter lists and reading progress."),
        body_class="page-bookshelf", route="bookshelf.html", root="")


def tracking_markup(posts, root: str = "") -> str:
    """市场追踪页：经济与金融栏目的系列、专题与最新数据截止日。"""

    visible = [p for p in posts if not p.draft]
    econ = [p for p in visible if p.section == "economics"]
    series_names: list[str] = []
    for post in sorted(econ, key=lambda p: p.published, reverse=True):
        if post.series and post.series not in series_names:
            series_names.append(post.series)
    cards = []
    for name in series_names:
        members = sorted([p for p in econ if p.series == name],
                         key=lambda p: (p.series_order or 10**6, p.published, p.title))
        latest = max(members, key=lambda p: p.published)
        slug = sanitize_slug(name) or "series"
        badge = f'<span class="as-of">最新数据截至 {html.escape(latest.as_of)}</span>' if latest.as_of else ""
        rows = "".join(
            f'<li><a href="{root}posts/{quote(p.slug)}.html">{html.escape(p.title)}</a>'
            f' <time datetime="{p.date_iso}">{p.date_iso}</time>'
            + (f' <span class="as-of">数据截至 {html.escape(p.as_of)}</span>' if p.as_of else "")
            + "</li>"
            for p in members
        )
        cards.append(
            f'<article class="track-card" data-series="{html.escape(name, quote=True)}">'
            f'<header><h2><a href="{root}series/{slug}.html">{html.escape(name)}</a></h2>{badge}'
            f'<small>共 {len(members)} 篇</small></header>'
            f'<p>{html.escape(latest.summary)}</p><ol class="track-list">{rows}</ol>'
            f'<a class="track-more" href="{root}series/{slug}.html">查看系列汇总 ↗</a></article>'
        )
    topic_cards = []
    try:
        topics = research.load_topics(BASE_DIR)
    except research.ResearchError:
        topics = []
    for topic in topics:
        tid = sanitize_slug(str(topic.get("id") or ""))
        if not tid:
            continue
        title = (topic.get("title_en") if en() and topic.get("title_en") else topic.get("title")) or tid
        summary = (topic.get("summary_en") if en() and topic.get("summary_en") else topic.get("summary")) or topic.get("description") or ""
        updates = topic.get("updates") or []
        latest_update = ""
        if isinstance(updates, list) and updates:
            last = updates[-1]
            latest_update = (last.get("note") or last.get("date") or "") if isinstance(last, dict) else str(last)
        topic_cards.append(
            f'<article class="track-card track-topic" data-topic="{tid}">'
            f'<header><h2><a href="{root}topics/{tid}.html">{html.escape(str(title))}</a></h2>'
            + (f"<small>{html.escape(str(latest_update))}</small>" if latest_update else "")
            + f'</header><p>{html.escape(str(summary))}</p>'
            f'<a class="track-more" href="{root}topics/{tid}.html">进入专题 ↗</a></article>'
        )
    empty = "" if cards or topic_cards else f'<p class="tracking-empty">{ui("暂无追踪中的系列或专题。","No tracked series or topics yet.")}</p>'
    return (
        f'<section class="tracking-page" id="tracking" aria-labelledby="tracking-title">'
        f'<p class="eyebrow">MARKET WATCH</p><h1 id="tracking-title">{ui("市场追踪","Market Watch")}</h1>'
        f'<p class="tracking-lede">{ui("把经济与金融栏目里的连续观察、专题与数据截止日集中在一处。","Follow ongoing market notes, topics and their data cut-off dates in one place.")}</p>'
        + (f'<h2 class="tracking-section">{ui("追踪系列","Tracked series")}</h2><div class="tracking-grid">{"".join(cards)}</div>' if cards else "")
        + (f'<h2 class="tracking-section">{ui("研究专题","Research topics")}</h2><div class="tracking-grid">{"".join(topic_cards)}</div>' if topic_cards else "")
        + empty + "</section>"
    )


def render_tracking_page(posts) -> str:
    return render_simple_page(
        tracking_markup(posts, ""),
        page_title=f"{ui('市场追踪','Market Watch')} · {SITE_NAME}",
        description=ui("经济与金融栏目的追踪系列、研究专题与最新数据截止日。", "Tracked series, research topics and latest data cut-offs."),
        body_class="page-tracking", route="tracking.html", root="")


def render_index(posts: list[Post], search_file: str = "") -> str:
    root = ""
    content = apply_tokens(read_template("index.html"), {
        "READING_HUB": ui("进入阅读中心", "Open the reading hub"),
        "LIBRARY": home_library(posts),
        # 书架已独立成 /bookshelf 页；首页保留书房区与文章列表。
        "BOOKSHELF": study(posts),
        "WRITING": render_writing(posts, root, ui("文章手记","Latest writing"), search_file),
        "ART": asset_root(root) + "static/images/",
        "HERO_PICTURE": picture_markup(
            "images/journal-river.jpg", asset_root(root), alt="",
            sizes="(max-width: 900px) 100vw, 33vw",
            loading="eager", priority=True,
        ),
        "DESK_PICTURE": picture_markup(
            "images/journal-desk.jpg", asset_root(root), alt="",
            sizes="(max-width: 900px) 100vw, 42vw",
        ),
        "SITE_DESCRIPTION": html.escape(ui(SITE_DESCRIPTION, BIO)), "AUTHOR": html.escape(AUTHOR),
    }, "index.html")
    mapping = base_mapping(
        page_title=ui(f"{SITE_NAME} — {SITE_DESCRIPTION}", f"{SITE_NAME} — Notes from Chengdu"),
        description=ui(SITE_DESCRIPTION, BIO),
        body_class="page-home",
        root=root,
        content=content,
    )
    return apply_tokens(read_template("base.html"), mapping, "base.html")


def is_compact_reading(post: Post) -> bool:
    """财经/研究类文章可选用紧凑标题与结论摘要；小说、随笔保持原文学版式。"""

    if post.reading_mode:
        return post.reading_mode.lower() == "compact"
    return post.section == "economics" and is_demo(post)


def key_points_markup(post: Post) -> str:
    """紧凑阅读的核心结论：优先用文章自己的 key_points，否则取所属专题的结论。"""

    points = list(post.key_points)
    if not points and post.topics:
        try:
            topics = {str(t.get("id")): t for t in research.load_topics(BASE_DIR)}
        except research.ResearchError:
            topics = {}
        for topic_id in post.topics:
            topic = topics.get(topic_id) or {}
            for item in topic.get("conclusions") or []:
                text = str(item).strip()
                if text and text not in points:
                    points.append(text)
    if not points:
        return ""
    items = "".join(f"<li>{html.escape(point)}</li>" for point in points)
    return (
        f'<section class="key-points" aria-labelledby="key-points-title">'
        f'<h2 id="key-points-title">{ui("核心结论", "Key takeaways")}</h2><ol>{items}</ol></section>'
    )


RESEARCH_FENCE_RE = re.compile(r"(?ms)^~~~(chart|backtest|review|snapshot)[ \t]*\n(.*?)^~~~[ \t]*$")


def chart_toc_markup(post: Post) -> str:
    """紧凑阅读的图表/数据口径目录：列出正文中所有研究块及其口径。"""

    entries: list[str] = []
    labels = {"chart": ui("图表", "Chart"), "backtest": ui("回测", "Backtest"),
              "review": ui("复盘", "Review"), "snapshot": ui("数据快照", "Snapshot")}
    for kind, body in RESEARCH_FENCE_RE.findall(post.content):
        fields: dict[str, str] = {}
        for line in body.splitlines():
            match = re.match(r"^([a-z_]+)\s*:\s*(.*)$", line.strip())
            if match:
                fields.setdefault(match.group(1), match.group(2).strip())
        title = fields.get("title") or labels.get(kind, kind)
        bits = [labels.get(kind, kind)]
        if fields.get("type"):
            bits.append(fields["type"])
        if fields.get("unit"):
            bits.append(ui("单位", "Unit") + " " + fields["unit"])
        if fields.get("currency"):
            bits.append(ui("币种", "Currency") + " " + fields["currency"])
        if fields.get("as_of"):
            bits.append(ui("数据截至", "As of") + " " + fields["as_of"])
        if fields.get("method"):
            bits.append(ui("口径", "Method") + " " + fields["method"])
        if fields.get("source"):
            bits.append(ui("来源", "Source") + " " + fields["source"])
        entries.append(
            f'<li><strong>{html.escape(title)}</strong><small>{html.escape(" · ".join(bits))}</small></li>'
        )
    if not entries:
        return ""
    return (
        f'<nav class="chart-toc" aria-labelledby="chart-toc-title">'
        f'<h2 id="chart-toc-title">{ui("图表与数据口径", "Charts and data notes")}</h2>'
        f'<ol>{"".join(entries)}</ol></nav>'
    )


def render_post_page(
    post: Post,
    *,
    posts: list[Post] | None = None,
    root: str = "",
    preview: bool = False,
    theme: str = "light",
) -> str:
    posts = posts or [post]
    body_html, toc_html = markdown_to_html(post.content, asset_root(root))
    cover_url = article_cover(post, root)
    cover_block = ""
    if cover_url:
        cover_block = f"""
<figure class="post-cover">
  {picture_markup(cover_relative(post), asset_root(root), alt="", sizes=POST_COVER_SIZES, loading="")}
  <figcaption><span>FIG. {post.published.strftime('%m')}</span><span>{html.escape(SITE_NAME)}</span></figcaption>
</figure>"""

    toc_block = ""
    if "<li" in toc_html:
        toc_block = f"""
<aside class="toc-panel" aria-label="{ui("文章目录","Contents")}">
  <p class="toc-label">{ui("文章目录","Contents")}</p>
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

    music_html = media_meta.music_markup(post.music_meta)
    if music_html and root:
        # 文章页在 posts/ 下，站内相对链接需补上 ../ 前缀。
        music_html = re.sub(r'href="(?!https?:|/|#)([^"]+)"', lambda m: f'href="{root}{m.group(1)}"', music_html)

    content = apply_tokens(
        read_template("post.html"),
        {
            "PIN_BADGE": pin_badge(post),
            "AS_OF": as_of_markup(post),
            "TITLE": title_markup(post.title),
            "TEXT_LANG": text_language(post),
            "FALLBACK": ('<p class="translation-notice">' +
                         ui("暂无中文译文，以下为英文原文。", "An English translation isn’t available yet. The original Chinese text follows.") +
                         '</p>') if post.fallback else "",
            "SUMMARY": html.escape(post.summary),
            "DATE_ISO": post.date_iso,
            "DATE_PRETTY": html.escape(post.date_pretty),
            "READING_MINUTES": str(post.reading_minutes),
            "WORD_COUNT": format_count(post.word_count),
            "SECTION_LINK": (f'<a href="{root}sections/{post.section}.html">{section_name(post.section)}</a>'
                             if post.section else f'<a href="{root}index.html#writing">FIELD NOTE</a>'),
            "TAGS": tags_markup(post.tags, root=root),
            "COVER_BLOCK": cover_block,
            "TOC_BLOCK": toc_block,
            "CONTENT": body_html,
            "SERIES_NAV": series_nav_markup(post, posts, root),
            "SOURCES_BLOCK": sources_markup(post),
            "REFERENCES_BLOCK": references_mod.references_markup(post, "en" if en() else "zh"),
            "TOPICS": topics_markup(post, root),
            "WORK_LINKS": "" if preview else portfolio.post_work_links(post, BASE_DIR, root),
            "ALBUM_META": media_meta.album_markup(post.album_meta),
            "MUSIC_META": music_html,
            "READING_MODE": "compact" if is_compact_reading(post) else "",
            "KEY_POINTS": key_points_markup(post) if is_compact_reading(post) else "",
            "CHART_TOC": chart_toc_markup(post) if is_compact_reading(post) else "",
            "UPDATED": revisions_mod.updated_markup(
                revisions_mod.updated_iso(post.revisions, post.date_iso), ui=ui)
                if any(item.get("public") for item in post.revisions) else "",
            "CHANGELOG": revisions_mod.changelog_markup(post.revisions, ui=ui),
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
        route=f"posts/{quote(post.slug)}.html",
        post=post,
    )
    return apply_tokens(read_template("base.html"), mapping, "base.html")


def exam_body(text: str, solutions: bool) -> tuple[str, int]:
    """Remove whole solution blocks before Markdown processes references."""
    if not isinstance(text,str) or not text.strip() or len(text.encode())>2*1024**2:
        raise BuildError("请填写当前语言的正文（2 MB 以内）")
    result=[]
    opened=False
    count=0
    fence=None
    for line in text.splitlines():
        marker=line.strip()
        if fence:
            if marker in ("[solution]", "[/solution]"):
                raise BuildError("解答标记不能位于代码围栏内")
            if marker==fence:
                fence=None
        elif match:=re.match(r"^(~{3,}|\x60{3,})",marker):
            fence=match[1]
        if marker in ("[solution]","[/solution]"):
            if (marker=="[solution]")==opened:
                raise BuildError("解答标记不能嵌套，且必须成对出现")
            opened=not opened
            if opened:
                count+=1
            if solutions:
                result.extend(["",marker,""])
            elif opened:
                result.extend(["","[answer-space]",""])
        elif re.search(r"\[\s*/?\s*solution\s*\]",line,re.I):
            raise BuildError("请将 [solution] 和 [/solution] 各自独立放在一行")
        elif not opened or solutions:
            result.append(line)
    if opened:
        raise BuildError("缺少 [/solution]，已停止导出")
    body=markdown_to_html("\n".join(result),"/")[0]
    if solutions and body.count('<details class="solution">')!=count:
        raise BuildError("解答区没有正确生成，请核对代码围栏与标记")
    if not solutions:
        body=body.replace("<p>[answer-space]</p>",'<div class="answer-space"></div>')
    return body,count


def render_preview(payload: dict[str, object], theme: str = "light") -> str:
    post = post_from_payload(payload)
    with language(payload.get("language") == "en"):
        return render_post_page(localized(post), preview=True, root="/", theme=theme)


def render_404(posts: list[Post] | None = None) -> str:
    """Pages serves this document at arbitrary request depths, not at /404.html."""
    root = ui("/", "/en/")

    published = sorted(
        (post for post in (posts or []) if not post.draft),
        key=lambda item: (item.published, item.title),
        reverse=True,
    )
    recent = "".join(
        f'<li><a href="{root}posts/{quote(post.slug)}">{html.escape(post.title)} {fallback_label(post)}</a></li>'
        for post in published[:3]
    )
    sections = "".join(
        f'<a href="{root}sections/{key}">{html.escape(section_name(key))}</a>'
        for key in SECTIONS if any(post.section == key for post in published)
    )
    content = f"""
<section class="error-page">
  <div class="lost-layout">
  <div class="lost-copy">
  <p class="eyebrow"><span></span> 404　/　LOST AT SEA</p>
  <h1>{ui("这一页，漂去了别的海域。","This page has drifted away.")}</h1>
  <p>{ui("你访问的地址不存在，或者这篇文章已经被重新安放。","This page may have moved or no longer exists.")}</p>
  <div class="lost-actions">
    <a class="button button--ink" data-error-home href="{root}">← {ui("回到首页","Back home")}</a>
    <a class="text-link" href="{root}sections#archive">{ui("浏览归档","Browse archive")} ↗</a>
    <button type="button" class="text-link" data-error-back hidden>{ui("返回上一页","Go back")}</button>
  </div>
  <form class="error-search" action="{root}#writing" method="get" role="search">
    <input type="search" name="q" maxlength="160" placeholder="{ui("搜索文章、标签或栏目","Search posts or tags")}" aria-label="{ui("搜索文章","Search posts")}">
    <button type="submit">{ui("搜索","Search")}</button>
  </form>
  </div>
  {read_template("lighthouse.svg")}
  </div>
  <div class="error-links">
    <p class="error-label">{ui("最近文章","Recent posts")}</p>
    <ul>
      {recent}
    </ul>
    <p class="error-label">{ui("栏目","Collections")}</p>
    <nav class="error-sections">
      {sections}
    </nav>
  </div>
</section>"""
    mapping = base_mapping(
        page_title=ui("未找到页面","Page not found") + " · " + SITE_NAME,
        description=ui("你访问的页面不存在。","Page not found."),
        body_class="page-error",
        root=root,
        content=content,
    )
    other = ui("/en/", "/")
    mapping.update(
        HOME_URL=root, SECTIONS_URL=root+"sections", ASSET_ROOT="/",
        SEO='<meta name="robots" content="noindex">',
        LANG_SWITCH=(f'<a class="lang-switch" href="{other}" lang="{ui("en","zh-CN")}" '
                     f'aria-label="{ui("English home","中文首页")}">{ui("EN","中文")}</a>'),
    )
    return apply_tokens(read_template("base.html"), mapping, "base.html")


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def legacy_routes(posts):
    """Curated aliases only. Never infer renames from deleted source files."""
    routes = []
    slugs = {p.slug for p in posts if not p.draft}
    mapping = BASE_DIR / "redirects.json"
    aliases = json.loads(mapping.read_text("utf8")) if mapping.exists() else {}
    if not isinstance(aliases,dict):
        raise BuildError("redirects.json 必须是旧标识到新标识的映射")
    for prefix in ("", "/en"):
        routes.extend([f"{prefix}/archive {prefix}/sections#archive 301",
                       f"{prefix}/posts {prefix}/#writing 301"])
        for old,new in aliases.items():
            if (not re.fullmatch("[a-z0-9_-]+",old) or old in slugs or
                    not isinstance(new,str) or new not in slugs):
                raise BuildError("旧链接冲突或目标不存在："+old)
            routes.append(f"{prefix}/posts/{old} {prefix}/posts/{quote(new)} 301")
    return "\n".join(routes)+"\n"


def render_simple_page(content: str, *, page_title: str, description: str,
                       body_class: str, route: str, root: str = "../") -> str:
    """把一段正文包进统一的 base 模板（专题、系列、作品、书房页共用）。"""

    mapping = base_mapping(page_title=page_title, description=description, body_class=body_class,
                           root=root, content=content, route=route)
    return apply_tokens(read_template("base.html"), mapping, "base.html")


def library_assets(root: str) -> tuple[str, str]:
    """书房/作品页需要的版本化 CSS 与脚本标签。"""

    css = f'<link rel="stylesheet" href="{asset_root(root)}static/{versioned_asset(STATIC_DIR / "library.css")}">'
    js = f'<script src="{asset_root(root)}static/{versioned_asset(STATIC_DIR / "library.js")}" defer></script>'
    return css, js


def series_index_markup(series: str, members: list[Post], root: str = "") -> str:
    """系列汇总页：按 series_order 排列，显示日期与数据截止日。"""

    rows = []
    for post in members:
        badge = f' <span class="as-of">数据截至 {html.escape(post.as_of)}</span>' if post.as_of else ""
        rows.append(
            f'<li><a href="{root}posts/{quote(post.slug)}.html">{html.escape(post.title)}</a>'
            f' <time datetime="{post.date_iso}">{post.date_iso}</time>{badge}</li>'
        )
    return (
        f'<article class="series-page" data-series="{html.escape(series, quote=True)}">'
        f'<p class="eyebrow">SERIES</p><h1>{html.escape(series)}</h1>'
        f'<p class="series-count">共 {len(members)} 篇</p>'
        f'<ol class="series-list">{"".join(rows)}</ol></article>'
    )


def global_search_index(posts: list[Post], works: list[dict], topics: list[dict], lang: str) -> dict[str, object]:
    """Build the public, lazily loaded index used by the site-wide search dialog."""

    english = lang == "en"
    base = "/en" if english else ""
    items: list[dict[str, str]] = []

    for post in posts:
        if post.draft:
            continue
        section = section_name(post.section)
        tags = " ".join(post.tags)
        body = strip_markdown(post.content)
        summary = post.summary
        title = post.title
        meta = " · ".join(part for part in (section, post.date_iso) if part)
        search = " ".join((title, post.title_en or "", summary, section, tags, body))
        items.append({
            "type": "post",
            "title": title,
            "summary": summary,
            "meta": meta,
            "url": f"{base}/posts/{quote(post.slug)}.html",
            "search": search,
        })

    try:
        catalog = portfolio.build_catalog(BASE_DIR, posts, lang)
    except Exception:
        catalog = []
    for entry in catalog:
        if entry.get("source") != "work":
            continue
        title = entry.get("title_en") if english and entry.get("title_en") else entry.get("title")
        summary = entry.get("summary_en") if english and entry.get("summary_en") else entry.get("summary")
        title = str(title or entry.get("id") or "")
        summary = str(summary or "")
        kind = str(entry.get("kind_label_en" if english else "kind_label") or "")
        category = str(entry.get("category_label_en" if english else "category_label") or "")
        tags_value = entry.get("tags_en") if english and entry.get("tags_en") else entry.get("tags")
        tags = " ".join(tags_value or [])
        relative = str(entry.get("detail_url") or "").lstrip("/")
        if not title or not relative:
            continue
        meta = " · ".join(part for part in (kind, category, str(entry.get("date") or "")) if part)
        items.append({
            "type": "work",
            "title": title,
            "summary": summary,
            "meta": meta,
            "url": f"{base}/{relative}",
            "search": " ".join([title, summary, kind, category, tags, str(entry.get("series") or ""),
                                *(str(entry.get(k) or "") for k in ("title","title_en","category","category_label","category_label_en")),
                                *(entry.get("tags") or []), *(entry.get("tags_en") or [])]),
        })

    for topic in topics:
        tid = sanitize_slug(str(topic.get("id") or ""))
        if not tid:
            continue
        title = str((topic.get("title_en") if english and topic.get("title_en") else topic.get("title")) or tid)
        summary = str((topic.get("summary_en") if english and topic.get("summary_en") else topic.get("summary")) or topic.get("description") or "")
        details = " ".join(
            str(item)
            for key in ("conclusions", "updates", "data", "sources")
            for item in (topic.get(key) or [])
        )
        items.append({
            "type": "topic",
            "title": title,
            "summary": summary,
            "meta": ui("研究专题", "Research topic"),
            "url": f"{base}/topics/{quote(tid)}.html",
            "search": " ".join((title, summary, details, tid)),
        })

    series: dict[str, list[Post]] = {}
    for post in posts:
        if post.series and not post.draft:
            series.setdefault(post.series, []).append(post)
    for name, members in series.items():
        latest = max(members, key=lambda item: item.published)
        slug = sanitize_slug(name) or "series"
        count_label = ui(f"{len(members)} 篇", f"{len(members)} post" if len(members) == 1 else f"{len(members)} posts")
        items.append({
            "type": "series",
            "title": name,
            "summary": latest.summary,
            "meta": " · ".join(part for part in (ui("系列", "Series"), count_label, latest.date_iso) if part),
            "url": f"{base}/series/{quote(slug)}.html",
            "search": " ".join((name, latest.summary, *(post.title for post in members))),
        })

    section_counts = {key: sum(post.section == key for post in posts if not post.draft) for key in SECTIONS}
    for key, (label, english_label, subtitle) in SECTIONS.items():
        count = section_counts[key]
        if not count:
            continue
        title = english_label if english else label
        summary = SUBTITLES.get(key, subtitle) if english else subtitle
        count_label = ui(f"{count} 篇", f"{count} post" if count == 1 else f"{count} posts")
        items.append({
            "type": "section",
            "title": title,
            "summary": summary,
            "meta": " · ".join((ui("栏目", "Collection"), count_label)),
            "url": f"{base}/sections/{key}.html",
            "search": " ".join((title, english_label, label, summary, count_label)),
        })

    tag_counts: dict[str, list[Post]] = {}
    for post in posts:
        if post.draft:
            continue
        for tag in post.tags:
            tag_counts.setdefault(tag, []).append(post)
    for tag, members in tag_counts.items():
        count = len(members)
        count_label = ui(f"{count} 篇", f"{count} post" if count == 1 else f"{count} posts")
        items.append({
            "type": "tag",
            "title": f"#{tag}",
            "summary": " · ".join(post.title for post in members[:3]),
            "meta": " · ".join((ui("标签", "Tag"), count_label)),
            "url": f"{base}/tags/{quote(tag_slug(tag))}.html",
            "search": " ".join((tag, count_label, *(post.title for post in members))),
        })
    return {"language": lang, "items": items}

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
        # 指纹副本用于一年期不可变缓存；原始文件名保留，兼容旧页面与 Studio 预览。
        immutable_paths: list[str] = []
        for name in ("style.css", "main.js", "i18n.js", "plot.js", "library.js", "library.css"):
            asset = static_target / name
            if not asset.is_file():
                raise BuildError(f"缺少静态资源：static/{name}")
            versioned = versioned_asset(asset)
            shutil.copyfile(asset, static_target / versioned)
            immutable_paths.append(f"/static/{versioned}")

        try:
            topics = research.load_topics(BASE_DIR)
        except research.ResearchError as exc:
            raise BuildError(str(exc)) from exc
        try:
            works = library.load_works(BASE_DIR)
        except ValueError as exc:
            raise BuildError(str(exc)) from exc

        tag_sitemap_paths: list[str] = []
        for english in (False, True):
            with language(english):
                folder = temp_dir / "en" if english else temp_dir
                edition = [localized(post) for post in posts]
                search_lang = "en" if english else "zh"
                search_data = global_search_index(edition, works, topics, search_lang)
                _write(
                    static_target / f"search-global.{search_lang}.json",
                    json.dumps(search_data, ensure_ascii=False, separators=(",", ":")),
                )
                _write(folder / "feed.xml",feed(edition))
                _write(folder / "feed-full.xml", feed_full(edition))
                # Only published text for the current edition. Load on first search.
                index = {post.slug: strip_markdown(post.content) for post in edition}
                data = "window.journalText = JSON.parse(" + json.dumps(json.dumps(index, ensure_ascii=False), ensure_ascii=False) + ");"
                search_file = "search." + hashlib.sha256(data.encode()).hexdigest()[:16] + ".js"
                _write(folder / search_file, data)
                immutable_paths.append(f"{'/en' if english else ''}/{search_file}")
                _write(folder / "sections.html", render_sections(edition))
                for key in SECTIONS:
                    _write(folder / "sections" / f"{key}.html", render_sections(edition, key, search_file))
                for key in SECTIONS:
                    members = [post for post in edition if post.section == key and not post.draft]
                    if not members:
                        continue
                    label = section_name(key)
                    section_description = SUBTITLES.get(key, "") if en() else SECTIONS[key][2]
                    _write(folder / "sections" / key / "feed.xml", feed(
                        members, title_suffix=label, channel_path=f"sections/{key}/",
                        channel_description=section_description))
                    _write(folder / "sections" / key / "feed-full.xml", feed_full(
                        members, title_suffix=label, channel_path=f"sections/{key}/",
                        channel_description=section_description))
                tag_groups: dict[str, list[Post]] = {}
                for post in edition:
                    if post.draft:
                        continue
                    for tag in post.tags:
                        tag_groups.setdefault(tag, []).append(post)
                for tag, members in sorted(tag_groups.items(), key=lambda item: (-len(item[1]), item[0])):
                    slug = tag_slug(tag)
                    _write(folder / "tags" / f"{slug}.html", render_simple_page(
                        tag_page_markup(tag, members, root="../", search_file=search_file),
                        page_title=f"#{tag} · {SITE_NAME}",
                        description=ui(f"标签「{tag}」下的文章归档", f"Posts tagged “{tag}”"),
                        body_class="page-tag", route=f"tags/{slug}.html"))
                    tag_sitemap_paths.append(("/en" if english else "") + f"/tags/{quote(slug)}")
                _write(folder / "index.html", render_index(edition, search_file))
                for post in edition:
                    page = render_post_page(post, posts=edition, root="../")
                    _write(folder / "posts" / f"{post.slug}.html", page)
                # 404 与同语言的 index.html/sections.html 同目录，root 前缀为空；
                # 静态资源前缀由 asset_root() 自动补 ../。
                _write(folder / "404.html", render_404(edition))
                # 研究专题页
                for topic in topics:
                    tid = sanitize_slug(str(topic.get("id") or ""))
                    if not tid:
                        continue
                    data = dict(topic)
                    if english:
                        data["title"] = topic.get("title_en") or topic.get("title") or tid
                        data["title_en"] = ""
                        if topic.get("summary_en"):
                            data["summary"] = topic["summary_en"]
                        if topic.get("description_en"):
                            data["description"] = topic["description_en"]
                    try:
                        body = research.topic_page(data, edition, root="../")
                    except research.ResearchError as exc:
                        raise BuildError(str(exc)) from exc
                    _write(folder / "topics" / f"{tid}.html", render_simple_page(
                        body,
                        page_title=f"{data.get('title') or tid} · {SITE_NAME}",
                        description=str(data.get("summary") or data.get("description") or ""),
                        body_class="page-topic", route=f"topics/{tid}.html"))
                # 系列汇总页
                series_seen: dict[str, list[Post]] = {}
                for post in edition:
                    if post.series and not post.draft:
                        series_seen.setdefault(post.series, []).append(post)
                for name, items in series_seen.items():
                    ordered = sorted(items, key=lambda p: (p.series_order or 10**6, p.published, p.title))
                    slug = sanitize_slug(name) or "series"
                    _write(folder / "series" / f"{slug}.html", render_simple_page(
                        series_index_markup(name, ordered, root="../"),
                        page_title=f"{name} · {SITE_NAME}",
                        description=ui(f"{name} 系列文章", f"Articles in the {name} series"),
                        body_class="page-series", route=f"series/{slug}.html"))
                # 作品主页与书房
                for work in works:
                    wid = sanitize_slug(str(work.get("id") or ""))
                    if not wid:
                        continue
                    work_view = dict(work)
                    if not work_view.get("description") and work_view.get("summary"):
                        work_view["description"] = work_view["summary"]
                    if not work_view.get("epub"):
                        # 没指定 EPUB 时，用主文章自动生成一份随站分发的 EPUB3。
                        source_post = next((p for p in posts if p.slug == work.get("post") and not p.draft), None)
                        if source_post is not None:
                            try:
                                epub_bytes = export_tools.article_epub(source_post, base=BASE_DIR)
                            except Exception:
                                epub_bytes = b""
                            if epub_bytes:
                                epub_path = temp_dir / "works" / f"{wid}.epub"
                                epub_path.parent.mkdir(parents=True, exist_ok=True)
                                if not epub_path.exists():
                                    epub_path.write_bytes(epub_bytes)
                                # 英文作品页/英文书架的相对链接指向 /en/works/<id>.epub，这里同步一份。
                                en_epub = temp_dir / "en" / "works" / f"{wid}.epub"
                                en_epub.parent.mkdir(parents=True, exist_ok=True)
                                if not en_epub.exists():
                                    en_epub.write_bytes(epub_bytes)
                                work_view["epub"] = f"works/{wid}.epub"
                    title = (work.get("title_en") if english and work.get("title_en") else work.get("title")) or wid
                    work_description = str((work.get("description_en") or work.get("description") or "") if english else (work.get("description") or ""))
                    portfolio_body = portfolio.render_work_detail(
                        work_view, edition, BASE_DIR, "en" if english else "zh", root="../"
                    )
                    if portfolio_body is not None:
                        css_tag, js_tag = portfolio.portfolio_assets("../")
                        body = css_tag + portfolio_body + js_tag
                    else:
                        body = library.work_page(work_view, edition, root="../")
                        if not body:
                            continue
                        css_tag, js_tag = library_assets("../")
                        body = css_tag + body + js_tag
                    _write(folder / "works" / f"{wid}.html", render_simple_page(
                        body, page_title=f"{title} · {SITE_NAME}",
                        description=work_description,
                        body_class="page-work", route=f"works/{wid}.html"))
                # 统一作品集首页（作品 + 已发布文章；草稿不进入）
                works_body = portfolio.render_index(
                    BASE_DIR, edition, "en" if english else "zh", root=""
                )
                works_css, works_js = portfolio.portfolio_assets("")
                _write(folder / "works.html", render_simple_page(
                    works_css + works_body + works_js,
                    page_title=f"{ui('作品集', 'Portfolio')} · {SITE_NAME}",
                    description=ui("文学、音乐、摄影、研究与交互作品的统一索引。", "A unified index of writing, music, photography, research and interactive works."),
                    body_class="page-portfolio", route="works.html", root=""))
                # 书房页与同语言的 index.html 同级；英文资源前缀由 asset_root("") 自动补 ../。
                hub_root = ""
                css_tag, js_tag = library_assets(hub_root)
                _write(folder / "library.html", render_simple_page(
                    css_tag + library.library_page(hub_root, posts=edition) + js_tag,
                    page_title=f"{ui('阅读中心', 'Reading hub')} · {SITE_NAME}",
                    description=ui("收藏、摘录、批注与阅读进度", "Saved posts, excerpts, annotations and reading progress"),
                    body_class="page-library", route="library.html", root=hub_root))
                # 独立书架页与市场追踪页（与同语言 index.html 同级）
                _write(folder / "bookshelf.html", render_bookshelf_page(edition))
                _write(folder / "tracking.html", render_tracking_page(edition))

        # Do not distribute uploads belonging only to drafts.
        public_html = "\n".join(p.read_text("utf8") for p in temp_dir.rglob("*.html"))
        for media_file in (static_target/"media").glob("*"):
            if media_file.is_file() and 'static/media/'+media_file.name+'" download>' not in public_html:
                media_file.unlink()
        for upload in (static_target / "images").glob("upload-*"):
            if upload.is_file() and quote_path(upload.name) not in public_html:
                upload.unlink()
        versioned_headers = "".join(
            f"{path}\n  Cache-Control: public, max-age=31536000, immutable\n\n"
            for path in immutable_paths
        )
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
/static/search-global.zh.json
  Content-Type: application/json; charset=utf-8
  Cache-Control: public, max-age=600, must-revalidate

/static/search-global.en.json
  Content-Type: application/json; charset=utf-8
  Cache-Control: public, max-age=600, must-revalidate

/feed.xml
  Content-Type: application/rss+xml; charset=utf-8
  Cache-Control: public, max-age=600

/en/feed.xml
  Content-Type: application/rss+xml; charset=utf-8
  Cache-Control: public, max-age=600

/feed-full.xml
  Content-Type: application/rss+xml; charset=utf-8
  Cache-Control: public, max-age=600

/en/feed-full.xml
  Content-Type: application/rss+xml; charset=utf-8
  Cache-Control: public, max-age=600

/static/*
  Cache-Control: public, max-age=3600

/static/images/*
  Cache-Control: public, max-age=86400

/static/vendor/*
  Cache-Control: public, max-age=2592000

/static/media/*
  Content-Security-Policy: default-src 'none'; sandbox

/static/interactive/*
  Content-Security-Policy: sandbox allow-scripts; default-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:; style-src 'self' 'unsafe-inline' blob: data:; img-src 'self' data: blob:; media-src 'self' data: blob:; font-src 'self' data: blob:; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; worker-src 'self' blob:; child-src 'none'
  Referrer-Policy: no-referrer
  X-Content-Type-Options: nosniff
  Cache-Control: no-store

"""
            + versioned_headers,
        )
        aliases=legacy_routes(posts)
        _write(temp_dir / "_redirects",aliases)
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
            sitemap_urls.append(site_url + "/sections")
            sitemap_urls.extend(f"{site_url}/sections/{key}" for key in SECTIONS
                                if any(p.section == key for p in posts))
            sitemap_urls.extend([f"{site_url}/bookshelf", f"{site_url}/tracking", f"{site_url}/library", f"{site_url}/works"])
            sitemap_urls.extend(
                f"{site_url}/topics/{sanitize_slug(str(topic.get('id') or ''))}"
                for topic in topics if sanitize_slug(str(topic.get("id") or "")))
            sitemap_urls.extend(
                f"{site_url}/works/{sanitize_slug(str(work.get('id') or ''))}"
                for work in works if sanitize_slug(str(work.get("id") or "")))

            sitemap_urls += [site_url + "/en" + url[len(site_url):] for url in sitemap_urls
                             if "/posts/" not in url and "/tags/" not in url]
            sitemap_urls.extend(site_url + path for path in tag_sitemap_paths)
            sitemap_urls.extend(f"{site_url}/en/posts/{quote(post.slug)}" for post in posts if post.content_en)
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
