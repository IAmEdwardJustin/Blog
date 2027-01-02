"""V4.2 严格隐私边界审计（标准库 unittest；只读、不联网、不写仓库、不读真实私稿）。

审计两层边界：

A. 公开仓库内容：``posts/``、``static/``、``templates/``、``research/topics.json``、
   ``works.json``、``README.md``、``HANDOFF.md`` 以及 ``research/snapshots/``。
   - 文本不得出现 ``.studio-state``、私稿目录名 ``Manuscripts``、``.enbx``、
     ``github-recovery-codes``、凭据（``COMMENTS_ADMIN_TOKEN=`` 实际值、``ghp_``、
     ``github_pat_``、``AKIA``、``BEGIN … PRIVATE KEY``）、真实本机路径
     ``C:\\Users\\…``、GPS 字段（``data-gps``、``gps:`` 坐标、``latitude`` 数值）。
   - 公开内容目录不得出现原始数据文件（``.csv``/``.tsv``/``.xlsx``/``.parquet``）。
   - ``research/snapshots/`` 只允许 ``.gitkeep`` 或空目录；出现 ``.json`` 快照时提示
     需人工确认是否公开且不得含私稿/持仓，确认后登记到 ``PUBLIC_SNAPSHOT_ALLOWLIST``。

B. 构建产物 ``dist/``（存在时）：
   - 不得出现 ``.csv``/``.tsv``/``.xlsx``/``.parquet``、``.enbx``、``.studio-state``、
     ``Manuscripts``、``github-recovery-codes``、``research/snapshots``。
   - 所有文本（HTML/JS/CSS/XML/JSON/TXT/SVG/_headers/robots.txt 等）与 EPUB 内的
     文本条目同样做凭据、本机路径、GPS 扫描。
   - 草稿标题、草稿 slug、``revisions`` 中的 ``private`` 项不得出现在 dist 的 HTML、
     feed（含 ``rss/feed-full.xml`` 之类任意层级）、``search.*.js``、``sitemap.xml``
     与 EPUB 中。``posts/`` 里当前没有草稿/私有修订时，由 tempfile 样例验证探针逻辑
     本身有效。

每条规则都先在 tempfile 构造的正反样例上验证：样例命中对应规则；正常中文页面、
普通英文单词（如小写 ``manuscripts``、``latitude`` 字样、无数值的 ``gps:`` 说明、
占位符 ``COMMENTS_ADMIN_TOKEN=<你的令牌>``）不会误报。然后对真实仓库与 ``dist/``
做只读扫描。``dist/`` 不存在时相关用例 skip（CI 的单元测试在构建前运行，构建后另有
一步 ``python -m unittest tests.test_v41_build_contract tests.test_v42_security -v``）。
"""

from __future__ import annotations

import html
import re
import sys
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from revisions import parse_revisions  # noqa: E402

from tests.support import TempDirMixin  # noqa: E402

DIST = REPO_ROOT / "dist"
POSTS = REPO_ROOT / "posts"
RESEARCH_SNAPSHOTS = REPO_ROOT / "research" / "snapshots"

DIST_SKIP_REASON = (
    "dist/ 不存在：先运行 python build.py 再跑隐私边界审计"
    "（CI 的单元测试在构建之前，按设计跳过；构建后另有 dist 契约与安全步骤）"
)

# 公开仓库中参与扫描的目录与文件（只读；不扫 tests/tools/studio/ 等工程源码）。
PUBLIC_REPO_DIRS = ("posts", "static", "templates")
PUBLIC_REPO_FILES = (
    "README.md",
    "HANDOFF.md",
    "works.json",
    "research/topics.json",
)

# 公开仓库里按文本扫描的后缀；图片/字体/压缩包等二进制不按文本处理。
PUBLIC_TEXT_SUFFIXES = frozenset(
    {
        ".md",
        ".markdown",
        ".html",
        ".htm",
        ".js",
        ".mjs",
        ".cjs",
        ".css",
        ".json",
        ".xml",
        ".txt",
        ".svg",
        ".yml",
        ".yaml",
    }
)

# dist 里按文本扫描的后缀与无扩展名文本文件。
DIST_TEXT_SUFFIXES = frozenset(
    {".html", ".htm", ".js", ".mjs", ".cjs", ".css", ".json", ".xml", ".txt", ".svg"}
)
DIST_TEXT_NAMES = frozenset({"_headers", "_redirects", "robots.txt", ".nojekyll"})

# 原始数据文件：不得进入公开内容目录与 dist。
RAW_DATA_SUFFIXES = frozenset({".csv", ".tsv", ".xlsx", ".parquet"})

# EPUB 内按文本扫描的条目后缀。
EPUB_TEXT_SUFFIXES = frozenset(
    {".xhtml", ".html", ".htm", ".xml", ".opf", ".ncx", ".css", ".svg", ".js", ".json", ".txt"}
)

# 过短标题/摘要容易与正常文案撞车，只把达到最小长度的内容当作探针。
DRAFT_MIN_TITLE = 4
REVISION_MIN_SUMMARY = 4

# 经人工确认可以公开的示例快照（相对 research/snapshots 的 POSIX 路径）。
# 默认为空：当前公开仓库的 research/snapshots/ 只有 .gitkeep。新增公开示例前，先确认
# 不含私稿、真实持仓或个人信息，再把相对路径登记到这里；未登记的 .json 快照一律报错。
PUBLIC_SNAPSHOT_ALLOWLIST: frozenset[str] = frozenset()

# ---- 文本规则 ---------------------------------------------------------------
# (规则 id, 报告用说明, 正则)。说明里绝不包含匹配到的凭据/坐标/路径原文。
TEXT_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "studio-state",
        ".studio-state（本机 Studio 私有状态目录名）",
        re.compile(r"\.studio-state", re.I),
    ),
    (
        "manuscripts-dir",
        "Manuscripts（本机私稿目录名）",
        re.compile(r"\bManuscripts\b"),
    ),
    (
        "enbx",
        ".enbx（私稿加密备份容器扩展名）",
        re.compile(r"\.enbx\b", re.I),
    ),
    (
        "recovery-codes",
        "github-recovery-codes（GitHub 恢复码文件）",
        re.compile(r"github-recovery-codes", re.I),
    ),
    (
        "ghp-token",
        "GitHub 个人访问令牌 ghp_…（值已省略）",
        re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    ),
    (
        "github-pat",
        "GitHub 细粒度令牌 github_pat_…（值已省略）",
        re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    ),
    (
        "aws-key",
        "AWS Access Key ID（AKIA…，值已省略）",
        re.compile(r"(?<![A-Za-z0-9])AKIA[0-9A-Z]{16}"),
    ),
    (
        "private-key",
        "PEM 私钥块（BEGIN … PRIVATE KEY）",
        re.compile(r"BEGIN [A-Z0-9 ]*PRIVATE KEY"),
    ),
    (
        "local-user-path",
        "本机绝对路径（C:\\Users\\…，具体路径已省略）",
        re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+", re.I),
    ),
    (
        "data-gps",
        "GPS 字段 data-gps",
        re.compile(r"\bdata-gps\b", re.I),
    ),
    (
        "gps-coordinates",
        "gps: 坐标值（数值已省略）",
        re.compile(
            r"(?<![A-Za-z0-9_-])gps\b[\"']?\s*[:=]\s*[\"']?\s*-?\d{1,3}\.\d+", re.I
        ),
    ),
    (
        "latitude-number",
        "latitude/longitude 数值（数值已省略）",
        re.compile(
            r"[\"']?(?:latitude|longitude)[\"']?\s*[:=]\s*[\"']?\s*-?\d{1,3}(?:\.\d+)?",
            re.I,
        ),
    ),
)

# 环境变量赋值：只有「看起来是实际值」才报；占位符（<你的令牌>、$VAR、*** 等）放行。
ENV_ASSIGN_RE = re.compile(
    r"\b(COMMENTS_ADMIN_TOKEN|COMMENTS_IP_SALT)\s*=\s*([^\s\"'`<>]+)"
)
PLACEHOLDER_PREFIXES = (
    "<",
    "&lt;",
    "&#",
    "&quot;",
    "{{",
    "$",
    "%",
    "***",
    "...",
    "…",
    "(",
    "（",
    "your",
    "xxx",
    "todo",
    "changeme",
    "placeholder",
)

# 私有修订探针里不允许出现的快照字段（公开示例快照也不得含私稿/持仓）。
SNAPSHOT_PRIVATE_RE = re.compile(
    r'"(?:private|holdings|positions|cost_basis|holdings_detail)"\s*:\s*(?:true|\{|\[)',
    re.I,
)

Finding = tuple[str, str, str]  # (规则 id, 位置, 说明)


# ---- 文本与探针 -------------------------------------------------------------


def mask_value(value: str, *, keep: int = 2) -> str:
    """脱敏：只保留开头少量字符与长度，报告/失败信息里绝不出现完整草稿或私稿文字。"""

    value = value.strip()
    if len(value) <= keep:
        return "…（已脱敏）"
    return f"{value[:keep]}…（共 {len(value)} 字，已脱敏）"


def _looks_placeholder(value: str) -> bool:
    lowered = value.strip().strip("\"'`").casefold()
    if not lowered:
        return True
    if lowered.startswith(PLACEHOLDER_PREFIXES):
        return True
    return set(lowered) <= {"*", "x", ".", "-", "_"}


def scan_text(text: str, where: str) -> list[Finding]:
    """扫描一段文本：私有路径名、凭据、本机路径、GPS 坐标。只报告规则与位置。"""

    findings: list[Finding] = []
    for rule_id, label, regex in TEXT_RULES:
        if regex.search(text):
            findings.append((rule_id, where, label))
    for match in ENV_ASSIGN_RE.finditer(text):
        name, value = match.group(1), match.group(2)
        if _looks_placeholder(value):
            continue
        findings.append(
            ("admin-token" if name == "COMMENTS_ADMIN_TOKEN" else "ip-salt", where, f"{name}=（实际值已省略）")
        )
    return findings


class PostProbes:
    """从 posts/ 提取的泄漏探针：草稿标题/slug 与 private 修订摘要。"""

    def __init__(self) -> None:
        self.draft_titles: list[str] = []
        self.draft_slugs: list[str] = []
        self.private_summaries: list[str] = []

    def empty(self) -> bool:
        return not (self.draft_titles or self.draft_slugs or self.private_summaries)


def _split_front_matter(text: str) -> tuple[dict[str, str], list[str]]:
    """极简 front matter 读取：顶层 ``key: value`` 与 ``revisions:`` 的 ``- item`` 列表。"""

    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, []
    meta: dict[str, str] = {}
    revision_items: list[str] = []
    current_key = ""
    for line in lines[1:]:
        if line.strip() in ("---", "..."):
            break
        if line[:1] and not line[:1].isspace() and ":" in line:
            key, _, value = line.partition(":")
            key = key.strip().casefold()
            value = value.strip()
            current_key = key
            if key == "revisions":
                if value:
                    revision_items.append(value)
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            meta.setdefault(key, value)
        elif current_key == "revisions" and line.strip().startswith("-"):
            item = line.strip()[1:].strip()
            if len(item) >= 2 and item[0] == item[-1] and item[0] in "\"'":
                item = item[1:-1]
            revision_items.append(item)
    return meta, revision_items


def _slug_from_path(path: Path) -> str:
    stem = path.stem
    match = re.match(r"^\d{4}-\d{2}-\d{2}-(.+)$", stem)
    return match.group(1) if match else stem


def collect_post_probes(posts_dir: Path | None) -> PostProbes:
    """只读读取 ``posts/*.md``：草稿（``draft: true``）与 ``revisions`` 中非公开项。"""

    probes = PostProbes()
    if posts_dir is None or not Path(posts_dir).is_dir():
        return probes
    for path in sorted(Path(posts_dir).rglob("*.md")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        meta, revision_items = _split_front_matter(text)
        title = meta.get("title", "").strip()
        draft_flag = meta.get("draft", "").split("#", 1)[0].strip().casefold()
        if draft_flag in {"true", "yes", "on", "1"}:
            if len(title) >= DRAFT_MIN_TITLE:
                probes.draft_titles.append(title)
            probes.draft_slugs.append(_slug_from_path(path))
        for entry in parse_revisions(revision_items):
            if entry["public"]:
                continue
            summary = str(entry.get("summary", "")).strip()
            if len(summary) >= REVISION_MIN_SUMMARY:
                probes.private_summaries.append(summary)
    return probes


def _variants(value: str) -> set[str]:
    """探针的原文、HTML 转义、URL 编码变体（标题/摘要在 HTML、XML、JSON 里的常见形态）。"""

    from urllib.parse import quote

    variants = {value, html.escape(value, quote=False), html.escape(value, quote=True)}
    quoted = quote(value, safe="")
    if quoted != value:
        variants.add(quoted)
    return {item for item in variants if item}


def probe_leaks(text: str, where: str, probes: PostProbes) -> list[Finding]:
    """检查一段输出文本是否泄漏草稿标题/slug 或 private 修订摘要。报告一律脱敏。"""

    findings: list[Finding] = []
    for title in probes.draft_titles:
        if any(variant in text for variant in _variants(title)):
            findings.append(("draft-title", where, f"疑似泄漏草稿标题（{mask_value(title)}）"))
    for summary in probes.private_summaries:
        if any(variant in text for variant in _variants(summary)):
            findings.append(
                ("private-revision", where, f"疑似泄漏私有修订摘要（{mask_value(summary)}）")
            )
    for slug in probes.draft_slugs:
        slug_path = re.compile(r"posts/" + re.escape(slug) + r"(?=[\"'<#?/&\s]|$)", re.I)
        # search.*.js 里是 JSON.parse("{\"slug\": \"…\"}")：引号前可能带反斜杠转义。
        key = re.compile(r'\\?"' + re.escape(slug) + r'\\?"\s*:')
        if slug_path.search(text) or key.search(text):
            findings.append(("draft-slug", where, f"疑似泄漏草稿地址或搜索键：posts/{slug}"))
    return findings


def format_findings(findings: list[Finding]) -> str:
    if not findings:
        return "  （无发现）"
    return "\n".join(f"  - [{rule}] {where}：{detail}" for rule, where, detail in findings)


# ---- 仓库公开内容扫描 ---------------------------------------------------------


def audit_snapshots(
    snapshots_root: Path, *, allowlist: frozenset[str] = PUBLIC_SNAPSHOT_ALLOWLIST
) -> list[Finding]:
    """``research/snapshots/`` 只允许 ``.gitkeep`` 或空目录；公开示例快照须人工确认。"""

    findings: list[Finding] = []
    snapshots_root = Path(snapshots_root)
    base = "research/snapshots"
    if not snapshots_root.is_dir():
        return [("snapshots-missing", base, "缺少 research/snapshots/ 目录（应保留空的 snapshots/.gitkeep）")]
    for path in sorted(snapshots_root.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(snapshots_root).as_posix()
        where = f"{base}/{rel}"
        if path.name == ".gitkeep":
            continue
        if rel not in allowlist:
            kind = "快照 JSON" if path.suffix.casefold() == ".json" else "文件"
            findings.append(
                (
                    "snapshot-unreviewed",
                    where,
                    f"{kind}出现在公开仓库：需人工确认是否公开且不含私稿/持仓；"
                    "确认后登记到 PUBLIC_SNAPSHOT_ALLOWLIST（当前应为空）",
                )
            )
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:  # pragma: no cover - 取决于文件系统
            findings.append(("snapshot-unreadable", where, f"无法读取：{exc}"))
            continue
        findings.extend(scan_text(text, where))
        if SNAPSHOT_PRIVATE_RE.search(text):
            findings.append(
                ("snapshot-private-marker", where, "公开示例快照含 private/持仓类字段，不得公开")
            )
    return findings


def audit_public_repo(repo_root: Path) -> list[Finding]:
    """只读扫描公开仓库内容与 ``research/snapshots/``。"""

    root = Path(repo_root)
    findings: list[Finding] = []
    targets: list[Path] = []
    for dirname in PUBLIC_REPO_DIRS:
        base = root / dirname
        if base.is_dir():
            targets.extend(path for path in sorted(base.rglob("*")) if path.is_file())
    for rel in PUBLIC_REPO_FILES:
        path = root / rel
        if path.is_file():
            targets.append(path)

    for path in targets:
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.casefold()
        if suffix in RAW_DATA_SUFFIXES:
            findings.append(
                ("raw-data", rel, f"公开内容目录出现原始数据文件（{suffix}），需人工确认是否应公开")
            )
            continue
        if suffix == ".enbx":
            findings.append(("enbx", rel, ".enbx 私稿加密备份容器不应出现在公开仓库"))
            continue
        if suffix not in PUBLIC_TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:  # pragma: no cover - 取决于文件系统
            continue
        findings.extend(scan_text(text, rel))

    findings.extend(audit_snapshots(root / "research" / "snapshots"))
    return findings


# ---- dist 扫描 -----------------------------------------------------------------


def _scan_epub(path: Path, where: str, probes: PostProbes) -> list[Finding]:
    """只读解压 EPUB（zip）内的文本条目做同样的边界与探针扫描；不写任何文件。"""

    findings: list[Finding] = []
    try:
        with zipfile.ZipFile(path) as archive:
            for name in sorted(archive.namelist()):
                if name.endswith("/"):
                    continue
                if Path(name).suffix.casefold() not in EPUB_TEXT_SUFFIXES:
                    continue
                data = archive.read(name)
                if len(data) > 8_000_000:  # 防御异常大条目；正常章节远小于此
                    continue
                text = data.decode("utf-8", errors="replace")
                entry = f"{where}::{name}"
                findings.extend(scan_text(text, entry))
                findings.extend(probe_leaks(text, entry, probes))
    except (zipfile.BadZipFile, OSError) as exc:
        findings.append(("epub-unreadable", where, f"EPUB 无法读取：{exc}"))
    return findings


def audit_dist(dist_root: Path, *, posts_dir: Path | None = None) -> list[Finding]:
    """只读扫描构建产物：私有文件/原始数据/快照、文本边界、草稿与私有修订探针。"""

    dist_root = Path(dist_root)
    if not dist_root.is_dir():
        return [("dist-missing", str(dist_root), "构建产物目录不存在")]
    probes = collect_post_probes(posts_dir)
    findings: list[Finding] = []

    for path in sorted(dist_root.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(dist_root).as_posix()
        where = f"dist/{rel}"
        parts = [part.casefold() for part in path.relative_to(dist_root).parts]
        suffix = path.suffix.casefold()

        if (
            ".studio-state" in parts
            or "manuscripts" in parts
            or any("recovery-codes" in part for part in parts)
        ):
            findings.append(
                ("private-file", where, "构建产物出现 .studio-state / 私稿目录 / GitHub 恢复码等私有内容")
            )
            continue
        if suffix == ".enbx":
            findings.append(("enbx", where, "私稿加密备份容器 .enbx 不应进入构建产物"))
            continue
        if suffix in RAW_DATA_SUFFIXES:
            findings.append(("raw-data", where, f"原始数据文件（{suffix}）不应进入构建产物"))
            continue
        if "research/snapshots" in where.casefold():
            findings.append(("snapshots-in-dist", where, "research/snapshots 不应进入构建产物"))
            continue

        if suffix in DIST_TEXT_SUFFIXES or path.name in DIST_TEXT_NAMES:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:  # pragma: no cover - 取决于文件系统
                continue
            findings.extend(scan_text(text, where))
            findings.extend(probe_leaks(text, where, probes))
        elif suffix == ".epub":
            findings.extend(_scan_epub(path, where, probes))

    return findings


# ---- 规则自检（tempfile 正反样例） -----------------------------------------------


def _fake_secret(prefix: str, body: str) -> str:
    """在运行时拼接假凭据，避免测试源码里出现形似真实令牌的连续字符串。"""

    return prefix + body


class RuleSelfTests(TempDirMixin, unittest.TestCase):
    """验证每条规则确实能命中，且正常内容不误报。全部样例在临时目录生成。"""

    # ---- 文本规则：正例 ---------------------------------------------------

    def test_each_text_rule_is_detected(self) -> None:
        samples: dict[str, str] = {
            "studio-state": "原始文件备份在本机 .studio-state/originals/ 下。",
            "manuscripts-dir": "私稿目录位于 EdwardNotes\\Manuscripts 下。",
            "enbx": "加密备份容器扩展名是 .enbx。",
            "recovery-codes": "Dependencies/github-recovery-codes.txt 属于私人文件。",
            "ghp-token": "token: " + _fake_secret("ghp_", "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"),
            "github-pat": "token: "
            + _fake_secret("github_pat_", "11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz"),
            "aws-key": _fake_secret("AKIA", "IOSFODNN7EXAMPLE"),
            "private-key": "-----BEGIN " + "PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\n",
            "local-user-path": "C:\\Users\\" + "someone\\Documents\\note.txt",
            "data-gps": '<img src="a.jpg" data-gps="hidden">',
            "gps-coordinates": "拍摄地点 gps: 30.5728, 104.0668",
            "latitude-number": '{"latitude": 30.5728, "longitude": 104.0668}',
            "admin-token": "COMMENTS_ADMIN_TOKEN=" + "fake-admin-token-9f3a2b",
            "ip-salt": "COMMENTS_IP_SALT=" + "fake-salt-value-7c1d",
        }
        for rule_id, sample in samples.items():
            with self.subTest(rule=rule_id):
                findings = scan_text(sample, "sample")
                self.assertIn(
                    rule_id,
                    [rule for rule, _, _ in findings],
                    f"规则 {rule_id} 没有命中自检样例；实际：{findings}",
                )
                # 报告里绝不出现完整凭据/坐标/本机路径原文。
                detail = format_findings(findings)
                self.assertNotIn("fake-admin-token", detail)
                self.assertNotIn("fake-salt-value", detail)
                self.assertNotIn("30.5728", detail)
                self.assertNotIn("someone", detail)

    def test_normal_public_text_is_not_flagged(self) -> None:
        normal = (
            '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            "<title>Edward's Notes · 阅读与写作</title></head><body>"
            '<article class="post-body"><h1>市场观察示例</h1>'
            "<p>这里讨论 latitude 与 longitude 两个英文单词，以及 gps: 字段说明（没有数值），"
            "都不是坐标。本机 Studio 状态目录与私稿目录都不进 Git、不进网站。</p>"
            "<p>英文单词 manuscripts 是普通名词；旧手稿与阅读笔记属于正常文章内容。</p>"
            '<pre><code>COMMENTS_ADMIN_TOKEN=&lt;你的令牌&gt;</code></pre>'
            "<p>密钥状态只在 Pages 控制台核对，不在源码或文档中记录实际值。"
            "示例数据为合成演示，不构成投资建议。</p>"
            '<a href="https://example.org/Users/alice" rel="noopener">友情链接</a>'
            "</article></body></html>\n"
        )
        self.assertEqual(scan_text(normal, "normal.html"), [])

    # ---- 文件级规则：dist ------------------------------------------------

    def test_dist_file_rules_detect_private_artifacts(self) -> None:
        dist = self.tmp / "dist"
        files = {
            "index.html": "<!DOCTYPE html><html><body><h1>首页</h1><p>正常中文内容。</p></body></html>\n",
            "data.csv": "date,value\n2027-01-02,1\n",
            "table.tsv": "date\tvalue\n2027-01-02\t1\n",
            "raw.xlsx": "PK",
            "leak.enbx": "ENBX1",
            ".studio-state/queue.json": '{"pending": []}\n',
            "Manuscripts/note.txt": "私稿内容不应进构建产物\n",
            "github-recovery-codes.txt": "codes\n",
            "research/snapshots/demo/v1.json": '{"rows": [1, 2, 3]}\n',
        }
        for rel, content in files.items():
            target = self.path("dist", *rel.split("/"))
            target.write_text(content, encoding="utf-8")
        findings = audit_dist(dist, posts_dir=None)
        by_rule: dict[str, list[str]] = {}
        for rule, where, _ in findings:
            by_rule.setdefault(rule, []).append(where)
        self.assertEqual(sorted(by_rule.get("raw-data", [])), ["dist/data.csv", "dist/raw.xlsx", "dist/table.tsv"])
        self.assertIn("dist/leak.enbx", by_rule.get("enbx", []))
        self.assertIn("dist/.studio-state/queue.json", by_rule.get("private-file", []))
        self.assertIn("dist/Manuscripts/note.txt", by_rule.get("private-file", []))
        self.assertIn("dist/github-recovery-codes.txt", by_rule.get("private-file", []))
        self.assertIn("dist/research/snapshots/demo/v1.json", by_rule.get("snapshots-in-dist", []))
        self.assertFalse(
            any(where == "dist/index.html" for _, where, _ in findings),
            "正常首页不应被任何规则命中",
        )

    def test_dist_text_scan_detects_credentials_and_gps(self) -> None:
        dist = self.tmp / "dist"
        self.path("dist", "index.html").write_text(
            '<html><body><p>正常中文首页。</p><script>window.token = "'
            + _fake_secret("ghp_", "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789")
            + '";</script></body></html>\n',
            encoding="utf-8",
        )
        self.path("dist", "posts", "a.html").write_text(
            '<html><body><p data-gps="30.5728,104.0668">定位照片</p></body></html>\n',
            encoding="utf-8",
        )
        self.path("dist", "static", "main.js").write_text(
            'const u = "C:\\\\Users\\\\' + 'someone\\\\note.txt";\n', encoding="utf-8"
        )
        findings = audit_dist(dist, posts_dir=None)
        rules = {(rule, where) for rule, where, _ in findings}
        self.assertIn(("ghp-token", "dist/index.html"), rules)
        self.assertIn(("data-gps", "dist/posts/a.html"), rules)
        self.assertIn(("local-user-path", "dist/static/main.js"), rules)

    # ---- 草稿 / 私有修订探针 ---------------------------------------------

    def _write_posts(self, base: Path) -> Path:
        posts = base / "posts"
        posts.mkdir(parents=True, exist_ok=True)
        (posts / "2027-01-02-secret-draft.md").write_text(
            "---\n"
            'title: "尚未公开的草稿标题"\n'
            "date: 2027-01-02\n"
            "draft: true\n"
            "---\n\n"
            "草稿正文。\n",
            encoding="utf-8",
        )
        (posts / "2027-01-02-public-post.md").write_text(
            "---\n"
            'title: "已经公开的文章"\n'
            "date: 2027-01-02\n"
            "draft: false\n"
            "revisions:\n"
            '  - "2027-01-02 | 公开修订：补充来源 | public"\n'
            '  - "2027-01-02 | 内部备注：持仓调整与家庭地址 | private"\n'
            "---\n\n"
            "公开正文。\n",
            encoding="utf-8",
        )
        return posts

    def test_probe_extraction_reads_drafts_and_private_revisions(self) -> None:
        base = self.tmp / "repo"
        posts = self._write_posts(base)
        probes = collect_post_probes(posts)
        self.assertEqual(probes.draft_titles, ["尚未公开的草稿标题"])
        self.assertEqual(probes.draft_slugs, ["secret-draft"])
        self.assertEqual(probes.private_summaries, ["内部备注：持仓调整与家庭地址"])
        # 公开修订不进入探针。
        self.assertNotIn("公开修订：补充来源", probes.private_summaries)

    def test_clean_dist_with_drafts_and_private_revisions_produces_no_findings(self) -> None:
        base = self.tmp / "repo"
        posts = self._write_posts(base)
        dist = self.tmp / "dist"
        clean = {
            "index.html": '<!DOCTYPE html><html><body><h1>Edward\'s Notes</h1><p>正常中文首页。</p></body></html>\n',
            "posts/public-post.html": "<html><body><h1>已经公开的文章</h1><p>公开正文。</p></body></html>\n",
            "feed-full.xml": '<?xml version="1.0"?><rss><channel><item><title>已经公开的文章</title>'
            "<link>https://example.com/posts/public-post</link></item></channel></rss>\n",
            "search.0123456789abcdef.js": 'window.journalText = JSON.parse("{\\"public-post\\": \\"公开正文\\"}");\n',
            "sitemap.xml": '<?xml version="1.0"?><urlset><url><loc>https://example.com/posts/public-post</loc></url></urlset>\n',
        }
        for rel, content in clean.items():
            target = self.path("dist", *rel.split("/"))
            target.write_text(content, encoding="utf-8")
        self.assertEqual(audit_dist(dist, posts_dir=posts), [])

    def test_draft_and_private_revision_probes_detect_leaks_in_tempfile_dist(self) -> None:
        base = self.tmp / "repo"
        posts = self._write_posts(base)
        dist = self.tmp / "dist"
        leaks = {
            "posts/public-post.html": (
                "<html><body><h1>已经公开的文章</h1>"
                "<p>内部备注：持仓调整与家庭地址</p></body></html>\n"
            ),
            "feed-full.xml": (
                '<?xml version="1.0"?><rss><channel><item><title>尚未公开的草稿标题</title>'
                "<link>https://example.com/posts/secret-draft</link>"
                "<description>内部备注：持仓调整与家庭地址</description></item></channel></rss>\n"
            ),
            "en/feed-full.xml": (
                '<?xml version="1.0"?><rss><channel><item><title>尚未公开的草稿标题</title>'
                "<link>https://example.com/en/posts/secret-draft</link>"
                "<description>内部备注：持仓调整与家庭地址</description></item></channel></rss>\n"
            ),
            "rss/feed-full.xml": (
                '<?xml version="1.0"?><rss><channel><item><title>尚未公开的草稿标题</title>'
                "</item></channel></rss>\n"
            ),
            "search.0123456789abcdef.js": (
                'window.journalText = JSON.parse("{\\"secret-draft\\": \\"尚未公开的草稿标题 内部备注：持仓调整与家庭地址\\"}");\n'
            ),
            "en/search.0123456789abcdef.js": (
                'window.journalText = JSON.parse("{\\"secret-draft\\": \\"尚未公开的草稿标题\\"}");\n'
            ),
            "sitemap.xml": (
                '<?xml version="1.0"?><urlset><url><loc>https://example.com/posts/secret-draft</loc></url></urlset>\n'
            ),
        }
        for rel, content in leaks.items():
            target = self.path("dist", *rel.split("/"))
            target.write_text(content, encoding="utf-8")

        findings = audit_dist(dist, posts_dir=posts)
        rules_by_where: dict[str, set[str]] = {}
        for rule, where, _ in findings:
            rules_by_where.setdefault(where, set()).add(rule)

        # HTML：私有修订摘要泄漏。
        self.assertIn("private-revision", rules_by_where.get("dist/posts/public-post.html", set()))
        # 中英文 feed 与 rss/ 下的 feed：草稿标题、草稿 slug、私有修订摘要。
        for feed in ("dist/feed-full.xml", "dist/en/feed-full.xml"):
            self.assertIn("draft-title", rules_by_where.get(feed, set()), feed)
            self.assertIn("draft-slug", rules_by_where.get(feed, set()), feed)
            self.assertIn("private-revision", rules_by_where.get(feed, set()), feed)
        self.assertIn("draft-title", rules_by_where.get("dist/rss/feed-full.xml", set()))
        # search.*.js：草稿标题、草稿 slug、私有修订摘要。
        for search in ("dist/search.0123456789abcdef.js", "dist/en/search.0123456789abcdef.js"):
            self.assertIn("draft-title", rules_by_where.get(search, set()), search)
            self.assertIn("draft-slug", rules_by_where.get(search, set()), search)
        self.assertIn("private-revision", rules_by_where.get("dist/search.0123456789abcdef.js", set()))
        # sitemap：草稿 slug。
        self.assertIn("draft-slug", rules_by_where.get("dist/sitemap.xml", set()))

        # 失败信息/发现详情本身也必须脱敏，不打印完整草稿标题与私有修订摘要。
        rendered = format_findings(findings)
        self.assertNotIn("尚未公开的草稿标题", rendered)
        self.assertNotIn("内部备注：持仓调整与家庭地址", rendered)

    def test_probe_detects_html_escaped_and_url_encoded_variants(self) -> None:
        base = self.tmp / "repo"
        posts = self._write_posts(base)
        probes = collect_post_probes(posts)
        escaped = html.escape("内部备注：持仓调整与家庭地址", quote=False)
        findings = probe_leaks(f"<p>{escaped}</p>", "x.html", probes)
        self.assertIn("private-revision", [rule for rule, _, _ in findings])
        from urllib.parse import quote

        encoded = quote("尚未公开的草稿标题", safe="")
        findings = probe_leaks(f"<loc>https://example.com/?q={encoded}</loc>", "sitemap.xml", probes)
        self.assertIn("draft-title", [rule for rule, _, _ in findings])

    # ---- EPUB -------------------------------------------------------------

    def test_epub_text_entries_are_scanned(self) -> None:
        base = self.tmp / "repo"
        posts = self._write_posts(base)
        dist = self.tmp / "dist"
        epub = self.path("dist", "works", "demo.epub")
        with zipfile.ZipFile(epub, "w") as archive:
            archive.writestr("mimetype", "application/epub+zip")
            archive.writestr(
                "OEBPS/chapter.xhtml",
                "<html><body><p>内部备注：持仓调整与家庭地址</p></body></html>",
            )
            archive.writestr(
                "OEBPS/leak.xhtml",
                '<html><body><p data-gps="30.5728,104.0668">定位</p></body></html>',
            )
        findings = audit_dist(dist, posts_dir=posts)
        rules = {(rule, where) for rule, where, _ in findings}
        self.assertIn(("private-revision", "dist/works/demo.epub::OEBPS/chapter.xhtml"), rules)
        self.assertIn(("data-gps", "dist/works/demo.epub::OEBPS/leak.xhtml"), rules)

    def test_clean_epub_has_no_findings(self) -> None:
        base = self.tmp / "repo"
        posts = self._write_posts(base)
        dist = self.tmp / "dist"
        epub = self.path("dist", "works", "clean.epub")
        with zipfile.ZipFile(epub, "w") as archive:
            archive.writestr("mimetype", "application/epub+zip")
            archive.writestr(
                "OEBPS/chapter.xhtml",
                "<html><body><h1>已经公开的文章</h1><p>公开正文，正常中文。</p></body></html>",
            )
        self.assertEqual(audit_dist(dist, posts_dir=posts), [])

    # ---- research/snapshots ----------------------------------------------

    def test_snapshots_only_gitkeep_is_clean(self) -> None:
        snap = self.tmp / "research" / "snapshots"
        (snap / "empty-dir").mkdir(parents=True)
        (snap / ".gitkeep").write_text("", encoding="utf-8")
        self.assertEqual(audit_snapshots(snap), [])

    def test_snapshot_json_requires_manual_confirmation_and_private_markers(self) -> None:
        snap = self.tmp / "research" / "snapshots"
        demo = self.path("research", "snapshots", "demo", "v1.json")
        demo.write_text('{"private": true, "note": "真实持仓与家庭地址"}\n', encoding="utf-8")
        (snap / ".gitkeep").write_text("", encoding="utf-8")

        # 未登记白名单：提示需人工确认。
        findings = audit_snapshots(snap)
        self.assertIn("snapshot-unreviewed", [rule for rule, _, _ in findings])

        # 即使登记为公开示例，含 private/持仓字段仍要报错。
        findings = audit_snapshots(snap, allowlist=frozenset({"demo/v1.json"}))
        self.assertIn("snapshot-private-marker", [rule for rule, _, _ in findings])

        # 登记且内容干净的公开示例快照可以通过。
        demo.write_text('{"series": [1, 2, 3], "note": "合成演示数据"}\n', encoding="utf-8")
        self.assertEqual(audit_snapshots(snap, allowlist=frozenset({"demo/v1.json"})), [])

    # ---- 仓库级扫描函数自检 ------------------------------------------------

    def test_audit_public_repo_detects_doc_and_content_leaks(self) -> None:
        repo = self.tmp / "repo"
        (repo / "posts").mkdir(parents=True)
        (repo / "research" / "snapshots").mkdir(parents=True)
        (repo / "research" / "snapshots" / ".gitkeep").write_text("", encoding="utf-8")
        (repo / "README.md").write_text("备份在 .studio-state/originals/ 下。\n", encoding="utf-8")
        (repo / "posts" / "a.md").write_text(
            "---\ntitle: \"正常文章\"\n---\n\n定位：gps: 30.5728, 104.0668\n", encoding="utf-8"
        )
        (repo / "static").mkdir()
        (repo / "static" / "raw.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        findings = audit_public_repo(repo)
        rules = {rule for rule, _, _ in findings}
        self.assertIn("studio-state", rules)
        self.assertIn("gps-coordinates", rules)
        self.assertIn("raw-data", rules)

    def test_audit_public_repo_clean_synthetic_repo_passes(self) -> None:
        repo = self.tmp / "repo"
        (repo / "posts").mkdir(parents=True)
        (repo / "static").mkdir(parents=True)
        (repo / "templates").mkdir(parents=True)
        (repo / "research" / "snapshots").mkdir(parents=True)
        (repo / "research" / "snapshots" / ".gitkeep").write_text("", encoding="utf-8")
        (repo / "README.md").write_text(
            "# 示例\n\n本机 Studio 状态目录与私稿目录不进 Git；latitude 只是普通英文单词。\n",
            encoding="utf-8",
        )
        (repo / "HANDOFF.md").write_text("# 交接\n\n正常中文说明。\n", encoding="utf-8")
        (repo / "posts" / "a.md").write_text(
            "---\ntitle: \"正常文章\"\ndraft: false\n---\n\n正常中文正文。\n", encoding="utf-8"
        )
        (repo / "static" / "main.js").write_text('console.log("正常脚本");\n', encoding="utf-8")
        (repo / "templates" / "base.html").write_text("<html><body>正常模板</body></html>\n", encoding="utf-8")
        (repo / "works.json").write_text('{"works": []}\n', encoding="utf-8")
        (repo / "research" / "topics.json").write_text('{"topics": []}\n', encoding="utf-8")
        self.assertEqual(audit_public_repo(repo), [])


# ---- 真实仓库只读审计 -----------------------------------------------------------


class PublicRepoBoundaryTests(unittest.TestCase):
    """对正式仓库当前公开内容做只读扫描；不写文件、不联网。"""

    def test_public_repo_content_has_no_private_boundary_violations(self) -> None:
        findings = audit_public_repo(REPO_ROOT)
        self.assertEqual(
            findings,
            [],
            "公开仓库内容命中隐私边界（请清理文档/内容中的私有路径名、凭据、本机路径或 GPS 字段）：\n"
            + format_findings(findings),
        )

    def test_research_snapshots_are_empty_except_gitkeep(self) -> None:
        self.assertTrue(RESEARCH_SNAPSHOTS.is_dir(), "缺少 research/snapshots/ 目录")
        self.assertTrue(
            (RESEARCH_SNAPSHOTS / ".gitkeep").is_file(),
            "缺少 research/snapshots/.gitkeep（公开仓库应保留空的快照目录）",
        )
        files = sorted(
            path.relative_to(RESEARCH_SNAPSHOTS).as_posix()
            for path in RESEARCH_SNAPSHOTS.rglob("*")
            if path.is_file() and path.name != ".gitkeep"
        )
        self.assertEqual(
            files,
            [],
            "research/snapshots/ 当前应为空（仅 .gitkeep）；发现快照或其它文件："
            f"{files}。若确为公开示例，先人工确认不含私稿/持仓，再登记到 PUBLIC_SNAPSHOT_ALLOWLIST。",
        )


@unittest.skipUnless(DIST.is_dir(), DIST_SKIP_REASON)
class DistBoundaryTests(unittest.TestCase):
    """对仓库当前 dist/ 做只读审计；dist 不存在时整体 skip。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.probes = collect_post_probes(POSTS)

    def test_dist_has_no_private_boundary_violations(self) -> None:
        findings = audit_dist(DIST, posts_dir=POSTS)
        self.assertEqual(
            findings,
            [],
            "dist 命中隐私边界：\n" + format_findings(findings),
        )

    def test_dist_has_no_raw_data_or_private_containers(self) -> None:
        offenders: list[str] = []
        for path in sorted(DIST.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(DIST).as_posix()
            parts = [part.casefold() for part in path.relative_to(DIST).parts]
            suffix = path.suffix.casefold()
            if suffix in RAW_DATA_SUFFIXES:
                offenders.append(f"{rel}（原始数据 {suffix}）")
            if suffix == ".enbx":
                offenders.append(f"{rel}（私稿加密备份）")
            if ".studio-state" in parts:
                offenders.append(f"{rel}（.studio-state）")
            if "research/snapshots" in rel.casefold():
                offenders.append(f"{rel}（research/snapshots）")
        self.assertEqual(offenders, [], f"dist 不应包含原始数据、私稿备份或私有状态：{offenders[:10]}")

    def test_feeds_search_and_sitemap_are_present_and_clean(self) -> None:
        feeds = sorted(path.relative_to(DIST).as_posix() for path in DIST.rglob("feed*.xml"))
        self.assertIn("feed-full.xml", feeds, "dist 缺少中文全文 feed")
        self.assertIn("en/feed-full.xml", feeds, "dist 缺少英文全文 feed")
        searches = sorted(path.relative_to(DIST).as_posix() for path in DIST.rglob("search*.js"))
        self.assertTrue(
            any("/" not in name for name in searches),
            f"dist 根目录缺少 search.*.js 搜索索引：{searches}",
        )
        self.assertTrue(
            any(name.startswith("en/") for name in searches),
            f"dist/en 缺少 search.*.js 搜索索引：{searches}",
        )
        self.assertTrue((DIST / "sitemap.xml").is_file(), "dist 缺少 sitemap.xml")

        # 即使 posts/ 当前没有草稿或私有修订（探针为空），也实际扫描这些目标：
        # 先做通用边界扫描，再用探针检查，确认目标文件存在且被读到。
        targets = feeds + searches + ["sitemap.xml"]
        findings: list[Finding] = []
        for rel in targets:
            text = (DIST / rel).read_text(encoding="utf-8", errors="replace")
            self.assertTrue(text.strip(), f"dist/{rel} 内容为空，无法审计")
            findings.extend(scan_text(text, f"dist/{rel}"))
            findings.extend(probe_leaks(text, f"dist/{rel}", self.probes))
        self.assertEqual(
            findings,
            [],
            "feed / search / sitemap 命中隐私边界或泄漏草稿、私有修订：\n" + format_findings(findings),
        )

    def test_dist_html_contains_no_draft_titles_or_private_revision_summaries(self) -> None:
        html_files = sorted(DIST.rglob("*.html"))
        self.assertTrue(html_files, "dist 没有任何 HTML 页面")
        findings: list[Finding] = []
        for path in html_files:
            rel = path.relative_to(DIST).as_posix()
            text = path.read_text(encoding="utf-8", errors="replace")
            findings.extend(probe_leaks(text, f"dist/{rel}", self.probes))
        self.assertEqual(
            findings,
            [],
            "dist HTML 泄漏草稿标题/slug 或私有修订摘要：\n" + format_findings(findings),
        )


if __name__ == "__main__":
    unittest.main()
