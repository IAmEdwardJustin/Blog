"""V4.3 launcher hotfix regression tests.

The author's Windows Store ``python`` app alias can fail even though the real
Store package interpreter works, and Windows may report a closed localhost port
as ``TimeoutError`` rather than ``ConnectionRefusedError``.  These tests cover
the launcher's fallback behavior without opening a browser or starting Studio.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

import launcher

REPO_ROOT = Path(__file__).resolve().parents[1]
CMD_PATH = REPO_ROOT / "启动写作后台.cmd"


class _Response:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, _limit: int = -1) -> bytes:
        return self._raw


class LauncherFallbackTests(unittest.TestCase):
    def test_timeout_is_treated_as_no_running_studio(self) -> None:
        with mock.patch.object(launcher.socket, "create_connection", side_effect=TimeoutError("timed out")), \
                mock.patch.object(launcher.subprocess, "call", return_value=7) as call:
            self.assertEqual(launcher.main(), 7)
        call.assert_called_once_with(
            [sys.executable, "-B", "studio.py", "--port", "18647"],
            cwd=launcher.BASE,
        )

    def test_connection_refused_is_treated_as_no_running_studio(self) -> None:
        with mock.patch.object(launcher.socket, "create_connection", side_effect=ConnectionRefusedError()), \
                mock.patch.object(launcher.subprocess, "call", return_value=0) as call:
            self.assertEqual(launcher.main(), 0)
        call.assert_called_once()

    def test_matching_instance_opens_browser_without_starting_another(self) -> None:
        payload = {
            "identity": launcher.IDENTITY,
            "version": launcher.VERSION,
            "pending": False,
            "scheduled": 0,
        }
        fake_socket = mock.MagicMock()
        fake_socket.__enter__.return_value = fake_socket
        with mock.patch.object(launcher.socket, "create_connection", return_value=fake_socket), \
                mock.patch.object(launcher.urllib.request, "urlopen", return_value=_Response(payload)), \
                mock.patch.object(launcher.subprocess, "call") as call, \
                mock.patch.object(launcher.webbrowser, "open") as opened:
            self.assertEqual(launcher.main(), 0)
        call.assert_not_called()
        opened.assert_called_once_with(launcher.URL)

    def test_windows_launcher_falls_back_to_real_store_python_package(self) -> None:
        text = CMD_PATH.read_text(encoding="utf-8-sig")
        self.assertIn("PythonSoftwareFoundation.Python.*", text, "启动脚本应回退到真实 Store Python 包路径")
        self.assertIn(":try_python", text, "启动脚本应有 Python 可执行性探测子程序")
        self.assertIn("import markdown", text, "启动脚本仍应校验 markdown")
        self.assertIn("launcher.py", text)
        self.assertIn("已找到 Python，但缺少 Markdown", text, "缺少依赖时应区分“找不到 Python”与“缺 Markdown”")


if __name__ == "__main__":
    unittest.main()
