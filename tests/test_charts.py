"""图表引擎 charts.py 的单元测试。

覆盖：旧版 ~~~chart 向后兼容（line/bar/数据截至/至少两行/非法输入）、多序列、
双轴、K 线、成交量、回撤、净值、面积、单位/币种/图例/口径、横轴抽稀与截断、
HTML 转义与结构合法性（整段输出可按 XML 解析）。
"""

from __future__ import annotations

import re
import unittest
import xml.etree.ElementTree as ET

import charts

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
X_TICK_RE = re.compile(r'<text class="x-tick"[^>]*>([^<]*)</text>')
Y_TICK_RE = re.compile(r'<text class="y-tick"[^>]*>([^<]*)</text>')
Y_TICK_RIGHT_RE = re.compile(r'<text class="y-tick y-tick-right"[^>]*>([^<]*)</text>')
LEGEND_RE = re.compile(r'<ul class="chart-legend".*?</ul>', re.DOTALL)
CAPTION_RE = re.compile(r"<figcaption>.*?</figcaption>", re.DOTALL)


def render(spec: str, **kwargs) -> str:
    return charts.render(spec, **kwargs)


def figcaption_of(html: str) -> str:
    match = CAPTION_RE.search(html)
    assert match is not None, "输出里没有 <figcaption>"
    return match.group(0)


def legend_of(html: str) -> str:
    match = LEGEND_RE.search(html)
    assert match is not None, "输出里没有图例"
    return match.group(0)


class ChartTestCase(unittest.TestCase):
    """公共断言：所有错误都必须是 ChartError，且消息是中文。"""

    def assert_chart_error(self, spec: str, *fragments: str) -> str:
        with self.assertRaises(charts.ChartError) as ctx:
            charts.render(spec)
        message = str(ctx.exception)
        self.assertRegex(message, CJK_RE, f"错误消息应为中文：{message!r}")
        for fragment in fragments:
            self.assertIn(fragment, message)
        return message


# ---------------------------------------------------------------------------
# 一、旧版 ~~~chart 向后兼容
# ---------------------------------------------------------------------------


class LegacyCompatibilityTests(ChartTestCase):
    def test_line_legacy_contract(self):
        spec = "title: 收盘\nunit: 点\nsource: 中证\ntype: line\nA, 1\nB, 3\nC, 2"
        html = render(spec)
        self.assertTrue(html.startswith('<figure class="chart-figure">'))
        self.assertTrue(html.endswith("</figure>"))
        self.assertIn("<svg", html)
        self.assertIn('viewBox="0 0 720 300"', html)
        self.assertIn('width="100%"', html)
        self.assertIn('role="img"', html)
        self.assertIn('aria-label="收盘"', html)
        self.assertIn("polyline", html)
        self.assertEqual(html.count("<polyline"), 1)
        self.assertEqual(html.count("<circle"), 3)  # 每个点一个 circle
        self.assertNotIn("<script", html)
        self.assertNotIn("<rect", html)
        # 旧版三行数据：三个横轴标签全部显示
        self.assertEqual(X_TICK_RE.findall(html), ["A", "B", "C"])

    def test_bar_legacy_contract(self):
        bar = render("type: bar\nA, 1\nB, 3")
        self.assertEqual(bar.count("<rect"), 2)  # 每个数据一个 rect
        self.assertNotIn("<polyline", bar)
        self.assertNotIn("<circle", bar)
        five = render("type: bar\nA, 1\nB, 3\nC, 2\nD, 4\nE, 5")
        self.assertEqual(five.count("<rect"), 5)

    def test_as_of_caption(self):
        html = render("type: line\nas_of: 2026-12-31\nA, 1\nB, 2")
        self.assertIn("数据截至 2026-12-31", figcaption_of(html))
        plain = render("type: line\nA, 1\nB, 2")
        self.assertNotIn("数据截至", plain)

    def test_caption_carries_title_unit_source_note(self):
        spec = (
            "title: 收盘\nunit: 点\nsource: 中证\nnote: 仅作研究记录\n"
            "type: line\nA, 1\nB, 3"
        )
        caption = figcaption_of(render(spec))
        self.assertIn("<strong>收盘</strong>", caption)
        self.assertIn("单位：点", caption)
        self.assertIn("来源：中证", caption)
        self.assertIn("说明：仅作研究记录", caption)

    def test_tab_and_fullwidth_comma_rows(self):
        tabbed = render("type: bar\nA\t1\nB\t3")
        self.assertEqual(tabbed.count("<rect"), 2)
        wide = render("type: line\n甲，1\n乙，3")
        self.assertEqual(wide.count("<circle"), 2)
        self.assertIn("甲", wide)
        self.assertIn("乙", wide)

    def test_type_defaults_to_line(self):
        html = render("title: 缺省类型\nA, 1\nB, 2")
        self.assertIn("<polyline", html)
        self.assertEqual(html.count("<circle"), 2)

    def test_parse_returns_plain_structure(self):
        data = charts.parse("title: 收盘\nunit: 点\ntype: line\nA, 1\nB, 3\nC, 2")
        self.assertEqual(data["type"], "line")
        self.assertEqual(data["title"], "收盘")
        self.assertEqual(data["unit"], "点")
        self.assertEqual(data["labels"], ["A", "B", "C"])
        self.assertEqual(len(data["series"]), 1)
        self.assertEqual(data["series"][0]["values"], [1.0, 3.0, 2.0])
        self.assertEqual(data["series"][0]["axis"], "left")
        self.assertEqual(data["candles"], [])

    def test_two_rows_minimum(self):
        self.assert_chart_error("type: line\nA, 1", "两行")
        self.assert_chart_error("type: bar\nA, 1", "两行")
        self.assert_chart_error("title: 只有配置\ntype: line", "数据")

    def test_empty_and_whitespace_spec(self):
        self.assert_chart_error("", "数据")
        self.assert_chart_error("   \n\n  ", "数据")
        self.assert_chart_error("title: 空\ntype: bar\n\n", "数据")

    def test_unknown_type(self):
        message = self.assert_chart_error("type: pie\nA, 1\nB, 2", "pie")
        self.assertIn("type", message)
        self.assertIn("line", message)  # 错误消息列出可用类型

    def test_chart_error_is_value_error(self):
        self.assertTrue(issubclass(charts.ChartError, ValueError))
        with self.assertRaises(ValueError):
            charts.parse("type: line\nA, 1")


# ---------------------------------------------------------------------------
# 二、错误输入：数值、配置、行长度
# ---------------------------------------------------------------------------


class ValidationTests(ChartTestCase):
    def test_invalid_numbers(self):
        self.assert_chart_error("type: line\nA, 1\nB, abc", "无法识别")
        self.assert_chart_error("type: line\nA, 1\nB, 12x", "无法识别")
        self.assert_chart_error("type: line\nA, 1\nB, ", "无法识别")
        self.assert_chart_error("type: bar\nA, 1\nB, nan", "NaN")
        self.assert_chart_error("type: bar\nA, 1\nB, inf", "NaN")
        self.assert_chart_error("type: bar\nA, 1\nB, -inf", "NaN")

    def test_non_text_spec(self):
        with self.assertRaises(charts.ChartError) as ctx:
            charts.parse(None)  # type: ignore[arg-type]
        self.assertRegex(str(ctx.exception), CJK_RE)

    def test_unknown_header_key(self):
        message = self.assert_chart_error("titel: 笔误\ntype: line\nA, 1\nB, 2", "titel")
        self.assertIn("未知配置项", message)

    def test_row_length_mismatch(self):
        # 没写 series 却给三列
        self.assert_chart_error("type: line\nA, 1, 2\nB, 3, 4", "标签, 数值", "series")
        # series 两列但数据只有一列
        self.assert_chart_error("type: line\nseries: A, B\nX, 1\nY, 2", "列数")
        # 某一行多给一列
        self.assert_chart_error(
            "type: line\nseries: A, B\nX, 1, 2\nY, 3, 4, 5", "列数", "第 4 行"
        )
        # 行长度前后不一致
        self.assert_chart_error("type: bar\nX, 1\nY, 2, 3", "标签, 数值")

    def test_missing_label(self):
        self.assert_chart_error("type: line\n, 1\nB, 2", "缺少标签")
        self.assert_chart_error("type: line\nA, 1\n , 2", "缺少标签")

    def test_series_name_errors(self):
        self.assert_chart_error("type: line\nseries: A, \nX, 1\nY, 2", "不能为空")
        self.assert_chart_error("type: line\nseries: A, A\nX, 1, 2\nY, 3, 4", "重复")

    def test_dual_only_options_rejected_on_single_axis(self):
        self.assert_chart_error("type: line\nright: B\nseries: A, B\nX, 1, 2\nY, 3, 4", "dual")
        self.assert_chart_error(
            "type: line\naxis: A=left\nseries: A, B\nX, 1, 2\nY, 3, 4", "dual"
        )
        self.assert_chart_error("type: line\nunit_right: 亿元\nA, 1\nB, 2", "unit_right")

    def test_error_messages_are_chinese(self):
        bad_specs = [
            "type: line\nA, x\nB, 2",
            "type: pie\nA, 1\nB, 2",
            "type: line\nA, 1",
            "type: line\nfoo: bar\nA, 1\nB, 2",
            "type: line\nA, 1, 2\nB, 3, 4",
        ]
        for spec in bad_specs:
            with self.subTest(spec=spec):
                self.assert_chart_error(spec)


# ---------------------------------------------------------------------------
# 三、多序列、图例
# ---------------------------------------------------------------------------


class MultiSeriesTests(ChartTestCase):
    SPEC = (
        "type: line\ntitle: 双序列\n"
        "series: 沪深300, 中证500\n"
        "2026-12-29, 10, 20\n2026-12-30, 12, 18\n2026-12-31, 11, 25"
    )

    def test_multi_series_line(self):
        data = charts.parse(self.SPEC)
        self.assertEqual([item["name"] for item in data["series"]], ["沪深300", "中证500"])
        self.assertEqual(data["series"][0]["values"], [10.0, 12.0, 11.0])
        self.assertEqual(data["series"][1]["values"], [20.0, 18.0, 25.0])
        html = render(self.SPEC)
        self.assertEqual(html.count("<polyline"), 2)
        self.assertEqual(html.count("<circle"), 6)  # 3 点 × 2 序列
        legend = legend_of(html)
        self.assertEqual(legend.count('class="chart-legend-item"'), 2)
        self.assertEqual(legend.count("chart-legend-swatch"), 2)
        self.assertIn("沪深300", legend)
        self.assertIn("中证500", legend)
        self.assertIn(charts.PALETTE[0], legend)
        self.assertIn(charts.PALETTE[1], legend)
        # 两条折线用不同颜色，不再跟随主题色
        strokes = re.findall(r'<polyline class="chart-line"[^>]*stroke="([^"]+)"', html)
        self.assertEqual(strokes, [charts.PALETTE[0], charts.PALETTE[1]])

    def test_pipe_and_fullwidth_series_separators(self):
        for separator in (" | ", "｜", "，", ","):
            with self.subTest(separator=separator):
                spec = (
                    "type: line\nseries: 甲" + separator + "乙\n"
                    "X, 1, 2\nY, 3, 4"
                )
                data = charts.parse(spec)
                self.assertEqual([item["name"] for item in data["series"]], ["甲", "乙"])
                html = render(spec)
                self.assertEqual(html.count("<polyline"), 2)
                self.assertIn("甲", legend_of(html))
                self.assertIn("乙", legend_of(html))

    def test_single_named_series_has_no_legend(self):
        html = render("type: line\nseries: 收盘\nA, 1\nB, 2")
        self.assertNotIn("chart-legend", html)
        self.assertEqual(html.count("<polyline"), 1)
        self.assertIn('stroke="currentColor"', html)

    def test_multi_series_bar_groups(self):
        html = render("type: bar\nseries: 甲, 乙\nX, 1, 2\nY, 3, 4\nZ, 5, 6")
        self.assertEqual(html.count("<rect"), 6)  # 3 标签 × 2 序列
        self.assertIn("chart-legend", html)
        legend = legend_of(html)
        self.assertEqual(legend.count('class="chart-legend-item"'), 2)
        # 图例色块在 SVG 外，不增加 <rect> 计数
        self.assertEqual(html.count("<rect"), 6)

    def test_multi_series_area_and_equity(self):
        area = render("type: area\nseries: 甲, 乙\nX, 1, 2\nY, 3, 4")
        self.assertEqual(area.count('class="chart-area"'), 2)
        self.assertEqual(area.count("<polyline"), 2)
        self.assertEqual(area.count("<circle"), 4)
        self.assertIn("chart-legend", area)

        equity = render("type: equity\nseries: 策略, 基准\nX, 1.00, 1.00\nY, 1.05, 1.02\nZ, 1.10, 1.04")
        self.assertEqual(equity.count("<polyline"), 2)
        self.assertEqual(equity.count('class="chart-baseline"'), 1)
        self.assertIn("chart-legend", equity)
        self.assertIn("策略", legend_of(equity))


# ---------------------------------------------------------------------------
# 四、双轴
# ---------------------------------------------------------------------------


class DualAxisTests(ChartTestCase):
    SPEC = (
        "type: dual\ntitle: 量价\nunit: 点\nunit_right: 亿元\n"
        "series: 收盘, 成交额\nright: 成交额\n"
        "A, 10, 100\nB, 20, 200\nC, 15, 150"
    )

    def test_explicit_right_series(self):
        data = charts.parse(self.SPEC)
        self.assertEqual([item["axis"] for item in data["series"]], ["left", "right"])
        html = render(self.SPEC)
        self.assertEqual(html.count("<polyline"), 2)
        self.assertEqual(html.count("<circle"), 6)

    def test_axes_have_separate_ticks(self):
        html = render(self.SPEC)
        left = Y_TICK_RE.findall(html)
        right = Y_TICK_RIGHT_RE.findall(html)
        self.assertEqual(len(left), 5)
        self.assertEqual(len(right), 5)
        # 左轴按 10~20 缩放（9.2~20.8），右轴按 100~200 缩放（92~208），互不影响
        self.assertEqual(left[0], "20.8")
        self.assertEqual(left[-1], "9.2")
        self.assertEqual(right[0], "208")
        self.assertEqual(right[-1], "92")
        self.assertNotEqual(left, right)

    def test_axis_captions_and_legend(self):
        html = render(self.SPEC)
        self.assertIn("axis-caption-left", html)
        self.assertIn("axis-caption-right", html)
        self.assertIn("左轴（点）", html)
        self.assertIn("右轴（亿元）", html)
        legend = legend_of(html)
        self.assertIn("收盘（左轴）", legend)
        self.assertIn("成交额（右轴）", legend)
        self.assertEqual(legend.count('class="chart-legend-item"'), 2)
        caption = figcaption_of(html)
        self.assertIn("单位：点", caption)
        self.assertIn("右轴单位：亿元", caption)

    def test_default_assignment_first_left_rest_right(self):
        spec = "type: dual\nseries: A, B, C\nX, 1, 10, 100\nY, 2, 20, 200"
        data = charts.parse(spec)
        self.assertEqual([item["axis"] for item in data["series"]], ["left", "right", "right"])
        html = render(spec)
        self.assertEqual(len(Y_TICK_RIGHT_RE.findall(html)), 5)
        self.assertEqual(html.count("<polyline"), 3)

    def test_axis_name_equals_side(self):
        spec = (
            "type: dual\nseries: 收盘, 成交额\naxis: 收盘=left, 成交额=right\n"
            "A, 10, 100\nB, 20, 200"
        )
        data = charts.parse(spec)
        self.assertEqual([item["axis"] for item in data["series"]], ["left", "right"])
        self.assertIn("成交额（右轴）", legend_of(render(spec)))

    def test_axis_positional(self):
        spec = (
            "type: dual\nseries: 收盘, 成交额\naxis: left, right\n"
            "A, 10, 100\nB, 20, 200"
        )
        self.assertEqual([s["axis"] for s in charts.parse(spec)["series"]], ["left", "right"])

    def test_axis_shorthand_right(self):
        spec = "type: dual\nseries: 收盘, 成交额\naxis: right\nA, 10, 100\nB, 20, 200"
        self.assertEqual([s["axis"] for s in charts.parse(spec)["series"]], ["left", "right"])

    def test_right_can_flip_first_series(self):
        spec = (
            "type: dual\nseries: 成交额, 收盘\nright: 成交额\n"
            "A, 100, 10\nB, 200, 20"
        )
        data = charts.parse(spec)
        self.assertEqual([item["axis"] for item in data["series"]], ["right", "left"])
        legend = legend_of(render(spec))
        self.assertIn("成交额（右轴）", legend)
        self.assertIn("收盘（左轴）", legend)

    def test_dual_errors(self):
        self.assert_chart_error(
            "type: dual\nseries: A, B\nright: C\nX, 1, 2\nY, 3, 4", "right", "C"
        )
        self.assert_chart_error(
            "type: dual\nseries: A, B\naxis: C=right\nX, 1, 2\nY, 3, 4", "axis", "C"
        )
        self.assert_chart_error(
            "type: dual\nseries: A, B\naxis: A=up\nX, 1, 2\nY, 3, 4", "left", "right"
        )
        self.assert_chart_error(
            "type: dual\nseries: A, B\naxis: left\nX, 1, 2\nY, 3, 4", "axis"
        )
        self.assert_chart_error(
            "type: dual\nseries: A, B\naxis: A=left, right\nX, 1, 2\nY, 3, 4", "axis"
        )
        # 所有序列都在右轴：缺左轴
        self.assert_chart_error(
            "type: dual\nseries: A, B\nright: A, B\nX, 1, 2\nY, 3, 4", "左轴"
        )
        # 所有序列都在左轴：缺右轴
        self.assert_chart_error(
            "type: dual\nseries: A, B\naxis: A=left, B=left\nX, 1, 2\nY, 3, 4", "右轴"
        )
        # 双轴必须写 series 且至少两个序列
        self.assert_chart_error("type: dual\nX, 1\nY, 2", "series")
        self.assert_chart_error("type: dual\nseries: 只有一列\nX, 1\nY, 2", "两个")
        # 双轴数据列数不匹配
        self.assert_chart_error(
            "type: dual\nseries: A, B\nX, 1\nY, 2", "列数"
        )

    def test_dual_axis_error_messages_are_chinese(self):
        self.assert_chart_error("type: dual\nseries: A, B\nright: Z\nX, 1, 2\nY, 3, 4")


# ---------------------------------------------------------------------------
# 五、K 线、成交量、回撤、净值、面积
# ---------------------------------------------------------------------------


class CandlestickTests(ChartTestCase):
    SPEC = (
        "type: candlestick\ntitle: K线\nunit: 元\n"
        "2026-12-29, 10, 12, 9, 11\n"      # 收 11 > 开 10 → up
        "2026-12-30, 11, 11.5, 10, 10.2\n"  # 收 10.2 < 开 11 → down
        "2026-12-31, 10.2, 10.8, 10.0, 10.2"  # 平盘 → up
    )

    def test_parse_ohlc(self):
        data = charts.parse(self.SPEC)
        self.assertEqual(data["type"], "candlestick")
        self.assertEqual(len(data["candles"]), 3)
        first = data["candles"][0]
        self.assertEqual(
            (first["label"], first["open"], first["high"], first["low"], first["close"]),
            ("2026-12-29", 10.0, 12.0, 9.0, 11.0),
        )
        self.assertEqual(data["labels"], ["2026-12-29", "2026-12-30", "2026-12-31"])
        self.assertEqual(data["series"], [])

    def test_bodies_wicks_and_colors(self):
        html = render(self.SPEC)
        self.assertEqual(html.count('class="chart-candle up"'), 2)
        self.assertEqual(html.count('class="chart-candle down"'), 1)
        self.assertEqual(html.count('class="chart-wick up"'), 2)
        self.assertEqual(html.count('class="chart-wick down"'), 1)
        self.assertEqual(html.count("<rect"), 3)  # 每根 K 线一个实体
        self.assertEqual(html.count("<line class=\"chart-wick"), 3)  # 每根 K 线一条影线
        self.assertIn("var(--chart-up", html)
        self.assertIn("var(--chart-down", html)
        legend = legend_of(html)
        self.assertIn("涨", legend)
        self.assertIn("跌", legend)
        self.assertEqual(legend.count('class="chart-legend-item"'), 2)
        self.assertIn("单位：元", figcaption_of(html))

    def test_invalid_ohlc(self):
        # 最高价低于收盘价
        self.assert_chart_error(
            "type: candlestick\n2026-12-29, 10, 10.5, 9, 11\n2026-12-30, 10, 12, 9, 11", "最高价"
        )
        # 最高价低于开盘价
        self.assert_chart_error(
            "type: candlestick\n2026-12-29, 12, 11.5, 9, 11\n2026-12-30, 10, 12, 9, 11", "最高价"
        )
        # 最低价高于开盘价
        self.assert_chart_error(
            "type: candlestick\n2026-12-29, 10, 12, 10.5, 11\n2026-12-30, 10, 12, 9, 11", "最低价"
        )
        # 最低价高于收盘价
        self.assert_chart_error(
            "type: candlestick\n2026-12-29, 10, 12, 9.8, 9.5\n2026-12-30, 10, 12, 9.8, 9.9", "最低价"
        )

    def test_candlestick_row_errors(self):
        self.assert_chart_error("type: candlestick\n2026-12-29, 10, 11\n2026-12-30, 10, 12, 9, 11", "开, 高, 低, 收")
        self.assert_chart_error(
            "type: candlestick\n2026-12-29, 10, 12, 9, 11\n2026-12-30, 10, 12, 9", "开, 高, 低, 收"
        )
        self.assert_chart_error(
            "type: candlestick\n2026-12-29, 10, 12, 9, 11\n2026-12-30, 10, x, 9, 11", "无法识别"
        )
        self.assert_chart_error(
            "type: candlestick\n2026-12-29, 10, nan, 9, 11\n2026-12-30, 10, 12, 9, 11", "NaN"
        )
        self.assert_chart_error(
            "type: candlestick\n, 10, 12, 9, 11\n2026-12-30, 10, 12, 9, 11", "开, 高, 低, 收"
        )
        self.assert_chart_error("type: candlestick\n2026-12-29, 10, 12, 9, 11", "两行")
        self.assert_chart_error(
            "type: candlestick\nseries: A, B\n2026-12-29, 10, 12, 9, 11\n2026-12-30, 10, 12, 9, 11",
            "series",
        )

    def test_price_ticks_have_decimals(self):
        html = render(self.SPEC)
        ticks = Y_TICK_RE.findall(html)
        self.assertEqual(len(ticks), 5)
        self.assertTrue(all(re.fullmatch(r"-?[\d,]+\.\d{2}", tick) for tick in ticks), ticks)


class VolumeTests(ChartTestCase):
    def test_volume_bars(self):
        html = render("type: volume\ntitle: 成交量\nunit: 亿股\nA, 100\nB, 200\nC, 50")
        self.assertEqual(html.count("<rect"), 3)
        self.assertEqual(html.count('class="chart-bar"'), 3)
        self.assertNotIn("<polyline", html)
        self.assertIn("单位：亿股", figcaption_of(html))
        data = charts.parse("type: volume\nA, 100\nB, 200\nC, 50")
        self.assertEqual(data["series"][0]["values"], [100.0, 200.0, 50.0])

    def test_zero_volume_is_allowed(self):
        html = render("type: volume\nA, 0\nB, 0")
        self.assertEqual(html.count("<rect"), 2)

    def test_negative_volume_rejected(self):
        self.assert_chart_error("type: volume\nA, 100\nB, -5", "成交量", "不能为负")


class DrawdownTests(ChartTestCase):
    SPEC = "type: drawdown\ntitle: 回撤\nA, 1.0\nB, 1.2\nC, 0.9\nD, 1.1"

    def test_drawdown_values(self):
        expected = [0.0, 0.0, 0.9 / 1.2 - 1, 1.1 / 1.2 - 1]  # 回撤 ≤ 0：净值 / 历史峰值 − 1
        for got, want in zip(charts.drawdown_values([1.0, 1.2, 0.9, 1.1]), expected):
            self.assertAlmostEqual(got, want, places=12)
        data = charts.parse(self.SPEC)
        self.assertEqual(len(data["series"]), 1)
        for got, want in zip(data["series"][0]["drawdown"], expected):
            self.assertAlmostEqual(got, want, places=12)
        # 原始净值仍然保留在 values 里
        self.assertEqual(data["series"][0]["values"], [1.0, 1.2, 0.9, 1.1])

    def test_drawdown_area_and_percent_axis(self):
        html = render(self.SPEC)
        self.assertIn("chart-drawdown-area", html)
        self.assertIn("chart-drawdown-line", html)
        self.assertIn("<polyline", html)
        self.assertEqual(html.count("<circle"), 4)
        self.assertEqual(html.count('class="chart-drawdown-area"'), 1)
        ticks = Y_TICK_RE.findall(html)
        self.assertEqual(ticks, ["0%", "-7%", "-14%", "-21%", "-28%"])
        self.assertTrue(all(tick.endswith("%") for tick in ticks))

    def test_zero_drawdown_renders(self):
        spec = "type: drawdown\nA, 1.0\nB, 1.0\nC, 1.0"
        data = charts.parse(spec)
        self.assertEqual(data["series"][0]["drawdown"], [0.0, 0.0, 0.0])
        html = render(spec)
        self.assertIn("chart-drawdown-area", html)
        self.assertEqual(html.count("<circle"), 3)
        ticks = Y_TICK_RE.findall(html)
        self.assertEqual(ticks, ["0%", "-0.25%", "-0.5%", "-0.75%", "-1%"])

    def test_drawdown_requires_positive_nav(self):
        self.assert_chart_error("type: drawdown\nA, 1.0\nB, 0\nC, 1.0", "净值", "大于 0")
        self.assert_chart_error("type: drawdown\nA, 1.0\nB, -0.2", "净值", "大于 0")

    def test_multi_series_drawdown(self):
        spec = (
            "type: drawdown\nseries: 策略, 基准\n"
            "A, 1.0, 1.0\nB, 1.2, 1.1\nC, 0.9, 1.0\nD, 1.1, 1.05"
        )
        html = render(spec)
        self.assertEqual(html.count('class="chart-drawdown-area"'), 2)
        self.assertEqual(html.count("<polyline"), 2)
        self.assertEqual(html.count("<circle"), 8)
        legend = legend_of(html)
        self.assertIn("策略", legend)
        self.assertIn("基准", legend)


class EquityAndAreaTests(ChartTestCase):
    def test_equity_curve_with_origin_baseline(self):
        spec = "type: equity\ntitle: 净值\nA, 1.00\nB, 1.05\nC, 1.10"
        data = charts.parse(spec)
        self.assertEqual(data["series"][0]["values"], [1.0, 1.05, 1.1])
        html = render(spec)
        self.assertIn("<polyline", html)
        self.assertEqual(html.count("<circle"), 3)
        self.assertEqual(html.count('class="chart-baseline"'), 1)
        self.assertIn("chart-baseline-label", html)
        self.assertIn("起点 1.000", html)
        self.assertEqual(html.count("<rect"), 0)

    def test_equity_requires_positive_nav(self):
        self.assert_chart_error("type: equity\nA, 1.0\nB, 0.0", "净值", "大于 0")
        self.assert_chart_error("type: equity\nA, 1.0\nB, -1.0", "净值", "大于 0")

    def test_area_chart(self):
        html = render("type: area\ntitle: 面积\nA, 1\nB, 3\nC, 2")
        self.assertEqual(html.count('class="chart-area"'), 1)
        self.assertIn('fill-opacity="0.18"', html)
        self.assertEqual(html.count("<polyline"), 1)
        self.assertEqual(html.count("<circle"), 3)
        # 单序列面积图跟随主题色
        self.assertIn('fill="currentColor" fill-opacity="0.18"', html)

    def test_negative_values_on_line_and_bar(self):
        line = render("type: line\nA, -2\nB, 3\nC, 0")
        self.assertEqual(line.count("<circle"), 3)
        bar = render("type: bar\nA, -2\nB, 3")
        self.assertEqual(bar.count("<rect"), 2)
        self.assertIn("chart-zero", bar)  # 跨零时画零轴
        self.assertEqual(charts.parse("type: line\nA, 1e2\nB, -2.5")["series"][0]["values"], [100.0, -2.5])


# ---------------------------------------------------------------------------
# 六、图注：单位、币种、口径、来源、截止日
# ---------------------------------------------------------------------------


class CaptionTests(ChartTestCase):
    def test_currency_unit_method_as_of(self):
        spec = (
            "title: 社融增量\nunit: 亿元\ncurrency: CNY\nsource: 中国人民银行\n"
            "as_of: 2026-12-31\nmethod: 月度增量，未经季节调整\nnote: 仅作研究记录\n"
            "type: bar\n1 月, 5\n2 月, 6"
        )
        caption = figcaption_of(render(spec))
        for text in (
            "单位：亿元",
            "币种：CNY",
            "来源：中国人民银行",
            "数据截至 2026-12-31",
            "口径：月度增量，未经季节调整",
            "说明：仅作研究记录",
        ):
            self.assertIn(text, caption)

    def test_caption_only_contains_present_fields(self):
        caption = figcaption_of(render("type: line\nA, 1\nB, 2"))
        for text in ("单位", "币种", "来源", "数据截至", "口径", "说明"):
            self.assertNotIn(text, caption)
        self.assertNotIn("<strong>", caption)

    def test_escaping_in_title_caption_and_aria(self):
        spec = (
            'title: A & B <b>"x"</b>\nunit: 亿元\ncurrency: CNY\n'
            "source: 来源 & <i>s</i>\nas_of: 2026-12-31\n"
            "method: 口径 <u>m</u>\nnote: 说明 <script>alert(1)</script>\n"
            "type: line\n甲, 1\n乙, 2"
        )
        html = render(spec)
        self.assertNotIn("<script", html)
        self.assertNotIn("<b>", html)
        self.assertNotIn("<i>", html)
        self.assertNotIn("<u>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("A &amp; B", html)
        self.assertIn('aria-label="A &amp; B &lt;b&gt;&quot;x&quot;&lt;/b&gt;"', html)
        caption = figcaption_of(html)
        self.assertIn("<strong>A &amp; B &lt;b&gt;&quot;x&quot;&lt;/b&gt;</strong>", caption)
        self.assertIn("单位：亿元", caption)
        self.assertIn("币种：CNY", caption)
        self.assertIn("来源：来源 &amp; &lt;i&gt;s&lt;/i&gt;", caption)
        self.assertIn("数据截至 2026-12-31", caption)
        self.assertIn("口径：口径 &lt;u&gt;m&lt;/u&gt;", caption)
        self.assertIn("说明：说明 &lt;script&gt;alert(1)&lt;/script&gt;", caption)
        ET.fromstring(html)  # 转义后仍是结构合法的 HTML

    def test_escaping_in_labels_and_series_names(self):
        spec = (
            "type: line\ntitle: 注入测试\nseries: <svg onload=alert(1)>, A&B\n"
            '<img src=x>, 1, 2\n"引号" & <b>, 3, 4'
        )
        html = render(spec)
        self.assertNotIn("<img", html)
        self.assertNotIn("<svg onload", html)
        self.assertNotIn("<b>", html)
        self.assertIn("&lt;img src=x&gt;", html)
        self.assertIn("&lt;svg onload=alert(1)&gt;", legend_of(html))
        self.assertIn("A&amp;B", legend_of(html))
        self.assertIn("&quot;引号&quot; &amp; &lt;b&gt;", html)
        ET.fromstring(html)

    def test_no_scripts_or_external_resources(self):
        specs = [
            "type: line\nA, 1\nB, 2",
            "type: dual\nseries: A, B\nA, 1, 10\nB, 2, 20",
            "type: candlestick\n2026-01-02, 10, 12, 9, 11\n2026-01-05, 11, 12, 10, 10.5",
            "type: drawdown\nA, 1.0\nB, 0.9\nC, 1.1",
            "type: equity\nA, 1.0\nB, 1.1",
            "type: volume\nA, 10\nB, 20",
            "type: area\nA, 1\nB, 2",
            "type: bar\nA, 1\nB, 2",
        ]
        for spec in specs:
            with self.subTest(spec=spec):
                html = render(spec)
                self.assertNotIn("<script", html)
                self.assertNotIn("javascript:", html)
                self.assertNotIn("http", html)
                self.assertNotIn("xlink:href", html)
                self.assertNotIn("<image", html)
                self.assertNotIn("onload", html)
                self.assertNotIn("onerror", html)

    def test_english_captions_optional(self):
        spec = (
            "title: Close\nunit: pts\nsource: CSI\nas_of: 2026-12-31\n"
            "type: line\nA, 1\nB, 2"
        )
        html = charts.render(spec, lang="en")
        caption = figcaption_of(html)
        self.assertIn("Unit: pts", caption)
        self.assertIn("Source: CSI", caption)
        self.assertIn("Data as of 2026-12-31", caption)
        self.assertNotIn("数据截至", html)
        # 缺省仍是中文
        self.assertIn("数据截至 2026-12-31", figcaption_of(charts.render(spec)))
        dual = charts.render(
            "type: dual\nseries: A, B\nunit: pts\nunit_right: bn\nA, 1, 10\nB, 2, 20",
            lang="en",
        )
        self.assertIn("Left axis (pts)", dual)
        self.assertIn("Right axis (bn)", dual)
        self.assertIn("A (left axis)", legend_of(dual))
        self.assertIn("B (right axis)", legend_of(dual))


# ---------------------------------------------------------------------------
# 七、横轴标签：抽稀与截断
# ---------------------------------------------------------------------------


class AxisLabelTests(ChartTestCase):
    def test_labels_are_thinned_for_many_points(self):
        labels = [f"{2021 + index // 12}-{index % 12 + 1:02d}" for index in range(60)]
        rows = "\n".join(f"{label}, {index}" for index, label in enumerate(labels))
        html = render("type: line\n" + rows)
        ticks = X_TICK_RE.findall(html)
        self.assertEqual(html.count("<circle"), 60)
        self.assertLess(len(ticks), 60)
        self.assertLessEqual(len(ticks), 10)
        self.assertEqual(ticks[0], "2021-01")  # 首尾一定保留
        self.assertEqual(ticks[-1], labels[-1])
        self.assertEqual(len(ticks), len(set(ticks)))

    def test_short_labels_are_all_kept(self):
        html = render("type: line\nA, 1\nB, 2\nC, 3\nD, 4\nE, 5")
        self.assertEqual(X_TICK_RE.findall(html), ["A", "B", "C", "D", "E"])

    def test_long_labels_are_truncated(self):
        long_label = "这是一个非常非常长的横轴标签用于测试截断逻辑"
        html = render(f"type: bar\n{long_label}, 1\n短, 2\n另一个短标签, 3")
        self.assertNotIn(long_label, html)
        ticks = X_TICK_RE.findall(html)
        self.assertEqual(len(ticks), 3)
        self.assertTrue(ticks[0].endswith("…"), ticks)
        self.assertLess(len(ticks[0]), len(long_label))
        self.assertIn("短", ticks)
        self.assertIn("另一个短标签", ticks)

    def test_date_labels_are_not_truncated(self):
        spec = (
            "type: line\n"
            "2026-12-29, 1\n2026-12-30, 2\n2026-12-31, 3"
        )
        html = render(spec)
        ticks = X_TICK_RE.findall(html)
        self.assertEqual(ticks, ["2026-12-29", "2026-12-30", "2026-12-31"])
        self.assertNotIn("…", html)

    def test_escaped_labels_do_not_break_tick_count(self):
        html = render("type: line\nA&B, 1\n<C>, 2\nD, 3")
        ticks = X_TICK_RE.findall(html)
        self.assertEqual(ticks, ["A&amp;B", "&lt;C&gt;", "D"])
        ET.fromstring(html)


# ---------------------------------------------------------------------------
# 八、结构合法性：整段输出可按 XML 解析，SVG 必备属性齐全
# ---------------------------------------------------------------------------


class StructureTests(ChartTestCase):
    SPECS = {
        "line": "type: line\ntitle: 折线\nA, 1\nB, 3\nC, 2",
        "bar": "type: bar\ntitle: 柱状\nA, 1\nB, 3",
        "area": "type: area\nA, 1\nB, 3\nC, 2",
        "candlestick": (
            "type: candlestick\n2026-12-29, 10, 12, 9, 11\n2026-12-30, 11, 11.5, 10, 10.2"
        ),
        "volume": "type: volume\nA, 100\nB, 200",
        "drawdown": "type: drawdown\nA, 1.0\nB, 1.2\nC, 0.9",
        "equity": "type: equity\nA, 1.00\nB, 1.05\nC, 1.10",
        "dual": (
            "type: dual\ntitle: 双轴\nseries: 收盘, 成交额\nright: 成交额\n"
            "A, 10, 100\nB, 20, 200"
        ),
    }

    def test_all_types_render_well_formed_html(self):
        for kind, spec in self.SPECS.items():
            with self.subTest(kind=kind):
                html = render(spec)
                root = ET.fromstring(html)  # 整段 figure 是良构 XML
                self.assertEqual(root.tag, "figure")
                self.assertEqual(root.attrib.get("class"), "chart-figure")
                svgs = root.findall("svg")
                self.assertEqual(len(svgs), 1)
                svg = svgs[0]
                self.assertEqual(svg.attrib.get("viewBox"), "0 0 720 300")
                self.assertEqual(svg.attrib.get("width"), "100%")
                self.assertEqual(svg.attrib.get("role"), "img")
                self.assertTrue(svg.attrib.get("aria-label"))
                self.assertEqual(svg.attrib.get("preserveAspectRatio"), "xMidYMid meet")
                self.assertEqual(root[-1].tag, "figcaption")
                self.assertEqual(html.count("<svg"), 1)

    def test_aria_label_falls_back_to_generic_name(self):
        html = render("type: line\nA, 1\nB, 2")
        self.assertIn('aria-label="数据图表"', html)
        titled = render("type: line\ntitle: 有标题\nA, 1\nB, 2")
        self.assertIn('aria-label="有标题"', titled)

    def test_no_title_in_svg_text_only_in_figcaption_and_aria(self):
        html = render("type: line\ntitle: 只在图注\nA, 1\nB, 2")
        svg = re.search(r"<svg.*?</svg>", html, re.DOTALL).group(0)
        self.assertNotIn(">只在图注<", svg)  # 标题不占绘图区，只出现在 aria-label 与图注
        self.assertIn("只在图注", figcaption_of(html))
        self.assertIn('aria-label="只在图注"', svg)

    def test_parse_is_pure(self):
        spec = "type: bar\nA, 1\nB, 2"
        first = charts.parse(spec)
        first["series"][0]["values"].append(99.0)
        second = charts.parse(spec)
        self.assertEqual(second["series"][0]["values"], [1.0, 2.0])


if __name__ == "__main__":
    unittest.main()
