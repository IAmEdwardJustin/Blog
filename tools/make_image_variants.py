"""生成网页用的 WebP 多尺寸变体。

这是**开发者本机工具**，不属于构建流程：`build.py` 只做「探测已有变体」，
因此 `requirements.txt` 仍然只有 markdown，Cloudflare Pages 构建也不需要
Pillow。只有当作者新增或替换了原图、希望生成更小的派生文件时才运行它。

约定
----
- 变体文件名：``<原文件名去扩展名>-w<宽度>.webp``，与原图同目录。
- 只为 git 已跟踪的图片生成，避免给未跟踪的个人文件凭空造出新文件。
- 原图保持不动，作为 ``<img>`` 的兜底来源。

用法
----
    python tools/make_image_variants.py            # 生成缺失/过期的变体
    python tools/make_image_variants.py --dry-run  # 只看会做什么
    python tools/make_image_variants.py --widths 480,960,1440
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMAGES = ROOT / "static" / "images"
DEFAULT_WIDTHS = (480, 960, 1440)
QUALITY = 82
# 太小的图（图标、装饰线）不值得再派生。
MIN_SOURCE_BYTES = 24 * 1024
RENDERABLE_SUFFIXES = {".jpg", ".jpeg", ".png"}
SOURCE_SUFFIXES = (".jpg", ".jpeg", ".png")


def tracked_images() -> set[str]:
    """返回 git 已跟踪的图片相对路径，git 不可用时退回全部图片。"""

    try:
        result = subprocess.run(
            ["git", "ls-files", "-z", "--", "static/images"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return set()
    return {item for item in result.stdout.decode("utf-8").split("\0") if item}


def plan(widths: tuple[int, ...], tracked: set[str]) -> list[tuple[Path, int, Path]]:
    jobs: list[tuple[Path, int, Path]] = []
    for source in sorted(IMAGES.iterdir()):
        if not source.is_file() or source.suffix.lower() not in RENDERABLE_SUFFIXES:
            continue
        if source.stat().st_size < MIN_SOURCE_BYTES:
            continue
        relative = source.relative_to(ROOT).as_posix()
        if tracked and relative not in tracked:
            continue
        for width in widths:
            target = source.with_name(f"{source.stem}-w{width}.webp")
            jobs.append((source, width, target))
    return jobs


def variants_current(source: Path, target: Path) -> bool:
    return target.exists() and target.stat().st_mtime >= source.stat().st_mtime


def utf8_console() -> None:
    """Windows 控制台默认编码可能无法输出中文。"""

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 static/images 的 WebP 多尺寸变体")
    parser.add_argument("--dry-run", action="store_true", help="只报告计划，不写文件")
    parser.add_argument(
        "--widths",
        default=",".join(str(width) for width in DEFAULT_WIDTHS),
        help="目标宽度，逗号分隔；超过原图宽度的会被跳过",
    )
    args = parser.parse_args(argv)
    utf8_console()

    try:
        from PIL import Image
    except ImportError:
        print("缺少 Pillow。这是本机开发工具，请先 pip install pillow 再运行。", file=sys.stderr)
        return 2

    widths = tuple(sorted({int(value) for value in args.widths.split(",") if value.strip()}))
    if not widths:
        print("没有可用的宽度。", file=sys.stderr)
        return 2
    if not IMAGES.is_dir():
        print(f"找不到图片目录：{IMAGES}", file=sys.stderr)
        return 2

    tracked = tracked_images()
    jobs = plan(widths, tracked)
    written = skipped = 0
    for source, width, target in jobs:
        if variants_current(source, target):
            skipped += 1
            continue
        with Image.open(source) as image:
            source_width = image.width
            if width >= source_width:
                continue
            height = max(1, round(image.height * width / source_width))
            has_alpha = image.mode in ("RGBA", "LA", "P")
            resized = image.convert("RGBA" if has_alpha else "RGB").resize(
                (width, height), Image.LANCZOS
            )
        if args.dry_run:
            print(f"[计划] {target.name}  {width}x{height}")
            written += 1
            continue
        resized.save(target, "WEBP", quality=QUALITY, method=6)
        written += 1
        print(f"[写入] {target.name}  {width}x{height}  {target.stat().st_size // 1024} KB")

    # 原图被替换成别的尺寸后，旧的孤儿变体不必继续留着。
    for orphan in sorted(IMAGES.glob("*-w*.webp")):
        stem, _, tail = orphan.stem.rpartition("-w")
        if not stem or not tail.isdigit():
            continue
        if any((IMAGES / f"{stem}{suffix}").exists() for suffix in SOURCE_SUFFIXES):
            continue
        if args.dry_run:
            print(f"[计划删除孤儿变体] {orphan.name}")
        else:
            orphan.unlink()
            print(f"[删除孤儿变体] {orphan.name}")

    print()
    print(f"完成：写入 {written}，已是最新跳过 {skipped}，宽度 {', '.join(map(str, widths))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
