"""V4.3 作品登记（works_registry）单元测试。

全部在临时目录里运行：把真实 ``works.json`` 复制到 temp 作为兼容样本，私有记录与
版本快照都写在 ``<temp>/.studio-state/creation/`` 下，不碰仓库真实状态与真实
``works.json``。覆盖：旧条目兼容读取、私有保存不公开、发布需确认与校验、版本快照/
列表/回滚（不删历史）、下架、相关作品、未知字段保留、扩展 kind、旧式条目回滚。
"""

from __future__ import annotations

import copy
import json
import shutil
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from creation_common import CreationError, state_root
from tests.support import REPO_ROOT, TempDirMixin
import works_registry
from works_registry import WorkError

REAL_WORKS = REPO_ROOT / "works.json"
LEGACY_IDS = ["market-watch-sample", "unsospironelcielosereno"]


def read_works(base: Path) -> dict:
    return json.loads((base / "works.json").read_text(encoding="utf-8"))


class WorksTestBase(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.real_before = REAL_WORKS.read_bytes()
        self.base = self.tmp / "site"
        self.base.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REAL_WORKS, self.base / "works.json")

    def tearDown(self):
        # 任何用例都不允许改动仓库里的真实 works.json。
        self.assertEqual(REAL_WORKS.read_bytes(), self.real_before, "真实 works.json 被改动")
        super().tearDown()

    def new_work(self, **overrides) -> dict:
        payload = {
            "title": "测试作品",
            "title_en": "Test Work",
            "summary": "用于测试的摘要。",
            "summary_en": "A summary for tests.",
            "kind": "article",
            "category": "writing",
            "tags": ["测试", "示例"],
            "tags_en": ["Test"],
            "series": "测试系列",
            "series_order": 1,
            "date": "2027-01-02",
            "cover": "static/portfolio/cover-test.jpg",
            "license": "CC BY 4.0",
            "credits": "测试制作说明",
            "downloads": [{"label": "PDF", "path": "static/portfolio/test.pdf", "kind": "pdf", "size": 2048}],
        }
        payload.update(overrides)
        return payload


class LegacyCompatibilityTests(WorksTestBase):
    def test_load_public_reads_existing_entries_without_touching_file(self):
        before = (self.base / "works.json").read_bytes()
        works = works_registry.load_public(self.base)
        self.assertEqual([w["id"] for w in works], LEGACY_IDS)
        self.assertEqual(works[0]["title"], "市场观察示例集")
        self.assertEqual(works[0]["post"], "market-watch-sample")
        self.assertEqual(works[0]["kind"], "collection")
        self.assertEqual(works[1]["kind"], "novel")
        self.assertEqual(works[1]["subtitle"], "长篇小说")
        self.assertIn("旧日听课手记", works[1]["summary"])
        self.assertEqual(works[1]["epub"], "")
        # 规范化补上的默认值
        self.assertEqual(works[1]["category"], "writing")
        self.assertEqual(works[1]["version"], 1)
        self.assertEqual(works[1]["kind_label"], "长篇小说")
        self.assertEqual(works[0]["status"], "连载")
        # 不修改文件
        self.assertEqual((self.base / "works.json").read_bytes(), before)

    def test_missing_empty_and_bom_works_file(self):
        base = self.tmp / "empty-site"
        base.mkdir()
        self.assertEqual(works_registry.load_public(base), [])
        (base / "works.json").write_text("  \n", encoding="utf-8")
        self.assertEqual(works_registry.load_public(base), [])
        (base / "works.json").write_bytes(b"\xef\xbb\xbf")
        self.assertEqual(works_registry.load_public(base), [])
        (base / "works.json").write_text('{"works": []}', encoding="utf-8")
        self.assertEqual(works_registry.load_public(base), [])
        # base 省略时使用仓库自身（只读，不修改）
        self.assertEqual([w["id"] for w in works_registry.load_public()], LEGACY_IDS)

    def test_invalid_works_json_raises_work_error(self):
        bad_values = [
            "{not json",
            "[]",
            '{"works": {}}',
            '{"works": ["x"]}',
            '{"works": [{"title": "缺 id"}]}',
            '{"works": [{"id": "x"}]}',
            '{"works": [{"id": "x", "title": "A"}, {"id": "x", "title": "B"}]}',
        ]
        for index, text in enumerate(bad_values):
            base = self.tmp / f"bad-{index}"
            base.mkdir()
            (base / "works.json").write_text(text, encoding="utf-8")
            with self.subTest(text=text):
                with self.assertRaises(WorkError) as ctx:
                    works_registry.load_public(base)
                self.assertIsInstance(ctx.exception, CreationError)
                self.assertTrue(ctx.exception.message)

    def test_unknown_fields_and_other_entries_preserved(self):
        doc = read_works(self.base)
        doc["schema"] = 2
        doc["notes"] = {"keep": True}
        doc["works"][0]["custom_field"] = {"legacy": "keep-me"}
        (self.base / "works.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

        # 旧条目上的未知字段在私有记录里也保留
        legacy_saved = works_registry.save_work(self.base, {"id": "market-watch-sample", "tags": ["保留测试"]})
        self.assertEqual(legacy_saved["custom_field"], {"legacy": "keep-me"})
        self.assertEqual(legacy_saved["subtitle"], "经济与金融栏目示例")
        self.assertIn("custom_field", legacy_saved)
        # 发布另一条新作品：未触碰的旧条目（含未知字段）原样保留，顶层未知键也保留
        works_registry.save_work(self.base, self.new_work(id="new-work"))
        works_registry.publish_work(self.base, "new-work", confirm=True)
        after = read_works(self.base)
        self.assertEqual(after["schema"], 2)
        self.assertEqual(after["notes"], {"keep": True})
        self.assertEqual([w["id"] for w in after["works"]], LEGACY_IDS + ["new-work"])
        self.assertEqual(after["works"][0], doc["works"][0], "未触碰的旧条目必须原样保留")
        self.assertEqual(after["works"][1], doc["works"][1])

    def test_save_legacy_work_seeds_from_public_entry_and_snapshots_it(self):
        saved = works_registry.save_work(self.base, {"id": "unsospironelcielosereno", "tags": ["小说"]})
        self.assertEqual(saved["id"], "unsospironelcielosereno")
        self.assertEqual(saved["title"], "晴空的叹息")
        self.assertEqual(saved["post"], "unsospironelcielosereno")
        self.assertEqual(saved["epub"], "")
        self.assertEqual(saved["tags"], ["小说"])
        # 只写私有记录，不改公开文件
        self.assertEqual(read_works(self.base)["works"][1]["tags"] if "tags" in read_works(self.base)["works"][1] else None, None)
        versions = works_registry.list_versions(self.base, "unsospironelcielosereno")
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["reason"], "save")
        self.assertTrue(versions[0]["public"])
        snap = works_registry.get_version(self.base, "unsospironelcielosereno", versions[0]["id"])
        self.assertIn("subtitle", snap["public_entry"])
        self.assertNotIn("category", snap["public_entry"], "旧式公开条目快照应保持原始形状")


class PrivateSaveTests(WorksTestBase):
    def test_save_work_does_not_publish(self):
        before = (self.base / "works.json").read_bytes()
        saved = works_registry.save_work(self.base, self.new_work(id="private-only"))
        self.assertEqual(saved["id"], "private-only")
        self.assertEqual(saved["visibility"], "private")
        self.assertEqual(saved["status"], "draft")
        self.assertEqual(saved["version"], 1)
        record_path = state_root(self.base) / "works" / "private-only.json"
        self.assertTrue(record_path.is_file())
        self.assertEqual((self.base / "works.json").read_bytes(), before, "save_work 不得写 works.json")
        self.assertNotIn("private-only", [w["id"] for w in works_registry.load_public(self.base)])
        got = works_registry.get_work(self.base, "private-only")
        self.assertIsNotNone(got)
        self.assertTrue(got["is_private"])
        self.assertFalse(got["public"])
        self.assertEqual(got["work"]["title"], "测试作品")
        listed = works_registry.list_private(self.base)
        self.assertEqual([w["id"] for w in listed], ["private-only"])
        self.assertNotIn("public_state", listed[0], "list_private 返回纯记录")
        all_items = {w["id"]: w for w in works_registry.list_all(self.base)}
        self.assertIs(all_items["private-only"]["public_state"], False)
        self.assertEqual(all_items["private-only"]["public_state_detail"], "unpublished")
        self.assertTrue(all_items["private-only"]["is_private"])
        self.assertIs(all_items["market-watch-sample"]["public_state"], True)
        self.assertEqual(all_items["market-watch-sample"]["public_state_detail"], "legacy")
        self.assertFalse(all_items["market-watch-sample"]["is_private"])
        self.assertTrue(all_items["market-watch-sample"]["public"])

    def test_save_requires_title_or_id(self):
        with self.assertRaises(WorkError):
            works_registry.save_work(self.base, {"summary": "no title"})
        with self.assertRaises(WorkError):
            works_registry.save_work(self.base, "not a dict")  # type: ignore[arg-type]

    def test_save_merges_and_preserves_unknown_fields(self):
        first = works_registry.save_work(
            self.base,
            self.new_work(id="merge-me", custom_extension={"nested": [1, 2]}, private_note="kept"),
        )
        self.assertEqual(first["custom_extension"], {"nested": [1, 2]})
        self.assertEqual(first["private_note"], "kept")
        second = works_registry.save_work(self.base, {"id": "merge-me", "title": "改过的标题"})
        self.assertEqual(second["title"], "改过的标题")
        self.assertEqual(second["summary"], "用于测试的摘要。", "未提交的字段应沿用旧记录")
        self.assertEqual(second["custom_extension"], {"nested": [1, 2]}, "未知字段必须保留")
        self.assertEqual(second["private_note"], "kept")
        self.assertEqual(second["date"], "2027-01-02")

        published = works_registry.publish_work(self.base, "merge-me", confirm=True)
        self.assertNotIn("custom_extension", published["public_entry"], "公开条目只投影公开字段")
        self.assertNotIn("private_note", published["public_entry"])
        got = works_registry.get_work(self.base, "merge-me")
        self.assertEqual(got["work"]["custom_extension"], {"nested": [1, 2]}, "私有记录仍保留未知字段")

    def test_save_snapshots_previous_version(self):
        works_registry.save_work(self.base, self.new_work(id="snap-me", title="第一版"))
        works_registry.save_work(self.base, self.new_work(id="snap-me", title="第二版"))
        versions = works_registry.list_versions(self.base, "snap-me")
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0]["reason"], "save")
        self.assertEqual(versions[0]["version"], 1)
        self.assertFalse(versions[0]["public"])
        snap = works_registry.get_version(self.base, "snap-me", versions[0]["id"])
        self.assertEqual(snap["work"]["title"], "第一版")
        self.assertIsNone(snap["public_entry"])
        self.assertEqual(works_registry.get_work(self.base, "snap-me")["work"]["title"], "第二版")

    def test_snapshot_manual_and_errors(self):
        works_registry.save_work(self.base, self.new_work(id="manual-snap"))
        meta = works_registry.snapshot_work(self.base, "manual-snap", reason="manual")
        self.assertEqual(meta["reason"], "manual")
        self.assertFalse(meta["public"])
        self.assertEqual(meta["version"], 1)
        self.assertEqual(len(works_registry.list_versions(self.base, "manual-snap")), 1)
        with self.assertRaises(WorkError):
            works_registry.snapshot_work(self.base, "does-not-exist")
        with self.assertRaises(WorkError):
            works_registry.get_version(self.base, "manual-snap", "../../etc/passwd")
        with self.assertRaises(WorkError):
            works_registry.get_version(self.base, "manual-snap", "missing-version")

    def test_save_does_not_touch_other_works_or_versions(self):
        works_registry.save_work(self.base, self.new_work(id="one"))
        works_registry.save_work(self.base, self.new_work(id="two"))
        self.assertEqual(len(works_registry.list_private(self.base)), 2)
        self.assertEqual(len(works_registry.list_versions(self.base, "one")), 0)
        self.assertEqual(len(works_registry.list_versions(self.base, "two")), 0)
        self.assertEqual((self.base / "works.json").read_bytes(), self.real_before)


class PublishTests(WorksTestBase):
    def test_publish_requires_confirm(self):
        works_registry.save_work(self.base, self.new_work(id="confirm-me"))
        before = (self.base / "works.json").read_bytes()
        for kwargs in ({}, {"confirm": False}, {"confirm": "yes"}):  # type: ignore[dict-item]
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(WorkError) as ctx:
                    works_registry.publish_work(self.base, "confirm-me", **kwargs)  # type: ignore[arg-type]
                self.assertEqual(ctx.exception.code, "confirm-required")
        self.assertEqual((self.base / "works.json").read_bytes(), before)
        self.assertFalse(works_registry.get_work(self.base, "confirm-me")["public"])

    def test_publish_missing_work(self):
        with self.assertRaises(WorkError) as ctx:
            works_registry.publish_work(self.base, "no-such-work", confirm=True)
        self.assertEqual(ctx.exception.code, "work-not-found")

    def test_publish_appends_new_work_and_keeps_private_record(self):
        works_registry.save_work(self.base, self.new_work(id="publish-me"))
        result = works_registry.publish_work(self.base, "publish-me", confirm=True)
        self.assertEqual(result["work_id"], "publish-me")
        self.assertEqual(result["version"], 2, "首次发布：记录 version 1 → +1")
        self.assertTrue(result["published"])
        self.assertTrue(result["public"])
        self.assertEqual(result["work"]["version"], 2)
        self.assertEqual(result["work"]["visibility"], "public")
        self.assertEqual(result["work"]["status"], "published")
        self.assertEqual(result["snapshot"]["reason"], "publish")
        self.assertTrue(result["snapshot"]["public"])
        self.assertEqual(result["snapshot"]["version"], 2)

        doc = read_works(self.base)
        self.assertEqual([w["id"] for w in doc["works"]], LEGACY_IDS + ["publish-me"])
        entry = doc["works"][-1]
        self.assertEqual(entry["title"], "测试作品")
        self.assertEqual(entry["title_en"], "Test Work")
        self.assertEqual(entry["summary"], "用于测试的摘要。")
        self.assertEqual(entry["kind"], "article")
        self.assertEqual(entry["category"], "writing")
        self.assertEqual(entry["tags"], ["测试", "示例"])
        self.assertEqual(entry["date"], "2027-01-02")
        self.assertEqual(entry["version"], 2)
        self.assertEqual(entry["status"], "published")
        self.assertEqual(entry["cover"], "static/portfolio/cover-test.jpg")
        self.assertEqual(entry["downloads"][0]["path"], "static/portfolio/test.pdf")
        for private_key in ("visibility", "created_at", "updated_at", "private_note", "custom_extension"):
            self.assertNotIn(private_key, entry)
        # 私有记录仍在，且状态同步
        got = works_registry.get_work(self.base, "publish-me")
        self.assertTrue(got["is_private"])
        self.assertTrue(got["public"])
        self.assertEqual(got["work"]["visibility"], "public")
        self.assertEqual(got["work"]["version"], 2)
        self.assertEqual(works_registry.list_all(self.base)[0]["id"], "publish-me")
        listed_published = next(w for w in works_registry.list_all(self.base) if w["id"] == "publish-me")
        self.assertIs(listed_published["public_state"], True)
        self.assertEqual(listed_published["public_state_detail"], "published")

    def test_publish_replaces_same_id_in_place(self):
        works_registry.save_work(
            self.base,
            {"id": "unsospironelcielosereno", "summary": "更新后的简介（测试）", "tags": ["小说", "修订"]},
        )
        result = works_registry.publish_work(self.base, "unsospironelcielosereno", confirm=True)
        self.assertEqual(result["version"], 2)
        doc = read_works(self.base)
        self.assertEqual([w["id"] for w in doc["works"]], LEGACY_IDS, "同 id 原位替换，不改变顺序")
        entry = doc["works"][1]
        self.assertEqual(entry["summary"], "更新后的简介（测试）")
        self.assertEqual(entry["tags"], ["小说", "修订"])
        self.assertEqual(entry["post"], "unsospironelcielosereno")
        self.assertEqual(entry["subtitle"], "长篇小说")
        self.assertEqual(entry["kind"], "novel")
        self.assertEqual(entry["status"], "完结", "公开状态值保持不变")
        self.assertEqual(entry["version"], 2)
        self.assertEqual(doc["works"][0], json.loads(self.real_before)["works"][0])

    def test_publish_validation_error_blocks_write(self):
        works_registry.save_work(self.base, self.new_work(id="invalid-me"))
        before = (self.base / "works.json").read_bytes()
        fake_issue = [{"level": "error", "code": "missing-title", "message": "作品缺少标题。"}]
        with mock.patch.object(works_registry, "validate_work", return_value=fake_issue):
            with self.assertRaises(WorkError) as ctx:
                works_registry.publish_work(self.base, "invalid-me", confirm=True)
        self.assertEqual(ctx.exception.code, "validation-failed")
        self.assertIn("作品缺少标题", ctx.exception.message)
        self.assertEqual((self.base / "works.json").read_bytes(), before)
        self.assertFalse(works_registry.get_work(self.base, "invalid-me")["public"])

    def test_publish_fills_missing_date_and_public_status(self):
        works_registry.save_work(
            self.base,
            {"id": "no-date", "title": "无日期作品", "kind": "photography", "status": "archived"},
        )
        result = works_registry.publish_work(self.base, "no-date", confirm=True)
        self.assertEqual(result["work"]["date"], date.today().isoformat())
        self.assertEqual(result["work"]["status"], "published")
        self.assertEqual(result["public_entry"]["status"], "published")

    def test_publish_extension_kind_with_content_types(self):
        (self.base / "content_types.json").write_text(
            json.dumps(
                {
                    "types": {"podcast": {"label": "播客", "label_en": "Podcast", "category": "audio"}},
                    "categories": {"audio": {"label": "音频", "label_en": "Audio"}},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        works_registry.save_work(
            self.base,
            {"id": "podcast-1", "title": "播客一期", "kind": "podcast", "category": "audio", "date": "2027-01-02"},
        )
        result = works_registry.publish_work(self.base, "podcast-1", confirm=True)
        self.assertEqual(result["public_entry"]["kind"], "podcast")
        self.assertEqual(result["public_entry"]["kind_label"], "播客")
        self.assertEqual(result["public_entry"]["kind_label_en"], "Podcast")
        self.assertEqual(result["public_entry"]["category"], "audio")
        public = {w["id"]: w for w in works_registry.load_public(self.base)}
        self.assertEqual(public["podcast-1"]["kind"], "podcast")
        self.assertEqual(public["podcast-1"]["kind_label"], "播客")
        self.assertEqual(public["podcast-1"]["category"], "audio")

    def test_publish_unknown_kind_with_explicit_labels(self):
        works_registry.save_work(
            self.base,
            {"id": "zine-1", "title": "独立杂志", "kind": "zine", "kind_label": "独立杂志", "kind_label_en": "Zine"},
        )
        result = works_registry.publish_work(self.base, "zine-1", confirm=True)
        self.assertEqual(result["public_entry"]["kind"], "zine")
        self.assertEqual(result["public_entry"]["kind_label"], "独立杂志")
        self.assertEqual(result["public_entry"]["kind_label_en"], "Zine")
        public = {w["id"]: w for w in works_registry.load_public(self.base)}
        self.assertEqual(public["zine-1"]["kind_label"], "独立杂志")

    def test_publish_legacy_entry_without_private_record(self):
        result = works_registry.publish_work(self.base, "market-watch-sample", confirm=True)
        self.assertEqual(result["version"], 2)
        doc = read_works(self.base)
        entry = doc["works"][0]
        self.assertEqual(entry["id"], "market-watch-sample")
        self.assertEqual(entry["post"], "market-watch-sample")
        self.assertEqual(entry["subtitle"], "经济与金融栏目示例")
        self.assertEqual(entry["version"], 2)
        self.assertEqual(entry["status"], "连载")
        self.assertTrue((state_root(self.base) / "works" / "market-watch-sample.json").is_file())


class UnpublishTests(WorksTestBase):
    def test_unpublish_requires_confirm(self):
        works_registry.save_work(self.base, self.new_work(id="unpublish-me"))
        works_registry.publish_work(self.base, "unpublish-me", confirm=True)
        before = (self.base / "works.json").read_bytes()
        with self.assertRaises(WorkError) as ctx:
            works_registry.unpublish_work(self.base, "unpublish-me", confirm=False)
        self.assertEqual(ctx.exception.code, "confirm-required")
        self.assertEqual((self.base / "works.json").read_bytes(), before)

    def test_unpublish_removes_public_marks_draft_and_keeps_versions(self):
        works_registry.save_work(self.base, self.new_work(id="unpublish-me"))
        works_registry.publish_work(self.base, "unpublish-me", confirm=True)
        versions_before = works_registry.list_versions(self.base, "unpublish-me")
        self.assertEqual(len(versions_before), 1)
        result = works_registry.unpublish_work(self.base, "unpublish-me", confirm=True)
        self.assertFalse(result["published"])
        self.assertFalse(result["public"])
        self.assertTrue(result["removed"])
        self.assertEqual(result["snapshot"]["reason"], "unpublish")
        self.assertTrue(result["snapshot"]["public"], "下架快照记录被移除的公开状态")
        self.assertEqual(result["work"]["visibility"], "private")
        self.assertEqual(result["work"]["status"], "draft")
        self.assertEqual([w["id"] for w in read_works(self.base)["works"]], LEGACY_IDS)
        got = works_registry.get_work(self.base, "unpublish-me")
        self.assertTrue(got["is_private"])
        self.assertFalse(got["public"])
        self.assertEqual(got["work"]["status"], "draft")
        versions_after = works_registry.list_versions(self.base, "unpublish-me")
        self.assertEqual(len(versions_after), 2, "不删历史，只新增一条下架快照")
        self.assertIn(versions_before[0]["id"], [v["id"] for v in versions_after])
        state = next(w for w in works_registry.list_all(self.base) if w["id"] == "unpublish-me")
        self.assertIs(state["public_state"], False)
        self.assertEqual(state["public_state_detail"], "unpublished")
        # 其它旧条目保持原样
        self.assertEqual(read_works(self.base)["works"][0]["id"], LEGACY_IDS[0])

    def test_unpublish_not_public_raises(self):
        works_registry.save_work(self.base, self.new_work(id="still-private"))
        with self.assertRaises(WorkError) as ctx:
            works_registry.unpublish_work(self.base, "still-private", confirm=True)
        self.assertEqual(ctx.exception.code, "not-public")
        with self.assertRaises(WorkError):
            works_registry.unpublish_work(self.base, "never-existed", confirm=True)

    def test_unpublish_legacy_creates_private_record(self):
        result = works_registry.unpublish_work(self.base, "unsospironelcielosereno", confirm=True)
        self.assertEqual(result["work"]["post"], "unsospironelcielosereno")
        self.assertEqual(result["work"]["subtitle"], "长篇小说")
        self.assertEqual(result["work"]["status"], "draft")
        self.assertEqual([w["id"] for w in read_works(self.base)["works"]], ["market-watch-sample"])
        record = state_root(self.base) / "works" / "unsospironelcielosereno.json"
        self.assertTrue(record.is_file())


class RollbackTests(WorksTestBase):
    def test_rollback_requires_confirm_and_valid_snapshot(self):
        works_registry.save_work(self.base, self.new_work(id="rb-me", title="A"))
        works_registry.publish_work(self.base, "rb-me", confirm=True)
        version_id = works_registry.list_versions(self.base, "rb-me")[0]["id"]
        with self.assertRaises(WorkError) as ctx:
            works_registry.rollback_work(self.base, "rb-me", version_id, confirm=False)
        self.assertEqual(ctx.exception.code, "confirm-required")
        with self.assertRaises(WorkError):
            works_registry.rollback_work(self.base, "rb-me", "missing", confirm=True)
        with self.assertRaises(WorkError):
            works_registry.rollback_work(self.base, "rb-me", "../escape", confirm=True)

    def test_rollback_to_published_snapshot_restores_public_content(self):
        works_registry.save_work(self.base, self.new_work(id="rb-pub", title="已发布版本"))
        published = works_registry.publish_work(self.base, "rb-pub", confirm=True)
        publish_snapshot = published["snapshot"]["id"]
        works_registry.save_work(self.base, {"id": "rb-pub", "title": "编辑中的新标题"})
        # 未发布前 works.json 仍是旧内容
        self.assertEqual(read_works(self.base)["works"][-1]["title"], "已发布版本")
        result = works_registry.rollback_work(self.base, "rb-pub", publish_snapshot, confirm=True)
        self.assertTrue(result["published"])
        self.assertTrue(result["public"])
        self.assertEqual(result["restored_from"], publish_snapshot)
        self.assertEqual(result["work"]["title"], "已发布版本")
        self.assertEqual(result["work"]["visibility"], "public")
        self.assertEqual(result["work"]["status"], "published")
        self.assertEqual(result["version"], 3, "回滚版本号 = 当前最大版本 + 1")
        entry = read_works(self.base)["works"][-1]
        self.assertEqual(entry["title"], "已发布版本")
        self.assertEqual(entry["version"], 3)
        self.assertEqual(entry["visibility"] if "visibility" in entry else None, None)
        self.assertEqual(result["snapshot"]["reason"], "rollback")
        self.assertTrue(result["snapshot"]["public"])
        self.assertEqual(result["snapshot"]["version"], 3)
        got = works_registry.get_work(self.base, "rb-pub")
        self.assertTrue(got["public"])
        self.assertEqual(got["work"]["title"], "已发布版本")
        # 历史只增不减
        versions = works_registry.list_versions(self.base, "rb-pub")
        ids = [v["id"] for v in versions]
        self.assertIn(publish_snapshot, ids)
        self.assertIn(result["snapshot"]["id"], ids)
        self.assertEqual(len(versions), 3, "publish + save(旧公开版) + rollback")

    def test_rollback_to_private_draft_removes_from_public(self):
        works_registry.save_work(self.base, self.new_work(id="rb-draft", title="草稿第一版"))
        works_registry.save_work(self.base, {"id": "rb-draft", "title": "草稿第二版"})
        draft_snapshot = next(
            v["id"] for v in works_registry.list_versions(self.base, "rb-draft") if not v["public"]
        )
        works_registry.publish_work(self.base, "rb-draft", confirm=True)
        self.assertIn("rb-draft", [w["id"] for w in read_works(self.base)["works"]])
        result = works_registry.rollback_work(self.base, "rb-draft", draft_snapshot, confirm=True)
        self.assertFalse(result["published"])
        self.assertFalse(result["public"])
        self.assertEqual(result["work"]["title"], "草稿第一版")
        self.assertEqual(result["work"]["visibility"], "private")
        self.assertEqual(result["work"]["status"], "draft")
        self.assertNotIn("rb-draft", [w["id"] for w in read_works(self.base)["works"]])
        self.assertEqual([w["id"] for w in read_works(self.base)["works"]], LEGACY_IDS)
        got = works_registry.get_work(self.base, "rb-draft")
        self.assertTrue(got["is_private"])
        self.assertFalse(got["public"])
        self.assertEqual(got["work"]["title"], "草稿第一版")
        self.assertFalse(result["snapshot"]["public"])
        self.assertEqual(result["snapshot"]["reason"], "rollback")

    def test_rollback_to_legacy_snapshot_restores_original_shape(self):
        original_entry = copy.deepcopy(read_works(self.base)["works"][0])
        unpublished = works_registry.unpublish_work(self.base, "market-watch-sample", confirm=True)
        self.assertEqual([w["id"] for w in read_works(self.base)["works"]], ["unsospironelcielosereno"])
        result = works_registry.rollback_work(self.base, "market-watch-sample", unpublished["snapshot"]["id"], confirm=True)
        self.assertTrue(result["published"])
        entries = read_works(self.base)["works"]
        self.assertEqual(len(entries), 2)
        restored = next(w for w in entries if w["id"] == "market-watch-sample")
        self.assertEqual(restored, original_entry, "legacy 快照回滚后应保持原始条目形状（不追加新字段）")
        self.assertEqual(restored["status"], "连载")
        self.assertNotIn("category", restored)

    def test_rollback_then_publish_is_monotonic_and_history_kept(self):
        works_registry.save_work(self.base, self.new_work(id="rb-mono", title="V1"))
        first = works_registry.publish_work(self.base, "rb-mono", confirm=True)
        works_registry.save_work(self.base, {"id": "rb-mono", "title": "V2"})
        second = works_registry.publish_work(self.base, "rb-mono", confirm=True)
        self.assertEqual([first["version"], second["version"]], [2, 3])
        rollback = works_registry.rollback_work(self.base, "rb-mono", first["snapshot"]["id"], confirm=True)
        self.assertEqual(rollback["version"], 4)
        self.assertEqual(read_works(self.base)["works"][-1]["title"], "V1")
        again = works_registry.publish_work(self.base, "rb-mono", confirm=True)
        self.assertEqual(again["version"], 5)
        self.assertEqual(read_works(self.base)["works"][-1]["version"], 5)
        ids = [v["id"] for v in works_registry.list_versions(self.base, "rb-mono")]
        for expected in (first["snapshot"]["id"], second["snapshot"]["id"], rollback["snapshot"]["id"]):
            self.assertIn(expected, ids)
        self.assertGreaterEqual(len(ids), 5)


class RelatedWorksTests(WorksTestBase):
    def _works(self):
        return [
            {"id": "self", "title": "本体", "tags": ["摄影", "城市"], "series": "城市散步", "category": "photography", "kind": "photography", "date": "2027-01-01"},
            {"id": "explicit", "title": "显式关联", "tags": ["无关"], "category": "writing", "kind": "article", "date": "2026-01-01"},
            {"id": "same-series", "title": "同系列", "tags": [], "series": "城市散步", "category": "writing", "kind": "article", "date": "2027-02-01"},
            {"id": "shared-tags", "title": "同标签", "tags": ["城市", "胶片"], "category": "writing", "kind": "article", "date": "2027-03-01"},
            {"id": "same-category", "title": "同分类", "tags": [], "category": "photography", "kind": "article", "date": "2027-04-01"},
            {"id": "unrelated", "title": "无关", "tags": [], "category": "music", "kind": "music", "date": "2027-05-01"},
        ]

    def test_related_works_ranking_and_limit(self):
        works = self._works()
        work = dict(works[0], related=["explicit", "self", "missing"])
        related = works_registry.related_works(work, works, limit=4)
        ids = [w["id"] for w in related]
        self.assertEqual(ids[0], "explicit", "显式 related 优先且按给定顺序")
        self.assertNotIn("self", ids)
        self.assertNotIn("missing", ids)
        self.assertNotIn("unrelated", ids)
        self.assertEqual(len(ids), 4)
        # 同系列 4 分 > 共享两个标签 4 分（并列按日期新→旧）→ 共享一个标签 2 分 → 同分类 1 分
        self.assertEqual(set(ids[1:]), {"same-series", "shared-tags", "same-category"})
        self.assertLess(ids.index("same-series"), ids.index("same-category"))
        limited = works_registry.related_works(work, works, limit=2)
        self.assertEqual([w["id"] for w in limited], ["explicit", "same-series"])
        self.assertEqual(works_registry.related_works(work, works, limit=0), [])
        self.assertEqual(works_registry.related_works(work, works, limit=-1), [])

    def test_related_works_without_signals_or_with_bad_input(self):
        works = self._works()
        self.assertEqual(works_registry.related_works(works[0], [works[0], works[5]]), [])
        self.assertEqual(works_registry.related_works("bad", works), [])  # type: ignore[arg-type]
        self.assertEqual(works_registry.related_works(works[0], None), [])  # type: ignore[arg-type]
        # related 写成逗号字符串也兼容
        work = dict(works[0], related="explicit, shared-tags")
        ids = [w["id"] for w in works_registry.related_works(work, works, limit=2)]
        self.assertEqual(ids, ["explicit", "shared-tags"])

    def test_related_works_accepts_normalized_public_records(self):
        works = works_registry.load_public(self.base)
        result = works_registry.related_works(
            {"id": "market-watch-sample", "kind": "collection", "category": "writing", "tags": []}, works, limit=4
        )
        self.assertEqual([w["id"] for w in result], ["unsospironelcielosereno"], "同分类（writing）的旧作品可作为相关项")


class GetWorkTests(WorksTestBase):
    def test_get_work_private_priority_and_public_fallback(self):
        legacy = works_registry.get_work(self.base, "market-watch-sample")
        self.assertIsNotNone(legacy)
        self.assertFalse(legacy["is_private"])
        self.assertTrue(legacy["public"])
        self.assertEqual(legacy["work"]["visibility"], "public")
        self.assertEqual(legacy["work"]["subtitle"], "经济与金融栏目示例")
        self.assertIsNone(works_registry.get_work(self.base, "missing-work"))

        works_registry.save_work(self.base, {"id": "market-watch-sample", "summary": "私有草稿简介"})
        got = works_registry.get_work(self.base, "market-watch-sample")
        self.assertTrue(got["is_private"])
        self.assertTrue(got["public"], "仍存在于 works.json，故 public=True")
        self.assertEqual(got["work"]["summary"], "私有草稿简介")
        self.assertEqual(got["work"]["post"], "market-watch-sample")
        # 公开文件仍是旧简介（保存不自动发布）
        self.assertEqual(read_works(self.base)["works"][0]["description"], "把「市场观察示例」系列整理成可连续阅读的小册子；数据为合成演示，不构成投资建议。")

    def test_public_entry_helper(self):
        raw = works_registry.public_entry(self.base, "unsospironelcielosereno")
        self.assertEqual(raw["title"], "晴空的叹息")
        raw["title"] = "外部修改副本"
        self.assertEqual(works_registry.public_entry(self.base, "unsospironelcielosereno")["title"], "晴空的叹息")
        self.assertIsNone(works_registry.public_entry(self.base, "missing"))
        self.assertIsNone(works_registry.public_entry(self.tmp / "no-site", "x"))

    def test_list_private_skips_corrupt_records(self):
        works_registry.save_work(self.base, self.new_work(id="good"))
        directory = state_root(self.base) / "works"
        (directory / "broken.json").write_text("{not json", encoding="utf-8")
        (directory / "list.json").write_text("[]", encoding="utf-8")
        self.assertEqual([w["id"] for w in works_registry.list_private(self.base)], ["good"])


if __name__ == "__main__":
    unittest.main()
