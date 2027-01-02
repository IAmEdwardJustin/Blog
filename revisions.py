"""修订日志：解析、更新日期与「修订记录」HTML 片段。

供 build.py、Studio 与导出工具共用，只依赖标准库。

约定每行修订写成 ``YYYY-MM-DD | 变更摘要 | public``：

* 第三列可省略，默认公开；
* 公开/私密也接受 ``public`` / ``private`` / ``公开`` / ``私密``（以及 1/0、true/false、yes/no）；
* 第三列写了但无法识别时**按私密处理**（宁可少公开，不可误公开），
  并且整段剩余文字都保留为摘要；
* 日期非法、摘要为空的行一律跳过，绝不抛错，避免一条坏修订阻断整站构建；
* 返回值按日期倒序（同一天保持输入顺序）。

``changelog_markup`` 只输出公开修订；HTML 一律转义。中文标签「修订记录 / 更新于」
可通过 ``ui`` 参数替换：``ui`` 是可调用对象，签名为 ``(zh, en) -> str``，
不传（或调用失败、返回空串）时使用中文。
"""

from __future__ import annotations

import html
import re
from datetime import date, datetime

__all__ = [
    "parse_revisions",
    "updated_iso",
    "changelog_markup",
    "updated_label",
    "updated_markup",
]

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# 一行里可能混用半角/全角竖线，两种都当分隔符。
SEPARATOR_RE = re.compile(r"[|｜]")

# 公开/私密的可识别写法（比较时统一转小写）。
PUBLIC_TOKENS = {"public", "公开", "1", "true", "yes", "是"}
PRIVATE_TOKENS = {"private", "私密", "不公开", "0", "false", "no", "否"}


def _label(ui, zh: str, en: str) -> str:
    """取本地化标签：ui 可调用且返回非空字符串时用它的结果，否则用中文。"""

    if callable(ui):
        try:
            value = ui(zh, en)
        except Exception:  # noqa: BLE001 - 标签翻译失败不应影响渲染
            value = None
        if isinstance(value, str) and value.strip():
            return value
    return zh


def _iso_date(value: object) -> str:
    """把 YYYY-MM-DD 字符串/date/datetime 规整成 ISO 日期；不合法返回空串。"""

    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not DATE_RE.match(text):
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def _visibility_from_token(token: str, *, default: bool = True) -> bool:
    """把第三列文字转成布尔值。无法识别时按私密处理（fail closed）。"""

    text = token.strip().lower()
    if not text:
        return default
    if text in PUBLIC_TOKENS:
        return True
    if text in PRIVATE_TOKENS:
        return False
    return False


def _parse_line(line: str) -> dict | None:
    """解析单行修订；坏行返回 None。"""

    text = line.strip()
    if not text:
        return None
    parts = [part.strip() for part in SEPARATOR_RE.split(text)]
    # 末尾多写的空列（如 "… | public |"）等同于省略。
    while len(parts) > 2 and parts[-1] == "":
        parts.pop()
    if len(parts) < 2:
        return None
    date_part = parts[0]
    if not _iso_date(date_part):
        return None

    public = True
    if len(parts) == 2:
        summary = parts[1]
    else:
        token = parts[-1].lower()
        if token in PUBLIC_TOKENS or token in PRIVATE_TOKENS:
            public = _visibility_from_token(token)
            summary = " | ".join(parts[1:-1]).strip()
        else:
            # 第三列不像公开/私密标记：按私密处理，并把剩余文字都当作摘要，避免丢信息。
            public = False
            summary = " | ".join(parts[1:]).strip()
    if not summary:
        return None
    return {"date": date_part, "summary": summary, "public": public}


def _entry_from_dict(item: dict) -> dict | None:
    """兼容已经解析过的 {date, summary, public} 结构（例如 Post.revisions）。"""

    raw_date = item.get("date")
    date_part = _iso_date(raw_date)
    if not date_part:
        return None
    summary = str(item.get("summary") or "").strip()
    if not summary:
        return None
    raw_public = item.get("public", True)
    if isinstance(raw_public, str):
        public = _visibility_from_token(raw_public)
    elif raw_public is None:
        public = True
    else:
        public = bool(raw_public)
    return {"date": date_part, "summary": summary, "public": public}


def parse_revisions(value: object) -> list[dict]:
    """把修订日志解析成 ``[{date, summary, public}]``，按日期倒序。

    接受 ``list[str]``、``str``（按行）、``list[dict]`` 以及单个 dict；
    None、数字等其它输入返回空列表。永远不抛错。
    """

    if value is None:
        return []
    if isinstance(value, dict):
        items: list[object] = [value]
    elif isinstance(value, str):
        items = list(value.splitlines())
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return []

    entries: list[dict] = []
    for item in items:
        if isinstance(item, dict):
            entry = _entry_from_dict(item)
            if entry is not None:
                entries.append(entry)
            continue
        if item is None:
            continue
        for line in str(item).splitlines():
            entry = _parse_line(line)
            if entry is not None:
                entries.append(entry)

    # 稳定排序：同一天的修订保持书写顺序。
    entries.sort(key=lambda entry: entry["date"], reverse=True)
    return entries


def updated_iso(revisions: object, published_iso: str) -> str:
    """返回「更新于」日期：最新公开修订日与发表日中较晚者。

    * 没有公开修订（含只有私密修订）时原样返回 ``published_iso``；
    * ``published_iso`` 不是合法 ISO 日期时退回最新公开修订日；
    * ``revisions`` 既接受已解析的列表，也接受原始字符串/字符串列表。
    """

    published = _iso_date(published_iso)
    raw_published = published_iso.strip() if isinstance(published_iso, str) else ""
    public_dates = [
        entry["date"] for entry in parse_revisions(revisions) if entry["public"]
    ]
    if not public_dates:
        return published or raw_published
    latest = max(public_dates)
    if published and published >= latest:
        return published
    return latest


def changelog_markup(revisions: object, *, ui=None) -> str:
    """生成「修订记录」区块；没有公开修订时返回空串。

    输出结构::

        <section class="post-changelog" aria-labelledby="post-changelog-title">
        <h2 class="post-changelog-title" id="post-changelog-title">修订记录</h2>
        <ol class="post-changelog-list">
        <li class="post-changelog-item"><time class="post-changelog-date" datetime="…">…</time><span class="post-changelog-summary">…</span></li>
        </ol>
        </section>

    只输出 ``public=True`` 的修订，按日期倒序；摘要与标签都做 HTML 转义。
    """

    entries = [entry for entry in parse_revisions(revisions) if entry["public"]]
    if not entries:
        return ""

    heading = _label(ui, "修订记录", "Revision history")
    items: list[str] = []
    for entry in entries:
        day = html.escape(entry["date"], quote=True)
        summary = html.escape(entry["summary"], quote=True)
        items.append(
            '<li class="post-changelog-item">'
            f'<time class="post-changelog-date" datetime="{day}">{day}</time>'
            f'<span class="post-changelog-summary">{summary}</span>'
            "</li>"
        )
    return (
        '<section class="post-changelog" aria-labelledby="post-changelog-title">\n'
        f'<h2 class="post-changelog-title" id="post-changelog-title">{html.escape(heading, quote=True)}</h2>\n'
        '<ol class="post-changelog-list">\n'
        + "\n".join(items)
        + "\n</ol>\n</section>"
    )


def updated_label(updated_date: str, *, ui=None) -> str:
    """返回「更新于 2027-01-02」这样的纯文本标签；日期不合法时返回空串。"""

    iso = _iso_date(updated_date)
    if not iso:
        return ""
    return f"{_label(ui, '更新于', 'Updated')} {iso}"


def updated_markup(updated_date: str, *, ui=None) -> str:
    """返回文章头部可用的「更新于 <time>」标记；日期不合法时返回空串。

    结构：``<span class="post-updated">更新于 <time datetime="2027-01-02">2027-01-02</time></span>``
    """

    iso = _iso_date(updated_date)
    if not iso:
        return ""
    label = html.escape(_label(ui, "更新于", "Updated"), quote=True)
    return (
        f'<span class="post-updated">{label} '
        f'<time datetime="{iso}">{iso}</time></span>'
    )
