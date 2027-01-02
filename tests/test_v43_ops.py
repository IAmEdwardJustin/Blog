"""V4.3 平台运维：作品检查、发布/下架/回滚、导出。

works_registry / interactive 用内存假模块（通过 patch ``platform_ops._module``）
验证编排逻辑与失败回滚；草稿与导出使用真实的 ``creation_drafts`` 与临时目录。
不触碰真实 ``.studio-state`` / ``posts`` / ``static``，不联网、不 git。
"""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import shutil
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import creation_drafts
import platform_ops
from creation_common import CreationError
from tests.support import TempDirMixin

PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
NOW = "2027-01-02T15:00:00+08:00"


def make_base(tmp: Path) -> Path:
    base = tmp / "site"
    (base / "posts").mkdir(parents=True)
    (base / "static" / "images").mkdir(parents=True)
    return base


def work_record(wid="w1", **overrides) -> dict:
    record = {
        "id": wid,
        "title": "城市光影",
        "title_en": "City Light",
        "summary": "一组关于城市的摄影作品。",
        "summary_en": "A set of photographs about the city.",
        "kind": "photography",
        "category": "photography",
        "date": "2027-01-02",
        "tags": ["摄影"],
        "tags_en": ["photography"],
        "status": "draft",
        "visibility": "private",
        "version": 1,
        "created_at": "2027-01-02T10:00:00+08:00",
        "updated_at": "2027-01-02T10:00:00+08:00",
    }
    record.update(overrides)
    return record


def interactive_record(wid="glade-demo", **overrides) -> dict:
    record = {
        "id": wid,
        "title": "林间空地",
        "title_en": "The Glade",
        "summary": "一部交互式音乐作品。",
        "summary_en": "An interactive music work.",
        "kind": "interactive",
        "category": "interactive",
        "date": "2027-01-02",
        "tags": ["音乐", "交互"],
        "status": "draft",
        "visibility": "private",
        "version": 1,
        "interactive": {"entry": "index.html", "version": 0, "sandbox": "allow-scripts"},
        "created_at": "2027-01-02T10:00:00+08:00",
        "updated_at": "2027-01-02T10:00:00+08:00",
    }
    record.update(overrides)
    return record


def codes(issues, level=None):
    return [issue["code"] for issue in issues if level is None or issue.get("level") == level]


class FakeRegistry:
    """In-memory stand-in for works_registry with the real return shapes."""

    def __init__(self):
        self.records: dict[str, dict] = {}
        self.public: list[str] = []
        self.versions: dict[str, dict[str, dict]] = {}
        self.calls: list[tuple] = []
        self.fail_publish = False
        self.fail_unpublish = False
        self.fail_rollback = False
        self.fail_save = False

    def get_work(self, base, work_id):
        record = self.records.get(work_id)
        if record is None:
            return None
        return {"work": copy.deepcopy(record), "is_private": True, "public": work_id in self.public}

    def save_work(self, base, payload):
        self.calls.append(("save_work", payload.get("id")))
        if self.fail_save:
            raise CreationError("模拟保存失败", code="save-failed", status=500)
        wid = str(payload["id"])
        self.records[wid] = copy.deepcopy(payload)
        return copy.deepcopy(payload)

    def publish_work(self, base, work_id, *, confirm=False):
        self.calls.append(("publish_work", work_id, confirm))
        if confirm is not True:
            raise CreationError("发布作品需要显式确认（confirm=True）。", code="confirm-required")
        if self.fail_publish:
            raise CreationError("模拟元数据发布失败", code="publish-failed", status=500)
        record = self.records[work_id]
        record["version"] = int(record.get("version") or 1) + 1
        record["visibility"] = "public"
        record["status"] = "published"
        if work_id not in self.public:
            self.public.append(work_id)
        return {
            "work_id": work_id,
            "version": record["version"],
            "published": True,
            "public": True,
            "work": copy.deepcopy(record),
            "public_entry": {"id": work_id, "title": record["title"], "version": record["version"]},
            "snapshot": {"id": "snap"},
        }

    def unpublish_work(self, base, work_id, *, confirm=False):
        self.calls.append(("unpublish_work", work_id, confirm))
        if confirm is not True:
            raise CreationError("下架作品需要显式确认（confirm=True）。", code="confirm-required")
        if self.fail_unpublish:
            raise CreationError("模拟下架失败", code="unpublish-failed", status=500)
        if work_id not in self.public:
            raise CreationError("作品当前未公开，无需下架。", code="not-public", status=409)
        self.public.remove(work_id)
        record = self.records.get(work_id)
        if record is not None:
            record["visibility"] = "private"
            record["status"] = "draft"
        return {"work_id": work_id, "version": 1, "published": False, "public": False, "removed": True, "work": copy.deepcopy(record or {}), "snapshot": {}}

    def get_version(self, base, work_id, version_id):
        self.calls.append(("get_version", work_id, version_id))
        version = self.versions.get(work_id, {}).get(version_id)
        if version is None:
            raise CreationError(f"版本快照不存在：{version_id}", code="version-not-found", status=404)
        return copy.deepcopy(version)

    def rollback_work(self, base, work_id, version_id, *, confirm=False):
        self.calls.append(("rollback_work", work_id, version_id, confirm))
        if confirm is not True:
            raise CreationError("回滚作品需要显式确认（confirm=True）。", code="confirm-required")
        if self.fail_rollback:
            raise CreationError("模拟元数据回滚失败", code="rollback-failed", status=500)
        version = self.versions.get(work_id, {}).get(version_id)
        if version is None:
            raise CreationError(f"版本快照不存在：{version_id}", code="version-not-found", status=404)
        work = copy.deepcopy(version["work"])
        work["version"] = int(work.get("version") or 1) + 1
        self.records[work_id] = work
        if version.get("public"):
            if work_id not in self.public:
                self.public.append(work_id)
        elif work_id in self.public:
            self.public.remove(work_id)
        return {"work_id": work_id, "version": work["version"], "published": bool(version.get("public")), "public": bool(version.get("public")), "restored_from": version_id, "work": copy.deepcopy(work), "snapshot": {}}

    def load_public(self, base=None):
        rows = []
        for wid in self.public:
            record = self.records.get(wid)
            if record is not None:
                rows.append({"id": wid, "title": record.get("title", ""), "version": record.get("version", 1)})
        return rows


class FakeInteractive:
    """In-memory stand-in for the interactive pipeline (state + static copies)."""

    def __init__(self):
        self.works: dict[str, dict] = {}
        self.stage: dict[str, dict[str, bytes]] = {}
        self.calls: list[tuple] = []
        self.publish_error: CreationError | None = None
        self.preflight_report: dict | None = None
        self.releases: dict[str, dict[int, dict]] = {}
        self.public_versions: dict[str, int] = {}
        self.removed_public: list[str] = []

    def add_work(self, base, wid="glade-demo", files=None, record=None):
        record = record or interactive_record(wid)
        self.works[wid] = record
        files = files if files is not None else {"index.html": b"<html><body>glade</body></html>", "app.js": b"console.log('glade');"}
        self.stage[wid] = dict(files)
        work_dir = self._state_dir(base, wid) / "work"
        for rel, data in files.items():
            target = work_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return record

    @staticmethod
    def _state_dir(base, wid) -> Path:
        return Path(base) / ".studio-state" / "creation" / "interactive" / wid

    def update_metadata(self, base, wid, metadata):
        for field in ("title", "summary", "cover", "post", "category"):
            if field in metadata:
                self.works[wid][field] = metadata[field]
        return dict(self.works[wid])

    def get_work(self, base, wid):
        record = self.works.get(wid)
        if record is None:
            raise CreationError(f"交互作品不存在：{wid}", code="work-not-found", status=404)
        return {"work": copy.deepcopy(record), "report": self.preflight(base, wid), "assets": [], "releases": []}

    def preflight(self, base, wid):
        if self.preflight_report is not None:
            return copy.deepcopy(self.preflight_report)
        files = self.stage.get(wid, {})
        assets = [
            {"path": rel, "size": len(data), "kind": "html" if rel.endswith(".html") else "js"}
            for rel, data in sorted(files.items())
        ]
        return {
            "ok": True,
            "issues": [],
            "summary": {"errors": 0, "warnings": 0, "infos": 0},
            "assets": assets,
            "files": [{"path": rel, "size": len(data)} for rel, data in sorted(files.items())],
            "total_bytes": sum(len(data) for data in files.values()),
            "max_file_bytes": max((len(data) for data in files.values()), default=0),
            "external_urls": [],
            "external_links": [],
            "sandbox": {"csp": "default-src 'none'", "iframe": "allow-scripts"},
            "pages_limit": 26214400,
        }

    def preview_file(self, base, wid, relpath):
        return self._state_dir(base, wid) / "work" / relpath

    def publish(self, base, wid, *, confirm=False, public_assets=None, version=None):
        self.calls.append(("publish", wid, confirm, list(public_assets or [])))
        if confirm is not True:
            raise CreationError("发布需要显式确认。", code="confirm-required")
        pub = Path(base) / "static" / "interactive" / wid
        if self.publish_error is not None:
            # Simulate a partial copy before failing.
            pub.mkdir(parents=True, exist_ok=True)
            (pub / "partial.tmp").write_text("partial", encoding="utf-8")
            raise self.publish_error
        selected = list(public_assets or [])
        if not selected or "index.html" not in selected:
            raise CreationError("public_assets 必须包含入口 HTML。", code="public-assets-required")
        files = self.stage.get(wid, {})
        unknown = [rel for rel in selected if rel not in files]
        if unknown:
            raise CreationError("public_assets 含未知资源：" + "、".join(unknown), code="bad-public-assets")
        if pub.exists():
            shutil.rmtree(pub)
        pub.mkdir(parents=True, exist_ok=True)
        out = []
        for rel in selected:
            data = files[rel]
            target = pub / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            out.append({"path": rel, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        number = int(self.public_versions.get(wid, 0)) + 1
        self.public_versions[wid] = number
        self.releases.setdefault(wid, {})[number] = {"files": {rel: files[rel] for rel in selected}}
        self.works[wid].setdefault("interactive", {})["version"] = number
        return {
            "work_id": wid,
            "version": number,
            "public_dir": f"static/interactive/{wid}",
            "entry_url": f"/static/interactive/{wid}/index.html",
            "files": out,
            "total_bytes": sum(item["size"] for item in out),
            "published_at": NOW,
        }

    def rollback(self, base, wid, version, *, confirm=False):
        self.calls.append(("rollback", wid, version, confirm))
        if confirm is not True:
            raise CreationError("回滚需要显式确认。", code="confirm-required")
        try:
            number = int(version)
        except (TypeError, ValueError) as exc:
            raise CreationError("交互版本号无效。", code="bad-version") from exc
        release = self.releases.get(wid, {}).get(number)
        if release is None:
            raise CreationError(f"交互版本不存在：{version}", code="version-not-found", status=404)
        pub = Path(base) / "static" / "interactive" / wid
        if pub.exists():
            shutil.rmtree(pub)
        pub.mkdir(parents=True, exist_ok=True)
        out = []
        for rel, data in release["files"].items():
            target = pub / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            out.append({"path": rel, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        self.public_versions[wid] = number
        self.works[wid].setdefault("interactive", {})["version"] = number
        return {
            "work_id": wid,
            "version": number,
            "public_dir": f"static/interactive/{wid}",
            "entry_url": f"/static/interactive/{wid}/index.html",
            "files": out,
            "total_bytes": sum(len(data) for data in release["files"].values()),
            "published_at": NOW,
            "rolled_back_at": NOW,
        }

    def remove_public(self, base, wid):
        self.calls.append(("remove_public", wid))
        pub = Path(base) / "static" / "interactive" / wid
        removed = pub.exists()
        if removed:
            shutil.rmtree(pub)
        self.removed_public.append(wid)
        return {"work_id": wid, "removed": removed, "public_dir": f"static/interactive/{wid}", "removed_at": NOW}


class OpsBase(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = make_base(self.tmp)

    def write_post(self, slug, body, *, date="2027-01-02", **meta):
        content_en = meta.pop("content_en", "")
        if content_en:
            body = body.rstrip() + "\n\n<!-- edward:en -->\n\n" + content_en
        front = {"title": meta.pop("title", f"文章 {slug}"), "date": date, "section": meta.pop("section", "essays"), "draft": meta.pop("draft", "false")}
        for key, value in meta.items():
            front[key] = value
        lines = ["---"]
        for key, value in front.items():
            if isinstance(value, list):
                lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
            else:
                lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
        lines += ["---", "", body, ""]
        path = self.base / "posts" / f"{date}-{slug}.md"
        path.write_text("\n".join(lines), encoding="utf-8")
        return path


class FakeModulesBase(OpsBase):
    def setUp(self):
        super().setUp()
        self.reg = FakeRegistry()
        self.inter = FakeInteractive()
        self._patcher = mock.patch.object(platform_ops, "_module", side_effect=self._load)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)

    def _load(self, name):
        if name == "works_registry":
            return self.reg
        if name == "interactive":
            return self.inter
        raise CreationError(f"所需模块 {name} 尚未就绪", code="module-missing", status=503)


class CheckWorkTests(FakeModulesBase):
    def test_clean_work_passes(self):
        self.reg.records["w1"] = work_record()
        report = platform_ops.check_work(self.base, "w1")
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["kind"], "photography")
        self.assertEqual(report["target_type"], "work")
        self.assertEqual(report["summary"]["errors"], 0)
        self.assertIsNone(report["preflight"])

    def test_metadata_warnings_and_missing_entry_error(self):
        self.reg.records["w2"] = work_record("w2", title="无摘要作品", title_en="", summary="", summary_en="", date="")
        report = platform_ops.check_work(self.base, "w2")
        self.assertTrue(report["ok"])
        warn_codes = codes(report["issues"], "warn")
        self.assertIn("missing-summary", warn_codes)
        self.assertIn("missing-translation", warn_codes)
        self.assertIn("missing-date", warn_codes)
        # Metadata issues are surfaced separately from the preflight report.
        self.assertTrue(report["metadata_issues"])
        self.assertIn("missing-summary", codes(report["metadata_issues"]))
        self.assertIn("missing-date", codes(report["metadata_issues"]))

    def test_privacy_credentials_and_local_paths(self):
        self.reg.records["w1"] = work_record(
            "w1",
            summary="联系电话 13800138000，邮箱 someone@example.com。",
            credits="制作：C:\\Users\\alice\\project；api_key = sk-abcdefghijklmnopqrstuvwxyz123456",
            cover="C:\\Users\\alice\\cover.jpg",
            meta={"note": "本机目录 /Users/alice/notes 里有原图", "public_hint": "正常备注"},
            _private_hint="sk-shouldnotbescanned1234567890",
        )
        report = platform_ops.check_work(self.base, "w1")
        self.assertFalse(report["ok"])
        self.assertIn("privacy-phone", codes(report["issues"], "error"))
        self.assertIn("privacy-email", codes(report["issues"], "warn"))
        self.assertIn("credential-api-secret-key", codes(report["issues"], "error"))
        local = [issue for issue in report["issues"] if issue["code"] == "local-path"]
        self.assertGreaterEqual(len(local), 2)
        self.assertTrue(all(issue["level"] == "warn" for issue in local))
        # Private keys are never scanned.
        self.assertFalse(any(issue["field"] == "_private_hint" for issue in report["issues"]))

    def test_interactive_preflight_errors_block(self):
        self.inter.add_work(self.base, "glade-demo")
        self.inter.preflight_report = {
            "ok": False,
            "issues": [{"level": "error", "code": "external-request", "message": "发现外部自动请求：https://cdn.example.com/x.js"}],
            "summary": {"errors": 1, "warnings": 0, "infos": 0},
            "assets": [{"path": "index.html", "size": 10, "kind": "html"}],
            "files": [{"path": "index.html", "size": 10}],
            "total_bytes": 10,
            "max_file_bytes": 10,
            "external_urls": ["https://cdn.example.com/x.js"],
            "external_links": [],
            "sandbox": {"csp": "default-src 'none'", "iframe": "allow-scripts"},
            "pages_limit": 26214400,
        }
        report = platform_ops.check_work(self.base, "glade-demo")
        self.assertFalse(report["ok"])
        self.assertIn("external-request", codes(report["issues"], "error"))
        self.assertEqual(report["kind"], "interactive")
        self.assertEqual(report["assets"][0]["path"], "index.html")
        self.assertEqual(report["preflight"]["summary"]["errors"], 1)

    def test_interactive_asset_text_is_scanned_for_secrets(self):
        self.inter.add_work(self.base, "glade-demo", files={"index.html": b"<html><body>ok</body></html>", "app.js": b"const api_key = 'sk-abcdefghijklmnopqrstuvwxyz123456'; fetch('https://evil.example/x')"})
        report = platform_ops.check_work(self.base, "glade-demo")
        self.assertFalse(report["ok"])
        credential = [issue for issue in report["issues"] if issue["code"].startswith("credential-")]
        self.assertTrue(credential)
        self.assertTrue(all(issue["field"] == "assets/app.js" for issue in credential))
        # High-confidence key patterns are blocking errors; generic assignments
        # inside long-form asset code are only warnings.
        self.assertIn("credential-api-secret-key", codes(credential, "error"))
        self.assertIn("credential-credential-assignment", codes(credential, "warn"))

    def test_unknown_work_is_404(self):
        with self.assertRaises(CreationError) as ctx:
            platform_ops.check_work(self.base, "missing-work")
        self.assertEqual(ctx.exception.code, "work-not-found")
        self.assertEqual(ctx.exception.status, 404)


class CheckTargetTests(FakeModulesBase):
    def test_dispatch_all_types(self):
        draft = creation_drafts.create_draft(
            self.base,
            {"title": "检查草稿", "summary": "摘要", "content": "正文。", "content_en": "Body.", "date": "2027-01-02"},
        )
        self.reg.records["w1"] = work_record()
        self.write_post("demo-post", "正文第一段。\n\n第二段。", title="示例文章", summary="摘要", summary_en="Summary", title_en="Demo Post", content_en="Body.")
        draft_report = platform_ops.check_target(self.base, "draft", draft["id"])
        self.assertEqual(draft_report["target_type"], "draft")
        self.assertTrue(draft_report["ok"], draft_report["issues"])
        work_report = platform_ops.check_target(self.base, "work", "w1")
        self.assertEqual(work_report["target_type"], "work")
        self.assertTrue(work_report["ok"])
        post_report = platform_ops.check_target(self.base, "post", "demo-post")
        self.assertEqual(post_report["target_type"], "post")
        self.assertTrue(post_report["ok"], post_report["issues"])
        self.assertEqual(post_report["path"], "posts/2027-01-02-demo-post.md")
        with self.assertRaises(CreationError) as ctx:
            platform_ops.check_target(self.base, "nonsense", "x")
        self.assertEqual(ctx.exception.code, "bad-target-type")
        with self.assertRaises(CreationError) as ctx:
            platform_ops.check_target(self.base, "post", "no-such-post")
        self.assertEqual(ctx.exception.code, "post-not-found")

    def test_post_privacy_bad_section_and_draft_flag(self):
        self.write_post("bad-post", "联系 13800138000。", title="带手机号", section="不存在的栏目", draft="true")
        report = platform_ops.check_post(self.base, "bad-post")
        self.assertFalse(report["ok"])
        self.assertIn("privacy-phone", codes(report["issues"], "error"))
        self.assertIn("bad-section", codes(report["issues"], "error"))
        self.assertIn("still-draft", codes(report["issues"], "warn"))

    def test_post_credentials_and_duplicate_marker(self):
        self.write_post("secret-post", "token: ghp_abcdefghijklmnopqrstuvwxyz0123456789\n\n<!-- edward:en -->\n\nEN\n\n<!-- edward:en -->\n\nMore")
        report = platform_ops.check_post(self.base, "secret-post")
        self.assertFalse(report["ok"])
        self.assertIn("credential-github-token", codes(report["issues"], "error"))
        self.assertIn("duplicate-en-marker", codes(report["issues"], "error"))


class PublishWorkTests(FakeModulesBase):
    def test_publish_requires_confirm(self):
        self.reg.records["w1"] = work_record()
        with self.assertRaises(CreationError) as ctx:
            platform_ops.publish_work(self.base, "w1")
        self.assertEqual(ctx.exception.code, "confirm-required")
        self.assertEqual(self.reg.calls, [])
        self.assertEqual(self.inter.calls, [])

    def test_non_interactive_publish_is_metadata_only(self):
        self.reg.records["w1"] = work_record()
        result = platform_ops.publish_work(self.base, "w1", confirm=True)
        self.assertTrue(result["published"])
        self.assertEqual(result["kind"], "photography")
        self.assertEqual(result["version"], 2)
        self.assertIsNone(result["interactive"])
        self.assertEqual(result["files"], [])
        self.assertEqual(self.reg.calls, [("publish_work", "w1", True)])
        self.assertEqual(self.inter.calls, [])
        self.assertEqual(self.reg.public, ["w1"])

    def test_publish_blocked_by_check_errors(self):
        self.reg.records["w1"] = work_record(summary="联系电话 13800138000")
        with self.assertRaises(CreationError) as ctx:
            platform_ops.publish_work(self.base, "w1", confirm=True)
        self.assertEqual(ctx.exception.code, "check-failed")
        self.assertEqual(ctx.exception.status, 422)
        self.assertFalse(ctx.exception.report["ok"])
        self.assertEqual(self.reg.calls, [])
        self.assertEqual(self.reg.public, [])

    def test_interactive_publish_success_copies_only_selected_assets(self):
        self.inter.add_work(self.base, "glade-demo")
        result = platform_ops.publish_work(self.base, "glade-demo", confirm=True, public_assets=["index.html"])
        self.assertTrue(result["published"])
        self.assertEqual(result["kind"], "interactive")
        self.assertEqual(result["interactive_version"], 1)
        self.assertEqual(result["version"], 2)
        self.assertEqual(result["public_assets"], ["index.html"])
        self.assertEqual(self.inter.calls[0], ("publish", "glade-demo", True, ["index.html"]))
        self.assertEqual(self.reg.calls, [("save_work", "glade-demo"), ("publish_work", "glade-demo", True)])
        pub = self.base / "static" / "interactive" / "glade-demo"
        self.assertTrue((pub / "index.html").is_file())
        self.assertFalse((pub / "app.js").exists())
        self.assertEqual(self.reg.records["glade-demo"]["interactive"]["version"], 1)
        self.assertEqual(self.reg.public, ["glade-demo"])
        self.assertEqual([item["path"] for item in result["files"]], ["index.html"])

    def test_interactive_publish_defaults_to_all_preflight_assets(self):
        self.inter.add_work(self.base, "glade-demo")
        result = platform_ops.publish_work(self.base, "glade-demo", confirm=True)
        self.assertEqual(result["public_assets"], ["app.js", "index.html"])
        self.assertEqual(self.inter.calls[0][3], ["app.js", "index.html"])
        pub = self.base / "static" / "interactive" / "glade-demo"
        self.assertTrue((pub / "app.js").is_file())
        self.assertTrue((pub / "index.html").is_file())

    def test_interactive_publish_rejects_empty_or_unknown_assets(self):
        self.inter.add_work(self.base, "glade-demo")
        with self.assertRaises(CreationError) as ctx:
            platform_ops.publish_work(self.base, "glade-demo", confirm=True, public_assets=[])
        self.assertEqual(ctx.exception.code, "public-assets-required")
        with self.assertRaises(CreationError) as ctx:
            platform_ops.publish_work(self.base, "glade-demo", confirm=True, public_assets=["index.html", "evil.txt"])
        self.assertEqual(ctx.exception.code, "bad-public-assets")
        self.assertEqual(self.inter.calls, [])
        self.assertEqual(self.reg.calls, [])

    def test_interactive_publish_check_failure_does_not_touch_public(self):
        self.inter.add_work(self.base, "glade-demo")
        self.inter.preflight_report = {
            "ok": False,
            "issues": [{"level": "error", "code": "missing-entry", "message": "缺少入口 HTML。"}],
            "summary": {"errors": 1, "warnings": 0, "infos": 0},
            "assets": [],
            "files": [],
            "total_bytes": 0,
            "max_file_bytes": 0,
            "external_urls": [],
            "external_links": [],
            "sandbox": {"csp": "", "iframe": "allow-scripts"},
            "pages_limit": 26214400,
        }
        with self.assertRaises(CreationError) as ctx:
            platform_ops.publish_work(self.base, "glade-demo", confirm=True, public_assets=["index.html"])
        self.assertEqual(ctx.exception.code, "check-failed")
        self.assertEqual(self.inter.calls, [])
        self.assertFalse((self.base / "static" / "interactive" / "glade-demo").exists())

    def _seed_published_interactive(self, wid="glade-demo"):
        """A work that already has public files + release v1 (old.txt only)."""
        record = self.inter.add_work(self.base, wid, files={"index.html": b"<html>new</html>", "app.js": b"new();"})
        record["interactive"]["version"] = 1
        self.inter.releases[wid] = {1: {"files": {"old.txt": b"old-release"}}}
        self.inter.public_versions[wid] = 1
        pub = self.base / "static" / "interactive" / wid
        pub.mkdir(parents=True, exist_ok=True)
        (pub / "old.txt").write_bytes(b"old-release")
        self.reg.records[wid] = work_record(
            wid,
            kind="interactive",
            category="interactive",
            interactive={"entry": "index.html", "version": 1, "sandbox": "allow-scripts"},
            version=1,
        )
        self.reg.public.append(wid)

    def test_registry_failure_restores_previous_public_files_and_pointer(self):
        self._seed_published_interactive()
        self.reg.fail_publish = True
        with self.assertRaises(CreationError) as ctx:
            platform_ops.publish_work(self.base, "glade-demo", confirm=True, public_assets=["index.html"])
        self.assertEqual(ctx.exception.code, "publish-failed")
        rollback = ctx.exception.rollback
        self.assertTrue(rollback["public_restored"])
        self.assertTrue(rollback["pointer_restored"])
        self.assertTrue(rollback["private_restored"])
        self.assertEqual(rollback["errors"], [])
        pub = self.base / "static" / "interactive" / "glade-demo"
        self.assertEqual(sorted(path.name for path in pub.iterdir()), ["old.txt"])
        self.assertEqual((pub / "old.txt").read_bytes(), b"old-release")
        # Pointer + private record back to release v1.
        self.assertEqual(self.inter.public_versions["glade-demo"], 1)
        self.assertEqual(self.reg.records["glade-demo"]["interactive"]["version"], 1)
        self.assertEqual(self.reg.public, ["glade-demo"])

    def test_publish_failure_without_previous_public_removes_partial_files(self):
        self.inter.add_work(self.base, "glade-demo")
        self.inter.publish_error = CreationError("模拟复制失败", code="publish-failed", status=500)
        with self.assertRaises(CreationError) as ctx:
            platform_ops.publish_work(self.base, "glade-demo", confirm=True, public_assets=["index.html"])
        self.assertEqual(ctx.exception.code, "publish-failed")
        rollback = ctx.exception.rollback
        self.assertTrue(rollback["public_restored"])
        self.assertFalse(rollback["private_restored"])
        self.assertEqual(rollback["errors"], [])
        self.assertFalse((self.base / "static" / "interactive" / "glade-demo").exists())
        self.assertEqual(self.reg.calls, [])
        self.assertEqual(self.reg.records, {})

    def test_publish_failure_restores_previous_public_and_pointer(self):
        self._seed_published_interactive()
        self.inter.publish_error = CreationError("模拟复制失败", code="publish-failed", status=500)
        with self.assertRaises(CreationError) as ctx:
            platform_ops.publish_work(self.base, "glade-demo", confirm=True, public_assets=["index.html"])
        rollback = ctx.exception.rollback
        self.assertTrue(rollback["public_restored"])
        self.assertTrue(rollback["pointer_restored"])
        pub = self.base / "static" / "interactive" / "glade-demo"
        self.assertEqual(sorted(path.name for path in pub.iterdir()), ["old.txt"])
        self.assertEqual(self.inter.public_versions["glade-demo"], 1)
        self.assertEqual(self.reg.calls, [])
        self.assertEqual(self.reg.records["glade-demo"]["interactive"]["version"], 1)

    def test_save_work_failure_rolls_back_public(self):
        self.inter.add_work(self.base, "glade-demo")
        self.reg.fail_save = True
        with self.assertRaises(CreationError) as ctx:
            platform_ops.publish_work(self.base, "glade-demo", confirm=True, public_assets=["index.html"])
        self.assertEqual(ctx.exception.code, "save-failed")
        self.assertTrue(ctx.exception.rollback["public_restored"])
        self.assertFalse((self.base / "static" / "interactive" / "glade-demo").exists())
        self.assertEqual(self.reg.public, [])


class UnpublishWorkTests(FakeModulesBase):
    def test_unpublish_requires_confirm_and_non_interactive_is_metadata_only(self):
        self.reg.records["w1"] = work_record()
        self.reg.public.append("w1")
        with self.assertRaises(CreationError) as ctx:
            platform_ops.unpublish_work(self.base, "w1")
        self.assertEqual(ctx.exception.code, "confirm-required")
        result = platform_ops.unpublish_work(self.base, "w1", confirm=True)
        self.assertTrue(result["unpublished"])
        self.assertIsNone(result["interactive"])
        self.assertEqual(self.reg.public, [])
        self.assertEqual(self.inter.calls, [])
        self.assertEqual(self.reg.calls, [("unpublish_work", "w1", True)])

    def test_interactive_unpublish_removes_public_then_metadata(self):
        self.inter.add_work(self.base, "glade-demo")
        self.inter.works["glade-demo"]["interactive"]["version"] = 1
        self.inter.releases["glade-demo"] = {1: {"files": {"index.html": b"<html>v1</html>"}}}
        self.inter.public_versions["glade-demo"] = 1
        pub = self.base / "static" / "interactive" / "glade-demo"
        pub.mkdir(parents=True, exist_ok=True)
        (pub / "index.html").write_bytes(b"<html>v1</html>")
        self.reg.records["glade-demo"] = work_record("glade-demo", kind="interactive", visibility="public", status="published", interactive={"entry": "index.html", "version": 1})
        self.reg.public.append("glade-demo")
        result = platform_ops.unpublish_work(self.base, "glade-demo", confirm=True)
        self.assertTrue(result["unpublished"])
        self.assertTrue(result["interactive"]["removed"])
        self.assertFalse(pub.exists())
        self.assertEqual(self.inter.calls[-1], ("remove_public", "glade-demo"))
        self.assertEqual(self.reg.calls[-1], ("unpublish_work", "glade-demo", True))
        self.assertEqual(self.reg.public, [])

    def test_interactive_unpublish_failure_restores_public_files(self):
        self.inter.add_work(self.base, "glade-demo")
        self.inter.works["glade-demo"]["interactive"]["version"] = 1
        self.inter.releases["glade-demo"] = {1: {"files": {"index.html": b"<html>v1</html>"}}}
        self.inter.public_versions["glade-demo"] = 1
        pub = self.base / "static" / "interactive" / "glade-demo"
        pub.mkdir(parents=True, exist_ok=True)
        (pub / "index.html").write_bytes(b"<html>v1</html>")
        self.reg.records["glade-demo"] = work_record("glade-demo", kind="interactive", visibility="public", status="published", interactive={"entry": "index.html", "version": 1})
        self.reg.public.append("glade-demo")
        self.reg.fail_unpublish = True
        with self.assertRaises(CreationError) as ctx:
            platform_ops.unpublish_work(self.base, "glade-demo", confirm=True)
        self.assertEqual(ctx.exception.code, "unpublish-failed")
        self.assertTrue(ctx.exception.rollback["public_restored"])
        self.assertTrue(ctx.exception.rollback["pointer_restored"])
        self.assertTrue((pub / "index.html").is_file())
        self.assertEqual(self.reg.public, ["glade-demo"])


class RollbackWorkTests(FakeModulesBase):
    def test_rollback_requires_confirm(self):
        with self.assertRaises(CreationError) as ctx:
            platform_ops.rollback_work(self.base, "w1", "v1")
        self.assertEqual(ctx.exception.code, "confirm-required")
        self.assertEqual(self.reg.calls, [])

    def test_non_interactive_rollback_is_metadata_only(self):
        self.reg.records["w1"] = work_record(version=2)
        self.reg.versions["w1"] = {"v1": {"id": "v1", "work": work_record(version=1), "public": True}}
        result = platform_ops.rollback_work(self.base, "w1", "v1", confirm=True)
        self.assertTrue(result["rolled_back"])
        self.assertEqual(result["version"], 2)
        self.assertEqual(result["restored_from"], "v1")
        self.assertIsNone(result["interactive"])
        self.assertEqual(self.reg.calls, [("rollback_work", "w1", "v1", True)])
        self.assertEqual(self.inter.calls, [])
        self.assertEqual(self.reg.records["w1"]["version"], 2)

    def _seed_two_releases(self, wid="glade-demo"):
        self.inter.add_work(self.base, wid)
        self.inter.releases[wid] = {
            1: {"files": {"index.html": b"<html>v1</html>", "old.js": b"old();"}},
            2: {"files": {"index.html": b"<html>v2</html>", "app.js": b"new();"}},
        }
        self.inter.public_versions[wid] = 2
        self.inter.works[wid]["interactive"]["version"] = 2
        pub = self.base / "static" / "interactive" / wid
        pub.mkdir(parents=True, exist_ok=True)
        (pub / "index.html").write_bytes(b"<html>v2</html>")
        (pub / "app.js").write_bytes(b"new();")
        self.reg.records[wid] = work_record(
            wid,
            kind="interactive",
            interactive={"entry": "index.html", "version": 2, "sandbox": "allow-scripts"},
            version=3,
            visibility="public",
            status="published",
        )
        self.reg.public.append(wid)
        old_work = work_record(
            wid,
            kind="interactive",
            title="林间空地（初版）",
            interactive={"entry": "index.html", "version": 1, "sandbox": "allow-scripts"},
            version=1,
            visibility="public",
            status="published",
        )
        self.reg.versions[wid] = {"v-old": {"id": "v-old", "work": old_work, "public": True, "public_entry": {"id": wid, "title": "林间空地（初版）"}}}

    def test_interactive_rollback_restores_resources_then_metadata(self):
        self._seed_two_releases()
        result = platform_ops.rollback_work(self.base, "glade-demo", "v-old", confirm=True)
        self.assertTrue(result["rolled_back"])
        self.assertEqual(result["interactive_version"], 1)
        self.assertEqual(result["version"], 2)
        pub = self.base / "static" / "interactive" / "glade-demo"
        self.assertEqual(sorted(path.name for path in pub.iterdir()), ["index.html", "old.js"])
        self.assertEqual((pub / "index.html").read_bytes(), b"<html>v1</html>")
        self.assertFalse((pub / "app.js").exists())
        self.assertEqual(self.inter.calls[-1], ("rollback", "glade-demo", 1, True))
        self.assertEqual(self.reg.calls[-1], ("rollback_work", "glade-demo", "v-old", True))
        # Resource rollback happened before metadata rollback.
        self.assertEqual(self.inter.calls.index(("rollback", "glade-demo", 1, True)), 0)
        self.assertEqual(self.reg.records["glade-demo"]["interactive"]["version"], 1)
        self.assertEqual(self.inter.works["glade-demo"]["title"], "林间空地（初版）")
        self.assertEqual(self.reg.records["glade-demo"]["title"], "林间空地（初版）")
        self.assertEqual(self.reg.public, ["glade-demo"])

    def test_interactive_rollback_metadata_failure_reverts_resources(self):
        self._seed_two_releases()
        self.reg.fail_rollback = True
        with self.assertRaises(CreationError) as ctx:
            platform_ops.rollback_work(self.base, "glade-demo", "v-old", confirm=True)
        self.assertEqual(ctx.exception.code, "rollback-failed")
        self.assertTrue(ctx.exception.rollback["resources_reverted"])
        self.assertEqual(ctx.exception.rollback["errors"], [])
        pub = self.base / "static" / "interactive" / "glade-demo"
        self.assertEqual(sorted(path.name for path in pub.iterdir()), ["app.js", "index.html"])
        self.assertEqual((pub / "index.html").read_bytes(), b"<html>v2</html>")
        self.assertEqual(self.inter.public_versions["glade-demo"], 2)
        self.assertEqual(self.inter.calls[-1], ("rollback", "glade-demo", 2, True))
        self.assertEqual(self.reg.records["glade-demo"]["interactive"]["version"], 2)

    def test_interactive_rollback_missing_version_does_not_touch_resources(self):
        self._seed_two_releases()
        with self.assertRaises(CreationError) as ctx:
            platform_ops.rollback_work(self.base, "glade-demo", "v-missing", confirm=True)
        self.assertEqual(ctx.exception.code, "version-not-found")
        self.assertEqual(self.inter.calls, [])
        self.assertEqual(self.reg.calls, [("get_version", "glade-demo", "v-missing")])


class ExportWorkTests(FakeModulesBase):
    def test_export_work_json_sanitizes_private_fields_and_paths(self):
        base_text = str(self.base)
        self.reg.records["w1"] = work_record(
            "w1",
            title="作品 <script>alert(1)</script>",
            summary=f"项目目录 {base_text} 与 C:\\Users\\alice\\private，联系 someone@example.com。",
            credits="token sk-abcdefghijklmnopqrstuvwxyz123456",
            cover="C:\\Users\\alice\\cover.jpg",
            source_path="C:\\Users\\alice\\src",
            token="raw-token-value",
            _staging="staging-secret",
            meta={"secret": "hidden", "note": "C:\\Users\\alice\\note.txt", "public_hint": "ok"},
        )
        result = platform_ops.export_work(self.base, "w1", "json")
        self.assertEqual(result["filename"], "work-w1.json")
        self.assertEqual(result["format"], "json")
        content = result["content"]
        doc = json.loads(content)
        self.assertEqual(doc["format"], "edward-notes-work")
        work = doc["work"]
        self.assertEqual(work["id"], "w1")
        for forbidden in ("source_path", "token", "_staging", "source", "private_notes"):
            self.assertNotIn(forbidden, work)
        self.assertNotIn("secret", work.get("meta", {}))
        self.assertEqual(work["meta"]["public_hint"], "ok")
        self.assertNotIn("C:\\\\Users", content)
        self.assertNotIn("C:\\Users", content)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz123456", content)
        self.assertNotIn(base_text, content)
        self.assertNotIn("raw-token-value", content)
        self.assertNotIn(".studio-state", content)
        self.assertIn("someone@example.com", content)

    def test_export_work_markdown_html_with_linked_post(self):
        self.reg.records["w2"] = work_record(
            "w2",
            title="关联作品 <b>标题</b>",
            kind="article",
            post="demo-post",
            downloads=[{"label": "PDF 下载", "path": "/static/portfolio/demo.pdf"}],
            license="CC BY-NC 4.0",
            credits="制作说明 <script>bad()</script>",
        )
        self.write_post(
            "demo-post",
            "正文第一段，含 <b>粗体</b>。\n\n## 小节\n\n更多内容。",
            title="关联文章标题",
            content_en="English body paragraph.",
        )
        markdown = platform_ops.export_work(self.base, "w2", "markdown")
        self.assertEqual(markdown["filename"], "work-w2.md")
        self.assertIn("# 关联作品 <b>标题</b>", markdown["content"])
        self.assertIn("关联文章标题", markdown["content"])
        self.assertIn("正文第一段", markdown["content"])
        self.assertIn("English body paragraph.", markdown["content"])
        self.assertIn("CC BY-NC 4.0", markdown["content"])
        self.assertNotIn(".studio-state", markdown["content"])
        html = platform_ops.export_work(self.base, "w2", "html")
        self.assertEqual(html["filename"], "work-w2.html")
        page = html["content"]
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertIn("&lt;b&gt;标题&lt;/b&gt;", page)
        self.assertNotIn("<b>标题</b>", page)
        self.assertIn("&lt;script&gt;bad()&lt;/script&gt;", page)
        self.assertNotIn("<script", page)
        self.assertNotIn("http://", page.replace("http://www.w3.org", ""))
        self.assertIn("关联文章标题", page)
        self.assertIn(">小节</h2>", page)
        self.assertNotIn(".studio-state", page)
        with self.assertRaises(CreationError) as ctx:
            platform_ops.export_work(self.base, "w2", "pdf")
        self.assertEqual(ctx.exception.code, "bad-format")

    def test_export_interactive_work_contains_only_metadata_and_public_link(self):
        self.inter.add_work(self.base, "glade-demo")
        markdown = platform_ops.export_work(self.base, "glade-demo", "markdown")["content"]
        self.assertIn("/static/interactive/glade-demo/index.html", markdown)
        self.assertIn("只包含元数据", markdown)
        self.assertNotIn("state/interactive", markdown)
        self.assertNotIn(".studio-state", markdown)
        self.assertNotIn("console.log", markdown)
        html = platform_ops.export_work(self.base, "glade-demo", "html")["content"]
        self.assertIn("/static/interactive/glade-demo/index.html", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("state/interactive", html)
        doc = json.loads(platform_ops.export_work(self.base, "glade-demo", "json")["content"])
        self.assertEqual(doc["work"]["interactive"]["entry"], "index.html")
        self.assertNotIn("source_path", json.dumps(doc))


class ExportDraftTests(OpsBase):
    def test_export_draft_json_markdown_html(self):
        draft = creation_drafts.create_draft(
            self.base,
            {
                "title": "草稿 <b>标题</b>",
                "title_en": "Draft Title",
                "summary": "摘要 <script>x</script>",
                "content": "正文第一段。\n\n![图](assets/pic.png)\n\n路径 C:\\Users\\alice\\x.txt 与 token sk-abcdefghijklmnopqrstuvwxyz123456",
                "content_en": "English body.",
                "date": "2027-01-02",
                "section": "essays",
                "tags": ["草稿"],
                "references": ["作者 | 文献 | 2025 | https://example.com/ref"],
                "assets": {"pic.png": PNG_B64},
            },
        )
        did = draft["id"]
        json_result = platform_ops.export_draft(self.base, did, "json")
        self.assertEqual(json_result["filename"], f"draft-{did}.json")
        doc = json.loads(json_result["content"])
        self.assertEqual(doc["format"], "edward-notes-draft")
        self.assertEqual(doc["draft"]["title"], "草稿 <b>标题</b>")
        self.assertTrue(doc["draft"]["draft"])
        self.assertEqual(doc["assets"][0]["name"], "pic.png")
        self.assertEqual(base64.b64decode(doc["assets"][0]["data_base64"]), base64.b64decode(PNG_B64))
        self.assertNotIn("C:\\Users", json_result["content"])
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz123456", json_result["content"])
        self.assertNotIn(str(self.base), json_result["content"])
        self.assertNotIn("state/drafts", json_result["content"])

        md_result = platform_ops.export_draft(self.base, did, "markdown")
        self.assertEqual(md_result["filename"], f"draft-{did}.md")
        md = md_result["content"]
        self.assertIn('title: "草稿 <b>标题</b>"', md)
        self.assertIn("draft: true", md)
        self.assertIn("正文第一段。", md)
        self.assertIn("<!-- edward:en -->", md)
        self.assertIn("English body.", md)
        self.assertIn("assets/pic.png", md)
        self.assertNotIn("C:\\Users", md)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz123456", md)

        html_result = platform_ops.export_draft(self.base, did, "html")
        self.assertEqual(html_result["filename"], f"draft-{did}.html")
        page = html_result["content"]
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertIn("data:image/png;base64," + PNG_B64, page)
        self.assertIn("&lt;b&gt;标题&lt;/b&gt;", page)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", page)
        self.assertNotIn("<script", page)
        self.assertIn("English body.", page)
        self.assertNotIn("C:\\Users", page)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz123456", page)
        self.assertNotIn(str(self.base), page)

    def test_export_draft_invalid_format_and_missing_draft(self):
        draft = creation_drafts.create_draft(self.base, {"title": "草稿", "content": "正文。"})
        with self.assertRaises(CreationError) as ctx:
            platform_ops.export_draft(self.base, draft["id"], "docx")
        self.assertEqual(ctx.exception.code, "bad-format")
        with self.assertRaises(CreationError) as ctx:
            platform_ops.export_draft(self.base, "d-missing000000", "json")
        self.assertEqual(ctx.exception.code, "draft-not-found")


class ExportPortfolioTests(OpsBase):
    def setUp(self):
        super().setUp()
        works = {
            "works": [
                {
                    "id": "city-light",
                    "title": "城市光影 <script>alert(1)</script>",
                    "title_en": "City Light",
                    "summary": "一组城市摄影，含邮箱 someone@example.com。",
                    "kind": "photography",
                    "date": "2027-01-02",
                    "tags": ["摄影"],
                    "source_path": "C:\\Users\\alice\\src",
                    "token": "raw-token",
                    "meta": {"secret": "hidden", "note": "C:\\Users\\alice\\note.txt"},
                },
                {
                    "id": "glade-demo",
                    "title": "林间空地",
                    "kind": "interactive",
                    "date": "2027-01-03",
                    "interactive": {"entry": "index.html", "version": 2},
                },
            ]
        }
        (self.base / "works.json").write_text(json.dumps(works, ensure_ascii=False, indent=2), encoding="utf-8")
        self.write_post("demo-post", "已发布文章正文。", title="已发布文章", summary="公开摘要", tags=["测试"], content_en="Published body.")
        self.write_post("secret-draft", "这是私密草稿正文。", title="私密草稿标题", draft="true", summary="不应出现")

    def test_json_excludes_drafts_private_fields_and_paths(self):
        result = platform_ops.export_portfolio(self.base, "json")
        self.assertTrue(result["filename"].startswith("portfolio-"))
        self.assertTrue(result["filename"].endswith(".json"))
        doc = json.loads(result["content"])
        self.assertEqual(doc["format"], "edward-notes-portfolio")
        self.assertEqual(doc["counts"], {"works": 2, "posts": 1})
        self.assertEqual({work["id"] for work in doc["works"]}, {"city-light", "glade-demo"})
        self.assertEqual([post["slug"] for post in doc["posts"]], ["demo-post"])
        self.assertEqual(doc["posts"][0]["url"], "/posts/demo-post.html")
        content = result["content"]
        for forbidden in ("私密草稿标题", "私密草稿正文", "secret-draft", "source_path", "raw-token", "hidden", "C:\\\\Users", "C:\\Users", str(self.base), ".studio-state", "state/creation"):
            self.assertNotIn(forbidden, content)
        work = next(item for item in doc["works"] if item["id"] == "city-light")
        self.assertEqual(work["title"], "城市光影 <script>alert(1)</script>")
        self.assertNotIn("secret", work.get("meta", {}))
        self.assertNotIn("token", work)
        self.assertNotIn("content", doc["posts"][0])

    def test_markdown_and_html(self):
        markdown = platform_ops.export_portfolio(self.base, "markdown")
        self.assertTrue(markdown["filename"].endswith(".md"))
        md = markdown["content"]
        self.assertIn("# 作品集索引", md)
        self.assertIn("城市光影", md)
        self.assertIn("已发布文章", md)
        self.assertIn("/posts/demo-post.html", md)
        self.assertIn("/static/interactive/glade-demo/index.html", md)
        self.assertNotIn("私密草稿", md)
        self.assertNotIn("C:\\Users", md)
        self.assertNotIn("raw-token", md)
        html = platform_ops.export_portfolio(self.base, "html")
        page = html["content"]
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<script", page)
        self.assertNotIn("私密草稿", page)
        self.assertNotIn("C:\\Users", page)
        self.assertNotIn(".studio-state", page)

    def test_zip_contains_three_formats(self):
        result = platform_ops.export_portfolio(self.base, "zip")
        self.assertTrue(result["filename"].endswith(".zip"))
        raw = base64.b64decode(result["base64"])
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = sorted(archive.namelist())
            self.assertEqual(len(names), 3)
            self.assertTrue(names[0].endswith(".html"))
            self.assertTrue(names[1].endswith(".json"))
            self.assertTrue(names[2].endswith(".md"))
            doc = json.loads(archive.read(names[1]).decode("utf-8"))
            self.assertEqual(doc["format"], "edward-notes-portfolio")
            self.assertEqual(doc["counts"], {"works": 2, "posts": 1})
            md = archive.read(names[2]).decode("utf-8")
            self.assertNotIn("私密草稿", md)
        with self.assertRaises(CreationError) as ctx:
            platform_ops.export_portfolio(self.base, "pdf")
        self.assertEqual(ctx.exception.code, "bad-format")

    def test_falls_back_to_raw_works_json_when_registry_missing(self):
        with mock.patch.object(platform_ops, "_module", side_effect=CreationError("尚未就绪", code="module-missing", status=503)):
            result = platform_ops.export_portfolio(self.base, "json")
        doc = json.loads(result["content"])
        self.assertEqual({work["id"] for work in doc["works"]}, {"city-light", "glade-demo"})
        self.assertEqual(doc["counts"]["posts"], 1)
        self.assertNotIn("raw-token", result["content"])


if __name__ == "__main__":
    unittest.main()
