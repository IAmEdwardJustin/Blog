"""CI 配置约束测试。

用 PyYAML 解析 ``.github/workflows/ci.yml`` 做结构断言；本机没装 PyYAML 时退回
文本断言并跳过（skip），不会因为缺少可选依赖而失败。``requirements.txt`` 的断言
不依赖 PyYAML，始终执行。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CI_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
REQUIREMENTS_PATH = REPO_ROOT / "requirements.txt"

try:
    import yaml
except ImportError:  # PyYAML 只是测试期的可选依赖
    yaml = None

PILLOW_INSTALL = "python -m pip install pillow"
UNITTEST_COMMAND = "python -m unittest discover -s tests -t . -v"
AUDIT_COMMAND = "python tools/audit_performance.py dist"
CHECK_SITE_COMMAND = "python tools/check_site.py dist"
CHECK_I18N_COMMAND = "node tools/check_i18n.js"
SKIP_REASON = "PyYAML 不可用：已用文本断言代替结构断言"


class CiConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ci_text = CI_PATH.read_text(encoding="utf-8")
        cls.requirements = REQUIREMENTS_PATH.read_text(encoding="utf-8")

    # ---- 解析与定位辅助 -------------------------------------------------

    def load_workflow(self) -> dict:
        """解析 ci.yml；仅在 PyYAML 可用时调用。"""

        try:
            workflow = yaml.safe_load(self.ci_text)
        except yaml.YAMLError as exc:  # pragma: no cover - 失败时给出可读信息
            self.fail(f"ci.yml 不是合法 YAML：{exc}")
        self.assertIsInstance(workflow, dict, "ci.yml 顶层应是映射")
        return workflow

    def steps(self) -> list:
        workflow = self.load_workflow()
        self.assertIn("jobs", workflow, "ci.yml 缺少 jobs")
        jobs = workflow["jobs"]
        self.assertIsInstance(jobs, dict)
        self.assertIn("build", jobs, "ci.yml 缺少 build job")
        build = jobs["build"]
        self.assertIsInstance(build, dict)
        self.assertIn("steps", build, "build job 缺少 steps")
        steps = build["steps"]
        self.assertIsInstance(steps, list)
        self.assertTrue(steps, "build job 不应没有步骤")
        for step in steps:
            self.assertIsInstance(step, dict, f"步骤应是映射：{step!r}")
        return steps

    def step_named(self, name: str) -> tuple[int, dict]:
        """按 name 找到唯一步骤，返回 ``(在 steps 中的下标, 步骤)``。"""

        steps = self.steps()
        matches = [(index, step) for index, step in enumerate(steps) if step.get("name") == name]
        self.assertEqual(len(matches), 1, f"应恰好有一个名为 {name!r} 的步骤，实际 {len(matches)} 个")
        return matches[0]

    def run_commands(self) -> list[tuple[int, str]]:
        steps = self.steps()
        return [
            (index, str(step.get("run", "")))
            for index, step in enumerate(steps)
            if step.get("run") is not None
        ]

    @staticmethod
    def node_check_files(run: str) -> list[str]:
        """从 ``for file in ...; do`` 循环里取出待做 node --check 的文件列表。"""

        match = re.search(r"for\s+file\s+in\s+(.*?);\s*do", run, re.S)
        if not match:
            return []
        return [token for token in match.group(1).replace("\\", " ").split() if token]

    # ---- YAML 本身 ------------------------------------------------------

    def test_workflow_is_valid_yaml(self) -> None:
        if yaml is None:
            self.assertIn("jobs:", self.ci_text)
            self.assertIn("build:", self.ci_text)
            self.skipTest(SKIP_REASON)
        workflow = self.load_workflow()
        self.assertIn("jobs", workflow)
        self.assertIn("build", workflow["jobs"])
        self.assertTrue(self.steps())

    # ---- Pillow：仅 CI 测试用，且装在单元测试之前 -----------------------

    def test_pillow_is_installed_after_build_dependencies(self) -> None:
        if yaml is None:
            self.assertIn(PILLOW_INSTALL, self.ci_text)
            self.skipTest(SKIP_REASON)
        deps_index, deps_step = self.step_named("安装构建依赖")
        self.assertIn("requirements.txt", str(deps_step.get("run", "")), "构建依赖步骤应保持安装 requirements.txt")

        pillow_steps = [
            (index, step)
            for index, step in enumerate(self.steps())
            if PILLOW_INSTALL in str(step.get("run", ""))
        ]
        self.assertEqual(len(pillow_steps), 1, "应恰好有一个步骤执行 python -m pip install pillow")
        pillow_index, pillow_step = pillow_steps[0]
        self.assertGreater(pillow_index, deps_index, "Pillow 必须在安装构建依赖之后安装")
        self.assertNotIn(
            "requirements.txt",
            str(pillow_step.get("run", "")),
            "Pillow 只装在 CI 测试步骤里，不应写进 requirements.txt",
        )
        unittest_index, _ = self.step_named("单元测试")
        self.assertLess(pillow_index, unittest_index, "Pillow 必须在单元测试之前装好，test_image_compress 才不会 skip")

    def test_requirements_does_not_include_pillow(self) -> None:
        self.assertNotIn("pillow", self.requirements.lower(), "Pillow 只能出现在 CI 测试步骤里")
        self.assertIn("markdown", self.requirements.lower(), "requirements.txt 应仍是站点构建依赖")

    # ---- 单元测试、文案与产物检查 ---------------------------------------

    def test_unit_test_command_is_unchanged(self) -> None:
        if yaml is None:
            self.assertIn(UNITTEST_COMMAND, self.ci_text)
            self.skipTest(SKIP_REASON)
        _, step = self.step_named("单元测试")
        self.assertEqual(str(step.get("run", "")).strip(), UNITTEST_COMMAND)
        matching = [run for _, run in self.run_commands() if UNITTEST_COMMAND in run]
        self.assertEqual(len(matching), 1, "单元测试命令应只出现一次")

    def test_i18n_and_site_checks_present(self) -> None:
        if yaml is None:
            self.assertIn(CHECK_I18N_COMMAND, self.ci_text)
            self.assertIn(CHECK_SITE_COMMAND, self.ci_text)
            self.skipTest(SKIP_REASON)
        commands = [run for _, run in self.run_commands()]
        self.assertTrue(
            any(CHECK_I18N_COMMAND in run for run in commands),
            f"CI 应运行 {CHECK_I18N_COMMAND}",
        )
        self.assertTrue(
            any(re.search(r"python\s+tools/check_site\.py\s+dist", run) for run in commands),
            f"CI 应运行 {CHECK_SITE_COMMAND}",
        )

    # ---- JavaScript 语法检查列表 ----------------------------------------

    def test_javascript_syntax_check_includes_library_js(self) -> None:
        if yaml is None:
            self.assertIn("static/library.js", self.ci_text)
            self.skipTest(SKIP_REASON)
        _, step = self.step_named("JavaScript 语法检查")
        run = str(step.get("run", ""))
        files = self.node_check_files(run)
        self.assertTrue(files, "JavaScript 语法检查步骤里应能解析出 for file in ... 列表")
        self.assertIn("static/library.js", files, "node --check 列表应包含 static/library.js")
        for expected in (
            "static/main.js",
            "static/i18n.js",
            "static/plot.js",
            "static/formula.js",
            "studio/studio.js",
            "functions/api/comments.js",
        ):
            self.assertIn(expected, files, f"原有 JS 检查项不应丢失：{expected}")
        self.assertTrue(all(name.endswith(".js") for name in files), f"列表里混入了非 JS 文件：{files}")
        self.assertIn('node --check "$file"', run, "仍应逐个执行 node --check")

    # ---- 性能审计步骤 ---------------------------------------------------

    def test_audit_performance_runs_after_build_near_site_check(self) -> None:
        if yaml is None:
            self.assertIn(AUDIT_COMMAND, self.ci_text)
            self.skipTest(SKIP_REASON)
        build_index, build_step = self.step_named("构建站点")
        self.assertEqual(str(build_step.get("run", "")).strip(), "python build.py")
        check_index, check_step = self.step_named("校验构建产物")
        self.assertRegex(str(check_step.get("run", "")), r"python\s+tools/check_site\.py\s+dist")

        audit_steps = [
            (index, str(step.get("run", "")))
            for index, step in enumerate(self.steps())
            if re.search(r"tools/audit_performance\.py\s+dist", str(step.get("run", "")))
        ]
        self.assertEqual(len(audit_steps), 1, "应恰好有一个步骤运行 tools/audit_performance.py dist")
        audit_index, audit_run = audit_steps[0]
        self.assertRegex(audit_run, r"python\s+tools/audit_performance\.py\s+dist")
        self.assertGreater(audit_index, build_index, "性能审计必须放在构建之后")
        self.assertLessEqual(
            abs(audit_index - check_index), 2, "性能审计应紧邻产物检查步骤"
        )

    def test_new_tools_are_python_syntax_checked(self) -> None:
        if yaml is None:
            self.assertIn("tools/check_live.py", self.ci_text)
            self.assertIn("tools/audit_performance.py", self.ci_text)
            self.skipTest(SKIP_REASON)
        _, step = self.step_named("Python 语法检查")
        run = str(step.get("run", ""))
        self.assertIn("py_compile", run)
        self.assertIn("tools/check_live.py", run, "新工具应进入 Python 语法检查")
        self.assertIn("tools/audit_performance.py", run, "新工具应进入 Python 语法检查")


if __name__ == "__main__":
    unittest.main()
