"""languages.ui / en / template 的单元测试。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import languages


class UiTests(unittest.TestCase):
    def test_default_is_chinese(self):
        self.assertFalse(languages.en(), "默认语言应为中文")
        self.assertEqual(languages.ui("中文", "English"), "中文", "默认应返回中文")

    def test_english_context_switches_values(self):
        with languages.language(True):
            self.assertTrue(languages.en(), "进入英文上下文后 en() 应为 True")
            self.assertEqual(languages.ui("中文", "English"), "English", "英文上下文应返回英文")
        self.assertFalse(languages.en(), "退出上下文后应恢复中文")
        self.assertEqual(languages.ui("中文", "English"), "中文", "退出后应再返回中文")

    def test_context_is_restored_even_on_error(self):
        with self.assertRaises(RuntimeError):
            with languages.language(True):
                raise RuntimeError("用例故意抛出")
        self.assertFalse(languages.en(), "上下文即使异常退出也必须恢复原语言")
        self.assertEqual(languages.ui("中", "英"), "中", "恢复后应返回中文")


class TemplateTests(unittest.TestCase):
    def test_chinese_mode_returns_text_verbatim(self):
        text = "阅读 与 文章"
        self.assertEqual(
            languages.template(text), text, "中文模式下模板替换应是恒等操作"
        )

    def test_known_strings_are_translated_in_english_mode(self):
        with languages.language(True):
            self.assertEqual(
                languages.template("文章"),
                "Writing",
                "已知词条应替换成英文",
            )
            self.assertEqual(
                languages.template("阅读 与 文章"),
                "阅读 与 Writing",
                "只替换词条表内的片段，未知片段保持原样",
            )

    def test_unknown_key_is_left_untouched(self):
        unknown = "这条文案不在词条表里"
        with languages.language(True):
            self.assertEqual(
                languages.template(unknown),
                unknown,
                "未知键的行为应与现有实现一致：原样保留",
            )

    def test_tags_mapping(self):
        self.assertEqual(languages.TAGS["阅读"], "Reading", "标签表应把「阅读」映射为 Reading")
        self.assertEqual(languages.TAGS["工程"], "Engineering", "标签表应把「工程」映射为 Engineering")


if __name__ == "__main__":
    unittest.main()
