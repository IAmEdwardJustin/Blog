"""V4.3 完整备份、校验与安全恢复。

全部用例在临时目录里构造一个“迷你站点”，不触碰真实仓库、真实私稿或网络。
"""

from __future__ import annotations

from unittest.mock import patch
import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

import platform_backup
from platform_backup import BackupError

from tests.support import TempDirMixin

MANIFEST = "manifest.json"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)


def seed_base(base: Path) -> dict[str, bytes]:
    """Create a small site tree; returns {relative_posix: bytes} for included files."""

    included: dict[str, bytes] = {}

    def add(rel: str, data: bytes | str) -> None:
        raw = data.encode("utf-8") if isinstance(data, str) else data
        write(base / rel, raw)
        included[rel] = raw

    add("posts/2027-01-02-hello.md", '---\ntitle: "Hello"\ndate: 2027-01-02\nsection: essays\ndraft: false\n---\n\n你好，世界。\n')
    add("posts/2027-01-03-world.md", '---\ntitle: "World"\ndate: 2027-01-03\nsection: essays\ndraft: false\n---\n\nWorld body.\n')
    add("works.json", json.dumps({"works": [{"id": "w1", "title": "作品一"}]}, ensure_ascii=False, indent=2) + "\n")
    add("research/topics.json", json.dumps({"topics": [{"id": "market-watch"}]}, ensure_ascii=False) + "\n")
    add("content_types.json", json.dumps({"types": {"podcast": {"label": "播客"}}}, ensure_ascii=False) + "\n")
    add("static/portfolio/gallery.png", b"\x89PNG\r\n\x1a\nportfolio-bytes")
    # A legitimate media file whose name merely starts with "secret" must be
    # backed up; only credential-looking names (secrets.json, *.key …) are skipped.
    add("static/portfolio/secret-garden.jpg", b"\xff\xd8\xff\xe0legit-photo")
    add("static/interactive/glade/index.html", "<!DOCTYPE html><html><body>glade</body></html>")
    add("static/interactive/glade/app.js", "console.log('glade');")
    add("static/images/upload-0123456789abcdef01234567.png", b"\x89PNG\r\n\x1a\npublic-image")

    state = ".studio-state/creation"
    add(f"{state}/drafts/d-abc123.json", json.dumps({"id": "d-abc123", "title": "私有草稿", "content": "秘密正文"}, ensure_ascii=False))
    add(f"{state}/drafts/d-abc123/assets/pic.png", b"\x89PNG\r\n\x1a\nprivate-asset")
    add(f"{state}/works/w1.json", json.dumps({"id": "w1", "title": "作品一", "visibility": "private"}, ensure_ascii=False))
    add(f"{state}/media/m-1.json", json.dumps({"id": "m-1", "title": "素材"}, ensure_ascii=False))
    add(f"{state}/inbox.json", json.dumps({"entries": [{"id": "e1"}]}, ensure_ascii=False))
    add(f"{state}/inbox/e1.json", json.dumps({"id": "e1"}, ensure_ascii=False))
    add(f"{state}/interactive/glade-demo/work/index.html", "<html>staged interactive</html>")
    add(f"{state}/versions/posts/hello/20270102-100000-000000-abcd.json", json.dumps({"id": "20270102-100000-000000-abcd", "slug": "hello"}))
    add(f"{state}/versions/drafts/d-abc123/20270102-100000-000000-ef01.json", json.dumps({"id": "20270102-100000-000000-ef01"}))

    # ---- things that must never be backed up -------------------------------
    write(base / f"{state}/backups/20270101-000000-oldbackup.zip", b"PK\x03\x04old-backup")
    write(base / f"{state}/schedule/queue.json", json.dumps({"tasks": [{"id": "s-1"}]}))
    write(base / f"{state}/schedule/queue.lock", b"\0")
    write(base / f"{state}/exports/work-w1.json", json.dumps({"secret": "export"}))
    write(base / f"{state}/drafts/credentials.json", json.dumps({"token": "should-not-be-backed-up"}))
    write(base / f"{state}/drafts/d-abc123/.env", "SECRET_KEY=abc\n")
    write(base / f"{state}/drafts/d-abc123/assets/private.key", "-----BEGIN PRIVATE KEY-----\n")
    write(base / f"{state}/works/credentials-backup.json", json.dumps({"token": "nope"}))
    write(base / "static/images/credentials.json", json.dumps({"token": "nope"}))
    write(base / "static/portfolio/server.pem", "-----BEGIN CERTIFICATE-----\n")
    write(base / "static/interactive/glade/.env", "API_TOKEN=abc\n")
    write(base / "credentials.json", json.dumps({"token": "root"}))
    write(base / ".env", "ROOT_SECRET=1\n")
    write(base / ".studio-state/comments/secret.json", json.dumps({"comment": "private"}))
    write(base / ".studio-state/publish/token.json", json.dumps({"token": "publish-secret"}))
    return included


def zip_names(path: Path) -> list[str]:
    with zipfile.ZipFile(path, "r") as archive:
        return sorted(archive.namelist())


def zip_manifest(path: Path) -> dict:
    with zipfile.ZipFile(path, "r") as archive:
        return json.loads(archive.read(MANIFEST).decode("utf-8"))


def rewrite_zip(path: Path, transform) -> None:
    """Rewrite a zip; ``transform(name, data) -> bytes | None`` (None drops it)."""

    with zipfile.ZipFile(path, "r") as archive:
        items = [(info.filename, archive.read(info.filename)) for info in archive.infolist()]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in items:
            new = transform(name, data)
            if new is None:
                continue
            archive.writestr(name, new)
    path.write_bytes(buffer.getvalue())


def build_zip(path: Path, entries: list[tuple[str, bytes]], *, symlinks: set[str] | None = None) -> None:
    symlinks = symlinks or set()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            info = zipfile.ZipInfo(name)
            if name in symlinks:
                info.external_attr = (0o120777 << 16)
            else:
                info.external_attr = (0o100644 << 16)
            archive.writestr(info, data)


class BackupBase(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = self.tmp / "site"
        self.base.mkdir(parents=True)
        self.included = seed_base(self.base)
        self.state = self.base / ".studio-state" / "creation"
        self.backups = self.state / "backups"

    def create(self, note="") -> dict:
        return platform_backup.create_backup(self.base, note=note)

    def backup_zip(self, backup_id: str) -> Path:
        return self.backups / f"{backup_id}.zip"

    def all_files(self) -> set[str]:
        return {path.relative_to(self.base).as_posix() for path in self.base.rglob("*") if path.is_file()}


class CreateBackupTests(BackupBase):
    def test_create_backup_manifest_and_contents(self):
        before = self.all_files()
        item = self.create(note="季度备份")
        after = self.all_files()
        new_files = after - before
        self.assertTrue(new_files)
        self.assertTrue(all(name.startswith(".studio-state/creation/backups/") for name in new_files), new_files)
        self.assertFalse((self.base / ".git").exists())

        self.assertTrue(item["id"])
        self.assertEqual(item["name"], f"{item['id']}.zip")
        self.assertEqual(item["filename"], item["name"])
        self.assertEqual(item["note"], "季度备份")
        self.assertTrue(item["ok"])
        self.assertEqual(item["path"], f".studio-state/creation/backups/{item['name']}")
        archive_path = self.backups / item["name"]
        self.assertTrue(archive_path.is_file())
        self.assertEqual(item["size"], archive_path.stat().st_size)
        self.assertEqual(item["sha256"], sha256(archive_path.read_bytes()))

        names = zip_names(archive_path)
        self.assertEqual(names, sorted([MANIFEST] + list(self.included)))
        self.assertIn("posts/2027-01-02-hello.md", names)
        self.assertIn("works.json", names)
        self.assertIn("research/topics.json", names)
        self.assertIn("content_types.json", names)
        self.assertIn("static/portfolio/gallery.png", names)
        self.assertIn("static/interactive/glade/index.html", names)
        self.assertIn("static/images/upload-0123456789abcdef01234567.png", names)
        self.assertIn(".studio-state/creation/drafts/d-abc123.json", names)
        self.assertIn(".studio-state/creation/drafts/d-abc123/assets/pic.png", names)
        self.assertIn(".studio-state/creation/works/w1.json", names)
        self.assertIn(".studio-state/creation/media/m-1.json", names)
        self.assertIn(".studio-state/creation/inbox.json", names)
        self.assertIn(".studio-state/creation/inbox/e1.json", names)
        self.assertIn(".studio-state/creation/interactive/glade-demo/work/index.html", names)
        self.assertIn(".studio-state/creation/versions/posts/hello/20270102-100000-000000-abcd.json", names)

        with zipfile.ZipFile(archive_path, "r") as archive:
            self.assertIsNone(archive.testzip())
            manifest = json.loads(archive.read(MANIFEST).decode("utf-8"))
            self.assertEqual(manifest["format"], "edward-notes-backup")
            self.assertEqual(manifest["format_version"], 1)
            self.assertEqual(manifest["note"], "季度备份")
            self.assertTrue(manifest["created_at"])
            self.assertEqual(manifest["file_count"], len(self.included))
            self.assertEqual(manifest["total_bytes"], sum(len(data) for data in self.included.values()))
            self.assertEqual(len(manifest["files"]), len(self.included))
            self.assertTrue(manifest["excluded"])
            for entry in manifest["files"]:
                raw = archive.read(entry["path"])
                self.assertEqual(entry["size"], len(raw))
                self.assertEqual(entry["sha256"], sha256(raw))
                self.assertEqual(raw, self.included[entry["path"]])
            self.assertEqual(manifest["counts"], {"posts": 2, "static": 5, "state": 9, "root": 3})

    def test_backup_excludes_credentials_schedule_exports_and_itself(self):
        self.create(note="first")
        item = self.create(note="second")
        names = zip_names(self.backups / item["name"])
        joined = "\n".join(names)
        for forbidden in (
            ".studio-state/creation/backups/",
            ".studio-state/creation/schedule/",
            ".studio-state/creation/exports/",
            ".studio-state/comments/",
            ".studio-state/publish/",
            "credentials.json",
            "credentials-backup.json",
            "server.pem",
            "private.key",
            ".env",
            "queue.json",
            "queue.lock",
            "oldbackup.zip",
            "work-w1.json",
            "secret.json",
            "token.json",
        ):
            self.assertNotIn(forbidden, joined)
        self.assertFalse(any(name.endswith((".pem", ".key", ".env")) for name in names))
        self.assertFalse(any("credentials" in name.lower() for name in names))
        self.assertIn("static/portfolio/secret-garden.jpg", names)
        # The first backup is not inside the second.
        self.assertFalse(any("oldbackup" in name for name in names))
        # Private draft records/assets ARE part of the platform backup.
        self.assertIn(".studio-state/creation/drafts/d-abc123.json", names)
        self.assertIn(".studio-state/creation/drafts/d-abc123/assets/pic.png", names)

    def test_second_backup_gets_new_id_and_lists_both(self):
        first = self.create(note="one")
        second = self.create(note="two")
        self.assertNotEqual(first["id"], second["id"])
        rows = [row for row in platform_backup.list_backups(self.base) if row["ok"]]
        self.assertEqual({row["id"] for row in rows}, {first["id"], second["id"]})
        for row in rows:
            for key in ("id", "name", "size", "sha256", "created_at", "note", "ok", "file_count", "total_bytes", "path"):
                self.assertIn(key, row)
            self.assertTrue(row["ok"])
            self.assertEqual(row["sha256"], sha256((self.backups / row["name"]).read_bytes()))
            self.assertEqual(row["note"], "one" if row["id"] == first["id"] else "two")
        self.assertEqual(platform_backup.backup_path(self.base, first["id"]), self.backups / first["name"])
        self.assertEqual(platform_backup.backup_path(self.base, first["name"]), self.backups / first["name"])

    def test_list_backups_empty_and_backup_path_validation(self):
        empty_site = self.tmp / "empty-site"
        empty_site.mkdir()
        self.assertEqual(platform_backup.list_backups(empty_site), [])
        # A junk zip in the backups folder is reported as corrupt, never raised.
        rows = platform_backup.list_backups(self.base)
        junk = [row for row in rows if row["id"] == "20270101-000000-oldbackup"]
        self.assertEqual(len(junk), 1)
        self.assertFalse(junk[0]["ok"])
        self.assertTrue(junk[0]["error"])
        with self.assertRaises(BackupError) as ctx:
            platform_backup.backup_path(self.base, "missing")
        self.assertEqual(ctx.exception.code, "backup-not-found")
        for bad in ("../x", "a/b", "a\\b", "", ".."):
            with self.assertRaises(BackupError):
                platform_backup.backup_path(self.base, bad)
        self.assertEqual(platform_backup.list_backups(self.tmp / "no-site"), [])


class VerifyBackupTests(BackupBase):
    def test_verify_ok(self):
        item = self.create(note="verify")
        result = platform_backup.verify_backup(self.base, item["id"])
        self.assertTrue(result["ok"])
        self.assertTrue(result["verified"])
        self.assertEqual(result["id"], item["id"])
        self.assertEqual(result["files"], len(self.included))
        self.assertEqual(result["file_count"], len(self.included))
        self.assertEqual(result["total_bytes"], sum(len(data) for data in self.included.values()))
        self.assertEqual(result["sha256"], item["sha256"])
        self.assertEqual(result["errors"], [])

    def test_verify_detects_tampered_file_content(self):
        item = self.create()
        target = "posts/2027-01-02-hello.md"
        rewrite_zip(self.backups / item["name"], lambda name, data: data + b"tampered" if name == target else data)
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, item["id"])
        self.assertIn(ctx.exception.code, {"backup-invalid", "backup-crc"})
        self.assertFalse(ctx.exception.report["ok"])
        self.assertTrue(any(target in error for error in ctx.exception.report["errors"]))

    def test_verify_detects_tampered_manifest_hash(self):
        item = self.create()
        target = "works.json"

        def mutate(name: str, data: bytes) -> bytes:
            if name != MANIFEST:
                return data
            manifest = json.loads(data.decode("utf-8"))
            for entry in manifest["files"]:
                if entry["path"] == target:
                    entry["sha256"] = "0" * 64
            return json.dumps(manifest, ensure_ascii=False).encode("utf-8")

        rewrite_zip(self.backups / item["name"], mutate)
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, item["id"])
        self.assertEqual(ctx.exception.code, "backup-invalid")
        self.assertTrue(any(target in error for error in ctx.exception.report["errors"]))

    def test_verify_detects_corrupt_zip_and_bad_manifest(self):
        item = self.create()
        path = self.backups / item["name"]
        path.write_bytes(b"this is not a zip file")
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, item["id"])
        self.assertEqual(ctx.exception.code, "backup-corrupt")
        rows = [row for row in platform_backup.list_backups(self.base) if row["id"] == item["id"]]
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["ok"])
        self.assertTrue(rows[0]["error"])
        self.assertEqual(rows[0]["sha256"], sha256(b"this is not a zip file"))

        # Zip without manifest.json.
        bad = self.backups / "no-manifest.zip"
        build_zip(bad, [("posts/x.md", b"hello")])
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, "no-manifest")
        self.assertEqual(ctx.exception.code, "backup-corrupt")

        # Manifest that is not JSON.
        bad2 = self.backups / "bad-manifest.zip"
        build_zip(bad2, [(MANIFEST, b"{not json")])
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, "bad-manifest")
        self.assertEqual(ctx.exception.code, "backup-corrupt")

        # Manifest with the wrong format marker.
        bad3 = self.backups / "wrong-format.zip"
        build_zip(bad3, [(MANIFEST, json.dumps({"format": "something-else", "format_version": 1, "files": []}).encode())])
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, "wrong-format")
        self.assertEqual(ctx.exception.code, "backup-corrupt")

    def test_verify_detects_missing_and_extra_members(self):
        item = self.create()
        path = self.backups / item["name"]
        rewrite_zip(path, lambda name, data: None if name == "posts/2027-01-03-world.md" else data)
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, item["id"])
        self.assertEqual(ctx.exception.code, "backup-corrupt")
        self.assertIn("缺少", ctx.exception.message)

        item2 = self.create()
        path2 = self.backups / item2["name"]
        with zipfile.ZipFile(path2, "a", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("extra/sneaky.txt", "extra")
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, item2["id"])
        self.assertEqual(ctx.exception.code, "backup-corrupt")
        self.assertIn("清单之外", ctx.exception.message)

    def test_verify_rejects_traversal_and_symlink_entries(self):
        traversal = self.backups / "traversal.zip"
        manifest = {
            "format": "edward-notes-backup",
            "format_version": 1,
            "created_at": "2027-01-02T15:00:00+08:00",
            "note": "",
            "files": [{"path": "../evil.txt", "size": 4, "sha256": sha256(b"evil")}],
        }
        build_zip(traversal, [(MANIFEST, json.dumps(manifest).encode("utf-8")), ("../evil.txt", b"evil")])
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, "traversal")
        self.assertIn("不安全", ctx.exception.message)
        self.assertFalse((self.base / "evil.txt").exists())
        self.assertFalse((self.base.parent / "evil.txt").exists())

        symlink_zip = self.backups / "symlink.zip"
        manifest = {
            "format": "edward-notes-backup",
            "format_version": 1,
            "created_at": "2027-01-02T15:00:00+08:00",
            "note": "",
            "files": [{"path": "posts/link.md", "size": 4, "sha256": sha256(b"evil")}],
        }
        build_zip(
            symlink_zip,
            [(MANIFEST, json.dumps(manifest).encode("utf-8")), ("posts/link.md", b"evil")],
            symlinks={"posts/link.md"},
        )
        with self.assertRaises(BackupError) as ctx:
            platform_backup.verify_backup(self.base, "symlink")
        self.assertEqual(ctx.exception.code, "backup-unsafe")
        self.assertIn("符号链接", ctx.exception.message)


class RestoreBackupTests(BackupBase):
    def test_restore_default_goes_to_new_dir_and_never_overwrites_current(self):
        item = self.create(note="restore-me")
        # Change the live tree after the backup.
        hello = self.base / "posts" / "2027-01-02-hello.md"
        hello.write_text("当前已修改的内容。", encoding="utf-8")
        public_image = self.base / "static" / "images" / "upload-0123456789abcdef01234567.png"
        public_image.unlink()

        with self.assertRaises(BackupError) as ctx:
            platform_backup.restore_backup(self.base, item["id"])
        self.assertEqual(ctx.exception.code, "confirm-required")
        self.assertFalse((self.state / "restores").exists())

        result = platform_backup.restore_backup(self.base, item["id"], confirm=True)
        self.assertTrue(result["verified"])
        self.assertEqual(result["backup_id"], item["id"])
        self.assertEqual(result["files"], len(self.included))
        self.assertEqual(result["total_bytes"], sum(len(data) for data in self.included.values()))
        target = Path(result["restored_to"])
        self.assertTrue(target.is_dir())
        self.assertTrue(str(target).startswith(str((self.state / "restores").resolve())))
        self.assertEqual(target.parent, (self.state / "restores").resolve())
        self.assertFalse(result["overwritten"])
        # Every manifest file was restored byte-for-byte.
        for rel, expected in self.included.items():
            restored = target / rel
            self.assertTrue(restored.is_file(), rel)
            self.assertEqual(restored.read_bytes(), expected, rel)
        with zipfile.ZipFile(self.backups / item["name"], "r") as archive:
            self.assertEqual((target / MANIFEST).read_bytes(), archive.read(MANIFEST))
        # The live tree is untouched: our edit and deletion remain.
        self.assertEqual(hello.read_text(encoding="utf-8"), "当前已修改的内容。")
        self.assertFalse(public_image.exists())

        # A second default restore goes to a different directory.
        second = platform_backup.restore_backup(self.base, item["id"], confirm=True)
        self.assertNotEqual(second["restored_to"], result["restored_to"])

    def test_restore_explicit_target_inside_base_and_temp(self):
        item = self.create()
        rel_result = platform_backup.restore_backup(self.base, item["id"], target_dir="restore-out", confirm=True)
        target = Path(rel_result["restored_to"])
        self.assertEqual(target, (self.base / "restore-out").resolve())
        self.assertTrue(rel_result["explicit_target"])
        for rel, expected in self.included.items():
            self.assertEqual((target / rel).read_bytes(), expected, rel)

        abs_target = self.tmp / "restore-abs"
        abs_result = platform_backup.restore_backup(self.base, item["id"], target_dir=str(abs_target), confirm=True)
        self.assertEqual(Path(abs_result["restored_to"]), abs_target.resolve())
        self.assertEqual((abs_target / "posts" / "2027-01-02-hello.md").read_bytes(), self.included["posts/2027-01-02-hello.md"])

        inside_restores = self.state / "restores" / "explicit-name"
        result = platform_backup.restore_backup(self.base, item["id"], target_dir=str(inside_restores), confirm=True)
        self.assertEqual(Path(result["restored_to"]), inside_restores.resolve())

    def test_restore_rejects_target_outside_base_and_temp(self):
        item = self.create()
        outside = Path(tempfile.gettempdir()).resolve().parent / "edward-notes-restore-outside"
        with self.assertRaises(BackupError) as ctx:
            platform_backup.restore_backup(self.base, item["id"], target_dir=str(outside), confirm=True)
        self.assertEqual(ctx.exception.code, "bad-target")
        self.assertFalse(outside.exists())

    def test_restore_rejects_base_root_and_live_trees(self):
        item = self.create()
        for target in (
            self.base,
            self.base / "posts",
            self.base / "posts" / "sub",
            self.base / "static" / "images",
            self.state,
            self.state / "backups" / "nested",
            self.state / "exports" / "nested",
            self.state / "schedule" / "nested",
        ):
            with self.assertRaises(BackupError) as ctx:
                platform_backup.restore_backup(self.base, item["id"], target_dir=str(target), confirm=True)
            self.assertEqual(ctx.exception.code, "bad-target", str(target))
        # Nothing was written into the live trees.
        self.assertEqual(sorted(path.name for path in (self.base / "posts").glob("*.md")), ["2027-01-02-hello.md", "2027-01-03-world.md"])
        self.assertFalse((self.base / "posts" / "sub").exists())
        self.assertFalse((self.base / "static" / "images" / "posts").exists())

    def test_restore_conflict_by_default_and_overwrite_flag(self):
        item = self.create()
        target = self.base / "restore-x"
        platform_backup.restore_backup(self.base, item["id"], target_dir=str(target), confirm=True)
        restored_post = target / "posts" / "2027-01-02-hello.md"
        restored_post.write_text("恢复后又被改过。", encoding="utf-8")

        with self.assertRaises(BackupError) as ctx:
            platform_backup.restore_backup(self.base, item["id"], target_dir=str(target), confirm=True)
        self.assertEqual(ctx.exception.code, "restore-conflict")
        self.assertEqual(ctx.exception.status, 409)
        self.assertTrue(ctx.exception.conflicts)
        self.assertEqual(restored_post.read_text(encoding="utf-8"), "恢复后又被改过。")

        with patch.object(platform_backup.common, "atomic_write_bytes") as write:
            with self.assertRaises(BackupError) as error:
                platform_backup.restore_backup(self.base, item["id"], target_dir=str(target), confirm=True, overwrite=True)
            self.assertEqual(error.exception.status, 409)
            write.assert_not_called()
        self.assertEqual(restored_post.read_text(encoding="utf-8"), "恢复后又被改过。")

        # A non-empty target with unrelated files is also a conflict by default.
        unrelated = self.base / "restore-unrelated"
        unrelated.mkdir(parents=True)
        (unrelated / "keep.txt").write_text("keep me", encoding="utf-8")
        with self.assertRaises(BackupError) as ctx:
            platform_backup.restore_backup(self.base, item["id"], target_dir=str(unrelated), confirm=True)
        self.assertEqual(ctx.exception.code, "restore-conflict")
        self.assertIn("keep.txt", ctx.exception.conflicts)
        self.assertEqual((unrelated / "keep.txt").read_text(encoding="utf-8"), "keep me")
        with self.assertRaises(BackupError):
            platform_backup.restore_backup(self.base, item["id"], target_dir=str(unrelated), confirm=True, overwrite=True)
        self.assertEqual((unrelated / "keep.txt").read_text(encoding="utf-8"), "keep me")
        self.assertFalse((unrelated / "works.json").exists())

    def test_failed_second_write_only_cleans_new_files(self):
        item = self.create()
        target = self.base / "empty-restore"
        target.mkdir()
        write = platform_backup.common.atomic_write_bytes
        written = []

        def fail_second(path, data):
            if written:
                raise OSError("injected write failure")
            write(path, data)
            written.append(path)

        with patch.object(platform_backup.common, "atomic_write_bytes", side_effect=fail_second):
            with self.assertRaises(OSError):
                platform_backup.restore_backup(self.base, item["id"], target_dir=target, confirm=True)
        self.assertEqual(len(written), 1)
        self.assertFalse(written[0].exists())
        for name, content in self.included.items():
            self.assertEqual((self.base / name).read_bytes(), content)

    def test_restore_rejects_corrupt_backup_without_creating_target(self):
        item = self.create()
        rewrite_zip(self.backups / item["name"], lambda name, data: data + b"x" if name == "works.json" else data)
        target = self.base / "restore-corrupt"
        with self.assertRaises(BackupError):
            platform_backup.restore_backup(self.base, item["id"], target_dir=str(target), confirm=True)
        self.assertFalse(target.exists())

    def test_restore_rejects_symlink_target(self):
        item = self.create()
        real = self.tmp / "real-dir"
        real.mkdir()
        link = self.base / "link-out"
        try:
            os.symlink(real, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境无法创建符号链接")
        with self.assertRaises(BackupError) as ctx:
            platform_backup.restore_backup(self.base, item["id"], target_dir=str(link), confirm=True)
        self.assertEqual(ctx.exception.code, "bad-target")
        self.assertEqual(list(real.iterdir()), [])

    def test_restore_bad_ids_and_missing_backup(self):
        self.create()
        for bad in ("../x", "a/b", "", ".."):
            with self.assertRaises(BackupError):
                platform_backup.restore_backup(self.base, bad, confirm=True)
        with self.assertRaises(BackupError) as ctx:
            platform_backup.restore_backup(self.base, "does-not-exist", confirm=True)
        self.assertEqual(ctx.exception.code, "backup-not-found")


class BackupSymlinkTests(BackupBase):
    def test_backup_skips_symlinked_files(self):
        outside = self.tmp / "outside.md"
        outside.write_text("outside secret", encoding="utf-8")
        link = self.base / "posts" / "2027-01-04-link.md"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("当前环境无法创建符号链接")
        item = self.create()
        names = zip_names(self.backups / item["name"])
        self.assertNotIn("posts/2027-01-04-link.md", names)
        self.assertEqual(names, sorted([MANIFEST] + list(self.included)))


if __name__ == "__main__":
    unittest.main()
