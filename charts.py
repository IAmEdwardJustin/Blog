#!/usr/bin/env python3
"""Edward's Notes 扩展图表引擎（V3.8 财经与量化研究工作台）。

把 Markdown 里的 ``~~~chart`` 代码块渲染成内联 SVG：不加载脚本、不请求外部资源，
打印、RSS 与离线阅读都能保留。所有文本都经过 HTML 转义，数据行或配置里的任何
HTML/脚本只会作为纯文本出现在图注或横轴标签里。

公开接口
--------
* ``ChartError``：规格有误时抛出（``ValueError`` 子类），消息为中文，写作台可直接展示。
* ``parse(spec)``：把规格文本解析成字典（类型、标签、各序列数值、K 线等），便于测试与复用。
* ``render(spec, lang="zh")``：返回完整的 ``<figure class="chart-figure">…</figure>``；
  ``lang`` 以 ``en`` 开头时图注使用英文（旧 ``build.chart_figure`` 的双语行为）。
* ``drawdown_values(values)``：由净值序列计算回撤序列，供测试与其它模块复用。

规格速查（完整说明见 ``research/README.md``）
--------------------------------------------
开头若干行 ``键: 值``，之后每行一条数据::

    title: 沪深 300 与中证 500 收盘走势
    unit: 点
    source: 中证指数有限公司
    as_of: 2026-12-31
    method: 收盘价，不复权
    note: 仅作研究记录，不构成投资建议
    type: line                 # line / bar / area / candlestick / volume / drawdown / equity / dual
    series: 沪深300, 中证500    # 多序列：每行「标签, 值A, 值B」
    2026-12-29, 3980.12, 6120.45
    2026-12-30, 4002.31, 6155.80
    2026-12-31, 4011.07, 6170.22

* 单序列：每行 ``标签, 数值``（逗号、制表符或全角逗号分隔），至少两行。
* 多序列：``series: 名称A, 名称B``（``|`` 或全角逗号亦可），每行 ``标签, 值A, 值B``。
* 双轴：``type: dual`` + ``right: 序列名``（或 ``axis: 名称=right`` / ``axis: left, right``）。
* K 线：``type: candlestick``，每行固定 ``日期, 开, 高, 低, 收``；涨跌分别使用 ``up`` / ``down`` 类。
* 回撤：``type: drawdown`` 输入净值（``标签, 净值``），引擎计算 ``净值 / 历史峰值 − 1`` 并画负值面积。
* 净值：``type: equity`` 输入净值，画曲线并标出起点基准线。
* 成交量：``type: volume`` 输入非负的成交量，画零基线柱状图。
* 未知配置项、未知类型、列数不一致、非数字、NaN/Inf、非法 OHLC、净值 ≤ 0、成交量 < 0
  一律抛出 ``ChartError``（中文原因）。
"""

from __future__ import annotations

import html
import math
import re
from typing import Any, Callable

__all__ = ["ChartError", "CHART_TYPES", "parse", "render", "drawdown_values"]


class ChartError(ValueError):
    """图表规格有误。消息为中文，写作台可直接展示给作者。"""


# 支持的图表类型；``line`` 是缺省值，保持与旧版 ~~~chart 的兼容。
CHART_TYPES = ("line", "bar", "area", "candlestick", "volume", "drawdown", "equity", "dual")

# 单序列沿用 currentColor 跟随页面主题；多序列按顺序取色。
PALETTE = ("#2f6feb", "#d9822b", "#2f9e6f", "#c04b7a", "#7a5af8", "#0e9aa7", "#8a6d3b", "#c0392b")
# 涨跌颜色：A 股习惯红涨绿跌；写成 CSS 变量并带 fallback，页面可覆盖。
UP_COLOR = "var(--chart-up, #d64545)"
DOWN_COLOR = "var(--chart-down, #2f9e6f)"

# 画布尺寸与旧版保持一致，横轴标签与纵轴刻度的位置也沿用旧版，避免视觉跳变。
WIDTH = 720
HEIGHT = 300
PLOT_LEFT = 64
PLOT_RIGHT = 18
PLOT_RIGHT_DUAL = 64  # 双轴图右侧要留出右轴刻度文字的位置
PLOT_TOP = 20
PLOT_TOP_DUAL = 36  # 双轴图顶部要留出左右轴标题
PLOT_BOTTOM = 46

# 配置项（键名不区分大小写）。未知配置项会报错，避免把 ``curreny:`` 之类的笔误静默吞掉。
HEADER_KEYS = (
    "title",
    "unit",
    "unit_right",
    "currency",
    "source",
    "as_of",
    "type",
    "note",
    "method",
    "series",
    "right",
    "axis",
)

# 配置行：键必须是 ASCII 标识符，冒号可用半角或全角。数据行里的中文标签不会被误认成配置。
_HEADER_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*[:：]\s*(.*)$")
# 数据分隔符：半角逗号、制表符、全角逗号。数值本身不支持千分位逗号（逗号是分隔符）。
# 数据行分隔符：半角逗号（RFC 4180 引号字段外）、制表符、全角逗号。
_DELIMITERS = ",\t，"
# series / right / axis 的列表分隔符。
_LIST_RE = re.compile(r"[,，|｜]")

_STRINGS = {
    "zh": {
        "unit": "单位",
        "unit_right": "右轴单位",
        "currency": "币种",
        "source": "来源",
        "as_of": "数据截至",
        "method": "口径",
        "note": "说明",
        "left_axis": "左轴",
        "right_axis": "右轴",
        "up": "涨",
        "down": "跌",
        "chart": "数据图表",
        "origin": "起点",
    },
    "en": {
        "unit": "Unit",
        "unit_right": "Right-axis unit",
        "currency": "Currency",
        "source": "Source",
        "as_of": "Data as of",
        "method": "Method",
        "note": "Note",
        "left_axis": "Left axis",
        "right_axis": "Right axis",
        "up": "Up",
        "down": "Down",
        "chart": "Data chart",
        "origin": "Start",
    },
}


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def _number(cell: str, where: str) -> float:
    """把单元格解析成有限浮点数；失败时抛出带位置的中文错误。"""

    text = cell.strip()
    try:
        value = float(text)
    except ValueError as exc:
        raise ChartError(f"图表数值无法识别：{text[:24] or '（空）'}（{where}）") from exc
    if not math.isfinite(value):
        raise ChartError(f"图表数值不能是无穷大或 NaN：{text[:24]}（{where}）")
    return value


def _parse_quoted(text: str, start: int) -> tuple[str, int] | None:
    """从 ``text[start] == '"'`` 尝试解析一个完整引号字段（``""`` 表示字面引号）。

    只有闭合引号后（跳过空格）紧跟分隔符或行尾才算合法；否则返回 ``None``，按普通文本
    处理。这样旧写法里的字面引号（如标签 ``"引号" & <b>``）仍保持原样。
    """

    out: list[str] = []
    index = start + 1
    length = len(text)
    while index < length:
        char = text[index]
        if char == '"':
            if index + 1 < length and text[index + 1] == '"':
                out.append('"')
                index += 2
                continue
            index += 1
            while index < length and text[index] == " ":
                index += 1
            if index >= length or text[index] in _DELIMITERS:
                return "".join(out), index
            return None
        out.append(char)
        index += 1
    return None


def _split_row(line: str) -> list[str]:
    """拆图表数据行：兼容旧的字面逗号/制表符/全角逗号，也支持 RFC 4180 引号字段。

    未加引号的单元格去首尾空白；引号字段保留字段内的逗号、制表符、全角逗号与转义引号，
    这样 ``~~~chart`` 里的标签可以写成 ``"A, B"`` 而不被拆列。
    """

    text = str(line)
    cells: list[str] = []
    index = 0
    length = len(text)
    while True:
        while index < length and text[index] == " ":
            index += 1
        if index < length and text[index] == '"':
            parsed = _parse_quoted(text, index)
            if parsed is not None:
                value, index = parsed
                cells.append(value)
                if index >= length:
                    break
                index += 1
                if index >= length:
                    cells.append("")
                    break
                continue
        end = index
        while end < length and text[end] not in _DELIMITERS:
            end += 1
        cells.append(text[index:end].strip())
        if end >= length:
            break
        index = end + 1
        if index >= length:
            cells.append("")
            break
    return cells


def _series_names(raw: str) -> list[str]:
    """解析 ``series:`` 行；名称可用逗号、全角逗号或竖线分隔。"""

    if not raw.strip():
        return []
    names = [part.strip() for part in _LIST_RE.split(raw)]
    if any(not name for name in names):
        raise ChartError("series 中的序列名称不能为空：请写成「series: 名称A, 名称B」")
    duplicates = [name for index, name in enumerate(names) if name in names[:index]]
    if duplicates:
        raise ChartError(f"series 中的序列名称重复：{duplicates[0]}")
    return names


def drawdown_values(values: list[float]) -> list[float]:
    """由净值序列计算回撤序列：``净值 / 历史峰值 − 1``（峰值包含当前点，结果 ≤ 0）。

    输入净值必须全部大于 0；本函数只做计算，合法性由 ``parse`` 先行校验。
    """

    peak: float | None = None
    result: list[float] = []
    for value in values:
        peak = value if peak is None or value > peak else peak
        result.append(value / peak - 1.0)
    return result


def _parse_axis(names: list[str], meta: dict[str, str]) -> list[str]:
    """决定每个序列画在左轴还是右轴（仅 ``type: dual`` 使用）。"""

    axis = ["left"] * len(names)
    axis_raw = meta.get("axis", "").strip()
    right_raw = meta.get("right", "").strip()
    if not axis_raw and not right_raw:
        # 缺省：第一个序列左轴，其余右轴（最常见「价格 + 成交量/估值」组合）。
        for index in range(1, len(names)):
            axis[index] = "right"
    if axis_raw:
        tokens = [token.strip() for token in _LIST_RE.split(axis_raw) if token.strip()]
        if not tokens:
            raise ChartError("axis 不能为空：请写成「axis: 名称=right」或「axis: left, right」")
        if all("=" in token for token in tokens):
            for token in tokens:
                name, _, side = token.partition("=")
                name, side = name.strip(), side.strip().lower()
                if name not in names:
                    raise ChartError(f"axis 指定的序列不存在：{name or '（空）'}（可选：{'、'.join(names)}）")
                if side not in ("left", "right"):
                    raise ChartError(f"axis 的取值只能是 left 或 right：{token}")
                axis[names.index(name)] = side
        elif not any("=" in token for token in tokens):
            if len(tokens) == 1 and tokens[0].lower() == "right":
                # 简写：axis: right 等价于缺省分配（第一个左轴、其余右轴）。
                axis = ["left"] + ["right"] * (len(names) - 1)
            else:
                if len(tokens) != len(names):
                    raise ChartError(
                        f"axis 按序列顺序赋值时数量应与 series 一致：需要 {len(names)} 个 left/right，"
                        f"实际 {len(tokens)} 个（也可写成「axis: 名称=right」）"
                    )
                for index, side in enumerate(tokens):
                    side = side.strip().lower()
                    if side not in ("left", "right"):
                        raise ChartError(f"axis 的取值只能是 left 或 right：{side}")
                    axis[index] = side
        else:
            raise ChartError("axis 写法不一致：请全部写成「名称=right」，或全部按顺序写 left/right")
    if right_raw:
        for name in [part.strip() for part in _LIST_RE.split(right_raw) if part.strip()]:
            if name not in names:
                raise ChartError(f"right 指定的序列不存在：{name}（可选：{'、'.join(names)}）")
            axis[names.index(name)] = "right"
    if "right" not in axis:
        raise ChartError("双轴图至少需要一个右轴序列：请用 right: 序列名 或 axis: 名称=right 指定")
    if "left" not in axis:
        raise ChartError("双轴图至少需要一个左轴序列：请把其中一个序列留在左轴")
    return axis


def parse(spec: str) -> dict[str, Any]:
    """把 ``~~~chart`` 规格解析成字典。

    返回的字典包含：``type``、``title``、``unit``、``unit_right``、``currency``、
    ``source``、``as_of``、``note``、``method``、``labels``、``series``、``candles``。
    ``series`` 的每一项是 ``{"name", "values", "axis"}``；``drawdown`` 类型额外带
    ``drawdown``（回撤序列）；``candlestick`` 类型把 K 线放在 ``candles`` 里。
    """

    if not isinstance(spec, str):
        raise ChartError("图表规格必须是文本")

    meta: dict[str, str] = {}
    raw_rows: list[tuple[int, str]] = []
    for lineno, raw in enumerate(spec.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if not raw_rows:
            header = _HEADER_RE.match(line)
            if header:
                key = header.group(1).lower()
                if key not in HEADER_KEYS:
                    raise ChartError(
                        f"图表第 {lineno} 行：未知配置项「{key}」（支持：{'、'.join(HEADER_KEYS)}）"
                    )
                meta[key] = header.group(2).strip()
                continue
        raw_rows.append((lineno, line))

    kind = (meta.get("type") or "line").strip().lower()
    if kind not in CHART_TYPES:
        raise ChartError(f"图表 type 不支持「{kind}」（可用：{'、'.join(CHART_TYPES)}）")
    if not raw_rows:
        raise ChartError("图表缺少数据行：请在配置行之后添加「标签, 数值」，至少两行")

    # 只有双轴图才允许 right / axis / unit_right，其它类型写了就直接报错，避免配置被静默忽略。
    if kind != "dual":
        if meta.get("right", "").strip() or meta.get("axis", "").strip():
            raise ChartError("right / axis 仅用于 type: dual 双轴图；请把 type 改为 dual 或删掉这两项")
        if meta.get("unit_right", "").strip():
            raise ChartError("unit_right 仅用于 type: dual 双轴图")

    result: dict[str, Any] = {
        key: meta.get(key, "")
        for key in ("title", "unit", "unit_right", "currency", "source", "as_of", "note", "method")
    }
    result["type"] = kind
    result["series"] = []
    result["candles"] = []
    result["labels"] = []

    if kind == "candlestick":
        if meta.get("series", "").strip():
            raise ChartError("K 线图不使用 series：每行请写「日期, 开, 高, 低, 收」")
        candles: list[dict[str, Any]] = []
        for lineno, line in raw_rows:
            cells = _split_row(line)
            if len(cells) != 5 or not cells[0]:
                raise ChartError(
                    f"K 线数据行应为「日期, 开, 高, 低, 收」：第 {lineno} 行「{line[:40]}」"
                )
            label = cells[0]
            open_ = _number(cells[1], f"第 {lineno} 行开盘价")
            high = _number(cells[2], f"第 {lineno} 行最高价")
            low = _number(cells[3], f"第 {lineno} 行最低价")
            close = _number(cells[4], f"第 {lineno} 行收盘价")
            if high < max(open_, close):
                raise ChartError(f"K 线最高价不能低于开盘价或收盘价：{label}（第 {lineno} 行）")
            if low > min(open_, close):
                raise ChartError(f"K 线最低价不能高于开盘价或收盘价：{label}（第 {lineno} 行）")
            candles.append({"label": label, "open": open_, "high": high, "low": low, "close": close})
        if len(candles) < 2:
            raise ChartError("图表至少需要两行数据（日期, 开, 高, 低, 收）")
        result["candles"] = candles
        result["labels"] = [item["label"] for item in candles]
        return result

    # ---- 其余类型：标签 + 一列或多列数值 ----
    names = _series_names(meta.get("series", ""))
    expected = len(names) if names else 1
    labels: list[str] = []
    columns: list[list[float]] = [[] for _ in range(expected)]
    for lineno, line in raw_rows:
        cells = _split_row(line)
        if not cells[0]:
            raise ChartError(f"图表第 {lineno} 行缺少标签：「{line[:40]}」")
        if len(cells) != expected + 1:
            if expected == 1:
                raise ChartError(
                    f"图表数据行应为「标签, 数值」：第 {lineno} 行「{line[:40]}」"
                    "（多序列请先写 series: 名称A, 名称B）"
                )
            raise ChartError(
                f"图表数据列数与 series 不一致：series 有 {expected} 个名称（{'、'.join(names)}），"
                f"第 {lineno} 行应有 {expected} 个数值，实际 {len(cells) - 1} 个：「{line[:40]}」"
            )
        labels.append(cells[0])
        for column in range(expected):
            columns[column].append(
                _number(cells[column + 1], f"第 {lineno} 行「{cells[0][:16]}」")
            )
    if len(labels) < 2:
        raise ChartError("图表至少需要两行数据（标签, 数值）")

    # 各类型的数值约束：成交量不能为负；净值（equity / drawdown 的输入）必须大于 0。
    if kind == "volume":
        for column, values in enumerate(columns):
            for index, value in enumerate(values):
                if value < 0:
                    raise ChartError(f"成交量不能为负：{labels[index]} = {value:g}")
    if kind in ("equity", "drawdown"):
        for values in columns:
            for index, value in enumerate(values):
                if value <= 0:
                    what = "净值" if kind == "equity" else "回撤图的净值"
                    raise ChartError(f"{what}必须大于 0：{labels[index]} = {value:g}")

    if kind == "dual":
        if not names:
            raise ChartError("双轴图（type: dual）需要先写 series: 名称A, 名称B，至少两个序列")
        if expected < 2:
            raise ChartError("双轴图（type: dual）至少需要两个序列")
        axis = _parse_axis(names, meta)
    else:
        axis = ["left"] * expected

    series: list[dict[str, Any]] = []
    for index, values in enumerate(columns):
        item: dict[str, Any] = {
            "name": names[index] if names else "",
            "values": values,
            "axis": axis[index],
        }
        if kind == "drawdown":
            item["drawdown"] = drawdown_values(values)
        series.append(item)
    result["series"] = series
    result["labels"] = labels
    return result


# ---------------------------------------------------------------------------
# 渲染：公共小工具
# ---------------------------------------------------------------------------


def _esc(value: object) -> str:
    """HTML 转义（含属性里的引号）；所有写入输出的文本都必须经过它。"""

    return html.escape(str(value), quote=True)


def _lang(lang: str) -> str:
    return "en" if str(lang or "").lower().startswith("en") else "zh"


def _chart_number(value: float) -> str:
    """旧版纵轴刻度格式，保持单序列折线/柱状图与旧版一致。"""

    if abs(value) < 1e-9:
        value = 0.0
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    if abs(value) >= 10:
        return f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _price_decimals(span: float, *, equity: bool = False) -> int:
    span = abs(span)
    if equity:
        if span >= 500:
            return 0
        if span >= 50:
            return 1
        if span >= 0.5:
            return 2
        if span >= 0.05:
            return 3
        return 4
    if span >= 1000:
        return 0
    if span >= 100:
        return 1
    if span >= 1:
        return 2
    if span >= 0.1:
        return 3
    if span >= 0.01:
        return 4
    return 5


def _format_price(value: float, span: float, *, equity: bool = False) -> str:
    """净值 / K 线价格刻度：按量级保留固定小数位，带千分位。"""

    decimals = _price_decimals(span, equity=equity)
    if abs(value) < 0.5 * 10 ** (-decimals):
        value = 0.0
    return f"{value:,.{decimals}f}"


def _percent_tick(value: float) -> str:
    """回撤纵轴刻度：百分比，去掉多余的 0。"""

    pct = value * 100.0
    if abs(pct) < 0.0005:
        pct = 0.0
    text = f"{pct:.2f}".rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    return text + "%"


def _series_colors(count: int) -> list[str]:
    """单序列跟随主题（currentColor）；多序列按调色板取色。"""

    if count <= 1:
        return ["currentColor"] * count
    return [PALETTE[index % len(PALETTE)] for index in range(count)]


def _padded_range(
    values: list[float], *, include_zero: bool = False, pad_ratio: float = 0.08
) -> tuple[float, float]:
    """计算纵轴范围；``include_zero`` 用于柱状图（零基线必须落在图内）。"""

    low, high = min(values), max(values)
    if include_zero:
        low = min(low, 0.0)
        high = max(high, 0.0)
        if high == 0.0 and low == 0.0:
            return 0.0, 1.0
    if high == low:
        pad = abs(high) * 0.1 or 1.0
        return low - pad, high + pad
    pad = (high - low) * pad_ratio
    if include_zero:
        high = high + pad if high > 0 else high
        low = low - pad if low < 0 else low
    else:
        low -= pad
        high += pad
    return low, high


def _make_y(low: float, high: float, top: float, plot_h: float) -> Callable[[float], float]:
    span = (high - low) or 1.0

    def y_of(value: float) -> float:
        return top + (high - value) / span * plot_h

    return y_of


def _grid_lines(parts: list[str], top: float, plot_h: float, left: float, right: float) -> None:
    for tick in range(5):
        y = top + plot_h * tick / 4.0
        parts.append(
            f'<line class="chart-grid" x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" '
            f'stroke="currentColor" stroke-opacity="0.14" stroke-width="1"/>'
        )


def _y_tick_labels(
    parts: list[str],
    low: float,
    high: float,
    top: float,
    plot_h: float,
    x: float,
    anchor: str,
    formatter: Callable[[float], str],
    *,
    cls: str = "y-tick",
) -> None:
    span = high - low
    for tick in range(5):
        value = high - span * tick / 4.0
        y = top + plot_h * tick / 4.0
        parts.append(
            f'<text class="{cls}" x="{x}" y="{y + 4:.1f}" text-anchor="{anchor}" font-size="11" '
            f'fill="currentColor" fill-opacity="0.68">{_esc(formatter(value))}</text>'
        )


def _x_baseline(parts: list[str], left: float, right: float, y: float) -> None:
    parts.append(
        f'<line class="chart-axis" x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" '
        f'stroke="currentColor" stroke-opacity="0.35" stroke-width="1"/>'
    )


def _char_width(char: str) -> float:
    """粗略估算 11px 字号下的字符宽度：CJK/全角按 11px，ASCII 按 6.2px。"""

    return 11.0 if ord(char) > 0x2E7F else 6.2


def _text_width(text: str) -> float:
    return sum(_char_width(char) for char in text)


def _truncate_label(text: str, max_px: float = 96.0) -> str:
    """横轴标签过长时截断并加省略号，避免相邻标签重叠。"""

    if _text_width(text) <= max_px:
        return text
    ellipsis_width = _char_width("…")
    kept: list[str] = []
    used = 0.0
    for char in text:
        width = _char_width(char)
        if used + width + ellipsis_width > max_px:
            break
        kept.append(char)
        used += width
    return "".join(kept) + "…"


def _x_tick_indices(count: int, max_labels: int) -> list[int]:
    """在 ``count`` 个数据点中挑出不超过 ``max_labels`` 个横轴刻度下标（含首尾）。"""

    if count <= max_labels:
        return list(range(count))
    step = max(1, math.ceil((count - 1) / max(1, max_labels - 1)))
    indices = list(range(0, count, step))
    last = count - 1
    if indices[-1] != last:
        if len(indices) > 1 and (last - indices[-1]) < step * 0.5:
            # 最后一个刻度离末点太近会重叠：用末点替换它，而不是硬塞进去。
            indices[-1] = last
        else:
            indices.append(last)
    return indices


def _x_ticks(
    parts: list[str],
    labels: list[str],
    xs: list[float],
    *,
    plot_w: float,
    y: float,
    max_px: float = 96.0,
) -> None:
    """横轴标签：先截断过长标签，再按可用宽度自动抽稀，保证首尾可见且不重叠。"""

    shown = [_truncate_label(label, max_px) for label in labels]
    widest = max((_text_width(text) for text in shown), default=1.0) or 1.0
    max_labels = max(2, int(plot_w // (widest + 18.0)))
    for index in _x_tick_indices(len(shown), max_labels):
        text = shown[index]
        x = xs[index]
        width = _text_width(text)
        anchor = "middle"
        if x - width / 2.0 < 2.0:
            # 贴到画布左边缘：改成左对齐，避免文字被裁掉。
            anchor = "start"
            x = max(2.0, x - width / 2.0)
        elif x + width / 2.0 > WIDTH - 2.0:
            anchor = "end"
            x = min(WIDTH - 2.0, x + width / 2.0)
        parts.append(
            f'<text class="x-tick" x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}" font-size="11" '
            f'fill="currentColor" fill-opacity="0.68">{_esc(text)}</text>'
        )


def _svg_open(title: str, strings: dict[str, str]) -> str:
    label = title or strings["chart"]
    return (
        f'<svg class="chart-svg" viewBox="0 0 {WIDTH} {HEIGHT}" '
        f'width="100%" role="img" aria-label="{_esc(label)}" preserveAspectRatio="xMidYMid meet">'
    )


def _legend(items: list[tuple[str, str]], language: str) -> str:
    """多序列图例：色块 + 名称，放在 SVG 外的普通 HTML 里（不额外占用 <rect> 计数）。"""

    if not items:
        return ""
    entries: list[str] = []
    for name, color in items:
        entries.append(
            '<li class="chart-legend-item" style="display:inline-flex;align-items:center;margin:0">'
            f'<span class="chart-legend-swatch" aria-hidden="true" style="display:inline-block;'
            f'width:10px;height:10px;border-radius:2px;margin-right:6px;flex:0 0 auto;'
            f'background:{color}"></span>'
            f'<span class="chart-legend-label">{_esc(name)}</span></li>'
        )
    return (
        '<ul class="chart-legend" style="display:flex;flex-wrap:wrap;gap:4px 16px;'
        'list-style:none;margin:8px 0 0;padding:0;font-size:12px;line-height:1.4">'
        + "".join(entries)
        + "</ul>"
    )


def _axis_caption(axis: str, unit: str, language: str, strings: dict[str, str]) -> str:
    label = strings["left_axis"] if axis == "left" else strings["right_axis"]
    if not unit:
        return label
    return f"{label}（{unit}）" if language == "zh" else f"{label} ({unit})"


def _axis_legend_name(name: str, axis: str, language: str) -> str:
    if language == "zh":
        return f"{name}（{'左轴' if axis == 'left' else '右轴'}）"
    return f"{name} ({'left axis' if axis == 'left' else 'right axis'})"


def _caption(data: dict[str, Any], strings: dict[str, str], language: str, *, dual: bool) -> str:
    """图注：标题 + 单位/币种/来源/截止日/口径/说明，全部转义。"""

    def pair(label: str, value: str) -> str:
        return f"{label}：{value}" if language == "zh" else f"{label}: {value}"

    bits: list[str] = []
    if data["unit"]:
        bits.append(pair(strings["unit"], data["unit"]))
    if dual and data["unit_right"]:
        bits.append(pair(strings["unit_right"], data["unit_right"]))
    if data["currency"]:
        bits.append(pair(strings["currency"], data["currency"]))
    if data["source"]:
        bits.append(pair(strings["source"], data["source"]))
    if data["as_of"]:
        bits.append(f'{strings["as_of"]} {data["as_of"]}')
    if data["method"]:
        bits.append(pair(strings["method"], data["method"]))
    if data["note"]:
        bits.append(pair(strings["note"], data["note"]))
    caption = " · ".join(_esc(bit) for bit in bits)
    title_html = f"<strong>{_esc(data['title'])}</strong>" if data["title"] else ""
    caption_html = f"<span>{caption}</span>" if caption else ""
    return f"<figcaption>{title_html}{caption_html}</figcaption>"


# ---------------------------------------------------------------------------
# 渲染：主入口
# ---------------------------------------------------------------------------


def render(spec: str, lang: str = "zh") -> str:
    """把 ``~~~chart`` 规格渲染成完整的 ``<figure class="chart-figure">`` HTML。

    ``lang`` 缺省为中文；传 ``"en"`` 时图注使用英文（与旧 ``build.chart_figure``
    在英文页面的行为一致）。规格错误抛出 ``ChartError``。
    """

    data = parse(spec)
    language = _lang(lang)
    strings = _STRINGS[language]
    kind = data["type"]
    labels: list[str] = data["labels"]
    count = len(labels)
    dual = kind == "dual"

    left = PLOT_LEFT
    right = PLOT_RIGHT_DUAL if dual else PLOT_RIGHT
    top = PLOT_TOP_DUAL if dual else PLOT_TOP
    plot_w = WIDTH - left - right
    plot_h = HEIGHT - top - PLOT_BOTTOM
    x_bottom = top + plot_h

    if kind in ("bar", "volume", "candlestick"):
        # 柱/蜡烛按槽位居中，两端不贴边。
        slot = plot_w / count
        xs = [left + slot * (index + 0.5) for index in range(count)]
    else:
        xs = [left + plot_w * index / (count - 1) for index in range(count)]

    parts: list[str] = ['<figure class="chart-figure">', _svg_open(data["title"], strings)]
    legend = ""

    if kind in ("line", "area", "equity"):
        series = data["series"]
        colors = _series_colors(len(series))
        low, high = _padded_range([value for item in series for value in item["values"]])
        y_of = _make_y(low, high, top, plot_h)
        _grid_lines(parts, top, plot_h, left, WIDTH - right)
        if kind == "equity":
            _y_tick_labels(
                parts, low, high, top, plot_h, left - 8, "end",
                lambda value: _format_price(value, high - low, equity=True),
            )
        else:
            _y_tick_labels(parts, low, high, top, plot_h, left - 8, "end", _chart_number)
        _x_baseline(parts, left, WIDTH - right, x_bottom)
        if kind == "equity":
            # 净值曲线：用第一条序列的起点画一条虚线基准，方便一眼看出累计盈亏。
            base = series[0]["values"][0]
            base_y = y_of(base)
            parts.append(
                f'<line class="chart-baseline" x1="{left}" y1="{base_y:.1f}" x2="{WIDTH - right}" '
                f'y2="{base_y:.1f}" stroke="currentColor" stroke-opacity="0.4" stroke-width="1" '
                f'stroke-dasharray="4 4"/>'
            )
            parts.append(
                f'<text class="chart-baseline-label" x="{WIDTH - right}" y="{base_y - 5:.1f}" '
                f'text-anchor="end" font-size="10" fill="currentColor" fill-opacity="0.62">'
                f'{_esc(strings["origin"])} {_esc(_format_price(base, high - low, equity=True))}</text>'
            )
        for index, item in enumerate(series):
            color = colors[index]
            points = [(xs[i], y_of(value)) for i, value in enumerate(item["values"])]
            if kind == "area":
                area = (
                    f"M {points[0][0]:.1f},{x_bottom:.1f} "
                    + " ".join(f"L {px:.1f},{py:.1f}" for px, py in points)
                    + f" L {points[-1][0]:.1f},{x_bottom:.1f} Z"
                )
                parts.append(
                    f'<path class="chart-area" d="{area}" fill="{color}" fill-opacity="0.18" stroke="none"/>'
                )
            polyline = " ".join(f"{px:.1f},{py:.1f}" for px, py in points)
            parts.append(
                f'<polyline class="chart-line" points="{polyline}" fill="none" stroke="{color}" '
                f'stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>'
            )
            for px, py in points:
                parts.append(
                    f'<circle class="chart-point" cx="{px:.1f}" cy="{py:.1f}" r="2.6" fill="{color}"/>'
                )
        if len(series) > 1:
            legend = _legend(
                [(item["name"], colors[index]) for index, item in enumerate(series)], language
            )

    elif kind in ("bar", "volume"):
        series = data["series"]
        colors = _series_colors(len(series))
        low, high = _padded_range(
            [value for item in series for value in item["values"]], include_zero=True
        )
        y_of = _make_y(low, high, top, plot_h)
        _grid_lines(parts, top, plot_h, left, WIDTH - right)
        _y_tick_labels(parts, low, high, top, plot_h, left - 8, "end", _chart_number)
        _x_baseline(parts, left, WIDTH - right, x_bottom)
        zero_y = y_of(0.0)
        if low < 0.0 < high:
            parts.append(
                f'<line class="chart-zero" x1="{left}" y1="{zero_y:.1f}" x2="{WIDTH - right}" '
                f'y2="{zero_y:.1f}" stroke="currentColor" stroke-opacity="0.45" stroke-width="1"/>'
            )
        slot = plot_w / count
        group_w = slot * 0.72
        bar_w = max(1.5, group_w / len(series))
        opacity = "0.55" if kind == "bar" else "0.45"
        for index, item in enumerate(series):
            color = colors[index]
            for i, value in enumerate(item["values"]):
                # 多序列时同一标签下的柱子并排成一组，组中心对齐槽位中心。
                center = xs[i] - group_w / 2.0 + bar_w * (index + 0.5)
                value_y = y_of(value)
                bar_top = min(value_y, zero_y)
                height = abs(zero_y - value_y)
                parts.append(
                    f'<rect class="chart-bar" x="{center - bar_w / 2.0:.1f}" y="{bar_top:.1f}" '
                    f'width="{bar_w:.1f}" height="{height:.1f}" fill="{color}" '
                    f'fill-opacity="{opacity}" rx="2"/>'
                )
        if len(series) > 1:
            legend = _legend(
                [(item["name"], colors[index]) for index, item in enumerate(series)], language
            )

    elif kind == "candlestick":
        candles = data["candles"]
        low, high = _padded_range(
            [item["low"] for item in candles] + [item["high"] for item in candles], pad_ratio=0.06
        )
        y_of = _make_y(low, high, top, plot_h)
        _grid_lines(parts, top, plot_h, left, WIDTH - right)
        _y_tick_labels(
            parts, low, high, top, plot_h, left - 8, "end",
            lambda value: _format_price(value, high - low, equity=False),
        )
        _x_baseline(parts, left, WIDTH - right, x_bottom)
        slot = plot_w / count
        body_w = max(2.0, min(slot * 0.62, 26.0))
        for index, item in enumerate(candles):
            cx = xs[index]
            rising = item["close"] >= item["open"]
            state = "up" if rising else "down"
            color = UP_COLOR if rising else DOWN_COLOR
            high_y = y_of(item["high"])
            low_y = y_of(item["low"])
            parts.append(
                f'<line class="chart-wick {state}" x1="{cx:.1f}" y1="{high_y:.1f}" x2="{cx:.1f}" '
                f'y2="{low_y:.1f}" stroke="{color}" stroke-width="1.3" stroke-linecap="round"/>'
            )
            body_top = y_of(max(item["open"], item["close"]))
            body_bottom = y_of(min(item["open"], item["close"]))
            height = body_bottom - body_top
            if height < 1.0:
                # 十字星 / 一字板：实体至少画 1px，避免完全看不见。
                body_top = (body_top + body_bottom) / 2.0 - 0.5
                height = 1.0
            parts.append(
                f'<rect class="chart-candle {state}" x="{cx - body_w / 2.0:.1f}" y="{body_top:.1f}" '
                f'width="{body_w:.1f}" height="{height:.1f}" fill="{color}" rx="0.8"/>'
            )
        legend = _legend([(strings["up"], UP_COLOR), (strings["down"], DOWN_COLOR)], language)

    elif kind == "drawdown":
        series = data["series"]
        colors = _series_colors(len(series))
        deepest = min(value for item in series for value in item["drawdown"])
        # 回撤恒 ≤ 0：顶线固定为 0%，底部至少留 1% 空间，保证「回撤为 0」时也画得出来。
        low = min(deepest * 1.12, -0.01)
        high = 0.0
        y_of = _make_y(low, high, top, plot_h)
        _grid_lines(parts, top, plot_h, left, WIDTH - right)
        _y_tick_labels(parts, low, high, top, plot_h, left - 8, "end", _percent_tick)
        _x_baseline(parts, left, WIDTH - right, x_bottom)
        zero_y = y_of(0.0)
        parts.append(
            f'<line class="chart-zero" x1="{left}" y1="{zero_y:.1f}" x2="{WIDTH - right}" '
            f'y2="{zero_y:.1f}" stroke="currentColor" stroke-opacity="0.45" stroke-width="1"/>'
        )
        for index, item in enumerate(series):
            color = colors[index]
            points = [(xs[i], y_of(value)) for i, value in enumerate(item["drawdown"])]
            area = (
                f"M {points[0][0]:.1f},{zero_y:.1f} "
                + " ".join(f"L {px:.1f},{py:.1f}" for px, py in points)
                + f" L {points[-1][0]:.1f},{zero_y:.1f} Z"
            )
            parts.append(
                f'<path class="chart-drawdown-area" d="{area}" fill="{color}" fill-opacity="0.24" stroke="none"/>'
            )
            polyline = " ".join(f"{px:.1f},{py:.1f}" for px, py in points)
            parts.append(
                f'<polyline class="chart-drawdown-line" points="{polyline}" fill="none" stroke="{color}" '
                f'stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>'
            )
            for px, py in points:
                parts.append(
                    f'<circle class="chart-point" cx="{px:.1f}" cy="{py:.1f}" r="2.2" fill="{color}"/>'
                )
        if len(series) > 1:
            legend = _legend(
                [(item["name"], colors[index]) for index, item in enumerate(series)], language
            )

    else:  # dual：左右轴各自独立缩放，刻度分别标注
        series = data["series"]
        colors = _series_colors(len(series))
        left_series = [item for item in series if item["axis"] == "left"]
        right_series = [item for item in series if item["axis"] == "right"]
        low_l, high_l = _padded_range([value for item in left_series for value in item["values"]])
        low_r, high_r = _padded_range([value for item in right_series for value in item["values"]])
        y_left = _make_y(low_l, high_l, top, plot_h)
        y_right = _make_y(low_r, high_r, top, plot_h)
        _grid_lines(parts, top, plot_h, left, WIDTH - right)
        _y_tick_labels(parts, low_l, high_l, top, plot_h, left - 8, "end", _chart_number)
        _y_tick_labels(
            parts, low_r, high_r, top, plot_h, WIDTH - right + 8, "start", _chart_number,
            cls="y-tick y-tick-right",
        )
        _x_baseline(parts, left, WIDTH - right, x_bottom)
        left_caption = _axis_caption("left", data["unit"], language, strings)
        right_caption = _axis_caption("right", data["unit_right"], language, strings)
        parts.append(
            f'<text class="axis-caption axis-caption-left" x="{left}" y="14" font-size="11" '
            f'fill="currentColor" fill-opacity="0.72">{_esc(left_caption)}</text>'
        )
        parts.append(
            f'<text class="axis-caption axis-caption-right" x="{WIDTH - right}" y="14" text-anchor="end" '
            f'font-size="11" fill="currentColor" fill-opacity="0.72">{_esc(right_caption)}</text>'
        )
        for index, item in enumerate(series):
            color = colors[index]
            y_of = y_left if item["axis"] == "left" else y_right
            points = [(xs[i], y_of(value)) for i, value in enumerate(item["values"])]
            polyline = " ".join(f"{px:.1f},{py:.1f}" for px, py in points)
            parts.append(
                f'<polyline class="chart-line" points="{polyline}" fill="none" stroke="{color}" '
                f'stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>'
            )
            for px, py in points:
                parts.append(
                    f'<circle class="chart-point" cx="{px:.1f}" cy="{py:.1f}" r="2.6" fill="{color}"/>'
                )
        legend = _legend(
            [
                (_axis_legend_name(item["name"], item["axis"], language), colors[index])
                for index, item in enumerate(series)
            ],
            language,
        )

    _x_ticks(parts, labels, xs, plot_w=plot_w, y=HEIGHT - 22)

    parts.append("</svg>")
    if legend:
        parts.append(legend)
    parts.append(_caption(data, strings, language, dual=dual))
    parts.append("</figure>")
    return "".join(parts)
