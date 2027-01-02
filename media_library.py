"""Local-first media library for the V4.3 creation platform.

Design rules
------------
* Private originals live under ``<base>/.studio-state/creation/media/`` and are
  never exposed automatically.
* A public copy is created **only** by an explicit :func:`select_public` call,
  which copies the chosen variant to ``static/portfolio/<sha[:16]>-<safe name>``.
* Pillow (images) and ffmpeg (audio/video) are optional.  When they are missing
  or fail, :func:`compress_asset` records a ``skipped`` status with a readable
  reason and keeps the original file untouched.  The original is *always*
  preserved, so ``variant="original"`` remains available as a fallback.
* PDF / EPUB / score files are intentionally not compressed; they report a
  ``skipped`` status explaining why.
* Every path is validated with ``safe_filename`` / ``safe_relpath`` /
  ``is_within``; public files are only ever written below
  ``<base>/static/portfolio/``.

Only the Python standard library is required for the core functions.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from pathlib import Path, PurePosixPath
from typing import Any

from creation_common import (
    MAX_IMPORT_BYTES,
    MAX_PUBLIC_FILE_BYTES,
    CreationError,
    atomic_write_bytes,
    atomic_write_json,
    clip_text,
    dedupe,
    ensure_dir,
    human_size,
    is_within,
    new_id,
    now_iso,
    public_url_for_path,
    read_json,
    safe_filename,
    safe_relpath,
    sha256_bytes,
    sha256_file,
    single_line,
    state_root,
)
from platform_schema import normalize_tags

__all__ = [
    "MediaError",
    "IMAGE_EXTS",
    "AUDIO_EXTS",
    "VIDEO_EXTS",
    "SCORE_EXTS",
    "KIND_LABELS",
    "list_assets",
    "get_asset",
    "add_asset",
    "compress_asset",
    "select_public",
    "unselect_public",
    "delete_asset",
    "references",
    "size_report",
    "preview_path",
    "kind_for_ext",
    "mime_for_ext",
    "sniff_image_ext",
]


class MediaError(CreationError):
    """A user-facing media library error."""


#: Cloudflare Pages single-file limit, re-exported for callers.
PUBLIC_LIMIT_BYTES = MAX_PUBLIC_FILE_BYTES

IMAGE_EXTS = frozenset({"jpg", "jpeg", "png", "gif", "webp", "avif"})
AUDIO_EXTS = frozenset({"mp3", "wav", "flac", "ogg", "m4a", "aac", "opus"})
VIDEO_EXTS = frozenset({"mp4", "webm", "mov"})
SCORE_EXTS = frozenset({"musicxml", "mxl", "mid", "midi", "ly", "mscz", "mscx"})

KIND_LABELS = {
    "image": "图片",
    "audio": "音频",
    "video": "视频",
    "pdf": "PDF",
    "epub": "EPUB",
    "score": "乐谱",
    "other": "其他文件",
}

_KIND_BY_EXT: dict[str, str] = {}
for _ext in IMAGE_EXTS:
    _KIND_BY_EXT[_ext] = "image"
for _ext in AUDIO_EXTS:
    _KIND_BY_EXT[_ext] = "audio"
for _ext in VIDEO_EXTS:
    _KIND_BY_EXT[_ext] = "video"
for _ext in SCORE_EXTS:
    _KIND_BY_EXT[_ext] = "score"
_KIND_BY_EXT["pdf"] = "pdf"
_KIND_BY_EXT["epub"] = "epub"

_MIME_BY_EXT = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "gif": "image/gif",
    "webp": "image/webp",
    "avif": "image/avif",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "flac": "audio/flac",
    "ogg": "audio/ogg",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "opus": "audio/opus",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "mov": "video/quicktime",
    "pdf": "application/pdf",
    "epub": "application/epub+zip",
    "musicxml": "application/vnd.recordare.musicxml+xml",
    "mxl": "application/vnd.recordare.musicxml",
    "mid": "audio/midi",
    "midi": "audio/midi",
    "ly": "text/plain",
    "mscz": "application/octet-stream",
    "mscx": "application/x-musescore",
}

#: Text files under ``static/portfolio`` and ``static/interactive`` are scanned
#: for references to public media copies.
_TEXT_EXTS = frozenset(
    {".md", ".markdown", ".txt", ".html", ".htm", ".json", ".xml", ".css", ".js", ".mjs", ".svg", ".yml", ".yaml", ".csv"}
)

_ID_RE = re.compile(r"^med-[0-9a-f]{12}$")
_PORTFOLIO_REF_RE = re.compile(r"/?static/portfolio/([^\s)\"'<>?#\]\[`,;]+)")

#: Scan limits: local state is small, these only guard against runaway trees.
_MAX_SCAN_FILE_BYTES = 8 * 1024 * 1024
_MAX_PORTFOLIO_SCAN_FILES = 2000
_MAX_INTERACTIVE_SCAN_FILES = 4000

_DEFAULT_IMAGE_OPTIONS = {"format": "auto", "max_edge": 2000, "quality": 82}
_DEFAULT_AUDIO_OPTIONS = {"format": "mp3", "bitrate": "128k"}
_DEFAULT_VIDEO_OPTIONS = {"format": "mp4", "crf": 28, "preset": "medium", "max_edge": 1920}

_AUDIO_FORMATS = {"mp3": ("mp3", "audio/mpeg", ["-codec:a", "libmp3lame"]), "m4a": ("m4a", "audio/mp4", ["-codec:a", "aac"]), "ogg": ("ogg", "audio/ogg", ["-codec:a", "libvorbis"]), "opus": ("opus", "audio/opus", ["-codec:a", "libopus"])}
_VIDEO_FORMATS = {"mp4": ("mp4", "video/mp4"), "webm": ("webm", "video/webm")}

_SKIP_REASONS = {
    "pdf": "PDF 暂不支持本地压缩，已保留原件（可在发布前用其他工具手动优化）。",
    "epub": "EPUB 暂不支持本地压缩，已保留原件。",
    "score": "乐谱文件（MusicXML/MIDI/LilyPond/MuseScore）暂不支持本地压缩，已保留原件。",
    "other": "该类型文件暂不支持自动压缩，已保留原件。",
}


# ---------------------------------------------------------------------------
# Paths and small helpers
# ---------------------------------------------------------------------------


def _root(base: Any) -> Path:
    return Path(base).resolve()


def _media_root(root: Path) -> Path:
    return state_root(root) / "media"


def _assets_dir(root: Path) -> Path:
    return _media_root(root) / "assets"


def _asset_file(root: Path, asset_id: str) -> Path:
    return _assets_dir(root) / f"{asset_id}.json"


def _sources_dir(root: Path, asset_id: str) -> Path:
    return _media_root(root) / "sources" / asset_id


def _derivatives_dir(root: Path, asset_id: str) -> Path:
    return _media_root(root) / "derivatives" / asset_id


def _public_dir(root: Path) -> Path:
    return root / "static" / "portfolio"


def kind_for_ext(ext: Any) -> str:
    """Map a file extension (with or without dot) to a media kind."""
    key = str(ext or "").lower().lstrip(".")
    return _KIND_BY_EXT.get(key, "other")


def mime_for_ext(ext: Any, kind: str = "") -> str:
    key = str(ext or "").lower().lstrip(".")
    return _MIME_BY_EXT.get(key, "application/octet-stream")


def sniff_image_ext(data: bytes) -> str:
    """Return a canonical image extension from magic bytes, or ``""``."""
    raw = bytes(data or b"")
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    if len(raw) >= 12 and raw[4:8] == b"ftyp" and raw[8:12] in (b"avif", b"avis", b"mif1"):
        return "avif"
    return ""


def _public_name(value: Any) -> str:
    """Make a safe, URL-friendly file name for ``static/portfolio``."""
    name = safe_filename(str(value or ""), fallback="file")
    name = re.sub(r"[\s#%]+", "-", name).strip("- .")
    return name or "file"


def _public_url(pub_name: str) -> str:
    return public_url_for_path("static/portfolio/" + urllib.parse.quote(pub_name))


def _read_text_limited(path: Path, limit: int = _MAX_SCAN_FILE_BYTES) -> str:
    try:
        with open(path, "rb") as handle:
            raw = handle.read(limit)
    except OSError:
        return ""
    return raw.decode("utf-8", errors="replace")


def _empty_asset(asset_id: str) -> dict[str, Any]:
    return {
        "id": asset_id,
        "title": "",
        "original_name": "",
        "ext": "",
        "kind": "other",
        "mime": "application/octet-stream",
        "size": 0,
        "sha256": "",
        "created_at": "",
        "updated_at": "",
        "tags": [],
        "visibility": "private",
        "public": None,
        "derivative": None,
        "compression": None,
        "references": [],
        "note": "",
        "source": "studio",
    }


def _normalize_record(raw: dict[str, Any], asset_id: str) -> dict[str, Any]:
    asset = _empty_asset(asset_id)
    asset.update(raw)
    asset["id"] = asset_id
    asset["original_name"] = safe_filename(asset.get("original_name") or "file", fallback="file")
    ext = str(asset.get("ext") or Path(asset["original_name"]).suffix.lstrip(".")).lower().lstrip(".")
    asset["ext"] = ext
    kind = str(asset.get("kind") or kind_for_ext(ext))
    if kind not in KIND_LABELS:
        kind = "other"
    asset["kind"] = kind
    asset["mime"] = str(asset.get("mime") or mime_for_ext(ext, kind))
    try:
        asset["size"] = int(asset.get("size") or 0)
    except (TypeError, ValueError):
        asset["size"] = 0
    asset["sha256"] = str(asset.get("sha256") or "")
    asset["title"] = single_line(asset.get("title") or asset.get("original_name") or asset_id, 200)
    asset["created_at"] = str(asset.get("created_at") or "")
    asset["updated_at"] = str(asset.get("updated_at") or asset["created_at"])
    asset["tags"] = normalize_tags(asset.get("tags"))
    asset["visibility"] = "public" if asset.get("visibility") == "public" else "private"
    public = asset.get("public")
    asset["public"] = public if isinstance(public, dict) and public.get("path") else None
    derivative = asset.get("derivative")
    asset["derivative"] = (
        derivative
        if isinstance(derivative, dict)
        and (derivative.get("path") or derivative.get("skipped") is True or derivative.get("status") == "skipped")
        else None
    )
    compression = asset.get("compression")
    asset["compression"] = compression if isinstance(compression, dict) else None
    refs = asset.get("references")
    asset["references"] = [item for item in refs if isinstance(item, dict)] if isinstance(refs, list) else []
    asset["note"] = clip_text(asset.get("note") or "", 500)
    asset["source"] = single_line(asset.get("source") or "studio", 60)
    return asset


def _all_assets(root: Path) -> list[dict[str, Any]]:
    """Load every readable asset record.  Corrupt records are skipped here."""
    directory = _assets_dir(root)
    if not directory.is_dir():
        return []
    items: list[dict[str, Any]] = []
    try:
        candidates = sorted(directory.glob("*.json"))
    except OSError:
        return []
    for path in candidates:
        if path.is_symlink() or not path.is_file():
            continue
        asset_id = path.stem
        if not _ID_RE.fullmatch(asset_id):
            continue
        raw = read_json(path, default=None)
        if not isinstance(raw, dict) or raw.get("id") != asset_id:
            continue
        items.append(_normalize_record(raw, asset_id))
    items.sort(key=lambda item: (str(item.get("created_at") or ""), item["id"]), reverse=True)
    return items


def _save_asset(root: Path, asset: dict[str, Any]) -> None:
    asset_id = str(asset.get("id") or "")
    if not _ID_RE.fullmatch(asset_id):
        raise MediaError("素材标识异常，已拒绝写入。", code="bad-id")
    target = _asset_file(root, asset_id)
    if not is_within(target, _assets_dir(root)):
        raise MediaError("素材元数据路径异常。", code="bad-path")
    payload = {key: value for key, value in asset.items() if key != "orphan"}
    # Windows + OneDrive/杀毒软件偶尔会在 os.replace 瞬间占用刚写入的 JSON；
    # 短暂重试即可，避免一次瞬时锁导致保存失败。
    last_error: OSError | None = None
    for attempt in range(6):
        try:
            atomic_write_json(target, payload)
            return
        except PermissionError as exc:  # pragma: no cover - 取决于本机文件系统
            last_error = exc
            time.sleep(0.05 * (attempt + 1))
    if last_error is not None:  # pragma: no cover
        raise MediaError("素材元数据暂时被其他程序占用，保存失败，请稍后重试。", code="write-failed", status=503) from last_error


def _find_raw(root: Path, asset_id: Any) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    aid = str(asset_id or "").strip()
    assets = _all_assets(root)
    for asset in assets:
        if asset["id"] == aid:
            return assets, asset
    raise MediaError(f"素材不存在：{asset_id}", code="not-found", status=404)


# ---------------------------------------------------------------------------
# Reference scanning
# ---------------------------------------------------------------------------


def _collect_docs(root: Path) -> tuple[list[tuple[str, str, str]], dict[str, Any]]:
    """Collect scannable public text: posts, works.json, portfolio and interactive."""
    docs: list[tuple[str, str, str]] = []
    counts = {"posts": 0, "works": False, "portfolio": 0, "interactive": 0}
    posts_dir = root / "posts"
    if posts_dir.is_dir():
        try:
            for path in sorted(posts_dir.glob("*.md")):
                if path.is_file() and not path.is_symlink():
                    docs.append((path.relative_to(root).as_posix(), "posts", _read_text_limited(path)))
                    counts["posts"] += 1
        except OSError:
            pass
    works = root / "works.json"
    if works.is_file() and not works.is_symlink():
        docs.append(("works.json", "works", _read_text_limited(works)))
        counts["works"] = True
    for surface, directory, limit in (
        ("portfolio", _public_dir(root), _MAX_PORTFOLIO_SCAN_FILES),
        ("interactive", root / "static" / "interactive", _MAX_INTERACTIVE_SCAN_FILES),
    ):
        if not directory.is_dir():
            continue
        seen = 0
        try:
            candidates = sorted(directory.rglob("*"))
        except OSError:
            continue
        for path in candidates:
            if seen >= limit:
                break
            if not path.is_file() or path.is_symlink():
                continue
            if path.suffix.lower() not in _TEXT_EXTS:
                continue
            docs.append((path.relative_to(root).as_posix(), surface, _read_text_limited(path)))
            seen += 1
        counts[surface] += seen
    counts["documents"] = len(docs)
    return docs, counts


def _asset_tokens(asset: dict[str, Any]) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = [("asset_id", asset["id"])]
    public = asset.get("public")
    if isinstance(public, dict):
        name = str(public.get("filename") or PurePosixPath(str(public.get("path") or "")).name or "")
        if name:
            tokens.append(("public", name))
            quoted = urllib.parse.quote(name)
            if quoted != name:
                tokens.append(("public", quoted))
    return tokens


def _scan_references(root: Path, assets: list[dict[str, Any]]) -> dict[str, Any]:
    """Scan public text for references to assets.  Pure read; never mutates state."""
    docs, counts = _collect_docs(root)
    rows: list[dict[str, Any]] = []
    all_refs: list[dict[str, Any]] = []
    orphans: list[str] = []
    public_unreferenced: list[str] = []
    for asset in assets:
        tokens = _asset_tokens(asset)
        public = asset.get("public") if isinstance(asset.get("public"), dict) else None
        public_path = str(public.get("path") or "") if public else ""
        public_url = str(public.get("url") or "") if public else ""
        refs: list[dict[str, Any]] = []
        for rel, surface, text in docs:
            # Never count an asset's own public copy as a reference to itself.
            if public_path and rel == public_path:
                continue
            matched: list[str] = []
            total = 0
            for _kind, token in tokens:
                count = text.count(token)
                if count:
                    matched.append(token)
                    total += count
            if matched:
                refs.append(
                    {
                        "source": rel,
                        "surface": surface,
                        "asset_id": asset["id"],
                        "public_path": public_path,
                        "public_url": public_url,
                        "matched": dedupe(matched),
                        "count": total,
                    }
                )
        is_orphan = not refs
        if is_orphan:
            orphans.append(asset["id"])
            if public:
                public_unreferenced.append(asset["id"])
        row = {
            "id": asset["id"],
            "title": asset.get("title") or "",
            "kind": asset.get("kind") or "other",
            "public": public,
            "orphan": is_orphan,
            "references": refs,
            "sources": sorted({str(ref.get("source") or "") for ref in refs if ref.get("source")}),
            "source": refs[0]["source"] if refs else "",
        }
        rows.append(row)
        all_refs.extend(refs)

    missing: list[dict[str, Any]] = []
    seen_missing: set[tuple[str, str]] = set()
    public_dir = _public_dir(root)

    def _add_missing(entry: dict[str, Any]) -> None:
        key = (str(entry.get("source") or ""), str(entry.get("path") or ""))
        if key in seen_missing:
            return
        seen_missing.add(key)
        missing.append(entry)

    for rel, surface, text in docs:
        for match in _PORTFOLIO_REF_RE.finditer(text):
            raw = match.group(1).rstrip(".,;:!?")
            if not raw:
                continue
            decoded = urllib.parse.unquote(raw)
            if not decoded or decoded.startswith(("/", "\\")) or ".." in decoded or ":" in decoded:
                _add_missing(
                    {
                        "source": rel,
                        "surface": surface,
                        "path": f"static/portfolio/{decoded}",
                        "asset_id": "",
                        "reason": "引用的公开路径不合法（越界或含盘符）。",
                    }
                )
                continue
            target = public_dir / decoded
            if not is_within(target, public_dir):
                _add_missing(
                    {
                        "source": rel,
                        "surface": surface,
                        "path": f"static/portfolio/{decoded}",
                        "asset_id": "",
                        "reason": "引用的公开路径越界。",
                    }
                )
                continue
            if not target.is_file():
                asset_id = ""
                path_rel = f"static/portfolio/{decoded}"
                for asset in assets:
                    if isinstance(asset.get("public"), dict) and asset["public"].get("path") == path_rel:
                        asset_id = asset["id"]
                        break
                _add_missing(
                    {
                        "source": rel,
                        "surface": surface,
                        "path": path_rel,
                        "asset_id": asset_id,
                        "reason": "引用的公开文件不存在（可能已被取消公开或手动删除）。",
                    }
                )
    # A public asset whose copy vanished from disk is also a missing reference.
    for asset in assets:
        public = asset.get("public")
        if not isinstance(public, dict) or not public.get("path"):
            continue
        rel_path = str(public["path"])
        target = root / rel_path
        if not is_within(target, public_dir) or not target.is_file():
            _add_missing(
                {
                    "source": f"asset:{asset['id']}",
                    "surface": "asset",
                    "path": rel_path,
                    "asset_id": asset["id"],
                    "reason": "素材的公开副本缺失（static/portfolio 中找不到文件）。",
                }
            )

    return {
        "assets": rows,
        "references": all_refs,
        "orphans": orphans,
        "public_unreferenced": public_unreferenced,
        "missing": missing,
        "scanned": counts,
        "generated_at": now_iso(),
    }


def _with_references(root: Path, assets: list[dict[str, Any]]) -> dict[str, Any]:
    result = _scan_references(root, assets)
    by_id = {row["id"]: row["references"] for row in result["assets"]}
    for asset in assets:
        refs = by_id.get(asset["id"], [])
        asset["references"] = refs
        asset["orphan"] = not refs
    return result


def _decorated(root: Path, asset_id: str) -> dict[str, Any]:
    assets = _all_assets(root)
    _with_references(root, assets)
    for asset in assets:
        if asset["id"] == asset_id:
            return asset
    raise MediaError(f"素材不存在：{asset_id}", code="not-found", status=404)


def _refs_for(root: Path, assets: list[dict[str, Any]], asset_id: str) -> list[dict[str, Any]]:
    result = _scan_references(root, assets)
    for row in result["assets"]:
        if row["id"] == asset_id:
            return row["references"]
    return []


def _refs_summary(refs: list[dict[str, Any]], limit: int = 5) -> str:
    sources = sorted({str(ref.get("source") or "") for ref in refs if ref.get("source")})
    text = "、".join(sources[:limit])
    if len(sources) > limit:
        text += f" 等 {len(sources)} 处"
    return text


# ---------------------------------------------------------------------------
# Source / derivative file resolution
# ---------------------------------------------------------------------------


def _source_file(root: Path, asset: dict[str, Any]) -> Path:
    name = safe_filename(asset.get("original_name") or "", fallback="")
    if not name:
        raise MediaError("素材源件记录异常（缺少原始文件名）。", code="missing-source", status=404)
    source_dir = _sources_dir(root, asset["id"])
    path = source_dir / name
    if not is_within(path, source_dir) or path.is_symlink() or not path.is_file():
        raise MediaError(
            f"素材源件缺失或不可读：{asset.get('original_name') or asset['id']}。",
            code="missing-source",
            status=404,
        )
    return path


def _derivative_file(root: Path, asset: dict[str, Any]) -> Path:
    derivative = asset.get("derivative")
    if not isinstance(derivative, dict) or not derivative.get("path"):
        raise MediaError("素材尚未生成压缩副本。", code="missing-derivative", status=404)
    try:
        rel = safe_relpath(derivative["path"])
    except CreationError as exc:
        raise MediaError("派生文件路径异常，已拒绝访问。", code="bad-path") from exc
    media_root = _media_root(root)
    path = media_root.joinpath(*rel.parts)
    if not is_within(path, media_root) or path.is_symlink():
        raise MediaError("派生文件路径异常，已拒绝访问。", code="bad-path")
    if not path.is_file():
        raise MediaError("派生文件缺失，已回退到原件。", code="missing-derivative", status=404)
    return path


def _derivative_name(asset: dict[str, Any]) -> str:
    derivative = asset.get("derivative") if isinstance(asset.get("derivative"), dict) else {}
    return str(derivative.get("name") or PurePosixPath(str(derivative.get("path") or "")).name or "derivative")


def _resolve_variant(root: Path, asset: dict[str, Any], want: str) -> dict[str, Any]:
    """Resolve ``original`` / ``derivative`` to an existing file; derivative falls back to original."""
    derivative = asset.get("derivative")
    usable = (
        isinstance(derivative, dict)
        and bool(derivative.get("path"))
        and derivative.get("skipped") is not True
        and derivative.get("status") != "skipped"
    )
    if want == "derivative" and usable:
        try:
            path = _derivative_file(root, asset)
            return {
                "variant": "derivative",
                "path": path,
                "name": _derivative_name(asset),
                "sha256": sha256_file(path),
                "size": path.stat().st_size,
            }
        except MediaError as exc:
            if exc.code == "bad-path":
                raise
            # Missing derivative file: fall back to the original.
    path = _source_file(root, asset)
    return {
        "variant": "original",
        "path": path,
        "name": asset.get("original_name") or path.name,
        "sha256": sha256_file(path),
        "size": path.stat().st_size,
    }


# ---------------------------------------------------------------------------
# Public API: reading
# ---------------------------------------------------------------------------


def list_assets(base: Any) -> list[dict[str, Any]]:
    """List assets (newest first) with fresh ``references`` / ``orphan`` fields."""
    root = _root(base)
    assets = _all_assets(root)
    _with_references(root, assets)
    return assets


def get_asset(base: Any, asset_id: Any) -> dict[str, Any]:
    root = _root(base)
    assets, asset = _find_raw(root, asset_id)
    _with_references(root, assets)
    return asset


def preview_path(base: Any, asset_id: Any, variant: str = "original") -> Path:
    """Return an existing private file for previewing; never leaves the media root."""
    root = _root(base)
    _assets, asset = _find_raw(root, asset_id)
    key = str(variant or "original").strip().lower()
    if key in {"original", "source", "orig", ""}:
        want = "original"
    elif key in {"derivative", "derived", "preview"}:
        want = "derivative"
    else:
        raise MediaError("预览版本只能是 original（原件）或 derivative（压缩副本）。", code="bad-variant")
    return _resolve_variant(root, asset, want)["path"]


# ---------------------------------------------------------------------------
# Public API: add
# ---------------------------------------------------------------------------


def _find_by_sha(root: Path, sha: str) -> dict[str, Any] | None:
    for asset in _all_assets(root):
        if asset.get("sha256") != sha:
            continue
        try:
            _source_file(root, asset)
        except MediaError:
            continue
        return asset
    return None


def add_asset(
    base: Any,
    *,
    filename: Any,
    data: bytes,
    title: str = "",
    tags: Any = None,
    source: str = "studio",
    visibility: str = "private",
) -> dict[str, Any]:
    """Store a private original; returns ``{"asset": ..., "duplicate": bool}``.

    SHA-256 identical content is deduplicated and the existing record returned.
    The original is written to ``state/media/sources/<asset_id>/<safe name>`` and
    is never copied to ``static/`` here.
    """
    root = _root(base)
    if not isinstance(data, (bytes, bytearray)):
        raise MediaError("素材内容必须是 bytes。", code="bad-data")
    raw = bytes(data)
    if not raw:
        raise MediaError("文件为空，无法加入素材库。", code="empty-file")
    if len(raw) > MAX_IMPORT_BYTES:
        raise MediaError(
            f"文件超过导入上限（{human_size(MAX_IMPORT_BYTES)}，当前 {human_size(len(raw))}），已拒绝。",
            code="too-large",
            status=413,
        )
    name = safe_filename(filename or "file", fallback="file")
    ext = Path(name).suffix.lower().lstrip(".")
    kind = kind_for_ext(ext)
    sha = sha256_bytes(raw)
    existing = _find_by_sha(root, sha)
    if existing is not None:
        assets = _all_assets(root)
        _with_references(root, assets)
        for asset in assets:
            if asset["id"] == existing["id"]:
                return {"asset": asset, "duplicate": True}
        return {"asset": existing, "duplicate": True}

    asset_id = new_id("med-")
    source_dir = _sources_dir(root, asset_id)
    target = source_dir / name
    if not is_within(target, _media_root(root)):
        raise MediaError("素材保存路径异常，已拒绝写入。", code="bad-path")
    ensure_dir(source_dir)
    atomic_write_bytes(target, raw)

    notes: list[str] = []
    if kind == "other":
        notes.append("未知文件类型，已按普通附件保存（不支持自动压缩）。")
    if len(raw) > MAX_PUBLIC_FILE_BYTES:
        notes.append(f"源件 {human_size(len(raw))} 超过 25 MiB 公开上限，无法直接公开。")

    now = now_iso()
    asset: dict[str, Any] = {
        "id": asset_id,
        "title": single_line(title, 200) or Path(name).stem or name,
        "original_name": name,
        "ext": ext,
        "kind": kind,
        "mime": mime_for_ext(ext, kind),
        "size": len(raw),
        "sha256": sha,
        "created_at": now,
        "updated_at": now,
        "tags": normalize_tags(tags),
        "visibility": "public" if str(visibility or "").strip().lower() == "public" else "private",
        "public": None,
        "derivative": None,
        "compression": None,
        "references": [],
        "note": "；".join(notes),
        "source": single_line(source or "studio", 60),
    }
    _save_asset(root, asset)
    return {"asset": _decorated(root, asset_id), "duplicate": False}


# ---------------------------------------------------------------------------
# Compression
# ---------------------------------------------------------------------------


def _image_options(options: dict[str, Any]) -> dict[str, Any]:
    fmt = str(options.get("format") or "auto").strip().lower()
    if fmt in {"jpg", "jpeg"}:
        fmt = "jpeg"
    if fmt not in {"auto", "jpeg", "webp", "png"}:
        raise MediaError("图片压缩格式仅支持 auto / jpeg / webp / png。", code="bad-options")
    try:
        max_edge = int(options.get("max_edge", 2000))
    except (TypeError, ValueError):
        raise MediaError("图片最长边必须是整数（0 表示不限制）。", code="bad-options")
    if max_edge < 0 or max_edge > 20000:
        raise MediaError("图片最长边需在 0–20000 之间（0 表示不限制）。", code="bad-options")
    try:
        quality = int(options.get("quality", 82))
    except (TypeError, ValueError):
        raise MediaError("图片质量必须是 1–100 的整数。", code="bad-options")
    if quality < 1 or quality > 100:
        raise MediaError("图片质量必须是 1–100 的整数。", code="bad-options")
    if options.get("strip_exif", True) is False:
        raise MediaError("图片压缩始终去除 EXIF/GPS 元数据，不支持 strip_exif=False。", code="bad-options")
    return {"format": fmt, "max_edge": max_edge, "quality": quality}


def _media_options(kind: str, options: dict[str, Any]) -> dict[str, Any]:
    if kind == "audio":
        fmt = str(options.get("format") or "mp3").strip().lower()
        if fmt not in _AUDIO_FORMATS:
            raise MediaError("音频压缩格式仅支持 mp3 / m4a / ogg / opus。", code="bad-options")
        bitrate = str(options.get("bitrate") or "128k").strip().lower()
        if not re.fullmatch(r"\d{2,3}k", bitrate) or not (32 <= int(bitrate[:-1]) <= 320):
            raise MediaError("音频码率格式应类似 128k（32k–320k）。", code="bad-options")
        return {"format": fmt, "bitrate": bitrate}
    fmt = str(options.get("format") or "mp4").strip().lower()
    if fmt not in _VIDEO_FORMATS:
        raise MediaError("视频压缩格式仅支持 mp4 / webm。", code="bad-options")
    try:
        crf = int(options.get("crf", 28))
    except (TypeError, ValueError):
        raise MediaError("视频 CRF 必须是 0–51 的整数。", code="bad-options")
    if crf < 0 or crf > 51:
        raise MediaError("视频 CRF 必须是 0–51 的整数。", code="bad-options")
    preset = str(options.get("preset") or "medium").strip().lower()
    if preset not in {"ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"}:
        raise MediaError("视频 preset 不受支持。", code="bad-options")
    try:
        max_edge = int(options.get("max_edge", 1920))
    except (TypeError, ValueError):
        raise MediaError("视频最长边必须是整数（0 表示不缩放）。", code="bad-options")
    if max_edge < 0 or max_edge > 10000:
        raise MediaError("视频最长边需在 0–10000 之间（0 表示不缩放）。", code="bad-options")
    return {"format": fmt, "crf": crf, "preset": preset, "max_edge": max_edge}


def _encode_image(im: Any, fmt: str, quality: int) -> tuple[bytes, str, str]:
    """Encode a Pillow image without any metadata; returns (bytes, ext, mime)."""
    from PIL import Image  # local import: Pillow is optional

    buf = io.BytesIO()
    if fmt == "jpeg":
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            out = background
        elif im.mode not in ("RGB", "L"):
            out = im.convert("RGB")
        else:
            out = im
        out.save(buf, "JPEG", quality=quality, optimize=True, progressive=True)
        return buf.getvalue(), "jpg", "image/jpeg"
    if fmt == "webp":
        out = im if im.mode in ("RGB", "RGBA") else im.convert("RGBA" if im.mode in ("LA", "P") else "RGB")
        out.save(buf, "WEBP", quality=quality, method=4)
        return buf.getvalue(), "webp", "image/webp"
    out = im.convert("RGBA") if im.mode == "P" else im
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue(), "png", "image/png"


def _compress_image(root: Path, asset: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    opts = _image_options(options)
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return {
            "status": "skipped",
            "reason": "未安装 Pillow（或 Pillow 不可用），已跳过图片压缩并保留原件；安装 Pillow 后可重试。",
        }
    source = _source_file(root, asset)
    ext = str(asset.get("ext") or "").lower()
    if ext == "gif":
        return {"status": "skipped", "reason": "GIF（可能为动图）暂不自动压缩，已保留原件。"}
    try:
        with Image.open(source) as original:
            if getattr(original, "is_animated", False):
                return {"status": "skipped", "reason": "动图不支持自动压缩，已保留原件。"}
            im = ImageOps.exif_transpose(original)
            im.load()
            fmt = opts["format"]
            if fmt == "auto":
                if ext in ("jpg", "jpeg"):
                    fmt = "jpeg"
                elif ext == "webp":
                    fmt = "webp"
                elif ext == "png":
                    fmt = "png"
                elif ext == "avif":
                    fmt = "webp"
                else:
                    fmt = "jpeg"
            candidate = im
            if opts["max_edge"] and max(im.size) > opts["max_edge"]:
                ratio = opts["max_edge"] / float(max(im.size))
                candidate = im.resize(
                    (max(1, round(im.width * ratio)), max(1, round(im.height * ratio))),
                    Image.Resampling.LANCZOS,
                )
            data, out_ext, mime = _encode_image(candidate, fmt, opts["quality"])
            out_width, out_height = candidate.size
    except MediaError:
        raise
    except Exception as exc:  # corrupt / unsupported image: degrade, keep original
        return {
            "status": "skipped",
            "reason": f"图片无法解码或编码（{type(exc).__name__}），已跳过压缩并保留原件。",
        }
    source_size = source.stat().st_size
    if len(data) >= source_size:
        return {
            "status": "skipped",
            "reason": f"压缩后体积未减小（原 {human_size(source_size)} → 新 {human_size(len(data))}），已保留原件。",
        }
    return {
        "status": "ok",
        "data": data,
        "ext": out_ext,
        "mime": mime,
        "width": out_width,
        "height": out_height,
        "compression": {
            "format": fmt,
            "quality": opts["quality"],
            "max_edge": opts["max_edge"],
            "exif_removed": True,
            "encoder": "Pillow",
            "original_size": source_size,
            "saved_bytes": source_size - len(data),
            "source_sha256": asset.get("sha256") or "",
        },
        "note": f"已去除 EXIF/GPS 等元数据；最长边限制 {opts['max_edge'] or '不限'} px；输出 {fmt.upper()}（质量 {opts['quality']}）。",
    }


def _ffmpeg_path() -> str:
    """Return the ffmpeg executable path or ``""`` when unavailable."""
    return shutil.which("ffmpeg") or ""


def _run_ffmpeg(command: list[str], timeout: int = 900) -> None:
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("找不到 ffmpeg 可执行文件") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ffmpeg 转码超时") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(detail[-300:] or f"ffmpeg 退出码 {completed.returncode}")


def _transcode_with_ffmpeg(ffmpeg: str, source: Path, kind: str, opts: dict[str, Any]) -> bytes:
    """Run ffmpeg into a temporary file and return the encoded bytes."""
    workdir = Path(tempfile.mkdtemp(prefix="edward-media-"))
    try:
        if kind == "audio":
            out_ext, _mime, codec = _AUDIO_FORMATS[opts["format"]]
            target = workdir / f"output.{out_ext}"
            command = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-vn",
                *codec,
                "-b:a",
                opts["bitrate"],
                str(target),
            ]
        else:
            out_ext, _mime = _VIDEO_FORMATS[opts["format"]]
            target = workdir / f"output.{out_ext}"
            command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(source)]
            if opts["max_edge"]:
                command += [
                    "-vf",
                    f"scale=w='min(iw,{opts['max_edge']})':h='min(ih,{opts['max_edge']})':force_original_aspect_ratio=decrease:force_divisible_by=2",
                ]
            if opts["format"] == "webm":
                command += ["-codec:v", "libvpx-vp9", "-crf", str(opts["crf"]), "-b:v", "0", "-row-mt", "1", "-codec:a", "libopus", "-b:a", "128k"]
            else:
                command += [
                    "-codec:v",
                    "libx264",
                    "-preset",
                    opts["preset"],
                    "-crf",
                    str(opts["crf"]),
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    "-codec:a",
                    "aac",
                    "-b:a",
                    "128k",
                ]
            command += [str(target)]
        _run_ffmpeg(command)
        if not target.is_file():
            raise RuntimeError("ffmpeg 未生成输出文件")
        return target.read_bytes()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _compress_media(root: Path, asset: dict[str, Any], kind: str, options: dict[str, Any]) -> dict[str, Any]:
    opts = _media_options(kind, options)
    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        return {
            "status": "skipped",
            "reason": "未检测到 ffmpeg，已跳过音视频压缩并保留原件；安装 ffmpeg 并加入 PATH 后可重试。",
        }
    source = _source_file(root, asset)
    try:
        data = _transcode_with_ffmpeg(ffmpeg, source, kind, opts)
    except Exception as exc:
        return {
            "status": "skipped",
            "reason": f"ffmpeg 转码失败，已保留原件：{single_line(exc, 160) or type(exc).__name__}",
        }
    if not data:
        return {"status": "skipped", "reason": "ffmpeg 输出为空，已保留原件。"}
    source_size = source.stat().st_size
    if len(data) >= source_size:
        return {
            "status": "skipped",
            "reason": f"转码后体积未减小（原 {human_size(source_size)} → 新 {human_size(len(data))}），已保留原件。",
        }
    if kind == "audio":
        out_ext, mime, _codec = _AUDIO_FORMATS[opts["format"]]
        fmt_label = opts["format"].upper()
        note = f"已用 ffmpeg 转码为 {fmt_label}（{opts['bitrate']}）；原件保留。"
    else:
        out_ext, mime = _VIDEO_FORMATS[opts["format"]]
        fmt_label = opts["format"].upper()
        note = f"已用 ffmpeg 转码为 {fmt_label}（CRF {opts['crf']}，preset {opts['preset']}）；原件保留。"
    return {
        "status": "ok",
        "data": data,
        "ext": out_ext,
        "mime": mime,
        "width": 0,
        "height": 0,
        "compression": {
            "format": opts["format"],
            "encoder": "ffmpeg",
            "options": opts,
            "original_size": source_size,
            "saved_bytes": source_size - len(data),
            "source_sha256": asset.get("sha256") or "",
        },
        "note": note,
    }


def compress_asset(base: Any, asset_id: Any, options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Generate/update the derivative for an asset while always keeping the source.

    Returns the updated asset record.  The latest attempt is recorded in
    ``asset["compression"] = {"status": "ok"|"skipped", "reason": ..., "at": ...}``;
    when nothing has been compressed yet, ``asset["derivative"]`` is a skipped
    marker ``{"status": "skipped", "skipped": True, "reason": ..., "note": ...}``
    (no ``path``) so callers/UI can show why; a skipped attempt keeps any
    previously generated real derivative and never fails.
    """
    root = _root(base)
    _assets, asset = _find_raw(root, asset_id)
    opts = dict(options) if isinstance(options, dict) else {}
    if options is not None and not isinstance(options, dict):
        raise MediaError("压缩选项必须是字典。", code="bad-options")
    kind = asset.get("kind") or kind_for_ext(asset.get("ext") or "")
    now = now_iso()
    if kind == "image":
        outcome = _compress_image(root, asset, opts)
    elif kind in ("audio", "video"):
        outcome = _compress_media(root, asset, kind, opts)
    else:
        outcome = {"status": "skipped", "reason": _SKIP_REASONS.get(kind, _SKIP_REASONS["other"])}

    if outcome.get("status") == "ok":
        data = outcome["data"]
        ext = outcome["ext"]
        stem = safe_filename(Path(asset["original_name"]).stem, fallback="media") or "media"
        name = f"{stem}.{ext}"
        deriv_dir = _derivatives_dir(root, asset["id"])
        target = deriv_dir / name
        if not is_within(target, _media_root(root)):
            raise MediaError("派生文件保存路径异常，已拒绝写入。", code="bad-path")
        ensure_dir(deriv_dir)
        for old in deriv_dir.glob("*"):
            if old.is_file() and old.name != name:
                try:
                    old.unlink()
                except OSError:
                    pass
        atomic_write_bytes(target, data)
        rel = target.relative_to(_media_root(root)).as_posix()
        asset["derivative"] = {
            "path": rel,
            "name": name,
            "size": len(data),
            "sha256": sha256_bytes(data),
            "kind": kind,
            "mime": outcome["mime"],
            "width": int(outcome.get("width") or 0),
            "height": int(outcome.get("height") or 0),
            "compression": outcome["compression"],
            "note": outcome.get("note") or "",
        }
        asset["compression"] = {
            "status": "ok",
            "reason": "",
            "format": outcome["compression"].get("format") or "",
            "at": now,
        }
    else:
        reason = outcome.get("reason") or "已跳过压缩。"
        asset["compression"] = {"status": "skipped", "reason": reason, "at": now}
        existing = asset.get("derivative")
        if not (isinstance(existing, dict) and existing.get("path")):
            # Skipped marker (no path): select_public/preview fall back to the
            # original, while the UI can still display the skip reason.
            asset["derivative"] = {
                "path": "",
                "name": "",
                "size": 0,
                "sha256": "",
                "kind": kind,
                "mime": "",
                "width": 0,
                "height": 0,
                "status": "skipped",
                "skipped": True,
                "reason": reason,
                "note": reason,
                "compression": {"status": "skipped", "reason": reason, "encoder": ""},
            }
    asset["updated_at"] = now
    _save_asset(root, asset)
    return _decorated(root, asset["id"])


# ---------------------------------------------------------------------------
# Public selection
# ---------------------------------------------------------------------------


def select_public(base: Any, asset_id: Any, variant: str = "derivative", filename: Any = None) -> dict[str, Any]:
    """Explicitly copy a variant to ``static/portfolio/<sha[:16]>-<safe name>``.

    ``variant="derivative"`` prefers the compressed derivative and falls back to
    the original when no derivative exists.  Selecting is the only way a media
    file becomes public.  Files above 25 MiB are rejected.
    """
    root = _root(base)
    assets, asset = _find_raw(root, asset_id)
    aid = asset["id"]
    raw_variant = str(variant or "derivative").strip().lower()
    if raw_variant in {"derivative", "derived", "auto", ""}:
        want = "derivative"
    elif raw_variant in {"original", "source", "orig"}:
        want = "original"
    else:
        raise MediaError("公开版本只能是 derivative（压缩副本）或 original（原件）。", code="bad-variant")
    chosen = _resolve_variant(root, asset, want)
    sha = chosen["sha256"]
    size = chosen["size"]
    if size > MAX_PUBLIC_FILE_BYTES:
        raise MediaError(
            f"「{asset['title']}」{chosen['variant']} 为 {human_size(size)}，超过 25 MiB 公开上限，不能公开到 static/portfolio；请先压缩或改用更小的版本。",
            code="over-limit",
            status=413,
        )
    if filename:
        pub_base = _public_name(filename)
        if not Path(pub_base).suffix:
            suffix = Path(str(chosen["name"] or "")).suffix
            if suffix:
                pub_base += suffix
    else:
        pub_base = _public_name(chosen["name"])
    pub_name = f"{sha[:16]}-{pub_base}"
    target_rel = f"static/portfolio/{pub_name}"
    public_root = _public_dir(root)
    target = root / target_rel
    if not is_within(target, public_root):
        raise MediaError("公开文件目标路径异常，已拒绝写入。", code="bad-path")

    for other in assets:
        if other["id"] == aid:
            continue
        other_public = other.get("public")
        if isinstance(other_public, dict) and other_public.get("path") == target_rel:
            raise MediaError(f"目标公开文件已被另一素材占用：{target_rel}。", code="conflict", status=409)
    if target.is_symlink():
        raise MediaError(f"目标公开路径是符号链接，已拒绝写入：{target_rel}。", code="bad-path")
    if target.exists():
        if not target.is_file():
            raise MediaError(f"目标公开路径不是普通文件：{target_rel}。", code="conflict", status=409)
        if sha256_file(target) != sha:
            raise MediaError(
                f"目标公开文件已存在且内容不同：{target_rel}；请通过 filename 指定其他文件名。",
                code="conflict",
                status=409,
            )

    old_public = asset.get("public") if isinstance(asset.get("public"), dict) else None
    old_rel = str(old_public.get("path") or "") if old_public else ""
    old_path: Path | None = None
    if old_rel and old_rel != target_rel:
        old_path = root / old_rel
        if not is_within(old_path, public_root):
            raise MediaError("旧的公开副本路径异常，已停止更换公开文件。", code="bad-path")
        refs = _refs_for(root, assets, aid)
        if refs:
            raise MediaError(
                f"素材当前公开副本仍被引用（{_refs_summary(refs)}），无法更换公开文件；请先更新引用或先取消公开。",
                code="in-use",
                status=409,
            )

    data = chosen["path"].read_bytes()
    if sha256_bytes(data) != sha:
        raise MediaError("素材文件在读取期间发生变化，已停止公开；请重试。", code="changed", status=409)
    ensure_dir(public_root)
    atomic_write_bytes(target, data)

    if old_path is not None:
        still_owned = any(
            other["id"] != aid
            and isinstance(other.get("public"), dict)
            and other["public"].get("path") == old_rel
            for other in assets
        )
        if old_path.is_file() and not old_path.is_symlink() and not still_owned:
            try:
                old_path.unlink()
            except OSError:
                pass

    asset["public"] = {
        "path": target_rel,
        "url": _public_url(pub_name),
        "variant": chosen["variant"],
        "sha256": sha,
        "size": size,
        "selected_at": now_iso(),
        "filename": pub_name,
    }
    asset["visibility"] = "public"
    asset["updated_at"] = now_iso()
    _save_asset(root, asset)
    return _decorated(root, aid)


def unselect_public(base: Any, asset_id: Any) -> dict[str, Any]:
    """Remove the public copy and clear state; refuses while references remain."""
    root = _root(base)
    assets, asset = _find_raw(root, asset_id)
    aid = asset["id"]
    public = asset.get("public")
    if not isinstance(public, dict) or not public.get("path"):
        if asset.get("visibility") != "private":
            asset["visibility"] = "private"
            asset["updated_at"] = now_iso()
            _save_asset(root, asset)
        return _decorated(root, aid)
    refs = _refs_for(root, assets, aid)
    if refs:
        raise MediaError(
            f"素材仍被引用（{_refs_summary(refs)}），无法取消公开；请先移除这些引用。",
            code="in-use",
            status=409,
        )
    rel_path = str(public["path"])
    public_root = _public_dir(root)
    target = root / rel_path
    if not is_within(target, public_root):
        raise MediaError("公开副本路径异常，已停止取消公开。", code="bad-path")
    still_owned = any(
        other["id"] != aid
        and isinstance(other.get("public"), dict)
        and other["public"].get("path") == rel_path
        for other in assets
    )
    if target.is_symlink():
        target.unlink()
    elif target.is_file() and not still_owned:
        target.unlink()
    asset["public"] = None
    asset["visibility"] = "private"
    asset["updated_at"] = now_iso()
    _save_asset(root, asset)
    return _decorated(root, aid)


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------


def delete_asset(base: Any, asset_id: Any, *, confirm: bool = False) -> dict[str, Any]:
    """Safely delete a private asset's state files.  Public/referenced assets are protected."""
    root = _root(base)
    if confirm is not True:
        raise MediaError("删除素材需要显式确认（confirm=True）。", code="confirm-required")
    assets, asset = _find_raw(root, asset_id)
    aid = asset["id"]
    if isinstance(asset.get("public"), dict) and asset["public"].get("path"):
        raise MediaError(
            "素材已公开到 static/portfolio，请先取消公开（unselect_public）再删除。",
            code="in-use",
            status=409,
        )
    refs = _refs_for(root, assets, aid)
    if refs:
        raise MediaError(
            f"素材仍被引用（{_refs_summary(refs)}），无法删除；请先移除这些引用。",
            code="in-use",
            status=409,
        )
    media_root = _media_root(root)
    removed: list[str] = []
    freed = 0
    for directory in (_sources_dir(root, aid), _derivatives_dir(root, aid)):
        if not is_within(directory, media_root):
            raise MediaError("素材目录路径异常，已停止删除。", code="bad-path")
        if directory.is_symlink():
            raise MediaError("素材目录是符号链接，已停止删除。", code="bad-path")
        if directory.exists():
            for item in directory.rglob("*"):
                if item.is_file() and not item.is_symlink():
                    try:
                        freed += item.stat().st_size
                    except OSError:
                        pass
            shutil.rmtree(directory, ignore_errors=True)
            removed.append(directory.relative_to(root).as_posix())
    meta = _asset_file(root, aid)
    if not is_within(meta, _assets_dir(root)):
        raise MediaError("素材元数据路径异常，已停止删除。", code="bad-path")
    if meta.is_file():
        meta.unlink()
        removed.append(meta.relative_to(root).as_posix())
    return {"deleted": True, "asset_id": aid, "asset": asset, "removed": removed, "freed_bytes": freed}


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------


def references(base: Any) -> dict[str, Any]:
    """Scan public text for media references.

    Returns ``{"assets": [...per-asset rows...], "references": [...flat...],
    "orphans": [ids], "public_unreferenced": [ids], "missing": [...],
    "scanned": {...}, "generated_at": ...}``.  Fresh reference lists are also
    persisted into each asset record.
    """
    root = _root(base)
    assets = _all_assets(root)
    result = _scan_references(root, assets)
    by_id = {row["id"]: row["references"] for row in result["assets"]}
    for asset in assets:
        fresh = by_id.get(asset["id"], [])
        if asset.get("references") != fresh:
            asset["references"] = fresh
            _save_asset(root, asset)
    return result


def size_report(base: Any) -> dict[str, Any]:
    """Report private/public storage use, largest assets, 25 MiB warnings and orphans."""
    root = _root(base)
    assets = _all_assets(root)
    scan = _scan_references(root, assets)
    orphans = list(scan["orphans"])
    total_bytes = 0
    public_bytes = 0
    public_count = 0
    largest: list[dict[str, Any]] = []
    over_limit: list[dict[str, Any]] = []
    by_kind: dict[str, dict[str, int]] = {}
    warnings: list[str] = []
    for asset in assets:
        aid = asset["id"]
        size = int(asset.get("size") or 0)
        derivative = asset.get("derivative") if isinstance(asset.get("derivative"), dict) else None
        deriv_size = 0
        deriv_over = False
        if derivative and derivative.get("path"):
            try:
                deriv_path = _derivative_file(root, asset)
                deriv_size = deriv_path.stat().st_size
            except MediaError:
                deriv_size = 0
            deriv_over = deriv_size > MAX_PUBLIC_FILE_BYTES
        total_bytes += size + deriv_size
        bucket = by_kind.setdefault(asset.get("kind") or "other", {"count": 0, "bytes": 0})
        bucket["count"] += 1
        bucket["bytes"] += size + deriv_size
        public = asset.get("public") if isinstance(asset.get("public"), dict) else None
        public_size = 0
        if public and public.get("path"):
            pub_path = root / str(public["path"])
            if is_within(pub_path, _public_dir(root)) and pub_path.is_file() and not pub_path.is_symlink():
                public_size = pub_path.stat().st_size
                public_bytes += public_size
                public_count += 1
        largest.append(
            {
                "asset_id": aid,
                "title": asset.get("title") or "",
                "kind": asset.get("kind") or "other",
                "size": size,
                "derivative_size": deriv_size,
                "public": bool(public),
                "public_size": public_size,
            }
        )
        if size > MAX_PUBLIC_FILE_BYTES:
            over_limit.append(
                {
                    "asset_id": aid,
                    "title": asset.get("title") or "",
                    "variant": "original",
                    "size": size,
                    "limit": MAX_PUBLIC_FILE_BYTES,
                    "message": f"「{asset.get('title') or aid}」源件 {human_size(size)} 超过 25 MiB 公开上限，不能直接公开。",
                }
            )
        if deriv_over:
            over_limit.append(
                {
                    "asset_id": aid,
                    "title": asset.get("title") or "",
                    "variant": "derivative",
                    "size": deriv_size,
                    "limit": MAX_PUBLIC_FILE_BYTES,
                    "message": f"「{asset.get('title') or aid}」压缩副本 {human_size(deriv_size)} 超过 25 MiB 公开上限，不能公开。",
                }
            )
    largest.sort(key=lambda item: (item["size"] + item["derivative_size"]), reverse=True)
    warnings.extend(entry["message"] for entry in over_limit)
    if orphans:
        warnings.append(f"有 {len(orphans)} 个素材未被任何文章/作品引用（孤儿素材），可考虑清理或关联。")
    return {
        "total_bytes": total_bytes,
        "public_bytes": public_bytes,
        "disk_bytes": total_bytes + public_bytes,
        "largest": largest[:10],
        "over_limit": over_limit,
        "count": len(assets),
        "public_count": public_count,
        "orphans": orphans,
        "by_kind": by_kind,
        "limit": MAX_PUBLIC_FILE_BYTES,
        "warnings": warnings,
        "generated_at": now_iso(),
    }
