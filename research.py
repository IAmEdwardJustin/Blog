#!/usr/bin/env python3
"""Edward's Notes 研究模块（V3.8 财经与量化研究工作台）。

负责四类「研究工作台」内容，全部只依赖标准库、输出内联 HTML（不含脚本、不加载
外部资源），所有来自文章/配置的文本都经过 HTML 转义：

* 研究专题：``load_topics`` 读取 ``research/topics.json``，``topic_posts`` 找出
  关联文章，``topic_page`` 渲染专题页正文。
* 回测报告：``backtest_report`` 把 ``~~~backtest`` 代码块渲染成指标卡片；所有指标
  都由 ``equity``（及可选的 ``benchmark``）数据现算，缺少可选数据时明确写「未提供」，
  缺少必要数据时写「数据不足，未计算」，绝不编造数字。
* 观点复盘：``review_block`` 把 ``~~~review`` 代码块渲染成「发表时的观点 / 复盘结果」
  两栏卡片；缺失字段写「未填写」。
* 数据快照：``snapshot_block`` 把 ``~~~snapshot`` 代码块渲染成数据来源、区间、截止日、
  行数、修订记录与说明的元信息卡片。

公开接口
--------
``ResearchError``、``load_topics(base)``、``topic_posts(topic, posts)``、
``topic_page(topic, posts, root="")``、``backtest_report(spec)``、
``review_block(spec)``、``snapshot_block(spec)``。

完整规格与示例见 ``research/README.md``。
"""

from __future__ import annotations

import html
import json
import math
import re
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

__all__ = [
    "ResearchError",
    "load_topics",
    "topic_posts",
    "topic_page",
    "backtest_report",
    "review_block",
    "snapshot_block",
]


class ResearchError(ValueError):
    """研究内容（专题、回测、复盘、快照）规格有误。消息为中文，可直接展示给作者。"""


# 配置行：键为 ASCII 标识符，冒号可用半角或全角。``note: 口径：xxx`` 里后面的冒号属于值。
_HEADER_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*[:：]\s*(.*)$")
# 日期：2026-12-31、2026/12/31、2026.12.31 都接受，统一规范成 ISO 形式。
_DATE_RE = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# 来源链接只接受 http(s)，其它一律降级为纯文本，避免 javascript: 之类的注入。
_SOURCE_URL_RE = re.compile(r"^https?://[^\s\"'<>]+$", re.IGNORECASE)
# 专题关联文章的 slug 拼进 href 时按 build.py 的习惯做百分号编码。
_SLUG_SAFE = "-._~"


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------


def _esc(value: object) -> str:
    """HTML 转义（含属性引号）；所有写入输出的动态文本都必须经过它。"""

    return html.escape(str(value), quote=True)


def _text(value: Any) -> str:
    """把任意值收成去首尾空白的字符串；None 变成空串。"""

    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _number(value: Any, what: str) -> float:
    """解析有限浮点数；失败时抛出带字段名的中文错误。"""

    raw = _text(value)
    try:
        number = float(raw)
    except ValueError as exc:
        raise ResearchError(f"{what} 无法识别为数字：{raw[:24] or '（空）'}") from exc
    if not math.isfinite(number):
        raise ResearchError(f"{what} 不能是无穷大或 NaN：{raw[:24]}")
    return number


def _normalize_date(value: Any, what: str) -> str:
    """把日期规范成 ``YYYY-MM-DD``；无法识别或不存在的日期抛 ``ResearchError``。"""

    raw = _text(value)
    match = _DATE_RE.match(raw)
    if not match:
        raise ResearchError(f"{what} 日期无法识别：{raw[:24] or '（空）'}（应为 YYYY-MM-DD）")
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
    except ValueError as exc:
        raise ResearchError(f"{what} 日期不存在：{raw[:24]}") from exc


def _pct(value: float) -> str:
    """百分比保留两位小数；把 -0.00% 归一成 0.00%。"""

    if abs(value) < 5e-7:
        value = 0.0
    return f"{value * 100:.2f}%"


def _raw_number(value: float) -> str:
    """写进 data-value 的原始数值（10 位有效数字，足够测试断言又不带浮点噪声）。"""

    if abs(value) < 1e-12:
        value = 0.0
    return f"{value:.10g}"


def _time_html(value: Any) -> str:
    """ISO 日期输出 ``<time datetime>``，其它文本退化为 ``<span>``；始终转义。"""

    text = _text(value)
    if _ISO_DATE_RE.match(text):
        return f'<time datetime="{_esc(text)}">{_esc(text)}</time>'
    return f"<span>{_esc(text)}</span>"


def _pick(mapping: dict, *keys: str) -> str:
    """从字典里按候选键顺序取第一个非空文本（用于兼容中英文字段名）。"""

    for key in keys:
        if key in mapping:
            value = _text(mapping[key])
            if value:
                return value
    return ""


def _split_dated_entry(text: str) -> tuple[str, str]:
    """把 ``日期 | 说明`` 拆成两段；没有竖线时整段当说明。半角/全角竖线都接受。"""

    for separator in ("|", "｜"):
        if separator in text:
            when, _, note = text.partition(separator)
            return when.strip(), note.strip()
    return "", text.strip()


def _text_items(value: Any) -> list[str]:
    """把「列表或文本」的字段（如 conclusions）收成字符串列表。"""

    if value is None:
        return []
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if isinstance(value, (list, tuple)):
        items: list[str] = []
        for entry in value:
            if isinstance(entry, dict):
                text = _pick(entry, "text", "note", "说明", "内容")
            else:
                text = _text(entry)
            if text:
                items.append(text)
        return items
    text = _text(value)
    return [text] if text else []


def _dated_items(value: Any) -> list[tuple[str, str]]:
    """把 ``日期 | 说明`` 列表（或 ``{"date","note"}`` 列表）收成 ``(日期, 说明)`` 列表。"""

    if value is None:
        return []
    if isinstance(value, str):
        # 写成一整段字符串时按行拆开，每行一条「日期 | 说明」。
        value = [line for line in value.splitlines() if line.strip()]
    if not isinstance(value, (list, tuple)):
        return []
    items: list[tuple[str, str]] = []
    for entry in value:
        if isinstance(entry, dict):
            when = _pick(entry, "date", "as_of", "日期")
            note = _pick(entry, "note", "text", "event", "说明", "内容")
            if when or note:
                items.append((when, note))
            continue
        text = _text(entry)
        if not text:
            continue
        when, note = _split_dated_entry(text)
        items.append((when, note))
    return items


def _normalize_sources(value: Any) -> list[dict[str, str]]:
    """把来源清单规范成 ``{"org", "url", "as_of", "note"}``。

    与 ``build.parse_sources`` 口径一致：每条形如 ``机构 | 链接 | 截止日 | 口径说明``，
    缺字段可省略；只接受 http(s) 链接，其余内容原样留在说明里，不丢信息也不生成坏链接。
    同时兼容已经解析好的 dict（``org / url / as_of / note``）。
    """

    if isinstance(value, (str, dict)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    # 写成一整段字符串时按行拆开，每行一条来源。
    entries: list[Any] = []
    for raw in value:
        if isinstance(raw, str):
            entries.extend(line.strip() for line in raw.splitlines() if line.strip())
        else:
            entries.append(raw)
    sources: list[dict[str, str]] = []
    for raw in entries:
        if isinstance(raw, dict):
            org = _pick(raw, "org", "name", "机构")
            url = _pick(raw, "url", "link", "链接")
            when = _pick(raw, "as_of", "date", "截止日")
            note = _pick(raw, "note", "说明")
            if not (org or url or when or note):
                continue
        else:
            text = _text(raw)
            if not text:
                continue
            parts = [part.strip() for part in text.split("|", 3)]
            parts += [""] * (4 - len(parts))
            org, url, when, note = parts[0], parts[1], parts[2], parts[3]
        if not _SOURCE_URL_RE.match(url):
            # 链接缺失或不合法：把原始内容留在说明里，不丢信息也不生成坏链接。
            if url:
                note = url + ("；" + note if note else "")
            url = ""
        sources.append({"org": org or "来源", "url": url, "as_of": when, "note": note})
    return sources


# ---------------------------------------------------------------------------
# 研究专题
# ---------------------------------------------------------------------------


def load_topics(base: Path) -> list[dict]:
    """读取 ``base/research/topics.json``，返回专题（dict）列表。

    * 文件不存在：返回 ``[]``（新仓库还没建专题时不让整站构建失败）。
    * 文件不是合法 JSON、结构不对、条目缺 ``id`` 或 ``id`` 重复：抛 ``ResearchError``
      （``ValueError`` 子类）。
    * 顶层既支持 ``{"topics": [...]}`` 也支持直接写 ``[...]``；UTF-8 带 BOM 也能读。
    """

    path = Path(base) / "research" / "topics.json"
    if not path.is_file():
        return []
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ResearchError(f"无法读取专题文件：{path}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ResearchError(
            f"专题文件不是合法 JSON：{path}（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）"
        ) from exc
    if isinstance(data, dict):
        if "topics" not in data:
            raise ResearchError(f"专题文件格式错误：缺少 topics 数组（{path}）")
        data = data["topics"]
    if not isinstance(data, list):
        raise ResearchError(f"专题文件格式错误：topics 应为数组（{path}）")
    topics: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(data, 1):
        if not isinstance(item, dict):
            raise ResearchError(f"专题文件第 {index} 项应为对象（{path}）")
        topic_id = item.get("id")
        if not isinstance(topic_id, str) or not topic_id.strip():
            raise ResearchError(f"专题文件第 {index} 项缺少字符串 id（{path}）")
        topic_id = topic_id.strip()
        if topic_id in seen:
            raise ResearchError(f"专题文件 id 重复：{topic_id}（{path}）")
        seen.add(topic_id)
        topic = dict(item)
        topic["id"] = topic_id
        topics.append(topic)
    return topics


def _post_field(post: Any, name: str, default: Any = None) -> Any:
    """兼容 ``build.Post`` 对象与 dict 两种文章表示；缺失属性返回默认值。"""

    if isinstance(post, dict):
        return post.get(name, default)
    return getattr(post, name, default)


def _post_topics(post: Any) -> list[str]:
    """取文章的 topics 列表；没有 ``.topics`` 属性的旧文章返回空列表，不抛 AttributeError。"""

    value = _post_field(post, "topics", None)
    if value is None:
        return []
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[,，\s]+", value) if part.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(part).strip() for part in value if str(part).strip()]
    return []


def _date_text(value: Any) -> str:
    """把 date / datetime / ISO 字符串收成 ``YYYY-MM-DD`` 文本；其它原样保留。"""

    if value is None:
        return ""
    if isinstance(value, date):  # datetime 是 date 的子类，isoformat()[:10] 同样适用
        return value.isoformat()[:10]
    text = str(value).strip()
    match = re.match(r"^(\d{4}-\d{2}-\d{2})(?:[T ].*)?$", text)
    return match.group(1) if match else text


def _post_date(post: Any) -> str:
    for name in ("published", "date", "date_iso"):
        value = _post_field(post, name, None)
        if value is not None:
            text = _date_text(value)
            if text:
                return text
    return ""


def topic_posts(topic: dict, posts: list) -> list:
    """返回与专题关联的非草稿文章，按发布日期倒序（同日按 slug 升序，保证稳定）。

    关联规则：文章 ``topics``（``Post.topics``，list[str]）包含 ``topic["id"]``。
    兼容没有 ``.topics`` 属性的旧文章/旧 ``Post`` 对象，也兼容 dict 形式的文章。
    """

    if not isinstance(topic, dict):
        return []
    topic_id = _text(topic.get("id")).casefold()
    if not topic_id:
        return []
    matched: list = []
    for post in posts or []:
        if bool(_post_field(post, "draft", False)):
            continue
        ids = {item.casefold() for item in _post_topics(post)}
        if topic_id in ids:
            matched.append(post)
    # 先按 slug 升序，再按日期倒序：Python 的排序是稳定的，同日文章保持 slug 升序。
    matched.sort(key=lambda item: _text(_post_field(item, "slug", "")))
    matched.sort(key=_post_date, reverse=True)
    return matched


def _topic_post_card(post: Any, root: str) -> str:
    """专题页里的一篇关联文章：标题链接、日期、数据截止、摘要。"""

    slug = _text(_post_field(post, "slug", ""))
    title = _text(_post_field(post, "title", "")) or slug or "未命名文章"
    if slug:
        href = f"{root}posts/{quote(slug, safe=_SLUG_SAFE)}.html"
        title_html = f'<a href="{_esc(href)}">{_esc(title)}</a>'
    else:
        title_html = f'<span class="topic-post-title-text">{_esc(title)}</span>'
    meta_bits: list[str] = []
    when = _post_date(post)
    if when:
        meta_bits.append(f'<span class="topic-post-date">{_time_html(when)}</span>')
    as_of = _text(_post_field(post, "as_of", ""))
    if as_of:
        meta_bits.append(f'<span class="topic-post-as-of">数据截至 {_esc(as_of)}</span>')
    summary = _text(_post_field(post, "summary", ""))
    card: list[str] = [f'<li class="topic-post"><h3 class="topic-post-title">{title_html}</h3>']
    if meta_bits:
        card.append('<p class="topic-post-meta">' + " · ".join(meta_bits) + "</p>")
    if summary:
        card.append(f'<p class="topic-post-summary">{_esc(summary)}</p>')
    card.append("</li>")
    return "".join(card)


def topic_page(topic: dict, posts: list, root: str = "") -> str:
    """渲染专题页面正文 ``<article class="topic-page">…</article>``。

    展示：标题（含英文标题）、摘要、描述、核心结论、历史更新、可选的数据快照说明、
    关联文章列表（标题 / 日期 / 数据截至 / 摘要 / ``{root}posts/{slug}.html``）、
    资料来源。缺失的列表用「暂无…」占位；所有文本 HTML 转义，来源链接只允许 http(s)。
    """

    if not isinstance(topic, dict):
        raise ResearchError("专题数据应为对象（dict）")
    related = topic_posts(topic, posts)
    topic_id = _text(topic.get("id"))
    title = _text(topic.get("title")) or topic_id or "研究专题"
    title_en = _text(topic.get("title_en"))
    summary = _text(topic.get("summary"))
    description = _text(topic.get("description"))
    root_text = _text(root)

    parts: list[str] = [f'<article class="topic-page" data-topic-id="{_esc(topic_id)}">']
    parts.append('<header class="topic-header">')
    parts.append('<p class="topic-kicker">研究专题</p>')
    parts.append(f'<h1 class="topic-title">{_esc(title)}</h1>')
    if title_en and title_en != title:
        parts.append(f'<p class="topic-title-en" lang="en">{_esc(title_en)}</p>')
    if summary:
        parts.append(f'<p class="topic-summary">{_esc(summary)}</p>')
    parts.append("</header>")

    if description:
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", description) if part.strip()]
        parts.append(
            '<div class="topic-description">'
            + "".join(f"<p>{_esc(part)}</p>" for part in paragraphs)
            + "</div>"
        )

    # ---- 核心结论 ----
    conclusions = _text_items(topic.get("conclusions"))
    parts.append('<section class="topic-section topic-conclusions">')
    parts.append("<h2>核心结论</h2>")
    if conclusions:
        parts.append(
            '<ul class="topic-conclusion-list">'
            + "".join(f'<li class="topic-conclusion">{_esc(item)}</li>' for item in conclusions)
            + "</ul>"
        )
    else:
        parts.append('<p class="topic-empty">暂无结论</p>')
    parts.append("</section>")

    # ---- 历史更新 ----
    updates = _dated_items(topic.get("updates"))
    parts.append('<section class="topic-section topic-updates">')
    parts.append("<h2>历史更新</h2>")
    if updates:
        entries: list[str] = []
        for when, note in updates:
            when_html = f'<span class="topic-update-date">{_time_html(when)}</span>' if when else ""
            note_html = f'<span class="topic-update-text">{_esc(note)}</span>' if note else ""
            entries.append(f'<li class="topic-update">{when_html}{note_html}</li>')
        parts.append('<ol class="topic-update-list">' + "".join(entries) + "</ol>")
    else:
        parts.append('<p class="topic-empty">暂无更新记录</p>')
    parts.append("</section>")

    # ---- 数据快照说明（可选）----
    data_items = _dated_items(topic.get("data"))
    if data_items:
        entries = []
        for when, note in data_items:
            when_html = f'<span class="topic-data-date">{_time_html(when)}</span>' if when else ""
            note_html = f'<span class="topic-data-text">{_esc(note)}</span>' if note else ""
            entries.append(f'<li class="topic-data-item">{when_html}{note_html}</li>')
        parts.append('<section class="topic-section topic-data">')
        parts.append("<h2>数据快照</h2>")
        parts.append('<ul class="topic-data-list">' + "".join(entries) + "</ul>")
        parts.append("</section>")

    # ---- 关联文章 ----
    parts.append('<section class="topic-section topic-posts">')
    parts.append("<h2>关联文章</h2>")
    if related:
        parts.append(
            '<ol class="topic-post-list">'
            + "".join(_topic_post_card(post, root_text) for post in related)
            + "</ol>"
        )
    else:
        parts.append('<p class="topic-empty">暂无关联文章</p>')
    parts.append("</section>")

    # ---- 资料来源 ----
    sources = _normalize_sources(topic.get("sources"))
    parts.append('<section class="topic-section topic-sources">')
    parts.append("<h2>资料来源</h2>")
    if sources:
        entries = []
        for source in sources:
            if source["url"]:
                name_html = (
                    f'<a href="{_esc(source["url"])}" rel="noopener noreferrer" target="_blank">'
                    f'{_esc(source["org"])}</a>'
                )
            else:
                name_html = f'<strong>{_esc(source["org"])}</strong>'
            extra: list[str] = []
            if source["as_of"]:
                extra.append(f'<span class="topic-source-as-of">数据截至 {_esc(source["as_of"])}</span>')
            if source["note"]:
                extra.append(f'<span class="topic-source-note">{_esc(source["note"])}</span>')
            entries.append(
                f'<li class="topic-source">{name_html}'
                + (" " + " · ".join(extra) if extra else "")
                + "</li>"
            )
        parts.append('<ul class="topic-source-list">' + "".join(entries) + "</ul>")
    else:
        parts.append('<p class="topic-empty">暂无资料来源</p>')
    parts.append("</section>")

    parts.append("</article>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# 回测报告
# ---------------------------------------------------------------------------

_BACKTEST_KEYS = (
    "equity",
    "benchmark",
    "rf",
    "risk_free",
    "periods",
    "fees",
    "slippage",
    "oos",
    "oos_start",
    "oos_end",
    "param_freeze",
    "test_evidence",
    "out_of_sample",
    "title",
    "source",
    "as_of",
    "method",
    "note",
)


def _inline_values(value: str, key: str) -> list[float]:
    """解析 ``equity: 1.00, 1.05, 1.21`` 这样的内联净值序列（逗号/空白分隔）。"""

    tokens = [token for token in re.split(r"[,\t，\s]+", value.strip()) if token]
    if not tokens:
        raise ResearchError(f"{key} 内联数据为空：请写成「{key}: 1.00, 1.05, 1.21」")
    values: list[float] = []
    for token in tokens:
        try:
            number = float(token)
        except ValueError as exc:
            raise ResearchError(
                f"{key} 内联数据无法识别为数字：{token[:24]}"
                f"（内联写法只放净值，如「{key}: 1.00, 1.05, 1.21」；"
                "带日期的数据请另起一行写「日期, 净值」）"
            ) from exc
        if not math.isfinite(number):
            raise ResearchError(f"{key} 内联数据不能是无穷大或 NaN：{token[:24]}")
        values.append(number)
    return values


def _parse_backtest(spec: str) -> tuple[dict[str, str], dict[str, Any], dict[str, Any] | None]:
    """解析回测规格，返回 ``(说明字段, equity, benchmark)``。

    ``equity`` / ``benchmark`` 形如 ``{"dates": list[str] | None, "values": list[float]}``；
    内联写法没有日期（``dates`` 为 ``None``），块写法每行 ``日期, 净值``。
    """

    if not isinstance(spec, str):
        raise ResearchError("回测规格必须是文本")
    meta: dict[str, str] = {}
    series: dict[str, dict[str, Any] | None] = {"equity": None, "benchmark": None}
    current: str | None = None
    for lineno, raw in enumerate(spec.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        header = _HEADER_RE.match(line)
        if header:
            key = header.group(1).lower()
            value = header.group(2).strip()
            if key not in _BACKTEST_KEYS:
                raise ResearchError(
                    f"回测第 {lineno} 行：未知配置项「{key}」（支持：{'、'.join(_BACKTEST_KEYS)}）"
                )
            if key in ("equity", "benchmark"):
                if series[key] is not None:
                    raise ResearchError(f"回测第 {lineno} 行：{key} 重复定义")
                if value:
                    series[key] = {"dates": None, "values": _inline_values(value, key)}
                    current = None
                else:
                    series[key] = {"dates": [], "values": []}
                    current = key
                continue
            current = None
            meta[key] = value
            continue
        if current is None:
            raise ResearchError(
                f"回测第 {lineno} 行无法识别：「{line[:40]}」"
                "（数据行必须紧跟在 equity: 或 benchmark: 之后，每行「日期, 净值」）"
            )
        cells = [cell.strip() for cell in re.split(r"[,\t，]", line)]
        if len(cells) != 2 or not cells[0] or not cells[1]:
            raise ResearchError(
                f"回测第 {lineno} 行数据格式错误：应为「日期, 净值」，实际「{line[:40]}」"
            )
        when = _normalize_date(cells[0], f"{current} 第 {lineno} 行")
        number = _number(cells[1], f"{current} 第 {lineno} 行净值")
        series[current]["dates"].append(when)
        series[current]["values"].append(number)
    equity = series["equity"]
    if equity is None:
        raise ResearchError(
            "回测缺少 equity 数据：请写 equity: 1.00, 1.05, 1.21，或写 equity: 后紧跟「日期, 净值」数据行"
        )
    return meta, equity, series["benchmark"]


def _validate_series(series: dict[str, Any], key: str) -> None:
    """净值序列合法性：至少两个点、日期严格递增、净值 > 0。"""

    values = series["values"]
    dates = series["dates"]
    if len(values) < 2:
        raise ResearchError(f"{key} 至少需要两个净值点（当前 {len(values)} 个）")
    if dates is not None:
        for index in range(1, len(dates)):
            if dates[index] <= dates[index - 1]:
                raise ResearchError(
                    f"{key} 日期乱序或重复：{dates[index - 1]} 之后出现 {dates[index]}"
                )
    for index, value in enumerate(values):
        if value <= 0:
            where = f"（{dates[index]}）" if dates else f"（第 {index + 1} 个点）"
            raise ResearchError(f"{key} 净值必须大于 0{where}：{value:g}")


def _performance(values: list[float], periods: int) -> dict[str, Any]:
    """由净值序列计算累计收益、年化收益、年化波动率、最大回撤与日收益率。"""

    steps = len(values) - 1
    total = values[-1] / values[0] - 1.0
    if not math.isfinite(total):
        raise ResearchError("净值量级超出可计算范围（累计收益溢出），请检查 equity / benchmark 数据")
    annual: float | None = None
    try:
        candidate = (values[-1] / values[0]) ** (periods / steps) - 1.0
        if math.isfinite(candidate):
            annual = candidate
    except (OverflowError, ZeroDivisionError):
        annual = None
    returns = [values[index] / values[index - 1] - 1.0 for index in range(1, len(values))]
    if not all(math.isfinite(value) for value in returns):
        raise ResearchError("日收益率数值溢出，请检查净值量级")
    volatility: float | None = None
    if len(returns) >= 2:
        mean = sum(returns) / len(returns)
        variance = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
        candidate_vol = math.sqrt(variance) * math.sqrt(periods)
        if math.isfinite(candidate_vol):
            volatility = candidate_vol
    # 最大回撤：峰值包含当前点，结果以正数表示。
    peak = values[0]
    max_drawdown = 0.0
    for value in values:
        if value > peak:
            peak = value
        drawdown = 1.0 - value / peak
        if drawdown > max_drawdown:
            max_drawdown = drawdown
    return {
        "points": len(values),
        "steps": steps,
        "total": total,
        "annual": annual,
        "volatility": volatility,
        "max_drawdown": max_drawdown,
        "returns": returns,
    }


def _paired_returns(
    equity: dict[str, Any], benchmark: dict[str, Any]
) -> tuple[list[tuple[float, float]] | None, str]:
    """把策略与基准的日收益率配对，用于 Beta。

    两边都带日期时要求日期序列完全一致；否则按点数对齐（点数不同则无法配对）。
    返回 ``(配对列表, 无法配对的原因)``。
    """

    eq_dates, bm_dates = equity["dates"], benchmark["dates"]
    if eq_dates is not None and bm_dates is not None:
        if eq_dates != bm_dates:
            return None, "基准与策略的日期序列不一致"
    elif len(equity["values"]) != len(benchmark["values"]):
        return None, "基准与策略的净值点数不一致"
    strategy = equity["values"]
    bench = benchmark["values"]
    strategy_returns = [strategy[i] / strategy[i - 1] - 1.0 for i in range(1, len(strategy))]
    bench_returns = [bench[i] / bench[i - 1] - 1.0 for i in range(1, len(bench))]
    return list(zip(strategy_returns, bench_returns)), ""


# ---- 日期频率与样本外验证口径（只提示、不阻断） --------------------------------

# periods → (频率中文名, 口径说明)。只对常见年化期数做频率一致性提示；其它取值不猜测。
_PERIOD_FREQUENCIES: dict[int, tuple[str, str]] = {
    252: ("日频", "交易日口径"),
    250: ("日频", "交易日口径"),
    244: ("日频", "交易日口径"),
    52: ("周频", "每周一期"),
    12: ("月频", "每月一期"),
    4: ("季频", "每季一期"),
}
_FREQ_LABELS = {
    "daily": "日频",
    "weekly": "周频",
    "monthly": "月频",
    "quarterly": "季频",
    "annual": "年频",
    "irregular": "不规律",
}


def _iso_to_date(value: str) -> date:
    return date(int(value[0:4]), int(value[5:7]), int(value[8:10]))


def _date_gaps(dates: list[str]) -> list[tuple[int, int]]:
    """相邻日期的 ``(间隔天数, 月份差)``；dates 必须严格递增。"""

    gaps: list[tuple[int, int]] = []
    for previous, current in zip(dates, dates[1:]):
        before, after = _iso_to_date(previous), _iso_to_date(current)
        months = (after.year - before.year) * 12 + (after.month - before.month)
        gaps.append(((after - before).days, months))
    return gaps


def _infer_frequency(dates: list[str]) -> tuple[str, str]:
    """按相邻间隔推断数据频率，返回 ``(频率代码, 中文说明)``；只用于提示，不阻断渲染。

    口径：连续自然日或交易日（间隔 1–5 天，含周末/节假日）视为日频；相邻月份差均为 1
    且间隔 28–32 天视为月频（月末最后一个交易日可能落在 26–31 日）；间隔恒为 7 天为周频；
    月份差 3 且间隔 88–93 天为季频；年份差 1 且间隔 364–366 天为年频；其余视为不规律。
    """

    gaps = _date_gaps(dates)
    if not gaps:
        return "unknown", "点数不足，无法判断频率"
    days = [gap[0] for gap in gaps]
    months = [gap[1] for gap in gaps]
    if all(day == 1 for day in days):
        return "daily", "日频（相邻间隔均为 1 天）"
    if all(1 <= day <= 5 for day in days):
        return "daily", "日频（按交易日口径，相邻间隔 1–5 天，含周末/节假日）"
    if all(28 <= day <= 32 for day in days) and all(month == 1 for month in months):
        return "monthly", "月频（相邻月份差均为 1，间隔 28–32 天）"
    if all(day == 7 for day in days):
        return "weekly", "周频（相邻间隔均为 7 天）"
    if all(88 <= day <= 93 for day in days) and all(month == 3 for month in months):
        return "quarterly", "季频（相邻月份差均为 3，间隔 88–93 天）"
    if all(364 <= day <= 366 for day in days) and all(month == 12 for month in months):
        return "annual", "年频（相邻年份差均为 1，间隔 364–366 天）"
    unique = "、".join(str(day) for day in sorted(set(days))[:8])
    if len(set(days)) > 8:
        unique += "…"
    return "irregular", f"间隔不规律（间隔天数：{unique}）"


def _gap_warning(dates: list[str], label: str) -> str:
    """相邻日期间隔不一致时的非阻断警告。"""

    gaps = _date_gaps(dates)
    days = [gap[0] for gap in gaps]
    unique = sorted(set(days))
    listing = "、".join(str(day) for day in unique[:8]) + ("…" if len(unique) > 8 else "")
    return (
        f"日期间隔提示：{label} 相邻日期间隔不一致（间隔天数：{listing}；最短 {min(days)} 天、"
        f"最长 {max(days)} 天），可能存在缺失交易日或数据不连续；指标仍按现有净值点计算，"
        "不阻断渲染，请核对数据完整性。"
    )


def _frequency_warning(dates: list[str], label: str, periods: int, detail: str) -> str:
    """``periods`` 与数据频率不一致时的非阻断警告。"""

    expected = _PERIOD_FREQUENCIES[periods]
    return (
        f"频率口径提示：{label} 日期为{detail}，但 periods: {periods} 通常对应{expected[0]}"
        f"（{expected[1]}）；年化收益与年化波动率会按每年 {periods} 期折算，请确认 periods "
        "是否应与数据频率一致（日频交易日 252、周频 52、月频 12、季频 4）。"
    )


def _oos_report(
    meta: dict[str, str],
    eq_dates: list[str] | None,
    oos_flag: str | None,
    total_points: int,
) -> dict[str, Any]:
    """汇总样本外验证的提供情况，并只按 ``equity`` 日期核对实际区间与点数。

    兼容旧写法 ``oos:``（单一采样外起始日）；新写法为 ``oos_start`` / ``oos_end`` /
    ``param_freeze`` / ``test_evidence``。只有区间、参数冻结日期与测试证据齐备，且区间内
    至少 2 个净值点时，``status`` 才是 ``verified``；只给起始日时明确写「未构成样本外验证」。
    """

    def optional_date(key: str) -> str | None:
        raw = meta.get(key, "").strip()
        if not raw:
            return None
        return _normalize_date(raw, key)

    legacy = _normalize_date(meta["oos"], "oos") if "oos" in meta else None
    start = optional_date("oos_start")
    end = optional_date("oos_end")
    freeze = optional_date("param_freeze")
    evidence = meta.get("test_evidence", "").strip()

    if legacy is not None and start is not None and legacy != start:
        raise ResearchError(
            f"oos 与 oos_start 不一致：{legacy} ≠ {start}；请只保留一个样本外起始日"
        )
    if start is None:
        start = legacy
    if end is not None and start is None:
        raise ResearchError(
            f"提供了 oos_end（{end}）但缺少 oos_start（样本外起始日）：请同时写明样本外起始日"
        )
    if start is not None and end is not None and start > end:
        raise ResearchError(f"样本外区间不合法：oos_start {start} 晚于 oos_end {end}")

    in_range: list[str] = []
    if start is not None and end is not None and eq_dates:
        in_range = [when for when in eq_dates if start <= when <= end]

    if start is None:
        range_text = "未提供"
    elif end is None:
        range_text = f"未提供结束日（oos_end），无法确定实际样本外区间（仅起始日 {start}）"
    elif not eq_dates:
        range_text = f"无法核对：equity 为内联序列，没有日期（请求区间 {start} 至 {end}）"
    elif not in_range:
        range_text = f"请求区间 {start} 至 {end} 内没有净值点（0 个）"
    else:
        share = len(in_range) * 100.0 / total_points if total_points else 0.0
        range_text = (
            f"{in_range[0]} 至 {in_range[-1]}（{len(in_range)} 个净值点，"
            f"占全部 {total_points} 个点的 {share:.0f}%）"
        )
        if in_range[0] != start or in_range[-1] != end:
            range_text += f"；请求区间 {start} 至 {end}"

    freeze_text = freeze or "未提供"
    evidence_text = evidence or "未提供"

    missing: list[str] = []
    if start is None:
        missing.append("起始日 oos_start")
    if end is None:
        missing.append("结束日 oos_end")
    if freeze is None:
        missing.append("参数冻结日期 param_freeze")
    if not evidence:
        missing.append("测试证据 test_evidence")
    has_any = any([start, end, freeze, evidence])
    if oos_flag == "否":
        flag_prefix = "out_of_sample 标记为「否」；"
    elif oos_flag:
        flag_prefix = f"out_of_sample 标记为「{oos_flag}」；"
    else:
        flag_prefix = ""

    verified = False
    if not has_any:
        if oos_flag is None:
            status, status_text = "missing", "未提供"
        elif oos_flag == "否":
            status = "declared"
            status_text = "否（声明为非样本外验证；未提供区间、参数冻结日期与测试证据）"
        else:
            status = "declared"
            status_text = (
                f"{flag_prefix}未提供样本外区间、参数冻结日期与测试证据，未构成样本外验证"
            )
    elif start is not None and end is None and freeze is None and not evidence:
        # 只有单一 oos / oos_start 起始日：旧写法可用，但绝不能据此称「已验证」。
        status = "start_only"
        status_text = (
            f"{flag_prefix}仅提供起始日（{start}），未构成样本外验证（缺少：{'、'.join(missing)}）"
        )
    elif missing:
        status = "partial"
        status_text = (
            f"{flag_prefix}已提供部分样本外信息，但缺少{'、'.join(missing)}，"
            "未构成完整样本外验证"
        )
    elif oos_flag == "否":
        status = "contradictory"
        status_text = (
            f"{flag_prefix}但已提供样本外区间、参数冻结日期与测试证据，标记与数据矛盾，"
            "未构成样本外验证"
        )
    elif not eq_dates:
        status = "insufficient"
        status_text = (
            f"{flag_prefix}已提供样本外区间、参数冻结日期与测试证据，但 equity 没有日期，"
            "无法核对实际样本外区间与点数，未构成有效验证"
        )
    elif len(in_range) < 2:
        status = "insufficient"
        status_text = (
            f"{flag_prefix}已提供样本外区间、参数冻结日期与测试证据，但区间内只有 "
            f"{len(in_range)} 个净值点（至少需要 2 个），未构成有效验证"
        )
    else:
        status = "verified"
        verified = True
        status_text = (
            f"{flag_prefix}已构成样本外验证：区间、参数冻结日期与测试证据齐备，"
            f"区间内 {len(in_range)} 个净值点"
        )

    return {
        "status": status,
        "verified": verified,
        "status_text": status_text,
        "range_text": range_text,
        "freeze_text": freeze_text,
        "evidence_text": evidence_text,
        "start": start,
        "end": end,
        "freeze": freeze,
        "evidence": evidence,
        "points": len(in_range),
        "missing": missing,
    }


def backtest_report(spec: str) -> str:
    """把 ``~~~backtest`` 规格渲染成 ``<section class="backtest-report">`` HTML。

    指标全部由数据现算；每个指标是 ``<dd class="backtest-value" data-metric="…"
    data-value="…">``，``data-value`` 为原始小数（未计算时为空串），便于测试与前端复用。
    缺少可选数据（基准 / 费用 / 滑点 / 样本外）显示「未提供」；缺少必要数据时显示
    「数据不足，未计算」或「不可计算（原因）」，不会编造数字。

    V4.2 起额外输出：日期与频率口径（相邻间隔不规律、periods 与数据频率不一致时只提示
    不阻断）、基准对齐提示，以及样本外验证明细（``oos_start`` / ``oos_end`` /
    ``param_freeze`` / ``test_evidence``，兼容旧 ``oos`` 起始日）。样本外实际区间按
    ``equity`` 日期落在 ``[oos_start, oos_end]`` 内的点计算；只有区间、参数冻结日期与
    测试证据齐备且区间内至少 2 个点时才标为 ``verified``，仅给起始日时明确写「仅提供
    起始日，未构成样本外验证」。
    """

    meta, equity, benchmark = _parse_backtest(spec)
    _validate_series(equity, "equity")
    if benchmark is not None:
        _validate_series(benchmark, "benchmark")

    # ---- 可选参数 ----
    rf_given = "rf" in meta or "risk_free" in meta
    rf = 0.0
    if rf_given:
        rf = _number(meta.get("rf", meta.get("risk_free", "")), "rf（年化无风险利率，如 0.02）")

    periods = 252
    if "periods" in meta:
        raw_periods = meta["periods"].strip()
        if not re.fullmatch(r"\d+", raw_periods):
            raise ResearchError(f"periods 应为正整数（年化交易日，如 252）：{raw_periods[:24] or '（空）'}")
        periods = int(raw_periods)
        if periods <= 0:
            raise ResearchError("periods 必须大于 0")

    fees: float | None = None
    if "fees" in meta:
        fees = _number(meta["fees"], "fees（单边费率，如 0.0003）")
        if fees < 0:
            raise ResearchError("fees 不能为负数")
    slippage: float | None = None
    if "slippage" in meta:
        slippage = _number(meta["slippage"], "slippage（单边滑点，如 0.0005）")
        if slippage < 0:
            raise ResearchError("slippage 不能为负数")

    oos_flag: str | None = None
    if "out_of_sample" in meta:
        raw_flag = meta["out_of_sample"].strip()
        lowered = raw_flag.casefold()
        if lowered in {"是", "有", "yes", "y", "true", "1", "对"}:
            oos_flag = "是"
        elif lowered in {"否", "无", "no", "n", "false", "0", "没有"}:
            oos_flag = "否"
        elif raw_flag:
            oos_flag = raw_flag
        else:
            raise ResearchError("out_of_sample 不能为空：请填「是」或「否」")

    # ---- 指标计算 ----
    perf = _performance(equity["values"], periods)
    bm_perf = _performance(benchmark["values"], periods) if benchmark is not None else None
    oos = _oos_report(meta, equity["dates"], oos_flag, len(equity["values"]))

    # ---- 日期口径、频率一致性与基准对齐提示（只提示，不阻断） ----
    warnings: list[tuple[str, str]] = []
    date_bits: list[str] = []
    checked_frequencies: set[str] = set()

    def check_dates(series: dict[str, Any], label: str) -> None:
        dates = series["dates"]
        if not dates:
            date_bits.append(f"{label} 为内联序列，没有日期，无法检查间隔与频率")
            return
        freq, detail = _infer_frequency(dates)
        span = f"{dates[0]} 至 {dates[-1]}"
        if freq == "irregular":
            days = [gap[0] for gap in _date_gaps(dates)]
            date_bits.append(
                f"{label} {span}，共 {len(dates)} 个点；间隔不规律（{min(days)}–{max(days)} 天不等）"
            )
            warnings.append(("gaps", _gap_warning(dates, label)))
        else:
            date_bits.append(f"{label} {span}，共 {len(dates)} 个点；{detail}")
        expected = _PERIOD_FREQUENCIES.get(periods)
        if (
            expected is not None
            and freq in _FREQ_LABELS
            and freq != "irregular"
            and expected[0] != _FREQ_LABELS[freq]
            and freq not in checked_frequencies
        ):
            checked_frequencies.add(freq)
            warnings.append(("frequency", _frequency_warning(dates, label, periods, detail)))

    check_dates(equity, "equity")
    if benchmark is not None:
        check_dates(benchmark, "benchmark")
    if benchmark is not None:
        eq_dates = equity["dates"]
        bm_dates = benchmark["dates"]
        if eq_dates and bm_dates:
            if eq_dates == bm_dates:
                date_bits.append("benchmark 日期与 equity 完全一致（逐日对齐）")
            else:
                first_diff = ""
                for index in range(min(len(eq_dates), len(bm_dates))):
                    if eq_dates[index] != bm_dates[index]:
                        first_diff = f"首个不同位置为第 {index + 1} 个点：equity {eq_dates[index]}、benchmark {bm_dates[index]}；"
                        break
                if not first_diff:
                    first_diff = f"equity {len(eq_dates)} 个点、benchmark {len(bm_dates)} 个点，点数不同；"
                date_bits.append("benchmark 日期与 equity 不一致，无法逐日配对")
                warnings.append(
                    (
                        "benchmark-alignment",
                        f"基准对齐提示：benchmark 与 equity 的日期序列不一致（{first_diff}"
                        "Beta 未计算）；基准累计收益与超额收益仍按各自序列计算。",
                    )
                )
        elif eq_dates and not bm_dates:
            date_bits.append("benchmark 为内联序列（无日期），与带日期的 equity 按点数对齐")
    if not equity["dates"]:
        warnings.append(
            (
                "missing-dates",
                "日期缺失提示：equity 为内联序列，没有日期；无法检查日期间隔、频率口径与样本外区间，"
                "年化仅按 periods 与步数折算。建议改用「日期, 净值」逐行写法。",
            )
        )
    elif benchmark is not None and not benchmark["dates"]:
        warnings.append(
            (
                "missing-dates",
                "日期缺失提示：benchmark 为内联序列，没有日期；与带日期的 equity 配对时按点数对齐"
                "（点数须一致），请确认点数与日期顺序一致。",
            )
        )
    if oos["freeze"] and oos["start"] and oos["freeze"] > oos["start"]:
        warnings.append(
            (
                "param-freeze",
                f"参数冻结提示：参数冻结日期（{oos['freeze']}）晚于样本外起始日（{oos['start']}），"
                "参数可能使用了样本外信息，请核对冻结时间是否早于样本外区间。",
            )
        )

    sharpe: float | None = None
    sharpe_text = ""
    if perf["annual"] is None:
        sharpe_text = "不可计算（年化收益溢出）"
    elif perf["volatility"] is None:
        sharpe_text = "不可计算（波动率数据不足）"
    elif perf["volatility"] < 1e-12:
        sharpe_text = "不可计算（波动率为 0）"
    else:
        candidate = (perf["annual"] - rf) / perf["volatility"]
        if math.isfinite(candidate):
            sharpe = candidate
        else:
            sharpe_text = "不可计算（数值溢出）"

    beta: float | None = None
    beta_text = ""
    if benchmark is not None:
        pairs, reason = _paired_returns(equity, benchmark)
        if pairs is None:
            beta_text = f"数据不足，未计算（{reason}）"
        elif len(pairs) < 3:
            beta_text = "数据不足，未计算（配对日收益样本少于 3 个）"
        else:
            strategy_returns = [pair[0] for pair in pairs]
            bench_returns = [pair[1] for pair in pairs]
            mean_s = sum(strategy_returns) / len(strategy_returns)
            mean_b = sum(bench_returns) / len(bench_returns)
            var_b = sum((value - mean_b) ** 2 for value in bench_returns)
            cov = sum(
                (s - mean_s) * (b - mean_b) for s, b in zip(strategy_returns, bench_returns)
            )
            if var_b <= 1e-18:
                beta_text = "不可计算（基准波动为 0）"
            else:
                candidate = cov / var_b
                if math.isfinite(candidate):
                    beta = candidate
                else:
                    beta_text = "不可计算（数值溢出）"

    # ---- 指标行：(metric, 标签, 显示文本, data-value) ----
    rows: list[tuple[str, str, str, str]] = []

    def add(metric: str, label: str, text: str, raw: str = "") -> None:
        rows.append((metric, label, text, raw))

    add("total_return", "累计收益", _pct(perf["total"]), _raw_number(perf["total"]))
    if perf["annual"] is not None:
        add("annual_return", "年化收益", _pct(perf["annual"]), _raw_number(perf["annual"]))
    else:
        add("annual_return", "年化收益", "不可计算（数值溢出）")
    if perf["volatility"] is not None:
        add(
            "annual_volatility", "年化波动率", _pct(perf["volatility"]),
            _raw_number(perf["volatility"]),
        )
    else:
        add("annual_volatility", "年化波动率", "数据不足，未计算（至少需要 3 个净值点）")
    add("max_drawdown", "最大回撤", _pct(perf["max_drawdown"]), _raw_number(perf["max_drawdown"]))
    if sharpe is not None:
        add("sharpe", "夏普比率", f"{sharpe:.2f}", _raw_number(sharpe))
    else:
        add("sharpe", "夏普比率", sharpe_text)
    if bm_perf is None:
        add("benchmark_return", "基准累计收益", "未提供基准数据")
        add("excess_return", "超额收益", "未提供基准数据")
        add("beta", "Beta", "未提供基准数据")
    else:
        add("benchmark_return", "基准累计收益", _pct(bm_perf["total"]), _raw_number(bm_perf["total"]))
        excess = perf["total"] - bm_perf["total"]
        add("excess_return", "超额收益", _pct(excess), _raw_number(excess))
        if beta is not None:
            add("beta", "Beta", f"{beta:.2f}", _raw_number(beta))
        else:
            add("beta", "Beta", beta_text)

    # ---- 说明字段 ----
    title = meta.get("title", "").strip()
    source = meta.get("source", "").strip()
    as_of = meta.get("as_of", "").strip()
    method = meta.get("method", "").strip()
    note = meta.get("note", "").strip()
    eq_dates = equity["dates"]

    meta_bits: list[str] = []
    if eq_dates:
        meta_bits.append(f"区间 {eq_dates[0]} 至 {eq_dates[-1]}")
    meta_bits.append(f"样本 {len(equity['values'])} 个净值点")
    if source:
        meta_bits.append(f"来源：{source}")
    if as_of:
        meta_bits.append(f"数据截至：{as_of}")

    cost_bits = [
        f"费用 {_pct(fees)}" if fees is not None else "费用 未提供",
        f"滑点 {_pct(slippage)}" if slippage is not None else "滑点 未提供",
    ]
    cost_text = " · ".join(cost_bits)
    if fees is not None or slippage is not None:
        cost_text += "（仅作参数标注，未从净值中扣除）"

    rf_text = f" {_pct(rf)}（年化）" if rf_given else "未提供，按 0.00% 计"
    if periods == 252:
        period_text = (
            f"年化交易日 {periods}（每年按 {periods} 个交易日折算；月频请写 12、周频 52、季频 4）"
        )
    else:
        period_text = (
            f"年化期数 {periods}（每年按 {periods} 期折算；日频交易日通常 252、月频 12、"
            "周频 52、季频 4）"
        )
    method_text = (
        "累计收益 = 末值 / 初值 − 1；年化收益 = (末值 / 初值)^(年化期数 / 步数) − 1，"
        "步数 = 净值点数 − 1；年化波动率 = 单期收益率样本标准差（ddof=1）× √年化期数；"
        "最大回撤 = max(1 − 净值 / 历史峰值)，峰值含当前点，以正数显示；"
        "夏普比率 = (年化收益 − 年化无风险利率) / 年化波动率；"
        "基准累计收益 = 基准末值 / 基准初值 − 1（按基准自身区间与点数计算）；"
        "超额收益 = 策略累计收益 − 基准累计收益；"
        "Beta = 策略与基准单期收益率的协方差 / 基准单期收益率的方差（至少 3 个配对收益，"
        "基准方差为 0 时不可计算）。"
        "基准对齐：两边都带日期时要求日期序列完全一致才逐日配对；否则按点数对齐（点数须一致）。"
        "样本外口径：实际样本外区间取 equity 日期落在 [oos_start, oos_end] 内的首末日期与点数；"
        "仅当区间、参数冻结日期与测试证据齐备且区间内至少 2 个净值点时，样本外状态才标为 "
        "verified，否则按实际提供情况标注，不视为完成验证。"
        f"{period_text}；无风险利率{rf_text}。"
    )

    # ---- 输出 ----
    parts: list[str] = ['<section class="backtest-report">']
    parts.append('<header class="backtest-header">')
    parts.append(f'<h2 class="backtest-title">{_esc(title or "回测报告")}</h2>')
    parts.append(f'<p class="backtest-meta">{_esc(" · ".join(meta_bits))}</p>')
    parts.append("</header>")
    parts.append('<dl class="backtest-metrics">')
    for metric, label, text, raw in rows:
        parts.append(
            f'<div class="backtest-metric"><dt>{_esc(label)}</dt>'
            f'<dd class="backtest-value" data-metric="{metric}" data-value="{_esc(raw)}">'
            f"{_esc(text)}</dd></div>"
        )
    parts.append("</dl>")
    parts.append('<div class="backtest-notes">')
    parts.append(
        '<p class="backtest-note backtest-costs"><strong>费用与滑点</strong>'
        f"<span>{_esc(cost_text)}</span></p>"
    )
    parts.append(
        '<p class="backtest-note backtest-date-check"><strong>日期与频率口径</strong>'
        f"<span>{_esc('；'.join(date_bits))}</span></p>"
    )
    if warnings:
        parts.append(
            '<p class="backtest-note backtest-warnings"><strong>数据校验提示</strong>'
            + "".join(
                f'<span class="backtest-warning" data-warning="{kind}">{_esc(text)}</span>'
                for kind, text in warnings
            )
            + "</p>"
        )
    parts.append(
        '<p class="backtest-note backtest-oos"><strong>样本外验证</strong>'
        f'<span class="backtest-oos-status" data-oos-status="{oos["status"]}" '
        f'data-oos-verified="{"true" if oos["verified"] else "false"}">'
        f'{_esc(oos["status_text"])}</span>'
        f'<span class="backtest-oos-range">样本外区间（按 equity 日期核对）：{_esc(oos["range_text"])}</span>'
        f'<span class="backtest-oos-freeze">参数冻结日期：{_esc(oos["freeze_text"])}</span>'
        f'<span class="backtest-oos-evidence">测试证据：{_esc(oos["evidence_text"])}</span></p>'
    )
    parts.append(
        '<p class="backtest-note backtest-method"><strong>计算方法</strong>'
        f"<span>{_esc(method_text)}</span></p>"
    )
    if method:
        parts.append(
            '<p class="backtest-note backtest-method-note"><strong>口径说明</strong>'
            f"<span>{_esc(method)}</span></p>"
        )
    if note:
        parts.append(
            '<p class="backtest-note backtest-note-text"><strong>说明</strong>'
            f"<span>{_esc(note)}</span></p>"
        )
    parts.append("</div>")
    parts.append("</section>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# 观点复盘
# ---------------------------------------------------------------------------

_REVIEW_KEYS = (
    "title",
    "published",
    "review_date",
    "assumptions",
    "judgement",
    "indicators",
    "outcome",
    "verdict",
    "note",
)


def _parse_fields(spec: str, keys: tuple[str, ...], block: str) -> dict[str, str]:
    """解析纯 ``键: 值`` 的代码块（review / snapshot 共用）；未知字段或非配置行报错。"""

    if not isinstance(spec, str):
        raise ResearchError(f"{block}规格必须是文本")
    meta: dict[str, str] = {}
    for lineno, raw in enumerate(spec.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        header = _HEADER_RE.match(line)
        if not header:
            raise ResearchError(
                f"{block}第 {lineno} 行无法识别：「{line[:40]}」（每个字段写成一行「键: 值」）"
            )
        key = header.group(1).lower()
        value = header.group(2).strip()
        if key not in keys:
            raise ResearchError(
                f"{block}第 {lineno} 行：未知字段「{key}」（支持：{'、'.join(keys)}）"
            )
        meta[key] = value
    return meta


def _verdict_class(verdict: str) -> str:
    """把「对 / 错 / 部分对」映射成样式类；无法识别的结论用 verdict-other。"""

    text = verdict.strip()
    if text in {"对", "正确", "判断正确", "看对", "right", "correct", "hit"}:
        return "verdict-right"
    if text in {"错", "错误", "判断错误", "看错", "wrong", "incorrect", "miss"}:
        return "verdict-wrong"
    if text in {"部分对", "部分正确", "部分判断正确", "partial"}:
        return "verdict-partial"
    if not text:
        return "verdict-missing"
    return "verdict-other"


def _review_dd(value: str) -> str:
    if value:
        return f'<dd class="review-field-value">{_esc(value)}</dd>'
    return '<dd class="review-field-value review-missing">未填写</dd>'


def _review_date(label: str, value: str) -> str:
    if value:
        inner = _time_html(value)
    else:
        inner = '<span class="review-missing">未填写</span>'
    return f'<span class="review-date">{_esc(label)}：{inner}</span>'


def review_block(spec: str) -> str:
    """把 ``~~~review`` 规格渲染成观点复盘卡片 ``<aside class="review-card">``。

    左栏「发表时的观点」：核心假设（assumptions）、当时判断（judgement）、观察指标
    （indicators）；右栏「复盘结果」：实际结果（outcome）、复盘结论（verdict）；
    底部复盘说明（note）。缺失字段写「未填写」；标题缺失时用通用标题「观点复盘」。
    """

    meta = _parse_fields(spec, _REVIEW_KEYS, "观点复盘")
    if not any(meta.get(key, "") for key in _REVIEW_KEYS):
        raise ResearchError("~~~review 内容为空：至少填写 title、assumptions、judgement 或 outcome 之一")

    title = meta.get("title", "")
    published = meta.get("published", "")
    review_date = meta.get("review_date", "")
    verdict = meta.get("verdict", "")
    verdict_text = verdict or "未填写"
    verdict_class = _verdict_class(verdict)

    parts: list[str] = [f'<aside class="review-card" data-verdict="{_esc(verdict_text)}">']
    parts.append('<header class="review-header">')
    parts.append(f'<h3 class="review-title">{_esc(title or "观点复盘")}</h3>')
    parts.append(
        '<p class="review-dates">'
        + _review_date("发表", published)
        + _review_date("复盘", review_date)
        + "</p>"
    )
    parts.append(
        f'<span class="review-verdict {verdict_class}">复盘结论：{_esc(verdict_text)}</span>'
    )
    parts.append("</header>")
    parts.append('<div class="review-columns">')
    parts.append('<section class="review-column review-original">')
    parts.append('<h4 class="review-column-title">发表时的观点</h4>')
    parts.append('<dl class="review-fields">')
    parts.append(
        '<div class="review-field"><dt>核心假设</dt>' + _review_dd(meta.get("assumptions", "")) + "</div>"
    )
    parts.append(
        '<div class="review-field"><dt>当时判断</dt>' + _review_dd(meta.get("judgement", "")) + "</div>"
    )
    parts.append(
        '<div class="review-field"><dt>观察指标</dt>' + _review_dd(meta.get("indicators", "")) + "</div>"
    )
    parts.append("</dl>")
    parts.append("</section>")
    parts.append('<section class="review-column review-followup">')
    parts.append('<h4 class="review-column-title">复盘结果</h4>')
    parts.append('<dl class="review-fields">')
    parts.append(
        '<div class="review-field"><dt>实际结果</dt>' + _review_dd(meta.get("outcome", "")) + "</div>"
    )
    parts.append(
        '<div class="review-field"><dt>复盘结论</dt>' + _review_dd(verdict) + "</div>"
    )
    parts.append("</dl>")
    parts.append("</section>")
    parts.append("</div>")
    note = meta.get("note", "")
    if note:
        note_html = f'<span class="review-note-text">{_esc(note)}</span>'
    else:
        note_html = '<span class="review-note-text review-missing">未填写</span>'
    parts.append(f'<p class="review-note"><strong>复盘说明</strong>{note_html}</p>')
    parts.append("</aside>")
    return "".join(parts)


# ---------------------------------------------------------------------------
# 数据快照
# ---------------------------------------------------------------------------

_SNAPSHOT_KEYS = ("source", "period", "as_of", "rows", "note")


def _snapshot_dd(value: str, *, time: bool = False) -> str:
    if not value:
        return '<dd class="snapshot-value snapshot-missing">未填写</dd>'
    inner = _time_html(value) if time else _esc(value)
    return f'<dd class="snapshot-value">{inner}</dd>'


def snapshot_block(spec: str) -> str:
    """把 ``~~~snapshot`` 规格渲染成数据快照说明卡片 ``<aside class="data-snapshot">``。

    字段：source（数据来源）、period（统计区间）、as_of（数据截至）、rows（数据行数）、
    revision（修订记录，可多次出现，形如 ``日期 | 说明``）、note（说明）。
    缺失字段写「未填写」；所有文本 HTML 转义。
    """

    if not isinstance(spec, str):
        raise ResearchError("数据快照规格必须是文本")
    fields: dict[str, str] = {}
    revisions: list[str] = []
    for lineno, raw in enumerate(spec.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        header = _HEADER_RE.match(line)
        if not header:
            raise ResearchError(
                f"数据快照第 {lineno} 行无法识别：「{line[:40]}」（每个字段写成一行「键: 值」）"
            )
        key = header.group(1).lower()
        value = header.group(2).strip()
        if key == "revision":
            if not value:
                raise ResearchError(f"数据快照第 {lineno} 行：revision 不能为空，应为「日期 | 说明」")
            revisions.append(value)
            continue
        if key not in _SNAPSHOT_KEYS:
            raise ResearchError(
                f"数据快照第 {lineno} 行：未知字段「{key}」"
                f"（支持：{'、'.join(_SNAPSHOT_KEYS)}、revision）"
            )
        fields[key] = value
    if not any(fields.values()) and not revisions:
        raise ResearchError(
            "~~~snapshot 内容为空：至少填写 source、period、as_of、rows、revision 或 note 之一"
        )

    if revisions:
        entries: list[str] = []
        for entry in revisions:
            when, note = _split_dated_entry(entry)
            when_html = f'<span class="snapshot-revision-date">{_time_html(when)}</span>' if when else ""
            note_html = f'<span class="snapshot-revision-text">{_esc(note)}</span>' if note else ""
            entries.append(f'<li class="snapshot-revision">{when_html}{note_html}</li>')
        revisions_html = '<ol class="snapshot-revisions">' + "".join(entries) + "</ol>"
    else:
        revisions_html = '<span class="snapshot-missing">未填写</span>'

    rows: list[tuple[str, str]] = [
        ("数据来源", _snapshot_dd(fields.get("source", ""))),
        ("统计区间", _snapshot_dd(fields.get("period", ""))),
        ("数据截至", _snapshot_dd(fields.get("as_of", ""), time=True)),
        ("数据行数", _snapshot_dd(fields.get("rows", ""))),
        (
            "修订记录",
            '<dd class="snapshot-value">' + revisions_html + "</dd>",
        ),
        ("说明", _snapshot_dd(fields.get("note", ""))),
    ]

    parts: list[str] = ['<aside class="data-snapshot">']
    parts.append('<h3 class="snapshot-title">数据快照</h3>')
    parts.append('<dl class="snapshot-meta">')
    for label, value_html in rows:
        parts.append(
            f'<div class="snapshot-field"><dt>{_esc(label)}</dt>{value_html}</div>'
        )
    parts.append("</dl>")
    parts.append("</aside>")
    return "".join(parts)
