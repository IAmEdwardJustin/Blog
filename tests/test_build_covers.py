"""build.resolve_cover / build.cover_relative 的单元测试。"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build


class ResolveCoverTests(unittest.TestCase):
    def test_relative_cover_gets_images_prefix(self):
        self.assertEqual(
            build.resolve_cover("covers/a.jpg", "../"),
            "../static/images/covers/a.jpg",
            "相对路径应补 images/ 与 root 前缀",
        )

    def test_images_prefix_is_kept(self):
        self.assertEqual(
            build.resolve_cover("images/journal-river.jpg", ""),
            "static/images/journal-river.jpg",
            "已带 images/ 的路径不应重复添加",
        )

    def test_static_prefix_is_stripped(self):
        self.assertEqual(
            build.resolve_cover("static/images/journal-river.jpg", "../"),
            "../static/images/journal-river.jpg",
            "static/ 前缀应只保留一份",
        )

    def test_leading_slash_is_normalized(self):
        self.assertEqual(
            build.resolve_cover("/images/journal-river.jpg", "../"),
            "../static/images/journal-river.jpg",
            "以 / 开头的站内路径应归一化",
        )

    def test_remote_and_data_covers_are_untouched(self):
        for cover in (
            "https://cdn.example.test/cover.jpg",
            "//cdn.example.test/cover.jpg",
            "data:image/png;base64,AAAA",
        ):
            with self.subTest(cover=cover):
                self.assertEqual(
                    build.resolve_cover(cover, "../"),
                    cover,
                    "外链与 data: 封面应原样返回",
                )

    def test_empty_cover_returns_empty(self):
        self.assertEqual(build.resolve_cover("", "../"), "", "空封面应返回空串")
        self.assertEqual(build.resolve_cover("   ", "../"), "", "只有空白也应视为空封面")

    def test_cover_path_is_url_quoted(self):
        self.assertEqual(
            build.resolve_cover("封面 1.jpg", ""),
            "static/images/%E5%B0%81%E9%9D%A2%201.jpg",
            "中文与空格应被 URL 编码，避免链接失效",
        )


class CoverRelativeTests(unittest.TestCase):
    def test_author_cover_wins(self):
        post = SimpleNamespace(cover="images/x.jpg", slug="2027")
        self.assertEqual(
            build.cover_relative(post), "images/x.jpg", "作者手选封面优先于默认插画"
        )

    def test_default_artwork_for_the_2027_post(self):
        post = SimpleNamespace(cover="", slug="2027")
        self.assertEqual(
            build.cover_relative(post),
            "images/journal-winter.jpg",
            "《致2027》没有封面时应退回冬夜插画",
        )

    def test_other_posts_without_cover_stay_empty(self):
        post = SimpleNamespace(cover="  ", slug="a-note")
        self.assertEqual(
            build.cover_relative(post), "", "其它文章没有封面时应返回空串（交给卡片样式兜底）"
        )


if __name__ == "__main__":
    unittest.main()
