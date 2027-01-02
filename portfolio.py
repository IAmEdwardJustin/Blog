"""V4.3 公开作品集：目录、首页、作品详情、文章↔作品互链与相关作品。

只产出正文 HTML 片段与链接标签，不写任何文件、不发网络请求、不输出内联脚本。
页面外壳（``base.html``、SEO、导航）由 build.py 集成：

* 作品集首页：``works.html`` / ``en/works.html``，body 用 :func:`render_index`；
* 作品详情：``works/<id>.html`` / ``en/works/<id>.html``，先调
  :func:`render_work_detail`，返回 ``None`` 表示旧式（legacy）作品，由 build 回退
  ``library.work_page``；
* 文章页：``post_work_links(post, base, root)`` 放在正文末尾，``references`` 由
  ``references.references_markup`` 单独输出（样式在本模块的 portfolio.css 中）；
* 资源标签：``portfolio_assets(root)`` 返回 ``(css_link, js_script)``；作品集首页与
  新式详情页在正文前后拼上它们，旧式作品页继续用 ``library_assets``。

路径规则与 build 一致：``root`` 是当前页面到站点语言根（``/`` 或 ``/en/``）的
相对前缀；静态资源用 ``asset_root`` 规则（英文页多补一层 ``../``）。因此交互作品
的 iframe / 全屏链接指向 ``<asset_root>static/interactive/<id>/<entry>``，与
``interactive.publish`` 的公开目录一致。

所有来自 works.json / 文章元数据的文本都经 ``html.escape`` 转义；链接只接受
http(s) 外链或站内相对路径，``javascript:`` / ``data:`` / ``//`` / ``..`` 一律拒绝。
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote, urlencode

from creation_common import BASE, CreationError, human_size, safe_relpath, single_line
from platform_schema import (
    category_info,
    kind_label,
    normalize_tags,
    normalize_work,
)
import works_registry

__all__ = [
    "build_catalog",
    "render_index",
    "render_work_detail",
    "post_work_links",
    "related_markup",
    "portfolio_assets",
    "portfolio_css",
]

# ---------------------------------------------------------------------------
# 基础常量与路径工具
# ---------------------------------------------------------------------------

_HTTP_RE = re.compile(r"^https?://", re.IGNORECASE)
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_SLUG_RE = re.compile(r"[^\w\u3400-\u9fff-]+", re.UNICODE)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")

#: library.work_page 的旧式体裁（works.json 旧条目的 kind 只会是这几个）。
LEGACY_KINDS = {"novel", "essays", "collection"}

#: 旧式 works.json 条目可能出现的键（library.load_works 文档里的 schema）。
LEGACY_KEYS = {
    "id",
    "title",
    "title_en",
    "subtitle",
    "description",
    "post",
    "epub",
    "cover",
    "kind",
    "status",
    "author",
    "summary",
}

#: 只有新式记录才会写入 works.json 的键；出现任意一个即视为新式作品。
NEW_SCHEMA_KEYS = {
    "category",
    "kind_label",
    "kind_label_en",
    "tags",
    "tags_en",
    "series",
    "series_order",
    "date",
    "updated",
    "version",
    "related",
    "downloads",
    "interactive",
    "license",
    "credits",
    "language",
    "template",
    "page_html",
    "meta",
    "summary_en",
    "subtitle_en",
    "description_en",
}

#: 判断新式记录时，规范化默认值不能当作“新字段”的键。
_STRONG_NEW_KEYS = (
    "date",
    "tags",
    "tags_en",
    "series",
    "series_order",
    "summary_en",
    "description_en",
    "subtitle_en",
    "downloads",
    "interactive",
    "license",
    "credits",
    "related",
    "page_html",
    "meta",
)

_SECTION_CATEGORY = {
    "math": "math",
    "music": "music",
    "photography": "photography",
    "economics": "research",
    "code": "writing",
    "essays": "writing",
    "commentary": "writing",
}

_STATUS_ZH = {
    "published": "已发布",
    "ongoing": "连载中",
    "completed": "已完成",
    "archived": "已归档",
    "draft": "草稿",
    "连载": "连载",
    "连载中": "连载中",
    "完结": "完结",
    "已完结": "已完结",
    "已完成": "已完成",
}
_STATUS_EN = {
    "published": "Published",
    "ongoing": "Ongoing",
    "completed": "Completed",
    "archived": "Archived",
    "draft": "Draft",
    "连载": "Ongoing",
    "连载中": "Ongoing",
    "完结": "Completed",
    "已完结": "Completed",
    "已完成": "Completed",
}

_LABELS: dict[str, dict[str, Any]] = {
    "zh": {
        "eyebrow": "PORTFOLIO",
        "title": "作品集",
        "lede": "文章、研究、摄影、音乐与交互作品，按时间、类型与专题整理在一处。",
        "search_label": "搜索作品",
        "search_placeholder": "搜索标题、简介或标签",
        "search_button": "搜索",
        "clear": "清除",
        "filters_label": "作品筛选",
        "groups": {"kind": "类型", "category": "分类", "year": "年份", "series": "系列", "topic": "专题"},
        "all": "全部",
        "count_template": "共 {n} 部作品",
        "section_title": "全部作品",
        "empty": "没有找到匹配的作品。试试其他关键词，或清除筛选。",
        "empty_all": "还没有公开的作品。",
        "related": "相关作品",
        "all_works": "全部作品",
        "post_links_title": "收录于作品集",
        "back": "返回作品集",
        "read_article": "阅读文章",
        "stage_title": "交互作品",
        "fullscreen": "全屏打开",
        "sandbox_note": "作品在受限沙箱中运行（sandbox=\"allow-scripts\"），不会读取本站登录状态或存储。",
        "frame_suffix": "（交互作品）",
        "about": "简介",
        "downloads": "下载",
        "credits": "制作说明",
        "license": "许可",
        "fact_kind": "类型",
        "fact_category": "分类",
        "fact_status": "状态",
        "fact_date": "日期",
        "fact_updated": "更新",
        "fact_version": "版本",
        "fact_series": "系列",
        "fact_author": "作者",
        "fact_language": "语言",
        "lang_zh": "中文",
        "lang_en": "English",
        "lang_bilingual": "双语",
        "tag_label": "标签",
    },
    "en": {
        "eyebrow": "PORTFOLIO",
        "title": "Portfolio",
        "lede": "Essays, research, photography, music and interactive works, gathered by date, kind and theme.",
        "search_label": "Search works",
        "search_placeholder": "Search titles, summaries or tags",
        "search_button": "Search",
        "clear": "Clear",
        "filters_label": "Filter works",
        "groups": {"kind": "Type", "category": "Category", "year": "Year", "series": "Series", "topic": "Topic"},
        "all": "All",
        "count_template": "{n} works",
        "section_title": "All works",
        "empty": "No matching works. Try another keyword or clear the filters.",
        "empty_all": "No works have been published yet.",
        "related": "Related works",
        "all_works": "All works",
        "post_links_title": "In the portfolio",
        "back": "Back to the portfolio",
        "read_article": "Read the article",
        "stage_title": "Interactive work",
        "fullscreen": "Open full screen",
        "sandbox_note": "This work runs in a restricted sandbox (sandbox=\"allow-scripts\") and cannot read this site's session or storage.",
        "frame_suffix": " (interactive work)",
        "about": "About",
        "downloads": "Downloads",
        "credits": "Production notes",
        "license": "Licence",
        "fact_kind": "Type",
        "fact_category": "Category",
        "fact_status": "Status",
        "fact_date": "Date",
        "fact_updated": "Updated",
        "fact_version": "Version",
        "fact_series": "Series",
        "fact_author": "Author",
        "fact_language": "Language",
        "lang_zh": "Chinese",
        "lang_en": "English",
        "lang_bilingual": "Bilingual",
        "tag_label": "Tags",
    },
}


def _labels(lang: str) -> dict[str, Any]:
    return _LABELS["en" if lang == "en" else "zh"]


def _context_lang() -> str:
    try:
        import languages  # 延迟导入：与 build 共用语言上下文，单独使用本模块时默认中文。

        return "en" if languages.en() else "zh"
    except Exception:
        return "zh"


def _resolve_lang(lang: Any) -> str:
    if isinstance(lang, bool):
        return "en" if lang else "zh"
    if isinstance(lang, str) and lang.strip():
        return "en" if lang.strip().lower().startswith("en") else "zh"
    return _context_lang()


def _root_text(root: Any) -> str:
    """把 ``root`` 归一成带尾斜杠的页面根前缀（``""`` / ``"../"`` / ``"/"``）。

    契约默认 ``root=".."``，也兼容 build 传入的 ``"../"``；两种写法都产出
    ``"../works/x.html"`` / ``"../static/..."``，不会拼出 ``"..works"``。
    """

    value = root if isinstance(root, str) else ""
    if not value or value == "/":
        return value
    return value if value.endswith("/") else value + "/"


def _static_root(root: Any, lang: str) -> str:
    """与 build.asset_root 一致：英文页在 root 基础上多补一层 ``../``。"""

    value = _root_text(root)
    if value == "/":
        return "/"
    return value + "../" if lang == "en" else value


def _route_slug(value: Any) -> str:
    """复刻 build.sanitize_slug，保证作品页文件名与 build 写入的路由一致。"""

    raw = str(value or "").strip().lower()
    raw = _SLUG_RE.sub("-", raw)
    raw = re.sub(r"-{2,}", "-", raw).strip("-._")
    return raw[:80]


def _encode_path(value: str) -> str:
    return "/".join(quote(segment, safe="-._~") for segment in value.split("/") if segment)


def _work_route(work_id: Any) -> str:
    wid = str(work_id or "")
    return _route_slug(wid) or _route_slug(works_registry._wid(wid)) or "work"


def _work_url(work_id: Any) -> str:
    return f"works/{quote(_work_route(work_id), safe='-._~')}.html"


def _post_url(slug: Any) -> str:
    return f"posts/{quote(str(slug or ''), safe='-._~')}.html"


def _split_suffix(value: str) -> tuple[str, str]:
    match = re.match(r"^([^?#]*)(.*)$", value, flags=re.DOTALL)
    if not match:
        return value, ""
    return match.group(1), match.group(2)


def _encode_relative(value: str) -> tuple[str, str] | None:
    """把相对路径拆成（逐段编码后的路径, 查询/片段后缀）；非法路径返回 None。"""

    raw = str(value or "").replace("\\", "/").strip()
    if not raw or raw.startswith("//"):
        return None
    path_part, suffix = _split_suffix(raw)
    segments = [segment for segment in path_part.split("/") if segment not in ("", ".")]
    if not segments or any(segment == ".." for segment in segments):
        return None
    encoded = "/".join(quote(segment, safe="-._~") for segment in segments)
    return encoded, suffix


def _media_url(value: Any, static_base: str, *, bare_dir: str = "images") -> str:
    """解析封面/图片地址：站内相对路径补 ``static/``，外链仅接受 http(s)。"""

    raw = single_line(value, 500)
    if not raw or raw.startswith("//"):
        return ""
    if _SCHEME_RE.match(raw):
        return raw if _HTTP_RE.match(raw) else ""
    parsed = _encode_relative(raw)
    if parsed is None:
        return ""
    encoded, suffix = parsed
    first = encoded.split("/", 1)[0]
    if first == "static":
        return f"{static_base}{encoded}{suffix}"
    if first in ("images", "media", "portfolio", "interactive"):
        return f"{static_base}static/{encoded}{suffix}"
    return f"{static_base}static/{bare_dir}/{encoded}{suffix}"


def _download_url(value: Any, root: str, static_base: str) -> str:
    """解析下载地址：static/... 走静态根，works/... 等站内路径走页面根。"""

    raw = single_line(value, 500)
    if not raw or raw.startswith("//"):
        return ""
    if _SCHEME_RE.match(raw):
        return raw if _HTTP_RE.match(raw) else ""
    parsed = _encode_relative(raw)
    if parsed is None:
        return ""
    encoded, suffix = parsed
    first = encoded.split("/", 1)[0]
    if first == "static":
        return f"{static_base}{encoded}{suffix}"
    if first in ("images", "media", "portfolio", "interactive"):
        return f"{static_base}static/{encoded}{suffix}"
    return f"{root}{encoded}{suffix}"


def _interactive_src(work: dict, static_base: str) -> str:
    """交互作品入口地址：``<asset_root>static/interactive/<id>/<entry>``。"""

    wid = works_registry._wid(work.get("id") or work.get("title") or "")
    interactive = work.get("interactive") if isinstance(work.get("interactive"), dict) else {}
    entry_raw = single_line(interactive.get("entry") or "index.html", 200) or "index.html"
    try:
        entry = safe_relpath(entry_raw)
    except CreationError:
        entry = safe_relpath("index.html")
    entry_encoded = "/".join(quote(segment, safe="-._~") for segment in entry.parts)
    return f"{static_base}static/interactive/{quote(wid, safe='-._~')}/{entry_encoded}"


# ---------------------------------------------------------------------------
# 读取辅助
# ---------------------------------------------------------------------------


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def post_cover(post: Any) -> str:
    """博客、作品集和书页共享文章封面与默认插画。"""
    value = str(_get(post, "cover", "") or "").strip()
    if not value:
        return "images/journal-winter.jpg" if _get(post, "slug") == "2027" else ""
    if _SCHEME_RE.match(value) or value.startswith("//"):
        return value
    value = value.lstrip("/")
    return value if value.startswith(("static/", "images/")) else "images/" + value


def _safe_public_works(root: Path, linked_categories=None) -> list[dict]:
    try:
        return works_registry.load_public(root, linked_categories=linked_categories)
    except works_registry.WorkError:
        return []


def _post_date(post: Any) -> str:
    value = _get(post, "date_iso", "")
    if value:
        return str(value)[:10]
    published = _get(post, "published", None)
    if published is not None:
        if hasattr(published, "isoformat"):
            return str(published.isoformat())[:10]
        text = str(published)
        return text[:10] if _DATE_RE.match(text) else ""
    return ""


def _work_topics(work: dict) -> list[str]:
    raw = work.get("topics")
    if not raw:
        meta = work.get("meta")
        if isinstance(meta, dict):
            raw = meta.get("topics")
    return normalize_tags(raw or [])


def _kind_labels(kind: str, root: Path, raw: dict, lang: str) -> tuple[str, str]:
    zh = kind_label(kind, "zh", root, raw)
    en = kind_label(kind, "en", root, raw)
    return (en, zh) if lang == "en" else (zh, en)


def _category_labels(category: str, root: Path, lang: str) -> tuple[str, str]:
    zh = category_info(category, root).get("label") or category
    en = category_info(category, root).get("label_en") or zh
    return (en, zh) if lang == "en" else (zh, en)


def _work_entry(work: Any, lang: str, root: Path) -> dict[str, Any] | None:
    if not isinstance(work, dict):
        return None
    w = normalize_work(work, base=root)
    wid = w.get("id") or works_registry._wid(work.get("id") or work.get("title") or "")
    if not wid:
        return None
    kind = w.get("kind") or "article"
    category = w.get("category") or "writing"
    kind_primary, kind_other = _kind_labels(kind, root, w, lang)
    category_primary, category_other = _category_labels(category, root, lang)
    summary = w.get("summary") or w.get("description") or ""
    summary_en = w.get("summary_en") or w.get("description_en") or ""
    url = _work_url(wid)
    return {
        "id": wid,
        "title": w.get("title") or w.get("title_en") or wid,
        "title_en": w.get("title_en") or "",
        "summary": summary,
        "summary_en": summary_en,
        "kind": kind,
        "kind_label": kind_primary,
        "kind_label_en": kind_other,
        "category": category,
        "category_label": category_primary,
        "category_label_en": category_other,
        "tags": list(w.get("tags") or []),
        "tags_en": list(w.get("tags_en") or []),
        "topics": _work_topics(w),
        "date": w.get("date") or "",
        "updated": w.get("updated") or "",
        "cover": w.get("cover") or "",
        "url": url,
        "detail_url": url,
        "series": w.get("series") or "",
        "series_order": int(w.get("series_order") or 0),
        "source": "work",
        "post": w.get("post") or "",
        "interactive": w.get("interactive") if isinstance(w.get("interactive"), dict) else {},
        "language": w.get("language")
        or ("bilingual" if (w.get("title_en") or w.get("summary_en")) else "zh"),
        "version": int(w.get("version") or 1),
    }


def _article_entry(post: Any, lang: str, root: Path) -> dict[str, Any] | None:
    if post is None:
        return None
    slug = single_line(_get(post, "slug", ""), 160)
    if not slug:
        return None
    title = single_line(_get(post, "title", "") or _get(post, "title_en", "") or slug, 200)
    title_en = single_line(_get(post, "title_en", "") or "", 200)
    summary = single_line(_get(post, "summary", "") or "", 2000)
    summary_en = single_line(_get(post, "summary_en", "") or "", 2000)
    tags = normalize_tags(_get(post, "tags", []) or [])
    topics = normalize_tags(_get(post, "topics", []) or [])
    section = single_line(_get(post, "section", "") or "", 40)
    category = _SECTION_CATEGORY.get(section, "writing")
    kind = "article"
    kind_primary, kind_other = _kind_labels(kind, root, {}, lang)
    category_primary, category_other = _category_labels(category, root, lang)
    cover = post_cover(post)
    content_en = _get(post, "content_en", "") or ""
    language = "bilingual" if (content_en or title_en or summary_en) else "zh"
    url = _post_url(slug)
    return {
        "id": slug,
        "title": title,
        "title_en": title_en,
        "summary": summary,
        "summary_en": summary_en,
        "kind": kind,
        "kind_label": kind_primary,
        "kind_label_en": kind_other,
        "category": category,
        "category_label": category_primary,
        "category_label_en": category_other,
        "tags": tags,
        "tags_en": [],
        "topics": topics,
        "date": _post_date(post),
        "updated": "",
        "cover": cover,
        "url": url,
        "detail_url": url,
        "series": single_line(_get(post, "series", "") or "", 120),
        "series_order": int(_get(post, "series_order", 0) or 0),
        "original_zh": not content_en,
        "source": "article",
        "post": slug,
        "interactive": {},
        "language": language,
        "version": 0,
    }


def _catalog_from(root: Path, posts: Iterable[Any] | None, lang: str, works: list[dict]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    registered_posts: set[str] = set()
    published = [post for post in posts or [] if post and not _get(post, "draft", False)]
    by_slug = {_get(post, "slug", ""): post for post in published}
    for work in works:
        entry = _work_entry(work, lang, root)
        if entry is None:
            continue
        linked = by_slug.get(entry["post"])
        if linked:
            entry["date"] = entry["date"] or _post_date(linked)
            entry["tags"] = entry["tags"] or list(_get(linked, "tags", []) or [])
            entry["cover"] = entry["cover"] or post_cover(linked)
            entry["original_zh"] = not _get(linked, "content_en", "")
        entries.append(entry)
        if entry["post"]:
            registered_posts.add(entry["post"])
    for post in published:
        entry = _article_entry(post, lang, root)
        if entry is None:
            continue
        if entry["post"] in registered_posts:
            continue
        entries.append(entry)
    entries.sort(
        key=lambda item: (
            item.get("date") or "0000-00-00",
            item.get("updated") or "",
            item.get("title") or "",
            item.get("id") or "",
        ),
        reverse=True,
    )
    return entries


def build_catalog(base: Any, posts: Any, lang: str = "zh", *, tolerate_errors=False) -> list[dict[str, Any]]:
    """合并公开 works.json 条目与未登记为作品的已发布文章，按日期倒序。

    草稿（``draft: true``）不会出现；works.json 中已有作品引用的文章不会重复出现。
    返回字段：``id,title,title_en,summary,summary_en,kind,kind_label,kind_label_en,
    category,category_label,category_label_en,tags,tags_en,topics,date,updated,cover,
    url,detail_url,series,series_order,source,post,interactive,language,version``。
    ``url``/``detail_url`` 是相对站点语言根的已编码路由（如 ``works/x.html``、
    ``posts/y.html``），渲染时在前面拼 ``root``。
    """

    root = Path(base) if base is not None else BASE
    resolved = _resolve_lang(lang)
    posts = list(posts or [])
    categories = {_get(p, "slug", ""): _SECTION_CATEGORY.get(_get(p, "section", ""))
                  for p in posts if p and not _get(p, "draft", False)}
    loader = _safe_public_works if tolerate_errors else works_registry.load_public
    return _catalog_from(root, posts, resolved, loader(root, linked_categories=categories))


# ---------------------------------------------------------------------------
# 卡片与筛选
# ---------------------------------------------------------------------------


def _entry_title(entry: dict, lang: str) -> tuple[str, str, str]:
    """返回（主标题, 副标题, 主标题 lang）。"""

    zh = entry.get("title") or ""
    en = entry.get("title_en") or ""
    if lang == "en":
        primary = en or zh or entry.get("id") or "Work"
        alt = zh if zh and zh != primary else ""
        return primary, alt, "en" if en else "zh-CN"
    primary = zh or en or entry.get("id") or "作品"
    alt = en if en and en != primary else ""
    return primary, alt, "zh-CN"


def _entry_summary(entry: dict, lang: str) -> tuple[str, str, str]:
    zh = entry.get("summary") or ""
    en = entry.get("summary_en") or ""
    if lang == "en":
        primary = en or zh
        alt = zh if zh and zh != primary else ""
        return primary, alt, "en" if en else "zh-CN"
    primary = zh or en
    alt = en if en and en != primary else ""
    return primary, alt, "zh-CN"


def _entry_tags(entry: dict, lang: str) -> list[str]:
    tags = entry.get("tags") or []
    tags_en = entry.get("tags_en") or []
    if lang == "en" and tags_en:
        return list(tags_en)
    return list(tags)


def _cover_markup(entry: dict, static_base: str) -> str:
    cover = _media_url(entry.get("cover"), static_base, bare_dir="images")
    if cover:
        return (
            '<div class="portfolio-card-cover">'
            f'<img src="{html.escape(cover, quote=True)}" alt="" loading="lazy" decoding="async">'
            "</div>"
        )
    monogram = (entry.get("kind_label") or "作")[:1]
    return (
        '<div class="portfolio-card-cover portfolio-card-cover--fallback" aria-hidden="true">'
        f'<span class="portfolio-card-monogram">{html.escape(monogram)}</span>'
        "</div>"
    )


def _search_blob(entry: dict) -> str:
    parts: list[str] = [
        entry.get("id") or "",
        entry.get("title") or "",
        entry.get("title_en") or "",
        entry.get("summary") or "",
        entry.get("summary_en") or "",
        " ".join(entry.get("tags") or []),
        " ".join(entry.get("tags_en") or []),
        entry.get("kind") or "",
        entry.get("kind_label") or "",
        entry.get("kind_label_en") or "",
        entry.get("category") or "",
        entry.get("category_label") or "",
        entry.get("category_label_en") or "",
        entry.get("series") or "",
        " ".join(entry.get("topics") or []),
        entry.get("post") or "",
    ]
    return " ".join(part for part in parts if part).lower()


def _card_markup(
    entry: dict,
    lang: str,
    root: str,
    static_base: str,
    *,
    index: int = 0,
    heading: str = "h3",
) -> str:
    title, alt_title, title_lang = _entry_title(entry, lang)
    alt_lang = "en" if title_lang == "zh-CN" else "zh-CN"
    summary, alt_summary, summary_lang = _entry_summary(entry, lang)
    alt_summary_lang = "en" if summary_lang == "zh-CN" else "zh-CN"
    tags = _entry_tags(entry, lang)
    date = entry.get("date") or ""
    year = date[:4] if re.match(r"^\d{4}", date) else ""
    topics = entry.get("topics") or []
    series = entry.get("series") or ""
    href = root + (entry.get("url") or "")
    title_attr = html.escape(title, quote=True)

    meta_bits = [
        f'<span class="portfolio-card-kind">{html.escape(entry.get("kind_label") or "")}</span>',
        f'<span class="portfolio-card-category">{html.escape(entry.get("category_label") or "")}</span>',
    ]
    if lang == "en" and (entry.get("original_zh") or title_lang == "zh-CN" or (summary and summary_lang == "zh-CN")):
        meta_bits.append('<span lang="en">Chinese original</span>')
    if "示例" in (entry.get("tags") or []):
        meta_bits.append("Demo" if lang == "en" else "示例")
    if date:
        meta_bits.append(f'<time datetime="{html.escape(date, quote=True)}">{html.escape(date)}</time>')
    meta_html = '<span class="portfolio-card-dot" aria-hidden="true">·</span>'.join(meta_bits)

    body: list[str] = [
        f'<p class="portfolio-card-meta">{meta_html}</p>',
        f'<{heading} class="portfolio-card-title" lang="{title_lang}">{html.escape(title)}</{heading}>',
    ]
    if alt_title:
        body.append(
            f'<p class="portfolio-card-title-alt" lang="{alt_lang}">{html.escape(alt_title)}</p>'
        )
    if summary:
        body.append(
            f'<p class="portfolio-card-summary" lang="{summary_lang}">{html.escape(summary)}</p>'
        )
    if alt_summary:
        body.append(
            f'<p class="portfolio-card-summary portfolio-card-summary--alt" lang="{alt_summary_lang}">'
            f"{html.escape(alt_summary)}</p>"
        )
    if series:
        body.append(f'<p class="portfolio-card-series">{html.escape(series)}</p>')

    foot = ""
    if tags:
        chips = "".join(f'<span class="portfolio-tag">#{html.escape(tag)}</span>' for tag in tags[:4])
        foot = f'<div class="portfolio-card-foot">{chips}</div>'

    attrs = [
        'class="portfolio-card"',
        "data-portfolio-card",
        f'data-index="{index}"',
        f'data-id="{html.escape(str(entry.get("id") or ""), quote=True)}"',
        f'data-source="{html.escape(str(entry.get("source") or ""), quote=True)}"',
        f'data-kind="{html.escape(str(entry.get("kind") or ""), quote=True)}"',
        f'data-category="{html.escape(str(entry.get("category") or ""), quote=True)}"',
        f'data-year="{html.escape(year, quote=True)}"',
        f'data-series="{html.escape(series, quote=True)}"',
        f'data-topics="{html.escape("|".join(topics), quote=True)}"',
        f'data-tags="{html.escape("|".join(tags), quote=True)}"',
        f'data-date="{html.escape(date, quote=True)}"',
        f'data-search="{html.escape(_search_blob(entry), quote=True)}"',
    ]
    return (
        f'<article {" ".join(attrs)}>'
        f'<a class="portfolio-card-link" href="{html.escape(href, quote=True)}" '
        f'aria-label="{title_attr}">'
        f"{_cover_markup(entry, static_base)}"
        f'<div class="portfolio-card-body">{"".join(body)}</div>'
        "</a>"
        f"{foot}"
        "</article>"
    )


def _unique_pairs(values: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: set[str] = set()
    result: list[tuple[str, str]] = []
    for key, label in values:
        if not key or key in seen:
            continue
        seen.add(key)
        result.append((key, label))
    return result


def _chip(group: str, value: str, label: str, count: int, all_label: str) -> str:
    text = all_label if value == "" else label
    if value == "":
        href = "?"
    else:
        href = "?" + urlencode({group: value})
    return (
        f'<a class="portfolio-chip" href="{html.escape(href, quote=True)}" '
        f'data-portfolio-filter="{group}" data-value="{html.escape(value, quote=True)}" '
        f'aria-pressed="false">{html.escape(text)} '
        f'<span class="portfolio-chip-count">{count}</span></a>'
    )


def _filter_groups(catalog: list[dict], lang: str) -> list[tuple[str, str, list[tuple[str, str, int]], int]]:
    L = _labels(lang)
    groups: list[tuple[str, str, list[tuple[str, str, int]], int]] = []
    total = len(catalog)

    def counts(getter) -> list[tuple[str, str, int]]:
        order: list[tuple[str, str]] = []
        tally: dict[str, int] = {}
        for entry in catalog:
            key, label = getter(entry)
            if not key:
                continue
            if key not in tally:
                order.append((key, label))
                tally[key] = 0
            tally[key] += 1
        return [(key, label, tally[key]) for key, label in order]

    kinds = counts(lambda e: (e.get("kind") or "", e.get("kind_label") or e.get("kind") or ""))
    categories = counts(lambda e: (e.get("category") or "", e.get("category_label") or e.get("category") or ""))
    years_order: list[tuple[str, str]] = []
    year_tally: dict[str, int] = {}
    for entry in catalog:
        date = entry.get("date") or ""
        year = date[:4] if re.match(r"^\d{4}", date) else ""
        if not year:
            continue
        if year not in year_tally:
            years_order.append((year, year))
            year_tally[year] = 0
        year_tally[year] += 1
    years = sorted(
        [(key, label, year_tally[key]) for key, label in years_order],
        key=lambda row: row[0],
        reverse=True,
    )
    series = counts(lambda e: (e.get("series") or "", e.get("series") or ""))
    topics: list[tuple[str, str, int]] = []
    topic_order: list[str] = []
    topic_tally: dict[str, int] = {}
    for entry in catalog:
        for topic in entry.get("topics") or []:
            if topic not in topic_tally:
                topic_order.append(topic)
                topic_tally[topic] = 0
            topic_tally[topic] += 1
    topics = [(topic, topic, topic_tally[topic]) for topic in topic_order]

    if kinds:
        groups.append(("kind", L["groups"]["kind"], kinds, total))
    if categories:
        groups.append(("category", L["groups"]["category"], categories, total))
    if years:
        groups.append(("year", L["groups"]["year"], years, total))
    if series:
        groups.append(("series", L["groups"]["series"], series, total))
    if topics:
        groups.append(("topic", L["groups"]["topic"], topics, total))
    return groups


# ---------------------------------------------------------------------------
# 作品集首页
# ---------------------------------------------------------------------------


def render_index(base: Any, posts: Any, lang: str = "zh", root: str = "") -> str:
    """作品集首页 body（``<section class="portfolio-page" data-portfolio>``）。

    标题/简介、搜索框、类型/分类/年份/系列/专题筛选链接、卡片网格、无结果提示。
    所有卡片都直接输出在 HTML 中，不依赖 JS 即可浏览；筛选与 ``?q=`` 同步由
    ``static/portfolio.js`` 渐进增强。不输出内联脚本。
    """

    root_path = Path(base) if base is not None else BASE
    resolved = _resolve_lang(lang)
    L = _labels(resolved)
    root_text = _root_text(root)
    static_base = _static_root(root_text, resolved)
    catalog = build_catalog(root_path, posts, resolved, tolerate_errors=True)

    parts: list[str] = []
    parts.append(
        f'<section class="portfolio-page" data-portfolio data-lang="{resolved}" '
        f'data-count-template="{html.escape(str(L["count_template"]), quote=True)}">'
    )
    parts.append('  <header class="portfolio-hero">')
    parts.append(f'    <p class="eyebrow"><span></span>{html.escape(str(L["eyebrow"]))}</p>')
    parts.append(f'    <h1 class="portfolio-title">{html.escape(str(L["title"]))}</h1>')
    parts.append(f'    <p class="portfolio-lede">{html.escape(str(L["lede"]))}</p>')
    parts.append("  </header>")

    if not catalog:
        parts.append(
            f'  <p class="portfolio-empty" data-portfolio-empty>{html.escape(str(L["empty_all"]))}</p>'
        )
        parts.append("</section>")
        return "\n".join(parts)

    parts.append('  <div class="portfolio-controls">')
    parts.append('    <form class="portfolio-search" role="search" method="get" action="" data-portfolio-search-form>')
    parts.append(
        f'      <label class="visually-hidden" for="portfolio-search-input">{html.escape(str(L["search_label"]))}</label>'
    )
    parts.append(
        '      <input class="portfolio-search-input" id="portfolio-search-input" type="search" name="q" '
        'value="" autocomplete="off" spellcheck="false" maxlength="160" '
        f'placeholder="{html.escape(str(L["search_placeholder"]), quote=True)}" data-portfolio-search>'
    )
    parts.append(f'      <button class="portfolio-search-button" type="submit">{html.escape(str(L["search_button"]))}</button>')
    parts.append(
        f'      <button class="portfolio-search-clear" type="button" data-portfolio-clear hidden>{html.escape(str(L["clear"]))}</button>'
    )
    parts.append("    </form>")

    groups = _filter_groups(catalog, resolved)
    if groups:
        parts.append(f'    <nav class="portfolio-filters" aria-label="{html.escape(str(L["filters_label"]), quote=True)}">')
        for group, label, options, total in groups:
            chips = [_chip(group, "", str(L["all"]), total, str(L["all"]))]
            chips.extend(_chip(group, value, text, count, str(L["all"])) for value, text, count in options)
            parts.append(
                f'      <div class="portfolio-filter-group" data-portfolio-group="{group}">'
                f'<span class="portfolio-filter-label">{html.escape(label)}</span>'
                f'<div class="portfolio-chips" role="group" aria-label="{html.escape(label, quote=True)}">'
                f'{"".join(chips)}</div></div>'
            )
        parts.append("    </nav>")
    parts.append("  </div>")

    count_text = str(L["count_template"]).replace("{n}", str(len(catalog)))
    parts.append(
        f'  <p class="portfolio-status" data-portfolio-status role="status" aria-live="polite">{html.escape(count_text)}</p>'
    )
    parts.append(f'  <h2 class="portfolio-section-title">{html.escape(str(L["section_title"]))}</h2>')
    cards = [
        _card_markup(entry, resolved, root_text, static_base, index=index)
        for index, entry in enumerate(catalog, 1)
    ]
    parts.append(f'  <div class="portfolio-grid" data-portfolio-grid>{"".join(cards)}</div>')
    parts.append(
        f'  <p class="portfolio-empty" data-portfolio-empty hidden>{html.escape(str(L["empty"]))}</p>'
    )
    parts.append("</section>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 作品详情
# ---------------------------------------------------------------------------


def _is_legacy_work(work: Any, base: Any) -> bool:
    """旧式作品（只有 library schema 字段）返回 True；新式/interactive 返回 False。"""

    if not isinstance(work, dict):
        return True
    if work.get("_legacy"):
        return True
    kind = single_line(work.get("kind") or "", 40).lower()
    if kind not in LEGACY_KINDS:
        return False
    wid = works_registry._wid(work.get("id") or work.get("title") or "")
    raw = works_registry.public_entry(base, wid) if wid else None
    if isinstance(raw, dict):
        return not any(key in raw for key in NEW_SCHEMA_KEYS)
    for key in _STRONG_NEW_KEYS:
        if work.get(key):
            return False
    try:
        if int(work.get("version") or 1) > 1:
            return False
    except (TypeError, ValueError):
        pass
    return True


def _paragraphs(text: str, lang_attr: str = "") -> str:
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    chunks = [chunk.strip() for chunk in re.split(r"\n\s*\n", normalized) if chunk.strip()]
    if not chunks:
        return ""
    attr = f' lang="{lang_attr}"' if lang_attr else ""
    out: list[str] = []
    for chunk in chunks:
        escaped = html.escape(chunk).replace("\n", "<br>")
        out.append(f"<p{attr}>{escaped}</p>")
    return "".join(out)


def _language_label(value: str, lang: str) -> str:
    L = _labels(lang)
    key = single_line(value or "", 20).lower()
    if key in ("zh", "zh-cn", "chinese", "中文"):
        return str(L["lang_zh"])
    if key in ("en", "en-us", "english", "英文"):
        return str(L["lang_en"])
    if key in ("bilingual", "zh-en", "双语"):
        return str(L["lang_bilingual"])
    return value


def _status_label(value: str, lang: str) -> str:
    key = single_line(value or "", 30)
    if not key:
        return ""
    table = _STATUS_EN if lang == "en" else _STATUS_ZH
    return table.get(key, key)


def _find_post(posts: Any, slug: str) -> Any | None:
    if not posts or not slug:
        return None
    for post in posts:
        if single_line(_get(post, "slug", "") or "", 160) == slug:
            return post
    return None


def _facts_markup(w: dict, lang: str, root: Path) -> str:
    L = _labels(lang)
    rows: list[str] = []

    def add(label: str, value: str) -> None:
        if not value:
            return
        rows.append(
            f'<div class="portfolio-fact"><dt>{html.escape(label)}</dt><dd>{html.escape(value)}</dd></div>'
        )

    kind = w.get("kind") or ""
    category = w.get("category") or ""
    if kind:
        add(str(L["fact_kind"]), kind_label(kind, lang, root, w))
    if category:
        add(str(L["fact_category"]), category_info(category, root).get("label" if lang != "en" else "label_en") or category)
    add(str(L["fact_status"]), _status_label(str(w.get("status") or ""), lang))
    date = str(w.get("date") or "")
    updated = str(w.get("updated") or "")
    add(str(L["fact_date"]), date)
    if updated and updated != date:
        add(str(L["fact_updated"]), updated)
    add(str(L["fact_version"]), f"v{max(1, int(w.get('version') or 1))}")
    series = str(w.get("series") or "")
    if series:
        order = int(w.get("series_order") or 0)
        add(str(L["fact_series"]), f"{series} · {order}" if order else series)
    add(str(L["fact_author"]), str(w.get("author") or ""))
    add(str(L["fact_language"]), _language_label(str(w.get("language") or ""), lang))
    if not rows:
        return ""
    return f'<dl class="portfolio-facts">{"".join(rows)}</dl>'


def _tags_markup(w: dict, lang: str) -> str:
    tags = w.get("tags_en") if lang == "en" and w.get("tags_en") else w.get("tags") or []
    if not tags:
        return ""
    chips = "".join(f'<span class="portfolio-tag">#{html.escape(str(tag))}</span>' for tag in tags)
    return f'<div class="portfolio-tags">{chips}</div>'


def _stage_markup(w: dict, lang: str, static_base: str, frame_title: str) -> str:
    L = _labels(lang)
    src = _interactive_src(w, static_base)
    title_attr = html.escape(frame_title + str(L["frame_suffix"]), quote=True)
    return (
        '<section class="portfolio-stage" aria-labelledby="portfolio-stage-title">'
        f'<h2 class="portfolio-section-title" id="portfolio-stage-title">{html.escape(str(L["stage_title"]))}</h2>'
        '<div class="portfolio-stage-frame">'
        f'<button type="button" class="button button--ink" data-start-work>{"Start experience" if lang == "en" else "开始体验"}</button>'
        '<template data-work-template>'
        f'<iframe src="{html.escape(src, quote=True)}" sandbox="allow-scripts" allow="autoplay" allowfullscreen '
        f'loading="lazy" title="{title_attr}" referrerpolicy="no-referrer" data-portfolio-frame></iframe></template>'
        "</div>"
        '<div class="portfolio-stage-actions">'
        f'<a class="button" href="../works.html">← {"Back to works" if lang == "en" else "返回作品集"}</a>'
        f'<a class="button button--line" href="{html.escape(src, quote=True)}" target="_blank" rel="noopener noreferrer">'
        f'{html.escape(str(L["fullscreen"]))} <span aria-hidden="true">↗</span></a>'
        f'<span class="portfolio-stage-note">{html.escape(str(L["sandbox_note"]))}</span>'
        "</div>"
        "</section>"
    )


def _downloads_markup(w: dict, lang: str, root: str, static_base: str) -> str:
    L = _labels(lang)
    rows: list[str] = []
    seen: set[str] = set()

    def add(label: str, url: str, kind: str = "", size: int = 0) -> None:
        if not url or url in seen:
            return
        seen.add(url)
        meta_bits = []
        if kind:
            meta_bits.append(html.escape(single_line(kind, 30)))
        if size and size > 0:
            meta_bits.append(html.escape(human_size(size)))
        meta_html = f'<span class="portfolio-download-meta">{" · ".join(meta_bits)}</span>' if meta_bits else ""
        external = bool(_HTTP_RE.match(url))
        rel = ' target="_blank" rel="noopener noreferrer"' if external else ""
        rows.append(
            '<li class="portfolio-download">'
            f'<a class="portfolio-download-link" href="{html.escape(url, quote=True)}" download{rel}>'
            f'<span class="portfolio-download-label">{html.escape(label)}</span>{meta_html}'
            '<span class="portfolio-download-arrow" aria-hidden="true">↓</span></a></li>'
        )

    for item in w.get("downloads") or []:
        if not isinstance(item, dict):
            continue
        path = item.get("path") or ""
        url = _download_url(path, root, static_base)
        if not url:
            continue
        label = single_line(
            (item.get("label_en") if lang == "en" and item.get("label_en") else item.get("label")) or path,
            120,
        )
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        add(label or "下载", url, str(item.get("kind") or ""), size)

    epub = w.get("epub") or ""
    if epub:
        url = _download_url(epub, root, static_base)
        if url and url not in seen:
            add("EPUB", url, "epub", 0)
    if not rows:
        return ""
    return (
        '<section class="portfolio-detail-section portfolio-downloads" aria-labelledby="portfolio-downloads-title">'
        f'<h2 class="portfolio-section-title" id="portfolio-downloads-title">{html.escape(str(L["downloads"]))}</h2>'
        f'<ul class="portfolio-download-list">{"".join(rows)}</ul>'
        "</section>"
    )


def _prose_section(section_id: str, title: str, zh_text: str, en_text: str, lang: str, *, extra_class: str = "") -> str:
    """简介/制作说明区块：当前语言为主，另一语言作为次级段落保留。"""

    if lang == "en":
        primary, primary_lang = en_text or zh_text, "en" if en_text else "zh-CN"
        alt, alt_lang = (zh_text if zh_text and zh_text != primary else ""), "zh-CN"
    else:
        primary, primary_lang = zh_text or en_text, "zh-CN"
        alt, alt_lang = (en_text if en_text and en_text != primary else ""), "en"
    body = _paragraphs(primary, primary_lang)
    if alt:
        body += _paragraphs(alt, alt_lang)
    if not body:
        return ""
    classes = "portfolio-detail-section portfolio-detail-prose" + (f" {extra_class}" if extra_class else "")
    return (
        f'<section class="{classes}" aria-labelledby="{section_id}-title">'
        f'<h2 class="portfolio-section-title" id="{section_id}-title">{html.escape(title)}</h2>'
        f"{body}</section>"
    )


def render_work_detail(work: Any, posts: Any, base: Any, lang: str = "zh", root: str = "..") -> str | None:
    """新式 / interactive / 独立作品详情 body；旧式（legacy）作品返回 ``None``。

    返回 ``None`` 时由 build 回退 ``library.work_page``。交互作品渲染
    ``sandbox="allow-scripts"`` 的 iframe（``<asset_root>static/interactive/<id>/<entry>``）
    与全屏链接；其余作品渲染封面、简介、标签、日期、版本、下载列表、相关作品；
    post-backed 作品给出文章链接。所有文本均已转义，不含内联脚本。
    """

    if not isinstance(work, dict):
        return None
    root_path = Path(base) if base is not None else BASE
    if _is_legacy_work(work, root_path):
        return None
    w = normalize_work(work, base=root_path)
    wid = w.get("id") or works_registry._wid(work.get("id") or work.get("title") or "")
    title_zh = str(w.get("title") or "").strip()
    if not wid or not (title_zh or w.get("title_en")):
        return None
    w["id"] = wid
    resolved = _resolve_lang(lang)
    L = _labels(resolved)
    root_text = _root_text(root)
    static_base = _static_root(root_text, resolved)

    title_en = str(w.get("title_en") or "").strip()
    if resolved == "en":
        title, title_lang = (title_en or title_zh), "en" if title_en else "zh-CN"
        alt_title, alt_title_lang = (title_zh if title_en and title_zh != title else ""), "zh-CN"
    else:
        title, title_lang = (title_zh or title_en), "zh-CN"
        alt_title, alt_title_lang = (title_en if title_en and title_en != title else ""), "en"

    summary_zh = str(w.get("summary") or "").strip()
    summary_en = str(w.get("summary_en") or "").strip()
    if resolved == "en":
        summary, summary_lang = (summary_en or summary_zh), "en" if summary_en else "zh-CN"
        alt_summary, alt_summary_lang = (summary_zh if summary_zh and summary_zh != summary else ""), "zh-CN"
    else:
        summary, summary_lang = (summary_zh or summary_en), "zh-CN"
        alt_summary, alt_summary_lang = (summary_en if summary_en and summary_en != summary else ""), "en"

    kind = str(w.get("kind") or "")
    is_interactive = kind == "interactive"
    cover = _media_url(w.get("cover"), static_base, bare_dir="images")
    tags_html = _tags_markup(w, resolved)
    facts_html = _facts_markup(w, resolved, root_path)

    post_slug = single_line(w.get("post") or "", 160)
    post = _find_post(posts, post_slug)
    if not cover and post is not None and not _get(post, "draft", False):
        cover = _media_url(post_cover(post), static_base)
    if work.get("kind") == "interactive":
        L = dict(L, read_article="Read the creative notes" if resolved=="en" else "阅读创作手记")
    post_link = ""
    if post is not None and not _get(post, "draft", False):
        post_link = (
            f'<a class="button button--ink portfolio-read-article" href="{html.escape(root_text + _post_url(post_slug), quote=True)}">'
            f'{html.escape(str(L["read_article"]))} <span aria-hidden="true">→</span></a>'
        )

    parts: list[str] = []
    parts.append(
        f'<article class="portfolio-detail" data-portfolio-detail data-work-id="{html.escape(wid, quote=True)}" '
        f'data-kind="{html.escape(kind, quote=True)}" data-source="work">'
    )
    parts.append(
        f'  <p class="portfolio-back"><a class="text-link" href="{html.escape(root_text + "works.html", quote=True)}">'
        f'<span aria-hidden="true">←</span> {html.escape(str(L["back"]))}</a></p>'
    )
    hero_classes = "portfolio-detail-hero" + (" portfolio-detail-hero--with-cover" if cover else "")
    parts.append(f'  <header class="{hero_classes}">')
    parts.append('    <div class="portfolio-detail-intro">')
    parts.append(
        f'      <p class="eyebrow"><span></span>PORTFOLIO · {html.escape(kind_label(kind or "original", resolved, root_path, w))}</p>'
    )
    parts.append(f'      <h1 class="portfolio-detail-title" lang="{title_lang}">{html.escape(title)}</h1>')
    if resolved == "en" and (not title_en or (summary_zh and not summary_en)):
        parts.append('      <p class="portfolio-detail-title-alt" lang="en">Chinese original</p>')
    if alt_title:
        parts.append(
            f'      <p class="portfolio-detail-title-alt" lang="{alt_title_lang}">{html.escape(alt_title)}</p>'
        )
    if summary:
        parts.append(
            f'      <p class="portfolio-detail-lede" lang="{summary_lang}">{html.escape(summary)}</p>'
        )
    if alt_summary:
        parts.append(
            f'      <p class="portfolio-detail-lede portfolio-detail-lede--alt" lang="{alt_summary_lang}">'
            f"{html.escape(alt_summary)}</p>"
        )
    if facts_html:
        parts.append(f"      {facts_html}")
    if tags_html:
        parts.append(f"      {tags_html}")
    actions: list[str] = []
    if post_link:
        actions.append(post_link)
    if actions:
        parts.append(f'      <div class="portfolio-detail-actions">{"".join(actions)}</div>')
    parts.append("    </div>")
    if cover:
        parts.append(
            '    <figure class="portfolio-detail-cover">'
            f'<img src="{html.escape(cover, quote=True)}" alt="" loading="lazy" decoding="async">'
            "</figure>"
        )
    parts.append("  </header>")

    if is_interactive:
        parts.append("  " + _stage_markup(w, resolved, static_base, title))

    description_zh = str(w.get("description") or "").strip()
    description_en = str(w.get("description_en") or "").strip()
    about = _prose_section("portfolio-about", str(L["about"]), description_zh, description_en, resolved)
    if about:
        parts.append("  " + about)

    downloads = _downloads_markup(w, resolved, root_text, static_base)
    if downloads:
        parts.append("  " + downloads)

    credits = str(w.get("credits") or "").strip()
    if credits:
        credits_section = _prose_section(
            "portfolio-credits", str(L["credits"]), credits, credits, resolved, extra_class="portfolio-credits"
        )
        if credits_section:
            parts.append("  " + credits_section)

    license_text = str(w.get("license") or "").strip()
    if license_text:
        parts.append(
            '  <section class="portfolio-detail-section portfolio-license" aria-labelledby="portfolio-license-title">'
            f'<h2 class="portfolio-section-title" id="portfolio-license-title">{html.escape(str(L["license"]))}</h2>'
            f'<p class="portfolio-license-text">{html.escape(license_text)}</p>'
            "</section>"
        )

    related = related_markup(w, root_path, lang=resolved, root=root_text)
    if related:
        parts.append("  " + related)

    parts.append("</article>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 文章 ↔ 作品互链与相关作品
# ---------------------------------------------------------------------------


def related_markup(work: Any, base: Any, lang: str = "zh", root: str = "..") -> str:
    """作品详情页底部的「相关作品」卡片区；无相关项返回空串。"""

    if not isinstance(work, dict):
        return ""
    root_path = Path(base) if base is not None else BASE
    resolved = _resolve_lang(lang)
    root_text = _root_text(root)
    static_base = _static_root(root_text, resolved)
    works = _safe_public_works(root_path)
    if not works:
        return ""
    current = normalize_work(work, base=root_path)
    related = works_registry.related_works(current, works, limit=4)
    if not related:
        return ""
    L = _labels(resolved)
    cards: list[str] = []
    for index, rel in enumerate(related, 1):
        entry = _work_entry(rel, resolved, root_path)
        if entry is None:
            continue
        cards.append(_card_markup(entry, resolved, root_text, static_base, index=index))
    if not cards:
        return ""
    return (
        '<section class="portfolio-related" aria-labelledby="portfolio-related-title">'
        '<div class="portfolio-related-head">'
        f'<h2 class="portfolio-section-title" id="portfolio-related-title">{html.escape(str(L["related"]))}</h2>'
        f'<a class="text-link" href="{html.escape(root_text + "works.html", quote=True)}">'
        f'{html.escape(str(L["all_works"]))} <span aria-hidden="true">→</span></a>'
        "</div>"
        f'<div class="portfolio-grid portfolio-grid--related">{"".join(cards)}</div>'
        "</section>"
    )


def post_work_links(post: Any, base: Any, root: str = "..") -> str:
    """文章页的「收录于作品集」入口：works.json 中 ``post == post.slug`` 的作品。

    草稿文章、没有关联作品时返回 ``""``。语言跟随 ``languages.en()`` 上下文。
    """

    if post is None or _get(post, "draft", False):
        return ""
    slug = single_line(_get(post, "slug", "") or "", 160)
    if not slug:
        return ""
    root_path = Path(base) if base is not None else BASE
    works = _safe_public_works(root_path)
    matches = [w for w in works if single_line(w.get("post") or "", 160) == slug]
    if not matches:
        return ""
    resolved = _context_lang()
    L = dict(_labels(resolved))
    if any(w.get("kind") == "interactive" for w in matches):
        L["post_links_title"] = "Experience the work" if resolved == "en" else "体验交互作品"
    root_text = _root_text(root)
    items: list[str] = []
    for work in matches:
        wid = work.get("id") or ""
        if not wid:
            continue
        url = root_text + _work_url(wid)
        title = (
            work.get("title_en") or work.get("title") or wid
            if resolved == "en"
            else work.get("title") or work.get("title_en") or wid
        )
        kind_text = kind_label(work.get("kind") or "original", resolved, root_path, work)
        items.append(
            '<li class="post-work-link-item">'
            f'<a class="post-work-link" href="{html.escape(url, quote=True)}" data-work-id="{html.escape(str(wid), quote=True)}">'
            f'<span class="post-work-link-kind">{html.escape(kind_text)}</span>'
            f'<span class="post-work-link-title">{html.escape(str(title))}</span>'
            '<span class="post-work-link-arrow" aria-hidden="true">→</span>'
            "</a></li>"
        )
    if not items:
        return ""
    return (
        '<aside class="post-work-links" aria-labelledby="post-work-links-title" data-post-work-links>'
        '<p class="eyebrow"><span></span>PORTFOLIO</p>'
        f'<h2 class="post-work-links-title" id="post-work-links-title">{html.escape(str(L["post_links_title"]))}</h2>'
        f'<ul class="post-work-links-list">{"".join(items)}</ul>'
        "</aside>"
    )


# ---------------------------------------------------------------------------
# 资源标签
# ---------------------------------------------------------------------------


def portfolio_assets(root: str = "") -> tuple[str, str]:
    """作品集 CSS/JS 标签（普通引用，不指纹化）；返回 ``(css_link, js_script)``。"""

    root_text = _root_text(root)
    static_base = _static_root(root_text, _context_lang())
    css = f'<link rel="stylesheet" href="{static_base}static/portfolio.css">'
    js = f'<script src="{static_base}static/portfolio.js" defer></script>'
    return css, js


def portfolio_css(root: str = "") -> str:
    """只取作品集样式标签（文章页需要参考文献 / 收录入口样式时可用）。"""

    return portfolio_assets(root)[0]
