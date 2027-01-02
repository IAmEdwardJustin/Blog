"""Edward's Notes · V4.0–V4.2 私人数字书房与作品集：作品页与书房页的正文生成。

本模块只产出「正文片段」，页面外壳（base.html、导航、SEO、脚本与样式引用）
由 build.py 集成；模块本身不写任何文件，也不发起网络请求。

公开接口
--------
* ``load_works(base)``             读取 ``base/works.json`` 的作品清单；
* ``chapters_of(post)``            从文章 Markdown 的二级标题提取章节；
* ``work_page(work, posts, root, lang=None)`` 渲染单部作品主页正文；
* ``library_page(root, posts, lang=None)``    渲染书房 / 阅读中心容器，条目由 ``static/library.js`` 在本机填充；
* ``album_meta_markup(meta, lang=None)``      摄影元数据白名单输出（绝不输出 GPS / 位置）；
* ``music_links_markup(meta, lang=None)``     关联乐谱 / 录音 / 手记链接；
* ``resolve_lang(lang)``           把可选 ``lang`` 参数归一成 ``"zh"`` / ``"en"``。

英文标签（V4.2）
----------------
上面这些渲染函数的 ``lang`` 参数都是可选的：

* ``lang="en"`` 输出英文标签（体裁、章节、续读、EPUB、书房按钮、摄影 / 音乐字段名等）；
* ``lang="zh"`` 强制中文（V4.1 及以前的默认行为）；
* 省略或传 ``None`` 时跟随 ``languages.en()`` 上下文（默认中文），所以 ``build.py`` 里
  ``with language(english):`` 包住的英文页面即使不显式传参也会得到英文标签；
  ``build.py`` 也可以显式传 ``lang="en" if en() else "zh"``，两者等价。

无论语言如何，摄影 / 音乐元数据都只按同一份字段白名单输出，GPS / 位置字段一律忽略。

锚点为什么与 build 一致
----------------------
``build.markdown_to_html`` 用 python-markdown 的 ``toc`` 扩展生成标题 id：默认 slugify
只保留 ASCII 单词字符，所以纯中文标题会依次得到 ``_1``、``_2``……，重复标题追加
``_1`` 后缀，``attr_list`` 的显式 id 优先，代码块里的 ``##`` 不算标题。本模块不导入
build（避免集成时循环依赖），而是用同一套扩展、同一份 toc 配置、同一个 ``$...$``
公式内联规则重建渲染器，直接读取 ``toc_tokens``。``tests/test_library.py`` 会把这里的
结果与 ``build.markdown_to_html`` 的真实输出逐条比对；任何一边改了渲染配置，测试都会失败。

安全
----
所有来自 works.json / 文章元数据的文本都经 ``html.escape`` 转义后写入 HTML；不输出
内联脚本；摄影元数据只按白名单字段输出，GPS、经纬度、地点等位置字段一律忽略。
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree

import markdown

try:  # languages.py 与 build.py 同目录；单独 import 本模块做测试时也能找到。
    import languages as _languages
except Exception:  # pragma: no cover - 仅在脱离仓库上下文单独加载时触发
    _languages = None

__all__ = [
    "AUTHOR",
    "KIND_LABELS",
    "KIND_LABELS_EN",
    "ALBUM_FIELDS_EN",
    "MUSIC_FIELDS_EN",
    "STATUS_LABELS_EN",
    "LIBRARY_FILTERS_EN",
    "resolve_lang",
    "load_works",
    "chapters_of",
    "work_page",
    "library_page",
    "album_meta_markup",
    "music_links_markup",
]

#: 作品清单文件名（位于站点根目录，与 build.py 同级）。
WORKS_FILENAME = "works.json"

#: 站内默认作者署名；works.json 可用可选的 ``author`` 字段覆盖。
AUTHOR = "Edward"

#: works.json 的 ``kind`` 到中文体裁名的映射；未知值不渲染体裁一栏。
KIND_LABELS = {
    "novel": "长篇小说",
    "essays": "随笔集",
    "collection": "作品集",
}

#: 英文页面的体裁名（与 ``KIND_LABELS`` 同一组键）。
KIND_LABELS_EN = {
    "novel": "Novel",
    "essays": "Essays",
    "collection": "Collection",
}

#: works.json 里已知的中文连载状态在英文页面的写法；未知值原样保留（数据，不是标签）。
STATUS_LABELS_EN = {
    "连载": "Ongoing",
    "连载中": "Ongoing",
    "完结": "Completed",
    "已完结": "Completed",
    "已完成": "Completed",
}

#: 摄影元数据白名单：只有这些字段会出现在页面上，顺序即展示顺序。
ALBUM_FIELDS = (
    ("shot_date", "拍摄时间"),
    ("camera", "相机"),
    ("lens", "镜头"),
    ("film", "胶片"),
    ("caption", "题注"),
)

#: 摄影元数据在英文页面的标签；字段白名单与 ``ALBUM_FIELDS`` 完全相同。
ALBUM_FIELDS_EN = (
    ("shot_date", "Shot"),
    ("camera", "Camera"),
    ("lens", "Lens"),
    ("film", "Film"),
    ("caption", "Caption"),
)

#: 音乐关联字段白名单：只接受站内相对路径。
MUSIC_FIELDS = (
    ("score", "乐谱"),
    ("audio", "录音"),
    ("notes", "手记"),
)

#: 音乐关联字段在英文页面的标签；字段白名单与 ``MUSIC_FIELDS`` 完全相同。
MUSIC_FIELDS_EN = (
    ("score", "Score"),
    ("audio", "Recording"),
    ("notes", "Notes"),
)


def resolve_lang(lang: object = None) -> str:
    """把可选的 ``lang`` 参数归一成 ``"zh"`` / ``"en"``。

    * ``"en"`` / ``"en-US"`` / ``"en-GB"`` 等以 ``en`` 开头的字符串 → ``"en"``；
    * ``"zh"`` / ``"zh-CN"`` 等以 ``zh`` 开头的字符串 → ``"zh"``；
    * ``True`` / ``False`` 分别视为 ``"en"`` / ``"zh"``（方便直接传 ``en()``）；
    * 省略、``None`` 或无法识别的值 → 跟随 ``languages.en()`` 上下文，默认中文。
    """

    if isinstance(lang, bool):
        return "en" if lang else "zh"
    if isinstance(lang, str):
        value = lang.strip().lower()
        if value.startswith("en"):
            return "en"
        if value.startswith("zh"):
            return "zh"
    if _languages is not None:
        try:
            return "en" if _languages.en() else "zh"
        except Exception:  # pragma: no cover - 上下文读取失败时退回中文
            pass
    return "zh"


# ---------------------------------------------------------------------------
# 文本与转义小工具
# ---------------------------------------------------------------------------


def _text(value: object) -> str:
    """把配置值收敛成去首尾空白、折叠换行的单行文本；容器 / 布尔 / None 视为空。"""

    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, str):
        text = value
    elif isinstance(value, (int, float)):
        text = str(value)
    else:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def _plain_text(value: object) -> str:
    """toc token 的 name 是转义后的纯文本；还原实体并折叠空白。"""

    if not isinstance(value, str):
        return ""
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def _post_field(post: object, name: str, default: object = None) -> object:
    """同时兼容 build.Post 这类对象与普通 dict（便于测试与其它工具复用）。"""

    if isinstance(post, dict):
        return post.get(name, default)
    return getattr(post, name, default)


def _find_post(posts: object, slug: str) -> object | None:
    """在 posts 里按 slug 找主文章；找不到返回 None。"""

    if not posts:
        return None
    for post in posts:
        if _text(_post_field(post, "slug", "")) == slug:
            return post
    return None


def _quote_segment(value: str) -> str:
    """URL 路径段编码，与 build.quote_path 对单个片段的处理一致。"""

    return quote(value, safe="-._~")


def _post_url(slug: str, root: str = "") -> str:
    return f"{root}posts/{_quote_segment(slug)}.html"


def _root_value(root: object) -> str:
    return root if isinstance(root, str) else ""


# ---------------------------------------------------------------------------
# 作品清单
# ---------------------------------------------------------------------------


def load_works(base: Path) -> list[dict]:
    """读取 ``base/works.json`` 并返回作品列表。

    约定 schema::

        {"works": [{
            "id": "slug", "title": "…", "title_en": "…", "subtitle": "…",
            "description": "…", "post": "主文章 slug", "epub": "可选相对路径",
            "cover": "可选相对路径", "kind": "novel|essays|collection",
            "status": "连载|完结", "author": "可选，默认 Edward"
        }]}

    * 文件不存在或内容为空（含只有空白 / BOM）→ ``[]``；
    * JSON 非法、顶层不是对象、``works`` 不是数组、条目不是对象、缺少 ``id`` /
      ``title``、``id`` 重复 → 抛 ``ValueError``（消息带中文原因，方便构建时报错）；
    * 返回的是条目的浅拷贝，调用方修改不会污染再次读取的结果。
    """

    path = Path(base) / WORKS_FILENAME
    if not path.exists():
        return []
    if not path.is_file():
        raise ValueError(f"{WORKS_FILENAME} 不是文件：{path}")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:  # 权限 / 编码错误都转成可读的构建错误
        raise ValueError(f"无法读取 {WORKS_FILENAME}：{exc}") from exc
    text = raw.lstrip("\ufeff").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{WORKS_FILENAME} 不是合法的 JSON（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f'{WORKS_FILENAME} 顶层必须是对象，形如 {{"works": [...]}}')
    works = data.get("works", [])
    if not isinstance(works, list):
        raise ValueError(f"{WORKS_FILENAME} 的 works 必须是数组")

    result: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(works, 1):
        if not isinstance(item, dict):
            raise ValueError(f"{WORKS_FILENAME} 第 {index} 个作品必须是对象")
        work_id = _text(item.get("id"))
        if not work_id:
            raise ValueError(f"{WORKS_FILENAME} 第 {index} 个作品缺少 id")
        if not _text(item.get("title")):
            raise ValueError(f"{WORKS_FILENAME} 的作品「{work_id}」缺少 title")
        if work_id in seen:
            raise ValueError(f"{WORKS_FILENAME} 出现重复的作品 id：「{work_id}」")
        seen.add(work_id)
        result.append(dict(item))
    return result


# ---------------------------------------------------------------------------
# 章节提取：复刻 build.markdown_to_html 的 toc 结果
# ---------------------------------------------------------------------------

# 与 build.markdown_to_html 完全相同的渲染配置（只读复刻，不导入 build）。
_MARKDOWN_EXTENSIONS = ["extra", "sane_lists", "smarty", "toc"]
_MARKDOWN_TOC_CONFIG = {"permalink": False, "toc_depth": "2-3", "title": "目录"}
_MARKDOWN_OUTPUT_FORMAT = "html5"

# 与 build.TEX_PATTERN / build.FormulaInline 保持一致：位于代码段与 Markdown
# 转义之间，让 TeX 里的反斜杠、*、_ 原样保留。标题里出现 $...$ 时，只有注册了
# 这条规则，toc 生成的 id 与标题文字才会和 build.markdown_to_html 相同。
_TEX_PATTERN = (
    r"(?<!\\)(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|"
    r"\\\((.+?)\\\)|(?<!\$)\$(?![\s$])((?:\\\$|[^$\n])+?)(?<![\s\\])\$(?![\d$]))"
)


class _FormulaInline(markdown.inlinepatterns.InlineProcessor):
    """把 ``$...$`` / ``$$...$$`` / ``\\(...\\)`` / ``\\[...\\]`` 包成 formula 元素。"""

    ANCESTOR_EXCLUDES = ("code", "pre")

    def handleMatch(self, match, data):
        block = match.group(1) is not None or match.group(2) is not None
        tex = next(part for part in match.groups() if part is not None).strip()
        element = ElementTree.Element(
            "span", {"class": "formula formula-block" if block else "formula"}
        )
        element.text = markdown.util.AtomicString(tex)
        return element, match.start(), match.end()


def _toc_tokens(content: str) -> list[dict]:
    """渲染 Markdown 并返回按文档顺序展开的 toc token 列表。"""

    renderer = markdown.Markdown(
        extensions=list(_MARKDOWN_EXTENSIONS),
        extension_configs={"toc": dict(_MARKDOWN_TOC_CONFIG)},
        output_format=_MARKDOWN_OUTPUT_FORMAT,
    )
    renderer.inlinePatterns.register(
        _FormulaInline(_TEX_PATTERN, renderer), "journal-math", 185
    )
    renderer.convert(content)
    tokens = getattr(renderer, "toc_tokens", None)
    if not isinstance(tokens, list):
        return []

    ordered: list[dict] = []

    def walk(items: list) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            ordered.append(item)
            children = item.get("children")
            if isinstance(children, list):
                walk(children)

    walk(tokens)
    return ordered


def chapters_of(post, *, field: str = "content") -> list[dict]:
    """从文章 Markdown 的二级标题提取章节。

    返回 ``[{"id": 锚点, "title": 纯文本标题, "anchor": 锚点}]``，顺序与原文一致。
    锚点直接取 python-markdown toc 的 ``id``，与 ``build.markdown_to_html`` 生成的
    ``<h2 id="…">`` 相同（见模块说明）。空标题的 ``##`` 不算章节；三级及以下标题
    仍会占用 id 序号（与 build 行为一致），但不会出现在返回值里。

    ``field`` 默认 ``"content"``；英文页面可传 ``"content_en"``。
    """

    content = _post_field(post, field, "")
    if not isinstance(content, str) or not content.strip():
        return []
    chapters: list[dict] = []
    for token in _toc_tokens(content):
        if token.get("level") != 2:
            continue
        anchor = token.get("id")
        title = _plain_text(token.get("name"))
        if not isinstance(anchor, str) or not anchor or not title:
            continue
        chapters.append({"id": anchor, "title": title, "anchor": anchor})
    return chapters


# ---------------------------------------------------------------------------
# 资源地址：作品封面 / EPUB / 音乐关联
# ---------------------------------------------------------------------------

_HTTP_RE = re.compile(r"^https?://", re.IGNORECASE)
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def _split_suffix(value: str) -> tuple[str, str]:
    """把 ``路径?查询#片段`` 拆成路径与后缀，后缀不参与编码。"""

    match = re.match(r"^([^?#]*)(.*)$", value, flags=re.DOTALL)
    if not match:
        return value, ""
    return match.group(1), match.group(2)


def _asset_url(value: object, root: str = "") -> str:
    """解析作品封面 / EPUB 等站内资源地址。

    * 相对路径按站点根拼接 ``root``，逐段编码（保留 ``/``）；
    * ``http(s)://`` 原样保留（作者明确给出的外部地址）；
    * ``javascript:`` / ``data:`` / ``vbscript:``、协议相对 ``//`` 以及带 ``..``
      的路径一律拒绝，返回空串（调用方据此不渲染入口）。
    """

    raw = _text(value)
    if not raw:
        return ""
    if raw.startswith("//"):
        return ""
    if _SCHEME_RE.match(raw):
        return raw if _HTTP_RE.match(raw) else ""
    path_part, suffix = _split_suffix(raw)
    segments = [seg for seg in path_part.split("/") if seg not in ("", ".")]
    if not segments or any(seg == ".." for seg in segments):
        return ""
    encoded = "/".join(quote(seg, safe="-._~") for seg in segments)
    return f"{root}{encoded}{suffix}"


def _relative_link(value: object) -> str:
    """音乐关联只接受站内相对路径；外链、协议地址与 ``..`` 路径返回空串。"""

    raw = _text(value)
    if not raw or raw.startswith("//"):
        return ""
    if _SCHEME_RE.match(raw):
        return ""
    path_part, suffix = _split_suffix(raw)
    segments = [seg for seg in path_part.split("/") if seg not in ("", ".")]
    if not segments or any(seg == ".." for seg in segments):
        return ""
    encoded = "/".join(quote(seg, safe="-._~") for seg in segments)
    return f"{encoded}{suffix}"


# ---------------------------------------------------------------------------
# 作品主页
# ---------------------------------------------------------------------------


def work_page(work: dict, posts: list, root: str = "", *, lang: object = None) -> str:
    """返回单部作品主页的正文 HTML（``<article class="work-page" data-work="…">``）。

    * 章节来自主文章 ``work["post"]`` 的 ``##`` 标题，链接为
      ``{root}posts/{slug}.html#{anchor}``；
    * 主文章不存在、主文章是草稿，或作品缺少 ``id`` / ``title`` / ``post`` 时返回
      空串——草稿作品不渲染，避免把未公开的标题或章节泄露到页面上；
    * ``work["epub"]`` 有可用值时渲染 ``<a href="…" download>`` 下载入口；
    * ``data-work-progress`` 是续读进度钩子，由 ``static/library.js`` 读取
      ``notes-position:<slug>:<lang>`` 后填充并取消 ``hidden``；
    * 所有动态文本均已转义，输出中不含任何 ``<script>`` 或内联事件。

    ``lang``（V4.2，可选）：``"en"`` 时输出英文标签与按钮（体裁、状态、章节数、
    Start reading / Download EPUB / Resume / Chapters 等），并优先用 ``title_en`` /
    ``subtitle_en`` / ``description_en`` 作为英文页面的标题与简介；``"zh"`` 或省略时
    保持 V4.1 的中文输出（省略时跟随 ``languages.en()`` 上下文，默认中文）。
    """

    if not isinstance(work, dict):
        return ""
    work_id = _text(work.get("id"))
    title = _text(work.get("title"))
    post_slug = _text(work.get("post"))
    if not work_id or not title or not post_slug:
        return ""

    post = _find_post(posts, post_slug)
    if post is None or bool(_post_field(post, "draft", False)):
        return ""

    root = _root_value(root)
    english = resolve_lang(lang) == "en"
    asset_prefix = root + ("../" if english and root else "")
    chapters = chapters_of(post)
    post_url = _post_url(post_slug, root)
    # 作品页链接的是中文正文 posts/<slug>.html；main.js 用 prose.lang 作为进度键的
    # 语言段，中文正文默认 zh-CN，英文原文（fallback）文章为 en。
    post_lang = "en" if bool(_post_field(post, "fallback", False)) else "zh-CN"

    kind = _text(work.get("kind")).lower()
    kind_label = (KIND_LABELS_EN if english else KIND_LABELS).get(kind, "")
    status = _text(work.get("status"))
    status_label = STATUS_LABELS_EN.get(status, status) if english else status
    author = _text(work.get("author")) or AUTHOR
    title_en = _text(work.get("title_en"))
    subtitle = _text(work.get("subtitle_en")) if english and _text(work.get("subtitle_en")) else _text(work.get("subtitle"))
    description = (
        _text(work.get("description_en"))
        if english and _text(work.get("description_en"))
        else _text(work.get("description"))
    )
    cover = _asset_url(work.get("cover"), asset_prefix)
    if not cover:
        from portfolio import post_cover as article_cover

        post_cover = article_cover(post)
        if post_cover.startswith("images/"):
            post_cover = "static/" + post_cover
        cover = _asset_url(post_cover, asset_prefix)
    epub = _asset_url(work.get("epub"), asset_prefix)

    # 英文页面：有 title_en 时用它做主标题（不再重复一行 title-en）；否则保留中文标题。
    if english and title_en:
        heading_text, heading_lang, show_title_en = title_en, "en", False
    else:
        heading_text, heading_lang, show_title_en = title, "zh-CN", bool(title_en)

    def _t(zh: str, en: str) -> str:
        return en if english else zh

    def _count(n: int) -> str:
        if not english:
            return f"{n} 章"
        return f"{n} chapter" if n == 1 else f"{n} chapters"

    parts: list[str] = []
    parts.append(f'<article class="work-page" data-work="{html.escape(work_id)}">')
    parts.append('  <header class="work-hero">')
    parts.append('    <div class="work-hero-text">')
    parts.append('      <p class="eyebrow"><span></span>EDWARD’S LIBRARY</p>')
    parts.append(f'      <h1 class="work-title" lang="{heading_lang}">{html.escape(heading_text)}</h1>')
    if english and (not title_en or (description and not _text(work.get("description_en")))):
        parts.append('      <p class="source-lang" lang="en">Chinese original</p>')
    if show_title_en:
        parts.append(f'      <p class="work-title-en" lang="en">{html.escape(title_en)}</p>')
    if subtitle:
        parts.append(f'      <p class="work-subtitle">{html.escape(subtitle)}</p>')
    parts.append(
        f'      <p class="work-byline">{_t("作者：", "By ")}<strong>{html.escape(author)}</strong></p>'
    )
    if description:
        description_lang = ' lang="zh-CN"' if english and not _text(work.get("description_en")) else ""
        parts.append(f'      <p class="work-description"{description_lang}>{html.escape(description)}</p>')

    facts: list[tuple[str, str]] = []
    if kind_label:
        facts.append((_t("体裁", "Genre"), kind_label))
    if status_label:
        facts.append((_t("状态", "Status"), status_label))
    if chapters:
        facts.append((_t("章节", "Chapters"), _count(len(chapters))))
    if facts:
        parts.append('      <dl class="work-facts">')
        for label, value in facts:
            parts.append(
                f'        <div class="work-fact"><dt>{label}</dt><dd>{html.escape(value)}</dd></div>'
            )
        parts.append("      </dl>")

    parts.append('      <div class="work-actions">')
    parts.append(
        f'        <a class="button button--ink work-start" href="{html.escape(post_url)}">'
        f'{_t("开始阅读", "Start reading")} <span aria-hidden="true">→</span></a>'
    )
    if epub:
        parts.append(
            f'        <a class="button button--line work-download" href="{html.escape(epub)}" '
            f'download>{_t("下载 EPUB", "Download EPUB")}</a>'
        )
    parts.append("      </div>")
    parts.append(
        f'      <p class="work-progress" data-work-progress data-work-post="{html.escape(post_slug)}" '
        f'data-work-lang="{post_lang}" hidden>'
        f'<span class="work-progress-label" data-work-progress-label></span>'
        f'<span class="work-progress-track" aria-hidden="true">'
        f'<span class="work-progress-fill" data-work-progress-fill></span></span>'
        f'<a class="text-link" href="{html.escape(post_url)}#resume" data-work-resume>{_t("续读 →", "Resume →")}</a>'
        f"</p>"
    )
    parts.append("    </div>")
    if cover:
        parts.append(
            f'    <figure class="work-cover"><img src="{html.escape(cover)}" alt="" '
            f'loading="lazy" decoding="async"></figure>'
        )
    parts.append("  </header>")

    parts.append('  <section class="work-chapters" aria-labelledby="work-chapters-title">')
    parts.append('    <div class="work-chapters-head">')
    parts.append('      <p class="eyebrow"><span></span>CONTENTS</p>')
    parts.append(f'      <h2 class="work-chapters-title" id="work-chapters-title">{_t("章节目录", "Chapters")}</h2>')
    if chapters:
        parts.append(
            f'      <p class="work-chapters-count">'
            f'{_t(f"共 {len(chapters)} 章 · 按原文顺序", _count(len(chapters)) + " · in original order")}</p>'
        )
    parts.append("    </div>")
    if chapters:
        parts.append('    <ol class="work-chapter-list">')
        for index, chapter in enumerate(chapters, 1):
            anchor = chapter["anchor"]
            href = f"{post_url}#{_quote_segment(anchor)}"
            parts.append(
                f'      <li class="work-chapter"><a class="work-chapter-link" '
                f'href="{html.escape(href)}" data-chapter-anchor="{html.escape(anchor)}">'
                f'<span class="work-chapter-no" aria-hidden="true">{index:02d}</span>'
                f'<span class="work-chapter-title">{html.escape(chapter["title"])}</span>'
                f'<span class="work-chapter-arrow" aria-hidden="true">→</span></a></li>'
            )
        parts.append("    </ol>")
    else:
        parts.append(
            f'    <p class="work-chapters-empty">'
            f'{_t("这部作品还没有可列出的章节。", "This work has no chapters to list yet.")}</p>'
        )
    parts.append("  </section>")
    parts.append("</article>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 书房 / 阅读中心
# ---------------------------------------------------------------------------

#: 书房分类 tabs：(筛选值, 中文标签)。顺序即页面展示顺序。
LIBRARY_FILTERS = (
    ("all", "全部"),
    ("saved", "收藏"),
    ("excerpt", "摘录"),
    ("annotation", "批注"),
    ("progress", "阅读进度"),
)

#: 书房分类 tabs 的英文标签（筛选值不变，顺序与 ``LIBRARY_FILTERS`` 一致）。
LIBRARY_FILTERS_EN = (
    ("all", "All"),
    ("saved", "Saved"),
    ("excerpt", "Excerpts"),
    ("annotation", "Annotations"),
    ("progress", "Reading progress"),
)

#: 导入预览里展示的统计项：(键, 中文标签, 英文标签)。键与 library.js 的 preview 字段一致。
LIBRARY_IMPORT_STATS = (
    ("total", "文件内条目", "Entries in file"),
    ("saved", "收藏", "Saved"),
    ("notes", "摘录与批注", "Excerpts &amp; notes"),
    ("progress", "阅读进度", "Reading progress"),
    ("add", "将新增", "Will add"),
    ("skip", "将跳过", "Will skip"),
    ("conflict", "其中冲突", "Conflicts"),
)


def _catalog_markup(posts: object, root: str) -> str:
    """把可见文章压成惰性的 ``<template data-library-catalog>`` 标题索引。

    library.js 只靠 localStorage 里的 slug 就能找回标题与链接；草稿不会进入索引。
    不用 ``<script type="application/json">``，避免任何内联脚本形态。
    """

    if not posts:
        return ""
    rows: list[str] = []
    seen: set[str] = set()
    for post in posts:
        if bool(_post_field(post, "draft", False)):
            continue
        slug = _text(_post_field(post, "slug", ""))
        title = _text(_post_field(post, "title", ""))
        if not slug or not title or slug in seen:
            continue
        seen.add(slug)
        url = _post_url(slug, root)
        tags_raw = _post_field(post, "tags", [])
        tags: list[str] = []
        if isinstance(tags_raw, (list, tuple)):
            tags = [str(tag).strip() for tag in tags_raw if str(tag).strip()]
        tag_attr = f' data-tags="{html.escape("|".join(tags))}"' if tags else ""
        rows.append(
            f'<span data-slug="{html.escape(slug)}" data-title="{html.escape(title)}" '
            f'data-url="{html.escape(url)}"{tag_attr} data-kind="post"></span>'
        )
    if not rows:
        return ""
    return '<template data-library-catalog>' + "".join(rows) + "</template>"


def library_page(root: str = "", posts: list | None = None, *, lang: object = None) -> str:
    """返回书房 / 阅读中心的正文容器（``<section id="library-hub" data-library-root>``）。

    * 筛选输入框（``data-library-search``）、分类 tabs（``data-library-filter``）、
      导出按钮（``data-library-export="md|json"``）、清空按钮（``data-library-clear``）、
      列表容器（``data-library-list``）与空状态（``data-library-empty``）都由本函数
      输出，条目由 ``static/library.js`` 在浏览器里读取 localStorage 后填充；
    * V4.2 新增本地「导入恢复」入口：``data-library-import`` 按钮、隐藏的
      ``input[type=file][data-library-import-input]``、默认 ``hidden`` 的预览面板
      ``data-library-import-panel``（统计项 ``data-library-import-count``、合并方式
      ``data-library-import-mode``、确认 ``data-library-import-confirm`` 与取消
      ``data-library-import-cancel``）。文件只在浏览器本地用 FileReader 读取，
      不上传、不执行其中的内容；面板默认隐藏，全部动态文本由 library.js 用 textContent 写入；
    * ``data-library-root`` 的值是站内根前缀（``""`` 或 ``"../"`` 等），library.js
      在没有标题索引时用它拼 ``posts/<slug>.html`` 兜底链接；
    * 可选 ``posts``：传入可见文章列表后，额外输出惰性的标题索引，让收藏 / 摘录 /
      批注 / 进度条目显示真实标题。不传也能工作，只是标题退化为 slug；
    * ``lang``（V4.2，可选）：``"en"`` 输出英文标签与按钮；``"zh"`` 或省略时保持
      中文输出（省略时跟随 ``languages.en()`` 上下文，默认中文）。预览面板上的
      ``data-library-lang`` 告诉 library.js 用哪种语言显示运行时文案；
    * 输出不含 ``<script>``、内联事件或外部请求。
    """

    root = _root_value(root)
    esc_root = html.escape(root)
    english = resolve_lang(lang) == "en"

    def _t(zh: str, en: str) -> str:
        return en if english else zh

    parts: list[str] = []
    parts.append(
        f'<section id="library-hub" class="library-hub" data-library-root="{esc_root}" '
        f'aria-labelledby="library-title">'
    )
    parts.append('  <header class="library-head">')
    parts.append('    <p class="eyebrow"><span></span>THE PRIVATE LIBRARY</p>')
    parts.append(f'    <h2 class="library-title" id="library-title">{_t("阅读中心", "Reading hub")}</h2>')
    parts.append(
        f'    <p class="library-lead">'
        f'{_t("读过的、划下的、写下的，都收在这里。这些痕迹只保存在当前浏览器里，不会上传到任何地方。", "What you have read, marked and written down lives here. These traces stay in this browser and are never uploaded anywhere.")}</p>'
    )
    parts.append('    <nav class="library-switcher" aria-label="' + _t("阅读入口", "Reading destinations") + '">')
    parts.append(f'      <a href="{root}bookshelf.html"><span>{_t("长篇书架", "Long reads")}</span><small>{_t("章节、续读与 EPUB", "Chapters, progress and EPUB")} ↗</small></a>')
    parts.append(f'      <a href="{root}tracking.html"><span>{_t("市场追踪", "Market Watch")}</span><small>{_t("系列、专题与数据截止日", "Series, topics and data cut-off dates")} ↗</small></a>')
    parts.append(f'      <a href="{root}works.html"><span>{_t("作品集", "Portfolio")}</span><small>{_t("文学、音乐、摄影与研究", "Writing, music, photography and research")} ↗</small></a>')
    parts.append("    </nav>")
    parts.append("  </header>")

    parts.append('  <div class="library-toolbar">')
    parts.append('    <label class="library-search">')
    parts.append(f'      <span class="library-search-label">{_t("搜索书房", "Search the study")}</span>')
    parts.append(
        '      <input class="library-search-input" type="search" data-library-search '
        f'placeholder="{_t("搜索标题、摘录或批注…", "Search titles, excerpts or notes…")}" autocomplete="off" spellcheck="false">'
    )
    parts.append("    </label>")
    parts.append(f'    <div class="library-actions" role="group" aria-label="{_t("导出、导入与清理", "Export, import and clear")}">')
    parts.append(
        '      <button class="button button--line library-action" type="button" '
        f'data-library-export="md">{_t("导出 Markdown", "Export Markdown")}</button>'
    )
    parts.append(
        '      <button class="button button--line library-action" type="button" '
        f'data-library-export="json">{_t("导出 JSON", "Export JSON")}</button>'
    )
    parts.append(
        '      <button class="button button--line library-action library-import-open" type="button" '
        f'data-library-import>{_t("导入恢复", "Import &amp; restore")}</button>'
    )
    parts.append(
        '      <input class="library-import-input" type="file" accept=".json,application/json" '
        'data-library-import-input hidden aria-hidden="true" tabindex="-1">'
    )
    parts.append(
        '      <button class="button button--line library-action library-clear" type="button" '
        f'data-library-clear>{_t("清空本机数据", "Clear local data")}</button>'
    )
    parts.append("    </div>")
    parts.append("  </div>")

    # 导入预览面板：默认 hidden，读取文件成功后由 library.js 用 textContent 填入统计并显示。
    parts.append(
        f'  <div class="library-import" data-library-import-panel '
        f'data-library-lang="{"en" if english else "zh"}" hidden>'
    )
    parts.append('    <div class="library-import-head">')
    parts.append(f'      <p class="library-import-title">{_t("导入预览", "Import preview")}</p>')
    parts.append('      <p class="library-import-file" data-library-import-file></p>')
    parts.append("    </div>")
    parts.append(
        f'    <p class="library-import-lead" data-library-import-lead>'
        f'{_t("已读取文件，尚未写入任何数据。核对下面的预览后再点「确认导入」。", "The file has been read and nothing has been written yet. Check the preview below, then choose “Confirm import”.")}</p>'
    )
    parts.append('    <dl class="library-import-stats">')
    for key, label_zh, label_en in LIBRARY_IMPORT_STATS:
        parts.append(
            f'      <div class="library-import-stat"><dt>{_t(label_zh, label_en)}</dt>'
            f'<dd data-library-import-count="{key}">0</dd></div>'
        )
    parts.append("    </dl>")
    parts.append('    <fieldset class="library-import-modes">')
    parts.append(f'      <legend>{_t("合并方式", "Merge mode")}</legend>')
    parts.append(
        '      <label class="library-import-mode"><input type="radio" name="library-import-mode" '
        f'value="fill" data-library-import-mode checked> <span>{_t("仅补充缺失项（推荐）", "Only fill in missing items (recommended)")}</span></label>'
    )
    parts.append(
        '      <label class="library-import-mode"><input type="radio" name="library-import-mode" '
        f'value="merge" data-library-import-mode> <span>{_t("合并补充摘录与批注（不覆盖已有内容）", "Merge new excerpts and notes into existing ones (never overwrites)")}</span></label>'
    )
    parts.append("    </fieldset>")
    parts.append(
        f'    <p class="library-import-hint">'
        f'{_t("导入只写入本机书房的收藏、阅读进度、摘录与批注，以及最近阅读标记；主题、阅读偏好与评论凭证不受影响。已有数据不会被覆盖，冲突项会跳过并计数。文件只在浏览器本地读取，不上传，也不执行其中的任何内容。", "Import only writes the study’s saved posts, reading progress, excerpts, notes and the last-read marker on this device. Theme, reading preferences and comment tokens are left untouched. Existing data is never overwritten; conflicts are skipped and counted. The file is read locally in this browser — nothing is uploaded and nothing inside it is executed.")}</p>'
    )
    parts.append('    <div class="library-import-actions">')
    parts.append(
        '      <button class="button button--ink library-import-confirm" type="button" '
        f'data-library-import-confirm>{_t("确认导入", "Confirm import")}</button>'
    )
    parts.append(
        '      <button class="button button--line library-import-cancel" type="button" '
        f'data-library-import-cancel>{_t("取消", "Cancel")}</button>'
    )
    parts.append("    </div>")
    parts.append("  </div>")

    parts.append(f'  <div class="library-tabs" role="group" aria-label="{_t("按类型筛选", "Filter by type")}">')
    for value, label in (LIBRARY_FILTERS_EN if english else LIBRARY_FILTERS):
        active = value == "all"
        classes = "library-tab is-active" if active else "library-tab"
        parts.append(
            f'    <button class="{classes}" type="button" data-library-filter="{value}" '
            f'aria-pressed="{"true" if active else "false"}">{label} '
            f'<span class="library-tab-count" data-library-count="{value}">0</span></button>'
        )
    parts.append("  </div>")

    parts.append(
        '  <p class="library-status" data-library-status role="status" aria-live="polite"></p>'
    )
    parts.append('  <div class="library-list" data-library-list>')
    parts.append(
        f'    <p class="library-fallback">'
        f'{_t("书房正在整理…如果这段文字一直停留，请确认浏览器已启用 JavaScript。你的阅读数据只保存在当前浏览器。", "Organising the study… If this message stays here, please make sure JavaScript is enabled in your browser. Your reading data stays in this browser.")}</p>'
    )
    parts.append("  </div>")
    parts.append('  <div class="library-empty" data-library-empty hidden>')
    parts.append(
        f'    <p class="library-empty-title" data-library-empty-title>{_t("书房还是空的", "The study is empty")}</p>'
    )
    parts.append(
        f'    <p class="library-empty-hint" data-library-empty-hint>'
        f'{_t("去文章页收藏一篇，或在阅读时选中一段话做摘录、写一条批注，它们会出现在这里。", "Save a post from any article, or select a passage while reading to add an excerpt or a note. They will show up here.")}</p>'
    )
    parts.append(
        f'    <a class="text-link" href="{esc_root}index.html#writing">{_t("去读文章 →", "Read the posts →")}</a>'
    )
    parts.append("  </div>")
    parts.append(
        f'  <p class="library-privacy">'
        f'{_t("书房只读取当前浏览器的 localStorage，不发起网络请求，也不会上传任何内容。换一台设备或清除浏览器数据后，这些痕迹不会跟着走。", "The study only reads this browser’s localStorage. It makes no network requests and never uploads anything. These traces will not follow you to another device, and clearing browser data removes them.")}</p>'
    )

    catalog = _catalog_markup(posts, root)
    if catalog:
        parts.append("  " + catalog)
    parts.append("</section>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 摄影元数据与音乐关联（可选集成）
# ---------------------------------------------------------------------------


def album_meta_markup(meta: dict, *, lang: object = None) -> str:
    """把摄影元数据按白名单渲染成 ``<dl class="album-meta">``。

    只输出 ``shot_date`` / ``camera`` / ``lens`` / ``film`` / ``caption`` 五个字段；
    ``gps``、``location``、经纬度、海拔、城市等位置信息无论是否存在都不会出现在
    返回值里（连字段名都不会出现）。没有可展示字段或 ``meta`` 不是 dict 时返回空串。

    ``lang``（V4.2，可选）：``"en"`` 时字段标签输出 Shot / Camera / Lens / Film / Caption；
    ``"zh"`` 或省略时保持中文标签（省略时跟随 ``languages.en()`` 上下文，默认中文）。
    白名单与转义规则两种语言完全相同，位置字段在任何语言下都不会输出。
    """

    if not isinstance(meta, dict):
        return ""
    fields = ALBUM_FIELDS_EN if resolve_lang(lang) == "en" else ALBUM_FIELDS
    rows: list[str] = []
    for key, label in fields:
        value = _text(meta.get(key))
        if not value:
            continue
        rows.append(
            f'<div class="album-meta-row"><dt>{label}</dt><dd>{html.escape(value)}</dd></div>'
        )
    if not rows:
        return ""
    return f'<dl class="album-meta">{"".join(rows)}</dl>'


def music_links_markup(meta: dict, *, lang: object = None) -> str:
    """渲染乐谱 / 录音 / 手记的关联链接（``<ul class="music-links">``）。

    只读取 ``score`` / ``audio`` / ``notes`` 三个字段，且只接受站内相对路径：
    绝对地址、协议相对地址、``javascript:`` 等协议以及含 ``..`` 的路径都会被跳过。
    没有可用字段或 ``meta`` 不是 dict 时返回空串。

    ``lang``（V4.2，可选）：``"en"`` 时链接文字输出 Score / Recording / Notes，
    列表的 ``aria-label`` 也切英文；``"zh"`` 或省略时保持中文（省略时跟随
    ``languages.en()`` 上下文，默认中文）。链接校验与编码规则不变。
    """

    if not isinstance(meta, dict):
        return ""
    english = resolve_lang(lang) == "en"
    fields = MUSIC_FIELDS_EN if english else MUSIC_FIELDS
    items: list[str] = []
    for key, label in fields:
        href = _relative_link(meta.get(key))
        if not href:
            continue
        items.append(
            f'<li class="music-link-item"><a class="music-link" href="{html.escape(href)}" '
            f'data-music-kind="{key}">{label}</a></li>'
        )
    if not items:
        return ""
    label = "Related score and recording" if english else "关联乐谱与录音"
    return f'<ul class="music-links" aria-label="{label}">{"".join(items)}</ul>'
