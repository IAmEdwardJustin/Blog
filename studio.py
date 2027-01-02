#!/usr/bin/env python3
"""Local Studio for Edward's Notes.

A tiny local-only writing server built on http.server. It is intentionally
not designed for deployment: it listens on loopback, accepts no CORS requests,
and edits the Markdown files in this folder directly.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import build as site_builder
import publisher
import management
import desk
import console_tools
import preflight
import export_tools
import research_store
import media_meta
import charts
import workbench
import books
import launcher
import platform_api
import creation_common
import platform_schedule


BASE_DIR = Path(__file__).resolve().parent
POSTS_DIR = BASE_DIR / "posts"
STUDIO_DIR = BASE_DIR / "studio"
STATIC_DIR = BASE_DIR / "static"
DIST_DIR = BASE_DIR / "dist"

MAX_JSON_BYTES = 16 * 1024 * 1024
#: 交互作品导入允许更大的本机 JSON（36 MB 的 HTML 经 base64 约 48 MB）。
MAX_PLATFORM_JSON_BYTES = 160 * 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
MUTATION_LOCK = threading.Lock()
COMMENTS_LOCK = threading.Lock()
LOCAL_COMMENTS_FILE = BASE_DIR / ".studio-comments.json"

MIME_OVERRIDES = {
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".svg": "image/svg+xml",
    ".svgz": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str, detail: str | None = None):
        super().__init__(message)
        self.status = int(status)
        self.message = message
        self.detail = detail


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_iso_date(value: object) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return date.today()
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise ApiError(400, "日期格式不正确", "请使用 YYYY-MM-DD。") from exc


def normalize_tags(value: object) -> list[str]:
    if isinstance(value, str):
        parts = re.split(r"[,，#]", value)
    elif isinstance(value, list):
        parts = [str(item) for item in value]
    else:
        parts = []
    result: list[str] = []
    for part in parts:
        tag = re.sub(r"\s+", " ", part.strip().lstrip("#")).strip()
        if not tag:
            continue
        if len(tag) > 24:
            raise ApiError(400, "标签太长", "单个标签请控制在 24 个字符以内。")
        if tag not in result:
            result.append(tag)
    if len(result) > 12:
        raise ApiError(400, "标签太多", "一篇文章最多使用 12 个标签。")
    return result


def normalize_section(value: object) -> str:
    try:
        return site_builder.section_key(value)
    except site_builder.BuildError as exc:
        raise ApiError(400, str(exc)) from exc


def normalize_payload(payload: dict[str, object], original_slug: str | None = None) -> dict[str, object]:
    title = re.sub(r"\s+", " ", str(payload.get("title") or "")).strip()
    title_en = re.sub(r"\s+", " ", str(payload.get("title_en") or "")).strip()
    summary_en = re.sub(r"\s+", " ", str(payload.get("summary_en") or "")).strip()
    content_en = str(payload.get("content_en") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not (title or title_en):
        raise ApiError(400, "请至少填写一个语言的标题")
    if len(title_en) > 160 or len(summary_en) > 320 or len(content_en.encode("utf8")) > 2 * 1024 * 1024:
        raise ApiError(400, "英文标题、摘要或正文过长")
    if any(site_builder.EN_MARKER in str(v) for v in (content_en, payload.get("content"))):
        raise ApiError(400, "正文中不能包含保留的语言分隔符")
    if len(title) > 160:
        raise ApiError(400, "标题太长", "请控制在 160 个字符以内。")

    raw_slug = str(payload.get("slug") or "").strip()
    if original_slug and not raw_slug:
        raw_slug = original_slug
    slug = site_builder.sanitize_slug(raw_slug)
    if not slug:
        slug = f"post-{parse_iso_date(payload.get('date')).isoformat()}"

    content = str(payload.get("content") or "").replace("\r\n", "\n").replace("\r", "\n")
    if len(content.encode("utf-8")) > 2 * 1024 * 1024:
        raise ApiError(413, "文章正文过大", "单篇正文请控制在 2MB 以内。")

    summary = re.sub(r"\s+", " ", str(payload.get("summary") or "")).strip()
    if len(summary) > 320:
        summary = summary[:320]

    cover = str(payload.get("cover") or "").strip()
    if len(cover) > 500:
        raise ApiError(400, "封面路径过长")

    # 栏目写作字段：数据截止日、所属系列与顺序、来源清单。
    as_of = site_builder.normalize_as_of(payload.get("as_of"))
    series = re.sub(r"\s+", " ", str(payload.get("series") or "")).strip()[:80]
    series_order = site_builder.parse_series_order(payload.get("series_order"))
    sources = normalize_sources(payload.get("sources"))
    topics = site_builder.parse_topics(payload.get("topics"))
    revision_lines = normalize_revisions(payload.get("revisions"))
    album_meta = media_meta.parse_album_meta(payload.get("album_meta"))
    music_meta = media_meta.parse_music_meta(payload.get("music_meta"))

    return {
        "title": title,
        "title_en": title_en,
        "summary_en": summary_en,
        "content_en": content_en,
        "slug": slug,
        "date": parse_iso_date(payload.get("date")).isoformat(),
        "section": normalize_section(payload.get("section")),
        "pinned": site_builder._parse_bool(payload.get("pinned"), False),
        "tags": normalize_tags(payload.get("tags")),
        "summary": summary,
        "cover": cover,
        "draft": bool(payload.get("draft")),
        "content": content.strip(),
        "as_of": as_of,
        "series": series,
        "series_order": series_order,
        "sources": sources,
        "topics": topics,
        "revisions": revision_lines,
        "album_meta": album_meta,
        "music_meta": music_meta,
    }


def normalize_sources(value: object) -> list[str]:
    """把来源清单规整为「机构 | 链接 | 截止日 | 说明」的字符串列表。"""

    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, list):
        return []
    lines: list[str] = []
    for item in value:
        if isinstance(item, dict):
            text = " | ".join(str(item.get(key) or "").strip() for key in ("org", "url", "as_of", "note"))
        else:
            text = str(item)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        if len(text) > 500:
            raise ApiError(400, "来源条目过长", "每条来源请控制在 500 个字符以内。")
        lines.append(text)
        if len(lines) >= 50:
            raise ApiError(400, "来源太多", "一篇文章最多列出 50 条来源。")
    return lines


def source_lines(post: site_builder.Post) -> list[str]:
    """把解析后的来源对象还原成可编辑的文本行。"""

    lines: list[str] = []
    for source in post.sources:
        parts = [source.get("org", ""), source.get("url", ""), source.get("as_of", ""), source.get("note", "")]
        while parts and not parts[-1]:
            parts.pop()
        lines.append(" | ".join(parts))
    return lines


def normalize_revisions(value: object) -> list[str]:
    """把修订记录规整为「日期 | 摘要 | public/private」的文本行。"""

    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, list):
        return []
    parsed = site_builder.revisions_mod.parse_revisions(value)
    return [f"{item['date']} | {item['summary']} | {'public' if item['public'] else 'private'}" for item in parsed]


def revision_lines(post: site_builder.Post) -> list[str]:
    return [f"{item['date']} | {item['summary']} | {'public' if item['public'] else 'private'}" for item in post.revisions]


def post_to_dict(post: site_builder.Post, include_content: bool = False) -> dict[str, object]:
    payload: dict[str, object] = {
        "slug": post.slug,
        "title": post.title if include_content else (post.title or post.title_en),
        "title_en": post.title_en,
        "summary_en": post.summary_en,
        "has_zh": bool(post.content),
        "has_en": bool(post.content_en),
        "date": post.date_iso,
        "section": post.section,
        "pinned": post.pinned,
        "tags": post.tags,
        "summary": post.raw_summary if include_content else post.summary,
        "cover": post.cover,
        "draft": post.draft,
        "word_count": post.word_count,
        "reading_minutes": post.reading_minutes,
        "filename": post.source.name,
        "as_of": post.as_of,
        "series": post.series,
        "series_order": post.series_order,
        "sources": source_lines(post),
        "topics": list(post.topics),
        "revisions": revision_lines(post),
        "album_meta": dict(post.album_meta),
        "music_meta": dict(post.music_meta),
    }
    try:
        payload["updated_at"] = datetime.fromtimestamp(
            post.source.stat().st_mtime
        ).astimezone().isoformat(timespec="seconds")
    except OSError:
        payload["updated_at"] = now_iso()
    if include_content:
        payload["content"] = post.content
        payload["content_en"] = post.content_en
    payload["version"] = management.digest(post.source)
    return payload


def find_post(slug: str) -> tuple[Path, site_builder.Post] | None:
    clean = unquote(slug).strip()
    if not clean or "/" in clean or "\\" in clean:
        return None
    if not POSTS_DIR.exists():
        return None
    for path in sorted(POSTS_DIR.glob("*.md")):
        try:
            post = site_builder.read_post(path)
        except site_builder.BuildError:
            continue
        if post.slug == clean:
            return path, post
    return None


def collect_posts() -> tuple[list[site_builder.Post], int]:
    posts, draft_count = site_builder.load_posts(include_drafts=True)
    return posts, draft_count


def slug_exists(slug: str, exclude: Path | None = None) -> bool:
    for path in sorted(POSTS_DIR.glob("*.md")):
        if exclude and path.resolve() == exclude.resolve():
            continue
        try:
            if site_builder.read_post(path).slug == slug:
                return True
        except site_builder.BuildError:
            continue
    return False


def target_path(published: str, slug: str) -> Path:
    return POSTS_DIR / f"{published}-{slug}.md"


def serialize_post(payload: dict[str, object]) -> str:
    tags = [str(tag) for tag in payload["tags"]]
    lines = [
        "---",
        f"title: {json.dumps(str(payload['title']), ensure_ascii=False)}",
        f"title_en: {json.dumps(payload['title_en'], ensure_ascii=False)}",
        f"summary_en: {json.dumps(payload['summary_en'], ensure_ascii=False)}",
        f"date: {payload['date']}",
        f"section: {payload['section'] or 'none'}",
        f"pinned: {'true' if payload['pinned'] else 'false'}",
        f"tags: [{', '.join(json.dumps(tag, ensure_ascii=False) for tag in tags)}]",
        f"summary: {json.dumps(str(payload['summary']), ensure_ascii=False)}",
        f"cover: {json.dumps(str(payload['cover']), ensure_ascii=False)}",
        f"draft: {'true' if payload['draft'] else 'false'}",
        "---",
        "",
        str(payload["content"]).rstrip(),
        "",
    ]
    # 栏目字段只在有值时写入，旧文章重新保存不会多出空行。
    extra: list[str] = []
    if payload.get("as_of"):
        extra.append(f"as_of: {payload['as_of']}")
    if payload.get("series"):
        extra.append(f"series: {json.dumps(str(payload['series']), ensure_ascii=False)}")
    if payload.get("series_order"):
        extra.append(f"series_order: {int(payload['series_order'])}")
    if payload.get("sources"):
        extra.append("sources:")
        extra.extend(f"  - {json.dumps(str(line), ensure_ascii=False)}" for line in payload["sources"])
    if payload.get("topics"):
        extra.append("topics: [" + ", ".join(json.dumps(str(t), ensure_ascii=False) for t in payload["topics"]) + "]")
    if payload.get("revisions"):
        extra.append("revisions:")
        extra.extend(f"  - {json.dumps(str(line), ensure_ascii=False)}" for line in payload["revisions"])
    if payload.get("album_meta"):
        extra.append("album:")
        extra.extend(f"  - {json.dumps(line, ensure_ascii=False)}" for line in media_meta.album_front_matter(payload["album_meta"]))
    if payload.get("music_meta"):
        extra.append("music:")
        extra.extend(f"  - {json.dumps(line, ensure_ascii=False)}" for line in media_meta.music_front_matter(payload["music_meta"]))
    if extra:
        lines[1:1] = extra
    if payload["content_en"]:
        lines.extend([site_builder.EN_MARKER, "", str(payload["content_en"]), ""])
    return "\n".join(lines)


def write_post_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary.write_text(content, encoding="utf-8", newline="\n")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def create_post(payload: dict[str, object]) -> dict[str, object]:
    data = normalize_payload(payload)
    slug = str(data["slug"])
    if slug_exists(slug):
        raise ApiError(409, "Slug 已被使用", f"「{slug}」已经对应另一篇文章，请换一个。")
    path = target_path(str(data["date"]), slug)
    if path.exists():
        raise ApiError(409, "文件名冲突", f"{path.name} 已存在。")
    with MUTATION_LOCK:
        if slug_exists(slug):
            raise ApiError(409, "Slug 已被使用", f"「{slug}」已经对应另一篇文章，请换一个。")
        if path.exists():
            raise ApiError(409, "文件名冲突", f"{path.name} 已存在。")
        write_post_file(path, serialize_post(data))
    post = site_builder.read_post(path)
    return post_to_dict(post, include_content=True)


def update_post(original_slug: str, payload: dict[str, object]) -> dict[str, object]:
    found = find_post(original_slug)
    if not found:
        raise ApiError(404, "找不到这篇文章")
    old_path, original = found
    payload.setdefault("section", original.section)
    payload.setdefault("pinned", original.pinned)
    for field in ("title_en", "summary_en", "content_en"):
        payload.setdefault(field, getattr(original, field))
    payload.setdefault("as_of", original.as_of)
    payload.setdefault("series", original.series)
    payload.setdefault("series_order", original.series_order)
    payload.setdefault("sources", source_lines(original))
    payload.setdefault("topics", list(original.topics))
    payload.setdefault("revisions", revision_lines(original))
    payload.setdefault("album_meta", dict(original.album_meta))
    payload.setdefault("music_meta", dict(original.music_meta))
    data = normalize_payload(payload, original_slug=original_slug)
    new_path = target_path(str(data["date"]), str(data["slug"]))

    with MUTATION_LOCK:
        if payload.get("version") and payload["version"] != hashlib.sha256(old_path.read_bytes()).hexdigest():
            raise ApiError(409, "磁盘上的文章已变化，请保留编辑内容并重新核对。")
        if slug_exists(str(data["slug"]), exclude=old_path):
            raise ApiError(409, "Slug 已被使用", f"「{data['slug']}」已经对应另一篇文章。")
        if new_path.resolve() != old_path.resolve() and new_path.exists():
            raise ApiError(409, "文件名冲突", f"{new_path.name} 已存在。")
        content = serialize_post(data)
        if old_path.read_text("utf8") != content:
            desk.backup(post_to_dict(original, True))
        write_post_file(new_path, content)
        if new_path.resolve() != old_path.resolve():
            old_path.unlink(missing_ok=True)

    post = site_builder.read_post(new_path)
    return post_to_dict(post, include_content=True)


def save_upload(payload: dict[str, object]) -> dict[str, str]:
    raw_name = str(payload.get("filename") or "image")
    encoded = str(payload.get("data") or "")
    if not encoded:
        raise ApiError(400, "图片内容为空")
    if "," in encoded and encoded.lstrip().startswith("data:"):
        encoded = encoded.split(",", 1)[1]
    try:
        binary = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ApiError(400, "图片数据不是有效的 Base64") from exc
    if len(binary) > MAX_IMAGE_BYTES:
        raise ApiError(413, "图片太大", "单张图片请控制在 8MB 以内。")

    signature = binary[:16]
    if signature.startswith(b"\x89PNG\r\n\x1a\n"):
        extension = ".png"
    elif signature.startswith(b"\xff\xd8\xff"):
        extension = ".jpg"
    elif signature.startswith((b"GIF87a", b"GIF89a")):
        extension = ".gif"
    elif signature.startswith(b"RIFF") and binary[8:12] == b"WEBP":
        extension = ".webp"
    else:
        raise ApiError(
            415,
            "不支持的图片格式",
            "请上传 PNG、JPEG、GIF 或 WebP。出于安全考虑，不接受 SVG。",
        )

    # The original filename is only used to make the generated name readable;
    # it is never trusted as a filesystem path.
    readable = site_builder.sanitize_slug(Path(raw_name).stem)[:40] or "image"
    filename = (
        f"upload-{datetime.now().strftime('%Y%m%d-%H%M%S')}-"
        f"{secrets.token_hex(3)}-{readable}{extension}"
    )
    target_dir = STATIC_DIR / "images"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / filename
    with MUTATION_LOCK:
        target.write_bytes(binary)
        optimized=workbench.optimize_ex(BASE_DIR,target)
    return {
        "variants":optimized["variants"],
        "compressed":optimized["compressed"],
        "path": f"images/{filename}",
        "url": f"/static/images/{filename}",
        "filename": filename,
    }


# ---------------------------------------------------------------------------
# Local comment mock — the same JSON contract as functions/api/comments.js.
# Comments are stored in .studio-comments.json and never deployed.
# ---------------------------------------------------------------------------


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _local_comment_store() -> dict[str, object]:
    if not LOCAL_COMMENTS_FILE.exists():
        return {"next_id": 1, "comments": []}
    try:
        data = json.loads(LOCAL_COMMENTS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ApiError(
            500,
            "本地评论文件无法读取",
            f"{LOCAL_COMMENTS_FILE.name} 可能损坏；如有需要可备份后删除它。",
        ) from exc
    if not isinstance(data, dict) or not isinstance(data.get("comments"), list):
        raise ApiError(500, "本地评论文件格式不正确")
    if not isinstance(data.get("next_id"), int):
        data["next_id"] = 1
    return data


def _write_local_comment_store(data: dict[str, object]) -> None:
    LOCAL_COMMENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = LOCAL_COMMENTS_FILE.with_suffix(".json.tmp")
    try:
        temporary.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        os.replace(temporary, LOCAL_COMMENTS_FILE)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def _comment_public(comment: dict[str, object]) -> dict[str, object]:
    return {
        "id": comment.get("id"),
        "slug": comment.get("slug"),
        "author": comment.get("author"),
        "content": comment.get("content"),
        "created_at": comment.get("created_at"),
    }


def _validate_comment_payload(payload: dict[str, object]) -> dict[str, str]:
    raw_slug = str(payload.get("slug") or "").strip().lower()
    slug = site_builder.sanitize_slug(raw_slug)
    if not slug or slug != raw_slug or len(slug) > 160:
        raise ApiError(400, "文章 slug 无效")

    author = re.sub(
        r"[\u0000-\u001f\u007f]", " ", str(payload.get("author") or "")
    )
    author = re.sub(r"\s+", " ", author).strip()
    if not author:
        raise ApiError(400, "请填写你的名字")
    if len(author) > 40:
        raise ApiError(400, "名字太长", "请控制在 40 个字符以内。")

    content = str(payload.get("content") or "").replace("\r\n", "\n").replace("\r", "\n")
    content = re.sub(
        r"[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]", "", content
    ).strip()
    if not content:
        raise ApiError(400, "留言内容不能为空")
    if len(content) > 2000:
        raise ApiError(400, "留言太长", "请控制在 2000 个字符以内。")

    return {"slug": slug, "author": author, "content": content}


def list_local_comments(slug: str) -> dict[str, object]:
    clean = site_builder.sanitize_slug(slug)
    if not clean:
        raise ApiError(400, "缺少或无效的文章 slug")
    with COMMENTS_LOCK:
        data = _local_comment_store()
    comments = [
        comment
        for comment in data["comments"]
        if isinstance(comment, dict) and comment.get("slug") == clean
    ]
    comments.sort(key=lambda item: str(item.get("created_at") or ""))
    return {
        "comments": [_comment_public(comment) for comment in comments],
        "count": len(comments),
        "mode": "local",
    }


def create_local_comment(payload: dict[str, object], client_ip: str) -> dict[str, object]:
    clean = _validate_comment_payload(payload)
    now = datetime.now(timezone.utc)
    created_at = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    fingerprint = _sha256_hex(f"local-studio:{client_ip}")
    threshold = (
        (now - timedelta(minutes=1))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
    delete_token = secrets.token_urlsafe(32)

    with COMMENTS_LOCK:
        store = _local_comment_store()
        recent = [
            comment
            for comment in store["comments"]
            if isinstance(comment, dict)
            and comment.get("ip_hash") == fingerprint
            and str(comment.get("created_at") or "") >= threshold
        ]
        if len(recent) >= 5:
            raise ApiError(429, "留言太频繁了", "请稍等一分钟再试。")

        used_ids = {
            comment.get("id")
            for comment in store["comments"]
            if isinstance(comment, dict)
        }
        next_id = int(store.get("next_id") or 1)
        while next_id in used_ids:
            next_id += 1

        comment = {
            "id": next_id,
            "slug": clean["slug"],
            "author": clean["author"],
            "content": clean["content"],
            "created_at": created_at,
            "delete_token_hash": _sha256_hex(delete_token),
            "ip_hash": fingerprint,
        }
        store["comments"].append(comment)
        store["next_id"] = next_id + 1
        _write_local_comment_store(store)

    return {
        "ok": True,
        "comment": _comment_public(comment),
        "deleteToken": delete_token,
        "mode": "local",
    }


def delete_local_comment(comment_id: int, token: str) -> dict[str, object]:
    if comment_id <= 0 or not token:
        raise ApiError(403, "缺少删除凭证")
    token_hash = _sha256_hex(token)
    with COMMENTS_LOCK:
        store = _local_comment_store()
        target = None
        for comment in store["comments"]:
            if isinstance(comment, dict) and comment.get("id") == comment_id:
                target = comment
                break
        if not target:
            raise ApiError(404, "这条留言不存在或已被删除")
        if not hmac.compare_digest(
            token_hash, str(target.get("delete_token_hash") or "")
        ):
            raise ApiError(403, "删除凭证不正确")
        store["comments"].remove(target)
        _write_local_comment_store(store)
    return {"ok": True, "deleted": comment_id, "mode": "local"}


class StudioHandler(BaseHTTPRequestHandler):
    server_version = "LocalStudio/1.0"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------
    # Low-level responses
    # ------------------------------------------------------------------

    def _host_is_allowed(self) -> bool:
        host_header = self.headers.get("Host", "")
        try:
            hostname = urlsplit("//" + host_header).hostname
        except ValueError:
            return False
        return hostname in ALLOWED_HOSTS

    def _common_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    def _json(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._common_headers()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _error(self, status: int, message: str, detail: str | None = None) -> None:
        payload: dict[str, object] = {"error": message}
        if detail:
            payload["detail"] = detail
        self._json(status, payload)

    def _serve_file(self, path: Path, base: Path) -> None:
        try:
            resolved = path.resolve()
            resolved.relative_to(base.resolve())
        except (OSError, ValueError):
            self._error(404, "文件不存在")
            return
        if not resolved.is_file():
            self._error(404, "文件不存在")
            return

        content_type = MIME_OVERRIDES.get(
            resolved.suffix.lower(),
            mimetypes.guess_type(resolved.name)[0] or "application/octet-stream",
        )
        try:
            data = resolved.read_bytes()
        except OSError as exc:
            self._error(500, "无法读取文件", str(exc))
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if base == DIST_DIR and path.suffix == ".html":
            boot = site_builder.THEME_BOOT.removeprefix("<script>").removesuffix("</script>")
            sha = base64.b64encode(hashlib.sha256(boot.encode()).digest()).decode()
            self.send_header("Content-Security-Policy", f"script-src 'self' 'sha256-{sha}'; object-src 'none'; base-uri 'self'")
        self.send_header("Cache-Control", "no-store")
        self._common_headers()
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _serve_preview(self, path: Path, *, content_type: str | None = None, headers: dict[str, str] | None = None) -> None:
        """Serve a private preview file with byte-range support and no-store headers."""
        try:
            resolved = path.resolve()
        except OSError:
            self._error(404, "文件不存在")
            return
        if not resolved.is_file() or resolved.is_symlink():
            self._error(404, "文件不存在")
            return
        mime = content_type or MIME_OVERRIDES.get(
            resolved.suffix.lower(),
            mimetypes.guess_type(resolved.name)[0] or "application/octet-stream",
        )
        try:
            size = resolved.stat().st_size
            start, end = 0, max(0, size - 1)
            status = 200
            range_header = self.headers.get("Range", "")
            if range_header.startswith("bytes=") and size > 0:
                spec = range_header[len("bytes="):].split(",", 1)[0].strip()
                if spec:
                    left, _, right = spec.partition("-")
                    try:
                        if left:
                            start = max(0, int(left))
                            end = min(size - 1, int(right)) if right else size - 1
                        elif right:
                            start = max(0, size - int(right))
                            end = size - 1
                    except ValueError:
                        start, end = 0, size - 1
                    if start > end or start >= size:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    status = 206
        except OSError:
            self._error(404, "文件不存在")
            return
        length = end - start + 1 if size else 0
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self._common_headers()
        self.end_headers()
        if self.command == "HEAD" or not length:
            return
        try:
            with open(resolved, "rb") as handle:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(256 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_json(self, required: bool = True, max_bytes: int | None = None) -> dict[str, object]:
        content_type = self.headers.get("Content-Type", "")
        if required and "application/json" not in content_type.lower():
            raise ApiError(415, "请求格式错误", "请使用 application/json。")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            if required:
                raise ApiError(411, "缺少 Content-Length")
            return {}
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ApiError(400, "Content-Length 不正确") from exc
        if length < 0:
            raise ApiError(400, "Content-Length 不正确")
        limit = MAX_JSON_BYTES if max_bytes is None else max_bytes
        if length > limit:
            raise ApiError(413, "请求内容过大", f"JSON 请求最大 {limit // (1024 * 1024)}MB。")
        if length == 0:
            if required:
                raise ApiError(400, "请求内容为空")
            return {}
        body = self.rfile.read(length)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "JSON 解析失败", "请检查请求内容。") from exc
        if not isinstance(payload, dict):
            raise ApiError(400, "JSON 顶层必须是对象")
        return payload

    # ------------------------------------------------------------------
    # GET
    # ------------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        if not self._host_is_allowed():
            self._error(421, "Host 不被允许")
            return
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)

        try:
            if path.startswith("/api/"):
                self._handle_api_get(path)
                return
            self._handle_static_get(path)
        except ApiError as exc:
            self._error(exc.status, exc.message, exc.detail)
        except site_builder.BuildError as exc:
            self._error(500, "构建层解析失败", str(exc))
        except Exception as exc:  # pragma: no cover - defensive local server
            traceback.print_exc()
            self._error(500, "服务器内部错误", str(exc))

    def _handle_api_get(self, path: str) -> None:
        if path == "/api/instance":
            self._json(200, dict(identity=launcher.IDENTITY,version=launcher.VERSION,
                scheduled=sum(t["status"]=="等待发布" for t in management.read(desk.QUEUE).values()),
                pending=management.PENDING.exists()))
            return
        if path == "/api/publish":
            self._json(200, publisher.settings())
            return
        if path.startswith("/api/manage/platform/backup/"):
            backup_id = path[len("/api/manage/platform/backup/"):]
            try:
                target, filename = platform_api.backup_download(BASE_DIR, backup_id)
            except platform_api.PlatformApiError as exc:
                raise ApiError(exc.status, exc.message, exc.detail) from exc
            self._serve_preview(
                target,
                content_type="application/zip",
                headers={
                    "Content-Disposition": f'attachment; filename="{filename}"',
                    "X-Content-Type-Options": "nosniff",
                },
            )
            return
        if path == "/api/comments":
            query = parse_qs(urlsplit(self.path).query)
            slug = (query.get("slug") or [""])[0]
            self._json(200, list_local_comments(slug))
            return

        if path == "/api/posts":
            posts, draft_count = collect_posts()
            payloads = [post_to_dict(post) for post in posts]
            published_count = sum(1 for post in posts if not post.draft)
            self._json(
                200,
                {
                    "sections": {k: v[0] for k, v in site_builder.SECTIONS.items()},
                    "posts": payloads,
                    "stats": {
                        "total": len(posts),
                        "published": published_count,
                        "drafts": draft_count,
                        "words": sum(post.word_count for post in posts),
                    },
                    "site": {
                        "name": site_builder.SITE_NAME,
                        "author": site_builder.AUTHOR,
                        "description": site_builder.SITE_DESCRIPTION,
                    },
                },
            )
            return

        match = re.fullmatch(r"/api/posts/([^/]+)", path)
        if match:
            found = find_post(match.group(1))
            if not found:
                raise ApiError(404, "找不到这篇文章")
            _, post = found
            self._json(200, {"post": post_to_dict(post, include_content=True)})
            return

        if path == "/api/health":
            self._json(200, {"ok": True, "service": "local-studio", "time": now_iso()})
            return

        raise ApiError(404, "接口不存在")

    def _handle_static_get(self, path: str) -> None:
        if path.startswith("/interactive-preview/"):
            import interactive

            rest = path[len("/interactive-preview/"):]
            work_id, _, rel = rest.partition("/")
            if not work_id or not rel:
                self._error(404, "文件不存在")
                return
            try:
                target = interactive.preview_file(BASE_DIR, work_id, rel)
            except Exception as exc:
                self._error(404, "文件不存在", str(exc))
                return
            csp = (
                "sandbox allow-scripts; default-src 'none'; "
                "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:; "
                "style-src 'self' 'unsafe-inline' blob: data:; "
                "img-src 'self' data: blob:; media-src 'self' data: blob:; "
                "font-src 'self' data: blob:; connect-src 'none'; frame-src 'none'; "
                "object-src 'none'; base-uri 'none'; form-action 'none'; "
                "worker-src 'self' blob:; child-src 'none'"
            )
            self._serve_preview(
                target,
                headers={
                    "Content-Security-Policy": csp,
                    "Referrer-Policy": "no-referrer",
                    "X-Content-Type-Options": "nosniff",
                },
            )
            return
        if path.startswith("/media-preview/"):
            import media_library

            asset_id = path[len("/media-preview/"):].strip("/")
            query = parse_qs(urlsplit(self.path).query)
            variant = (query.get("variant") or ["original"])[0]
            if variant not in {"original", "derivative"}:
                variant = "original"
            try:
                target = media_library.preview_path(BASE_DIR, asset_id, variant)
            except Exception as exc:
                self._error(404, "文件不存在", str(exc))
                return
            self._serve_preview(target, headers={"Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"})
            return
        if path in {"/", "/studio", "/studio/"}:
            self._serve_file(STUDIO_DIR / "studio.html", STUDIO_DIR)
            return
        if path.startswith("/studio/"):
            self._serve_file(STUDIO_DIR / path[len("/studio/") :], STUDIO_DIR)
            return
        if path.startswith("/static/"):
            self._serve_file(STATIC_DIR / path[len("/static/") :], STATIC_DIR)
            return
        if path in {"/site", "/site/"}:
            self._serve_file(DIST_DIR / "index.html", DIST_DIR)
            return
        if path in {"/site/en", "/site/en/"}:
            self._serve_file(DIST_DIR / "en/index.html", DIST_DIR)
            return
        if path.startswith("/site/"):
            self._serve_file(DIST_DIR / path[len("/site/") :], DIST_DIR)
            return
        if path == "/favicon.ico":
            self._serve_file(STATIC_DIR / "images" / "favicon.svg", STATIC_DIR)
            return
        self._error(404, "页面不存在")

    # ------------------------------------------------------------------
    # POST / PUT / DELETE
    # ------------------------------------------------------------------

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        if not self._host_is_allowed():
            self._error(421, "Host 不被允许")
            return
        path = unquote(urlsplit(self.path).path)
        try:
            if path.startswith("/api/manage/"):
                if self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
                    raise ApiError(403, "只能从本机 Studio 操作。")
                data = self._read_json(
                    max_bytes=MAX_PLATFORM_JSON_BYTES if path == "/api/manage/platform" else None
                )
                if path == "/api/manage/platform":
                    if not publisher.LOCK.acquire(False):
                        raise ApiError(409, "正在同步，请稍后再试创作平台操作。")
                    try:
                        with MUTATION_LOCK:
                            try:
                                if data.get("action") in ("release.plan", "release.send", "release.status", "release.queue", "release.article"):
                                    import work_release
                                    result = {"ok": True, **work_release.handle(data)}
                                else:
                                    result = platform_api.handle(BASE_DIR, data)
                            except platform_api.PlatformApiError as exc:
                                raise ApiError(exc.status, exc.message, exc.detail) from exc
                    finally:
                        publisher.LOCK.release()
                    self._json(200, result)
                    return
                if path == "/api/manage/online":
                    self._json(200, management.online())
                    return
                if path == "/api/manage/verify":
                    self._json(200, {"verified": management.verify_pages(data)})
                    return
                # 以下三个接口只读：不写文件、不提交、不推送，因此不占用发布锁。
                if path == "/api/manage/exam":
                    try:
                        with site_builder.language(data.get("language")=="en"):
                            body,count=site_builder.exam_body(data.get("text"),data.get("solutions") is True)
                    except site_builder.BuildError as exc:
                        raise ApiError(400,str(exc)) from exc
                    self._json(200,dict(html=body,count=count))
                    return
                if path == "/api/manage/compare":
                    self._json(200,workbench.compare(data))
                    return
                if path == "/api/manage/impact":
                    self._json(200, publisher.impact(str(data.get("slug") or "")))
                    return
                if path == "/api/manage/deploy":
                    self._json(200, publisher.deploy_status(str(data.get("revision") or "")))
                    return
                if path == "/api/manage/publish-log":
                    self._json(200, {"entries": management.publish_log()})
                    return
                if path == "/api/manage/preflight":
                    posts, _ = collect_posts()
                    issues = preflight.run(data, posts=posts, base=BASE_DIR)
                    self._json(200, {"ok": True, "issues": issues, "summary": preflight.summarize(issues)})
                    return
                if path == "/api/manage/export":
                    op = str(data.get("op") or "")
                    found = find_post(str(data.get("slug") or ""))
                    if not found:
                        raise ApiError(404, "找不到这篇文章")
                    _, post = found
                    try:
                        if op == "markdown":
                            self._json(200, {"ok": True, "filename": f"{post.slug}.md", "content": export_tools.markdown_export(post)})
                        elif op == "print":
                            self._json(200, {"ok": True, "filename": f"{post.slug}.html", "content": export_tools.print_html(post, root="")})
                        elif op == "epub":
                            raw = export_tools.article_epub(post, base=BASE_DIR)
                            self._json(200, {"ok": True, "filename": f"{post.slug}.epub", "base64": base64.b64encode(raw).decode("ascii")})
                        else:
                            raise ApiError(400, "不支持的导出类型")
                    except (ValueError, OSError) as exc:
                        raise ApiError(400, str(exc)) from exc
                    return
                # 研究快照：list/get/compare/export 只读，不占用发布锁；save 在下方写入锁内。
                if path == "/api/manage/research" and data.get("op") != "save":
                    try:
                        result = research_store.handle(BASE_DIR, data)
                    except research_store.StoreError as exc:
                        raise ApiError(400, str(exc)) from exc
                    self._json(200, result)
                    return
                if path == "/api/manage/chart-preview":
                    spec = str(data.get("spec") or "")
                    lang = "en" if str(data.get("lang") or "").startswith("en") else "zh"
                    try:
                        markup = charts.render(spec, lang=lang)
                    except charts.ChartError as exc:
                        raise ApiError(400, str(exc)) from exc
                    self._json(200, {"ok": True, "html": markup})
                    return
                if not publisher.LOCK.acquire(False):
                    raise ApiError(409, "正在同步，请等待本次操作完成。")
                try:
                    with MUTATION_LOCK:
                        if path == "/api/manage/research":
                            try:
                                result = research_store.handle(BASE_DIR, data)
                            except research_store.StoreError as exc:
                                raise ApiError(400, str(exc)) from exc
                        elif path == "/api/manage/books":
                            result = books.handle(data,sys.modules[__name__])
                        elif path == "/api/manage/stop":
                            if data.get("identity")!=launcher.IDENTITY or management.PENDING.exists() or any(
                                    t["status"]=="等待发布" for t in management.read(desk.QUEUE).values()):
                                raise ApiError(409,"请核对服务、排期或待推送任务。")
                            self._json(200,{"ok":True})
                            self.server.shutdown()
                            return
                        elif path == "/api/manage/console":
                            result = console_tools.handle(data)
                        elif path == "/api/manage/desk":
                            result = desk.handle(data)
                        elif path == "/api/manage/list":
                            posts, _ = collect_posts()
                            result = management.snapshot(posts)
                            result["posts"] = [post_to_dict(post) for post in posts]
                        elif path == "/api/manage/apply":
                            result = management.operate(data)
                        elif path == "/api/manage/revert":
                            result = management.revert_last(data)
                        else:
                            raise ApiError(404, "管理接口不存在")
                finally:
                    publisher.LOCK.release()
                self._json(200, result)
                return
            if path == "/api/comments":
                payload = self._read_json()
                if payload.get("website"):
                    # Honeypot: pretend success for simple bots.
                    self._json(202, {"ok": True, "accepted": True})
                    return
                result = create_local_comment(payload, self.client_address[0])
                self._json(201, result)
                return
            if path in {"/api/publish", "/api/publish/check"}:
                if self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
                    raise ApiError(403, "请从本机写作后台发布")
                payload = self._read_json()
                if path.endswith("/check"):
                    cfg = publisher.settings()
                    if cfg != payload.get("target"):
                        raise ApiError(409, "发布目标已变更")
                    live = publisher.live(str(payload.get("revision", "")), str(payload.get("slug", "")))
                    self._json(200, {"live": live})
                    return
                if not publisher.LOCK.acquire(False):
                    raise ApiError(409, "已有发布任务正在进行")
                try:
                    cfg = publisher.settings()
                    if cfg != payload.get("target"):
                        raise ApiError(409, "发布目标已更改，请刷新后台后重试。")
                    slug = str(payload.get("slug") or "")
                    with MUTATION_LOCK:
                        if not slug:
                            raise ApiError(400, "请指定当前文章。")
                        found = find_post(slug)
                        if not found or found[1].draft or not (found[1].content.strip() or found[1].content_en.strip()):
                            raise ApiError(400, "请选择一篇有正文且已保存为非草稿的文章。")
                        if payload.get("version") != hashlib.sha256(found[0].read_bytes()).hexdigest():
                            raise ApiError(409, "文章已被修改，请刷新后确认最新内容。")
                        result = site_builder.build_site(include_drafts=False)
                        if management.read(management.PENDING):
                            raise ApiError(409, "请在文章管理中先处理待推送任务。")
                        management.validate_paths()
                        def remember(head, rev):
                            management.store(management.PENDING, dict(
                                parent=head, revision=rev, slugs=[slug], removed=False,
                                title=found[1].title or found[1].title_en, files=0))
                        publisher.audit_build(result.output)
                        if payload.get("manifest") != publisher.article_manifest(found[1]):
                            raise ApiError(409, "发布文件已变化，请重新核对清单。")
                        revision = publisher.push(found[1], on_commit=remember)
                        management.PENDING.unlink(missing_ok=True)
                        management.mark_published(slug)
                    self._json(200, {"posts": result.posts, "revision": revision})
                finally:
                    publisher.LOCK.release()
                return
            if path == "/api/import":
                payload = self._read_json()
                meta, body = site_builder.parse_front_matter(str(payload.get("text", "")))
                body, content_en = site_builder.split_translation(body)
                heading = re.match(r"^# +([^\n]+)\n?", body)
                if heading and not meta.get("title"):
                    meta["title"] = heading.group(1)
                    body = body[heading.end():].lstrip("\n")
                meta["section"] = normalize_section(meta.get("section"))
                post = site_builder.post_from_payload({
                    **meta, "content": body, "draft": True,
                    "title": meta.get("title") or payload.get("name"),
                })
                self._json(200, {"title": post.title, "content": body, "pinned": post.pinned,
                                 "title_en": post.title_en, "summary_en": post.summary_en, "content_en": content_en, "tags": post.tags, "section": post.section,
                                 "date": post.date_iso, "summary": meta.get("summary") or "",
                                 "cover": post.cover})
                return
            if path == "/api/posts":
                payload = self._read_json()
                post = create_post(payload)
                self._json(201, {"ok": True, "post": post})
                return
            if path == "/api/preview":
                payload = self._read_json()
                theme = str(payload.get("theme") or "light")
                preview_post = site_builder.post_from_payload(payload)
                with site_builder.language(payload.get("language") == "en"):
                    preview_post = site_builder.localized(preview_post)
                    html_page = site_builder.render_post_page(
                        preview_post, preview=True, root="/", theme=theme
                    )
                self._json(
                    200,
                    {
                        "html": html_page,
                        "word_count": preview_post.word_count,
                        "reading_minutes": preview_post.reading_minutes,
                    },
                )
                return
            if path == "/api/build":
                payload = self._read_json(required=False)
                include_drafts = bool(payload.get("include_drafts"))
                acquired = MUTATION_LOCK.acquire(blocking=False)
                if not acquired:
                    raise ApiError(409, "正在保存或构建", "请稍后再试。")
                try:
                    result = site_builder.build_site(include_drafts=include_drafts)
                finally:
                    MUTATION_LOCK.release()
                self._json(
                    200,
                    {
                        "ok": True,
                        "result": {
                            "posts": result.posts,
                            "drafts": result.drafts,
                            "words": result.words,
                            "files": result.files,
                            "seconds": round(result.seconds, 2),
                            "output": str(result.output),
                        },
                    },
                )
                return
            if path == "/api/upload":
                payload = self._read_json()
                self._json(201, {"ok": True, **save_upload(payload)})
                return
            raise ApiError(404, "接口不存在")
        except publisher.PublishError as exc:
            self._error(400, str(exc))
        except ApiError as exc:
            self._error(exc.status, exc.message, exc.detail)
        except site_builder.BuildError as exc:
            self._error(500, "构建失败", str(exc))
        except Exception as exc:  # pragma: no cover - defensive local server
            traceback.print_exc()
            self._error(500, "服务器内部错误", str(exc))

    def do_PUT(self) -> None:  # noqa: N802 - http.server API
        if not self._host_is_allowed():
            self._error(421, "Host 不被允许")
            return
        path = unquote(urlsplit(self.path).path)
        try:
            match = re.fullmatch(r"/api/posts/([^/]+)", path)
            if not match:
                raise ApiError(404, "接口不存在")
            payload = self._read_json()
            post = update_post(match.group(1), payload)
            self._json(200, {"ok": True, "post": post})
        except ApiError as exc:
            self._error(exc.status, exc.message, exc.detail)
        except site_builder.BuildError as exc:
            self._error(500, "保存后解析失败", str(exc))
        except Exception as exc:  # pragma: no cover - defensive local server
            traceback.print_exc()
            self._error(500, "服务器内部错误", str(exc))

    def do_DELETE(self) -> None:  # noqa: N802 - http.server API
        if not self._host_is_allowed():
            self._error(421, "Host 不被允许")
            return
        path = unquote(urlsplit(self.path).path)
        try:
            if path == "/api/comments":
                payload = self._read_json(required=False)
                query = parse_qs(urlsplit(self.path).query)
                raw_id = payload.get("id") or (query.get("id") or [""])[0]
                try:
                    comment_id = int(str(raw_id))
                except (TypeError, ValueError) as exc:
                    raise ApiError(400, "留言编号无效") from exc
                token = str(
                    payload.get("token")
                    or self.headers.get("X-Delete-Token")
                    or (query.get("token") or [""])[0]
                    or ""
                )
                self._json(200, delete_local_comment(comment_id, token))
                return

            match = re.fullmatch(r"/api/posts/([^/]+)", path)
            if not match:
                raise ApiError(404, "接口不存在")
            raise ApiError(409, "直接删除已停用，请刷新 Studio 后使用文章管理和回收站。")
        except ApiError as exc:
            self._error(exc.status, exc.message, exc.detail)
        except Exception as exc:  # pragma: no cover - defensive local server
            traceback.print_exc()
            self._error(500, "服务器内部错误", str(exc))

    def do_HEAD(self) -> None:  # noqa: N802 - http.server API
        if not self._host_is_allowed():
            self._error(421, "Host 不被允许")
            return
        path = unquote(urlsplit(self.path).path)
        if path.startswith("/api/"):
            self._json(405, {"error": "API 不支持 HEAD"})
            return
        self._handle_static_get(path)

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        timestamp = datetime.now().strftime("%H:%M:%S")
        print(f"  {timestamp}  {format % args}", flush=True)


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def print_banner(port: int) -> None:
    print()
    print("  ┌──────────────────────────────────────────────┐")
    print("  │  EDWARD'S NOTES  ·  LOCAL STUDIO            │")
    print("  └──────────────────────────────────────────────┘")
    print(f"  写作后台   http://127.0.0.1:{port}")
    print(f"  站点预览   http://127.0.0.1:{port}/site/")
    print("  仅本机可访问 · Ctrl+C 停止")
    print()


def platform_schedule_loop() -> None:
    """Run local-only scheduled publishes while Studio is open (never pushes/deploys)."""
    while True:
        time.sleep(15)
        try:
            with publisher.LOCK, MUTATION_LOCK:
                platform_schedule.tick(BASE_DIR)
        except Exception as exc:  # pragma: no cover - background safety
            print("创作平台本地排期读取失败", type(exc).__name__)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    parser = argparse.ArgumentParser(description="Edward's Notes 本地写作后台")
    parser.add_argument("--port", type=int, default=8000, help="监听端口（默认 8000）")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    args = parser.parse_args(argv)

    if not 1 <= args.port <= 65535:
        print("端口必须在 1 到 65535 之间。", file=sys.stderr)
        return 1
    if not (STUDIO_DIR / "studio.html").exists():
        print(f"找不到写作后台页面：{STUDIO_DIR / 'studio.html'}", file=sys.stderr)
        return 1
    if not POSTS_DIR.exists():
        POSTS_DIR.mkdir(parents=True)

    try:
        server = StudioServer(("127.0.0.1", args.port), StudioHandler)
    except OSError as exc:
        print(f"无法启动服务：{exc}", file=sys.stderr)
        print(f"端口 {args.port} 可能已被占用，可以试试 --port {args.port + 1}。", file=sys.stderr)
        return 1

    threading.Thread(target=console_tools.daily, args=(MUTATION_LOCK,), daemon=True).start()
    threading.Thread(target=desk.run, args=(MUTATION_LOCK,), daemon=True).start()
    threading.Thread(target=platform_schedule_loop, daemon=True).start()
    print_banner(args.port)
    if not args.no_browser:
        threading.Timer(
            0.65,
            lambda: webbrowser.open(f"http://127.0.0.1:{args.port}/"),
        ).start()

    try:
        server.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        print("\n  已停止 Local Studio。\n")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
