"""构建产物体积与缓存审计：只读扫描 dist/，只报告、不阻断。

输出内容：

* 总文件数、总字节；
* 按类型（HTML/CSS/JS/图片/字体/其它）统计文件数、原始体积与 gzip 估算
  （HTML/CSS/JS 用 gzip 压缩后的长度估算，其它类型不估算）；
* 最大的 15 个文件与 HTML 平均体积；
* ``_headers`` 里的 ``immutable`` 规则，以及指纹 CSS/JS 是否被长缓存覆盖；
* 每个 HTML 页面引用的 CSS/JS 数量，超过阈值时提示。

用法（在仓库根目录）：

    python tools/audit_performance.py            # 默认审计 dist/
    python tools/audit_performance.py dist --json
    python tools/audit_performance.py dist --max-css 4 --max-js 6

退出码：始终 0（只报告）；构建目录不存在或参数错误时为 2。
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from fnmatch import fnmatchcase
from html.parser import HTMLParser
from pathlib import Path

DEFAULT_DIST = "dist"
LARGEST_LIMIT = 15
DEFAULT_MAX_CSS = 4
DEFAULT_MAX_JS = 6
# 一年（秒）：静态资源“长缓存”的下限。
LONG_CACHE_SECONDS = 31_536_000

# 内容指纹文件名：name.<至少 8 位十六进制>.css/js，例如 style.0f43139d6db47328.css。
FINGERPRINT_RE = re.compile(r"^.+\.(?P<hash>[0-9a-fA-F]{8,})\.(?:css|js)$")
MAX_AGE_RE = re.compile(r"(?:^|[,\s])max-age\s*=\s*(\d+)", re.I)

CATEGORY_ORDER = ("html", "css", "js", "images", "fonts", "other")
CATEGORY_LABELS = {
    "html": "HTML",
    "css": "CSS",
    "js": "JS",
    "images": "图片",
    "fonts": "字体",
    "other": "其它",
}
COMPRESSIBLE = ("html", "css", "js")
EXTENSIONS = {
    "html": {".html", ".htm"},
    "css": {".css"},
    "js": {".js", ".mjs", ".cjs"},
    "images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif", ".svg", ".ico", ".bmp", ".tif", ".tiff"},
    "fonts": {".woff", ".woff2", ".ttf", ".otf", ".eot"},
}


def classify(name: str) -> str:
    """按扩展名把文件归入六类之一；未知扩展名与无扩展名文件归入 ``other``。"""

    suffix = Path(name).suffix.lower()
    for key in ("html", "css", "js", "images", "fonts"):
        if suffix in EXTENSIONS[key]:
            return key
    return "other"


def gzip_size(data: bytes) -> int:
    """用 gzip 压缩后的字节数估算传输体积（固定 mtime 与压缩级别，结果可复现）。"""

    return len(gzip.compress(data, compresslevel=9, mtime=0))


def human_size(value: int) -> str:
    """把字节数格式化成便于阅读的 KiB/MiB/GiB。"""

    if value < 1024:
        return f"{value} B"
    number = float(value)
    for unit in ("KiB", "MiB", "GiB"):
        number /= 1024
        if number < 1024 or unit == "GiB":
            return f"{number:.2f} {unit}"
    return f"{value} B"


def header_rules(text: str) -> list[dict]:
    """解析 Cloudflare Pages 的 ``_headers`` 文本。

    非缩进行是路径模式（支持 ``*`` 通配），其后的缩进 ``Name: value`` 行属于
    该规则；空行与 ``#`` 注释忽略。返回 ``[{"path": str, "headers": {小写名: 值}}]``。
    """

    rules: list[dict] = []
    current: dict | None = None
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if not raw[0].isspace():
            current = {"path": raw.strip(), "headers": {}}
            rules.append(current)
            continue
        if current is None or ":" not in raw:
            continue
        name, value = raw.split(":", 1)
        current["headers"][name.strip().lower()] = value.strip()
    return rules


def rule_matches(path: str, pattern: str) -> bool:
    """判断站内路径是否命中 ``_headers`` 的路径模式（``*`` 可跨目录）。"""

    return fnmatchcase(path, pattern)


def is_long_cache(cache_control: str) -> bool:
    """``immutable`` 或 ``max-age`` 不少于一年，视为长缓存。"""

    value = cache_control or ""
    if "immutable" in value.lower():
        return True
    match = MAX_AGE_RE.search(value)
    return bool(match and int(match.group(1)) >= LONG_CACHE_SECONDS)


class AssetCounter(HTMLParser):
    """统计一个 HTML 页面引用的外部 CSS 与 JS 数量。

    * CSS：``<link rel="stylesheet" href="...">``（``rel`` 可含多个词）；
    * JS：带 ``src`` 的 ``<script>``。

    内联 ``<style>``/``<script>``、``preload``、``icon`` 等不算引用。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.css = 0
        self.js = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name.lower(): (value or "").strip() for name, value in attrs}
        if tag == "link":
            relations = values.get("rel", "").lower().split()
            if "stylesheet" in relations and values.get("href"):
                self.css += 1
        elif tag == "script":
            if values.get("src"):
                self.js += 1


def analyze(dist: Path, *, max_css: int = DEFAULT_MAX_CSS, max_js: int = DEFAULT_MAX_JS) -> dict:
    """扫描构建目录并返回审计报告（纯只读，不写任何文件）。"""

    warnings: list[str] = []
    type_stats = {
        key: {
            "type": key,
            "label": CATEGORY_LABELS[key],
            "files": 0,
            "bytes": 0,
            "gzip_bytes": 0 if key in COMPRESSIBLE else None,
        }
        for key in CATEGORY_ORDER
    }

    try:
        files = sorted(
            (path for path in dist.rglob("*") if path.is_file()),
            key=lambda path: path.relative_to(dist).as_posix(),
        )
    except OSError as exc:
        raise OSError(f"无法遍历构建目录 {dist}：{exc}") from exc

    entries: list[dict] = []
    html_texts: dict[str, str] = {}
    for path in files:
        rel = path.relative_to(dist).as_posix()
        key = classify(path.name)
        try:
            data = path.read_bytes()
        except OSError as exc:
            warnings.append(f"无法读取 {rel}：{exc}")
            continue
        size = len(data)
        stats = type_stats[key]
        stats["files"] += 1
        stats["bytes"] += size
        gz: int | None = None
        if key in COMPRESSIBLE:
            gz = gzip_size(data)
            stats["gzip_bytes"] += gz
        entries.append({"path": rel, "bytes": size, "type": key, "gzip_bytes": gz})
        if key == "html":
            html_texts[rel] = data.decode("utf-8", errors="replace")

    total_files = len(entries)
    total_bytes = sum(entry["bytes"] for entry in entries)
    html_stats = type_stats["html"]
    html_average = round(html_stats["bytes"] / html_stats["files"]) if html_stats["files"] else 0
    compressible = {
        "files": sum(type_stats[key]["files"] for key in COMPRESSIBLE),
        "bytes": sum(type_stats[key]["bytes"] for key in COMPRESSIBLE),
        "gzip_bytes": sum(type_stats[key]["gzip_bytes"] for key in COMPRESSIBLE),
    }
    largest = sorted(entries, key=lambda entry: (-entry["bytes"], entry["path"]))[:LARGEST_LIMIT]

    # ---- _headers：immutable 规则与指纹资源覆盖 -------------------------
    headers_path = dist / "_headers"
    headers_found = headers_path.is_file()
    rules: list[dict] = []
    if headers_found:
        try:
            rules = header_rules(headers_path.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            warnings.append(f"无法读取 _headers：{exc}")
            headers_found = False
            rules = []

    immutable_rules = [
        {"path": rule["path"], "cache_control": rule["headers"].get("cache-control", "")}
        for rule in rules
        if "immutable" in rule["headers"].get("cache-control", "").lower()
    ]

    fingerprinted: list[dict] = []
    for entry in entries:
        if entry["type"] not in ("css", "js"):
            continue
        name = entry["path"].rsplit("/", 1)[-1]
        if not FINGERPRINT_RE.match(name):
            continue
        url_path = "/" + entry["path"]
        matching = [rule for rule in rules if rule_matches(url_path, rule["path"])]
        cache_values = [
            rule["headers"].get("cache-control", "")
            for rule in matching
            if rule["headers"].get("cache-control")
        ]
        effective = ""
        if matching:
            # 命中的规则里取路径模式最长（最具体）的一条作为展示值。
            best = max(matching, key=lambda rule: len(rule["path"]))
            effective = best["headers"].get("cache-control", "")
        fingerprinted.append(
            {
                "path": url_path,
                "covered": any(is_long_cache(value) for value in cache_values),
                "cache_control": effective or None,
                "matched_rules": [rule["path"] for rule in matching],
            }
        )
    uncovered = [asset["path"] for asset in fingerprinted if not asset["covered"]]

    if not headers_found:
        warnings.append("未找到 _headers，无法确认指纹 CSS/JS 是否配置了长缓存")
    for asset_path in uncovered:
        warnings.append(
            f"指纹资源缺少长缓存（immutable 或 max-age≥{LONG_CACHE_SECONDS}）：{asset_path}"
        )
    if headers_found and not immutable_rules:
        warnings.append("_headers 中没有任何 immutable 规则")
    if not fingerprinted:
        warnings.append("未发现带内容指纹的 CSS/JS 文件（*.xxxxxxxx.css / *.xxxxxxxx.js）")

    # ---- 每页 CSS/JS 引用数 --------------------------------------------
    page_rows: list[dict] = []
    for rel in sorted(html_texts):
        counter = AssetCounter()
        try:
            counter.feed(html_texts[rel])
            counter.close()
        except Exception as exc:  # pragma: no cover - 仅在极端畸形 HTML 上触发
            warnings.append(f"解析 {rel} 的 CSS/JS 引用失败：{exc}")
        page_rows.append({"page": rel, "css": counter.css, "js": counter.js})
    over_threshold = [
        row for row in page_rows if row["css"] > max_css or row["js"] > max_js
    ]
    for row in over_threshold:
        warnings.append(
            f"{row['page']}：引用 CSS {row['css']} 个、JS {row['js']} 个，"
            f"超过阈值（CSS ≤ {max_css}、JS ≤ {max_js}）"
        )
    if not entries:
        warnings.append(f"构建目录为空：{dist}")

    return {
        "dist": str(dist),
        "total_files": total_files,
        "total_bytes": total_bytes,
        "types": [type_stats[key] for key in CATEGORY_ORDER],
        "compressible": compressible,
        "html_average_bytes": html_average,
        "largest": largest,
        "headers": {
            "found": headers_found,
            "immutable_rules": immutable_rules,
            "fingerprinted_assets": fingerprinted,
            "uncovered": uncovered,
            "long_cache_seconds": LONG_CACHE_SECONDS,
        },
        "pages": {
            "checked": len(page_rows),
            "threshold": {"css": max_css, "js": max_js},
            "max_css": max((row["css"] for row in page_rows), default=0),
            "max_js": max((row["js"] for row in page_rows), default=0),
            "over_threshold": over_threshold,
            "items": page_rows,
        },
        "warnings": warnings,
    }


def print_human(report: dict) -> None:
    print(f"构建产物性能审计：{report['dist']}")
    print(
        f"文件总数：{report['total_files']}，总字节：{report['total_bytes']:,} B"
        f"（{human_size(report['total_bytes'])}）"
    )
    print(
        f"HTML 平均体积：{report['html_average_bytes']:,} B"
        f"（{human_size(report['html_average_bytes'])}）"
    )

    print()
    print("按类型：")
    for item in report["types"]:
        gz = item["gzip_bytes"]
        gz_text = f"gzip 估算 {gz:,} B（{human_size(gz)}）" if gz is not None else "gzip 不估算"
        print(
            f"  {item['label']}：文件 {item['files']} 个，原始 {item['bytes']:,} B"
            f"（{human_size(item['bytes'])}），{gz_text}"
        )
    compressible = report["compressible"]
    print(
        f"  HTML/CSS/JS 合计：文件 {compressible['files']} 个，原始 {compressible['bytes']:,} B，"
        f"gzip 后 {compressible['gzip_bytes']:,} B（{human_size(compressible['gzip_bytes'])}）"
    )

    print()
    print(f"最大的 {LARGEST_LIMIT} 个文件（不足 {LARGEST_LIMIT} 个则全部列出）：")
    if not report["largest"]:
        print("  （没有文件）")
    for index, item in enumerate(report["largest"], 1):
        print(
            f"  {index:>2}. {item['path']}  {item['bytes']:,} B（{human_size(item['bytes'])}）"
            f"  [{CATEGORY_LABELS[item['type']]}]"
        )

    print()
    print("缓存（_headers）：")
    headers = report["headers"]
    if not headers["found"]:
        print("  未找到 _headers，无法确认指纹资源的长缓存配置。")
    else:
        assets = headers["fingerprinted_assets"]
        covered = sum(1 for asset in assets if asset["covered"])
        print(f"  指纹 CSS/JS 长缓存覆盖：{covered}/{len(assets)}")
        rules = headers["immutable_rules"]
        print(f"  immutable 规则（{len(rules)} 条）：")
        if rules:
            for rule in rules:
                print(f"    - {rule['path']}：{rule['cache_control']}")
        else:
            print("    （无）")
        if headers["uncovered"]:
            print("  缺少长缓存的指纹资源：")
            for asset_path in headers["uncovered"]:
                print(f"    - {asset_path}")

    print()
    print("每页 CSS/JS 引用：")
    pages = report["pages"]
    print(
        f"  已检查 HTML 页面 {pages['checked']} 个；单页最多 CSS {pages['max_css']} 个、"
        f"JS {pages['max_js']} 个；阈值 CSS ≤ {pages['threshold']['css']}、"
        f"JS ≤ {pages['threshold']['js']}"
    )
    if pages["over_threshold"]:
        print("  超过阈值的页面：")
        for row in pages["over_threshold"]:
            print(f"    - {row['page']}：CSS {row['css']} 个，JS {row['js']} 个")
    else:
        print("  没有超过阈值的页面。")

    print()
    if report["warnings"]:
        print(f"提示（{len(report['warnings'])} 条，仅报告）：")
        for warning in report["warnings"]:
            print(f"  - {warning}")
    else:
        print("提示：无。")
    print("审计完成（只读，不影响退出码）。")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit_performance.py",
        description="构建产物体积与缓存审计：只读扫描 dist/，只报告、不阻断构建。",
    )
    parser.add_argument("dist", nargs="?", default=DEFAULT_DIST, help="构建产物目录，默认 dist")
    parser.add_argument("--json", action="store_true", help="输出机器可读的 JSON（stdout 只有 JSON）")
    parser.add_argument(
        "--max-css",
        type=int,
        default=DEFAULT_MAX_CSS,
        metavar="N",
        help=f"单页 CSS 引用数阈值，超过时提示，默认 {DEFAULT_MAX_CSS}",
    )
    parser.add_argument(
        "--max-js",
        type=int,
        default=DEFAULT_MAX_JS,
        metavar="N",
        help=f"单页 JS 引用数阈值，超过时提示，默认 {DEFAULT_MAX_JS}",
    )
    return parser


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
    root = Path(args.dist)
    if not root.is_dir():
        print(f"找不到构建目录：{root.resolve()}", file=sys.stderr)
        return 2
    try:
        report = analyze(root, max_css=args.max_css, max_js=args.max_js)
    except Exception as exc:  # 只报告：审计自身出错也不让构建失败
        message = f"审计过程中出现异常（仅报告，不影响构建）：{type(exc).__name__}: {exc}"
        print(message, file=sys.stderr)
        if args.json:
            print(json.dumps({"dist": str(root), "error": message}, ensure_ascii=False))
        return 0
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_human(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
