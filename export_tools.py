"""导出工具：Markdown 还原、独立可打印 HTML、单篇文章 EPUB3。

只依赖标准库；Markdown → HTML 复用 ``build.markdown_to_html``（按需惰性导入，
避免与 build.py 循环导入）。所有函数只返回字符串/字节，不写任何文件、不联网。

``post`` 既可以是 ``build.Post``，也可以是任意带同名属性的对象（duck typing），
甚至 dict；缺失的字段按空值处理。
"""

from __future__ import annotations

import html
import io
import json
import posixpath
import re
import uuid
import zipfile
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree

__all__ = ["markdown_export", "print_html", "article_epub"]

EN_MARKER = "<!-- edward:en -->"
DEFAULT_AUTHOR = "Edward"

# EPUB 只打包这几种浏览器/阅读器都稳定支持的位图；WebP/AVIF/SVG 等跳过并留占位文字。
IMAGE_MEDIA_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
}

MONTHS_EN = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

VOID_ELEMENTS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}
# HTMLParser 会把属性名转小写；内联 SVG（图表）里这些驼峰属性需要还原，否则 XHTML 里失效。
XHTML_ATTR_CASE = {
    "viewbox": "viewBox",
    "preserveaspectratio": "preserveAspectRatio",
    "gradientunits": "gradientUnits",
    "gradienttransform": "gradientTransform",
    "patternunits": "patternUnits",
    "patterncontentunits": "patternContentUnits",
    "clippathunits": "clipPathUnits",
    "spreadmethod": "spreadMethod",
    "markerwidth": "markerWidth",
    "markerheight": "markerHeight",
    "refx": "refX",
    "refy": "refY",
    "textlength": "textLength",
    "lengthadjust": "lengthAdjust",
    "startoffset": "startOffset",
    "baseprofile": "baseProfile",
    "attributename": "attributeName",
    "repeatcount": "repeatCount",
    "keytimes": "keyTimes",
    "keysplines": "keySplines",
    "calcmode": "calcMode",
}

HEADING_NAV_RE = re.compile(r'<h([23])\b[^>]*\bid="([^"]+)"[^>]*>(.*?)</h\1>', re.DOTALL | re.IGNORECASE)


# ---------------------------------------------------------------------------
# 读取 post 字段（兼容 build.Post / duck typing / dict）
# ---------------------------------------------------------------------------


def _attr(post: object, name: str, default: object = "") -> object:
    if isinstance(post, dict):
        value = post.get(name, default)
    else:
        value = getattr(post, name, default)
    return default if value is None else value


def _text_attr(post: object, name: str) -> str:
    value = _attr(post, name, "")
    if value is None:
        return ""
    return str(value).strip()


def _raw_text(value: object) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "是"}
    if isinstance(value, (int, float)):
        return bool(value)
    return False


def _short(value: object, limit: int = 80) -> str:
    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)] + "…"


def _escape(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _published_date(post: object) -> date | None:
    """从 published / date / date_iso 里取发布日期；取不到返回 None。"""

    for name in ("published", "date", "date_iso"):
        value = _attr(post, name, None)
        if value is None or value == "":
            continue
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            try:
                return date.fromisoformat(value.strip()[:10])
            except ValueError:
                continue
    return None


def _published_iso(post: object) -> str:
    day = _published_date(post)
    return day.isoformat() if day else ""


def _pretty_date(day: date, english: bool) -> str:
    if english:
        return f"{MONTHS_EN[day.month - 1]} {day.day}, {day.year}"
    return f"{day.year} 年 {day.month} 月 {day.day} 日"


def _iso_text(value: object) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    return text


def _series_order(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        number = int(value) if value.is_integer() else 0
    else:
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            return 0
    return number if 1 <= number <= 9999 else 0


def _pick(post: object, lang: str | None = None) -> dict:
    """按语言挑出标题/摘要/正文，并给出内容实际语言（zh-CN / en）。

    ``lang=None``：有中文正文用中文，否则用英文；
    ``lang="en"``：优先英文，英文正文为空时退回中文；
    ``lang="zh"``：优先中文，中文正文为空时退回英文。
    """

    title = _text_attr(post, "title")
    title_en = _text_attr(post, "title_en")
    summary = _text_attr(post, "summary")
    summary_en = _text_attr(post, "summary_en")
    zh = _raw_text(_attr(post, "content", ""))
    en = _raw_text(_attr(post, "content_en", ""))

    if lang == "en":
        content = en or zh
        chosen_title = title_en or title
        chosen_summary = summary_en or summary
        english = bool(en)
    elif lang == "zh":
        content = zh or en
        chosen_title = title or title_en
        chosen_summary = summary or summary_en
        english = not zh and bool(en)
    elif zh:
        content = zh
        chosen_title = title or title_en
        chosen_summary = summary or summary_en
        english = False
    elif en:
        content = en
        chosen_title = title_en or title
        chosen_summary = summary_en or summary
        english = True
    else:
        content = ""
        chosen_title = title or title_en
        chosen_summary = summary or summary_en
        english = False

    return {
        "title": chosen_title,
        "summary": chosen_summary,
        "content": content,
        "language": "en" if english else "zh-CN",
        "english": english,
    }


def _summary_for(picked: dict) -> str:
    summary = picked["summary"]
    if summary:
        return summary
    content = picked["content"]
    if not content:
        return ""
    try:
        import build

        return str(build.make_summary(content) or "").strip()
    except Exception:  # noqa: BLE001 - 缺少 build 时省略摘要
        return ""


def _default_author() -> str:
    try:
        import build

        author = getattr(build, "AUTHOR", "")
        if isinstance(author, str) and author.strip():
            return author.strip()
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_AUTHOR


# ---------------------------------------------------------------------------
# 导出 1：Markdown（front matter + 正文，含英文分隔标记）
# ---------------------------------------------------------------------------


def _quote(value: object) -> str:
    """front matter 里的字符串统一用 JSON 双引号写法：parse_front_matter 能原样读回。"""

    return json.dumps("" if value is None else str(value), ensure_ascii=False)


def _tags(post: object) -> list[str]:
    value = _attr(post, "tags", [])
    if isinstance(value, str):
        parts = re.split(r"[,，]", value)
    elif isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        parts = []
    return [str(part).strip() for part in parts if str(part).strip()]


def _source_lines(post: object) -> list[str]:
    """把 sources（dict 或原始字符串）还原成「机构 | 链接 | 截止日 | 说明」文本行。"""

    value = _attr(post, "sources", [])
    if isinstance(value, str):
        items: list[object] = [line for line in value.splitlines() if line.strip()]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        items = []
    lines: list[str] = []
    for item in items:
        if isinstance(item, dict):
            parts = [str(item.get(key) or "").strip() for key in ("org", "url", "as_of", "note")]
            while parts and not parts[-1]:
                parts.pop()
            line = " | ".join(parts).strip()
        else:
            line = str(item).strip()
        if line:
            lines.append(line)
    return lines


def _revision_lines(post: object) -> list[str]:
    """把 post.revisions 规整成「日期 | 摘要 | public/private」文本行；没有则返回空列表。"""

    value = _attr(post, "revisions", None)
    if not value:
        return []
    try:
        import revisions

        entries = revisions.parse_revisions(value)
        return [
            f"{entry['date']} | {entry['summary']} | {'public' if entry['public'] else 'private'}"
            for entry in entries
        ]
    except Exception:  # noqa: BLE001 - revisions 不可用时退回原始行
        if isinstance(value, str):
            return [line.strip() for line in value.splitlines() if line.strip()]
        if isinstance(value, (list, tuple)):
            return [str(item).strip() for item in value if str(item).strip()]
        return []


def markdown_export(post: object) -> str:
    """还原成可直接另存为 ``.md`` 的完整文章：front matter + 正文（含英文分隔标记）。

    字段顺序：title / title_en / summary_en / date / section / pinned / tags /
    summary / cover / draft，随后是可选的 as_of / series / series_order /
    sources / revisions。空的可选字段省略；``section`` 为空时写 ``none``，
    避免旧 slug 被 build 的 ORIGINAL_SECTIONS 兜底改回别的栏目。
    输出可被 ``build.parse_front_matter`` / ``build.read_post`` 原样读回。
    """

    title = _text_attr(post, "title")
    title_en = _text_attr(post, "title_en")
    summary = _text_attr(post, "summary")
    summary_en = _text_attr(post, "summary_en")
    section = _text_attr(post, "section")

    front: list[str] = [f"title: {_quote(title)}"]
    if title_en:
        front.append(f"title_en: {_quote(title_en)}")
    if summary_en:
        front.append(f"summary_en: {_quote(summary_en)}")
    iso = _published_iso(post)
    if iso:
        front.append(f"date: {iso}")
    front.append(f"section: {section or 'none'}")
    front.append(f"pinned: {'true' if _truthy(_attr(post, 'pinned', False)) else 'false'}")
    front.append("tags: [" + ", ".join(_quote(tag) for tag in _tags(post)) + "]")
    front.append(f"summary: {_quote(summary)}")
    front.append(f"cover: {_quote(_text_attr(post, 'cover'))}")
    front.append(f"draft: {'true' if _truthy(_attr(post, 'draft', False)) else 'false'}")

    as_of = _iso_text(_attr(post, "as_of", ""))
    if as_of:
        front.append(f"as_of: {as_of}")
    series = _text_attr(post, "series")
    if series:
        front.append(f"series: {_quote(series)}")
        order = _series_order(_attr(post, "series_order", 0))
        if order:
            front.append(f"series_order: {order}")
    sources = _source_lines(post)
    if sources:
        front.append("sources:")
        front.extend(f"  - {_quote(line)}" for line in sources)
    revisions = _revision_lines(post)
    if revisions:
        front.append("revisions:")
        front.extend(f"  - {_quote(line)}" for line in revisions)

    content = _raw_text(_attr(post, "content", ""))
    content_en = _raw_text(_attr(post, "content_en", ""))
    body: list[str] = []
    if content:
        body.append(content)
    if content_en:
        if body:
            body.append("")
        body.append(EN_MARKER)
        body.append("")
        body.append(content_en)

    text = "\n".join(["---", *front, "---"])
    if body:
        text += "\n\n" + "\n".join(body)
    return text.rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# Markdown → HTML（惰性复用 build；失败时退回纯文本源码，保证导出不崩）
# ---------------------------------------------------------------------------


def _render_body(content: str, root: str) -> str:
    content = (content or "").strip()
    if not content:
        return ""
    try:
        import build

        body, _ = build.markdown_to_html(content, root)
        if isinstance(body, str):
            return body
    except Exception:  # noqa: BLE001 - 导出不应因为渲染失败而中断
        pass
    return '<pre class="markdown-source">' + html.escape(content) + "</pre>"


# ---------------------------------------------------------------------------
# 来源清单（print_html 与 EPUB 共用）
# ---------------------------------------------------------------------------


def _source_entries(post: object) -> list[tuple[str, str, str, str]]:
    value = _attr(post, "sources", [])
    if isinstance(value, str):
        items: list[object] = [line for line in value.splitlines() if line.strip()]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        items = []
    entries: list[tuple[str, str, str, str]] = []
    for item in items:
        if isinstance(item, dict):
            parts = [str(item.get(key) or "").strip() for key in ("org", "url", "as_of", "note")]
            org, url, when, note = parts
        else:
            text = str(item).strip()
            if not text:
                continue
            if "|" in text:
                pieces = [part.strip() for part in text.split("|", 3)]
                pieces += [""] * (4 - len(pieces))
                org, url, when, note = pieces
            elif re.match(r"^https?://", text, re.IGNORECASE):
                org, url, when, note = "", text, "", ""
            else:
                org, url, when, note = text, "", "", ""
        if not any((org, url, when, note)):
            continue
        entries.append((org, url, when, note))
    return entries


def _source_markup(post: object, language: str, class_name: str = "sources") -> str:
    entries = _source_entries(post)
    if not entries:
        return ""
    english = language == "en"
    heading = "Sources" if english else "来源"
    as_of_label = "as of" if english else "数据截至"
    rows: list[str] = []
    for org, url, when, note in entries:
        bits: list[str] = []
        if org:
            bits.append(_escape(org))
        if url:
            if re.match(r"^https?://", url, re.IGNORECASE):
                safe = _escape(url)
                bits.append(f'<a href="{safe}" rel="noopener noreferrer">{safe}</a>')
            else:
                # 非 http(s) 链接一律按纯文本输出，避免 javascript: 之类混进导出件。
                bits.append(_escape(url))
        tail: list[str] = []
        if when:
            tail.append(f"{as_of_label} {_escape(when)}")
        if note:
            tail.append(_escape(note))
        if tail:
            if english:
                bits.append("(" + "; ".join(tail) + ")")
            else:
                bits.append("（" + "；".join(tail) + "）")
        rows.append("<li>" + " ".join(bits) + "</li>")
    return (
        f'<section class="{class_name}">\n'
        f"<h2>{heading}</h2>\n"
        "<ol>\n" + "\n".join(rows) + "\n</ol>\n"
        "</section>"
    )


# ---------------------------------------------------------------------------
# 导出 2：独立可打印 HTML
# ---------------------------------------------------------------------------

PRINT_CSS = """\
@page { margin: 18mm 16mm; }
* { box-sizing: border-box; }
html { color-scheme: light; }
body {
  margin: 0 auto; padding: 2.4rem 1.4rem 3rem; max-width: 46rem;
  color: #1c1c1a; background: #fff;
  font-family: "Noto Serif SC", "Source Han Serif SC", "Songti SC", "SimSun", Georgia, "Times New Roman", serif;
  font-size: 11.5pt; line-height: 1.85; -webkit-print-color-adjust: exact; print-color-adjust: exact;
}
.print-header { margin-bottom: 1.8rem; padding-bottom: 1rem; border-bottom: 1px solid #ddd8cc; }
.print-title { margin: 0 0 .6rem; font-size: 1.9rem; line-height: 1.3; letter-spacing: .01em; }
.print-meta { margin: 0 0 .7rem; color: #6b675e; font-size: .92rem; }
.print-summary { margin: 0; color: #45423b; font-size: 1rem; }
.print-body h2 { margin: 1.8rem 0 .6rem; font-size: 1.35rem; line-height: 1.4; }
.print-body h3 { margin: 1.4rem 0 .5rem; font-size: 1.15rem; }
.print-body p { margin: .7rem 0; text-align: justify; }
.print-body img, .print-body svg, .print-body video { max-width: 100%; height: auto; }
.print-body figure { margin: 1.1rem 0; }
.print-body figcaption { margin-top: .4rem; color: #6b675e; font-size: .88rem; text-align: center; }
.print-body blockquote { margin: 1rem 0; padding: .1rem 0 .1rem 1rem; border-left: 3px solid #c9c3b4; color: #45423b; }
.print-body pre {
  margin: 1rem 0; padding: .75rem .9rem; overflow-x: auto; white-space: pre-wrap; word-break: break-word;
  background: #f6f5f0; border: 1px solid #e6e2d8; border-radius: 4px;
  font-family: "SFMono-Regular", Consolas, "Liberation Mono", "Courier New", monospace; font-size: .88rem; line-height: 1.65;
}
.print-body code { font-family: "SFMono-Regular", Consolas, "Liberation Mono", "Courier New", monospace; font-size: .92em; }
.print-body pre code { font-size: inherit; }
.print-body table { width: 100%; margin: 1rem 0; border-collapse: collapse; font-size: .95rem; }
.print-body th, .print-body td { padding: .35rem .55rem; border: 1px solid #cfc9bb; text-align: left; vertical-align: top; }
.print-body th { background: #f6f5f0; }
.print-body hr { margin: 1.6rem 0; border: 0; border-top: 1px solid #ddd8cc; }
.print-body a { color: #1c1c1a; text-decoration: underline; text-underline-offset: 2px; }
/* 公式保留 TeX 源码块，打印时也能看清原始写法 */
.print-body .formula {
  font-family: "Cambria Math", "Latin Modern Math", "STIX Two Math", "Consolas", "Courier New", monospace;
  font-size: .95em; white-space: pre-wrap; word-break: break-word; background: #f6f5f0;
  padding: .08em .3em; border-radius: 3px;
}
.print-body .formula-block {
  display: block; margin: .9rem 0; padding: .65rem .85rem; overflow-x: auto;
  border-left: 3px solid #c9c3b4; text-align: left; white-space: pre-wrap;
}
.print-body .chart-figure svg { display: block; margin: 0 auto; }
.print-body .math-note { padding-left: .7rem; border-left: 3px solid #c9c3b4; }
.print-sources { margin-top: 2.6rem; padding-top: 1rem; border-top: 1px solid #ddd8cc; font-size: .9rem; color: #45423b; }
.print-sources h2 { margin: 0 0 .5rem; font-size: 1.05rem; }
.print-sources ol { margin: 0; padding-left: 1.4rem; }
.print-sources li { margin: .3rem 0; word-break: break-word; }
.print-sources a { color: #45423b; }
@media print {
  body { max-width: none; padding: 0; font-size: 11pt; }
  a { color: inherit; }
  .print-body a[href^="http"]::after { content: " (" attr(href) ")"; font-size: .82em; word-break: break-all; }
  .print-body h2, .print-body h3, .print-sources h2 { break-after: avoid; page-break-after: avoid; }
  .print-body pre, .print-body blockquote, .print-body figure, .print-body table, .print-body img, .print-body svg { break-inside: avoid; page-break-inside: avoid; }
  .print-body .formula-block, .print-body .chart-figure { break-inside: avoid; page-break-inside: avoid; }
}
"""


def print_html(post: object, *, root: str = "", title: str | None = None, lang: str | None = None) -> str:
    """生成独立可打印 HTML（内联精简 print CSS），可直接在浏览器里打印/另存。

    含标题、日期、摘要、正文与来源；正文图片按 ``root`` 前缀解析
    （``root=""`` → ``static/images/…``，``root="../"`` → ``../static/images/…``）；
    公式沿用 build 的 ``<span class="formula">``，由内联 CSS 以等宽源码块呈现。
    标题、摘要、来源都做 HTML 转义；来源链接只接受 http(s)，其余按纯文本输出。
    ``title`` 传入非空字符串时覆盖文章标题；``lang`` 可选 ``"zh"``/``"en"``，默认自动。
    """

    root = "" if root is None else str(root)
    picked = _pick(post, lang)
    english = picked["english"]
    language = picked["language"]

    override = str(title).strip() if title is not None else ""
    display_title = override or picked["title"] or _text_attr(post, "slug") or ("Untitled" if english else "未命名文章")
    day = _published_date(post)
    iso = day.isoformat() if day else ""
    summary = _summary_for(picked)
    body_html = _render_body(picked["content"], root)

    parts: list[str] = [
        "<!doctype html>",
        f'<html lang="{_escape(language)}">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{_escape(display_title)}</title>",
        "<style>",
        PRINT_CSS.rstrip("\n"),
        "</style>",
        "</head>",
        "<body>",
        '<article class="print-article">',
        '<header class="print-header">',
        f'<h1 class="print-title">{_escape(display_title)}</h1>',
    ]
    if iso and day is not None:
        parts.append(
            f'<p class="print-meta"><time datetime="{iso}">{_escape(_pretty_date(day, english))}</time></p>'
        )
    if summary:
        parts.append(f'<p class="print-summary">{_escape(summary)}</p>')
    parts.append("</header>")
    if body_html:
        parts.append('<div class="print-body">')
        parts.append(body_html)
        parts.append("</div>")
    sources = _source_markup(post, language, "print-sources")
    if sources:
        parts.append(sources)
    parts.extend(["</article>", "</body>", "</html>"])
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# 导出 3：单篇文章 EPUB3
# ---------------------------------------------------------------------------

EPUB_CSS = """\
html, body { margin: 0; padding: 0; }
body {
  font-family: "Noto Serif SC", "Source Han Serif SC", "Songti SC", "SimSun", Georgia, "Times New Roman", serif;
  line-height: 1.8; padding: 0 .4em; color: #1c1c1a;
}
h1 { font-size: 1.75em; line-height: 1.3; margin: .6em 0 .35em; }
h2 { font-size: 1.32em; line-height: 1.4; margin: 1.5em 0 .55em; }
h3 { font-size: 1.12em; line-height: 1.4; margin: 1.25em 0 .45em; }
p { margin: .6em 0; text-align: justify; }
img { max-width: 100%; height: auto; }
svg { max-width: 100%; height: auto; }
figure { margin: 1em 0; }
figcaption { font-size: .88em; color: #555; text-align: center; margin-top: .3em; }
blockquote { margin: .9em 0; padding-left: .8em; border-left: 3px solid #bbb; color: #444; }
pre {
  white-space: pre-wrap; word-wrap: break-word; margin: .9em 0; padding: .6em .75em;
  background: #f4f3ee; border: 1px solid #e2ded3; border-radius: 3px; font-size: .88em; line-height: 1.6;
  font-family: "SFMono-Regular", Consolas, "Liberation Mono", "Courier New", monospace;
}
code { font-family: "SFMono-Regular", Consolas, "Liberation Mono", "Courier New", monospace; font-size: .94em; }
pre code { font-size: inherit; }
table { width: 100%; border-collapse: collapse; margin: .9em 0; font-size: .94em; }
th, td { border: 1px solid #bbb; padding: .25em .45em; text-align: left; vertical-align: top; }
th { background: #f4f3ee; }
hr { border: 0; border-top: 1px solid #ccc; margin: 1.4em 0; }
a { color: inherit; }
.title-page { margin: 0 0 1.6em; padding-bottom: .9em; border-bottom: 1px solid #ccc; }
.book-title { margin: .4em 0 .3em; }
.book-date { margin: .2em 0; color: #666; font-size: .9em; }
.book-summary { margin: .5em 0 0; color: #444; }
.formula {
  font-family: "Cambria Math", "Latin Modern Math", "STIX Two Math", "Consolas", "Courier New", monospace;
  white-space: pre-wrap; word-wrap: break-word; font-size: .95em;
}
.formula-block {
  display: block; margin: .9em 0; padding: .6em .75em; background: #f4f3ee;
  border-left: 3px solid #c5bfae; text-align: left; white-space: pre-wrap; word-wrap: break-word;
}
.image-placeholder {
  display: block; margin: .9em 0; padding: .55em .7em; border: 1px dashed #999;
  color: #555; font-size: .9em; line-height: 1.6; word-wrap: break-word;
}
.sources { margin-top: 2em; padding-top: .8em; border-top: 1px solid #ccc; font-size: .9em; color: #444; }
.sources h2 { margin: 0 0 .4em; font-size: 1.05em; }
.sources ol { margin: 0; padding-left: 1.3em; }
.sources li { margin: .25em 0; word-wrap: break-word; }
.chart-figure svg { display: block; margin: 0 auto; }
"""

CONTAINER_XML = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
    "<rootfiles>\n"
    '<rootfile full-path="OEBPS/package.opf" media-type="application/oebps-package+xml"/>\n'
    "</rootfiles>\n"
    "</container>\n"
)


class _XhtmlWriter(HTMLParser):
    """把 HTML 片段重新序列化成良构 XHTML：补齐空元素、闭合未闭合标签、转义文本。

    HTMLParser 会把标签与属性名转小写，内联 SVG 的驼峰属性（viewBox 等）在
    ``XHTML_ATTR_CASE`` 里还原。``<picture>``/``<source>`` 会被丢弃，只保留
    ``<img>`` 交给 ``image_handler`` 决定打包还是替换成占位文字。
    """

    def __init__(self, image_handler=None) -> None:
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []
        self._stack: list[str] = []
        self._image_handler = image_handler

    def _open_tag(self, tag: str, attrs: list) -> str:
        pieces = [f"<{tag}"]
        for name, value in attrs:
            attr = (name or "").lower()
            attr = XHTML_ATTR_CASE.get(attr, attr)
            if not attr:
                continue
            pieces.append(f' {attr}="{_escape("" if value is None else value)}"')
        pieces.append(" />" if tag in VOID_ELEMENTS else ">")
        return "".join(pieces)

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        if tag in ("picture", "source"):
            return
        if tag == "img" and self._image_handler is not None:
            mapping: dict[str, str] = {}
            for name, value in attrs:
                mapping[(name or "").lower()] = "" if value is None else value
            self._out.append(self._image_handler(mapping))
            return
        self._out.append(self._open_tag(tag, attrs))
        if tag not in VOID_ELEMENTS:
            self._stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        tag = (tag or "").lower()
        if tag not in VOID_ELEMENTS and tag not in ("picture", "source", "img"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        if tag in ("picture", "source") or tag in VOID_ELEMENTS:
            return
        if tag not in self._stack:
            return
        while self._stack:
            top = self._stack.pop()
            self._out.append(f"</{top}>")
            if top == tag:
                break

    def handle_data(self, data):
        if data:
            self._out.append(html.escape(data, quote=False))

    def handle_comment(self, data):
        text = (data or "").replace("--", "- -")
        if text.endswith("-"):
            text += " "
        self._out.append(f"<!--{text}-->")

    def handle_decl(self, decl):
        return

    def handle_pi(self, data):
        return

    def unknown_decl(self, data):
        return

    def xhtml(self) -> str:
        return "".join(self._out)

    def close(self):
        super().close()
        while self._stack:
            self._out.append(f"</{self._stack.pop()}>")


class _EpubImages:
    """决定正文图片是打进 EPUB（JPEG/PNG/GIF）还是替换成占位文字。"""

    def __init__(self, base: Path | None, root: str, english: bool) -> None:
        self.base = base
        self.root = root or ""
        self.english = english
        self.files: dict[str, bytes] = {}
        self.media: dict[str, str] = {}
        self.order: list[str] = []
        self._names: dict[str, int] = {}
        self._by_source: dict[str, str] = {}

    # -- 路径 -------------------------------------------------------------

    def _locate(self, src: str) -> Path | None:
        if self.base is None:
            return None
        clean = unquote(src.split("#")[0].split("?")[0].strip()).replace("\\", "/")
        if self.root and clean.startswith(self.root):
            clean = clean[len(self.root):]
        clean = clean.lstrip("/")
        while clean.startswith("./"):
            clean = clean[2:]
        if not clean:
            return None
        if clean.startswith("static/"):
            rels = [clean]
        elif clean.startswith(("images/", "media/")):
            rels = ["static/" + clean]
        else:
            rels = ["static/images/" + clean, "static/" + clean]
        for rel in rels:
            normalized = posixpath.normpath(rel)
            if normalized in (".", "") or normalized.startswith(".."):
                continue
            for root_dir in (self.base, self.base / "dist"):
                candidate = root_dir / normalized
                try:
                    if candidate.is_file():
                        return candidate
                except OSError:
                    continue
        return None

    def _unique_name(self, basename: str) -> str:
        name = re.sub(r"[^\w.\-]+", "-", basename, flags=re.UNICODE).strip("-.") or "image"
        if "." not in name:
            name += ".img"
        count = self._names.get(name, 0)
        self._names[name] = count + 1
        if count == 0:
            return name
        stem, _, ext = name.rpartition(".")
        return f"{stem}-{count + 1}.{ext}"

    def _placeholder(self, alt: str, reason: str) -> str:
        label = _short(alt or ("image" if self.english else "图片"), 80)
        if self.english:
            text = f"[Image omitted: {label} ({reason})]"
        else:
            text = f"［图片未收录：{label}（{reason}）］"
        return f'<span class="image-placeholder">{_escape(text)}</span>'

    # -- 处理单个 <img> ----------------------------------------------------

    def handle(self, attrs: dict) -> str:
        src = str(attrs.get("src") or "").strip()
        alt = str(attrs.get("alt") or "").strip()
        title = str(attrs.get("title") or "").strip()
        if not src:
            return self._placeholder(alt, "empty source" if self.english else "图片地址为空")
        low = src.lower()
        if low.startswith(("http://", "https://", "//", "data:")):
            prefix = "remote image: " if self.english else "远程图片："
            return self._placeholder(alt, prefix + _short(src, 80))
        path = self._locate(src)
        if path is None:
            prefix = "file missing: " if self.english else "本地文件缺失："
            return self._placeholder(alt, prefix + _short(src, 80))
        suffix = path.suffix.lower()
        if suffix not in IMAGE_MEDIA_TYPES:
            kind = suffix.lstrip(".").upper() or "?"
            if self.english:
                return self._placeholder(alt, f"unsupported format ({kind}): " + _short(src, 80))
            return self._placeholder(alt, f"格式未收录（{kind}）：" + _short(src, 80))
        # 同一个源文件被多次引用（例如正文与原始 HTML 各写一次）时复用同一份打包结果。
        source_key = str(path)
        zip_path = self._by_source.get(source_key, "")
        if not zip_path:
            name = self._unique_name(path.name)
            zip_path = f"images/{name}"
            self._by_source[source_key] = zip_path
        if zip_path not in self.files:
            try:
                raw = path.read_bytes()
            except OSError:
                return self._placeholder(alt, "unreadable image" if self.english else "图片无法读取")
            if not raw:
                return self._placeholder(alt, "empty image file" if self.english else "图片文件为空")
            self.files[zip_path] = raw
            self.media[zip_path] = IMAGE_MEDIA_TYPES[suffix]
            self.order.append(zip_path)
        out = f'<img src="{_escape(zip_path)}" alt="{_escape(alt)}"'
        if title:
            out += f' title="{_escape(title)}"'
        return out + " />"


def _resolve_base(post: object, base: Path | None) -> Path | None:
    """确定站点根目录：显式 base 优先；否则尝试从 post.source（…/posts/x.md）推断。"""

    if base is not None:
        try:
            return Path(base)
        except (TypeError, ValueError):
            return None
    source = _attr(post, "source", None)
    if isinstance(source, (str, Path)):
        try:
            path = Path(source)
            if path.parent.name == "posts":
                return path.parent.parent
        except (OSError, ValueError):
            return None
    return None


def _xhtml_page(language: str, title: str, body: str) -> str:
    lang_attr = _escape(language)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang_attr}" lang="{lang_attr}">\n'
        "<head>\n"
        '<meta charset="utf-8" />\n'
        f"<title>{_escape(title)}</title>\n"
        '<link rel="stylesheet" type="text/css" href="style.css" />\n'
        "</head>\n"
        "<body>\n"
        f"{body}\n"
        "</body>\n"
        "</html>\n"
    )


def _nav_entries(body_xhtml: str) -> list[tuple[int, str, str]]:
    entries: list[tuple[int, str, str]] = []
    for match in HEADING_NAV_RE.finditer(body_xhtml):
        level = int(match.group(1))
        anchor = html.unescape(match.group(2))
        text = re.sub(r"<[^>]+>", "", match.group(3))
        text = " ".join(html.unescape(text).split())
        if anchor and text:
            entries.append((level, anchor, text))
    return entries


def _package_opf(
    post: object,
    *,
    display_title: str,
    language: str,
    summary: str,
    iso: str,
    images: _EpubImages,
) -> str:
    slug = _text_attr(post, "slug")
    # 稳定标识：同一篇文章（slug 相同）重复导出得到相同 urn:uuid，阅读器可据此更新而不是新增一本。
    identifier = "urn:uuid:" + str(uuid.uuid5(uuid.NAMESPACE_URL, f"edward-notes:{slug or display_title}"))
    author = _text_attr(post, "author") or _default_author()
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    metadata = [
        f'<dc:identifier id="pub-id">{_escape(identifier)}</dc:identifier>',
        f"<dc:title>{_escape(display_title)}</dc:title>",
        f"<dc:creator>{_escape(author)}</dc:creator>",
        f"<dc:language>{_escape(language)}</dc:language>",
    ]
    if iso:
        metadata.append(f"<dc:date>{iso}</dc:date>")
    if summary:
        metadata.append(f"<dc:description>{_escape(summary)}</dc:description>")
    metadata.append(f'<meta property="dcterms:modified">{modified}</meta>')

    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="content" href="content.xhtml" media-type="application/xhtml+xml"/>',
        '<item id="style" href="style.css" media-type="text/css"/>',
    ]
    for index, zip_path in enumerate(images.order, start=1):
        manifest.append(
            f'<item id="img-{index}" href="{_escape(zip_path)}" media-type="{images.media[zip_path]}"/>'
        )

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id" xml:lang="{_escape(language)}">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        + "\n".join(metadata)
        + "\n</metadata>\n"
        "<manifest>\n" + "\n".join(manifest) + "\n</manifest>\n"
        '<spine>\n<itemref idref="content"/>\n</spine>\n'
        "</package>\n"
    )


def article_epub(post: object, *, base: Path | None = None, root: str = "", lang: str | None = None) -> bytes:
    """生成单篇文章 EPUB3 的 zip 字节串（不落盘）。

    结构：``mimetype``（第一个条目、不压缩）→ ``META-INF/container.xml`` →
    ``OEBPS/package.opf``（EPUB3，dc:title/creator/language/identifier 等）→
    ``OEBPS/nav.xhtml``（含 h2/h3 目录）→ ``OEBPS/content.xhtml`` → ``OEBPS/style.css``
    → 本地 JPEG/PNG/GIF 图片（``OEBPS/images/…``）。

    * 本地图片按 ``base/static/`` 或 ``base/dist/static/`` 查找；``base`` 缺省时若
      ``post.source`` 位于 ``posts/`` 下则用其上一级作为站点根；
    * 远程图片、WebP/AVIF/SVG 等非 JPEG/PNG/GIF 图片不打包，正文保留占位文字；
    * 公式沿用 build 的 ``<span class="formula">``，TeX 源码文本原样保留；
    * 正文里的原始 HTML 会重排成良构 XHTML（补全空元素、闭合标签）；极端情况下
      无法通过 XML 校验时退回纯文本源码，保证 EPUB 结构始终合法；
    * ``root`` 只影响从渲染结果反推本地图片路径时的前缀，EPUB 内部路径一律重写为
      相对 ``content.xhtml`` 的 ``images/…``；
    * ``lang`` 可选 ``"zh"``/``"en"``，默认自动（有中文正文用中文，否则英文）。
    """

    root = "" if root is None else str(root)
    picked = _pick(post, lang)
    language = picked["language"]
    english = picked["english"]
    display_title = picked["title"] or _text_attr(post, "slug") or ("Untitled" if english else "未命名文章")
    day = _published_date(post)
    iso = day.isoformat() if day else ""
    pretty = _pretty_date(day, english) if day else ""
    summary = _summary_for(picked)
    content = picked["content"]
    base_dir = _resolve_base(post, base)
    raw_body = _render_body(content, root) if content else ""

    def render(raw_html: str) -> tuple[str, _EpubImages, list[tuple[int, str, str]]]:
        images = _EpubImages(base_dir, root, english)
        writer = _XhtmlWriter(images.handle)
        writer.feed(raw_html)
        writer.close()
        body_xhtml = writer.xhtml()
        headings = _nav_entries(body_xhtml)

        parts: list[str] = ['<section epub:type="bodymatter" class="article">']
        parts.append('<header class="title-page">')
        parts.append(f'<h1 class="book-title">{_escape(display_title)}</h1>')
        if iso and day is not None:
            parts.append(f'<p class="book-date"><time datetime="{iso}">{_escape(pretty)}</time></p>')
        if summary:
            parts.append(f'<p class="book-summary">{_escape(summary)}</p>')
        parts.append("</header>")
        if body_xhtml.strip():
            parts.append('<div class="book-body">')
            parts.append(body_xhtml)
            parts.append("</div>")
        source_html = _source_markup(post, language, "sources")
        if source_html:
            parts.append(source_html)
        parts.append("</section>")
        return _xhtml_page(language, display_title, "\n".join(parts)), images, headings

    page, images, headings = render(raw_body)
    try:
        ElementTree.fromstring(page.encode("utf-8"))
    except ElementTree.ParseError:
        # 正文里的原始 HTML 无法转成合法 XHTML：退回纯文本源码，保证容器结构合法。
        fallback = '<pre class="markdown-source">' + html.escape(content) + "</pre>" if content else ""
        page, images, headings = render(fallback)

    nav_items = [f'<li><a href="content.xhtml">{_escape(display_title)}</a></li>']
    for level, anchor, text in headings:
        nav_items.append(
            f'<li class="toc-h{level}"><a href="content.xhtml#{_escape(anchor)}">{_escape(text)}</a></li>'
        )
    nav_heading = "Contents" if english else "目录"
    nav_body = (
        '<nav epub:type="toc" id="toc">\n'
        f"<h1>{nav_heading}</h1>\n"
        "<ol>\n" + "\n".join(nav_items) + "\n</ol>\n"
        "</nav>"
    )
    nav_page = _xhtml_page(language, display_title, nav_body)
    package = _package_opf(
        post,
        display_title=display_title,
        language=language,
        summary=summary,
        iso=iso,
        images=images,
    )

    entries: list[tuple[str, bytes, int]] = [
        ("mimetype", b"application/epub+zip", zipfile.ZIP_STORED),
        ("META-INF/container.xml", CONTAINER_XML.encode("utf-8"), zipfile.ZIP_DEFLATED),
        ("OEBPS/package.opf", package.encode("utf-8"), zipfile.ZIP_DEFLATED),
        ("OEBPS/nav.xhtml", nav_page.encode("utf-8"), zipfile.ZIP_DEFLATED),
        ("OEBPS/content.xhtml", page.encode("utf-8"), zipfile.ZIP_DEFLATED),
        ("OEBPS/style.css", EPUB_CSS.encode("utf-8"), zipfile.ZIP_DEFLATED),
    ]
    for zip_path in images.order:
        entries.append((f"OEBPS/{zip_path}", images.files[zip_path], zipfile.ZIP_STORED))

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data, compression in entries:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = compression
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return buffer.getvalue()
