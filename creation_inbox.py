"""Local-first creation inbox for the V4.3 platform.

Inspirations, images, drafts and references are stored in
``<base>/.studio-state/creation/inbox.json``.  Image entries can carry binary
data which is stored in the media library automatically (SHA-256 deduplicated);
the inbox only keeps a link to the asset.  Nothing in the inbox is public.

``promote_entry`` turns an entry into a private draft by lazily importing
``creation_drafts``.  Importing this module never imports ``creation_drafts``,
so the inbox keeps working while the draft module is unavailable; promotion
then raises a clear :class:`InboxError` instead of crashing at import time.
"""

from __future__ import annotations

import importlib
import importlib.util
import re
import sys
import time
from pathlib import Path
from typing import Any

from creation_common import (
    CreationError,
    atomic_write_json,
    clip_text,
    new_id,
    now_iso,
    read_json,
    safe_filename,
    single_line,
    state_root,
    today_iso,
)
from platform_schema import normalize_tags

import media_library

__all__ = [
    "InboxError",
    "INBOX_KINDS",
    "list_entries",
    "add_entry",
    "update_entry",
    "delete_entry",
    "promote_entry",
]

INBOX_KINDS = ("inspiration", "image", "draft", "reference")
KIND_LABELS = {"inspiration": "灵感", "image": "图片", "draft": "草稿", "reference": "参考文献"}
_TITLE_LIMIT = 200
_TEXT_LIMIT = 50000
_URL_LIMIT = 1000
_HTTP_RE = re.compile(r"^https?://", re.IGNORECASE)


class InboxError(CreationError):
    """A user-facing creation inbox error."""


# ---------------------------------------------------------------------------
# State helpers
# ---------------------------------------------------------------------------


def _inbox_file(base: Any) -> Path:
    return state_root(Path(base)) / "inbox.json"


def _normalize_entry(raw: dict[str, Any]) -> dict[str, Any]:
    entry = dict(raw)
    entry["id"] = str(entry.get("id") or "")
    kind = str(entry.get("kind") or "inspiration").strip().lower()
    entry["kind"] = kind if kind in INBOX_KINDS else "inspiration"
    entry["title"] = single_line(entry.get("title") or "", _TITLE_LIMIT)
    entry["text"] = clip_text(entry.get("text") or "", _TEXT_LIMIT)
    entry["tags"] = normalize_tags(entry.get("tags"))
    entry["asset_id"] = str(entry.get("asset_id") or "")
    entry["source_url"] = str(entry.get("source_url") or "")
    entry["filename"] = str(entry.get("filename") or "")
    entry["created_at"] = str(entry.get("created_at") or "")
    entry["updated_at"] = str(entry.get("updated_at") or entry["created_at"])
    promoted = entry.get("promoted")
    entry["promoted"] = promoted if isinstance(promoted, dict) else None
    return entry


def _load(base: Any) -> list[dict[str, Any]]:
    """Read entries; raises a clear error when the state file is corrupt."""
    path = _inbox_file(base)
    if not path.exists():
        return []
    data = read_json(path, default=None)
    if isinstance(data, dict) and isinstance(data.get("entries"), list):
        raw_entries = data["entries"]
    elif isinstance(data, list):
        raw_entries = data
    else:
        raise InboxError(
            "收件箱数据无法读取（state/inbox.json 可能已损坏）。请先备份并修复该文件，收件箱未被修改。",
            code="corrupt-state",
            status=500,
        )
    entries: list[dict[str, Any]] = []
    for item in raw_entries:
        if isinstance(item, dict) and item.get("id"):
            entries.append(_normalize_entry(item))
    return entries


def _save(base: Any, entries: list[dict[str, Any]]) -> None:
    payload = {"version": 1, "entries": entries, "updated_at": now_iso()}
    target = _inbox_file(base)
    # Windows + OneDrive/杀毒软件偶尔会在 os.replace 瞬间占用 JSON；短暂重试。
    last_error: OSError | None = None
    for attempt in range(6):
        try:
            atomic_write_json(target, payload)
            return
        except PermissionError as exc:  # pragma: no cover - 取决于本机文件系统
            last_error = exc
            time.sleep(0.05 * (attempt + 1))
    if last_error is not None:  # pragma: no cover
        raise InboxError("收件箱状态暂时被其他程序占用，保存失败，请稍后重试。", code="write-failed", status=503) from last_error


def _find_index(entries: list[dict[str, Any]], entry_id: Any) -> int:
    eid = str(entry_id or "").strip()
    if not eid:
        raise InboxError("缺少收件箱条目标识。", code="bad-id")
    for index, entry in enumerate(entries):
        if entry.get("id") == eid:
            return index
    raise InboxError(f"收件箱条目不存在：{entry_id}", code="not-found", status=404)


def _normalize_kind(kind: Any) -> str:
    key = str(kind or "inspiration").strip().lower()
    if key not in INBOX_KINDS:
        raise InboxError(
            "收件箱条目类型仅支持 inspiration（灵感）/ image（图片）/ draft（草稿）/ reference（参考文献）。",
            code="bad-kind",
        )
    return key


def _normalize_url(value: Any) -> str:
    raw = single_line(value or "", _URL_LIMIT)
    if not raw:
        return ""
    if not _HTTP_RE.match(raw):
        raise InboxError("来源链接仅支持 http:// 或 https:// 地址。", code="bad-url")
    return raw


def _require_asset(base: Any, asset_id: str) -> dict[str, Any]:
    try:
        return media_library.get_asset(base, asset_id)
    except CreationError as exc:
        raise InboxError(f"关联素材不存在：{asset_id}。", code="missing-asset", status=404) from exc


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


def list_entries(base: Any) -> list[dict[str, Any]]:
    """List inbox entries, newest first."""
    entries = _load(base)
    indexed = list(enumerate(entries))
    indexed.sort(key=lambda pair: (str(pair[1].get("created_at") or ""), pair[0]), reverse=True)
    return [entry for _index, entry in indexed]


def add_entry(
    base: Any,
    *,
    kind: str = "inspiration",
    title: str = "",
    text: str = "",
    tags: Any = None,
    asset_id: str = "",
    source_url: str = "",
    data: bytes | None = None,
    filename: str = "",
) -> dict[str, Any]:
    """Add an inbox entry.

    ``kind="image"`` accepts ``data`` (stored via :func:`media_library.add_asset`
    and linked as ``asset_id``) or an existing ``asset_id``.  Image bytes are
    deduplicated by SHA-256 in the media library; the inbox only stores the link.
    """
    entry_kind = _normalize_kind(kind)
    clean_title = single_line(title or "", _TITLE_LIMIT)
    clean_text = clip_text(text or "", _TEXT_LIMIT).strip()
    clean_tags = normalize_tags(tags)
    clean_url = _normalize_url(source_url)
    clean_filename = safe_filename(filename, fallback="") if filename else ""
    linked_asset = str(asset_id or "").strip()
    linked_asset_obj: dict[str, Any] | None = None

    if entry_kind == "image":
        if data is not None:
            if not isinstance(data, (bytes, bytearray)):
                raise InboxError("图片数据必须是 bytes。", code="bad-data")
            result = media_library.add_asset(
                base,
                filename=clean_filename or clean_title or "image",
                data=bytes(data),
                title=clean_title,
                tags=clean_tags,
                source="inbox",
            )
            asset = result["asset"]
            linked_asset = asset["id"]
            if not clean_filename:
                clean_filename = str(asset.get("original_name") or "")
            if not clean_title:
                clean_title = str(asset.get("title") or "")
        if not linked_asset:
            raise InboxError(
                "图片条目需要提供图片数据（data）或关联已有素材（asset_id）。",
                code="missing-asset",
            )
        asset = _require_asset(base, linked_asset)
        linked_asset_obj = asset
        if not clean_title:
            clean_title = str(asset.get("title") or "")
        if not clean_filename:
            clean_filename = str(asset.get("original_name") or "")
    else:
        if data is not None:
            raise InboxError("只有图片条目可以直接上传二进制数据（kind='image'）。", code="bad-kind")
        if linked_asset:
            raise InboxError("只有图片条目可以关联素材（asset_id）。", code="bad-kind")
        if not (clean_title or clean_text or clean_url):
            raise InboxError("条目内容为空：请至少填写标题、正文或来源链接。", code="empty-entry")

    now = now_iso()
    entry: dict[str, Any] = {
        "id": new_id("inb-"),
        "kind": entry_kind,
        "title": clean_title,
        "text": clean_text,
        "tags": clean_tags,
        "asset_id": linked_asset,
        "source_url": clean_url,
        "filename": clean_filename,
        "created_at": now,
        "updated_at": now,
        "promoted": None,
    }
    entries = _load(base)
    entries.append(entry)
    _save(base, entries)
    # For image entries the transient ``asset`` key lets callers/UI confirm the
    # media-library link; it is not persisted into state/inbox.json.
    if linked_asset_obj is not None:
        return {**entry, "asset": linked_asset_obj}
    return entry


def update_entry(base: Any, entry_id: Any, patch: dict[str, Any]) -> dict[str, Any]:
    """Update editable fields of an entry (title/text/tags/source_url/kind/asset_id/filename)."""
    if not isinstance(patch, dict):
        raise InboxError("更新内容必须是字典。", code="bad-input")
    entries = _load(base)
    index = _find_index(entries, entry_id)
    entry = entries[index]
    kind = entry["kind"]
    if "kind" in patch and patch.get("kind") is not None:
        new_kind = _normalize_kind(patch["kind"])
        if new_kind != kind:
            if new_kind == "image":
                candidate_asset = str(patch.get("asset_id") or entry.get("asset_id") or "").strip()
                if not candidate_asset:
                    raise InboxError("将条目改为图片类型需要提供 asset_id。", code="missing-asset")
            else:
                entry["asset_id"] = ""
                entry["filename"] = ""
            kind = new_kind
            entry["kind"] = kind
    if "title" in patch:
        entry["title"] = single_line(patch.get("title") or "", _TITLE_LIMIT)
    if "text" in patch:
        entry["text"] = clip_text(patch.get("text") or "", _TEXT_LIMIT).strip()
    if "tags" in patch:
        entry["tags"] = normalize_tags(patch.get("tags"))
    if "source_url" in patch:
        entry["source_url"] = _normalize_url(patch.get("source_url"))
    if kind == "image":
        if "asset_id" in patch:
            candidate = str(patch.get("asset_id") or "").strip()
            if candidate:
                _require_asset(base, candidate)
            entry["asset_id"] = candidate
        if "filename" in patch:
            entry["filename"] = safe_filename(patch.get("filename") or "", fallback="") if patch.get("filename") else ""
        if not entry.get("asset_id"):
            raise InboxError("图片条目必须关联素材（asset_id）。", code="missing-asset")
        if not entry.get("title"):
            try:
                asset = _require_asset(base, entry["asset_id"])
                entry["title"] = str(asset.get("title") or "")
                if not entry.get("filename"):
                    entry["filename"] = str(asset.get("original_name") or "")
            except InboxError:
                pass
    else:
        if not (entry.get("title") or entry.get("text") or entry.get("source_url")):
            raise InboxError("条目内容为空：请至少保留标题、正文或来源链接。", code="empty-entry")
    entry["updated_at"] = now_iso()
    entries[index] = entry
    _save(base, entries)
    return entry


def delete_entry(base: Any, entry_id: Any, *, confirm: bool = False) -> dict[str, Any]:
    """Delete an inbox entry (explicit confirmation required).  Linked assets are kept."""
    if confirm is not True:
        raise InboxError("删除收件箱条目需要显式确认（confirm=True）。", code="confirm-required")
    entries = _load(base)
    index = _find_index(entries, entry_id)
    entry = entries.pop(index)
    _save(base, entries)
    return {"deleted": True, "entry_id": entry.get("id") or "", "entry": entry}


# ---------------------------------------------------------------------------
# Promote
# ---------------------------------------------------------------------------


def _load_drafts_module() -> Any:
    """Lazily import ``creation_drafts``; raise a clear, actionable error if absent."""
    existing = sys.modules.get("creation_drafts")
    if existing is not None:
        module = existing
    else:
        try:
            spec = importlib.util.find_spec("creation_drafts")
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            raise InboxError(
                "草稿模块 creation_drafts 尚不可用，无法转为草稿。请先完成 V4.3 草稿模块（creation_drafts.py）的部署，或把内容复制到草稿箱手动新建。",
                code="drafts-unavailable",
                status=503,
            )
        try:
            module = importlib.import_module("creation_drafts")
        except ImportError as exc:
            raise InboxError(
                f"草稿模块 creation_drafts 依赖缺失，无法转为草稿：{single_line(exc, 200)}。请先在仓库根目录执行 pip install -r requirements.txt 后重试。",
                code="drafts-unavailable",
                status=503,
            ) from exc
    if not callable(getattr(module, "create_draft", None)):
        raise InboxError(
            "草稿模块 creation_drafts 缺少 create_draft 接口，无法转为草稿；请更新仓库代码后重试。",
            code="drafts-unavailable",
            status=503,
        )
    return module


def _first_line(text: str) -> str:
    for line in str(text or "").splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            return stripped
    return ""


def _draft_payload(entry: dict[str, Any]) -> dict[str, Any]:
    kind = entry.get("kind") or "inspiration"
    text = str(entry.get("text") or "")
    title = str(entry.get("title") or "").strip()
    source_url = str(entry.get("source_url") or "").strip()
    content = text
    if kind == "reference":
        if source_url:
            prefix = content.rstrip() + "\n\n" if content.strip() else ""
            content = prefix + f"来源：<{source_url}>"
        if not title:
            title = single_line(_first_line(text), 60) or "参考文献"
    elif kind == "inspiration":
        if not title:
            title = single_line(_first_line(text), 40) or "灵感草稿"
    else:  # draft
        if not title:
            title = single_line(_first_line(text), 60) or "未命名草稿"
    payload: dict[str, Any] = {
        "title": single_line(title, 160) or "未命名草稿",
        "content": content,
        "tags": list(entry.get("tags") or []),
        "kind": "article",
        "source": f"inbox:{entry.get('id') or ''}",
        "collection": "收件箱",
        "date": today_iso(),
    }
    return payload


def promote_entry(base: Any, entry_id: Any) -> dict[str, Any]:
    """Promote an inbox entry.

    * ``image`` → returns ``{"asset": ...}`` (the linked media asset).
    * ``inspiration`` / ``draft`` / ``reference`` → calls
      ``creation_drafts.create_draft`` (lazy import) and returns ``{"draft": ...}``.

    The entry records the promotion in ``promoted = {"type", "id", "at"}``.
    """
    entries = _load(base)
    index = _find_index(entries, entry_id)
    entry = entries[index]
    kind = entry.get("kind") or "inspiration"
    if kind == "image":
        asset_id = str(entry.get("asset_id") or "").strip()
        if not asset_id:
            raise InboxError("图片条目没有关联素材，无法转为素材。", code="missing-asset")
        try:
            asset = media_library.get_asset(base, asset_id)
        except CreationError as exc:
            raise InboxError(f"关联素材不存在：{asset_id}。", code="missing-asset", status=404) from exc
        entry["promoted"] = {"type": "asset", "id": asset_id, "at": now_iso()}
        entry["updated_at"] = now_iso()
        entries[index] = entry
        _save(base, entries)
        return {"asset": asset, "entry": entry}

    drafts = _load_drafts_module()
    payload = _draft_payload(entry)
    try:
        draft = drafts.create_draft(base, payload)
    except CreationError:
        raise
    except Exception as exc:
        raise InboxError(
            f"转换为草稿失败：{single_line(exc, 200) or type(exc).__name__}",
            code="promote-failed",
            status=500,
        ) from exc
    if not isinstance(draft, dict):
        raise InboxError("草稿模块返回了无法识别的结果，条目未标记为已转换。", code="promote-failed", status=500)
    entry["promoted"] = {"type": "draft", "id": str(draft.get("id") or ""), "at": now_iso()}
    entry["updated_at"] = now_iso()
    entries[index] = entry
    _save(base, entries)
    return {"draft": draft, "entry": entry}
