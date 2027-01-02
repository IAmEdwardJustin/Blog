"""tools.audit_performance 的测试：在临时目录里构造 dist 与 _headers，断言统计数字。

gzip 估算值由测试用同样的 ``gzip.compress(data, compresslevel=9, mtime=0)`` 现算，
不写死跨 zlib 版本可能变化的字节数。
"""

from __future__ import annotations

import contextlib
import gzip
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import audit_performance

from tests.support import TempDirMixin

STYLE_HASH = "0123456789abcdef"
MAIN_HASH = "fedcba9876543210"
SEARCH_HASH = "0011223344556677"

STYLE_URL = f"/static/style.{STYLE_HASH}.css"
MAIN_URL = f"/static/main.{MAIN_HASH}.js"
SEARCH_URL = f"/search.{SEARCH_HASH}.js"
EN_SEARCH_URL = f"/en/search.{SEARCH_HASH}.js"
FINGERPRINTED = sorted([STYLE_URL, MAIN_URL, SEARCH_URL, EN_SEARCH_URL])

# ---- 构造用的确定性内容（重复文本让 gzip 后明显小于原始体积） ----------------

STYLE = (
    ":root{--ink:#1f2328;--paper:#f4f0e6;--accent:#8a5a2b}\n"
    "body{margin:0;background:var(--paper);color:var(--ink);"
    "font-family:Georgia,'Noto Serif SC',serif;line-height:1.75}\n"
    ".page-home main{max-width:72ch;margin:0 auto;padding:2rem 1rem}\n"
    ".post-body a{color:var(--accent);text-decoration:underline}\n"
) * 40
MAIN = (
    "/* main.js：主题切换、搜索与阅读进度 */\n"
    "window.addEventListener('load', function () { console.log('Edward Notes ready'); });\n"
    "document.documentElement.setAttribute('data-ready', '1');\n"
) * 40
SEARCH = (
    "window.journalText = JSON.parse('{\"hello-world\":\"hello world\"}');\n"
    "window.journalIndex = [{slug:'hello-world',title:'Hello World'}];\n"
) * 40
INDEX = (
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
    "<title>Edward&#x27;s Notes</title>"
    f'<link rel="stylesheet" href="static/style.{STYLE_HASH}.css">'
    f'<script src="static/main.{MAIN_HASH}.js" defer></script>'
    "</head><body><main><h1>首页</h1>"
    "<p>" + "欢迎来到 Edward's Notes，这里记录阅读、写作与生活。" * 30 + "</p>"
    "</main></body></html>\n"
).encode("utf-8")
POST = (
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
    "<title>Hello World · Edward&#x27;s Notes</title>"
    f'<link rel="stylesheet" href="../static/style.{STYLE_HASH}.css">'
    f'<script src="../static/main.{MAIN_HASH}.js" defer></script>'
    "</head><body><article><h1>Hello World</h1>"
    "<p>" + "这是一篇用于测试的文章正文，包含足够多的重复内容以便估算 gzip 体积。" * 30 + "</p>"
    "</article></body></html>\n"
).encode("utf-8")

MAIN_RULE = f"/static/main.{MAIN_HASH}.js\n  Cache-Control: public, max-age=31536000, immutable\n\n"
HEADERS = (
    "# 缓存策略（注释行应被忽略）\n"
    "/*\n  X-Content-Type-Options: nosniff\n  Referrer-Policy: strict-origin-when-cross-origin\n\n"
    "/static/*\n  Cache-Control: public, max-age=3600\n\n"
    "/static/images/*\n  Cache-Control: public, max-age=86400\n\n"
    f"/static/style.{STYLE_HASH}.css\n  Cache-Control: public, max-age=31536000, immutable\n\n"
    + MAIN_RULE
    + f"/search.{SEARCH_HASH}.js\n  Cache-Control: public, max-age=31536000, immutable\n\n"
    + f"/en/search.{SEARCH_HASH}.js\n  Cache-Control: public, max-age=31536000, immutable\n"
).encode("utf-8")


def gzip_len(data: bytes) -> int:
    """与工具相同的 gzip 估算方式。"""

    return len(gzip.compress(data, compresslevel=9, mtime=0))


def expected_category(rel: str) -> str:
    """测试自己的分类预期（按扩展名）：HTML/CSS/JS/图片/字体/其它。"""

    suffix = Path(rel).suffix.lower()
    if suffix in (".html", ".htm"):
        return "html"
    if suffix == ".css":
        return "css"
    if suffix in (".js", ".mjs", ".cjs"):
        return "js"
    if suffix in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif", ".svg", ".ico", ".bmp", ".tif", ".tiff"):
        return "images"
    if suffix in (".woff", ".woff2", ".ttf", ".otf", ".eot"):
        return "fonts"
    return "other"


class AuditPerformanceTests(TempDirMixin, unittest.TestCase):
    # ---- 测试数据 -------------------------------------------------------

    def base_files(self) -> dict[str, bytes]:
        """一份小型但类型齐全的 dist：14 个文件，覆盖六种分类。"""

        return {
            "index.html": INDEX,
            "posts/hello.html": POST,
            f"static/style.{STYLE_HASH}.css": STYLE.encode("utf-8"),
            f"static/main.{MAIN_HASH}.js": MAIN.encode("utf-8"),
            "static/library.js": b"window.library = { version: 1 };\n",
            "static/vendor/lib.min.js": b"/* vendor library, not fingerprinted */\n",
            f"search.{SEARCH_HASH}.js": SEARCH.encode("utf-8"),
            f"en/search.{SEARCH_HASH}.js": SEARCH.encode("utf-8"),
            "static/images/pic.jpg": b"\xff\xd8\xff\xe0" + b"\x00" * 1000,
            "static/images/cover.svg": b"<svg xmlns='http://www.w3.org/2000/svg'></svg>\n",
            "static/fonts/font.woff2": b"wOF2" + b"\x01" * 300,
            "feed.xml": b"<?xml version='1.0'?><rss version='2.0'></rss>\n",
            "_headers": HEADERS,
            ".nojekyll": b"",
        }

    def write_dist(self, files: dict[str, bytes], name: str = "dist") -> Path:
        dist = Path(self.tmp) / name
        dist.mkdir(parents=True, exist_ok=True)
        for rel, data in files.items():
            target = dist.joinpath(*rel.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return dist

    # ---- 运行与断言辅助 -------------------------------------------------

    def run_audit(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = audit_performance.main([str(arg) for arg in args])
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        return int(code), out.getvalue(), err.getvalue()

    def run_json(self, dist: Path, *extra: str) -> tuple[int, dict, str, str]:
        code, out, err = self.run_audit(str(dist), "--json", *extra)
        try:
            report = json.loads(out)
        except json.JSONDecodeError as exc:  # pragma: no cover - 失败时给出可读信息
            self.fail(f"--json 的 stdout 不是纯 JSON：{exc}；stdout={out!r}；stderr={err!r}")
        return code, report, out, err

    def headers_of(self, report: dict) -> dict:
        return report["headers"]

    # ---- 统计数字 -------------------------------------------------------

    def test_json_report_matches_constructed_files(self) -> None:
        files = self.base_files()
        dist = self.write_dist(files)
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0, f"stderr={err!r}")
        self.assertEqual(err, "", "正常审计不应往 stderr 写东西")
        self.assertEqual(report["dist"], str(dist))

        self.assertEqual(report["total_files"], len(files))
        self.assertEqual(report["total_bytes"], sum(len(data) for data in files.values()))
        self.assertEqual(report["total_files"], 14)

        self.assertEqual(
            [item["type"] for item in report["types"]],
            ["html", "css", "js", "images", "fonts", "other"],
        )
        by_type = {item["type"]: item for item in report["types"]}
        for key in ("html", "css", "js", "images", "fonts", "other"):
            rels = [rel for rel in files if expected_category(rel) == key]
            expected_bytes = sum(len(files[rel]) for rel in rels)
            self.assertEqual(by_type[key]["files"], len(rels), f"{key} 文件数")
            self.assertEqual(by_type[key]["bytes"], expected_bytes, f"{key} 原始字节")
            if key in ("html", "css", "js"):
                expected_gzip = sum(gzip_len(files[rel]) for rel in rels)
                self.assertEqual(by_type[key]["gzip_bytes"], expected_gzip, f"{key} gzip 估算")
                self.assertLess(expected_gzip, expected_bytes, f"{key} 重复内容 gzip 后应更小")
            else:
                self.assertIsNone(by_type[key]["gzip_bytes"], f"{key} 不做 gzip 估算")

        # 具体到分类归属：图片 2（jpg+svg）、字体 1（woff2）、其它 3（feed.xml、_headers、.nojekyll）。
        self.assertEqual(by_type["html"]["files"], 2)
        self.assertEqual(by_type["css"]["files"], 1)
        # JS：指纹 main、library.js、vendor/lib.min.js、两份 search 指纹脚本。
        self.assertEqual(by_type["js"]["files"], 5)
        self.assertEqual(by_type["images"]["files"], 2)
        self.assertEqual(by_type["fonts"]["files"], 1)
        self.assertEqual(by_type["other"]["files"], 3)
        self.assertEqual(by_type["other"]["bytes"], len(files["feed.xml"]) + len(files["_headers"]))

        compressible_rels = [rel for rel in files if expected_category(rel) in ("html", "css", "js")]
        self.assertEqual(report["compressible"]["files"], len(compressible_rels))
        self.assertEqual(report["compressible"]["files"], 8)
        self.assertEqual(
            report["compressible"]["bytes"], sum(len(files[rel]) for rel in compressible_rels)
        )
        self.assertEqual(
            report["compressible"]["gzip_bytes"],
            sum(gzip_len(files[rel]) for rel in compressible_rels),
        )

        html_rels = [rel for rel in files if expected_category(rel) == "html"]
        html_bytes = sum(len(files[rel]) for rel in html_rels)
        self.assertEqual(report["html_average_bytes"], round(html_bytes / len(html_rels)))
        self.assertEqual(report["html_average_bytes"], round((len(INDEX) + len(POST)) / 2))

        expected_largest = sorted(files, key=lambda rel: (-len(files[rel]), rel))[:15]
        self.assertEqual([item["path"] for item in report["largest"]], expected_largest)
        self.assertEqual(
            [item["bytes"] for item in report["largest"]],
            [len(files[rel]) for rel in expected_largest],
        )
        for item in report["largest"]:
            self.assertEqual(item["type"], expected_category(item["path"]))
        # 最大的文件是重复内容最多的样式表，且路径统一使用正斜杠。
        self.assertEqual(report["largest"][0]["path"], f"static/style.{STYLE_HASH}.css")
        self.assertEqual(report["largest"][0]["type"], "css")
        self.assertGreater(len(STYLE.encode("utf-8")), 1000)

        pages = report["pages"]
        self.assertEqual(pages["checked"], 2)
        self.assertEqual(pages["max_css"], 1)
        self.assertEqual(pages["max_js"], 1)
        self.assertEqual(pages["threshold"], {"css": 4, "js": 6})
        self.assertEqual(pages["over_threshold"], [])
        self.assertEqual(
            {item["page"]: (item["css"], item["js"]) for item in pages["items"]},
            {"index.html": (1, 1), "posts/hello.html": (1, 1)},
        )

        self.assertEqual(report["warnings"], [], "完全健康的产物不应有提示")
        self.assertNotIn("Traceback", out + err)

    def test_human_output_contains_all_sections(self) -> None:
        files = self.base_files()
        dist = self.write_dist(files)
        code, out, err = self.run_audit(str(dist))
        self.assertEqual(code, 0, f"stderr={err!r}")
        self.assertEqual(err, "")
        self.assertIn("构建产物性能审计", out)
        self.assertIn(f"文件总数：{len(files)}", out)
        self.assertIn(f"总字节：{sum(len(data) for data in files.values()):,} B", out)
        self.assertIn("HTML 平均体积", out)
        self.assertIn("按类型", out)
        for label in ("HTML", "CSS", "JS", "图片", "字体", "其它"):
            self.assertIn(f"  {label}：文件 ", out)
        self.assertIn("gzip 估算", out)
        self.assertIn("HTML/CSS/JS 合计", out)
        self.assertIn("最大的 15 个文件", out)
        self.assertIn("static/images/pic.jpg", out)
        self.assertIn("缓存（_headers）", out)
        self.assertIn("指纹 CSS/JS 长缓存覆盖：4/4", out)
        self.assertIn("immutable 规则（4 条）", out)
        self.assertIn(f"{STYLE_URL}：public, max-age=31536000, immutable", out)
        self.assertIn("每页 CSS/JS 引用", out)
        self.assertIn("没有超过阈值的页面", out)
        self.assertIn("提示：无。", out)
        self.assertIn("审计完成", out)

    def test_largest_is_limited_to_fifteen(self) -> None:
        files = {f"blob-{index:02d}.bin": b"x" * (100 + index) for index in range(20)}
        dist = self.write_dist(files, name="dist-many")
        code, report, _, _ = self.run_json(dist)
        self.assertEqual(code, 0)
        self.assertEqual(report["total_files"], 20)
        self.assertEqual(report["total_bytes"], sum(len(data) for data in files.values()))
        expected = sorted(files, key=lambda rel: (-len(files[rel]), rel))[:15]
        self.assertEqual(len(report["largest"]), 15)
        self.assertEqual([item["path"] for item in report["largest"]], expected)
        self.assertEqual(report["largest"][0]["path"], "blob-19.bin")
        sizes = [item["bytes"] for item in report["largest"]]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertEqual(report["html_average_bytes"], 0, "没有 HTML 时平均体积为 0")
        self.assertEqual(report["pages"]["checked"], 0)
        self.assertEqual(report["compressible"]["gzip_bytes"], 0)

    # ---- _headers 与长缓存 ---------------------------------------------

    def test_immutable_rules_are_listed_and_cover_fingerprinted_assets(self) -> None:
        dist = self.write_dist(self.base_files())
        _, report, _, _ = self.run_json(dist)
        headers = self.headers_of(report)
        self.assertTrue(headers["found"])
        self.assertEqual(
            [rule["path"] for rule in headers["immutable_rules"]],
            [STYLE_URL, MAIN_URL, SEARCH_URL, EN_SEARCH_URL],
            "immutable 规则应按 _headers 中出现的顺序列出",
        )
        for rule in headers["immutable_rules"]:
            self.assertIn("immutable", rule["cache_control"])
        self.assertEqual([asset["path"] for asset in headers["fingerprinted_assets"]], FINGERPRINTED)
        for asset in headers["fingerprinted_assets"]:
            self.assertTrue(asset["covered"], f"{asset['path']} 应被长缓存覆盖")
            self.assertEqual(asset["cache_control"], "public, max-age=31536000, immutable")
        self.assertEqual(headers["uncovered"], [])
        # 非指纹文件（library.js、lib.min.js）不应被当成指纹资源。
        fingerprinted_paths = [asset["path"] for asset in headers["fingerprinted_assets"]]
        self.assertNotIn("/static/library.js", fingerprinted_paths)
        self.assertNotIn("/static/vendor/lib.min.js", fingerprinted_paths)
        self.assertNotIn("/static/style.css", fingerprinted_paths)

    def test_long_max_age_without_immutable_still_counts_as_covered(self) -> None:
        files = self.base_files()
        rules = ""
        for path in (STYLE_URL, MAIN_URL, SEARCH_URL, EN_SEARCH_URL):
            rules += f"{path}\n  Cache-Control: public, max-age=31536000\n\n"
        files["_headers"] = ("/*\n  X-Content-Type-Options: nosniff\n\n" + rules).encode("utf-8")
        dist = self.write_dist(files, name="dist-maxage")
        code, report, _, _ = self.run_json(dist)
        self.assertEqual(code, 0)
        headers = self.headers_of(report)
        self.assertEqual(headers["immutable_rules"], [], "没有 immutable 字样时不应列进 immutable 规则")
        self.assertEqual(headers["uncovered"], [], "max-age 满一年同样算长缓存")
        self.assertTrue(all(asset["covered"] for asset in headers["fingerprinted_assets"]))
        self.assertEqual(
            headers["fingerprinted_assets"][0]["cache_control"], "public, max-age=31536000"
        )
        self.assertTrue(any("没有任何 immutable 规则" in warning for warning in report["warnings"]))
        self.assertFalse(any("缺少长缓存" in warning for warning in report["warnings"]))

    def test_fingerprinted_asset_without_immutable_rule_is_warned_but_exit_zero(self) -> None:
        files = self.base_files()
        files["_headers"] = HEADERS.replace(MAIN_RULE.encode("utf-8"), b"")
        dist = self.write_dist(files, name="dist-uncovered")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0, "只报告：缺少长缓存不应让审计失败")
        self.assertEqual(err, "")
        headers = self.headers_of(report)
        self.assertEqual(headers["uncovered"], [MAIN_URL])
        self.assertEqual(
            [rule["path"] for rule in headers["immutable_rules"]],
            [STYLE_URL, SEARCH_URL, EN_SEARCH_URL],
        )
        by_path = {asset["path"]: asset for asset in headers["fingerprinted_assets"]}
        self.assertFalse(by_path[MAIN_URL]["covered"])
        self.assertEqual(by_path[MAIN_URL]["cache_control"], "public, max-age=3600")
        self.assertTrue(by_path[STYLE_URL]["covered"])
        self.assertTrue(
            any("缺少长缓存" in warning and MAIN_URL in warning for warning in report["warnings"]),
            f"提示应点名缺少长缓存的资源：{report['warnings']}",
        )
        self.assertNotIn("Traceback", out + err)

    def test_missing_headers_file_is_warned_but_exit_zero(self) -> None:
        files = self.base_files()
        del files["_headers"]
        dist = self.write_dist(files, name="dist-no-headers")
        code, report, _, _ = self.run_json(dist)
        self.assertEqual(code, 0)
        headers = self.headers_of(report)
        self.assertFalse(headers["found"])
        self.assertEqual(headers["immutable_rules"], [])
        self.assertEqual(headers["uncovered"], FINGERPRINTED)
        self.assertTrue(all(asset["covered"] is False for asset in headers["fingerprinted_assets"]))
        self.assertTrue(all(asset["cache_control"] is None for asset in headers["fingerprinted_assets"]))
        self.assertTrue(any("未找到 _headers" in warning for warning in report["warnings"]))
        self.assertEqual(
            sum(1 for warning in report["warnings"] if "缺少长缓存" in warning),
            len(FINGERPRINTED),
        )
        # 缺少 _headers 不影响体积统计。
        self.assertEqual(report["total_files"], len(files))
        self.assertEqual(report["total_bytes"], sum(len(data) for data in files.values()))

    # ---- 每页 CSS/JS 引用与阈值 -----------------------------------------

    def make_threshold_dist(self) -> Path:
        dist = Path(self.tmp) / "dist-threshold"
        dist.mkdir()
        heavy = (
            "<!DOCTYPE html><html><head>"
            + "".join(f'<link rel="stylesheet" href="a{index}.css">' for index in range(5))
            + '<link rel="preload" as="style" href="preload.css">'
            + '<link rel="icon" href="favicon.ico">'
            + "".join(f'<script src="s{index}.js"></script>' for index in range(7))
            + "<script>var inlineOne = 1;</script><script>var inlineTwo = 2;</script>"
            + "</head><body>heavy</body></html>"
        )
        light = (
            '<!DOCTYPE html><html><head><link rel="stylesheet" href="one.css">'
            '<script src="one.js"></script><script src="two.js"></script>'
            "<script>var inline = 1;</script></head><body>light</body></html>"
        )
        (dist / "heavy.html").write_text(heavy, encoding="utf-8")
        (dist / "light.html").write_text(light, encoding="utf-8")
        return dist

    def test_pages_over_threshold_are_reported_but_exit_zero(self) -> None:
        dist = self.make_threshold_dist()
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0, "超过阈值只是提示，不影响退出码")
        self.assertEqual(err, "")
        pages = report["pages"]
        self.assertEqual(pages["checked"], 2)
        self.assertEqual(pages["max_css"], 5)
        self.assertEqual(pages["max_js"], 7)
        self.assertEqual(pages["threshold"], {"css": 4, "js": 6})
        self.assertEqual(pages["over_threshold"], [{"page": "heavy.html", "css": 5, "js": 7}])
        by_page = {item["page"]: (item["css"], item["js"]) for item in pages["items"]}
        self.assertEqual(by_page, {"heavy.html": (5, 7), "light.html": (1, 2)})
        self.assertTrue(
            any("heavy.html" in warning and "超过阈值" in warning for warning in report["warnings"]),
            f"提示应点名超阈值页面：{report['warnings']}",
        )
        self.assertFalse(any("light.html" in warning for warning in report["warnings"]))
        self.assertNotIn("Traceback", out + err)

    def test_thresholds_can_be_overridden_and_are_strict(self) -> None:
        dist = self.make_threshold_dist()
        code, report, _, _ = self.run_json(dist, "--max-css", "5", "--max-js", "7")
        self.assertEqual(code, 0)
        pages = report["pages"]
        self.assertEqual(pages["threshold"], {"css": 5, "js": 7})
        self.assertEqual(pages["over_threshold"], [], "恰好等于阈值不算超过")
        self.assertFalse(any("超过阈值" in warning for warning in report["warnings"]))
        # 只收紧 CSS 阈值：heavy.html 的 5 个样式表会超，light.html 不会。
        code, report, _, _ = self.run_json(dist, "--max-css", "4", "--max-js", "100")
        self.assertEqual(code, 0)
        self.assertEqual(report["pages"]["over_threshold"], [{"page": "heavy.html", "css": 5, "js": 7}])

    def test_human_output_lists_over_threshold_pages(self) -> None:
        dist = self.make_threshold_dist()
        code, out, err = self.run_audit(str(dist))
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("超过阈值的页面", out)
        self.assertIn("heavy.html：CSS 5 个，JS 7 个", out)
        self.assertIn("提示（", out)
        self.assertIn("超过阈值", out)

    # ---- 边界情况 -------------------------------------------------------

    def test_missing_directory_returns_two(self) -> None:
        code, out, err = self.run_audit(str(Path(self.tmp) / "not-built"))
        self.assertEqual(code, 2, "目录不存在应返回 2（用法错误）")
        self.assertEqual(out, "")
        self.assertIn("找不到构建目录", err)
        self.assertNotIn("Traceback", err)

    def test_file_instead_of_directory_returns_two(self) -> None:
        target = Path(self.tmp) / "not-a-dir.txt"
        target.write_text("x", encoding="utf-8")
        code, _, err = self.run_audit(str(target))
        self.assertEqual(code, 2)
        self.assertIn("找不到构建目录", err)

    def test_empty_dist_returns_zero_report(self) -> None:
        dist = Path(self.tmp) / "dist-empty"
        dist.mkdir()
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0, "空目录只报告，不报错")
        self.assertEqual(err, "")
        self.assertEqual(report["total_files"], 0)
        self.assertEqual(report["total_bytes"], 0)
        self.assertEqual(report["html_average_bytes"], 0)
        self.assertEqual(report["largest"], [])
        by_type = {item["type"]: item for item in report["types"]}
        for key in ("html", "css", "js", "images", "fonts", "other"):
            self.assertEqual(by_type[key]["files"], 0, key)
            self.assertEqual(by_type[key]["bytes"], 0, key)
        for key in ("html", "css", "js"):
            self.assertEqual(by_type[key]["gzip_bytes"], 0, key)
        for key in ("images", "fonts", "other"):
            self.assertIsNone(by_type[key]["gzip_bytes"], key)
        self.assertEqual(report["compressible"], {"files": 0, "bytes": 0, "gzip_bytes": 0})
        self.assertFalse(report["headers"]["found"])
        self.assertEqual(report["headers"]["uncovered"], [])
        self.assertEqual(report["pages"]["checked"], 0)
        self.assertEqual(report["pages"]["over_threshold"], [])
        self.assertEqual(report["pages"]["max_css"], 0)
        self.assertEqual(report["pages"]["max_js"], 0)
        self.assertTrue(report["warnings"], "空目录应给出提示")
        self.assertNotIn("Traceback", out + err)

    def test_invalid_arguments_return_two(self) -> None:
        dist = self.write_dist(self.base_files())
        for args in (
            [str(dist), "--bogus"],
            [str(dist), "--max-css", "abc"],
            [str(dist), "--json", "extra"],
        ):
            with self.subTest(args=args):
                code, _, err = self.run_audit(*args)
                self.assertEqual(code, 2)
                self.assertIn("usage:", err)
                self.assertNotIn("Traceback", err)

    def test_gzip_estimate_is_deterministic(self) -> None:
        # 同一份内容连续审计两次，gzip 估算与整体报告应完全一致。
        dist = self.write_dist(self.base_files())
        _, first, _, _ = self.run_json(dist)
        _, second, _, _ = self.run_json(dist)
        self.assertEqual(first, second)
        self.assertEqual(
            audit_performance.gzip_size(STYLE.encode("utf-8")), gzip_len(STYLE.encode("utf-8"))
        )
        self.assertEqual(audit_performance.classify("a.b.CSS"), "css")
        self.assertEqual(audit_performance.classify("a.woff2"), "fonts")
        self.assertEqual(audit_performance.classify("a.avif"), "images")
        self.assertEqual(audit_performance.classify("_headers"), "other")
        self.assertEqual(audit_performance.classify(".nojekyll"), "other")


if __name__ == "__main__":
    unittest.main()
