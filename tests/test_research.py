"""研究模块 research.py 的单元测试。

覆盖：专题读取/关联/渲染与转义、回测指标的手算对照（累计/年化/波动率/最大回撤/
夏普/基准/超额/Beta）、缺数据不虚构、边界与错误输入、观点复盘卡片、数据快照卡片。
"""

from __future__ import annotations

import datetime as dt
import html as html_module
import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import research

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
METRIC_RE = re.compile(
    r'<dd class="backtest-value" data-metric="([a-z_]+)" data-value="([^"]*)">([^<]*)</dd>'
)
XSS_MARKERS = ("<script", "<img", "<iframe")
# 原始 HTML 里不应该出现这些危险标签（转义后的 &lt;img …&gt; 纯文本不算）。
XSS_TAG_RE = re.compile(r"<\s*(?:script|img|iframe|svg|b|i|u)\b", re.IGNORECASE)


def metrics(html: str) -> dict[str, dict[str, str]]:
    """从回测报告里抽出 data-metric → {raw, text}。"""

    return {
        match.group(1): {
            "raw": html_module.unescape(match.group(2)),
            "text": html_module.unescape(match.group(3)),
        }
        for match in METRIC_RE.finditer(html)
    }


def note_of(html: str, css: str) -> str:
    """取出 ``<p class="backtest-note {css}">…</p>`` 整段（含标签）。"""

    match = re.search(rf'<p class="backtest-note {re.escape(css)}">.*?</p>', html, re.DOTALL)
    assert match is not None, f"找不到 {css} 说明行"
    return match.group(0)


class FakePost:
    """模拟 build.Post：published 是 date，topics 是 list[str]；也可故意不设 topics。"""

    def __init__(
        self,
        slug: str,
        title: str,
        published,
        *,
        topics=None,
        draft: bool = False,
        summary: str = "",
        as_of: str = "",
    ):
        self.slug = slug
        self.title = title
        self.published = published
        self.draft = draft
        self.summary = summary
        self.as_of = as_of
        if topics is not None:
            self.topics = topics


class ResearchTestCase(unittest.TestCase):
    def assert_research_error(self, func, *args, **kwargs) -> str:
        with self.assertRaises(research.ResearchError) as ctx:
            func(*args, **kwargs)
        message = str(ctx.exception)
        self.assertRegex(message, CJK_RE, f"错误消息应为中文：{message!r}")
        return message


# ---------------------------------------------------------------------------
# 一、load_topics
# ---------------------------------------------------------------------------


class LoadTopicsTests(ResearchTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="en-topics-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def write(self, payload, encoding: str = "utf-8") -> Path:
        folder = self.base / "research"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "topics.json"
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        path.write_text(text, encoding=encoding)
        return path

    def test_missing_file_returns_empty_list(self):
        self.assertEqual(research.load_topics(self.base), [])
        self.assertEqual(research.load_topics(self.base / "not-created-yet"), [])

    def test_topics_object_form(self):
        self.write({"topics": [{"id": "macro", "title": "宏观"}, {"id": "quant", "title": "量化"}]})
        topics = research.load_topics(self.base)
        self.assertEqual([item["id"] for item in topics], ["macro", "quant"])
        self.assertEqual(topics[0]["title"], "宏观")

    def test_plain_list_form(self):
        self.write([{"id": "macro", "title": "宏观"}])
        self.assertEqual(research.load_topics(self.base)[0]["id"], "macro")

    def test_utf8_bom_is_accepted(self):
        self.write({"topics": [{"id": "macro", "title": "宏观"}]}, encoding="utf-8-sig")
        self.assertEqual(research.load_topics(self.base)[0]["title"], "宏观")

    def test_id_is_stripped_and_returned_as_copy(self):
        self.write({"topics": [{"id": "  macro  ", "title": "宏观", "extra": 1}]})
        topics = research.load_topics(self.base)
        self.assertEqual(topics[0]["id"], "macro")
        self.assertEqual(topics[0]["extra"], 1)
        topics[0]["title"] = "被改动"
        self.assertEqual(research.load_topics(self.base)[0]["title"], "宏观")

    def test_invalid_json_raises_value_error(self):
        self.write("{ not json ]")
        with self.assertRaises(ValueError) as ctx:
            research.load_topics(self.base)
        self.assertIsInstance(ctx.exception, research.ResearchError)
        self.assertIn("JSON", str(ctx.exception))

    def test_invalid_shapes_raise(self):
        bad_payloads = [
            '"just a string"',
            "123",
            "null",
            '{"topics": "not-a-list"}',
            '{"other": []}',
            "[1, 2]",
            '[{"title": "缺少 id"}]',
            '[{"id": "   "}]',
            '[{"id": 5}]',
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                self.write(payload)
                with self.assertRaises(ValueError):
                    research.load_topics(self.base)

    def test_duplicate_ids_raise(self):
        self.write({"topics": [{"id": "macro"}, {"id": "macro"}]})
        message = self.assert_research_error(research.load_topics, self.base)
        self.assertIn("重复", message)
        self.assertIn("macro", message)

    def test_shipped_topics_file_is_valid(self):
        repo_root = Path(__file__).resolve().parents[1]
        topics = research.load_topics(repo_root)
        raw = (repo_root / "research" / "topics.json").read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertIn("topics", data)
        self.assertIsInstance(topics, list)
        for topic in topics:
            self.assertTrue(topic.get("id"))
            self.assertTrue(topic.get("title"))
        # 已随仓库发布示例专题（市场观察示例），其余专题由作者自行添加。
        self.assertIn("market-watch", {topic["id"] for topic in topics})


# ---------------------------------------------------------------------------
# 二、topic_posts
# ---------------------------------------------------------------------------


class TopicPostsTests(unittest.TestCase):
    def test_only_published_matching_posts_sorted_desc(self):
        posts = [
            FakePost("a", "A", date(2026, 1, 2), topics=["macro"]),
            FakePost("b", "B", date(2026, 3, 1), topics=["macro", "other"]),
            FakePost("c", "C", date(2026, 2, 1), topics=["other"]),
            FakePost("d", "D", date(2026, 4, 1), topics=["macro"], draft=True),
            FakePost("e", "E", date(2026, 5, 1), topics=[]),
            FakePost("old", "Old", date(2026, 6, 1)),  # 没有 topics 属性
        ]
        result = research.topic_posts({"id": "macro"}, posts)
        self.assertEqual([post.slug for post in result], ["b", "a"])

    def test_dict_posts_and_string_dates(self):
        posts = [
            {"slug": "d1", "title": "D1", "published": "2026-05-01", "topics": ["macro"]},
            {"slug": "d2", "title": "D2", "date": "2026-07-01", "topics": ["macro"]},
            {"slug": "d3", "title": "D3", "published": "2026-08-01", "topics": ["macro"], "draft": True},
            {"slug": "d4", "title": "D4", "published": "2026-09-01"},
        ]
        result = research.topic_posts({"id": "macro"}, posts)
        self.assertEqual([post["slug"] for post in result], ["d2", "d1"])

    def test_missing_topics_attribute_does_not_crash(self):
        posts = [FakePost("x", "X", date(2026, 1, 2)), object()]
        self.assertEqual(research.topic_posts({"id": "macro"}, posts), [])

    def test_case_insensitive_and_whitespace(self):
        posts = [FakePost("a", "A", date(2026, 1, 2), topics=[" Macro "])]
        self.assertEqual(len(research.topic_posts({"id": "macro"}, posts)), 1)
        self.assertEqual(len(research.topic_posts({"id": "MACRO"}, posts)), 1)

    def test_same_day_sorted_by_slug(self):
        posts = [
            FakePost("b", "B", date(2026, 1, 2), topics=["macro"]),
            FakePost("a", "A", date(2026, 1, 2), topics=["macro"]),
            FakePost("c", "C", date(2026, 1, 2), topics=["macro"]),
        ]
        self.assertEqual([p.slug for p in research.topic_posts({"id": "macro"}, posts)], ["a", "b", "c"])

    def test_missing_date_sorts_last(self):
        posts = [
            FakePost("no-date", "无日期", None, topics=["macro"]),
            FakePost("dated", "有日期", date(2026, 1, 2), topics=["macro"]),
        ]
        self.assertEqual(
            [p.slug for p in research.topic_posts({"id": "macro"}, posts)], ["dated", "no-date"]
        )

    def test_empty_inputs(self):
        self.assertEqual(research.topic_posts({"id": "macro"}, []), [])
        self.assertEqual(research.topic_posts({"id": ""}, [FakePost("a", "A", date(2026, 1, 2), topics=[""])]), [])
        self.assertEqual(research.topic_posts({}, [FakePost("a", "A", date(2026, 1, 2), topics=["x"])]), [])
        # 类型不符时安全返回空列表，不抛异常
        self.assertEqual(research.topic_posts("bad", []), [])
        self.assertEqual(research.topic_posts("bad", [FakePost("a", "A", date(2026, 1, 2), topics=["x"])]), [])


# ---------------------------------------------------------------------------
# 三、topic_page
# ---------------------------------------------------------------------------


TOPIC = {
    "id": "china-macro",
    "title": "中国宏观流动性",
    "title_en": "China Macro Liquidity",
    "summary": "跟踪社融、M2 与银行间利率。",
    "description": "第一段：社融是实体融资需求的代理变量。\n\n第二段：结合利率与信用两条线索。",
    "conclusions": ["社融增速见底", "利率中枢下移"],
    "updates": ["2026-06-30 | 补充 5 月社融数据", "2026-12-31 | 年度回顾与框架修订"],
    "data": ["2026-12-31 | 社融存量同比：8.2%"],
    "sources": [
        "中国人民银行 | https://www.pbc.gov.cn/ | 2026-12-31 | 社融存量",
        "内部整理 | 无链接 | 2026-12-01 | 手工核对",
    ],
}

TOPIC_POSTS = [
    FakePost("macro-2026-q1", "一季度社融前瞻", date(2026, 1, 2), topics=["china-macro"],
             summary="摘要一：信用脉冲的领先意义", as_of="2025-12-31"),
    FakePost("macro-2026-h1", "上半年回顾", date(2026, 6, 30), topics=["china-macro"],
             summary="摘要二：政府债的贡献"),
    FakePost("macro-draft", "尚未发布的草稿", date(2026, 7, 1), topics=["china-macro"], draft=True),
    FakePost("other-topic", "别的专题文章", date(2026, 3, 1), topics=["other"]),
]


class TopicPageTests(ResearchTestCase):
    def page(self, topic=None, posts=None, root="") -> str:
        return research.topic_page(topic if topic is not None else TOPIC,
                                   TOPIC_POSTS if posts is None else posts, root)

    def test_article_wrapper(self):
        html = self.page()
        self.assertTrue(html.startswith('<article class="topic-page" data-topic-id="china-macro">'))
        self.assertTrue(html.endswith("</article>"))
        ET.fromstring(html)  # 整段可按 XML 解析

    def test_header_fields(self):
        html = self.page()
        self.assertIn('<h1 class="topic-title">中国宏观流动性</h1>', html)
        self.assertIn('<p class="topic-title-en" lang="en">China Macro Liquidity</p>', html)
        self.assertIn('<p class="topic-summary">跟踪社融、M2 与银行间利率。</p>', html)
        description = re.search(r'<div class="topic-description">.*?</div>', html, re.DOTALL).group(0)
        self.assertEqual(description.count("<p>"), 2)
        self.assertIn("第一段：社融是实体融资需求的代理变量。", description)
        self.assertIn("第二段：结合利率与信用两条线索。", description)

    def test_conclusions(self):
        html = self.page()
        self.assertIn('<li class="topic-conclusion">社融增速见底</li>', html)
        self.assertIn('<li class="topic-conclusion">利率中枢下移</li>', html)
        self.assertEqual(html.count('class="topic-conclusion"'), 2)

    def test_conclusions_accept_text_and_list(self):
        as_text = self.page({"id": "t", "title": "T", "conclusions": "结论一\n结论二\n\n结论三"})
        self.assertEqual(as_text.count('class="topic-conclusion"'), 3)
        self.assertIn("结论三", as_text)
        single = self.page({"id": "t", "title": "T", "conclusions": "只有一条结论"})
        self.assertEqual(single.count('class="topic-conclusion"'), 1)

    def test_updates(self):
        html = self.page()
        self.assertIn('<time datetime="2026-06-30">2026-06-30</time>', html)
        self.assertIn('<span class="topic-update-text">补充 5 月社融数据</span>', html)
        self.assertIn('<span class="topic-update-text">年度回顾与框架修订</span>', html)
        self.assertEqual(html.count('class="topic-update"'), 2)
        # 第一条更新排在第二条前面（保持数据顺序）
        self.assertLess(html.index("补充 5 月社融数据"), html.index("年度回顾与框架修订"))

    def test_updates_accept_dicts_and_plain_text(self):
        html = self.page({"id": "t", "title": "T",
                          "updates": [{"date": "2026-01-02", "note": "字典条目"}, "没有日期的说明"]})
        self.assertIn("字典条目", html)
        self.assertIn("没有日期的说明", html)
        self.assertIn('<time datetime="2026-01-02">2026-01-02</time>', html)

    def test_data_section_is_optional(self):
        self.assertIn("社融存量同比：8.2%", self.page())
        self.assertIn('class="topic-section topic-data"', self.page())
        without = self.page({"id": "t", "title": "T"})
        self.assertNotIn("topic-data", without)

    def test_related_posts_filtered_and_ordered(self):
        html = self.page()
        self.assertNotIn("尚未发布的草稿", html)
        self.assertNotIn("别的专题文章", html)
        self.assertEqual(html.count('class="topic-post"'), 2)
        self.assertLess(html.index("上半年回顾"), html.index("一季度社融前瞻"))
        self.assertIn('<a href="posts/macro-2026-h1.html">上半年回顾</a>', html)
        self.assertIn('<a href="posts/macro-2026-q1.html">一季度社融前瞻</a>', html)
        self.assertIn('<time datetime="2026-06-30">2026-06-30</time>', html)
        self.assertIn("摘要一：信用脉冲的领先意义", html)
        self.assertIn('<span class="topic-post-as-of">数据截至 2025-12-31</span>', html)
        self.assertIn("摘要二：政府债的贡献", html)

    def test_root_is_prefixed_to_links(self):
        self.assertIn('href="../posts/macro-2026-h1.html"', self.page(root="../"))
        self.assertIn('href="/posts/macro-2026-h1.html"', self.page(root="/"))
        self.assertIn('href="../en/posts/macro-2026-h1.html"', self.page(root="../en/"))

    def test_slug_is_percent_encoded_like_build(self):
        posts = [FakePost("研究 笔记", "带空格与中文的 slug", date(2026, 1, 2), topics=["china-macro"])]
        html = self.page(posts=posts)
        self.assertIn('href="posts/%E7%A0%94%E7%A9%B6%20%E7%AC%94%E8%AE%B0.html"', html)

    def test_post_without_slug_renders_plain_title(self):
        posts = [FakePost("", "没有 slug 的文章", date(2026, 1, 2), topics=["china-macro"])]
        html = self.page(posts=posts)
        self.assertIn('<span class="topic-post-title-text">没有 slug 的文章</span>', html)
        self.assertNotIn('href="posts/', html)  # 没有 slug 不生成文章链接（来源链接不受影响）
        self.assertNotIn("暂无关联文章", html)  # 文章本身仍然列出

    def test_dict_posts_and_datetime_dates(self):
        posts = [
            {"slug": "d1", "title": "字典文章", "published": "2026-05-01T08:00:00",
             "topics": ["china-macro"], "summary": "字典摘要", "as_of": "2026-04-30"},
            FakePost("dt", "datetime 日期", dt.datetime(2026, 6, 1, 9, 30), topics=["china-macro"]),
        ]
        html = self.page(posts=posts)
        self.assertIn('<a href="posts/d1.html">字典文章</a>', html)
        self.assertIn("字典摘要", html)
        self.assertIn('<time datetime="2026-05-01">2026-05-01</time>', html)
        self.assertIn("数据截至 2026-04-30", html)
        self.assertIn('<time datetime="2026-06-01">2026-06-01</time>', html)

    def test_sources_variants(self):
        topic = {
            "id": "t", "title": "T",
            "sources": [
                "国家统计局 | https://stats.gov.cn/cpi?a=1&b=2 | 2026-12-31 | CPI 同比",
                "内部整理 | 无链接 | 2026-12-01 | 手工核对",
                {"org": "中国人民银行", "url": "https://www.pbc.gov.cn/", "as_of": "2026-12-31", "note": "社融"},
                {"org": "无链接机构", "url": "ftp://example.com/x", "as_of": "2026-11-30", "note": "FTP 记录"},
                {"org": "", "url": "", "as_of": "", "note": ""},
            ],
        }
        html = self.page(topic)
        self.assertEqual(html.count('<li class="topic-source">'), 4)
        self.assertIn(
            '<a href="https://stats.gov.cn/cpi?a=1&amp;b=2" rel="noopener noreferrer" target="_blank">'
            "国家统计局</a>", html,
        )
        self.assertIn("数据截至 2026-12-31", html)
        self.assertIn("CPI 同比", html)
        self.assertIn("<strong>内部整理</strong>", html)
        self.assertIn("无链接；手工核对", html)
        self.assertNotIn('href="无链接"', html)
        self.assertIn(
            '<a href="https://www.pbc.gov.cn/" rel="noopener noreferrer" target="_blank">'
            "中国人民银行</a>", html,
        )
        self.assertIn("<strong>无链接机构</strong>", html)
        self.assertIn("ftp://example.com/x；FTP 记录", html)
        self.assertNotIn('href="ftp', html)

    def test_multiline_string_updates_and_sources(self):
        topic = {
            "id": "t",
            "title": "T",
            "updates": "2026-01-02 | 第一条\n2026-02-01 | 第二条",
            "sources": "机构甲 | https://example.com/a | 2026-01-01 | 口径一\n机构乙 | https://example.com/b | 2026-02-01 | 口径二",
        }
        html = self.page(topic, posts=[])
        self.assertEqual(html.count('class="topic-update"'), 2)
        self.assertIn("第一条", html)
        self.assertIn("第二条", html)
        self.assertEqual(html.count('<li class="topic-source">'), 2)
        self.assertIn("机构甲", html)
        self.assertIn("机构乙", html)

    def test_empty_topic_uses_placeholders(self):
        html = self.page({"id": "empty", "title": "空专题"}, posts=[])
        for placeholder in ("暂无结论", "暂无更新记录", "暂无关联文章", "暂无资料来源"):
            self.assertIn(placeholder, html)
        self.assertNotIn("未填写", html)
        self.assertNotIn("topic-data", html)
        ET.fromstring(html)

    def test_title_fallbacks(self):
        self.assertIn('<h1 class="topic-title">macro-id</h1>', self.page({"id": "macro-id"}, posts=[]))
        self.assertIn('<h1 class="topic-title">研究专题</h1>', self.page({}, posts=[]))

    def test_title_en_omitted_when_empty_or_same(self):
        html = self.page({"id": "t", "title": "同名", "title_en": "同名"}, posts=[])
        self.assertNotIn("topic-title-en", html)
        html = self.page({"id": "t", "title": "中文", "title_en": ""}, posts=[])
        self.assertNotIn("topic-title-en", html)

    def test_escaping_of_everything(self):
        evil_topic = {
            "id": "evil",
            "title": '<script>alert("t")</script>',
            "title_en": "Evil <b>EN</b>",
            "summary": "A & B <b>summary</b>",
            "description": "第一段 <img src=x onerror=alert(1)>\n\n第二段 & more",
            "conclusions": ["<script>c</script>", "A & B"],
            "updates": ["2026-01-02 | <script>u</script>", "无日期 & <b>u2</b>"],
            "data": ["2026-12-31 | 数据 <i>d</i>"],
            "sources": [
                "机构<script>s</script> | https://example.com/?a=1&b=2 | 2026-01-01 | 说明<b>n</b>",
                "坏链接机构 | javascript:alert(1) | 2026-01-01 | 说明 <script>x</script>",
            ],
        }
        evil_posts = [
            FakePost("evil-post", "<script>p</script>", date(2026, 1, 2), topics=["evil"],
                     summary="<img src=x onerror=alert(3)>", as_of="<b>2025-12-31</b>"),
        ]
        html = research.topic_page(evil_topic, evil_posts)
        self.assertIsNone(XSS_TAG_RE.search(html), "转义后不应残留任何危险标签")
        for marker in XSS_MARKERS:
            self.assertNotIn(marker, html)
        self.assertNotIn('href="javascript:', html)
        self.assertIn("&lt;script&gt;alert(&quot;t&quot;)&lt;/script&gt;", html)
        self.assertIn("Evil &lt;b&gt;EN&lt;/b&gt;", html)
        self.assertIn("A &amp; B &lt;b&gt;summary&lt;/b&gt;", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn("&lt;script&gt;c&lt;/script&gt;", html)
        self.assertIn("https://example.com/?a=1&amp;b=2", html)
        self.assertIn("javascript:alert(1)", html)  # 危险链接降级为纯文本保留在说明里
        self.assertIn("&lt;img src=x onerror=alert(3)&gt;", html)
        self.assertIn("&lt;b&gt;2025-12-31&lt;/b&gt;", html)
        self.assertIn("&lt;script&gt;p&lt;/script&gt;", html)  # 关联文章标题同样转义
        self.assertIn("evil-post", html)
        ET.fromstring(html)

    def test_topic_id_attribute_is_escaped(self):
        html = research.topic_page(
            {"id": 'evil"><script>alert(0)</script>', "title": "T"}, []
        )
        self.assertIsNone(XSS_TAG_RE.search(html))
        self.assertIn('data-topic-id="evil&quot;&gt;&lt;script&gt;alert(0)&lt;/script&gt;"', html)
        ET.fromstring(html)

    def test_topic_must_be_dict(self):
        message = self.assert_research_error(research.topic_page, "not-a-dict", [])
        self.assertIn("专题", message)

    def test_topic_page_does_not_mutate_inputs(self):
        topic = {"id": "t", "title": "T", "conclusions": ["c1"], "updates": ["2026-01-02 | u"]}
        posts = [FakePost("a", "A", date(2026, 1, 2), topics=["t"])]
        research.topic_page(topic, posts)
        self.assertEqual(topic["conclusions"], ["c1"])
        self.assertEqual(topic["updates"], ["2026-01-02 | u"])
        self.assertEqual(posts[0].topics, ["t"])


# ---------------------------------------------------------------------------
# 四、backtest_report：指标数值（手算对照）
# ---------------------------------------------------------------------------


class BacktestMetricTests(ResearchTestCase):
    def test_cumulative_and_annualized_with_periods_2(self):
        # equity 1 → 1.1 → 1.21：累计 21.00%；periods=2、步数=2 → 年化 = 1.21^(2/2) − 1 = 21.00%
        html = research.backtest_report("equity: 1, 1.1, 1.21\nperiods: 2")
        got = metrics(html)
        self.assertEqual(got["total_return"], {"raw": "0.21", "text": "21.00%"})
        self.assertEqual(got["annual_return"], {"raw": "0.21", "text": "21.00%"})
        # 日收益恒为 10% → 样本标准差 0 → 波动率 0.00%，夏普不可计算
        self.assertEqual(got["annual_volatility"], {"raw": "0", "text": "0.00%"})
        self.assertEqual(got["max_drawdown"], {"raw": "0", "text": "0.00%"})
        self.assertEqual(got["sharpe"]["raw"], "")
        self.assertIn("不可计算", got["sharpe"]["text"])
        self.assertIn("波动率为 0", got["sharpe"]["text"])
        # 未提供基准：不虚构
        for key in ("benchmark_return", "excess_return", "beta"):
            self.assertEqual(got[key]["raw"], "")
            self.assertEqual(got[key]["text"], "未提供基准数据")

    def test_default_periods_is_252(self):
        html = research.backtest_report("equity: 1, 1.1, 1.21")
        got = metrics(html)
        expected_annual = 1.21 ** (252 / 2) - 1
        self.assertEqual(got["annual_return"]["raw"], f"{expected_annual:.10g}")
        self.assertEqual(got["annual_return"]["text"], f"{expected_annual * 100:.2f}%")
        self.assertIn("年化交易日 252", html)

    def test_volatility_sharpe_with_hand_calculation(self):
        # equity 1 → 1.1 → 1.32：日收益 0.10、0.20；均值 0.15；
        # 样本方差 = (0.05² + 0.05²) / 1 = 0.005；标准差 = 0.0707106781；
        # periods=2 → 年化波动率 = 0.0707106781 × √2 = 0.10 → 10.00%
        # 年化收益 = 1.32^(2/2) − 1 = 32.00%；rf=2% → 夏普 = (0.32 − 0.02) / 0.10 = 3.00
        html = research.backtest_report("equity: 1, 1.1, 1.32\nperiods: 2\nrf: 0.02")
        got = metrics(html)
        self.assertEqual(got["total_return"]["text"], "32.00%")
        self.assertEqual(got["annual_return"], {"raw": "0.32", "text": "32.00%"})
        self.assertEqual(got["annual_volatility"], {"raw": "0.1", "text": "10.00%"})
        self.assertEqual(got["sharpe"], {"raw": "3", "text": "3.00"})
        self.assertIn("无风险利率 2.00%（年化）", html)

    def test_volatility_uses_252_periods_by_default(self):
        # 同样的日收益 0.10、0.20，periods=252 → 年化波动率 = 0.0707106781 × √252 = 1.122497216 → 112.25%
        html = research.backtest_report("equity: 1, 1.1, 1.32")
        got = metrics(html)
        self.assertEqual(got["annual_volatility"]["raw"], "1.122497216")
        self.assertEqual(got["annual_volatility"]["text"], "112.25%")

    def test_rf_defaults_to_zero_and_is_disclosed(self):
        # 无 rf：夏普 = 0.32 / 0.10 = 3.20
        html = research.backtest_report("equity: 1, 1.1, 1.32\nperiods: 2")
        got = metrics(html)
        self.assertEqual(got["sharpe"], {"raw": "3.2", "text": "3.20"})
        method = note_of(html, "backtest-method")
        self.assertIn("无风险利率未提供，按 0.00% 计", method)

    def test_risk_free_alias(self):
        html = research.backtest_report("equity: 1, 1.1, 1.32\nperiods: 2\nrisk_free: 0.02")
        self.assertEqual(metrics(html)["sharpe"], {"raw": "3", "text": "3.00"})
        self.assertIn("无风险利率 2.00%（年化）", html)

    def test_max_drawdown_hand_calculation(self):
        # 1.0 → 1.25 → 1.0 → 1.1：峰值 1.25，最大回撤 = 1 − 1.0/1.25 = 20.00%；累计 = 10.00%
        html = research.backtest_report("equity: 1.0, 1.25, 1.0, 1.1\nperiods: 3")
        got = metrics(html)
        self.assertEqual(got["total_return"]["text"], "10.00%")
        self.assertEqual(got["max_drawdown"], {"raw": "0.2", "text": "20.00%"})

    def test_max_drawdown_uses_running_peak_including_current(self):
        # 1.0 → 0.9 → 1.1：回撤出现在 0.9，= 1 − 0.9/1.0 = 10.00%；末点创新高不回撤
        got = metrics(research.backtest_report("equity: 1.0, 0.9, 1.1\nperiods: 2"))
        self.assertEqual(got["max_drawdown"], {"raw": "0.1", "text": "10.00%"})
        self.assertEqual(got["total_return"]["text"], "10.00%")
        # 单调上涨：最大回撤 0.00%
        got = metrics(research.backtest_report("equity: 1.0, 1.1, 1.21"))
        self.assertEqual(got["max_drawdown"], {"raw": "0", "text": "0.00%"})

    def test_benchmark_excess_and_beta(self):
        # 策略日收益 [0.10, 0.20, 0.30]（净值 1 → 1.1 → 1.32 → 1.716）
        # 基准日收益 [0.00, 0.10, 0.20]（净值 1 → 1.0 → 1.1 → 1.32）
        # 基准累计 = 32.00%；超额 = 71.60% − 32.00% = 39.60%
        # Beta = cov / var_b：cov 分子 = (-0.1)(-0.1) + 0 + (0.1)(0.1) = 0.02；
        #        var_b 分子 = (-0.1)² + 0 + (0.1)² = 0.02 → Beta = 1.00
        html = research.backtest_report(
            "equity: 1.0, 1.1, 1.32, 1.716\nbenchmark: 1.0, 1.0, 1.1, 1.32\nperiods: 3"
        )
        got = metrics(html)
        self.assertEqual(got["total_return"], {"raw": "0.716", "text": "71.60%"})
        self.assertEqual(got["benchmark_return"], {"raw": "0.32", "text": "32.00%"})
        self.assertEqual(got["excess_return"], {"raw": "0.396", "text": "39.60%"})
        self.assertEqual(got["beta"], {"raw": "1", "text": "1.00"})
        self.assertNotIn("未提供基准数据", html)

    def test_beta_with_dated_series(self):
        # 策略日收益：0.10、0.20、-0.10；基准日收益：0.00、0.20、-0.05
        # 均值 0.066667 / 0.05；cov 分子 = 0.035；var_b 分子 = 0.035 → Beta = 1.00
        equity = (
            "equity:\n"
            "2026-01-02, 1.0\n2026-01-05, 1.1\n2026-01-06, 1.32\n2026-01-07, 1.188\n"
        )
        benchmark = (
            "benchmark:\n"
            "2026-01-02, 1.0\n2026-01-05, 1.0\n2026-01-06, 1.2\n2026-01-07, 1.14\n"
        )
        html = research.backtest_report(equity + benchmark)
        got = metrics(html)
        self.assertEqual(got["total_return"]["text"], "18.80%")
        self.assertEqual(got["benchmark_return"]["text"], "14.00%")
        self.assertEqual(got["excess_return"]["text"], "4.80%")
        self.assertEqual(got["beta"], {"raw": "1", "text": "1.00"})
        # 区间与样本点数写进元信息
        self.assertIn("区间 2026-01-02 至 2026-01-07", html)
        self.assertIn("样本 4 个净值点", html)

    def test_beta_requires_three_paired_returns(self):
        # 3 个点 → 只有 2 个配对日收益 → 数据不足，不硬算
        html = research.backtest_report("equity: 1.0, 1.1, 1.32\nbenchmark: 1.0, 1.0, 1.2")
        got = metrics(html)
        self.assertEqual(got["benchmark_return"]["text"], "20.00%")
        self.assertEqual(got["excess_return"]["text"], "12.00%")
        self.assertEqual(got["beta"]["raw"], "")
        self.assertIn("数据不足，未计算", got["beta"]["text"])
        self.assertIn("少于 3 个", got["beta"]["text"])

    def test_beta_zero_benchmark_variance(self):
        # 基准每期恒定 +5% → 方差为 0 → Beta 不可计算，但基准收益/超额仍计算
        html = research.backtest_report(
            "equity: 1.0, 1.1, 1.32, 1.716\nbenchmark: 1.0, 1.05, 1.1025, 1.157625"
        )
        got = metrics(html)
        self.assertEqual(got["benchmark_return"]["text"], "15.76%")
        self.assertEqual(got["excess_return"]["text"], "55.84%")
        self.assertEqual(got["beta"]["raw"], "")
        self.assertIn("不可计算", got["beta"]["text"])
        self.assertIn("基准波动为 0", got["beta"]["text"])

    def test_beta_not_computed_when_dates_differ(self):
        equity = (
            "equity:\n"
            "2026-01-02, 1.0\n2026-01-05, 1.1\n2026-01-06, 1.32\n2026-01-07, 1.188\n"
        )
        benchmark = (
            "benchmark:\n"
            "2026-01-02, 1.0\n2026-01-05, 1.0\n2026-01-06, 1.2\n2026-01-08, 1.14\n"
        )
        html = research.backtest_report(equity + benchmark)
        got = metrics(html)
        self.assertEqual(got["benchmark_return"]["text"], "14.00%")  # 基准自身仍可算
        self.assertEqual(got["excess_return"]["text"], "4.80%")
        self.assertEqual(got["beta"]["raw"], "")
        self.assertIn("数据不足，未计算", got["beta"]["text"])
        self.assertIn("日期序列不一致", got["beta"]["text"])

    def test_beta_not_computed_when_point_counts_differ(self):
        html = research.backtest_report("equity: 1.0, 1.1, 1.32, 1.716\nbenchmark: 1.0, 1.05")
        got = metrics(html)
        self.assertEqual(got["benchmark_return"]["text"], "5.00%")
        self.assertEqual(got["excess_return"]["text"], "66.60%")
        self.assertEqual(got["beta"]["raw"], "")
        self.assertIn("点数不一致", got["beta"]["text"])

    def test_dated_equity_with_inline_benchmark_pairs_by_index(self):
        equity = (
            "equity:\n"
            "2026-01-02, 1.0\n2026-01-05, 1.1\n2026-01-06, 1.32\n2026-01-07, 1.188\n"
        )
        html = research.backtest_report(equity + "benchmark: 1.0, 1.0, 1.2, 1.14")
        got = metrics(html)
        self.assertEqual(got["beta"], {"raw": "1", "text": "1.00"})
        self.assertEqual(got["benchmark_return"]["text"], "14.00%")

    def test_two_points_annualized_but_volatility_insufficient(self):
        # 只有 2 个点（1 个日收益）：年化收益可算，波动率/夏普数据不足
        html = research.backtest_report("equity: 1.0, 1.1\nperiods: 1")
        got = metrics(html)
        self.assertEqual(got["total_return"]["text"], "10.00%")
        self.assertEqual(got["annual_return"]["text"], "10.00%")
        self.assertEqual(got["annual_volatility"]["raw"], "")
        self.assertIn("数据不足，未计算", got["annual_volatility"]["text"])
        self.assertEqual(got["sharpe"]["raw"], "")
        self.assertIn("不可计算", got["sharpe"]["text"])
        self.assertEqual(got["max_drawdown"]["text"], "0.00%")

    def test_annualized_uses_steps_not_points(self):
        # 4 个点 → 步数 3；periods=3 → 年化 = (1.331)^(3/3) − 1 = 33.10%
        html = research.backtest_report("equity: 1.0, 1.1, 1.21, 1.331\nperiods: 3")
        got = metrics(html)
        self.assertEqual(got["total_return"]["text"], "33.10%")
        self.assertEqual(got["annual_return"]["text"], "33.10%")

    def test_benchmark_uses_its_own_steps(self):
        # 基准 2 个点（1 步）→ 年化用 periods/1；策略 3 个点（2 步）
        html = research.backtest_report(
            "equity: 1.0, 1.1, 1.21\nbenchmark: 1.0, 1.05\nperiods: 2"
        )
        got = metrics(html)
        self.assertEqual(got["benchmark_return"]["text"], "5.00%")
        self.assertEqual(got["excess_return"]["text"], "16.00%")
        self.assertEqual(got["beta"]["raw"], "")
        self.assertIn("数据不足，未计算", got["beta"]["text"])


# ---------------------------------------------------------------------------
# 五、backtest_report：说明字段、缺省值、结构
# ---------------------------------------------------------------------------


class BacktestNotesTests(ResearchTestCase):
    def test_fees_and_slippage_annotated_not_deducted(self):
        spec = (
            "equity: 1, 1.1, 1.21\nperiods: 2\nfees: 0.0003\nslippage: 0.0005"
        )
        html = research.backtest_report(spec)
        costs = note_of(html, "backtest-costs")
        self.assertIn("费用 0.03%", costs)
        self.assertIn("滑点 0.05%", costs)
        self.assertIn("未从净值中扣除", costs)
        # 指标仍按原始净值计算，不另扣费用
        self.assertEqual(metrics(html)["total_return"]["text"], "21.00%")

    def test_missing_fees_and_slippage_show_not_provided(self):
        html = research.backtest_report("equity: 1, 1.1, 1.21")
        costs = note_of(html, "backtest-costs")
        self.assertIn("费用 未提供", costs)
        self.assertIn("滑点 未提供", costs)
        self.assertNotIn("未从净值中扣除", costs)

    def test_only_fees_provided(self):
        costs = note_of(research.backtest_report("equity: 1, 2\nfees: 0.001"), "backtest-costs")
        self.assertIn("费用 0.10%", costs)
        self.assertIn("滑点 未提供", costs)

    def test_out_of_sample_variants(self):
        # V4.2 起样本外口径收紧：单一 oos 起始日不再称「已验证」，只写「仅提供起始日，未构成样本外验证」；
        # out_of_sample 只是作者自述标记，没有区间/冻结/证据时同样不构成验证。
        base = "equity: 1, 1.1, 1.21\nperiods: 2\n"
        cases = [
            ("", "missing", "未提供", False),
            (
                "oos: 2026-06-30\n",
                "start_only",
                "仅提供起始日（2026-06-30），未构成样本外验证",
                False,
            ),
            ("out_of_sample: 是\n", "declared", "未构成样本外验证", False),
            ("out_of_sample: 否\n", "declared", "否（声明为非样本外验证", False),
            ("out_of_sample: yes\n", "declared", "out_of_sample 标记为「是」", False),
            ("out_of_sample: no\n", "declared", "否（声明为非样本外验证", False),
            ("out_of_sample: 待定\n", "declared", "out_of_sample 标记为「待定」", False),
            (
                "oos: 2026-06-30\nout_of_sample: 是\n",
                "start_only",
                "out_of_sample 标记为「是」；仅提供起始日（2026-06-30），未构成样本外验证",
                False,
            ),
            (
                "oos: 2026/6/30\n",
                "start_only",
                "仅提供起始日（2026-06-30），未构成样本外验证",
                False,
            ),
        ]
        for extra, status, expected, verified in cases:
            with self.subTest(extra=extra):
                oos = note_of(research.backtest_report(base + extra), "backtest-oos")
                self.assertIn(f'data-oos-status="{status}"', oos)
                self.assertIn(f'data-oos-verified="{"true" if verified else "false"}"', oos)
                self.assertIn(expected, oos)
                self.assertIn("样本外区间（按 equity 日期核对）：", oos)
                self.assertIn("参数冻结日期：", oos)
                self.assertIn("测试证据：", oos)
                # 单一 oos 起始日或仅自述标记时，绝不能出现「已验证」「已构成样本外验证」。
                self.assertNotIn("已构成样本外验证", oos)
                self.assertNotIn("已验证", oos)

    def test_title_source_as_of_method_note(self):
        spec = (
            "title: 红利低波轮动\nsource: 内部研究记录\nas_of: 2026-12-31\n"
            "method: 月末收盘净值，已扣交易成本\nnote: 历史回测不代表未来收益\n"
            "equity: 1, 1.1, 1.21\nperiods: 2"
        )
        html = research.backtest_report(spec)
        self.assertIn('<h2 class="backtest-title">红利低波轮动</h2>', html)
        meta = re.search(r'<p class="backtest-meta">(.*?)</p>', html, re.DOTALL).group(1)
        self.assertIn("样本 3 个净值点", meta)
        self.assertIn("来源：内部研究记录", meta)
        self.assertIn("数据截至：2026-12-31", meta)
        self.assertNotIn("区间", meta)  # 内联序列没有日期，不编造区间
        self.assertIn("月末收盘净值，已扣交易成本", note_of(html, "backtest-method-note"))
        self.assertIn("历史回测不代表未来收益", note_of(html, "backtest-note-text"))
        method = note_of(html, "backtest-method")
        for fragment in ("累计收益", "年化收益", "年化波动率", "最大回撤", "夏普比率", "Beta"):
            self.assertIn(fragment, method)

    def test_optional_notes_omitted_when_absent(self):
        html = research.backtest_report("equity: 1, 1.1, 1.21")
        self.assertNotIn("backtest-method-note", html)
        self.assertNotIn("backtest-note-text", html)
        self.assertIn('<h2 class="backtest-title">回测报告</h2>', html)
        self.assertIn("backtest-costs", html)
        self.assertIn("backtest-oos", html)
        self.assertIn("backtest-method", html)

    def test_dated_meta_range(self):
        html = research.backtest_report(
            "equity:\n2026/1/2, 1.0\n2026/1/5, 1.1\n2026/1/6, 1.21\nperiods: 2"
        )
        self.assertIn("区间 2026-01-02 至 2026-01-06", html)
        self.assertIn("样本 3 个净值点", html)
        self.assertEqual(metrics(html)["total_return"]["text"], "21.00%")

    def test_whitespace_blank_lines_tabs_and_fullwidth_commas(self):
        spec = (
            "\n  title: 空白与分隔符  \n\n"
            "equity:\n"
            "2026-01-02\t1.0\n"
            "2026-01-05，1.1\n"
            "\n"
            "benchmark:\n"
            "2026-01-02\t1.0\n"
            "2026-01-05，1.05\n"
            "\n"
            "periods: 1\n"
        )
        html = research.backtest_report(spec)
        got = metrics(html)
        self.assertEqual(got["total_return"]["text"], "10.00%")
        self.assertEqual(got["benchmark_return"]["text"], "5.00%")
        self.assertEqual(got["excess_return"]["text"], "5.00%")
        self.assertIn('<h2 class="backtest-title">空白与分隔符</h2>', html)

    def test_section_structure_and_xml_wellformed(self):
        html = research.backtest_report(
            "title: 结构\nsource: 来源\nas_of: 2026-12-31\nmethod: 口径\nnote: 说明\n"
            "equity: 1, 1.1, 1.32, 1.716\nbenchmark: 1, 1, 1.1, 1.32\nperiods: 3\n"
            "fees: 0.0003\nslippage: 0.0005\noos: 2026-06-30\nout_of_sample: 是"
        )
        self.assertTrue(html.startswith('<section class="backtest-report">'))
        self.assertTrue(html.endswith("</section>"))
        root = ET.fromstring(html)
        self.assertEqual(root.tag, "section")
        self.assertEqual(root.attrib.get("class"), "backtest-report")
        self.assertEqual(len(root.findall(".//dd[@data-metric]")), 8)
        # 每个指标都有标签与数值
        for key in (
            "total_return", "annual_return", "annual_volatility", "max_drawdown",
            "sharpe", "benchmark_return", "excess_return", "beta",
        ):
            self.assertIn(f'data-metric="{key}"', html)

    def test_escaping_of_all_text_fields(self):
        spec = (
            'title: 策略 <b>&"x"</b>\nsource: 内部 & <i>研究</i>\nas_of: 2026-12-31\n'
            "method: 口径 <u>m</u>\nnote: 说明 <script>alert(1)</script>\n"
            "equity: 1, 1.1, 1.21\nperiods: 2"
        )
        html = research.backtest_report(spec)
        for marker in XSS_MARKERS:
            self.assertNotIn(marker, html)
        self.assertNotIn("<b>", html)
        self.assertNotIn("<i>", html)
        self.assertNotIn("<u>", html)
        self.assertIn("策略 &lt;b&gt;&amp;&quot;x&quot;&lt;/b&gt;", html)
        self.assertIn("内部 &amp; &lt;i&gt;研究&lt;/i&gt;", html)
        self.assertIn("口径 &lt;u&gt;m&lt;/u&gt;", html)
        self.assertIn("说明 &lt;script&gt;alert(1)&lt;/script&gt;", html)
        ET.fromstring(html)


# ---------------------------------------------------------------------------
# 六、backtest_report：错误输入
# ---------------------------------------------------------------------------


class BacktestErrorTests(ResearchTestCase):
    def check(self, spec: str, *fragments: str) -> str:
        message = self.assert_research_error(research.backtest_report, spec)
        for fragment in fragments:
            self.assertIn(fragment, message)
        return message

    def test_research_error_is_value_error(self):
        self.assertTrue(issubclass(research.ResearchError, ValueError))
        with self.assertRaises(ValueError):
            research.backtest_report("")

    def test_missing_or_short_equity(self):
        self.check("title: 只有标题\nperiods: 252", "equity")
        self.check("", "回测")
        self.check("equity:", "equity", "两个")
        self.check("equity: 1.0", "两个")
        self.check("equity: 1.0, 2.0\nbenchmark: 1.0", "benchmark", "两个")
        self.check("equity: 1.0, 2.0\nbenchmark:", "benchmark", "两个")

    def test_nav_must_be_positive(self):
        self.check("equity: 1, 0, 1.1", "净值", "大于 0")
        self.check("equity: 1, -0.5, 1.1", "净值", "大于 0")
        self.check("equity: 1, 2\nbenchmark: 1, 0", "benchmark", "净值", "大于 0")
        self.check("equity:\n2026-01-02, 1.0\n2026-01-05, 0.0", "2026-01-05", "大于 0")

    def test_bad_numbers(self):
        self.check("equity: 1, nan, 1.1", "NaN")
        self.check("equity: 1, inf, 1.1", "NaN")
        self.check("equity: 1, -inf, 1.1", "NaN")
        self.check("equity: 1, abc, 1.1", "equity")
        self.check("equity:\n2026-01-02, 1.0\n2026-01-05, x", "无法识别")
        self.check("equity:\n2026-01-02, 1.0\n2026-01-05, nan", "NaN")

    def test_inline_with_dates_is_rejected_with_hint(self):
        message = self.check("equity: 2026-01-02, 1.0, 2026-01-05, 1.1", "equity", "内联")
        self.assertIn("日期, 净值", message)

    def test_bad_block_rows_and_dates(self):
        self.check("equity:\n2026-01-02, 1.0\n2026-01-03\n", "日期, 净值")
        self.check("equity:\n2026-01-02, 1.0, 2.0\n2026-01-03, 1.1\n", "日期, 净值")
        self.check("equity:\n, 1.0\n2026-01-03, 1.1\n", "日期, 净值")
        self.check("equity:\n2026-01-02, 1.0\n2026-01-03, 1.1\nbenchmark:\n昨天, 1.0\n", "日期")
        self.check("equity:\n2026-13-40, 1.0\n2026-01-05, 1.1\n", "日期", "不存在")

    def test_date_order_and_duplicates(self):
        self.check("equity:\n2026-01-05, 1.0\n2026-01-02, 1.1\n", "乱序", "2026-01-05")
        self.check("equity:\n2026-01-05, 1.0\n2026-01-05, 1.1\n", "乱序")
        self.check(
            "equity:\n2026-01-02, 1.0\n2026-01-05, 1.1\nbenchmark:\n2026-01-05, 1.0\n2026-01-02, 1.1\n",
            "benchmark", "乱序",
        )

    def test_stray_lines_and_unknown_keys(self):
        self.check("equity: 1, 2\n2026-01-02, 1.0\n", "无法识别")
        self.check("2026-01-02, 1.0\n2026-01-05, 1.1\n", "无法识别")
        self.check("equity: 1, 2\nsharpe: 3", "sharpe", "未知配置项")
        self.check("equity: 1, 2\nwin_rate: 0.6", "win_rate")
        self.check("equity: 1, 2\nequity: 1, 2", "重复")
        self.check("equity: 1, 2\nbenchmark: 1, 2\nbenchmark: 1, 2", "重复")

    def test_bad_scalar_options(self):
        self.check("equity: 1, 2\nperiods: 0", "periods")
        self.check("equity: 1, 2\nperiods: 252.5", "periods")
        self.check("equity: 1, 2\nperiods: abc", "periods")
        self.check("equity: 1, 2\nperiods: -5", "periods")
        self.check("equity: 1, 2\nrf: abc", "rf")
        self.check("equity: 1, 2\nrf: nan", "NaN")
        self.check("equity: 1, 2\nfees: -0.001", "fees")
        self.check("equity: 1, 2\nfees: x", "fees")
        self.check("equity: 1, 2\nslippage: -1", "slippage")
        self.check("equity: 1, 2\noos: 明年", "oos", "日期")
        self.check("equity: 1, 2\noos: 2026-13-40", "oos", "不存在")
        self.check("equity: 1, 2\nout_of_sample:", "out_of_sample")

    def test_extreme_magnitudes_raise_instead_of_returning_inf(self):
        # 净值量级极端到浮点溢出时应报错，而不是输出 inf%
        self.check("equity: 1e-308, 1e308", "溢出")
        self.check("equity: 1e-308, 1e308, 1.0", "溢出")
        # 有限但巨大的年化收益仍可显示（不报错）
        html = research.backtest_report("equity: 1.0, 1.0001\nperiods: 252")
        self.assertNotIn("inf", metrics(html)["annual_return"]["text"])

    def test_non_text_spec(self):
        self.assert_research_error(research.backtest_report, None)


# ---------------------------------------------------------------------------
# 七、review_block
# ---------------------------------------------------------------------------


REVIEW_FULL = (
    "title: 2026 年一季度社融前瞻\n"
    "published: 2026-01-02\n"
    "review_date: 2026-06-30\n"
    "assumptions: 财政前置发力，一季度社融同比回升\n"
    "judgement: 10 年期国债收益率上行至 2.1% 附近\n"
    "indicators: 社融存量同比、10 年期国债收益率、票据利率\n"
    "outcome: 社融同比回升，但 10 年期国债收益率下行至 1.85%\n"
    "verdict: 部分对\n"
    "note: 方向判断正确，利率判断错误；下次需区分信贷与政府债的贡献"
)


class ReviewBlockTests(ResearchTestCase):
    def test_full_card(self):
        html = research.review_block(REVIEW_FULL)
        self.assertTrue(html.startswith('<aside class="review-card" data-verdict="部分对">'))
        self.assertTrue(html.endswith("</aside>"))
        self.assertNotIn("未填写", html)
        self.assertIn('<h3 class="review-title">2026 年一季度社融前瞻</h3>', html)
        self.assertIn('<time datetime="2026-01-02">2026-01-02</time>', html)
        self.assertIn('<time datetime="2026-06-30">2026-06-30</time>', html)
        self.assertIn("发表：", html)
        self.assertIn("复盘：", html)
        # 两栏：原始观点 vs 复盘结果
        self.assertIn('class="review-column review-original"', html)
        self.assertIn('class="review-column review-followup"', html)
        self.assertIn("发表时的观点", html)
        self.assertIn("复盘结果", html)
        self.assertIn('<span class="review-verdict verdict-partial">复盘结论：部分对</span>', html)
        # 每个字段的原文都在
        for fragment in (
            "财政前置发力，一季度社融同比回升",
            "10 年期国债收益率上行至 2.1% 附近",
            "社融存量同比、10 年期国债收益率、票据利率",
            "社融同比回升，但 10 年期国债收益率下行至 1.85%",
            "方向判断正确，利率判断错误；下次需区分信贷与政府债的贡献",
        ):
            self.assertIn(fragment, html)
        # 字段标签齐全
        for label in ("核心假设", "当时判断", "观察指标", "实际结果", "复盘结论", "复盘说明"):
            self.assertIn(f"<dt>{label}</dt>" if label != "复盘说明" else "<strong>复盘说明</strong>", html)
        ET.fromstring(html)

    def test_original_column_holds_original_fields(self):
        html = research.review_block(REVIEW_FULL)
        original = re.search(
            r'<section class="review-column review-original">.*?</section>', html, re.DOTALL
        ).group(0)
        followup = re.search(
            r'<section class="review-column review-followup">.*?</section>', html, re.DOTALL
        ).group(0)
        for fragment in ("财政前置发力", "上行至 2.1%", "票据利率"):
            self.assertIn(fragment, original)
            self.assertNotIn(fragment, followup)
        for fragment in ("下行至 1.85%", "部分对"):
            self.assertIn(fragment, followup)

    def test_missing_fields_show_not_filled(self):
        html = research.review_block("title: 只有标题")
        self.assertIn('<h3 class="review-title">只有标题</h3>', html)
        self.assertIn("未填写", html)
        self.assertEqual(html.count("未填写"), 10)  # 2 个日期 + 5 个字段 + verdict 徽标/字段 + note
        self.assertIn('class="review-missing"', html)
        self.assertIn('data-verdict="未填写"', html)
        self.assertIn("verdict-missing", html)
        self.assertIn("复盘结论：未填写", html)
        self.assertIn('发表：<span class="review-missing">未填写</span>', html)
        self.assertIn('复盘：<span class="review-missing">未填写</span>', html)
        ET.fromstring(html)

    def test_missing_title_uses_generic_heading(self):
        html = research.review_block("outcome: 实际结果")
        self.assertIn('<h3 class="review-title">观点复盘</h3>', html)
        self.assertIn("实际结果", html)
        self.assertIn("未填写", html)

    def test_partial_fields_do_not_fabricate(self):
        html = research.review_block(
            "title: 部分填写\nassumptions: 假设 A\noutcome: 结果 B\nverdict: 对"
        )
        self.assertIn("假设 A", html)
        self.assertIn("结果 B", html)
        self.assertIn('data-verdict="对"', html)
        self.assertIn("verdict-right", html)
        # judgement / indicators / note / 两个日期缺失 → 未填写；已填字段不出现「未填写」
        self.assertEqual(html.count("未填写"), 5)
        for label in ("核心假设", "实际结果", "复盘结论"):
            block = re.search(rf"<dt>{label}</dt><dd[^>]*>.*?</dd>", html, re.DOTALL).group(0)
            self.assertNotIn("未填写", block)
        for label in ("当时判断", "观察指标"):
            block = re.search(rf"<dt>{label}</dt><dd[^>]*>.*?</dd>", html, re.DOTALL).group(0)
            self.assertIn("未填写", block)

    def test_verdict_classes(self):
        cases = [
            ("对", "verdict-right"),
            ("错", "verdict-wrong"),
            ("部分对", "verdict-partial"),
            ("正确", "verdict-right"),
            ("wrong", "verdict-wrong"),
            ("待观察", "verdict-other"),
        ]
        for verdict, css in cases:
            with self.subTest(verdict=verdict):
                html = research.review_block(f"title: T\nverdict: {verdict}")
                self.assertIn(f'data-verdict="{verdict}"', html)
                self.assertIn(f"review-verdict {css}", html)
                self.assertIn(f"复盘结论：{verdict}", html)
                self.assertIn(f'<dd class="review-field-value">{verdict}</dd>', html)

    def test_escaping(self):
        spec = (
            'title: <script>alert("t")</script>\n'
            "published: 2026-01-02\n"
            "assumptions: A & B <img src=x onerror=alert(1)>\n"
            "judgement: <b>判断</b>\n"
            "outcome: <i>结果</i>\n"
            "verdict: 对\n"
            "note: <iframe src=x></iframe>"
        )
        html = research.review_block(spec)
        self.assertIsNone(XSS_TAG_RE.search(html), "转义后不应残留任何危险标签")
        for marker in XSS_MARKERS:
            self.assertNotIn(marker, html)
        self.assertIn("&lt;script&gt;alert(&quot;t&quot;)&lt;/script&gt;", html)
        self.assertIn("A &amp; B &lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn("&lt;b&gt;判断&lt;/b&gt;", html)
        self.assertIn("&lt;i&gt;结果&lt;/i&gt;", html)
        self.assertIn("&lt;iframe src=x&gt;&lt;/iframe&gt;", html)
        ET.fromstring(html)

    def test_values_may_contain_colons_and_pipes(self):
        html = research.review_block(
            "title: 冒号与竖线\nassumptions: 假设：A | B\njudgement: 判断：C\nverdict: 对"
        )
        self.assertIn("假设：A | B", html)
        self.assertIn("判断：C", html)

    def test_empty_and_invalid_specs(self):
        self.assert_research_error(research.review_block, "")
        self.assert_research_error(research.review_block, "   \n\n")
        self.assert_research_error(research.review_block, "title:")
        message = self.assert_research_error(research.review_block, "author: 我\noutcome: x")
        self.assertIn("author", message)
        message = self.assert_research_error(research.review_block, "title: T\n这一行没有冒号")
        self.assertIn("无法识别", message)
        self.assert_research_error(research.review_block, None)


# ---------------------------------------------------------------------------
# 八、snapshot_block
# ---------------------------------------------------------------------------


SNAPSHOT_FULL = (
    "source: 中国人民银行、国家统计局\n"
    "period: 2015-01 至 2026-12\n"
    "as_of: 2026-12-31\n"
    "rows: 144\n"
    "revision: 2026-06-30 | 修订 2026-01 社融存量同比\n"
    "revision: 2026-12-31 | 补充 2026-12 数据\n"
    "note: 月度频率；社融存量同比为期末值"
)


class SnapshotBlockTests(ResearchTestCase):
    def test_full_card(self):
        html = research.snapshot_block(SNAPSHOT_FULL)
        self.assertTrue(html.startswith('<aside class="data-snapshot">'))
        self.assertTrue(html.endswith("</aside>"))
        self.assertNotIn("未填写", html)
        self.assertIn('<h3 class="snapshot-title">数据快照</h3>', html)
        self.assertIn("<dt>数据来源</dt><dd class=\"snapshot-value\">中国人民银行、国家统计局</dd>", html)
        self.assertIn("<dt>统计区间</dt><dd class=\"snapshot-value\">2015-01 至 2026-12</dd>", html)
        self.assertIn('<time datetime="2026-12-31">2026-12-31</time>', html)
        self.assertIn("<dt>数据行数</dt><dd class=\"snapshot-value\">144</dd>", html)
        self.assertIn("月度频率；社融存量同比为期末值", html)
        # 修订记录按出现顺序
        revisions = re.search(r'<ol class="snapshot-revisions">.*?</ol>', html, re.DOTALL).group(0)
        self.assertEqual(revisions.count('class="snapshot-revision"'), 2)
        self.assertLess(revisions.index("修订 2026-01"), revisions.index("补充 2026-12"))
        self.assertIn('<time datetime="2026-06-30">2026-06-30</time>', revisions)
        self.assertIn("修订 2026-01 社融存量同比", revisions)
        self.assertIn("补充 2026-12 数据", revisions)
        ET.fromstring(html)

    def test_missing_fields_show_not_filled(self):
        html = research.snapshot_block("source: 国家统计局")
        self.assertIn("<dt>数据来源</dt><dd class=\"snapshot-value\">国家统计局</dd>", html)
        self.assertEqual(html.count("未填写"), 5)  # period / as_of / rows / revision / note
        self.assertIn('class="snapshot-missing"', html)
        ET.fromstring(html)

    def test_revision_without_date_or_note(self):
        html = research.snapshot_block("source: X\nrevision: 只有说明没有竖线")
        self.assertIn("只有说明没有竖线", html)
        self.assertNotIn('class="snapshot-revision-date"', html)
        html = research.snapshot_block("source: X\nrevision: 2026-06-30 |")
        self.assertIn('<span class="snapshot-revision-date"><time datetime="2026-06-30">2026-06-30</time></span>', html)
        self.assertNotIn('class="snapshot-revision-text"', html)
        # 全角竖线也认
        html = research.snapshot_block("source: X\nrevision: 2026-06-30 ｜ 全角竖线说明")
        self.assertIn("全角竖线说明", html)
        self.assertIn('<time datetime="2026-06-30">2026-06-30</time>', html)

    def test_escaping(self):
        spec = (
            "source: <script>alert(1)</script>\n"
            "period: A & B <b>p</b>\n"
            "as_of: <img src=x onerror=alert(2)>\n"
            "rows: <i>144</i>\n"
            "revision: 2026-06-30 | <script>r</script>\n"
            "note: <iframe src=x></iframe>"
        )
        html = research.snapshot_block(spec)
        self.assertIsNone(XSS_TAG_RE.search(html), "转义后不应残留任何危险标签")
        for marker in XSS_MARKERS:
            self.assertNotIn(marker, html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("A &amp; B &lt;b&gt;p&lt;/b&gt;", html)
        self.assertIn("&lt;img src=x onerror=alert(2)&gt;", html)
        self.assertIn("&lt;i&gt;144&lt;/i&gt;", html)
        self.assertIn("&lt;script&gt;r&lt;/script&gt;", html)
        self.assertIn("&lt;iframe src=x&gt;&lt;/iframe&gt;", html)
        ET.fromstring(html)

    def test_empty_and_invalid_specs(self):
        self.assert_research_error(research.snapshot_block, "")
        self.assert_research_error(research.snapshot_block, "source:")
        message = self.assert_research_error(research.snapshot_block, "author: 我\nsource: X")
        self.assertIn("author", message)
        message = self.assert_research_error(research.snapshot_block, "source: X\n没有冒号的一行")
        self.assertIn("无法识别", message)
        message = self.assert_research_error(research.snapshot_block, "source: X\nrevision:")
        self.assertIn("revision", message)
        self.assert_research_error(research.snapshot_block, None)


if __name__ == "__main__":
    unittest.main()
