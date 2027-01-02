"""V4.1 构建契约测试：只读校验仓库当前构建产物与工程配置，不运行 build.py、不写仓库。

* 依赖 ``dist/`` 的用例：仓库里已有构建产物时逐项检查（页面、作品、sitemap、_headers
  指纹长缓存、无原始数据/私有状态、示例文章研究块）；``dist/`` 不存在时整体 skip
  （CI 的单元测试在构建之前运行，dist 不入库，按设计跳过）。
* 不依赖 ``dist/`` 的用例始终执行：requirements.txt 仍只含 markdown、CI 工作流包含
  必需步骤与 ``static/library.js`` 的 node 检查、README/HANDOFF 顶部版本不过时。

PyYAML 只是可选的测试期依赖：可用时解析 ci.yml 做结构断言，缺失时退回简单文本断言。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

REPO_ROOT = Path(__file__).resolve().parents[1]
DIST = REPO_ROOT / "dist"
CI_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
REQUIREMENTS_PATH = REPO_ROOT / "requirements.txt"
README_PATH = REPO_ROOT / "README.md"
HANDOFF_PATH = REPO_ROOT / "HANDOFF.md"

try:  # PyYAML 只是测试期的可选依赖
    import yaml
except ImportError:  # pragma: no cover - 取决于运行环境
    yaml = None

DIST_SKIP_REASON = (
    "dist/ 不存在：先运行 python build.py 再跑构建契约测试"
    "（CI 的单元测试在构建之前，按设计跳过）"
)

# V4.1 的独立页面（中英文）。
REQUIRED_PAGES = (
    "bookshelf.html",
    "tracking.html",
    "library.html",
    "topics/market-watch.html",
    "en/bookshelf.html",
    "en/tracking.html",
    "en/library.html",
    "en/topics/market-watch.html",
)

# sitemap 必须收录的页面路径（去掉域名、末尾斜杠归一化后比较）。
SITEMAP_REQUIRED = (
    "/bookshelf",
    "/tracking",
    "/library",
    "/topics/market-watch",
    "/en/bookshelf",
    "/en/tracking",
    "/en/library",
    "/en/topics/market-watch",
)

SAMPLE_ARTICLE_PAGES = (
    "posts/market-watch-sample.html",
    "en/posts/market-watch-sample.html",
)
SAMPLE_ARTICLE_MARKERS = ("backtest-report", "review-card", "data-snapshot")

RAW_DATA_SUFFIXES = frozenset({".csv", ".tsv", ".xlsx", ".parquet"})
LONG_CACHE_MIN_AGE = 31_536_000  # 一年（秒）
MAX_AGE_RE = re.compile(r"max-age\s*=\s*(\d+)", re.I)

# 顶部版本描述：V4.0.3 或更新；V4.1、V4.2、V4.3、V4.4.1 也接受。V4.0.1/V4.0.2 视为过时。
VERSION_RE = re.compile(r"V4\.(0\.3|1|2|3|4\.1)")

UNITTEST_COMMAND_RE = r"python\s+-m\s+unittest\s+discover\s+-s\s+tests\s+-t\s+\.\s+-v"
PUBLIC_ASSETS_COMMAND_RE = r"python\s+tools/check_public_assets\.py\s+dist"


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


@unittest.skipUnless(DIST.is_dir(), DIST_SKIP_REASON)
class DistContractTests(unittest.TestCase):
    """只读检查仓库当前 dist/；dist 不存在时整体跳过。"""

    # ---- 页面存在性 -----------------------------------------------------

    def test_required_v41_pages_exist(self) -> None:
        for rel in REQUIRED_PAGES:
            with self.subTest(page=rel):
                path = DIST / rel
                self.assertTrue(path.is_file(), f"缺少 V4.1 页面：{rel}")
                self.assertGreater(path.stat().st_size, 500, f"{rel} 体积异常小，可能不是完整页面")
                text = path.read_text(encoding="utf-8", errors="replace")
                self.assertIn("<html", text.lower(), f"{rel} 不像完整 HTML 页面")

    def test_works_pages_exist_with_english_counterparts(self) -> None:
        works_dir = DIST / "works"
        self.assertTrue(works_dir.is_dir(), "缺少 dist/works/ 目录")
        works = sorted(path.name for path in works_dir.glob("*.html"))
        self.assertTrue(works, "dist/works/ 下没有任何作品页")
        self.assertIn("market-watch-sample.html", works, "缺少示例作品页 works/market-watch-sample.html")
        for name in works:
            with self.subTest(work=name):
                en_page = DIST / "en" / "works" / name
                self.assertTrue(en_page.is_file(), f"缺少英文作品页：en/works/{name}")
                self.assertGreater(en_page.stat().st_size, 500, f"en/works/{name} 体积异常小")
                self.assertIn(
                    "<html",
                    en_page.read_text(encoding="utf-8", errors="replace").lower(),
                    f"en/works/{name} 不像完整 HTML 页面",
                )

    # ---- _headers：library 指纹资源长缓存 ---------------------------------

    def test_library_fingerprinted_assets_have_immutable_long_cache(self) -> None:
        headers_path = DIST / "_headers"
        self.assertTrue(headers_path.is_file(), "缺少 dist/_headers")
        rules = parse_headers(headers_path.read_text(encoding="utf-8", errors="replace"))

        # 指纹文件名：library.<至少 8 位十六进制>.js / .css
        library_rules = {
            key: value
            for key, value in rules.items()
            if re.fullmatch(r"/static/library\.[0-9a-fA-F]{8,}\.(?:js|css)", key)
        }
        self.assertTrue(
            any(key.endswith(".js") for key in library_rules),
            "_headers 缺少 /static/library.<指纹>.js 的缓存规则",
        )
        self.assertTrue(
            any(key.endswith(".css") for key in library_rules),
            "_headers 缺少 /static/library.<指纹>.css 的缓存规则",
        )

        for key, header_lines in library_rules.items():
            with self.subTest(rule=key):
                cache_lines = [line for line in header_lines if line.lower().startswith("cache-control:")]
                self.assertTrue(cache_lines, f"{key} 的规则里缺少 Cache-Control")
                value = cache_lines[0]
                self.assertIn("immutable", value.lower(), f"{key} 应使用 immutable 长缓存：{value}")
                age = MAX_AGE_RE.search(value)
                self.assertIsNotNone(age, f"{key} 的 Cache-Control 缺少 max-age：{value}")
                assert age is not None
                self.assertGreaterEqual(
                    int(age.group(1)),
                    LONG_CACHE_MIN_AGE,
                    f"{key} 的 max-age 不足一年：{value}",
                )
                target = DIST / key.lstrip("/")
                self.assertTrue(target.is_file(), f"_headers 指向的指纹文件不存在：{key}")

        # 页面实际引用的 library 指纹资源必须被长缓存规则覆盖（端到端闭环）。
        # 页面里可能是 "static/library.<hash>.js"、"../static/..." 或 "/static/..."，统一归一化成 /static/...。
        for page in ("library.html", "en/library.html"):
            text = (DIST / page).read_text(encoding="utf-8", errors="replace")
            referenced = {
                "/" + match
                for match in re.findall(r"static/library\.[0-9a-fA-F]{8,}\.(?:js|css)", text)
            }
            self.assertTrue(referenced, f"{page} 没有引用带指纹的 library 资源")
            for url in sorted(referenced):
                with self.subTest(page=page, asset=url):
                    self.assertIn(url, library_rules, f"{page} 引用的 {url} 没有 immutable 长缓存规则")

    # ---- sitemap：收录新页面 ---------------------------------------------

    def test_sitemap_includes_new_pages(self) -> None:
        sitemap_path = DIST / "sitemap.xml"
        self.assertTrue(sitemap_path.is_file(), "缺少 dist/sitemap.xml")
        tree = ElementTree.parse(sitemap_path)
        namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        paths = []
        for node in tree.iter(f"{namespace}loc"):
            path = urlsplit((node.text or "").strip()).path
            paths.append(path.rstrip("/") or "/")
        self.assertTrue(paths, "sitemap.xml 没有任何 <loc>")

        for required in SITEMAP_REQUIRED:
            self.assertIn(required, paths, f"sitemap.xml 缺少 {required}")
        self.assertTrue(any(path.startswith("/works/") for path in paths), "sitemap.xml 缺少 /works/ 作品页")
        self.assertTrue(any(path.startswith("/en/works/") for path in paths), "sitemap.xml 缺少 /en/works/ 作品页")

        works = sorted((DIST / "works").glob("*.html"))
        for page in works:
            stem = page.stem
            self.assertIn(f"/works/{stem}", paths, f"sitemap.xml 缺少作品页 /works/{stem}")
            self.assertIn(f"/en/works/{stem}", paths, f"sitemap.xml 缺少英文作品页 /en/works/{stem}")

    # ---- dist 卫生：无原始数据、无私有状态、无 __pycache__ ------------------

    def test_dist_has_no_raw_data_or_studio_state(self) -> None:
        offenders: list[str] = []
        for path in sorted(DIST.rglob("*")):
            rel = path.relative_to(DIST)
            if path.is_file() and path.suffix.lower() in RAW_DATA_SUFFIXES:
                offenders.append(rel.as_posix())
            if ".studio-state" in rel.parts:
                offenders.append(rel.as_posix())
        self.assertEqual(offenders, [], f"dist 不应包含原始数据或私有状态：{offenders[:10]}")

    def test_dist_has_no_pycache_or_compiled_python(self) -> None:
        offenders = [
            path.relative_to(DIST).as_posix()
            for path in sorted(DIST.rglob("*"))
            if path.name == "__pycache__" or path.suffix.lower() == ".pyc"
        ]
        self.assertEqual(offenders, [], f"dist 不应包含 __pycache__ 或 .pyc：{offenders[:10]}")

    # ---- 示例文章：研究块渲染标记 -----------------------------------------

    def test_sample_article_contains_research_blocks(self) -> None:
        for rel in SAMPLE_ARTICLE_PAGES:
            with self.subTest(page=rel):
                path = DIST / rel
                self.assertTrue(path.is_file(), f"缺少示例文章页：{rel}")
                text = path.read_text(encoding="utf-8", errors="replace")
                for marker in SAMPLE_ARTICLE_MARKERS:
                    self.assertIn(marker, text, f"{rel} 缺少研究块渲染标记：{marker}")
                self.assertNotIn("__pycache__", text, f"{rel} 不应出现 __pycache__")


class EngineeringContractTests(unittest.TestCase):
    """不依赖 dist 的工程配置契约；始终执行。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.ci_text = CI_PATH.read_text(encoding="utf-8")
        cls.requirements = REQUIREMENTS_PATH.read_text(encoding="utf-8")

    # ---- requirements.txt：构建依赖仍只有 markdown -------------------------

    def test_requirements_only_contain_markdown(self) -> None:
        lines = []
        for raw in self.requirements.splitlines():
            line = raw.split("#", 1)[0].strip()
            if line:
                lines.append(line)
        names = [re.split(r"[<>=!~;\[\s]", line, maxsplit=1)[0].lower() for line in lines]
        self.assertEqual(
            names,
            ["markdown"],
            f"requirements.txt 应只含 markdown（Pillow/PyYAML 等只装在 CI 测试步骤）：{lines}",
        )
        lowered = self.requirements.lower()
        for forbidden in ("pillow", "cryptography", "pyyaml", "yaml", "requests"):
            self.assertNotIn(forbidden, lowered, f"requirements.txt 不应包含 {forbidden}")

    # ---- CI 工作流 --------------------------------------------------------

    def test_ci_workflow_contains_required_checks(self) -> None:
        text = self.ci_text
        if yaml is None:
            # 没有 PyYAML 时退回简单文本断言，不 skip。
            for snippet in (
                "python -m unittest discover -s tests -t . -v",
                "node tools/check_i18n.js",
                "python tools/check_site.py dist",
                "python tools/audit_performance.py dist",
                "python -m pip install pillow",
                "python tools/check_public_assets.py dist",
                "tools/check_public_assets.py",
                "static/library.js",
            ):
                self.assertIn(snippet, text, f"ci.yml 缺少：{snippet}")
            return

        try:
            workflow = yaml.safe_load(text)
        except yaml.YAMLError as exc:  # pragma: no cover - 失败时给出可读信息
            self.fail(f"ci.yml 不是合法 YAML：{exc}")
        self.assertIsInstance(workflow, dict, "ci.yml 顶层应是映射")
        self.assertIn("jobs", workflow)
        self.assertIn("build", workflow["jobs"])
        steps = workflow["jobs"]["build"]["steps"]
        self.assertIsInstance(steps, list)
        runs = [
            (index, str(step.get("run", "")))
            for index, step in enumerate(steps)
            if isinstance(step, dict) and step.get("run") is not None
        ]

        def indexes(pattern: str) -> list[int]:
            return [index for index, run in runs if re.search(pattern, run)]

        def single(pattern: str, label: str) -> int:
            found = indexes(pattern)
            self.assertEqual(len(found), 1, f"CI 应恰好有一个步骤执行{label}，实际 {len(found)} 个")
            return found[0]

        unittest_index = single(UNITTEST_COMMAND_RE, "单元测试")
        build_index = single(r"python\s+build\.py\b", "构建站点")
        audit_index = single(r"python\s+tools/audit_performance\.py\s+dist", "性能审计")
        check_site_index = single(r"python\s+tools/check_site\.py\s+dist", "产物校验")
        public_index = single(PUBLIC_ASSETS_COMMAND_RE, "公开产物隐私审计")
        single(r"node\s+tools/check_i18n\.js", "双语文案完整性检查")
        single(r"python\s+-m\s+pip\s+install\s+pillow", "Pillow 安装")

        self.assertLess(unittest_index, build_index, "单元测试应在构建之前运行")
        self.assertGreater(audit_index, build_index, "性能审计应在构建之后运行")
        self.assertGreater(check_site_index, build_index, "产物校验应在构建之后运行")
        self.assertGreater(public_index, build_index, "公开产物隐私审计应在构建之后运行")
        self.assertGreater(public_index, audit_index, "公开产物隐私审计应在性能审计之后运行")

        # 新工具应进入 Python 语法检查，避免 CI 跑一个语法坏掉的脚本。
        py_compile_runs = [run for _, run in runs if "py_compile" in run]
        self.assertTrue(py_compile_runs, "CI 应有 Python 语法检查步骤")
        self.assertTrue(
            any("tools/check_public_assets.py" in run for run in py_compile_runs),
            "tools/check_public_assets.py 应加入 Python 语法检查的 py_compile 列表",
        )

        # static/library.js 必须在 node --check 列表里。
        node_runs = [run for _, run in runs if "node --check" in run]
        self.assertTrue(node_runs, "CI 应有 JavaScript 语法检查步骤")
        files: list[str] = []
        for run in node_runs:
            match = re.search(r"for\s+file\s+in\s+(.*?);\s*do", run, re.S)
            if match:
                files.extend(token for token in match.group(1).replace("\\", " ").split() if token)
        self.assertTrue(files, "JavaScript 语法检查步骤里应能解析出 for file in ... 列表")
        self.assertIn("static/library.js", files, "node --check 列表应包含 static/library.js")
        self.assertTrue(all(name.endswith(".js") for name in files), f"node 检查列表混入非 JS 文件：{files}")

    # ---- 文档顶部版本 ------------------------------------------------------

    def test_readme_and_handoff_top_versions_are_current(self) -> None:
        for label, path in (("README.md", README_PATH), ("HANDOFF.md", HANDOFF_PATH)):
            with self.subTest(doc=label):
                text = path.read_text(encoding="utf-8")
                heading = ""
                for line in text.splitlines()[:20]:
                    stripped = line.strip()
                    if stripped.startswith("#") and re.search(r"V\d", stripped):
                        heading = stripped
                        break
                self.assertTrue(heading, f"{label} 顶部 20 行内找不到版本标题")
                self.assertRegex(
                    heading,
                    VERSION_RE,
                    f"{label} 顶部版本过时：应包含 V4.0.3、V4.1、V4.2 或 V4.3，实际标题为「{heading}」",
                )


if __name__ == "__main__":
    unittest.main()
