"""V4.3 统一参考文献：解析 front matter 的 ``references`` 并渲染文末列表。

条目格式（每行一条）::

    作者 | 标题 | 年份/日期 | 链接 | 说明

后两项可省略。``references`` 可以是字符串列表、单行字符串或字典（单条，或
``{"entries": [...]}`` / ``{"references": [...]}`` / ``{"items": [...]}``）。

* 只有 ``http(s)://`` 链接会输出 ``<a>``；其它写法（``doi:``、``javascript:``、
  相对路径、协议相对 ``//``）一律不生成链接，原文保留在说明里，不丢信息；
* 所有文本经 ``html.escape`` 转义，链接属性 ``quote=True``；
* 不修改、不替换既有的 ``sources_markup`` / ``sources``：两者可以同时存在；
* 没有条目时 :func:`references_markup` 返回空串。

接入 build.py 时：给 ``Post`` 增加 ``references`` 字段（把 front matter 的
``references`` 原样传入或先经 :func:`parse_references` 均可，本模块对两种输入都
幂等），在 ``render_post_page`` 的模板映射中加 ``REFERENCES_BLOCK``，并在
``templates/post.html`` 的 ``{{SOURCES_BLOCK}}`` 附近输出。
"""

from __future__ import annotations

import html
import re
from typing import Any

from creation_common import single_line

__all__ = ["parse_references", "references_markup", "REFERENCE_HEADING_ZH", "REFERENCE_HEADING_EN"]

REFERENCE_HEADING_ZH = "参考文献"
REFERENCE_HEADING_EN = "References"

_HTTP_RE = re.compile(r"^https?://[^\s\"'<>]+$", re.IGNORECASE)
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def _clean(value: Any, limit: int = 500) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return ""
    return single_line(value, limit)


def _is_http_url(value: str) -> bool:
    return bool(value) and bool(_HTTP_RE.match(value))


def _entry(author: Any, title: Any, year: Any, link: Any, note: Any, raw: str = "") -> dict[str, str] | None:
    author_text = _clean(author, 200)
    title_text = _clean(title, 300)
    year_text = _clean(year, 40)
    link_text = _clean(link, 500)
    note_text = _clean(note, 500)
    url = ""
    if link_text:
        if _is_http_url(link_text):
            url = link_text
        else:
            # 非 http(s) 链接不生成 <a>，但保留原文，避免丢信息。
            note_text = f"{link_text}；{note_text}" if note_text else link_text
    if not any((author_text, title_text, year_text, url, note_text)):
        return None
    raw_text = _clean(raw, 800)
    if not raw_text:
        raw_text = " | ".join(part for part in (author_text, title_text, year_text, url, note_text) if part)
    return {
        "author": author_text,
        "title": title_text,
        "year": year_text,
        "url": url,
        "note": note_text,
        "raw": raw_text,
    }


def _from_line(line: str) -> dict[str, str] | None:
    text = str(line or "").strip()
    if not text:
        return None
    parts = [part.strip() for part in text.split("|", 4)]
    parts += [""] * (5 - len(parts))
    author, title, year, link, note = parts[0], parts[1], parts[2], parts[3], parts[4]
    return _entry(author, title, year, link, note, raw=text)


def _from_mapping(item: dict) -> dict[str, str] | None:
    author = item.get("author", item.get("authors", ""))
    title = item.get("title", item.get("name", ""))
    year = item.get("year", item.get("date", item.get("published", "")))
    link = item.get("url", item.get("link", item.get("href", "")))
    note = item.get("note", item.get("publisher", item.get("journal", item.get("description", ""))))
    raw = item.get("raw", "")
    return _entry(author, title, year, link, note, raw=_clean(raw, 800))


def _collect(value: Any, out: list[dict[str, str]], depth: int = 0) -> None:
    if depth > 4 or value is None or isinstance(value, bool):
        return
    if isinstance(value, str):
        text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            return
        if "\n" in text:
            for line in text.splitlines():
                _collect(line, out, depth + 1)
            return
        entry = _from_line(text)
        if entry:
            out.append(entry)
        return
    if isinstance(value, dict):
        for key in ("entries", "references", "items"):
            nested = value.get(key)
            if isinstance(nested, (list, tuple, set, str, dict)):
                _collect(nested, out, depth + 1)
                return
        entry = _from_mapping(value)
        if entry:
            out.append(entry)
        return
    if isinstance(value, (list, tuple, set)):
        items = sorted(value, key=str) if isinstance(value, set) else value
        for item in items:
            _collect(item, out, depth + 1)
        return


def parse_references(value: Any) -> list[dict[str, str]]:
    """把 ``references`` 值解析成 ``[{"author","title","year","url","note","raw"}]``。

    永远不抛错：空值、坏行、未知类型都只会被跳过或降级成纯文本。对自身输出幂等。
    """

    entries: list[dict[str, str]] = []
    _collect(value, entries)
    return entries


def references_markup(post: Any, lang: str = "zh") -> str:
    """读取 ``post.references`` 生成文末参考文献 ``<section class="post-references">``。

    ``post`` 可以是 build.Post 这类对象，也可以是 dict；没有 ``references`` 或
    解析后为空时返回 ``""``。``lang`` 以 ``en`` 开头时标题为 ``References``。
    """

    value: Any = None
    if isinstance(post, dict):
        value = post.get("references")
    elif post is not None:
        value = getattr(post, "references", None)
    entries = parse_references(value)
    if not entries:
        return ""

    english = str(lang or "zh").strip().lower().startswith("en")
    heading = REFERENCE_HEADING_EN if english else REFERENCE_HEADING_ZH
    items: list[str] = []
    for index, ref in enumerate(entries, 1):
        author = ref.get("author") or ""
        title = ref.get("title") or ""
        year = ref.get("year") or ""
        url = ref.get("url") or ""
        note = ref.get("note") or ""
        main_text = title or author
        parts: list[str] = []
        if title and author:
            parts.append(f'<span class="post-reference-author">{html.escape(author)}</span>')
        if main_text and url:
            href = html.escape(url, quote=True)
            parts.append(
                '<span class="post-reference-title">'
                f'<a href="{href}" target="_blank" rel="noopener noreferrer">'
                f'{html.escape(main_text)} <span class="post-reference-arrow" aria-hidden="true">↗</span></a>'
                "</span>"
            )
        elif main_text:
            parts.append(f'<span class="post-reference-title">{html.escape(main_text)}</span>')
        if year:
            parts.append(f'<span class="post-reference-year">{html.escape(year)}</span>')
        if note:
            parts.append(f'<span class="post-reference-note">{html.escape(note)}</span>')
        if not parts:
            continue
        items.append(
            f'<li class="post-reference" data-reference-index="{index}">{" ".join(parts)}</li>'
        )
    if not items:
        return ""
    return (
        '<section class="post-references" aria-labelledby="post-references-title" data-post-references>'
        f'<h2 id="post-references-title">{heading}</h2>'
        f'<ol class="post-references-list">{"".join(items)}</ol>'
        "</section>"
    )
