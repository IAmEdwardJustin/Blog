"""V4.2 文档与 CI 契约测试（标准库 unittest；只读、不联网、不写仓库）。

覆盖三件事：

1. README.md / HANDOFF.md 顶部版本标题是当前 V4.3「创作平台定型版」，并保留
   V4.2 / V4.1 / V4.0.x 历史记录，不把已清理的过时“当前/仍未完成”描述带回来。
2. 外部主交接文档（固定在作者本机 ``Blog\\Dependencies\\Edward-Notes-AI-Handoff.md``，
   不在公开仓库内；可用环境变量 ``EDWARD_EXTERNAL_HANDOFF`` 覆盖路径）：
   顶部有唯一的「当前基线 · V4.3」，写明上一稳定基线 V4.2 `0c3bd0c`；V3.6 等过时的
   “当前基线”原文移入「历史归档」区并标注历史；V4.0.x / V4.1 / V4.2 记录保留。
   外部文档在 CI / 其它机器上不存在时，相关用例 skip（不视为失败）。
3. CI 工作流在 ``python build.py`` 之后新增并只新增一步
    ``python -m unittest tests.test_v41_build_contract tests.test_v42_security tests.test_v43_security -v``，
   让依赖 ``dist/`` 的契约与隐私边界审计在 CI 中真正运行；既有步骤保留。

PyYAML 只是测试期可选依赖：可用时解析 ci.yml 做结构断言，缺失时退回文本断言。
"""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
README_PATH = REPO_ROOT / "README.md"
HANDOFF_PATH = REPO_ROOT / "HANDOFF.md"
CI_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"

V42_KEYWORD = "研究可信度与阅读细节"
V43_KEYWORD = "创作平台定型版"

# 外部主交接文档：仓库在 Blog\Edward-Notes-Publish\my-blog，文档在 Blog\Dependencies\。
# 可用环境变量覆盖；不存在时外部文档用例 skip。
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

try:  # PyYAML 只是测试期的可选依赖
    import yaml
except ImportError:  # pragma: no cover - 取决于运行环境
    yaml = None


def first_version_heading(text: str, limit: int = 20) -> tuple[int, str]:
    """返回顶部 ``limit`` 行内第一个含版本号（V数字）的标题：``(行号, 标题)``。"""

    for lineno, line in enumerate(text.splitlines()[:limit], 1):
        stripped = line.strip()
        if stripped.startswith("#") and re.search(r"V\d", stripped):
            return lineno, stripped
    return 0, ""


def section_text(text: str, heading_pattern: str, *, max_lines: int = 80) -> str:
    """取标题匹配 ``heading_pattern`` 的二级小节正文（到下一个 ``## `` 标题为止）。"""

    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines[:max_lines]):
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


# ---- README / HANDOFF ----------------------------------------------------------


class RepoDocsV42Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.readme = README_PATH.read_text(encoding="utf-8")
        cls.handoff = HANDOFF_PATH.read_text(encoding="utf-8")

    def test_readme_top_heading_is_v43(self) -> None:
        lineno, heading = first_version_heading(self.readme)
        self.assertTrue(heading, "README.md 顶部 20 行内找不到版本标题")
        self.assertLessEqual(lineno, 10, f"README.md 的 V4.3 标题应位于顶部，实际在第 {lineno} 行")
        self.assertRegex(heading, r"V4\.3", f"README.md 顶部版本应为 V4.3，实际：{heading}")
        self.assertIn(V43_KEYWORD, heading, f"README.md 顶部标题应含「{V43_KEYWORD}」：{heading}")

    def test_handoff_top_heading_is_v43(self) -> None:
        lineno, heading = first_version_heading(self.handoff)
        self.assertTrue(heading, "HANDOFF.md 顶部 20 行内找不到版本标题")
        self.assertLessEqual(lineno, 10, f"HANDOFF.md 的 V4.3 标题应位于顶部，实际在第 {lineno} 行")
        self.assertRegex(heading, r"V4\.3", f"HANDOFF.md 顶部版本应为 V4.3，实际：{heading}")
        self.assertIn(V43_KEYWORD, heading, f"HANDOFF.md 顶部标题应含「{V43_KEYWORD}」：{heading}")

    def test_v42_section_records_v41_baseline(self) -> None:
        readme_section = section_text(self.readme, r"^## V4\.2\b")
        handoff_section = section_text(self.handoff, r"^## V4\.2\b")
        self.assertTrue(readme_section, "README.md 找不到 V4.2 小节")
        self.assertTrue(handoff_section, "HANDOFF.md 找不到 V4.2 小节")
        for label, section in (("README.md", readme_section), ("HANDOFF.md", handoff_section)):
            with self.subTest(doc=label):
                self.assertIn("V4.1", section, f"{label} 的 V4.2 小节应写明基线 V4.1")
                self.assertIn("c04db69", section, f"{label} 的 V4.2 小节应写明已上线基线提交 c04db69")
                self.assertIn(V42_KEYWORD, section, f"{label} 的 V4.2 小节应含本轮主题")
                # 状态措辞必须诚实：允许“开发中/本地已验证/尚未部署”，或部署后由 lead 改写为
                # “已上线/已部署”；但不得出现旧版本号冒充本轮。
                self.assertRegex(
                    section,
                    r"开发中|本地|尚未部署|尚未提交|未部署|已上线|已部署",
                    f"{label} 的 V4.2 小节应说明当前状态（开发中/本地已验证/未部署或已上线）",
                )

    def test_history_records_are_retained(self) -> None:
        for needle in ("## V4.1 · 体验完善", "## V4.0.1 · 书架与「市场追踪」独立页面"):
            with self.subTest(doc="README.md", needle=needle):
                self.assertIn(needle, self.readme, f"README.md 不应删除历史记录：{needle}")
        for needle in (
            "## V4.1 · 体验完善",
            "## V4.0.3 · 移除数学栏目页的示例函数图像",
            "## V4.0.2 · 发布确认合并为一层",
            "## V4.0.1 · 独立书架页与「市场追踪」页",
        ):
            with self.subTest(doc="HANDOFF.md", needle=needle):
                self.assertIn(needle, self.handoff, f"HANDOFF.md 不应删除历史记录：{needle}")

    def test_v42_is_listed_before_v41_history(self) -> None:
        for label, text in (("README.md", self.readme), ("HANDOFF.md", self.handoff)):
            with self.subTest(doc=label):
                self.assertLess(
                    text.index("V4.2"),
                    text.index("## V4.1 ·"),
                    f"{label} 的 V4.2 记录应位于 V4.1 历史之前",
                )

    def test_stale_current_wording_was_cleaned(self) -> None:
        # README：旧开发分支“目前…尚未上线”与旧 V4.1“本轮…（见文末记录）”措辞。
        self.assertNotIn("这一版目前在本地开发分支", self.readme)
        self.assertNotIn("> 本轮在 V4.0.3 基础上做体验与工程收尾，已上线（见文末记录）。", self.readme)
        # HANDOFF：V3.8–V4.0 当时“仍未完成”的条目已由 V4.1 补齐，不能继续冒充待办。
        self.assertNotIn("- **仍未完成**：数据快照独立版本库/差异 UI", self.handoff)
        self.assertNotIn("### 仍存在的限制\n- 图表工具预览为块文本预览", self.handoff)
        self.assertIn("当时仍未完成", self.handoff)
        self.assertIn("当时仍存在的限制", self.handoff)

    def test_external_handoff_is_not_committed_into_repo(self) -> None:
        self.assertFalse(
            (REPO_ROOT / "Edward-Notes-AI-Handoff.md").exists(),
            "外部主交接文档不应出现在公开仓库根目录",
        )
        self.assertFalse(
            (REPO_ROOT / "Dependencies" / "Edward-Notes-AI-Handoff.md").exists(),
            "外部主交接文档不应出现在公开仓库子目录",
        )


# ---- 外部主交接文档 -------------------------------------------------------------


@unittest.skipUnless(EXTERNAL_HANDOFF.is_file(), EXTERNAL_SKIP_REASON)
class ExternalHandoffTests(unittest.TestCase):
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
        self.assertEqual(resolved.parent.name, "Dependencies")

    def test_top_has_unique_v43_current_baseline(self) -> None:
        top_index = self._top_index()
        archive_index = self._archive_index()
        self.assertLess(top_index, archive_index, "「当前基线」必须位于「历史归档」之前")
        # 顶部当前基线只出现一次，且标题就是 V4.3。
        current_headings = [
            line for line in self.lines[:archive_index] if re.match(r"^## 当前基线", line)
        ]
        self.assertEqual(len(current_headings), 1, f"顶部应只有一个「当前基线」标题：{current_headings}")
        self.assertRegex(current_headings[0], r"V4\.3", f"顶部当前基线应为 V4.3：{current_headings[0]}")
        self.assertNotRegex(current_headings[0], r"V3\.|V4\.0", "顶部当前基线标题不应还是 V3.x / V4.0.x")

        top = "\n".join(self.lines[:archive_index])
        self.assertIn(V43_KEYWORD, top, "顶部 V4.3 基线应写明本轮主题")
        self.assertIn("V4.2", top, "顶部应写明上一稳定基线 V4.2")
        self.assertIn("0c3bd0c", top, "顶部应写明上一稳定基线提交 0c3bd0c")
        self.assertRegex(top, r"V4\.3", "顶部应写明本轮版本 V4.3")
        self.assertRegex(
            top,
            r"开发中|本地|尚未部署|尚未提交|未部署|已上线|已部署",
            "顶部应说明 V4.3 当前状态（开发中/本地已验证/未部署或已上线）",
        )
        # 顶部必须明确“唯一当前基线”的约定，避免旧段落再冒充现状。
        self.assertIn("唯一", top, "顶部应声明这是唯一有效的当前基线")
        self.assertIn("历史", top, "顶部应提示后文历史记录不代表现状")

    def test_stale_current_claims_are_removed(self) -> None:
        self.assertNotIn("当前线上为 V4.1", self.text, "旧的「当前线上为 V4.1」应改为最近一次已上线/以文首为准")
        self.assertNotIn("## V3.6 当前基线", self.text, "V3.6 不应再以「当前基线」出现")
        self.assertNotIn("## 最新进度与下一步", self.text, "旧「最新进度与下一步」标题应已让位于唯一 V4.2 基线")
        self.assertNotRegex(self.text, r"(?m)^## 当前基线.*V3\.", "不应再有 V3.x 的当前基线标题")

    def test_history_archive_is_marked_and_keeps_original_text(self) -> None:
        archive_index = self._archive_index()
        archive = "\n".join(self.lines[archive_index:])
        self.assertIn("仅作历史参考", archive, "历史归档区应明确标注仅作历史参考")
        # V3.6 原文保留，但标题标注为“当时基线/历史”，并位于归档区之内。
        v36 = [line for line in self.lines if line.startswith("### V3.6 当时基线")]
        self.assertEqual(len(v36), 1, f"应有一条标注历史的 V3.6 当时基线标题：{v36}")
        self.assertIn("历史", v36[0])
        self.assertIn(
            "已部署 main dcb680580e4407919a764924b95738e53716ded4",
            self.text,
            "V3.6 原文应保留，不应删除历史",
        )
        # 速读、V3.2–3.5、V3.1 等旧“当前”描述都应在归档区内且带历史标记。
        for needle in ("### 0. 速读（历史）", "### V3.2–3.5 历史记录", "### V3.1 历史记录"):
            with self.subTest(needle=needle):
                self.assertIn(needle, archive, f"历史归档区应保留：{needle}")
        archive_start = archive_index
        for needle in ("### V3.6 当时基线", "### 0. 速读（历史）", "### V3.2–3.5 历史记录"):
            line_index = next(i for i, line in enumerate(self.lines) if line.startswith(needle))
            self.assertGreater(line_index, archive_start, f"{needle} 应在「历史归档」之后")
        # 原文保留：V3.0 速读的交付表、踩坑条目仍在。
        self.assertIn("#### 0.2 本轮交付（按用户能感知的方向）", archive)
        self.assertIn("#### 0.3 本轮踩过的坑与解决办法（可直接复用）", archive)

    def test_recent_v40_v41_records_and_v42_record_are_present(self) -> None:
        for needle in (
            "V4.0.1 独立书架与「市场追踪」页已上线",
            "V4.0.2 发布确认合并为一层",
            "V4.0.3 移除数学栏目页示例函数图像",
            "V4.1 体验完善、研究工作台与工程收尾已上线",
            "`c04db69`",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text, f"外部交接文档应保留最近记录：{needle}")
        self.assertIn("V4.2 本轮记录", self.text, "外部交接文档应新增 V4.2 记录")
        for agent in ("Agent A", "Agent B", "Agent C", "Agent D"):
            self.assertIn(agent, self.text, f"V4.2 记录应包含 {agent} 的工作摘要")
        self.assertIn("研究可信度", self.text)
        self.assertIn("阅读细节", self.text)

    def test_old_milestone_paragraphs_are_marked_historical(self) -> None:
        # V2.9 段落保留原文，但必须标明是历史状态；旧的“交接时核对状态”表也标注历史快照。
        self.assertIn("历史状态（V2.9 上线时，2027-01-01；保留原文，非当前）", self.text)
        self.assertIn("交接时实际核对到的状态（历史快照", self.text)
        self.assertIn("## 长期写作方向", self.text)
        self.assertIn("历史说明（2027-01-02 10:03 原文）", self.text)
        self.assertIn("历史归档：2027-01-02 10:03 原文", self.text)


# ---- CI 工作流 -----------------------------------------------------------------


class CiDistContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ci_text = CI_PATH.read_text(encoding="utf-8")

    def _runs(self) -> list[tuple[int, str]]:
        workflow = yaml.safe_load(self.ci_text)
        self.assertIsInstance(workflow, dict, "ci.yml 顶层应是映射")
        steps = workflow["jobs"]["build"]["steps"]
        self.assertIsInstance(steps, list)
        return [
            (index, str(step.get("run", "")).strip())
            for index, step in enumerate(steps)
            if isinstance(step, dict) and step.get("run") is not None
        ]

    def test_workflow_is_valid_yaml(self) -> None:
        if yaml is None:
            self.assertIn("jobs:", self.ci_text)
            self.assertIn("build:", self.ci_text)
            self.skipTest("PyYAML 不可用：已用文本断言代替结构断言")
        try:
            workflow = yaml.safe_load(self.ci_text)
        except yaml.YAMLError as exc:  # pragma: no cover
            self.fail(f"ci.yml 不是合法 YAML：{exc}")
        self.assertIn("build", workflow["jobs"])
        self.assertTrue(workflow["jobs"]["build"]["steps"], "build job 不应没有步骤")

    def test_dist_contract_and_security_step_runs_after_build(self) -> None:
        if yaml is None:
            self.assertIn(DIST_CONTRACT_COMMAND, self.ci_text)
            self.assertGreater(
                self.ci_text.index(DIST_CONTRACT_COMMAND),
                self.ci_text.rindex("python build.py"),
                "dist 契约与隐私边界测试应在构建之后",
            )
            return
        runs = self._runs()
        matches = [(index, run) for index, run in runs if run == DIST_CONTRACT_COMMAND]
        self.assertEqual(
            len(matches),
            1,
            f"CI 应恰好有一个步骤执行 `{DIST_CONTRACT_COMMAND}`，实际 {len(matches)} 个",
        )
        contract_index = matches[0][0]
        build_indexes = [index for index, run in runs if re.search(r"python\s+build\.py\b", run)]
        self.assertEqual(len(build_indexes), 1, "CI 应恰好有一个构建步骤")
        self.assertGreater(
            contract_index,
            build_indexes[0],
            "dist 契约与隐私边界测试必须在 python build.py 之后运行（dist 不入库，之前跑会 skip）",
        )
        # 步骤本身要运行 V4.3/V4.2 的安全审计与 V4.1 dist 契约。
        self.assertIn("tests.test_v41_build_contract", DIST_CONTRACT_COMMAND)
        self.assertIn("tests.test_v42_security", DIST_CONTRACT_COMMAND)
        self.assertIn("tests.test_v43_security", DIST_CONTRACT_COMMAND)

    def test_existing_ci_steps_are_preserved(self) -> None:
        commands = " ".join(run for _, run in self._runs()) if yaml is not None else self.ci_text
        for pattern, label in (
            (r"python\s+-m\s+unittest\s+discover\s+-s\s+tests\s+-t\s+\.\s+-v", "全量单元测试"),
            (r"python\s+build\.py\b", "构建站点"),
            (r"python\s+tools/audit_performance\.py\s+dist", "性能审计"),
            (r"python\s+tools/check_site\.py\s+dist", "产物校验"),
            (r"python\s+tools/check_public_assets\.py\s+dist", "公开产物隐私审计"),
            (r"node\s+tools/check_i18n\.js", "双语文案完整性"),
        ):
            with self.subTest(step=label):
                self.assertRegex(commands, pattern, f"CI 既有步骤不应丢失：{label}")

    def test_v42_test_modules_exist_and_are_discoverable(self) -> None:
        for name in ("test_v42_security.py", "test_v42_docs.py", "test_v41_build_contract.py"):
            with self.subTest(module=name):
                self.assertTrue((REPO_ROOT / "tests" / name).is_file(), f"缺少 tests/{name}")
        # 全量 discover 会按 test*.py 收集；CI 的单元测试步骤保持不变。
        self.assertIn("python -m unittest discover -s tests -t . -v", self.ci_text)


if __name__ == "__main__":
    unittest.main()
