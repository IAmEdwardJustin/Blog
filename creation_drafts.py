"""Private drafts, versioning, preview, checks and explicit local publishing.

All draft data lives under ``<base>/.studio-state/creation/``.  Nothing is written
to ``posts/`` or ``static/`` until :func:`publish_draft` is called with
``confirm=True`` and every blocking check passes.  Publishing is strictly local:
no git commit, no push, no deploy, no network access.

Asset convention
----------------
``payload["assets"]`` maps a file name to base64 (optionally a ``data:`` URI).
Draft Markdown refers to those files as ``![alt](assets/<name>)``; a bare
``<name>`` or ``draft-asset://<name>`` is accepted as well.  Preview and checks
inline the bytes as ``data:`` URIs; publishing copies *referenced* images to
``static/images/upload-<sha24>.<ext>`` and rewrites the references to
``images/upload-<sha24>.<ext>``.

Versioning
----------
* Draft snapshots: ``state/versions/drafts/<draft_id>/<version_id>.json``; each
  snapshot embeds the old record and the old asset bytes, so a rollback can
  restore both.
* Post release snapshots: ``state/versions/posts/<slug>/<version_id>.json``;
  each snapshot embeds the Markdown and the images that release introduced.
  History is append-only: rollbacks add a new snapshot and never delete any
  existing post or image.
"""

from __future__ import annotations

import base64
import binascii
import copy
import json
import re
import shutil
import unicodedata
from pathlib import Path
from urllib.parse import unquote

import creation_common as common
import platform_schema as schema
import preflight
from creation_common import CreationError

__all__ = [
    "DraftError",
    "create_draft",
    "list_drafts",
    "get_draft",
    "save_draft",
    "delete_draft",
    "list_draft_versions",
    "rollback_draft",
    "preview_draft",
    "check_draft",
    "publish_draft",
    "list_post_versions",
    "rollback_post",
    "draft_content_hash",
    "scan_text",
]

MAX_TITLE = 200
MAX_SUMMARY = 4000
MAX_CONTENT_CHARS = 2_000_000
MAX_REFERENCES = 200
MAX_TAG = 60

ASSET_EXTS = ("png", "jpg", "jpeg", "gif", "webp", "avif", "svg")
ASSET_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "avif": "image/avif",
    "svg": "image/svg+xml",
}
ASSET_KIND = {ext: "image" for ext in ASSET_EXTS}

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
_SLUG_RE = re.compile(r"^[^\s/\\:*?\"<>|]{1,120}$")
_EN_MARKER_RE = re.compile(r"(?m)^<!-- edward:en -->[ \t]*$")
_VERSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")

#: Markdown images ``![alt](target "title")``.
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*(<[^>]+>|[^)\s]+)(\s+[\"'][^\"']*[\"'])?\s*\)")
#: Raw ``<img src="...">`` tags inside Markdown.
_HTML_IMG_RE = re.compile(r"(<img\b[^>]*?\bsrc\s*=\s*)(\"[^\"]*\"|'[^']*')", re.IGNORECASE)

_LOCAL_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/](?:Users|Documents and Settings|Windows|Program Files)[^\s\"'<>`)]*)"
    r"|(?:(?<![\w.])/(?:Users|home|root|var/folders|private/var)/[^\s\"'<>`)]+)"
    r"|(?:file:///[^\s\"'<>`)]+)"
)

#: (code, pattern, message, kind).  ``kind == "secret"`` are high-confidence
#: credentials; ``kind == "assignment"`` are generic password/token assignments
#: that are only blocking in short metadata fields.
_CREDENTIAL_RULES = (
    ("private-key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"), "疑似私钥内容", "secret"),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "疑似 AWS Access Key", "secret"),
    (
        "github-token",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
        "疑似 GitHub 令牌",
        "secret",
    ),
    ("api-secret-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"), "疑似 API 密钥（sk-…）", "secret"),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "疑似 Slack 令牌", "secret"),
    ("bearer-token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"), "疑似 Bearer 令牌", "secret"),
    (
        "credential-assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|apikey|secret[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|pwd|"
            r"client[_-]?secret|private[_-]?key)\b\s*[:=：]\s*[\"']?[A-Za-z0-9_\-./+]{6,}"
        ),
        "疑似凭据赋值（口令/密钥/令牌）",
        "assignment",
    ),
    (
        "env-secret",
        re.compile(r"(?m)^\s*(?:[A-Z][A-Z0-9_]*_(?:KEY|SECRET|TOKEN|PASSWORD))\s*=\s*\S{6,}"),
        "疑似环境变量中的密钥",
        "assignment",
    ),
)
_HIGH_CONFIDENCE = {"private-key", "aws-access-key", "github-token", "api-secret-key", "slack-token", "bearer-token"}

_REFERENCE_KEYS = ("author", "authors", "title", "year", "date", "url", "link", "note", "description", "publisher", "journal", "accessed")


class DraftError(CreationError):
    """A user-facing error for draft operations."""

    def __init__(self, message: str, *, code: str = "draft-error", status: int = 400):
        super().__init__(message, code=code, status=status)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return common.now_iso()


def _base(base) -> Path:
    return Path(base)


def _state(base) -> Path:
    return common.state_root(base)


def _drafts_dir(base) -> Path:
    return _state(base) / "drafts"


def _versions_dir(base) -> Path:
    return _state(base) / "versions"


def _draft_versions_dir(base, draft_id: str) -> Path:
    return _versions_dir(base) / "drafts" / _check_id(draft_id, "草稿")


def _posts_versions_dir(base, slug: str) -> Path:
    return _versions_dir(base) / "posts" / _check_slug(slug, "文章")


def _check_id(draft_id, label: str = "草稿") -> str:
    value = str(draft_id or "").strip()
    if not _ID_RE.match(value):
        raise DraftError(f"{label}标识不合法。", code="bad-id")
    return value


def _check_slug(slug, label: str = "文章") -> str:
    value = str(slug or "").strip()
    if not value or not _SLUG_RE.match(value) or value in {".", ".."} or ".." in value:
        raise DraftError(f"{label} slug 不合法。", code="bad-slug")
    return value


def _new_version_id() -> str:
    # Microseconds keep ids strictly sortable even when several snapshots are
    # written within the same second (publish → revise → rollback in tests/UI).
    return common.beijing_now().strftime("%Y%m%d-%H%M%S-%f") + "-" + common.new_id()[:4]


def _unique_version_id(directory: Path) -> str:
    for _ in range(20):
        candidate = _new_version_id()
        if not (directory / f"{candidate}.json").exists():
            return candidate
    raise DraftError("无法生成唯一版本号，请稍后重试。", code="version-id")


def _strip_text(value, limit: int) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if not isinstance(value, str):
        value = str(value)
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()[:limit]


def _single(value, limit: int) -> str:
    return common.single_line(value, limit)


def _now_beijing():
    return common.beijing_now()


def _safe_asset_name(name: str, data: bytes, used: set[str], original: str = "") -> str:
    """Return a safe, unique, URL-friendly asset file name inside one draft."""

    raw = Path(str(name or "").replace("\\", "/")).name.strip()
    stem, ext = Path(raw).stem, Path(raw).suffix.lower()
    if not ext:
        ext = _sniff_ext(data)
    ext = ext.lstrip(".").lower()
    if ext == "jpeg":
        ext = "jpg"
    if ext not in ASSET_EXTS:
        raise DraftError(
            f"草稿素材仅支持图片（{'/'.join(ASSET_EXTS)}）：{raw or name or '未命名文件'}",
            code="unsupported-asset",
        )
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii").lower()
    ascii_stem = re.sub(r"[^a-z0-9]+", "-", ascii_stem).strip("-")[:48]
    if not ascii_stem:
        ascii_stem = "asset-" + common.sha256_bytes(data)[:8]
    base_name = f"{ascii_stem}.{ext}"
    candidate = base_name
    index = 2
    while candidate in used:
        candidate = f"{ascii_stem}-{index}.{ext}"
        index += 1
    return candidate


def _sniff_ext(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] == b"\x00\x00\x00 " and data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis"):
        return ".avif"
    head = data[:400].lstrip().lower()
    if head.startswith((b"<svg", b"<?xml")):
        return ".svg"
    raise DraftError("无法识别素材格式；请为图片提供扩展名（png/jpg/gif/webp/avif/svg）。", code="unsupported-asset")


def _decode_asset(name: str, value) -> bytes:
    if not isinstance(value, str) or not value.strip():
        raise DraftError(f"素材「{name}」内容为空或不是 base64 字符串。", code="bad-asset")
    text = value.strip()
    if text.lower().startswith("data:"):
        if ";base64," not in text.lower():
            raise DraftError(f"素材「{name}」的 data URI 不是 base64 编码。", code="bad-asset")
        text = re.split(r";base64,", text, maxsplit=1, flags=re.IGNORECASE)[1]
    text = re.sub(r"\s+", "", text)
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise DraftError(f"素材「{name}」不是有效的 base64 数据。", code="bad-asset") from exc
    if not data:
        raise DraftError(f"素材「{name}」解码后为空。", code="bad-asset")
    if len(data) > common.MAX_PUBLIC_FILE_BYTES:
        raise DraftError(
            f"素材「{name}」超过单文件上限 {common.human_size(common.MAX_PUBLIC_FILE_BYTES)}，无法发布到公开站点。",
            code="asset-too-large",
            status=413,
        )
    return data


def _normalize_tags(value) -> list[str]:
    return schema.normalize_tags(value)


def _normalize_references(value) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        value = [line for line in value.splitlines() if line.strip()]
    if not isinstance(value, (list, tuple)):
        raise DraftError("参考文献（references）应为字符串或对象列表。", code="bad-references")
    result: list = []
    for item in value:
        if isinstance(item, str):
            text = common.single_line(item, 600)
            if text:
                result.append(text)
        elif isinstance(item, dict):
            clean = {}
            for key, val in item.items():
                if key not in _REFERENCE_KEYS:
                    continue
                if val is None or isinstance(val, (dict, list, tuple, set)):
                    continue
                text = common.single_line(val, 600)
                if text:
                    clean[key] = text
            if clean:
                result.append(clean)
        if len(result) >= MAX_REFERENCES:
            break
    return result


def _reference_line(item) -> str:
    if isinstance(item, str):
        return item.strip()
    data = item if isinstance(item, dict) else {}
    author = data.get("author") or data.get("authors") or ""
    title = data.get("title") or ""
    when = data.get("year") or data.get("date") or ""
    url = data.get("url") or data.get("link") or ""
    note = data.get("note") or data.get("description") or ""
    parts = [author, title, when, url, note]
    while parts and not parts[-1]:
        parts.pop()
    if not parts:
        return ""
    return " | ".join(str(part) for part in parts)


def _normalize_date(value, *, field: str = "date") -> str:
    raw = "" if value is None or isinstance(value, bool) else str(value).strip()
    if not raw:
        return ""
    normalized = schema.normalize_date(raw)
    if not normalized:
        raise DraftError(f"{field} 日期格式应为 YYYY-MM-DD：{raw[:40]}", code="bad-date")
    return normalized


def _normalize_section(value) -> str:
    raw = common.single_line(value, 40)
    if not raw:
        return ""
    lowered = raw.lower()
    if lowered == "none":
        return ""
    return preflight.SECTION_ALIASES.get(lowered, raw)


def _normalize_kind(value) -> str:
    kind = common.safe_slug(value or "article", fallback="article", max_length=40).replace("-", "_")
    return kind or "article"


def _slugify(value, fallback: str = "") -> str:
    raw = str(value or "").strip().lower()
    raw = re.sub(r"[^\w\u3400-\u9fff-]+", "-", raw, flags=re.UNICODE)
    raw = re.sub(r"-{2,}", "-", raw).strip("-._")
    return raw[:80] or fallback


def _derive_slug(title: str, title_en: str, explicit: str = "") -> str:
    if explicit:
        return _slugify(explicit)
    for candidate in (title, title_en):
        slug = _slugify(candidate)
        if slug:
            return slug
    return ""


# ---------------------------------------------------------------------------
# Credential / privacy / local-path scanning (shared with platform_ops)
# ---------------------------------------------------------------------------


def scan_text(text, *, field: str = "", scope: str = "metadata", privacy: bool = True) -> list[dict]:
    """Scan one text field for credentials, local paths and personal data.

    ``scope="metadata"`` (titles, summaries, references, work metadata) treats
    generic ``password: ...`` assignments as blocking errors; long-form content
    (``scope="content"``) only warns for those while high-confidence secrets
    (private keys, cloud tokens, ``sk-`` keys …) remain errors everywhere.
    ``privacy=False`` skips the phone / ID / bank / e-mail checks (used where
    :func:`preflight.run` already reports them).
    """

    issues: list[dict] = []
    if not isinstance(text, str) or not text.strip():
        return issues

    for code, pattern, label, kind in _CREDENTIAL_RULES:
        match = pattern.search(text)
        if not match:
            continue
        blocking = kind == "secret" or scope == "metadata" or code in _HIGH_CONFIDENCE
        issues.append(
            {
                "level": "error" if blocking else "warn",
                "code": "credential-" + code,
                "message": f"疑似包含凭据/密钥（{label}）；请移除或脱敏后再发布。",
                "field": field,
            }
        )

    if _LOCAL_PATH_RE.search(text):
        issues.append(
            {
                "level": "warn",
                "code": "local-path",
                "message": "疑似包含本机绝对路径；公开前请确认不会泄露个人目录结构。",
                "field": field,
            }
        )

    if privacy:
        for pattern, level, code, message in (
            (preflight.PHONE_RE, "error", "privacy-phone", "疑似包含手机号，发布前请确认是否需要公开。"),
            (preflight.ID_RE, "error", "privacy-id", "疑似包含身份证号（或 18 位卡号），发布前请确认是否需要公开。"),
            (preflight.BANK_RE, "error", "privacy-bank", "疑似包含银行卡号，发布前请确认是否需要公开。"),
            (preflight.EMAIL_RE, "warn", "privacy-email", "疑似包含邮箱地址，如非有意公开的联系方式，建议移除或脱敏。"),
        ):
            match = pattern.search(text)
            if match:
                issues.append({"level": level, "code": code, "message": message, "field": field})
    return issues


# ---------------------------------------------------------------------------
# Draft records
# ---------------------------------------------------------------------------


def _default_record() -> dict:
    return {
        "id": "",
        "title": "",
        "title_en": "",
        "summary": "",
        "summary_en": "",
        "content": "",
        "content_en": "",
        "kind": "article",
        "section": "essays",
        "tags": [],
        "tags_en": [],
        "series": "",
        "series_order": 0,
        "date": "",
        "cover": "",
        "references": [],
        "slug": "",
        "assets": [],
        "source": "",
        "collection": "",
        "extra": {},
        "draft": True,
        "visibility": "private",
        "status": "draft",
        "version": 1,
        "created_at": "",
        "updated_at": "",
        "published": None,
    }


def _apply_fields(record: dict, payload: dict, *, creating: bool) -> dict:
    """Apply editable payload fields to a draft record (in place)."""

    if "title" in payload:
        record["title"] = _single(payload.get("title"), MAX_TITLE)
    if "title_en" in payload:
        record["title_en"] = _single(payload.get("title_en"), MAX_TITLE)
    if "summary" in payload:
        record["summary"] = _single(payload.get("summary"), MAX_SUMMARY)
    if "summary_en" in payload:
        record["summary_en"] = _single(payload.get("summary_en"), MAX_SUMMARY)
    for key in ("content", "content_en"):
        if key in payload:
            value = payload.get(key)
            if value is not None and not isinstance(value, str):
                raise DraftError(f"{key} 应为字符串。", code="bad-content")
            record[key] = _strip_text(value or "", MAX_CONTENT_CHARS)
    if "kind" in payload and payload.get("kind") not in (None, ""):
        record["kind"] = _normalize_kind(payload.get("kind"))
    if "section" in payload:
        record["section"] = _normalize_section(payload.get("section"))
    if "tags" in payload:
        record["tags"] = _normalize_tags(payload.get("tags"))
    if "tags_en" in payload:
        record["tags_en"] = _normalize_tags(payload.get("tags_en"))
    if "series" in payload:
        record["series"] = _single(payload.get("series"), 120)
    if "series_order" in payload:
        record["series_order"] = _series_order(payload.get("series_order"))
    if "date" in payload:
        raw_date = payload.get("date")
        if raw_date in (None, ""):
            if creating:
                record["date"] = common.today_iso()
        else:
            record["date"] = _normalize_date(raw_date)
    if "cover" in payload:
        record["cover"] = _single(payload.get("cover"), 500)
    if "references" in payload:
        record["references"] = _normalize_references(payload.get("references"))
    if "slug" in payload:
        record["slug"] = _slugify(payload.get("slug")) if payload.get("slug") else record.get("slug", "")
    if "source" in payload:
        record["source"] = _single(payload.get("source"), 300)
    if "collection" in payload:
        record["collection"] = _single(payload.get("collection"), 200)

    known = {
        "id", "title", "title_en", "summary", "summary_en", "content", "content_en", "kind", "section",
        "tags", "tags_en", "series", "series_order", "date", "cover", "references", "slug", "assets",
        "remove_assets", "source", "collection", "extra", "draft", "visibility", "status", "version",
        "created_at", "updated_at", "published", "reason", "meta",
    }
    extra = record.setdefault("extra", {})
    for key, value in payload.items():
        if key in known:
            continue
        try:
            json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            continue
        extra[str(key)[:80]] = value
    return record


def _series_order(value) -> int:
    if isinstance(value, bool):
        return 0
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return 0
    return number if 0 < number <= 9999 else 0


def _coerce_record(raw, draft_id: str) -> dict:
    record = _default_record()
    if not isinstance(raw, dict):
        raise DraftError("草稿数据损坏，无法读取。", code="corrupt-draft", status=500)
    record.update(raw)
    record["id"] = draft_id
    record["title"] = _single(record.get("title"), MAX_TITLE)
    record["title_en"] = _single(record.get("title_en"), MAX_TITLE)
    record["summary"] = _single(record.get("summary"), MAX_SUMMARY)
    record["summary_en"] = _single(record.get("summary_en"), MAX_SUMMARY)
    record["content"] = _strip_text(record.get("content"), MAX_CONTENT_CHARS)
    record["content_en"] = _strip_text(record.get("content_en"), MAX_CONTENT_CHARS)
    record["kind"] = _normalize_kind(record.get("kind"))
    record["section"] = _normalize_section(record.get("section"))
    record["tags"] = _normalize_tags(record.get("tags"))
    record["tags_en"] = _normalize_tags(record.get("tags_en"))
    record["series"] = _single(record.get("series"), 120)
    record["series_order"] = _series_order(record.get("series_order"))
    record["date"] = _single(record.get("date"), 10)
    record["cover"] = _single(record.get("cover"), 500)
    record["slug"] = _slugify(record.get("slug"))
    record["source"] = _single(record.get("source"), 300)
    record["collection"] = _single(record.get("collection"), 200)
    assets = record.get("assets")
    record["assets"] = [item for item in assets if isinstance(item, dict) and item.get("name")] if isinstance(assets, list) else []
    if not isinstance(record.get("references"), list):
        record["references"] = []
    if not isinstance(record.get("extra"), dict):
        record["extra"] = {}
    record["draft"] = True
    record["visibility"] = "private"
    try:
        record["version"] = max(1, int(record.get("version") or 1))
    except (TypeError, ValueError):
        record["version"] = 1
    return record


def _draft_file(base, draft_id: str) -> Path:
    return _drafts_dir(base) / f"{_check_id(draft_id)}.json"


def _load_draft(base, draft_id) -> dict:
    did = _check_id(draft_id)
    path = _draft_file(base, did)
    if not path.is_file():
        raise DraftError(f"草稿不存在或已删除：{did}", code="draft-not-found", status=404)
    raw = common.read_json(path, default=None)
    if raw is None:
        raise DraftError(f"草稿数据损坏，无法读取：{did}", code="corrupt-draft", status=500)
    return _coerce_record(raw, did)


def _save_record(base, record: dict) -> None:
    path = _draft_file(base, record["id"])
    common.atomic_write_json(path, record)


def _assets_dir(base, draft_id: str) -> Path:
    return _drafts_dir(base) / _check_id(draft_id) / "assets"


def _asset_file(base, draft_id: str, name: str) -> Path:
    directory = _assets_dir(base, draft_id)
    target = directory / name
    if not common.is_within(target, directory):
        raise DraftError("素材路径越界。", code="path-traversal")
    return target


def _apply_assets(base, draft_id: str, record: dict, incoming, remove=None) -> dict:
    """Store incoming assets ({name: base64}) and/or remove named ones."""

    assets: list[dict] = [dict(item) for item in record.get("assets") or []]
    directory = _assets_dir(base, draft_id)
    common.ensure_dir(directory)

    if remove:
        if isinstance(remove, str):
            remove = [remove]
        if not isinstance(remove, (list, tuple, set)):
            raise DraftError("remove_assets 应为素材名列表。", code="bad-assets")
        drop = {str(item) for item in remove}
        kept: list[dict] = []
        for item in assets:
            if item.get("name") in drop:
                target = _asset_file(base, draft_id, item["name"])
                try:
                    if target.is_file() and not target.is_symlink():
                        target.unlink()
                except OSError:
                    pass
            else:
                kept.append(item)
        assets = kept

    if incoming in (None, {}, []):
        record["assets"] = assets
        return record

    if isinstance(incoming, (list, tuple)):
        pairs: list[tuple[str, object]] = []
        for entry in incoming:
            if not isinstance(entry, dict) or not entry.get("name"):
                raise DraftError("assets 列表项应为 {name, data_base64} 对象。", code="bad-assets")
            value = entry.get("data_base64", entry.get("data", entry.get("base64", "")))
            pairs.append((str(entry["name"]), value))
    elif isinstance(incoming, dict):
        pairs = [(str(key), value) for key, value in incoming.items()]
    else:
        raise DraftError("assets 应为 {文件名: base64} 对象。", code="bad-assets")

    by_original = {str(item.get("original_name") or ""): index for index, item in enumerate(assets)}
    used_names = {item["name"] for item in assets}
    now = _now_iso()
    for raw_name, value in pairs:
        data = _decode_asset(raw_name, value)
        raw_base = Path(str(raw_name).replace("\\", "/")).name
        existing_index = by_original.get(raw_name)
        if existing_index is None:
            existing_index = by_original.get(raw_base)
        if existing_index is not None:
            old = assets[existing_index]
            name = old["name"]
            used_names.discard(name)
            new_name = _safe_asset_name(raw_name, data, used_names)
            if new_name != name:
                # Extension / stem changed (e.g. same original name, new bytes):
                # keep the old slot's name stable when possible.
                used_names.add(name)
                new_name = name
            target = _asset_file(base, draft_id, new_name)
            common.atomic_write_bytes(target, data)
            assets[existing_index] = {
                "name": new_name,
                "original_name": raw_name,
                "path": f"assets/{new_name}",
                "size": len(data),
                "sha256": common.sha256_bytes(data),
                "mime": ASSET_MIME.get(new_name.rsplit(".", 1)[-1].lower(), "application/octet-stream"),
                "kind": "image",
                "created_at": old.get("created_at") or now,
                "updated_at": now,
            }
            by_original[raw_name] = existing_index
            by_original[raw_base] = existing_index
            continue
        name = _safe_asset_name(raw_name, data, used_names)
        used_names.add(name)
        target = _asset_file(base, draft_id, name)
        common.atomic_write_bytes(target, data)
        assets.append(
            {
                "name": name,
                "original_name": raw_name,
                "path": f"assets/{name}",
                "size": len(data),
                "sha256": common.sha256_bytes(data),
                "mime": ASSET_MIME.get(name.rsplit(".", 1)[-1].lower(), "application/octet-stream"),
                "kind": "image",
                "created_at": now,
                "updated_at": now,
            }
        )
        by_original[raw_name] = len(assets) - 1
        by_original[raw_base] = len(assets) - 1
    record["assets"] = assets
    return record


# ---------------------------------------------------------------------------
# Public CRUD
# ---------------------------------------------------------------------------


def create_draft(base, payload: dict) -> dict:
    """Create a private draft.  Never writes ``posts/`` or ``static/``."""

    base_path = _base(base)
    if not isinstance(payload, dict):
        raise DraftError("草稿内容应为对象。", code="bad-payload")
    common.ensure_state(base_path)
    common.ensure_dir(_drafts_dir(base_path))
    common.ensure_dir(_versions_dir(base_path) / "drafts")

    record = _default_record()
    draft_id = ""
    for _ in range(20):
        candidate = common.new_id("d-")
        if not (_drafts_dir(base_path) / f"{candidate}.json").exists():
            draft_id = candidate
            break
    if not draft_id:
        raise DraftError("无法分配草稿标识，请稍后重试。", code="draft-id")
    now = _now_iso()
    record["id"] = draft_id
    record["created_at"] = now
    record["updated_at"] = now
    record["date"] = common.today_iso()
    record["section"] = "essays"
    record["version"] = 1

    _apply_fields(record, payload, creating=True)
    record["slug"] = _derive_slug(record["title"], record["title_en"], str(payload.get("slug") or ""))
    _apply_assets(base_path, draft_id, record, payload.get("assets"))
    _save_record(base_path, record)
    return copy.deepcopy(record)


def list_drafts(base) -> list[dict]:
    """Return lightweight summaries, newest update first (never raises on junk)."""

    base_path = _base(base)
    directory = _drafts_dir(base_path)
    if not directory.is_dir():
        return []
    rows: list[dict] = []
    for path in sorted(directory.glob("*.json")):
        if not path.is_file() or path.is_symlink():
            continue
        raw = common.read_json(path, default=None)
        if not isinstance(raw, dict):
            continue
        try:
            record = _coerce_record(raw, path.stem)
        except CreationError:
            continue
        content = record["content"] + "\x00" + record["content_en"]
        published = record.get("published") if isinstance(record.get("published"), dict) else None
        rows.append(
            {
                "id": record["id"],
                "title": record["title"],
                "title_en": record["title_en"],
                "summary": record["summary"],
                "kind": record["kind"],
                "section": record["section"],
                "tags": record["tags"],
                "date": record["date"],
                "version": record["version"],
                "created_at": record.get("created_at", ""),
                "updated_at": record.get("updated_at", ""),
                "asset_count": len(record["assets"]),
                "content_chars": len(record["content"]),
                "content_en_chars": len(record["content_en"]),
                "content_sha256": common.sha256_bytes(content.encode("utf-8")),
                "has_content_en": bool(record["content_en"].strip()),
                "has_title_en": bool(record["title_en"].strip()),
                "status": "published" if published else "draft",
                "published_slug": (published or {}).get("slug", ""),
                "published_path": (published or {}).get("path", ""),
                "source": record.get("source", ""),
                "collection": record.get("collection", ""),
            }
        )
    rows.sort(key=lambda item: (item.get("updated_at") or "", item["id"]), reverse=True)
    return rows


def get_draft(base, draft_id) -> dict:
    return copy.deepcopy(_load_draft(_base(base), draft_id))


def save_draft(base, draft_id, patch: dict) -> dict:
    """Update editable fields.  Snapshots the old state first; assets are kept
    unless ``patch["assets"]`` / ``patch["remove_assets"]`` say otherwise."""

    base_path = _base(base)
    if not isinstance(patch, dict):
        raise DraftError("保存内容应为对象。", code="bad-payload")
    current = _load_draft(base_path, draft_id)
    draft_id = current["id"]
    version_id = _snapshot_draft(base_path, current, reason=str(patch.get("reason") or "save")[:40])
    updated = copy.deepcopy(current)
    _apply_fields(updated, patch, creating=False)
    if not updated["slug"]:
        updated["slug"] = _derive_slug(updated["title"], updated["title_en"])
    _apply_assets(base_path, draft_id, updated, patch.get("assets"), patch.get("remove_assets"))
    updated["version"] = current["version"] + 1
    updated["updated_at"] = _now_iso()
    updated["created_at"] = current.get("created_at") or updated["updated_at"]
    updated["published"] = current.get("published")
    _save_record(base_path, updated)
    result = copy.deepcopy(updated)
    result["version_snapshot"] = version_id
    return result


def delete_draft(base, draft_id, *, confirm=False) -> dict:
    """Delete a private draft with its assets and draft snapshots."""

    if confirm is not True:
        raise DraftError("删除草稿需要显式确认（confirm=True）。", code="confirm-required")
    base_path = _base(base)
    record = _load_draft(base_path, draft_id)
    draft_id = record["id"]
    path = _draft_file(base_path, draft_id)
    try:
        path.unlink()
    except OSError as exc:
        raise DraftError(f"无法删除草稿记录：{exc}", code="delete-failed", status=500) from exc
    removed_dirs: list[str] = []
    for directory in (_drafts_dir(base_path) / draft_id, _draft_versions_dir(base_path, draft_id)):
        if directory.is_dir() and common.is_within(directory, _state(base_path)):
            shutil.rmtree(directory, ignore_errors=True)
            removed_dirs.append(directory.name)
    return {"deleted": True, "id": draft_id, "title": record["title"], "removed_dirs": removed_dirs}


# ---------------------------------------------------------------------------
# Draft snapshots / rollback
# ---------------------------------------------------------------------------


def _snapshot_draft(base, record: dict, *, reason: str = "save") -> str:
    directory = _draft_versions_dir(base, record["id"])
    common.ensure_dir(directory)
    version_id = _unique_version_id(directory)
    assets: list[dict] = []
    for item in record.get("assets") or []:
        entry = {key: value for key, value in item.items() if key not in {"data_base64"}}
        target = _asset_file(base, record["id"], item["name"])
        try:
            data = target.read_bytes() if target.is_file() and not target.is_symlink() else None
        except OSError:
            data = None
        if data is not None:
            entry["data_base64"] = base64.b64encode(data).decode("ascii")
            entry["sha256"] = common.sha256_bytes(data)
            entry["size"] = len(data)
        else:
            entry["missing"] = True
        assets.append(entry)
    snapshot = {
        "id": version_id,
        "kind": "draft-version",
        "draft_id": record["id"],
        "created_at": _now_iso(),
        "reason": reason,
        "version": record.get("version", 1),
        "title": record.get("title", ""),
        "draft": copy.deepcopy(record),
        "assets": assets,
    }
    common.atomic_write_json(directory / f"{version_id}.json", snapshot)
    return version_id


def list_draft_versions(base, draft_id) -> list[dict]:
    base_path = _base(base)
    did = _check_id(draft_id)
    directory = _draft_versions_dir(base_path, did)
    if not directory.is_dir():
        return []
    rows: list[dict] = []
    for path in sorted(directory.glob("*.json")):
        if not path.is_file() or path.is_symlink():
            continue
        raw = common.read_json(path, default=None)
        if not isinstance(raw, dict):
            continue
        rows.append(
            {
                "id": str(raw.get("id") or path.stem),
                "draft_id": did,
                "created_at": str(raw.get("created_at") or ""),
                "reason": str(raw.get("reason") or ""),
                "version": raw.get("version", 0),
                "title": str(raw.get("title") or ""),
                "asset_count": len(raw.get("assets") or []) if isinstance(raw.get("assets"), list) else 0,
            }
        )
    rows.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    return rows


def rollback_draft(base, draft_id, version_id, *, confirm=False) -> dict:
    """Restore a draft snapshot (record + assets).  History is append-only."""

    if confirm is not True:
        raise DraftError("回滚草稿需要显式确认（confirm=True）。", code="confirm-required")
    base_path = _base(base)
    current = _load_draft(base_path, draft_id)
    did = current["id"]
    vid = str(version_id or "").strip()
    if not _VERSION_ID_RE.match(vid):
        raise DraftError("草稿版本标识不合法。", code="bad-version")
    directory = _draft_versions_dir(base_path, did)
    snapshot_path = directory / f"{vid}.json"
    if not snapshot_path.is_file() or snapshot_path.is_symlink():
        raise DraftError(f"草稿版本不存在：{vid}", code="version-not-found", status=404)
    snapshot = common.read_json(snapshot_path, default=None)
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("draft"), dict):
        raise DraftError("草稿版本数据损坏。", code="corrupt-version", status=500)

    new_snapshot = _snapshot_draft(base_path, current, reason="before-rollback")

    restored = _coerce_record(copy.deepcopy(snapshot["draft"]), did)
    restored["version"] = current["version"] + 1
    restored["created_at"] = current.get("created_at") or restored.get("created_at") or _now_iso()
    restored["updated_at"] = _now_iso()
    restored["published"] = current.get("published")
    restored["restored_from"] = vid

    # Restore the asset files that existed at snapshot time, and drop asset
    # files that were added later (they are still in the before-rollback snapshot).
    assets: list[dict] = []
    wanted: set[str] = set()
    for entry in snapshot.get("assets") or []:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        name = str(entry["name"])
        if "/" in name or "\\" in name or name in {".", ".."}:
            raise DraftError("草稿版本中的素材名不合法。", code="bad-version", status=500)
        target = _asset_file(base_path, did, name)
        data_b64 = entry.get("data_base64")
        if isinstance(data_b64, str):
            try:
                data = base64.b64decode(data_b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise DraftError(f"草稿版本中的素材数据损坏：{name}", code="corrupt-version", status=500) from exc
            common.atomic_write_bytes(target, data)
        elif not target.is_file():
            continue
        record_asset = {key: value for key, value in entry.items() if key not in {"data_base64", "missing"}}
        assets.append(record_asset)
        wanted.add(name)
    directory_assets = _assets_dir(base_path, did)
    if directory_assets.is_dir():
        for path in sorted(directory_assets.iterdir()):
            if path.is_file() and not path.is_symlink() and path.name not in wanted:
                try:
                    path.unlink()
                except OSError:
                    pass
    restored["assets"] = assets
    _save_record(base_path, restored)
    result = copy.deepcopy(restored)
    result["version_snapshot"] = new_snapshot
    return result


# ---------------------------------------------------------------------------
# Asset reference resolution
# ---------------------------------------------------------------------------


def _asset_lookup(draft: dict) -> dict:
    lookup: dict[str, dict] = {}
    for asset in draft.get("assets") or []:
        if not isinstance(asset, dict) or not asset.get("name"):
            continue
        names: list[str] = []
        for raw in (asset.get("name", ""), asset.get("original_name", ""), asset.get("path", "")):
            raw = str(raw or "").replace("\\", "/")
            if not raw:
                continue
            names.append(raw)
            base_name = raw.rsplit("/", 1)[-1]
            names.append(base_name)
            names.append("assets/" + base_name)
            names.append("draft-asset://" + base_name)
        for name in names:
            if name:
                lookup[name] = asset
                lookup[name.casefold()] = asset
    return lookup


def _resolve_asset_ref(ref: str, lookup: dict) -> dict | None:
    raw = str(ref or "").strip()
    if raw.startswith("<") and raw.endswith(">"):
        raw = raw[1:-1].strip()
    if not raw:
        return None
    low = raw.lower()
    if low.startswith(("http://", "https://", "//", "data:", "mailto:", "tel:", "#", "javascript:", "blob:")):
        return None
    candidate = raw.replace("\\", "/")
    if candidate.lower().startswith("draft-asset://"):
        candidate = candidate[len("draft-asset://") :]
    while candidate.startswith("./"):
        candidate = candidate[2:]
    candidates = [candidate]
    if candidate.startswith("assets/"):
        candidates.append(candidate[len("assets/") :])
    decoded = unquote(candidate)
    if decoded not in candidates:
        candidates.append(decoded)
    if decoded.startswith("assets/") and decoded[len("assets/") :] not in candidates:
        candidates.append(decoded[len("assets/") :])
    for name in candidates:
        hit = lookup.get(name) or lookup.get(name.casefold())
        if hit:
            return hit
    return None


def _looks_like_asset_ref(ref: str) -> bool:
    raw = str(ref or "").strip().strip("<>")
    low = raw.lower()
    if not low or low.startswith(("http://", "https://", "//", "data:", "mailto:", "tel:", "#", "javascript:", "blob:")):
        return False
    if low.startswith(("assets/", "draft-asset://")):
        return True
    if low.startswith(("static/", "images/", "media/")):
        return False
    return low.endswith(tuple("." + ext for ext in ASSET_EXTS))


def _rewrite_refs(text: str, draft: dict, mapper) -> tuple[str, set[str], list[str]]:
    """Rewrite asset references in Markdown text.  Returns (text, used, missing)."""

    lookup = _asset_lookup(draft)
    used: set[str] = set()
    missing: list[str] = []

    def resolve(ref: str):
        asset = _resolve_asset_ref(ref, lookup)
        if asset is None:
            if _looks_like_asset_ref(ref):
                missing.append(str(ref).strip().strip("<>"))
            return None
        return asset

    def md_replace(match: re.Match) -> str:
        alt, target, tail = match.group(1), match.group(2), match.group(3) or ""
        asset = resolve(target)
        if asset is None:
            return match.group(0)
        replacement = mapper(asset)
        if not replacement:
            return match.group(0)
        used.add(asset["name"])
        return f"![{alt}]({replacement}{tail})"

    text = _MD_IMAGE_RE.sub(md_replace, text)

    def img_replace(match: re.Match) -> str:
        token = match.group(2)
        quote = token[0]
        asset = resolve(token[1:-1])
        if asset is None:
            return match.group(0)
        replacement = mapper(asset)
        if not replacement:
            return match.group(0)
        used.add(asset["name"])
        return match.group(1) + quote + replacement + quote

    text = _HTML_IMG_RE.sub(img_replace, text)
    return text, used, missing


def _cover_asset(draft: dict, cover: str | None = None) -> dict | None:
    raw = draft.get("cover", "") if cover is None else cover
    if not raw:
        return None
    return _resolve_asset_ref(raw, _asset_lookup(draft))


def _read_asset(base, draft_id: str, asset: dict) -> bytes | None:
    target = _asset_file(base, draft_id, str(asset.get("name") or ""))
    try:
        if not target.is_file() or target.is_symlink():
            return None
        return target.read_bytes()
    except OSError:
        return None


def _data_uri(base, draft_id: str, asset: dict) -> str:
    data = _read_asset(base, draft_id, asset)
    if data is None:
        return ""
    mime = ASSET_MIME.get(str(asset.get("name") or "").rsplit(".", 1)[-1].lower(), "application/octet-stream")
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


def preview_draft(base, draft_id, lang="zh") -> dict:
    """Render a private draft with the real site renderer.

    Assets are inlined as ``data:`` URIs; nothing is written to ``posts/`` or
    ``dist/``.  Returns ``{"html": ..., "warnings": [...]}``.
    """

    base_path = _base(base)
    draft = _load_draft(base_path, draft_id)
    did = draft["id"]
    warnings: list[str] = []

    for asset in draft.get("assets") or []:
        if _read_asset(base_path, did, asset) is None:
            warnings.append(f"草稿素材文件缺失：{asset.get('name')}（请重新上传）")

    def mapper(asset: dict) -> str:
        uri = _data_uri(base_path, did, asset)
        if not uri:
            warnings.append(f"无法内联草稿素材：{asset.get('name')}")
        return uri

    content, _, missing_zh = _rewrite_refs(draft["content"], draft, mapper)
    content_en, _, missing_en = _rewrite_refs(draft["content_en"], draft, mapper)
    for ref in common.dedupe(missing_zh + missing_en):
        warnings.append(f"正文引用了不存在的草稿素材：{ref}")

    cover = draft.get("cover", "")
    cover_asset = _cover_asset(draft)
    if cover_asset is not None:
        uri = mapper(cover_asset)
        cover = uri or cover
    if not content.strip() and not content_en.strip():
        warnings.append("正文为空：预览只显示标题与摘要。")
    if content.strip() and not content_en.strip():
        warnings.append("尚未填写英文正文（content_en）；英文页面会回退到中文。")

    build = _build_module()
    payload = {
        "title": draft["title"] or draft["title_en"] or "未命名草稿",
        "title_en": draft["title_en"],
        "summary": draft["summary"],
        "summary_en": draft["summary_en"],
        "content": content,
        "content_en": content_en,
        "slug": draft.get("slug") or "preview",
        "date": draft.get("date") or common.today_iso(),
        "section": draft.get("section") or "",
        "tags": draft.get("tags") or [],
        "cover": cover,
        "draft": True,
        "series": draft.get("series") or "",
        "series_order": draft.get("series_order") or 0,
    }
    want_en = str(lang or "zh").lower().startswith("en")
    try:
        post = build.post_from_payload(payload)
        with build.language(want_en):
            localized = build.localized(post)
            html = build.render_post_page(localized, preview=True, root="/")
    except CreationError:
        raise
    except Exception as exc:  # noqa: BLE001 - preview must not crash the Studio
        raise DraftError(f"预览渲染失败：{type(exc).__name__}: {exc}", code="preview-failed", status=500) from exc
    return {"html": html, "warnings": common.dedupe(warnings), "lang": "en" if want_en else "zh", "draft_id": did}


def _build_module():
    try:
        import build  # lazy: importing build requires the optional markdown package
    except ImportError as exc:  # pragma: no cover - environment without markdown
        raise DraftError(
            "预览需要 markdown 依赖；请先运行 python -m pip install -r requirements.txt。",
            code="dependency-missing",
            status=503,
        ) from exc
    return build


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def _check_assets(base_path, draft: dict) -> tuple[list[dict], list[str]]:
    issues: list[dict] = []
    referenced: list[str] = []
    for asset in draft.get("assets") or []:
        name = str(asset.get("name") or "")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in ASSET_EXTS:
            issues.append(
                {
                    "level": "error",
                    "code": "unsupported-asset",
                    "message": f"草稿素材「{name}」不是受支持的图片格式，无法发布到 static/images/。",
                    "field": "assets",
                }
            )
            continue
        data = _read_asset(base_path, draft["id"], asset)
        if data is None:
            issues.append(
                {
                    "level": "error",
                    "code": "missing-asset",
                    "message": f"草稿素材文件缺失：{name}（请重新上传后再发布）。",
                    "field": "assets",
                }
            )
            continue
        if common.sha256_bytes(data) != asset.get("sha256"):
            issues.append(
                {
                    "level": "error",
                    "code": "asset-changed",
                    "message": f"草稿素材「{name}」的校验和与记录不一致，可能已被外部修改；请重新上传。",
                    "field": "assets",
                }
            )
        if len(data) > common.MAX_PUBLIC_FILE_BYTES:
            issues.append(
                {
                    "level": "error",
                    "code": "asset-too-large",
                    "message": f"草稿素材「{name}」超过单文件上限 {common.human_size(common.MAX_PUBLIC_FILE_BYTES)}。",
                    "field": "assets",
                }
            )

    # Missing references in either language body or the cover.
    def collector(asset: dict) -> str:
        referenced.append(asset["name"])
        return "assets/" + asset["name"]

    for key in ("content", "content_en"):
        _, used, missing = _rewrite_refs(draft.get(key, ""), draft, collector)
        referenced.extend(sorted(used))
        for ref in common.dedupe(missing):
            issues.append(
                {
                    "level": "error",
                    "code": "missing-asset",
                    "message": f"正文引用了不存在的草稿素材：{ref}（请上传该图片或修正引用）。",
                    "field": key,
                }
            )
    cover_asset = _cover_asset(draft)
    cover = draft.get("cover", "")
    if cover:
        if cover_asset is not None:
            referenced.append(cover_asset["name"])
        elif not cover.lower().startswith(("http://", "https://", "//", "data:")):
            candidate = cover.replace("\\", "/").lstrip("/")
            if candidate.startswith("static/"):
                candidate = candidate[len("static/") :]
            target = base_path / "static" / candidate
            if not (target.is_file() and common.is_within(target, base_path / "static")):
                issues.append(
                    {
                        "level": "warn",
                        "code": "missing-cover-file",
                        "message": f"封面文件不存在：static/{candidate}（发布后文章会回退到默认插画）。",
                        "field": "cover",
                    }
                )
    for asset in draft.get("assets") or []:
        if asset.get("name") not in set(referenced):
            issues.append(
                {
                    "level": "info",
                    "code": "unused-asset",
                    "message": f"草稿素材「{asset.get('name')}」未被正文或封面引用，发布时不会公开。",
                    "field": "assets",
                }
            )
    return issues, referenced


def _scan_draft_fields(draft: dict) -> list[dict]:
    issues: list[dict] = []
    for field in ("title", "title_en", "summary", "summary_en", "series", "cover", "collection", "source"):
        value = draft.get(field)
        if isinstance(value, str) and value.strip():
            issues.extend(scan_text(value, field=field, scope="metadata", privacy=True))
    for field in ("tags", "tags_en"):
        for tag in draft.get(field) or []:
            issues.extend(scan_text(str(tag), field=field, scope="metadata", privacy=True))
    for index, item in enumerate(draft.get("references") or []):
        line = _reference_line(item)
        if line:
            issues.extend(scan_text(line, field=f"references[{index}]", scope="metadata", privacy=True))
            url = item.get("url") or item.get("link") if isinstance(item, dict) else ""
            if url and not re.match(r"^https?://", str(url).strip(), re.IGNORECASE):
                issues.append(
                    {
                        "level": "error",
                        "code": "bad-reference-url",
                        "message": f"参考文献第 {index + 1} 条的链接不是 http(s) 地址：{str(url)[:60]}",
                        "field": f"references[{index}]",
                    }
                )
    for key in ("content", "content_en"):
        issues.extend(scan_text(draft.get(key, ""), field=key, scope="content", privacy=False))
    return issues


def check_draft(base, draft_id) -> dict:
    """Run preflight + bilingual / privacy / credential / asset checks."""

    base_path = _base(base)
    draft = _load_draft(base_path, draft_id)
    did = draft["id"]
    issues: list[dict] = []

    # Resolve asset references to data URIs so preflight does not report them as
    # missing local images; missing references are reported by _check_assets.
    def mapper(asset: dict) -> str:
        return _data_uri(base_path, did, asset) or ("assets/" + asset["name"])

    content, _, _ = _rewrite_refs(draft["content"], draft, mapper)
    content_en, _, _ = _rewrite_refs(draft["content_en"], draft, mapper)
    cover = draft.get("cover", "")
    cover_asset = _cover_asset(draft)
    if cover_asset is not None:
        cover = mapper(cover_asset)
    section_key = preflight.SECTION_ALIASES.get((draft.get("section") or "").lower(), "")

    payload = {
        "title": draft["title"],
        "title_en": draft["title_en"],
        "summary": draft["summary"],
        "summary_en": draft["summary_en"],
        "content": content,
        "content_en": content_en,
        "slug": draft.get("slug") or "draft-preview",
        "date": draft.get("date") or common.today_iso(),
        "section": section_key or draft.get("section") or "",
        "tags": draft.get("tags") or [],
        "cover": cover,
        "draft": False,
        "as_of": "",
        "series": draft.get("series") or "",
        "series_order": draft.get("series_order") or 0,
        "sources": [],
    }
    try:
        issues.extend(preflight.run(payload, base=base_path))
    except Exception as exc:  # noqa: BLE001 - never let the checker crash the Studio
        issues.append(
            {
                "level": "info",
                "code": "preflight-incomplete",
                "message": f"发布前检查未能全部完成：{type(exc).__name__}",
                "field": "",
            }
        )

    # Our own structural checks.
    if not draft["content"].strip() and not draft["content_en"].strip():
        issues.append(
            {"level": "error", "code": "empty-content", "message": "正文为空：请填写中文或英文正文后再发布。", "field": "content"}
        )
    if draft.get("section") and not section_key:
        options = "、".join(preflight.SECTION_NAMES)
        issues.append(
            {
                "level": "error",
                "code": "bad-section",
                "message": f"未知栏目「{draft.get('section')[:30]}」，构建时会报错；可选值：{options}",
                "field": "section",
            }
        )
    if draft["content_en"].strip():
        if not draft["title_en"].strip():
            issues.append(
                {"level": "warn", "code": "missing-title-en", "message": "有英文正文但缺少英文标题（title_en），英文页会回退到中文标题。", "field": "title_en"}
            )
        if not draft["summary_en"].strip():
            issues.append(
                {"level": "warn", "code": "missing-summary-en", "message": "有英文正文但缺少英文摘要（summary_en），英文列表会使用自动截断的正文。", "field": "summary_en"}
            )
        if not draft["content"].strip():
            issues.append(
                {"level": "warn", "code": "missing-zh-content", "message": "只有英文正文：中文页面会回退显示英文原文。", "field": "content"}
            )
    elif draft["content"].strip():
        issues.append(
            {"level": "info", "code": "no-english-body", "message": "尚未填写英文正文（content_en）；纯中文文章可忽略。", "field": "content_en"}
        )
    if draft["tags"] and not draft["tags_en"]:
        issues.append(
            {"level": "info", "code": "missing-tags-en", "message": "尚未填写英文标签（tags_en），英文页标签会保留中文。", "field": "tags_en"}
        )

    asset_issues, _ = _check_assets(base_path, draft)
    issues.extend(asset_issues)
    issues.extend(_scan_draft_fields(draft))

    summary = preflight.summarize(issues)
    return {
        "ok": summary["errors"] == 0,
        "target_type": "draft",
        "target_id": did,
        "title": draft["title"],
        "issues": issues,
        "summary": summary,
        "checked_at": _now_iso(),
    }


# ---------------------------------------------------------------------------
# Publishing
# ---------------------------------------------------------------------------


def _md_quote(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _front_matter_list(key: str, values: list[str]) -> list[str]:
    if not values:
        return [f"{key}: []"]
    return [f"{key}: {json.dumps(list(values), ensure_ascii=False)}"]


def _render_post_markdown(draft: dict, *, content: str, content_en: str, cover: str) -> str:
    lines = ["---"]
    lines.append(f"title: {_md_quote(draft['title'] or draft['title_en'] or draft['slug'])}")
    lines.append(f"title_en: {_md_quote(draft['title_en'])}")
    lines.append(f"date: {draft['date']}")
    if draft.get("section"):
        lines.append(f"section: {draft['section']}")
    lines.extend(_front_matter_list("tags", draft.get("tags") or []))
    lines.extend(_front_matter_list("tags_en", draft.get("tags_en") or []))
    lines.append(f"summary: {_md_quote(draft['summary'])}")
    lines.append(f"summary_en: {_md_quote(draft['summary_en'])}")
    lines.append(f"cover: {_md_quote(cover)}")
    if draft.get("series"):
        lines.append(f"series: {_md_quote(draft['series'])}")
        if draft.get("series_order"):
            lines.append(f"series_order: {draft['series_order']}")
    references = [_reference_line(item) for item in draft.get("references") or []]
    references = [line for line in references if line]
    if references:
        lines.append("references:")
        for line in references:
            lines.append(f"  - {_md_quote(line)}")
    else:
        lines.append("references: []")
    lines.append("draft: false")
    lines.append("---")
    lines.append("")
    body = content.strip()
    if content_en.strip():
        body = (body + "\n\n" if body else "") + "<!-- edward:en -->\n\n" + content_en.strip()
    lines.append(body)
    return "\n".join(lines).rstrip("\n") + "\n"


def _posts_dir(base_path) -> Path:
    return base_path / "posts"


def _post_files(base_path) -> list[Path]:
    directory = _posts_dir(base_path)
    if not directory.is_dir():
        return []
    return [path for path in sorted(directory.glob("*.md")) if path.is_file() and not path.is_symlink()]


def _post_slug_of(path: Path, build) -> str:
    stem = path.stem
    match = re.match(r"^(\d{4}-\d{2}-\d{2})[-_](.+)$", stem)
    raw = match.group(2) if match else stem
    try:
        text = path.read_text(encoding="utf-8")
        meta, _ = build.parse_front_matter(text)
        if meta.get("slug"):
            raw = str(meta["slug"])
    except (OSError, UnicodeDecodeError):
        pass
    return _slugify(raw) or _slugify(stem)


def _find_post_by_slug(base_path, slug: str, build) -> Path | None:
    target = _slugify(slug)
    for path in _post_files(base_path):
        if _post_slug_of(path, build) == target:
            return path
    return None


def _existing_post_files(base_path, build) -> list[dict]:
    rows = []
    for path in _post_files(base_path):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        meta, _ = build.parse_front_matter(text)
        rows.append({"path": path, "slug": _post_slug_of(path, build), "title": str(meta.get("title") or ""), "draft": str(meta.get("draft") or "").lower() in {"true", "yes", "1", "是"}})
    return rows


def _content_hash_for_publish(draft: dict, content: str, content_en: str, cover: str) -> str:
    payload = {
        "title": draft["title"],
        "title_en": draft["title_en"],
        "summary": draft["summary"],
        "summary_en": draft["summary_en"],
        "content": content,
        "content_en": content_en,
        "cover": cover,
        "date": draft["date"],
        "section": draft.get("section", ""),
        "tags": draft.get("tags") or [],
        "tags_en": draft.get("tags_en") or [],
        "references": draft.get("references") or [],
    }
    return common.sha256_bytes(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def draft_content_hash(draft: dict) -> str:
    """Stable hash of everything that would change a published draft's content.

    Used by the local scheduler to detect edits between scheduling and due time.
    Bookkeeping fields (``updated_at``, ``version``, ``published`` …) are ignored.
    """

    record = draft if isinstance(draft, dict) else {}
    payload = {
        "title": record.get("title", ""),
        "title_en": record.get("title_en", ""),
        "summary": record.get("summary", ""),
        "summary_en": record.get("summary_en", ""),
        "content": record.get("content", ""),
        "content_en": record.get("content_en", ""),
        "kind": record.get("kind", ""),
        "section": record.get("section", ""),
        "tags": record.get("tags") or [],
        "tags_en": record.get("tags_en") or [],
        "series": record.get("series", ""),
        "series_order": record.get("series_order", 0),
        "date": record.get("date", ""),
        "cover": record.get("cover", ""),
        "references": record.get("references") or [],
        "slug": record.get("slug", ""),
        "assets": sorted(
            (str(item.get("name") or ""), str(item.get("sha256") or ""))
            for item in (record.get("assets") or [])
            if isinstance(item, dict)
        ),
    }
    return common.sha256_bytes(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _snapshot_post(base_path, *, slug: str, draft_id: str, markdown: str, post_path: str, assets: list[dict], reason: str = "publish") -> str:
    directory = _posts_versions_dir(base_path, slug)
    common.ensure_dir(directory)
    version_id = _unique_version_id(directory)
    build = _build_module()
    meta, _ = build.parse_front_matter(markdown)
    snapshot = {
        "id": version_id,
        "kind": "post-release",
        "slug": slug,
        "draft_id": draft_id,
        "created_at": _now_iso(),
        "reason": reason,
        "title": str(meta.get("title") or ""),
        "date": str(meta.get("date") or ""),
        "post_path": post_path,
        "markdown": markdown,
        "sha256": common.sha256_bytes(markdown.encode("utf-8")),
        "assets": assets,
    }
    common.atomic_write_json(directory / f"{version_id}.json", snapshot)
    return version_id


def _upload_name(asset: dict) -> str:
    sha = str(asset.get("sha256") or "")
    if not re.fullmatch(r"[a-f0-9]{64}", sha):
        raise DraftError(f"草稿素材校验和无效：{asset.get('name')}", code="bad-asset", status=500)
    ext = str(asset.get("name") or "").rsplit(".", 1)[-1].lower()
    if ext == "jpeg":
        ext = "jpg"
    if ext not in ASSET_EXTS:
        raise DraftError(f"草稿素材格式不受支持：{asset.get('name')}", code="unsupported-asset")
    return f"upload-{sha[:24]}.{ext}"


def publish_draft(base, draft_id, *, confirm=False) -> dict:
    """Explicitly publish a checked draft to ``posts/<date>-<slug>.md``.

    * ``confirm=True`` is required.
    * Blocking checks must pass; existing articles with the same slug are never
      overwritten.  Re-publishing *this draft's own* article (same slug, same
      path) is treated as an explicit revision and appends a new snapshot.
    * Referenced images are copied to ``static/images/upload-<sha24>.<ext>``.
    * No git commit, no push, no deploy.
    """

    if confirm is not True:
        raise DraftError("发布文章需要显式确认（confirm=True）。", code="confirm-required")
    base_path = _base(base)
    draft = _load_draft(base_path, draft_id)
    did = draft["id"]

    report = check_draft(base_path, did)
    if not report["ok"]:
        errors = [issue for issue in report["issues"] if issue.get("level") == "error"]
        first = errors[0]["message"] if errors else "发布前检查未通过。"
        error = DraftError(f"发布前检查未通过（{len(errors)} 个错误）：{first}", code="check-failed", status=422)
        error.report = report
        raise error

    build = _build_module()
    slug = draft.get("slug") or _derive_slug(draft["title"], draft["title_en"])
    if not slug:
        slug = f"draft-{did}"
    slug = _check_slug(slug)
    date = draft.get("date") or common.today_iso()
    try:
        build._parse_date(date, common.beijing_now().date())
    except Exception as exc:  # noqa: BLE001
        raise DraftError(f"发布日期无效：{date}", code="bad-date") from exc
    filename = f"{date}-{slug}.md"
    rel_post = f"posts/{filename}"
    posts_dir = _posts_dir(base_path)
    target = posts_dir / filename
    if not common.is_within(target, posts_dir):
        raise DraftError("目标文章路径越界。", code="path-traversal")

    own = draft.get("published") if isinstance(draft.get("published"), dict) else None
    own_slug = str((own or {}).get("slug") or "")
    own_path = str((own or {}).get("path") or "")
    existing = _find_post_by_slug(base_path, slug, build)
    updating = False
    if existing is not None:
        existing_rel = existing.relative_to(base_path).as_posix()
        if own and own_slug == slug and own_path == existing_rel:
            if existing_rel != rel_post:
                raise DraftError(
                    f"该草稿已发布为 {own_path}；修订时请保持日期不变（当前日期会改名为 {rel_post}），"
                    "或先取消旧文章再以新 slug 发布。",
                    code="slug-exists",
                    status=409,
                )
            updating = True
        else:
            raise DraftError(
                f"目标 slug「{slug}」已存在（{existing.name}），已拒绝发布，不会覆盖现有文章；请修改标题或 slug。",
                code="slug-exists",
                status=409,
            )
    elif target.exists():
        raise DraftError(f"目标文章已存在：{rel_post}，已拒绝覆盖。", code="slug-exists", status=409)

    # --- Resolve assets: only referenced images are copied to the public tree.
    static_images = base_path / "static" / "images"
    lookup = _asset_lookup(draft)
    used: set[str] = set()
    missing: list[str] = []

    def publish_mapper(asset: dict) -> str:
        name = _upload_name(asset)
        return "images/" + name

    def resolve(ref: str):
        asset = _resolve_asset_ref(ref, lookup)
        if asset is None:
            if _looks_like_asset_ref(ref):
                missing.append(str(ref).strip().strip("<>"))
            return None
        return asset

    def rewrite(text: str) -> str:
        def md_replace(match: re.Match) -> str:
            alt, target_ref, tail = match.group(1), match.group(2), match.group(3) or ""
            asset = resolve(target_ref)
            if asset is None:
                return match.group(0)
            used.add(asset["name"])
            return f"![{alt}]({publish_mapper(asset)}{tail})"

        text = _MD_IMAGE_RE.sub(md_replace, text)

        def img_replace(match: re.Match) -> str:
            token = match.group(2)
            asset = resolve(token[1:-1])
            if asset is None:
                return match.group(0)
            used.add(asset["name"])
            return match.group(1) + token[0] + publish_mapper(asset) + token[0]

        return _HTML_IMG_RE.sub(img_replace, text)

    content = rewrite(draft["content"])
    content_en = rewrite(draft["content_en"])
    if missing:
        raise DraftError("正文引用了不存在的草稿素材：" + "、".join(common.dedupe(missing)), code="missing-asset", status=422)

    cover = draft.get("cover", "")
    cover_asset = _cover_asset(draft)
    if cover_asset is not None:
        used.add(cover_asset["name"])
        cover = publish_mapper(cover_asset)

    by_name = {asset["name"]: asset for asset in draft.get("assets") or [] if isinstance(asset, dict) and asset.get("name")}
    assets_to_publish: list[dict] = []
    for name in sorted(used):
        asset = by_name.get(name)
        if asset is None:
            raise DraftError(f"草稿素材记录缺失：{name}", code="missing-asset", status=422)
        data = _read_asset(base_path, did, asset)
        if data is None:
            raise DraftError(f"草稿素材文件缺失：{name}（请重新上传）", code="missing-asset", status=422)
        if common.sha256_bytes(data) != asset.get("sha256"):
            raise DraftError(f"草稿素材「{name}」校验和不一致，可能已被外部修改；请重新上传。", code="asset-changed", status=422)
        assets_to_publish.append({"asset": asset, "data": data})

    # --- Copy images (content-addressed names; reuse identical existing files).
    created_images: list[Path] = []
    public_assets: list[dict] = []
    try:
        for entry in assets_to_publish:
            asset, data = entry["asset"], entry["data"]
            dest_name = _upload_name(asset)
            dest = static_images / dest_name
            if not common.is_within(dest, static_images):
                raise DraftError("公开图片路径越界。", code="path-traversal")
            if dest.is_file() and not dest.is_symlink():
                if common.sha256_file(dest) != asset["sha256"]:
                    raise DraftError(
                        f"公开图片命名冲突：static/images/{dest_name} 已存在但内容不同，已中止发布。",
                        code="asset-collision",
                        status=409,
                    )
            else:
                common.ensure_dir(static_images)
                common.atomic_write_bytes(dest, data)
                created_images.append(dest)
            public_assets.append(
                {
                    "path": f"static/images/{dest_name}",
                    "url": f"/static/images/{dest_name}",
                    "name": dest_name,
                    "size": len(data),
                    "sha256": asset["sha256"],
                    "asset": asset["name"],
                }
            )

        # --- Markdown + front matter.
        markdown = _render_post_markdown(draft, content=content, content_en=content_en, cover=cover)
        common.ensure_dir(posts_dir)
        common.atomic_write_bytes(target, markdown.encode("utf-8"))

        # --- Snapshot (embeds the Markdown and every image published in this release).
        snapshot_assets = []
        for entry in assets_to_publish:
            asset, data = entry["asset"], entry["data"]
            snapshot_assets.append(
                {
                    "name": _upload_name(asset),
                    "path": f"static/images/{_upload_name(asset)}",
                    "asset": asset["name"],
                    "size": len(data),
                    "sha256": asset["sha256"],
                    "data_base64": base64.b64encode(data).decode("ascii"),
                }
            )
        version_id = _snapshot_post(
            base_path,
            slug=slug,
            draft_id=did,
            markdown=markdown,
            post_path=rel_post,
            assets=snapshot_assets,
            reason="revise" if updating else "publish",
        )
    except Exception:
        # Remove only the public images this call created; never touch posts or
        # images that existed before.
        for path in created_images:
            try:
                if path.is_file() and common.is_within(path, static_images):
                    path.unlink()
            except OSError:
                pass
        raise

    # --- Record publication on the private draft (no version bump: content hash
    # stays stable for the scheduler).
    updated = copy.deepcopy(draft)
    updated["published"] = {
        "slug": slug,
        "path": rel_post,
        "version_id": version_id,
        "at": _now_iso(),
        "content_hash": draft_content_hash(draft),
        "title": draft["title"],
    }
    _save_record(base_path, updated)

    files = [
        {
            "path": rel_post,
            "size": len(markdown.encode("utf-8")),
            "sha256": common.sha256_bytes(markdown.encode("utf-8")),
            "kind": "post",
        }
    ] + [
        {"path": item["path"], "size": item["size"], "sha256": item["sha256"], "kind": "image"}
        for item in public_assets
    ]
    return {
        "post_slug": slug,
        "path": rel_post,
        "url": f"/posts/{slug}.html",
        "files": files,
        "version_id": version_id,
        "updated": updating,
        "date": date,
        "published_at": _now_iso(),
        "title": draft["title"],
    }


# ---------------------------------------------------------------------------
# Published post versions / rollback
# ---------------------------------------------------------------------------


def list_post_versions(base, slug) -> list[dict]:
    base_path = _base(base)
    safe_slug = _check_slug(slug)
    directory = _posts_versions_dir(base_path, safe_slug)
    if not directory.is_dir():
        return []
    rows: list[dict] = []
    for path in sorted(directory.glob("*.json")):
        if not path.is_file() or path.is_symlink():
            continue
        raw = common.read_json(path, default=None)
        if not isinstance(raw, dict):
            continue
        rows.append(
            {
                "id": str(raw.get("id") or path.stem),
                "slug": safe_slug,
                "created_at": str(raw.get("created_at") or ""),
                "reason": str(raw.get("reason") or ""),
                "title": str(raw.get("title") or ""),
                "date": str(raw.get("date") or ""),
                "post_path": str(raw.get("post_path") or ""),
                "sha256": str(raw.get("sha256") or ""),
                "asset_count": len(raw.get("assets") or []) if isinstance(raw.get("assets"), list) else 0,
                "draft_id": str(raw.get("draft_id") or ""),
            }
        )
    rows.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    return rows


_UPLOAD_REF_RE = re.compile(r"images/(upload-[a-f0-9]{24}\.[A-Za-z0-9]+)")


def rollback_post(base, slug, version_id, *, confirm=False) -> dict:
    """Restore an old Markdown release (and the images it introduced).

    Only the snapshot's own post path is rewritten and missing images are
    re-created; no current post or image is ever deleted.  The current state of
    the same post is snapshotted first so the rollback itself can be undone.
    """

    if confirm is not True:
        raise DraftError("回滚文章需要显式确认（confirm=True）。", code="confirm-required")
    base_path = _base(base)
    safe_slug = _check_slug(slug)
    vid = str(version_id or "").strip()
    if not _VERSION_ID_RE.match(vid):
        raise DraftError("文章版本标识不合法。", code="bad-version")
    directory = _posts_versions_dir(base_path, safe_slug)
    snapshot_path = directory / f"{vid}.json"
    if not snapshot_path.is_file() or snapshot_path.is_symlink():
        raise DraftError(f"文章版本不存在：{vid}", code="version-not-found", status=404)
    snapshot = common.read_json(snapshot_path, default=None)
    if not isinstance(snapshot, dict):
        raise DraftError("文章版本数据损坏。", code="corrupt-version", status=500)
    if str(snapshot.get("slug") or "") != safe_slug:
        raise DraftError("文章版本与 slug 不匹配。", code="bad-version", status=400)
    markdown = snapshot.get("markdown")
    if not isinstance(markdown, str) or not markdown.strip():
        raise DraftError("文章版本缺少 Markdown 内容，无法回滚。", code="corrupt-version", status=500)
    if common.sha256_bytes(markdown.encode("utf-8")) != snapshot.get("sha256"):
        raise DraftError("文章版本校验和不一致，快照可能已损坏。", code="corrupt-version", status=500)

    posts_dir = _posts_dir(base_path)
    raw_post_path = str(snapshot.get("post_path") or "")
    try:
        rel = common.safe_relpath(raw_post_path)
    except CreationError as exc:
        raise DraftError("文章版本中的路径不合法。", code="bad-version", status=500) from exc
    if len(rel.parts) != 2 or rel.parts[0] != "posts" or not rel.name.endswith(".md"):
        raise DraftError("文章版本中的路径不合法。", code="bad-version", status=500)
    target = posts_dir / rel.name
    if not common.is_within(target, posts_dir):
        raise DraftError("目标文章路径越界。", code="path-traversal")

    static_images = base_path / "static" / "images"
    new_snapshot = ""
    current_markdown: str | None = None
    if target.is_file() and not target.is_symlink():
        try:
            current_markdown = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            current_markdown = None
    if current_markdown is not None:
        # Capture the current release (markdown + images it references) before
        # overwriting, so this rollback can itself be rolled back.
        current_assets: list[dict] = []
        for name in sorted(set(_UPLOAD_REF_RE.findall(current_markdown))):
            image = static_images / name
            try:
                if not image.is_file() or image.is_symlink():
                    continue
                data = image.read_bytes()
            except OSError:
                continue
            current_assets.append(
                {
                    "name": name,
                    "path": f"static/images/{name}",
                    "size": len(data),
                    "sha256": common.sha256_bytes(data),
                    "data_base64": base64.b64encode(data).decode("ascii"),
                }
            )
        new_snapshot = _snapshot_post(
            base_path,
            slug=safe_slug,
            draft_id=str(snapshot.get("draft_id") or ""),
            markdown=current_markdown,
            post_path=rel.as_posix(),
            assets=current_assets,
            reason="before-rollback",
        )

    # Restore the old images (only add / repair; never delete current images).
    restored_assets: list[dict] = []
    for entry in snapshot.get("assets") or []:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        name = str(entry["name"])
        if not re.fullmatch(r"upload-[a-f0-9]{24}\.[A-Za-z0-9]+", name):
            raise DraftError("文章版本中的图片名不合法。", code="bad-version", status=500)
        data_b64 = entry.get("data_base64")
        if not isinstance(data_b64, str):
            continue
        try:
            data = base64.b64decode(data_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise DraftError(f"文章版本中的图片数据损坏：{name}", code="corrupt-version", status=500) from exc
        if entry.get("sha256") and common.sha256_bytes(data) != entry["sha256"]:
            raise DraftError(f"文章版本中的图片校验和不一致：{name}", code="corrupt-version", status=500)
        dest = static_images / name
        if not common.is_within(dest, static_images):
            raise DraftError("图片路径越界。", code="path-traversal")
        common.ensure_dir(static_images)
        common.atomic_write_bytes(dest, data)
        restored_assets.append({"path": f"static/images/{name}", "size": len(data), "sha256": common.sha256_bytes(data), "kind": "image"})

    common.ensure_dir(posts_dir)
    common.atomic_write_bytes(target, markdown.encode("utf-8"))
    return {
        "post_slug": safe_slug,
        "path": rel.as_posix(),
        "restored_from": vid,
        "version_id": new_snapshot,
        "files": [{"path": rel.as_posix(), "size": len(markdown.encode("utf-8")), "sha256": common.sha256_bytes(markdown.encode("utf-8")), "kind": "post"}] + restored_assets,
        "restored_at": _now_iso(),
    }
