"""V4.2 研究可信度回归测试。

覆盖：

* 示例文章月频口径（12 期、年化按 12 期）、合成标注、样本外字段与指标数值；
* ``research.py`` 回测校验：日期缺失/重复/乱序、间隔不规律与频率一致性提示（不阻断）、
  年化/波动率/夏普/最大回撤/基准对齐/超额/Beta 口径、样本外区间与证据、仅起始日不称已验证；
* ``research_store.py`` 标准 CSV（引号、``""`` 转义、字段内逗号/换行、BOM、CRLF）与旧快照兼容；
* ``charts.py`` 引号标签解析（同时保留字面引号旧写法）；
* ``studio/research.js``：CSV 解析、回测新字段、实时图表预览（只进 ``sandbox=""`` 的
  ``iframe.srcdoc``、去抖、错误回退、8 类图调用）——用 Node + 极简 DOM stub 真实加载脚本。

所有测试只在 tempfile 临时目录写文件，不联网、不触碰真实快照/私稿。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import charts
import research
import research_store
from tests.support import REPO_ROOT, TempDirMixin, remove_tree

SAMPLE_POST = REPO_ROOT / "posts" / "2027-01-02-market-watch-sample.md"
RESEARCH_JS = REPO_ROOT / "studio" / "research.js"
RESEARCH_CSS = REPO_ROOT / "studio" / "research.css"
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
METRIC_RE = re.compile(
    r'<dd class="backtest-value" data-metric="([a-z_]+)" data-value="([^"]*)">([^<]*)</dd>'
)


def metrics(html: str) -> dict[str, dict[str, str]]:
    return {
        name: {"raw": raw, "text": text}
        for name, raw, text in METRIC_RE.findall(html)
    }


def note_of(html: str, css: str) -> str:
    match = re.search(rf'<p class="backtest-note {re.escape(css)}">.*?</p>', html, re.DOTALL)
    return match.group(0) if match else ""


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def dated_block(dates: list[str], values: list[float]) -> str:
    return "\n".join(f"{when}, {value:g}" for when, value in zip(dates, values))


MONTH_DATES = [
    "2026-01-30",
    "2026-02-27",
    "2026-03-31",
    "2026-04-30",
    "2026-05-29",
    "2026-06-30",
]
MONTH_VALUES = [1.00, 1.01, 1.02, 1.03, 1.04, 1.05]


# ---------------------------------------------------------------------------
# 一、示例文章：月频口径 + 合成标注 + 样本外真实区间
# ---------------------------------------------------------------------------


class SampleArticleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = SAMPLE_POST.read_text(encoding="utf-8")
        match = re.search(r"~~~backtest\n(.*?)\n~~~", cls.text, re.DOTALL)
        assert match is not None, "示例文章缺少 ~~~backtest 块"
        cls.block = match.group(1)
        cls.html = research.backtest_report(cls.block)

    def test_article_is_monthly_not_daily(self) -> None:
        self.assertNotIn("日频", self.text, "示例文章不应再出现「日频」口径")
        self.assertIn("月频口径", self.text)
        self.assertIn("年化按每年 12 期", self.text)
        self.assertIn("periods: 12", self.block)
        self.assertIn("月频", self.block)
        # 日线示意只属于行情图表，与回测的月频口径分开说明。
        self.assertIn("日线示意", self.text)
        self.assertIn("不参与回测", self.text)

    def test_backtest_block_has_12_dated_monthly_points(self) -> None:
        equity = re.search(r"^equity:\n((?:\d{4}-\d{2}-\d{2}, [\d.]+(?:\n|$))+)", self.block, re.M)
        benchmark = re.search(
            r"^benchmark:\n((?:\d{4}-\d{2}-\d{2}, [\d.]+(?:\n|$))+)", self.block, re.M
        )
        self.assertIsNotNone(equity, "equity 应为带日期的逐行写法")
        self.assertIsNotNone(benchmark, "benchmark 应为带日期的逐行写法")
        equity_rows = [line.split(", ") for line in equity.group(1).strip().splitlines()]
        benchmark_rows = [line.split(", ") for line in benchmark.group(1).strip().splitlines()]
        self.assertEqual(len(equity_rows), 12)
        self.assertEqual(len(benchmark_rows), 12)
        self.assertEqual([row[0] for row in equity_rows], [row[0] for row in benchmark_rows])
        self.assertEqual(equity_rows[0][0], "2026-01-30")
        self.assertEqual(equity_rows[-1][0], "2026-12-31")
        self.assertEqual(
            [row[1] for row in equity_rows],
            ["1.000", "1.012", "1.006", "1.021", "1.034", "1.028",
             "1.041", "1.055", "1.048", "1.062", "1.071", "1.085"],
        )
        self.assertEqual(
            [row[1] for row in benchmark_rows],
            ["1.000", "1.004", "1.002", "1.008", "1.014", "1.011",
             "1.017", "1.022", "1.018", "1.024", "1.028", "1.034"],
        )

    def test_metrics_are_correct_with_periods_12(self) -> None:
        values = [1.000, 1.012, 1.006, 1.021, 1.034, 1.028, 1.041, 1.055, 1.048, 1.062, 1.071, 1.085]
        bench = [1.000, 1.004, 1.002, 1.008, 1.014, 1.011, 1.017, 1.022, 1.018, 1.024, 1.028, 1.034]
        returns = [values[i] / values[i - 1] - 1.0 for i in range(1, len(values))]
        bench_returns = [bench[i] / bench[i - 1] - 1.0 for i in range(1, len(bench))]
        total = values[-1] / values[0] - 1.0
        annual = (values[-1] / values[0]) ** (12 / 11) - 1.0
        annual_252 = (values[-1] / values[0]) ** (252 / 11) - 1.0
        vol = statistics.stdev(returns) * math.sqrt(12)
        mean_s = sum(returns) / len(returns)
        mean_b = sum(bench_returns) / len(bench_returns)
        beta = sum((s - mean_s) * (b - mean_b) for s, b in zip(returns, bench_returns)) / sum(
            (b - mean_b) ** 2 for b in bench_returns
        )
        got = metrics(self.html)
        self.assertEqual(got["total_return"]["text"], "8.50%")
        self.assertEqual(got["total_return"]["raw"], f"{total:.10g}")
        self.assertEqual(got["annual_return"]["raw"], f"{annual:.10g}")
        self.assertNotEqual(got["annual_return"]["raw"], f"{annual_252:.10g}")
        self.assertEqual(got["annual_volatility"]["raw"], f"{vol:.10g}")
        self.assertEqual(got["sharpe"]["raw"], f"{((annual - 0.02) / vol):.10g}")
        self.assertEqual(got["benchmark_return"]["text"], "3.40%")
        self.assertEqual(got["excess_return"]["raw"], f"{(total - (bench[-1] / bench[0] - 1.0)):.10g}")
        self.assertEqual(got["beta"]["raw"], f"{beta:.10g}")
        # 最大回撤取两段回撤的较大者：1.034 → 1.028 为 0.58%；1.055 → 1.048 为 0.6635%。
        self.assertEqual(
            got["max_drawdown"]["raw"],
            f"{max(1 - 1.028 / 1.034, 1 - 1.048 / 1.055):.10g}",
        )
        self.assertIn("年化期数 12", note_of(self.html, "backtest-method"))
        self.assertIn("年化按每年 12 期", note_of(self.html, "backtest-method-note"))

    def test_out_of_sample_real_range_freeze_and_evidence(self) -> None:
        oos = note_of(self.html, "backtest-oos")
        self.assertIn('data-oos-status="verified"', oos)
        self.assertIn('data-oos-verified="true"', oos)
        self.assertIn("已构成样本外验证", oos)
        self.assertIn("2026-07-31 至 2026-12-31（6 个净值点，占全部 12 个点的 50%）", oos)
        self.assertIn("参数冻结日期：2026-06-30", oos)
        self.assertIn(
            "测试证据：样本外区间 2026-07-31 至 2026-12-31 的 6 期月度净值未参与参数拟合", oos
        )
        self.assertNotIn("未提供", oos)

    def test_no_warnings_for_consistent_monthly_data(self) -> None:
        self.assertNotIn("backtest-warnings", self.html)
        self.assertNotIn("频率口径提示", self.html)
        self.assertNotIn("日期间隔提示", self.html)
        date_check = note_of(self.html, "backtest-date-check")
        self.assertIn("equity 2026-01-30 至 2026-12-31，共 12 个点", date_check)
        self.assertIn("月频（相邻月份差均为 1，间隔 28–32 天）", date_check)
        self.assertIn("benchmark 日期与 equity 完全一致（逐日对齐）", date_check)

    def test_synthetic_labels_and_disclaimer(self) -> None:
        self.assertIn("合成演示数据", self.text)
        self.assertIn("不构成投资建议", self.text)
        self.assertIn("合成示例 · 不构成投资建议", self.text)
        self.assertRegex(self.text, r'tags:\s*\["市场跟踪", "示例"\]')
        charts_found = re.findall(r"~~~chart\n(.*?)\n~~~", self.text, re.DOTALL)
        self.assertEqual(len(charts_found), 3)
        for body in charts_found:
            self.assertIn("source: 示例数据（合成）", body)
        self.assertIn("source: 示例数据（合成）", self.block)
        snapshot = re.search(r"~~~snapshot\n(.*?)\n~~~", self.text, re.DOTALL).group(1)
        self.assertIn("source: 示例数据（合成）", snapshot)
        meta = re.search(r'<p class="backtest-meta">(.*?)</p>', self.html, re.DOTALL).group(1)
        self.assertIn("来源：示例数据（合成）", meta)
        self.assertIn("合成演示数据，不构成投资建议", note_of(self.html, "backtest-note-text"))
        ET.fromstring(self.html)


# ---------------------------------------------------------------------------
# 二、样本外验证：区间/点数/证据/仅起始日不称已验证
# ---------------------------------------------------------------------------


class BacktestOosTests(unittest.TestCase):
    EQUITY = "equity:\n" + dated_block(MONTH_DATES, MONTH_VALUES) + "\n"

    def report(self, extra: str, equity: str | None = None) -> str:
        return research.backtest_report((equity if equity is not None else self.EQUITY) + extra)

    def test_complete_fields_verify_and_report_actual_range(self) -> None:
        html = self.report(
            "periods: 12\noos_start: 2026-02-01\noos_end: 2026-05-31\n"
            "param_freeze: 2026-01-30\ntest_evidence: 样本外 4 期未参与参数拟合\n"
        )
        oos = note_of(html, "backtest-oos")
        self.assertIn('data-oos-status="verified"', oos)
        self.assertIn('data-oos-verified="true"', oos)
        self.assertIn("已构成样本外验证", oos)
        # 实际区间按 equity 日期落在 [2026-02-01, 2026-05-31] 内的点计算，而不是照抄请求日期。
        self.assertIn(
            "2026-02-27 至 2026-05-29（4 个净值点，占全部 6 个点的 67%）；请求区间 2026-02-01 至 2026-05-31",
            oos,
        )
        self.assertIn("参数冻结日期：2026-01-30", oos)
        self.assertIn("测试证据：样本外 4 期未参与参数拟合", oos)
        self.assertNotIn("backtest-warnings", html)
        self.assertEqual(metrics(html)["total_return"]["text"], "5.00%")

    def test_exact_boundaries_do_not_show_requested_range(self) -> None:
        oos = note_of(
            self.report(
                "oos_start: 2026-02-27\noos_end: 2026-05-29\nparam_freeze: 2026-01-30\n"
                "test_evidence: 冻结后检验\n"
            ),
            "backtest-oos",
        )
        self.assertIn("2026-02-27 至 2026-05-29（4 个净值点，占全部 6 个点的 67%）", oos)
        self.assertNotIn("请求区间", oos)

    def test_start_and_end_only_is_partial_not_verified(self) -> None:
        html = self.report("oos_start: 2026-02-01\noos_end: 2026-05-31\n")
        oos = note_of(html, "backtest-oos")
        self.assertIn('data-oos-status="partial"', oos)
        self.assertIn('data-oos-verified="false"', oos)
        self.assertIn("未构成完整样本外验证", oos)
        self.assertIn("缺少参数冻结日期 param_freeze、测试证据 test_evidence", oos)
        self.assertIn("2026-02-27 至 2026-05-29（4 个净值点", oos)
        self.assertIn("参数冻结日期：未提供", oos)
        self.assertIn("测试证据：未提供", oos)
        # 整份报告都不能出现「已验证」字样（计算方法里只写状态名 verified）。
        self.assertNotIn("已构成样本外验证", html)
        self.assertNotIn("已验证", html)

    def test_partial_combinations_name_exactly_what_is_missing(self) -> None:
        freeze_only = note_of(
            self.report(
                "oos_start: 2026-02-01\noos_end: 2026-05-31\nparam_freeze: 2026-01-30\n"
            ),
            "backtest-oos",
        )
        self.assertIn('data-oos-status="partial"', freeze_only)
        self.assertIn("缺少测试证据 test_evidence", freeze_only)
        self.assertIn("参数冻结日期：2026-01-30", freeze_only)
        evidence_only = note_of(
            self.report(
                "oos_start: 2026-02-01\noos_end: 2026-05-31\ntest_evidence: 冻结后检验\n"
            ),
            "backtest-oos",
        )
        self.assertIn('data-oos-status="partial"', evidence_only)
        self.assertIn("缺少参数冻结日期 param_freeze", evidence_only)
        self.assertIn("测试证据：冻结后检验", evidence_only)
        no_end = note_of(
            self.report("oos_start: 2026-02-01\nparam_freeze: 2026-01-30\ntest_evidence: x\n"),
            "backtest-oos",
        )
        self.assertIn('data-oos-status="partial"', no_end)
        self.assertIn("缺少结束日 oos_end", no_end)
        self.assertIn("未提供结束日（oos_end），无法确定实际样本外区间", no_end)
        self.assertNotIn("已构成样本外验证", no_end)

    def test_single_start_only_is_never_called_verified(self) -> None:
        for extra in (
            "oos_start: 2026-02-01\n",
            "oos: 2026-02-01\n",
            "oos: 2026-02-01\nout_of_sample: 是\n",
            "oos_start: 2026-02-01\nout_of_sample: yes\n",
        ):
            with self.subTest(extra=extra):
                html = self.report(extra)
                oos = note_of(html, "backtest-oos")
                self.assertIn('data-oos-status="start_only"', oos)
                self.assertIn('data-oos-verified="false"', oos)
                self.assertIn("仅提供起始日（2026-02-01），未构成样本外验证", oos)
                self.assertIn("缺少：结束日 oos_end、参数冻结日期 param_freeze、测试证据 test_evidence", oos)
                self.assertIn("参数冻结日期：未提供", oos)
                self.assertIn("测试证据：未提供", oos)
                self.assertNotIn("已构成样本外验证", html)
                self.assertNotIn("已验证", html)

    def test_out_of_sample_no_contradicts_complete_fields(self) -> None:
        html = self.report(
            "oos_start: 2026-02-01\noos_end: 2026-05-31\nparam_freeze: 2026-01-30\n"
            "test_evidence: 冻结后检验\nout_of_sample: 否\n"
        )
        oos = note_of(html, "backtest-oos")
        self.assertIn('data-oos-status="contradictory"', oos)
        self.assertIn('data-oos-verified="false"', oos)
        self.assertIn("标记与数据矛盾", oos)
        self.assertNotIn("已构成样本外验证", html)

    def test_inline_equity_cannot_verify_range(self) -> None:
        html = self.report(
            "oos_start: 2026-02-01\noos_end: 2026-05-31\nparam_freeze: 2026-01-30\n"
            "test_evidence: 冻结后检验\n",
            equity="equity: 1.00, 1.01, 1.02, 1.03, 1.04, 1.05\n",
        )
        oos = note_of(html, "backtest-oos")
        self.assertIn('data-oos-status="insufficient"', oos)
        self.assertIn("equity 没有日期", oos)
        self.assertIn("无法核对：equity 为内联序列，没有日期（请求区间 2026-02-01 至 2026-05-31）", oos)
        self.assertNotIn("已构成样本外验证", html)
        self.assertIn('data-warning="missing-dates"', html)

    def test_insufficient_points_in_range(self) -> None:
        empty = self.report(
            "oos_start: 2027-01-01\noos_end: 2027-02-01\nparam_freeze: 2026-01-30\n"
            "test_evidence: 冻结后检验\n"
        )
        oos = note_of(empty, "backtest-oos")
        self.assertIn('data-oos-status="insufficient"', oos)
        self.assertIn("区间内只有 0 个净值点（至少需要 2 个）", oos)
        self.assertIn("请求区间 2027-01-01 至 2027-02-01 内没有净值点（0 个）", oos)
        self.assertNotIn("已构成样本外验证", empty)
        single = self.report(
            "oos_start: 2026-01-30\noos_end: 2026-01-30\nparam_freeze: 2026-01-30\n"
            "test_evidence: 冻结后检验\n"
        )
        oos = note_of(single, "backtest-oos")
        self.assertIn('data-oos-status="insufficient"', oos)
        self.assertIn("区间内只有 1 个净值点（至少需要 2 个）", oos)
        self.assertIn("2026-01-30 至 2026-01-30（1 个净值点，占全部 6 个点的 17%）", oos)
        self.assertNotIn("已构成样本外验证", single)

    def test_legacy_oos_can_be_start_of_complete_verification(self) -> None:
        oos = note_of(
            self.report(
                "oos: 2026-02-01\noos_end: 2026-05-31\nparam_freeze: 2026-01-30\n"
                "test_evidence: 旧写法起始日 + 新区间字段\n"
            ),
            "backtest-oos",
        )
        self.assertIn('data-oos-status="verified"', oos)
        self.assertIn("2026-02-27 至 2026-05-29（4 个净值点", oos)

    def test_param_freeze_after_oos_start_warns_but_renders(self) -> None:
        html = self.report(
            "oos_start: 2026-02-01\noos_end: 2026-05-31\nparam_freeze: 2026-03-01\n"
            "test_evidence: 冻结后检验\n"
        )
        warnings = note_of(html, "backtest-warnings")
        self.assertIn('data-warning="param-freeze"', warnings)
        self.assertIn("参数冻结提示", warnings)
        self.assertIn("晚于样本外起始日", warnings)
        self.assertIn("参数可能使用了样本外信息", warnings)
        # 只提示、不阻断：指标仍然输出。
        self.assertEqual(metrics(html)["total_return"]["text"], "5.00%")

    def test_test_evidence_is_escaped(self) -> None:
        html = self.report(
            "oos_start: 2026-02-01\noos_end: 2026-05-31\nparam_freeze: 2026-01-30\n"
            'test_evidence: <script>alert("x")</script> & 证据\n'
        )
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; 证据", html)
        ET.fromstring(html)

    def test_oos_errors(self) -> None:
        cases = [
            ("oos_start: 2026-06-01\noos_end: 2026-05-31\n", "样本外区间不合法", "晚于"),
            ("oos_end: 2026-05-31\n", "缺少 oos_start"),
            ("oos: 2026-02-01\noos_start: 2026-02-02\n", "不一致"),
            ("oos_start: 2026-13-40\n", "日期", "不存在"),
            ("oos_end: 明年\n", "oos_end", "日期"),
            ("param_freeze: 明年\n", "param_freeze", "日期"),
            ("oos: 2026-02-01\nparam_freeze: 2026-13-01\n", "param_freeze", "不存在"),
        ]
        for extra, *fragments in cases:
            with self.subTest(extra=extra):
                with self.assertRaises(research.ResearchError) as ctx:
                    self.report(extra)
                message = str(ctx.exception)
                self.assertTrue(CJK_RE.search(message), message)
                for fragment in fragments:
                    self.assertIn(fragment, message)

    def test_blank_optional_new_fields_are_treated_as_missing(self) -> None:
        html = self.report("oos_start:\noos_end:\nparam_freeze:\ntest_evidence:\n")
        oos = note_of(html, "backtest-oos")
        self.assertIn('data-oos-status="missing"', oos)
        self.assertIn("未提供", oos)


# ---------------------------------------------------------------------------
# 三、日期缺失/重复/乱序、间隔不规律、频率口径与基准对齐（只提示不阻断）
# ---------------------------------------------------------------------------


class BacktestDateFrequencyTests(unittest.TestCase):
    def test_monthly_periods_12_is_consistent(self) -> None:
        values = [1.00, 1.02, 1.01, 1.04, 1.03, 1.06]
        returns = [values[i] / values[i - 1] - 1.0 for i in range(1, len(values))]
        html = research.backtest_report(
            "equity:\n" + dated_block(MONTH_DATES, values) + "\nperiods: 12\n"
        )
        self.assertNotIn("backtest-warnings", html)
        self.assertIn("月频（相邻月份差均为 1，间隔 28–32 天）", note_of(html, "backtest-date-check"))
        self.assertIn("年化期数 12", note_of(html, "backtest-method"))
        got = metrics(html)
        annual = (values[-1] / values[0]) ** (12 / 5) - 1.0
        self.assertEqual(got["annual_return"]["raw"], f"{annual:.10g}")
        self.assertEqual(
            got["annual_volatility"]["raw"],
            f"{statistics.stdev(returns) * math.sqrt(12):.10g}",
        )

    def test_monthly_data_with_periods_252_warns_but_does_not_block(self) -> None:
        html = research.backtest_report(
            "equity:\n" + dated_block(MONTH_DATES, MONTH_VALUES) + "\nperiods: 252\n"
        )
        warnings = note_of(html, "backtest-warnings")
        self.assertIn('data-warning="frequency"', warnings)
        self.assertIn("频率口径提示", warnings)
        self.assertIn("月频", warnings)
        self.assertIn("periods: 252", warnings)
        self.assertIn("每年 252 期", warnings)
        self.assertIn("日频交易日 252、周频 52、月频 12、季频 4", warnings)
        got = metrics(html)
        annual_252 = (1.05 / 1.00) ** (252 / 5) - 1.0
        self.assertEqual(got["annual_return"]["raw"], f"{annual_252:.10g}")
        self.assertIn('data-metric="sharpe"', html)
        ET.fromstring(html)

    def test_daily_trading_dates_with_252_is_consistent(self) -> None:
        dates = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
        html = research.backtest_report(
            "equity:\n" + dated_block(dates, [1.0, 1.1, 1.32, 1.188, 1.25]) + "\nperiods: 252\n"
        )
        self.assertNotIn("backtest-warnings", html)
        self.assertIn("日频（按交易日口径，相邻间隔 1–5 天，含周末/节假日）", note_of(html, "backtest-date-check"))
        self.assertIn("年化交易日 252", note_of(html, "backtest-method"))

    def test_daily_data_with_periods_12_warns(self) -> None:
        dates = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"]
        html = research.backtest_report(
            "equity:\n" + dated_block(dates, [1.0, 1.1, 1.32, 1.188]) + "\nperiods: 12\n"
        )
        warnings = note_of(html, "backtest-warnings")
        self.assertIn('data-warning="frequency"', warnings)
        self.assertIn("日频", warnings)
        self.assertIn("periods: 12", warnings)
        self.assertIn("每年 12 期", warnings)

    def test_weekly_data_with_periods_52_is_consistent(self) -> None:
        dates = ["2026-01-02", "2026-01-09", "2026-01-16", "2026-01-23"]
        html = research.backtest_report(
            "equity:\n" + dated_block(dates, [1.0, 1.01, 1.02, 1.03]) + "\nperiods: 52\n"
        )
        self.assertNotIn("backtest-warnings", html)
        self.assertIn("周频（相邻间隔均为 7 天）", note_of(html, "backtest-date-check"))

    def test_irregular_gaps_warn_without_blocking(self) -> None:
        dates = ["2026-01-02", "2026-01-05", "2026-02-20", "2026-02-21"]
        html = research.backtest_report(
            "equity:\n" + dated_block(dates, [1.0, 1.1, 1.21, 1.331]) + "\nperiods: 2\n"
        )
        warnings = note_of(html, "backtest-warnings")
        self.assertIn('data-warning="gaps"', warnings)
        self.assertIn("日期间隔提示", warnings)
        self.assertIn("相邻日期间隔不一致", warnings)
        self.assertIn("间隔天数：1、3、46", warnings)
        self.assertIn("最短 1 天、最长 46 天", warnings)
        self.assertIn("不阻断渲染", warnings)
        self.assertIn("间隔不规律", note_of(html, "backtest-date-check"))
        # 指标仍按全部现有净值点计算。
        got = metrics(html)
        self.assertEqual(got["total_return"]["text"], "33.10%")
        # 4 个点 → 3 步；periods=2 → 年化 = 1.331^(2/3) − 1 = 21.00%（不因间隔不规律而改变口径）。
        self.assertEqual(got["annual_return"]["text"], "21.00%")
        ET.fromstring(html)

    def test_missing_month_is_flagged_as_irregular(self) -> None:
        dates = ["2026-01-30", "2026-03-31", "2026-04-30"]
        html = research.backtest_report(
            "equity:\n" + dated_block(dates, [1.0, 1.01, 1.02]) + "\nperiods: 12\n"
        )
        warnings = note_of(html, "backtest-warnings")
        self.assertIn('data-warning="gaps"', warnings)
        self.assertIn("60", warnings)
        self.assertIn("30", warnings)
        self.assertIn("可能存在缺失交易日或数据不连续", warnings)
        self.assertEqual(metrics(html)["total_return"]["text"], "2.00%")

    def test_inline_series_reports_missing_dates(self) -> None:
        html = research.backtest_report("equity: 1, 1.1, 1.21\nperiods: 2")
        warnings = note_of(html, "backtest-warnings")
        self.assertIn('data-warning="missing-dates"', warnings)
        self.assertIn("日期缺失提示：equity 为内联序列，没有日期", warnings)
        self.assertIn("无法检查日期间隔、频率口径与样本外区间", warnings)
        self.assertIn("equity 为内联序列，没有日期，无法检查间隔与频率", note_of(html, "backtest-date-check"))
        self.assertEqual(metrics(html)["total_return"]["text"], "21.00%")
        ET.fromstring(html)

    def test_duplicate_and_out_of_order_dates_still_raise(self) -> None:
        cases = [
            ("equity:\n2026-01-05, 1.0\n2026-01-05, 1.1\n", "equity", "乱序或重复"),
            ("equity:\n2026-01-05, 1.0\n2026-01-02, 1.1\n", "equity", "乱序或重复"),
            (
                "equity:\n2026-01-02, 1.0\n2026-01-05, 1.1\nbenchmark:\n2026-01-05, 1.0\n2026-01-02, 1.1\n",
                "benchmark",
                "乱序或重复",
            ),
            ("equity:\n2026-01-02, 1.0\n2026-02-30, 1.1\n", "日期", "不存在"),
            ("equity:\n2026-01-02, 1.0\n2026-01-03\n", "日期, 净值"),
        ]
        for spec, *fragments in cases:
            with self.subTest(spec=spec):
                with self.assertRaises(research.ResearchError) as ctx:
                    research.backtest_report(spec)
                message = str(ctx.exception)
                self.assertTrue(CJK_RE.search(message), message)
                for fragment in fragments:
                    self.assertIn(fragment, message)

    def test_benchmark_alignment_same_dates_pairs_daily(self) -> None:
        dates = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"]
        equity = "equity:\n" + dated_block(dates, [1.0, 1.1, 1.32, 1.188]) + "\n"
        benchmark = "benchmark:\n" + dated_block(dates, [1.0, 1.0, 1.2, 1.14]) + "\n"
        html = research.backtest_report(equity + benchmark + "periods: 252\n")
        self.assertNotIn("backtest-warnings", html)
        self.assertIn("benchmark 日期与 equity 完全一致（逐日对齐）", note_of(html, "backtest-date-check"))
        self.assertNotEqual(metrics(html)["beta"]["raw"], "")

    def test_benchmark_alignment_mismatch_warns_and_skips_beta(self) -> None:
        equity = (
            "equity:\n2026-01-02, 1.0\n2026-01-05, 1.1\n2026-01-06, 1.32\n2026-01-07, 1.188\n"
        )
        benchmark = (
            "benchmark:\n2026-01-02, 1.0\n2026-01-05, 1.0\n2026-01-06, 1.2\n2026-01-08, 1.14\n"
        )
        html = research.backtest_report(equity + benchmark)
        warnings = note_of(html, "backtest-warnings")
        self.assertIn('data-warning="benchmark-alignment"', warnings)
        self.assertIn("基准对齐提示", warnings)
        self.assertIn("首个不同位置为第 4 个点：equity 2026-01-07、benchmark 2026-01-08", warnings)
        self.assertIn("Beta 未计算", warnings)
        self.assertIn("基准累计收益与超额收益仍按各自序列计算", warnings)
        got = metrics(html)
        self.assertEqual(got["benchmark_return"]["text"], "14.00%")
        self.assertEqual(got["excess_return"]["text"], "4.80%")
        self.assertIn("数据不足，未计算（基准与策略的日期序列不一致）", got["beta"]["text"])
        self.assertIn("benchmark 日期与 equity 不一致，无法逐日配对", note_of(html, "backtest-date-check"))
        ET.fromstring(html)

    def test_inline_benchmark_with_dated_equity_warns_but_pairs_by_index(self) -> None:
        equity = (
            "equity:\n2026-01-02, 1.0\n2026-01-05, 1.1\n2026-01-06, 1.32\n2026-01-07, 1.188\n"
        )
        html = research.backtest_report(equity + "benchmark: 1.0, 1.0, 1.2, 1.14")
        warnings = note_of(html, "backtest-warnings")
        self.assertIn('data-warning="missing-dates"', warnings)
        self.assertIn("日期缺失提示：benchmark 为内联序列，没有日期", warnings)
        self.assertIn("benchmark 为内联序列（无日期），与带日期的 equity 按点数对齐", note_of(html, "backtest-date-check"))
        self.assertEqual(metrics(html)["beta"], {"raw": "1", "text": "1.00"})

    def test_method_note_writes_all_calculation_conventions(self) -> None:
        html = research.backtest_report(
            "equity:\n" + dated_block(MONTH_DATES, MONTH_VALUES) + "\n"
            "benchmark:\n" + dated_block(MONTH_DATES, [1.0, 1.005, 1.01, 1.015, 1.02, 1.025]) + "\n"
            "periods: 12\nrf: 0.02\nmethod: 月末收盘净值，已扣交易成本\n"
        )
        method = note_of(html, "backtest-method")
        for fragment in (
            "累计收益 = 末值 / 初值 − 1",
            "年化收益 = (末值 / 初值)^(年化期数 / 步数) − 1",
            "年化波动率 = 单期收益率样本标准差（ddof=1）× √年化期数",
            "最大回撤 = max(1 − 净值 / 历史峰值)",
            "夏普比率 = (年化收益 − 年化无风险利率) / 年化波动率",
            "基准累计收益 = 基准末值 / 基准初值 − 1",
            "超额收益 = 策略累计收益 − 基准累计收益",
            "Beta = 策略与基准单期收益率的协方差 / 基准单期收益率的方差",
            "基准对齐：两边都带日期时要求日期序列完全一致才逐日配对",
            "样本外口径：实际样本外区间取 equity 日期落在 [oos_start, oos_end] 内的首末日期与点数",
            "年化期数 12（每年按 12 期折算；日频交易日通常 252、月频 12、周频 52、季频 4）",
            "无风险利率 2.00%（年化）",
        ):
            self.assertIn(fragment, method)
        # 口径说明字段与自动计算方法同时存在，互不覆盖。
        self.assertIn("口径说明", html)
        self.assertIn("月末收盘净值，已扣交易成本", note_of(html, "backtest-method-note"))
        self.assertIn("年化收益", method)

    def test_insufficient_data_is_explicit(self) -> None:
        html = research.backtest_report("equity: 1.0, 1.1\nperiods: 1")
        got = metrics(html)
        self.assertEqual(got["annual_volatility"]["raw"], "")
        self.assertIn("数据不足，未计算（至少需要 3 个净值点）", got["annual_volatility"]["text"])
        self.assertEqual(got["sharpe"]["raw"], "")
        self.assertIn("不可计算（波动率数据不足）", got["sharpe"]["text"])
        self.assertEqual(got["annual_return"]["text"], "10.00%")


# ---------------------------------------------------------------------------
# 四、research_store：标准 CSV、规范化哈希与旧快照兼容
# ---------------------------------------------------------------------------


class StoreCsvTests(TempDirMixin, unittest.TestCase):
    def payload(self, **overrides):
        data = {
            "name": "quoted-snapshot",
            "source": "示例数据（合成）",
            "collected_at": "2027-01-02",
            "period": "2026-12-30 至 2027-01-02",
            "data": "date, close\n2026-12-30, 1.0\n2026-12-31, 2.0\n",
            "note": "CSV 解析测试",
        }
        data.update(overrides)
        return data

    def test_parse_csv_text_rfc4180_edges(self) -> None:
        parse = research_store._parse_csv_text
        self.assertEqual(parse('label, value\n"A, B", 1\n'), [["label", "value"], ["A, B", "1"]])
        self.assertEqual(
            parse('label, note\n"C\nD", "line1\nline2"\n'),
            [["label", "note"], ["C\nD", "line1\nline2"]],
        )
        self.assertEqual(
            parse('label, note\n"he said ""hi""", 2\n'),
            [["label", "note"], ['he said "hi"', "2"]],
        )
        self.assertEqual(parse("\ufeffdate, close\r\n2026-12-30, 1\r\n"), [["date", "close"], ["2026-12-30", "1"]])
        # 引号内的制表符/全角逗号不拆列。
        self.assertEqual(parse('"a\tb"\t1\n"a，b"，2'), [["a\tb", "1"], ["a，b", "2"]])
        # 旧版行尾空白、空行、制表符/全角逗号分隔仍兼容。
        self.assertEqual(
            parse("date, close   \n2026-12-30, 1 \t\n\n2026-12-31, 2\n\n"),
            [["date", "close"], ["2026-12-30", "1"], ["2026-12-31", "2"]],
        )
        self.assertEqual(parse("a\tb\n1\t2\n"), [["a", "b"], ["1", "2"]])
        self.assertEqual(parse("a，b\n1，2\n"), [["a", "b"], ["1", "2"]])
        # 旧的「字面引号」写法（闭合引号后不是分隔符）保持原样，不吞掉引号。
        self.assertEqual(
            parse('label, value\n"引号" & <b>, 3\n'),
            [["label", "value"], ['"引号" & <b>', "3"]],
        )
        self.assertEqual(parse("  \n\t\n  "), [])

    def test_canonical_csv_unchanged_for_plain_cells(self) -> None:
        self.assertEqual(
            research_store._canonical_csv(["date", "close"], [["2026-12-30", "1.0"]]),
            "date, close\n2026-12-30, 1.0",
        )
        self.assertEqual(
            research_store._canonical_csv(["date", "note"], [["2026-12-30", "a, b"], ["2026-12-31", 'he said "hi"']]),
            'date, note\n2026-12-30, "a, b"\n2026-12-31, "he said ""hi"""',
        )

    def test_save_and_reload_quoted_csv_with_bom_crlf_newlines(self) -> None:
        csv_text = (
            "\ufeffdate,close,note\r\n"
            '"2026-12-30",1.5,"a, b"\r\n'
            '"2026-12-31",2.5,"line1\r\nline2"\r\n'
            '"2027-01-02",3.5,"he said ""hi"""\r\n'
        )
        saved = research_store.save_snapshot(self.tmp, self.payload(data=csv_text))
        expected_rows = [
            ["2026-12-30", "1.5", "a, b"],
            ["2026-12-31", "2.5", "line1\nline2"],
            ["2027-01-02", "3.5", 'he said "hi"'],
        ]
        self.assertEqual(saved["columns"], ["date", "close", "note"])
        self.assertEqual(saved["rows"], expected_rows)
        self.assertEqual(saved["row_count"], 3)
        self.assertEqual(saved["hash"], sha256(saved["data"]))
        self.assertIn('"a, b"', saved["data"])
        self.assertIn('"line1\nline2"', saved["data"])
        self.assertIn('"he said ""hi"""', saved["data"])
        # 落盘后重新读取：结构、行数据、哈希校验全部通过（含字段内换行）。
        loaded = research_store.get_snapshot(self.tmp, "quoted-snapshot", 1)
        self.assertEqual(loaded["rows"], expected_rows)
        self.assertEqual(loaded["hash"], saved["hash"])
        listed = research_store.list_snapshots(self.tmp)
        self.assertEqual([item["version"] for item in listed], [1])
        self.assertEqual(listed[0]["row_count"], 3)
        # CSV 导出仍是可被同一解析器读回的标准 CSV。
        exported = research_store.export_snapshot(self.tmp, "quoted-snapshot", 1, "csv")
        self.assertEqual(exported["content"], saved["data"] + "\n")
        reparsed = research_store._parse_csv_text(exported["content"])
        self.assertEqual(reparsed, [["date", "close", "note"]] + expected_rows)
        markdown = research_store.export_snapshot(self.tmp, "quoted-snapshot", 1, "markdown")
        self.assertIn("a, b", markdown["content"])
        self.assertIn("line1 line2", markdown["content"])

    def test_equivalent_lf_and_bom_variants_share_hash(self) -> None:
        crlf = (
            "\ufeffdate, note\r\n"
            '"2026-12-30", "a, b"\r\n'
            '"2026-12-31", "plain"\r\n'
        )
        lf = 'date, note\n"2026-12-30", "a, b"\n"2026-12-31", "plain"\n'
        first = research_store.save_snapshot(self.tmp, self.payload(data=crlf))
        second = research_store.save_snapshot(self.tmp, self.payload(data=lf))
        self.assertEqual(first["hash"], second["hash"])
        self.assertEqual(first["rows"], second["rows"])
        self.assertEqual(second["revision"]["added"], 0)
        self.assertEqual(second["revision"]["changed"], 0)
        self.assertIn("无变化", second["revision"]["summary"])

    def test_quoted_cells_participate_in_diff(self) -> None:
        v1 = research_store.save_snapshot(
            self.tmp, self.payload(data='date, note\n"2026-12-30", "a, b"\n"2026-12-31", "c"\n')
        )
        v2 = research_store.save_snapshot(
            self.tmp, self.payload(data='date, note\n"2026-12-30", "a, c"\n"2026-12-31", "c"\n')
        )
        self.assertEqual(v1["version"], 1)
        self.assertEqual(v2["version"], 2)
        self.assertEqual(v2["revision"]["changed"], 1)
        self.assertEqual(v2["revision"]["added"], 0)
        compared = research_store.compare_snapshots(self.tmp, "quoted-snapshot", 1, 2)
        self.assertFalse(compared["identical"])
        self.assertEqual(compared["changed_rows"][0]["before"], ["2026-12-30", "a, b"])
        self.assertEqual(compared["changed_rows"][0]["after"], ["2026-12-30", "a, c"])

    def _write_legacy(self, name: str, columns: list[str], rows: list[list[str]], data: str) -> None:
        target = self.tmp / "research" / "snapshots" / name / "v1.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "schema": 1,
            "id": f"{name}-v1",
            "name": name,
            "version": 1,
            "label": "v1",
            "hash": sha256(data),
            "source": "旧快照（合成）",
            "collected_at": "2026-12-31",
            "period": "2026-12",
            "note": "V4.1 旧格式",
            "saved_at": "2026-12-31T08:00:00Z",
            "row_count": len(rows),
            "columns": columns,
            "rows": rows,
            "data": data,
            "revision": {
                "base_version": None,
                "added": len(rows),
                "removed": 0,
                "changed": 0,
                "rows_before": 0,
                "rows_after": len(rows),
                "summary": f"首个版本：共 {len(rows)} 行（全部为新增）",
            },
        }
        target.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def test_legacy_snapshot_with_comma_and_quote_cells_still_loads(self) -> None:
        # V4.1 的规范文本不加引号：单元格里的逗号/引号直接写进 data；旧文件必须仍能读取与校验。
        columns = ["date", "note"]
        rows = [["2026-12-30", "a, b"], ["2026-12-31", 'he said "hi"']]
        legacy_data = "date, note\n2026-12-30, a, b\n2026-12-31, he said \"hi\""
        self._write_legacy("legacy-comma", columns, rows, legacy_data)
        loaded = research_store.get_snapshot(self.tmp, "legacy-comma", 1)
        self.assertEqual(loaded["rows"], rows)
        self.assertEqual(loaded["hash"], sha256(legacy_data))
        self.assertEqual(loaded["data"], legacy_data)
        listed = research_store.list_snapshots(self.tmp, "legacy-comma")
        self.assertEqual(len(listed), 1)
        compared = research_store.compare_snapshots(self.tmp, "legacy-comma", 1, 1)
        self.assertTrue(compared["identical"])
        self.assertIn("相同", compared["summary"])
        exported = research_store.export_snapshot(self.tmp, "legacy-comma", 1, "csv")
        self.assertEqual(exported["content"], legacy_data + "\n")
        # 旧文件只读不写：读取后内容保持不变。
        self.assertEqual(
            (self.tmp / "research" / "snapshots" / "legacy-comma" / "v1.json").read_text(encoding="utf-8"),
            json.dumps(json.loads((self.tmp / "research" / "snapshots" / "legacy-comma" / "v1.json").read_text(encoding="utf-8")), ensure_ascii=False, indent=2) + "\n",
        )

    def test_legacy_literal_quote_cells_still_load(self) -> None:
        columns = ["label", "value"]
        rows = [['"引号" & <b>', "3"], ["X", "4"]]
        legacy_data = 'label, value\n"引号" & <b>, 3\nX, 4'
        self._write_legacy("legacy-quote", columns, rows, legacy_data)
        loaded = research_store.get_snapshot(self.tmp, "legacy-quote", 1)
        self.assertEqual(loaded["rows"], rows)
        self.assertEqual(loaded["hash"], sha256(legacy_data))
        self.assertEqual(loaded["columns"], columns)

    def test_tampered_legacy_snapshot_is_still_rejected(self) -> None:
        columns = ["date", "note"]
        rows = [["2026-12-30", "a, b"], ["2026-12-31", "c"]]
        legacy_data = "date, note\n2026-12-30, a, b\n2026-12-31, c"
        self._write_legacy("legacy-tampered", columns, rows, legacy_data)
        target = self.tmp / "research" / "snapshots" / "legacy-tampered" / "v1.json"
        record = json.loads(target.read_text(encoding="utf-8"))
        record["rows"][0][1] = "a, c"
        target.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.assertRaises(research_store.StoreError) as ctx:
            research_store.get_snapshot(self.tmp, "legacy-tampered", 1)
        message = str(ctx.exception)
        self.assertTrue(CJK_RE.search(message), message)
        self.assertIn("损坏", message)

    def test_mismatched_columns_with_quoted_commas_still_rejected(self) -> None:
        # 引号内逗号不算分列；未加引号的逗号仍按多列处理并报列数不一致。
        bad = 'date, note\n"2026-12-30", "a, b", extra\n'
        with self.assertRaises(research_store.StoreError) as ctx:
            research_store.save_snapshot(self.tmp, self.payload(data=bad))
        message = str(ctx.exception)
        self.assertIn("列", message)
        self.assertIn("不一致", message)
        self.assertEqual(research_store.list_snapshots(self.tmp), [])


# ---------------------------------------------------------------------------
# 五、charts.py：引号标签与旧的「字面引号」写法兼容
# ---------------------------------------------------------------------------


class ChartQuoteTests(unittest.TestCase):
    def test_quoted_labels_with_commas_and_escaped_quotes(self) -> None:
        spec = (
            "type: line\ntitle: 引号标签\n"
            '"沪深 300, 收盘", 1\n"C ""quoted""", 2\n'
        )
        parsed = charts.parse(spec)
        self.assertEqual(parsed["labels"], ["沪深 300, 收盘", 'C "quoted"'])
        self.assertEqual([item["values"] for item in parsed["series"]], [[1.0, 2.0]])
        html = charts.render(spec)
        self.assertIn("沪深 300, 收盘", html)
        self.assertIn("C &quot;quoted&quot;", html)
        ET.fromstring(html)

    def test_quoted_candlestick_date_labels(self) -> None:
        spec = 'type: candlestick\n"2026-12-29, 开盘", 10, 12, 9, 11\n"2026-12-30", 11, 13, 10, 12\n'
        parsed = charts.parse(spec)
        self.assertEqual(parsed["labels"], ["2026-12-29, 开盘", "2026-12-30"])
        self.assertEqual(len(parsed["candles"]), 2)

    def test_legacy_literal_quotes_stay_literal(self) -> None:
        # 旧写法：标签以引号开头但闭合引号后不是分隔符 → 按字面文本保留，不吞引号。
        spec = 'type: line\nseries: A, B\n"引号" & <b>, 3, 4\nX, 4, 5'
        parsed = charts.parse(spec)
        self.assertEqual(parsed["labels"], ['"引号" & <b>', "X"])
        html = charts.render(spec)
        self.assertIn("&quot;引号&quot; &amp; &lt;b&gt;", html)

    def test_legacy_plain_and_tab_and_fullwidth_rows_unchanged(self) -> None:
        self.assertEqual(charts.parse("type: line\nA, 1\nB, 2")["labels"], ["A", "B"])
        self.assertEqual(charts.parse("type: line\nA\t1\nB\t2")["labels"], ["A", "B"])
        self.assertEqual(charts.parse("type: line\nA，1\nB，2")["labels"], ["A", "B"])
        # 旧的行尾空单元格仍按原规则报列数错误（不静默吞掉）。
        with self.assertRaises(charts.ChartError):
            charts.parse("type: line\nA, 1,\nB, 2")


# ---------------------------------------------------------------------------
# 六、Studio 前端：Node + 极简 DOM stub
# ---------------------------------------------------------------------------


HARNESS_SOURCE = r'''
"use strict";
const path = require("path");
const assert = require("assert");
const repo = process.argv[2];
const jsPath = path.join(repo, "studio", "research.js");

class FakeClassList {
  constructor(el) { this.el = el; }
  _list() { return String(this.el.className || "").split(/\s+/).filter(Boolean); }
  add() { const s = new Set(this._list()); for (const n of arguments) s.add(n); this.el.className = Array.from(s).join(" "); }
  remove() { const s = new Set(this._list()); for (const n of arguments) s.delete(n); this.el.className = Array.from(s).join(" "); }
  contains(name) { return this._list().indexOf(name) !== -1; }
  toggle(name, force) { const has = this.contains(name); const want = force === undefined ? !has : !!force; if (want) this.add(name); else this.remove(name); return want; }
}
class FakeText {
  constructor(text) { this.nodeType = 3; this.tagName = "#text"; this._text = String(text); this.parentNode = null; }
  get textContent() { return this._text; }
}
class FakeElement {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.nodeName = this.tagName;
    this.nodeType = 1;
    this.attributes = {};
    this.children = [];
    this.parentNode = null;
    this._text = "";
    this._listeners = {};
    this._value = null;
    this.hidden = false;
    this.open = false;
    this.multiple = false;
    this.selected = false;
    this.type = "";
    this.files = null;
    this.style = {};
    this.selectionStart = 0;
    this.selectionEnd = 0;
    this.lang = "";
    this.srcdoc = "";
    this.classList = new FakeClassList(this);
  }
  get className() { return this.attributes["class"] || ""; }
  set className(v) { this.attributes["class"] = String(v == null ? "" : v); }
  get id() { return this.attributes["id"] || ""; }
  set id(v) { this.attributes["id"] = String(v); }
  get textContent() { if (this.children.length) return this.children.map((c) => c.textContent).join(""); return this._text; }
  set textContent(v) { this._text = String(v == null ? "" : v); this.children.forEach((c) => { c.parentNode = null; }); this.children = []; }
  get value() {
    if (this.tagName === "SELECT") {
      if (this._value != null) return String(this._value);
      const sel = this.children.find((c) => c.tagName === "OPTION" && c.selected);
      if (sel) return sel.value;
      const first = this.children.find((c) => c.tagName === "OPTION");
      return first ? first.value : "";
    }
    return this._value == null ? "" : String(this._value);
  }
  set value(v) {
    const s = String(v == null ? "" : v);
    this._value = s;
    if (this.tagName === "SELECT") this.options.forEach((o) => { o.selected = o.value === s; });
  }
  get options() { return this.children.filter((c) => c.tagName === "OPTION"); }
  get firstChild() { return this.children[0] || null; }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  setAttribute(name, value) {
    const s = String(value);
    this.attributes[name] = s;
    if (name === "open") this.open = true;
    if (name === "multiple") this.multiple = true;
  }
  removeAttribute(name) { delete this.attributes[name]; if (name === "open") this.open = false; if (name === "multiple") this.multiple = false; }
  appendChild(child) {
    if (!child) return child;
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  append() { for (const node of arguments) { if (node == null) continue; this.appendChild(typeof node === "string" ? new FakeText(node) : node); } return this; }
  removeChild(child) { const index = this.children.indexOf(child); if (index !== -1) { this.children.splice(index, 1); child.parentNode = null; } return child; }
  replaceChildren() {
    this.children.forEach((c) => { c.parentNode = null; });
    this.children = [];
    if (this.tagName === "SELECT") this._value = null;
    this.append.apply(this, arguments);
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  removeEventListener(type, fn) { const list = this._listeners[type] || []; const index = list.indexOf(fn); if (index !== -1) list.splice(index, 1); }
  dispatchEvent(event) {
    if (!event || !event.type) return true;
    if (!event.target) event.target = this;
    if (typeof event.preventDefault !== "function") event.preventDefault = function () {};
    if (typeof event.stopPropagation !== "function") event.stopPropagation = function () {};
    let node = this;
    while (node) {
      const list = (node._listeners[event.type] || []).slice();
      for (const fn of list) fn.call(node, event);
      const handler = node["on" + event.type];
      if (typeof handler === "function") handler.call(node, event);
      if (event.bubbles === false) break;
      node = node.parentNode;
    }
    return true;
  }
  click() { return this.dispatchEvent({ type: "click", bubbles: true, target: this }); }
  focus() {}
  blur() {}
  select() {}
  scrollIntoView() {}
  setRangeText(text, start, end, mode) {
    const value = this.value;
    const s = start == null ? this.selectionStart : start;
    const e = end == null ? this.selectionEnd : end;
    this.value = value.slice(0, s) + text + value.slice(e);
    if (mode === "end") { this.selectionStart = this.selectionEnd = s + text.length; }
    else if (mode === "select") { this.selectionStart = s; this.selectionEnd = s + text.length; }
    else { this.selectionStart = this.selectionEnd = s; }
  }
  showModal() { this.open = true; }
  close() { if (!this.open) return; this.open = false; this.dispatchEvent({ type: "close", bubbles: false, target: this }); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) {
    const out = [];
    const walk = (node) => { for (const child of node.children) { if (child.nodeType === 1) { if (matches(child, selector)) out.push(child); walk(child); } } };
    walk(this);
    return out;
  }
}
const SIMPLE_SELECTOR = /^([a-zA-Z][a-zA-Z0-9-]*)?(?:\.([a-zA-Z0-9_-]+))?(?:\[([a-zA-Z0-9_-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\])?$/;
function matches(el, selector) {
  return String(selector).split(",").some((part) => {
    const m = SIMPLE_SELECTOR.exec(part.trim());
    if (!m) return false;
    if (m[1] && el.tagName !== m[1].toUpperCase()) return false;
    if (m[2] && !el.classList.contains(m[2])) return false;
    if (m[3]) {
      const value = el.getAttribute(m[3]);
      if (value === null) return false;
      const wanted = m[4] !== undefined ? m[4] : m[5] !== undefined ? m[5] : m[6];
      if (wanted !== undefined && value !== wanted) return false;
    }
    return true;
  });
}
class FakeDocument {
  constructor() { this.readyState = "complete"; this.body = new FakeElement("body"); this._listeners = {}; }
  createElement(tag) { return new FakeElement(tag); }
  createElementNS(ns, tag) { return new FakeElement(tag); }
  querySelector(selector) { return this.body.querySelector(selector); }
  querySelectorAll(selector) { return this.body.querySelectorAll(selector); }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  removeEventListener() {}
  dispatchEvent(event) { const list = (this._listeners[event.type] || []).slice(); for (const fn of list) fn.call(this, event); return true; }
}
class FakeEvent {
  constructor(type, init) { this.type = type; this.bubbles = !(init && init.bubbles === false); }
  preventDefault() {}
  stopPropagation() {}
}
class FakeFileReader {
  constructor() { this.result = null; this.onload = null; this.onerror = null; }
  readAsText(file) { this.result = file && typeof file.text === "string" ? file.text : ""; if (typeof this.onload === "function") this.onload(); }
}
function makeWindow() {
  const document = new FakeDocument();
  const timers = new Map();
  let nextTimer = 1;
  const win = {
    document,
    Event: FakeEvent,
    FileReader: FakeFileReader,
    setTimeout: function (fn, ms) { const id = nextTimer++; timers.set(id, { fn: fn, ms: ms }); return id; },
    clearTimeout: function (id) { timers.delete(id); },
    fetch: null
  };
  win.__timers = timers;
  win.__pending = function () { return timers.size; };
  win.__flush = function () {
    const pending = Array.from(timers.entries());
    timers.clear();
    for (const entry of pending) entry[1].fn();
    return pending.map((entry) => entry[1].ms);
  };
  return win;
}
function freshModule(win) {
  global.window = win;
  global.document = win.document;
  delete require.cache[require.resolve(jsPath)];
  return require(jsPath);
}
function q(win, selector) { return win.document.querySelector(selector); }
function field(win, name) { return q(win, '[data-rt-field="' + name + '"]'); }
function fire(el, type) { assert(el, "fire target missing: " + type); el.dispatchEvent({ type: type, bubbles: true, target: el }); }
function setField(win, name, value) {
  const el = field(win, name);
  assert(el, "找不到表单控件 data-rt-field=" + name);
  el.value = value;
  fire(el, "input");
  fire(el, "change");
  return el;
}
function selectMulti(win, name, values) {
  const el = field(win, name);
  el.options.forEach((option) => { option.selected = values.indexOf(option.value) !== -1; });
  fire(el, "input");
  fire(el, "change");
  return el;
}
function setup(win) {
  const toolbar = win.document.createElement("div");
  toolbar.className = "writing-tools";
  toolbar.setAttribute("data-writing-tools", "");
  win.document.body.appendChild(toolbar);
  const editor = win.document.createElement("textarea");
  editor.setAttribute("data-editor", "");
  editor.value = "";
  editor.selectionStart = 0;
  editor.selectionEnd = 0;
  win.document.body.appendChild(editor);
  return { toolbar: toolbar, editor: editor };
}
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
async function settle() { for (let i = 0; i < 10; i++) await tick(); }
const CSV = "date, close, volume\n2026-12-29, 4002.31, 135000\n2026-12-30, 4011.07, 128000\n2026-12-31, 4012.00, 140000\n";
const OHLC = "日期, 开, 高, 低, 收\n2026-12-29, 4000, 4020, 3990, 4002.31\n2026-12-30, 4005, 4030, 4000, 4011.07\n2026-12-31, 4010, 4040, 4008, 4012.00\n";

const scenarios = {};
function scenario(name, fn) { scenarios[name] = fn; }

scenario("pure", async () => {
  const win = { Event: FakeEvent };
  const RT = freshModule(win);
  const csv = {};
  csv.simple = RT.parseCsv("date, close\n2026-12-30, 1\n2026-12-31, 2\n");
  csv.legacyTab = RT.parseCsv("date\tclose\n2026-12-30\t1\n2026-12-31\t2");
  csv.legacyFullwidth = RT.parseCsv("date，close\n2026-12-30，1\n2026-12-31，2");
  csv.bomCrlf = RT.parseCsv("\uFEFFdate, close\r\n2026-12-30, 1\r\n2026-12-31, 2\r\n");
  csv.trailing = RT.parseCsv("date, close   \n2026-12-30, 1 \t\n\n2026-12-31, 2\n\n");
  csv.quoted = RT.parseCsv('label, value, note\n"A, B", 1, "x""y"\n"C\nD", 2, "line1\nline2"\n');
  csv.quotedTabs = RT.parseCsv('"a\tb"\t1\n"a，b"，2');
  csv.literalQuotes = RT.parseCsv('label, value\n"引号" & <b>, 3\n');
  csv.ragged = RT.parseCsv("a, b\n1\n2, 3, 4");
  csv.empty = RT.parseCsv("  \n\n ");
  csv.quotedHeader = RT.parseCsv('"date", "close, adj"\n"2026-12-30", "1,234.5"\n');

  const quotedChart = RT.chartSpec({
    type: "line", title: "引号标签", series: "值",
    data: 'label, value\n"A, B", 1\n"C ""quoted""", 2\n',
    labelCol: "0", valueCols: ["1"]
  });
  const filled = RT.fillFormFromBlock("chart", quotedChart.split("\n").slice(1, -1).join("\n"));
  const quotedRoundTrip = RT.chartSpec(filled);
  const chartErrors = {};
  const expectError = (label, fn) => { try { fn(); chartErrors[label] = ""; } catch (e) { chartErrors[label] = e.message; } };
  expectError("newlineLabel", () => RT.chartSpec({ type: "line", data: 'label, value\n"A\nB", 1\n"C", 2\n', labelCol: "0", valueCols: ["1"] }));
  expectError("newlineAutoSeries", () => RT.chartSpec({ type: "line", data: '"a\nb", "c,d", label\n1, 2, "x"\n3, 4, "y"\n', labelCol: "2", valueCols: ["0", "1"] }));
  expectError("newlineSeries", () => RT.chartSpec({ type: "line", data: "label, value\nA, 1\nB, 2\n", labelCol: "0", valueCols: ["1"], series: "A\nB" }));
  const autoComma = RT.chartSpec({ type: "line", data: '"a,b", "c,d", label\n1, 2, "x"\n3, 4, "y"\n', labelCol: "2", valueCols: ["0", "1"] });

  const backtest = RT.backtestSpec({
    title: "样本外示例", equity: "2026-01-30, 1.0\n2026-02-27, 1.05\n2026-03-31, 1.10\n",
    benchmark: "2026-01-30, 1.0\n2026-02-27, 1.02\n2026-03-31, 1.03\n",
    periods: "12", oosStart: "2026-02-01", oosEnd: "2026-03-31",
    paramFreeze: "2026-01-30", testEvidence: "样本外 2 期未参与参数拟合", outOfSample: "是"
  });
  const btFilled = RT.fillFormFromBlock("backtest", backtest.split("\n").slice(1, -1).join("\n"));
  const btRoundTrip = RT.backtestSpec(btFilled);
  const btErrors = {};
  const expectBtError = (label, fn) => { try { fn(); btErrors[label] = ""; } catch (e) { btErrors[label] = e.message; } };
  expectBtError("endWithoutStart", () => RT.backtestSpec({ equity: "1.0, 1.1", oosEnd: "2026-03-31" }));
  expectBtError("startAfterEnd", () => RT.backtestSpec({ equity: "1.0, 1.1", oosStart: "2026-04-01", oosEnd: "2026-03-31" }));
  expectBtError("legacyMismatch", () => RT.backtestSpec({ equity: "1.0, 1.1", oos: "2026-02-01", oosStart: "2026-02-02" }));
  expectBtError("badOosStart", () => RT.backtestSpec({ equity: "1.0, 1.1", oosStart: "2026-13-40" }));
  expectBtError("badParamFreeze", () => RT.backtestSpec({ equity: "1.0, 1.1", paramFreeze: "明年" }));
  return { csv: csv, quotedChart: quotedChart, quotedRoundTrip: quotedRoundTrip, filledData: filled.data, chartErrors: chartErrors, autoComma: autoComma, backtest: backtest, btRoundTrip: btRoundTrip, btFilled: { oosStart: btFilled.oosStart, oosEnd: btFilled.oosEnd, paramFreeze: btFilled.paramFreeze, testEvidence: btFilled.testEvidence, oos: btFilled.oos }, btErrors: btErrors, version: RT.version };
});

scenario("preview", async () => {
  const win = makeWindow();
  const { editor } = setup(win);
  const calls = [];
  let mode = "ok";
  const HTML = '<figure class="chart-figure"><svg role="img" aria-label="预览"><text>ok</text></svg></figure>';
  win.fetch = async function (url, init) {
    const body = JSON.parse((init && init.body) || "{}");
    calls.push({ url: url, method: init.method, headers: init.headers, body: body });
    if (mode === "network") throw new Error("boom");
    if (mode === "404") return { ok: false, status: 404, text: async () => JSON.stringify({ error: "未找到" }) };
    if (mode === "400") return { ok: false, status: 400, text: async () => JSON.stringify({ error: "图表数值无法识别：abc（第 2 行）" }) };
    if (mode === "malformed") return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true }) };
    return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true, html: HTML }) };
  };
  const RT = freshModule(win);
  q(win, "[data-research-tool]").click();
  const frame = q(win, "[data-rt-chart-preview]");
  const fallback = q(win, "[data-rt-chart-fallback]");
  assert(frame, "应创建图表预览 iframe");
  const initialDelays = win.__flush();
  await settle();
  const initial = {
    delays: initialDelays, calls: calls.length, sandbox: frame.getAttribute("sandbox"),
    hidden: frame.hidden, srcdoc: frame.srcdoc, fallback: fallback.textContent,
    fallbackHidden: fallback.hidden, status: RT.getState().chartPreview.status,
    note: q(win, "[data-rt-chart-live-note]").textContent
  };
  setField(win, "chart.title", "实时预览");
  setField(win, "chart.source", "示例数据（合成）");
  setField(win, "chart.asOf", "2026-12-31");
  const perType = [];
  for (const type of RT.CHART_TYPES) {
    setField(win, "chart.type", type);
    setField(win, "chart.data", type === "candlestick" ? OHLC : CSV);
    if (type === "dual") {
      selectMulti(win, "chart.valueCols", ["1", "2"]);
      setField(win, "chart.series", "沪深300, 成交额");
      setField(win, "chart.right", "成交额");
      setField(win, "chart.unitRight", "手");
    } else if (type === "candlestick") {
      /* 默认列映射 0..4 */
    } else {
      selectMulti(win, "chart.valueCols", ["1"]);
      setField(win, "chart.series", "沪深300");
    }
    const before = calls.length;
    const delays = win.__flush();
    await settle();
    const last = calls[calls.length - 1];
    perType.push({
      type: type, fetchDelta: calls.length - before, delays: delays,
      sandbox: frame.getAttribute("sandbox"), srcdoc: frame.srcdoc, hidden: frame.hidden,
      fallbackHidden: fallback.hidden, fallbackText: fallback.textContent,
      previewStart: q(win, '[data-rt-preview="chart"]').textContent.slice(0, 12),
      status: RT.getState().chartPreview.status,
      url: last ? last.url : "", method: last ? last.method : "",
      spec: last ? last.body.spec : "", lang: last ? last.body.lang : "",
      contentType: last ? last.headers["Content-Type"] : ""
    });
  }
  // 英文版式：编辑器 lang=en 时预览请求带 lang:"en"。
  editor.lang = "en";
  setField(win, "chart.title", "English preview");
  win.__flush();
  await settle();
  const english = { lang: calls[calls.length - 1].body.lang, specHasTitle: calls[calls.length - 1].body.spec.indexOf("English preview") !== -1 };
  editor.lang = "zh-CN";

  // 去抖：连续输入只保留最后一次 300ms 定时器，只发一次请求。
  const beforeDebounce = calls.length;
  setField(win, "chart.title", "去抖一");
  setField(win, "chart.title", "去抖二");
  setField(win, "chart.title", "去抖三");
  const pendingBefore = win.__pending();
  const debounceDelays = win.__flush();
  await settle();
  const debounce = {
    pendingBefore: pendingBefore, delays: debounceDelays, delta: calls.length - beforeDebounce,
    hasLatest: calls[calls.length - 1].body.spec.indexOf("去抖三") !== -1,
    hasOlder: calls[calls.length - 1].body.spec.indexOf("去抖二") !== -1
  };

  // 前端校验失败：中文错误、不发请求、清空 iframe。
  const beforeInvalid = calls.length;
  setField(win, "chart.type", "line");
  setField(win, "chart.series", "沪深300");
  setField(win, "chart.data", "date, close\n2026-12-30, abc\n2026-12-31, 2\n");
  win.__flush();
  await settle();
  const invalid = {
    delta: calls.length - beforeInvalid, fallback: fallback.textContent,
    hidden: frame.hidden, srcdoc: frame.srcdoc, status: RT.getState().chartPreview.status,
    note: q(win, "[data-rt-chart-live-note]").textContent,
    preview: q(win, '[data-rt-preview="chart"]').textContent.slice(0, 90)
  };
  setField(win, "chart.data", CSV);
  win.__flush();
  await settle();
  const recoveredFromInvalid = { status: RT.getState().chartPreview.status, srcdoc: frame.srcdoc, hidden: frame.hidden, fallbackHidden: fallback.hidden };

  // 服务端 400：显示服务端中文错误并回退，块文本预览仍可用。
  mode = "400";
  setField(win, "chart.title", "服务端错误回退");
  win.__flush();
  await settle();
  const serverError = {
    fallback: fallback.textContent, hidden: frame.hidden, srcdoc: frame.srcdoc,
    status: RT.getState().chartPreview.status,
    note: q(win, "[data-rt-chart-live-note]").textContent,
    previewHasFence: q(win, '[data-rt-preview="chart"]').textContent.indexOf("~~~chart") !== -1
  };
  mode = "network";
  setField(win, "chart.title", "网络不可用");
  win.__flush();
  await settle();
  const network = { fallback: fallback.textContent, hidden: frame.hidden, status: RT.getState().chartPreview.status };
  mode = "404";
  setField(win, "chart.title", "接口未接入");
  win.__flush();
  await settle();
  const notFound = { fallback: fallback.textContent, hidden: frame.hidden, status: RT.getState().chartPreview.status };
  mode = "malformed";
  setField(win, "chart.title", "返回缺字段");
  win.__flush();
  await settle();
  const malformed = { fallback: fallback.textContent, hidden: frame.hidden, status: RT.getState().chartPreview.status };
  mode = "ok";
  setField(win, "chart.title", "恢复预览");
  win.__flush();
  await settle();
  const recovered = {
    srcdoc: frame.srcdoc, hidden: frame.hidden, fallbackHidden: fallback.hidden,
    status: RT.getState().chartPreview.status, fallback: fallback.textContent,
    note: q(win, "[data-rt-chart-live-note]").textContent
  };
  return {
    html: HTML, initial: initial, perType: perType, english: english, debounce: debounce,
    invalid: invalid, recoveredFromInvalid: recoveredFromInvalid, serverError: serverError,
    network: network, notFound: notFound, malformed: malformed, recovered: recovered,
    totalCalls: calls.length
  };
});

scenario("bridge", async () => {
  const win = makeWindow();
  const { editor } = setup(win);
  const apiCalls = [];
  win.Studio = {
    api: async function (path, options) { apiCalls.push({ path: path, options: options }); return { ok: true, html: "<svg></svg>" }; }
  };
  let fetchCalls = 0;
  win.fetch = async function () { fetchCalls += 1; throw new Error("不应走 fetch"); };
  const RT = freshModule(win);
  editor.lang = "en";
  q(win, "[data-research-tool]").click();
  win.__flush();
  await settle();
  setField(win, "chart.title", "Bridge preview");
  setField(win, "chart.data", CSV);
  win.__flush();
  await settle();
  const frame = q(win, "[data-rt-chart-preview]");
  return {
    apiCalls: apiCalls.map((c) => ({ path: c.path, method: c.options.method, body: c.options.body })),
    fetchCalls: fetchCalls, srcdoc: frame.srcdoc, sandbox: frame.getAttribute("sandbox"),
    status: RT.getState().chartPreview.status
  };
});

(async () => {
  const report = { scenarios: {} };
  for (const name of Object.keys(scenarios)) {
    try {
      report.scenarios[name] = { ok: true, data: await scenarios[name]() };
    } catch (error) {
      report.scenarios[name] = { ok: false, error: String((error && error.stack) || error) };
    }
  }
  process.stdout.write(JSON.stringify(report));
})().catch((error) => { process.stderr.write(String((error && error.stack) || error)); process.exit(1); });
'''


def find_node() -> str | None:
    candidates: list[str] = []
    env = os.environ.get("NODE")
    if env:
        candidates.append(env)
    candidates.append(
        r"C:\Users\q1778\AppData\Roaming\fnm\node-versions\v24.24.0\installation\node.exe"
    )
    which = shutil.which("node")
    if which:
        candidates.append(which)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def block_content(text: str) -> str:
    lines = text.split("\n")
    assert lines and lines[0].startswith("~~~"), lines[:1]
    assert lines[-1] == "~~~", lines[-1:]
    return "\n".join(lines[1:-1])


class ResearchJsTests(unittest.TestCase):
    """Node 真实加载 studio/research.js：CSV、回测新字段、安全图表预览。"""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.tmp = Path(tempfile.mkdtemp(prefix="edward-v42-research-"))
        cls.addClassCleanup(remove_tree, cls.tmp)
        cls.node = find_node()
        cls.report: dict | None = None
        cls.returncode: int | None = None
        cls.raw_stdout = ""
        cls.raw_stderr = ""
        if not RESEARCH_JS.is_file():
            raise unittest.SkipTest("studio/research.js 不存在")
        if not cls.node:
            raise unittest.SkipTest("找不到 Node.js（可用 NODE 环境变量指定）")
        harness = cls.tmp / "harness.cjs"
        harness.write_text(HARNESS_SOURCE, encoding="utf-8")
        env = dict(os.environ)
        env.pop("NODE_OPTIONS", None)
        completed = subprocess.run(
            [cls.node, str(harness), str(REPO_ROOT)],
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            env=env,
        )
        cls.returncode = completed.returncode
        cls.raw_stdout = completed.stdout or ""
        cls.raw_stderr = completed.stderr or ""
        if cls.returncode == 0:
            try:
                cls.report = json.loads(cls.raw_stdout)
            except json.JSONDecodeError:
                cls.report = None

    def scenario(self, name: str) -> dict:
        self.assertEqual(
            self.returncode,
            0,
            f"Node harness 退出码 {self.returncode}\nSTDOUT:\n{self.raw_stdout[:1500]}\nSTDERR:\n{self.raw_stderr[:4000]}",
        )
        self.assertIsNotNone(self.report, f"harness 输出不是 JSON：{self.raw_stdout[:600]}")
        scenarios = self.report["scenarios"]
        self.assertIn(name, scenarios, f"缺少场景 {name}；已有：{list(scenarios)}")
        item = scenarios[name]
        self.assertTrue(item["ok"], f"场景 {name} 失败：\n{item.get('error', '')}")
        return item["data"]

    # ---- 纯函数：CSV 与回测新字段 ----

    def test_parse_csv_rfc4180_and_legacy(self) -> None:
        csv = self.scenario("pure")["csv"]
        self.assertEqual(csv["simple"], {"header": ["date", "close"], "rows": [["2026-12-30", "1"], ["2026-12-31", "2"]], "width": 2, "error": ""})
        self.assertEqual(csv["legacyTab"]["header"], ["date", "close"])
        self.assertEqual(csv["legacyFullwidth"]["rows"], [["2026-12-30", "1"], ["2026-12-31", "2"]])
        self.assertEqual(csv["bomCrlf"]["header"], ["date", "close"])
        self.assertEqual(csv["bomCrlf"]["rows"], [["2026-12-30", "1"], ["2026-12-31", "2"]])
        self.assertEqual(csv["trailing"]["rows"], [["2026-12-30", "1"], ["2026-12-31", "2"]])
        self.assertEqual(csv["quoted"]["header"], ["label", "value", "note"])
        self.assertEqual(
            csv["quoted"]["rows"],
            [["A, B", "1", 'x"y'], ["C\nD", "2", "line1\nline2"]],
        )
        self.assertEqual(csv["quotedTabs"]["header"], ["a\tb", "1"])
        self.assertEqual(csv["quotedTabs"]["rows"], [["a，b", "2"]])
        self.assertEqual(csv["literalQuotes"]["rows"], [['"引号" & <b>', "3"]])
        self.assertEqual(csv["ragged"]["header"], ["a", "b", "列3"])
        self.assertEqual(csv["ragged"]["rows"], [["1", "", ""], ["2", "3", "4"]])
        self.assertEqual(csv["ragged"]["width"], 3)
        self.assertIn("还没有数据", csv["empty"]["error"])
        self.assertEqual(csv["quotedHeader"]["header"], ["date", "close, adj"])
        self.assertEqual(csv["quotedHeader"]["rows"], [["2026-12-30", "1,234.5"]])

    def test_chart_spec_quotes_labels_and_round_trips(self) -> None:
        data = self.scenario("pure")
        spec = data["quotedChart"]
        self.assertIn('"A, B", 1', spec)
        self.assertIn('"C ""quoted""", 2', spec)
        self.assertEqual(data["quotedRoundTrip"], spec)
        self.assertIn('"A, B"', data["filledData"])
        parsed = charts.parse(block_content(spec))
        self.assertEqual(parsed["labels"], ["A, B", 'C "quoted"'])
        html = charts.render(block_content(spec))
        self.assertIn("A, B", html)
        self.assertIn("C &quot;quoted&quot;", html)
        ET.fromstring(html)
        errors = data["chartErrors"]
        self.assertIn("换行", errors["newlineLabel"])
        self.assertIn("序列名", errors["newlineAutoSeries"])
        self.assertIn("换行", errors["newlineAutoSeries"])
        self.assertIn("换行", errors["newlineSeries"])
        # 列名里的逗号/竖线在自动取序列名时会被替换为空格（既有行为），不会破坏 series: 行。
        self.assertIn("series: a b, c d", data["autoComma"])

    def test_backtest_spec_new_oos_fields_round_trip(self) -> None:
        data = self.scenario("pure")
        spec = data["backtest"]
        for fragment in (
            "oos_start: 2026-02-01",
            "oos_end: 2026-03-31",
            "param_freeze: 2026-01-30",
            "test_evidence: 样本外 2 期未参与参数拟合",
            "out_of_sample: 是",
            "periods: 12",
        ):
            self.assertIn(fragment, spec)
        self.assertEqual(data["btRoundTrip"], spec)
        self.assertEqual(data["btFilled"]["oosStart"], "2026-02-01")
        self.assertEqual(data["btFilled"]["oosEnd"], "2026-03-31")
        self.assertEqual(data["btFilled"]["paramFreeze"], "2026-01-30")
        self.assertEqual(data["btFilled"]["testEvidence"], "样本外 2 期未参与参数拟合")
        html = research.backtest_report(block_content(spec))
        self.assertIn('data-oos-status="verified"', html)
        self.assertIn("2026-02-27 至 2026-03-31（2 个净值点", html)
        self.assertNotIn("backtest-warnings", html)
        errors = data["btErrors"]
        self.assertIn("缺少 oos_start", errors["endWithoutStart"])
        self.assertIn("不合法", errors["startAfterEnd"])
        self.assertIn("不一致", errors["legacyMismatch"])
        self.assertIn("oos_start", errors["badOosStart"])
        self.assertIn("param_freeze", errors["badParamFreeze"])
        for message in errors.values():
            self.assertTrue(CJK_RE.search(message), message)

    # ---- 实时预览：8 类图 + 沙箱 iframe ----

    def test_preview_renders_all_eight_chart_types_in_sandboxed_iframe(self) -> None:
        data = self.scenario("preview")
        self.assertEqual(data["html"].count("<svg"), 1)
        per_type = data["perType"]
        self.assertEqual(
            [item["type"] for item in per_type],
            ["line", "bar", "area", "equity", "drawdown", "volume", "candlestick", "dual"],
        )
        for item in per_type:
            with self.subTest(type=item["type"]):
                self.assertEqual(item["fetchDelta"], 1, "每次有效输入应只发一次预览请求")
                self.assertEqual(item["url"], "/api/manage/chart-preview")
                self.assertEqual(item["method"], "POST")
                self.assertEqual(item["contentType"], "application/json")
                self.assertEqual(item["lang"], "zh")
                self.assertEqual(item["delays"], [300], "去抖约 300ms")
                # 关键安全断言：sandbox 属性必须存在且为空（无 allow-scripts / allow-same-origin）。
                self.assertEqual(item["sandbox"], "")
                self.assertNotIn("allow-scripts", item["sandbox"])
                self.assertNotIn("allow-same-origin", item["sandbox"])
                self.assertEqual(item["srcdoc"], data["html"], "服务端 HTML 只能写入 iframe.srcdoc")
                self.assertFalse(item["hidden"])
                self.assertTrue(item["fallbackHidden"])
                self.assertEqual(item["fallbackText"], "")
                self.assertEqual(item["status"], "ready")
                self.assertTrue(item["previewStart"].startswith("~~~chart"), "块文本预览仍保留")
                # 预览接口按 charts.render(spec) 接收块正文：发送的 spec 不应带 ~~~chart 围栏。
                self.assertFalse(item["spec"].startswith("~~~"), "预览 spec 应为块正文，不带围栏")
                self.assertNotIn("~~~", item["spec"])
                # 真实走 Python 图表引擎：8 类规格都能被 charts.parse/render 解析渲染。
                parsed = charts.parse(item["spec"])
                self.assertEqual(parsed["type"], item["type"])
                html = charts.render(item["spec"])
                self.assertIn('class="chart-figure"', html)
                self.assertNotIn("<script", html)
        self.assertEqual(data["english"], {"lang": "en", "specHasTitle": True})
        self.assertEqual(data["totalCalls"], 16)

    def test_preview_initial_empty_form_does_not_request(self) -> None:
        initial = self.scenario("preview")["initial"]
        self.assertEqual(initial["calls"], 0, "空表单不应发预览请求")
        self.assertEqual(initial["sandbox"], "")
        self.assertTrue(initial["hidden"])
        self.assertEqual(initial["srcdoc"], "")
        self.assertIn("无法生成图表预览", initial["fallback"])
        self.assertIn("还没有数据", initial["fallback"])
        self.assertFalse(initial["fallbackHidden"])
        self.assertEqual(initial["status"], "invalid")
        self.assertIn("未发送预览请求", initial["note"])

    def test_preview_debounces_input_changes(self) -> None:
        debounce = self.scenario("preview")["debounce"]
        self.assertEqual(debounce["pendingBefore"], 1, "连续输入应合并为一个待触发定时器")
        self.assertEqual(debounce["delays"], [300])
        self.assertEqual(debounce["delta"], 1, "连续输入只发一次预览请求")
        self.assertTrue(debounce["hasLatest"])
        self.assertFalse(debounce["hasOlder"])

    def test_preview_validation_error_is_chinese_and_sends_nothing(self) -> None:
        data = self.scenario("preview")
        invalid = data["invalid"]
        self.assertEqual(invalid["delta"], 0, "前端校验失败不应发送预览请求")
        self.assertIn("无法生成图表预览", invalid["fallback"])
        self.assertIn("不是数字", invalid["fallback"])
        self.assertTrue(CJK_RE.search(invalid["fallback"]))
        self.assertTrue(invalid["hidden"])
        self.assertEqual(invalid["srcdoc"], "")
        self.assertEqual(invalid["status"], "invalid")
        self.assertIn("未发送预览请求", invalid["note"])
        self.assertIn("无法生成", invalid["preview"], "校验失败时块文本预览显示中文错误")
        self.assertIn("不是数字", invalid["preview"])
        recovered = data["recoveredFromInvalid"]
        self.assertEqual(recovered["status"], "ready")
        self.assertEqual(recovered["srcdoc"], data["html"])
        self.assertFalse(recovered["hidden"])
        self.assertTrue(recovered["fallbackHidden"])

    def test_preview_server_error_and_unavailable_fall_back_gracefully(self) -> None:
        data = self.scenario("preview")
        server = data["serverError"]
        self.assertIn("实时预览暂不可用", server["fallback"])
        self.assertIn("图表数值无法识别：abc（第 2 行）", server["fallback"])
        self.assertIn("仍可查看上方块文本预览并插入正文", server["fallback"])
        self.assertTrue(server["hidden"])
        self.assertEqual(server["srcdoc"], "")
        self.assertEqual(server["status"], "fallback")
        self.assertIn("已回退到块文本预览", server["note"])
        self.assertTrue(server["previewHasFence"], "服务端出错时块文本预览不受影响")

        network = data["network"]
        self.assertIn("无法连接 Local Studio", network["fallback"])
        self.assertTrue(network["hidden"])
        self.assertEqual(network["status"], "fallback")
        not_found = data["notFound"]
        self.assertIn("尚未接入图表预览接口", not_found["fallback"])
        self.assertIn("/api/manage/chart-preview", not_found["fallback"])
        self.assertTrue(not_found["hidden"])
        malformed = data["malformed"]
        self.assertIn("无法识别的数据", malformed["fallback"])
        self.assertTrue(malformed["hidden"])

        recovered = data["recovered"]
        self.assertEqual(recovered["srcdoc"], data["html"])
        self.assertFalse(recovered["hidden"])
        self.assertTrue(recovered["fallbackHidden"])
        self.assertEqual(recovered["status"], "ready")
        self.assertEqual(recovered["fallback"], "")

    def test_preview_prefers_optional_studio_bridge_and_lang(self) -> None:
        data = self.scenario("bridge")
        self.assertEqual(len(data["apiCalls"]), 1)
        call = data["apiCalls"][0]
        self.assertEqual(call["path"], "/api/manage/chart-preview")
        self.assertEqual(call["method"], "POST")
        self.assertEqual(call["body"]["lang"], "en")
        self.assertIn("title: Bridge preview", call["body"]["spec"])
        self.assertEqual(data["fetchCalls"], 0, "有 window.Studio.api 时不应再走 fetch")
        self.assertEqual(data["srcdoc"], "<svg></svg>")
        self.assertEqual(data["sandbox"], "")
        self.assertEqual(data["status"], "ready")

    # ---- 静态安全契约 ----

    def test_preview_source_only_uses_sandboxed_srcdoc(self) -> None:
        source = RESEARCH_JS.read_text(encoding="utf-8")
        self.assertIn('setAttribute("sandbox", "")', source)
        self.assertIn("cp.frame.srcdoc = html", source)
        self.assertIn("/api/manage/chart-preview", source)
        self.assertNotIn("allow-scripts", source)
        self.assertNotIn("allow-same-origin", source)
        for pattern, label in (
            (r"\.innerHTML\s*=", "innerHTML 赋值"),
            (r"\.outerHTML\s*=", "outerHTML 赋值"),
            (r"insertAdjacentHTML", "insertAdjacentHTML"),
            (r"document\.write", "document.write"),
            (r"\beval\s*\(", "eval("),
            (r"new\s+Function\s*\(", "new Function"),
            (r"https?://", "外部 URL"),
        ):
            with self.subTest(pattern=label):
                self.assertIsNone(re.search(pattern, source), f"research.js 不应出现 {label}")
        # 预览接口只接受相对路径；用户文本不进入 iframe 之外的 HTML 写入路径。
        self.assertNotIn("frame.innerHTML", source)
        self.assertNotIn("contentDocument", source)

    def test_preview_css_layout_and_responsive_rules(self) -> None:
        css = RESEARCH_CSS.read_text(encoding="utf-8")
        for fragment in (
            ".research-tool .rt-preview-row",
            "grid-template-columns: minmax(0, 1fr) minmax(0, 1fr)",
            ".research-tool .rt-chart-frame",
            ".research-tool .rt-chart-frame[hidden]",
            ".research-tool .rt-chart-fallback",
            ".research-tool .rt-chart-fallback.is-error",
        ):
            self.assertIn(fragment, css)
        narrow = css[css.index("@media (max-width: 760px)"):]
        self.assertIn(".research-tool .rt-preview-row", narrow)
        self.assertNotIn("url(", css)
        self.assertNotIn("@import", css)

    def test_research_js_syntax(self) -> None:
        node = self.node or find_node()
        if not node:
            self.skipTest("找不到 Node.js")
        completed = subprocess.run(
            [node, "--check", str(RESEARCH_JS)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)


if __name__ == "__main__":
    unittest.main()
