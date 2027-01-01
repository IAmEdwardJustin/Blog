"""build.strip_markdown / count_words / estimate_reading_minutes 的单元测试。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build


class StripMarkdownTests(unittest.TestCase):
    def test_markers_are_removed_but_text_is_kept(self):
        text = (
            "# 标题\n\n"
            "**粗体** 与 `code` [链接](http://x) ![图](a.png)\n"
            "```\ncode\n```\n"
            "> 引用"
        )
        self.assertEqual(
            build.strip_markdown(text),
            "标题 粗体 与 code 链接 引用",
            "摘要用的纯文本应去掉标题井号、加粗、代码块与图片，但保留可读文字",
        )

    def test_plain_text_is_unchanged(self):
        self.assertEqual(
            build.strip_markdown("一段普通中文。"), "一段普通中文。", "纯文本不应被改动"
        )

    def test_whitespace_is_collapsed(self):
        self.assertEqual(
            build.strip_markdown("a\n\n\nb\t\tc"),
            "a b c",
            "多余空白应折叠成单个空格",
        )


class CountWordsTests(unittest.TestCase):
    def test_empty_text(self):
        self.assertEqual(build.count_words(""), 0, "空文本应为 0 字")
        self.assertEqual(build.count_words("   \n\t "), 0, "只有空白也应为 0 字")

    def test_chinese_counts_each_character(self):
        self.assertEqual(build.count_words("你好世界"), 4, "中文按字计数")

    def test_english_counts_each_word(self):
        self.assertEqual(build.count_words("hello world"), 2, "英文按词计数")

    def test_mixed_text_adds_both(self):
        self.assertEqual(
            build.count_words("你好 world 世界"), 5, "中英混排应是汉字数 + 英文词数"
        )

    def test_markdown_syntax_does_not_inflate_count(self):
        self.assertEqual(
            build.count_words("# 标题\n\n正文"),
            4,
            "井号与换行不应计入字数",
        )

    def test_count_is_non_negative_and_monotonic(self):
        previous = 0
        for length in (0, 1, 2, 10, 100, 1000):
            with self.subTest(length=length):
                text = "字" * length
                current = build.count_words(text)
                self.assertGreaterEqual(current, 0, "字数不可能为负")
                self.assertGreaterEqual(
                    current, previous, f"文本变长后字数不应减少（{length} 字）"
                )
                previous = current


class EstimateReadingMinutesTests(unittest.TestCase):
    def test_never_below_one_minute(self):
        for text in ("", "短", "one two"):
            with self.subTest(text=text):
                self.assertGreaterEqual(
                    build.estimate_reading_minutes(build.count_words(text), text),
                    1,
                    "阅读时间至少 1 分钟",
                )

    def test_chinese_reading_speed(self):
        text = "字" * 380
        self.assertEqual(
            build.estimate_reading_minutes(380, text), 1, "380 个汉字约 1 分钟"
        )
        self.assertEqual(
            build.estimate_reading_minutes(760, "字" * 760), 2, "760 个汉字约 2 分钟"
        )

    def test_english_reading_speed(self):
        text = " ".join(["word"] * 440)
        self.assertEqual(
            build.estimate_reading_minutes(440, text), 2, "440 个英文词约 2 分钟"
        )

    def test_estimate_is_monotonic_with_length(self):
        previous = 1
        for length in (0, 10, 100, 380, 760, 1520):
            with self.subTest(length=length):
                text = "字" * length
                current = build.estimate_reading_minutes(build.count_words(text), text)
                self.assertGreaterEqual(
                    current, previous, f"更长文本的阅读时间不应更短（{length} 字）"
                )
                self.assertGreaterEqual(current, 1, "阅读时间至少 1 分钟")
                previous = current


if __name__ == "__main__":
    unittest.main()
