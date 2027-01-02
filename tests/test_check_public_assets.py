"""tools.check_public_assets 的测试：在临时目录里构造最小 dist，逐条验证隐私/安全规则。

不联网、不写仓库；所有样例都在 ``tempfile`` 临时目录里生成。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import check_public_assets

from tests.support import TempDirMixin

# ---- 正常页面样例：包含 noopener、post-series、password 单词、geography 等 ----------
# 这些都不应被误报为凭据、位置数据或本机路径。

BASE_INDEX = (
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
    "<title>Edward's Notes</title>"
    '<link rel="stylesheet" href="static/library.0123456789abcdef.css">'
    '<script src="static/library.0123456789abcdef.js" defer></script>'
    "</head><body><main><h1>首页</h1>"
    '<nav><a href="https://example.com/Users/alice" rel="noopener noreferrer">友情链接</a></nav>'
    '<section class="post-series" data-series="市场观察示例">'
    "<p>欢迎来到 Edward's Notes；这里谈阅读、写作，也会提到 password 这个英文单词。</p>"
    '<div class="sk-skeleton-loading-placeholder-2026">加载中</div>'
    "<p>geography 与 geolocation 是普通词汇，不是坐标。</p>"
    "</section></main></body></html>\n"
)

BASE_POST = (
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
    "<title>Hello World · Edward's Notes</title>"
    '<link rel="stylesheet" href="../static/library.0123456789abcdef.css">'
    "</head><body><article class=\"post-body\"><h1>Hello World</h1>"
    '<div class="post-series">系列：市场观察示例</div>'
    '<p>正文示例：<a href="https://example.org/" rel="noopener">外部链接</a>，'
    "文中没有坐标，只有 geography 这样的普通词汇。</p>"
    "</article></body></html>\n"
)

# 带 GPS 的测试图片坐标（只用于生成 EXIF，不应出现在任何输出里）。
GPS_LATITUDE = (37.0, 46.0, 0.0)
GPS_LONGITUDE = (122.0, 25.0, 0.0)

# 测试用假令牌：在运行时拼接，源码里不出现形似真实凭据的连续字符串。
GHP_TOKEN = "ghp_" + "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
GITHUB_PAT = "github_pat_" + "11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz"
AWS_KEY = "AKIA" + "IOSFODNN7EXAMPLE"
SK_KEY = "sk-proj-" + "AbCdEf1234567890GhIjKlMnOpQr"
PEM_KEY = (
    "-----BEGIN " + "PRIVATE KEY-----\n"
    "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC\n"
    "-----END " + "PRIVATE KEY-----\n"
)


class CheckPublicAssetsTests(TempDirMixin, unittest.TestCase):
    # ---- 构造与运行辅助 -------------------------------------------------

    def base_files(self) -> dict[str, bytes | str]:
        """一份干净的小型公开站点产物；任何规则都不应命中。"""

        return {
            "index.html": BASE_INDEX,
            "posts/hello.html": BASE_POST,
            # 文件名是 history.html 而不是 history/ 目录：不应被当成私有历史目录。
            "posts/history.html": "<!DOCTYPE html><html><body><h1>历史文章</h1></body></html>\n",
            "static/library.0123456789abcdef.js": "window.library = { version: 1 };\n",
            "static/library.0123456789abcdef.css": ".library { color: #333; }\n",
            "static/images/cover.svg": "<svg xmlns='http://www.w3.org/2000/svg'><title>cover</title></svg>\n",
            "robots.txt": "User-agent: *\nAllow: /\nSitemap: https://example.com/sitemap.xml\n",
            "sitemap.xml": "<?xml version='1.0' encoding='UTF-8'?><urlset></urlset>\n",
            "feed.xml": "<?xml version='1.0'?><rss version='2.0'></rss>\n",
            "_headers": "/*\n  X-Content-Type-Options: nosniff\n  Permissions-Policy: geolocation=()\n",
            "_redirects": "/old /new 301\n",
            ".nojekyll": b"",
        }

    def write_dist(self, files: dict[str, bytes | str], name: str = "dist") -> Path:
        dist = Path(self.tmp) / name
        dist.mkdir(parents=True, exist_ok=True)
        for rel, data in files.items():
            target = dist.joinpath(*rel.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(data, str):
                data = data.encode("utf-8")
            target.write_bytes(data)
        return dist

    def write_posts(self, name: str, files: dict[str, str]) -> Path:
        posts = Path(self.tmp) / name
        for rel, text in files.items():
            target = posts.joinpath(*rel.split("/"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return posts

    def run_tool(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = check_public_assets.main([str(arg) for arg in args])
            except SystemExit as exc:  # argparse 的参数错误
                code = exc.code if isinstance(exc.code, int) else 1
        return int(code), out.getvalue(), err.getvalue()

    def run_json(self, dist: Path | str, *extra: str) -> tuple[int, dict, str, str]:
        code, out, err = self.run_tool(str(dist), "--json", *extra)
        try:
            report = json.loads(out)
        except json.JSONDecodeError as exc:  # pragma: no cover - 失败时给出可读信息
            self.fail(f"--json 的 stdout 不是纯 JSON：{exc}；stdout={out!r}；stderr={err!r}")
        return code, report, out, err

    def audit_single(
        self, rel: str, content: bytes | str, name: str, *extra: str
    ) -> tuple[int, dict, str, str]:
        files = self.base_files()
        files[rel] = content
        dist = self.write_dist(files, name=name)
        return self.run_json(dist, *extra)

    def findings_of(self, report: dict, code: str) -> list[dict]:
        return [item for item in report["findings"] if item["code"] == code]

    # ---- 干净产物：不误报、退出码 0、JSON 可解析 -------------------------

    def test_clean_dist_passes_with_no_findings(self) -> None:
        files = self.base_files()
        dist = self.write_dist(files)
        code, report, out, err = self.run_json(dist)

        self.assertEqual(code, 0, f"干净产物应通过；stderr={err!r}；findings={report['findings']}")
        self.assertEqual(err, "", "正常审计不应往 stderr 写东西")
        self.assertEqual(report["dist"], str(dist))
        self.assertTrue(report["ok"])
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["errors"], 0)
        self.assertEqual(report["warnings"], 0)
        self.assertEqual(report["by_code"], {})
        self.assertEqual(report["scanned_files"], len(files))
        self.assertEqual(report["html_files"], 3)
        self.assertEqual(report["drafts_checked"], 0)
        self.assertIn(report["exif_check"], ("enabled", "skipped-pillow-missing"))
        self.assertEqual(json.loads(out), report, "stdout 应只有一份可解析的 JSON")

    def test_human_output_summarises_counts(self) -> None:
        dist = self.write_dist(self.base_files())
        code, out, err = self.run_tool(str(dist))
        self.assertEqual(code, 0, f"stderr={err!r}")
        self.assertIn("错误 0 个，警告 0 个", out)
        self.assertIn(f"扫描文件 {len(self.base_files())} 个", out)
        self.assertIn("按 code 计数：无", out)
        self.assertIn("审计通过", out)
        self.assertNotIn("[error]", out)
        self.assertNotIn("[warn]", out)

    def test_no_false_positives_for_noopener_post_series_and_lookalikes(self) -> None:
        # 正常文案与类名：password 单词、sk- 开头的 CSS 类、URL 里的 /Users/、geography。
        files = self.base_files()
        files["static/style.css"] = (
            ".sk-skeleton-loading-placeholder-2026{color:red}\n"
            ".task-abcdefghijklmnopqrstuvwxyz-2026{color:blue}\n"
        )
        files["static/app.js"] = (
            'const password = "";\n'
            'const token = "ghp_short";\n'
            'const aws = "AKIA123";\n'
            'const note = "github_pat_short";\n'
            'const sk = "sk-test";\n'
        )
        dist = self.write_dist(files, name="dist-lookalikes")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0, f"不应误报；findings={report['findings']}")
        self.assertEqual(report["findings"], [])
        self.assertNotIn("credential", report["by_code"])

    def test_empty_dist_is_ok(self) -> None:
        dist = Path(self.tmp) / "dist-empty"
        dist.mkdir(parents=True, exist_ok=True)
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0)
        self.assertEqual(report["scanned_files"], 0)
        self.assertEqual(report["findings"], [])
        self.assertEqual(err, "")

    # ---- 私有文件/目录：每个用例触发 private-file 或 dotfile -------------

    def test_private_files_and_dotfiles_are_errors(self) -> None:
        cases = (
            # (dist 内相对路径, 文件内容, 期望 code, 期望报告路径)
            (".studio-state/state.json", "{}", "private-file", ".studio-state"),
            ("Manuscripts/private.md", "私稿正文", "private-file", "Manuscripts"),
            ("history/2026/notes.html", "<html></html>", "private-file", "history"),
            ("posts/queue.json", "{}", "private-file", "posts/queue.json"),
            ("posts/pending.json", "{}", "private-file", "posts/pending.json"),
            ("posts/withdrawn.json", "{}", "private-file", "posts/withdrawn.json"),
            ("downloads/book.enbx", b"ENBX", "private-file", "downloads/book.enbx"),
            ("backup/index.html.bak", "<html></html>", "private-file", "backup/index.html.bak"),
            (".env", "DEBUG=1\n", "private-file", ".env"),
            (".env.local", "DEBUG=1\n", "private-file", ".env.local"),
            ("github-recovery-codes.txt", "recovery", "private-file", "github-recovery-codes.txt"),
            ("config/secrets.json", "{}", "private-file", "config/secrets.json"),
            ("certs/site.pem", "-----BEGIN CERTIFICATE-----\n", "private-file", "certs/site.pem"),
            ("certs/site.key", "key material\n", "private-file", "certs/site.key"),
            ("static/.hidden.js", "console.log('hidden');\n", "dotfile", "static/.hidden.js"),
        )
        for index, (rel, content, expected_code, expected_path) in enumerate(cases):
            with self.subTest(rel=rel):
                files = self.base_files()
                files[rel] = content
                dist = self.write_dist(files, name=f"dist-private-{index}")
                code, report, out, err = self.run_json(dist)
                self.assertEqual(code, 1, f"{rel} 应导致退出码 1")
                self.assertFalse(report["ok"])
                matches = [
                    item
                    for item in report["findings"]
                    if item["code"] == expected_code and item["path"] == expected_path
                ]
                self.assertTrue(
                    matches,
                    f"{rel} 应触发 {expected_code} @ {expected_path}，"
                    f"实际：{[(item['code'], item['path']) for item in report['findings']]}",
                )
                self.assertTrue(all(item["level"] == "error" for item in matches))
                # 命中的目录被剪枝：不应再逐个报告目录里的文件。
                if rel != expected_path:
                    self.assertFalse(
                        any(item["path"] == rel for item in report["findings"]),
                        f"目录内文件 {rel} 不应重复报告",
                    )

    def test_history_html_file_is_not_private_but_history_dir_is(self) -> None:
        dist = self.write_dist(self.base_files(), name="dist-history-file")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0, "posts/history.html 是普通文章页，不应被当成 history/ 目录")
        self.assertEqual(report["findings"], [])

        files = self.base_files()
        files["history/archive.html"] = "<html></html>"
        dist = self.write_dist(files, name="dist-history-dir")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 1)
        paths = [item["path"] for item in self.findings_of(report, "private-file")]
        self.assertEqual(paths, ["history"])

    def test_nojekyll_is_the_only_allowed_dotfile(self) -> None:
        files = self.base_files()
        self.assertIn(".nojekyll", files)
        dist = self.write_dist(files, name="dist-nojekyll")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0)
        self.assertEqual(self.findings_of(report, "dotfile"), [])

        files["static/.DS_Store"] = b"\x00\x00\x00\x01Bud1"
        dist = self.write_dist(files, name="dist-ds-store")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 1)
        dotfiles = self.findings_of(report, "dotfile")
        self.assertEqual([item["path"] for item in dotfiles], ["static/.DS_Store"])

    # ---- 原始数据文件 ----------------------------------------------------

    def test_raw_data_files_are_errors(self) -> None:
        cases = (
            ("research/snapshots/prices.csv", b"date,close\n2027-01-01,1\n"),
            ("research/snapshots/notes.tsv", b"a\tb\n"),
            ("research/snapshots/model.xlsx", b"PK\x03\x04"),
            ("research/snapshots/quotes.parquet", b"PAR1"),
        )
        for index, (rel, content) in enumerate(cases):
            with self.subTest(rel=rel):
                files = self.base_files()
                files[rel] = content
                dist = self.write_dist(files, name=f"dist-raw-{index}")
                code, report, out, err = self.run_json(dist)
                self.assertEqual(code, 1, f"{rel} 应导致退出码 1")
                raw = self.findings_of(report, "raw-data")
                self.assertEqual([(item["path"], item["level"]) for item in raw], [(rel, "error")])
                self.assertEqual(report["errors"], 1, f"不应有其它错误：{report['findings']}")
                self.assertEqual(report["by_code"], {"raw-data": {"error": 1, "warn": 0}})

    # ---- 凭据模式：命中 error 且输出脱敏 ----------------------------------

    def test_credential_patterns_are_errors_and_redacted(self) -> None:
        cases = (
            # (相对路径, 内容, 期望标签, 原始敏感串, 期望脱敏样本或 None)
            (
                "static/config.js",
                'window.COMMENTS_ADMIN_TOKEN = "dummy-admin-value";\n',
                "COMMENTS_ADMIN_TOKEN 赋值",
                "dummy-admin-value",
                None,
            ),
            (
                "static/config.js",
                'window.COMMENTS_IP_SALT = "dummy-salt-value";\n',
                "COMMENTS_IP_SALT 赋值",
                "dummy-salt-value",
                None,
            ),
            (
                "posts/leak.html",
                f'<script>const token = "{GHP_TOKEN}";</script>\n',
                "ghp_",
                GHP_TOKEN,
                "ghp_***89",
            ),
            (
                "static/app.js",
                f'const token = "{GITHUB_PAT}";\n',
                "github_pat_",
                GITHUB_PAT,
                "gith***yz",
            ),
            (
                "posts/aws.html",
                f"<p>Access key: {AWS_KEY}</p>\n",
                "AKIA",
                AWS_KEY,
                "AKIA***LE",
            ),
            (
                "posts/private-key.txt",
                PEM_KEY,
                "PEM 私钥",
                "BEGIN PRIVATE KEY",
                "BEGI***EY",
            ),
            (
                "static/app.js",
                f'const key = "{SK_KEY}";\n',
                "sk- 密钥",
                SK_KEY,
                "sk-p***Qr",
            ),
            (
                "static/app.js",
                'const password = "hunter2pass";\n',
                "password= 明文口令",
                "hunter2pass",
                "hunt***ss",
            ),
        )
        for index, (rel, content, label, raw_secret, masked) in enumerate(cases):
            with self.subTest(label=label):
                code, report, out, err = self.audit_single(rel, content, f"dist-cred-{index}")
                self.assertEqual(code, 1, f"{label} 应导致退出码 1")
                self.assertEqual(report["errors"], 1, f"应只报一条凭据：{report['findings']}")
                credential = self.findings_of(report, "credential")
                self.assertEqual(len(credential), 1)
                finding = credential[0]
                self.assertEqual(finding["level"], "error")
                self.assertEqual(finding["path"], rel)
                self.assertIn(label, finding["message"])
                self.assertNotIn(raw_secret, out, f"报告不得打印完整敏感串：{raw_secret}")
                self.assertNotIn(raw_secret, json.dumps(report, ensure_ascii=False))
                if masked is None:
                    self.assertIn("具体值已省略", finding["message"])
                else:
                    self.assertIn(masked, finding["message"])
                    self.assertIn("已脱敏", finding["message"])

    def test_credential_human_output_is_redacted(self) -> None:
        files = self.base_files()
        files["posts/leak.html"] = f'<script>const token = "{GHP_TOKEN}";</script>\n'
        dist = self.write_dist(files, name="dist-cred-human")
        code, out, err = self.run_tool(str(dist))
        self.assertEqual(code, 1)
        self.assertNotIn(GHP_TOKEN, out)
        self.assertIn("ghp_***89", out)
        self.assertIn("错误 1 个，警告 0 个", out)
        self.assertIn("按 code 计数：credential（错误 1）", out)
        self.assertIn("[error] credential", out)
        self.assertIn("审计未通过", out)

    def test_multiple_credential_hits_aggregate_per_pattern(self) -> None:
        token_a = "ghp_" + "A" * 24 + "1234567890"
        token_b = "ghp_" + "B" * 24 + "abcdefghij"
        aws = "AKIA" + "ABCDEFGHIJKLMNOP"
        files = self.base_files()
        files["posts/leak.html"] = (
            f'<script>const a = "{token_a}"; const b = "{token_b}"; const c = "{aws}";</script>\n'
        )
        dist = self.write_dist(files, name="dist-cred-multi")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 1)
        credential = self.findings_of(report, "credential")
        self.assertEqual(len(credential), 2, "同一模式多次命中合并为一条；不同模式各一条")
        by_label = {item["message"]: item for item in credential}
        ghp = [item for item in credential if "ghp_" in item["message"]]
        self.assertEqual(len(ghp), 1)
        self.assertIn("命中 2 处", ghp[0]["message"])
        self.assertNotIn(token_a, out)
        self.assertNotIn(token_b, out)
        self.assertNotIn(aws, out)
        self.assertEqual(report["by_code"], {"credential": {"error": 2, "warn": 0}})
        self.assertTrue(by_label)

    # ---- HTML 位置隐私：结构化坐标 error；仅字样 warn -----------------------

    def test_gps_html_structured_patterns_are_errors(self) -> None:
        cases = (
            ("data-gps 属性", '<div data-gps="37.7749,-122.4194">位置</div>\n'),
            (
                "latitude/longitude 数值",
                '<script type="application/ld+json">{"geo": {"latitude": 37.7749, '
                '"longitude": -122.4194}}</script>\n',
            ),
            ("geo: 坐标链接", '<a href="geo:37.7749,-122.4194">地图</a>\n'),
            ("gps: 坐标值", '<script>window.place = {"gps": "37.7749,-122.4194"};</script>\n'),
            ("gps: 坐标值", "<p>GPS: 37.7749</p>\n"),
            (
                "latitude/longitude 数值",
                '<span data-latitude="37.7749" data-longitude="-122.4194">x</span>\n',
            ),
        )
        for index, (label, content) in enumerate(cases):
            with self.subTest(label=label):
                code, report, out, err = self.audit_single(
                    "posts/place.html", content, f"dist-gps-{index}"
                )
                self.assertEqual(code, 1, f"{label} 应导致退出码 1")
                gps = self.findings_of(report, "gps-html")
                self.assertEqual(len(gps), 1, f"应只有一条 gps-html 发现：{report['findings']}")
                self.assertEqual(gps[0]["level"], "error")
                self.assertEqual(gps[0]["path"], "posts/place.html")
                self.assertIn(label, gps[0]["message"])
                self.assertEqual(report["errors"], 1)
                # 报告不得打印坐标。
                self.assertNotIn("37.7749", out)
                self.assertNotIn("122.4194", out)
                self.assertNotIn("-122.4194", out)

    def test_gps_html_words_only_are_warnings(self) -> None:
        cases = (
            (
                "latitude/longitude 字样",
                "<p>文章讨论 latitude 与 longitude 的用法，但没有给出坐标数据。</p>\n",
            ),
            (
                "geo: 字段/链接",
                '<script type="application/ld+json">{"geo": {"@type": "GeoCoordinates"}}</script>\n',
            ),
            ("gps: 字段", "<p>GPS: 这是一篇关于定位技术史的科普。</p>\n"),
            # 年份不是坐标：``GPS: 2027 年`` 只能 warn，不能当坐标 error。
            ("gps: 字段", "<p>GPS: 2027 年将发射新一代导航卫星。</p>\n"),
        )
        for index, (label, content) in enumerate(cases):
            with self.subTest(label=label):
                code, report, out, err = self.audit_single(
                    "posts/geo.html", content, f"dist-geo-warn-{index}"
                )
                self.assertEqual(code, 0, f"仅有字样不应阻断；findings={report['findings']}")
                self.assertEqual(report["errors"], 0)
                gps = self.findings_of(report, "gps-html")
                self.assertEqual(len(gps), 1, f"应只有一条 gps-html 警告：{report['findings']}")
                self.assertEqual(gps[0]["level"], "warn")
                self.assertIn(label, gps[0]["message"])
                self.assertEqual(report["by_code"], {"gps-html": {"error": 0, "warn": 1}})

    def test_gps_lookalike_words_in_normal_page_are_not_flagged(self) -> None:
        # 干净样例里的 geography / geolocation / _headers 的 geolocation=() 都不应命中。
        dist = self.write_dist(self.base_files(), name="dist-geo-clean")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0)
        self.assertEqual(self.findings_of(report, "gps-html"), [])

    # ---- 图片 EXIF GPS：只 warn，不打印坐标 ---------------------------------

    def _write_image(self, path: Path, *, gps: bool, fmt: str = "JPEG") -> None:
        from PIL import Image as PILImage

        path.parent.mkdir(parents=True, exist_ok=True)
        image = PILImage.new("RGB", (16, 16), "white")
        if gps:
            exif = image.getexif()
            exif[0x8825] = {
                1: "N",
                2: GPS_LATITUDE,
                3: "W",
                4: GPS_LONGITUDE,
            }
            image.save(path, fmt, exif=exif)
        else:
            image.save(path, fmt)

    @unittest.skipIf(check_public_assets.Image is None, "Pillow 不可用：跳过 EXIF GPS 测试")
    def test_gps_exif_in_static_images_is_warn_only(self) -> None:
        dist = self.write_dist(self.base_files(), name="dist-exif")
        self._write_image(dist / "static" / "images" / "photo.jpg", gps=True)
        self._write_image(dist / "static" / "images" / "nested" / "photo.png", gps=True, fmt="PNG")
        self._write_image(dist / "static" / "images" / "plain.jpg", gps=False)

        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0, "旧图 GPS 只 warn，不应阻断")
        self.assertEqual(report["errors"], 0)
        self.assertEqual(report["warnings"], 2)
        self.assertEqual(report["images_checked"], 3)
        self.assertEqual(report["images_unreadable"], 0)
        self.assertEqual(report["exif_check"], "enabled")
        gps = self.findings_of(report, "gps-exif")
        self.assertEqual(
            sorted(item["path"] for item in gps),
            ["static/images/nested/photo.png", "static/images/photo.jpg"],
        )
        self.assertTrue(all(item["level"] == "warn" for item in gps))
        self.assertTrue(all("坐标已省略" in item["message"] for item in gps))
        for coordinate in ("37.0", "46.0", "122.0", "25.0", "37.7749"):
            self.assertNotIn(coordinate, out, "报告不得打印 GPS 坐标")

        # 人类可读输出同样只提示、不阻断。
        code, human_out, err = self.run_tool(str(dist))
        self.assertEqual(code, 0)
        self.assertIn("警告 2 个", human_out)
        self.assertIn("gps-exif", human_out)
        self.assertIn("审计通过", human_out)
        self.assertNotIn("37.0", human_out)
        self.assertNotIn("122.0", human_out)

    @unittest.skipIf(check_public_assets.Image is None, "Pillow 不可用：跳过 EXIF GPS 测试")
    def test_unreadable_image_is_skipped_not_error(self) -> None:
        files = self.base_files()
        files["static/images/broken.jpg"] = b"\xff\xd8\xff\xe0" + b"\x00" * 32
        dist = self.write_dist(files, name="dist-broken-image")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0)
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["images_checked"], 1)
        self.assertEqual(report["images_unreadable"], 1)

    def test_pillow_missing_skips_exif_check(self) -> None:
        files = self.base_files()
        files["static/images/photo.jpg"] = b"not really a jpeg"
        dist = self.write_dist(files, name="dist-no-pillow")
        with mock.patch.object(check_public_assets, "Image", None):
            code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0)
        self.assertEqual(report["exif_check"], "skipped-pillow-missing")
        self.assertEqual(report["images_checked"], 0)
        self.assertEqual(report["findings"], [])

    # ---- 本机绝对路径：warn，且不打印路径 -----------------------------------

    def test_private_paths_warn_without_printing_them(self) -> None:
        files = self.base_files()
        files["posts/log.html"] = (
            "<p>构建日志：C:\\Users\\alice\\OneDrive\\文档\\Blog\\secret.md</p>"
            "<p>另一台机器：/Users/alice/Desktop/notes.md</p>"
            "<p>缓存：%LOCALAPPDATA%\\Temp\\build.log</p>"
            "<p>配置：%USERPROFILE%\\Documents\\blog</p>"
        )
        dist = self.write_dist(files, name="dist-paths")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0, "本机路径只 warn，不阻断")
        self.assertEqual(report["errors"], 0)
        self.assertEqual(report["warnings"], 5, "Windows/macOS/LOCALAPPDATA/USERPROFILE/OneDrive 各一条")
        self.assertEqual(report["by_code"], {"private-path": {"error": 0, "warn": 5}})
        paths = self.findings_of(report, "private-path")
        self.assertTrue(all(item["level"] == "warn" for item in paths))
        self.assertEqual({item["path"] for item in paths}, {"posts/log.html"})
        for raw in ("alice", "secret.md", "Desktop", "notes.md", "build.log", "Documents"):
            self.assertNotIn(raw, out, f"报告不应打印本机路径片段：{raw}")

    # ---- 草稿标题泄漏：需 --drafts，标题脱敏 --------------------------------

    DRAFT_ONE = (
        "---\n"
        'title: "机密草稿：未发布的研究计划"\n'
        "date: 2027-01-02\n"
        "draft: true\n"
        "---\n\n正文\n"
    )
    DRAFT_TWO = "---\ntitle: 'A & B 的草稿计划'\ndraft: true\n---\n\n正文\n"
    PUBLIC_ONE = '---\ntitle: "已发布的公开文章"\ndraft: false\n---\n\n正文\n'

    def draft_posts(self) -> Path:
        return self.write_posts(
            "posts-drafts",
            {"draft-one.md": self.DRAFT_ONE, "draft-two.md": self.DRAFT_TWO, "public.md": self.PUBLIC_ONE},
        )

    def leak_dist(self) -> Path:
        files = self.base_files()
        files["posts/leak.html"] = (
            "<h1>机密草稿：未发布的研究计划</h1>\n"
            "<p>A &amp; B 的草稿计划</p>\n"
            "<p>已发布的公开文章</p>\n"
        )
        return self.write_dist(files, name="dist-drafts")

    def test_draft_titles_leaking_into_html_are_errors(self) -> None:
        dist = self.leak_dist()
        posts = self.draft_posts()
        code, report, out, err = self.run_json(dist, "--drafts", "--posts-dir", str(posts))
        self.assertEqual(code, 1)
        self.assertEqual(report["drafts_checked"], 2, "只统计 draft: true 且标题足够长的草稿")
        findings = self.findings_of(report, "draft-title")
        self.assertEqual(len(findings), 1, f"同一页面命中的多篇草稿合并为一条：{report['findings']}")
        finding = findings[0]
        self.assertEqual(finding["level"], "error")
        self.assertEqual(finding["path"], "posts/leak.html")
        self.assertIn("共命中 2 篇草稿", finding["message"])
        self.assertIn("机密…", finding["message"], "标题应脱敏，只保留开头")
        self.assertNotIn("机密草稿：未发布的研究计划", out)
        self.assertNotIn("A & B 的草稿计划", out)
        self.assertNotIn("已发布的公开文章", out)
        self.assertEqual(report["errors"], 1)

    def test_draft_human_output_is_redacted(self) -> None:
        dist = self.leak_dist()
        posts = self.draft_posts()
        code, out, err = self.run_tool(str(dist), "--drafts", "--posts-dir", str(posts))
        self.assertEqual(code, 1)
        self.assertNotIn("机密草稿：未发布的研究计划", out)
        self.assertIn("机密…", out)
        self.assertIn("[error] draft-title", out)
        self.assertIn("审计未通过", out)

    def test_draft_check_is_opt_in(self) -> None:
        dist = self.leak_dist()
        posts = self.draft_posts()
        code, report, out, err = self.run_json(dist)  # 不传 --drafts
        self.assertEqual(code, 0, "未启用 --drafts 时不做草稿标题比对")
        self.assertEqual(report["drafts_checked"], 0)
        self.assertEqual(self.findings_of(report, "draft-title"), [])

    def test_draft_check_skips_when_no_drafts_or_posts_dir_missing(self) -> None:
        files = self.base_files()
        files["posts/leak.html"] = "<p>公开内容，没有草稿标题。</p>\n"
        dist = self.write_dist(files, name="dist-no-drafts")
        posts = self.write_posts(
            "posts-public-only",
            {
                "public.md": self.PUBLIC_ONE,
                # 标题太短（不足 4 字）的草稿不参与比对，避免与正常文案撞车。
                "short.md": '---\ntitle: "短"\ndraft: true\n---\n',
            },
        )
        code, report, out, err = self.run_json(dist, "--drafts", "--posts-dir", str(posts))
        self.assertEqual(code, 0)
        self.assertEqual(report["drafts_checked"], 0)
        self.assertEqual(report["findings"], [])

        code, report, out, err = self.run_json(
            dist, "--drafts", "--posts-dir", str(Path(self.tmp) / "no-such-posts")
        )
        self.assertEqual(code, 0, "posts 目录不存在时应跳过草稿检查")
        self.assertEqual(report["drafts_checked"], 0)
        self.assertEqual(report["findings"], [])

    # ---- 退出码与参数 -----------------------------------------------------

    def test_missing_dist_exits_2(self) -> None:
        missing = Path(self.tmp) / "no-such-dist"
        code, out, err = self.run_tool(str(missing))
        self.assertEqual(code, 2)
        self.assertIn("找不到构建目录", err)
        self.assertEqual(out, "")

        code, out, err = self.run_tool(str(missing), "--json")
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertIn("找不到构建目录", payload["error"])
        self.assertEqual(payload["dist"], str(missing))

    def test_unknown_argument_exits_2(self) -> None:
        dist = self.write_dist(self.base_files(), name="dist-args")
        code, out, err = self.run_tool(str(dist), "--no-such-option")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")

    def test_warning_only_exits_zero_and_error_exits_one(self) -> None:
        files = self.base_files()
        files["posts/warn.html"] = "<p>文中出现 latitude 字样，但没有坐标。</p>\n"
        dist = self.write_dist(files, name="dist-warn-exit")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 0)
        self.assertEqual(report["errors"], 0)
        self.assertGreaterEqual(report["warnings"], 1)

        files["posts/bad.html"] = '<div data-gps="1.0,2.0"></div>\n'
        dist = self.write_dist(files, name="dist-error-exit")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 1)
        self.assertEqual(report["errors"], 1)

    def test_default_dist_argument_is_used_when_omitted(self) -> None:
        self.write_dist(self.base_files(), name="dist")
        with contextlib.chdir(self.tmp):
            code, out, err = self.run_tool("--json")
        self.assertEqual(code, 0, f"stderr={err!r}")
        report = json.loads(out)
        self.assertEqual(report["dist"], "dist")
        self.assertEqual(report["scanned_files"], len(self.base_files()))

    # ---- JSON 结构与按 code 计数 -------------------------------------------

    def test_json_report_shape_and_by_code_counts(self) -> None:
        files = self.base_files()
        files["posts/leak.html"] = (
            "<p>C:\\Users\\alice\\secret.md</p>"
            f'<script>const token = "{GHP_TOKEN}";</script>'
        )
        dist = self.write_dist(files, name="dist-mixed")
        code, report, out, err = self.run_json(dist)
        self.assertEqual(code, 1)
        self.assertFalse(report["ok"])
        self.assertEqual(report["errors"], 1)
        self.assertEqual(report["warnings"], 1)
        self.assertEqual(report["scanned_files"], len(files))
        self.assertEqual(
            report["by_code"],
            {
                "credential": {"error": 1, "warn": 0},
                "private-path": {"error": 0, "warn": 1},
            },
        )
        required = {
            "dist",
            "ok",
            "scanned_files",
            "text_files",
            "html_files",
            "images_checked",
            "images_unreadable",
            "exif_check",
            "drafts_checked",
            "errors",
            "warnings",
            "by_code",
            "findings",
        }
        self.assertTrue(required.issubset(report), f"缺少字段：{required - set(report)}")
        self.assertEqual(len(report["findings"]), 2)
        for finding in report["findings"]:
            self.assertEqual(set(finding), {"level", "code", "path", "message"})
            self.assertIn(finding["level"], ("error", "warn"))
            self.assertFalse(finding["path"].startswith("/"), "path 应是 dist 内相对路径")
            self.assertTrue(finding["message"])
        # 错误排在警告前面，便于先看阻断项。
        self.assertEqual([item["level"] for item in report["findings"]], ["error", "warn"])
        self.assertNotIn(GHP_TOKEN, out)
        self.assertNotIn("alice", out)
        self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
