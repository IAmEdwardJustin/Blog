"""tools.check_site 的产物校验测试：最小 dist 全部在临时目录里。"""

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import check_site

from tests.support import TempDirMixin

ROBOTS = "User-agent: *\nAllow: /\nSitemap: https://edwardjustin.com/sitemap.xml\n"
SITEMAP = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    "  <url><loc>https://edwardjustin.com/</loc></url>\n"
    "  <url><loc>https://edwardjustin.com/posts/hello</loc></url>\n"
    "</urlset>\n"
)


class CheckSiteTests(TempDirMixin, unittest.TestCase):
    def make_dist(self, *, broken_reference=False, placeholder=False, drop_sitemap=False):
        dist = Path(self.tmp) / "dist"
        (dist / "static" / "images").mkdir(parents=True)
        (dist / "posts").mkdir()
        (dist / "static" / "style.css").write_text("body{}\n", encoding="utf-8")
        (dist / "static" / "images" / "pic.jpg").write_bytes(b"\xff\xd8\xff\xd9")
        (dist / "posts" / "hello.html").write_text(
            '<a href="../index.html">back</a>\n', encoding="utf-8"
        )
        extra = ""
        if broken_reference:
            extra = '<img src="static/images/missing.png" alt="">'
        if placeholder:
            extra += "<p>{{TITLE}}</p>"
        (dist / "index.html").write_text(
            "<!doctype html><html><head>"
            '<link rel="stylesheet" href="static/style.css">'
            "</head><body>"
            '<a href="posts/hello.html">hello</a>'
            '<img src="static/images/pic.jpg" alt="pic">'
            f"{extra}"
            "</body></html>\n",
            encoding="utf-8",
        )
        if not drop_sitemap:
            (dist / "sitemap.xml").write_text(SITEMAP, encoding="utf-8")
        (dist / "robots.txt").write_text(ROBOTS, encoding="utf-8")
        (dist / "_headers").write_text("/*\n  Cache-Control: max-age=0\n", encoding="utf-8")
        (dist / ".nojekyll").write_text("", encoding="utf-8")
        return dist

    def run_check(self, dist):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_site.main([str(dist)])
        return code, out.getvalue(), err.getvalue()

    def test_minimal_dist_passes(self):
        code, out, err = self.run_check(self.make_dist())
        self.assertEqual(code, 0, f"最小合法产物应通过，stderr={err!r}")
        self.assertIn("构建产物检查通过", out, f"通过时应打印确认信息：{out!r}")

    def test_missing_reference_fails_with_exit_code_one(self):
        code, _, err = self.run_check(self.make_dist(broken_reference=True))
        self.assertEqual(code, 1, f"坏引用应返回退出码 1，实际 {code}")
        self.assertIn("引用缺失", err, f"失败信息应指出缺失的引用，stderr={err!r}")
        self.assertIn(
            "static/images/missing.png", err, f"失败信息应包含具体路径，stderr={err!r}"
        )

    def test_unreplaced_placeholder_fails(self):
        code, _, err = self.run_check(self.make_dist(placeholder=True))
        self.assertEqual(code, 1, f"未替换的占位符应返回 1，实际 {code}")
        self.assertIn("占位符", err, f"应报出占位符问题，stderr={err!r}")

    def test_missing_sitemap_fails(self):
        code, _, err = self.run_check(self.make_dist(drop_sitemap=True))
        self.assertEqual(code, 1, f"缺少 sitemap 应返回 1，实际 {code}")
        self.assertIn("缺少 sitemap.xml", err, f"应提示缺少 sitemap，stderr={err!r}")

    def test_missing_dist_directory_returns_two(self):
        code, _, err = self.run_check(Path(self.tmp) / "not-built")
        self.assertEqual(code, 2, f"目录不存在应返回 2（用法错误），实际 {code}")
        self.assertIn("找不到构建目录", err, f"应说明目录不存在，stderr={err!r}")


if __name__ == "__main__":
    unittest.main()
