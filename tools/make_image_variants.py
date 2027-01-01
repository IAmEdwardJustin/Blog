"""生成网页用的 WebP / AVIF 多尺寸变体。

这是**开发者本机工具**，不属于构建流程：`build.py` 只做「探测已有变体」，
因此 `requirements.txt` 仍然只有 markdown，Cloudflare Pages 构建也不需要
Pillow。只有当作者新增或替换了原图、希望生成更小的派生文件时才运行它。

约定
----
- 变体文件名：``<原文件名去扩展名>-w<宽度>.webp`` 与 ``-w<宽度>.avif``，与原图同目录。
- 只为 git 已跟踪的图片生成，避免给未跟踪的个人文件凭空造出新文件。
- 原图保持不动，作为 ``<img>`` 的兜底来源。
- AVIF 依赖 Pillow 的 AVIF 插件；本机不支持时只跳过 AVIF，WebP 照常生成。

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
AVIF_QUALITY = 60
# 太小的图（图标、装饰线）不值得再派生。
MIN_SOURCE_BYTES = 24 * 1024
RENDERABLE_SUFFIXES = {".jpg", ".jpeg", ".png"}
SOURCE_SUFFIXES = (".jpg", ".jpeg", ".png")
VARIANT_SUFFIXES = (".webp", ".avif")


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


def plan(widths: tuple[int, ...], tracked: set[str]) -> list[tuple[Path, int]]:
    """返回待生成的 (原图, 目标宽度)；具体格式在写入阶段展开。"""

    jobs: list[tuple[Path, int]] = []
    for source in sorted(IMAGES.iterdir()):
        if not source.is_file() or source.suffix.lower() not in RENDERABLE_SUFFIXES:
            continue
        if source.stat().st_size < MIN_SOURCE_BYTES:
            continue
        relative = source.relative_to(ROOT).as_posix()
        if tracked and relative not in tracked:
            continue
        for width in widths:
            jobs.append((source, width))
    return jobs


def variant_path(source: Path, width: int, suffix: str) -> Path:
    return source.with_name(f"{source.stem}-w{width}{suffix}")


def variants_current(source: Path, target: Path) -> bool:
    return target.exists() and target.stat().st_mtime >= source.stat().st_mtime


def avif_available() -> bool:
    """Pillow 是否编译了 AVIF 支持；不可用时只生成 WebP。"""

    try:
        from PIL import features
    except ImportError:
        return False
    try:
        return bool(features.check("avif"))
    except Exception:  # 插件异常一律按「不支持」处理，不影响 WebP
        return False


def utf8_console() -> None:
    """Windows 控制台默认编码可能无法输出中文。"""

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 static/images 的 WebP / AVIF 多尺寸变体")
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

    formats = list(VARIANT_SUFFIXES)
    if not avif_available():
        formats.remove(".avif")
        print("提示：本机 Pillow 没有 AVIF 支持，本次只生成 WebP。", file=sys.stderr)

    tracked = tracked_images()
    jobs = plan(widths, tracked)
    written = skipped = avif_failed = 0
    for source, width in jobs:
        pending = [
            (suffix, variant_path(source, width, suffix))
            for suffix in formats
            if not variants_current(source, variant_path(source, width, suffix))
        ]
        if not pending:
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
            for _, target in pending:
                print(f"[计划] {target.name}  {width}x{height}")
            written += len(pending)
            continue
        for suffix, target in pending:
            if suffix == ".avif":
                # AVIF 编码失败只跳过这一个文件，WebP 与其它变体继续生成。
                try:
                    resized.save(target, "AVIF", quality=AVIF_QUALITY)
                except Exception as exc:
                    avif_failed += 1
                    print(f"[跳过] {target.name}  AVIF 编码失败：{exc}", file=sys.stderr)
                    if target.exists():
                        target.unlink()
                    continue
            else:
                resized.save(target, "WEBP", quality=QUALITY, method=6)
            written += 1
            print(f"[写入] {target.name}  {width}x{height}  {target.stat().st_size // 1024} KB")

    # 原图被替换成别的尺寸后，旧的孤儿变体不必继续留着。
    orphans = sorted(IMAGES.glob("*-w*.webp")) + sorted(IMAGES.glob("*-w*.avif"))
    for orphan in orphans:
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
    print(f"完成：写入 {written}，已是最新跳过 {skipped}，宽度 {', '.join(map(str, widths))}，"
          f"格式 {'、'.join(suffix.lstrip('.') for suffix in formats)}")
    if avif_failed:
        print(f"注意：{avif_failed} 个 AVIF 变体编码失败，已跳过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
