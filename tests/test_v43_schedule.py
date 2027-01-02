"""V4.3 安全本地排期：持久队列、到期本地发布、内容变化暂停、幂等与降级。

draft 目标使用真实 ``creation_drafts``（临时目录）；work / interactive 目标用
内存假模块（patch ``platform_schedule._module`` 与 ``platform_ops._module``）。
所有时间通过 ``now`` 注入，不等待真实时间；不联网、不 git、不 push。
"""

from __future__ import annotations

import concurrent.futures
import copy
import hashlib
import json
import shutil
import unittest
from pathlib import Path
from unittest import mock

import creation_drafts
import platform_ops
import platform_schedule
from creation_common import CreationError
from platform_schedule import ScheduleError

from tests.support import REPO_ROOT, TempDirMixin

NOW = "2027-01-03T08:00:00+08:00"
DUE = "2027-01-03T09:00"
AT_DUE = "2027-01-03T09:01:00+08:00"


def make_base(tmp: Path) -> Path:
    base = tmp / "site"
    (base / "posts").mkdir(parents=True)
    (base / "static" / "images").mkdir(parents=True)
    return base


def draft_payload(**overrides) -> dict:
    data = {
        "title": "排期文章",
        "title_en": "Scheduled Post",
        "summary": "排期测试摘要。",
        "summary_en": "Scheduled summary.",
        "content": "到期自动发布的正文。",
        "content_en": "Body published when due.",
        "section": "essays",
        "tags": ["排期"],
        "date": "2027-01-03",
    }
    data.update(overrides)
    return data


def work_record(wid="w1", **overrides) -> dict:
    record = {
        "id": wid,
        "title": "排期作品",
        "title_en": "Scheduled Work",
        "summary": "一件用于排期测试的作品。",
        "summary_en": "A work used for schedule tests.",
        "kind": "photography",
        "category": "photography",
        "date": "2027-01-03",
        "tags": ["摄影"],
        "tags_en": ["photography"],
        "status": "draft",
        "visibility": "private",
        "version": 1,
        "created_at": "2027-01-03T07:00:00+08:00",
        "updated_at": "2027-01-03T07:00:00+08:00",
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
        "date": "2027-01-03",
        "tags": ["音乐"],
        "status": "draft",
        "visibility": "private",
        "version": 1,
        "interactive": {"entry": "index.html", "version": 0, "sandbox": "allow-scripts"},
        "created_at": "2027-01-03T07:00:00+08:00",
        "updated_at": "2027-01-03T07:00:00+08:00",
    }
    record.update(overrides)
    return record


class FakeRegistry:
    def __init__(self):
        self.records: dict[str, dict] = {}
        self.public: list[str] = []
        self.calls: list[tuple] = []

    def get_work(self, base, work_id):
        record = self.records.get(work_id)
        if record is None:
            return None
        return {"work": copy.deepcopy(record), "is_private": True, "public": work_id in self.public}

    def save_work(self, base, payload):
        self.calls.append(("save_work", payload.get("id")))
        self.records[str(payload["id"])] = copy.deepcopy(payload)
        return copy.deepcopy(payload)

    def publish_work(self, base, work_id, *, confirm=False):
        self.calls.append(("publish_work", work_id, confirm))
        if confirm is not True:
            raise CreationError("发布作品需要显式确认（confirm=True）。", code="confirm-required")
        record = self.records[work_id]
        record["version"] = int(record.get("version") or 1) + 1
        record["visibility"] = "public"
        record["status"] = "published"
        if work_id not in self.public:
            self.public.append(work_id)
        return {"work_id": work_id, "version": record["version"], "published": True, "public": True, "work": copy.deepcopy(record), "public_entry": {}, "snapshot": {}}


class FakeInteractive:
    def __init__(self):
        self.works: dict[str, dict] = {}
        self.stage: dict[str, dict[str, bytes]] = {}
        self.calls: list[tuple] = []
        self.releases: dict[str, dict[int, dict]] = {}
        self.public_versions: dict[str, int] = {}

    @staticmethod
    def _state_dir(base, wid) -> Path:
        return Path(base) / ".studio-state" / "creation" / "interactive" / wid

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

    def get_work(self, base, wid):
        record = self.works.get(wid)
        if record is None:
            raise CreationError(f"交互作品不存在：{wid}", code="work-not-found", status=404)
        return {"work": copy.deepcopy(record), "report": self.preflight(base, wid), "assets": [], "releases": []}

    def preflight(self, base, wid):
        files = self.stage.get(wid, {})
        assets = [{"path": rel, "size": len(data), "kind": "html" if rel.endswith(".html") else "js"} for rel, data in sorted(files.items())]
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
        selected = list(public_assets or [])
        if not selected or "index.html" not in selected:
            raise CreationError("public_assets 必须包含入口 HTML。", code="public-assets-required")
        files = self.stage.get(wid, {})
        unknown = [rel for rel in selected if rel not in files]
        if unknown:
            raise CreationError("public_assets 含未知资源：" + "、".join(unknown), code="bad-public-assets")
        pub = Path(base) / "static" / "interactive" / wid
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
            "published_at": "2027-01-03T09:01:00+08:00",
        }

    def rollback(self, base, wid, version, *, confirm=False):
        self.calls.append(("rollback", wid, version, confirm))
        if confirm is not True:
            raise CreationError("回滚需要显式确认。", code="confirm-required")
        number = int(version)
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
        return {"work_id": wid, "version": number, "public_dir": f"static/interactive/{wid}", "entry_url": f"/static/interactive/{wid}/index.html", "files": out, "total_bytes": 0, "published_at": "2027-01-03T09:01:00+08:00", "rolled_back_at": "2027-01-03T09:02:00+08:00"}

    def remove_public(self, base, wid):
        self.calls.append(("remove_public", wid))
        pub = Path(base) / "static" / "interactive" / wid
        removed = pub.exists()
        if removed:
            shutil.rmtree(pub)
        return {"work_id": wid, "removed": removed, "public_dir": f"static/interactive/{wid}", "removed_at": "2027-01-03T09:02:00+08:00"}


class ScheduleBase(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = make_base(self.tmp)
        self.reg = FakeRegistry()
        self.inter = FakeInteractive()
        self._p1 = mock.patch.object(platform_schedule, "_module", side_effect=self._load)
        self._p2 = mock.patch.object(platform_ops, "_module", side_effect=self._load)
        self._p1.start()
        self._p2.start()
        self.addCleanup(self._p1.stop)
        self.addCleanup(self._p2.stop)

    def _load(self, name):
        if name == "works_registry":
            return self.reg
        if name == "interactive":
            return self.inter
        raise CreationError(f"所需模块 {name} 尚未就绪（排期只允许本地发布，不应加载该模块）", code="module-missing", status=503)

    @property
    def queue_path(self) -> Path:
        return self.base / ".studio-state" / "creation" / "schedule" / "queue.json"

    def queue_json(self) -> dict:
        return json.loads(self.queue_path.read_text(encoding="utf-8"))

    def make_draft(self, **overrides) -> dict:
        return creation_drafts.create_draft(self.base, draft_payload(**overrides))

    def add(self, target_type="draft", target_id=None, due=DUE, now=NOW, **kwargs) -> dict:
        return platform_schedule.add_task(self.base, target_type=target_type, target_id=target_id, due=due, now=now, **kwargs)


class AddTaskTests(ScheduleBase):
    def test_add_task_persists_and_lists(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        self.assertEqual(task["target_type"], "draft")
        self.assertEqual(task["target_id"], draft["id"])
        self.assertEqual(task["status"], "waiting")
        self.assertEqual(task["due"], DUE)
        self.assertEqual(task["title"], "排期文章")
        self.assertEqual(task["version"], 1)
        self.assertEqual(len(task["content_hash"]), 64)
        self.assertEqual(task["attempts"], 0)
        self.assertTrue(task["id"].startswith("s-"))
        self.assertTrue(self.queue_path.is_file())
        raw = self.queue_json()
        self.assertEqual(raw["format"], "edward-notes-schedule")
        self.assertEqual(raw["version"], 1)
        self.assertEqual(len(raw["tasks"]), 1)
        self.assertEqual(raw["tasks"][0]["id"], task["id"])
        rows = platform_schedule.list_tasks(self.base)
        self.assertEqual([row["id"] for row in rows], [task["id"]])
        # Nothing was published just by scheduling.
        self.assertEqual(list((self.base / "posts").glob("*.md")), [])
        self.assertFalse((self.base / "works.json").exists())

    def test_list_tasks_sorted_by_due(self):
        a = self.make_draft(title="排期甲", slug="jia")
        b = self.make_draft(title="排期乙", slug="yi")
        late = self.add(target_id=a["id"], due="2027-01-03T10:00")
        early = self.add(target_id=b["id"], due="2027-01-03T09:00")
        rows = platform_schedule.list_tasks(self.base)
        self.assertEqual([row["id"] for row in rows], [early["id"], late["id"]])

    def test_add_task_rejects_past_now_and_bad_due(self):
        draft = self.make_draft()
        for due in ("2027-01-03T07:59", DUE.replace("09:00", "08:00"), "2027-01-02T23:59"):
            with self.assertRaises(ScheduleError) as ctx:
                self.add(target_id=draft["id"], due=due)
            self.assertEqual(ctx.exception.code, "due-not-future")
        for due in ("", "2027/01/03 09:00", "2027-01-03", "tomorrow", "2027-13-40T09:00", "2027-01-03T25:00"):
            with self.assertRaises(ScheduleError) as ctx:
                self.add(target_id=draft["id"], due=due)
            self.assertEqual(ctx.exception.code, "bad-due")
        self.assertEqual(platform_schedule.list_tasks(self.base), [])

    def test_add_task_accepts_seconds_and_space_separator(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"], due="2027-01-03 09:30:15")
        self.assertEqual(task["due"], "2027-01-03T09:30")
        self.assertEqual(task["due_iso"], "2027-01-03T09:30:15+08:00")

    def test_add_task_rejects_unknown_target_type_and_missing_targets(self):
        draft = self.make_draft()
        with self.assertRaises(ScheduleError) as ctx:
            self.add(target_type="post", target_id=draft["id"])
        self.assertEqual(ctx.exception.code, "bad-target-type")
        with self.assertRaises(ScheduleError) as ctx:
            self.add(target_id="d-missing000000")
        self.assertEqual(ctx.exception.code, "draft-not-found")
        with self.assertRaises(ScheduleError) as ctx:
            self.add(target_type="work", target_id="no-such-work")
        self.assertEqual(ctx.exception.code, "work-not-found")
        self.assertEqual(platform_schedule.list_tasks(self.base), [])

    def test_add_task_rejects_unpublishable_target(self):
        draft = creation_drafts.create_draft(self.base, draft_payload(content="", content_en="", title="空排期草稿"))
        with self.assertRaises(ScheduleError) as ctx:
            self.add(target_id=draft["id"])
        self.assertEqual(ctx.exception.code, "check-failed")
        self.assertIn("正文为空", ctx.exception.message)
        self.assertEqual(platform_schedule.list_tasks(self.base), [])

    def test_add_task_rejects_duplicate_active_target(self):
        draft = self.make_draft()
        first = self.add(target_id=draft["id"])
        with self.assertRaises(ScheduleError) as ctx:
            self.add(target_id=draft["id"], due="2027-01-03T11:00")
        self.assertEqual(ctx.exception.code, "task-exists")
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(len(platform_schedule.list_tasks(self.base)), 1)
        # Cancelling frees the target again.
        platform_schedule.cancel_task(self.base, first["id"], confirm=True, now=NOW)
        second = self.add(target_id=draft["id"])
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(len(platform_schedule.list_tasks(self.base)), 2)

    def test_work_and_interactive_targets_record_their_fingerprint(self):
        self.reg.records["w1"] = work_record()
        work_task = self.add(target_type="work", target_id="w1")
        self.assertEqual(work_task["kind"], "photography")
        self.assertEqual(work_task["title"], "排期作品")
        self.assertEqual(work_task["version"], 1)
        self.assertEqual(len(work_task["content_hash"]), 64)
        self.inter.add_work(self.base, "glade-demo")
        inter_task = self.add(target_type="interactive", target_id="glade-demo")
        self.assertEqual(inter_task["kind"], "interactive")
        self.assertEqual(inter_task["title"], "林间空地")
        self.assertIsNone(inter_task["public_assets"])
        # No publish happened at schedule time.
        self.assertEqual(self.reg.calls, [])
        self.assertEqual(self.inter.calls, [])

    def test_interactive_public_assets_selection_is_validated(self):
        self.inter.add_work(self.base, "glade-demo")
        with self.assertRaises(ScheduleError) as ctx:
            self.add(target_type="interactive", target_id="glade-demo", public_assets=["index.html", "evil.txt"])
        self.assertEqual(ctx.exception.code, "bad-public-assets")
        with self.assertRaises(ScheduleError) as ctx:
            self.add(target_type="interactive", target_id="glade-demo", public_assets=[])
        self.assertEqual(ctx.exception.code, "public-assets-required")
        task = self.add(target_type="interactive", target_id="glade-demo", public_assets=["index.html"])
        self.assertEqual(task["public_assets"], ["index.html"])


class CancelTaskTests(ScheduleBase):
    def test_cancel_requires_confirm_and_marks_cancelled(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        with self.assertRaises(ScheduleError) as ctx:
            platform_schedule.cancel_task(self.base, task["id"])
        self.assertEqual(ctx.exception.code, "confirm-required")
        cancelled = platform_schedule.cancel_task(self.base, task["id"], confirm=True, now=NOW)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["cancelled_at"], NOW)
        with self.assertRaises(ScheduleError) as ctx:
            platform_schedule.cancel_task(self.base, task["id"], confirm=True, now=NOW)
        self.assertEqual(ctx.exception.code, "task-closed")
        with self.assertRaises(ScheduleError) as ctx:
            platform_schedule.cancel_task(self.base, "s-missing", confirm=True)
        self.assertEqual(ctx.exception.code, "task-not-found")
        # Cancelled tasks never run.
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(result["processed"], [])
        self.assertEqual(list((self.base / "posts").glob("*.md")), [])

    def test_cancel_paused_task_allows_rescheduling(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        creation_drafts.save_draft(self.base, draft["id"], {"content": "改过的正文。"})
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(result["processed"][0]["status"], "paused")
        with self.assertRaises(ScheduleError) as ctx:
            self.add(target_id=draft["id"])
        self.assertEqual(ctx.exception.code, "task-exists")
        platform_schedule.cancel_task(self.base, task["id"], confirm=True, now=AT_DUE)
        again = self.add(target_id=draft["id"], now=AT_DUE, due="2027-01-03T10:00")
        self.assertEqual(again["status"], "waiting")


class TickTests(ScheduleBase):
    def test_tick_before_due_does_nothing(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        result = platform_schedule.tick(self.base, now="2027-01-03T08:59:59+08:00")
        self.assertEqual(result["processed"], [])
        self.assertEqual(result["queue"][0]["status"], "waiting")
        self.assertEqual(result["queue"][0]["id"], task["id"])
        self.assertEqual(list((self.base / "posts").glob("*.md")), [])
        self.assertTrue(result["local_only"])
        self.assertIn("不 push", result["note"])
        self.assertIn("本地", result["note"])

    def test_tick_publishes_due_draft_locally(self):
        draft = self.make_draft(
            content="到期自动发布的正文。\n\n![图](assets/pic.png)",
            assets={"pic.png": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="},
        )
        task = self.add(target_id=draft["id"])
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(len(result["processed"]), 1)
        entry = result["processed"][0]
        self.assertEqual(entry["task_id"], task["id"])
        self.assertEqual(entry["status"], "done")
        self.assertEqual(entry["result"]["post_slug"], "排期文章")
        self.assertEqual(entry["result"]["path"], "posts/2027-01-03-排期文章.md")
        self.assertTrue(entry["result"]["version_id"])
        post = self.base / "posts" / "2027-01-03-排期文章.md"
        self.assertTrue(post.is_file())
        text = post.read_text(encoding="utf-8")
        self.assertIn("到期自动发布的正文。", text)
        self.assertIn("Body published when due.", text)
        self.assertIn("images/upload-", text)
        self.assertEqual(len(list((self.base / "static" / "images").glob("upload-*.png"))), 1)
        stored = platform_schedule.list_tasks(self.base)[0]
        self.assertEqual(stored["status"], "done")
        self.assertEqual(stored["processed_at"], AT_DUE)
        self.assertEqual(stored["attempts"], 1)
        self.assertEqual(stored["result"]["post_slug"], "排期文章")
        self.assertEqual(stored["last_error"], "")
        # Draft records its publication; nothing else was published.
        self.assertEqual(creation_drafts.get_draft(self.base, draft["id"])["published"]["path"], "posts/2027-01-03-排期文章.md")
        self.assertFalse((self.base / "works.json").exists())
        self.assertEqual(self.reg.calls, [])
        self.assertEqual(self.inter.calls, [])
        self.assertTrue(result["local_only"])

    def test_tick_is_idempotent(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        first = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(first["processed"][0]["status"], "done")
        post = self.base / "posts" / "2027-01-03-排期文章.md"
        before = post.read_bytes()
        second = platform_schedule.tick(self.base, now="2027-01-03T09:30:00+08:00")
        self.assertEqual(second["processed"], [])
        self.assertEqual(post.read_bytes(), before)
        self.assertEqual(len(creation_drafts.list_post_versions(self.base, "排期文章")), 1)
        third = platform_schedule.tick(self.base, now="2027-01-03T12:00:00+08:00")
        self.assertEqual(third["processed"], [])
        self.assertEqual(platform_schedule.list_tasks(self.base)[0]["id"], task["id"])
        self.assertEqual(platform_schedule.list_tasks(self.base)[0]["attempts"], 1)

    def test_missed_tasks_are_caught_up_after_restart(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        # Simulate a fresh process: nothing is cached in memory, state is on disk.
        self.assertEqual(self.queue_json()["tasks"][0]["status"], "waiting")
        self.assertTrue(self.queue_path.is_file())
        result = platform_schedule.tick(self.base, now="2027-01-03T12:30:00+08:00")
        self.assertEqual([entry["task_id"] for entry in result["processed"]], [task["id"]])
        self.assertEqual(result["processed"][0]["status"], "done")
        self.assertTrue((self.base / "posts" / "2027-01-03-排期文章.md").is_file())
        self.assertEqual(result["queue"][0]["status"], "done")

    def test_content_change_pauses_task(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        creation_drafts.save_draft(self.base, draft["id"], {"content": "排期之后又改过的正文。"})
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(len(result["processed"]), 1)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "paused")
        self.assertIn("变化", entry["reason"])
        self.assertEqual(list((self.base / "posts").glob("*.md")), [])
        stored = platform_schedule.list_tasks(self.base)[0]
        self.assertEqual(stored["status"], "paused")
        self.assertIn("变化", stored["last_error"])
        self.assertEqual(stored["attempts"], 1)
        # Paused tasks are not retried automatically.
        again = platform_schedule.tick(self.base, now="2027-01-03T10:00:00+08:00")
        self.assertEqual(again["processed"], [])
        self.assertEqual(list((self.base / "posts").glob("*.md")), [])

    def test_publish_failure_pauses_task_without_overwriting(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        existing = self.base / "posts" / "2027-01-03-排期文章.md"
        existing.write_text("另一篇同 slug 的文章，不能被覆盖。", encoding="utf-8")
        result = platform_schedule.tick(self.base, now=AT_DUE)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "paused")
        self.assertIn("已存在", entry["reason"])
        self.assertEqual(existing.read_text(encoding="utf-8"), "另一篇同 slug 的文章，不能被覆盖。")
        stored = platform_schedule.list_tasks(self.base)[0]
        self.assertEqual(stored["status"], "paused")
        self.assertEqual(stored["id"], task["id"])
        self.assertEqual(stored["last_error"], entry["reason"])

    def test_stale_running_task_is_paused_not_retried(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        raw = self.queue_json()
        raw["tasks"][0]["status"] = "running"
        self.queue_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(len(result["processed"]), 1)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "paused")
        self.assertIn("中断", entry["reason"])
        self.assertEqual(result["queue"][0]["status"], "paused")
        self.assertEqual(list((self.base / "posts").glob("*.md")), [])
        self.assertEqual(platform_schedule.list_tasks(self.base)[0]["id"], task["id"])
        again = platform_schedule.tick(self.base, now="2027-01-03T10:00:00+08:00")
        self.assertEqual(again["processed"], [])

    def test_multiple_due_tasks_and_future_tasks(self):
        first = self.make_draft(title="排期甲", slug="jia")
        second = self.make_draft(title="排期乙", slug="yi")
        third = self.make_draft(title="排期丙", slug="bing")
        t1 = self.add(target_id=first["id"], due="2027-01-03T09:00")
        t2 = self.add(target_id=second["id"], due="2027-01-03T09:30")
        t3 = self.add(target_id=third["id"], due="2027-01-03T11:00")
        result = platform_schedule.tick(self.base, now="2027-01-03T09:05:00+08:00")
        self.assertEqual([entry["task_id"] for entry in result["processed"]], [t1["id"]])
        statuses = {row["id"]: row["status"] for row in result["queue"]}
        self.assertEqual(statuses, {t1["id"]: "done", t2["id"]: "waiting", t3["id"]: "waiting"})
        result = platform_schedule.tick(self.base, now="2027-01-03T10:00:00+08:00")
        self.assertEqual([entry["task_id"] for entry in result["processed"]], [t2["id"]])
        self.assertFalse((self.base / "posts" / "2027-01-03-排期丙.md").exists())
        result = platform_schedule.tick(self.base, now="2027-01-03T11:00:00+08:00")
        self.assertEqual([entry["task_id"] for entry in result["processed"]], [t3["id"]])
        self.assertEqual(sorted(path.name for path in (self.base / "posts").glob("*.md")), ["2027-01-03-bing.md", "2027-01-03-jia.md", "2027-01-03-yi.md"])

    def test_draft_target_deleted_before_due_pauses(self):
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        creation_drafts.delete_draft(self.base, draft["id"], confirm=True)
        result = platform_schedule.tick(self.base, now=AT_DUE)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "paused")
        self.assertIn("不存在", entry["reason"])
        self.assertEqual(platform_schedule.list_tasks(self.base)[0]["id"], task["id"])


class WorkTargetTests(ScheduleBase):
    def test_work_target_publishes_locally_via_platform_ops(self):
        self.reg.records["w1"] = work_record()
        task = self.add(target_type="work", target_id="w1")
        result = platform_schedule.tick(self.base, now=AT_DUE)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "done")
        self.assertEqual(entry["result"]["work_id"], "w1")
        self.assertEqual(entry["result"]["version"], 2)
        self.assertEqual(self.reg.calls, [("publish_work", "w1", True)])
        self.assertEqual(self.inter.calls, [])
        self.assertEqual(self.reg.public, ["w1"])
        stored = platform_schedule.list_tasks(self.base)[0]
        self.assertEqual(stored["id"], task["id"])
        self.assertEqual(stored["status"], "done")
        self.assertEqual(stored["result"]["version"], 2)

    def test_work_content_change_pauses(self):
        self.reg.records["w1"] = work_record()
        self.add(target_type="work", target_id="w1")
        self.reg.records["w1"]["title"] = "改名后的作品"
        result = platform_schedule.tick(self.base, now=AT_DUE)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "paused")
        self.assertIn("变化", entry["reason"])
        self.assertEqual(self.reg.calls, [])
        self.assertEqual(self.reg.public, [])

    def test_work_deleted_before_due_pauses(self):
        self.reg.records["w1"] = work_record()
        self.add(target_type="work", target_id="w1")
        del self.reg.records["w1"]
        result = platform_schedule.tick(self.base, now=AT_DUE)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "paused")
        self.assertIn("不存在", entry["reason"])
        self.assertEqual(self.reg.calls, [])

    def test_interactive_target_publishes_assets_and_metadata(self):
        self.inter.add_work(self.base, "glade-demo")
        task = self.add(target_type="interactive", target_id="glade-demo")
        self.assertEqual(task["kind"], "interactive")
        result = platform_schedule.tick(self.base, now=AT_DUE)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "done")
        self.assertEqual(entry["result"]["work_id"], "glade-demo")
        self.assertEqual(entry["result"]["entry_url"], "/static/interactive/glade-demo/index.html")
        self.assertEqual(entry["result"]["interactive_version"], 1)
        self.assertEqual(entry["result"]["public_assets"], ["app.js", "index.html"])
        self.assertEqual(self.inter.calls[0], ("publish", "glade-demo", True, ["app.js", "index.html"]))
        self.assertEqual(self.reg.calls, [("save_work", "glade-demo"), ("publish_work", "glade-demo", True)])
        pub = self.base / "static" / "interactive" / "glade-demo"
        self.assertTrue((pub / "index.html").is_file())
        self.assertTrue((pub / "app.js").is_file())
        self.assertEqual(self.reg.records["glade-demo"]["interactive"]["version"], 1)
        self.assertEqual(self.reg.public, ["glade-demo"])

    def test_interactive_target_respects_explicit_public_assets(self):
        self.inter.add_work(self.base, "glade-demo")
        self.add(target_type="interactive", target_id="glade-demo", public_assets=["index.html"])
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(result["processed"][0]["status"], "done")
        self.assertEqual(self.inter.calls[0][3], ["index.html"])
        pub = self.base / "static" / "interactive" / "glade-demo"
        self.assertTrue((pub / "index.html").is_file())
        self.assertFalse((pub / "app.js").exists())

    def test_interactive_target_change_pauses(self):
        self.inter.add_work(self.base, "glade-demo")
        self.add(target_type="interactive", target_id="glade-demo")
        # Re-importing / editing the staged interactive files changes the hash.
        staged = self.base / ".studio-state" / "creation" / "interactive" / "glade-demo" / "work" / "app.js"
        staged.write_bytes(b"console.log('changed');")
        result = platform_schedule.tick(self.base, now=AT_DUE)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "paused")
        self.assertIn("变化", entry["reason"])
        self.assertEqual(self.inter.calls, [])
        self.assertEqual(self.reg.calls, [])

    def test_interactive_publish_failure_pauses_with_reason(self):
        self.inter.add_work(self.base, "glade-demo")

        def boom(base, wid, *, confirm=False, public_assets=None, version=None):
            raise CreationError("模拟交互发布失败", code="publish-failed", status=500)

        self.inter.publish = boom  # type: ignore[method-assign]
        self.add(target_type="interactive", target_id="glade-demo")
        result = platform_schedule.tick(self.base, now=AT_DUE)
        entry = result["processed"][0]
        self.assertEqual(entry["status"], "paused")
        self.assertIn("模拟交互发布失败", entry["reason"])
        self.assertEqual(self.reg.public, [])


class QueueRobustnessTests(ScheduleBase):
    def test_corrupt_queue_degrades_and_recovers(self):
        self.queue_path.parent.mkdir(parents=True, exist_ok=True)
        self.queue_path.write_text("{not valid json", encoding="utf-8")
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(result["processed"], [])
        self.assertEqual(result["queue"], [])
        self.assertIn("损坏", result["warning"])
        self.assertEqual(platform_schedule.list_tasks(self.base), [])
        corrupt = sorted(self.queue_path.parent.glob("queue.corrupt-*.json"))
        self.assertEqual(len(corrupt), 1)
        self.assertEqual(corrupt[0].read_text(encoding="utf-8"), "{not valid json")
        # The queue file is rewritten as a clean, empty queue.
        self.assertEqual(self.queue_json()["tasks"], [])
        # The queue is usable again.
        draft = self.make_draft()
        task = self.add(target_id=draft["id"])
        self.assertEqual(len(platform_schedule.list_tasks(self.base)), 1)
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(result["processed"][0]["status"], "done")
        self.assertEqual(result["queue"][0]["id"], task["id"])

    def test_invalid_task_entries_are_skipped(self):
        self.queue_path.parent.mkdir(parents=True, exist_ok=True)
        raw = {
            "format": "edward-notes-schedule",
            "version": 1,
            "tasks": [
                {"id": "s-broken"},
                "not a dict",
                {"id": "s-badtype", "target_type": "post", "target_id": "x", "due": DUE, "status": "waiting"},
                {"id": "s-baddue", "target_type": "draft", "target_id": "x", "due": "nope", "status": "waiting"},
            ],
        }
        self.queue_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(platform_schedule.list_tasks(self.base), [])
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(result["processed"], [])
        self.assertIn("已忽略 4 条", result["warning"])
        self.assertEqual(json.loads(self.queue_path.read_text(encoding="utf-8"))["tasks"], [])

    def test_queue_writes_are_atomic_and_locked(self):
        drafts = [self.make_draft(title=f"并发排期{i}", slug=f"concurrent-{i}") for i in range(6)]

        def add_one(index: int):
            return platform_schedule.add_task(
                self.base,
                target_type="draft",
                target_id=drafts[index]["id"],
                due=f"2027-01-03T{9 + index:02d}:00",
                now=NOW,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            tasks = list(pool.map(add_one, range(6)))
        self.assertEqual(len({task["id"] for task in tasks}), 6)
        rows = platform_schedule.list_tasks(self.base)
        self.assertEqual({row["id"] for row in rows}, {task["id"] for task in tasks})
        raw = self.queue_json()
        self.assertEqual(len(raw["tasks"]), 6)
        self.assertEqual([row["due"] for row in rows], [f"2027-01-03T{9 + index:02d}:00" for index in range(6)])
        # Only the queue, its lock file and the corrupt backups live in schedule/.
        names = sorted(path.name for path in self.queue_path.parent.iterdir())
        self.assertEqual(names, ["queue.json", "queue.lock"])
        self.assertFalse(any(name.endswith(".tmp") for name in names))

    def test_tick_handles_concurrent_calls_without_double_publish(self):
        draft = self.make_draft()
        self.add(target_id=draft["id"])

        def run(_index: int):
            return platform_schedule.tick(self.base, now=AT_DUE)

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(run, range(4)))
        done = [entry for result in results for entry in result["processed"] if entry["status"] == "done"]
        self.assertEqual(len(done), 1)
        self.assertEqual(len(creation_drafts.list_post_versions(self.base, "排期文章")), 1)
        self.assertEqual(len(list((self.base / "posts").glob("*.md"))), 1)


class ScheduleSafetyTests(ScheduleBase):
    def test_source_never_imports_push_or_git_modules(self):
        source = (REPO_ROOT / "platform_schedule.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "import publisher", "import desk", "import requests", "urllib.request", "os.system", "import git"):
            self.assertNotIn(forbidden, source)
        self.assertNotIn("publisher", source)
        self.assertNotIn("desk", source)

    def test_ops_source_never_runs_git_or_network(self):
        source = (REPO_ROOT / "platform_ops.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "import requests", "urllib.request", "import socket", "import publisher", "import desk", "os.system"):
            self.assertNotIn(forbidden, source)

    def test_tick_result_documents_runtime_limits(self):
        draft = self.make_draft()
        self.add(target_id=draft["id"])
        result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertTrue(result["local_only"])
        self.assertIn("仅在本机 Studio 运行时执行", result["note"])
        self.assertIn("关机或退出期间不会执行", result["note"])
        self.assertIn("不 deploy", result["note"])
        self.assertIn("不推送生产", result["note"])

    def test_helpers_never_call_external_commands(self):
        # A due task only calls creation_drafts.publish_draft / platform_ops.publish_work;
        # patching those proves tick needs nothing else.
        draft = self.make_draft()
        self.add(target_id=draft["id"])
        with mock.patch.object(platform_schedule, "_publish_target", return_value={"post_slug": "stub", "path": "posts/stub.md", "files": [{"path": "posts/stub.md"}]}) as publisher_mock:
            result = platform_schedule.tick(self.base, now=AT_DUE)
        self.assertEqual(publisher_mock.call_count, 1)
        self.assertEqual(result["processed"][0]["status"], "done")
        self.assertEqual(result["processed"][0]["result"], {"post_slug": "stub", "path": "posts/stub.md", "file_count": 1})
        self.assertFalse((self.base / "posts" / "2027-01-03-排期文章.md").exists())


if __name__ == "__main__":
    unittest.main()
