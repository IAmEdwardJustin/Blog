"""tools.check_live 的测试：用本机临时 HTTP 服务模拟官网，全程不联网。

所有请求都落在 ``127.0.0.1`` 的临时端口上；每个用例独立起停服务，不写仓库。
"""

from __future__ import annotations

import contextlib
import io
import json
import socket
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import check_live

# 40 位十六进制：模拟一次 git 提交哈希。
SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER_SHA = "fedcba9876543210fedcba9876543210fedcba98"

# 路由特殊值：收到请求后直接断开连接，用来模拟网络错误。
ABORT = object()


def page_html(title: str = "Edward&#x27;s Notes", deploy: str | None = SHA, body: str = "", lang: str = "zh-CN") -> str:
    """构造一个带根元素 data-deploy 的普通页面。"""

    attr = f' data-deploy="{deploy}"' if deploy is not None else ""
    return (
        f'<!DOCTYPE html><html lang="{lang}"{attr}><head><meta charset="utf-8">'
        f"<title>{title}</title></head><body>{body}</body></html>"
    )


def not_found_html(lang: str = "zh") -> str:
    """站点 404 页：中文/英文标题 + page-error 标记（与 build.py 的产物一致）。"""

    if lang == "en":
        return page_html(
            title="Page not found · Edward&#x27;s Notes",
            body='<main class="page-error"><h1>Page not found</h1></main>',
            lang="en",
        )
    return page_html(
        title="未找到页面 · Edward&#x27;s Notes",
        body='<main class="page-error"><h1>未找到页面</h1></main>',
    )


# 首页引用：相对 static、根相对 /static/、srcset 两种写法；另加外站链接与订阅链接。
HOME_BODY = (
    '<link rel="stylesheet" href="static/style.0123456789abcdef.css">'
    '<link rel="icon" href="/static/images/favicon.svg">'
    '<script src="static/main.fedcba9876543210.js" defer></script>'
    '<img src="static/images/photo.jpg" '
    'srcset="static/images/photo-w480.webp 480w, /static/images/photo-w960.webp 960w" alt="">'
    '<a href="feed.xml">RSS</a>'
    '<a href="https://cdn.example.com/static/elsewhere.js">外站脚本（不应请求）</a>'
)

HOME_STATIC_PATHS = (
    "/static/style.0123456789abcdef.css",
    "/static/images/favicon.svg",
    "/static/main.fedcba9876543210.js",
    "/static/images/photo.jpg",
    "/static/images/photo-w480.webp",
    "/static/images/photo-w960.webp",
)

FEED_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<rss version="2.0"><channel><title>Edward&#x27;s Notes</title></channel></rss>\n'
)


class QuietHTTPServer(ThreadingHTTPServer):
    """测试用服务器：不打印访问日志，也不因客户端提前断开而打印堆栈。"""

    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:  # noqa: D401 - 标准库钩子
        pass


class FakeSite:
    """跑在 127.0.0.1:0 的临时站点；路由表可按用例改写。"""

    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, object, str] | object] = {}
        self.delays: dict[str, float] = {}
        self.requests: list[tuple[str, str]] = []
        self.user_agents: list[str] = []
        self.not_found: object = (404, not_found_html(), "text/html; charset=utf-8")
        self._lock = threading.Lock()
        site = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                with site._lock:
                    site.requests.append(("GET", self.path))
                    site.user_agents.append(self.headers.get("User-Agent", ""))
                delay = site.delays.get(self.path, 0.0)
                if delay:
                    time.sleep(delay)
                route = site.routes.get(self.path, site.not_found)
                if route is ABORT:
                    # 不回任何字节直接断开：客户端会得到网络错误，而不是 HTTP 状态码。
                    self.close_connection = True
                    try:
                        self.connection.close()
                    except OSError:
                        pass
                    return
                status, body, content_type = route  # type: ignore[misc]
                payload = body.encode("utf-8") if isinstance(body, str) else body
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except OSError:
                    # 客户端已超时断开时写回会失败，测试里静默忽略。
                    pass

            def log_message(self, format: str, *args) -> None:  # noqa: A002 - 标准库签名
                pass

        self.server = QuietHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class CheckLiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.site = FakeSite()
        self.addCleanup(self.site.close)
        self.install_site()

    # ---- 测试站点搭建 ---------------------------------------------------

    def install_site(self, sha: str = SHA, sitemap_paths: list[str] | None = None) -> None:
        """装一套“正常官网”：版本文件、6 个页面、资源、404 页、sitemap。"""

        static = {
            "/static/style.0123456789abcdef.css": ("body{color:#222}\n", "text/css; charset=utf-8"),
            "/static/main.fedcba9876543210.js": ("console.log('ok');\n", "text/javascript; charset=utf-8"),
            "/static/images/favicon.svg": ("<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml"),
            "/static/images/photo.jpg": (b"\xff\xd8\xff\xe0\x00\x10JFIF\xff\xd9", "image/jpeg"),
            "/static/images/photo-w480.webp": (b"RIFF\x00\x00\x00\x00WEBP", "image/webp"),
            "/static/images/photo-w960.webp": (b"RIFF\x00\x00\x00\x00WEBP", "image/webp"),
        }
        self.site.routes.update({path: (200, body, ctype) for path, (body, ctype) in static.items()})
        html = "text/html; charset=utf-8"
        self.site.routes.update(
            {
                "/studio-version.txt": (200, sha, "text/plain; charset=utf-8"),
                "/": (200, page_html(body=HOME_BODY), html),
                "/en/": (200, page_html(title="Edward&#x27;s Notes", body="<p>English home</p>", lang="en"), html),
                "/sections": (200, page_html(title="栏目 · Edward&#x27;s Notes", body="<p>sections</p>"), html),
                "/en/sections": (
                    200,
                    page_html(title="Collections · Edward&#x27;s Notes", body="<p>sections</p>", lang="en"),
                    html,
                ),
                "/posts/hello-world": (
                    200,
                    page_html(title="Hello World · Edward&#x27;s Notes", body="<p>post</p>"),
                    html,
                ),
                "/en/posts/hello-world": (
                    200,
                    page_html(title="Hello World · Edward&#x27;s Notes", body="<p>post</p>", lang="en"),
                    html,
                ),
                "/feed.xml": (200, FEED_XML, "application/rss+xml; charset=utf-8"),
                "/en/feed.xml": (200, FEED_XML, "application/rss+xml; charset=utf-8"),
                "/robots.txt": (
                    200,
                    f"User-agent: *\nAllow: /\nSitemap: {self.site.base}/sitemap.xml\n",
                    "text/plain; charset=utf-8",
                ),
                "/api/comments?slug=hello-world": (200, "[]", "application/json; charset=utf-8"),
            }
        )
        if sitemap_paths is None:
            sitemap_paths = [
                "/",
                "/en/",
                "/sections",
                "/en/sections",
                "/posts/hello-world",
                "/en/posts/hello-world",
            ]
        self.set_sitemap(sitemap_paths)

    def set_sitemap(self, paths: list[str]) -> None:
        locations = "".join(
            f"  <url><loc>{self.site.base}{path}</loc></url>\n" for path in paths
        )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{locations}</urlset>\n"
        )
        self.site.routes["/sitemap.xml"] = (200, xml, "application/xml; charset=utf-8")

    # ---- 运行与断言辅助 -------------------------------------------------

    def run_live(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = check_live.main([str(arg) for arg in args])
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        return int(code), out.getvalue(), err.getvalue()

    def run_json(self, *extra: str) -> tuple[int, dict, str, str]:
        code, out, err = self.run_live(
            "--base", self.site.base, "--sha", SHA, "--json", *extra
        )
        try:
            report = json.loads(out)
        except json.JSONDecodeError as exc:  # pragma: no cover - 失败时给出可读信息
            self.fail(f"--json 的 stdout 不是纯 JSON：{exc}；stdout={out!r}；stderr={err!r}")
        return code, report, out, err

    def item(self, report: dict, name: str) -> dict:
        matches = [entry for entry in report["results"] if entry["name"] == name]
        self.assertEqual(len(matches), 1, f"应恰好有一条 {name!r}，实际 {len(matches)} 条")
        return matches[0]

    def requested_paths(self) -> list[str]:
        return [path for _, path in self.site.requests]

    # ---- 全部通过 -------------------------------------------------------

    def test_all_checks_pass_and_json_is_machine_readable(self) -> None:
        code, report, out, err = self.run_json()
        self.assertEqual(code, 0, f"全部通过应返回 0；stderr={err!r}")
        self.assertEqual(err, "", "正常巡检不应往 stderr 写东西")
        self.assertTrue(report["ok"])
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["failed_checks"], [])
        self.assertEqual(report["checked"], report["passed"])
        self.assertEqual(report["base"], self.site.base)
        self.assertEqual(report["sha"], SHA)

        expected_names = [
            "version /studio-version.txt",
            "page /",
            "page /en/",
            "page /sections",
            "page /en/sections",
            "page /posts/hello-world",
            "page /en/posts/hello-world",
            "key /feed.xml",
            "key /en/feed.xml",
            "key /robots.txt",
            "key /sitemap.xml",
            "key /api/comments?slug=hello-world",
            "missing /__live_probe_missing__",
        ]
        for name in expected_names:
            self.item(report, name)
        for path in HOME_STATIC_PATHS:
            self.item(report, f"static {path}")
        self.item(report, "sitemap /sitemap.xml")
        for path in ("/", "/en/", "/sections", "/en/sections", "/posts/hello-world", "/en/posts/hello-world"):
            self.item(report, f"sitemap {path}")

        for entry in report["results"]:
            self.assertIsInstance(entry["name"], str)
            self.assertIsInstance(entry["ok"], bool)
            self.assertIsInstance(entry["detail"], str)
            self.assertTrue(entry["detail"], f"{entry['name']} 的 detail 不应为空")
            self.assertTrue(entry["ok"], f"{entry['name']} 应通过：{entry['detail']}")
        self.assertNotIn("static assets cap", [entry["name"] for entry in report["results"]])

        # 只发 GET、带 User-Agent、每个路径只请求一次（缓存生效）。
        self.assertTrue(self.site.requests)
        self.assertEqual({method for method, _ in self.site.requests}, {"GET"})
        self.assertTrue(all("EdwardNotesLiveCheck" in ua for ua in self.site.user_agents))
        requested = self.requested_paths()
        self.assertEqual(len(requested), len(set(requested)), f"同一路径不应重复请求：{requested}")
        self.assertNotIn("/static/elsewhere.js", requested, "外站静态资源不应被请求")
        self.assertIn("/api/comments?slug=hello-world", requested)
        self.assertIn("/__live_probe_missing__", requested)
        self.assertIn("/studio-version.txt", requested)

    def test_human_output_lists_each_check_and_summary(self) -> None:
        code, out, err = self.run_live("--base", self.site.base, "--sha", SHA)
        self.assertEqual(code, 0, f"stderr={err!r}")
        self.assertEqual(err, "")
        self.assertIn("发布后只读巡检", out)
        self.assertIn("[通过] version /studio-version.txt", out)
        self.assertIn("[通过] missing /__live_probe_missing__", out)
        self.assertIn("共 ", out)
        self.assertIn("失败 0", out)
        self.assertIn("巡检通过", out)
        self.assertNotIn("[失败]", out)

    # ---- 版本文件 -------------------------------------------------------

    def test_version_mismatch_fails(self) -> None:
        self.site.routes["/studio-version.txt"] = (200, OTHER_SHA, "text/plain; charset=utf-8")
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        self.assertFalse(report["ok"])
        entry = self.item(report, "version /studio-version.txt")
        self.assertFalse(entry["ok"])
        self.assertIn("版本不一致", entry["detail"])
        self.assertIn(SHA, entry["detail"])
        self.assertIn(OTHER_SHA, entry["detail"])
        self.assertEqual(report["failed_checks"], ["version /studio-version.txt"])
        self.assertEqual(report["failed"], 1)

    def test_version_file_missing_fails(self) -> None:
        del self.site.routes["/studio-version.txt"]
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "version /studio-version.txt")
        self.assertFalse(entry["ok"])
        self.assertIn("HTTP 404", entry["detail"])
        self.assertEqual(report["failed_checks"], ["version /studio-version.txt"])

    def test_version_file_with_trailing_newline_is_accepted(self) -> None:
        self.site.routes["/studio-version.txt"] = (200, SHA + "\n", "text/plain; charset=utf-8")
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 0, f"失败项：{report['failed_checks']}")

    # ---- 页面：data-deploy 与 404 伪装 ----------------------------------

    def test_page_without_data_deploy_fails(self) -> None:
        self.site.routes["/sections"] = (
            200,
            page_html(title="栏目 · Edward&#x27;s Notes", deploy=None, body="<p>sections</p>"),
            "text/html; charset=utf-8",
        )
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "page /sections")
        self.assertFalse(entry["ok"])
        self.assertIn("缺少 data-deploy", entry["detail"])
        self.assertIn("page /sections", report["failed_checks"])

    def test_page_with_stale_data_deploy_fails(self) -> None:
        self.site.routes["/en/sections"] = (
            200,
            page_html(title="Collections", deploy=OTHER_SHA, body="<p>sections</p>", lang="en"),
            "text/html; charset=utf-8",
        )
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "page /en/sections")
        self.assertFalse(entry["ok"])
        self.assertIn("data-deploy 不一致", entry["detail"])
        self.assertIn(OTHER_SHA, entry["detail"])

    def test_chinese_404_page_disguised_as_200_fails(self) -> None:
        # 假 404 页同样带 data-deploy，确保是「错误页」检测本身在起作用。
        self.site.routes["/posts/hello-world"] = (
            200,
            not_found_html("zh"),
            "text/html; charset=utf-8",
        )
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "page /posts/hello-world")
        self.assertFalse(entry["ok"])
        self.assertIn("404 错误页", entry["detail"])
        self.assertIn("page /posts/hello-world", report["failed_checks"])
        # sitemap 也指向同一路径，复用的响应同样应被判为错误页。
        sitemap_entry = self.item(report, "sitemap /posts/hello-world")
        self.assertFalse(sitemap_entry["ok"])
        self.assertIn("404 错误页", sitemap_entry["detail"])

    def test_english_404_page_disguised_as_200_fails(self) -> None:
        self.site.routes["/en/posts/hello-world"] = (
            200,
            not_found_html("en"),
            "text/html; charset=utf-8",
        )
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "page /en/posts/hello-world")
        self.assertFalse(entry["ok"])
        self.assertIn("404 错误页", entry["detail"])

    def test_page_returning_500_fails(self) -> None:
        self.site.routes["/en/"] = (500, "boom", "text/plain; charset=utf-8")
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "page /en/")
        self.assertFalse(entry["ok"])
        self.assertIn("HTTP 500", entry["detail"])

    # ---- 关键资源 -------------------------------------------------------

    def test_key_resource_failures_fail(self) -> None:
        del self.site.routes["/en/feed.xml"]
        self.site.routes["/api/comments?slug=hello-world"] = (500, "oops", "text/plain; charset=utf-8")
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        feed = self.item(report, "key /en/feed.xml")
        self.assertFalse(feed["ok"])
        self.assertIn("HTTP 404", feed["detail"])
        comments = self.item(report, "key /api/comments?slug=hello-world")
        self.assertFalse(comments["ok"])
        self.assertIn("HTTP 500", comments["detail"])
        self.assertEqual(
            set(report["failed_checks"]),
            {"key /en/feed.xml", "key /api/comments?slug=hello-world"},
        )

    # ---- 不存在的路径 ---------------------------------------------------

    def test_missing_path_returning_200_fails(self) -> None:
        self.site.routes["/__live_probe_missing__"] = (
            200,
            page_html(title="首页", body="<p>兜底页</p>"),
            "text/html; charset=utf-8",
        )
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "missing /__live_probe_missing__")
        self.assertFalse(entry["ok"])
        self.assertIn("HTTP 200", entry["detail"])
        self.assertIn("期望 404", entry["detail"])
        self.assertEqual(report["failed_checks"], ["missing /__live_probe_missing__"])

    def test_missing_path_404_without_site_error_page_fails(self) -> None:
        self.site.routes["/__live_probe_missing__"] = (
            404,
            "<!DOCTYPE html><html><head><title>Not Found</title></head><body><h1>Not Found</h1></body></html>",
            "text/html; charset=utf-8",
        )
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "missing /__live_probe_missing__")
        self.assertFalse(entry["ok"])
        self.assertIn("不是站点错误页", entry["detail"])

    def test_custom_missing_path_is_used(self) -> None:
        self.site.routes["/custom-missing"] = (404, not_found_html(), "text/html; charset=utf-8")
        code, report, _, _ = self.run_json(
            "--pages", "/", "--missing-path", "custom-missing", "--skip-sitemap-pages"
        )
        self.assertEqual(code, 0, f"失败项：{report['failed_checks']}")
        self.assertEqual(report["missing_path"], "/custom-missing")
        entry = self.item(report, "missing /custom-missing")
        self.assertTrue(entry["ok"])
        self.assertIn("/custom-missing", self.requested_paths())
        self.assertNotIn("/__live_probe_missing__", self.requested_paths())

    # ---- 首页静态资源 ---------------------------------------------------

    def test_broken_static_asset_fails(self) -> None:
        del self.site.routes["/static/images/photo-w960.webp"]
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "static /static/images/photo-w960.webp")
        self.assertFalse(entry["ok"])
        self.assertIn("HTTP 404", entry["detail"])
        self.assertEqual(report["failed_checks"], ["static /static/images/photo-w960.webp"])

    def test_homepage_without_static_references_fails(self) -> None:
        self.site.routes["/"] = (
            200,
            page_html(title="首页", body="<p>没有引用任何静态资源</p>"),
            "text/html; charset=utf-8",
        )
        code, report, _, _ = self.run_json("--pages", "/", "--skip-sitemap-pages")
        self.assertEqual(code, 1)
        entry = self.item(report, "static assets")
        self.assertFalse(entry["ok"])
        self.assertIn("没有引用任何 /static/", entry["detail"])

    def test_static_asset_paths_extraction(self) -> None:
        html = (
            '<link rel="stylesheet" href="static/style.0123456789abcdef.css">'
            '<link rel="icon" href="/static/images/favicon.svg">'
            '<script src="static/main.fedcba9876543210.js"></script>'
            '<img src="static/images/photo.jpg" '
            'srcset="static/images/photo-w480.webp 480w, /static/images/photo-w960.webp 960w">'
            '<source srcset="/static/images/upload-%E5%8A%A0.jpg 1x">'
            '<a href="https://cdn.example.com/static/other.js">外站</a>'
            '<a href="//cdn.example.com/static/proto.js">协议相对外链</a>'
            '<a href="feed.xml">订阅</a>'
            '<img src="data:image/png;base64,AAAA">'
            '<a href="#main">锚点</a>'
            '<a href="https://edwardjustin.com/static/images/photo.jpg">同站绝对地址（与前面重复）</a>'
        )
        paths = check_live.static_asset_paths(html, "https://edwardjustin.com")
        self.assertEqual(
            paths,
            [
                "/static/style.0123456789abcdef.css",
                "/static/images/favicon.svg",
                "/static/main.fedcba9876543210.js",
                "/static/images/photo.jpg",
                "/static/images/photo-w480.webp",
                "/static/images/photo-w960.webp",
                "/static/images/upload-%E5%8A%A0.jpg",
            ],
        )

    def test_static_assets_are_capped_at_sixty(self) -> None:
        many = "".join(f'<link rel="stylesheet" href="/static/many/{index:02d}.css">' for index in range(70))
        self.site.routes["/"] = (200, page_html(title="首页", body=many), "text/html; charset=utf-8")
        for index in range(70):
            self.site.routes[f"/static/many/{index:02d}.css"] = (200, "body{}\n", "text/css; charset=utf-8")
        code, report, _, _ = self.run_json("--pages", "/", "--skip-sitemap-pages")
        self.assertEqual(code, 0, f"失败项：{report['failed_checks']}")
        requested = self.requested_paths()
        checked = [path for path in requested if path.startswith("/static/many/")]
        self.assertEqual(len(checked), 60, "最多只应检查 60 个静态资源")
        self.assertIn("/static/many/00.css", checked)
        self.assertIn("/static/many/59.css", checked)
        self.assertNotIn("/static/many/60.css", requested)
        self.assertNotIn("/static/many/69.css", requested)
        cap = self.item(report, "static assets cap")
        self.assertTrue(cap["ok"])
        self.assertIn("70", cap["detail"])
        self.assertIn("60", cap["detail"])

    # ---- sitemap --------------------------------------------------------

    def test_sitemap_loc_returning_404_fails(self) -> None:
        self.set_sitemap(["/", "/posts/ghost"])
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        self.assertTrue(self.item(report, "sitemap /sitemap.xml")["ok"])
        self.assertTrue(self.item(report, "sitemap /")["ok"])
        entry = self.item(report, "sitemap /posts/ghost")
        self.assertFalse(entry["ok"])
        self.assertIn("HTTP 404", entry["detail"])
        self.assertEqual(report["failed_checks"], ["sitemap /posts/ghost"])

    def test_sitemap_with_error_page_masquerading_as_200_fails(self) -> None:
        self.site.routes["/posts/ghost"] = (200, not_found_html(), "text/html; charset=utf-8")
        self.set_sitemap(["/posts/ghost"])
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "sitemap /posts/ghost")
        self.assertFalse(entry["ok"])
        self.assertIn("404 错误页", entry["detail"])

    def test_malformed_sitemap_fails(self) -> None:
        self.site.routes["/sitemap.xml"] = (200, "<urlset><url><loc>oops", "application/xml")
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        self.assertTrue(self.item(report, "key /sitemap.xml")["ok"], "关键资源只要求 200")
        entry = self.item(report, "sitemap /sitemap.xml")
        self.assertFalse(entry["ok"])
        self.assertIn("XML 解析失败", entry["detail"])
        self.assertEqual(report["failed_checks"], ["sitemap /sitemap.xml"])

    def test_sitemap_without_loc_fails(self) -> None:
        self.site.routes["/sitemap.xml"] = (
            200,
            '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"></urlset>',
            "application/xml",
        )
        code, report, _, _ = self.run_json()
        self.assertEqual(code, 1)
        entry = self.item(report, "sitemap /sitemap.xml")
        self.assertFalse(entry["ok"])
        self.assertIn("没有任何 <loc>", entry["detail"])

    def test_skip_sitemap_pages_skips_loc_requests(self) -> None:
        # /posts/ghost 若被请求会 404；跳过逐页检查后应整体通过。
        self.set_sitemap(["/", "/posts/ghost"])
        code, report, _, _ = self.run_json("--skip-sitemap-pages")
        self.assertEqual(code, 0, f"失败项：{report['failed_checks']}")
        self.assertTrue(report["skip_sitemap_pages"])
        entry = self.item(report, "sitemap /sitemap.xml")
        self.assertTrue(entry["ok"])
        self.assertIn("跳过", entry["detail"])
        self.assertIn("2", entry["detail"])
        requested = self.requested_paths()
        self.assertNotIn("/posts/ghost", requested)
        self.assertNotIn("sitemap /posts/ghost", [item["name"] for item in report["results"]])

    # ---- 自定义页面清单 -------------------------------------------------

    def test_custom_pages_replace_defaults(self) -> None:
        self.site.routes["/custom/one"] = (200, page_html(title="One", body="<p>one</p>"), "text/html; charset=utf-8")
        self.site.routes["/custom/two"] = (200, page_html(title="Two", body="<p>two</p>"), "text/html; charset=utf-8")
        # 不带前导斜杠的写法应被规范成站内路径。
        code, report, _, _ = self.run_json(
            "--pages", "custom/one,/custom/two", "--skip-sitemap-pages"
        )
        self.assertEqual(code, 0, f"失败项：{report['failed_checks']}")
        self.assertEqual(report["pages"], ["/custom/one", "/custom/two"])
        requested = self.requested_paths()
        self.assertIn("/custom/one", requested)
        self.assertIn("/custom/two", requested)
        self.assertIn("/", requested, "首页仍会被抓取用于静态资源扫描")
        for default_page in ("/en/", "/sections", "/en/sections", "/posts/hello-world", "/en/posts/hello-world"):
            self.assertNotIn(default_page, requested, f"自定义清单不应再请求默认页面 {default_page}")
        names = [item["name"] for item in report["results"]]
        self.assertIn("page /custom/one", names)
        self.assertIn("page /custom/two", names)
        self.assertNotIn("page /sections", names)

    # ---- 超时与网络错误：失败但不抛堆栈 ---------------------------------

    def test_network_error_reports_failures_without_traceback(self) -> None:
        self.site.routes.clear()
        self.site.not_found = ABORT  # 所有路径都直接断开连接
        code, report, out, err = self.run_json("--pages", "/", "--skip-sitemap-pages", "--timeout", "2")
        self.assertEqual(code, 1)
        self.assertFalse(report["ok"])
        self.assertNotIn("Traceback", out)
        self.assertNotIn("Traceback", err)
        self.assertEqual(err, "", "网络错误应体现在结果里，而不是打印堆栈")
        self.assertTrue(report["results"])
        self.assertTrue(all(entry["ok"] is False for entry in report["results"]))
        for entry in report["results"]:
            self.assertIn("网络错误", entry["detail"], f"{entry['name']} 应说明网络错误")
        self.assertEqual(report["failed"], report["checked"])

    def test_timeout_reports_failure_without_traceback(self) -> None:
        self.site.delays["/sections"] = 1.0
        code, report, out, err = self.run_json(
            "--pages", "/sections", "--skip-sitemap-pages", "--timeout", "0.5"
        )
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", out)
        self.assertNotIn("Traceback", err)
        self.assertEqual(err, "")
        entry = self.item(report, "page /sections")
        self.assertFalse(entry["ok"])
        self.assertIn("超时", entry["detail"])
        self.assertEqual(report["failed_checks"], ["page /sections"])

    def test_connection_refused_reports_failure_without_traceback(self) -> None:
        # 先占一个端口再释放，确保该端口上没有监听者。Windows 上连接被拒绝要等
        # 约 2 秒才报错，因此这里用较短的超时：无论最终表现为「网络错误」还是
        # 「请求超时」，都必须是 ok=False、退出码 1、没有堆栈。
        probe_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe_socket.bind(("127.0.0.1", 0))
        closed_port = probe_socket.getsockname()[1]
        probe_socket.close()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_live.main(
                [
                    "--base",
                    f"http://127.0.0.1:{closed_port}",
                    "--sha",
                    SHA,
                    "--pages",
                    "/",
                    "--skip-sitemap-pages",
                    "--timeout",
                    "0.3",
                    "--json",
                ]
            )
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", out.getvalue())
        self.assertNotIn("Traceback", err.getvalue())
        report = json.loads(out.getvalue())
        self.assertFalse(report["ok"])
        self.assertTrue(report["results"])
        self.assertTrue(all(entry["ok"] is False for entry in report["results"]))
        for entry in report["results"]:
            self.assertTrue(
                "网络错误" in entry["detail"] or "超时" in entry["detail"],
                f"{entry['name']} 应说明网络错误或超时：{entry['detail']}",
            )

    # ---- 参数错误：退出码 2 ---------------------------------------------

    def test_argument_errors_return_two_without_network(self) -> None:
        cases = {
            "缺少 --base": ["--sha", SHA],
            "缺少 --sha": ["--base", "https://example.com"],
            "sha 太短": ["--base", "https://example.com", "--sha", "abc123"],
            "sha 含非十六进制字符": ["--base", "https://example.com", "--sha", "g" * 40],
            "base 协议不支持": ["--base", "ftp://example.com", "--sha", SHA],
            "base 带路径": ["--base", "https://example.com/blog", "--sha", SHA],
            "timeout 不是数字": ["--base", "https://example.com", "--sha", SHA, "--timeout", "abc"],
            "timeout 为 0": ["--base", "https://example.com", "--sha", SHA, "--timeout", "0"],
            "pages 为空": ["--base", "https://example.com", "--sha", SHA, "--pages", " , "],
            "pages 是完整网址": ["--base", "https://example.com", "--sha", SHA, "--pages", "https://evil.example/x"],
            "missing-path 为空": ["--base", "https://example.com", "--sha", SHA, "--missing-path", "  "],
            "未知参数": ["--base", "https://example.com", "--sha", SHA, "--bogus"],
        }
        for label, args in cases.items():
            with self.subTest(label):
                code, out, err = self.run_live(*args)
                self.assertEqual(code, 2, f"{label} 应返回退出码 2；stdout={out!r} stderr={err!r}")
                self.assertIn("usage:", err)
                self.assertNotIn("Traceback", err)
        self.assertEqual(self.site.requests, [], "参数错误时不应发出任何请求")

    def test_help_exits_zero(self) -> None:
        code, out, err = self.run_live("--help")
        self.assertEqual(code, 0)
        self.assertIn("--base", out)
        self.assertIn("--sha", out)
        self.assertIn("--skip-sitemap-pages", out)
        self.assertIn("--json", out)
        self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
