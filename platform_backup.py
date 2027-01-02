"""Complete local backups, verification and safe restore.

A backup is a single ZIP under ``<base>/.studio-state/creation/backups/`` with a
``manifest.json`` (SHA-256 + size for every file, format version, timestamps and
an optional note).  It contains the public site sources and the V4.3 private
workspace data needed to rebuild the platform:

* ``posts/``, ``works.json``, ``research/topics.json``, ``content_types.json``
* ``static/portfolio/``, ``static/interactive/``, ``static/images/``
* ``.studio-state/creation/`` → ``drafts/``, ``works/``, ``media/``, ``inbox.json``
  (and ``inbox/``), ``interactive/``, ``versions/``

It never contains: backups themselves, the schedule queue, exports, credentials
(``.env``, ``*.pem``, ``*.key``, ``credentials*``, ``secrets*`` …), any other
``.studio-state`` data (comments / publish credentials …), or real private
manuscripts (``books.VAULT`` lives outside the repository and is never read).

Restores always go to a *new* directory — by default
``state/creation/restores/<timestamp>/`` — and never overwrite the live tree
unless an explicit ``target_dir`` inside the base or the system temp directory
is given together with ``overwrite=True``.  Every file is re-hashed after
writing; path traversal and symlinks are rejected.  No git, no network.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

import creation_common as common
from creation_common import CreationError

__all__ = [
    "BackupError",
    "create_backup",
    "list_backups",
    "verify_backup",
    "restore_backup",
    "backup_path",
]

BACKUP_FORMAT = "edward-notes-backup"
BACKUP_FORMAT_VERSION = 1
MANIFEST_NAME = "manifest.json"

#: Directories (relative to base) copied recursively when present.
_PUBLIC_DIRS = ("posts", "static/portfolio", "static/interactive", "static/images")
#: Single files (relative to base) copied when present.
_PUBLIC_FILES = ("works.json", "research/topics.json", "content_types.json")
#: Directories below ``.studio-state/creation/`` copied recursively when present.
_STATE_DIRS = ("drafts", "works", "media", "inbox", "interactive", "versions")
#: Single files below ``.studio-state/creation/`` copied when present.
_STATE_FILES = ("inbox.json",)

#: Credential-like names that are never written into a backup, wherever they sit.
_CRED_NAMES = {
    ".env",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "credentials",
    "credentials.json",
    "credentials.yaml",
    "credentials.yml",
    "secrets",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
}
_CRED_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".ppk", ".ovpn", ".gpg", ".asc")
_CRED_PREFIXES = ("credentials",)
#: ``secrets`` / ``secret.json`` / ``secrets.env`` … but not e.g. a media asset
#: named ``secrets-of-the-sea.jpg`` (which is a legitimate file, not a secret).
_SECRET_NAMES_RE = re.compile(r"^secrets?([._-](json|ya?ml|toml|ini|cfg|conf|txt|env|local|key|pem))?$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,159}$")
_SHA_RE = re.compile(r"^[a-f0-9]{64}$")
_STATE_PREFIX = ".studio-state/creation"

_EXCLUDED_NOTE = [
    ".studio-state/creation/backups (备份自身)",
    ".studio-state/creation/schedule (排期队列)",
    ".studio-state/creation/exports (导出文件)",
    ".studio-state 下除 creation 外的数据（comments / publish 凭据等）",
    "凭据类文件：.env、*.pem、*.key、credentials*、secrets*、id_rsa* 等",
    "符号链接",
    "真实私稿目录 books.VAULT（位于仓库外，从不读取）",
]

#: Base-relative prefixes a restore target may never live in (except restores/).
_FORBIDDEN_TARGET_PREFIXES = ("posts", "static", ".studio-state/creation")
_ALLOWED_RESTORE_PREFIX = ".studio-state/creation/restores"


class BackupError(CreationError):
    """A user-facing error for backup / verify / restore."""

    def __init__(self, message: str, *, code: str = "backup-error", status: int = 400):
        super().__init__(message, code=code, status=status)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _base(base) -> Path:
    return Path(base).resolve()


def _state(base_path: Path) -> Path:
    return common.state_root(base_path)


def _backups_dir(base_path: Path) -> Path:
    return _state(base_path) / "backups"


def _now_iso() -> str:
    return common.now_iso()


def _is_within(path, root) -> bool:
    return common.is_within(path, root)


def _is_excluded(parts: tuple[str, ...]) -> bool:
    """True when a base-relative path must never enter a backup."""

    if not parts:
        return True
    low = tuple(part.lower() for part in parts)
    name = low[-1]
    if name in _CRED_NAMES:
        return True
    if name.startswith(".env."):
        return True
    if name.startswith(_CRED_PREFIXES) or _SECRET_NAMES_RE.match(name):
        return True
    if name.endswith(_CRED_SUFFIXES):
        return True
    # Never include the state sub-trees that are explicitly excluded.
    if len(low) >= 3 and low[0] == ".studio-state" and low[1] == "creation" and low[2] in {"backups", "schedule", "exports"}:
        return True
    # Any .studio-state data outside creation/ is out of scope.
    if low[0] == ".studio-state" and not (len(low) >= 2 and low[1] == "creation"):
        return True
    return False


def _collect_files(base_path: Path) -> list[tuple[str, Path, str]]:
    """Return ``[(relative_posix_path, absolute_path, group)]`` sorted by path."""

    found: dict[str, tuple[Path, str]] = {}

    def add_file(path: Path, group: str) -> None:
        try:
            if path.is_symlink() or not path.is_file():
                return
        except OSError:
            return
        try:
            rel = path.relative_to(base_path).as_posix()
        except ValueError:
            return
        if _is_excluded(tuple(rel.split("/"))):
            return
        found[rel] = (path, group)

    def add_tree(root: Path, group: str) -> None:
        if root.is_symlink() or not root.is_dir():
            return
        for current, dirnames, filenames in os.walk(root, followlinks=False):
            current_path = Path(current)
            # Prune symlinked / excluded directories before descending.
            kept: list[str] = []
            for dirname in sorted(dirnames):
                candidate = current_path / dirname
                try:
                    if candidate.is_symlink():
                        continue
                except OSError:
                    continue
                try:
                    rel = candidate.relative_to(base_path).as_posix()
                except ValueError:
                    continue
                if _is_excluded(tuple(rel.split("/"))):
                    continue
                kept.append(dirname)
            dirnames[:] = kept
            for filename in sorted(filenames):
                add_file(current_path / filename, group)

    for rel in _PUBLIC_DIRS:
        add_tree(base_path / rel, rel.split("/")[0] if not rel.startswith("static/") else "static")
    for rel in _PUBLIC_FILES:
        add_file(base_path / rel, "root")

    state = _state(base_path)
    for name in _STATE_DIRS:
        add_tree(state / name, "state")
    for name in _STATE_FILES:
        add_file(state / name, "state")

    return [(rel, path, group) for rel, (path, group) in sorted(found.items())]


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _backup_id(raw) -> str:
    value = str(raw or "").strip()
    if value.lower().endswith(".zip"):
        value = value[:-4]
    if not value or not _ID_RE.match(value) or ".." in value or "/" in value or "\\" in value:
        raise BackupError("备份标识不合法。", code="bad-backup-id")
    return value


def _backup_path(base_path: Path, backup_id) -> Path:
    bid = _backup_id(backup_id)
    directory = _backups_dir(base_path)
    target = directory / f"{bid}.zip"
    if not _is_within(target, directory) or target.parent != directory:
        raise BackupError("备份路径越界。", code="path-traversal")
    if not target.is_file() or target.is_symlink():
        raise BackupError(f"备份不存在：{bid}", code="backup-not-found", status=404)
    return target


def _rel_backup_path(base_path: Path, path: Path) -> str:
    try:
        return path.relative_to(base_path).as_posix()
    except ValueError:
        return path.name


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------


def create_backup(base, *, note="") -> dict:
    """Create a complete ZIP backup under ``state/backups/`` (never touches git)."""

    base_path = _base(base)
    if not base_path.is_dir():
        raise BackupError(f"站点目录不存在：{base_path}", code="bad-base", status=400)
    directory = _backups_dir(base_path)
    common.ensure_dir(directory)

    files = _collect_files(base_path)
    entries: list[dict] = []
    counts: dict[str, int] = {"posts": 0, "static": 0, "state": 0, "root": 0}
    total_bytes = 0
    for rel, path, group in files:
        try:
            digest, size = _hash_file(path)
        except OSError as exc:
            raise BackupError(f"读取文件失败：{rel}（{exc}）", code="backup-read-failed", status=500) from exc
        entries.append({"path": rel, "size": size, "sha256": digest})
        total_bytes += size
        counts[group] = counts.get(group, 0) + 1

    created_at = _now_iso()
    manifest = {
        "format": BACKUP_FORMAT,
        "format_version": BACKUP_FORMAT_VERSION,
        "version": BACKUP_FORMAT_VERSION,
        "generator": "platform_backup.py",
        "site": base_path.name,
        "created_at": created_at,
        "created_at_epoch": time.time(),
        "note": common.single_line(note, 300),
        "file_count": len(entries),
        "total_bytes": total_bytes,
        "counts": counts,
        "files": entries,
        "excluded": list(_EXCLUDED_NOTE),
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    stamp = common.beijing_now().strftime("%Y%m%d-%H%M%S")
    backup_id = ""
    final = None
    for _ in range(20):
        candidate = f"{stamp}-{common.new_id()[:8]}"
        target = directory / f"{candidate}.zip"
        if not target.exists():
            backup_id = candidate
            final = target
            break
    if final is None:
        raise BackupError("无法分配备份文件名，请稍后重试。", code="backup-name")

    temp_path = directory / f".{backup_id}.zip.tmp"
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr(MANIFEST_NAME, manifest_bytes)
            for entry in entries:
                source = base_path / entry["path"]
                try:
                    archive.write(source, arcname=entry["path"])
                except OSError as exc:
                    raise BackupError(f"写入备份失败：{entry['path']}（{exc}）", code="backup-write-failed", status=500) from exc
        # Sanity: the archive we just wrote must pass its own CRC check.
        with zipfile.ZipFile(temp_path, "r") as archive:
            bad = archive.testzip()
            if bad is not None:
                raise BackupError(f"备份写入后 CRC 校验失败：{bad}", code="backup-crc", status=500)
        os.replace(temp_path, final)
    except BackupError:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        raise
    except Exception as exc:  # noqa: BLE001
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        raise BackupError(f"创建备份失败：{type(exc).__name__}: {exc}", code="backup-failed", status=500) from exc

    item = _backup_item(base_path, final, manifest)
    return item


def _backup_item(base_path: Path, path: Path, manifest: dict | None = None, *, error: str = "") -> dict:
    """Build the public backup descriptor (no absolute paths)."""

    try:
        size = path.stat().st_size
        zip_sha = _sha256_file(path)
    except OSError:
        size, zip_sha = 0, ""
    item = {
        "id": path.stem,
        "name": path.name,
        "filename": path.name,
        "size": size,
        "sha256": zip_sha,
        "created_at": "",
        "note": "",
        "file_count": 0,
        "total_bytes": 0,
        "path": _rel_backup_path(base_path, path),
        "ok": False,
    }
    if manifest is not None:
        item.update(
            {
                "created_at": str(manifest.get("created_at") or ""),
                "note": str(manifest.get("note") or ""),
                "file_count": int(manifest.get("file_count") or len(manifest.get("files") or [])),
                "total_bytes": int(manifest.get("total_bytes") or 0),
                "counts": manifest.get("counts") if isinstance(manifest.get("counts"), dict) else {},
                "ok": True,
            }
        )
    if error:
        item["error"] = error
    return item


def backup_path(base, backup_id) -> Path:
    """Return the absolute path of a backup ZIP (for Studio downloads)."""

    return _backup_path(_base(base), backup_id)


# ---------------------------------------------------------------------------
# List / verify
# ---------------------------------------------------------------------------


def list_backups(base) -> list[dict]:
    """List backups newest-first.  Corrupt archives are reported, never raised."""

    base_path = _base(base)
    directory = _backups_dir(base_path)
    if not directory.is_dir():
        return []
    items: list[dict] = []
    for path in sorted(directory.glob("*.zip")):
        if not path.is_file() or path.is_symlink():
            continue
        manifest = None
        error = ""
        try:
            with zipfile.ZipFile(path, "r") as archive:
                raw = archive.read(MANIFEST_NAME)
            manifest = json.loads(raw.decode("utf-8"))
            problems = _manifest_problems(manifest)
            if problems:
                error = problems[0]
                manifest = None
        except (zipfile.BadZipFile, KeyError, OSError, UnicodeDecodeError, ValueError) as exc:
            error = f"备份清单无法读取：{type(exc).__name__}"
        except Exception as exc:  # noqa: BLE001
            error = f"备份清单无法读取：{type(exc).__name__}"
        item = _backup_item(base_path, path, manifest, error=error)
        if not item["created_at"]:
            try:
                item["created_at"] = datetime.fromtimestamp(path.stat().st_mtime, common.BEIJING).isoformat(timespec="seconds")
            except Exception:  # noqa: BLE001
                item["created_at"] = ""
        items.append(item)
    items.sort(key=lambda item: (item.get("created_at") or "", item["id"]), reverse=True)
    return items


def _manifest_problems(manifest) -> list[str]:
    problems: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest.json 不是对象。"]
    if manifest.get("format") != BACKUP_FORMAT:
        problems.append("manifest.json 的 format 不是 edward-notes-backup。")
    version = manifest.get("format_version", manifest.get("version"))
    if not isinstance(version, int) or isinstance(version, bool) or version < 1 or version > BACKUP_FORMAT_VERSION:
        problems.append(f"不支持的备份格式版本：{version!r}")
    files = manifest.get("files")
    if not isinstance(files, list):
        problems.append("manifest.json 缺少 files 列表。")
        return problems
    seen: set[str] = set()
    for index, entry in enumerate(files):
        if not isinstance(entry, dict):
            problems.append(f"manifest.json 第 {index + 1} 个文件条目不是对象。")
            continue
        raw_path = entry.get("path")
        try:
            safe = common.safe_relpath(raw_path)
        except CreationError as exc:
            problems.append(f"manifest.json 含不安全的路径：{raw_path!r}（{exc.message}）")
            continue
        if safe.as_posix() != str(raw_path):
            problems.append(f"manifest.json 路径未规范化：{raw_path!r}")
            continue
        if safe.as_posix() == MANIFEST_NAME:
            problems.append("manifest.json 不能把自己列为文件。")
        if safe.as_posix() in seen:
            problems.append(f"manifest.json 含重复路径：{safe.as_posix()}")
        seen.add(safe.as_posix())
        size = entry.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            problems.append(f"manifest.json 中 {safe.as_posix()} 的 size 无效。")
        sha = entry.get("sha256")
        if not isinstance(sha, str) or not _SHA_RE.match(sha):
            problems.append(f"manifest.json 中 {safe.as_posix()} 的 sha256 无效。")
    if problems:
        return problems
    declared_count = manifest.get("file_count")
    if isinstance(declared_count, int) and declared_count != len(files):
        problems.append("manifest.json 的 file_count 与 files 数量不一致。")
    declared_total = manifest.get("total_bytes")
    if isinstance(declared_total, int) and declared_total != sum(int(entry.get("size") or 0) for entry in files):
        problems.append("manifest.json 的 total_bytes 与文件大小合计不一致。")
    return problems


def _verify_zip(path: Path) -> dict:
    """Fully verify one backup ZIP; returns the manifest or raises BackupError."""

    try:
        archive = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise BackupError(f"备份文件损坏，无法作为 ZIP 打开：{exc}", code="backup-corrupt", status=422) from exc
    with archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise BackupError("备份 ZIP 含重复条目，拒绝校验。", code="backup-corrupt", status=422)
        for info in infos:
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise BackupError(f"备份 ZIP 含符号链接条目，拒绝校验：{info.filename}", code="backup-unsafe", status=422)
            if info.flag_bits & 0x1:
                raise BackupError(f"备份 ZIP 含加密条目，无法校验：{info.filename}", code="backup-unsafe", status=422)
        if MANIFEST_NAME not in names:
            raise BackupError("备份缺少 manifest.json，无法校验。", code="backup-corrupt", status=422)
        try:
            manifest_raw = archive.read(MANIFEST_NAME)
        except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
            raise BackupError(f"manifest.json 校验失败（CRC 或压缩数据损坏）：{exc}", code="backup-corrupt", status=422) from exc
        try:
            manifest = json.loads(manifest_raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise BackupError("manifest.json 不是有效的 UTF-8 JSON。", code="backup-corrupt", status=422) from exc
        problems = _manifest_problems(manifest)
        if problems:
            raise BackupError("备份清单损坏：" + "；".join(problems[:4]), code="backup-corrupt", status=422)

        manifest_paths = [entry["path"] for entry in manifest["files"]]
        expected_names = {MANIFEST_NAME} | set(manifest_paths)
        actual_names = set(names)
        extra = sorted(actual_names - expected_names)
        missing = sorted(expected_names - actual_names)
        if extra:
            raise BackupError("备份 ZIP 含清单之外的文件：" + "、".join(extra[:5]), code="backup-corrupt", status=422)
        if missing:
            raise BackupError("备份 ZIP 缺少清单中的文件：" + "、".join(missing[:5]), code="backup-corrupt", status=422)
        try:
            bad = archive.testzip()
        except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
            raise BackupError(f"备份 CRC 校验失败：{exc}", code="backup-crc", status=422) from exc
        if bad is not None:
            raise BackupError(f"备份 CRC 校验失败：{bad}", code="backup-crc", status=422)

        errors: list[str] = []
        total = 0
        for entry in manifest["files"]:
            rel = entry["path"]
            try:
                data = archive.read(rel)
            except (zipfile.BadZipFile, OSError, RuntimeError, KeyError) as exc:
                errors.append(f"{rel}：读取失败（{type(exc).__name__}）")
                continue
            total += len(data)
            if len(data) != entry["size"]:
                errors.append(f"{rel}：大小不一致（清单 {entry['size']}，实际 {len(data)}）")
            if _sha256_bytes(data) != entry["sha256"]:
                errors.append(f"{rel}：SHA-256 不一致")
        if errors:
            error = BackupError("备份校验失败：" + "；".join(errors[:5]), code="backup-invalid", status=422)
            error.report = {"ok": False, "errors": errors, "backup_id": path.stem}
            raise error
        return {"manifest": manifest, "files": len(manifest["files"]), "total_bytes": total}


def verify_backup(base, backup_id) -> dict:
    """Verify ZIP CRC + every manifest hash.  Raises :class:`BackupError` on corruption."""

    base_path = _base(base)
    path = _backup_path(base_path, backup_id)
    try:
        result = _verify_zip(path)
    except BackupError as exc:
        if not hasattr(exc, "report"):
            exc.report = {"ok": False, "errors": [exc.message], "backup_id": path.stem}
        raise
    manifest = result["manifest"]
    item = _backup_item(base_path, path, manifest)
    return {
        "ok": True,
        "verified": True,
        "id": item["id"],
        "name": item["name"],
        "size": item["size"],
        "sha256": item["sha256"],
        "created_at": item["created_at"],
        "note": item["note"],
        "files": result["files"],
        "file_count": result["files"],
        "total_bytes": result["total_bytes"],
        "counts": item.get("counts", {}),
        "errors": [],
        "checked_at": _now_iso(),
    }


# ---------------------------------------------------------------------------
# Restore
# ---------------------------------------------------------------------------


def _resolve_target(base_path: Path, target_dir) -> tuple[Path, bool]:
    """Return ``(target, explicit)`` after enforcing the target-location rules."""

    temp_root = Path(tempfile.gettempdir()).resolve()
    if target_dir is None:
        restores = _state(base_path) / "restores"
        common.ensure_dir(restores)
        stamp = common.beijing_now().strftime("%Y%m%d-%H%M%S")
        candidate = restores / stamp
        index = 2
        while candidate.exists():
            candidate = restores / f"{stamp}-{index}"
            index += 1
        return candidate.resolve(), False

    raw = Path(str(target_dir)).expanduser()
    if not raw.is_absolute():
        raw = base_path / raw
    # Check the *unresolved* path for symlinks before ``resolve`` follows them.
    # On POSIX a symlinked target inside the base can otherwise resolve to a
    # directory under /tmp (still "allowed") and bypass the final-component
    # check below.  Reject the link itself and any symlinked parent component.
    unresolved = Path(os.path.abspath(str(raw)))
    current = Path(unresolved.anchor)
    for part in unresolved.parts[1:]:
        current = current / part
        try:
            if current.is_symlink():
                raise BackupError("恢复目标路径包含符号链接，已拒绝。", code="bad-target", status=400)
        except OSError:
            continue
    target = raw.resolve(strict=False)
    in_base = _is_within(target, base_path)
    in_temp = _is_within(target, temp_root)
    if not (in_base or in_temp):
        raise BackupError(
            "恢复目标必须位于仓库目录或系统临时目录下；已拒绝该路径。",
            code="bad-target",
            status=400,
        )
    if target == base_path:
        raise BackupError("恢复目标不能是仓库根目录本身；请恢复到新目录。", code="bad-target", status=400)
    if in_base:
        rel = target.relative_to(base_path).as_posix()
        low = rel.lower()
        if not low:
            raise BackupError("恢复目标不能是仓库根目录本身；请恢复到新目录。", code="bad-target", status=400)
        allowed_restore = low == _ALLOWED_RESTORE_PREFIX or low.startswith(_ALLOWED_RESTORE_PREFIX + "/")
        for prefix in _FORBIDDEN_TARGET_PREFIXES:
            if low == prefix or low.startswith(prefix + "/"):
                if not allowed_restore:
                    raise BackupError(
                        f"恢复目标不能位于 {prefix}/ 内（会覆盖当前内容）；请恢复到新目录，例如仓库下的 restore-<时间>/。",
                        code="bad-target",
                        status=400,
                    )
        # Refuse symlinks along the existing part of the target path.
        current = base_path
        for part in Path(rel).parts:
            current = current / part
            try:
                if current.is_symlink():
                    raise BackupError("恢复目标路径包含符号链接，已拒绝。", code="bad-target", status=400)
            except OSError:
                continue
    else:
        # Under the temp directory: still refuse symlinked target components.
        current = temp_root
        for part in target.relative_to(temp_root).parts:
            current = current / part
            try:
                if current.is_symlink():
                    raise BackupError("恢复目标路径包含符号链接，已拒绝。", code="bad-target", status=400)
            except OSError:
                continue
    if target.is_symlink():
        raise BackupError("恢复目标不能是符号链接，已拒绝。", code="bad-target", status=400)
    if target.exists() and not target.is_dir():
        raise BackupError("恢复目标已存在且不是目录，已拒绝。", code="bad-target", status=400)
    return target, True


def restore_backup(base, backup_id, *, target_dir=None, confirm=False, overwrite=False) -> dict:
    """Verify and extract a backup into a *new* directory.

    * ``confirm=True`` is required.
    * Default target: ``state/creation/restores/<timestamp>/`` — the live tree is
      never modified.
    * An explicit ``target_dir`` must resolve inside the base or the system temp
      directory, must not be the base root, ``posts/``, ``static/`` or the live
      state tree (only ``state/creation/restores/`` is allowed there).
    * Non-empty targets and existing files are conflicts unless
      ``overwrite=True``.  Symlinks and traversal entries are rejected.
    * Every extracted file is re-hashed; the result reports ``verified: True``
      only after all checks pass.
    """

    if confirm is not True:
        raise BackupError("恢复备份需要显式确认（confirm=True）。", code="confirm-required")
    base_path = _base(base)
    path = _backup_path(base_path, backup_id)
    verification = _verify_zip(path)
    manifest = verification["manifest"]
    target, explicit = _resolve_target(base_path, target_dir)

    if target.is_symlink():
        raise BackupError("恢复目标不能是符号链接，已拒绝。", code="bad-target", status=400)
    existed_before = target.exists()
    if existed_before:
        if not target.is_dir():
            raise BackupError("恢复目标已存在且不是目录，已拒绝。", code="bad-target", status=400)
        existing = sorted(entry.name for entry in target.iterdir())
        if existing and not overwrite:
            error = BackupError(
                f"恢复目标目录非空（{len(existing)} 项：{'、'.join(existing[:5])}…），默认不覆盖；请换一个新目录，或显式 overwrite=True。",
                code="restore-conflict",
                status=409,
            )
            error.conflicts = existing
            raise error

    planned = [entry["path"] for entry in manifest["files"]] + [MANIFEST_NAME]
    if existed_before:
        for rel in planned:
            dest = target.joinpath(*rel.split("/"))
            if dest.is_symlink():
                raise BackupError(f"恢复目标中存在符号链接：{rel}，已拒绝。", code="bad-target", status=400)
            if dest.exists() and dest.is_dir():
                raise BackupError(f"恢复目标中同名位置是目录：{rel}，已拒绝。", code="bad-target", status=400)

    common.ensure_dir(target)
    created: list[Path] = []
    try:
        with zipfile.ZipFile(path, "r") as archive:
            for entry in manifest["files"]:
                rel = entry["path"]
                parts = common.safe_relpath(rel).parts
                dest = target.joinpath(*parts)
                if not _is_within(dest, target) or dest == target:
                    raise BackupError(f"备份中的路径越界：{rel}", code="path-traversal", status=422)
                # Refuse to write through any symlinked parent component.
                current = target
                for part in parts[:-1]:
                    current = current / part
                    if current.is_symlink():
                        raise BackupError(f"恢复目标路径包含符号链接：{rel}，已拒绝。", code="bad-target", status=400)
                try:
                    data = archive.read(rel)
                except (zipfile.BadZipFile, OSError, RuntimeError, KeyError) as exc:
                    raise BackupError(f"读取备份条目失败：{rel}（{exc}）", code="backup-corrupt", status=422) from exc
                if len(data) != entry["size"] or _sha256_bytes(data) != entry["sha256"]:
                    raise BackupError(f"解压后校验失败：{rel}（大小或 SHA-256 与清单不一致）", code="backup-invalid", status=422)
                common.atomic_write_bytes(dest, data)
                created.append(dest)
                if not dest.is_file() or _sha256_file(dest) != entry["sha256"]:
                    raise BackupError(f"写入后哈希校验失败：{rel}", code="restore-verify-failed", status=500)
            manifest_raw = archive.read(MANIFEST_NAME)
            manifest_dest = target / MANIFEST_NAME
            common.atomic_write_bytes(manifest_dest, manifest_raw)
            created.append(manifest_dest)
    except Exception:
        # Best effort: remove files written by this failed attempt only.
        for file_path in reversed(created):
            try:
                if file_path.is_file() and _is_within(file_path, target):
                    file_path.unlink()
            except OSError:
                pass
        raise

    return {
        "restored_to": str(target),
        "files": len(manifest["files"]),
        "file_count": len(manifest["files"]),
        "total_bytes": verification["total_bytes"],
        "verified": True,
        "backup_id": path.stem,
        "created_at": manifest.get("created_at", ""),
        "note": manifest.get("note", ""),
        "manifest_path": str(target / MANIFEST_NAME),
        "target_existed": existed_before,
        "overwritten": bool(existed_before and overwrite),
        "explicit_target": explicit,
        "restored_at": _now_iso(),
    }
