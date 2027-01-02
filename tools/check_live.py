"""发布后只读巡检：核对线上版本、真实页面、关键资源、404、sitemap 与 RSS。

只发送 GET 请求，不写入任何文件、不修改任何状态；只用标准库。

用法（在仓库根目录）：

    python tools/check_live.py --base https://edwardjustin.com --sha <40 位提交哈希>
    python tools/check_live.py --base https://edwardjustin.com --sha <sha> --json
    python tools/check_live.py --base https://edwardjustin.com --sha <sha> \\
        --pages /,/en/,/posts/hello-world --skip-sitemap-pages

检查项（每项输出 ``{name, ok, detail}``）：

1. ``/studio-version.txt`` 内容等于 ``--sha``；
2. 页面清单返回 HTTP 200、``data-deploy`` 等于 ``--sha``，且不是 404 错误页；
3. 关键资源 ``/feed.xml``、``/en/feed.xml``、``/robots.txt``、``/sitemap.xml``、
   ``/api/comments?slug=hello-world`` 返回 200；
4. 不存在的路径返回 404 且是站点错误页；
5. 首页引用的 ``/static/`` 静态资源逐个返回 200（最多检查 60 个）；
6. ``sitemap.xml`` 可解析为 XML，且每个 ``<loc>`` 对应路径返回 200。

退出码：0 全部通过；1 有检查失败（含超时、网络错误）；2 参数错误。
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import re
import socket
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

USER_AGENT = "Mozilla/5.0 (compatible; EdwardNotesLiveCheck/1.0; +https://edwardjustin.com)"

# 默认检查的页面：中英文首页、栏目页与一篇固定文章。
DEFAULT_PAGES = (
    "/",
    "/en/",
    "/sections",
    "/en/sections",
    "/posts/hello-world",
    "/en/posts/hello-world",
)

# 关键资源：订阅源、爬虫入口、站点地图与评论接口。
KEY_RESOURCES = (
    "/feed.xml",
    "/en/feed.xml",
    "/robots.txt",
    "/sitemap.xml",
    "/api/comments?slug=hello-world",
)

DEFAULT_MISSING_PATH = "/__live_probe_missing__"
MAX_STATIC_ASSETS = 60

REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "*/*",
    # 巡检要看到当前部署，而不是 CDN 上的旧副本。
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
ERROR_TITLE_MARKERS = ("未找到页面",)
ERROR_TITLE_MARKERS_EN = ("page not found",)
ERROR_CLASS = "page-error"
ERROR_BODY_MARKER = 'class="page-error"'


@dataclass
class Response:
    """一次 GET 的结果；``error`` 非空表示超时或网络错误，没有 HTTP 状态码。"""

    status: int | None
    body: bytes = b""
    content_type: str = ""
    error: str = ""

    @property
    def text(self) -> str:
        return decode_body(self.body, self.content_type)


@dataclass
class PageInfo:
    """从 HTML 里提取出的巡检线索。"""

    deploy: str | None
    title: str
    error_class: bool


def decode_body(body: bytes, content_type: str = "") -> str:
    """按响应头里的 charset 解码，缺失或非法时退回 UTF-8，坏字节不抛异常。"""

    charset = "utf-8"
    match = re.search(r"charset=([\w.-]+)", content_type or "", re.I)
    if match:
        charset = match.group(1)
    try:
        return body.decode(charset, errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


class PageInspector(HTMLParser):
    """收集根元素上的 ``data-deploy``、``<title>`` 文本与 ``page-error`` 类名。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.deploy: str | None = None
        self.title_parts: list[str] = []
        self.error_class = False
        self._saw_html = False
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name.lower(): (value or "") for name, value in attrs}
        if tag == "html" and not self._saw_html:
            self._saw_html = True
            # 只有根元素上的 data-deploy 才算数；没有就是 None。
            self.deploy = values.get("data-deploy")
        if tag == "title":
            self._in_title = True
        if ERROR_CLASS in values.get("class", "").split():
            self.error_class = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)


def inspect_html(text: str) -> PageInfo:
    """解析页面；HTMLParser 对畸形标记已足够宽容，这里再兜底一次。"""

    inspector = PageInspector()
    try:
        inspector.feed(text)
        inspector.close()
    except Exception:  # pragma: no cover - 仅在极端畸形 HTML 上触发
        pass
    title = " ".join("".join(inspector.title_parts).split())
    return PageInfo(deploy=inspector.deploy, title=title, error_class=inspector.error_class)


def is_error_page(info: PageInfo, text: str) -> bool:
    """判断响应是不是站点的 404 错误页（中英文标题或 page-error 标记）。"""

    if any(marker in info.title for marker in ERROR_TITLE_MARKERS):
        return True
    if any(marker in info.title.lower() for marker in ERROR_TITLE_MARKERS_EN):
        return True
    return info.error_class or ERROR_BODY_MARKER in text


class ReferenceCollector(HTMLParser):
    """收集 ``src``、``href`` 与 ``srcset`` 里的资源引用（保持文档顺序）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.values: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name.lower(): (value or "") for name, value in attrs}
        for attribute in ("src", "href"):
            target = values.get(attribute, "").strip()
            if target:
                self.values.append(target)
        for candidate in values.get("srcset", "").split(","):
            candidate = candidate.strip()
            if candidate:
                self.values.append(candidate.split(" ")[0])


def static_asset_paths(html: str, base: str) -> list[str]:
    """从首页 HTML 里挑出本站 ``/static/`` 静态资源，按首次出现顺序去重。

    支持根相对路径（``/static/...``）、相对路径（``static/...``、``./static/...``）
    以及同站绝对地址；外站、协议相对地址、``data:``、锚点与非静态资源一律忽略。
    返回值是可直接拼到 ``base`` 后面的站内路径（保留查询串、去掉锚点）。
    """

    collector = ReferenceCollector()
    try:
        collector.feed(html)
        collector.close()
    except Exception:  # pragma: no cover - 仅在极端畸形 HTML 上触发
        pass
    base_netloc = urlsplit(base).netloc.lower()
    found: list[str] = []
    seen: set[str] = set()
    for raw in collector.values:
        lowered = raw.lower()
        if lowered.startswith(("data:", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base + "/", raw)
        parts = urlsplit(absolute)
        if parts.scheme not in ("http", "https"):
            continue
        if parts.netloc.lower() != base_netloc:
            continue
        if not parts.path.startswith("/static/"):
            continue
        path = parts.path
        if parts.query:
            path += "?" + parts.query
        if path in seen:
            continue
        seen.add(path)
        found.append(path)
    return found


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _sitemap_locations(body: bytes) -> tuple[list[str] | None, str]:
    """解析 sitemap，返回 ``(loc 列表, 错误信息)``；解析失败时列表为 None。"""

    try:
        root = ElementTree.fromstring(body)
    except (ElementTree.ParseError, ValueError) as exc:
        return None, str(exc)
    locations: list[str] = []
    for node in root.iter():
        if _local_name(node.tag) != "loc":
            continue
        text = (node.text or "").strip()
        if text:
            locations.append(text)
    return locations, ""


def _make_opener(base: str) -> urllib.request.OpenerDirector:
    """构造 opener；访问本机地址时绕开代理，保证本地测试与自检稳定。"""

    host = (urlsplit(base).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _base_arg(value: str) -> str:
    base = value.strip().rstrip("/")
    if any(ch.isspace() for ch in base):
        raise argparse.ArgumentTypeError("--base 不能包含空白")
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise argparse.ArgumentTypeError("--base 必须是 http(s):// 开头的站点根地址")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise argparse.ArgumentTypeError("--base 只接受站点根地址，不要带路径、查询串或锚点")
    return base


def _sha_arg(value: str) -> str:
    sha = value.strip().lower()
    if not SHA_RE.fullmatch(sha):
        raise argparse.ArgumentTypeError("--sha 必须是 40 位十六进制提交哈希（git rev-parse HEAD 的结果）")
    return sha


def _pages_arg(value: str) -> list[str]:
    pages: list[str] = []
    for raw in value.split(","):
        item = raw.strip()
        if not item:
            continue
        if item.lower().startswith(("http://", "https://")) or item.startswith("//"):
            raise argparse.ArgumentTypeError("--pages 只接受站内路径（如 /en/），不接受完整网址")
        if any(ch.isspace() for ch in item):
            raise argparse.ArgumentTypeError(f"--pages 的路径不能包含空白：{item!r}")
        if not item.startswith("/"):
            item = "/" + item
        if item not in pages:
            pages.append(item)
    if not pages:
        raise argparse.ArgumentTypeError("--pages 至少需要一个页面路径")
    return pages


def _missing_arg(value: str) -> str:
    item = value.strip()
    if not item:
        raise argparse.ArgumentTypeError("--missing-path 不能为空")
    if any(ch.isspace() for ch in item):
        raise argparse.ArgumentTypeError("--missing-path 不能包含空白")
    if item.lower().startswith(("http://", "https://")) or item.startswith("//"):
        raise argparse.ArgumentTypeError("--missing-path 只接受站内路径（如 /__live_probe_missing__）")
    if not item.startswith("/"):
        item = "/" + item
    return item


def _timeout_arg(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("--timeout 必须是数字（秒）") from None
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("--timeout 必须是大于 0 的有限秒数")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_live.py",
        description="发布后只读巡检：核对线上版本、页面、资源、404、sitemap 与 RSS（只发 GET，不写任何文件）。",
    )
    parser.add_argument(
        "--base",
        required=True,
        type=_base_arg,
        metavar="URL",
        help="站点根地址，如 https://edwardjustin.com",
    )
    parser.add_argument(
        "--sha",
        required=True,
        type=_sha_arg,
        metavar="SHA",
        help="期望部署的 40 位十六进制提交哈希",
    )
    parser.add_argument(
        "--pages",
        type=_pages_arg,
        default=None,
        metavar="路径,路径",
        help="要检查的页面路径，逗号分隔（如 /,/en/,/sections）；默认："
        + ",".join(DEFAULT_PAGES),
    )
    parser.add_argument(
        "--missing-path",
        type=_missing_arg,
        default=DEFAULT_MISSING_PATH,
        metavar="PATH",
        help=f"预期返回 404 的不存在路径，默认 {DEFAULT_MISSING_PATH}",
    )
    parser.add_argument(
        "--skip-sitemap-pages",
        action="store_true",
        help="只解析 sitemap.xml，不逐个请求 <loc>（sitemap 很大时省时间）",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="输出机器可读的 JSON（stdout 只有 JSON）",
    )
    parser.add_argument(
        "--timeout",
        type=_timeout_arg,
        default=15.0,
        metavar="秒",
        help="单个请求的超时秒数，默认 15",
    )
    return parser


class Probe:
    """对同一个站点根地址做只读 GET 巡检，把每一项结果记进 ``results``。"""

    def __init__(self, base: str, sha: str, timeout: float) -> None:
        self.base = base
        self.sha = sha
        self.timeout = timeout
        self.results: list[dict[str, object]] = []
        self._opener = _make_opener(base)
        self._cache: dict[str, Response] = {}

    # ---- 结果记录 -------------------------------------------------------

    def _record(self, name: str, ok: bool, detail: str) -> None:
        self.results.append({"name": name, "ok": bool(ok), "detail": detail})

    def _pass(self, name: str, detail: str) -> None:
        self._record(name, True, detail)

    def _fail(self, name: str, detail: str) -> None:
        self._record(name, False, detail)

    # ---- 网络 -----------------------------------------------------------

    def fetch(self, path: str) -> Response:
        """GET 一个站内路径；同一路径只请求一次，超时/网络错误转成 ``Response.error``。"""

        cached = self._cache.get(path)
        if cached is not None:
            return cached
        request = urllib.request.Request(self.base + path, headers=REQUEST_HEADERS, method="GET")
        response: Response
        try:
            with self._opener.open(request, timeout=self.timeout) as raw:
                status = getattr(raw, "status", None)
                if status is None:
                    status = raw.getcode()
                body = raw.read()
                headers = raw.headers
                content_type = headers.get("Content-Type", "") if headers is not None else ""
            response = Response(status=int(status), body=body, content_type=content_type)
        except urllib.error.HTTPError as exc:
            # 404/500 也是有效响应：读出错误页正文，交给对应检查判断。
            try:
                body = exc.read()
            except Exception:
                body = b""
            content_type = ""
            try:
                if exc.headers is not None:
                    content_type = exc.headers.get("Content-Type", "")
            except Exception:
                content_type = ""
            try:
                exc.close()
            except Exception:
                pass
            response = Response(status=int(exc.code), body=body, content_type=content_type)
        except (
            urllib.error.URLError,
            TimeoutError,
            socket.timeout,
            OSError,
            http.client.HTTPException,
            ValueError,
        ) as exc:
            response = Response(status=None, error=self._describe_error(exc))
        self._cache[path] = response
        return response

    def _describe_error(self, exc: BaseException) -> str:
        reason: object = exc
        if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError):
            reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower():
            return f"请求超时（超过 {self.timeout:g} 秒）"
        text = str(reason) or type(reason).__name__
        return f"网络错误：{text}"

    # ---- 检查项 ---------------------------------------------------------

    def check_version(self) -> None:
        name = "version /studio-version.txt"
        response = self.fetch("/studio-version.txt")
        if response.error:
            self._fail(name, response.error)
            return
        if response.status != 200:
            self._fail(name, f"HTTP {response.status}，期望 200")
            return
        actual = response.text.strip()
        if actual.lower() == self.sha:
            self._pass(name, f"内容与 --sha 一致（{self.sha}）")
            return
        shown = actual[:80] + ("…" if len(actual) > 80 else "")
        self._fail(name, f"版本不一致：期望 {self.sha}，实际 {shown or '（空）'}")

    def check_page(self, path: str) -> None:
        name = f"page {path}"
        response = self.fetch(path)
        if response.error:
            self._fail(name, response.error)
            return
        if response.status != 200:
            self._fail(name, f"HTTP {response.status}，期望 200")
            return
        text = response.text
        info = inspect_html(text)
        problems: list[str] = []
        if info.deploy is None:
            problems.append("缺少 data-deploy 属性")
        elif info.deploy.strip().lower() != self.sha:
            actual = info.deploy.strip()[:80] or "（空）"
            problems.append(f"data-deploy 不一致：期望 {self.sha}，实际 {actual}")
        if is_error_page(info, text):
            problems.append("返回的是 404 错误页（伪装成 200）")
        if problems:
            self._fail(name, "；".join(problems))
        else:
            self._pass(name, "HTTP 200，data-deploy 一致，不是 404 页")

    def check_key(self, path: str) -> None:
        name = f"key {path}"
        response = self.fetch(path)
        if response.error:
            self._fail(name, response.error)
        elif response.status != 200:
            self._fail(name, f"HTTP {response.status}，期望 200")
        else:
            self._pass(name, "HTTP 200")

    def check_missing(self, path: str) -> None:
        name = f"missing {path}"
        response = self.fetch(path)
        if response.error:
            self._fail(name, response.error)
            return
        if response.status != 404:
            self._fail(name, f"HTTP {response.status}，期望 404（不存在的路径不应返回正常页面）")
            return
        text = response.text
        info = inspect_html(text)
        if is_error_page(info, text):
            self._pass(name, "HTTP 404，返回站点错误页")
        else:
            self._fail(name, "HTTP 404，但响应不是站点错误页（缺少「未找到页面」标题或 page-error 标记）")

    def check_static_assets(self) -> None:
        response = self.fetch("/")
        if response.error:
            self._fail("static assets", f"首页获取失败，无法检查静态资源：{response.error}")
            return
        if response.status != 200:
            self._fail("static assets", f"首页 HTTP {response.status}，无法检查静态资源")
            return
        paths = static_asset_paths(response.text, self.base)
        if not paths:
            self._fail("static assets", "首页没有引用任何 /static/ 静态资源（可能抓到了错误页或页面结构已变化）")
            return
        for path in paths[:MAX_STATIC_ASSETS]:
            name = f"static {path}"
            asset = self.fetch(path)
            if asset.error:
                self._fail(name, asset.error)
            elif asset.status != 200:
                self._fail(name, f"HTTP {asset.status}，期望 200")
            else:
                self._pass(name, "HTTP 200")
        if len(paths) > MAX_STATIC_ASSETS:
            self._pass(
                "static assets cap",
                f"首页共引用 {len(paths)} 个静态资源，按上限只检查前 {MAX_STATIC_ASSETS} 个",
            )

    def check_sitemap(self, skip_pages: bool) -> None:
        doc_name = "sitemap /sitemap.xml"
        response = self.fetch("/sitemap.xml")
        if response.error:
            self._fail(doc_name, response.error)
            return
        if response.status != 200:
            self._fail(doc_name, f"HTTP {response.status}，期望 200")
            return
        locations, error = _sitemap_locations(response.body)
        if locations is None:
            self._fail(doc_name, f"XML 解析失败：{error}")
            return
        if not locations:
            self._fail(doc_name, "sitemap 中没有任何 <loc>")
            return
        if skip_pages:
            self._pass(
                doc_name,
                f"XML 解析成功，共 {len(locations)} 条；已按 --skip-sitemap-pages 跳过逐页检查",
            )
            return
        self._pass(doc_name, f"XML 解析成功，共 {len(locations)} 条")
        seen: set[str] = set()
        for location in locations:
            parts = urlsplit(location)
            path = parts.path or "/"
            if not path.startswith("/"):
                path = "/" + path
            if parts.query:
                path += "?" + parts.query
            if path in seen:
                continue
            seen.add(path)
            name = f"sitemap {path}"
            page = self.fetch(path)
            if page.error:
                self._fail(name, page.error)
            elif page.status != 200:
                self._fail(name, f"HTTP {page.status}，期望 200（sitemap 指向的页面）")
            else:
                text = page.text
                info = inspect_html(text)
                if is_error_page(info, text):
                    self._fail(name, "返回的是 404 错误页（伪装成 200）")
                else:
                    self._pass(name, "HTTP 200")

    def run(self, pages: list[str], missing_path: str, skip_sitemap_pages: bool) -> None:
        self.check_version()
        for page in pages:
            self.check_page(page)
        for resource in KEY_RESOURCES:
            self.check_key(resource)
        self.check_missing(missing_path)
        self.check_static_assets()
        self.check_sitemap(skip_sitemap_pages)


def build_report(
    probe: Probe,
    base: str,
    sha: str,
    pages: list[str],
    missing_path: str,
    skip_sitemap_pages: bool,
) -> dict[str, object]:
    results = probe.results
    failed = [item for item in results if not item["ok"]]
    return {
        "base": base,
        "sha": sha,
        "ok": not failed,
        "checked": len(results),
        "passed": len(results) - len(failed),
        "failed": len(failed),
        "failed_checks": [item["name"] for item in failed],
        "pages": list(pages),
        "missing_path": missing_path,
        "skip_sitemap_pages": bool(skip_sitemap_pages),
        "results": results,
    }


def print_human(report: dict[str, object]) -> None:
    print(f"发布后只读巡检：{report['base']}")
    print(f"期望版本：{report['sha']}")
    for item in report["results"]:  # type: ignore[union-attr]
        mark = "通过" if item["ok"] else "失败"
        print(f"[{mark}] {item['name']}：{item['detail']}")
    print(f"共 {report['checked']} 项：通过 {report['passed']}，失败 {report['failed']}")
    if report["ok"]:
        print("巡检通过：线上版本、页面、资源、404 与 sitemap 均符合预期。")
    else:
        print("巡检未通过：失败项：" + "、".join(report["failed_checks"]))  # type: ignore[arg-type]


def utf8_console() -> None:
    """Windows 控制台默认编码可能无法输出中文。"""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    utf8_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    pages = list(args.pages) if args.pages is not None else list(DEFAULT_PAGES)
    probe = Probe(args.base, args.sha, args.timeout)
    try:
        probe.run(pages, args.missing_path, args.skip_sitemap_pages)
    except Exception as exc:  # 最后一道防线：巡检失败只报告，不向用户抛堆栈
        probe.results.append(
            {"name": "巡检内部错误", "ok": False, "detail": f"{type(exc).__name__}: {exc}"}
        )
    report = build_report(probe, args.base, args.sha, pages, args.missing_path, args.skip_sitemap_pages)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_human(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
