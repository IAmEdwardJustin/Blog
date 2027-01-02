"""Safe, local-only scheduled publishing for the Studio.

The queue is persisted at ``<base>/.studio-state/creation/schedule/queue.json``
and written atomically under a process-wide thread lock plus an OS file lock, so
concurrent Studio requests (and multiple Studio processes) cannot corrupt it.

**What a due task does** — and only this:

* ``draft``  → :func:`creation_drafts.publish_draft` (writes ``posts/`` + public
  images + a release snapshot);
* ``work`` / ``interactive`` → :func:`platform_ops.publish_work` (writes
  ``works.json``; interactive works also copy their explicitly selected public
  assets to ``static/interactive/<id>/``).

It never commits, pushes, deploys or contacts any remote service.  Production
is only updated later by the author's normal publish workflow.

**When it runs** — only while the local Studio process is running and its
scheduler calls :func:`tick`.  If the computer is off or Studio is not running,
nothing executes at the due time; the next Studio start processes the overdue
tasks (a catch-up local publish).  Content is re-hashed before publishing: if
the draft or work changed after it was scheduled, the task is *paused* instead
of publishing unexpected content.  Tasks are idempotent: a ``done`` /
``cancelled`` / ``paused`` task is never executed again.  A task left in
``running`` by a crash is paused on the next tick (never retried blindly).
"""

from __future__ import annotations

import contextlib
import copy
import importlib
import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

import creation_common as common
import creation_drafts
import platform_ops
from creation_common import CreationError

__all__ = [
    "ScheduleError",
    "add_task",
    "list_tasks",
    "cancel_task",
    "tick",
    "QUEUE_STATUSES",
]

QUEUE_STATUSES = ("waiting", "running", "done", "paused", "cancelled")
TARGET_TYPES = ("draft", "work", "interactive")
_ACTIVE_STATUSES = {"waiting", "running", "paused"}
_CLOSED_STATUSES = {"done", "cancelled"}

_LOCAL_NOTE = (
    "仅在本机 Studio 运行时执行本地发布；不 push、不 deploy、不推送生产。"
    "关机或退出期间不会执行，下次启动后由 tick 补发到期任务。"
)

_LOCK = threading.RLock()
_DUE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::(\d{2}))?$")


class ScheduleError(CreationError):
    """A user-facing error for local scheduling."""

    def __init__(self, message: str, *, code: str = "schedule-error", status: int = 400):
        super().__init__(message, code=code, status=status)


# ---------------------------------------------------------------------------
# Lazy module access / time helpers
# ---------------------------------------------------------------------------


def _module(name: str):
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise ScheduleError(f"所需模块 {name} 尚未就绪：{exc}", code="module-missing", status=503) from exc


def _base(base) -> Path:
    return Path(base)


def _schedule_dir(base_path: Path) -> Path:
    return common.state_root(base_path) / "schedule"


def _queue_path(base_path: Path) -> Path:
    return _schedule_dir(base_path) / "queue.json"


def _now(now=None) -> datetime:
    """Resolve the injected ``now`` into an aware Beijing datetime."""

    if now is None:
        return common.beijing_now()
    dt: datetime | None = None
    if isinstance(now, datetime):
        dt = now
    elif isinstance(now, (int, float)) and not isinstance(now, bool):
        dt = datetime.fromtimestamp(float(now), common.BEIJING)
    else:
        text = str(now).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                try:
                    dt = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    dt = None
            if dt is None:
                raise ScheduleError(f"无法识别的时间参数：{now}", code="bad-now")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=common.BEIJING)
    return dt.astimezone(common.BEIJING)


def _parse_due(due) -> datetime:
    raw = str(due or "").strip()
    match = _DUE_RE.match(raw)
    if not match:
        raise ScheduleError("排期时间格式应为北京时间 YYYY-MM-DDTHH:MM（例如 2027-01-03T09:00）。", code="bad-due")
    date_part, hm, seconds = match.group(1), match.group(2), match.group(3) or "00"
    try:
        dt = datetime.strptime(f"{date_part}T{hm}:{seconds}", "%Y-%m-%dT%H:%M:%S")
    except ValueError as exc:
        raise ScheduleError(f"排期时间不是有效的北京时间：{raw}", code="bad-due") from exc
    return dt.replace(tzinfo=common.BEIJING)


# ---------------------------------------------------------------------------
# Locking
# ---------------------------------------------------------------------------


if os.name == "nt":  # pragma: no cover - platform specific

    def _acquire_file_lock(handle) -> None:
        import msvcrt

        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)

    def _release_file_lock(handle) -> None:
        import msvcrt

        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass

else:  # pragma: no cover - platform specific

    def _acquire_file_lock(handle) -> None:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)

    def _release_file_lock(handle) -> None:
        import fcntl

        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass


@contextlib.contextmanager
def _locked(base_path: Path):
    """Thread lock + advisory OS file lock around every queue read-modify-write."""

    directory = _schedule_dir(base_path)
    common.ensure_dir(directory)
    with _LOCK:
        lock_path = directory / "queue.lock"
        handle = open(lock_path, "a+b")
        acquired = False
        try:
            _acquire_file_lock(handle)
            acquired = True
            yield
        finally:
            if acquired:
                _release_file_lock(handle)
            try:
                handle.close()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Queue persistence
# ---------------------------------------------------------------------------


def _empty_queue() -> dict:
    return {"format": "edward-notes-schedule", "version": 1, "updated_at": "", "tasks": []}


def _quarantine(base_path: Path, path: Path) -> str:
    """Move a corrupt queue file aside so the Studio keeps working."""

    stamp = common.beijing_now().strftime("%Y%m%d-%H%M%S")
    target = path.parent / f"queue.corrupt-{stamp}.json"
    index = 2
    while target.exists():
        target = path.parent / f"queue.corrupt-{stamp}-{index}.json"
        index += 1
    try:
        os.replace(path, target)
        return target.name
    except OSError:
        return ""


def _normalize_task(item) -> dict | None:
    if not isinstance(item, dict):
        return None
    task_id = str(item.get("id") or "").strip()
    target_type = str(item.get("target_type") or "").strip().lower()
    target_id = str(item.get("target_id") or "").strip()
    status = str(item.get("status") or "").strip().lower()
    if not task_id or target_type not in TARGET_TYPES or not target_id or status not in QUEUE_STATUSES:
        return None
    due_ts = item.get("due_ts")
    try:
        due_ts = float(due_ts)
    except (TypeError, ValueError):
        due = str(item.get("due") or "").strip()
        try:
            due_ts = _parse_due(due).timestamp()
        except ScheduleError:
            return None
    if due_ts <= 0:
        return None
    assets = item.get("public_assets")
    if isinstance(assets, str):
        assets = [assets]
    elif isinstance(assets, (list, tuple)):
        assets = [str(entry) for entry in assets]
    else:
        assets = None
    task = {
        "id": task_id,
        "target_type": target_type,
        "target_id": target_id,
        "title": str(item.get("title") or ""),
        "kind": str(item.get("kind") or ""),
        "due": str(item.get("due") or ""),
        "due_iso": str(item.get("due_iso") or ""),
        "due_ts": due_ts,
        "created_at": str(item.get("created_at") or ""),
        "status": status,
        "content_hash": str(item.get("content_hash") or ""),
        "version": item.get("version", 0),
        "public_assets": assets,
        "attempts": int(item.get("attempts") or 0) if isinstance(item.get("attempts"), (int, float)) else 0,
        "last_error": str(item.get("last_error") or ""),
        "processed_at": str(item.get("processed_at") or ""),
        "started_at": str(item.get("started_at") or ""),
        "cancelled_at": str(item.get("cancelled_at") or ""),
        "updated_at": str(item.get("updated_at") or ""),
        "result": item.get("result") if isinstance(item.get("result"), dict) else None,
    }
    return task


def _read_queue(base_path: Path) -> tuple[dict, str]:
    """Return ``(queue, warning)``.  A corrupt file is quarantined, never raised."""

    path = _queue_path(base_path)
    empty = _empty_queue()
    try:
        if not path.is_file() or path.is_symlink():
            return empty, ""
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        name = _quarantine(base_path, path)
        hint = f"已备份为 {name}" if name else "隔离失败，已忽略"
        return empty, f"排期队列文件损坏，{hint}，当前按空队列处理；请重新添加排期。"
    tasks_raw = None
    if isinstance(raw, dict):
        tasks_raw = raw.get("tasks")
    elif isinstance(raw, list):
        tasks_raw = raw
    if not isinstance(tasks_raw, list):
        name = _quarantine(base_path, path)
        hint = f"已备份为 {name}" if name else "隔离失败，已忽略"
        return empty, f"排期队列结构异常，{hint}，当前按空队列处理；请重新添加排期。"
    tasks: list[dict] = []
    skipped = 0
    for item in tasks_raw:
        task = _normalize_task(item)
        if task is None:
            skipped += 1
            continue
        tasks.append(task)
    warning = f"已忽略 {skipped} 条无效的排期记录。" if skipped else ""
    updated_at = str(raw.get("updated_at") or "") if isinstance(raw, dict) else ""
    return {"format": "edward-notes-schedule", "version": 1, "updated_at": updated_at, "tasks": tasks}, warning


def _write_queue(base_path: Path, data: dict, *, now_iso: str = "") -> None:
    data["format"] = "edward-notes-schedule"
    data["version"] = 1
    data["updated_at"] = now_iso or common.now_iso()
    common.atomic_write_json(_queue_path(base_path), data)


def _sorted_tasks(tasks: list[dict]) -> list[dict]:
    return [copy.deepcopy(task) for task in sorted(tasks, key=lambda item: (float(item.get("due_ts") or 0), str(item.get("created_at") or ""), str(item.get("id") or "")))]


# ---------------------------------------------------------------------------
# Target fingerprints
# ---------------------------------------------------------------------------


def _interactive_state_hash(base_path: Path, work_id: str) -> str:
    """Hash the staged interactive files so re-imports are detected as changes."""

    root = common.state_root(base_path) / "interactive" / work_id
    if not root.is_dir() or root.is_symlink():
        return ""
    entries: list[list[str]] = []
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        dirnames[:] = sorted(name for name in dirnames if not (current_path / name).is_symlink())
        for filename in sorted(filenames):
            path = current_path / filename
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                rel = path.relative_to(root).as_posix()
                entries.append([rel, common.sha256_file(path)])
            except OSError:
                continue
    return common.sha256_bytes(json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _work_content_hash(base_path: Path, record: dict, kind: str) -> str:
    payload = {
        key: record.get(key)
        for key in (
            "id", "title", "title_en", "subtitle", "subtitle_en", "summary", "summary_en", "description",
            "description_en", "kind", "kind_label", "kind_label_en", "category", "tags", "tags_en", "series",
            "series_order", "date", "updated", "cover", "status", "version", "post", "related", "downloads",
            "interactive", "license", "credits", "language", "template", "page_html", "author", "epub", "meta",
        )
    }
    if kind == "interactive":
        payload["interactive_state"] = _interactive_state_hash(base_path, str(record.get("id") or ""))
    return common.sha256_bytes(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _target_info(base_path: Path, target_type: str, target_id: str) -> dict:
    """Return ``{"title","version","content_hash","kind"}`` for a schedule target."""

    tt = str(target_type or "").strip().lower()
    tid = str(target_id or "").strip()
    if tt == "draft":
        try:
            draft = creation_drafts.get_draft(base_path, tid)
        except CreationError as exc:
            raise ScheduleError(exc.message, code=exc.code or "target-missing", status=exc.status) from exc
        return {
            "target_type": "draft",
            "target_id": tid,
            "title": draft.get("title") or draft.get("title_en") or tid,
            "version": int(draft.get("version") or 1),
            "content_hash": creation_drafts.draft_content_hash(draft),
            "kind": "article",
        }
    if tt in {"work", "interactive"}:
        try:
            record = platform_ops._resolve_work(base_path, tid)
        except CreationError as exc:
            raise ScheduleError(exc.message, code=exc.code or "target-missing", status=exc.status) from exc
        kind = str(record.get("kind") or "article")
        return {
            "target_type": tt,
            "target_id": tid,
            "title": str(record.get("title") or record.get("title_en") or tid),
            "version": int(record.get("version") or 1),
            "content_hash": _work_content_hash(base_path, record, kind),
            "kind": kind,
        }
    raise ScheduleError(f"不支持的排期目标类型：{target_type}（可选 draft / work / interactive）。", code="bad-target-type")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def add_task(base, *, target_type, target_id, due, now=None, public_assets=None) -> dict:
    """Add a local scheduled publish task.

    ``due`` is Beijing time ``YYYY-MM-DDTHH:MM`` and must be in the future
    relative to ``now`` (defaults to the current Beijing time; tests inject it).
    The target must exist and pass the same checks as a manual publish; its
    content hash and version are recorded so edits after scheduling pause the
    task instead of publishing unexpected content.  A target that already has a
    waiting / running / paused task is rejected.
    """

    base_path = _base(base)
    now_dt = _now(now)
    now_text = now_dt.isoformat(timespec="seconds")
    tt = str(target_type or "").strip().lower()
    if tt not in TARGET_TYPES:
        raise ScheduleError(f"不支持的排期目标类型：{target_type}（可选 draft / work / interactive）。", code="bad-target-type")
    tid = str(target_id or "").strip()
    if not tid:
        raise ScheduleError("缺少排期目标标识。", code="bad-id")
    due_dt = _parse_due(due)
    if due_dt <= now_dt:
        raise ScheduleError(
            f"排期时间必须晚于当前北京时间（{now_dt.strftime('%Y-%m-%d %H:%M')}），当前填写的是 {due_dt.strftime('%Y-%m-%d %H:%M')}。",
            code="due-not-future",
        )

    info = _target_info(base_path, tt, tid)
    try:
        report = platform_ops.check_target(base_path, tt, tid)
    except CreationError as exc:
        raise ScheduleError(exc.message, code=exc.code or "check-failed", status=exc.status) from exc
    if not report.get("ok"):
        errors = [item for item in report.get("issues") or [] if item.get("level") == "error"]
        first = errors[0].get("message") if errors else "检查未通过"
        error = ScheduleError(f"排期目标未通过发布前检查（{len(errors)} 个错误）：{first}", code="check-failed", status=422)
        error.report = report
        raise error

    assets: list[str] | None = None
    if public_assets is not None:
        if isinstance(public_assets, str):
            raw_assets = [public_assets]
        elif isinstance(public_assets, (list, tuple, set)):
            raw_assets = [str(item) for item in public_assets]
        else:
            raise ScheduleError("public_assets 应为资源相对路径列表。", code="bad-public-assets")
        assets = common.dedupe(raw_assets)
        if not assets:
            raise ScheduleError("public_assets 不能为空；发布交互作品至少需要公开入口 HTML。", code="public-assets-required")
        available = [str(item.get("path")) for item in (report.get("assets") or []) if isinstance(item, dict) and item.get("path")]
        if available:
            unknown = [item for item in assets if item not in available]
            if unknown:
                raise ScheduleError("public_assets 包含预检报告之外的资源：" + "、".join(unknown[:5]), code="bad-public-assets")

    with _locked(base_path):
        data, _warning = _read_queue(base_path)
        tasks = data["tasks"]
        for existing in tasks:
            if existing["target_type"] == tt and existing["target_id"] == tid and existing["status"] in _ACTIVE_STATUSES:
                raise ScheduleError(
                    f"该目标已有排期任务（状态：{existing['status']}，时间：{existing.get('due') or existing.get('due_iso')}）；请先取消已有任务或等待其完成。",
                    code="task-exists",
                    status=409,
                )
        task = {
            "id": common.new_id("s-"),
            "target_type": tt,
            "target_id": tid,
            "title": info["title"],
            "kind": info["kind"],
            "due": due_dt.strftime("%Y-%m-%dT%H:%M"),
            "due_iso": due_dt.isoformat(timespec="seconds"),
            "due_ts": due_dt.timestamp(),
            "created_at": now_text,
            "status": "waiting",
            "content_hash": info["content_hash"],
            "version": info["version"],
            "public_assets": assets,
            "attempts": 0,
            "last_error": "",
            "processed_at": "",
            "started_at": "",
            "cancelled_at": "",
            "updated_at": now_text,
            "result": None,
        }
        tasks.append(task)
        _write_queue(base_path, data, now_iso=now_text)
        return copy.deepcopy(task)


def list_tasks(base) -> list[dict]:
    """List scheduled tasks ordered by due time (empty list for a corrupt queue)."""

    base_path = _base(base)
    with _locked(base_path):
        data, _warning = _read_queue(base_path)
        return _sorted_tasks(data["tasks"])


def cancel_task(base, task_id, *, confirm=False, now=None) -> dict:
    """Cancel a waiting or paused task (explicit confirmation required)."""

    if confirm is not True:
        raise ScheduleError("取消排期需要显式确认（confirm=True）。", code="confirm-required")
    base_path = _base(base)
    tid = str(task_id or "").strip()
    if not tid:
        raise ScheduleError("缺少排期任务标识。", code="bad-id")
    now_text = _now(now).isoformat(timespec="seconds")
    with _locked(base_path):
        data, _warning = _read_queue(base_path)
        tasks = data["tasks"]
        target = next((task for task in tasks if task["id"] == tid), None)
        if target is None:
            raise ScheduleError(f"排期任务不存在：{tid}", code="task-not-found", status=404)
        if target["status"] in _CLOSED_STATUSES:
            raise ScheduleError(f"该排期任务已结束（{target['status']}），无需取消。", code="task-closed", status=409)
        target["status"] = "cancelled"
        target["cancelled_at"] = now_text
        target["updated_at"] = now_text
        _write_queue(base_path, data, now_iso=now_text)
        return copy.deepcopy(target)


def _summarize_result(result) -> dict:
    if not isinstance(result, dict):
        return {}
    summary: dict = {}
    for key in ("post_slug", "path", "url", "version_id", "updated", "published_at", "work_id", "version", "interactive_version", "public_assets"):
        if key in result:
            summary[key] = result[key]
    files = result.get("files")
    if isinstance(files, list):
        summary["file_count"] = len(files)
    inter = result.get("interactive")
    if isinstance(inter, dict):
        if inter.get("entry_url"):
            summary["entry_url"] = inter["entry_url"]
        if inter.get("version") is not None:
            summary["interactive_version"] = inter["version"]
        if "total_bytes" in inter:
            summary["total_bytes"] = inter["total_bytes"]
    return summary


def _publish_target(base_path: Path, task: dict) -> dict:
    """Perform the local publish for one due task.  Never pushes or deploys."""

    tt = task["target_type"]
    tid = task["target_id"]
    if tt == "draft":
        return creation_drafts.publish_draft(base_path, tid, confirm=True)
    return platform_ops.publish_work(base_path, tid, confirm=True, public_assets=task.get("public_assets"))


def tick(base, *, now=None) -> dict:
    """Process due tasks.  Safe to call repeatedly and after a restart.

    * Due ``waiting`` tasks are published locally (draft → ``publish_draft``;
      work / interactive → ``publish_work(confirm=True)``).
    * Content is re-hashed first; a changed target is paused with an explanation.
    * Publish errors pause the task (no blind retries).
    * A ``running`` task left behind by an interrupted process is paused.
    * Returns ``{"processed": [...], "queue": [...], ...}``.
    """

    base_path = _base(base)
    now_dt = _now(now)
    now_text = now_dt.isoformat(timespec="seconds")
    now_ts = now_dt.timestamp()
    processed: list[dict] = []

    with _locked(base_path):
        data, warning = _read_queue(base_path)
        tasks = data["tasks"]
        # A warning means the on-disk queue was corrupt or contained invalid
        # entries; rewriting it at the end leaves a clean, sanitised queue.
        dirty = bool(warning)

        # A task still marked "running" at the start of tick means the previous
        # process died mid-publish (the locks guarantee no live writer).  Never
        # retry blindly: pause it and let the author verify the target.
        for task in tasks:
            if task["status"] == "running":
                task["status"] = "paused"
                task["last_error"] = "上次排期执行被中断（应用可能已退出），发布结果未确认；请核对目标后重新排期。"
                task["updated_at"] = now_text
                processed.append(
                    {
                        "task_id": task["id"],
                        "target_type": task["target_type"],
                        "target_id": task["target_id"],
                        "title": task.get("title", ""),
                        "status": "paused",
                        "reason": task["last_error"],
                    }
                )
                dirty = True

        due = [task for task in tasks if task["status"] == "waiting" and float(task["due_ts"]) <= now_ts]
        due.sort(key=lambda item: (float(item["due_ts"]), str(item.get("created_at") or ""), item["id"]))

        for task in due:
            task["status"] = "running"
            task["attempts"] = int(task.get("attempts") or 0) + 1
            task["started_at"] = now_text
            task["updated_at"] = now_text
            task["last_error"] = ""
            # Persist "running" before touching any content: a crash leaves a
            # trace that the next tick turns into "paused".
            _write_queue(base_path, data, now_iso=now_text)
            entry = {
                "task_id": task["id"],
                "target_type": task["target_type"],
                "target_id": task["target_id"],
                "title": task.get("title", ""),
            }
            try:
                info = _target_info(base_path, task["target_type"], task["target_id"])
                if info["content_hash"] != task.get("content_hash"):
                    task["status"] = "paused"
                    task["last_error"] = "目标内容在排期后发生了变化，已暂停自动发布；请核对内容后重新排期。"
                    entry.update({"status": "paused", "reason": task["last_error"]})
                else:
                    result = _publish_target(base_path, task)
                    task["status"] = "done"
                    task["result"] = _summarize_result(result)
                    task["processed_at"] = now_text
                    task["last_error"] = ""
                    entry.update({"status": "done", "result": task["result"]})
            except CreationError as exc:
                task["status"] = "paused"
                task["last_error"] = getattr(exc, "message", None) or str(exc)
                task["processed_at"] = now_text
                entry.update({"status": "paused", "reason": task["last_error"]})
            except Exception as exc:  # noqa: BLE001 - never crash the scheduler loop
                task["status"] = "paused"
                task["last_error"] = f"排期执行失败：{type(exc).__name__}: {exc}"
                task["processed_at"] = now_text
                entry.update({"status": "paused", "reason": task["last_error"]})
            task["updated_at"] = now_text
            _write_queue(base_path, data, now_iso=now_text)
            dirty = False
            processed.append(entry)

        if dirty:
            _write_queue(base_path, data, now_iso=now_text)
        queue = _sorted_tasks(tasks)

    return {
        "processed": processed,
        "queue": queue,
        "now": now_text,
        "warning": warning,
        "local_only": True,
        "note": _LOCAL_NOTE,
    }
