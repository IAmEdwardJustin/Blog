"""栏目写作字段：as_of、来源卡片、系列导航与内联图表。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import build
import studio


def make_post(slug: str, title: str, order: int = 0, *, series: str = "市场周记",
              as_of: str = "", draft: bool = False, content: str = "正文") -> build.Post:
    return build.post_from_payload({
        "slug": slug,
        "title": title,
        "date": "2027-01-02",
        "section": "economics",
        "tags": ["市场跟踪"],
        "summary": "摘要",
        "draft": draft,
        "content": content,
        "as_of": as_of,
        "series": series,
        "series_order": order,
        "sources": ["国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比"],
    })


class ColumnFieldTests(unittest.TestCase):
    def test_as_of_normalized_and_rejects_garbage(self):
        self.assertEqual(build.normalize_as_of("2026-12-31"), "2026-12-31")
        self.assertEqual(build.normalize_as_of("2026/1/5"), "2026-01-05")
        self.assertEqual(build.normalize_as_of("乱写"), "")
        self.assertEqual(build.normalize_as_of(""), "")

    def test_series_order_parse(self):
        self.assertEqual(build.parse_series_order("3"), 3)
        self.assertEqual(build.parse_series_order("x"), 0)
        self.assertEqual(build.parse_series_order(-2), 0)
        self.assertEqual(build.parse_series_order(True), 0)

    def test_sources_parse_and_downgrade_bad_url(self):
        sources = build.parse_sources([
            "国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比",
            "无链接来源 | not-a-url | 2026-12-01 | 内部记录",
        ])
        self.assertEqual(len(sources), 2)
        self.assertEqual(sources[0]["org"], "国家统计局")
        self.assertEqual(sources[0]["as_of"], "2026-12-31")
        self.assertEqual(sources[1]["url"], "")
        self.assertIn("not-a-url", sources[1]["note"])

    def test_series_nav_counts_only_published_and_orders(self):
        posts = [
            make_post("weekly-1", "第一期", 1),
            make_post("weekly-2", "第二期", 2, as_of="2026-12-31"),
            make_post("weekly-3", "第三期草稿", 3, draft=True),
            make_post("other", "另一篇", 1, series=""),
        ]
        nav = build.series_nav_markup(posts[1], posts, "")
        self.assertIn("市场周记", nav)
        self.assertIn("第 2 篇 / 共 2 篇", nav)
        self.assertIn("series-prev", nav)
        self.assertNotIn("series-next", nav)
        self.assertEqual(build.series_nav_markup(posts[3], posts, ""), "")

    def test_as_of_badge_only_when_present(self):
        self.assertIn("数据截至", build.as_of_markup(make_post("a", "A", as_of="2026-12-31")))
        self.assertEqual(build.as_of_markup(make_post("b", "B")), "")

    def test_sources_markup_escapes_and_links(self):
        markup = build.sources_markup(make_post("a", "A"))
        self.assertIn("国家统计局", markup)
        self.assertIn('rel="noopener noreferrer"', markup)
        self.assertIn("2026-12-31", markup)

    def test_chart_line_and_bar(self):
        line = build.chart_figure("title: 收盘\nunit: 点\nsource: 中证\ntype: line\nA, 1\nB, 3\nC, 2")
        self.assertIn("<svg", line)
        self.assertIn("polyline", line)
        self.assertEqual(line.count("<circle"), 3)
        self.assertIn("数据截至", build.chart_figure("type: line\nas_of: 2026-12-31\nA, 1\nB, 2"))
        bar = build.chart_figure("type: bar\nA, 1\nB, 3")
        self.assertEqual(bar.count("<rect"), 2)

    def test_chart_rejects_bad_specs(self):
        with self.assertRaises(build.BuildError):
            build.chart_figure("type: line\nA, 1")
        with self.assertRaises(build.BuildError):
            build.chart_figure("type: pie\nA, 1\nB, 2")

    def test_chart_block_in_markdown(self):
        body, _ = build.markdown_to_html("前\n\n~~~chart\ntitle: 试画\ntype: line\nA, 1\nB, 3\n~~~\n\n后", "")
        self.assertIn('class="chart-figure"', body)
        self.assertNotIn("language-chart", body)
        self.assertIn("前", body)
        self.assertIn("后", body)

    def test_old_posts_render_without_new_components(self):
        plain = build.post_from_payload({"slug": "plain", "title": "旧文", "date": "2027-01-01",
                                         "content": "正文", "draft": False})
        html = build.render_post_page(plain, posts=[plain], root="")
        self.assertNotIn("post-series", html)
        self.assertNotIn("post-sources", html)
        self.assertNotIn('class="as-of"', html)

    def test_serialize_round_trip(self):
        payload = {
            "title": "市场周记 · 第二期", "title_en": "", "summary_en": "", "content_en": "",
            "slug": "weekly-2", "date": "2027-01-02", "section": "economics", "pinned": False,
            "tags": ["市场跟踪"], "summary": "摘要", "cover": "", "draft": False,
            "content": "正文内容", "as_of": "2026-12-31", "series": "市场周记", "series_order": 2,
            "sources": ["国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比"],
        }
        text = studio.serialize_post(studio.normalize_payload(payload))
        with tempfile.TemporaryDirectory(prefix="enbx-fields-") as folder:
            path = Path(folder) / "2027-01-02-weekly-2.md"
            path.write_text(text, encoding="utf-8")
            parsed = build.read_post(path)
            data = studio.post_to_dict(parsed, include_content=True)
        self.assertEqual(parsed.as_of, "2026-12-31")
        self.assertEqual(parsed.series, "市场周记")
        self.assertEqual(parsed.series_order, 2)
        self.assertEqual(len(parsed.sources), 1)
        self.assertEqual(parsed.sources[0]["org"], "国家统计局")
        self.assertEqual(data["sources"], payload["sources"])

    def test_serialize_omits_empty_column_fields(self):
        payload = {
            "title": "旧文", "title_en": "", "summary_en": "", "content_en": "",
            "slug": "old", "date": "2027-01-02", "section": "essays", "pinned": False,
            "tags": [], "summary": "", "cover": "", "draft": True, "content": "正文",
            "as_of": "", "series": "", "series_order": 0, "sources": [],
        }
        text = studio.serialize_post(studio.normalize_payload(payload))
        self.assertNotIn("as_of", text)
        self.assertNotIn("series", text)
        self.assertNotIn("sources", text)


if __name__ == "__main__":
    unittest.main()
