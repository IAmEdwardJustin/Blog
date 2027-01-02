"""V4.3 文档、日常指南与 CI 契约测试（标准库 unittest；只读、不联网、不写仓库、不依赖 PyYAML）。

覆盖：

1. ``README.md`` / ``HANDOFF.md`` 顶部版本标题是 V4.3「创作平台定型版」，同时保留
   V4.2 / V4.1 / V4.0.x 历史记录（V4.2 小节仍写明其 V4.1 基线与上线状态）。
2. 外部主交接文档（固定在作者本机 ``Blog\\Dependencies\\Edward-Notes-AI-Handoff.md``，
   不在公开仓库内；可用环境变量 ``EDWARD_EXTERNAL_HANDOFF`` 覆盖路径）：顶部有唯一的
   「## 当前基线 · V4.3」，保留 V4.2 本轮记录与历史归档；文档不存在时相关用例 skip。
3. ``docs/DAILY_CREATION_GUIDE.md`` 存在且覆盖创作中心七大分区、真实 Glade 仅本地验收、
   备份/排期边界、25 MiB 与沙箱说明，并由 README 链接。
4. CI 工作流：新增 ``无 PyYAML 回退分支`` 步骤（``python -m unittest tests.test_v43_ci -v``）；
   dist 契约步骤改为 ``python -m unittest tests.test_v41_build_contract tests.test_v42_security
   tests.test_v43_security -v`` 且位于 ``python build.py`` 之后；新增模块进入 ``py_compile``，
   ``studio/platform.js`` / ``static/portfolio.js`` 进入 ``node --check``；既有步骤保留。

全部用文本断言，不导入 PyYAML，因此在没有 PyYAML 的环境（例如 CI 的单元测试步骤）也能跑。
"""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
README_PATH = REPO_ROOT / "README.md"
HANDOFF_PATH = REPO_ROOT / "HANDOFF.md"
GUIDE_PATH = REPO_ROOT / "docs" / "DAILY_CREATION_GUIDE.md"
CI_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"

V43_KEYWORD = "创作平台定型版"
V42_KEYWORD = "研究可信度与阅读细节"

EXTERNAL_HANDOFF = Path(
    os.environ.get("EDWARD_EXTERNAL_HANDOFF", "").strip()
    or (REPO_ROOT.parents[1] / "Dependencies" / "Edward-Notes-AI-Handoff.md")
)
EXTERNAL_SKIP_REASON = (
    "外部主交接文档不在当前环境（固定在作者本机 Blog\\Dependencies 下，不进公开仓库）；"
    "已跳过外部文档断言"
)

DIST_CONTRACT_COMMAND = (
    "python -m unittest tests.test_v41_build_contract tests.test_v42_security tests.test_v43_security -v"
)
NO_YAML_COMMAND = "python -m unittest tests.test_v43_ci -v"


def first_version_heading(text: str, limit: int = 20) -> tuple[int, str]:
    """返回顶部 ``limit`` 行内第一个含版本号（V数字）的标题：``(行号, 标题)``。"""

    for lineno, line in enumerate(text.splitlines()[:limit], 1):
        stripped = line.strip()
        if stripped.startswith("#") and re.search(r"V\d", stripped):
            return lineno, stripped
    return 0, ""


def section_text(text: str, heading_pattern: str, *, max_lines: int | None = None) -> str:
    """取标题匹配 ``heading_pattern`` 的二级小节正文（到下一个 ``## `` 标题为止）。"""

    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines if max_lines is None else lines[:max_lines]):
        if re.match(heading_pattern, line):
            start = index
            break
    if start is None:
        return ""
    body = [lines[start]]
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body)


def named_step_block(text: str, name: str) -> str:
    """按步骤名取出 CI 步骤块文本（从 ``- name:`` 行到下一个同级步骤）。"""

    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^(\s*)-\s+name:\s*(.+?)\s*$", line)
        if not match or match.group(2) != name:
            continue
        indent = len(match.group(1))
        body = [line]
        for follower in lines[index + 1 :]:
            stripped = follower.strip()
            if stripped and (len(follower) - len(follower.lstrip())) <= indent and re.match(r"^\s*-\s", follower):
                break
            body.append(follower)
        return "\n".join(body)
    return ""


def node_check_files(ci_text: str) -> list[str]:
    """从 ``for file in ...; do`` 循环里取出 ``node --check`` 的文件列表。"""

    match = re.search(r"for\s+file\s+in\s+(.*?);\s*do", ci_text, re.S)
    if not match:
        return []
    return [token for token in match.group(1).replace("\\", " ").split() if token]


def py_compile_files(ci_text: str) -> list[str]:
    """从 ``python -m py_compile \\`` 续行块里取出被检查的 Python 文件。"""

    match = re.search(r"python\s+-m\s+py_compile\s+((?:[^\n]*\\\n)*[^\n]*)", ci_text)
    if not match:
        return []
    block = match.group(1).replace("\\", " ")
    return [token for token in block.split() if token.endswith(".py")]


# ---- README / HANDOFF ----------------------------------------------------------


class RepoDocsV43Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.readme = README_PATH.read_text(encoding="utf-8")
        cls.handoff = HANDOFF_PATH.read_text(encoding="utf-8")

    def test_readme_top_heading_is_v441(self) -> None:
        lineno, heading = first_version_heading(self.readme)
        self.assertTrue(heading, "README.md 顶部 20 行内找不到版本标题")
        self.assertLessEqual(lineno, 10, f"README.md 的 V4.4.1 标题应位于顶部，实际在第 {lineno} 行")
        self.assertEqual(heading, "## V4.4.1 · 创作体验完善版", f"README.md 顶部标题应为约定的 V4.4.1 标题：{heading}")

    def test_handoff_top_heading_is_v441(self) -> None:
        lineno, heading = first_version_heading(self.handoff)
        self.assertTrue(heading, "HANDOFF.md 顶部 20 行内找不到版本标题")
        self.assertLessEqual(lineno, 10, f"HANDOFF.md 的 V4.4.1 标题应位于顶部，实际在第 {lineno} 行")
        self.assertRegex(heading, r"^## V4\.4\.1 · 创作体验完善版", f"HANDOFF.md 顶部应为 V4.4.1 创作体验完善版：{heading}")
        self.assertIn("创作体验完善版", heading)

    def test_v43_section_describes_the_round(self) -> None:
        readme_section = section_text(self.readme, r"^## V4\.3\b")
        handoff_section = section_text(self.handoff, r"^## V4\.3\b")
        self.assertTrue(readme_section, "README.md 找不到 V4.3 小节")
        self.assertTrue(handoff_section, "HANDOFF.md 找不到 V4.3 小节")
        for label, section in (("README.md", readme_section), ("HANDOFF.md", handoff_section)):
            with self.subTest(doc=label):
                self.assertIn("Glade", section, f"{label} 的 V4.3 小节应说明真实 Glade 只做本地验收")
                self.assertRegex(
                    section,
                    r"本地|不公开|不进入|仅.*验收|隔离",
                    f"{label} 的 V4.3 小节应写明真实 Glade 仅本地/隔离验收、不公开",
                )
                self.assertIn("创作", section, f"{label} 的 V4.3 小节应说明创作平台主题")
        # README 的 V4.3 说明应覆盖创作中心、备份/排期与无 PyYAML 回退。
        for needle in ("创作中心", "备份", "排期", "PyYAML", "docs/DAILY_CREATION_GUIDE.md"):
            with self.subTest(readme_needle=needle):
                self.assertIn(needle, readme_section, f"README.md 的 V4.3 小节应包含：{needle}")
        # HANDOFF 的 V4.3 记录应写明基于 V4.2 基线 0c3bd0c。
        self.assertIn("0c3bd0c", handoff_section, "HANDOFF.md 的 V4.3 小节应写明 V4.2 基线提交 0c3bd0c")
        self.assertIn("不公开", handoff_section, "HANDOFF.md 的 V4.3 小节应写明真实 Glade 不公开")

    def test_v42_and_v41_history_are_retained(self) -> None:
        for needle in (
            "## V4.2 · 研究可信度与阅读细节",
            "## V4.1 · 体验完善",
            "## V4.0.1 · 书架与「市场追踪」独立页面",
        ):
            with self.subTest(doc="README.md", needle=needle):
                self.assertIn(needle, self.readme, f"README.md 不应删除历史记录：{needle}")
        for needle in (
            "## V4.2 · 研究可信度与阅读细节",
            "## V4.1 · 体验完善",
            "## V4.0.3 · 移除数学栏目页的示例函数图像",
            "## V4.0.2 · 发布确认合并为一层",
            "## V4.0.1 · 独立书架页与「市场追踪」页",
        ):
            with self.subTest(doc="HANDOFF.md", needle=needle):
                self.assertIn(needle, self.handoff, f"HANDOFF.md 不应删除历史记录：{needle}")

    def test_v42_section_still_records_v41_baseline(self) -> None:
        readme_section = section_text(self.readme, r"^## V4\.2\b")
        handoff_section = section_text(self.handoff, r"^## V4\.2\b")
        self.assertTrue(readme_section, "README.md 找不到 V4.2 小节")
        self.assertTrue(handoff_section, "HANDOFF.md 找不到 V4.2 小节")
        for label, section in (("README.md", readme_section), ("HANDOFF.md", handoff_section)):
            with self.subTest(doc=label):
                self.assertIn("V4.1", section, f"{label} 的 V4.2 小节应保留 V4.1 基线")
                self.assertIn("c04db69", section, f"{label} 的 V4.2 小节应保留 V4.1 基线提交 c04db69")
                self.assertIn(V42_KEYWORD, section, f"{label} 的 V4.2 小节应保留本轮主题")
                self.assertRegex(
                    section,
                    r"开发中|本地|尚未部署|尚未提交|未部署|已上线|已部署",
                    f"{label} 的 V4.2 小节应保留当时的状态说明",
                )
        self.assertIn("e2020ce", handoff_section, "HANDOFF.md 的 V4.2 小节应保留上线提交 e2020ce")

    def test_version_order_is_v43_then_v42_then_v41(self) -> None:
        for label, text in (("README.md", self.readme), ("HANDOFF.md", self.handoff)):
            with self.subTest(doc=label):
                v43 = text.index("## V4.3 ·")
                v42 = text.index("## V4.2 ·")
                v41 = text.index("## V4.1 ·")
                self.assertLess(v43, v42, f"{label} 的 V4.3 记录应在 V4.2 之前")
                self.assertLess(v42, v41, f"{label} 的 V4.2 记录应在 V4.1 历史之前")

    def test_readme_links_daily_creation_guide(self) -> None:
        self.assertIn("docs/DAILY_CREATION_GUIDE.md", self.readme, "README.md 应链接日常创作指南")
        self.assertTrue(GUIDE_PATH.is_file(), "缺少 docs/DAILY_CREATION_GUIDE.md")

    def test_external_handoff_is_not_committed_into_repo(self) -> None:
        self.assertFalse(
            (REPO_ROOT / "Edward-Notes-AI-Handoff.md").exists(),
            "外部主交接文档不应出现在公开仓库根目录",
        )
        self.assertFalse(
            (REPO_ROOT / "Dependencies" / "Edward-Notes-AI-Handoff.md").exists(),
            "外部主交接文档不应出现在公开仓库子目录",
        )


# ---- 日常创作指南 ---------------------------------------------------------------


class DailyCreationGuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = GUIDE_PATH.read_text(encoding="utf-8")

    def test_guide_is_substantial_and_titled_v441(self) -> None:
        self.assertGreater(len(self.text), 3000, "docs/DAILY_CREATION_GUIDE.md 内容过短，不像完整指南")
        heading = next((line for line in self.text.splitlines() if line.startswith("# ")), "")
        self.assertIn("V4.4.1", heading, f"日常创作指南标题应标明 V4.4.1：{heading}")
        self.assertIn("日常创作指南", heading)

    def test_guide_covers_all_creation_center_tabs(self) -> None:
        for label in ("创作档案", "收件箱", "素材库", "导入", "交互作品", "作品集", "发布与迁移"):
            with self.subTest(tab=label):
                self.assertIn(label, self.text, f"日常创作指南应说明创作中心分区：{label}")
        self.assertIn("[data-platform-open]", self.text, "指南应说明创作中心入口按钮")

    def test_guide_states_glade_is_local_only(self) -> None:
        self.assertIn("Glade", self.text)
        self.assertIn("只应在本机预览与验收", self.text, "指南应写明真实 Glade 只在本机预览验收")
        self.assertRegex(self.text, r"不会把它写进公开仓库|不进入公开仓库|不公开", "指南应写明真实 Glade 不公开")

    def test_guide_states_backup_and_schedule_boundaries(self) -> None:
        self.assertIn("不包含", self.text, "指南应说明备份不包含的内容")
        for needle in ("凭据", "排期", "备份自身"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text, f"指南的备份边界应提到：{needle}")
        self.assertIn("自动 Git commit", self.text, "指南应说明排期只做本地发布、不自动提交")
        self.assertIn("push", self.text, "指南应说明排期不 push")
        self.assertIn("关机", self.text, "指南应如实说明关机期间不执行排期")

    def test_guide_states_size_and_sandbox_limits(self) -> None:
        self.assertIn("25 MiB", self.text, "指南应写明公开单文件 25 MiB 上限")
        self.assertIn("sandbox", self.text, "指南应说明交互作品沙箱")
        self.assertIn("allow-scripts", self.text, "指南应写明 iframe sandbox=allow-scripts")
        self.assertIn("显式", self.text, "指南应强调公开资源需显式选择")
        self.assertIn("R2", self.text, "指南应说明 R2 仅可选/未启用")


# ---- 外部主交接文档 -------------------------------------------------------------


@unittest.skipUnless(EXTERNAL_HANDOFF.is_file(), EXTERNAL_SKIP_REASON)
class ExternalHandoffV43Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = EXTERNAL_HANDOFF.read_text(encoding="utf-8")
        cls.lines = cls.text.splitlines()

    def _archive_index(self) -> int:
        for index, line in enumerate(self.lines):
            if re.match(r"^## 历史归档", line):
                return index
        self.fail("外部交接文档缺少「## 历史归档」区")

    def _top_index(self) -> int:
        for index, line in enumerate(self.lines):
            if re.match(r"^## 当前基线", line):
                return index
        self.fail("外部交接文档缺少「## 当前基线」区")

    def test_external_handoff_stays_outside_public_repo(self) -> None:
        resolved = EXTERNAL_HANDOFF.resolve()
        repo = REPO_ROOT.resolve()
        self.assertNotIn(repo, resolved.parents, "外部主交接文档必须位于公开仓库之外")
        self.assertNotEqual(resolved, repo)

    def test_top_has_unique_v43_current_baseline(self) -> None:
        top_index = self._top_index()
        archive_index = self._archive_index()
        self.assertLess(top_index, archive_index, "「当前基线」必须位于「历史归档」之前")
        current_headings = [line for line in self.lines[:archive_index] if re.match(r"^## 当前基线", line)]
        self.assertEqual(len(current_headings), 1, f"顶部应只有一个「当前基线」标题：{current_headings}")
        self.assertRegex(
            current_headings[0],
            r"^## 当前基线 · V4\.3（",
            f"顶部当前基线应为「## 当前基线 · V4.3（…）」：{current_headings[0]}",
        )
        self.assertIn(V43_KEYWORD, current_headings[0], "顶部 V4.3 基线标题应写明「创作平台定型版」")
        self.assertNotRegex(current_headings[0], r"V3\.|V4\.0", "顶部当前基线标题不应还是 V3.x / V4.0.x")

        top = "\n".join(self.lines[:archive_index])
        self.assertIn("V4.2", top, "顶部应写明 V4.3 基于 V4.2")
        self.assertIn("0c3bd0c", top, "顶部应写明 V4.2 基线提交 0c3bd0c")
        self.assertIn("唯一", top, "顶部应声明这是唯一有效的当前基线")
        self.assertIn("历史", top, "顶部应提示后文历史记录不代表现状")
        self.assertRegex(
            top,
            r"本地验收中|开发中|本地|尚未部署|尚未提交|未部署|已上线|已部署",
            "顶部应说明 V4.3 当前状态",
        )
        self.assertIn("Glade", top, "顶部应写明真实 Glade 只做本地验收/不公开")
        self.assertRegex(top, r"不公开|仅做本地验收|只做本地验收|本地验收", "顶部应写明 Glade 的本地验收边界")

    def test_v42_record_and_history_are_retained(self) -> None:
        self.assertIn("### V4.2 本轮记录 · 研究可信度与阅读细节", self.text, "外部交接应保留 V4.2 本轮记录")
        self.assertIn("V4.2 本轮记录", self.text)
        self.assertIn(V42_KEYWORD, self.text)
        self.assertIn("e2020ce", self.text, "外部交接应保留 V4.2 上线提交 e2020ce")
        for agent in ("Agent A", "Agent B", "Agent C", "Agent D"):
            self.assertIn(agent, self.text, f"V4.2 记录应保留 {agent} 的工作摘要")
        for needle in (
            "V4.1 体验完善、研究工作台与工程收尾已上线",
            "`c04db69`",
            "V4.0.1 独立书架与「市场追踪」页已上线",
            "V4.0.3 移除数学栏目页示例函数图像",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text, f"外部交接应保留最近里程碑记录：{needle}")

    def test_v43_record_is_present(self) -> None:
        self.assertIn("### V4.3 本轮记录 · 创作平台定型版", self.text, "外部交接应新增 V4.3 本轮记录")
        self.assertIn("Agent qa", self.text, "V4.3 记录应包含 QA 的独立验收摘要")
        self.assertIn("submit shim", self.text, "V4.3 记录应说明真实 Glade 循环按钮的合成 submit shim 修复")
        self.assertIn("R2", self.text, "V4.3 记录应说明 R2 仅为可选接口/文档")
        self.assertIn("不 push/deploy", self.text, "V4.3 记录应说明排期不推送/部署")

    def test_history_archive_is_marked_and_keeps_original_text(self) -> None:
        archive_index = self._archive_index()
        archive = "\n".join(self.lines[archive_index:])
        self.assertIn("仅作历史参考", archive, "历史归档区应明确标注仅作历史参考")
        v36 = [line for line in self.lines if line.startswith("### V3.6 当时基线")]
        self.assertEqual(len(v36), 1, f"应有一条标注历史的 V3.6 当时基线标题：{v36}")
        self.assertIn("历史", v36[0])
        self.assertIn("已部署 main dcb680580e4407919a764924b95738e53716ded4", self.text, "V3.6 原文应保留")
        for needle in ("### 0. 速读（历史）", "### V3.2–3.5 历史记录", "### V3.1 历史记录"):
            with self.subTest(needle=needle):
                self.assertIn(needle, archive, f"历史归档区应保留：{needle}")
        self.assertIn("#### 0.2 本轮交付（按用户能感知的方向）", archive)
        self.assertIn("## 长期写作方向", self.text)
        self.assertIn("历史说明（2027-01-02 10:03 原文）", self.text)

    def test_stale_current_claims_are_removed(self) -> None:
        self.assertNotIn("当前线上为 V4.1", self.text, "旧的「当前线上为 V4.1」应已清理")
        self.assertNotIn("## V3.6 当前基线", self.text, "V3.6 不应再以「当前基线」出现")
        self.assertNotIn("## 最新进度与下一步", self.text, "旧「最新进度与下一步」标题应已让位于唯一当前基线")
        self.assertNotRegex(self.text, r"(?m)^## 当前基线.*V3\.", "不应再有 V3.x 的当前基线标题")


# ---- CI 工作流（纯文本解析，不依赖 PyYAML） ---------------------------------------


class CiV43ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ci_text = CI_PATH.read_text(encoding="utf-8")

    def test_no_pyyaml_fallback_step_exists(self) -> None:
        block = named_step_block(self.ci_text, "无 PyYAML 回退分支")
        self.assertTrue(block, "CI 缺少「无 PyYAML 回退分支」步骤")
        self.assertRegex(block, r"run:\s*" + re.escape(NO_YAML_COMMAND), f"该步骤应运行 `{NO_YAML_COMMAND}`：{block}")
        self.assertEqual(self.ci_text.count(NO_YAML_COMMAND), 1, "无 PyYAML 回退步骤命令应只出现一次")

    def test_dist_contract_step_includes_v43_security_and_runs_after_build(self) -> None:
        self.assertEqual(
            self.ci_text.count(DIST_CONTRACT_COMMAND),
            1,
            f"CI 应恰好有一处运行 `{DIST_CONTRACT_COMMAND}`",
        )
        self.assertGreater(
            self.ci_text.index(DIST_CONTRACT_COMMAND),
            self.ci_text.rindex("python build.py"),
            "dist 契约与隐私边界测试（含 test_v43_security）必须在 python build.py 之后运行",
        )
        for module in ("tests.test_v41_build_contract", "tests.test_v42_security", "tests.test_v43_security"):
            with self.subTest(module=module):
                self.assertIn(module, DIST_CONTRACT_COMMAND)
        # 旧的两模块命令不应再作为独立步骤残留。
        self.assertNotIn(
            "python -m unittest tests.test_v41_build_contract tests.test_v42_security -v",
            self.ci_text,
            "旧的 dist 契约命令应已更新为包含 test_v43_security",
        )

    def test_existing_ci_steps_are_preserved(self) -> None:
        for pattern, label in (
            (r"python\s+-m\s+unittest\s+discover\s+-s\s+tests\s+-t\s+\.\s+-v", "全量单元测试"),
            (r"python\s+build\.py\b", "构建站点"),
            (r"python\s+tools/audit_performance\.py\s+dist", "性能审计"),
            (r"python\s+tools/check_site\.py\s+dist", "产物校验"),
            (r"python\s+tools/check_public_assets\.py\s+dist", "公开产物隐私审计"),
            (r"node\s+tools/check_i18n\.js", "双语文案完整性"),
            (r"python\s+-m\s+pip\s+install\s+pillow", "Pillow 安装"),
        ):
            with self.subTest(step=label):
                self.assertRegex(self.ci_text, pattern, f"CI 既有步骤不应丢失：{label}")

    def test_new_python_modules_are_compiled(self) -> None:
        files = py_compile_files(self.ci_text)
        self.assertTrue(files, "CI 的 py_compile 步骤应能解析出文件列表")
        for name in (
            "creation_common.py",
            "platform_schema.py",
            "platform_api.py",
            "interactive.py",
            "media_library.py",
            "creation_inbox.py",
            "creation_importers.py",
            "works_registry.py",
            "creation_templates.py",
            "references.py",
            "portfolio.py",
            "creation_drafts.py",
            "platform_ops.py",
            "platform_backup.py",
            "platform_schedule.py",
        ):
            with self.subTest(module=name):
                self.assertIn(name, files, f"CI 的 py_compile 列表应包含 V4.3 新模块：{name}")
        for name in ("build.py", "studio.py", "tools/check_public_assets.py", "tools/check_site.py"):
            with self.subTest(legacy=name):
                self.assertIn(name, files, f"py_compile 列表不应丢失既有文件：{name}")

    def test_new_javascript_is_syntax_checked(self) -> None:
        files = node_check_files(self.ci_text)
        self.assertTrue(files, "CI 的 node --check 步骤应能解析出文件列表")
        for name in ("studio/platform.js", "static/portfolio.js"):
            with self.subTest(script=name):
                self.assertIn(name, files, f"node --check 列表应包含 V4.3 新脚本：{name}")
        for name in (
            "static/main.js",
            "static/library.js",
            "static/i18n.js",
            "studio/studio.js",
            "studio/research.js",
            "functions/api/comments.js",
        ):
            with self.subTest(legacy=name):
                self.assertIn(name, files, f"node --check 列表不应丢失既有脚本：{name}")
        self.assertTrue(all(name.endswith(".js") for name in files), f"node 检查列表混入非 JS 文件：{files}")

    def test_v43_test_modules_exist(self) -> None:
        for name in (
            "test_v43_acceptance.py",
            "test_v43_browser.py",
            "test_v43_security.py",
            "test_v43_ci.py",
            "test_v43_docs.py",
        ):
            with self.subTest(module=name):
                self.assertTrue((REPO_ROOT / "tests" / name).is_file(), f"缺少 tests/{name}")

    def test_ci_workflow_is_valid_yaml_shape_by_text(self) -> None:
        # 不依赖 PyYAML 的结构性文本断言：jobs/build/steps 层级存在，且步骤名不重复。
        self.assertIn("jobs:", self.ci_text)
        self.assertIn("build:", self.ci_text)
        self.assertIn("steps:", self.ci_text)
        names = re.findall(r"(?m)^\s*-\s+name:\s*(.+?)\s*$", self.ci_text)
        self.assertTrue(names, "CI 应包含命名步骤")
        duplicates = sorted({name for name in names if names.count(name) > 1})
        self.assertEqual(duplicates, [], f"CI 步骤名不应重复：{duplicates}")


if __name__ == "__main__":
    unittest.main()
