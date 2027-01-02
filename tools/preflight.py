#!/usr/bin/env python3
"""发布前检查命令行：读取一篇 Markdown 文章并打印检查结果。

用法::

    python tools/preflight.py posts/2027-01-02-example.md
    python tools/preflight.py path/to/article.md --json
    python tools/preflight.py article.md --base . --json
    python tools/preflight.py article.md --no-base     # 跳过链接/图片存在性检查

退出码：0 表示没有 error（可以有 warn/info）；1 表示存在 error；2 表示用法错误、
文件无法读取或缺少依赖。只读：不会修改文章，也不会写任何文件、不联网。

行号是「正文内行号」（从 1 开始，不含 front matter），与 ``preflight.run`` 的约定一致。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import preflight  # noqa: E402 - 需要先补上仓库根目录

DEFAULT_BASE = ROOT
DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[-_](.+)$")
HEADING_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)


def _bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "是"}
    return bool(value)


def _str_list(value: object) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[,，]", value) if part.strip()]
    if isinstance(value, (list, tuple)):
        return [str(part).strip() for part in value if str(part).strip()]
    return []


def _raw_list(value: object) -> list[str]:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(part).strip() for part in value if str(part).strip()]
    return []


def payload_from_markdown(path: Path) -> dict:
    """用 build.parse_front_matter（只读）把 Markdown 文件转成 preflight 的 payload。

    * 标题缺失时按 build.read_post 的习惯回退到正文里的一级标题；
    * 日期缺失时回退到文件名开头的 ``YYYY-MM-DD``；
    * summary / as_of / sources 等保持文件里的原始写法，交给 preflight 校验格式。
    """

    import build  # 只读复用：解析 front matter 与英文分隔标记

    raw = path.read_text(encoding="utf-8-sig")
    meta, body = build.parse_front_matter(raw)
    try:
        content, content_en = build.split_translation(body)
    except Exception:  # noqa: BLE001 - 多个英文分隔标记时保留全文，交给检查
        content, content_en = body, ""

    stem = path.stem
    match = DATE_PREFIX_RE.match(stem)
    date_value = str(meta.get("date") or "").strip()
    if not date_value and match:
        date_value = match.group(1)
    slug = str(meta.get("slug") or (match.group(2) if match else stem)).strip()

    title = str(meta.get("title") or "").strip()
    if not title:
        heading = HEADING_RE.search(content)
        if heading:
            title = heading.group(1).strip()

    sources_value = meta.get("sources")
    if isinstance(sources_value, dict):
        sources = [sources_value]
    else:
        sources = _raw_list(sources_value)
    revisions_value = meta.get("revisions")
    if isinstance(revisions_value, dict):
        revisions = [revisions_value]
    else:
        revisions = _raw_list(revisions_value)

    return {
        "title": title,
        "title_en": str(meta.get("title_en") or "").strip(),
        "summary": str(meta.get("summary") or "").strip(),
        "summary_en": str(meta.get("summary_en") or "").strip(),
        "content": content,
        "content_en": content_en,
        "slug": slug,
        "date": date_value,
        "section": str(meta.get("section") or "").strip(),
        "tags": _str_list(meta.get("tags")),
        "cover": str(meta.get("cover") or "").strip(),
        "draft": _bool(meta.get("draft")),
        "as_of": meta.get("as_of") or "",
        "series": str(meta.get("series") or "").strip(),
        "series_order": meta.get("series_order", 0),
        "sources": sources,
        "revisions": revisions,
    }


def _configure_stdio() -> None:
    """Windows 控制台默认编码常是 cp1252/cp936，统一成 UTF-8 避免中文输出报错。"""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="preflight.py",
        description="发布前检查：读取 Markdown 文章并报告缺失项、失效链接、公式与隐私风险。",
    )
    parser.add_argument("file", help="Markdown 文章路径")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出（summary + issues）")
    parser.add_argument("--base", default=None, help="站点根目录（含 posts/、static/、dist/）；默认仓库根目录")
    parser.add_argument("--no-base", action="store_true", help="不检查链接与图片是否存在（等价于 base=None）")
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse 用法错误时返回 2
        return int(exc.code or 0)

    path = Path(args.file)
    try:
        if not path.is_file():
            print(f"找不到文章文件：{path}", file=sys.stderr)
            return 2
    except OSError as exc:
        print(f"无法访问文章文件：{path}（{exc}）", file=sys.stderr)
        return 2

    try:
        payload = payload_from_markdown(path)
    except UnicodeDecodeError:
        print(f"文章不是 UTF-8 编码，无法读取：{path}", file=sys.stderr)
        return 2
    except SystemExit:
        print("无法导入 build.py：缺少 markdown 依赖？请先运行 python -m pip install -r requirements.txt", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - 读取/解析失败属于用法错误
        print(f"读取文章失败：{path}（{type(exc).__name__}: {exc}）", file=sys.stderr)
        return 2

    if args.no_base:
        base = None
    elif args.base:
        base = Path(args.base)
    else:
        base = DEFAULT_BASE

    try:
        issues = preflight.run(payload, base=base)
    except Exception as exc:  # noqa: BLE001 - preflight.run 理论上不抛错，这里再兜一层
        print(f"检查过程出现异常：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    counts = preflight.summarize(issues)
    if args.json:
        print(json.dumps({"summary": counts, "issues": issues}, ensure_ascii=False, indent=2))
    else:
        print(preflight.to_text(issues))
    return 1 if counts["errors"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
