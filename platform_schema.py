"""Unified, extensible metadata schema for Edward's Notes works.

Existing ``works.json`` entries remain valid: missing fields receive defaults and
unknown fields are preserved.  New content types can be declared in the optional
``content_types.json`` at the repository root; unknown ``kind`` values are still
accepted when they carry ``kind_label`` / ``kind_label_en`` metadata, so adding a
new type never requires editing the main site core.
"""

from __future__ import annotations

import re
from typing import Any

from creation_common import BASE, dedupe, read_json, safe_slug, single_line

#: Built-in kinds.  ``category`` groups the public portfolio; ``template`` names
#: the creation template that is offered by Studio (optional).
DEFAULT_KINDS: dict[str, dict[str, str]] = {
    "article": {"label": "文章", "label_en": "Article", "category": "writing", "template": "article"},
    "essay": {"label": "随笔", "label_en": "Essay", "category": "writing", "template": "article"},
    "literature": {"label": "文学", "label_en": "Literature", "category": "writing", "template": "article"},
    "novel": {"label": "长篇小说", "label_en": "Novel", "category": "writing", "template": "article"},
    "essays": {"label": "随笔集", "label_en": "Essays", "category": "writing", "template": "article"},
    "collection": {"label": "作品集", "label_en": "Collection", "category": "writing", "template": "article"},
    "reading": {"label": "读书笔记", "label_en": "Reading Notes", "category": "notes", "template": "reading"},
    "research": {"label": "财经研究", "label_en": "Research", "category": "research", "template": "finance"},
    "math": {"label": "数学随笔", "label_en": "Math Essay", "category": "math", "template": "math"},
    "photography": {"label": "摄影图集", "label_en": "Photography", "category": "photography", "template": "photography"},
    "music": {"label": "音乐赏析", "label_en": "Music", "category": "music", "template": "music"},
    "interactive": {"label": "交互作品", "label_en": "Interactive Work", "category": "interactive", "template": "interactive"},
    "original": {"label": "原创作品", "label_en": "Original Work", "category": "original", "template": "original"},
}

DEFAULT_CATEGORIES: dict[str, dict[str, str]] = {
    "writing": {"label": "写作", "label_en": "Writing"},
    "notes": {"label": "读书笔记", "label_en": "Reading Notes"},
    "research": {"label": "研究", "label_en": "Research"},
    "math": {"label": "数学", "label_en": "Mathematics"},
    "photography": {"label": "摄影", "label_en": "Photography"},
    "music": {"label": "音乐", "label_en": "Music"},
    "interactive": {"label": "交互", "label_en": "Interactive"},
    "original": {"label": "原创", "label_en": "Original"},
}

STATUS_VALUES = {"draft", "published", "ongoing", "completed", "archived", "连载", "连载中", "完结", "已完结", "已完成"}
PUBLIC_STATUSES = {"published", "ongoing", "completed", "连载", "连载中", "完结", "已完结", "已完成"}
VISIBILITY_VALUES = {"private", "public"}

#: Fields copied to the public registry / public pages.  Anything else is kept
#: locally in the private work record and never written to works.json.
PUBLIC_FIELDS = (
    "id",
    "title",
    "title_en",
    "subtitle",
    "subtitle_en",
    "summary",
    "summary_en",
    "description",
    "description_en",
    "kind",
    "kind_label",
    "kind_label_en",
    "category",
    "tags",
    "tags_en",
    "series",
    "series_order",
    "date",
    "updated",
    "cover",
    "status",
    "version",
    "post",
    "related",
    "downloads",
    "interactive",
    "license",
    "credits",
    "language",
    "template",
    "page_html",
    "author",
    "epub",
    "meta",
)

PRIVATE_KEYS = {
    "source",
    "source_path",
    "source_name",
    "source_hash",
    "source_bytes",
    "staging",
    "original",
    "originals",
    "original_files",
    "notes",
    "private_notes",
    "raw",
    "archive",
    "inbox",
    "state_dir",
    "work_dir",
    "entry_path",
    "token",
    "password",
    "secret",
    "credential",
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def load_kinds(base: str | None = None) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """Load built-in kinds plus optional ``content_types.json`` extensions."""
    kinds = {key: dict(value) for key, value in DEFAULT_KINDS.items()}
    categories = {key: dict(value) for key, value in DEFAULT_CATEGORIES.items()}
    root = BASE if base is None else base
    extra = read_json(root / "content_types.json", default=None)
    if isinstance(extra, dict):
        for kind_id, info in (extra.get("types") or {}).items() if isinstance(extra.get("types"), dict) else []:
            if isinstance(info, dict) and re.fullmatch(r"[a-z][a-z0-9_-]{1,40}", str(kind_id)):
                kinds[str(kind_id)] = {
                    "label": single_line(info.get("label") or info.get("title") or kind_id, 60),
                    "label_en": single_line(info.get("label_en") or info.get("title_en") or info.get("label") or kind_id, 60),
                    "category": safe_slug(info.get("category") or "writing", fallback="writing", max_length=32),
                    "template": single_line(info.get("template") or "", 60),
                }
        for cat_id, info in (extra.get("categories") or {}).items() if isinstance(extra.get("categories"), dict) else []:
            if isinstance(info, dict) and re.fullmatch(r"[a-z][a-z0-9_-]{1,40}", str(cat_id)):
                categories[str(cat_id)] = {
                    "label": single_line(info.get("label") or cat_id, 60),
                    "label_en": single_line(info.get("label_en") or info.get("label") or cat_id, 60),
                }
    return kinds, categories


def kind_info(kind: Any, base: str | None = None) -> dict[str, str]:
    kinds, _ = load_kinds(base)
    key = safe_slug(kind or "article", fallback="article", max_length=40).replace("-", "_")
    if key in kinds:
        return dict(kinds[key])
    return {"label": single_line(kind or "作品", 60), "label_en": single_line(kind or "Work", 60), "category": "writing", "template": ""}


def kind_label(kind: Any, lang: str = "zh", base: str | None = None, raw: dict | None = None) -> str:
    info = kind_info(kind, base)
    if lang == "en":
        return single_line((raw or {}).get("kind_label_en") or info.get("label_en") or info.get("label") or kind or "Work", 60)
    return single_line((raw or {}).get("kind_label") or info.get("label") or kind or "作品", 60)


def category_info(category: Any, base: str | None = None) -> dict[str, str]:
    _, categories = load_kinds(base)
    key = safe_slug(category or "writing", fallback="writing", max_length=40).replace("-", "_")
    if key in categories:
        return dict(categories[key])
    return {"label": single_line(category or "其他", 60), "label_en": single_line(category or "Other", 60)}


def _text(value: Any, limit: int = 4000) -> str:
    return single_line(value, limit)


def _long_text(value: Any, limit: int = 20000) -> str:
    if value is None or isinstance(value, bool):
        return ""
    text = value if isinstance(value, str) else str(value)
    return text.replace("\r\n", "\n").replace("\r", "\n")[:limit].strip()


def normalize_tags(value: Any) -> list[str]:
    if isinstance(value, str):
        parts = re.split(r"[,，、;；\n]+", value)
    elif isinstance(value, (list, tuple, set)):
        parts = [str(item) for item in value]
    else:
        parts = []
    return dedupe(single_line(part, 60) for part in parts if single_line(part, 60))


def normalize_date(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    text = str(value).strip()
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if not match:
        return ""
    candidate = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    try:
        from datetime import date

        date.fromisoformat(candidate)
    except ValueError:
        return ""
    return candidate


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_downloads(value: Any) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    if not isinstance(value, (list, tuple)):
        return rows
    for item in value:
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            continue
        path = _text(item.get("path") or item.get("url") or "", 500)
        if not path:
            continue
        label = _text(item.get("label") or item.get("label_en") or path.rsplit("/", 1)[-1], 80)
        rows.append(
            {
                "label": label,
                "label_en": _text(item.get("label_en") or label, 80),
                "path": path,
                "kind": _text(item.get("kind") or "file", 30),
                "size": _int(item.get("size"), 0),
            }
        )
    return rows


def normalize_interactive(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {
        "entry": _text(value.get("entry") or "index.html", 200),
        "width": _int(value.get("width"), 0),
        "height": _int(value.get("height"), 0),
        "allow_downloads": bool(value.get("allow_downloads")),
        "sandbox": "allow-scripts",
    }
    for key in ("version", "source_format", "source_bytes", "processed_bytes", "asset_count", "entry_title", "summary_en"):
        if key in value:
            result[key] = value[key]
    return result


def normalize_work(raw: Any, *, base: str | None = None, public: bool = False) -> dict[str, Any]:
    """Normalize a work record without dropping unknown metadata."""
    source = dict(raw) if isinstance(raw, dict) else {}
    kinds, _ = load_kinds(base)
    title = _text(source.get("title") or source.get("title_en") or source.get("id"), 200)
    work_id = safe_slug(source.get("id") or title, fallback="work", max_length=80)
    kind = safe_slug(source.get("kind") or "article", fallback="article", max_length=40).replace("-", "_")
    info = kinds.get(kind) or kind_info(kind, base)
    category = safe_slug(source.get("category") or info.get("category") or "writing", fallback="writing", max_length=40).replace("-", "_")
    tags = normalize_tags(source.get("tags"))
    tags_en = normalize_tags(source.get("tags_en"))
    summary = _long_text(source.get("summary") or source.get("description") or "", 4000)
    summary_en = _long_text(source.get("summary_en") or source.get("description_en") or "", 4000)
    description = _long_text(source.get("description") or summary, 8000)
    description_en = _long_text(source.get("description_en") or summary_en, 8000)
    status = _text(source.get("status") or "draft", 30)
    if status not in STATUS_VALUES:
        status = "draft"
    visibility = _text(source.get("visibility") or ("public" if public else "private"), 20)
    if visibility not in VISIBILITY_VALUES:
        visibility = "public" if public else "private"
    interactive = normalize_interactive(source.get("interactive"))
    if kind == "interactive" and not interactive:
        interactive = normalize_interactive({})
    date = normalize_date(source.get("date") or source.get("published"))
    updated = normalize_date(source.get("updated") or source.get("updated_at") or date) or date
    related = dedupe(str(item) for item in (source.get("related") or []) if str(item).strip()) if isinstance(source.get("related"), (list, tuple, set)) else normalize_tags(source.get("related"))
    work: dict[str, Any] = {
        "id": work_id,
        "title": title,
        "title_en": _text(source.get("title_en"), 200),
        "subtitle": _text(source.get("subtitle"), 200),
        "subtitle_en": _text(source.get("subtitle_en"), 200),
        "summary": summary,
        "summary_en": summary_en,
        "description": description,
        "description_en": description_en,
        "kind": kind,
        "kind_label": _text(source.get("kind_label") or info.get("label"), 60),
        "kind_label_en": _text(source.get("kind_label_en") or info.get("label_en"), 60),
        "category": category,
        "tags": tags,
        "tags_en": tags_en,
        "series": _text(source.get("series"), 120),
        "series_order": _int(source.get("series_order"), 0),
        "date": date,
        "updated": updated,
        "cover": _text(source.get("cover"), 500),
        "status": status,
        "visibility": visibility,
        "version": max(1, _int(source.get("version"), 1)),
        "post": _text(source.get("post"), 160),
        "related": related,
        "downloads": normalize_downloads(source.get("downloads")),
        "interactive": interactive,
        "license": _text(source.get("license"), 200),
        "credits": _long_text(source.get("credits"), 2000),
        "language": _text(source.get("language") or ("bilingual" if summary_en or _text(source.get("title_en"), 200) else "zh"), 20),
        "template": _text(source.get("template"), 60),
        "page_html": _text(source.get("page_html"), 500),
        "author": _text(source.get("author") or "Edward", 120),
        "epub": _text(source.get("epub"), 500),
        "meta": source.get("meta") if isinstance(source.get("meta"), dict) else {},
        "created_at": _text(source.get("created_at"), 40),
        "updated_at": _text(source.get("updated_at"), 40),
    }
    # Preserve extension fields (future content types) while excluding private
    # and source-material keys from public records.
    known = set(work)
    for key, value in source.items():
        if key in known or key in PRIVATE_KEYS:
            continue
        if public and (key.startswith("_") or key.startswith("private_") or key.startswith("source_") or key.startswith("staging_")):
            continue
        if not public:
            work[key] = value
    if public:
        return {key: work[key] for key in PUBLIC_FIELDS if key in work}
    return work


def public_work(raw: Any, *, base: str | None = None) -> dict[str, Any]:
    """Project a work record to the public-safe field set."""
    work = normalize_work(raw, base=base, public=True)
    return {key: value for key, value in work.items() if key in PUBLIC_FIELDS}


def is_public(work: Any) -> bool:
    if not isinstance(work, dict):
        return False
    return work.get("visibility") == "public" and str(work.get("status") or "") in PUBLIC_STATUSES


def validate_work(raw: Any, *, base: str | None = None) -> list[dict[str, str]]:
    """Return validation issues (error/warn) for a work record."""
    issues: list[dict[str, str]] = []
    work = normalize_work(raw, base=base)
    if not work.get("title"):
        issues.append({"level": "error", "code": "missing-title", "message": "作品缺少标题。"})
    if not work.get("id"):
        issues.append({"level": "error", "code": "missing-id", "message": "作品缺少标识。"})
    if not work.get("summary"):
        issues.append({"level": "warn", "code": "missing-summary", "message": "尚未填写简介；公开页将只显示标题。"})
    if not work.get("title_en") or not work.get("summary_en"):
        issues.append({"level": "warn", "code": "missing-translation", "message": "英文标题或简介未填写，英文页会回退到中文。"})
    if work.get("kind") == "interactive" and not work.get("interactive", {}).get("entry"):
        issues.append({"level": "error", "code": "missing-entry", "message": "交互作品缺少入口 HTML。"})
    if not work.get("date"):
        issues.append({"level": "warn", "code": "missing-date", "message": "未填写作品日期。"})
    return issues


def work_sort_key(work: dict[str, Any]) -> tuple[str, str, str]:
    return (str(work.get("date") or "0000-00-00"), str(work.get("updated") or ""), str(work.get("title") or ""))


def work_language(work: dict[str, Any]) -> str:
    return "bilingual" if work.get("title_en") or work.get("summary_en") else "zh"
