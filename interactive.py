"""V4.3 交互作品：安全导入、沙箱注入、预检、显式公开、版本发布与回滚。

公开 API（V43_CONTRACT §1）::

    InteractiveError, import_source, list_works, get_work, update_metadata,
    preflight, preview_dir, preview_file, publish, rollback, remove_public,
    list_releases, player_attrs, storage_backend

设计边界：

* 只依赖标准库 + ``creation_common`` / ``platform_schema``。
* 私有工作区：``<base>/.studio-state/creation/interactive/<id>/``，其中
  ``work/`` 是可预览的已处理站点，``work.json`` 是私有作品记录，
  ``manifest.json`` 保存源文件哈希/原文件名等只留在本地的东西，
  ``releases/v<N>/`` + ``releases/v<N>.json`` 是发布快照与元数据，
  ``current.json`` 指向当前公开的 release。
* 唯一会写入的公开位置：``<base>/static/interactive/<id>/``（仅
  ``publish`` / ``rollback`` / ``remove_public``）。本模块从不写
  ``works.json``、``state/works/``、Git，也不做任何网络请求；默认只使用
  本地静态目录，R2 上传未实现（见 ``storage_backend`` 与 docs/R2-optional.md）。
* 导入时只把可安全静态化的资源写入 ``work/``；源文件字节哈希、原文件名
  只写 ``manifest.json``，不进入公开产物，也不进入作品记录。

安全要点：

* ZIP：拒绝路径穿越/绝对路径/盘符/反斜杠越界/符号链接/特殊文件/加密条目/
  重复条目（含大小写折叠）/文件与目录冲突/条目数超限/解压总量超限/单文件
  超限/压缩比异常；只允许静态 Web 资源白名单（可执行文件、服务端脚本一律
  拒绝）；解压时按实际读取字节再次限流，不信任声明大小。
* 沙箱：入口 HTML（ZIP 中所有 HTML 页面）head 最前注入 CSP meta 与
  ``referrer no-referrer``；CSP 固定为契约字符串；iframe 属性只给
  ``sandbox="allow-scripts"``（绝不加 ``allow-same-origin``）。另在 head 注入
  form shim：``form-action 'none'`` 会拦下原生表单提交，shim 捕获 submit 按钮
  的 click 并派发可取消的合成 ``submit`` 事件（``requestSubmit`` 同理），
  不真正导航，从而保留 ``form.onsubmit`` 原交互（如 Glade 的循环播放）。
* 大 base64：``data:<mime>;base64,``（HTML/CSS/JS/JSON，>= 阈值）解码到
  入口旁的 ``assets/embedded/asset-NN.<ext>`` 并替换为相对 URL；JS/JSON 中
  裸 base64 按魔数识别后同样拆出；``'data:<mime>;base64,'+expr`` 改写为
  ``__edwardResolveData(expr, 'data:<mime>;base64,')`` 并在 head 注入
  resolver。无法安全拆分的一律原样保留并记录 warning，不破坏内容。
* 预检：缺入口/缺相对资源/路径越界/单文件 > 25MiB/总量过大/自动外链为
  error；普通超链接与 XML 命名空间不算自动请求（前者列 info，后者忽略）；
  追踪/存储/跨窗口访问报 warn。
"""

from __future__ import annotations

import base64
import binascii
import html as html_lib
import io
import json
import os
import posixpath
import re
import shutil
import stat
import time
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote

import creation_common as common
from creation_common import (
    BASE64_SPLIT_THRESHOLD,
    MAX_ARCHIVE_BYTES,
    MAX_ARCHIVE_FILES,
    MAX_ARCHIVE_RATIO,
    MAX_ARCHIVE_UNCOMPRESSED,
    MAX_IMPORT_BYTES,
    MAX_PUBLIC_FILE_BYTES,
    CreationError,
    atomic_write_bytes,
    atomic_write_json,
    ensure_dir,
    human_size,
    is_within,
    now_iso,
    now_iso_precise,
    read_json,
    safe_filename,
    safe_relpath,
    safe_slug,
    sha256_bytes,
    sha256_file,
    single_line,
    state_root,
    today_iso,
)
from platform_schema import normalize_work

__all__ = [
    "InteractiveError",
    "import_source",
    "list_works",
    "get_work",
    "update_metadata",
    "preflight",
    "preview_dir",
    "preview_file",
    "publish",
    "rollback",
    "remove_public",
    "list_releases",
    "player_attrs",
    "storage_backend",
    "CSP",
    "IFRAME_SANDBOX",
    "RESOLVER_JS",
    "FORM_SHIM_JS",
    "ALLOWED_EXTENSIONS",
    "MAX_TOTAL_PUBLIC_BYTES",
    "MAX_EMBEDDED_ASSETS",
    "PAGES_LIMIT",
]

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

#: Cloudflare Pages 单文件硬上限（25 MiB），与 creation_common 保持一致。
PAGES_LIMIT = MAX_PUBLIC_FILE_BYTES
#: 一次发布允许公开的总字节上限（本地安全阀；Cloudflare Pages 限制的是单文件）。
MAX_TOTAL_PUBLIC_BYTES = 200 * 1024 * 1024
#: 一次导入最多自动拆出的内嵌资源数量（超出后保留内联并告警）。
MAX_EMBEDDED_ASSETS = 600
#: ZIP 压缩比检查的起始解压体积：小于该体积不做压缩比判定，避免误伤小文本。
ZIP_BOMB_FLOOR = 1024 * 1024

#: 契约固定 CSP（不得放宽；注意不含 allow-same-origin）。
#: ``form-action 'none'`` 会拦下原生表单提交（sandbox 的 opaque origin 下
#: ``'self'`` 也不匹配），因此另注入 ``FORM_SHIM_JS`` 合成 submit 事件来保留
#: ``form.onsubmit`` 交互；CSP 本身保持契约值。
CSP = (
    "default-src 'none'; "
    "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:; "
    "style-src 'self' 'unsafe-inline' blob: data:; "
    "img-src 'self' data: blob:; "
    "media-src 'self' data: blob:; "
    "font-src 'self' data: blob:; "
    "connect-src 'none'; "
    "frame-src 'none'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "worker-src 'self' blob:; "
    "child-src 'none'"
)
IFRAME_SANDBOX = "allow-scripts"
CSP_META = '<meta http-equiv="Content-Security-Policy" content="' + CSP + '">'
REFERRER_META = '<meta name="referrer" content="no-referrer">'

#: 注入到 head 的 resolver。行为：
#: * 已经是 data:/blob:/http(s):/ws(s):/协议相对/根相对/./../ 的值 → 原样返回；
#: * 含 ``. ? # - _ :`` 等 base64 不可能出现的字符 → 视为路径/普通字符串，原样返回
#:   （拆分后的 ``assets/embedded/asset-NN.mp3`` 因此原样作为相对 URL 使用）；
#: * 纯 base64 字符串 → 还原为 ``prefix + value``（保留未拆分时的原始行为）。
RESOLVER_JS = (
    "window.__edwardResolveData=function(v,p){try{"
    "if(v==null)return v;v=String(v);if(!v)return v;"
    r"if(/^(?:data:|blob:|https?:|wss?:|\/\/|\/|\.{1,2}\/)/i.test(v))return v;"
    r"if(/[.?#\-_:]/.test(v))return v;"
    r"if(/^[A-Za-z0-9+/=\s]+$/.test(v))return (p||'')+v;"
    "return v}catch(e){return v}};"
)

#: 注入到 head、在原始脚本之前运行的 form shim。
#: 背景：CSP ``form-action 'none'``（以及 sandbox 无 allow-same-origin 时 opaque
#: origin 对 ``'self'`` 不匹配）会让原生 ``<button type="submit">`` 点击 /
#: ``form.requestSubmit()`` 不触发 submit 事件；Glade 的循环播放依赖
#: ``$('rangeForm').onsubmit``，所以这里：
#: * 捕获 submit 按钮的 click，``preventDefault()`` 后向所属 form 派发可取消的
#:   ``SubmitEvent('submit', {bubbles, cancelable, submitter})``（旧浏览器回退
#:   ``Event`` + ``submitter`` 属性）；不真正导航；
#: * 覆盖 ``HTMLFormElement.prototype.requestSubmit`` 为派发同一合成事件；
#: * 原生校验（required/min/max）仍按浏览器行为先跑 ``checkValidity``；
#: * ``method="dialog"`` 表单若 submit 未被取消，则按原生语义关闭所属 dialog。
FORM_SHIM_JS = (
    "(function(){if(window.__edwardFormShim)return;window.__edwardFormShim=true;"
    "function isSubmitButton(el){if(!el||!el.tagName)return false;"
    "var tag=el.tagName.toLowerCase();"
    "if(tag==='button'){var t=(el.getAttribute('type')||'submit').toLowerCase();return t==='submit';}"
    "if(tag==='input'){return (el.getAttribute('type')||'').toLowerCase()==='submit';}"
    "return false;}"
    "function fire(form,submitter){var ev;"
    "try{ev=new SubmitEvent('submit',{bubbles:true,cancelable:true,submitter:submitter||null});}"
    "catch(e){ev=new Event('submit',{bubbles:true,cancelable:true});"
    "try{Object.defineProperty(ev,'submitter',{value:submitter||null,configurable:true});}catch(_e){}}"
    "form.dispatchEvent(ev);return ev;}"
    "document.addEventListener('click',function(e){"
    "var t=e.target;if(!t||!t.closest)return;"
    "var b=t.closest('button, input');if(!b||!isSubmitButton(b))return;"
    "var form=b.form||(b.closest?b.closest('form'):null);if(!form)return;"
    "e.preventDefault();"
    "if(!b.hasAttribute('formnovalidate')&&typeof form.checkValidity==='function'&&!form.checkValidity()){"
    "if(typeof form.reportValidity==='function')form.reportValidity();return;}"
    "var ev=fire(form,b);"
    "if(!ev.defaultPrevented&&(form.getAttribute('method')||'').toLowerCase()==='dialog'){"
    "var dlg=form.closest?form.closest('dialog'):null;"
    "if(dlg&&dlg.open){try{dlg.close((b.value!==undefined&&b.value!==null)?String(b.value):'');}catch(_e){}}}"
    "},true);"
    "try{HTMLFormElement.prototype.requestSubmit=function(submitter){"
    "if(submitter!=null&&!isSubmitButton(submitter))throw new TypeError('Failed to execute requestSubmit: The specified element is not a submit button.');"
    "if(submitter&&submitter.form&&submitter.form!==this)throw new TypeError('Failed to execute requestSubmit: The specified element is not owned by this form element.');"
    "var noValidate=!!(submitter&&submitter.hasAttribute&&submitter.hasAttribute('formnovalidate'));"
    "if(!noValidate&&typeof this.checkValidity==='function'&&!this.checkValidity()){"
    "if(typeof this.reportValidity==='function')this.reportValidity();return;}"
    "fire(this,submitter||null);};}catch(e){}"
    "})();"
)

#: 允许出现在 ZIP 与内嵌拆分结果中的静态 Web 资源扩展名（小写，含点）。
ALLOWED_EXTENSIONS = {
    ".html", ".htm", ".css", ".js", ".mjs", ".json", ".txt", ".md", ".xml", ".svg",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif",
    ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac",
    ".mp4", ".webm",
    ".woff", ".woff2", ".ttf", ".otf", ".vtt", ".map",
}

#: 可执行文件 / 服务端脚本扩展名（单文件导入与 ZIP 都明确拒绝；ZIP 白名单本身也不含它们）。
EXECUTABLE_EXTENSIONS = {
    ".php", ".php3", ".php4", ".php5", ".php7", ".phtml", ".phar",
    ".py", ".pyc", ".pyo", ".rb", ".pl", ".pm", ".sh", ".bash", ".zsh", ".fish",
    ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".vbs", ".vbe", ".wsf", ".wsh",
    ".exe", ".dll", ".com", ".scr", ".msi", ".msp", ".cpl", ".sys", ".drv",
    ".jar", ".class", ".war", ".ear",
    ".jsp", ".jspx", ".asp", ".aspx", ".ashx", ".asmx", ".cfm", ".cgi", ".htaccess",
    ".go", ".rs", ".c", ".cc", ".cpp", ".h", ".hpp", ".java", ".kt", ".swift",
    ".wasm", ".so", ".dylib", ".bin", ".elf", ".apk", ".dmg", ".iso",
    ".env", ".ini", ".conf", ".config", ".sql", ".db", ".sqlite",
}

KIND_BY_EXT = {
    ".html": "html", ".htm": "html",
    ".css": "css",
    ".js": "js", ".mjs": "js",
    ".json": "json",
    ".xml": "xml",
    ".svg": "image", ".png": "image", ".jpg": "image", ".jpeg": "image",
    ".gif": "image", ".webp": "image", ".avif": "image",
    ".mp3": "audio", ".m4a": "audio", ".aac": "audio", ".ogg": "audio",
    ".oga": "audio", ".opus": "audio", ".wav": "audio", ".flac": "audio",
    ".mp4": "video", ".webm": "video",
    ".woff": "font", ".woff2": "font", ".ttf": "font", ".otf": "font",
    ".vtt": "captions",
    ".txt": "text", ".md": "text",
    ".map": "map",
}

#: data URI MIME → 拆分后的扩展名。故意不含 text/html / application/xhtml+xml：
#: 内联 HTML 文档受父文档 CSP 约束，拆成独立文件后直接导航会脱离沙箱。
DATA_URI_EXT = {
    "audio/mpeg": "mp3", "audio/mp3": "mp3",
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav", "audio/vnd.wave": "wav",
    "audio/ogg": "ogg", "application/ogg": "ogg", "audio/opus": "opus",
    "audio/flac": "flac", "audio/x-flac": "flac",
    "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/m4a": "m4a",
    "audio/aac": "aac", "audio/webm": "webm",
    "image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg",
    "image/gif": "gif", "image/webp": "webp", "image/avif": "avif",
    "image/svg+xml": "svg",
    "video/mp4": "mp4", "video/webm": "webm",
    "font/woff": "woff", "application/font-woff": "woff",
    "font/woff2": "woff2", "application/font-woff2": "woff2",
    "font/ttf": "ttf", "font/otf": "otf",
    "application/pdf": "pdf",
    "application/json": "json",
    "text/css": "css", "text/plain": "txt",
    "text/javascript": "js", "application/javascript": "js", "application/x-javascript": "js",
    "application/xml": "xml", "text/xml": "xml", "text/vtt": "vtt",
}

#: 处理 base64 拆分的文本类型。
PROCESS_EXTENSIONS = {".html", ".htm", ".css", ".js", ".mjs", ".json"}
HTML_EXTENSIONS = {".html", ".htm"}
JS_EXTENSIONS = {".js", ".mjs"}

#: 元数据可编辑字段（update_metadata / import 的 metadata 参数）。
EDITABLE_METADATA = {
    "post",
    "title", "title_en", "subtitle", "subtitle_en", "summary", "summary_en",
    "description", "description_en", "category", "tags", "tags_en",
    "series", "series_order", "date", "cover", "license", "credits",
    "language", "author", "version_note", "release_note",
}
EDITABLE_INTERACTIVE = {"width", "height", "allow_downloads"}


class InteractiveError(CreationError):
    """交互作品模块的用户可展示错误（继承 CreationError）。"""


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

_WORK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,79}$")
_HTML_LIKE_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.I)


def _base(base) -> Path:
    return Path(base).resolve()


def _require_confirm(confirm, action: str) -> None:
    if confirm is not True:
        raise InteractiveError(f"{action}需要显式确认（confirm=True）。", code="confirm-required", status=400)


def _validate_work_id(work_id) -> str:
    text = str(work_id or "").strip()
    if not _WORK_ID_RE.fullmatch(text):
        raise InteractiveError("作品标识不合法。", code="bad-work-id", status=400)
    return text


def _state_dir(base_path: Path) -> Path:
    return state_root(base_path) / "interactive"


def _work_state_dir(base_path: Path, work_id: str) -> Path:
    work_id = _validate_work_id(work_id)
    return _state_dir(base_path) / work_id


def _work_dir(base_path: Path, work_id: str) -> Path:
    return _work_state_dir(base_path, work_id) / "work"


def _public_rel(work_id: str) -> str:
    return f"static/interactive/{work_id}"


def _public_dir(base_path: Path, work_id: str) -> Path:
    work_id = _validate_work_id(work_id)
    target = base_path / "static" / "interactive" / work_id
    root = base_path / "static" / "interactive"
    if not is_within(target, root):
        raise InteractiveError("公开目录越界，已拒绝操作。", code="bad-work-id", status=400)
    return target


def _entry_url(work_id: str, entry: str) -> str:
    return f"/{_public_rel(work_id)}/{quote(str(entry).replace(chr(92), '/'), safe='/')}"


def _remove_tree(path) -> None:
    target = Path(path)
    if not target.exists():
        return

    def _onerror(func, name, exc_info):  # pragma: no cover - 仅 Windows 只读文件兜底
        try:
            os.chmod(name, stat.S_IWRITE | stat.S_IREAD)
            func(name)
        except OSError:
            pass

    try:
        shutil.rmtree(target, onerror=_onerror)
    except TypeError:  # pragma: no cover - 未来 Python 移除 onerror 时兜底
        shutil.rmtree(target, ignore_errors=True)
    except OSError:
        shutil.rmtree(target, ignore_errors=True)


def _write_bytes(path, data: bytes):
    """atomic_write_bytes 的 Windows 重试包装：杀毒/同步软件短暂占用目标文件时重试。"""
    last: Exception | None = None
    for attempt in range(6):
        try:
            return atomic_write_bytes(path, data)
        except PermissionError as exc:  # pragma: no cover - 依赖 Windows 文件锁时序
            last = exc
            time.sleep(0.04 * (attempt + 1))
    raise last if last is not None else RuntimeError("atomic write failed")


def _write_json(path, value):
    """atomic_write_json 的 Windows 重试包装（同上）。"""
    last: Exception | None = None
    for attempt in range(6):
        try:
            return atomic_write_json(path, value)
        except PermissionError as exc:  # pragma: no cover - 依赖 Windows 文件锁时序
            last = exc
            time.sleep(0.04 * (attempt + 1))
    raise last if last is not None else RuntimeError("atomic write failed")


def _short(value, limit: int = 80) -> str:
    text = single_line(value, limit + 20)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _display_name(value) -> str:
    raw = str(value or "").replace("\\", "/").rsplit("/", 1)[-1]
    raw = re.sub(r"[\x00-\x1f\x7f]", "", raw).strip()
    if not raw:
        return "work"
    return safe_filename(raw, fallback="work", max_length=160)


def _clean_id(value, fallback: str = "interactive", max_length: int = 64) -> str:
    return safe_slug(value, fallback=fallback, max_length=max_length)


def _unique_work_id(base_path: Path, desired: str) -> str:
    root = _state_dir(base_path)
    candidate = _clean_id(desired)
    if not (root / candidate).exists():
        return candidate
    for index in range(2, 1000):
        tail = f"-{index}"
        candidate = _clean_id(desired, max_length=64 - len(tail)) + tail
        if not (root / candidate).exists():
            return candidate
    raise InteractiveError("无法生成唯一的作品标识，请稍后重试。", code="work-exists", status=409)


def _kind_for(rel: str) -> str:
    return KIND_BY_EXT.get(posixpath.splitext(rel)[1].lower(), "other")


def _load_work(base_path: Path, work_id: str) -> dict:
    work_id = _validate_work_id(work_id)
    raw = read_json(_work_state_dir(base_path, work_id) / "work.json", default=None)
    if not isinstance(raw, dict):
        raise InteractiveError("找不到该交互作品。", code="not-found", status=404)
    work = normalize_work(raw, base=base_path)
    work["id"] = work_id
    return work


def _load_manifest(base_path: Path, work_id: str) -> dict:
    raw = read_json(_work_state_dir(base_path, work_id) / "manifest.json", default=None)
    return raw if isinstance(raw, dict) else {}


def _write_work(base_path: Path, work: dict) -> None:
    work_id = _validate_work_id(work.get("id"))
    work = normalize_work(work, base=base_path)
    work["id"] = work_id
    _write_json(_work_state_dir(base_path, work_id) / "work.json", work)


def _release_dir(state_dir: Path, version: int) -> Path:
    return state_dir / "releases" / f"v{version}"


def _release_meta_path(state_dir: Path, version: int) -> Path:
    return state_dir / "releases" / f"v{version}.json"


def _release_versions(base_path: Path, work_id: str) -> list[int]:
    releases = _work_state_dir(base_path, work_id) / "releases"
    if not releases.is_dir():
        return []
    found: set[int] = set()
    for item in releases.iterdir():
        match = re.fullmatch(r"v(\d+)\.json", item.name)
        if match and item.is_file():
            found.add(int(match.group(1)))
        elif re.fullmatch(r"v(\d+)", item.name) and item.is_dir():
            found.add(int(item.name[1:]))
    return sorted(found)


def _parse_version(value) -> int:
    if isinstance(value, bool) or value is None:
        raise InteractiveError("版本号不合法。", code="bad-version", status=400)
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        text = value.strip().lower()
        if text.startswith("v"):
            text = text[1:]
        if not text.isdigit():
            raise InteractiveError("版本号不合法。", code="bad-version", status=400)
        number = int(text)
    else:
        raise InteractiveError("版本号不合法。", code="bad-version", status=400)
    if number < 1:
        raise InteractiveError("版本号必须为正整数。", code="bad-version", status=400)
    return number


def _rel_url(target_rel: str, from_dir: str) -> str:
    """从 ``from_dir``（work 根内相对目录，空串表示根）到 ``target_rel`` 的相对 URL。"""
    return posixpath.relpath(target_rel, from_dir or ".")


# ---------------------------------------------------------------------------
# base64 拆分
# ---------------------------------------------------------------------------

_DATA_URI_RE = re.compile(
    r"data:(?P<mime>[A-Za-z0-9.+\-]+/[A-Za-z0-9.+\-]+)"
    r"(?P<params>(?:;[A-Za-z0-9.+\-]+=[A-Za-z0-9.+\-]+)*);base64,"
    r"(?P<payload>[A-Za-z0-9+/=\s]+)",
    re.I,
)
#: 只从引号处起匹配整段裸 base64；避免在超长非 base64 串上回溯。
_BARE_B64_RE = re.compile(r"(?P<q>[\"'])(?P<b64>[A-Za-z0-9+/]+={0,2})(?P=q)")
#: ``'data:<mime>;base64,' + expr``（单/双引号前缀；expr 支持属性/下标/无参调用链）。
_DATA_CONCAT_RE = re.compile(
    r"(?P<q>['\"])data:(?P<mime>[A-Za-z0-9.+\-]+/[A-Za-z0-9.+\-]+);base64,(?P=q)"
    r"\s*\+\s*"
    r"(?P<expr>[A-Za-z_$][\w$]*(?:\s*(?:\(\)|\[[^\]\n]{1,80}\]|\.[A-Za-z_$][\w$]*))*)"
)


def _sniff_media_ext(blob: bytes) -> str:
    """按魔数识别可拆分的内嵌二进制类型；无法识别返回空串。"""
    if not blob:
        return ""
    head = blob[:64]
    if head[:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and head[1] in (0xFB, 0xF3, 0xF2, 0xFA)):
        return "mp3"
    if head[:4] == b"RIFF" and len(head) >= 12:
        form = head[8:12]
        if form == b"WAVE":
            return "wav"
        if form == b"WEBP":
            return "webp"
    if head[:4] == b"OggS":
        return "ogg"
    if head[:4] == b"fLaC":
        return "flac"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:3] == b"\xff\xd8\xff":
        return "jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"%PDF":
        return "pdf"
    if head[:4] == b"\x1a\x45\xdf\xa3":  # EBML：webm
        if b"webm" in blob[:64]:
            return "webm"
        return ""
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"M4A ", b"M4B ", b"mp42", b"isom", b"iso2"):
            return "m4a"
    if head[:5] == b"<?xml" or head.lstrip()[:4] == b"<svg":
        probe = blob[:4096].lstrip()
        if probe[:4].lower() == b"<svg" or (probe[:5] == b"<?xml" and b"<svg" in blob[:4096].lower()):
            return "svg"
    return ""


class _AssetSink:
    """收集拆分出的内嵌资源，按入口旁 ``assets/embedded/asset-NN.<ext>`` 分配路径。"""

    def __init__(self, files: dict[str, bytes], entry_dir: str):
        self.files = files
        self.entry_dir = entry_dir or ""
        self.counter = 0
        self.embedded: list[dict] = []
        self.warnings: list[dict] = []
        self.limit_hit = False

    def warn(self, code: str, message: str) -> None:
        key = (code, message)
        for existing in self.warnings:
            if (existing.get("code"), existing.get("message")) == key:
                return
        self.warnings.append({"code": code, "message": message})

    def _alloc(self, ext: str) -> str:
        while True:
            self.counter += 1
            name = f"asset-{self.counter:02d}.{ext}"
            rel = posixpath.join(self.entry_dir, "assets", "embedded", name) if self.entry_dir else f"assets/embedded/{name}"
            if rel not in self.files:
                self.files[rel] = b""
                return rel

    def add(self, blob: bytes, ext: str, *, mime: str, source: str, file_rel: str, kind: str = "") -> str | None:
        if len(self.embedded) >= MAX_EMBEDDED_ASSETS:
            if not self.limit_hit:
                self.limit_hit = True
                self.warn(
                    "embedded-limit",
                    f"内嵌资源超过 {MAX_EMBEDDED_ASSETS} 个，剩余 base64 已原样保留；请拆分作品或减少内嵌资源。",
                )
            return None
        rel = self._alloc(ext)
        self.files[rel] = blob
        self.embedded.append(
            {
                "path": rel,
                "size": len(blob),
                "sha256": sha256_bytes(blob),
                "ext": ext,
                "mime": mime,
                "source": source or kind,
                "file": file_rel,
            }
        )
        return rel


def _split_data_uris(text: str, sink: _AssetSink, file_rel: str, from_dir: str) -> str:
    """拆分 ``data:<mime>;base64,<...>``；替换为相对 ``from_dir`` 的 URL。"""

    def _replace(match: re.Match) -> str:
        payload = match.group("payload")
        clean = re.sub(r"\s+", "", payload)
        if len(clean) < BASE64_SPLIT_THRESHOLD:
            return match.group(0)
        mime = match.group("mime").lower()
        try:
            blob = base64.b64decode(clean, validate=True)
        except (binascii.Error, ValueError):
            sink.warn(
                "embedded-base64-kept",
                f"{file_rel} 中有一段约 {len(clean)} 字符的 data URI base64 无法解码，已原样保留（未破坏内容）。",
            )
            return match.group(0)
        if not blob:
            return match.group(0)
        ext = DATA_URI_EXT.get(mime) or _sniff_media_ext(blob)
        if not ext or f".{ext}" not in ALLOWED_EXTENSIONS:
            sink.warn(
                "embedded-mime-kept",
                f"{file_rel} 中有一段 {mime} 的 data URI（约 {len(clean)} 字符）不属于可拆分静态类型，已原样保留。",
            )
            return match.group(0)
        rel = sink.add(blob, ext, mime=mime, source="data-uri", file_rel=file_rel)
        if rel is None:
            return match.group(0)
        return _rel_url(rel, from_dir)

    return _DATA_URI_RE.sub(_replace, text)


def _split_bare_base64(text: str, sink: _AssetSink, file_rel: str, from_dir: str) -> str:
    """拆分 JS/JSON 字符串里整段裸 base64（按魔数识别媒体类型）。"""

    def _replace(match: re.Match) -> str:
        b64 = match.group("b64")
        if len(b64) < BASE64_SPLIT_THRESHOLD:
            return match.group(0)
        if len(b64) % 4 != 0:
            sink.warn(
                "embedded-base64-kept",
                f"{file_rel} 中有一段约 {len(b64)} 字符的 base64 样式字符串长度不合法，已原样保留。",
            )
            return match.group(0)
        try:
            blob = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            sink.warn(
                "embedded-base64-kept",
                f"{file_rel} 中有一段约 {len(b64)} 字符的 base64 样式字符串无法解码，已原样保留。",
            )
            return match.group(0)
        ext = _sniff_media_ext(blob)
        if not ext:
            sink.warn(
                "embedded-base64-kept",
                f"{file_rel} 中有一段约 {len(b64)} 字符的裸 base64 无法识别为受支持的媒体类型，已原样保留。",
            )
            return match.group(0)
        rel = sink.add(blob, ext, mime="", source="bare-base64", file_rel=file_rel)
        if rel is None:
            return match.group(0)
        return match.group("q") + _rel_url(rel, from_dir) + match.group("q")

    return _BARE_B64_RE.sub(_replace, text)


def _rewrite_resolver_concat(text: str) -> tuple[str, bool]:
    """把 ``'data:<mime>;base64,'+expr`` 改写为 ``__edwardResolveData(expr, 'data:...')``。"""
    used = False

    def _replace(match: re.Match) -> str:
        nonlocal used
        used = True
        expr = match.group("expr").strip()
        return f"__edwardResolveData({expr},'data:{match.group('mime')};base64,')"

    return _DATA_CONCAT_RE.sub(_replace, text), used


_SCRIPT_BLOCK_RE = re.compile(r"(<script\b(?P<attrs>[^>]*)>)(?P<body>.*?)(</script\s*>)", re.S | re.I)
_SCRIPT_TYPE_RE = re.compile(r"""\btype\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_SCRIPT_SRC_RE = re.compile(r"""\bsrc\s*=""", re.I)
_JS_TYPES = {
    "", "module", "text/javascript", "application/javascript", "application/ecmascript",
    "text/ecmascript", "application/x-javascript", "text/jscript", "text/livescript",
}


def _script_kind(attrs_text: str) -> str:
    match = _SCRIPT_TYPE_RE.search(attrs_text or "")
    if not match:
        return "js"
    value = next((group for group in match.groups() if group is not None), "").strip().lower()
    if value in _JS_TYPES:
        return "js"
    if "json" in value:
        return "json"
    return "other"


def _process_html(text: str, sink: _AssetSink, file_rel: str, entry_dir: str) -> tuple[str, bool]:
    """处理一份 HTML：先拆 data URI，再处理内联 JS/JSON 的裸 base64 与 resolver 拼接。"""
    text = _split_data_uris(text, sink, file_rel, entry_dir)
    resolver_used = False

    def _replace_script(match: re.Match) -> str:
        nonlocal resolver_used
        attrs = match.group("attrs") or ""
        body = match.group("body") or ""
        if not body.strip() or _SCRIPT_SRC_RE.search(attrs):
            return match.group(0)
        kind = _script_kind(attrs)
        if kind == "json":
            new_body = _split_bare_base64(body, sink, file_rel, entry_dir)
        elif kind == "js":
            new_body = _split_bare_base64(body, sink, file_rel, entry_dir)
            new_body, used = _rewrite_resolver_concat(new_body)
            resolver_used = resolver_used or used
        else:
            return match.group(0)
        return match.group(1) + new_body + match.group(4)

    text = _SCRIPT_BLOCK_RE.sub(_replace_script, text)
    return text, resolver_used


def _process_js(text: str, sink: _AssetSink, file_rel: str, entry_dir: str) -> tuple[str, bool]:
    text = _split_data_uris(text, sink, file_rel, entry_dir)
    text = _split_bare_base64(text, sink, file_rel, entry_dir)
    return _rewrite_resolver_concat(text)


def _process_json(text: str, sink: _AssetSink, file_rel: str, entry_dir: str) -> str:
    text = _split_data_uris(text, sink, file_rel, entry_dir)
    return _split_bare_base64(text, sink, file_rel, entry_dir)


def _process_css(text: str, sink: _AssetSink, file_rel: str) -> str:
    return _split_data_uris(text, sink, file_rel, posixpath.dirname(file_rel))


def _inject_sandbox(text: str, resolver_needed: bool) -> str:
    """在 head 最前（保留已有 charset 声明在前 1024 字节内）注入 CSP / referrer / form shim / resolver。"""
    parts = [CSP_META, REFERRER_META, f"<script>{FORM_SHIM_JS}</script>"]
    if resolver_needed and "window.__edwardResolveData=function" not in text:
        parts.append(f"<script>{RESOLVER_JS}</script>")
    injection = "\n".join(parts) + "\n"
    head = re.search(r"<head\b[^>]*>", text, re.I)
    if head:
        pos = head.end()
        charset = re.match(r"\s*<meta\b[^>]*\bcharset\s*=[^>]*>", text[pos:], re.I)
        if charset:
            pos += charset.end()
        return text[:pos] + "\n" + injection + text[pos:]
    html_tag = re.search(r"<html\b[^>]*>", text, re.I)
    if html_tag:
        pos = html_tag.end()
        return text[:pos] + "\n<head>\n" + injection + "</head>" + text[pos:]
    doctype = re.match(r"\s*<!doctype[^>]*>", text, re.I)
    if doctype:
        pos = doctype.end()
        return text[:pos] + "\n<head>\n" + injection + "</head>" + text[pos:]
    return "<head>\n" + injection + "</head>\n" + text


_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title\s*>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def _extract_title(html_text: str) -> str:
    match = _TITLE_RE.search(html_text or "")
    if not match:
        return ""
    value = html_lib.unescape(_TAG_RE.sub(" ", match.group(1)))
    return single_line(value, 200)


# ---------------------------------------------------------------------------
# ZIP 安全解析
# ---------------------------------------------------------------------------

def _has_aes_extra(info: zipfile.ZipInfo) -> bool:
    extra = info.extra or b""
    index = 0
    while index + 4 <= len(extra):
        header_id = int.from_bytes(extra[index:index + 2], "little")
        size = int.from_bytes(extra[index + 2:index + 4], "little")
        if header_id == 0x9901:  # WinZip AES
            return True
        index += 4 + size
    return False


def _read_zip(data: bytes) -> tuple[dict[str, bytes], list[dict]]:
    """安全读取资源 ZIP；任何不安全/不合规条目都抛 InteractiveError。"""
    if len(data) > MAX_ARCHIVE_BYTES:
        raise InteractiveError(
            f"ZIP 文件过大（{human_size(len(data))}），上限 {human_size(MAX_ARCHIVE_BYTES)}。",
            code="source-too-large",
            status=413,
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise InteractiveError("ZIP 文件损坏或不是有效的 ZIP 压缩包。", code="zip-invalid", status=400) from exc

    with archive:
        infos = archive.infolist()
        if not infos:
            raise InteractiveError("ZIP 是空的，没有可导入的文件。", code="zip-invalid", status=400)
        if len(infos) > MAX_ARCHIVE_FILES:
            raise InteractiveError(
                f"ZIP 条目数过多（{len(infos)}），上限 {MAX_ARCHIVE_FILES} 个。",
                code="zip-too-many-entries",
                status=400,
            )

        seen: dict[str, str] = {}
        entries: list[tuple[zipfile.ZipInfo, str]] = []
        declared_total = 0
        compressed_total = 0

        for info in infos:
            raw_name = info.filename or ""
            shown = _short(raw_name, 60)
            if (info.flag_bits & 0x1) or info.compress_type == 99 or _has_aes_extra(info):
                raise InteractiveError(f"ZIP 包含加密条目：{shown}；不支持加密 ZIP，请先解压后重新打包。", code="zip-encrypted", status=400)
            mode = (info.external_attr >> 16) & 0xFFFF
            file_type = mode & 0o170000
            if file_type == stat.S_IFLNK:
                raise InteractiveError(f"ZIP 包含符号链接条目：{shown}；符号链接一律拒绝。", code="zip-symlink", status=400)
            if file_type and file_type not in (stat.S_IFREG, stat.S_IFDIR):
                raise InteractiveError(f"ZIP 包含特殊文件条目：{shown}；只允许普通文件与目录。", code="zip-special-entry", status=400)
            is_dir = raw_name.replace("\\", "/").endswith("/") or file_type == stat.S_IFDIR
            try:
                normalized = safe_relpath(raw_name)
            except CreationError as exc:
                raise InteractiveError(
                    f"ZIP 包含不安全的路径：{shown}（{exc.message}）", code=exc.code or "bad-path", status=400
                ) from exc
            rel = normalized.as_posix()
            key = rel.casefold()
            if is_dir:
                if key in seen and not seen[key].endswith("/"):
                    raise InteractiveError(f"ZIP 中文件与目录冲突：{_short(rel, 60)}", code="zip-path-conflict", status=400)
                seen[key] = rel + "/"
                continue
            if key in seen:
                raise InteractiveError(f"ZIP 包含重复条目：{_short(rel, 60)}（含大小写折叠重复）。", code="zip-duplicate-entry", status=400)
            seen[key] = rel
            entries.append((info, rel))
            declared = max(0, int(info.file_size or 0))
            compressed = max(0, int(info.compress_size or 0))
            declared_total += declared
            compressed_total += compressed
            if declared > MAX_IMPORT_BYTES:
                raise InteractiveError(
                    f"ZIP 单文件过大：{_short(rel, 60)}（声明 {human_size(declared)}），上限 {human_size(MAX_IMPORT_BYTES)}。",
                    code="zip-entry-too-large",
                    status=413,
                )

        if not entries:
            raise InteractiveError("ZIP 中没有可用的静态资源文件。", code="zip-invalid", status=400)
        if declared_total > MAX_ARCHIVE_UNCOMPRESSED:
            raise InteractiveError(
                f"ZIP 解压后总大小过大（声明 {human_size(declared_total)}），上限 {human_size(MAX_ARCHIVE_UNCOMPRESSED)}；疑似 zip bomb。",
                code="zip-bomb",
                status=400,
            )
        if declared_total > ZIP_BOMB_FLOOR:
            ratio = declared_total / compressed_total if compressed_total > 0 else float("inf")
            if ratio > MAX_ARCHIVE_RATIO:
                raise InteractiveError(
                    f"ZIP 压缩比异常（约 {ratio:.0f}:1，上限 {MAX_ARCHIVE_RATIO:.0f}:1）；疑似 zip bomb，已拒绝。",
                    code="zip-bomb",
                    status=400,
                )

        # 文件与目录前缀冲突：文件 a 与 a/b 不能共存。
        prefix_set: set[str] = set()
        for _, rel in entries:
            parts = rel.split("/")
            for index in range(1, len(parts)):
                prefix_set.add("/".join(parts[:index]).casefold())
        for _, rel in entries:
            if rel.casefold() in prefix_set:
                raise InteractiveError(f"ZIP 中文件与目录冲突：{_short(rel, 60)}", code="zip-path-conflict", status=400)

        # 静态 Web 资源白名单；可执行/服务端脚本一律拒绝。
        disallowed = [rel for _, rel in entries if posixpath.splitext(rel)[1].lower() not in ALLOWED_EXTENSIONS]
        if disallowed:
            listed = "、".join(_short(item, 50) for item in disallowed[:6])
            more = "…" if len(disallowed) > 6 else ""
            raise InteractiveError(
                f"ZIP 包含不允许的文件类型：{listed}{more}。只允许静态 Web 资源"
                "（html/htm/css/js/mjs/json/txt/md/xml/svg/png/jpg/jpeg/gif/webp/avif/"
                "mp3/m4a/aac/ogg/oga/opus/wav/flac/mp4/webm/woff/woff2/ttf/otf/vtt/map）；"
                "可执行文件与服务端脚本一律拒绝。",
                code="disallowed-file-type",
                status=400,
            )

        files: dict[str, bytes] = {}
        source_files: list[dict] = []
        actual_total = 0
        for info, rel in entries:
            shown = _short(rel, 60)
            chunks: list[bytes] = []
            size = 0
            try:
                with archive.open(info, "r") as handle:
                    while True:
                        chunk = handle.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        actual_total += len(chunk)
                        if size > MAX_IMPORT_BYTES:
                            raise InteractiveError(
                                f"ZIP 条目解压后过大：{shown}，上限 {human_size(MAX_IMPORT_BYTES)}。",
                                code="zip-entry-too-large",
                                status=413,
                            )
                        if actual_total > MAX_ARCHIVE_UNCOMPRESSED:
                            raise InteractiveError(
                                f"ZIP 实际解压总量超过上限 {human_size(MAX_ARCHIVE_UNCOMPRESSED)}；疑似 zip bomb，已中止。",
                                code="zip-bomb",
                                status=400,
                            )
                        chunks.append(chunk)
            except InteractiveError:
                raise
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, ValueError, EOFError) as exc:
                raise InteractiveError(f"读取 ZIP 条目失败：{shown}（{_short(exc, 80)}）", code="zip-corrupt", status=400) from exc
            if size != int(info.file_size or 0):
                raise InteractiveError(f"ZIP 条目大小与声明不一致：{shown}", code="zip-corrupt", status=400)
            blob = b"".join(chunks)
            files[rel] = blob
            source_files.append({"path": rel, "size": len(blob), "sha256": sha256_bytes(blob)})

    return files, source_files


def _locate_entry(files: dict[str, bytes]) -> tuple[str, list[dict]]:
    """定位入口：根 index.html → 单层目录 index.html → 唯一/首个 HTML（记录 warning）。"""
    warnings: list[dict] = []
    htmls = sorted(
        path for path in files
        if posixpath.splitext(path)[1].lower() in HTML_EXTENSIONS
    )
    if not htmls:
        raise InteractiveError("ZIP 中没有 HTML 入口文件（需要 index.html 或至少一个 .html/.htm）。", code="missing-entry", status=400)
    if "index.html" in files:
        return "index.html", warnings
    single_level = sorted(path for path in htmls if path.count("/") == 1 and posixpath.basename(path) == "index.html")
    if single_level:
        entry = single_level[0]
        if len(single_level) > 1:
            warnings.append(
                {"code": "entry-guessed", "message": f"ZIP 中有多个单层目录 index.html，已使用首个：{entry}。"}
            )
        return entry, warnings
    if len(htmls) == 1:
        entry = htmls[0]
        warnings.append(
            {"code": "entry-guessed", "message": f"ZIP 中未找到 index.html，已使用唯一的 HTML 作为入口：{entry}。"}
        )
        return entry, warnings
    entry = sorted(htmls, key=lambda path: (path.count("/"), path))[0]
    warnings.append(
        {"code": "entry-guessed", "message": f"ZIP 中未找到 index.html 且有多个 HTML，已使用首个作为入口：{entry}。"}
    )
    return entry, warnings


# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------

def _detect_format(filename: str, data: bytes) -> str:
    ext = posixpath.splitext(_display_name(filename))[1].lower()
    if ext in EXECUTABLE_EXTENSIONS:
        raise InteractiveError(
            f"不支持的文件类型：{ext}（可执行文件或服务端脚本不允许导入）。", code="disallowed-file-type", status=400
        )
    if ext == ".zip":
        return "zip"
    if ext in HTML_EXTENSIONS:
        return "html"
    if data[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        return "zip"
    if _HTML_LIKE_RE.match(data[:4096].decode("utf-8", errors="ignore")):
        return "html"
    raise InteractiveError(
        "仅支持单个 HTML 文件（.html/.htm）或资源 ZIP（.zip）。", code="bad-source", status=400
    )


def _decode_utf8(blob: bytes, label: str) -> str:
    try:
        return blob.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InteractiveError(f"{label} 不是 UTF-8 文本，无法安全处理；请转换为 UTF-8 后重试。", code="bad-encoding", status=400) from exc


def import_source(
    base,
    *,
    filename,
    data: bytes,
    source_name="",
    title="",
    title_en="",
    summary="",
    summary_en="",
    category="interactive",
    tags=None,
    date="",
    cover="",
    license="",
    credits="",
    work_id="",
    metadata=None,
) -> dict:
    """导入单 HTML 或资源 ZIP，只写 ``state/interactive/<id>/``。

    返回 ``{"work": normalized_work, "report": preflight_report, "assets": [...]}``；
    不写 ``static/``、``works.json``、``state/works/``。
    """
    base_path = _base(base)
    if not isinstance(data, (bytes, bytearray)):
        raise InteractiveError("导入内容必须是字节数据。", code="bad-source", status=400)
    data = bytes(data)
    if not data:
        raise InteractiveError("导入内容为空。", code="bad-source", status=400)
    if len(data) > MAX_IMPORT_BYTES:
        raise InteractiveError(
            f"导入文件过大（{human_size(len(data))}），上限 {human_size(MAX_IMPORT_BYTES)}。",
            code="source-too-large",
            status=413,
        )
    safe_name = _display_name(source_name or filename or "work")
    fmt = _detect_format(filename or safe_name, data)
    meta = dict(metadata) if isinstance(metadata, dict) else {}

    warnings: list[dict] = []
    source_files: list[dict] = []
    resolver_used = False
    entry = "index.html"
    entry_dir = ""

    if fmt == "html":
        text = _decode_utf8(data, "HTML 文件")
        files: dict[str, bytes] = {"index.html": text.encode("utf-8")}
        entry = "index.html"
        entry_dir = ""
        sink = _AssetSink(files, entry_dir)
        processed, used = _process_html(text, sink, "index.html", entry_dir)
        resolver_used = resolver_used or used
        files["index.html"] = processed.encode("utf-8")
        source_files = [{"path": "index.html", "size": len(data), "sha256": sha256_bytes(data)}]
    else:
        files, source_files = _read_zip(data)
        entry, entry_warnings = _locate_entry(files)
        warnings.extend(entry_warnings)
        entry_dir = posixpath.dirname(entry)
        sink = _AssetSink(files, entry_dir)
        order = [entry] + [path for path in sorted(files) if path != entry]
        for rel in order:
            ext = posixpath.splitext(rel)[1].lower()
            if ext not in PROCESS_EXTENSIONS:
                continue
            text = _decode_utf8(files[rel], f"文件 {rel} ")
            if ext in HTML_EXTENSIONS:
                processed, used = _process_html(text, sink, rel, entry_dir)
                resolver_used = resolver_used or used
            elif ext == ".css":
                processed = _process_css(text, sink, rel)
            elif ext in JS_EXTENSIONS:
                processed, used = _process_js(text, sink, rel, entry_dir)
                resolver_used = resolver_used or used
            elif ext == ".json":
                processed = _process_json(text, sink, rel, entry_dir)
            else:  # pragma: no cover - PROCESS_EXTENSIONS 已穷举
                continue
            files[rel] = processed.encode("utf-8")

    warnings.extend(sink.warnings)

    # 所有 HTML 页面都注入 CSP/referrer（入口必含）；resolver 仅在需要时注入。
    for rel in sorted(files):
        if posixpath.splitext(rel)[1].lower() not in HTML_EXTENSIONS:
            continue
        text = files[rel].decode("utf-8")
        text = _inject_sandbox(text, resolver_used)
        files[rel] = text.encode("utf-8")

    entry_text = files[entry].decode("utf-8")
    entry_title = _extract_title(entry_text)
    stem = posixpath.splitext(safe_name)[0] or "interactive"

    def pick(name: str, explicit):
        if explicit not in ("", None, []):
            return explicit
        return meta.get(name, explicit)

    title_value = single_line(pick("title", title), 200) or entry_title or single_line(stem, 200) or "交互作品"
    date_value = pick("date", date) or today_iso()
    processed_bytes = sum(len(blob) for blob in files.values())
    asset_count = len(files)

    if work_id:
        final_id = _clean_id(work_id)
        if (_state_dir(base_path) / final_id).exists():
            raise InteractiveError(f"作品标识已存在：{final_id}", code="work-exists", status=409)
    else:
        final_id = _unique_work_id(base_path, _clean_id(title_value or stem or "interactive", fallback="interactive", max_length=48))

    stamp = now_iso()
    raw: dict = {
        "id": final_id,
        "kind": "interactive",
        "title": title_value,
        "title_en": pick("title_en", title_en),
        "summary": pick("summary", summary),
        "summary_en": pick("summary_en", summary_en),
        "category": pick("category", category) or "interactive",
        "tags": pick("tags", tags),
        "date": date_value,
        "cover": pick("cover", cover),
        "license": pick("license", license),
        "credits": pick("credits", credits),
        "status": "draft",
        "visibility": "private",
        "interactive": {
            "entry": entry,
            "width": 0,
            "height": 0,
            "allow_downloads": False,
            "sandbox": IFRAME_SANDBOX,
            "version": 0,
            "source_format": fmt,
            "source_bytes": len(data),
            "processed_bytes": processed_bytes,
            "asset_count": asset_count,
            "entry_title": entry_title,
        },
        "created_at": stamp,
        "updated_at": stamp,
    }
    for key in ("subtitle", "subtitle_en", "description", "description_en", "series", "series_order",
                "language", "author", "version_note", "release_note"):
        if key in meta and raw.get(key) in (None, ""):
            raw[key] = meta[key]
    for key in EDITABLE_INTERACTIVE:
        if key in meta:
            raw["interactive"][key] = meta[key]
    work = normalize_work(raw, base=base_path)
    work["id"] = final_id

    manifest = {
        "work_id": final_id,
        "source_name": safe_name,
        "source_hash": sha256_bytes(data),
        "source_bytes": len(data),
        "source_format": fmt,
        "imported_at": stamp,
        "entry": entry,
        "entry_dir": entry_dir,
        "source_files": source_files,
        "embedded": list(sink.embedded),
        "processing": {
            "entry": entry,
            "resolver_injected": bool(resolver_used),
            "base64_threshold": BASE64_SPLIT_THRESHOLD,
            "embedded_count": len(sink.embedded),
            "embedded_bytes": sum(int(item.get("size") or 0) for item in sink.embedded),
            "warnings": warnings,
            "processed_bytes": processed_bytes,
            "asset_count": asset_count,
            "entry_title": entry_title,
        },
    }

    state_dir = _work_state_dir(base_path, final_id)
    work_dir = state_dir / "work"
    try:
        ensure_dir(work_dir)
        for rel in sorted(files):
            target = work_dir.joinpath(*rel.split("/"))
            if not is_within(target, work_dir):
                raise InteractiveError(f"资源路径越界：{_short(rel, 60)}", code="path-traversal", status=400)
            _write_bytes(target, files[rel])
        _write_json(state_dir / "manifest.json", manifest)
        _write_json(state_dir / "work.json", work)
    except Exception:
        _remove_tree(state_dir)
        raise

    report = preflight(base_path, final_id)
    return {"work": work, "report": report, "assets": report["assets"]}


# ---------------------------------------------------------------------------
# 读取 / 列表 / 元数据 / 预览
# ---------------------------------------------------------------------------

def list_works(base) -> list[dict]:
    """列出所有已导入的交互作品：``[{"work": ..., "processed_bytes": ...}]``。"""
    base_path = _base(base)
    root = _state_dir(base_path)
    if not root.is_dir():
        return []
    items: list[dict] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or not _WORK_ID_RE.fullmatch(child.name):
            continue
        raw = read_json(child / "work.json", default=None)
        if not isinstance(raw, dict):
            continue
        try:
            work = normalize_work(raw, base=base_path)
            work["id"] = child.name
        except Exception:  # pragma: no cover - 损坏记录跳过，不影响其余作品
            continue
        work_dir = child / "work"
        processed_bytes = 0
        if work_dir.is_dir():
            for path in common.list_files(work_dir):
                try:
                    processed_bytes += path.stat().st_size
                except OSError:
                    pass
        else:
            processed_bytes = int((work.get("interactive") or {}).get("processed_bytes") or 0)
        items.append(
            {
                "work": work,
                "processed_bytes": processed_bytes,
                "total_bytes": processed_bytes,
                "current_version": int((work.get("interactive") or {}).get("version") or 0),
                "released": bool(_release_versions(base_path, child.name)),
            }
        )
    items.sort(key=lambda item: (str(item["work"].get("updated_at") or ""), str(item["work"].get("id") or "")), reverse=True)
    return items


def get_work(base, work_id) -> dict:
    """返回 ``{"work", "report", "assets", "releases"}``。"""
    base_path = _base(base)
    work_id = _validate_work_id(work_id)
    work = _load_work(base_path, work_id)
    report = preflight(base_path, work_id)
    return {
        "work": work,
        "report": report,
        "assets": report["assets"],
        "releases": list_releases(base_path, work_id),
    }


def update_metadata(base, work_id, metadata: dict) -> dict:
    """更新作品元数据（白名单字段）；不改变入口、资源版本号与公开状态。返回 work。"""
    base_path = _base(base)
    work_id = _validate_work_id(work_id)
    work = _load_work(base_path, work_id)
    if not isinstance(metadata, dict):
        raise InteractiveError("元数据必须是对象。", code="bad-metadata", status=400)
    changed = False
    interactive = dict(work.get("interactive") or {})
    for key in EDITABLE_METADATA:
        if key in metadata:
            work[key] = metadata[key]
            changed = True
    for key in EDITABLE_INTERACTIVE:
        if key in metadata:
            interactive[key] = metadata[key]
            changed = True
    if not changed:
        return work
    interactive.setdefault("entry", "index.html")
    interactive.setdefault("sandbox", IFRAME_SANDBOX)
    work["interactive"] = interactive
    work["updated_at"] = now_iso_precise()
    work["updated"] = today_iso()
    _write_work(base_path, work)
    return _load_work(base_path, work_id)


def preview_dir(base, work_id) -> Path:
    """返回作品 ``work/`` 预览根目录（必须已存在）。"""
    base_path = _base(base)
    work_id = _validate_work_id(work_id)
    _load_work(base_path, work_id)
    work_dir = _work_dir(base_path, work_id)
    if not work_dir.is_dir():
        raise InteractiveError("该交互作品没有可预览的工作目录。", code="not-found", status=404)
    return work_dir.resolve()


def preview_file(base, work_id, relpath: str) -> Path:
    """仅返回 ``work/`` 内已存在的普通文件；越界/不存在/目录/符号链接一律抛错。"""
    base_path = _base(base)
    work_id = _validate_work_id(work_id)
    _load_work(base_path, work_id)
    try:
        rel = safe_relpath(relpath)
    except CreationError as exc:
        raise InteractiveError(f"预览路径不合法：{exc.message}", code=exc.code or "bad-path", status=400) from exc
    work_dir = _work_dir(base_path, work_id).resolve()
    candidate = work_dir.joinpath(*rel.parts)
    if not is_within(candidate, work_dir):
        raise InteractiveError("预览路径越界，已拒绝。", code="path-traversal", status=400)
    if candidate.is_symlink() or not candidate.is_file():
        raise InteractiveError("预览文件不存在。", code="not-found", status=404)
    return candidate.resolve()


# ---------------------------------------------------------------------------
# 预检
# ---------------------------------------------------------------------------

RESOURCE_ATTRS = {
    "script": ("src",),
    "img": ("src", "srcset"),
    "audio": ("src",),
    "video": ("src", "poster"),
    "source": ("src", "srcset"),
    "track": ("src",),
    "iframe": ("src",),
    "frame": ("src",),
    "embed": ("src",),
    "object": ("data",),
    "input": ("src",),
    "link": ("href",),
    "image": ("href", "xlink:href"),
    "use": ("href", "xlink:href"),
    "feimage": ("href", "xlink:href"),
}

_SKIP_SCHEMES = {"data", "blob", "about", "javascript", "mailto", "tel", "sms", "cid", "magnet"}
_LINK_SCHEMES = {"http", "https", "ws", "wss"}
_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.\-]*):", re.I)
_DRIVE_RE = re.compile(r"^[a-z]:[\\/]", re.I)

_CSS_URL_RE = re.compile(r"url\(\s*(?P<q>['\"]?)(?P<url>[^)'\"]*?)(?P=q)\s*\)", re.I)
_CSS_IMPORT_RE = re.compile(r"@import\s+(?:url\(\s*)?(?P<q>['\"])(?P<url>[^'\"]+)(?P=q)", re.I)

_JS_EXTERNAL_PATTERNS = (
    ("fetch", re.compile(r"""\bfetch\s*\(\s*(?P<q>['"`])(?P<url>(?:https?:|wss?:)?//[^'"`\s)]+)""", re.I)),
    (
        "XMLHttpRequest",
        re.compile(
            r"""\.open\s*\(\s*(?P<q>['"])(?:GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)(?P=q)\s*,\s*(?P<q2>['"`])(?P<url>(?:https?:|wss?:)?//[^'"`\s)]+)""",
            re.I,
        ),
    ),
    ("WebSocket", re.compile(r"""\bnew\s+WebSocket\s*\(\s*(?P<q>['"`])(?P<url>(?:wss?:)?//[^'"`\s)]+)""", re.I)),
    ("sendBeacon", re.compile(r"""\bsendBeacon\s*\(\s*(?P<q>['"`])(?P<url>(?:https?:)?//[^'"`\s)]+)""", re.I)),
    ("EventSource", re.compile(r"""\bnew\s+EventSource\s*\(\s*(?P<q>['"`])(?P<url>(?:https?:)?//[^'"`\s)]+)""", re.I)),
    ("new Audio/Image/Worker", re.compile(r"""\bnew\s+(?:Audio|Image|Worker)\s*\(\s*(?P<q>['"`])(?P<url>(?:https?:)?//[^'"`\s)]+)""", re.I)),
    ("src", re.compile(r"""\.src\s*=\s*(?P<q>['"`])(?P<url>(?:https?:)?//[^'"`\s)]+)""", re.I)),
    ("importScripts", re.compile(r"""\bimportScripts\s*\(\s*(?P<q>['"`])(?P<url>(?:https?:)?//[^'"`\s)]+)""", re.I)),
)

_TRACKING_PATTERNS = (
    ("gtag", re.compile(r"\bgtag\b")),
    ("analytics", re.compile(r"\banalytics\b")),
    ("sendBeacon", re.compile(r"\bsendBeacon\b")),
    ("document.cookie", re.compile(r"\bdocument\s*\.\s*cookie\b")),
    ("localStorage", re.compile(r"\blocalStorage\b")),
    ("sessionStorage", re.compile(r"\bsessionStorage\b")),
    ("indexedDB", re.compile(r"\bindexedDB\b")),
    (
        "window.parent/window.top/opener",
        re.compile(r"\b(?:window|self|globalThis)\s*\.\s*(?:parent|top|opener)\b(?!\s*\.\s*postMessage\b)"),
    ),
    (
        "parent/top/opener",
        re.compile(r"(?<![\w$.])(?:parent|top|opener)\s*\.\s*(?!postMessage\b)[A-Za-z_$]"),
    ),
)

_REL_STRING_RE = re.compile(
    r"""(?P<q>["'])(?P<path>(?:\.{1,2}/)*[A-Za-z0-9_\-][A-Za-z0-9_\-./%]{0,180}\."""
    r"""(?:mp3|m4a|aac|ogg|oga|opus|wav|flac|mp4|webm|png|jpe?g|gif|webp|avif|svg|json|js|mjs|css|html|htm|woff2?|ttf|otf|vtt|map|xml|txt|md))(?P=q)""",
    re.I,
)


class _HTMLCollector(HTMLParser):
    """收集标签/属性、内联 script 与 style 文本（注释自动忽略）。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, list[tuple[str, str | None]]]] = []
        self.scripts: list[tuple[dict[str, str], str]] = []
        self.styles: list[str] = []
        self._mode: str | None = None
        self._buffer: list[str] = []
        self._script_attrs: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        self.tags.append((tag, list(attrs)))
        if tag == "script":
            self._mode = "script"
            self._buffer = []
            self._script_attrs = {str(name or "").lower(): (value or "") for name, value in attrs}
        elif tag == "style":
            self._mode = "style"
            self._buffer = []

    def handle_startendtag(self, tag, attrs):
        self.tags.append(((tag or "").lower(), list(attrs)))

    def handle_data(self, data):
        if self._mode:
            self._buffer.append(data)

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        if self._mode == "script" and tag == "script":
            self.scripts.append((self._script_attrs, "".join(self._buffer)))
            self._mode = None
            self._buffer = []
        elif self._mode == "style" and tag == "style":
            self.styles.append("".join(self._buffer))
            self._mode = None
            self._buffer = []

    def close(self):
        super().close()
        if self._mode == "script":
            self.scripts.append((self._script_attrs, "".join(self._buffer)))
        elif self._mode == "style":
            self.styles.append("".join(self._buffer))
        self._mode = None
        self._buffer = []


class _Scanner:
    """预检扫描器：收集外链、追踪、缺失资源与引用关系。"""

    def __init__(self, entry: str, entry_dir: str, files: set[str]):
        self.entry = entry
        self.entry_dir = entry_dir
        self.files = files
        self.issues: list[dict] = []
        self._seen_issues: set[tuple[str, str, str]] = set()
        self.external_urls: list[str] = []
        self.external_links: list[str] = []
        self.edges: dict[str, set[str]] = {}      # target -> 引用它的文件
        self.forward: dict[str, set[str]] = {}    # 引用文件 -> 它引用的目标
        self._root_warned: set[tuple[str, str]] = set()

    # -- 记录 -------------------------------------------------------------
    def issue(self, level: str, code: str, message: str) -> None:
        key = (level, code, message)
        if key in self._seen_issues:
            return
        self._seen_issues.add(key)
        self.issues.append({"level": level, "code": code, "message": message})

    def add_edge(self, target: str, ref: str) -> None:
        self.edges.setdefault(target, set()).add(ref)
        self.forward.setdefault(ref, set()).add(target)

    # -- URL 分类 ---------------------------------------------------------
    def _classify(self, rel: str, raw_url, *, link: bool = False):
        url = html_lib.unescape(str(raw_url or "")).strip()
        if not url:
            return ("skip", "")
        if url.startswith("#"):
            return ("skip", "")
        low = url.lower()
        if low.startswith("//"):
            return ("external", url)
        if _DRIVE_RE.match(url):
            return ("bad", "不允许盘符路径")
        scheme_match = _SCHEME_RE.match(low)
        if scheme_match:
            scheme = scheme_match.group(1)
            if scheme in _LINK_SCHEMES:
                return ("external", url)
            if scheme in _SKIP_SCHEMES:
                return ("skip", "")
            if scheme == "file":
                return ("bad", "不允许 file: 本地文件引用")
            if link:
                return ("skip", "")
            return ("external", url)
        clean = url.split("#", 1)[0].split("?", 1)[0]
        clean = unquote(clean)
        if not clean:
            return ("skip", "")
        clean = clean.replace("\\", "/")
        if clean.startswith("/"):
            target = posixpath.normpath(clean.lstrip("/"))
            if target == ".." or target.startswith("../"):
                return ("bad", "路径越界")
            return ("root", target)
        target = posixpath.normpath(posixpath.join(posixpath.dirname(rel), clean))
        if target in ("", "."):
            return ("skip", "")
        if target == ".." or target.startswith("../"):
            return ("bad", "路径越界")
        return ("local", target)

    def _handle_ref(self, rel: str, raw_url, *, link: bool = False) -> None:
        verdict, value = self._classify(rel, raw_url, link=link)
        if verdict == "external":
            if link:
                if value not in self.external_links:
                    self.external_links.append(value)
                self.issue("info", "external-link", f"{rel} 中的外部超链接（不会自动请求，仅提示）：{_short(value, 160)}")
            else:
                if value not in self.external_urls:
                    self.external_urls.append(value)
                self.issue(
                    "error",
                    "external-request",
                    f"{rel} 会自动请求外部资源：{_short(value, 160)}；沙箱 CSP 会阻止，请改为本地资源。",
                )
        elif verdict == "bad":
            self.issue("error", "path-traversal", f"{rel} 引用了不安全的路径（{value}）：{_short(raw_url, 120)}")
        elif verdict == "root":
            key = (rel, str(raw_url))
            if key not in self._root_warned:
                self._root_warned.add(key)
                self.issue(
                    "warn",
                    "root-relative-url",
                    f"{rel} 使用以 / 开头的站内绝对路径：{_short(raw_url, 120)}；作品发布在 /static/interactive/<id>/ 子路径下，建议改用相对路径。",
                )
        elif verdict == "local":
            if value not in self.files:
                self.issue("error", "missing-resource", f"{rel} 引用的本地资源不存在：{_short(value, 160)}")
            else:
                self.add_edge(value, rel)

    # -- CSS --------------------------------------------------------------
    def scan_css(self, rel: str, css: str) -> None:
        if not css:
            return
        seen: set[str] = set()
        for regex in (_CSS_URL_RE, _CSS_IMPORT_RE):
            for match in regex.finditer(css):
                url = (match.group("url") or "").strip()
                if not url or url in seen:
                    continue
                seen.add(url)
                low = url.lower()
                if low.startswith("var(") or low.startswith("#"):
                    continue
                self._handle_ref(rel, url)

    # -- JS / JSON --------------------------------------------------------
    def _scan_relative_strings(self, rel: str, code: str) -> None:
        for match in _REL_STRING_RE.finditer(code):
            path = match.group("path")
            low = path.lower()
            if "://" in path or low.startswith("data:") or low.startswith("blob:"):
                continue
            target = posixpath.normpath(posixpath.join(self.entry_dir, path.replace("\\", "/")))
            if target in ("", "."):
                continue
            if target == ".." or target.startswith("../"):
                self.issue("error", "path-traversal", f"{rel} 中 JS/JSON 引用的路径越界：{_short(path, 120)}")
                continue
            if target not in self.files:
                self.issue("error", "missing-resource", f"{rel} 中 JS/JSON 引用的本地资源不存在：{_short(target, 160)}")
            else:
                self.add_edge(target, rel)

    def scan_js(self, rel: str, code: str) -> None:
        if not code:
            return
        for _label, regex in _JS_EXTERNAL_PATTERNS:
            for match in regex.finditer(code):
                url = match.group("url")
                if url and url not in self.external_urls:
                    self._handle_ref(rel, url)
        for label, regex in _TRACKING_PATTERNS:
            if regex.search(code):
                self.issue(
                    "warn",
                    "tracking-or-storage",
                    f"{rel} 中检测到 {label} 访问；沙箱会阻止或限制该行为，请确认作品不依赖它。",
                )
        self._scan_relative_strings(rel, code)

    def scan_json(self, rel: str, text: str) -> None:
        if not text:
            return
        self._scan_relative_strings(rel, text)

    # -- HTML -------------------------------------------------------------
    def scan_html(self, rel: str, text: str) -> None:
        collector = _HTMLCollector()
        try:
            collector.feed(text)
            collector.close()
        except Exception:  # pragma: no cover - HTMLParser 极宽容，兜底避免预检崩溃
            pass
        for tag, attrs_list in collector.tags:
            attrs: dict[str, str] = {}
            for name, value in attrs_list:
                name = str(name or "").lower()
                if not name or name == "xmlns" or name.startswith("xmlns:"):
                    continue
                attrs[name] = value or ""
            if tag in ("a", "area") and "href" in attrs:
                self._handle_ref(rel, attrs["href"], link=True)
            if tag == "base" and "href" in attrs:
                self.issue("warn", "base-blocked", f"{rel} 使用了 <base>；沙箱 CSP 的 base-uri 'none' 会忽略它。")
            if tag == "iframe":
                self.issue("warn", "iframe-blocked", f"{rel} 使用了 <iframe>；沙箱 CSP 的 frame-src 'none' 会阻止加载。")
            if tag in ("object", "embed"):
                self.issue("warn", "object-blocked", f"{rel} 使用了 <{tag}>；沙箱 CSP 的 object-src 'none' 会阻止加载。")
            for attr in RESOURCE_ATTRS.get(tag, ()):
                if attr not in attrs:
                    continue
                value = attrs[attr]
                if attr == "srcset":
                    for part in re.split(r",\s+", value.strip()):
                        candidate = part.strip().split()[0] if part.strip() else ""
                        if candidate:
                            self._handle_ref(rel, candidate)
                else:
                    self._handle_ref(rel, value)
            if "style" in attrs:
                self.scan_css(rel, attrs["style"])
            for name, value in attrs.items():
                if name.startswith("on") and len(name) > 2 and value:
                    self.scan_js(rel, value)
        for script_attrs, body in collector.scripts:
            kind = _script_kind(
                f'type="{script_attrs.get("type", "")}"' if script_attrs.get("type") else ""
            )
            if kind == "js":
                self.scan_js(rel, body)
            elif kind == "json":
                self.scan_json(rel, body)
        for css in collector.styles:
            self.scan_css(rel, css)


def preflight(base, work_id) -> dict:
    """只读预检：返回问题、资源清单、外链、沙箱信息；不修改任何文件。"""
    base_path = _base(base)
    work_id = _validate_work_id(work_id)
    work = _load_work(base_path, work_id)
    manifest = _load_manifest(base_path, work_id)
    work_dir = _work_dir(base_path, work_id)
    interactive = work.get("interactive") or {}
    entry = str(interactive.get("entry") or "index.html").strip() or "index.html"
    entry_dir = posixpath.dirname(entry)

    rel_files: list[tuple[str, int]] = []
    if work_dir.is_dir():
        for path in common.list_files(work_dir):
            try:
                rel_files.append((path.relative_to(work_dir).as_posix(), path.stat().st_size))
            except OSError:  # pragma: no cover - 文件被并发删除时跳过
                continue
    rel_files.sort()
    file_set = {rel for rel, _ in rel_files}

    scanner = _Scanner(entry, entry_dir, file_set)
    entry_valid = True
    try:
        safe_entry = safe_relpath(entry).as_posix()
    except CreationError:
        safe_entry = ""
        entry_valid = False
    if not entry_valid or not safe_entry or safe_entry not in file_set:
        scanner.issue("error", "missing-entry", f"缺少入口 HTML：{_short(entry, 120)}")
    elif posixpath.splitext(safe_entry)[1].lower() not in HTML_EXTENSIONS:
        scanner.issue("error", "invalid-entry", f"入口不是 HTML 文件：{_short(safe_entry, 120)}")

    for rel, size in rel_files:
        ext = posixpath.splitext(rel)[1].lower()
        if ext in HTML_EXTENSIONS:
            text = _decode_utf8_lenient(work_dir, rel)
            scanner.scan_html(rel, text)
        elif ext == ".css":
            scanner.scan_css(rel, _decode_utf8_lenient(work_dir, rel))
        elif ext in JS_EXTENSIONS:
            scanner.scan_js(rel, _decode_utf8_lenient(work_dir, rel))
        elif ext == ".json":
            scanner.scan_json(rel, _decode_utf8_lenient(work_dir, rel))
        if size > MAX_PUBLIC_FILE_BYTES:
            scanner.issue(
                "error",
                "file-too-large",
                f"文件 {_short(rel, 120)} 大小 {human_size(size)} 超过单文件上限 {human_size(MAX_PUBLIC_FILE_BYTES)}（25 MiB），无法发布到 Cloudflare Pages。",
            )

    total_bytes = sum(size for _, size in rel_files)
    max_file_bytes = max((size for _, size in rel_files), default=0)
    if total_bytes > MAX_TOTAL_PUBLIC_BYTES:
        scanner.issue(
            "error",
            "total-too-large",
            f"作品总大小 {human_size(total_bytes)} 超过本地发布总量上限 {human_size(MAX_TOTAL_PUBLIC_BYTES)}。",
        )

    for warning in (manifest.get("processing") or {}).get("warnings") or []:
        if not isinstance(warning, dict):
            continue
        code = str(warning.get("code") or "import-warning")
        message = str(warning.get("message") or "")
        if message:
            scanner.issue("warn", code, message)

    # 入口及其传递引用的资源标记为 required，方便 UI 提示（不改变发布规则）。
    required: set[str] = set()
    if entry_valid and safe_entry in file_set:
        required.add(safe_entry)
        queue = [safe_entry]
        while queue:
            current = queue.pop()
            for target in scanner.forward.get(current, ()):
                if target in file_set and target not in required:
                    required.add(target)
                    queue.append(target)

    assets: list[dict] = []
    ordered = sorted(rel_files, key=lambda item: (item[0] != entry, item[0]))
    for rel, size in ordered:
        assets.append(
            {
                "path": rel,
                "size": size,
                "sha256": sha256_file(work_dir / rel),
                "kind": _kind_for(rel),
                "entry": rel == entry,
                "required": rel in required,
                "referenced_by": sorted(scanner.edges.get(rel, set())),
            }
        )

    level_order = {"error": 0, "warn": 1, "info": 2}
    issues = sorted(scanner.issues, key=lambda item: level_order.get(item["level"], 9))
    summary = {
        "errors": sum(1 for item in issues if item["level"] == "error"),
        "warnings": sum(1 for item in issues if item["level"] == "warn"),
        "infos": sum(1 for item in issues if item["level"] == "info"),
    }
    return {
        "ok": summary["errors"] == 0,
        "issues": issues,
        "summary": summary,
        "assets": assets,
        "files": [{"path": rel, "size": size} for rel, size in rel_files],
        "total_bytes": total_bytes,
        "max_file_bytes": max_file_bytes,
        "external_urls": list(scanner.external_urls),
        "external_links": list(scanner.external_links),
        "sandbox": {"csp": CSP, "iframe": IFRAME_SANDBOX},
        "pages_limit": PAGES_LIMIT,
        "entry": entry,
        "work_id": work_id,
    }


def _decode_utf8_lenient(work_dir: Path, rel: str) -> str:
    try:
        return (work_dir.joinpath(*rel.split("/"))).read_bytes().decode("utf-8-sig", errors="replace")
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# 发布 / 回滚 / 移除公开
# ---------------------------------------------------------------------------

def _validate_public_assets(report: dict, public_assets) -> list[str]:
    if public_assets is None or isinstance(public_assets, (str, bytes, dict)):
        raise InteractiveError(
            "请显式选择要公开的资源：public_assets 必须是预检报告 assets 中的相对路径列表（入口 HTML 必含）。",
            code="invalid-public-assets",
            status=400,
        )
    if not isinstance(public_assets, (list, tuple)):
        raise InteractiveError("public_assets 必须是相对路径列表。", code="invalid-public-assets", status=400)
    if not public_assets:
        raise InteractiveError("公开资源列表为空；入口 HTML 必须包含在内。", code="entry-not-selected", status=400)
    known = {item["path"] for item in report.get("assets") or []}
    selected: set[str] = set()
    for item in public_assets:
        if not isinstance(item, str):
            raise InteractiveError("public_assets 的每一项都必须是相对路径字符串。", code="invalid-public-assets", status=400)
        try:
            rel = safe_relpath(item).as_posix()
        except CreationError as exc:
            raise InteractiveError(
                f"公开资源路径不合法：{_short(item, 80)}（{exc.message}）", code="invalid-public-assets", status=400
            ) from exc
        if rel not in known:
            raise InteractiveError(f"公开资源不在预检报告的资源列表中：{_short(rel, 120)}", code="unknown-asset", status=400)
        selected.add(rel)
    entry = str(report.get("entry") or "")
    if entry not in selected:
        raise InteractiveError(f"入口 HTML（{_short(entry, 120)}）必须包含在公开资源中。", code="entry-not-selected", status=400)
    order = [item["path"] for item in report.get("assets") or []]
    return [path for path in order if path in selected]


def _install_public(base_path: Path, work_id: str, staging_dir: Path, finalize) -> None:
    """用 staging 目录替换公开目录；finalize 失败时恢复原公开目录。"""
    public_dir = _public_dir(base_path, work_id)
    state_dir = _work_state_dir(base_path, work_id)
    backup = state_dir / ".public-backup"
    _remove_tree(backup)
    had_old = public_dir.exists()
    if had_old:
        ensure_dir(public_dir.parent)
        try:
            shutil.move(str(public_dir), str(backup))
        except OSError as exc:
            raise InteractiveError(f"备份现有公开目录失败：{_short(exc, 100)}", code="publish-failed", status=500) from exc
    try:
        ensure_dir(public_dir.parent)
        shutil.copytree(staging_dir, public_dir)
        finalize()
    except Exception as exc:
        _remove_tree(public_dir)
        if had_old and backup.exists():
            try:
                shutil.move(str(backup), str(public_dir))
            except OSError:  # pragma: no cover - 极端文件占用
                pass
        if isinstance(exc, InteractiveError):
            raise
        raise InteractiveError(f"写入公开目录失败：{_short(exc, 120)}", code="publish-failed", status=500) from exc
    else:
        _remove_tree(backup)


def _restore_state_file(path: Path, old_value) -> None:
    try:
        if old_value is None:
            path.unlink(missing_ok=True)
        else:
            _write_json(path, old_value)
    except OSError:  # pragma: no cover - 回滚清理失败不覆盖原始异常
        pass


def publish(base, work_id, *, confirm=False, public_assets=None, version=None) -> dict:
    """显式公开所选资源并生成 release；不写 works.json，不 git commit/push。"""
    _require_confirm(confirm, "发布交互作品")
    base_path = _base(base)
    work_id = _validate_work_id(work_id)
    work = _load_work(base_path, work_id)
    report = preflight(base_path, work_id)
    if not report.get("ok"):
        errors = [item["message"] for item in report.get("issues") or [] if item.get("level") == "error"]
        detail = "；".join(errors[:3]) + ("…" if len(errors) > 3 else "")
        raise InteractiveError(f"预检未通过，不能发布：{detail}", code="preflight-failed", status=409)
    entry = str(report.get("entry") or "")
    selected = _validate_public_assets(report, public_assets)

    work_dir = _work_dir(base_path, work_id).resolve()
    state_dir = _work_state_dir(base_path, work_id)
    releases_dir = state_dir / "releases"
    existing = _release_versions(base_path, work_id)
    if version is None:
        target_version = (max(existing) if existing else 0) + 1
    else:
        target_version = _parse_version(version)
        if target_version in existing or _release_dir(state_dir, target_version).exists():
            raise InteractiveError(
                f"版本 v{target_version} 已存在，不能覆盖已有发布历史。", code="version-exists", status=409
            )
    release_dir = _release_dir(state_dir, target_version)
    release_tmp = releases_dir / f".v{target_version}.tmp"
    staging = state_dir / f".staging-publish-{target_version}"
    _remove_tree(release_tmp)
    _remove_tree(staging)

    files_meta: list[dict] = []
    total = 0
    try:
        for rel in selected:
            src = work_dir.joinpath(*rel.split("/"))
            if not is_within(src, work_dir) or not src.is_file():
                raise InteractiveError(f"资源文件不存在：{_short(rel, 120)}", code="asset-not-found", status=409)
            size = src.stat().st_size
            if size > MAX_PUBLIC_FILE_BYTES:
                raise InteractiveError(
                    f"文件 {_short(rel, 120)} 大小 {human_size(size)} 超过 25 MiB 单文件上限，已拒绝发布。",
                    code="file-too-large",
                    status=413,
                )
            total += size
            if total > MAX_TOTAL_PUBLIC_BYTES:
                raise InteractiveError(
                    f"所选公开资源总量 {human_size(total)} 超过上限 {human_size(MAX_TOTAL_PUBLIC_BYTES)}。",
                    code="total-too-large",
                    status=413,
                )
            digest = sha256_file(src)
            dst = staging.joinpath(*rel.split("/"))
            ensure_dir(dst.parent)
            shutil.copyfile(src, dst)
            files_meta.append({"path": rel, "size": size, "sha256": digest})
        ensure_dir(releases_dir)
        shutil.copytree(staging, release_tmp)
    except InteractiveError:
        _remove_tree(staging)
        _remove_tree(release_tmp)
        raise
    except OSError as exc:
        _remove_tree(staging)
        _remove_tree(release_tmp)
        raise InteractiveError(f"准备发布文件失败：{_short(exc, 120)}", code="publish-failed", status=500) from exc

    stamp = now_iso()
    entry_url = _entry_url(work_id, entry)
    meta = {
        "work_id": work_id,
        "version": target_version,
        "entry": entry,
        "entry_url": entry_url,
        "public_dir": _public_rel(work_id),
        "files": files_meta,
        "total_bytes": total,
        "public_assets": list(selected),
        "published_at": stamp,
    }
    old_current = read_json(state_dir / "current.json", default=None)
    old_work_raw = read_json(state_dir / "work.json", default=None)
    new_work = dict(work)
    new_work["interactive"] = dict(work.get("interactive") or {})
    new_work["interactive"]["version"] = target_version
    new_work["updated_at"] = stamp
    new_work["updated"] = today_iso()
    new_work = normalize_work(new_work, base=base_path)
    new_work["id"] = work_id

    def finalize() -> None:
        try:
            os.replace(str(release_tmp), str(release_dir))
            _write_json(_release_meta_path(state_dir, target_version), meta)
            _write_json(
                state_dir / "current.json",
                {"version": target_version, "entry": entry, "updated_at": stamp},
            )
            _write_json(state_dir / "work.json", new_work)
        except Exception:
            _remove_tree(release_dir)
            try:
                _release_meta_path(state_dir, target_version).unlink(missing_ok=True)
            except OSError:  # pragma: no cover
                pass
            _restore_state_file(state_dir / "current.json", old_current)
            _restore_state_file(state_dir / "work.json", old_work_raw)
            raise

    try:
        _install_public(base_path, work_id, staging, finalize)
    finally:
        _remove_tree(staging)
        _remove_tree(release_tmp)

    return {
        "work_id": work_id,
        "version": target_version,
        "public_dir": _public_rel(work_id),
        "entry_url": entry_url,
        "files": files_meta,
        "total_bytes": total,
        "published_at": stamp,
    }


def rollback(base, work_id, version, *, confirm=False) -> dict:
    """把公开目录恢复到指定 release（不删除任何 release），返回 publish 形状。"""
    _require_confirm(confirm, "回滚交互作品")
    base_path = _base(base)
    work_id = _validate_work_id(work_id)
    work = _load_work(base_path, work_id)
    target = _parse_version(version)
    state_dir = _work_state_dir(base_path, work_id)
    release_dir = _release_dir(state_dir, target)
    meta = read_json(_release_meta_path(state_dir, target), default=None)
    if not isinstance(meta, dict) or not release_dir.is_dir():
        raise InteractiveError(f"找不到版本 v{target} 的发布快照，无法回滚。", code="version-not-found", status=404)

    entry = str(meta.get("entry") or (work.get("interactive") or {}).get("entry") or "index.html")
    files_meta: list[dict] = []
    for item in meta.get("files") or []:
        if not isinstance(item, dict):
            raise InteractiveError(f"发布快照 v{target} 元数据损坏。", code="release-corrupt", status=500)
        try:
            rel = safe_relpath(item.get("path")).as_posix()
        except CreationError as exc:
            raise InteractiveError(f"发布快照 v{target} 路径不合法。", code="release-corrupt", status=500) from exc
        src = release_dir.joinpath(*rel.split("/"))
        if not is_within(src, release_dir) or not src.is_file():
            raise InteractiveError(f"发布快照 v{target} 缺少文件：{_short(rel, 120)}", code="release-corrupt", status=500)
        size = src.stat().st_size
        digest = sha256_file(src)
        if size != int(item.get("size") if item.get("size") is not None else -1) or digest != item.get("sha256"):
            raise InteractiveError(f"发布快照 v{target} 已损坏：{_short(rel, 120)}", code="release-corrupt", status=500)
        files_meta.append({"path": rel, "size": size, "sha256": digest})
    if not files_meta:
        raise InteractiveError(f"发布快照 v{target} 没有文件，无法回滚。", code="release-corrupt", status=500)

    staging = state_dir / f".staging-rollback-{target}"
    _remove_tree(staging)
    try:
        for item in files_meta:
            src = release_dir.joinpath(*item["path"].split("/"))
            dst = staging.joinpath(*item["path"].split("/"))
            ensure_dir(dst.parent)
            shutil.copyfile(src, dst)
    except OSError as exc:
        _remove_tree(staging)
        raise InteractiveError(f"读取发布快照失败：{_short(exc, 120)}", code="release-corrupt", status=500) from exc

    stamp = now_iso()
    entry_url = _entry_url(work_id, entry)
    total = sum(item["size"] for item in files_meta)
    old_current = read_json(state_dir / "current.json", default=None)
    old_work_raw = read_json(state_dir / "work.json", default=None)
    new_work = dict(work)
    new_work["interactive"] = dict(work.get("interactive") or {})
    new_work["interactive"]["version"] = target
    new_work["interactive"]["entry"] = entry
    new_work["updated_at"] = stamp
    new_work["updated"] = today_iso()
    new_work = normalize_work(new_work, base=base_path)
    new_work["id"] = work_id

    def finalize() -> None:
        try:
            _write_json(
                state_dir / "current.json",
                {"version": target, "entry": entry, "updated_at": stamp, "rolled_back_at": stamp},
            )
            _write_json(state_dir / "work.json", new_work)
        except Exception:
            _restore_state_file(state_dir / "current.json", old_current)
            _restore_state_file(state_dir / "work.json", old_work_raw)
            raise

    try:
        _install_public(base_path, work_id, staging, finalize)
    finally:
        _remove_tree(staging)

    return {
        "work_id": work_id,
        "version": target,
        "public_dir": _public_rel(work_id),
        "entry_url": entry_url,
        "files": files_meta,
        "total_bytes": total,
        "published_at": str(meta.get("published_at") or stamp),
        "rolled_back_at": stamp,
    }


def remove_public(base, work_id) -> dict:
    """仅删除 ``static/interactive/<id>/``；保留 state、release 与历史。"""
    base_path = _base(base)
    work_id = _validate_work_id(work_id)
    _load_work(base_path, work_id)
    public_dir = _public_dir(base_path, work_id)
    removed = public_dir.exists()
    if removed:
        _remove_tree(public_dir)
        if public_dir.exists():  # pragma: no cover - 文件被占用
            raise InteractiveError("无法删除公开目录，请检查文件是否被占用后重试。", code="remove-failed", status=500)
    return {
        "work_id": work_id,
        "removed": bool(removed),
        "public_dir": _public_rel(work_id),
        "removed_at": now_iso(),
    }


def list_releases(base, work_id) -> list[dict]:
    """列出发布历史（按版本升序）；每项含 version/files/sha256/is_current 等。"""
    base_path = _base(base)
    work_id = _validate_work_id(work_id)
    _load_work(base_path, work_id)
    state_dir = _work_state_dir(base_path, work_id)
    current = read_json(state_dir / "current.json", default=None)
    current_version = int(current.get("version") or 0) if isinstance(current, dict) else 0
    public_exists = _public_dir(base_path, work_id).is_dir()
    releases: list[dict] = []
    for number in _release_versions(base_path, work_id):
        meta = read_json(_release_meta_path(state_dir, number), default=None)
        if not isinstance(meta, dict):
            continue
        item = dict(meta)
        item["version"] = int(meta.get("version") or number)
        item["is_current"] = item["version"] == current_version
        item["published"] = bool(item["is_current"] and public_exists)
        releases.append(item)
    return releases


# ---------------------------------------------------------------------------
# 播放器属性 / R2 可选存储占位
# ---------------------------------------------------------------------------

class _AttrDict(dict):
    """既是 dict 又可 str() 成 HTML 属性串，方便 build 直接 ``f'<iframe {player_attrs(work)}>'``。"""

    def __str__(self) -> str:
        return " ".join(f'{key}="{html_lib.escape(str(value), quote=True)}"' for key, value in self.items())


def player_attrs(work) -> dict:
    """返回 iframe 安全属性（dict 子类；str() 得 ``sandbox="allow-scripts" allow="autoplay"``）。

    永远只给 ``sandbox="allow-scripts"``，绝不包含 ``allow-same-origin``。
    """
    interactive = (work or {}).get("interactive") if isinstance(work, dict) else {}
    allow = "autoplay"
    if isinstance(interactive, dict) and interactive.get("allow_autoplay") is False:
        allow = ""
    attrs = _AttrDict()
    attrs["sandbox"] = IFRAME_SANDBOX
    if allow:
        attrs["allow"] = allow
    return attrs


def storage_backend() -> dict:
    """R2 可选存储占位：默认只用本地 ``static/interactive/``；不实现上传、不产生费用。

    ``R2_PUBLIC_BASE`` 仅作为说明性配置读取（用于界面提示），本模块不会向任何
    远程地址上传或请求文件。详见 docs/R2-optional.md。
    """
    public_base = str(os.environ.get("R2_PUBLIC_BASE") or "").strip()
    return {
        "backend": "local",
        "local_only": True,
        "r2_enabled": False,
        "upload_supported": False,
        "r2_public_base": public_base,
        "r2_public_base_configured": bool(public_base),
        "note": "默认仅本地 static/interactive/<id>/；R2 上传未实现，不会自动上传，也不会产生费用。",
    }
