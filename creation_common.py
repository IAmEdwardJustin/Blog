"""Shared local-first helpers for the V4.3 creation platform.

Only the Python standard library is used.  All private working data lives below
``<repo>/.studio-state/creation/`` (git-ignored); public deliverables are copied
to explicit locations under ``static/`` only by an explicit publish/select step.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

BASE = Path(__file__).resolve().parent
STATE_REL = Path(".studio-state") / "creation"
BEIJING = timezone(timedelta(hours=8))

#: Cloudflare Pages hard limit for one static file (25 MiB).
MAX_PUBLIC_FILE_BYTES = 25 * 1024 * 1024
#: Local import caps.  These are deliberately generous but bounded.
MAX_IMPORT_BYTES = 160 * 1024 * 1024
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_ARCHIVE_UNCOMPRESSED = 400 * 1024 * 1024
MAX_ARCHIVE_FILES = 4000
MAX_ARCHIVE_RATIO = 120.0
#: Base64 payloads at or above this size are split out of interactive HTML.
BASE64_SPLIT_THRESHOLD = 64 * 1024

PRIVATE_KEY_PREFIXES = ("_", "private_", "source_", "staging_", "raw_", "local_")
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


class CreationError(Exception):
    """A user-facing, safe-to-display platform error."""

    def __init__(self, message: str, *, code: str = "creation-error", status: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def beijing_now() -> datetime:
    return datetime.now(BEIJING)


def now_iso() -> str:
    return beijing_now().isoformat(timespec="seconds")


def now_iso_precise() -> str:
    """Microsecond timestamp for metadata-edit ordering (publish stamps stay seconds)."""
    return beijing_now().isoformat(timespec="microseconds")


def today_iso() -> str:
    return beijing_now().strftime("%Y-%m-%d")


def state_root(base: str | os.PathLike[str] | None = None) -> Path:
    root = Path(base) if base is not None else BASE
    return root / STATE_REL


def ensure_dir(path: str | os.PathLike[str]) -> Path:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target


def ensure_state(base: str | os.PathLike[str] | None = None) -> Path:
    root = state_root(base)
    for name in ("drafts", "works", "versions", "media", "inbox", "interactive", "backups", "schedule", "exports"):
        ensure_dir(root / name)
    return root


def new_id(prefix: str = "") -> str:
    value = secrets.token_hex(6)
    return f"{prefix}{value}" if prefix else value


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: str | os.PathLike[str], default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def atomic_write_bytes(path: str | os.PathLike[str], data: bytes) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    # OneDrive / antivirus can briefly lock a freshly written file on Windows;
    # retry the atomic replace a few times instead of failing a user's publish.
    for attempt in range(5):
        fd, temp_name = tempfile.mkstemp(prefix="." + target.name + ".", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
            return target
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))
        finally:
            try:
                if os.path.exists(temp_name):
                    os.unlink(temp_name)
            except OSError:
                pass
    return target
    return target


def atomic_write_text(path: str | os.PathLike[str], text: str) -> Path:
    return atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: str | os.PathLike[str], value: Any) -> Path:
    text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    return atomic_write_bytes(path, text.encode("utf-8"))


def copy_file(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> Path:
    src, dst = Path(source), Path(target)
    ensure_dir(dst.parent)
    if src.resolve() == dst.resolve():
        return dst
    shutil.copyfile(src, dst)
    return dst


def safe_slug(value: Any, fallback: str = "item", max_length: int = 64) -> str:
    """Return an ASCII, URL-safe identifier; non-ASCII titles get a stable hash tail."""
    raw = str(value or "").strip()
    normalized = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii").lower()
    normalized = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
    if not normalized:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]
        normalized = f"{fallback}-{digest}"
    normalized = normalized[:max_length].rstrip("-") or fallback
    return normalized


def safe_relpath(value: Any) -> PurePosixPath:
    """Validate a relative archive/URL path.  Rejects traversal, drives and control chars."""
    raw = str(value or "").replace("\\", "/").strip()
    if not raw or "\x00" in raw or any(ord(ch) < 32 for ch in raw):
        raise CreationError("路径为空或包含控制字符。", code="bad-path")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw) or raw.startswith("//"):
        raise CreationError("不允许绝对路径或盘符路径。", code="bad-path")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in {"", "."}:
            continue
        if part == "..":
            raise CreationError("路径包含向上穿越的片段。", code="path-traversal")
        if part.endswith(".") or part.endswith(" "):
            raise CreationError("路径片段不能以点或空格结尾。", code="bad-path")
        parts.append(part)
    if not parts:
        raise CreationError("路径为空。", code="bad-path")
    return PurePosixPath(*parts)


def safe_filename(value: Any, fallback: str = "file", max_length: int = 120) -> str:
    raw = Path(str(value or "").replace("\\", "/")).name.strip()
    raw = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "-", raw).strip(" .")
    if not raw:
        raw = fallback
    stem, suffix = os.path.splitext(raw)
    suffix = re.sub(r"[^A-Za-z0-9.]", "", suffix)[:16]
    stem = stem[: max(1, max_length - len(suffix))].rstrip(" .") or fallback
    return stem + suffix


def is_within(path: str | os.PathLike[str], root: str | os.PathLike[str]) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (OSError, ValueError):
        return False


def human_size(value: Any) -> str:
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "0 B"
    for unit in ("B", "KiB", "MiB", "GiB"):
        if abs(size) < 1024 or unit == "GiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GiB"


def clip_text(value: Any, limit: int = 4000) -> str:
    if value is None or isinstance(value, bool):
        return ""
    text = value if isinstance(value, str) else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text[:limit]


def single_line(value: Any, limit: int = 300) -> str:
    text = clip_text(value, limit * 2)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def public_url_for_path(relative: str) -> str:
    return "/" + str(relative).replace("\\", "/").lstrip("/")


def list_files(root: str | os.PathLike[str], *, limit: int = 10000) -> list[Path]:
    base = Path(root)
    if not base.exists():
        return []
    files: list[Path] = []
    for path in sorted(base.rglob("*")):
        if path.is_file() and not path.is_symlink():
            files.append(path)
            if len(files) >= limit:
                break
    return files


def dedupe(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result
