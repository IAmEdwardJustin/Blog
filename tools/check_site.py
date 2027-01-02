"""校验 dist/ 构建产物：内部链接、模板占位符、站点地图与版本文件。

只用标准库，供本机验收和 GitHub Actions 使用，不参与页面生成。

用法：
    python tools/check_site.py            # 默认检查 dist/
    python tools/check_site.py dist
"""

from __future__ import annotations

import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

PLACEHOLDER = "{{"
SKIP_SCHEMES = ("http://", "https://", "//", "mailto:", "tel:", "data:", "javascript:")
# python-markdown 的脚注扩展会为「只有定义、正文没引用」的脚注生成指向
# #fnref:N 的回溯链接。这属于文章内容问题，不由构建修复，这里只提示不报错。
FOOTNOTE_PREFIXES = ("fnref:", "fn:")


class LinkCollector(HTMLParser):
    """收集页面里的本地资源引用、链接目标和页内锚点。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.assets: list[str] = []
        self.anchors: list[str] = []
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if values.get("id"):
            self.ids.add(values["id"])
        for attribute in ("href", "src", "action"):
            target = values.get(attribute, "").strip()
            if not target:
                continue
            if target.startswith("#"):
                self.anchors.append(target[1:])
            elif attribute == "src":
                self.assets.append(target)
            elif not target.lower().startswith(SKIP_SCHEMES):
                self.assets.append(target)
        if tag in ("img", "source"):
            for candidate in values.get("srcset", "").split(","):
                url = candidate.strip().split(" ")[0]
                if url and not url.lower().startswith(SKIP_SCHEMES):
                    self.assets.append(url)


def target_path(page: Path, url: str, dist: Path) -> Path | None:
    """把页面里的相对或绝对网址解析成 dist 里的文件路径。"""

    cleaned = unquote(urlsplit(url).path)
    if not cleaned:
        return None
    if cleaned.startswith("/"):
        candidate = dist / cleaned.lstrip("/")
    else:
        candidate = page.parent / cleaned
    if candidate.is_dir():
        # Pages can serve /sections.html alongside the /sections/ directory.
        if cleaned != "/" and not cleaned.endswith("/") and candidate.with_suffix(".html").is_file():
            return candidate.with_suffix(".html")
        candidate = candidate / "index.html"
    elif not candidate.exists() and not cleaned.endswith(
        (".html", ".xml", ".txt", ".js", ".css", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg")
    ):
        html_candidate = candidate.with_suffix(".html")
        if html_candidate.exists():
            candidate = html_candidate
    return candidate


def utf8_console() -> None:
    """Windows 控制台默认编码可能无法输出中文。"""

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    utf8_console()
    root = Path(argv[0] if argv else "dist").resolve()
    if not root.is_dir():
        print(f"找不到构建目录：{root}", file=sys.stderr)
        return 2

    pages = sorted(root.rglob("*.html"))
    if not pages:
        print("没有生成任何 HTML 页面。", file=sys.stderr)
        return 1

    problems: list[str] = []
    warnings: list[str] = []
    checked = 0
    for page in pages:
        text = page.read_text(encoding="utf-8", errors="replace")
        relative_page = page.relative_to(root)
        if PLACEHOLDER in text:
            problems.append(f"{relative_page}: 仍有未替换的模板占位符")
        collector = LinkCollector()
        collector.feed(text)
        for anchor in collector.anchors:
            if not anchor or anchor in collector.ids:
                continue
            if anchor.startswith(FOOTNOTE_PREFIXES):
                warnings.append(f"{relative_page}: 脚注锚点 #{anchor} 无对应目标（文章问题，未阻断）")
            else:
                problems.append(f"{relative_page}: 页内锚点 #{anchor} 不存在")
        for asset in collector.assets:
            resolved = target_path(page, asset, root)
            if resolved is None:
                continue
            checked += 1
            if not resolved.exists():
                problems.append(f"{relative_page}: 引用缺失 {asset}")

    sitemap = root / "sitemap.xml"
    sitemap_count = 0
    if sitemap.exists():
        from xml.etree import ElementTree

        try:
            tree = ElementTree.parse(sitemap)
        except ElementTree.ParseError as exc:
            problems.append(f"sitemap.xml 解析失败：{exc}")
        else:
            namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
            locations = [node.text or "" for node in tree.iter(f"{namespace}loc")]
            sitemap_count = len(locations)
            if not locations:
                problems.append("sitemap.xml 没有任何 <loc>")
            for location in locations:
                path = urlsplit(location).path
                if path in ("", "/"):
                    candidate = root / "index.html"
                elif path.endswith("/"):
                    candidate = root / path.lstrip("/") / "index.html"
                else:
                    candidate = root / (path.lstrip("/") + ".html")
                if not candidate.exists():
                    problems.append(f"sitemap 指向的页面不存在：{location}")
    else:
        problems.append("缺少 sitemap.xml")

    robots = root / "robots.txt"
    if not robots.exists():
        problems.append("缺少 robots.txt")
    elif "Sitemap:" not in robots.read_text(encoding="utf-8", errors="replace"):
        problems.append("robots.txt 未指向 sitemap")

    for name in ("_headers", ".nojekyll"):
        if not (root / name).exists():
            problems.append(f"缺少 {name}")

    print(f"页面 {len(pages)} 个，检查本地引用 {checked} 处，sitemap {sitemap_count} 条")
    if warnings:
        print(f"提示 {len(warnings)} 条（不阻断）：")
        for warning in warnings[:20]:
            print(f"  - {warning}")
    if problems:
        print(f"发现 {len(problems)} 个问题：", file=sys.stderr)
        for problem in problems[:80]:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("构建产物检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
