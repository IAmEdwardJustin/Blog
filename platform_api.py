"""JSON dispatcher for the local V4.3 creation platform.

``studio.py`` exposes one same-origin endpoint, ``POST /api/manage/platform``.
This module owns the public action names and maps them onto the independent
modules (interactive, media, portfolio, ops).  It never pushes to Git, never
talks to the network and never writes outside the repository + local state.
"""

from __future__ import annotations

import base64
import binascii
from pathlib import Path
from typing import Any

import creation_common as common
from creation_common import CreationError, atomic_write_json, clip_text, read_json, safe_slug, single_line


class PlatformApiError(Exception):
    def __init__(self, status: int, message: str, detail: str | None = None):
        super().__init__(message)
        self.status = int(status)
        self.message = message
        self.detail = detail


def _require_confirm(data: dict[str, Any], what: str = "此操作") -> None:
    if data.get("confirm") is not True:
        raise PlatformApiError(400, f"{what}需要明确确认。")


def _b64(data: dict[str, Any], key: str = "data_base64", *, required: bool = True, limit: int = common.MAX_IMPORT_BYTES) -> bytes:
    raw = data.get(key)
    if raw is None:
        if required:
            raise PlatformApiError(400, "缺少文件内容。")
        return b""
    if not isinstance(raw, str):
        raise PlatformApiError(400, "文件内容格式不正确。")
    if len(raw) > limit * 2:
        raise PlatformApiError(413, "文件过大。", f"单个导入文件上限 {common.human_size(limit)}。")
    try:
        value = base64.b64decode(raw, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise PlatformApiError(400, "文件内容不是有效的 base64。") from exc
    if len(value) > limit:
        raise PlatformApiError(413, "文件过大。", f"单个导入文件上限 {common.human_size(limit)}。")
    return value


def _issue_summary(issues: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "errors": sum(1 for item in issues if item.get("level") == "error"),
        "warnings": sum(1 for item in issues if item.get("level") == "warn"),
        "infos": sum(1 for item in issues if item.get("level") == "info"),
    }


def _dashboard(base: Path) -> dict[str, Any]:
    import build
    import creation_drafts
    import creation_inbox
    import media_library
    import platform_schedule
    import works_registry

    drafts = creation_drafts.list_drafts(base)
    works = works_registry.list_all(base)
    assets = media_library.list_assets(base)
    inbox = creation_inbox.list_entries(base)
    schedule = platform_schedule.list_tasks(base)
    try:
        posts, _ = build.load_posts()
    except Exception:
        posts = []
    published_posts = [post for post in posts if not post.draft]
    pending_translation = [
        {
            "slug": post.slug,
            "title": post.title or post.title_en,
            "date": post.date_iso,
            "section": post.section,
        }
        for post in published_posts
        if not post.content_en.strip()
    ]
    recent = sorted(
        (
            {
                "slug": post.slug,
                "title": post.title or post.title_en,
                "date": post.date_iso,
                "draft": bool(post.draft),
                "mtime": post.source.stat().st_mtime if post.source.exists() else 0,
            }
            for post in posts
        ),
        key=lambda item: item["mtime"],
        reverse=True,
    )[:8]
    for item in recent:
        item.pop("mtime", None)
    published_works = [work for work in works if work.get("public_state") or work.get("visibility") == "public"]
    return {
        "ok": True,
        "stats": {
            "drafts": len(drafts),
            "pending_translation": len(pending_translation),
            "recent": len(recent),
            "published_works": len(published_works),
            "works": len(works),
            "assets": len(assets),
            "inbox": len(inbox),
            "scheduled": sum(1 for task in schedule if task.get("status") == "waiting"),
        },
        "drafts": drafts,
        "pending_translation": pending_translation,
        "recent": recent,
        "articles": [{"slug": p.slug, "title": p.title or p.title_en, "section": p.section} for p in published_posts],
        "published": published_works,
        "works": works,
        "assets": assets[:50],
        "inbox": inbox[:20],
        "schedule": schedule,
        "limits": {"public_file_bytes": common.MAX_PUBLIC_FILE_BYTES},
        "schedule_note": "本地排期只在本机 Studio 运行时执行；关机或退出期间不会执行，下次启动会补发本地发布；不会推送或部署生产站点。",
    }


def _list_works_combined(base: Path) -> list[dict[str, Any]]:
    import interactive
    import works_registry

    registry = works_registry.list_all(base)
    by_id = {str(item.get("id")): item for item in registry}
    for item in interactive.list_works(base):
        work = dict(item.get("work") or item)
        work_id = str(work.get("id") or "")
        if not work_id:
            continue
        merged = dict(by_id.get(work_id, {}))
        merged.update(work)
        merged["has_interactive"] = True
        merged["processed_bytes"] = item.get("processed_bytes") or item.get("total_bytes") or 0
        merged["public_state"] = bool(by_id.get(work_id, {}).get("public_state"))
        by_id[work_id] = merged
    return list(by_id.values())


def _media_report(base: Path) -> dict[str, Any]:
    import media_library

    try:
        report = media_library.size_report(base)
    except Exception:
        report = {}
    try:
        refs = media_library.references(base)
    except Exception:
        refs = {}
    return {"report": report, "references": refs}


def handle(base: str | Path, data: dict[str, Any]) -> dict[str, Any]:
    """Dispatch one platform action.  Raises ``PlatformApiError`` for safe UI messages."""
    if not isinstance(data, dict):
        raise PlatformApiError(400, "请求必须是 JSON 对象。")
    root = Path(base)
    action = str(data.get("action") or "").strip()
    if not action:
        raise PlatformApiError(400, "缺少操作名称。")
    try:
        return _dispatch(root, action, data)
    except PlatformApiError:
        raise
    except CreationError as exc:
        raise PlatformApiError(exc.status, exc.message, None) from exc


def backup_download(base: str | Path, backup_id: str) -> tuple[Path, str]:
    """Return the local backup ZIP path and a safe download filename."""
    import platform_backup

    clean = str(backup_id or "").strip()
    if not clean or not all(ch.isalnum() or ch in "-_." for ch in clean) or ".." in clean:
        raise PlatformApiError(400, "备份标识无效。")
    getter = getattr(platform_backup, "backup_path", None)
    if callable(getter):
        path = Path(getter(base, clean))
    else:
        rows = platform_backup.list_backups(base)
        match = next((row for row in rows if str(row.get("id") or "") == clean), None)
        if not match or not match.get("path"):
            raise PlatformApiError(404, "找不到该备份。")
        path = Path(str(match["path"]))
    if not path.is_file():
        raise PlatformApiError(404, "找不到该备份。")
    return path, path.name


def _dispatch(base: Path, action: str, data: dict[str, Any]) -> dict[str, Any]:
    # ---- system / dashboard / templates ---------------------------------
    if action == "system.info":
        return {
            "ok": True,
            "limits": {
                "public_file_bytes": common.MAX_PUBLIC_FILE_BYTES,
                "import_bytes": common.MAX_IMPORT_BYTES,
            },
            "schedule_note": "本地排期只在本机 Studio 运行时执行；关机或退出期间不会执行，下次启动会补发本地发布；不会推送或部署生产站点。",
        }
    if action == "sheet.read":
        from sheet_import import sheet
        try:
            return {"ok": True, "rows": sheet(data.get("data_base64", ""))}
        except ImportError as exc:
            raise PlatformApiError(422, "请安装 requirements-studio.txt 中的 Excel 依赖") from exc
        except Exception as exc:
            raise PlatformApiError(422, str(exc) if type(exc) is ValueError else "工作簿损坏或不支持，请粘贴表格") from exc
    if action == "dashboard":
        return _dashboard(base)
    if action == "templates":
        import creation_templates

        return {"ok": True, "templates": creation_templates.list_templates()}

    # ---- private drafts ---------------------------------------------------
    if action.startswith("draft."):
        import creation_drafts

        op = action.split(".", 1)[1]
        if op == "list":
            return {"ok": True, "drafts": creation_drafts.list_drafts(base)}
        if op == "get":
            return {"ok": True, "draft": creation_drafts.get_draft(base, str(data.get("id") or ""))}
        if op == "save":
            payload = data.get("draft") if isinstance(data.get("draft"), dict) else {k: v for k, v in data.items() if k not in {"action"}}
            draft_id = str(payload.get("id") or data.get("id") or "")
            if draft_id:
                # 未发布的草稿在改标题时同步一个可读/唯一的 slug；默认占位标题不会让多份
                # 新草稿共用同一个发布文件名。已发布草稿保持原 slug，避免破坏旧链接。
                try:
                    current = creation_drafts.get_draft(base, draft_id)
                except Exception:
                    current = None
                if isinstance(current, dict) and not current.get("published") and "slug" not in payload:
                    if "title" in payload or "title_en" in payload:
                        title_value = payload.get("title") or payload.get("title_en") or current.get("title") or ""
                        if str(title_value).strip() in {"", "未命名草稿", "未命名", "Untitled", "Untitled Draft"}:
                            payload["slug"] = "draft-" + common.new_id()
                        else:
                            payload["slug"] = common.safe_slug(title_value, fallback="draft", max_length=80)
                return {"ok": True, "draft": creation_drafts.save_draft(base, draft_id, payload)}
            if not payload.get("slug"):
                title_value = str(payload.get("title") or payload.get("title_en") or "").strip()
                if title_value in {"", "未命名草稿", "未命名", "Untitled", "Untitled Draft"}:
                    payload = {**payload, "slug": "draft-" + common.new_id()}
            return {"ok": True, "draft": creation_drafts.create_draft(base, payload)}
        if op == "delete":
            _require_confirm(data, "删除草稿")
            return {"ok": True, **creation_drafts.delete_draft(base, str(data.get("id") or ""), confirm=True)}
        if op == "preview":
            return {"ok": True, **creation_drafts.preview_draft(base, str(data.get("id") or ""), str(data.get("lang") or "zh"))}
        if op == "check":
            return {"ok": True, **creation_drafts.check_draft(base, str(data.get("id") or ""))}
        if op == "publish":
            _require_confirm(data, "发布草稿")
            return {"ok": True, **creation_drafts.publish_draft(base, str(data.get("id") or ""), confirm=True)}
        if op == "versions":
            return {"ok": True, "versions": creation_drafts.list_draft_versions(base, str(data.get("id") or ""))}
        if op == "rollback":
            _require_confirm(data, "回滚草稿")
            return {"ok": True, "draft": creation_drafts.rollback_draft(base, str(data.get("id") or ""), str(data.get("version_id") or ""), confirm=True)}
        raise PlatformApiError(404, "未知的草稿操作。")

    if action == "post.check":
        import platform_ops

        return {"ok": True, **platform_ops.check_target(base, "post", str(data.get("slug") or ""))}
    if action == "post.versions":
        import creation_drafts

        return {"ok": True, "versions": creation_drafts.list_post_versions(base, str(data.get("slug") or ""))}
    if action == "post.rollback":
        import creation_drafts

        _require_confirm(data, "回滚文章")
        return {"ok": True, **creation_drafts.rollback_post(base, str(data.get("slug") or ""), str(data.get("version_id") or ""), confirm=True)}

    # ---- inbox ------------------------------------------------------------
    if action.startswith("inbox."):
        import creation_inbox

        op = action.split(".", 1)[1]
        if op == "list":
            return {"ok": True, "entries": creation_inbox.list_entries(base)}
        if op == "add":
            entry = data.get("entry") if isinstance(data.get("entry"), dict) else {}
            raw = _b64(data, "data_base64", required=False)
            filename = str(data.get("filename") or entry.get("filename") or "")
            if raw and not filename:
                filename = "inbox-upload"
            result = creation_inbox.add_entry(
                base,
                kind=str(entry.get("kind") or data.get("kind") or "inspiration"),
                title=str(entry.get("title") or data.get("title") or ""),
                text=str(entry.get("text") or data.get("text") or ""),
                tags=entry.get("tags") or data.get("tags"),
                asset_id=str(entry.get("asset_id") or data.get("asset_id") or ""),
                source_url=str(entry.get("source_url") or data.get("source_url") or ""),
                data=raw or None,
                filename=filename,
            )
            return {"ok": True, "entry": result.get("entry", result), **{k: v for k, v in result.items() if k != "entry"}}
        if op == "update":
            entry = data.get("entry") if isinstance(data.get("entry"), dict) else {}
            entry_id = str(entry.get("id") or data.get("id") or "")
            return {"ok": True, "entry": creation_inbox.update_entry(base, entry_id, entry)}
        if op == "delete":
            _require_confirm(data, "删除收件箱条目")
            return {"ok": True, **creation_inbox.delete_entry(base, str(data.get("id") or ""), confirm=True)}
        if op == "promote":
            return {"ok": True, **creation_inbox.promote_entry(base, str(data.get("id") or ""))}
        raise PlatformApiError(404, "未知的收件箱操作。")

    # ---- media ------------------------------------------------------------
    if action.startswith("media."):
        import media_library

        op = action.split(".", 1)[1]
        if op == "list":
            report = _media_report(base)
            return {"ok": True, "assets": media_library.list_assets(base), **report}
        if op == "add":
            raw = _b64(data, "data_base64")
            result = media_library.add_asset(
                base,
                filename=str(data.get("filename") or "upload"),
                data=raw,
                title=str(data.get("title") or ""),
                tags=data.get("tags"),
                source="studio",
                visibility="private",
            )
            return {"ok": True, **result}
        if op == "compress":
            return {"ok": True, "asset": media_library.compress_asset(base, str(data.get("id") or ""), data.get("options") if isinstance(data.get("options"), dict) else None)}
        if op == "select_public":
            asset = media_library.select_public(base, str(data.get("id") or ""), str(data.get("variant") or "derivative"), data.get("filename"))
            return {"ok": True, "asset": asset, "public_path": (asset.get("public") or {}).get("path"), "public_url": (asset.get("public") or {}).get("url")}
        if op == "unselect_public":
            return {"ok": True, "asset": media_library.unselect_public(base, str(data.get("id") or ""))}
        if op == "delete":
            _require_confirm(data, "删除素材")
            return {"ok": True, **media_library.delete_asset(base, str(data.get("id") or ""), confirm=True)}
        if op == "references":
            refs = media_library.references(base)
            return {"ok": True, **refs, "report": media_library.size_report(base)}
        raise PlatformApiError(404, "未知的素材操作。")

    # ---- imports ----------------------------------------------------------
    if action.startswith("import."):
        import creation_importers

        op = action.split(".", 1)[1]
        if op == "markdown":
            files = data.get("files")
            if not isinstance(files, list):
                raise PlatformApiError(400, "请提供 Markdown 文件列表。")
            return {"ok": True, **creation_importers.import_markdown_folder(base, files, collection=str(data.get("collection") or ""))}
        if op == "word":
            raw = _b64(data, "data_base64")
            return {"ok": True, **creation_importers.import_word(base, filename=str(data.get("filename") or "document.docx"), data=raw)}
        if op == "images":
            files = data.get("files")
            if not isinstance(files, list):
                raise PlatformApiError(400, "请提供图片列表。")
            decoded = []
            for item in files[:200]:
                if not isinstance(item, dict):
                    continue
                decoded.append({"name": str(item.get("name") or "image"), "data_base64": item.get("data_base64") or ""})
            return {"ok": True, **creation_importers.import_images(base, decoded, title_prefix=str(data.get("title_prefix") or ""))}
        raise PlatformApiError(404, "未知的导入类型。")

    # ---- interactive works ------------------------------------------------
    if action.startswith("interactive."):
        import interactive
        import platform_ops
        import works_registry

        op = action.split(".", 1)[1]
        if op == "list":
            items = []
            for item in interactive.list_works(base):
                work = dict(item.get("work") or item)
                wid = str(work.get("id") or "")
                entry = works_registry.get_work(base, wid)
                work["public_state"] = bool(entry and entry.get("public"))
                items.append({"work": work, "processed_bytes": item.get("processed_bytes") or item.get("total_bytes") or 0})
            return {"ok": True, "works": items}
        if op == "import":
            raw = _b64(data, "data_base64")
            result = interactive.import_source(
                base,
                filename=str(data.get("filename") or "work.html"),
                data=raw,
                source_name=str(data.get("source_name") or data.get("filename") or ""),
                title=str(data.get("title") or ""),
                title_en=str(data.get("title_en") or ""),
                summary=str(data.get("summary") or ""),
                summary_en=str(data.get("summary_en") or ""),
                category=str(data.get("category") or "interactive"),
                tags=data.get("tags"),
                date=str(data.get("date") or ""),
                cover=str(data.get("cover") or ""),
                license=str(data.get("license") or ""),
                credits=str(data.get("credits") or ""),
                work_id=str(data.get("work_id") or ""),
                metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else None,
            )
            return {"ok": True, **result}
        if op == "get":
            return {"ok": True, **interactive.get_work(base, str(data.get("id") or ""))}
        if op == "update":
            metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {k: v for k, v in data.items() if k not in {"action", "id"}}
            return {"ok": True, "work": interactive.update_metadata(base, str(data.get("id") or ""), metadata)}
        if op == "preflight":
            return {"ok": True, "report": interactive.preflight(base, str(data.get("id") or ""))}
        if op == "publish":
            _require_confirm(data, "发布交互作品")
            result = platform_ops.publish_work(base, str(data.get("id") or ""), confirm=True, public_assets=data.get("public_assets"))
            return {"ok": True, **result}
        if op == "rollback":
            _require_confirm(data, "回滚交互作品")
            version_id = str(data.get("version_id") or data.get("version") or "")
            return {"ok": True, **platform_ops.rollback_work(base, str(data.get("id") or ""), version_id, confirm=True)}
        if op == "versions":
            work_id = str(data.get("id") or "")
            return {
                "ok": True,
                "versions": works_registry.list_versions(base, work_id),
                "releases": interactive.list_releases(base, work_id),
            }
        if op == "remove_public":
            _require_confirm(data, "下架交互作品")
            result = platform_ops.unpublish_work(base, str(data.get("id") or ""), confirm=True)
            return {"ok": True, **result}
        raise PlatformApiError(404, "未知的交互作品操作。")

    # ---- works ------------------------------------------------------------
    if action.startswith("work."):
        import platform_ops
        import works_registry

        op = action.split(".", 1)[1]
        if op == "list":
            return {"ok": True, "works": _list_works_combined(base)}
        if op == "get":
            work_id = str(data.get("id") or "")
            entry = works_registry.get_work(base, work_id)
            if not entry:
                try:
                    import interactive

                    fresh = interactive.get_work(base, work_id)
                    work = fresh.get("work") if isinstance(fresh, dict) else None
                    if isinstance(work, dict) and work:
                        entry = {"work": work, "is_private": True, "public": False}
                except Exception:
                    entry = None
            if not entry:
                raise PlatformApiError(404, "找不到该作品。")
            return {"ok": True, "work": entry["work"], "is_private": entry.get("is_private"), "public": entry.get("public"), "versions": works_registry.list_versions(base, work_id)}
        if op == "save":
            payload = data.get("work") if isinstance(data.get("work"), dict) else {k: v for k, v in data.items() if k not in {"action"}}
            return {"ok": True, "work": works_registry.save_work(base, payload)}
        if op == "publish":
            _require_confirm(data, "发布作品")
            return {"ok": True, **platform_ops.publish_work(base, str(data.get("id") or ""), confirm=True)}
        if op == "check":
            return {"ok": True, **platform_ops.check_target(base, "work", str(data.get("id") or ""))}
        if op == "unpublish":
            _require_confirm(data, "下架作品")
            return {"ok": True, **platform_ops.unpublish_work(base, str(data.get("id") or ""), confirm=True)}
        if op == "rollback":
            _require_confirm(data, "回滚作品")
            return {"ok": True, **platform_ops.rollback_work(base, str(data.get("id") or ""), str(data.get("version_id") or ""), confirm=True)}
        if op == "versions":
            return {"ok": True, "versions": works_registry.list_versions(base, str(data.get("id") or ""))}
        if op == "export":
            return {"ok": True, **platform_ops.export_work(base, str(data.get("id") or ""), str(data.get("format") or "json"))}
        raise PlatformApiError(404, "未知的作品操作。")

    # ---- ops: checks, backup, export, schedule -----------------------------
    if action.startswith("ops."):
        op = action.split(".", 1)[1]
        if op == "check":
            import platform_ops

            return {"ok": True, **platform_ops.check_target(base, str(data.get("target_type") or "work"), str(data.get("id") or ""))}
        if op == "backup.create":
            import platform_backup

            return {"ok": True, "backup": platform_backup.create_backup(base, note=str(data.get("note") or ""))}
        if op == "backup.list":
            import platform_backup

            return {"ok": True, "backups": platform_backup.list_backups(base)}
        if op == "backup.verify":
            import platform_backup

            return {"ok": True, **platform_backup.verify_backup(base, str(data.get("id") or ""))}
        if op == "backup.restore":
            import platform_backup

            _require_confirm(data, "恢复备份")
            target = data.get("target_dir")
            return {"ok": True, **platform_backup.restore_backup(base, str(data.get("id") or ""), target_dir=str(target) if target else None, confirm=True)}
        if op == "export":
            import platform_ops

            target_type = str(data.get("target_type") or "portfolio")
            fmt = str(data.get("format") or "json")
            if target_type == "draft":
                return {"ok": True, **platform_ops.export_draft(base, str(data.get("id") or ""), fmt)}
            if target_type == "work":
                return {"ok": True, **platform_ops.export_work(base, str(data.get("id") or ""), fmt)}
            return {"ok": True, **platform_ops.export_portfolio(base, fmt)}
        if op.startswith("schedule."):
            import platform_schedule

            sub = op.split(".", 1)[1]
            if sub == "add":
                task = platform_schedule.add_task(base, target_type=str(data.get("target_type") or "draft"), target_id=str(data.get("id") or data.get("target_id") or ""), due=str(data.get("due") or ""))
                return {"ok": True, "task": task, "queue": platform_schedule.list_tasks(base)}
            if sub == "list":
                return {"ok": True, "queue": platform_schedule.list_tasks(base)}
            if sub == "cancel":
                _require_confirm(data, "取消排期")
                return {"ok": True, **platform_schedule.cancel_task(base, str(data.get("id") or data.get("task_id") or ""), confirm=True)}
            if sub == "tick":
                return {"ok": True, **platform_schedule.tick(base)}
            raise PlatformApiError(404, "未知的排期操作。")
        raise PlatformApiError(404, "未知的发布/备份操作。")

    raise PlatformApiError(404, "未知的平台操作。")
