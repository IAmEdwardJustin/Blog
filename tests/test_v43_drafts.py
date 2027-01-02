"""V4.3 私有草稿：CRUD、版本、预览、检查、显式发布、文章回滚。

全部用例只使用临时目录（``tests.support.TempDirMixin``），不触碰真实
``.studio-state``、真实 ``posts/`` / ``static/`` / ``dist/``，也不运行
``build_site``。预览只调用 build 的纯渲染函数（模板从仓库只读读取）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import unittest
from pathlib import Path

import build
import creation_drafts
from creation_drafts import DraftError

from tests.support import REPO_ROOT, TempDirMixin

#: 1x1 PNG（透明）。
PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
#: 另一张 1x1 PNG（不同字节，用于区分素材哈希）。
PNG2_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def png_bytes(b64: str = PNG_B64) -> bytes:
    return base64.b64decode(b64)


def make_base(tmp: Path) -> Path:
    base = tmp / "site"
    (base / "posts").mkdir(parents=True)
    (base / "static" / "images").mkdir(parents=True)
    return base


def payload(**overrides) -> dict:
    data = {
        "title": "测试文章",
        "title_en": "Test Article",
        "summary": "一段用于测试的摘要。",
        "summary_en": "A short summary for tests.",
        "content": "第一段正文。\n\n第二段正文。",
        "content_en": "First paragraph.\n\nSecond paragraph.",
        "kind": "article",
        "section": "essays",
        "tags": ["测试", "随笔"],
        "tags_en": ["test", "essay"],
        "date": "2027-01-03",
        "references": ["张三 | 测试文献 | 2026 | https://example.com/ref | 说明"],
        "assets": {},
    }
    data.update(overrides)
    return data


def codes(issues, level=None):
    return [issue["code"] for issue in issues if level is None or issue.get("level") == level]


class DraftCrudTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = make_base(self.tmp)

    def test_create_draft_is_private(self):
        draft = creation_drafts.create_draft(self.base, payload(assets={"pic.png": PNG_B64}))
        did = draft["id"]
        self.assertTrue(did.startswith("d-"))
        state = self.base / ".studio-state" / "creation"
        self.assertTrue((state / "drafts" / f"{did}.json").is_file())
        self.assertTrue((state / "drafts" / did / "assets" / "pic.png").is_file())
        self.assertEqual((state / "drafts" / did / "assets" / "pic.png").read_bytes(), png_bytes())
        # Nothing public was written.
        self.assertEqual(list((self.base / "posts").glob("*")), [])
        self.assertEqual(list((self.base / "static" / "images").glob("*")), [])
        self.assertFalse((self.base / "dist").exists())
        # Private flags.
        self.assertTrue(draft["draft"])
        self.assertEqual(draft["visibility"], "private")
        self.assertEqual(draft["version"], 1)
        self.assertEqual(draft["assets"][0]["name"], "pic.png")
        self.assertEqual(draft["assets"][0]["sha256"], hashlib.sha256(png_bytes()).hexdigest())
        # Round-trip.
        self.assertEqual(creation_drafts.get_draft(self.base, did)["title"], "测试文章")

    def test_list_drafts_summaries(self):
        first = creation_drafts.create_draft(self.base, payload(assets={"pic.png": PNG_B64}))
        second = creation_drafts.create_draft(self.base, payload(title="第二篇", slug="second"))
        rows = creation_drafts.list_drafts(self.base)
        self.assertEqual({row["id"] for row in rows}, {first["id"], second["id"]})
        row = next(item for item in rows if item["id"] == first["id"])
        self.assertEqual(row["asset_count"], 1)
        self.assertEqual(row["status"], "draft")
        self.assertEqual(row["published_slug"], "")
        self.assertEqual(len(row["content_sha256"]), 64)
        self.assertNotIn("content", row)
        self.assertEqual(row["content_chars"], len(first["content"]))

    def test_asset_data_uri_prefix_and_unsafe_name(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(assets={"../../evil pic.PNG": "data:image/png;base64," + PNG_B64}),
        )
        asset = draft["assets"][0]
        self.assertEqual(asset["name"], "evil-pic.png")
        self.assertEqual(asset["original_name"], "../../evil pic.PNG")
        self.assertEqual(asset["mime"], "image/png")
        target = self.base / ".studio-state" / "creation" / "drafts" / draft["id"] / "assets" / "evil-pic.png"
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), png_bytes())
        # Nothing escaped the draft asset directory.
        self.assertFalse((self.base / "evil pic.PNG").exists())
        self.assertFalse((self.base.parent / "evil pic.PNG").exists())

    def test_rejects_bad_assets_and_payloads(self):
        with self.assertRaises(DraftError):
            creation_drafts.create_draft(self.base, payload(assets={"a.exe": base64.b64encode(b"MZ").decode()}))
        with self.assertRaises(DraftError):
            creation_drafts.create_draft(self.base, payload(assets={"a.png": "not-base64!!!"}))
        with self.assertRaises(DraftError):
            creation_drafts.create_draft(self.base, payload(date="2027/13/40"))
        with self.assertRaises(DraftError):
            creation_drafts.create_draft(self.base, "not a dict")  # type: ignore[arg-type]
        self.assertEqual(list((self.base / ".studio-state" / "creation" / "drafts").glob("*.json")), [])

    def test_save_draft_patch_with_id_only_keeps_assets(self):
        draft = creation_drafts.create_draft(self.base, payload(assets={"pic.png": PNG_B64}))
        saved = creation_drafts.save_draft(self.base, draft["id"], {"id": draft["id"], "title": "只改标题"})
        self.assertEqual(saved["title"], "只改标题")
        self.assertEqual(saved["version"], 2)
        self.assertEqual([a["name"] for a in saved["assets"]], ["pic.png"])
        self.assertTrue((self.base / ".studio-state" / "creation" / "drafts" / draft["id"] / "assets" / "pic.png").is_file())

    def test_save_draft_ignores_unknown_keys_but_keeps_known_fields(self):
        draft = creation_drafts.create_draft(self.base, payload())
        saved = creation_drafts.save_draft(self.base, draft["id"], {"summary": "新摘要", "custom_field": {"x": 1}})
        self.assertEqual(saved["summary"], "新摘要")
        self.assertEqual(saved["extra"]["custom_field"], {"x": 1})
        self.assertEqual(saved["content"], draft["content"])

    def test_draft_id_validation(self):
        for bad in ("../x", "a/b", "", "..", "x" * 200):
            with self.assertRaises(DraftError):
                creation_drafts.get_draft(self.base, bad)
        with self.assertRaises(DraftError) as ctx:
            creation_drafts.get_draft(self.base, "d-missing000000")
        self.assertEqual(ctx.exception.code, "draft-not-found")

    def test_delete_draft_requires_confirm_and_removes_private_files(self):
        draft = creation_drafts.create_draft(self.base, payload(assets={"pic.png": PNG_B64}))
        did = draft["id"]
        creation_drafts.save_draft(self.base, did, {"title": "第二版"})
        state = self.base / ".studio-state" / "creation"
        self.assertTrue((state / "versions" / "drafts" / did).is_dir())
        with self.assertRaises(DraftError) as ctx:
            creation_drafts.delete_draft(self.base, did)
        self.assertEqual(ctx.exception.code, "confirm-required")
        self.assertTrue((state / "drafts" / f"{did}.json").is_file())
        result = creation_drafts.delete_draft(self.base, did, confirm=True)
        self.assertTrue(result["deleted"])
        self.assertFalse((state / "drafts" / f"{did}.json").exists())
        self.assertFalse((state / "drafts" / did).exists())
        self.assertFalse((state / "versions" / "drafts" / did).exists())
        self.assertEqual(list((self.base / "posts").glob("*")), [])


class DraftPreviewTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = make_base(self.tmp)

    def test_preview_inlines_assets_as_data_uri_without_writing(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(content="第一段。\n\n![示意图](assets/pic.png)\n\n第二段。"),
            )
        # Asset added in a second save so the reference resolves to the stored name.
        saved = creation_drafts.save_draft(self.base, draft["id"], {"assets": {"pic.png": PNG_B64}})
        self.assertIn("assets/pic.png", saved["content"])
        before_posts = sorted((self.base / "posts").iterdir())
        result = creation_drafts.preview_draft(self.base, saved["id"], "zh")
        html = result["html"]
        self.assertIn("data:image/png;base64," + PNG_B64, html)
        self.assertNotIn("assets/pic.png", html)
        self.assertIn("第一段。", html)
        self.assertIn("测试文章", html)
        self.assertIsInstance(result["warnings"], list)
        # No writes to posts/static/dist.
        self.assertEqual(sorted((self.base / "posts").iterdir()), before_posts)
        self.assertEqual(list((self.base / "static" / "images").glob("*")), [])
        self.assertFalse((self.base / "dist").exists())

    def test_preview_english_uses_content_en(self):
        draft = creation_drafts.create_draft(self.base, payload())
        zh = creation_drafts.preview_draft(self.base, draft["id"], "zh")["html"]
        en = creation_drafts.preview_draft(self.base, draft["id"], "en")["html"]
        self.assertIn("第一段正文", zh)
        self.assertIn("First paragraph.", en)
        self.assertNotIn("First paragraph.", zh)

    def test_preview_warns_missing_asset_and_empty_content(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(content="![缺失](assets/ghost.png)", content_en=""),
        )
        result = creation_drafts.preview_draft(self.base, draft["id"])
        self.assertTrue(any("ghost.png" in warning for warning in result["warnings"]))
        self.assertTrue(any("英文" in warning for warning in result["warnings"]))
        self.assertIn("assets/ghost.png", result["html"])
        empty = creation_drafts.create_draft(self.base, payload(content="", content_en="", title="空草稿"))
        result = creation_drafts.preview_draft(self.base, empty["id"])
        self.assertTrue(any("正文为空" in warning for warning in result["warnings"]))
        self.assertIn("空草稿", result["html"])


class DraftCheckTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = make_base(self.tmp)

    def test_clean_bilingual_draft_passes(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(content="第一段正文。\n\n![图](assets/pic.png)\n\n第二段。", assets={"pic.png": PNG_B64}),
        )
        report = creation_drafts.check_draft(self.base, draft["id"])
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["summary"]["errors"], 0)
        self.assertEqual(report["target_type"], "draft")
        self.assertNotIn("missing-translation", codes(report["issues"]))
        self.assertNotIn("missing-asset", codes(report["issues"]))
        self.assertNotIn("unused-asset", codes(report["issues"]))
        self.assertEqual(report["summary"], {"errors": 0, "warnings": report["summary"]["warnings"], "infos": report["summary"]["infos"]})

    def test_bilingual_warnings(self):
        draft = creation_drafts.create_draft(
            self.base, payload(title_en="", summary_en="", content="", content_en="Only English body.")
        )
        report = creation_drafts.check_draft(self.base, draft["id"])
        self.assertTrue(report["ok"])
        found = codes(report["issues"], "warn")
        self.assertIn("missing-title-en", found)
        self.assertIn("missing-summary-en", found)
        self.assertIn("missing-zh-content", found)
        zh_only = creation_drafts.create_draft(self.base, payload(content_en="", title_en="", summary_en=""))
        report = creation_drafts.check_draft(self.base, zh_only["id"])
        self.assertNotIn("missing-translation", codes(report["issues"], "error"))
        self.assertIn("no-english-body", codes(report["issues"], "info"))
        self.assertTrue(report["ok"])

    def test_missing_asset_reference_is_error(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(content="![缺失](assets/ghost.png)\n\n![缺失二](assets/ghost2.png)", content_en=""),
        )
        report = creation_drafts.check_draft(self.base, draft["id"])
        self.assertFalse(report["ok"])
        missing = [issue for issue in report["issues"] if issue["code"] == "missing-asset"]
        self.assertEqual(len(missing), 2)
        self.assertTrue(all(issue["level"] == "error" for issue in missing))
        self.assertTrue(any("ghost.png" in issue["message"] for issue in missing))

    def test_missing_asset_file_on_disk_is_error(self):
        draft = creation_drafts.create_draft(self.base, payload(assets={"pic.png": PNG_B64}))
        (self.base / ".studio-state" / "creation" / "drafts" / draft["id"] / "assets" / "pic.png").unlink()
        report = creation_drafts.check_draft(self.base, draft["id"])
        self.assertFalse(report["ok"])
        self.assertIn("missing-asset", codes(report["issues"], "error"))

    def test_empty_content_and_bad_section_are_errors(self):
        empty = creation_drafts.create_draft(self.base, payload(content="", content_en="", title="空"))
        report = creation_drafts.check_draft(self.base, empty["id"])
        self.assertFalse(report["ok"])
        self.assertIn("empty-content", codes(report["issues"], "error"))
        bad = creation_drafts.create_draft(self.base, payload(section="不存在的栏目"))
        report = creation_drafts.check_draft(self.base, bad["id"])
        self.assertFalse(report["ok"])
        self.assertIn("bad-section", codes(report["issues"], "error"))
        # Chinese section labels normalise to the build key.
        label = creation_drafts.create_draft(self.base, payload(section="随笔", title="标签栏目"))
        self.assertEqual(label["section"], "essays")
        self.assertTrue(creation_drafts.check_draft(self.base, label["id"])["ok"])

    def test_credentials_privacy_and_local_paths(self):
        secret = "配置：api_key = sk-abcdefghijklmnopqrstuvwxyz123456"
        draft = creation_drafts.create_draft(self.base, payload(content=secret, content_en=""))
        report = creation_drafts.check_draft(self.base, draft["id"])
        self.assertFalse(report["ok"])
        self.assertIn("credential-api-secret-key", codes(report["issues"], "error"))

        meta = creation_drafts.create_draft(
            self.base,
            payload(title="联系 13800138000", summary="邮箱 someone@example.com", content_en=""),
        )
        report = creation_drafts.check_draft(self.base, meta["id"])
        self.assertIn("privacy-phone", codes(report["issues"], "error"))
        self.assertIn("privacy-email", codes(report["issues"], "warn"))
        self.assertFalse(report["ok"])

        local = creation_drafts.create_draft(
            self.base,
            payload(content="见 C:\\Users\\alice\\notes.txt 与 /Users/alice/secret.md", content_en=""),
        )
        report = creation_drafts.check_draft(self.base, local["id"])
        self.assertIn("local-path", codes(report["issues"], "warn"))
        # A local path alone is only a warning.
        self.assertTrue(report["ok"])

    def test_reference_url_must_be_http(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(references=[{"title": "坏链接", "url": "javascript:alert(1)"}]),
        )
        report = creation_drafts.check_draft(self.base, draft["id"])
        self.assertFalse(report["ok"])
        self.assertIn("bad-reference-url", codes(report["issues"], "error"))

    def test_unused_asset_is_info_and_not_published(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(content="![用了](assets/used.png)", content_en="", assets={"used.png": PNG_B64, "unused.png": PNG2_B64}),
        )
        report = creation_drafts.check_draft(self.base, draft["id"])
        self.assertTrue(report["ok"], report["issues"])
        self.assertIn("unused-asset", codes(report["issues"], "info"))
        creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        published = sorted(path.name for path in (self.base / "static" / "images").glob("*"))
        self.assertEqual(len(published), 1)
        self.assertIn(hashlib.sha256(png_bytes()).hexdigest()[:24], published[0])
        self.assertFalse(any(hashlib.sha256(png_bytes(PNG2_B64)).hexdigest()[:24] in name for name in published))


class DraftPublishTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = make_base(self.tmp)

    def test_publish_requires_confirm(self):
        draft = creation_drafts.create_draft(self.base, payload())
        with self.assertRaises(DraftError) as ctx:
            creation_drafts.publish_draft(self.base, draft["id"])
        self.assertEqual(ctx.exception.code, "confirm-required")
        with self.assertRaises(DraftError):
            creation_drafts.publish_draft(self.base, draft["id"], confirm="yes")
        self.assertEqual(list((self.base / "posts").glob("*")), [])
        self.assertEqual(list((self.base / "static" / "images").glob("*")), [])

    def test_publish_writes_post_front_matter_and_images(self):
        content = "第一段正文。\n\n![示意图](assets/pic.png)\n\n第二段正文。"
        draft = creation_drafts.create_draft(
            self.base,
            payload(content=content, assets={"pic.png": PNG_B64}),
        )
        result = creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        slug = "测试文章"
        self.assertEqual(result["post_slug"], slug)
        self.assertEqual(result["path"], f"posts/2027-01-03-{slug}.md")
        self.assertFalse(result["updated"])
        post_path = self.base / "posts" / f"2027-01-03-{slug}.md"
        self.assertTrue(post_path.is_file())
        text = post_path.read_text(encoding="utf-8")
        meta, body = build.parse_front_matter(text)
        self.assertEqual(meta["title"], "测试文章")
        self.assertEqual(meta["title_en"], "Test Article")
        self.assertEqual(meta["summary"], "一段用于测试的摘要。")
        self.assertEqual(meta["summary_en"], "A short summary for tests.")
        self.assertEqual(meta["date"], "2027-01-03")
        self.assertEqual(meta["section"], "essays")
        self.assertEqual(meta["tags"], ["测试", "随笔"])
        self.assertEqual(meta["tags_en"], ["test", "essay"])
        self.assertEqual(meta["draft"], "false")
        self.assertEqual(meta["references"], ["张三 | 测试文献 | 2026 | https://example.com/ref | 说明"])
        zh, en = build.split_translation(body)
        self.assertIn("第一段正文。", zh)
        self.assertIn("First paragraph.", en)
        sha24 = hashlib.sha256(png_bytes()).hexdigest()[:24]
        upload = f"upload-{sha24}.png"
        self.assertIn(f"images/{upload}", zh)
        self.assertNotIn("assets/pic.png", text)
        self.assertTrue((self.base / "static" / "images" / upload).is_file())
        self.assertEqual((self.base / "static" / "images" / upload).read_bytes(), png_bytes())
        # Files list + snapshot.
        paths = {item["path"] for item in result["files"]}
        self.assertIn(result["path"], paths)
        self.assertIn(f"static/images/{upload}", paths)
        snapshot = self.base / ".studio-state" / "creation" / "versions" / "posts" / slug / f"{result['version_id']}.json"
        self.assertTrue(snapshot.is_file())
        snap = json.loads(snapshot.read_text(encoding="utf-8"))
        self.assertEqual(snap["post_path"], result["path"])
        self.assertEqual(snap["sha256"], hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertEqual(snap["assets"][0]["name"], upload)
        self.assertEqual(base64.b64decode(snap["assets"][0]["data_base64"]), png_bytes())
        # Draft records publication; no git repository was created.
        stored = creation_drafts.get_draft(self.base, draft["id"])
        self.assertEqual(stored["published"]["slug"], slug)
        self.assertEqual(stored["published"]["path"], result["path"])
        self.assertFalse((self.base / ".git").exists())

    def test_publish_blocked_by_check_errors(self):
        draft = creation_drafts.create_draft(self.base, payload(content="", content_en=""))
        with self.assertRaises(DraftError) as ctx:
            creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        self.assertEqual(ctx.exception.code, "check-failed")
        self.assertTrue(hasattr(ctx.exception, "report"))
        self.assertFalse(ctx.exception.report["ok"])
        self.assertEqual(list((self.base / "posts").glob("*")), [])
        self.assertEqual(list((self.base / "static" / "images").glob("*")), [])
        missing = creation_drafts.create_draft(self.base, payload(content="![缺](assets/ghost.png)", content_en=""))
        with self.assertRaises(DraftError) as ctx:
            creation_drafts.publish_draft(self.base, missing["id"], confirm=True)
        self.assertEqual(ctx.exception.code, "check-failed")
        self.assertFalse((self.base / "posts" / "2027-01-03-测试文章.md").exists())

    def test_publish_rejects_duplicate_slug_of_existing_article(self):
        existing = self.base / "posts" / "2027-01-03-existing.md"
        original = '---\ntitle: "Existing"\ndate: 2027-01-03\nsection: essays\ndraft: false\n---\n\n原始内容。\n'
        existing.write_text(original, encoding="utf-8")
        draft = creation_drafts.create_draft(self.base, payload(title="Existing", title_en="", summary_en="", content_en="", assets={"pic.png": PNG_B64}))
        with self.assertRaises(DraftError) as ctx:
            creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        self.assertEqual(ctx.exception.code, "slug-exists")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(existing.read_text(encoding="utf-8"), original)
        self.assertEqual(list((self.base / "static" / "images").glob("*")), [])
        self.assertFalse((self.base / ".studio-state" / "creation" / "versions" / "posts" / "existing").exists())

    def test_publish_rejects_duplicate_slug_from_another_draft(self):
        first = creation_drafts.create_draft(
            self.base, payload(content="![图](assets/pic.png)", assets={"pic.png": PNG_B64})
        )
        published = creation_drafts.publish_draft(self.base, first["id"], confirm=True)
        post_path = self.base / published["path"]
        before = post_path.read_text(encoding="utf-8")
        second = creation_drafts.create_draft(self.base, payload(content="另一篇完全不同的正文。", assets={"pic.png": PNG2_B64}))
        with self.assertRaises(DraftError) as ctx:
            creation_drafts.publish_draft(self.base, second["id"], confirm=True)
        self.assertEqual(ctx.exception.code, "slug-exists")
        self.assertEqual(post_path.read_text(encoding="utf-8"), before)
        self.assertEqual(creation_drafts.get_draft(self.base, second["id"])["published"], None)
        # Only the first draft's image is public.
        self.assertEqual(len(list((self.base / "static" / "images").glob("*"))), 1)

    def test_publish_cover_asset_is_published_and_rewritten(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(cover="assets/cover.png", assets={"cover.png": PNG_B64}, content="正文无图。", content_en=""),
        )
        result = creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        text = (self.base / result["path"]).read_text(encoding="utf-8")
        meta, _ = build.parse_front_matter(text)
        sha24 = hashlib.sha256(png_bytes()).hexdigest()[:24]
        self.assertEqual(meta["cover"], f"images/upload-{sha24}.png")
        self.assertTrue((self.base / "static" / "images" / f"upload-{sha24}.png").is_file())
        self.assertIn(f"static/images/upload-{sha24}.png", {item["path"] for item in result["files"]})

    def test_publish_does_not_copy_unreferenced_assets(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(content="![用了](assets/used.png)", content_en="", assets={"used.png": PNG_B64, "unused.png": PNG2_B64}),
        )
        result = creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        images = sorted(path.name for path in (self.base / "static" / "images").glob("*"))
        self.assertEqual(len(images), 1)
        self.assertIn("upload-", images[0])
        self.assertEqual(len([item for item in result["files"] if item["kind"] == "image"]), 1)
        text = (self.base / result["path"]).read_text(encoding="utf-8")
        self.assertNotIn("unused", text)
        # The private asset is still only in state.
        self.assertTrue((self.base / ".studio-state" / "creation" / "drafts" / draft["id"] / "assets" / "unused.png").is_file())

    def test_front_matter_round_trips_through_build_read_post(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(
                title="中文标题，带标点",
                title_en="A Title: with colon",
                summary='摘要里有 "引号" 与 \\ 反斜杠',
                tags=["甲", "乙"],
                references=[
                    "作者甲 | 文献一 | 2025 | https://example.com/a | 备注",
                    {"author": "作者乙", "title": "文献二", "year": "2024", "url": "https://example.com/b"},
                ],
                content="## 小标题\n\n正文段落。\n\n> 引用一句。",
                content_en="## Subheading\n\nBody paragraph.",
                assets={"pic.png": PNG_B64},
            ),
        )
        result = creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        post = build.read_post(self.base / result["path"])
        self.assertEqual(post.title, "中文标题，带标点")
        self.assertEqual(post.title_en, "A Title: with colon")
        self.assertEqual(post.summary, '摘要里有 "引号" 与 \\ 反斜杠')
        self.assertEqual(post.tags, ["甲", "乙"])
        self.assertEqual(post.section, "essays")
        self.assertEqual(post.date_iso, "2027-01-03")
        self.assertFalse(post.draft)
        self.assertIn("正文段落。", post.content)
        self.assertIn("Body paragraph.", post.content_en)
        # references stay in the raw front matter for the lead's integration.
        meta, _ = build.parse_front_matter((self.base / result["path"]).read_text(encoding="utf-8"))
        self.assertEqual(len(meta["references"]), 2)
        self.assertTrue(meta["references"][1].startswith("作者乙 | 文献二 | 2024 | https://example.com/b"))


class DraftVersionTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = make_base(self.tmp)

    def test_save_snapshot_and_rollback_restores_record_and_assets(self):
        draft = creation_drafts.create_draft(self.base, payload(assets={"a.png": PNG_B64}))
        did = draft["id"]
        saved = creation_drafts.save_draft(
            self.base,
            did,
            {"title": "改后标题", "content": "新的正文。", "assets": {"b.png": PNG2_B64}},
        )
        self.assertEqual(saved["version"], 2)
        versions = creation_drafts.list_draft_versions(self.base, did)
        self.assertEqual(len(versions), 1)
        old_version = versions[0]["id"]
        self.assertEqual(versions[0]["reason"], "save")
        self.assertEqual(versions[0]["version"], 1)

        with self.assertRaises(DraftError) as ctx:
            creation_drafts.rollback_draft(self.base, did, old_version)
        self.assertEqual(ctx.exception.code, "confirm-required")
        self.assertEqual(creation_drafts.get_draft(self.base, did)["title"], "改后标题")

        restored = creation_drafts.rollback_draft(self.base, did, old_version, confirm=True)
        self.assertEqual(restored["title"], "测试文章")
        self.assertEqual(restored["content"], draft["content"])
        self.assertEqual([asset["name"] for asset in restored["assets"]], ["a.png"])
        self.assertEqual(restored["version"], 3)
        self.assertEqual(restored["restored_from"], old_version)
        assets_dir = self.base / ".studio-state" / "creation" / "drafts" / did / "assets"
        self.assertEqual(sorted(path.name for path in assets_dir.iterdir()), ["a.png"])
        self.assertEqual((assets_dir / "a.png").read_bytes(), png_bytes())
        # History is append-only: the before-rollback state was snapshotted too.
        versions = creation_drafts.list_draft_versions(self.base, did)
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[0]["reason"], "before-rollback")
        self.assertEqual(versions[0]["version"], 2)
        # And rolling back to that snapshot restores the newer state incl. assets.
        restored_new = creation_drafts.rollback_draft(self.base, did, versions[0]["id"], confirm=True)
        self.assertEqual(restored_new["title"], "改后标题")
        self.assertEqual(sorted(asset["name"] for asset in restored_new["assets"]), ["a.png", "b.png"])
        self.assertEqual(sorted(path.name for path in assets_dir.iterdir()), ["a.png", "b.png"])

    def test_rollback_rejects_bad_version_ids(self):
        draft = creation_drafts.create_draft(self.base, payload())
        for bad in ("../evil", "nope", ""):
            with self.assertRaises(DraftError):
                creation_drafts.rollback_draft(self.base, draft["id"], bad, confirm=True)
        with self.assertRaises(DraftError) as ctx:
            creation_drafts.rollback_draft(self.base, draft["id"], "20270101-000000-abcdef", confirm=True)
        self.assertEqual(ctx.exception.code, "version-not-found")

    def test_remove_assets_via_save(self):
        draft = creation_drafts.create_draft(self.base, payload(assets={"a.png": PNG_B64, "b.png": PNG2_B64}))
        saved = creation_drafts.save_draft(self.base, draft["id"], {"remove_assets": ["a.png"]})
        self.assertEqual([asset["name"] for asset in saved["assets"]], ["b.png"])
        assets_dir = self.base / ".studio-state" / "creation" / "drafts" / draft["id"] / "assets"
        self.assertFalse((assets_dir / "a.png").exists())
        self.assertTrue((assets_dir / "b.png").is_file())


class PostVersionTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = make_base(self.tmp)

    def _publish_revision(self):
        draft = creation_drafts.create_draft(
            self.base,
            payload(content="第一版正文。\n\n![图](assets/pic.png)", assets={"pic.png": PNG_B64}),
        )
        first = creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        creation_drafts.save_draft(self.base, draft["id"], {"content": "第二版正文。\n\n![图](assets/pic.png)"})
        second = creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        return draft["id"], first, second

    def test_revision_appends_versions_and_rollback_restores_old_markdown(self):
        did, first, second = self._publish_revision()
        self.assertFalse(first["updated"])
        self.assertTrue(second["updated"])
        self.assertEqual(first["path"], second["path"])
        self.assertNotEqual(first["version_id"], second["version_id"])
        post_path = self.base / second["path"]
        self.assertIn("第二版正文。", post_path.read_text(encoding="utf-8"))
        versions = creation_drafts.list_post_versions(self.base, second["post_slug"])
        self.assertEqual([item["id"] for item in versions], [second["version_id"], first["version_id"]])
        self.assertEqual(versions[0]["reason"], "revise")

        with self.assertRaises(DraftError) as ctx:
            creation_drafts.rollback_post(self.base, second["post_slug"], first["version_id"])
        self.assertEqual(ctx.exception.code, "confirm-required")
        self.assertIn("第二版正文。", post_path.read_text(encoding="utf-8"))

        rollback = creation_drafts.rollback_post(self.base, second["post_slug"], first["version_id"], confirm=True)
        self.assertEqual(rollback["restored_from"], first["version_id"])
        self.assertEqual(rollback["path"], second["path"])
        self.assertIn("第一版正文。", post_path.read_text(encoding="utf-8"))
        self.assertNotIn("第二版正文。", post_path.read_text(encoding="utf-8"))
        self.assertTrue(rollback["version_id"])
        # Current files are never deleted: the image added at v1 is still there.
        sha24 = hashlib.sha256(png_bytes()).hexdigest()[:24]
        self.assertTrue((self.base / "static" / "images" / f"upload-{sha24}.png").is_file())
        versions = creation_drafts.list_post_versions(self.base, second["post_slug"])
        self.assertEqual(len(versions), 3)
        self.assertEqual(versions[0]["reason"], "before-rollback")
        self.assertEqual(versions[0]["id"], rollback["version_id"])
        snapshot_file = (
            self.base / ".studio-state" / "creation" / "versions" / "posts" / second["post_slug"] / f"{rollback['version_id']}.json"
        )
        self.assertIn("第二版正文。", snapshot_file.read_text(encoding="utf-8"))
        # Rolling back to the automatic snapshot restores v2.
        creation_drafts.rollback_post(self.base, second["post_slug"], rollback["version_id"], confirm=True)
        self.assertIn("第二版正文。", post_path.read_text(encoding="utf-8"))
        # Still exactly one post for this slug.
        self.assertEqual([path.name for path in (self.base / "posts").glob("*.md")], [second["path"].split("/")[-1]])

    def test_rollback_restores_missing_image_from_snapshot(self):
        _did, first, second = self._publish_revision()
        sha24 = hashlib.sha256(png_bytes()).hexdigest()[:24]
        image = self.base / "static" / "images" / f"upload-{sha24}.png"
        image.unlink()
        self.assertFalse(image.exists())
        creation_drafts.rollback_post(self.base, second["post_slug"], first["version_id"], confirm=True)
        self.assertTrue(image.is_file())
        self.assertEqual(image.read_bytes(), png_bytes())
        self.assertIn("第一版正文。", (self.base / second["path"]).read_text(encoding="utf-8"))

    def test_list_post_versions_empty_and_invalid_slug(self):
        self.assertEqual(creation_drafts.list_post_versions(self.base, "no-such-post"), [])
        for bad in ("../evil", "a/b", "", ".."):
            with self.assertRaises(DraftError):
                creation_drafts.list_post_versions(self.base, bad)
            with self.assertRaises(DraftError):
                creation_drafts.rollback_post(self.base, bad, "20270101-000000-abcdef", confirm=True)

    def test_rollback_rejects_corrupt_snapshot(self):
        _did, first, second = self._publish_revision()
        snapshot = (
            self.base / ".studio-state" / "creation" / "versions" / "posts" / second["post_slug"] / f"{first['version_id']}.json"
        )
        data = json.loads(snapshot.read_text(encoding="utf-8"))
        data["markdown"] = data["markdown"] + "\n篡改"
        snapshot.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(DraftError) as ctx:
            creation_drafts.rollback_post(self.base, second["post_slug"], first["version_id"], confirm=True)
        self.assertEqual(ctx.exception.code, "corrupt-version")
        self.assertIn("第二版正文。", (self.base / second["path"]).read_text(encoding="utf-8"))


class DraftSafetyTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = make_base(self.tmp)

    def test_no_posts_or_static_written_by_private_operations(self):
        draft = creation_drafts.create_draft(self.base, payload(assets={"pic.png": PNG_B64}))
        creation_drafts.save_draft(self.base, draft["id"], {"title": "改"})
        creation_drafts.preview_draft(self.base, draft["id"])
        creation_drafts.check_draft(self.base, draft["id"])
        creation_drafts.list_drafts(self.base)
        creation_drafts.list_draft_versions(self.base, draft["id"])
        creation_drafts.rollback_draft(self.base, draft["id"], creation_drafts.list_draft_versions(self.base, draft["id"])[0]["id"], confirm=True)
        self.assertEqual(list((self.base / "posts").glob("*")), [])
        self.assertEqual(list((self.base / "static" / "images").glob("*")), [])
        self.assertFalse((self.base / "dist").exists())
        self.assertFalse((self.base / "works.json").exists())

    def test_source_module_never_runs_git_or_network(self):
        source = (REPO_ROOT / "creation_drafts.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "import requests", "urllib.request", "import socket", "import publisher", "import desk"):
            self.assertNotIn(forbidden, source)

    def test_draft_content_hash_changes_only_with_content(self):
        draft = creation_drafts.create_draft(self.base, payload())
        base_hash = creation_drafts.draft_content_hash(draft)
        saved = creation_drafts.save_draft(self.base, draft["id"], {"title": "改标题"})
        self.assertNotEqual(creation_drafts.draft_content_hash(saved), base_hash)
        # Saving without content changes keeps the hash stable.
        same = creation_drafts.save_draft(self.base, draft["id"], {"content": saved["content"]})
        self.assertEqual(creation_drafts.draft_content_hash(same), creation_drafts.draft_content_hash(saved))
        # Publishing records the hash but does not change it.
        creation_drafts.publish_draft(self.base, draft["id"], confirm=True)
        stored = creation_drafts.get_draft(self.base, draft["id"])
        self.assertEqual(creation_drafts.draft_content_hash(stored), creation_drafts.draft_content_hash(saved))


if __name__ == "__main__":
    unittest.main()
