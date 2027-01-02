"""V4.3 创作收件箱测试。

覆盖：灵感/图片/草稿/参考文献的增删改查、图片自动入媒体库（SHA-256 去重）、
promote 图片返回素材、promote 文案条目调用（lazy import 的）creation_drafts、
creation_drafts 暂缺时的清晰降级错误、损坏状态保护、导入模块不依赖草稿模块。

全部使用临时目录；草稿模块用测试内替身，不触碰真实 ``.studio-state``。
"""

from __future__ import annotations

import importlib
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import creation_common
import creation_inbox as ci
import media_library as ml
from tests.support import TempDirMixin

PNG_HEADER = b"\x89PNG\r\n\x1a\n"
PNG_BYTES = PNG_HEADER + b"inbox-image-body"


def _state(base: Path) -> Path:
    return base / ".studio-state" / "creation"


class FakeDrafts:
    """最小化的 creation_drafts 替身：写私有 state/drafts/<id>.json 并记录 payload。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail_titles: set[str] = set()
        self.drafts: dict[str, dict] = {}
        self.seq = 0
        self.module = types.ModuleType("creation_drafts")
        self.module.create_draft = self.create_draft
        self.module.list_drafts = self.list_drafts
        self.module.get_draft = self.get_draft

    def create_draft(self, base, payload):
        self.calls.append({"base": Path(base), "payload": dict(payload)})
        title = str(payload.get("title") or "")
        if title in self.fail_titles:
            raise creation_common.CreationError(f"模拟草稿失败：{title}", code="draft-failed")
        self.seq += 1
        did = f"draft-{self.seq:04d}"
        draft = {"id": did, **{key: value for key, value in payload.items() if key != "assets"}, "assets": []}
        path = creation_common.state_root(Path(base)) / "drafts" / f"{did}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        self.drafts[did] = draft
        return draft

    def list_drafts(self, base):
        return [dict(item) for item in self.drafts.values()]

    def get_draft(self, base, draft_id):
        return self.drafts.get(draft_id)


class InboxTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = self.tmp / "repo"
        self.base.mkdir()
        self.fake = FakeDrafts()
        patcher = patch.dict(sys.modules, {"creation_drafts": self.fake.module})
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- add / list ------------------------------------------------------

    def test_add_and_list_inspiration_reference_draft(self):
        first = ci.add_entry(
            self.base,
            kind="inspiration",
            title="灵感一",
            text="想法第一行\n想法第二行",
            tags="写作, 灵感",
        )
        second = ci.add_entry(
            self.base,
            kind="reference",
            title="某篇参考",
            text="作者 | 标题 | 2020",
            source_url="https://example.com/paper",
        )
        third = ci.add_entry(self.base, kind="draft", text="一段草稿正文")
        self.assertRegex(first["id"], r"^inb-[0-9a-f]{12}$")
        self.assertEqual(first["kind"], "inspiration")
        self.assertEqual(first["title"], "灵感一")
        self.assertEqual(first["text"], "想法第一行\n想法第二行")
        self.assertEqual(first["tags"], ["写作", "灵感"])
        self.assertEqual(first["asset_id"], "")
        self.assertIsNone(first["promoted"])
        self.assertNotIn("asset", first, "非图片条目不附带素材快照")
        self.assertTrue(first["created_at"])
        self.assertEqual(second["source_url"], "https://example.com/paper")
        self.assertEqual(third["title"], "")
        self.assertEqual(third["text"], "一段草稿正文")

        entries = ci.list_entries(self.base)
        self.assertEqual([entry["id"] for entry in entries], [third["id"], second["id"], first["id"]], "列表应最新在前")
        inbox_file = _state(self.base) / "inbox.json"
        self.assertTrue(inbox_file.is_file(), "收件箱状态应存于 state/inbox.json")
        raw = json.loads(inbox_file.read_text(encoding="utf-8"))
        self.assertEqual(raw["version"], 1)
        self.assertEqual(len(raw["entries"]), 3)
        self.assertEqual(raw["entries"][0]["title"], "灵感一")

    def test_add_entry_validation(self):
        with self.assertRaises(ci.InboxError) as ctx:
            ci.add_entry(self.base, kind="memo", title="x")
        self.assertEqual(ctx.exception.code, "bad-kind")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.add_entry(self.base, kind="inspiration", title="", text="")
        self.assertEqual(ctx.exception.code, "empty-entry")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.add_entry(self.base, title="参考", source_url="javascript:alert(1)")
        self.assertEqual(ctx.exception.code, "bad-url")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.add_entry(self.base, kind="inspiration", title="x", data=PNG_BYTES)
        self.assertEqual(ctx.exception.code, "bad-kind")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.add_entry(self.base, kind="inspiration", title="x", asset_id="med-000000000000")
        self.assertEqual(ctx.exception.code, "bad-kind")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.add_entry(self.base, kind="image", title="缺图")
        self.assertEqual(ctx.exception.code, "missing-asset")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.add_entry(self.base, kind="image", asset_id="med-000000000000")
        self.assertEqual(ctx.exception.code, "missing-asset")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.add_entry(self.base, kind="image", data="not-bytes")  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.code, "bad-data")
        self.assertEqual(ci.list_entries(self.base), [])
        self.assertFalse((_state(self.base) / "inbox.json").exists())

    # -- image entries ---------------------------------------------------

    def test_add_image_with_data_auto_adds_to_media_library(self):
        entry = ci.add_entry(self.base, kind="image", data=PNG_BYTES, filename="图.png", title="图片标题", tags=["素材"])
        asset_id = entry["asset_id"]
        self.assertRegex(asset_id, r"^med-[0-9a-f]{12}$")
        self.assertEqual(entry["filename"], "图.png")
        self.assertEqual(entry["kind"], "image")
        self.assertEqual(entry["asset"]["id"], asset_id, "返回值附带新建/复用的素材，便于 UI 提示")
        raw_inbox = json.loads((_state(self.base) / "inbox.json").read_text(encoding="utf-8"))
        self.assertNotIn("asset", raw_inbox["entries"][0], "素材快照不应持久化进 inbox.json")
        asset = ml.get_asset(self.base, asset_id)
        self.assertEqual(asset["kind"], "image")
        self.assertEqual(asset["original_name"], "图.png")
        self.assertEqual(asset["title"], "图片标题")
        self.assertEqual(asset["tags"], ["素材"])
        self.assertEqual(asset["source"], "inbox")
        self.assertEqual(asset["visibility"], "private")
        self.assertIsNone(asset["public"])
        source = _state(self.base) / "media" / "sources" / asset_id / "图.png"
        self.assertTrue(source.is_file())
        self.assertEqual(source.read_bytes(), PNG_BYTES)
        self.assertFalse((self.base / "static").exists(), "收件箱图片不得自动公开")

        # 相同内容再次添加：新条目复用同一素材（媒体库 SHA-256 去重）
        again = ci.add_entry(self.base, kind="image", data=PNG_BYTES, filename="副本.png")
        self.assertEqual(again["asset_id"], asset_id)
        self.assertNotEqual(again["id"], entry["id"])
        self.assertEqual(len(ml.list_assets(self.base)), 1)
        self.assertEqual(again["title"], "图片标题")
        self.assertEqual(again["filename"], "副本.png")

        # 关联已有素材（不带 data）也可以
        linked = ci.add_entry(self.base, kind="image", asset_id=asset_id, title="引用同一素材")
        self.assertEqual(linked["asset_id"], asset_id)
        self.assertEqual(linked["filename"], "图.png")
        self.assertEqual(len(ci.list_entries(self.base)), 3)

    # -- update ----------------------------------------------------------

    def test_update_entry_fields_and_validation(self):
        entry = ci.add_entry(self.base, kind="inspiration", title="旧标题", text="旧正文", tags="a")
        created_at = entry["created_at"]
        updated = ci.update_entry(
            self.base,
            entry["id"],
            {"title": "新标题", "text": "新正文\n第二行", "tags": "写作, 想法", "source_url": "http://example.com/x"},
        )
        self.assertEqual(updated["title"], "新标题")
        self.assertEqual(updated["text"], "新正文\n第二行")
        self.assertEqual(updated["tags"], ["写作", "想法"])
        self.assertEqual(updated["source_url"], "http://example.com/x")
        self.assertEqual(updated["created_at"], created_at)
        self.assertTrue(updated["updated_at"])
        self.assertEqual(ci.list_entries(self.base)[0]["title"], "新标题")
        # 保留正文时允许清空标题
        cleared = ci.update_entry(self.base, entry["id"], {"title": ""})
        self.assertEqual(cleared["title"], "")
        self.assertEqual(cleared["text"], "新正文\n第二行")
        # 全部清空被拒绝，且不落盘
        with self.assertRaises(ci.InboxError) as ctx:
            ci.update_entry(self.base, entry["id"], {"text": "", "source_url": ""})
        self.assertEqual(ctx.exception.code, "empty-entry")
        self.assertEqual(ci.list_entries(self.base)[0]["text"], "新正文\n第二行")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.update_entry(self.base, entry["id"], {"source_url": "ftp://example.com/x"})
        self.assertEqual(ctx.exception.code, "bad-url")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.update_entry(self.base, "inb-000000000000", {"title": "x"})
        self.assertEqual(ctx.exception.code, "not-found")
        with self.assertRaises(ci.InboxError):
            ci.update_entry(self.base, entry["id"], "not-a-dict")  # type: ignore[arg-type]
        # 非图片条目改为图片类型必须带 asset_id
        with self.assertRaises(ci.InboxError) as ctx:
            ci.update_entry(self.base, entry["id"], {"kind": "image"})
        self.assertEqual(ctx.exception.code, "missing-asset")

    def test_update_entry_kind_switch_image_and_back(self):
        asset = ml.add_asset(self.base, filename="pic.png", data=PNG_HEADER + b"kind-switch")["asset"]
        entry = ci.add_entry(self.base, kind="inspiration", title="转图片", text="说明")
        converted = ci.update_entry(self.base, entry["id"], {"kind": "image", "asset_id": asset["id"]})
        self.assertEqual(converted["kind"], "image")
        self.assertEqual(converted["asset_id"], asset["id"])
        self.assertEqual(converted["title"], "转图片")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.update_entry(self.base, entry["id"], {"asset_id": "med-000000000000"})
        self.assertEqual(ctx.exception.code, "missing-asset")
        back = ci.update_entry(self.base, entry["id"], {"kind": "reference", "source_url": "https://example.com/ref"})
        self.assertEqual(back["kind"], "reference")
        self.assertEqual(back["asset_id"], "")
        self.assertEqual(back["filename"], "")

    # -- delete ----------------------------------------------------------

    def test_delete_entry_requires_confirm_and_keeps_asset(self):
        entry = ci.add_entry(self.base, kind="image", data=PNG_BYTES, filename="keep.png")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.delete_entry(self.base, entry["id"])
        self.assertEqual(ctx.exception.code, "confirm-required")
        self.assertEqual(len(ci.list_entries(self.base)), 1)
        result = ci.delete_entry(self.base, entry["id"], confirm=True)
        self.assertTrue(result["deleted"])
        self.assertEqual(result["entry_id"], entry["id"])
        self.assertEqual(result["entry"]["id"], entry["id"])
        self.assertEqual(ci.list_entries(self.base), [])
        raw = json.loads((_state(self.base) / "inbox.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["entries"], [])
        # 关联素材保留在媒体库
        asset = ml.get_asset(self.base, entry["asset_id"])
        self.assertTrue((_state(self.base) / "media" / "sources" / asset["id"] / "keep.png").is_file())
        with self.assertRaises(ci.InboxError) as ctx:
            ci.delete_entry(self.base, entry["id"], confirm=True)
        self.assertEqual(ctx.exception.code, "not-found")

    # -- promote ---------------------------------------------------------

    def test_promote_image_returns_asset_and_marks_entry(self):
        entry = ci.add_entry(self.base, kind="image", data=PNG_BYTES, filename="promote.png", title="待用图")
        result = ci.promote_entry(self.base, entry["id"])
        self.assertIn("asset", result)
        self.assertNotIn("draft", result)
        self.assertEqual(result["asset"]["id"], entry["asset_id"])
        self.assertEqual(result["asset"]["title"], "待用图")
        self.assertEqual(result["entry"]["promoted"]["type"], "asset")
        self.assertEqual(result["entry"]["promoted"]["id"], entry["asset_id"])
        self.assertTrue(result["entry"]["promoted"]["at"])
        self.assertEqual(self.fake.calls, [], "图片 promote 不应调用草稿模块")
        self.assertEqual(ci.list_entries(self.base)[0]["promoted"]["type"], "asset")
        self.assertIsNone(ml.get_asset(self.base, entry["asset_id"])["public"], "promote 图片不公开素材")
        self.assertFalse((self.base / "static").exists())

    def test_promote_inspiration_calls_creation_drafts(self):
        entry = ci.add_entry(self.base, kind="inspiration", title="灵感标题", text="第一段\n第二段", tags="写作, 想法")
        result = ci.promote_entry(self.base, entry["id"])
        self.assertIn("draft", result)
        self.assertNotIn("asset", result)
        draft = result["draft"]
        self.assertEqual(draft["id"], "draft-0001")
        self.assertEqual(result["entry"]["promoted"], {"type": "draft", "id": "draft-0001", "at": result["entry"]["promoted"]["at"]})
        self.assertEqual(len(self.fake.calls), 1)
        payload = self.fake.calls[0]["payload"]
        self.assertEqual(payload["title"], "灵感标题")
        self.assertEqual(payload["content"], "第一段\n第二段")
        self.assertEqual(payload["tags"], ["写作", "想法"])
        self.assertEqual(payload["kind"], "article")
        self.assertEqual(payload["source"], f"inbox:{entry['id']}")
        self.assertEqual(payload["collection"], "收件箱")
        self.assertEqual(payload["date"], creation_common.today_iso())
        self.assertEqual(Path(self.fake.calls[0]["base"]).resolve(), self.base.resolve())
        draft_file = _state(self.base) / "drafts" / "draft-0001.json"
        self.assertTrue(draft_file.is_file(), "草稿应写入私有 state/drafts/")
        self.assertEqual(json.loads(draft_file.read_text(encoding="utf-8"))["title"], "灵感标题")
        self.assertFalse((self.base / "posts").exists(), "promote 不得写 posts/")
        self.assertEqual(ci.list_entries(self.base)[0]["promoted"]["id"], "draft-0001")
        # 再次 promote 会创建新的草稿并更新标记
        second = ci.promote_entry(self.base, entry["id"])
        self.assertEqual(second["draft"]["id"], "draft-0002")
        self.assertEqual(len(self.fake.calls), 2)

    def test_promote_payloads_for_draft_reference_and_title_fallbacks(self):
        draft_entry = ci.add_entry(self.base, kind="draft", text="草稿正文第一行\n第二行")
        reference = ci.add_entry(
            self.base,
            kind="reference",
            title="某论文",
            text="作者 | 某论文 | 2020",
            source_url="https://example.com/paper",
        )
        bare_reference = ci.add_entry(self.base, kind="reference", source_url="https://example.com/bare")
        inspiration = ci.add_entry(self.base, kind="inspiration", text="# 灵感标题\n正文内容")

        d1 = ci.promote_entry(self.base, draft_entry["id"])["draft"]
        self.assertEqual(d1["title"], "草稿正文第一行")
        self.assertEqual(d1["content"], "草稿正文第一行\n第二行")
        d2 = ci.promote_entry(self.base, reference["id"])["draft"]
        self.assertEqual(d2["title"], "某论文")
        self.assertEqual(d2["content"], "作者 | 某论文 | 2020\n\n来源：<https://example.com/paper>")
        d3 = ci.promote_entry(self.base, bare_reference["id"])["draft"]
        self.assertEqual(d3["title"], "参考文献")
        self.assertEqual(d3["content"], "来源：<https://example.com/bare>")
        d4 = ci.promote_entry(self.base, inspiration["id"])["draft"]
        self.assertEqual(d4["title"], "灵感标题")
        self.assertEqual(d4["content"], "# 灵感标题\n正文内容")
        self.assertEqual(len(self.fake.calls), 4)

    def test_promote_missing_creation_drafts_module_gives_clear_error(self):
        entry = ci.add_entry(self.base, kind="inspiration", title="等待草稿模块", text="内容")
        with patch.dict(sys.modules, {"creation_drafts": None}):
            with self.assertRaises(ci.InboxError) as ctx:
                ci.promote_entry(self.base, entry["id"])
        self.assertEqual(ctx.exception.code, "drafts-unavailable")
        self.assertIn("creation_drafts", ctx.exception.message)
        self.assertIn("草稿", ctx.exception.message)
        self.assertIsNone(ci.list_entries(self.base)[0]["promoted"], "失败时不应标记已转换")

    def test_promote_module_without_create_draft_gives_clear_error(self):
        entry = ci.add_entry(self.base, kind="inspiration", title="缺少接口", text="内容")
        broken = types.ModuleType("creation_drafts")
        with patch.dict(sys.modules, {"creation_drafts": broken}):
            with self.assertRaises(ci.InboxError) as ctx:
                ci.promote_entry(self.base, entry["id"])
        self.assertEqual(ctx.exception.code, "drafts-unavailable")
        self.assertIn("create_draft", ctx.exception.message)
        self.assertIsNone(ci.list_entries(self.base)[0]["promoted"])

    def test_promote_creation_draft_error_propagates_and_entry_not_marked(self):
        entry = ci.add_entry(self.base, kind="inspiration", title="失败标题", text="内容")
        self.fake.fail_titles.add("失败标题")
        with self.assertRaises(creation_common.CreationError) as ctx:
            ci.promote_entry(self.base, entry["id"])
        self.assertIn("模拟草稿失败", str(ctx.exception))
        self.assertIsNone(ci.list_entries(self.base)[0]["promoted"])

    # -- robustness ------------------------------------------------------

    def test_corrupt_inbox_state_raises_and_is_not_overwritten(self):
        inbox_file = _state(self.base) / "inbox.json"
        inbox_file.parent.mkdir(parents=True, exist_ok=True)
        inbox_file.write_text("{broken json", encoding="utf-8")
        with self.assertRaises(ci.InboxError) as ctx:
            ci.list_entries(self.base)
        self.assertEqual(ctx.exception.code, "corrupt-state")
        self.assertIn("损坏", ctx.exception.message)
        with self.assertRaises(ci.InboxError):
            ci.add_entry(self.base, title="不应覆盖损坏文件")
        self.assertEqual(inbox_file.read_text(encoding="utf-8"), "{broken json", "损坏状态不得被静默覆盖")
        # 修复后恢复正常
        inbox_file.write_text('{"version": 1, "entries": []}', encoding="utf-8")
        self.assertEqual(ci.list_entries(self.base), [])

    def test_module_import_does_not_require_creation_drafts(self):
        with patch.dict(sys.modules, {"creation_drafts": None}):
            reloaded = importlib.reload(ci)
            self.assertEqual(reloaded.list_entries(self.base), [])
            entry = reloaded.add_entry(self.base, title="无需草稿模块也能用", text="内容")
            self.assertEqual(reloaded.list_entries(self.base)[0]["id"], entry["id"])
            with self.assertRaises(reloaded.InboxError) as ctx:
                reloaded.promote_entry(self.base, entry["id"])
            self.assertEqual(ctx.exception.code, "drafts-unavailable")
        # 恢复模块（reload 后仍与 self.fake 兼容）
        importlib.reload(ci)


if __name__ == "__main__":
    unittest.main()
