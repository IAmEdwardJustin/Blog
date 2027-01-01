"""build.versioned_asset 与 build.image_dimensions 的单元测试。"""

import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build

from tests.support import TempDirMixin


class VersionedAssetTests(TempDirMixin, unittest.TestCase):
    def test_crlf_and_lf_yield_the_same_fingerprint(self):
        """回归点：Windows 检出是 CRLF、CI 是 LF，指纹必须一致。"""

        lf = self.path("lf", "app.js")
        lf.write_bytes(b"const a = 1;\nconst b = 2;\n")
        crlf = self.path("crlf", "app.js")
        crlf.write_bytes(b"const a = 1;\r\nconst b = 2;\r\n")
        self.assertEqual(
            build.versioned_asset(lf),
            build.versioned_asset(crlf),
            "同名文件仅换行不同（CRLF vs LF）时必须得到相同指纹，否则本地与线上资源名会漂移",
        )

    def test_fingerprint_format(self):
        path = self.path("assets", "main.js")
        path.write_bytes(b"console.log(1);\n")
        name = build.versioned_asset(path)
        self.assertRegex(
            name,
            r"^main\.[0-9a-f]{16}\.js$",
            f"输出格式应为 <stem>.<16位十六进制><suffix>，实际 {name!r}",
        )
        digest = hashlib.sha256(b"console.log(1);\n").hexdigest()[:16]
        self.assertIn(digest, name, "指纹应是归一化换行后内容的 sha256 前 16 位")

    def test_different_content_yields_different_fingerprint(self):
        first = self.path("a", "style.css")
        first.write_bytes(b"body{color:#000}\n")
        second = self.path("b", "style.css")
        second.write_bytes(b"body{color:#fff}\n")
        self.assertNotEqual(
            build.versioned_asset(first),
            build.versioned_asset(second),
            "内容不同必须得到不同指纹，否则缓存无法失效",
        )

    def test_same_content_in_different_directories(self):
        first = self.path("x", "i18n.js")
        first.write_bytes(b"export const a = 1;\n")
        second = self.path("y", "i18n.js")
        second.write_bytes(b"export const a = 1;\n")
        self.assertEqual(
            build.versioned_asset(first),
            build.versioned_asset(second),
            "指纹只应取决于文件名与内容，与所在目录无关",
        )

    def test_multi_dot_stem_is_kept(self):
        path = self.path("assets", "main.min.js")
        path.write_bytes(b"var a=1;\n")
        name = build.versioned_asset(path)
        self.assertRegex(
            name,
            r"^main\.min\.[0-9a-f]{16}\.js$",
            f"多点文件名应保留完整 stem，实际 {name!r}",
        )


class ImageDimensionsTests(unittest.TestCase):
    def test_real_jpeg_dimensions(self):
        dimensions = build.image_dimensions("images/journal-river.jpg")
        self.assertEqual(
            dimensions,
            (1536, 1024),
            f"journal-river.jpg 的像素尺寸应与 JPEG 帧头一致，实际 {dimensions!r}",
        )

    def test_svg_returns_none(self):
        self.assertIsNone(
            build.image_dimensions("images/island.svg"),
            "SVG 没有像素宽高，应返回 None 让页面省略属性",
        )

    def test_missing_file_returns_none(self):
        self.assertIsNone(
            build.image_dimensions("images/definitely-missing-file.jpg"),
            "文件不存在时应返回 None 而不是抛错",
        )

    def test_cached_result_is_stable(self):
        first = build.image_dimensions("images/journal-river.jpg")
        second = build.image_dimensions("images/journal-river.jpg")
        self.assertEqual(first, second, "lru_cache 命中的结果应与首次一致")


if __name__ == "__main__":
    unittest.main()
