"""公开产物隐私/安全审计：只读扫描 dist/，查找私稿、原始数据、凭据与位置隐私泄漏。

只读、不联网、不写仓库；只用标准库，Pillow 仅在检查图片 EXIF GPS 时可选使用。
本工具不参与页面生成，供本机验收与 GitHub Actions 在构建之后运行。

检查项（每条发现为 ``{level, code, path, message}``）：

* ``private-file``：dist 中出现草稿/私稿/私有文件，如 ``.studio-state``、``Manuscripts``、
  ``history/`` 目录、``queue.json``、``pending.json``、``withdrawn.json``、``*.enbx``、
  ``*.bak``、``.env``、``github-recovery-codes``、``secrets``、``*.pem``、``*.key``；
* ``dotfile``：文件名或目录名以 ``.`` 开头的可疑隐藏项（``.nojekyll`` 除外）；
* ``raw-data``：dist 中出现 ``.csv`` / ``.tsv`` / ``.xlsx`` / ``.parquet`` 原始数据文件；
* ``credential``：文本文件（html/js/css/json/xml/txt/svg）中出现明显凭据模式；
  报告只给出脱敏后的前 4 后 2 字符，绝不打印完整匹配；
* ``gps-html``：HTML 中出现 ``data-gps``、``gps:`` 坐标、``geo:`` 坐标链接或结构化的
  ``latitude`` / ``longitude`` 数值（error）；仅出现 ``latitude`` / ``longitude`` 字样或
  无坐标的 ``gps:`` / ``geo:`` 字段时只给 warn，避免把正常文章文案误判为坐标；
* ``gps-exif``：``dist/static/images`` 下 JPEG/PNG 的 EXIF 含 GPS 标签（0x8825）时 warn
  （不打印坐标、不阻断；已知旧图可能带 GPS）；
* ``draft-title``：传 ``--drafts`` 时读取仓库 ``posts/`` 中 ``draft: true`` 的标题，若出现在
  dist 的 HTML 中则报 error（标题在输出里脱敏）；没有草稿则跳过；
* ``private-path``：文本中出现 ``C:\\Users\\``、``/Users/``、``%LOCALAPPDATA%``、
  ``%USERPROFILE%``、``OneDrive`` 等本机绝对路径痕迹时 warn（不打印具体路径）。

用法（在仓库根目录）：

    python tools/check_public_assets.py                 # 默认扫描 dist/
    python tools/check_public_assets.py dist
    python tools/check_public_assets.py dist --json     # stdout 只有 JSON
    python tools/check_public_assets.py dist --drafts   # 额外检查 posts/ 中草稿标题泄漏
    python tools/check_public_assets.py dist --drafts --posts-dir 其他目录

退出码：没有 error 为 0（warn 不阻断）；至少一个 error 为 1；构建目录不存在或参数错误为 2。
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

try:  # Pillow 只是可选的图片 EXIF 检查依赖；缺失时跳过并注明，不算失败。
    from PIL import Image
except Exception:  # pragma: no cover - 取决于运行环境
    Image = None  # type: ignore[assignment]

DEFAULT_DIST = "dist"
DEFAULT_POSTS_DIR = "posts"
REPO_ROOT = Path(__file__).resolve().parents[1]

# 文本文件：凭据与本机路径扫描范围（SVG 也是 XML 文本，一并扫描）。
TEXT_SUFFIXES = frozenset(
    {".html", ".htm", ".js", ".mjs", ".cjs", ".css", ".json", ".xml", ".txt", ".svg"}
)
HTML_SUFFIXES = frozenset({".html", ".htm"})
IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png"})
# 没有扩展名、但属于纯文本的构建配置。
TEXT_NAMES = frozenset({"_headers", "_redirects"})

RAW_DATA_SUFFIXES = frozenset({".csv", ".tsv", ".xlsx", ".parquet"})
# 构建产物里唯一允许的隐藏文件：GitHub Pages 用它关闭 Jekyll。
ALLOWED_DOTFILES = frozenset({".nojekyll"})
IMAGE_DIR_PARTS = ("static", "images")

# 草稿标题太短（如两个字）容易和正常文案撞车，只检查达到最小长度的标题。
MIN_DRAFT_TITLE_LENGTH = 4
DRAFT_TRUE_VALUES = frozenset({"true", "yes", "on", "1"})

MAX_PRINT_FINDINGS = 200

# ---- 私有文件/目录规则 ------------------------------------------------------

PRIVATE_EXACT_NAMES = frozenset(
    {
        "manuscripts",
        "queue.json",
        "pending.json",
        "withdrawn.json",
        ".env",
        ".studio-state",
        "github-recovery-codes",
    }
)
PRIVATE_SUFFIXES = frozenset({".enbx", ".bak", ".pem", ".key"})
SECRETS_NAME_RE = re.compile(r"(^|[-_.])secrets([-_.]|$)")
MANUSCRIPTS_NAME_RE = re.compile(r"(^|[-_.])manuscripts([-_.]|$)")

# ---- 凭据模式 ---------------------------------------------------------------


def _looks_like_sk_key(token: str) -> bool:
    """``sk-`` 长串的二次判断，避免把 CSS 类名等普通标识符当成密钥。

    OpenAI / Anthropic 等密钥通常同时含数字与大写字母，或带已知前缀；像
    ``sk-skeleton-loading-placeholder-2026`` 这种全小写类名不报。
    """

    if not any(ch.isdigit() for ch in token):
        return False
    if token.startswith(("sk-proj-", "sk-ant-", "sk-svcacct-", "sk-admin-")):
        return True
    return any(ch.isupper() for ch in token)


@dataclass(frozen=True)
class CredentialRule:
    """一条凭据模式：``label`` 写进报告，``sample`` 为 False 时只报告命中次数。"""

    label: str
    regex: re.Pattern[str]
    group: int = 0
    sample: bool = True
    accept: Callable[[str], bool] | None = None


CREDENTIAL_RULES: tuple[CredentialRule, ...] = (
    CredentialRule("COMMENTS_ADMIN_TOKEN 赋值", re.compile(r"COMMENTS_ADMIN_TOKEN\s*="), sample=False),
    CredentialRule("COMMENTS_IP_SALT 赋值", re.compile(r"COMMENTS_IP_SALT\s*="), sample=False),
    CredentialRule("GitHub 个人访问令牌 ghp_", re.compile(r"ghp_[A-Za-z0-9]{20,}")),
    CredentialRule("GitHub 细粒度令牌 github_pat_", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    CredentialRule("AWS Access Key ID（AKIA）", re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}")),
    CredentialRule("PEM 私钥", re.compile(r"BEGIN [A-Z0-9 ]*PRIVATE KEY")),
    CredentialRule(
        "sk- 密钥",
        re.compile(r"(?<![A-Za-z0-9_])sk-[A-Za-z0-9_-]{20,}"),
        accept=_looks_like_sk_key,
    ),
    CredentialRule(
        "password= 明文口令",
        re.compile(r"\bpassword\s*=\s*[\"']?([^\s\"'<>]{4,})", re.I),
        group=1,
    ),
)

# ---- 本机绝对路径模式（只 warn，不打印具体路径） ------------------------------

PRIVATE_PATH_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Windows 用户目录", re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+", re.I)),
    ("macOS 用户目录", re.compile(r"(?<![\w.])/Users/")),
    ("%LOCALAPPDATA%", re.compile(r"%LOCALAPPDATA%", re.I)),
    ("%USERPROFILE%", re.compile(r"%USERPROFILE%", re.I)),
    ("OneDrive 本机路径", re.compile(r"OneDrive", re.I)),
)

# ---- HTML 位置隐私模式 -------------------------------------------------------

# 明确的坐标数据：error。坐标值只用于判断，不写入报告。
LOCATION_ERROR_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("data-gps 属性", re.compile(r"\bdata-gps\b", re.I)),
    (
        "gps: 坐标值",
        # 只把带小数点的数值当成坐标（``gps: 37.7749``），避免把「GPS: 2027 年」这类
        # 普通文案误判为坐标；前面不能是字母/数字/连字符，``data-gps="..."`` 由
        # data-gps 规则单独报告，不重复计数。
        re.compile(r"(?<![A-Za-z0-9_-])gps\b[\"']?\s*[:=]\s*[\"']?\s*-?\d{1,3}\.\d+", re.I),
    ),
    (
        "geo: 坐标链接",
        re.compile(r"(?<![A-Za-z0-9_-])geo:\s*-?\d{1,3}(?:\.\d+)?\s*,\s*-?\d{1,3}(?:\.\d+)?", re.I),
    ),
    (
        "latitude/longitude 数值",
        re.compile(
            r"[\"']?(?:latitude|longitude)[\"']?\s*[:=]\s*[\"']?\s*-?\d{1,3}(?:\.\d+)?",
            re.I,
        ),
    ),
)

# 只有字样、没有结构化数值：warn，交给人工确认是否为正常文案。
LOCATION_WARN_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("gps: 字段", re.compile(r"(?<![A-Za-z0-9_-])gps\b[\"']?\s*:", re.I)),
    ("geo: 字段/链接", re.compile(r"(?<![A-Za-z0-9_-])geo\b[\"']?\s*:", re.I)),
    ("latitude/longitude 字样", re.compile(r"\b(?:latitude|longitude)\b", re.I)),
)


# ---- 小工具 -----------------------------------------------------------------


def mask_secret(value: str) -> str:
    """凭据脱敏：保留前 4 后 2；过短的值整体隐藏，绝不输出完整匹配。"""

    if len(value) <= 8:
        return "***"
    return f"{value[:4]}***{value[-2:]}"


def mask_draft_title(title: str) -> str:
    """草稿标题脱敏：只保留开头两个字与总长度。"""

    return f"{title[:2]}…（共 {len(title)} 字）"


def classify_name(name: str, *, is_dir: bool) -> tuple[str, str] | None:
    """判断一个文件/目录名是否命中私有规则，返回 ``(code, 原因)``。"""

    lower = name.casefold()
    if lower == "history" and is_dir:
        return "private-file", "私有历史目录 history/"
    if lower in PRIVATE_EXACT_NAMES:
        return "private-file", f"私有文件/目录 {name}"
    if lower.startswith(".env."):
        return "private-file", f"环境变量文件 {name}"
    if "recovery-codes" in lower:
        return "private-file", "GitHub 恢复码文件"
    if SECRETS_NAME_RE.search(lower):
        return "private-file", f"疑似密钥/凭据文件 {name}"
    if MANUSCRIPTS_NAME_RE.search(lower):
        return "private-file", f"私稿文件/目录 {name}"
    suffix = Path(lower).suffix
    if suffix in PRIVATE_SUFFIXES:
        return "private-file", f"私有/备份扩展名 {suffix}"
    if name.startswith(".") and name not in ALLOWED_DOTFILES:
        return "dotfile", f"可疑隐藏文件/目录 {name}"
    return None


def parse_front_matter(text: str) -> dict[str, str]:
    """极简 YAML 头解析：只取顶层 ``key: value``，够判断 ``draft`` 与 ``title``。"""

    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    result: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() in ("---", "..."):
            break
        if ":" not in line or line[:1].isspace():
            continue
        key, _, value = line.partition(":")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result.setdefault(key.strip().casefold(), value)
    return result


def load_draft_titles(posts_dir: Path) -> list[str]:
    """读取 ``posts/`` 中 ``draft: true`` 文章的标题；目录不存在或没有草稿时返回空表。"""

    if not posts_dir.is_dir():
        return []
    titles: list[str] = []
    for path in sorted(posts_dir.rglob("*.md")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        meta = parse_front_matter(text)
        # 允许行尾注释：draft: true # 未完成
        flag = meta.get("draft", "").split("#", 1)[0].strip().casefold()
        if flag not in DRAFT_TRUE_VALUES:
            continue
        title = meta.get("title", "").strip()
        if len(title) >= MIN_DRAFT_TITLE_LENGTH and title not in titles:
            titles.append(title)
    return titles


def image_has_gps(path: Path) -> bool | None:
    """读取图片 EXIF 的 GPS IFD（0x8825）：True=含 GPS，False=不含，None=读不了。"""

    if Image is None:
        return None
    try:
        with Image.open(path) as image:
            exif = image.getexif()
            gps = exif.get(0x8825)
            if not gps and hasattr(exif, "get_ifd"):
                try:
                    gps = exif.get_ifd(0x8825)
                except Exception:
                    gps = None
            return bool(gps)
    except Exception:
        return None


# ---- 审计主体 ---------------------------------------------------------------


def audit(root: Path, *, draft_titles: Sequence[str] = ()) -> dict:
    """只读扫描 ``root``，返回报告字典；不修改任何文件。"""

    findings: list[dict[str, str]] = []

    def add(level: str, code: str, path: str, message: str) -> None:
        findings.append({"level": level, "code": code, "path": path, "message": message})

    files: list[Path] = []
    text_files = 0
    html_files = 0
    images_checked = 0
    images_unreadable = 0
    pillow_available = Image is not None
    titles = [title for title in draft_titles if title]

    for current, dirnames, filenames in os.walk(root):
        current_path = Path(current)
        dirnames.sort()
        filenames.sort()

        kept_dirs: list[str] = []
        for name in dirnames:
            path = current_path / name
            rel = path.relative_to(root).as_posix()
            hit = classify_name(name, is_dir=True)
            if hit is not None:
                code, reason = hit
                # 命中目录后整棵剪掉：里面的每个文件都已被这条发现覆盖。
                add("error", code, rel, f"构建产物中不应出现私有/隐藏内容：{reason}")
                continue
            kept_dirs.append(name)
        dirnames[:] = kept_dirs

        for name in filenames:
            path = current_path / name
            rel = path.relative_to(root).as_posix()
            files.append(path)

            hit = classify_name(name, is_dir=False)
            if hit is not None:
                code, reason = hit
                add("error", code, rel, f"构建产物中不应出现私有/隐藏内容：{reason}")

            suffix = path.suffix.casefold()
            if suffix in RAW_DATA_SUFFIXES:
                add(
                    "error",
                    "raw-data",
                    rel,
                    f"构建产物中不应包含原始数据文件（{suffix}）；研究快照等只应留在仓库",
                )

            is_text = suffix in TEXT_SUFFIXES or name in TEXT_NAMES
            if not is_text:
                # 图片 EXIF GPS：只查 dist/static/images 下的 JPEG/PNG，命中只 warn。
                parts = path.relative_to(root).parts
                if (
                    pillow_available
                    and suffix in IMAGE_SUFFIXES
                    and len(parts) >= 3
                    and parts[:2] == IMAGE_DIR_PARTS
                ):
                    images_checked += 1
                    has_gps = image_has_gps(path)
                    if has_gps is None:
                        images_unreadable += 1
                    elif has_gps:
                        add(
                            "warn",
                            "gps-exif",
                            rel,
                            "图片 EXIF 含 GPS 定位标签（0x8825），坐标已省略；"
                            "建议发布前移除定位信息（旧图按警告处理，不阻断）",
                        )
                continue

            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            text_files += 1
            is_html = suffix in HTML_SUFFIXES
            if is_html:
                html_files += 1

            # 1) 凭据模式：命中即 error，报告只给脱敏样本。
            for rule in CREDENTIAL_RULES:
                hits = []
                for match in rule.regex.finditer(text):
                    raw = match.group(rule.group)
                    if rule.accept is not None and not rule.accept(raw):
                        continue
                    hits.append(raw)
                if not hits:
                    continue
                if rule.sample:
                    detail = f"{mask_secret(hits[0])}（已脱敏，命中 {len(hits)} 处）"
                else:
                    detail = f"命中 {len(hits)} 处，具体值已省略"
                add("error", "credential", rel, f"疑似凭据（{rule.label}）：{detail}")

            # 2) 本机绝对路径：warn，不打印具体路径。
            for label, regex in PRIVATE_PATH_RULES:
                if regex.search(text):
                    add(
                        "warn",
                        "private-path",
                        rel,
                        f"疑似本机绝对路径（{label}）：具体内容已省略，请确认不是构建环境残留",
                    )

            if is_html:
                # 3) HTML 位置隐私：明确坐标 error；仅有字样 warn。
                location_error = False
                for label, regex in LOCATION_ERROR_RULES:
                    if regex.search(text):
                        location_error = True
                        add(
                            "error",
                            "gps-html",
                            rel,
                            f"HTML 中发现疑似位置数据（{label}）：具体坐标已省略，请移除后再发布",
                        )
                if not location_error:
                    for label, regex in LOCATION_WARN_RULES:
                        if regex.search(text):
                            add(
                                "warn",
                                "gps-html",
                                rel,
                                f"HTML 中出现位置相关字样（{label}）：请确认不是坐标数据",
                            )

                # 4) 草稿标题泄漏：error，标题脱敏。
                if titles:
                    leaked = [
                        title
                        for title in titles
                        if title in text
                        or html.escape(title) in text
                        or html.escape(title, quote=False) in text
                    ]
                    if leaked:
                        add(
                            "error",
                            "draft-title",
                            rel,
                            f"HTML 中出现草稿标题（已脱敏）：{mask_draft_title(leaked[0])}；"
                            f"共命中 {len(leaked)} 篇草稿",
                        )

    findings.sort(key=lambda item: (0 if item["level"] == "error" else 1, item["path"], item["code"], item["message"]))

    errors = sum(1 for item in findings if item["level"] == "error")
    warnings = sum(1 for item in findings if item["level"] == "warn")

    by_code: dict[str, dict[str, int]] = {}
    for item in findings:
        bucket = by_code.setdefault(item["code"], {"error": 0, "warn": 0})
        bucket[item["level"]] += 1

    return {
        "dist": str(root),
        "ok": errors == 0,
        "scanned_files": len(files),
        "text_files": text_files,
        "html_files": html_files,
        "images_checked": images_checked,
        "images_unreadable": images_unreadable,
        "exif_check": "enabled" if pillow_available else "skipped-pillow-missing",
        "drafts_checked": len(titles),
        "errors": errors,
        "warnings": warnings,
        "by_code": dict(sorted(by_code.items())),
        "findings": findings,
    }


# ---- 输出 -------------------------------------------------------------------


def format_by_code(report: dict) -> str:
    """把 ``by_code`` 拼成一行可读文本。"""

    if not report["by_code"]:
        return "无"
    parts: list[str] = []
    for code, counts in report["by_code"].items():
        bits = []
        if counts["error"]:
            bits.append(f"错误 {counts['error']}")
        if counts["warn"]:
            bits.append(f"警告 {counts['warn']}")
        parts.append(f"{code}（{'，'.join(bits)}）")
    return "、".join(parts)


def print_human(report: dict) -> None:
    exif = "已检查" if report["exif_check"] == "enabled" else "跳过（未安装 Pillow）"
    print(f"公开产物隐私/安全审计：{report['dist']}")
    print(
        f"扫描文件 {report['scanned_files']} 个"
        f"（文本 {report['text_files']}，HTML {report['html_files']}，"
        f"图片 EXIF {report['images_checked']}；草稿 {report['drafts_checked']} 篇；EXIF {exif}）"
    )
    if report["images_unreadable"]:
        print(f"提示：{report['images_unreadable']} 张图片无法读取 EXIF，已跳过。")
    print(f"错误 {report['errors']} 个，警告 {report['warnings']} 个")
    print(f"按 code 计数：{format_by_code(report)}")
    findings = report["findings"]
    if findings:
        print(f"发现明细（共 {len(findings)} 条）：")
        for item in findings[:MAX_PRINT_FINDINGS]:
            print(f"  [{item['level']}] {item['code']} {item['path']}：{item['message']}")
        if len(findings) > MAX_PRINT_FINDINGS:
            print(f"  ……其余 {len(findings) - MAX_PRINT_FINDINGS} 条请用 --json 查看")
    if report["errors"]:
        print("审计未通过：发现阻断问题（error）。")
    elif report["warnings"]:
        print("审计通过：未发现阻断问题；有警告，请人工确认。")
    else:
        print("审计通过：未发现隐私/安全问题。")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_public_assets.py",
        description="公开产物隐私/安全审计：只读扫描 dist/，检查私稿、原始数据、凭据与位置隐私泄漏。",
    )
    parser.add_argument("dist", nargs="?", default=DEFAULT_DIST, help="构建产物目录，默认 dist")
    parser.add_argument("--json", action="store_true", help="输出机器可读的 JSON（stdout 只有 JSON）")
    parser.add_argument(
        "--drafts",
        action="store_true",
        help="读取 posts/ 中 draft: true 的标题，检查 dist HTML 是否泄漏草稿标题；没有草稿则跳过",
    )
    parser.add_argument(
        "--posts-dir",
        default=None,
        metavar="DIR",
        help=f"草稿来源目录（仅配合 --drafts），默认仓库根目录下的 {DEFAULT_POSTS_DIR}/",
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
        message = f"找不到构建目录：{root.resolve()}"
        if args.json:
            print(json.dumps({"dist": str(root), "error": message}, ensure_ascii=False))
        else:
            print(message, file=sys.stderr)
        return 2

    draft_titles: list[str] = []
    if args.drafts:
        posts_dir = Path(args.posts_dir) if args.posts_dir else REPO_ROOT / DEFAULT_POSTS_DIR
        draft_titles = load_draft_titles(posts_dir)

    report = audit(root, draft_titles=draft_titles)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_human(report)
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
