"""books 加密备份（.enbx）的往返与失败分支测试。

加密依赖 Windows CNG（bcrypt.dll），非 Windows 平台整体跳过。
"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import books

from tests.support import TempDirMixin

PASSPHRASE = "correct horse battery staple"
SAMPLE = {
    "notes.txt": b"plain private note\n",
    "chapters/01.md": "# 第一章\n\n只有我能看的内容。\n".encode("utf-8"),
}


@unittest.skipUnless(os.name == "nt", "加密备份依赖 Windows CNG（bcrypt.dll）")
class EncryptedBackupTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.vault = Path(self.tmp) / "Manuscripts"
        (self.vault / "chapters").mkdir(parents=True)
        for name, raw in SAMPLE.items():
            (self.vault / name).write_bytes(raw)
        patcher = mock.patch.object(books, "VAULT", self.vault)
        patcher.start()
        self.addCleanup(patcher.stop)

    def backup(self):
        result = books.backup_encrypted({"passphrase": PASSPHRASE})
        self.assertTrue(result.get("ok"), f"备份应成功：{result!r}")
        return result

    def read_tree(self, root):
        return {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(Path(root).rglob("*"))
            if path.is_file()
        }

    def restore_targets(self):
        return [
            path
            for path in Path(self.tmp).iterdir()
            if path.name.startswith("Manuscripts-restored-")
        ]

    def test_backup_then_restore_round_trip(self):
        result = self.backup()
        archive = Path(result["path"])
        self.assertTrue(archive.is_file(), f"备份文件应落盘：{result!r}")
        self.assertTrue(archive.name.endswith(".enbx"), f"备份后缀应为 .enbx：{archive.name}")
        self.assertEqual(
            result["files"], len(SAMPLE), f"备份条目数应等于私稿文件数：{result!r}"
        )

        restored = books.restore_encrypted({"passphrase": PASSPHRASE, "path": str(archive)})
        target = Path(restored["target"])
        self.assertTrue(target.is_dir(), f"恢复目录应存在：{restored!r}")
        self.assertEqual(
            self.read_tree(target),
            SAMPLE,
            "解密解压后的内容应与备份前逐字节一致",
        )
        self.assertNotEqual(target, self.vault, "恢复必须写新目录，不能覆盖私稿室")
        self.assertTrue(self.vault.is_dir(), "原私稿室应保持原样")
        self.assertEqual(self.read_tree(self.vault), SAMPLE, "原私稿室内容不应被改动")

    def test_wrong_passphrase_is_rejected(self):
        archive = Path(self.backup()["path"])
        with self.assertRaises(books.m.Error) as ctx:
            books.restore_encrypted(
                {"passphrase": "wrong horse battery", "path": str(archive)}
            )
        self.assertIn("口令错误", str(ctx.exception), "错误口令应在 HMAC 校验处被拒绝")
        self.assertEqual(self.restore_targets(), [], "验签失败时不应创建任何恢复目录")

    def test_tampered_archive_is_rejected(self):
        archive = Path(self.backup()["path"])
        blob = archive.read_bytes()
        middle = len(blob) // 2
        archive.write_bytes(
            blob[:middle] + bytes([blob[middle] ^ 0x01]) + blob[middle + 1 :]
        )
        with self.assertRaises(books.m.Error) as ctx:
            books.restore_encrypted({"passphrase": PASSPHRASE, "path": str(archive)})
        self.assertIn(
            "口令错误或备份文件已损坏",
            str(ctx.exception),
            "被篡改的密文必须过不了 HMAC 校验",
        )
        self.assertEqual(self.restore_targets(), [], "篡改的备份不应产生恢复目录")

    def test_short_passphrase_is_rejected(self):
        with self.assertRaises(books.m.Error) as ctx:
            books.backup_encrypted({"passphrase": "short"})
        self.assertIn("口令至少需要", str(ctx.exception), "过短口令应在加密之前被拦下")
        self.assertFalse(
            (Path(self.tmp) / "Backups").exists(), "口令不合格时不应创建备份目录"
        )

    def test_missing_vault_is_reported(self):
        with mock.patch.object(books, "VAULT", Path(self.tmp) / "Nonexistent"):
            with self.assertRaises(books.m.Error) as ctx:
                books.backup_encrypted({"passphrase": PASSPHRASE})
        self.assertIn("私稿目录不存在", str(ctx.exception), "私稿目录缺失时应给出中文提示")

    def test_list_encrypted_finds_the_backup(self):
        archive = Path(self.backup()["path"])
        listing = books.list_encrypted()
        names = [item["name"] for item in listing.get("backups", [])]
        self.assertIn(
            archive.name, names, f"list_encrypted 应列出刚生成的备份：{listing!r}"
        )


if __name__ == "__main__":
    unittest.main()
