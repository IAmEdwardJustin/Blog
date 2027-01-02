"""V4.3 隐私/安全与公开产物契约（标准库 unittest；只读、不联网、不写正式仓库、不读真实私稿）。

独立验收范围：

A. 正式仓库（工作树，不含 ``.git`` / ``.studio-state`` / ``dist``）：
   * 不出现真实 Glade 的任何文件指纹（源文件、拆分后的入口 HTML、11 段音频的 SHA-256 与
     音频起始字节）——只按哈希/字节指纹比对，不读取真实 Glade 源文件；
   * 公开内容（``posts/``、``static/``、``templates/``、``research/``、``functions/``、
     ``works.json``）不含真实 Glade 的标题/标识（``The Glade`` / ``林间空地`` / ``超技华彩``
     / ``the-glade``）；
   * 正式 ``works.json`` 仍只有原来两条作品（``market-watch-sample``、
     ``unsospironelcierosereno``），没有 ``the-glade`` / 交互作品；
   * ``static/interactive`` 与 ``static/portfolio`` 在正式仓库没有真实作品（目录不存在或为空）；
   * 正式仓库没有 V4.3 的本机创作状态（``.studio-state/creation``），``.studio-state`` 不被
     git 跟踪、不进 dist，``.gitignore`` 仍忽略它；
   * 公开内容与 V4.3 新文档（README/HANDOFF 的 V4.3 小节、docs/、works.json、dist）不含
     凭据模式与本机绝对路径。

B. 构建产物 ``dist/``（存在时；CI 在构建后单独运行本模块）：
   * 不含真实 Glade 的文件指纹与标题；不含 ``.studio-state`` / 私稿 / 凭据 / 本机路径；
   * ``works.html`` 与 ``en/works.html`` 存在且包含原有作品（中英文）；
   * ``sitemap.xml`` 收录 ``/works``、``/en/works`` 与作品详情；
   * ``_headers`` 对 ``/static/interactive/*`` 配置 ``sandbox allow-scripts`` + CSP
     （含 ``form-action 'none'``、``connect-src 'none'``）与 ``Referrer-Policy: no-referrer``；
   * ``tools/check_public_assets.py dist`` 退出码 0（0 error）。

C. Studio 预览响应头（临时副本 + 随机端口，不碰正式 18647 / 正式状态）：
   * ``/interactive-preview/<id>/index.html`` 响应头带 ``Content-Security-Policy:
     sandbox allow-scripts; … form-action 'none'; …``、``Referrer-Policy: no-referrer``、
     ``X-Content-Type-Options: nosniff``、``Cache-Control: no-store``，正文含 CSP meta 与
     form shim；
   * 路径穿越（``..``）被拒绝 404；非本机 Host 421；``/api/manage/*`` 无 Origin / 跨站
     Origin 403。

真实 Glade 的指纹是常量（由 2027-01-02 在隔离副本中导入真实文件得到）；本模块不读取、
不复制真实 Glade 源文件。
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

from tests.support import remove_tree

REPO_ROOT = Path(__file__).resolve().parents[1]
DIST = REPO_ROOT / "dist"
STATE = REPO_ROOT / ".studio-state"
CI_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"

DIST_SKIP_REASON = (
    "dist/ 不存在：先运行 python build.py 再跑 V4.3 公开产物契约"
    "（CI 的单元测试在构建之前，按设计跳过；构建后另有 dist 契约与安全步骤）"
)

# ---- 真实 Glade 指纹（只用于检测泄漏，不包含源文件内容） -------------------------
GLADE_SOURCE_SHA256 = "ff0aa4ea82f5c5e09039e68320e9cf4fb79765accf5e0182927d3cfa8ceaef77"
GLADE_ENTRY_SHA256 = "7e7caa7ee7752ad1af3fbe94798448b4d3dc6361ab04f2e7ba90863b7542ece4"
GLADE_AUDIO_SHA256 = frozenset(
    {
        "8b849092e39e7823b0c5a17ca4786d086083ae04b519fc858e0e1da913ff9976",
        "4764a59d77a5411f8fe04244f7f5e549943d64411d02c4be6d290f2fa59fcc0c",
        "73475ff789d73d6a2b517f5831146d58356cf56b0949825234faa7e95ff0c173",
        "8edab0c387669c37de1e945d80393d6dffefc0fc306a9d59a47d2f6fc68c3553",
        "daddfa504996969bebaff03ad8fef640fc20f47785a6e38f703eee45580c22de",
        "17a7b410f89fa590df6e4e2e22b4f193028f122f72c5811fccd9bd56320f551f",
        "a4797ae6fbd0d7a712278dd91ca9f8c7837e71d3c99ad76aad2b41cfc3833bd4",
        "07171495e5b0e47cd187a7705bad1a184810aedf8afa969300c128b780a64e81",
        "8fc90e8a8962d2dd272959aed778d39c6a36a5ad3d409c437433c8db928656d6",
        "adce97233c951fd8c69b41b46dd91fe62289c58e0d0c810ccb2e6ba473b36c17",
        "c269f1bc86e49e5eee1884e38646e159e57657472e1bc72e74255f464716a1e5",
    }
)
GLADE_HASHES = frozenset({GLADE_SOURCE_SHA256, GLADE_ENTRY_SHA256}) | GLADE_AUDIO_SHA256
# 最大音频（asset-01.mp3，18.22 MiB）的 ID3 起始字节：内含标题文本，是“标题+音频”指纹。
GLADE_AUDIO_PREFIX = bytes.fromhex(
    "49443303000000013d6e5449543200000017000001fffe540068006500200047006c0061006400650000005450453100"
)
GLADE_TITLE_MARKERS = ("the glade", "the-glade", "林间空地", "超技华彩")

ORIGINAL_WORK_IDS = ["market-watch-sample", "unsospironelcielosereno"]

# 公开内容目录：参与标题/凭据/本机路径扫描（docs/README/HANDOFF 允许以示例提到作品名）。
PUBLIC_CONTENT_DIRS = ("posts", "static", "templates", "research", "functions")
PUBLIC_TEXT_SUFFIXES = frozenset(
    {".md", ".markdown", ".html", ".htm", ".js", ".mjs", ".cjs", ".css", ".json", ".xml", ".txt", ".svg", ".yml", ".yaml"}
)
DIST_TEXT_SUFFIXES = PUBLIC_TEXT_SUFFIXES
DIST_TEXT_NAMES = frozenset({"_headers", "_redirects", "robots.txt", ".nojekyll"})

CREDENTIAL_RULES = (
    ("ghp-token", re.compile(r"ghp_[A-Za-z0-9]{20,}")),
    ("github-pat", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("aws-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("sk-key", re.compile(r"\bsk-[A-Za-z0-9]{20,}")),
    ("admin-token", re.compile(r"COMMENTS_ADMIN_TOKEN\s*=\s*[A-Za-z0-9_\-]{12,}")),
    ("slack-token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
)
LOCAL_PATH_RULES = (
    ("windows-user-path", re.compile(r"[A-Za-z]:[\\/]Users[\\/]")),
    ("posix-user-path", re.compile(r"(?<![\w.])/(?:Users|home)/[A-Za-z0-9._-]+/")),
    ("username", re.compile(r"\bq1778\b")),
    ("workspace-path", re.compile(r"Edward's Website")),
)
# README/HANDOFF 的历史记录里保留了旧的本机路径说明；V4.3 新增小节必须干净。
V43_SECTION_RE = re.compile(r"(?ms)^## V4\.3\b.*?(?=^## |\Z)")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_files(root: Path, *, skip_dirs: tuple[str, ...] = ()) -> list[Path]:
    files: list[Path] = []
    if not root.is_dir():
        return files
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in skip_dirs for part in rel.parts):
            continue
        files.append(path)
    return files


def read_text(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def find_title_markers(text: str) -> list[str]:
    low = text.lower()
    return [marker for marker in GLADE_TITLE_MARKERS if marker in low]


def find_credential_markers(text: str) -> list[str]:
    return [name for name, pattern in CREDENTIAL_RULES if pattern.search(text)]


def find_local_paths(text: str) -> list[str]:
    return [name for name, pattern in LOCAL_PATH_RULES if pattern.search(text)]


def repo_files_for_scan() -> list[Path]:
    """正式仓库工作树中参与指纹扫描的文件（不含 .git / .studio-state / dist / 缓存）。"""

    skip = {".git", ".studio-state", "dist", "__pycache__", ".dist-build", ".dist-old", ".venv", "venv"}
    return iter_files(REPO_ROOT, skip_dirs=tuple(skip))


def scan_binary_fingerprints(files: list[Path], where: str) -> list[str]:
    """返回命中真实 Glade 文件哈希或音频起始字节的文件说明列表。"""

    findings: list[str] = []
    for path in files:
        try:
            data = path.read_bytes()
        except OSError:
            continue
        rel = path.relative_to(where if isinstance(where, Path) else REPO_ROOT).as_posix()
        digest = sha256_bytes(data)
        if digest in GLADE_HASHES:
            findings.append(f"{rel}（SHA-256 命中真实 Glade 文件：{digest[:12]}…）")
        elif GLADE_AUDIO_PREFIX in data:
            findings.append(f"{rel}（含真实 Glade 音频起始字节指纹）")
    return findings


# ---- A. 正式仓库 -----------------------------------------------------------------


class RepoGladeBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.files = repo_files_for_scan()

    def test_repo_has_no_glade_file_fingerprints(self) -> None:
        findings = scan_binary_fingerprints(self.files, REPO_ROOT)
        self.assertEqual(findings, [], f"正式仓库工作树不应出现真实 Glade 文件/音频指纹：{findings[:5]}")

    def test_repo_has_no_glade_named_files(self) -> None:
        offenders = [
            path.relative_to(REPO_ROOT).as_posix()
            for path in self.files
            if any(token in path.name.lower() for token in ("glade", "林间空地", "超技华彩"))
        ]
        self.assertEqual(offenders, [], f"正式仓库不应出现以真实 Glade 命名的文件：{offenders}")

    def test_public_content_has_no_glade_title_or_id(self) -> None:
        offenders: list[str] = []
        targets: list[Path] = []
        for name in PUBLIC_CONTENT_DIRS:
            targets.extend(iter_files(REPO_ROOT / name, skip_dirs=("__pycache__",)))
        targets.append(REPO_ROOT / "works.json")
        for path in targets:
            if path.suffix.lower() not in PUBLIC_TEXT_SUFFIXES:
                continue
            hits = find_title_markers(read_text(path))
            if hits:
                offenders.append(f"{path.relative_to(REPO_ROOT).as_posix()}：{hits}")
        self.assertEqual(offenders, [], f"公开内容不应出现真实 Glade 标题/标识：{offenders[:5]}")

    def test_real_works_json_still_only_has_the_original_two_entries(self) -> None:
        raw = (REPO_ROOT / "works.json").read_text(encoding="utf-8")
        doc = json.loads(raw)
        works = doc.get("works")
        self.assertIsInstance(works, list, "works.json 应包含 works 列表")
        ids = [str(work.get("id") or "") for work in works]
        self.assertEqual(ids, ORIGINAL_WORK_IDS, f"正式 works.json 仍应只有原来两条作品：{ids}")
        self.assertEqual(works[0].get("title"), "市场观察示例集")
        self.assertEqual(works[1].get("title"), "晴空的叹息")
        for work in works:
            self.assertNotEqual(str(work.get("kind") or ""), "interactive", "正式 works.json 不应出现交互作品")
            self.assertNotIn("interactive", work, "正式 works.json 不应出现 interactive 字段")
        self.assertEqual(find_title_markers(raw), [], "正式 works.json 不应出现真实 Glade 标题/标识")
        self.assertNotIn("the-glade", raw)
        # 不应有并发写入留下的临时/备份文件。
        siblings = [p.name for p in REPO_ROOT.glob("works.json*")]
        self.assertEqual(siblings, ["works.json"], f"正式仓库不应残留 works.json 临时/备份文件：{siblings}")

    def test_static_interactive_and_portfolio_hold_no_real_work(self) -> None:
        for rel in ("static/interactive", "static/portfolio"):
            directory = REPO_ROOT / rel
            if not directory.exists():
                continue
            files = iter_files(directory, skip_dirs=("__pycache__",))
            self.assertEqual(
                [p.relative_to(REPO_ROOT).as_posix() for p in files],
                [],
                f"正式仓库 {rel}/ 不应出现真实作品/公开素材",
            )

    def test_v43_private_creation_state_is_gitignored(self) -> None:
        # The author's real Studio may create runtime state (schedule lock,
        # drafts, media …).  It must stay ignored; its absence is not required.
        self.assertFalse((STATE / "queue.json").exists(), "正式仓库不应有排期队列 queue.json")
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".studio-state/", gitignore, ".gitignore 应继续忽略 .studio-state/")
        git = shutil.which("git")
        if git and (REPO_ROOT / ".git").exists():
            proc = subprocess.run(
                [git, "-C", str(REPO_ROOT), "check-ignore", "-q", ".studio-state/creation/"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            self.assertEqual(proc.returncode, 0, "V4.3 本机创作状态必须继续被 .gitignore 忽略")

    def test_studio_state_is_not_tracked_by_git(self) -> None:
        git = shutil.which("git")
        if not git or not (REPO_ROOT / ".git").exists():
            self.skipTest("git 不可用或不是 git 工作树：已跳过 .studio-state 跟踪检查")
        proc = subprocess.run(
            [git, "-C", str(REPO_ROOT), "ls-files", ".studio-state", "dist"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, f"git ls-files 失败：{proc.stderr}")
        tracked = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(tracked, [], f".studio-state 与 dist 不应被 git 跟踪：{tracked[:10]}")

    def test_v43_docs_and_public_content_have_no_credentials_or_local_paths(self) -> None:
        texts: list[tuple[str, str]] = []
        for name in PUBLIC_CONTENT_DIRS:
            for path in iter_files(REPO_ROOT / name, skip_dirs=("__pycache__",)):
                if path.suffix.lower() in PUBLIC_TEXT_SUFFIXES:
                    texts.append((path.relative_to(REPO_ROOT).as_posix(), read_text(path)))
        for name in ("works.json", "redirects.json", "requirements.txt"):
            path = REPO_ROOT / name
            if path.is_file():
                texts.append((name, read_text(path)))
        for path in sorted((REPO_ROOT / "docs").glob("*.md")):
            texts.append((path.relative_to(REPO_ROOT).as_posix(), read_text(path)))
        for name in ("README.md", "HANDOFF.md"):
            text = read_text(REPO_ROOT / name)
            match = V43_SECTION_RE.search(text)
            self.assertIsNotNone(match, f"{name} 应包含 V4.3 小节")
            texts.append((f"{name}（V4.3 小节）", match.group(0)))  # type: ignore[union-attr]
        credential_hits: list[str] = []
        path_hits: list[str] = []
        for label, text in texts:
            creds = find_credential_markers(text)
            if creds:
                credential_hits.append(f"{label}：{creds}")
            paths = find_local_paths(text)
            if paths:
                path_hits.append(f"{label}：{paths}")
        self.assertEqual(credential_hits, [], f"公开内容/V4.3 文档不应包含凭据模式：{credential_hits[:5]}")
        self.assertEqual(path_hits, [], f"公开内容/V4.3 文档不应包含本机路径/用户名：{path_hits[:5]}")

    def test_repo_root_has_no_credential_files(self) -> None:
        offenders: list[str] = []
        for path in sorted(REPO_ROOT.iterdir()):
            if not path.is_file():
                continue
            name = path.name.lower()
            if name == ".env" or name.startswith(".env.") or name.startswith("credentials"):
                offenders.append(path.name)
            if path.suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".kdbx", ".enbx"}:
                offenders.append(path.name)
        self.assertEqual(offenders, [], f"正式仓库根目录不应有凭据/私钥文件：{offenders}")

    def test_gitignore_keeps_private_paths_ignored(self) -> None:
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        for needle in (".studio-state/", "dist/"):
            with self.subTest(needle=needle):
                self.assertIn(needle, gitignore, f".gitignore 应继续忽略 {needle}")


# ---- B. dist 契约 -----------------------------------------------------------------


@unittest.skipUnless(DIST.is_dir(), DIST_SKIP_REASON)
class DistV43BoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.files = iter_files(DIST)

    def test_dist_has_no_glade_fingerprints_or_titles(self) -> None:
        findings = scan_binary_fingerprints(self.files, DIST)
        self.assertEqual(findings, [], f"dist 不应出现真实 Glade 文件/音频指纹：{findings[:5]}")
        offenders: list[str] = []
        for path in self.files:
            rel = path.relative_to(DIST).as_posix()
            if any(token in path.name.lower() for token in ("glade", "林间空地", "超技华彩")):
                offenders.append(f"{rel}（文件名）")
                continue
            if path.suffix.lower() in DIST_TEXT_SUFFIXES or path.name in DIST_TEXT_NAMES:
                hits = find_title_markers(read_text(path))
                if hits:
                    offenders.append(f"{rel}：{hits}")
        self.assertEqual(offenders, [], f"dist 不应出现真实 Glade 标题/标识：{offenders[:5]}")

    def test_dist_has_no_private_state_or_credential_files(self) -> None:
        offenders: list[str] = []
        for path in self.files:
            rel = path.relative_to(DIST)
            parts = {part.lower() for part in rel.parts}
            name = rel.name.lower()
            if ".studio-state" in parts or "manuscripts" in parts or "drafts" in parts or "backups" in parts:
                offenders.append(rel.as_posix())
            elif name == ".env" or name.startswith(".env.") or name.startswith("credentials"):
                offenders.append(rel.as_posix())
            elif path.suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".kdbx", ".enbx", ".zip"}:
                offenders.append(rel.as_posix())
            elif rel.parts and rel.parts[0] in {"state", "restores", "schedule"}:
                offenders.append(rel.as_posix())
        self.assertEqual(offenders, [], f"dist 不应包含私有状态/凭据/备份文件：{offenders[:10]}")

    def test_dist_has_no_credentials_or_local_paths(self) -> None:
        credential_hits: list[str] = []
        path_hits: list[str] = []
        for path in self.files:
            if path.suffix.lower() not in DIST_TEXT_SUFFIXES and path.name not in DIST_TEXT_NAMES:
                continue
            rel = path.relative_to(DIST).as_posix()
            text = read_text(path)
            creds = find_credential_markers(text)
            if creds:
                credential_hits.append(f"{rel}：{creds}")
            paths = find_local_paths(text)
            if paths:
                path_hits.append(f"{rel}：{paths}")
        self.assertEqual(credential_hits, [], f"dist 文本不应包含凭据模式：{credential_hits[:5]}")
        self.assertEqual(path_hits, [], f"dist 文本不应包含本机路径/用户名：{path_hits[:5]}")

    def test_dist_works_index_pages_exist_in_both_languages(self) -> None:
        zh = DIST / "works.html"
        en = DIST / "en" / "works.html"
        self.assertTrue(zh.is_file(), "dist/works.html 不存在（V4.3 作品集索引）")
        self.assertTrue(en.is_file(), "dist/en/works.html 不存在（英文作品集索引）")
        zh_text = read_text(zh)
        en_text = read_text(en)
        for needle in ("市场观察示例集", "晴空的叹息", "作品集"):
            with self.subTest(page="works.html", needle=needle):
                self.assertIn(needle, zh_text, f"dist/works.html 应包含：{needle}")
        for needle in ("Market Watch Sample", "Sigh of the Clear Sky", "Portfolio"):
            with self.subTest(page="en/works.html", needle=needle):
                self.assertIn(needle, en_text, f"dist/en/works.html 应包含：{needle}")
        for label, text in (("works.html", zh_text), ("en/works.html", en_text)):
            with self.subTest(page=label):
                self.assertEqual(find_title_markers(text), [], f"{label} 不应出现真实 Glade")
                self.assertIn("portfolio-grid", text, f"{label} 应包含作品集卡片网格")
                self.assertIn("data-portfolio-card", text, f"{label} 应包含可筛选卡片数据属性")

    def test_sitemap_includes_works_indexes_and_details(self) -> None:
        sitemap = DIST / "sitemap.xml"
        self.assertTrue(sitemap.is_file(), "dist/sitemap.xml 不存在")
        namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        paths = []
        for node in ElementTree.parse(sitemap).iter(f"{namespace}loc"):
            from urllib.parse import urlsplit

            path = urlsplit((node.text or "").strip()).path
            paths.append(path.rstrip("/") or "/")
        for required in ("/works", "/en/works", "/works/market-watch-sample", "/en/works/market-watch-sample"):
            with self.subTest(path=required):
                self.assertIn(required, paths, f"sitemap.xml 缺少 {required}")
        self.assertFalse(any("glade" in path.lower() for path in paths), "sitemap.xml 不应出现 the-glade 路径")

    def test_headers_give_interactive_sandbox_and_csp(self) -> None:
        headers_path = DIST / "_headers"
        self.assertTrue(headers_path.is_file(), "dist/_headers 不存在")
        rules = parse_headers(read_text(headers_path))
        self.assertIn("/static/interactive/*", rules, "dist/_headers 缺少 /static/interactive/* 规则")
        lines = rules["/static/interactive/*"]
        csp = next((line for line in lines if line.lower().startswith("content-security-policy:")), "")
        self.assertTrue(csp, f"/static/interactive/* 缺少 Content-Security-Policy：{lines}")
        for directive in (
            "sandbox allow-scripts",
            "default-src 'none'",
            "connect-src 'none'",
            "form-action 'none'",
            "frame-src 'none'",
            "object-src 'none'",
            "base-uri 'none'",
        ):
            with self.subTest(directive=directive):
                self.assertIn(directive, csp, f"交互作品 CSP 缺少：{directive}")
        self.assertNotIn("allow-same-origin", csp, "交互作品 CSP 不应允许 allow-same-origin")
        self.assertTrue(any(line.lower().startswith("referrer-policy:") and "no-referrer" in line.lower() for line in lines))
        self.assertTrue(any(line.lower().startswith("x-content-type-options:") and "nosniff" in line.lower() for line in lines))

    def test_check_public_assets_passes_with_zero_errors(self) -> None:
        tool = REPO_ROOT / "tools" / "check_public_assets.py"
        self.assertTrue(tool.is_file(), "缺少 tools/check_public_assets.py")
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(tool), str(DIST)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, f"check_public_assets 应退出码 0：\n{output[-2000:]}")
        self.assertRegex(output, r"错误 0 个", f"check_public_assets 应报告 0 error：\n{output[-1200:]}")
        self.assertNotRegex(output, r"错误 [1-9]\d* 个", f"check_public_assets 不应报告 error：\n{output[-1200:]}")


def parse_headers(text: str) -> dict[str, list[str]]:
    """把 Cloudflare Pages 的 ``_headers`` 解析成 ``{路径规则: [头部行, ...]}``。"""

    rules: dict[str, list[str]] = {}
    current: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if raw[0] not in " \t":
            current = line
            rules.setdefault(current, [])
        elif current is not None:
            rules[current].append(line)
    return rules


# ---- C. Studio 预览响应头（临时副本，随机端口） ------------------------------------


def free_port() -> int:
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


class StudioPreviewHeaderTests(unittest.TestCase):
    """临时副本启动 Studio，检查交互预览路由的沙箱/CSP 响应头与同源保护。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="v43-sec-studio-"))
        cls.addClassCleanup(remove_tree, cls.tmp)
        cls.base = cls.tmp / "repo"
        ignore = shutil.ignore_patterns(
            ".git", ".studio-state", "dist", ".dist-build", ".dist-old", "__pycache__", "*.pyc", ".tmp-*"
        )
        shutil.copytree(REPO_ROOT, cls.base, ignore=ignore)
        cls.port = free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env.pop("COMMENTS_ADMIN_TOKEN", None)
        cls.log_path = cls.tmp / "studio.log"
        cls.log_handle = open(cls.log_path, "wb")
        cls.proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "studio.py", "--no-browser", "--port", str(cls.port)],
            cwd=str(cls.base),
            env=env,
            stdout=cls.log_handle,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 45
        ready = False
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(cls.base_url + "/api/health", timeout=2) as response:
                    if response.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
        if not ready:
            cls._stop()
            log = read_text(cls.log_path)[-2000:]
            raise AssertionError(f"临时 Studio 未能在 45 秒内启动（端口 {cls.port}）：\n{log}")
        cls.work_id = cls._import_tiny_work()

    @classmethod
    def _stop(cls) -> None:
        proc = getattr(cls, "proc", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()
        handle = getattr(cls, "log_handle", None)
        if handle is not None and not handle.closed:
            handle.close()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop()

    @classmethod
    def _request(cls, method: str, path: str, *, body: bytes | None = None, headers: dict[str, str] | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=30)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            return response.status, dict(response.getheaders()), data
        finally:
            conn.close()

    @classmethod
    def _api(cls, payload: dict, *, origin: str | None, host_header: str | None = None) -> tuple[int, dict]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
        if origin is not None:
            headers["Origin"] = origin
        status, _resp_headers, data = cls._request("POST", "/api/manage/platform", body=body, headers=headers)
        try:
            return status, json.loads(data.decode("utf-8", errors="replace"))
        except ValueError:
            return status, {"raw": data[:200].decode("utf-8", errors="replace")}

    @classmethod
    def _import_tiny_work(cls) -> str:
        html = (
            '<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>安全预览样例</title></head>'
            '<body><p id="ok">preview</p><script>window.__qaPreview = true;</script></body></html>'
        )
        import base64

        payload = {
            "action": "interactive.import",
            "filename": "sec-preview.html",
            "data_base64": base64.b64encode(html.encode("utf-8")).decode("ascii"),
            "work_id": "qa-sec-preview",
            "title": "安全预览样例",
        }
        status, result = cls._api(payload, origin=cls.base_url)
        if status != 200 or not result.get("ok"):
            raise AssertionError(f"通过 Studio API 导入预览样例失败：HTTP {status} {result}")
        return "qa-sec-preview"

    def test_preview_route_has_sandbox_csp_and_no_store_headers(self) -> None:
        status, headers, body = self._request(
            "GET", f"/interactive-preview/{self.work_id}/index.html", headers={"Host": f"127.0.0.1:{self.port}"}
        )
        self.assertEqual(status, 200, f"预览路由应返回 200：{status} {body[:200]!r}")
        lower = {key.lower(): value for key, value in headers.items()}
        csp = lower.get("content-security-policy", "")
        self.assertTrue(csp, f"预览响应缺少 Content-Security-Policy：{headers}")
        for directive in (
            "sandbox allow-scripts",
            "default-src 'none'",
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:",
            "connect-src 'none'",
            "frame-src 'none'",
            "object-src 'none'",
            "base-uri 'none'",
            "form-action 'none'",
            "worker-src 'self' blob:",
            "child-src 'none'",
        ):
            with self.subTest(directive=directive):
                self.assertIn(directive, csp, f"预览响应 CSP 缺少：{directive}（实际：{csp}）")
        self.assertNotIn("allow-same-origin", csp, "预览响应 CSP 不应允许 allow-same-origin")
        self.assertEqual(lower.get("referrer-policy"), "no-referrer")
        self.assertEqual(lower.get("x-content-type-options"), "nosniff")
        self.assertIn("no-store", lower.get("cache-control", ""), "预览响应应禁止缓存")
        text = body.decode("utf-8", errors="replace")
        self.assertIn('http-equiv="Content-Security-Policy"', text, "入口 HTML 应注入 CSP meta")
        self.assertIn("form-action 'none'", text, "入口 HTML 的 CSP meta 应保持 form-action 'none'")
        self.assertIn("__edwardFormShim", text, "入口 HTML 应注入合成 submit shim")
        self.assertIn('name="referrer"', text, "入口 HTML 应注入 no-referrer meta")

    def test_preview_route_rejects_path_traversal(self) -> None:
        for path in (
            f"/interactive-preview/{self.work_id}/%2e%2e/manifest.json",
            f"/interactive-preview/{self.work_id}/..%2fmanifest.json",
            f"/interactive-preview/{self.work_id}/%2e%2e%2fwork.json",
        ):
            with self.subTest(path=path):
                status, _headers, body = self._request("GET", path)
                self.assertEqual(status, 404, f"预览路由应拒绝越界路径：{path} → {status} {body[:120]!r}")
                self.assertNotIn(b"source_hash", body, "越界响应不应泄露 state manifest")

    def test_foreign_host_header_is_rejected(self) -> None:
        status, _headers, _body = self._request("GET", "/api/health", headers={"Host": "evil.example"})
        self.assertEqual(status, 421, f"非本机 Host 应返回 421：{status}")

    def test_platform_api_requires_same_origin(self) -> None:
        status, result = self._api({"action": "dashboard"}, origin=None)
        self.assertEqual(status, 403, f"无 Origin 的 /api/manage/platform 应返回 403：{status} {result}")
        status, result = self._api({"action": "dashboard"}, origin="http://evil.example")
        self.assertEqual(status, 403, f"跨站 Origin 应返回 403：{status} {result}")
        status, result = self._api({"action": "dashboard"}, origin=self.base_url)
        self.assertEqual(status, 200, f"同源请求应成功：{status} {result}")
        self.assertTrue(result.get("ok"))

    def test_preview_serves_only_imported_state_not_repo_files(self) -> None:
        # 预览根目录是 state/interactive/<id>/work；仓库根目录文件不可经预览路由读取。
        status, _headers, _body = self._request("GET", f"/interactive-preview/{self.work_id}/%2e%2e%2f%2e%2e%2fmanifest.json")
        self.assertEqual(status, 404)
        status, _headers, _body = self._request("GET", "/interactive-preview/../works.json")
        self.assertEqual(status, 404, "预览路由不应读取仓库 works.json")
        # 正式仓库未被临时 Studio 写入状态（测试副本隔离）。
        self.assertFalse(
            (REPO_ROOT / ".studio-state" / "creation" / "interactive" / self.work_id).exists(),
            "正式仓库不应出现临时预览作品状态",
        )


if __name__ == "__main__":
    unittest.main()
