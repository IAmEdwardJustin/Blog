"""publisher.check_main 的分支测试：全部在临时 Git 仓库与本地裸远端里完成。"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import publisher

from tests.support import TempDirMixin, run_git


class CheckMainTests(TempDirMixin, unittest.TestCase):
    """每个用例造一套独立的 work 仓库 + 裸远端，不联网、不碰真实仓库。"""

    def setUp(self):
        super().setUp()
        self.remote = Path(self.tmp) / "remote.git"
        run_git(Path(self.tmp), "init", "--bare", "-b", "main", str(self.remote))

        self.repo = Path(self.tmp) / "work"
        run_git(Path(self.tmp), "init", "-b", "main", str(self.repo))
        run_git(self.repo, "config", "user.name", "Edward Notes Tests")
        run_git(self.repo, "config", "user.email", "tests@example.invalid")
        run_git(self.repo, "config", "commit.gpgsign", "false")
        (self.repo / "posts").mkdir()
        (self.repo / "posts" / "a.md").write_text("第一版\n", encoding="utf-8")
        run_git(self.repo, "add", "-A")
        run_git(self.repo, "commit", "-m", "init")

        # check_main 用字符串比较 origin 地址与 publisher.ORIGIN（去掉 .git 后缀）。
        self.origin = self.remote.as_posix()
        run_git(self.repo, "remote", "add", "origin", self.origin)
        run_git(self.repo, "push", "-u", "origin", "main")
        self.head = run_git(self.repo, "rev-parse", "HEAD")

        self._patch("BASE", self.repo)
        self._patch("ORIGIN", self.origin.removesuffix(".git"))

    def _patch(self, name, value):
        patcher = mock.patch.object(publisher, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_clean_and_synced_returns_head(self):
        self.assertEqual(
            publisher.check_main(),
            self.head,
            "干净且与远端同步时应返回本地 HEAD",
        )

    def test_staged_changes_are_rejected(self):
        (self.repo / "posts" / "b.md").write_text("准备提交\n", encoding="utf-8")
        run_git(self.repo, "add", "posts/b.md")
        with self.assertRaises(publisher.PublishError) as ctx:
            publisher.check_main()
        self.assertIn("暂存", str(ctx.exception), "有暂存内容时应给出中文提示并阻止发布")

    def test_deleted_post_is_rejected(self):
        (self.repo / "posts" / "a.md").unlink()
        with self.assertRaises(publisher.PublishError) as ctx:
            publisher.check_main()
        self.assertIn("删除", str(ctx.exception), "检测到文章删除时应先让人确认")

    def test_unstaged_edit_is_not_blocked(self):
        """锁定现有语义：check_main 只管暂存区、冲突与文章删除。"""

        (self.repo / "posts" / "a.md").write_text("只改了工作树\n", encoding="utf-8")
        self.assertEqual(
            publisher.check_main(),
            self.head,
            "未暂存的修改目前不在 check_main 的检查范围内（如需更严应另开改动）",
        )

    def test_remote_ahead_is_rejected(self):
        other = Path(self.tmp) / "other"
        run_git(Path(self.tmp), "clone", str(self.remote), str(other))
        run_git(other, "config", "user.name", "Edward Notes Tests")
        run_git(other, "config", "user.email", "tests@example.invalid")
        run_git(other, "config", "commit.gpgsign", "false")
        (other / "posts" / "c.md").write_text("远端新提交\n", encoding="utf-8")
        run_git(other, "add", "-A")
        run_git(other, "commit", "-m", "remote ahead")
        run_git(other, "push", "origin", "main")
        with self.assertRaises(publisher.PublishError) as ctx:
            publisher.check_main()
        self.assertIn("不同步", str(ctx.exception), "远端领先时应提示先同步")

    def test_non_main_branch_is_rejected(self):
        run_git(self.repo, "checkout", "-b", "feature")
        with self.assertRaises(publisher.PublishError) as ctx:
            publisher.check_main()
        self.assertIn("main 分支", str(ctx.exception), "只允许在 main 分支发布")

    def test_foreign_origin_is_rejected(self):
        self._patch("ORIGIN", "https://github.com/someone/else")
        with self.assertRaises(publisher.PublishError) as ctx:
            publisher.check_main()
        self.assertIn("origin", str(ctx.exception), "origin 不是本站仓库时应停止发布")


if __name__ == "__main__":
    unittest.main()
