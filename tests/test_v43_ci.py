"""V4.3 无 PyYAML 回退分支测试（标准库 unittest；只读、不联网、不写仓库）。

CI 的单元测试步骤不安装 PyYAML。本模块用子进程把临时目录里的 ``yaml.py``（导入即
``raise ImportError``）放到 ``PYTHONPATH`` 最前，模拟“没有 PyYAML”的环境，运行三个依赖
CI 配置的测试模块：

* ``tests.test_ci_config``（V4.1 起的 CI 配置约束）
* ``tests.test_v42_docs.CiDistContractTests``（dist 契约步骤）
* ``tests.test_v41_build_contract.EngineeringContractTests``（工程契约）

断言：

1. 子进程退出码 0，没有 FAIL / ERROR；被屏蔽的 PyYAML 确实被尝试导入（临时模块写标记文件），
   且 ``python -c "import yaml"`` 在同样环境下确实失败——证明不是碰巧用了已安装的 PyYAML。
2. 依赖 YAML 结构的用例走 ``skipTest("PyYAML 不可用：已用文本断言代替结构断言")`` 分支，
   输出里能看到对应 skip 行；其余纯文本断言用例（requirements、CI 文本回退、README/HANDOFF
   版本）照常 ``ok``，没有被反向断言成失败。
3. 回退分支不会把“没有 PyYAML”当成失败，也不会跳过全部用例（至少有 7 项文本断言用例通过）。

本机即使装了 PyYAML 也照常执行；不修改仓库，不依赖已安装的 PyYAML。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import remove_tree

REPO_ROOT = Path(__file__).resolve().parents[1]

SKIP_REASON = "PyYAML 不可用：已用文本断言代替结构断言"

# 回退分支下必须照常执行并通过（非 skip）的纯文本断言用例。
TEXT_ASSERTION_TESTS = (
    "test_requirements_does_not_include_pillow",
    "test_requirements_only_contain_markdown",
    "test_dist_contract_and_security_step_runs_after_build",
    "test_existing_ci_steps_are_preserved",
    "test_ci_workflow_contains_required_checks",
    "test_readme_and_handoff_top_versions_are_current",
)

# 回退分支下必须 skip 的用例（依赖 PyYAML 结构解析）。
YAML_DEPENDENT_TESTS = (
    "test_workflow_is_valid_yaml",
    "test_pillow_is_installed_after_build_dependencies",
    "test_unit_test_command_is_unchanged",
    "test_i18n_and_site_checks_present",
    "test_javascript_syntax_check_includes_library_js",
    "test_audit_performance_runs_after_build_near_site_check",
    "test_new_tools_are_python_syntax_checked",
)

FAKE_YAML_SOURCE = '''\
"""Temporary PyYAML blocker injected by tests/test_v43_ci.py (not part of the repo)."""
import os as _os

_marker = _os.environ.get("QA_V43_YAML_MARKER", "")
if _marker:
    try:
        with open(_marker, "w", encoding="utf-8") as _handle:
            _handle.write("import-attempted")
    except OSError:
        pass
raise ImportError("PyYAML blocked by V4.3 no-PyYAML fallback test")
'''

MODULES = (
    "tests.test_ci_config",
    "tests.test_v42_docs.CiDistContractTests",
    "tests.test_v41_build_contract.EngineeringContractTests",
)


def _base_env(fake_dir: Path, marker: Path) -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(fake_dir) + (os.pathsep + existing if existing else "")
    env["QA_V43_YAML_MARKER"] = str(marker)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    # 不让外部环境里的 PYTHONHOME/PYTHONSTARTUP 干扰子进程。
    env.pop("PYTHONSTARTUP", None)
    return env


class NoPyYamlFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="v43-ci-noyaml-"))
        cls.addClassCleanup(remove_tree, cls.tmp)
        cls.fake_dir = cls.tmp / "fake-site"
        cls.fake_dir.mkdir()
        (cls.fake_dir / "yaml.py").write_text(FAKE_YAML_SOURCE, encoding="utf-8")
        cls.marker = cls.tmp / "yaml-import-marker.txt"

    def _run(self, *args: str, timeout: int = 180) -> subprocess.CompletedProcess[str]:
        env = _base_env(self.fake_dir, self.marker)
        return subprocess.run(
            [sys.executable, "-X", "utf8", *args],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )

    def test_fake_yaml_really_blocks_import(self) -> None:
        proc = self._run("-c", "import yaml; print('IMPORTED', getattr(yaml, '__version__', '?'))", timeout=60)
        self.assertNotEqual(proc.returncode, 0, f"临时 yaml.py 应让 import yaml 失败，实际输出：{proc.stdout!r}")
        self.assertIn("PyYAML blocked by V4.3 no-PyYAML fallback test", proc.stderr)
        self.assertTrue(self.marker.is_file(), "临时 yaml.py 未被导入：PYTHONPATH 前置没有生效")
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "import-attempted")
        # 清理标记，供正式运行观察是否再次被导入。
        self.marker.unlink()

    def test_fallback_branches_pass_without_pyyaml(self) -> None:
        proc = self._run("-m", "unittest", *MODULES, "-v")
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        # 1) 退出码 0，且没有任何失败/错误用例。
        self.assertEqual(proc.returncode, 0, f"无 PyYAML 回退子进程失败（退出码 {proc.returncode}）：\n{output[-4000:]}")
        self.assertNotRegex(output, r"(?m)^(FAIL|ERROR):", f"无 PyYAML 回退不应出现失败/错误用例：\n{output[-4000:]}")
        self.assertRegex(output, r"(?m)^OK(?: \(skipped=\d+\))?\s*$", f"unittest 应以 OK 结束：\n{output[-1500:]}")
        # 2) 临时 yaml.py 确实被导入过（证明走的是“没有 PyYAML”的分支）。
        self.assertTrue(self.marker.is_file(), "子进程没有尝试导入 yaml：无法证明回退分支被触发")
        self.assertEqual(self.marker.read_text(encoding="utf-8"), "import-attempted")

        # 3) 统计：Ran N，skipped=K；跳过项都带统一原因，非跳过项都是 ok。
        ran = re.search(r"Ran (\d+) tests? in ", output)
        self.assertIsNotNone(ran, f"输出缺少 Ran N tests：\n{output[-1500:]}")
        total = int(ran.group(1))  # type: ignore[union-attr]
        skipped_match = re.search(r"skipped=(\d+)", output)
        skipped = int(skipped_match.group(1)) if skipped_match else 0
        self.assertGreaterEqual(total, 15, f"应至少运行 15 项（3 个模块）：实际 {total}")
        self.assertGreaterEqual(skipped, 8, f"依赖 PyYAML 的用例应走 skip 分支（至少 8 项）：实际 {skipped}")
        self.assertGreaterEqual(
            total - skipped,
            7,
            f"回退分支下至少应有 7 项纯文本断言用例真正执行（实际 {total - skipped}）：\n{output[-3000:]}",
        )
        skip_lines = [line for line in output.splitlines() if " ... skipped " in line]
        self.assertEqual(len(skip_lines), skipped, f"skip 行数应与 skipped= 一致：{skip_lines}")
        for line in skip_lines:
            with self.subTest(skip=line.strip()):
                self.assertIn(SKIP_REASON, line, f"skip 行应带统一原因：{line}")

        # 4) 依赖 PyYAML 的用例确实被跳过（而不是误走 yaml 分支）。
        for name in YAML_DEPENDENT_TESTS:
            with self.subTest(skipped_test=name):
                matches = [line for line in skip_lines if name in line]
                self.assertTrue(matches, f"依赖 PyYAML 的用例应 skip：{name}\n{output[-3000:]}")
                self.assertIn(SKIP_REASON, matches[0])

        # 5) 纯文本断言用例照常执行并通过（没有被反向断言成失败或被跳过）。
        ok_lines = [line for line in output.splitlines() if line.rstrip().endswith(" ... ok")]
        self.assertGreaterEqual(len(ok_lines), 7, f"应有至少 7 项用例真正通过：\n{output[-3000:]}")
        for name in TEXT_ASSERTION_TESTS:
            with self.subTest(ok_test=name):
                matches = [line for line in ok_lines if name in line]
                self.assertTrue(
                    matches,
                    f"纯文本断言用例应在无 PyYAML 时通过（不是 skip、不是失败）：{name}\n{output[-3000:]}",
                )

        # 6) 不存在“要求 PyYAML 必须存在”的反向断言：输出里不应出现“PyYAML 必须/缺失导致失败”等。
        self.assertNotIn("ModuleNotFoundError", output, "回退分支不应因缺少 PyYAML 抛 ModuleNotFoundError")
        self.assertNotRegex(output, r"PyYAML.*(?:必须|required|未安装.*失败)", "回退分支不应有反向断言")

    def test_fallback_does_not_depend_on_installed_pyyaml(self) -> None:
        """即使当前解释器装了 PyYAML，子进程也必须走回退分支（不读取已安装包）。"""

        probe = self._run(
            "-c",
            "import importlib.util, sys; spec = importlib.util.find_spec('yaml'); "
            "print(spec.origin if spec else 'MISSING')",
            timeout=60,
        )
        # 同环境下 find_spec 会找到我们的临时 yaml.py（或找不到），但绝不会是 site-packages 里的真 PyYAML。
        origin = (probe.stdout or "").strip()
        self.assertNotIn("site-packages", origin, f"PYTHONPATH 前置未生效，仍解析到已安装的 PyYAML：{origin}")


if __name__ == "__main__":
    unittest.main()
