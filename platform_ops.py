"""Publishing checks, work publish/unpublish/rollback and safe exports.

This module is the orchestration layer between the private works registry, the
interactive-work pipeline and the public site tree:

* :func:`check_work` / :func:`check_target` — metadata validation, interactive
  preflight, privacy and credential scanning.
* :func:`publish_work` — explicit, confirm-gated publishing.  Interactive works
  are published as *resources* first and *metadata* second; if the metadata step
  fails, every public file copied by this call is rolled back (previous public
  files restored, previous release pointer restored).
* :func:`unpublish_work` — take a work off the public registry (interactive
  resources are removed from ``static/`` as well).
* :func:`rollback_work` — restore an old metadata snapshot, and for interactive
  works restore the matching resource release too.
* :func:`export_work` / :func:`export_draft` / :func:`export_portfolio` — JSON,
  Markdown and HTML exports that never contain private drafts, snapshots,
  credentials or machine-local paths.

Nothing in this module runs git, pushes, deploys or touches the network.  The
optional modules ``works_registry`` / ``interactive`` are imported lazily so a
missing sibling module produces a clear Chinese error instead of an import
crash.
"""

from __future__ import annotations

import base64
import copy
import html
import importlib
import io
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import creation_common as common
import creation_drafts
import platform_schema as schema
import preflight
from creation_common import CreationError

__all__ = [
    "check_work",
    "check_target",
    "check_post",
    "publish_work",
    "unpublish_work",
    "rollback_work",
    "export_work",
    "export_draft",
    "export_portfolio",
]

_EXPORT_FORMATS = {"json": "json", "markdown": "markdown", "md": "markdown", "html": "html"}
_TEXT_ASSET_KINDS = {"html", "htm", "js", "mjs", "css", "json", "txt", "md", "xml", "svg", "map", "vtt"}
_MAX_SCAN_BYTES = 8 * 1024 * 1024
_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


# ---------------------------------------------------------------------------
# Lazy module access
# ---------------------------------------------------------------------------


def _module(name: str):
    """Import a sibling module lazily, with a clear error when it is missing."""

    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise CreationError(
            f"所需模块 {name} 尚未就绪：{exc}",
            code="module-missing",
            status=503,
        ) from exc


def _build():
    try:
        import build  # importing build requires the markdown dependency
    except ImportError as exc:  # pragma: no cover
        raise CreationError(
            "此操作需要 markdown 依赖；请先运行 python -m pip install -r requirements.txt。",
            code="dependency-missing",
            status=503,
        ) from exc
    return build


def _now() -> str:
    return common.now_iso()


def _base(base) -> Path:
    return Path(base)


def _pick(mapping, key, default=None):
    if isinstance(mapping, dict):
        return mapping.get(key, default)
    return default


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "是"}
    return bool(value)


def _summarize(issues: list[dict]) -> dict:
    return preflight.summarize(issues)


def _first_error(issues: list[dict]) -> str:
    for item in issues:
        if isinstance(item, dict) and item.get("level") == "error":
            return str(item.get("message") or item.get("code") or "检查未通过")
    return "检查未通过"


# ---------------------------------------------------------------------------
# Work resolution
# ---------------------------------------------------------------------------


def _extract_work(got) -> tuple[dict | None, bool]:
    """Extract ``(record, is_private)`` from a works_registry.get_work() result."""

    if not isinstance(got, dict):
        return None, False
    if isinstance(got.get("work"), dict) and got["work"]:
        return got["work"], bool(got.get("is_private", True))
    if got.get("id") or got.get("title"):
        return got, True
    return None, False


def _merge_interactive_record(old_private: dict | None, fresh: dict, *, freshness: dict | None = None) -> dict:
    """Merge the private registry record with the fresh interactive work record.

    The interactive pipeline persists its own ``work.json`` (metadata edits made
    in the interactive tab); the registry keeps ``state/works/<id>.json`` (edits
    made from the portfolio tab, plus the monotonic publish version).  The newer
    metadata wins, the interactive sub-record (entry, resource version …) always
    comes from the interactive pipeline, and the registry version is preserved so
    publishing stays monotonic.
    """

    fresh = copy.deepcopy(fresh) if isinstance(fresh, dict) else {}
    if not isinstance(old_private, dict) or not old_private:
        return fresh
    old = copy.deepcopy(old_private)
    # ``interactive.publish`` refreshes work.json's updated_at after copying
    # resources.  When deciding which metadata is newer, use the record captured
    # *before* publish (``freshness``); otherwise a portfolio-tab edit saved a
    # moment earlier would always lose to the freshly touched work.json.
    fresh_meta = copy.deepcopy(freshness) if isinstance(freshness, dict) else fresh
    fresh_updated = str(fresh_meta.get("updated_at") or "")
    old_updated = str(old.get("updated_at") or "")
    newer = fresh if fresh_updated >= old_updated else old
    record = dict(newer)
    record["interactive"] = dict(fresh.get("interactive") or newer.get("interactive") or {})
    record["version"] = max(_int(old.get("version"), 1), _int(fresh.get("version"), 1), 1)
    for key in ("created_at",):
        if old.get(key) and not record.get(key):
            record[key] = old[key]
    for key, value in old.items():
        if key in record or key in schema.PRIVATE_KEYS or key.startswith(("_", "private_", "staging_")):
            continue
        record[key] = value
    record["id"] = str(fresh.get("id") or old.get("id") or record.get("id") or "")
    return record


def _resolve_work(base_path: Path, work_id: str) -> dict:
    """Return the normalized work record (private first, then interactive state)."""

    wid = str(work_id or "").strip()
    if not wid or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", wid):
        raise CreationError("作品标识不合法。", code="bad-id")

    registry = None
    registry_missing = False
    try:
        registry = _module("works_registry")
    except CreationError as exc:
        if exc.code != "module-missing":
            raise
        registry_missing = True

    record: dict | None = None
    is_private = False
    if registry is not None:
        try:
            got = registry.get_work(base_path, wid)
        except CreationError:
            got = None
        except Exception:  # noqa: BLE001 - a broken record must not crash checks
            got = None
        record, is_private = _extract_work(got)

    interactive_missing = False
    need_interactive = record is None or record.get("kind") == "interactive"
    if need_interactive:
        try:
            inter = _module("interactive")
        except CreationError as exc:
            if exc.code != "module-missing":
                raise
            interactive_missing = True
            inter = None
        if inter is not None:
            fresh_work = None
            try:
                fresh = inter.get_work(base_path, wid)
                fresh_work = fresh.get("work") if isinstance(fresh, dict) else None
            except CreationError:
                fresh_work = None
            except Exception:  # noqa: BLE001
                fresh_work = None
            if isinstance(fresh_work, dict) and fresh_work:
                if record is not None and record.get("kind") == "interactive":
                    record = _merge_interactive_record(record if is_private else None, fresh_work)
                else:
                    record = fresh_work

    if record is None:
        if registry_missing and interactive_missing:
            raise CreationError(
                "作品模块尚未就绪（works_registry / interactive），无法读取作品。",
                code="module-missing",
                status=503,
            )
        raise CreationError(f"作品不存在：{wid}", code="work-not-found", status=404)
    return schema.normalize_work(record, base=base_path)


def _private_record(base_path: Path, registry, work_id: str) -> dict | None:
    """Return a deep copy of the private registry record, or None."""

    if registry is None:
        return None
    try:
        got = registry.get_work(base_path, work_id)
    except Exception:  # noqa: BLE001
        return None
    record, is_private = _extract_work(got)
    if record is not None and is_private:
        return copy.deepcopy(record)
    return None


def _current_interactive_version(base_path: Path, work_id: str, record: dict | None = None) -> int:
    if isinstance(record, dict):
        version = _int((record.get("interactive") or {}).get("version"), 0)
        if version > 0:
            return version
    try:
        inter = _module("interactive")
        fresh = inter.get_work(base_path, work_id)
        work = fresh.get("work") if isinstance(fresh, dict) else None
        if isinstance(work, dict):
            return _int((work.get("interactive") or {}).get("version"), 0)
    except Exception:  # noqa: BLE001
        pass
    return 0


# ---------------------------------------------------------------------------
# Privacy / credential scanning
# ---------------------------------------------------------------------------


def _flatten_texts(value, prefix: str, depth: int = 0):
    if depth > 4:
        return
    if isinstance(value, str):
        if value.strip():
            yield prefix, value
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _flatten_texts(item, f"{prefix}[{index}]", depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            low = key_text.lower()
            if low in schema.PRIVATE_KEYS or key_text.startswith(("_", "private_", "source_", "staging_", "raw_", "local_")):
                continue
            yield from _flatten_texts(item, f"{prefix}.{key_text}" if prefix else key_text, depth + 1)


def _scan_work_metadata(record: dict) -> list[dict]:
    issues: list[dict] = []
    skip = {
        "id", "kind", "category", "status", "visibility", "language", "template", "date", "updated",
        "version", "series_order", "created_at", "updated_at", "author", "series_order",
    }
    for key, value in record.items():
        if key in skip or key in schema.PRIVATE_KEYS or key.startswith(("_", "private_", "staging_")):
            continue
        for field, text in _flatten_texts(value, key):
            issues.extend(creation_drafts.scan_text(text, field=field, scope="metadata", privacy=True))
    return issues


def _scan_interactive_assets(base_path: Path, work_id: str, report: dict, inter) -> list[dict]:
    issues: list[dict] = []
    assets = report.get("assets") if isinstance(report, dict) else None
    if not isinstance(assets, list):
        return issues
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        rel = str(asset.get("path") or "")
        kind = str(asset.get("kind") or "").lower()
        ext = rel.rsplit(".", 1)[-1].lower() if "." in rel else ""
        if kind not in _TEXT_ASSET_KINDS and ext not in _TEXT_ASSET_KINDS:
            continue
        preview_file = getattr(inter, "preview_file", None)
        if not callable(preview_file):
            continue
        try:
            target = Path(preview_file(base_path, work_id, rel))
            if not target.is_file() or target.is_symlink():
                continue
            with open(target, "rb") as handle:
                data = handle.read(_MAX_SCAN_BYTES + 1)
        except Exception:  # noqa: BLE001 - unreadable assets are reported by preflight
            continue
        truncated = len(data) > _MAX_SCAN_BYTES
        text = data[:_MAX_SCAN_BYTES].decode("utf-8", errors="ignore")
        found = creation_drafts.scan_text(text, field=f"assets/{rel}", scope="content", privacy=True)
        if truncated and found:
            for item in found:
                item["message"] = item["message"] + "（仅扫描了文件前 8 MiB）"
        issues.extend(found)
    return issues


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def check_work(base, work_id) -> dict:
    """Metadata validation + interactive preflight + privacy/credential scan."""

    base_path = _base(base)
    wid = str(work_id or "").strip()
    record = _resolve_work(base_path, wid)
    kind = str(record.get("kind") or "article")
    metadata_issues: list[dict] = []
    for item in schema.validate_work(record, base=base_path):
        metadata_issues.append({"level": item.get("level", "warn"), "code": item.get("code", "metadata"), "message": item.get("message", ""), "field": item.get("field", "")})
    metadata_issues.extend(_scan_work_metadata(record))

    issues: list[dict] = list(metadata_issues)
    report = None
    assets: list = []
    if kind == "interactive":
        inter = _module("interactive")
        try:
            report = inter.preflight(base_path, wid)
        except CreationError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CreationError(f"交互作品预检失败：{type(exc).__name__}: {exc}", code="preflight-failed", status=500) from exc
        if not isinstance(report, dict):
            raise CreationError("交互作品预检返回了无法识别的结果。", code="preflight-failed", status=500)
        for item in report.get("issues") or []:
            if isinstance(item, dict):
                entry = {
                    "level": item.get("level", "info"),
                    "code": str(item.get("code") or "interactive"),
                    "message": str(item.get("message") or ""),
                    "field": str(item.get("field") or "interactive"),
                    "scope": "interactive",
                }
                issues.append(entry)
        assets = report.get("assets") if isinstance(report.get("assets"), list) else []
        issues.extend(_scan_interactive_assets(base_path, wid, report, inter))

    summary = _summarize(issues)
    return {
        "ok": summary["errors"] == 0,
        "target_type": "work",
        "target_id": wid,
        "kind": kind,
        "title": record.get("title", ""),
        "issues": issues,
        "summary": summary,
        "metadata_issues": metadata_issues,
        "preflight": report,
        "assets": assets,
        "checked_at": _now(),
    }


def _post_slug_candidates(path: Path, build) -> tuple[str, dict]:
    text = path.read_text(encoding="utf-8")
    meta, _ = build.parse_front_matter(text)
    stem = path.stem
    match = re.match(r"^(\d{4}-\d{2}-\d{2})[-_](.+)$", stem)
    raw = str(meta.get("slug") or (match.group(2) if match else stem))
    slug = build.sanitize_slug(raw) or raw
    return slug, meta


def _load_post_doc(path: Path, base_path: Path, build) -> dict:
    text = path.read_text(encoding="utf-8")
    meta, body = build.parse_front_matter(text)
    parts = re.split(r"(?m)^<!-- edward:en -->[ \t]*$", body)
    zh = parts[0].strip()
    en = parts[1].strip() if len(parts) >= 2 else ""
    marker_count = len(parts) - 1
    stem = path.stem
    match = re.match(r"^(\d{4}-\d{2}-\d{2})[-_](.+)$", stem)
    raw_slug = str(meta.get("slug") or (match.group(2) if match else stem))
    slug = build.sanitize_slug(raw_slug) or raw_slug
    title = str(meta.get("title") or "").strip()
    heading = re.search(r"^#\s+(.+)$", zh, flags=re.MULTILINE)
    if not title and heading:
        title = heading.group(1).strip()
        zh = re.sub(r"^#\s+.+\n?", "", zh, count=1, flags=re.MULTILINE).lstrip("\n")
    date = str(meta.get("date") or (match.group(1) if match else "")).strip()
    section = str(meta.get("section") or build.ORIGINAL_SECTIONS.get(slug, "") or "").strip()
    tags_value = meta.get("tags") or []
    if isinstance(tags_value, str):
        tags = [part.strip() for part in re.split(r"[,，]", tags_value) if part.strip()]
    else:
        tags = [str(part).strip() for part in tags_value if str(part).strip()] if isinstance(tags_value, list) else []
    return {
        "path": path,
        "rel": path.relative_to(base_path).as_posix(),
        "name": path.name,
        "slug": slug,
        "title": title,
        "title_en": str(meta.get("title_en") or "").strip(),
        "summary": str(meta.get("summary") or "").strip(),
        "summary_en": str(meta.get("summary_en") or "").strip(),
        "date": date,
        "section": section,
        "tags": tags,
        "cover": str(meta.get("cover") or "").strip(),
        "series": str(meta.get("series") or "").strip(),
        "series_order": meta.get("series_order") or 0,
        "as_of": str(meta.get("as_of") or "").strip(),
        "sources": meta.get("sources") or [],
        "references": meta.get("references") or [],
        "draft": _truthy(meta.get("draft")),
        "meta": meta,
        "content": zh,
        "content_en": en,
        "marker_count": marker_count,
        "raw": text,
    }


def _find_post(base_path: Path, slug: str) -> dict:
    build = _build()
    target = str(slug or "").strip()
    if not target:
        raise CreationError("缺少文章标识。", code="bad-id")
    posts_dir = base_path / "posts"
    if not posts_dir.is_dir():
        raise CreationError(f"文章不存在：{target}", code="post-not-found", status=404)
    wanted = build.sanitize_slug(target) or target
    for path in sorted(posts_dir.glob("*.md")):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            candidate, _ = _post_slug_candidates(path, build)
        except (OSError, UnicodeDecodeError):
            continue
        if candidate == wanted or candidate == target or path.name == target or path.stem == target:
            return _load_post_doc(path, base_path, build)
    raise CreationError(f"文章不存在：{target}", code="post-not-found", status=404)


def check_post(base, slug) -> dict:
    """Check an existing Markdown post in ``posts/`` with the shared preflight."""

    base_path = _base(base)
    doc = _find_post(base_path, slug)
    build = _build()
    issues: list[dict] = []
    if doc["marker_count"] > 1:
        issues.append(
            {
                "level": "error",
                "code": "duplicate-en-marker",
                "message": "正文中存在多个英文分隔标记（<!-- edward:en -->），构建会失败。",
                "field": "content",
            }
        )
    if doc["section"]:
        try:
            build.section_key(doc["section"])
        except Exception:  # noqa: BLE001 - BuildError
            issues.append(
                {
                    "level": "error",
                    "code": "bad-section",
                    "message": f"未知栏目「{doc['section'][:30]}」，构建时会报错。",
                    "field": "section",
                }
            )
    payload = {
        "title": doc["title"],
        "title_en": doc["title_en"],
        "summary": doc["summary"],
        "summary_en": doc["summary_en"],
        "content": doc["content"],
        "content_en": doc["content_en"],
        "slug": doc["slug"],
        "date": doc["date"],
        "section": doc["section"],
        "tags": doc["tags"],
        "cover": doc["cover"],
        "draft": doc["draft"],
        "as_of": doc["as_of"],
        "series": doc["series"],
        "series_order": doc["series_order"],
        "sources": doc["sources"],
    }
    try:
        issues.extend(preflight.run(payload, base=base_path))
    except Exception as exc:  # noqa: BLE001
        issues.append({"level": "info", "code": "preflight-incomplete", "message": f"发布前检查未能全部完成：{type(exc).__name__}", "field": ""})
    for key in ("content", "content_en"):
        issues.extend(creation_drafts.scan_text(doc[key], field=key, scope="content", privacy=False))
    for field in ("title", "title_en", "summary", "summary_en", "series", "cover"):
        issues.extend(creation_drafts.scan_text(doc[field], field=field, scope="metadata", privacy=True))
    for tag in doc["tags"]:
        issues.extend(creation_drafts.scan_text(str(tag), field="tags", scope="metadata", privacy=True))
    for index, item in enumerate(doc["references"] if isinstance(doc["references"], list) else []):
        line = creation_drafts._reference_line(item) if isinstance(item, dict) else str(item)
        issues.extend(creation_drafts.scan_text(line, field=f"references[{index}]", scope="metadata", privacy=True))
    summary = _summarize(issues)
    return {
        "ok": summary["errors"] == 0,
        "target_type": "post",
        "target_id": doc["slug"],
        "title": doc["title"],
        "path": doc["rel"],
        "issues": issues,
        "summary": summary,
        "checked_at": _now(),
    }


def check_target(base, target_type, target_id) -> dict:
    """Dispatch a publish check for ``draft`` / ``work`` / ``post`` / ``interactive``."""

    kind = str(target_type or "").strip().lower()
    tid = str(target_id or "").strip()
    if not tid:
        raise CreationError("缺少检查目标标识。", code="bad-id")
    if kind in {"draft", "drafts"}:
        return creation_drafts.check_draft(base, tid)
    if kind in {"work", "works"}:
        return check_work(base, tid)
    if kind == "interactive":
        result = check_work(base, tid)
        result["target_type"] = "interactive"
        return result
    if kind in {"post", "article", "posts"}:
        return check_post(base, tid)
    raise CreationError(f"未知的检查目标类型：{target_type}（可选 draft / work / post / interactive）。", code="bad-target-type")


# ---------------------------------------------------------------------------
# Public tree snapshots for safe rollback
# ---------------------------------------------------------------------------


def _public_interactive_dir(base_path: Path, work_id: str) -> Path:
    return base_path / "static" / "interactive" / work_id


def _snapshot_public_dir(base_path: Path, work_id: str) -> Path | None:
    """Copy ``static/interactive/<id>/`` to a temp dir; return its root or None."""

    source = _public_interactive_dir(base_path, work_id)
    if not source.is_dir():
        return None
    root = Path(tempfile.mkdtemp(prefix="edward-ops-public-"))
    try:
        shutil.copytree(source, root / "public")
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return root


def _restore_public_dir(base_path: Path, work_id: str, snapshot_root: Path) -> None:
    target = _public_interactive_dir(base_path, work_id)
    allowed_root = base_path / "static" / "interactive"
    if not common.is_within(target, allowed_root):
        raise CreationError("公开目录路径越界。", code="path-traversal", status=500)
    if target.exists():
        shutil.rmtree(target)
    common.ensure_dir(target.parent)
    shutil.copytree(snapshot_root / "public", target)


def _cleanup_public_snapshot(snapshot_root: Path | None) -> None:
    if snapshot_root is not None:
        shutil.rmtree(snapshot_root, ignore_errors=True)


def _rollback_interactive_public(
    base_path: Path,
    work_id: str,
    inter,
    snapshot_root: Path | None,
    old_inter_version: int,
    old_private: dict | None,
    registry,
    saved_private: bool,
) -> dict:
    """Best-effort rollback of everything a failed interactive publish changed."""

    info: dict = {"public_restored": False, "pointer_restored": False, "private_restored": False, "errors": []}
    target = _public_interactive_dir(base_path, work_id)
    try:
        if snapshot_root is not None:
            _restore_public_dir(base_path, work_id, snapshot_root)
        elif target.exists() and common.is_within(target, base_path / "static" / "interactive"):
            shutil.rmtree(target)
        info["public_restored"] = True
    except Exception as exc:  # noqa: BLE001
        info["errors"].append(f"公开文件回滚失败：{exc}")

    try:
        if old_inter_version and int(old_inter_version) > 0:
            inter.rollback(base_path, work_id, int(old_inter_version), confirm=True)
        else:
            inter.remove_public(base_path, work_id)
        info["pointer_restored"] = True
    except Exception as exc:  # noqa: BLE001
        info["errors"].append(f"交互版本指针回滚失败：{exc}")

    if registry is not None and saved_private:
        try:
            if old_private is not None:
                registry.save_work(base_path, copy.deepcopy(old_private))
            else:
                path = common.state_root(base_path) / "works" / f"{work_id}.json"
                if path.is_file() and common.is_within(path, common.state_root(base_path) / "works"):
                    path.unlink()
            info["private_restored"] = True
        except Exception as exc:  # noqa: BLE001
            info["errors"].append(f"私有作品记录回滚失败：{exc}")
    return info


def _derive_public_assets(report: dict, public_assets) -> list[str]:
    """Validate / default the explicit public asset selection for interactive works."""

    available: list[str] = []
    for asset in report.get("assets") or []:
        if isinstance(asset, dict) and asset.get("path"):
            available.append(str(asset["path"]))
        elif isinstance(asset, str):
            available.append(asset)
    if public_assets is None:
        # Scheduler / API convenience: an explicit confirm=True publish without a
        # list uses every asset reported by preflight (the Studio default).
        assets = list(available)
    elif isinstance(public_assets, str):
        assets = [public_assets]
    elif isinstance(public_assets, (list, tuple, set)):
        assets = [str(item) for item in public_assets]
    else:
        raise CreationError("public_assets 应为资源相对路径列表。", code="bad-public-assets")
    assets = common.dedupe(assets)
    if not assets:
        raise CreationError("发布交互作品前必须显式选择要公开的资源（public_assets 不能为空）。", code="public-assets-required")
    unknown = [item for item in assets if item not in available]
    if available and unknown:
        raise CreationError(
            "public_assets 包含预检报告之外的资源：" + "、".join(unknown[:5]),
            code="bad-public-assets",
        )
    return assets


# ---------------------------------------------------------------------------
# Publish / unpublish / rollback
# ---------------------------------------------------------------------------


def publish_work(base, work_id, *, confirm=False, public_assets=None) -> dict:
    """Explicitly publish a work to ``works.json`` (and ``static/interactive``).

    * ``confirm=True`` is mandatory.
    * Blocking checks (metadata, interactive preflight, privacy/credentials)
      must pass first.
    * Non-interactive works: metadata only (``works_registry.publish_work``).
    * Interactive works: ``interactive.publish`` first, then metadata.  If the
      metadata step fails, public files and the release pointer are rolled back
      to their previous state.
    * No git commit / push / deploy.
    """

    if confirm is not True:
        raise CreationError("发布作品需要显式确认（confirm=True）。", code="confirm-required")
    base_path = _base(base)
    wid = str(work_id or "").strip()
    report = check_work(base_path, wid)
    if not report["ok"]:
        errors = [item for item in report["issues"] if item.get("level") == "error"]
        error = CreationError(
            f"发布前检查未通过（{len(errors)} 个错误）：{_first_error(report['issues'])}",
            code="check-failed",
            status=422,
        )
        error.report = report
        raise error

    kind = str(report.get("kind") or "article")
    registry = _module("works_registry")
    if kind != "interactive":
        result = registry.publish_work(base_path, wid, confirm=True)
        return {
            "work_id": wid,
            "kind": kind,
            "published": True,
            "version": _pick(result, "version"),
            "registry": result,
            "interactive": None,
            "files": [],
            "check": report,
        }

    inter = _module("interactive")
    assets = _derive_public_assets(report, public_assets)
    old_private = _private_record(base_path, registry, wid)
    old_inter_version = _current_interactive_version(base_path, wid, old_private)
    snapshot_root = _snapshot_public_dir(base_path, wid)
    pre_publish_fresh = None
    try:
        pre = inter.get_work(base_path, wid)
        pre_publish_fresh = pre.get("work") if isinstance(pre, dict) else None
    except Exception:  # noqa: BLE001 - fall back to post-publish freshness
        pre_publish_fresh = None
    saved_private = False
    pub = None
    reg = None
    try:
        pub = inter.publish(base_path, wid, confirm=True, public_assets=assets)
        fresh = inter.get_work(base_path, wid)
        fresh_work = fresh.get("work") if isinstance(fresh, dict) else None
        if not isinstance(fresh_work, dict) or not fresh_work:
            raise CreationError("无法读取交互作品发布后的记录，已中止元数据发布。", code="publish-failed", status=500)
        record = (
            _merge_interactive_record(old_private, fresh_work, freshness=pre_publish_fresh)
            if old_private
            else copy.deepcopy(fresh_work)
        )
        record["id"] = wid
        if record.get("post"):
            import build
            import creation_drafts
            rows = creation_drafts._existing_post_files(base_path, build)
            if not any(p["slug"] == record["post"] and not p["draft"] for p in rows):
                raise CreationError("手记已改名、下架或仍为草稿，请重新选择或取消关联。", code="missing-note")
        registry.save_work(base_path, record)
        saved_private = True
        reg = registry.publish_work(base_path, wid, confirm=True)
    except Exception as exc:
        rollback = _rollback_interactive_public(
            base_path, wid, inter, snapshot_root, old_inter_version, old_private, registry, saved_private
        )
        _cleanup_public_snapshot(snapshot_root)
        if isinstance(exc, CreationError):
            try:
                exc.rollback = rollback
            except Exception:  # noqa: BLE001
                pass
            raise
        error = CreationError(
            f"交互作品发布失败，已回滚已复制的公开文件：{type(exc).__name__}: {exc}",
            code="publish-failed",
            status=500,
        )
        error.rollback = rollback
        raise error from exc
    _cleanup_public_snapshot(snapshot_root)
    return {
        "work_id": wid,
        "kind": "interactive",
        "published": True,
        "version": _pick(reg, "version", _pick(pub, "version")),
        "interactive_version": _pick(pub, "version"),
        "public_assets": assets,
        "interactive": pub,
        "registry": reg,
        "files": pub.get("files", []) if isinstance(pub, dict) else [],
        "check": report,
    }


def unpublish_work(base, work_id, *, confirm=False) -> dict:
    """Take a work off the public registry.  Interactive resources are removed
    from ``static/interactive/<id>/`` (state and release history are kept)."""

    if confirm is not True:
        raise CreationError("下架作品需要显式确认（confirm=True）。", code="confirm-required")
    base_path = _base(base)
    wid = str(work_id or "").strip()
    record = _resolve_work(base_path, wid)
    kind = str(record.get("kind") or "article")
    registry = _module("works_registry")
    if kind != "interactive":
        result = registry.unpublish_work(base_path, wid, confirm=True)
        return {"work_id": wid, "kind": kind, "unpublished": True, "interactive": None, "registry": result}

    inter = _module("interactive")
    old_inter_version = _current_interactive_version(base_path, wid, record)
    snapshot_root = _snapshot_public_dir(base_path, wid)
    removed = None
    reg = None
    try:
        removed = inter.remove_public(base_path, wid)
        reg = registry.unpublish_work(base_path, wid, confirm=True)
    except Exception as exc:
        rollback: dict = {"public_restored": False, "pointer_restored": False, "errors": []}
        try:
            if snapshot_root is not None:
                _restore_public_dir(base_path, wid, snapshot_root)
                rollback["public_restored"] = True
            if old_inter_version > 0:
                inter.rollback(base_path, wid, old_inter_version, confirm=True)
                rollback["pointer_restored"] = True
        except Exception as inner:  # noqa: BLE001
            rollback["errors"].append(str(inner))
        _cleanup_public_snapshot(snapshot_root)
        if isinstance(exc, CreationError):
            try:
                exc.rollback = rollback
            except Exception:  # noqa: BLE001
                pass
            raise
        raise CreationError(f"下架交互作品失败，已尽量恢复公开文件：{type(exc).__name__}: {exc}", code="unpublish-failed", status=500) from exc
    _cleanup_public_snapshot(snapshot_root)
    return {"work_id": wid, "kind": "interactive", "unpublished": True, "interactive": removed, "registry": reg}


def _version_work(version_record) -> dict:
    if not isinstance(version_record, dict):
        return {}
    for key in ("work", "record", "snapshot", "data"):
        value = version_record.get(key)
        if isinstance(value, dict) and value:
            return value
    return version_record


def rollback_work(base, work_id, version_id, *, confirm=False) -> dict:
    """Restore an old work version.

    Non-interactive: metadata only.  Interactive: the resource release recorded
    in the old version is restored first (``interactive.rollback``), then the
    metadata snapshot (``works_registry.rollback_work``).  If the metadata step
    fails the previous resources are put back.
    """

    if confirm is not True:
        raise CreationError("回滚作品需要显式确认（confirm=True）。", code="confirm-required")
    base_path = _base(base)
    wid = str(work_id or "").strip()
    vid = str(version_id or "").strip()
    if not vid:
        raise CreationError("缺少要回滚到的版本标识。", code="bad-version")
    record = _resolve_work(base_path, wid)
    kind = str(record.get("kind") or "article")
    registry = _module("works_registry")
    if kind != "interactive":
        result = registry.rollback_work(base_path, wid, vid, confirm=True)
        return {
            "work_id": wid,
            "kind": kind,
            "rolled_back": True,
            "version_id": vid,
            "version": _pick(result, "version"),
            "restored_from": vid,
            "registry": result,
            "interactive": None,
            "files": [],
        }

    inter = _module("interactive")
    version_record = registry.get_version(base_path, wid, vid)
    target_work = _version_work(version_record)
    if not target_work:
        raise CreationError(f"作品版本不存在或已损坏：{vid}", code="version-not-found", status=404)
    target_kind = str(target_work.get("kind") or "")
    target_inter_version = _int((target_work.get("interactive") or {}).get("version"), 0)
    if target_inter_version <= 0 and target_kind == "interactive":
        target_inter_version = _int(_pick(version_record, "interactive_version"), 0)
    prev_inter_version = _current_interactive_version(base_path, wid, record)

    resource_result = None
    if target_kind == "interactive" and target_inter_version > 0:
        previous_meta = inter.get_work(base_path, wid)["work"]
        if version_record.get("public") is False:
            resource_result = inter.remove_public(base_path, wid)
        else:
            resource_result = inter.rollback(base_path, wid, target_inter_version, confirm=True)
    try:
        if resource_result is not None:
            inter.update_metadata(base_path, wid, target_work)
        reg = registry.rollback_work(base_path, wid, vid, confirm=True)
    except Exception as exc:
        revert: dict = {"resources_reverted": False, "errors": []}
        if resource_result is not None:
            try:
                if prev_inter_version > 0:
                    inter.rollback(base_path, wid, prev_inter_version, confirm=True)
                else:
                    inter.remove_public(base_path, wid)
                inter.update_metadata(base_path, wid, previous_meta)
                revert["resources_reverted"] = True
            except Exception as inner:  # noqa: BLE001
                revert["errors"].append(str(inner))
        if isinstance(exc, CreationError):
            try:
                exc.rollback = revert
            except Exception:  # noqa: BLE001
                pass
            raise
        raise CreationError(f"回滚作品元数据失败：{type(exc).__name__}: {exc}", code="rollback-failed", status=500) from exc
    return {
        "work_id": wid,
        "kind": kind,
        "rolled_back": True,
        "version_id": vid,
        "version": _pick(reg, "version"),
        "restored_from": vid,
        "interactive_version": target_inter_version,
        "interactive": resource_result,
        "registry": reg,
        "files": resource_result.get("files", []) if isinstance(resource_result, dict) else [],
    }


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------


def _normalize_fmt(fmt, *, allowed=None) -> str:
    raw = str(fmt or "json").strip().lower()
    if raw == "zip" and allowed and "zip" in allowed:
        return "zip"
    canonical = _EXPORT_FORMATS.get(raw)
    if canonical is None or (allowed is not None and canonical not in allowed):
        raise CreationError(f"不支持的导出格式：{fmt}（可选 {' / '.join(sorted(allowed or _EXPORT_FORMATS))}）。", code="bad-format")
    return canonical


def _redact(text: str, base_path: Path | None = None) -> str:
    out = text
    if base_path is not None:
        root = str(base_path)
        variants = {root, root.replace("\\", "/"), root.replace("/", "\\")}
        for variant in sorted(variants, key=len, reverse=True):
            if variant and len(variant) > 3:
                out = out.replace(variant, "")
        for extra in {str(common.state_root(base_path)), str(Path.home())}:
            for variant in {extra, extra.replace("\\", "/"), extra.replace("/", "\\")}:
                if variant and len(variant) > 3:
                    out = out.replace(variant, "")
    out = creation_drafts._LOCAL_PATH_RE.sub("[本机路径已隐藏]", out)
    for _code, pattern, _label, _kind in creation_drafts._CREDENTIAL_RULES:
        out = pattern.sub("[凭据已隐藏]", out)
    return out


def _sanitize(value, base_path: Path | None = None, depth: int = 0):
    """Recursively drop private keys and redact secrets / local paths."""

    if depth > 10:
        return None
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            key_text = str(key)
            low = key_text.lower()
            if low in schema.PRIVATE_KEYS or low in common.PRIVATE_KEYS:
                continue
            if key_text.startswith(("_", "private_", "source_", "staging_", "raw_", "local_")):
                continue
            result[key_text] = _sanitize(item, base_path, depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [_sanitize(item, base_path, depth + 1) for item in value]
    if isinstance(value, str):
        return _redact(value, base_path)
    return value


def _file_stem(value) -> str:
    text = _FILENAME_SAFE_RE.sub("-", str(value or "item")).strip("-._")
    return text[:80] or "item"


def _json_text(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def _md_escape(text) -> str:
    return str(text or "").replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _page(title: str, body: str, *, lang: str = "zh-CN") -> str:
    style = (
        "body{margin:0;background:#f6f1e7;color:#2b2620;font-family:Georgia,'Songti SC','Noto Serif SC',serif;line-height:1.75}"
        "main{max-width:820px;margin:0 auto;padding:48px 24px}"
        "h1{font-size:1.9rem;line-height:1.3;margin:0 0 .4rem}"
        "h2{font-size:1.25rem;margin:2rem 0 .6rem;border-bottom:1px solid #d8cdb9;padding-bottom:.3rem}"
        "h3{font-size:1.05rem;margin:1.4rem 0 .4rem}"
        ".meta{color:#6b6152;font-size:.92rem;margin:.2rem 0}"
        ".summary{font-size:1.05rem;color:#3d372e;margin:1rem 0}"
        "blockquote{margin:1rem 0;padding:.4rem 1rem;border-left:3px solid #b9a37c;color:#4a4338}"
        "a{color:#8a5a2b}img{max-width:100%;height:auto}code{background:#efe7d8;padding:.1rem .3rem;border-radius:3px}"
        "pre{background:#efe7d8;padding:1rem;overflow:auto}hr{border:0;border-top:1px solid #d8cdb9;margin:2rem 0}"
        "footer{margin-top:3rem;color:#8a8172;font-size:.82rem}"
    )
    return (
        "<!DOCTYPE html>\n"
        f'<html lang="{html.escape(lang)}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{html.escape(str(title or '导出'))}</title>\n<style>{style}</style>\n</head>\n"
        f"<body>\n<main>\n{body}\n</main>\n</body>\n</html>\n"
    )


def _render_markdown_html(content: str, root: str = "") -> str:
    build = _build()
    try:
        body, _toc = build.markdown_to_html(content, root)
    except Exception as exc:  # noqa: BLE001
        raise CreationError(f"Markdown 渲染失败：{type(exc).__name__}: {exc}", code="export-failed", status=500) from exc
    return body


def _public_works(base_path: Path) -> list[dict]:
    raw = None
    try:
        registry = _module("works_registry")
        raw = registry.load_public(base_path)
    except CreationError as exc:
        if exc.code != "module-missing":
            raw = None
    except Exception:  # noqa: BLE001 - fall back to raw works.json
        raw = None
    if raw is None:
        works_file = base_path / "works.json"
        data = common.read_json(works_file, default=None)
        if data is None:
            if works_file.exists():
                raise CreationError(
                    "works.json 无法解析，已中止作品集导出；请先修复公开作品清单。",
                    code="works-invalid",
                    status=500,
                )
            data = []
        if isinstance(data, dict):
            data = data.get("works") or data.get("items") or []
        raw = data if isinstance(data, list) else []
    works: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            public = schema.public_work(item, base=base_path)
        except Exception:  # noqa: BLE001
            continue
        works.append(_sanitize(public, base_path))
    return works


def _public_post_index(base_path: Path) -> list[dict]:
    build = _build()
    posts_dir = base_path / "posts"
    if not posts_dir.is_dir():
        return []
    rows: list[dict] = []
    for path in sorted(posts_dir.glob("*.md")):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            doc = _load_post_doc(path, base_path, build)
        except (OSError, UnicodeDecodeError, Exception):  # noqa: BLE001 - skip unreadable posts
            continue
        if doc["draft"]:
            continue
        rows.append(
            {
                "slug": doc["slug"],
                "title": doc["title"],
                "title_en": doc["title_en"],
                "summary": doc["summary"],
                "summary_en": doc["summary_en"],
                "date": doc["date"],
                "section": doc["section"],
                "tags": doc["tags"],
                "path": doc["rel"],
                "url": f"/posts/{doc['slug']}.html",
                "kind": "article",
            }
        )
    rows.sort(key=lambda item: (item["date"] or "", item["slug"]), reverse=True)
    return [_sanitize(row, base_path) for row in rows]


def _interactive_href(work: dict) -> str:
    inter = work.get("interactive") if isinstance(work.get("interactive"), dict) else {}
    entry = str(inter.get("entry") or "index.html")
    try:
        safe_entry = common.safe_relpath(entry).as_posix()
    except CreationError:
        safe_entry = "index.html"
    wid = _file_stem(work.get("id") or "")
    return f"/static/interactive/{wid}/{safe_entry}"


def _work_markdown(public: dict, post_doc: dict | None, exported_at: str, base_path: Path) -> str:
    title = str(public.get("title") or public.get("id") or "未命名作品")
    lines: list[str] = [f"# {title}", ""]
    if public.get("title_en"):
        lines += [f"*{public['title_en']}*", ""]
    meta_rows = []
    for label, key in (("类型", "kind_label"), ("分类", "category"), ("日期", "date"), ("更新", "updated"), ("版本", "version"), ("许可", "license"), ("系列", "series"), ("作者", "author")):
        value = public.get(key)
        if value not in (None, "", 0, []):
            meta_rows.append(f"- {label}：{value}")
    if public.get("tags"):
        meta_rows.append("- 标签：" + "、".join(str(tag) for tag in public["tags"]))
    if meta_rows:
        lines += meta_rows + [""]
    if public.get("summary"):
        lines += ["## 摘要", "", str(public["summary"]), ""]
    if public.get("summary_en"):
        lines += ["## Summary", "", str(public["summary_en"]), ""]
    if public.get("description") and public.get("description") != public.get("summary"):
        lines += ["## 简介", "", str(public["description"]), ""]
    if public.get("credits"):
        lines += ["## 制作说明", "", str(public["credits"]), ""]
    if public.get("kind") == "interactive":
        lines += ["## 交互作品", "", f"- 入口：{_interactive_href(public)}", "- 说明：交互内容需在站点中运行；本导出只包含元数据，不包含脚本与资源文件。", ""]
    downloads = public.get("downloads") or []
    if downloads:
        lines += ["## 下载", ""]
        for item in downloads:
            if isinstance(item, dict) and item.get("path"):
                lines.append(f"- {item.get('label') or item.get('path')}：{item.get('path')}")
        lines.append("")
    if post_doc:
        lines += ["---", "", f"> 关联文章：{post_doc['title']}（{post_doc['rel']}）", ""]
        if post_doc["content"]:
            lines += [post_doc["content"], ""]
        if post_doc["content_en"]:
            lines += ["<!-- edward:en -->", "", post_doc["content_en"], ""]
    lines += ["---", "", f"导出时间：{exported_at}（Edward's Notes 创作平台）", ""]
    return _redact("\n".join(lines), base_path)


def _work_html(public: dict, post_doc: dict | None, exported_at: str, base_path: Path) -> str:
    title = str(public.get("title") or public.get("id") or "未命名作品")
    parts: list[str] = [f"<h1>{html.escape(title)}</h1>"]
    if public.get("title_en"):
        parts.append(f'<p class="meta"><em>{html.escape(str(public["title_en"]))}</em></p>')
    meta_rows = []
    for label, key in (("类型", "kind_label"), ("分类", "category"), ("日期", "date"), ("更新", "updated"), ("版本", "version"), ("许可", "license"), ("系列", "series")):
        value = public.get(key)
        if value not in (None, "", 0, []):
            meta_rows.append(f"{label}：{html.escape(str(value))}")
    if public.get("tags"):
        meta_rows.append("标签：" + "、".join(html.escape(str(tag)) for tag in public["tags"]))
    if meta_rows:
        parts.append('<p class="meta">' + " · ".join(meta_rows) + "</p>")
    if public.get("summary"):
        parts.append(f'<p class="summary">{html.escape(str(public["summary"]))}</p>')
    if public.get("summary_en"):
        parts.append(f'<p class="summary" lang="en">{html.escape(str(public["summary_en"]))}</p>')
    if public.get("description") and public.get("description") != public.get("summary"):
        parts.append(f"<p>{html.escape(str(public['description']))}</p>")
    if public.get("credits"):
        parts.append(f"<h2>制作说明</h2><p>{html.escape(str(public['credits']))}</p>")
    if public.get("kind") == "interactive":
        href = _interactive_href(public)
        parts.append(
            '<h2>交互作品</h2><p>交互内容需在站点中运行；本导出只包含元数据，不包含脚本与资源文件。</p>'
            f'<p><a href="{html.escape(href, quote=True)}">{html.escape(href)}</a></p>'
        )
    downloads = public.get("downloads") or []
    if downloads:
        rows = []
        for item in downloads:
            if isinstance(item, dict) and item.get("path"):
                label = html.escape(str(item.get("label") or item.get("path")))
                href = html.escape(str(item.get("path")), quote=True)
                rows.append(f'<li><a href="{href}">{label}</a></li>')
        if rows:
            parts.append("<h2>下载</h2><ul>" + "".join(rows) + "</ul>")
    if post_doc:
        parts.append(f"<hr><h2>{html.escape(post_doc['title'])}</h2>")
        if post_doc["content"]:
            parts.append(_render_markdown_html(post_doc["content"], ""))
        if post_doc["content_en"]:
            parts.append('<hr><div lang="en">' + _render_markdown_html(post_doc["content_en"], "") + "</div>")
    parts.append(f'<footer>导出时间：{html.escape(exported_at)} · Edward\'s Notes 创作平台</footer>')
    return _redact(_page(title, "\n".join(parts)), base_path)


def export_work(base, work_id, fmt="json") -> dict:
    """Export one work as JSON / Markdown / HTML (public metadata only)."""

    canonical = _normalize_fmt(fmt)
    base_path = _base(base)
    wid = str(work_id or "").strip()
    record = _resolve_work(base_path, wid)
    public = _sanitize(schema.public_work(record, base=base_path), base_path)
    post_doc = None
    post_slug = str(record.get("post") or public.get("post") or "").strip()
    if post_slug:
        try:
            post_doc = _find_post(base_path, post_slug)
        except CreationError:
            post_doc = None
    exported_at = _now()
    stem = _file_stem(wid)
    if canonical == "json":
        doc = {"format": "edward-notes-work", "format_version": 1, "exported_at": exported_at, "work": public}
        if post_doc:
            doc["post"] = {
                "slug": post_doc["slug"],
                "path": post_doc["rel"],
                "title": post_doc["title"],
                "title_en": post_doc["title_en"],
                "date": post_doc["date"],
                "summary": post_doc["summary"],
                "tags": post_doc["tags"],
                "content": post_doc["content"],
                "content_en": post_doc["content_en"],
            }
        return {
            "filename": f"work-{stem}.json",
            "content": _json_text(_sanitize(doc, base_path)),
            "format": "json",
            "content_type": "application/json; charset=utf-8",
        }
    if canonical == "markdown":
        return {
            "filename": f"work-{stem}.md",
            "content": _work_markdown(public, post_doc, exported_at, base_path),
            "format": "markdown",
            "content_type": "text/markdown; charset=utf-8",
        }
    return {
        "filename": f"work-{stem}.html",
        "content": _work_html(public, post_doc, exported_at, base_path),
        "format": "html",
        "content_type": "text/html; charset=utf-8",
    }


def _draft_export_record(draft: dict, base_path: Path) -> dict:
    """A private-draft export record without local paths or credentials."""

    record = {
        "id": draft["id"],
        "title": draft["title"],
        "title_en": draft["title_en"],
        "summary": draft["summary"],
        "summary_en": draft["summary_en"],
        "content": draft["content"],
        "content_en": draft["content_en"],
        "kind": draft["kind"],
        "section": draft["section"],
        "tags": draft["tags"],
        "tags_en": draft["tags_en"],
        "series": draft["series"],
        "series_order": draft["series_order"],
        "date": draft["date"],
        "cover": draft["cover"],
        "references": draft["references"],
        "slug": draft["slug"],
        "collection": draft.get("collection", ""),
        "version": draft["version"],
        "created_at": draft.get("created_at", ""),
        "updated_at": draft.get("updated_at", ""),
        "draft": True,
    }
    if draft.get("extra"):
        record["extra"] = draft["extra"]
    return _sanitize(record, base_path)


def _draft_markdown(draft: dict, base_path: Path) -> str:
    lines = ["---"]
    lines.append(f"title: {json.dumps(draft['title'], ensure_ascii=False)}")
    lines.append(f"title_en: {json.dumps(draft['title_en'], ensure_ascii=False)}")
    lines.append(f"date: {draft['date']}")
    if draft.get("section"):
        lines.append(f"section: {draft['section']}")
    lines.append("tags: " + json.dumps(list(draft.get("tags") or []), ensure_ascii=False))
    lines.append("tags_en: " + json.dumps(list(draft.get("tags_en") or []), ensure_ascii=False))
    lines.append(f"summary: {json.dumps(draft['summary'], ensure_ascii=False)}")
    lines.append(f"summary_en: {json.dumps(draft['summary_en'], ensure_ascii=False)}")
    if draft.get("cover"):
        lines.append(f"cover: {json.dumps(draft['cover'], ensure_ascii=False)}")
    if draft.get("series"):
        lines.append(f"series: {json.dumps(draft['series'], ensure_ascii=False)}")
        if draft.get("series_order"):
            lines.append(f"series_order: {draft['series_order']}")
    references = [creation_drafts._reference_line(item) for item in draft.get("references") or []]
    references = [line for line in references if line]
    if references:
        lines.append("references:")
        for line in references:
            lines.append(f"  - {json.dumps(line, ensure_ascii=False)}")
    else:
        lines.append("references: []")
    lines.append("draft: true")
    lines.append("---")
    lines.append("")
    body = draft["content"].strip()
    if draft["content_en"].strip():
        body = (body + "\n\n" if body else "") + "<!-- edward:en -->\n\n" + draft["content_en"].strip()
    lines.append(body)
    return _redact("\n".join(lines).rstrip("\n") + "\n", base_path)


def _draft_html(draft: dict, base_path: Path) -> str:
    did = draft["id"]

    def mapper(asset: dict) -> str:
        return creation_drafts._data_uri(base_path, did, asset) or ("assets/" + asset["name"])

    content, _, _ = creation_drafts._rewrite_refs(draft["content"], draft, mapper)
    content_en, _, _ = creation_drafts._rewrite_refs(draft["content_en"], draft, mapper)
    title = draft["title"] or draft["title_en"] or "未命名草稿"
    parts: list[str] = [f"<h1>{html.escape(title)}</h1>"]
    if draft["title_en"]:
        parts.append(f'<p class="meta"><em>{html.escape(draft["title_en"])}</em></p>')
    meta_bits = []
    if draft.get("section"):
        meta_bits.append(f"栏目：{html.escape(draft['section'])}")
    if draft.get("date"):
        meta_bits.append(f"日期：{html.escape(draft['date'])}")
    if draft.get("tags"):
        meta_bits.append("标签：" + "、".join(html.escape(str(tag)) for tag in draft["tags"]))
    meta_bits.append("私有草稿导出（尚未发布）")
    parts.append('<p class="meta">' + " · ".join(meta_bits) + "</p>")
    if draft["summary"]:
        parts.append(f'<p class="summary">{html.escape(draft["summary"])}</p>')
    if draft["summary_en"]:
        parts.append(f'<p class="summary" lang="en">{html.escape(draft["summary_en"])}</p>')
    if content.strip():
        parts.append(_render_markdown_html(content, ""))
    if content_en.strip():
        parts.append('<hr><div lang="en">' + _render_markdown_html(content_en, "") + "</div>")
    references = [creation_drafts._reference_line(item) for item in draft.get("references") or []]
    references = [line for line in references if line]
    if references:
        parts.append("<h2>参考文献</h2><ol>" + "".join(f"<li>{html.escape(line)}</li>" for line in references) + "</ol>")
    parts.append(f"<footer>导出时间：{html.escape(_now())} · 私有草稿，尚未发布</footer>")
    return _redact(_page(title, "\n".join(parts)), base_path)


def export_draft(base, draft_id, fmt="json") -> dict:
    """Export a private draft (content + metadata + asset bytes for JSON)."""

    canonical = _normalize_fmt(fmt)
    base_path = _base(base)
    draft = creation_drafts.get_draft(base_path, draft_id)
    did = draft["id"]
    stem = _file_stem(did)
    exported_at = _now()
    if canonical == "json":
        assets = []
        for asset in draft.get("assets") or []:
            data = creation_drafts._read_asset(base_path, did, asset)
            entry = {
                "name": asset.get("name", ""),
                "original_name": asset.get("original_name", ""),
                "size": asset.get("size", 0),
                "sha256": asset.get("sha256", ""),
                "mime": asset.get("mime", ""),
                "kind": asset.get("kind", "image"),
            }
            if data is not None:
                entry["data_base64"] = base64.b64encode(data).decode("ascii")
            assets.append(entry)
        doc = {
            "format": "edward-notes-draft",
            "format_version": 1,
            "exported_at": exported_at,
            "draft": _draft_export_record(draft, base_path),
            "assets": _sanitize(assets, base_path),
        }
        return {
            "filename": f"draft-{stem}.json",
            "content": _json_text(doc),
            "format": "json",
            "content_type": "application/json; charset=utf-8",
        }
    if canonical == "markdown":
        return {
            "filename": f"draft-{stem}.md",
            "content": _draft_markdown(draft, base_path),
            "format": "markdown",
            "content_type": "text/markdown; charset=utf-8",
        }
    return {
        "filename": f"draft-{stem}.html",
        "content": _draft_html(draft, base_path),
        "format": "html",
        "content_type": "text/html; charset=utf-8",
    }


def _portfolio_markdown(doc: dict, base_path: Path) -> str:
    works = doc["works"]
    posts = doc["posts"]
    lines = ["# 作品集索引", "", f"导出时间：{doc['exported_at']} · 作品 {len(works)} 件 · 文章 {len(posts)} 篇", ""]
    lines += ["## 作品", ""]
    if not works:
        lines += ["（暂无公开作品）", ""]
    for work in works:
        title = _md_escape(work.get("title") or work.get("id") or "未命名作品")
        date = work.get("date") or ""
        kind = work.get("kind_label") or work.get("kind") or ""
        tags = "、".join(str(tag) for tag in work.get("tags") or [])
        suffix = " · ".join(part for part in (kind, date, tags) if part)
        if work.get("kind") == "interactive":
            link = _interactive_href(work)
            lines.append(f"- **{title}**（{suffix}） — 交互作品：{link}")
        else:
            lines.append(f"- **{title}**（{suffix}）")
        summary = work.get("summary") or ""
        if summary:
            lines.append(f"  - {summary}")
    lines += ["", "## 文章", ""]
    if not posts:
        lines += ["（暂无公开文章）", ""]
    for post in posts:
        title = _md_escape(post.get("title") or post.get("slug") or "未命名文章")
        meta = " · ".join(part for part in (post.get("date") or "", post.get("section") or "") if part)
        lines.append(f"- [{title}]({post.get('url') or ''})（{meta}）")
        summary = post.get("summary") or ""
        if summary:
            lines.append(f"  - {summary}")
    lines += ["", "---", "", "本索引只包含公开作品与已发布文章；不包含私有草稿、版本快照或凭据。", ""]
    return _redact("\n".join(lines), base_path)


def _portfolio_html(doc: dict, base_path: Path) -> str:
    works = doc["works"]
    posts = doc["posts"]
    parts = ["<h1>作品集索引</h1>", f'<p class="meta">导出时间：{html.escape(doc["exported_at"])} · 作品 {len(works)} 件 · 文章 {len(posts)} 篇</p>']
    parts.append("<h2>作品</h2>")
    if works:
        items = []
        for work in works:
            title = html.escape(str(work.get("title") or work.get("id") or "未命名作品"))
            meta = " · ".join(html.escape(str(part)) for part in (work.get("kind_label") or work.get("kind") or "", work.get("date") or "") if part)
            extra = ""
            if work.get("kind") == "interactive":
                href = html.escape(_interactive_href(work), quote=True)
                extra = f' — <a href="{href}">{href}</a>'
            summary = f"<br><span class=\"meta\">{html.escape(str(work['summary']))}</span>" if work.get("summary") else ""
            items.append(f"<li><strong>{title}</strong>（{meta}）{extra}{summary}</li>")
        parts.append("<ul>" + "".join(items) + "</ul>")
    else:
        parts.append("<p>（暂无公开作品）</p>")
    parts.append("<h2>文章</h2>")
    if posts:
        items = []
        for post in posts:
            title = html.escape(str(post.get("title") or post.get("slug") or "未命名文章"))
            meta = " · ".join(html.escape(str(part)) for part in (post.get("date") or "", post.get("section") or "") if part)
            href = html.escape(str(post.get("url") or ""), quote=True)
            summary = f"<br><span class=\"meta\">{html.escape(str(post['summary']))}</span>" if post.get("summary") else ""
            items.append(f'<li><a href="{href}">{title}</a>（{meta}）{summary}</li>')
        parts.append("<ul>" + "".join(items) + "</ul>")
    else:
        parts.append("<p>（暂无公开文章）</p>")
    parts.append("<footer>本索引只包含公开作品与已发布文章；不包含私有草稿、版本快照或凭据。</footer>")
    return _redact(_page("作品集索引", "\n".join(parts)), base_path)


def export_portfolio(base, fmt="json") -> dict:
    """Export the public portfolio index.

    ``json`` / ``markdown`` / ``html`` return ``{"filename","content"}``;
    ``zip`` returns ``{"filename","base64"}`` containing all three files.
    Only public works and published posts are included — no private drafts,
    snapshots, credentials or local paths.
    """

    raw_fmt = str(fmt or "json").strip().lower()
    if raw_fmt == "zip":
        canonical = "zip"
    else:
        canonical = _normalize_fmt(raw_fmt)
    base_path = _base(base)
    works = _public_works(base_path)
    posts = _public_post_index(base_path)
    exported_at = _now()
    doc = _sanitize(
        {
            "format": "edward-notes-portfolio",
            "format_version": 1,
            "exported_at": exported_at,
            "counts": {"works": len(works), "posts": len(posts)},
            "works": works,
            "posts": posts,
        },
        base_path,
    )
    stamp = common.beijing_now().strftime("%Y-%m-%d")
    json_text = _json_text(doc)
    md_text = _portfolio_markdown(doc, base_path)
    html_text = _portfolio_html(doc, base_path)
    if canonical == "json":
        return {"filename": f"portfolio-{stamp}.json", "content": json_text, "format": "json", "content_type": "application/json; charset=utf-8"}
    if canonical == "markdown":
        return {"filename": f"portfolio-{stamp}.md", "content": md_text, "format": "markdown", "content_type": "text/markdown; charset=utf-8"}
    if canonical == "html":
        return {"filename": f"portfolio-{stamp}.html", "content": html_text, "format": "html", "content_type": "text/html; charset=utf-8"}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"portfolio-{stamp}.json", json_text.encode("utf-8"))
        archive.writestr(f"portfolio-{stamp}.md", md_text.encode("utf-8"))
        archive.writestr(f"portfolio-{stamp}.html", html_text.encode("utf-8"))
    return {
        "filename": f"portfolio-{stamp}.zip",
        "base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
        "format": "zip",
        "content_type": "application/zip",
    }
