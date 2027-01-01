"""测试共用的小工具：临时目录、递归删除、临时 Git 仓库命令。

只依赖标准库；所有目录都落在 ``$env:TEMP`` 下，不碰仓库工作树。
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

# 仓库根目录（tests/support.py 的上两级）。
REPO_ROOT = Path(__file__).resolve().parents[1]


def remove_tree(path: Path) -> None:
    """递归删除临时目录。

    Windows 上 ``.git`` 里的打包对象是只读的，直接 ``shutil.rmtree`` 会留下
    残骸；这里先清掉只读位再删，最后忽略残余错误（目录在 TEMP 下，最坏情况
    也只是留给系统清理，不影响用例结果）。
    """

    path = Path(path)
    if not path.exists():
        return
    for item in path.rglob("*"):
        try:
            if item.is_dir() and not item.is_symlink():
                os.chmod(item, stat.S_IRWXU)
            else:
                os.chmod(item, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
    try:
        os.chmod(path, stat.S_IRWXU)
    except OSError:
        pass
    shutil.rmtree(path, ignore_errors=True)


class TempDirMixin:
    """给每个用例准备一个独立的临时目录，并登记退出时清理。"""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="edward-notes-test-"))
        self.addCleanup(remove_tree, self.tmp)

    def path(self, *parts: str) -> Path:
        """返回临时目录下的路径，顺便建好父目录。"""

        target = self.tmp.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        return target


def run_git(cwd: Path, *args: str) -> str:
    """在指定目录运行 git；失败时抛出带 stderr 的 AssertionError。"""

    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode:
        raise AssertionError(
            f"git {' '.join(args)} 失败（退出码 {result.returncode}）："
            f"{(result.stderr or result.stdout).strip()}"
        )
    return result.stdout.strip()
