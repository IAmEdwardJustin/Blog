"""Batch importers for the V4.3 creation platform.

Three non-destructive import paths, all writing **private** state only:

* :func:`import_markdown_folder` – batch Markdown/text files → private drafts.
  Front matter is parsed with ``build.parse_front_matter`` (lazy import), the
  source folder is never modified, nothing is written to ``posts/`` and
  identical content (SHA-256) is skipped.
* :func:`import_word` – a ``.docx`` → private draft with embedded images stored
  as draft assets.  Reuses ``books.docx`` (lazy import) for headings,
  paragraphs, lists, tables, footnotes and JPEG/PNG/GIF images.
* :func:`import_images` – an image collection → media library, deduplicated per
  image via :func:`media_library.add_asset`.

Dependencies (``build`` / ``books`` / ``creation_drafts``) are imported lazily;
when one is missing the importer raises :class:`CreationImportError` with an
actionable message instead of failing at module import time or swallowing the
error.  ``Pillow`` is never required here.
"""

from __future__ import annotations

import base64
import binascii
import importlib
import importlib.util
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

from creation_common import (
    CreationError,
    dedupe,
    human_size,
    safe_filename,
    safe_relpath,
    sha256_bytes,
    single_line,
    today_iso,
)
from platform_schema import load_kinds, normalize_date, normalize_tags

import media_library

__all__ = [
    "CreationImportError",
    "import_markdown_folder",
    "import_word",
    "import_images",
    "WORD_LIMIT_BYTES",
    "MARKDOWN_EXTENSIONS",
]

#: Word import cap (same as ``books.LIMIT``): 8 MiB per .docx file.
WORD_LIMIT_BYTES = 8 * 1024 * 1024
MARKDOWN_EXTENSIONS = frozenset({".md", ".markdown", ".txt"})
_EN_SEPARATOR = "<!-- edward:en -->"
_IMAGE_EXTENSIONS = frozenset({"jpg", "jpeg", "png", "gif", "webp", "avif"})
_HTTP_RE = re.compile(r"^(?:https?:|data:)", re.IGNORECASE)


class CreationImportError(CreationError):
    """A user-facing batch-import error.

    Named ``CreationImportError`` so it never shadows the builtin ``ImportError``.
    """


# ---------------------------------------------------------------------------
# Lazy dependency loading
# ---------------------------------------------------------------------------


def _load_build() -> Any:
    """Import ``build`` lazily for front matter parsing."""
    try:
        import build  # type: ignore[import-not-found]
    except ImportError as exc:
        raise CreationImportError(
            "无法解析 Markdown front matter：缺少 build 模块或其依赖（markdown）。请先在仓库根目录执行 pip install -r requirements.txt 后重试。",
            code="dependency-missing",
            status=503,
        ) from exc
    if not callable(getattr(build, "parse_front_matter", None)):
        raise CreationImportError(
            "build 模块缺少 parse_front_matter 接口，无法解析 Markdown front matter；请更新仓库代码后重试。",
            code="dependency-missing",
            status=503,
        )
    return build


def _load_books() -> Any:
    """Import ``books`` lazily for DOCX conversion."""
    try:
        import books  # type: ignore[import-not-found]
    except ImportError as exc:
        raise CreationImportError(
            "无法导入 Word 文档：缺少 books 模块或其依赖（markdown / management）。请先在仓库根目录执行 pip install -r requirements.txt，并确认仓库文件完整后重试。",
            code="dependency-missing",
            status=503,
        ) from exc
    if not callable(getattr(books, "docx", None)):
        raise CreationImportError(
            "books 模块缺少 docx 接口，无法导入 Word 文档；请更新仓库代码后重试。",
            code="dependency-missing",
            status=503,
        )
    return books


def _load_drafts_module() -> Any:
    """Import ``creation_drafts`` lazily; clear error when the module is unavailable."""
    existing = sys.modules.get("creation_drafts")
    if existing is not None:
        module = existing
    else:
        try:
            spec = importlib.util.find_spec("creation_drafts")
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            raise CreationImportError(
                "无法创建私有草稿：草稿模块 creation_drafts 尚不可用（未找到 creation_drafts.py）。请先完成 V4.3 草稿模块部署后重试；源文件未被修改，也没有写入 posts/ 或 static/。",
                code="drafts-unavailable",
                status=503,
            )
        try:
            module = importlib.import_module("creation_drafts")
        except ImportError as exc:
            raise CreationImportError(
                f"无法创建私有草稿：草稿模块 creation_drafts 依赖缺失（{single_line(exc, 160)}）。请先在仓库根目录执行 pip install -r requirements.txt 后重试；源文件未被修改。",
                code="drafts-unavailable",
                status=503,
            ) from exc
    if not callable(getattr(module, "create_draft", None)):
        raise CreationImportError(
            "无法创建私有草稿：草稿模块 creation_drafts 缺少 create_draft 接口；请更新仓库代码后重试。",
            code="drafts-unavailable",
            status=503,
        )
    return module


# ---------------------------------------------------------------------------
# Small text helpers
# ---------------------------------------------------------------------------


def _long_text(value: Any, limit: int = 4000) -> str:
    if value is None or isinstance(value, bool):
        return ""
    text = value if isinstance(value, str) else str(value)
    return text.replace("\r\n", "\n").replace("\r", "\n")[:limit].strip()


def _normalize_references(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        return [single_line(line, 500) for line in value.splitlines() if single_line(line, 500)]
    if isinstance(value, (list, tuple)):
        rows: list[Any] = []
        for item in value:
            if isinstance(item, str):
                text = single_line(item, 500)
                if text:
                    rows.append(text)
            elif isinstance(item, dict):
                rows.append(dict(item))
        return rows
    return []


def _normalize_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _first_heading(text: str) -> str:
    for line in str(text or "").splitlines():
        match = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if match:
            return single_line(match.group(1), 160)
    return ""


def _draft_id(draft: dict[str, Any]) -> str:
    return str(draft.get("id") or draft.get("draft_id") or "")


def _create_draft(drafts: Any, root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Call ``creation_drafts.create_draft`` and return the draft record."""
    draft = drafts.create_draft(root, payload)
    if not isinstance(draft, dict):
        raise CreationImportError("草稿模块返回了无法识别的结果。", code="draft-failed", status=500)
    return draft


# ---------------------------------------------------------------------------
# Markdown folder import
# ---------------------------------------------------------------------------


def _existing_body_hashes(drafts: Any, root: Path) -> dict[str, str]:
    """Map body digest → existing draft id, for cross-batch duplicate detection.

    The digest is ``sha256(content.strip() + "\\x00" + content_en.strip())``,
    which matches ``creation_drafts.list_drafts()["content_sha256"]``.  When a
    summary lacks that field we fall back to ``get_draft``; a draft module
    without ``list_drafts`` / ``get_draft`` simply disables cross-batch dedupe
    (within-batch dedupe always works).
    """
    hashes: dict[str, str] = {}
    lister = getattr(drafts, "list_drafts", None)
    getter = getattr(drafts, "get_draft", None)
    if not callable(lister):
        return hashes
    try:
        items = lister(root)
    except Exception:
        return hashes
    if not isinstance(items, list):
        return hashes
    for item in items[:2000]:
        if not isinstance(item, dict):
            continue
        did = str(item.get("id") or item.get("draft_id") or "")
        digest = item.get("content_sha256")
        if isinstance(digest, str) and digest:
            hashes.setdefault(digest, did)
            continue
        draft: Any = item
        if "content" not in draft and did and callable(getter):
            try:
                draft = getter(root, did)
            except Exception:
                continue
        if not isinstance(draft, dict):
            continue
        body = draft.get("content")
        body_en = draft.get("content_en")
        if isinstance(body, str) and body.strip():
            key = sha256_bytes((body.strip() + "\x00" + (body_en.strip() if isinstance(body_en, str) else "")).encode("utf-8"))
            hashes.setdefault(key, str(draft.get("id") or did))
    return hashes


def _markdown_warnings(
    text: str,
    meta: dict[str, Any],
    body: str,
    title: str,
    title_inferred: bool,
    raw_date: Any,
    normalized_date: str,
    kind: str,
    kind_fallback: bool,
    cover: str,
    root: Path,
) -> list[str]:
    warnings: list[str] = []
    if not meta:
        if text.lstrip().startswith("---"):
            warnings.append("front matter 缺少结束分隔符或为空，已按普通正文导入。")
        else:
            warnings.append("缺少 front matter，已按正文标题/文件名推断标题。")
    elif title_inferred:
        warnings.append(f"front matter 缺少 title，已使用「{title}」作为标题。")
    if raw_date and not normalized_date:
        warnings.append(f"日期格式无法识别（{single_line(raw_date, 40)}），已留空交给草稿模块处理。")
    if kind_fallback:
        warnings.append("front matter 的 kind 不在已登记内容类型中，已回退为 article。")
    if cover and not _HTTP_RE.match(cover):
        clean = cover.lstrip("/")
        candidate = root / clean if clean.startswith("static/") else root / "static" / clean
        if not candidate.is_file():
            warnings.append(f"封面路径在仓库中不存在：{single_line(cover, 120)}（导入不会复制图片；请稍后在媒体库/草稿中重新设置封面）。")
    missing_images: list[str] = []
    for match in re.finditer(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+[\"'][^)]*)?\)", body):
        target = match.group(1).strip()
        if not target or re.match(r"^(?:https?:|data:|/|#)", target, re.IGNORECASE):
            continue
        if target.startswith(("assets/", "images/upload-", "static/", "portfolio/")):
            continue
        missing_images.append(target)
    if missing_images:
        examples = "、".join(dedupe(missing_images)[:5])
        warnings.append(
            f"正文引用了本地图片 {examples}，但 Markdown 批量导入不包含图片文件；请用「图片合集」导入素材并替换链接，避免草稿缺图。"
        )
    return warnings


def import_markdown_folder(
    base: Any,
    files: list[dict[str, Any]],
    *,
    collection: str = "",
    create: bool = True,
) -> dict[str, Any]:
    """Import a Markdown folder (``[{"path","content"}]``) as private drafts.

    Only ``.md`` / ``.markdown`` / ``.txt`` are accepted.  Front matter is
    preserved (title/title_en/summary/summary_en/tags/tags_en/date/kind/series/
    series_order/cover/references/content_en); the body after front matter is
    the draft content.  A ``<!-- edward:en -->`` separator splits Chinese/English
    bodies.  Identical content is skipped by SHA-256 (within the batch and
    against existing drafts whose body matches).  Source folders are never
    modified; ``posts/`` and ``static/`` are never written.

    Returns ``{"created": [...], "skipped": [...], "errors": [...], "warnings": [...],
    "preview": [...]}`` (``preview`` is only populated when ``create=False``).
    """
    root = Path(base).resolve()
    if not isinstance(files, (list, tuple)):
        raise CreationImportError('files 必须是文件列表：[{"path": "notes/a.md", "content": "..."}]。', code="bad-input")
    result: dict[str, Any] = {"created": [], "skipped": [], "errors": [], "warnings": [], "preview": []}
    build: Any = None
    drafts: Any = None
    existing_hashes: dict[str, str] = {}
    seen_hashes: dict[str, str] = {}
    seen_paths: set[str] = set()
    kinds: dict[str, Any] | None = None
    collection_default = single_line(collection, 120) or "Markdown 导入"

    for index, item in enumerate(files):
        if not isinstance(item, dict):
            result["errors"].append({"path": f"#{index + 1}", "message": "文件条目格式不正确（应为 {path, content} 字典）。"})
            continue
        raw_path = item.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            result["errors"].append({"path": f"#{index + 1}", "message": "文件条目缺少 path。"})
            continue
        try:
            rel = safe_relpath(raw_path).as_posix()
        except CreationError as exc:
            result["errors"].append({"path": str(raw_path), "message": f"路径不合法：{exc.message}"})
            continue
        ext = Path(rel).suffix.lower()
        if ext not in MARKDOWN_EXTENSIONS:
            result["skipped"].append({"path": rel, "reason": "不支持的文件类型（仅支持 .md / .markdown / .txt）。"})
            continue
        content = item.get("content")
        if isinstance(content, (bytes, bytearray)):
            try:
                content = bytes(content).decode("utf-8-sig")
            except UnicodeDecodeError:
                result["errors"].append({"path": rel, "message": "文件不是有效的 UTF-8 文本，无法导入。"})
                continue
        if not isinstance(content, str):
            result["errors"].append({"path": rel, "message": "缺少文本内容（content 必须是字符串）。"})
            continue
        if not content.strip():
            result["errors"].append({"path": rel, "message": "文件内容为空，未生成草稿。"})
            continue
        if rel in seen_paths:
            result["skipped"].append({"path": rel, "reason": "同一批次中路径重复，已跳过后出现的条目。"})
            continue
        seen_paths.add(rel)
        text = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
        raw_sha = sha256_bytes(text.encode("utf-8"))
        if raw_sha in seen_hashes:
            result["skipped"].append(
                {
                    "path": rel,
                    "reason": f"内容重复（与 {seen_hashes[raw_sha]} 相同，SHA-256 {raw_sha[:12]}…），已跳过。",
                    "sha256": raw_sha,
                }
            )
            continue
        seen_hashes[raw_sha] = rel

        if build is None:
            build = _load_build()
        try:
            parsed = build.parse_front_matter(text)
        except Exception as exc:
            result["errors"].append({"path": rel, "message": f"解析 front matter 失败：{single_line(exc, 160) or type(exc).__name__}。"})
            continue
        if isinstance(parsed, tuple) and len(parsed) == 2:
            meta, body = parsed
        else:
            meta, body = {}, text
        if not isinstance(meta, dict):
            meta = {}
        body = body if isinstance(body, str) else ""

        title_inferred = False
        title = single_line(meta.get("title") or meta.get("title_en") or "", 160)
        if not title:
            title = _first_heading(body) or single_line(Path(rel).stem, 160) or "未命名草稿"
            title_inferred = True

        content_zh = body
        content_en = _long_text(meta.get("content_en") or "")
        if _EN_SEPARATOR in body:
            zh_part, en_part = body.split(_EN_SEPARATOR, 1)
            content_zh = zh_part.rstrip() + ("\n" if zh_part.strip() else "")
            if not content_en:
                content_en = en_part.strip()
        if not content_zh.strip() and content_en:
            content_zh = content_en
        if not content_zh.strip():
            result["errors"].append({"path": rel, "message": "没有可导入的正文内容（front matter 之后为空），未生成草稿。"})
            continue

        raw_date = meta.get("date") or meta.get("published") or ""
        date = normalize_date(raw_date)
        if kinds is None:
            kinds, _categories = load_kinds(root)
        raw_kind = single_line(meta.get("kind") or "article", 40) or "article"
        kind_key = raw_kind.lower().replace("-", "_")
        kind_fallback = kind_key not in kinds
        kind = "article" if kind_fallback else kind_key
        cover = single_line(meta.get("cover") or "", 500)
        tags = normalize_tags(meta.get("tags"))
        tags_en = normalize_tags(meta.get("tags_en"))
        references = _normalize_references(meta.get("references"))
        series = single_line(meta.get("series") or "", 120)
        series_order = _normalize_int(meta.get("series_order"), 0)
        summary = _long_text(meta.get("summary") or meta.get("description") or "", 4000)
        summary_en = _long_text(meta.get("summary_en") or meta.get("description_en") or "", 4000)
        title_en = single_line(meta.get("title_en") or "", 200)
        entry_collection = single_line(meta.get("collection") or "", 120) or collection_default
        section = single_line(meta.get("section") or "", 40)
        slug = single_line(meta.get("slug") or "", 80)

        warnings = _markdown_warnings(
            text,
            meta,
            body,
            title,
            title_inferred,
            raw_date,
            date,
            kind,
            kind_fallback,
            cover,
            root,
        )
        result["warnings"].extend({"path": rel, "message": message} for message in warnings)

        payload: dict[str, Any] = {
            "title": title,
            "title_en": title_en,
            "summary": summary,
            "summary_en": summary_en,
            "content": content_zh,
            "content_en": content_en,
            "kind": kind,
            "tags": tags,
            "tags_en": tags_en,
            "series": series,
            "series_order": series_order,
            "date": date,
            "cover": cover,
            "references": references,
            "source": f"markdown:{rel}",
            "collection": entry_collection,
        }
        if section:
            payload["section"] = section
        if slug:
            payload["slug"] = slug
        # Preserve other front matter keys (e.g. author / subtitle) for the
        # draft module's ``extra`` bucket instead of silently dropping them.
        mapped_keys = {
            "title", "title_en", "summary", "summary_en", "content_en", "description", "description_en",
            "published", "collection", "kind", "tags", "tags_en", "series", "series_order", "date",
            "cover", "references", "section", "slug",
        }
        for key, value in meta.items():
            if key in payload or key in mapped_keys:
                continue
            if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", str(key)):
                payload[str(key)] = value
        # Same digest as creation_drafts.list_drafts()["content_sha256"]
        # (content + NUL + content_en), so cross-batch dedupe needs no extra read.
        body_sha = sha256_bytes((content_zh.strip() + "\x00" + content_en.strip()).encode("utf-8"))

        if not create:
            result["preview"].append({"path": rel, "title": title, "sha256": raw_sha, "body_sha256": body_sha, "payload": payload})
            continue

        if drafts is None:
            drafts = _load_drafts_module()
            existing_hashes = _existing_body_hashes(drafts, root)
        if body_sha in existing_hashes:
            result["skipped"].append(
                {
                    "path": rel,
                    "reason": f"已存在相同正文的草稿（{existing_hashes[body_sha]}），已跳过。",
                    "sha256": raw_sha,
                }
            )
            continue
        try:
            draft = _create_draft(drafts, root, payload)
        except CreationError as exc:
            result["errors"].append({"path": rel, "message": f"创建草稿失败：{exc.message}"})
            continue
        except Exception as exc:
            result["errors"].append({"path": rel, "message": f"创建草稿失败：{single_line(exc, 160) or type(exc).__name__}"})
            continue
        existing_hashes[body_sha] = _draft_id(draft)
        result["created"].append(
            {
                "path": rel,
                "draft_id": _draft_id(draft),
                "title": title,
                "sha256": raw_sha,
                "draft": draft,
            }
        )
    return result


# ---------------------------------------------------------------------------
# Word import
# ---------------------------------------------------------------------------


def _word_parse_error(exc: BaseException) -> CreationImportError:
    message = str(exc) or type(exc).__name__
    low = message.lower()
    if isinstance(exc, zipfile.BadZipFile) or "not a zip" in low or "central directory" in low or "bad magic" in low:
        return CreationImportError("无法解析 Word 文档：文件已损坏或不是有效的 .docx（ZIP）文件。", code="bad-docx")
    if "8 mb" in low:
        return CreationImportError("Word 文件超过 8 MB 上限，请拆分文档后分批导入。", code="too-large", status=413)
    if "加密" in message or "encrypt" in low:
        return CreationImportError("无法解析 Word 文档：文档已加密或包含不支持的加密条目，请先解除密码保护后再导入。", code="bad-docx")
    if "解压体积" in message or "条目重复" in message:
        return CreationImportError("无法解析 Word 文档：文档解压体积异常或内部条目重复，已拒绝导入。", code="bad-docx")
    if "不支持的路径" in message:
        return CreationImportError("无法解析 Word 文档：文档包含不支持的路径或结构，已拒绝导入。", code="bad-docx")
    if "无法安全读取" in message:
        return CreationImportError("无法解析 Word 文档：文档 XML 无法安全读取（可能损坏或包含不安全声明）。", code="bad-docx")
    if "正文或图片过多" in message:
        return CreationImportError("Word 文档正文或图片过多，请拆分后分批导入。", code="bad-docx")
    if "没有可导入" in message:
        return CreationImportError("Word 文档中没有可导入的段落内容。", code="empty-document")
    return CreationImportError(
        f"无法解析 Word 文档：{single_line(message, 160)}。请确认文件是未加密的标准 .docx。",
        code="bad-docx",
    )


def _rewrite_word_content(content: str, assets: dict[str, str]) -> tuple[str, list[str]]:
    """Point ``books.docx`` image references (``images/<name>``) at draft assets (``assets/<name>``)."""
    rewritten = content
    for key in assets:
        rewritten = rewritten.replace(f"](images/{key})", f"](assets/{key})")
    leftover = re.findall(r"\]\(images/([^)]+)\)", rewritten)
    return rewritten, dedupe(leftover)


def import_word(base: Any, *, filename: str, data: bytes) -> dict[str, Any]:
    """Import one ``.docx`` as a **private** draft with draft assets.

    Reuses ``books.docx`` (lazy import).  The converted content keeps headings,
    paragraphs, lists, tables, footnotes and embedded JPEG/PNG/GIF images; image
    references are rewritten to ``assets/<name>`` and the base64 assets are
    passed to ``creation_drafts.create_draft`` (stored under the draft's private
    assets directory — never ``posts/`` or ``static/``).

    File-level failures (wrong format, > 8 MiB, corrupt/encrypted document,
    missing dependencies) raise :class:`CreationImportError` with a readable
    message.  A failure inside ``create_draft`` is returned in ``errors``.
    Returns ``{"created": [...], "warnings": [...], "errors": [...]}``.
    """
    root = Path(base).resolve()
    name = safe_filename(filename or "document.docx", fallback="document.docx")
    if not name.lower().endswith(".docx"):
        raise CreationImportError("仅支持导入 .docx 格式的 Word 文档（.doc 请先在 Word 中另存为 .docx）。", code="bad-format")
    if not isinstance(data, (bytes, bytearray)):
        raise CreationImportError("Word 文件内容必须是 bytes。", code="bad-data")
    raw = bytes(data)
    if not raw:
        raise CreationImportError("Word 文件为空，无法导入。", code="empty-file")
    if len(raw) > WORD_LIMIT_BYTES:
        raise CreationImportError(
            f"Word 文件超过 8 MB 上限（当前 {human_size(len(raw))}），请拆分文档后分批导入。",
            code="too-large",
            status=413,
        )
    books = _load_books()
    title = single_line(Path(name).stem, 160) or "未命名文档"
    try:
        parsed = books.docx(raw, title)
    except Exception as exc:
        raise _word_parse_error(exc) from exc
    if not isinstance(parsed, dict):
        raise CreationImportError("Word 解析结果无法识别，未生成草稿。", code="bad-docx")
    content = str(parsed.get("content") or "")
    if not content.strip():
        raise CreationImportError("Word 文档中没有可导入的段落内容。", code="empty-document")

    result: dict[str, Any] = {"created": [], "warnings": [], "errors": []}
    for message in parsed.get("warnings") or []:
        text = single_line(message, 300)
        if text:
            result["warnings"].append({"path": name, "message": text})

    raw_assets = parsed.get("assets") or {}
    clean_assets: dict[str, str] = {}
    rename: dict[str, str] = {}
    for key, value in (raw_assets.items() if isinstance(raw_assets, dict) else []):
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        safe_key = safe_filename(key, fallback="asset")
        if not safe_key:
            continue
        if safe_key in clean_assets and rename.get(key) != safe_key:
            # Extremely unlikely name collision: keep both by suffixing the hash.
            stem, dot, suffix = safe_key.rpartition(".")
            safe_key = f"{stem or safe_key}-{sha256_bytes(value.encode('utf-8'))[:8]}{dot}{suffix}"
        clean_assets[safe_key] = value
        rename[key] = safe_key
    for key, safe_key in rename.items():
        if key != safe_key:
            content = content.replace(f"](images/{key})", f"](assets/{safe_key})")
    content, leftover = _rewrite_word_content(content, clean_assets)
    if leftover:
        result["warnings"].append(
            {"path": name, "message": f"正文中有 {len(leftover)} 处图片引用未能匹配到内嵌图片（{('、'.join(leftover[:3]))}），请在草稿中核对。"}
        )

    drafts = _load_drafts_module()
    payload: dict[str, Any] = {
        "title": title,
        "content": content,
        "content_en": "",
        "summary": "",
        "summary_en": "",
        "kind": "article",
        "tags": [],
        "tags_en": [],
        "references": [],
        "assets": clean_assets,
        "source": f"word:{name}",
        "collection": "Word 导入",
        "date": today_iso(),
    }
    try:
        draft = _create_draft(drafts, root, payload)
    except CreationError as exc:
        result["errors"].append({"path": name, "message": f"创建草稿失败：{exc.message}"})
        return result
    except Exception as exc:
        result["errors"].append({"path": name, "message": f"创建草稿失败：{single_line(exc, 160) or type(exc).__name__}"})
        return result
    result["created"].append(
        {
            "path": name,
            "draft_id": _draft_id(draft),
            "title": title,
            "assets": len(clean_assets),
            "draft": draft,
        }
    )
    return result


# ---------------------------------------------------------------------------
# Image collection import
# ---------------------------------------------------------------------------


def import_images(base: Any, files: list[dict[str, Any]], *, title_prefix: str = "") -> dict[str, Any]:
    """Import an image collection into the media library (one asset per image).

    ``files`` is ``[{"name": "a.jpg", "data_base64": "..."}]`` (a
    ``data:image/...;base64,`` prefix is tolerated).  Each image is stored with
    :func:`media_library.add_asset`, so identical bytes are deduplicated by
    SHA-256 and reported in ``duplicates``.  Nothing is made public.

    Returns ``{"assets": [...new assets...], "duplicates": [...], "errors": [...]}``.
    Per-file problems are collected in ``errors`` and never abort the batch.
    """
    root = Path(base).resolve()
    if not isinstance(files, (list, tuple)):
        raise CreationImportError('files 必须是图片列表：[{"name": "a.jpg", "data_base64": "..."}]。', code="bad-input")
    prefix = single_line(title_prefix or "", 80)
    result: dict[str, Any] = {"assets": [], "duplicates": [], "errors": []}
    for index, item in enumerate(files):
        label = f"#{index + 1}"
        if not isinstance(item, dict):
            result["errors"].append({"name": label, "message": "图片条目格式不正确（应为 {name, data_base64} 字典）。"})
            continue
        raw_name = item.get("name")
        if isinstance(raw_name, str) and raw_name.strip():
            name = safe_filename(raw_name, fallback=f"image-{index + 1}")
        else:
            name = f"image-{index + 1}"
        ext = Path(name).suffix.lower().lstrip(".")
        if ext not in _IMAGE_EXTENSIONS:
            result["errors"].append({"name": name, "message": "不是受支持的图片格式（支持 jpg/jpeg/png/gif/webp/avif）。"})
            continue
        payload = item.get("data_base64")
        if not isinstance(payload, str) or not payload.strip():
            result["errors"].append({"name": name, "message": "缺少图片数据（data_base64）。"})
            continue
        cleaned = payload.strip()
        if cleaned[:5].lower() == "data:" and "," in cleaned:
            cleaned = cleaned.split(",", 1)[1]
        cleaned = re.sub(r"\s+", "", cleaned)
        try:
            raw = base64.b64decode(cleaned, validate=True)
        except (binascii.Error, ValueError):
            result["errors"].append({"name": name, "message": "图片数据不是有效的 Base64，无法导入。"})
            continue
        if not raw:
            result["errors"].append({"name": name, "message": "图片数据为空，无法导入。"})
            continue
        sniffed = media_library.sniff_image_ext(raw)
        expected = "jpg" if ext in ("jpg", "jpeg") else ext
        if not sniffed:
            result["errors"].append({"name": name, "message": "不是有效的图片文件（无法识别图片格式），已拒绝导入。"})
            continue
        if sniffed != expected:
            result["errors"].append({"name": name, "message": f"文件扩展名（.{ext}）与图片实际格式（{sniffed}）不一致，已拒绝导入。"})
            continue
        title = f"{prefix}{Path(name).stem}" if prefix else Path(name).stem
        try:
            added = media_library.add_asset(root, filename=name, data=raw, title=title, source="images-import")
        except CreationError as exc:
            result["errors"].append({"name": name, "message": exc.message})
            continue
        asset = added["asset"]
        if added.get("duplicate"):
            result["duplicates"].append(
                {
                    "name": name,
                    "asset_id": asset["id"],
                    "reason": "内容重复（SHA-256 相同），已复用已有素材。",
                    "asset": asset,
                }
            )
        else:
            result["assets"].append(asset)
    return result
