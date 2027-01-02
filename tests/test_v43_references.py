"""V4.3 参考文献（references）单元测试。

覆盖：``references:`` 的多种输入形态（字符串列表 / 多行字符串 / 字典 / entries 包装）、
五段式行解析、仅 http(s) 链接可点、非 http(s) 原文保留且不生成链接、HTML 转义、
中英文标题、空值返回空串、幂等性，以及与 build 既有 ``sources`` / ``sources_markup``
并存不冲突。
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace

import build
import references
from tests.support import REPO_ROOT


class ParseReferencesTests(unittest.TestCase):
    def test_five_field_line(self):
        parsed = references.parse_references(
            ["周其仁 | 真实世界的经济学 | 2024 | https://example.com/book | 第 3 版，第 2 章"]
        )
        self.assertEqual(len(parsed), 1)
        entry = parsed[0]
        self.assertEqual(entry["author"], "周其仁")
        self.assertEqual(entry["title"], "真实世界的经济学")
        self.assertEqual(entry["year"], "2024")
        self.assertEqual(entry["url"], "https://example.com/book")
        self.assertEqual(entry["note"], "第 3 版，第 2 章")
        self.assertEqual(entry["raw"], "周其仁 | 真实世界的经济学 | 2024 | https://example.com/book | 第 3 版，第 2 章")

    def test_optional_fields(self):
        cases = [
            ("作者 | 标题 | 2024 | https://example.com/a", "作者", "标题", "2024", "https://example.com/a", ""),
            ("作者 | 标题 | 2024", "作者", "标题", "2024", "", ""),
            ("作者 | 标题", "作者", "标题", "", "", ""),
            ("只有标题", "只有标题", "", "", "", ""),
            ("作者 | 标题 | 2024 | 出版社：示例社", "作者", "标题", "2024", "", "出版社：示例社"),
            ("作者 | 标题 | 2024 | 出版社：示例社 | 第 2 版", "作者", "标题", "2024", "", "出版社：示例社；第 2 版"),
        ]
        for line, author, title, year, url, note in cases:
            with self.subTest(line=line):
                entry = references.parse_references([line])[0]
                self.assertEqual(entry["author"], author)
                self.assertEqual(entry["title"], title)
                self.assertEqual(entry["year"], year)
                self.assertEqual(entry["url"], url)
                self.assertEqual(entry["note"], note)

    def test_non_http_links_are_not_clickable_but_preserved(self):
        lines = [
            "作者 | 标题 | 2024 | javascript:alert(1) | 说明",
            "作者 | 标题 | 2024 | data:text/html,<script>alert(1)</script>",
            "作者 | 标题 | 2024 | //evil.example/x",
            "作者 | 标题 | 2024 | /relative/path",
            "作者 | 标题 | 2024 | ftp://example.com/file.pdf",
            "作者 | 标题 | 2024 | doi:10.1000/xyz",
            "作者 | 标题 | 2024 | example.com/no-scheme",
        ]
        parsed = references.parse_references(lines)
        self.assertEqual(len(parsed), len(lines))
        for entry in parsed:
            self.assertEqual(entry["url"], "", entry["raw"])
        self.assertIn("javascript:alert(1)", parsed[0]["note"])
        self.assertIn("说明", parsed[0]["note"])
        self.assertIn("data:text/html", parsed[1]["note"])
        self.assertIn("//evil.example/x", parsed[2]["note"])
        self.assertIn("doi:10.1000/xyz", parsed[5]["note"])
        markup = references.references_markup({"references": lines})
        self.assertNotIn("<a ", markup)
        self.assertNotIn('href="javascript', markup)
        self.assertNotIn('href="data:', markup)
        self.assertNotIn('href="//', markup)
        self.assertIn("javascript:alert(1)", markup, "非 http(s) 链接原文仍应显示为纯文本")

    def test_http_links_accept_query_and_fragment(self):
        entry = references.parse_references(["A | B | 2024 | https://example.com/path?a=1&b=2#frag | note"])[0]
        self.assertEqual(entry["url"], "https://example.com/path?a=1&b=2#frag")

    def test_input_shapes(self):
        # 单个字符串
        self.assertEqual(len(references.parse_references("作者 | 标题 | 2024")), 1)
        # 多行字符串
        multi = references.parse_references("作者一 | 标题一 | 2024\n作者二 | 标题二 | 2025 | https://example.com")
        self.assertEqual([e["title"] for e in multi], ["标题一", "标题二"])
        # 空行与空白被跳过
        self.assertEqual(len(references.parse_references(["", "  ", "作者 | 标题"])), 1)
        # 字典（单条）
        single = references.parse_references(
            {"author": "作者", "title": "标题", "year": 2024, "url": "https://example.com", "note": "说明"}
        )[0]
        self.assertEqual(single["year"], "2024")
        self.assertEqual(single["url"], "https://example.com")
        self.assertEqual(single["title"], "标题")
        # 字典包装 entries / references / items
        for key in ("entries", "references", "items"):
            with self.subTest(key=key):
                parsed = references.parse_references({key: [{"title": "T1"}, {"author": "A2", "title": "T2"}]})
                self.assertEqual([e["title"] for e in parsed], ["T1", "T2"])
        # 混合列表
        mixed = references.parse_references(["A | T | 2024", {"author": "B", "title": "U"}, None, 42, True])
        self.assertEqual([e["title"] for e in mixed], ["T", "U"])

    def test_empty_and_invalid_values(self):
        for value in (None, "", "   ", [], {}, (), False, True, 0, 123, [None, "", "  "]):
            with self.subTest(value=value):
                self.assertEqual(references.parse_references(value), [])

    def test_idempotent(self):
        original = references.parse_references(
            ["作者 | 标题 | 2024 | https://example.com | 说明", "坏链接 | 标题 | 2024 | javascript:x", "只有作者"]
        )
        self.assertEqual(references.parse_references(original), original)

    def test_dict_alias_keys(self):
        entry = references.parse_references(
            {"authors": "作者", "name": "标题", "date": "2024-05", "link": "https://example.com", "publisher": "出版社"}
        )[0]
        self.assertEqual(entry["author"], "作者")
        self.assertEqual(entry["title"], "标题")
        self.assertEqual(entry["year"], "2024-05")
        self.assertEqual(entry["url"], "https://example.com")
        self.assertEqual(entry["note"], "出版社")


class ReferencesMarkupTests(unittest.TestCase):
    def test_empty_returns_empty_string(self):
        cases = [None, {}, {"references": []}, {"references": ""}, {"references": None}, {"references": ["", "  "]}]
        for post in cases:
            with self.subTest(post=post):
                self.assertEqual(references.references_markup(post), "")
                self.assertEqual(references.references_markup(post, "en"), "")
        self.assertEqual(references.references_markup(SimpleNamespace()), "")
        self.assertEqual(references.references_markup(SimpleNamespace(references=[])), "")

    def test_zh_and_en_markup(self):
        post = {"references": ["作者 | 标题 | 2024 | https://example.com | 说明"]}
        zh = references.references_markup(post, "zh")
        self.assertIn('<section class="post-references"', zh)
        self.assertIn('aria-labelledby="post-references-title"', zh)
        self.assertIn('id="post-references-title">参考文献</h2>', zh)
        self.assertIn('<ol class="post-references-list">', zh)
        self.assertIn('<li class="post-reference" data-reference-index="1">', zh)
        self.assertIn("作者", zh)
        self.assertIn("标题", zh)
        self.assertIn("2024", zh)
        self.assertIn("说明", zh)
        en = references.references_markup(post, "en")
        self.assertIn(">References</h2>", en)
        self.assertNotIn("参考文献", en)
        self.assertIn("post-references", en)
        # 默认语言为中文
        self.assertEqual(references.references_markup(post), zh)

    def test_links_only_http_and_safe_attributes(self):
        post = {
            "references": [
                "作者 | 标题 | 2024 | https://example.com/a?x=1&y=2 | 说明",
                "作者 | 纯文本 | 2024 | 无链接说明",
            ]
        }
        markup = references.references_markup(post)
        self.assertEqual(markup.count("<a "), 1)
        self.assertIn('href="https://example.com/a?x=1&amp;y=2"', markup)
        self.assertIn('target="_blank"', markup)
        self.assertIn('rel="noopener noreferrer"', markup)
        self.assertNotIn("javascript:", markup.lower())
        self.assertNotIn("onclick", markup.lower())

    def test_author_title_rendering(self):
        both = references.references_markup({"references": ["作者 | 标题 | 2024"]})
        self.assertIn('<span class="post-reference-author">作者</span>', both)
        self.assertIn('<span class="post-reference-title">标题</span>', both)
        only_author = references.references_markup({"references": ["只有作者 | | 2024"]})
        self.assertNotIn("post-reference-author", only_author)
        self.assertIn('<span class="post-reference-title">只有作者</span>', only_author)
        # 有作者无标题时，作者只出现一次（作为主文本）
        self.assertEqual(only_author.count("只有作者"), 1)

    def test_html_escaping(self):
        post = {
            "references": [
                '<script>alert("author")</script> | <img src=x onerror="alert(1)"> | <b>2024</b> | https://example.com/?q="><script> | <i>note</i> & "quoted"',
                "作者 | 标题<script> | 2024 | javascript:alert(1) | <svg onload=alert(1)>",
            ]
        }
        markup = references.references_markup(post)
        self.assertNotIn("<script>", markup)
        self.assertNotIn("<img src=x", markup)
        self.assertNotIn("<svg onload", markup)
        self.assertNotIn("<i>note</i>", markup)
        self.assertIn("&lt;script&gt;alert(&quot;author&quot;)&lt;/script&gt;", markup)
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", markup)
        self.assertIn("&lt;i&gt;note&lt;/i&gt; &amp; &quot;quoted&quot;", markup)
        self.assertNotIn('href="https://example.com/?q="', markup, "含引号的 URL 不得逃出属性")
        self.assertNotIn("onerror=\"", markup)
        self.assertIn("&lt;svg onload=alert(1)&gt;", markup, "危险标签只能作为转义后的纯文本出现")

    def test_post_object_and_dict_forms(self):
        refs = ["作者 | 标题 | 2024 | https://example.com"]
        from_object = references.references_markup(SimpleNamespace(references=refs))
        from_dict = references.references_markup({"references": refs})
        self.assertEqual(from_object, from_dict)
        # 已经解析过的列表（幂等）
        parsed = references.parse_references(refs)
        self.assertEqual(references.references_markup({"references": parsed}), from_dict)

    def test_coexists_with_sources(self):
        post = build.read_post(REPO_ROOT / "posts" / "2027-01-02-market-watch-sample.md")
        self.assertTrue(post.sources, "示例文章应有 sources")
        sources_before = build.sources_markup(post)
        self.assertIn("post-sources", sources_before)
        self.assertNotIn("post-references", sources_before)

        post.references = ["国家统计局 | 公开统计口径说明 | 2027-01-02 | https://www.stats.gov.cn/ | 与来源卡片并存"]
        sources_after = build.sources_markup(post)
        self.assertEqual(sources_after, sources_before, "references 不应改变既有 sources_markup 输出")
        refs_markup = references.references_markup(post, "zh")
        self.assertIn("post-references", refs_markup)
        self.assertIn("公开统计口径说明", refs_markup)
        self.assertIn("post-sources", sources_after)
        # 两者同时出现在页面时互不覆盖
        combined = sources_after + refs_markup
        self.assertEqual(combined.count('class="post-sources"'), 1)
        self.assertEqual(combined.count('class="post-references"'), 1)
        self.assertIn("https://www.stats.gov.cn/", combined)

    def test_raw_front_matter_value_works_on_post(self):
        post = SimpleNamespace(references=["A | B | 2024 | https://example.com | 说明"])
        markup = references.references_markup(post, "en")
        self.assertIn(">References</h2>", markup)
        self.assertIn("https://example.com", markup)

    def test_multiple_entries_numbered_in_order(self):
        post = {"references": ["A | 第一 | 2020", "B | 第二 | 2021", "C | 第三 | 2022"]}
        markup = references.references_markup(post)
        self.assertEqual(markup.count('<li class="post-reference"'), 3)
        self.assertEqual(markup.count("data-reference-index="), 3)
        self.assertLess(markup.index("第一"), markup.index("第二"))
        self.assertLess(markup.index("第二"), markup.index("第三"))


if __name__ == "__main__":
    unittest.main()
