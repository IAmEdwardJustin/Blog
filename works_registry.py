"""V4.3 统一作品登记：``works.json`` 兼容读写、私有作品、版本快照与回滚。

设计要点
--------
* 公开登记：仓库根 ``works.json``（``{"works": [...]}``）。旧条目（只有
  id/title/post/kind/status/description 等字段）保持原样可读，未知字段与其它条目
  在写回时原样保留；写入只走 ``creation_common.atomic_write_json``。
* 私有记录：``<base>/.studio-state/creation/works/<id>.json``，保存的是
  ``platform_schema.normalize_work(public=False)`` 的完整记录（含 visibility /
  status / version / created_at / updated_at，未知字段保留）。私有记录永远不会被
  自动写入 ``works.json``，必须显式调用 :func:`publish_work`。
* 版本快照：``<base>/.studio-state/creation/versions/works/<id>/<version_id>.json``。
  快照只增不删；保存前、发布后、下架前、回滚后各留一条。快照同时保存当时的
  私有记录与（若公开）写入 ``works.json`` 的原始条目，因此旧式 legacy 条目回滚后
  仍是 legacy 形状。
* 所有会改变公开状态的函数（publish / unpublish / rollback）都要求
  ``confirm=True``；错误统一抛 :class:`WorkError`（``CreationError`` 子类）。
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from creation_common import (
    BASE,
    CreationError,
    atomic_write_json,
    beijing_now,
    is_within,
    new_id,
    now_iso,
    now_iso_precise,
    read_json,
    safe_slug,
    single_line,
    state_root,
    today_iso,
)
from platform_schema import (
    PUBLIC_STATUSES,
    normalize_tags,
    normalize_work,
    public_work,
    validate_work,
)

__all__ = [
    "WorkError",
    "PUBLIC_STATE_PUBLISHED",
    "PUBLIC_STATE_UNPUBLISHED",
    "PUBLIC_STATE_LEGACY",
    "load_public",
    "list_private",
    "list_all",
    "get_work",
    "save_work",
    "publish_work",
    "unpublish_work",
    "snapshot_work",
    "list_versions",
    "get_version",
    "rollback_work",
    "related_works",
    "public_entry",
]

WORKS_FILENAME = "works.json"
VERSION_REASON_MAX = 40
VERSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")

PUBLIC_STATE_PUBLISHED = "published"
PUBLIC_STATE_UNPUBLISHED = "unpublished"
PUBLIC_STATE_LEGACY = "legacy"

#: 只存在于 API 视图、不应写回私有记录的标记字段。
VIEW_ONLY_KEYS = {
    "public",
    "public_state",
    "public_state_detail",
    "is_private",
    "_legacy",
    "published_version",
}


class WorkError(CreationError):
    """作品登记相关的可展示错误。"""

    def __init__(self, message: str, *, code: str = "work-error", status: int = 400):
        super().__init__(message, code=code, status=status)


# ---------------------------------------------------------------------------
# 路径与底层读写
# ---------------------------------------------------------------------------


def _root(base: str | Path | None) -> Path:
    return Path(base) if base is not None else BASE


def _wid(value: Any) -> str:
    """把任意作品标识收敛成安全、可作文件名与 URL 片段的 id。"""

    raw = single_line(value, 160)
    return safe_slug(raw or "work", fallback="work", max_length=80)


def _works_path(base: str | Path | None) -> Path:
    return _root(base) / WORKS_FILENAME


def _private_dir(base: str | Path | None) -> Path:
    return state_root(_root(base)) / "works"


def _record_path(base: str | Path | None, work_id: str) -> Path:
    target = _private_dir(base) / f"{_wid(work_id)}.json"
    root = _private_dir(base)
    if not is_within(target, root):
        raise WorkError("作品标识不合法。", code="bad-work-id")
    return target


def _versions_dir(base: str | Path | None, work_id: str) -> Path:
    root = state_root(_root(base)) / "versions" / "works" / _wid(work_id)
    if not is_within(root, state_root(_root(base))):
        raise WorkError("作品标识不合法。", code="bad-work-id")
    return root


def _entry_id(entry: dict) -> str:
    return _wid(entry.get("id") or entry.get("title") or "")


def _read_works(base: str | Path | None) -> tuple[dict, list[dict]]:
    """读取 works.json，返回 (原始顶层对象, 条目列表)。

    文件不存在或为空 → 空清单；JSON 非法 / 结构不对 / 条目缺少 id 或 title /
    id 重复 → 抛 :class:`WorkError`（与 ``library.load_works`` 的严格程度一致）。
    """

    path = _works_path(base)
    if not path.exists():
        return {"works": []}, []
    if not path.is_file():
        raise WorkError(f"{WORKS_FILENAME} 不是文件：{path}", code="works-not-file")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise WorkError(f"无法读取 {WORKS_FILENAME}：{exc}", code="works-unreadable") from exc
    text = raw.lstrip("\ufeff").strip()
    if not text:
        return {"works": []}, []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise WorkError(
            f"{WORKS_FILENAME} 不是合法的 JSON（第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}",
            code="works-invalid-json",
        ) from exc
    if not isinstance(data, dict):
        raise WorkError(f'{WORKS_FILENAME} 顶层必须是对象，形如 {{"works": [...]}}', code="works-invalid-shape")
    works = data.get("works", [])
    if not isinstance(works, list):
        raise WorkError(f"{WORKS_FILENAME} 的 works 必须是数组", code="works-invalid-shape")

    result: list[dict] = []
    seen: set[str] = set()
    for index, item in enumerate(works, 1):
        if not isinstance(item, dict):
            raise WorkError(f"{WORKS_FILENAME} 第 {index} 个作品必须是对象", code="works-invalid-entry")
        raw_id = single_line(item.get("id"), 160)
        if not raw_id:
            raise WorkError(f"{WORKS_FILENAME} 第 {index} 个作品缺少 id", code="works-missing-id")
        if not single_line(item.get("title"), 200):
            raise WorkError(f"{WORKS_FILENAME} 的作品「{raw_id}」缺少 title", code="works-missing-title")
        normalized_id = _entry_id(item)
        if normalized_id in seen:
            raise WorkError(f"{WORKS_FILENAME} 出现重复的作品 id：「{raw_id}」", code="works-duplicate-id")
        seen.add(normalized_id)
        result.append(item)
    return data, result


def _public_ids(base: str | Path | None) -> set[str]:
    _, entries = _read_works(base)
    return {_entry_id(entry) for entry in entries}


def _find_public_index(entries: list[dict], work_id: str) -> int | None:
    for index, entry in enumerate(entries):
        if _entry_id(entry) == work_id:
            return index
    return None


def public_entry(base: str | Path | None, work_id: Any) -> dict | None:
    """返回 works.json 中该 id 的原始条目（副本）；不存在返回 None。"""

    wid = _wid(work_id)
    try:
        _, entries = _read_works(base)
    except WorkError:
        return None
    index = _find_public_index(entries, wid)
    if index is None:
        return None
    return copy.deepcopy(entries[index])


def _write_public(base: str | Path | None, doc: dict, entries: list[dict]) -> None:
    updated = dict(doc)
    updated["works"] = entries
    atomic_write_json(_works_path(base), updated)


# ---------------------------------------------------------------------------
# 读取视图
# ---------------------------------------------------------------------------


def load_public(base: str | Path | None = None, *, linked_categories=None) -> list[dict]:
    """读取并规范化 ``works.json``（公开视图，不修改文件、不写状态）。

    旧条目缺少的字段由 ``platform_schema`` 补默认值；未知扩展字段不会出现在公开
    视图中（由 ``public_work`` 白名单投影），但原始文件与私有记录都保留它们。
    """

    root = _root(base)
    _, entries = _read_works(root)
    result = []
    for entry in entries:
        work = normalize_work(entry, base=root, public=True)
        category = (linked_categories or {}).get(work.get("post"))
        if category and not entry.get("category") and work["category"] == "writing":
            work["category"] = category
        result.append(work)
    return result


def list_private(base: str | Path | None) -> list[dict]:
    """列出 ``state/works/*.json`` 私有记录（规范化后的完整记录，不含公开状态标记）。"""

    directory = _private_dir(base)
    if not directory.exists():
        return []
    records: list[dict] = []
    for path in sorted(directory.glob("*.json")):
        if path.is_symlink() or not path.is_file():
            continue
        raw = read_json(path, default=None)
        if not isinstance(raw, dict):
            continue
        record = normalize_work(raw, base=_root(base))
        record["id"] = path.stem if _wid(path.stem) == path.stem else record["id"]
        records.append(record)
    records.sort(
        key=lambda item: (
            str(item.get("updated_at") or item.get("updated") or item.get("created_at") or ""),
            str(item.get("id") or ""),
        ),
        reverse=True,
    )
    return records


def list_all(base: str | Path | None) -> list[dict]:
    """私有记录 + 旧式公开条目（works.json 中没有私有记录的那些）的合并视图。

    每项额外带 ``is_private``、``public``、``public_state``（布尔：当前是否在
    works.json 中，供 Studio / API 直接判断）与 ``public_state_detail``（字符串）：

    * ``published``  私有记录且当前在 works.json 中（public_state=True）；
    * ``unpublished`` 私有记录但不在 works.json 中（public_state=False）；
    * ``legacy``     仅在 works.json 中、没有私有记录的旧条目（public_state=True）。
    """

    root = _root(base)
    public_ids = _public_ids(root)
    private = list_private(root)
    private_ids = {record["id"] for record in private}
    items: list[dict] = []
    for record in private:
        item = dict(record)
        item["is_private"] = True
        item["public"] = record["id"] in public_ids
        item["public_state"] = bool(item["public"])
        item["public_state_detail"] = (
            PUBLIC_STATE_PUBLISHED if item["public"] else PUBLIC_STATE_UNPUBLISHED
        )
        items.append(item)
    _, entries = _read_works(root)
    for entry in entries:
        wid = _entry_id(entry)
        if wid in private_ids:
            continue
        work = normalize_work(entry, base=root)
        work["id"] = wid
        work["visibility"] = "public"
        work["is_private"] = False
        work["public"] = True
        work["public_state"] = True
        work["public_state_detail"] = PUBLIC_STATE_LEGACY
        items.append(work)
    items.sort(
        key=lambda item: (
            str(item.get("date") or "0000-00-00"),
            str(item.get("updated_at") or item.get("updated") or ""),
            str(item.get("id") or ""),
        ),
        reverse=True,
    )
    return items


def get_work(base: str | Path | None, work_id: Any) -> dict | None:
    """按 id 取作品：私有记录优先，回退 works.json；都没有返回 None。

    返回 ``{"work": 完整记录, "is_private": bool, "public": bool}``。旧式公开条目
    回退时 ``visibility`` 规范为 ``public``。
    """

    wid = _wid(work_id)
    if not wid:
        return None
    root = _root(base)
    private_raw = read_json(_record_path(root, wid), default=None)
    try:
        _, entries = _read_works(root)
    except WorkError:
        entries = []
    public_ids = {_entry_id(entry) for entry in entries}
    if isinstance(private_raw, dict):
        work = normalize_work(private_raw, base=root)
        work["id"] = wid
        return {"work": work, "is_private": True, "public": wid in public_ids}
    index = _find_public_index(entries, wid)
    if index is not None:
        work = normalize_work(entries[index], base=root)
        work["id"] = wid
        work["visibility"] = "public"
        return {"work": work, "is_private": False, "public": True}
    return None


# ---------------------------------------------------------------------------
# 版本快照
# ---------------------------------------------------------------------------


def _snapshot_meta(raw: dict) -> dict:
    return {
        "id": str(raw.get("id") or ""),
        "work_id": str(raw.get("work_id") or ""),
        "created_at": str(raw.get("created_at") or ""),
        "reason": str(raw.get("reason") or ""),
        "version": int(raw.get("version") or 1),
        "public": bool(raw.get("public")),
    }


def _new_version_id(base: str | Path | None, work_id: str) -> str:
    stamp = beijing_now().strftime("%Y%m%dT%H%M%S")
    directory = _versions_dir(base, work_id)
    for _ in range(8):
        candidate = f"{stamp}-{new_id()}"
        if not (directory / f"{candidate}.json").exists():
            return candidate
    return f"{stamp}-{new_id()}{new_id()[:4]}"


def snapshot_work(base: str | Path | None, work_id: Any, reason: str = "manual") -> dict:
    """把当前状态写入一条版本快照并返回其元数据；不修改作品本身。"""

    wid = _wid(work_id)
    root = _root(base)
    reason_text = single_line(reason or "manual", VERSION_REASON_MAX) or "manual"
    private_raw = read_json(_record_path(root, wid), default=None)
    _, entries = _read_works(root)
    index = _find_public_index(entries, wid)
    public_entry_raw = copy.deepcopy(entries[index]) if index is not None else None

    if isinstance(private_raw, dict):
        record = normalize_work(private_raw, base=root)
        record["id"] = wid
        is_public_now = index is not None
    elif index is not None:
        record = normalize_work(entries[index], base=root)
        record["id"] = wid
        record["visibility"] = "public"
        is_public_now = True
    else:
        raise WorkError("作品不存在或尚未保存，无法创建版本快照。", code="work-not-found", status=404)

    version_id = _new_version_id(root, wid)
    created_at = now_iso()
    snapshot = {
        "id": version_id,
        "work_id": wid,
        "created_at": created_at,
        "reason": reason_text,
        "version": max(1, int(record.get("version") or 1)),
        "public": bool(is_public_now),
        "work": record,
        "public_entry": public_entry_raw if is_public_now else None,
    }
    target = _versions_dir(root, wid) / f"{version_id}.json"
    if not is_within(target, _versions_dir(root, wid)):
        raise WorkError("版本路径不合法。", code="bad-version-id")
    atomic_write_json(target, snapshot)
    return _snapshot_meta(snapshot)


def list_versions(base: str | Path | None, work_id: Any) -> list[dict]:
    """列出作品的版本快照元数据（按时间倒序，最新在前）。"""

    wid = _wid(work_id)
    directory = _versions_dir(base, wid)
    if not directory.exists():
        return []
    metas: list[dict] = []
    for path in sorted(directory.glob("*.json")):
        if path.is_symlink() or not path.is_file():
            continue
        raw = read_json(path, default=None)
        if not isinstance(raw, dict):
            continue
        meta = _snapshot_meta(raw)
        if not meta["id"]:
            meta["id"] = path.stem
        meta["work_id"] = wid
        metas.append(meta)
    metas.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    return metas


def get_version(base: str | Path | None, work_id: Any, version_id: Any) -> dict:
    """读取一条完整快照：``{"id","work_id","created_at","reason","version","public","work","public_entry"}``。"""

    wid = _wid(work_id)
    vid = str(version_id or "").strip()
    if not vid or not VERSION_ID_RE.match(vid) or ".." in vid:
        raise WorkError("版本标识不合法。", code="bad-version-id")
    directory = _versions_dir(base, wid)
    target = directory / f"{vid}.json"
    if not is_within(target, directory):
        raise WorkError("版本标识不合法。", code="bad-version-id")
    raw = read_json(target, default=None)
    if not isinstance(raw, dict) or not isinstance(raw.get("work"), dict):
        raise WorkError("版本不存在或已损坏。", code="version-not-found", status=404)
    snapshot = copy.deepcopy(raw)
    snapshot["id"] = str(snapshot.get("id") or vid)
    snapshot["work_id"] = wid
    snapshot["version"] = max(1, int(snapshot.get("version") or 1))
    snapshot["public"] = bool(snapshot.get("public"))
    snapshot["work"]["id"] = wid
    if not isinstance(snapshot.get("public_entry"), dict):
        snapshot["public_entry"] = None
    return snapshot


# ---------------------------------------------------------------------------
# 保存 / 发布 / 下架 / 回滚
# ---------------------------------------------------------------------------


def save_work(base: str | Path | None, payload: dict) -> dict:
    """保存私有作品记录到 ``state/works/<id>.json``；不写 ``works.json``。

    * 新作品从空记录开始；已有私有记录 / 旧式公开条目作为底稿合并，未知字段保留；
    * 每次覆盖已有记录前先写一条 ``save`` 快照（旧版公开条目第一次被编辑时也会留底）；
    * 返回规范化后的完整记录。
    """

    if not isinstance(payload, dict):
        raise WorkError("作品数据必须是对象。", code="invalid-payload")
    clean_payload = {key: value for key, value in payload.items() if key not in VIEW_ONLY_KEYS}
    raw_id = single_line(clean_payload.get("id"), 160)
    raw_title = single_line(clean_payload.get("title") or clean_payload.get("title_en"), 200)
    if not raw_id and not raw_title:
        raise WorkError("作品缺少标题或标识，无法保存。", code="missing-title-or-id")
    wid = _wid(raw_id or raw_title)
    root = _root(base)
    private_path = _record_path(root, wid)
    existing_private = read_json(private_path, default=None)
    _, entries = _read_works(root)
    public_index = _find_public_index(entries, wid)

    if isinstance(existing_private, dict):
        base_record = dict(existing_private)
        had_existing = True
    elif public_index is not None:
        base_record = normalize_work(entries[public_index], base=root)
        base_record["visibility"] = "public"
        had_existing = True
    else:
        base_record = {}
        had_existing = False

    if had_existing:
        # 快照旧版：snapshot_work 读取的是写盘前的当前状态。
        snapshot_work(root, wid, reason="save")

    merged: dict[str, Any] = {**base_record, **clean_payload}
    merged["id"] = wid
    if not single_line(merged.get("created_at"), 40):
        merged["created_at"] = now_iso()
    merged["updated_at"] = now_iso_precise()
    work = normalize_work(merged, base=root)
    work["id"] = wid
    if not clean_payload.get("visibility") and not base_record.get("visibility"):
        work["visibility"] = "private"
    if not clean_payload.get("status") and not base_record.get("status"):
        work["status"] = "draft"
    atomic_write_json(private_path, work)
    return work


def publish_work(base: str | Path | None, work_id: Any, *, confirm: bool = False) -> dict:
    """把作品发布到 ``works.json``（必须 ``confirm=True``）。

    * 校验 ``validate_work`` 无 error；
    * 版本号 = max(记录版本, 当前公开条目版本) + 1；
    * 同 id 条目原位替换（保留其它条目顺序与未知字段），新条目追加；
    * 保留私有记录并写入公开状态，随后写一条 ``publish`` 快照。

    返回 ``{"work_id","version","published","public","work","public_entry","snapshot"}``。
    """

    if confirm is not True:
        raise WorkError("发布作品需要显式确认（confirm=True）。", code="confirm-required")
    wid = _wid(work_id)
    root = _root(base)
    private_path = _record_path(root, wid)
    private_raw = read_json(private_path, default=None)
    doc, entries = _read_works(root)
    public_index = _find_public_index(entries, wid)

    if isinstance(private_raw, dict):
        record = normalize_work(private_raw, base=root)
        record["id"] = wid
    elif public_index is not None:
        record = normalize_work(entries[public_index], base=root)
        record["id"] = wid
    else:
        raise WorkError("未找到要发布的作品；请先保存作品。", code="work-not-found", status=404)

    errors = [issue for issue in validate_work(record, base=root) if issue.get("level") == "error"]
    if errors:
        raise WorkError(
            "作品校验未通过：" + "；".join(str(issue.get("message") or issue.get("code")) for issue in errors),
            code="validation-failed",
        )

    current_version = max(1, int(record.get("version") or 1))
    public_version = 0
    if public_index is not None:
        try:
            public_version = int(entries[public_index].get("version") or 0)
        except (TypeError, ValueError):
            public_version = 0
    new_version = max(current_version, public_version) + 1
    record["version"] = new_version
    record["visibility"] = "public"
    if str(record.get("status") or "") not in PUBLIC_STATUSES:
        record["status"] = "published"
    if not record.get("date"):
        record["date"] = today_iso()
    record["updated"] = today_iso()
    record["updated_at"] = now_iso()
    if not record.get("created_at"):
        record["created_at"] = record["updated_at"]

    atomic_write_json(private_path, record)

    entry = public_work(record, base=root)
    entry["id"] = wid
    if public_index is not None:
        existing_raw = entries[public_index]
        merged_entry = {**existing_raw, **entry}
        merged_entry["id"] = existing_raw.get("id") or wid
        entries[public_index] = merged_entry
        written_entry = merged_entry
    else:
        entries.append(entry)
        written_entry = entry
    _write_public(root, doc, entries)

    snapshot = snapshot_work(root, wid, reason="publish")
    return {
        "work_id": wid,
        "version": new_version,
        "published": True,
        "public": True,
        "work": record,
        "public_entry": copy.deepcopy(written_entry),
        "snapshot": snapshot,
    }


def unpublish_work(base: str | Path | None, work_id: Any, *, confirm: bool = False) -> dict:
    """下架作品：从 ``works.json`` 移除，私有记录标为 draft/private；不删任何版本。

    下架前先为“被移除的公开状态”留一条 ``unpublish`` 快照，之后可用 rollback 恢复。
    返回 ``{"work_id","version","published","public","removed","work","snapshot"}``。
    """

    if confirm is not True:
        raise WorkError("下架作品需要显式确认（confirm=True）。", code="confirm-required")
    wid = _wid(work_id)
    root = _root(base)
    private_path = _record_path(root, wid)
    private_raw = read_json(private_path, default=None)
    doc, entries = _read_works(root)
    public_index = _find_public_index(entries, wid)
    if public_index is None:
        raise WorkError("作品当前未公开，无需下架。", code="not-public", status=409)

    snapshot = snapshot_work(root, wid, reason="unpublish")

    if isinstance(private_raw, dict):
        record = normalize_work(private_raw, base=root)
        record["id"] = wid
    else:
        record = normalize_work(entries[public_index], base=root)
        record["id"] = wid
        record["created_at"] = record.get("created_at") or now_iso()
    record["visibility"] = "private"
    record["status"] = "draft"
    record["updated"] = today_iso()
    record["updated_at"] = now_iso()
    atomic_write_json(private_path, record)

    entries.pop(public_index)
    _write_public(root, doc, entries)
    return {
        "work_id": wid,
        "version": max(1, int(record.get("version") or 1)),
        "published": False,
        "public": False,
        "removed": True,
        "work": record,
        "snapshot": snapshot,
    }


def rollback_work(base: str | Path | None, work_id: Any, version_id: Any, *, confirm: bool = False) -> dict:
    """回滚到指定版本快照（必须 ``confirm=True``），不删除任何历史。

    * 快照 ``public=True``：恢复记录并把快照里的公开条目写回 ``works.json``
      （legacy 形状原样恢复；条目有 version 字段时更新为新版本号）；
    * 快照 ``public=False``：恢复为私有 draft，并从 ``works.json`` 移除该 id，
      避免“回滚到草稿却仍然公开”；
    * 回滚后的版本号 = 当前记录 / 公开条目 / 所有快照中的最大版本 + 1；
    * 回滚完成后新增一条 ``rollback`` 快照。
    """

    if confirm is not True:
        raise WorkError("回滚作品需要显式确认（confirm=True）。", code="confirm-required")
    wid = _wid(work_id)
    root = _root(base)
    snapshot = get_version(root, wid, version_id)
    doc, entries = _read_works(root)
    public_index = _find_public_index(entries, wid)
    private_raw = read_json(_record_path(root, wid), default=None)

    known_versions = [max(1, int(meta.get("version") or 1)) for meta in list_versions(root, wid)]
    if isinstance(private_raw, dict):
        known_versions.append(max(1, int(normalize_work(private_raw, base=root).get("version") or 1)))
    if public_index is not None:
        try:
            known_versions.append(int(entries[public_index].get("version") or 0))
        except (TypeError, ValueError):
            pass
    new_version = max(known_versions or [1]) + 1

    restored = copy.deepcopy(snapshot.get("work") or {})
    if not isinstance(restored, dict) or not restored:
        raise WorkError("版本快照缺少作品记录，无法回滚。", code="version-corrupt")
    restored["id"] = wid
    restored["version"] = new_version
    restored["updated"] = today_iso()
    restored["updated_at"] = now_iso()
    was_public = bool(snapshot.get("public"))
    private_path = _record_path(root, wid)

    if was_public:
        restored["visibility"] = "public"
        if str(restored.get("status") or "") not in PUBLIC_STATUSES:
            restored["status"] = "published"
        if not restored.get("date"):
            restored["date"] = today_iso()
        atomic_write_json(private_path, restored)

        old_entry = snapshot.get("public_entry")
        if isinstance(old_entry, dict) and old_entry:
            entry = copy.deepcopy(old_entry)
            if "id" not in entry or not single_line(entry.get("id"), 160):
                entry["id"] = wid
            if "version" in entry:
                entry["version"] = new_version
            if "updated" in entry:
                entry["updated"] = restored["updated"]
        else:
            entry = public_work(restored, base=root)
            entry["id"] = wid
        if public_index is not None:
            entries[public_index] = entry
        else:
            entries.append(entry)
        _write_public(root, doc, entries)
    else:
        restored["visibility"] = "private"
        restored["status"] = "draft"
        atomic_write_json(private_path, restored)
        if public_index is not None:
            entries.pop(public_index)
            _write_public(root, doc, entries)

    rollback_snapshot = snapshot_work(root, wid, reason="rollback")
    return {
        "work_id": wid,
        "version": new_version,
        "published": was_public,
        "public": was_public,
        "restored_from": str(version_id),
        "work": restored,
        "snapshot": rollback_snapshot,
    }


# ---------------------------------------------------------------------------
# 相关作品
# ---------------------------------------------------------------------------


def _neg_date(value: Any) -> int:
    digits = re.sub(r"[^0-9]", "", str(value or ""))[:8]
    try:
        return -int(digits) if digits else 0
    except ValueError:
        return 0


def related_works(work: Any, works: Any, limit: int = 4) -> list[dict]:
    """按显式 related → 同系列 → 共享标签 → 同分类/同类型 推荐相关作品。

    返回 ``works`` 中的原条目（浅引用），不含自身，最多 ``limit`` 个；没有相关项
    返回空列表。显式 ``related`` 里的 id 按给定顺序优先（不要求有共同标签）。
    """

    if not isinstance(work, dict) or not isinstance(works, (list, tuple)):
        return []
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 4
    if limit <= 0:
        return []
    self_id = _wid(work.get("id") or work.get("title") or "")
    candidates: list[tuple[str, dict]] = []
    seen: set[str] = set()
    for item in works:
        if not isinstance(item, dict):
            continue
        item_id = _wid(item.get("id") or item.get("title") or "")
        if not item_id or item_id == self_id or item_id in seen:
            continue
        seen.add(item_id)
        candidates.append((item_id, item))
    by_id = dict(candidates)

    explicit_raw = work.get("related") or []
    if isinstance(explicit_raw, str):
        explicit = normalize_tags(explicit_raw)
    elif isinstance(explicit_raw, (list, tuple, set)):
        explicit = [str(item) for item in explicit_raw]
    else:
        explicit = []
    result: list[dict] = []
    used: set[str] = set()
    for raw_id in explicit:
        rid = _wid(raw_id)
        if rid in by_id and rid not in used:
            used.add(rid)
            result.append(by_id[rid])
            if len(result) >= limit:
                return result

    own_tags = set(normalize_tags(work.get("tags")))
    own_series = single_line(work.get("series"), 120)
    own_category = single_line(work.get("category"), 60)
    own_kind = single_line(work.get("kind"), 40)
    scored: list[tuple[int, int, str, dict]] = []
    for item_id, item in candidates:
        if item_id in used:
            continue
        score = 0
        if own_series and single_line(item.get("series"), 120) == own_series:
            score += 4
        if own_tags:
            score += 2 * len(own_tags & set(normalize_tags(item.get("tags"))))
        if own_category and single_line(item.get("category"), 60) == own_category:
            score += 1
        if own_kind and single_line(item.get("kind"), 40) == own_kind:
            score += 1
        if score > 0:
            scored.append((-score, _neg_date(item.get("date")), item_id, item))
    scored.sort(key=lambda row: (row[0], row[1], row[2]))
    for _, _, item_id, item in scored:
        if len(result) >= limit:
            break
        result.append(item)
    return result
