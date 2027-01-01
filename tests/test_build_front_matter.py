"""build.parse_front_matter / split_translation 的单元测试。"""

import sys
import unittest
from pathlib import Path

# 允许「python -m unittest discover」与「python tests/xxx.py」两种运行方式。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build

from tests.support import TempDirMixin


class ParseFrontMatterTests(unittest.TestCase):
    def test_normal_fields(self):
        text = (
            "---\n"
            "title: 一篇手记\n"
            "slug: a-note\n"
            "date: 2027-01-02\n"
            "section: math\n"
            "cover: images/journal-river.jpg\n"
            "---\n"
            "\n"
            "正文第一段。\n"
        )
        meta, body = build.parse_front_matter(text)
        self.assertEqual(meta["title"], "一篇手记", f"title 解析错误：{meta!r}")
        self.assertEqual(meta["slug"], "a-note", f"slug 解析错误：{meta!r}")
        self.assertEqual(meta["date"], "2027-01-02", f"date 应保持字符串：{meta!r}")
        self.assertEqual(meta["section"], "math", f"section 解析错误：{meta!r}")
        self.assertEqual(
            meta["cover"], "images/journal-river.jpg", f"cover 解析错误：{meta!r}"
        )
        self.assertEqual(body, "正文第一段。\n", f"正文应去掉首尾分隔符：{body!r}")

    def test_missing_front_matter_returns_empty_mapping(self):
        meta, body = build.parse_front_matter("没有 front matter 的正文\n")
        self.assertEqual(meta, {}, f"无分隔符时应返回空字典，实际 {meta!r}")
        self.assertEqual(body, "没有 front matter 的正文\n", "正文应原样返回")

    def test_missing_fields_are_absent_not_defaulted(self):
        meta, _ = build.parse_front_matter("---\ntitle: 只有标题\n---\n\n正文\n")
        self.assertEqual(set(meta), {"title"}, f"未写出的字段不应凭空出现：{meta!r}")
        self.assertIsNone(meta.get("draft"), "缺省 draft 应交给调用方决定")
        self.assertIsNone(meta.get("date"), "缺省 date 应交给调用方决定")

    def test_unclosed_front_matter_is_treated_as_body(self):
        text = "---\ntitle: 没有结束分隔符\n"
        meta, body = build.parse_front_matter(text)
        self.assertEqual(meta, {}, f"未闭合时不应吞掉正文：{meta!r}")
        self.assertEqual(body, text, "未闭合时正文应原样保留")

    def test_quotes_and_inline_arrays(self):
        text = (
            "---\n"
            'title: "A \\"quoted\\" title"\n'
            "summary: 'single quoted'\n"
            "tags: [阅读, 工程]\n"
            "---\n"
            "\n"
            "body\n"
        )
        meta, _ = build.parse_front_matter(text)
        self.assertEqual(
            meta["title"], 'A "quoted" title', f"双引号转义解析错误：{meta!r}"
        )
        self.assertEqual(meta["summary"], "single quoted", f"单引号解析错误：{meta!r}")
        self.assertEqual(meta["tags"], ["阅读", "工程"], f"行内数组解析错误：{meta!r}")

    def test_json_style_array_keeps_spaces(self):
        meta, _ = build.parse_front_matter(
            '---\ntags: ["plain html", "fake yaml"]\n---\n\nbody\n'
        )
        self.assertEqual(
            meta["tags"], ["plain html", "fake yaml"], f"行内数组应保留引号内空格：{meta!r}"
        )

    def test_indented_list_items(self):
        meta, _ = build.parse_front_matter("---\ntags:\n  - one\n  - two\n---\n\nbody\n")
        self.assertEqual(meta["tags"], ["one", "two"], f"缩进列表解析错误：{meta!r}")

    def test_bom_and_crlf_from_windows_checkout(self):
        text = "\ufeff---\r\ntitle: crlf\r\ndraft: true\r\n---\r\n\r\nbody\r\n"
        meta, body = build.parse_front_matter(text)
        self.assertEqual(meta.get("title"), "crlf", f"CRLF 检出应能解析：{meta!r}")
        self.assertEqual(meta.get("draft"), "true", f"布尔原值应保留为字符串：{meta!r}")
        # 解析入口已把 \r\n 归一成 \n，正文不应残留 \r。
        self.assertEqual(body, "body\n", f"CRLF 正文应被归一成 LF：{body!r}")


class DraftBooleanTests(TempDirMixin, unittest.TestCase):
    """draft 的布尔语义在 read_post 里由 _parse_bool 完成，这里做端到端锁定。"""

    def _post(self, front_matter):
        path = Path(self.tmp) / "2026-05-01-draft-check.md"
        path.write_text(front_matter, encoding="utf-8")
        return build.read_post(path)

    def test_draft_true_strings(self):
        for raw in ("true", "True", "yes", "on", "1", "是"):
            with self.subTest(raw=raw):
                post = self._post(
                    f"---\ntitle: 草稿\nslug: draft-check\ndraft: {raw}\n---\n\n正文\n"
                )
                self.assertTrue(post.draft, f"draft: {raw} 应被识别为真")

    def test_draft_false_strings(self):
        for raw in ("false", "False", "no", "off", "0", "''"):
            with self.subTest(raw=raw):
                post = self._post(
                    f"---\ntitle: 公开\nslug: draft-check\ndraft: {raw}\n---\n\n正文\n"
                )
                self.assertFalse(post.draft, f"draft: {raw!r} 应被识别为假")

    def test_draft_absent_is_false(self):
        post = self._post("---\ntitle: 公开\nslug: draft-check\n---\n\n正文\n")
        self.assertFalse(post.draft, f"未声明 draft 的文章应按公开处理：{post.draft!r}")


class SplitTranslationTests(unittest.TestCase):
    def test_single_marker(self):
        zh, english = build.split_translation("中文正文\n<!-- edward:en -->\nEnglish body")
        self.assertEqual(zh, "中文正文\n", f"中文段错误：{zh!r}")
        self.assertEqual(english, "English body", f"英文段错误：{english!r}")

    def test_marker_allows_trailing_spaces(self):
        zh, english = build.split_translation("中文\n<!-- edward:en -->   \nEnglish")
        self.assertEqual(english, "English", "分隔符行尾空白应被容忍")
        self.assertEqual(zh, "中文\n", "中文段应保留原样")

    def test_no_marker_means_chinese_only(self):
        zh, english = build.split_translation("只有中文")
        self.assertEqual(zh, "只有中文", "没有标记时应整段留在中文")
        self.assertEqual(english, "", "没有标记时英文段应为空")

    def test_inline_marker_is_not_a_separator(self):
        text = "正文里提到 <!-- edward:en --> 但不在独立行"
        zh, english = build.split_translation(text)
        self.assertEqual(zh, text, "行内提及标记不应被当成分隔符")
        self.assertEqual(english, "", "行内提及不应产生英文段")

    def test_second_marker_is_rejected(self):
        text = "中文\n<!-- edward:en -->\nEnglish\n<!-- edward:en -->\n又一段"
        with self.assertRaises(build.BuildError) as ctx:
            build.split_translation(text)
        self.assertIn(
            "多个英文分隔标记",
            str(ctx.exception),
            "重复标记应给出可读的中文错误",
        )


if __name__ == "__main__":
    unittest.main()
