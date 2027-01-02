"""发布前检查（preflight）：把 Studio 的 collectPayload 结构过一遍，返回问题列表。

用法::

    from preflight import run, summarize, to_text

    issues = run(payload, posts=all_posts, base=Path("."))
    print(to_text(issues))

每条问题形如 ``{level, code, message, line, field}``：

* ``level``：``"error"``（阻断发布）/ ``"warn"``（建议处理）/ ``"info"``（提示）；
* ``code``：稳定的英文短代码，便于 UI 分组或 i18n；
* ``line``：正文中的行号（从 1 开始，不含 front matter）；与正文无关时为 None；
* ``field``：对应的 payload 字段名（如 title、content、sources），无对应字段时为 None。

检查项：缺译、标题/摘要/封面完整性、草稿状态、站内链接、图片、公式定界符、
隐私信息（手机号/邮箱/身份证/银行卡，消息里只出现脱敏后的串）、栏目与系列规则、
日期格式。本模块不联网、不写文件、不抛未捕获异常；文件系统问题降级为 info/warn。

约定与边界：

* 站内链接按站点根相对写法解析（``posts/x.html``、``sections/math.html``、``index.html``），
  同时兼容相对文章页的写法（``../index.html``、``foo.html``）。给了 ``base`` 时优先看
  ``base/dist/``，文章链接还可以用 ``base/posts/<slug>.md`` 源码兜底；``dist/`` 尚未构建时
  无法确认的页面降级为 info。``base`` 为 None 时只做格式检查并给出 info。
* ``posts`` 给出时（Post 对象或含 slug/content 的 dict 均可），``posts/<slug>.html`` 会对照
  已知 slug 与正文标题校验，锚点也能在未构建的站点上验证。
* 外链（http/https）不联网，只标记可疑格式；``javascript:``、``file:``、缺协议头、
  缺域名等算可疑。
* 隐私匹配一律扫描原始正文（包括代码块，代码里的真实号码同样是泄露），
  message 里只出现「前 3 后 2」的脱敏串，绝不写完整敏感串。
"""

from __future__ import annotations

import html
import posixpath
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

__all__ = ["run", "summarize", "to_text", "has_errors"]

# ---------------------------------------------------------------------------
# 栏目
# ---------------------------------------------------------------------------

SECTION_NAMES = {
    "math": "数学",
    "music": "音乐",
    "photography": "摄影",
    "code": "编程",
    "economics": "经济与金融",
    "commentary": "时评",
    "essays": "随笔",
}
SECTION_ALIASES = {
    "math": "math", "数学": "math", "mathematics": "math",
    "music": "music", "音乐": "music",
    "photography": "photography", "摄影": "photography",
    "code": "code", "编程": "code",
    "economics": "economics", "经济与金融": "economics", "economics & finance": "economics",
    "commentary": "commentary", "时评": "commentary",
    "essays": "essays", "随笔": "essays",
}
AS_OF_SECTIONS = {"economics", "commentary"}
KNOWN_SECTIONS = set(SECTION_NAMES)

# ---------------------------------------------------------------------------
# 正则
# ---------------------------------------------------------------------------

FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
FENCE_CLOSE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})[ \t]*$")
INLINE_CODE_RE = re.compile(r"(?<!`)(`+)(?!`)((?:(?!\n\n).)+?)(?<!`)\1(?!`)", re.DOTALL)

INLINE_LINK_RE = re.compile(
    r"(?<!!)\[([^\]\n]*)\]\(\s*(?:<([^>\n]*)>|([^\s)]+))"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)"
)
REF_DEF_RE = re.compile(
    r"^[ \t]{0,3}\[(?!\^)([^\]]+)\]:[ \t]*(?:<([^>\n]*)>|(\S+))", re.MULTILINE
)
RAW_A_RE = re.compile(
    r"<a\b[^>]*?\bhref\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.IGNORECASE | re.DOTALL
)
IMAGE_MD_RE = re.compile(
    r"!\[([^\]\n]*)\]\(\s*(?:<([^>\n]*)>|([^\s)]+))"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)"
)
RAW_IMG_RE = re.compile(r"<img\b([^>]*?)/?>", re.IGNORECASE)
RAW_ATTR_RE = re.compile(r"""([A-Za-z_:][\w:.-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""")

BRACKET_DELIM_RE = re.compile(r"(?<!\\)(\\\[|\\\]|\\\(|\\\))")
INLINE_TEX_RE = re.compile(r"(?<!\$)\$(?![\s$])((?:\\\$|[^$\n])+?)(?<![\s\\])\$(?![\d$])")
LEFT_RIGHT_RE = re.compile(r"(?<!\\)\\(left|right)(?![A-Za-z])")
ENV_RE = re.compile(r"(?<!\\)\\(begin|end)\{([^{}]+)\}")

# 数字边界必须排除小数/版本号：例如 JS/JSON 里的 3.3196041666666667 不应被当成卡号。
# 真正的独立 16–19 位卡号、18 位身份证号与手机号仍按原规则命中；不削弱隐私检查。
PHONE_RE = re.compile(r"(?<![\d.])1[3-9]\d(?:[-\s]?\d{4}){2}(?!\d|\.\d)")
ID_RE = re.compile(r"(?<![0-9A-Za-z.])\d{17}[\dXx](?![0-9A-Za-z]|\.\d)")
BANK_RE = re.compile(r"(?<![\d.])\d{16,19}(?!\d|\.\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@(?:[A-Za-z0-9\-]+\.)+[A-Za-z]{2,}")

SOURCE_URL_RE = re.compile(r"^https?://[^\s\"'<>]+$", re.IGNORECASE)
HEADING_ID_RE = re.compile(r'<h[1-6][^>]*\bid="([^"]+)"')
RAW_ID_RE = re.compile(r"""\b(?:id|name)\s*=\s*["']([^"']+)["']""")

LEVEL_LABELS = {"error": "错误", "warn": "警告", "info": "提示"}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _issue(level: str, code: str, message: str, *, line: int | None = None, field: str | None = None) -> dict:
    return {"level": level, "code": code, "message": message, "line": line, "field": field}


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "是"}
    if isinstance(value, (int, float)):
        return bool(value)
    return False


def _short(value: object, limit: int = 60) -> str:
    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)] + "…"


def _blank(text: str) -> str:
    """把一段文字替换成等长空白（保留换行），让位置与行号保持对齐。"""

    return re.sub(r"[^\n]", " ", text)


def _line_of(text: str, pos: int) -> int:
    pos = max(0, min(pos, len(text)))
    return text.count("\n", 0, pos) + 1


def _iso_date(value: object) -> str:
    """严格校验 YYYY-MM-DD；合法返回规范 ISO 串，否则返回空串。"""

    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def _section_key(value: object) -> str:
    text = _text(value).lower()
    if not text or text == "none":
        return ""
    return SECTION_ALIASES.get(text, "")


def _series_order(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        number = int(value) if value.is_integer() else 0
    else:
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            return 0
    return number if 1 <= number <= 9999 else 0


def _mask(value: str) -> str:
    """脱敏为「前 3 后 2」；极短串直接隐藏。"""

    text = value.strip()
    if len(text) <= 4:
        return "*" * max(1, len(text))
    return f"{text[:3]}***{text[-2:]}"


def _safe_child(root: Path, rel: str) -> Path | None:
    """把相对路径拼到 root 下，越出 root 的路径返回 None。"""

    clean = str(rel or "").replace("\\", "/").lstrip("/")
    if not clean or clean.startswith(".."):
        return None
    candidate = root / clean
    try:
        resolved = candidate.resolve()
        base = root.resolve()
    except OSError:
        return candidate
    if resolved != base and base not in resolved.parents:
        return None
    return candidate


def _mask_code(content: str) -> str:
    """把围栏代码块与行内代码替换成空白，避免把代码示例当成链接/公式。"""

    lines = content.split("\n")
    masked: list[str] = []
    fence: str | None = None
    for line in lines:
        if fence is None:
            match = FENCE_OPEN_RE.match(line)
            if match:
                fence = match.group(1)
                masked.append(_blank(line))
            else:
                masked.append(line)
            continue
        masked.append(_blank(line))
        close = FENCE_CLOSE_RE.match(line)
        if close and close.group(1)[0] == fence[0] and len(close.group(1)) >= len(fence):
            fence = None
    text = "\n".join(masked)
    return INLINE_CODE_RE.sub(lambda match: _blank(match.group(0)), text)


def _attrs(text: str) -> dict:
    result: dict[str, str] = {}
    for match in RAW_ATTR_RE.finditer(text):
        value = match.group(2) if match.group(2) is not None else (match.group(3) or "")
        result[match.group(1).lower()] = html.unescape(value)
    return result


# ---------------------------------------------------------------------------
# 上下文：base、已知文章与正文
# ---------------------------------------------------------------------------


class _Context:
    def __init__(self, data: dict, base: Path | None, posts: object) -> None:
        self.data = data
        self.base = base
        self.posts_provided = posts is not None
        self.slugs: set[str] = set()
        self.bodies: dict[str, list[tuple[str, str]]] = {}
        self.source_slugs: set[str] | None = None

        if base is not None:
            try:
                posts_dir = base / "posts"
                if posts_dir.is_dir():
                    found: set[str] = set()
                    for path in posts_dir.glob("*.md"):
                        stem = path.stem
                        match = re.match(r"^\d{4}-\d{2}-\d{2}[-_](.+)$", stem)
                        found.add(match.group(1) if match else stem)
                    self.source_slugs = found
            except OSError:
                self.source_slugs = None

        own = _text(data.get("slug"))
        if own:
            self.slugs.add(own)
            own_bodies: list[tuple[str, str]] = []
            for lang, key in (("zh", "content"), ("en", "content_en")):
                body = data.get(key)
                if isinstance(body, str) and body.strip():
                    own_bodies.append((lang, body))
            if own_bodies:
                self.bodies[own] = own_bodies

        if isinstance(posts, (list, tuple)):
            for item in posts:
                slug = self._item_slug(item)
                if not slug:
                    continue
                self.slugs.add(slug)
                for lang, body in self._item_bodies(item):
                    existing = self.bodies.setdefault(slug, [])
                    if slug == own and any(lang == seen for seen, _ in existing):
                        continue
                    if not any(lang == seen for seen, _ in existing):
                        existing.append((lang, body))

    @staticmethod
    def _item_slug(item: object) -> str:
        if isinstance(item, dict):
            return _text(item.get("slug"))
        return _text(getattr(item, "slug", ""))

    @staticmethod
    def _item_bodies(item: object) -> list[tuple[str, str]]:
        result: list[tuple[str, str]] = []
        for lang, key in (("zh", "content"), ("en", "content_en")):
            if isinstance(item, dict):
                body = item.get(key)
            else:
                body = getattr(item, key, "")
            if isinstance(body, str) and body.strip():
                result.append((lang, body))
        return result


def _base_path(base: object, issues: list[dict]) -> Path | None:
    if base is None:
        return None
    try:
        path = Path(base)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        issues.append(_issue("warn", "base-invalid", "base 参数无法识别为路径，已跳过链接与图片的存在性检查。"))
        return None
    try:
        if not path.exists():
            issues.append(_issue("info", "base-missing", f"base 目录不存在，已跳过链接与图片的存在性检查：{_short(path, 80)}"))
            return None
        if not path.is_dir():
            issues.append(_issue("info", "base-missing", f"base 不是目录，已跳过链接与图片的存在性检查：{_short(path, 80)}"))
            return None
    except OSError:
        issues.append(_issue("info", "base-missing", "base 目录无法访问，已跳过链接与图片的存在性检查。"))
        return None
    return path


# ---------------------------------------------------------------------------
# 字段完整性 / 草稿 / 缺译
# ---------------------------------------------------------------------------


def _check_fields(data: dict, issues: list[dict]) -> None:
    title = _text(data.get("title"))
    title_en = _text(data.get("title_en"))
    if not title and not title_en:
        issues.append(_issue("error", "missing-title", "缺少标题：请填写 title（只写英文文章时至少填写 title_en）。", field="title"))
    summary = _text(data.get("summary"))
    summary_en = _text(data.get("summary_en"))
    if not summary and not summary_en:
        issues.append(_issue("warn", "missing-summary", "缺少摘要（summary），列表页与分享卡片会使用自动截断的正文。", field="summary"))
    if not _text(data.get("cover")):
        issues.append(_issue("warn", "missing-cover", "未设置封面（cover），文章会使用默认插画。", field="cover"))
    if not _text(data.get("content_en")):
        issues.append(_issue("warn", "missing-translation", "缺少英文译文（content_en 为空）；纯中文文章可以忽略，不影响发布。", field="content_en"))
    if _truthy(data.get("draft")):
        issues.append(_issue("warn", "still-draft", "文章仍标记为草稿（draft: true），发布前请确认是否要取消草稿。", field="draft"))


# ---------------------------------------------------------------------------
# 链接
# ---------------------------------------------------------------------------


def _external_problems(target: str) -> list[str]:
    """外链只做静态格式检查，不联网。"""

    problems: list[str] = []
    if any(ch.isspace() for ch in target):
        problems.append("外链地址中包含空白字符，发布后可能无法正确跳转")
    try:
        parts = urlsplit(target)
        host = parts.netloc
    except ValueError:
        return problems + ["外链地址无法解析"]
    if not host:
        problems.append("外链缺少域名（应形如 https://example.com/...）")
        return problems
    hostname = host.rsplit("@", 1)[-1]
    if not hostname.startswith("["):
        hostname = hostname.split(":", 1)[0]
    if not hostname:
        problems.append("外链缺少域名")
    elif ".." in hostname or hostname.startswith((".", "-")) or hostname.endswith("."):
        problems.append(f"外链域名「{_short(hostname, 40)}」格式可疑")
    elif "_" in hostname:
        problems.append(f"外链域名「{_short(hostname, 40)}」包含下划线，格式可疑")
    elif (
        "." not in hostname
        and hostname.lower() != "localhost"
        and not re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", hostname)
    ):
        problems.append(f"外链域名「{_short(hostname, 40)}」不完整（缺少顶级域？）")
    return problems


def _page_candidates(path: str) -> list[str]:
    """站内链接的候选 dist 相对路径（根相对写法优先，其次相对文章页写法）。"""

    raw = path.strip().replace("\\", "/")
    out: list[str] = []

    def add(candidate: str) -> None:
        candidate = candidate.strip()
        if not candidate:
            return
        normalized = posixpath.normpath(candidate)
        if normalized in (".", "") or normalized.startswith(".."):
            return
        if normalized not in out:
            out.append(normalized)
        if not normalized.endswith("/") and not posixpath.splitext(normalized)[1]:
            index = posixpath.join(normalized, "index.html")
            if index not in out:
                out.append(index)

    if raw.startswith("/"):
        add(raw.lstrip("/"))
    else:
        add(raw)
        add(posixpath.join("posts", raw))
    return out


def _post_slug_from_candidate(candidate: str) -> tuple[str, str]:
    rel = candidate
    lang = "zh"
    if rel.startswith("en/"):
        lang = "en"
        rel = rel[3:]
    if rel.startswith("posts/") and rel.endswith(".html"):
        slug = rel[len("posts/"): -len(".html")]
        if slug and "/" not in slug:
            return slug, lang
    return "", lang


def _candidate_state(candidate: str, ctx: _Context) -> bool | None:
    """判断候选路径是否存在：True 存在 / False 确认不存在 / None 缺少判断依据。"""

    base = ctx.base
    dist_dir = base / "dist" if base is not None else None
    dist_available = bool(dist_dir is not None and dist_dir.is_dir())

    if dist_available and dist_dir is not None:
        target = _safe_child(dist_dir, candidate)
        if target is not None:
            try:
                if target.is_file():
                    return True
            except OSError:
                pass

    rel = candidate[3:] if candidate.startswith("en/") else candidate
    if rel.startswith("posts/") and rel.endswith(".html"):
        slug = rel[len("posts/"): -len(".html")]
        if slug and "/" not in slug:
            if slug in ctx.slugs:
                return True
            if ctx.source_slugs is not None and slug in ctx.source_slugs:
                return True
            if dist_available or ctx.posts_provided or ctx.source_slugs is not None:
                return False
            return None
    if rel.startswith("sections/") and rel.endswith(".html"):
        key = rel[len("sections/"): -len(".html")]
        if key in KNOWN_SECTIONS:
            return True
    if base is not None and rel.startswith("static/"):
        target = _safe_child(base, rel)
        if target is not None:
            try:
                if target.is_file():
                    return True
            except OSError:
                pass
        return False if dist_available else None
    if base is not None and rel.startswith("images/"):
        target = _safe_child(base, "static/" + rel)
        if target is not None:
            try:
                if target.is_file():
                    return True
            except OSError:
                pass
        return False if dist_available else None
    if dist_available:
        return False
    return None


def _html_has_id(text: str, anchor: str) -> bool:
    needle = re.escape(anchor)
    return bool(re.search(rf"""\b(?:id|name)\s*=\s*["']{needle}["']""", text))


@lru_cache(maxsize=32)
def _content_anchor_ids(content: str) -> frozenset[str] | None:
    """用与 build 相同的 markdown 配置推算标题 id，并收集正文里的原始 HTML id。

    markdown 不可用或渲染失败时返回 None（调用方降级为 info）。
    """

    try:
        import markdown
    except Exception:  # noqa: BLE001 - 缺少依赖时降级
        return None
    try:
        renderer = markdown.Markdown(
            extensions=["extra", "sane_lists", "smarty", "toc"],
            extension_configs={"toc": {"permalink": False, "toc_depth": "1-6"}},
            output_format="html5",
        )
        rendered = renderer.convert(content)
    except Exception:  # noqa: BLE001 - 渲染失败时降级
        return None
    ids = set(HEADING_ID_RE.findall(rendered))
    ids.update(RAW_ID_RE.findall(content))
    return frozenset(ids)


def _check_anchor(
    anchor: str,
    page_slug: str,
    ctx: _Context,
    line: int,
    issues: list[dict],
    field: str,
    *,
    lang: str | None = None,
    own_body: str | None = None,
) -> None:
    if not anchor:
        return
    # markdown 脚注自动生成的锚点（#fn:1 / #fnref:1）不按标题校验。
    if re.match(r"^(?:fn|fnref)[:\-]", anchor):
        return

    decided = False
    bodies: list[tuple[str, str]] = []
    if own_body is not None:
        bodies = [(lang or "zh", own_body)]
    elif page_slug:
        candidates = ctx.bodies.get(page_slug, [])
        if lang:
            bodies = [pair for pair in candidates if pair[0] == lang] or candidates
        else:
            bodies = candidates
    for _, body in bodies:
        ids = _content_anchor_ids(body)
        if ids is None:
            continue
        decided = True
        if anchor in ids:
            return
    if decided:
        issues.append(_issue("warn", "broken-link", f"页内锚点 #{_short(anchor, 40)} 在正文标题中找不到对应位置", line=line, field=field))
        return

    # 正文不可用时退回已构建页面。
    if ctx.base is not None and page_slug:
        for rel in (f"posts/{page_slug}.html", f"en/posts/{page_slug}.html"):
            try:
                page = ctx.base / "dist" / rel
                if page.is_file():
                    text = page.read_text(encoding="utf-8", errors="replace")
                    if _html_has_id(text, anchor):
                        return
                    issues.append(_issue("warn", "broken-link", f"页内锚点 #{_short(anchor, 40)} 在已构建页面 {rel} 中找不到对应位置", line=line, field=field))
                    return
            except OSError:
                continue
    issues.append(_issue("info", "link-unchecked", f"缺少页面内容，无法验证页内锚点 #{_short(anchor, 40)}", line=line, field=field))


def _handle_link(
    target: str,
    line: int,
    field: str,
    lang: str,
    ctx: _Context,
    issues: list[dict],
    *,
    own_body: str,
) -> None:
    raw = html.unescape(target or "").strip()
    if not raw:
        issues.append(_issue("warn", "bad-link", "链接目标为空", line=line, field=field))
        return
    low = raw.lower()

    if low.startswith(("http://", "https://")):
        for problem in _external_problems(raw):
            issues.append(_issue("warn", "suspicious-link", f"{problem}：{_short(raw, 60)}", line=line, field=field))
        return
    if low.startswith("//") or low.startswith(("mailto:", "tel:")):
        return
    if low.startswith(("javascript:", "data:", "vbscript:", "file:")):
        scheme = low.split(":", 1)[0]
        issues.append(_issue("warn", "suspicious-link", f"链接使用了不安全的协议 {scheme}:，发布前请移除：{_short(raw, 60)}", line=line, field=field))
        return
    if low.startswith("www."):
        issues.append(_issue("warn", "suspicious-link", f"外链缺少协议头（应以 https:// 开头）：{_short(raw, 60)}", line=line, field=field))
        return
    if re.match(r"^https?:/", low) or re.match(r"^https?:(?!//)", low):
        issues.append(_issue("warn", "suspicious-link", f"外链协议格式可疑（应为 https:// 或 http://）：{_short(raw, 60)}", line=line, field=field))
        return
    if re.match(r"^[a-z][a-z0-9+.-]*://", low):
        scheme = low.split("://", 1)[0]
        issues.append(_issue("warn", "suspicious-link", f"不支持的链接协议 {scheme}://（仅支持 http/https）：{_short(raw, 60)}", line=line, field=field))
        return
    if re.match(r"^[a-zA-Z]:[\\/]", raw):
        issues.append(_issue("warn", "suspicious-link", f"链接指向本地文件路径，发布后读者无法访问：{_short(raw, 60)}", line=line, field=field))
        return
    if not raw.startswith("#") and re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw):
        scheme = raw.split(":", 1)[0].lower()
        issues.append(_issue("warn", "suspicious-link", f"无法识别的链接协议 {scheme}:：{_short(raw, 60)}", line=line, field=field))
        return
    if re.match(r"^[^/\s@]+@[^/\s@]+\.[A-Za-z]{2,}$", raw):
        issues.append(_issue("warn", "suspicious-link", f"链接目标看起来是邮箱地址，请改用 mailto:：{_short(raw, 60)}", line=line, field=field))
        return

    try:
        parts = urlsplit(raw)
    except ValueError:
        issues.append(_issue("warn", "bad-link", f"链接地址无法解析：{_short(raw, 60)}", line=line, field=field))
        return
    path = parts.path or ""
    anchor = unquote(parts.fragment or "")

    if not path:
        if anchor:
            _check_anchor(anchor, _text(ctx.data.get("slug")), ctx, line, issues, field, lang=lang, own_body=own_body)
        elif parts.query:
            return
        else:
            issues.append(_issue("warn", "bad-link", "页内锚点的 # 后面没有内容", line=line, field=field))
        return

    candidates = _page_candidates(unquote(path))
    if not candidates:
        issues.append(_issue("warn", "bad-link", f"链接路径无法解析：{_short(raw, 60)}", line=line, field=field))
        return

    found: str | None = None
    states: list[bool | None] = []
    for candidate in candidates:
        state = _candidate_state(candidate, ctx)
        states.append(state)
        if state is True:
            found = candidate
            break
    if found is None:
        # 第一个候选是「站内根相对」的首选解释；它只是无法确认（None）时降级为 info，
        # 只有首选解释被确认不存在（False）才报断链，避免相对写法的备选候选误报。
        if states and states[0] is False:
            issues.append(_issue("warn", "broken-link", f"站内链接指向不存在的页面或文件：{_short(raw, 80)}", line=line, field=field))
        else:
            issues.append(_issue("info", "link-unchecked", f"未提供 base 或站点尚未构建，跳过站内链接的存在性检查：{_short(raw, 80)}", line=line, field=field))
        return

    if not anchor:
        return

    page_slug, target_lang = _post_slug_from_candidate(found)
    if page_slug:
        _check_anchor(anchor, page_slug, ctx, line, issues, field, lang=target_lang)
        return

    if ctx.base is not None:
        page = _safe_child(ctx.base / "dist", found)
        if page is not None:
            try:
                if page.is_file():
                    page_text = page.read_text(encoding="utf-8", errors="replace")
                    if not _html_has_id(page_text, anchor):
                        issues.append(_issue("warn", "broken-link", f"页内锚点 #{_short(anchor, 40)} 在页面 {found} 中找不到对应位置", line=line, field=field))
                    return
            except OSError:
                pass
    issues.append(_issue("info", "link-unchecked", f"无法验证跨页锚点 #{_short(anchor, 40)}（缺少已构建页面）", line=line, field=field))


# ---------------------------------------------------------------------------
# 图片
# ---------------------------------------------------------------------------


def _image_rel_candidates(source: str) -> list[str]:
    clean = unquote(source.split("#")[0].split("?")[0].strip()).replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    clean = clean.lstrip("/")
    if not clean:
        return []
    if clean.startswith("static/"):
        raw_rels = [clean]
    elif clean.startswith(("images/", "media/")):
        raw_rels = ["static/" + clean]
    else:
        raw_rels = ["static/images/" + clean, "static/" + clean]
    rels: list[str] = []
    for rel in raw_rels:
        normalized = posixpath.normpath(rel)
        if normalized in (".", "") or normalized.startswith(".."):
            continue
        if normalized not in rels:
            rels.append(normalized)
    return rels


def _handle_image(alt: str, src: str, line: int, field: str, ctx: _Context, issues: list[dict]) -> None:
    alt_text = (alt or "").strip()
    source = html.unescape((src or "").strip())
    if not alt_text:
        issues.append(_issue("warn", "missing-image-alt", "图片缺少替代文字（alt），会影响无障碍阅读与 EPUB 的占位说明。", line=line, field=field))
    if not source:
        issues.append(_issue("warn", "missing-image", "图片地址为空", line=line, field=field))
        return
    low = source.lower()
    if low.startswith(("http://", "https://", "//", "data:")):
        return
    rels = _image_rel_candidates(source)
    if ctx.base is None:
        issues.append(_issue("info", "image-unchecked", f"未提供 base，跳过图片存在性检查：{_short(source, 80)}", line=line, field=field))
        return
    for rel in rels:
        for root in (ctx.base, ctx.base / "dist"):
            target = _safe_child(root, rel)
            if target is None:
                continue
            try:
                if target.is_file():
                    return
            except OSError:
                continue
    issues.append(_issue("warn", "missing-image", f"找不到本地图片：{_short(source, 80)}（应位于 static/ 或 dist/static/ 下）", line=line, field=field))


def _check_links_and_images(data: dict, issues: list[dict], ctx: _Context) -> None:
    for key, lang in (("content", "zh"), ("content_en", "en")):
        raw = data.get(key)
        if not isinstance(raw, str) or not raw.strip():
            continue
        masked = _mask_code(raw)

        for match in INLINE_LINK_RE.finditer(masked):
            target = match.group(2) if match.group(2) is not None else match.group(3)
            _handle_link(target or "", _line_of(raw, match.start()), key, lang, ctx, issues, own_body=raw)
        for match in REF_DEF_RE.finditer(masked):
            target = match.group(2) if match.group(2) is not None else match.group(3)
            _handle_link(target or "", _line_of(raw, match.start()), key, lang, ctx, issues, own_body=raw)
        for match in RAW_A_RE.finditer(masked):
            target = match.group(1) if match.group(1) is not None else match.group(2)
            _handle_link(target or "", _line_of(raw, match.start()), key, lang, ctx, issues, own_body=raw)

        for match in IMAGE_MD_RE.finditer(masked):
            src = match.group(2) if match.group(2) is not None else match.group(3)
            _handle_image(match.group(1), src or "", _line_of(raw, match.start()), key, ctx, issues)
        for match in RAW_IMG_RE.finditer(masked):
            attrs = _attrs(match.group(1))
            _handle_image(attrs.get("alt", ""), attrs.get("src", ""), _line_of(raw, match.start()), key, ctx, issues)


# ---------------------------------------------------------------------------
# 公式：只做定界符与 \left/\right、\begin/\end 的静态配对检查
# ---------------------------------------------------------------------------


def _check_formulas(data: dict, issues: list[dict]) -> None:
    for key in ("content", "content_en"):
        raw = data.get(key)
        if isinstance(raw, str) and raw.strip():
            _check_formula_text(raw, key, issues)


def _check_formula_text(raw: str, field: str, issues: list[dict]) -> None:
    masked = _mask_code(raw)

    # 1) \[ \] 与 \( \) 定界符
    for open_tok, close_tok in (("\\[", "\\]"), ("\\(", "\\)")):
        depth = 0
        first_open: int | None = None
        for match in BRACKET_DELIM_RE.finditer(masked):
            token = match.group(0)
            if token not in (open_tok, close_tok):
                continue
            pos = match.start()
            if token == open_tok:
                if depth == 0:
                    first_open = pos
                depth += 1
            elif depth == 0:
                issues.append(_issue("warn", "unclosed-math", f"公式结束符 {close_tok} 多余，前面没有对应的 {open_tok}", line=_line_of(raw, pos), field=field))
            else:
                depth -= 1
        if depth > 0 and first_open is not None:
            issues.append(_issue("warn", "unclosed-math", f"公式定界符 {open_tok} 未闭合（缺少 {close_tok}）", line=_line_of(raw, first_open), field=field))

    # 2) $$ 块级定界符（转义的 \$ 先抹掉，避免误判）
    work = re.sub(r"\\\$", "  ", masked)
    dollar2 = [match.start() for match in re.finditer(r"\$\$", work)]
    paired = dollar2[: len(dollar2) - (len(dollar2) % 2)]
    for index in range(0, len(paired), 2):
        start, end = paired[index], paired[index + 1] + 2
        work = work[:start] + _blank(work[start:end]) + work[end:]
    if len(dollar2) % 2 == 1:
        # 未配对的 $$ 已经在这里报过，抹掉后不再按单个 $ 重复告警。
        start = dollar2[-1]
        work = work[:start] + _blank(work[start:start + 2]) + work[start + 2:]
        issues.append(_issue("warn", "unclosed-math", "块级公式定界符 $$ 未闭合（数量为奇数）", line=_line_of(raw, start), field=field))

    # 3) $ 行内公式：先按 build 的规则找出合法配对，剩下的 $ 再判断是否可疑
    for match in INLINE_TEX_RE.finditer(work):
        work = work[: match.start()] + _blank(match.group(0)) + work[match.end():]
    for match in re.finditer(r"\$", work):
        pos = match.start()
        prev_ch = work[pos - 1] if pos > 0 else ""
        next_ch = work[pos + 1] if pos + 1 < len(work) else ""
        after = work[pos + 1: pos + 3]
        currency = False
        if next_ch.isdigit():
            currency = True
        elif next_ch in (" ", "\t", "\u3000") and after[1:2].isdigit():
            currency = True
        elif prev_ch.isdigit():
            currency = True
        if currency:
            continue
        issues.append(_issue("warn", "unclosed-math", "行内公式的 $ 未配对，或 $ 内侧带空格导致无法识别（应写成 $公式$）", line=_line_of(raw, pos), field=field))

    # 4) \left / \right 配对（\leftarrow、\rightarrow 等不算）
    depth = 0
    first_left: int | None = None
    for match in LEFT_RIGHT_RE.finditer(masked):
        pos = match.start()
        if match.group(1) == "left":
            if depth == 0:
                first_left = pos
            depth += 1
        elif depth == 0:
            issues.append(_issue("warn", "unbalanced-math", "公式中的 \\right 没有对应的 \\left", line=_line_of(raw, pos), field=field))
        else:
            depth -= 1
    if depth > 0 and first_left is not None:
        issues.append(_issue("warn", "unbalanced-math", f"公式中的 \\left 未闭合（缺少 {depth} 个 \\right）", line=_line_of(raw, first_left), field=field))

    # 5) \begin{...} / \end{...} 配对
    stack: list[tuple[int, str]] = []
    for match in ENV_RE.finditer(masked):
        pos = match.start()
        kind, name = match.group(1), match.group(2).strip()
        if kind == "begin":
            stack.append((pos, name))
            continue
        if not stack:
            issues.append(_issue("warn", "unbalanced-math", f"\\end{{{name}}} 没有对应的 \\begin{{{name}}}", line=_line_of(raw, pos), field=field))
            continue
        names = [item[1] for item in stack]
        if name in names:
            index = len(names) - 1 - names[::-1].index(name)
            for open_pos, open_name in stack[index + 1:]:
                issues.append(_issue("warn", "unbalanced-math", f"\\begin{{{open_name}}} 未闭合（被 \\end{{{name}}} 提前结束）", line=_line_of(raw, open_pos), field=field))
            del stack[index:]
        else:
            issues.append(_issue("warn", "unbalanced-math", f"\\end{{{name}}} 与最近的 \\begin{{{stack[-1][1]}}} 不匹配", line=_line_of(raw, pos), field=field))
            stack.pop()
    for open_pos, open_name in stack:
        issues.append(_issue("warn", "unbalanced-math", f"\\begin{{{open_name}}} 未闭合（缺少 \\end{{{open_name}}}）", line=_line_of(raw, open_pos), field=field))


# ---------------------------------------------------------------------------
# 隐私信息：只报脱敏串，绝不把完整敏感串写进 message
# ---------------------------------------------------------------------------


def _check_privacy(data: dict, issues: list[dict]) -> None:
    for field in ("content", "content_en"):
        raw = data.get(field)
        if isinstance(raw, str) and raw:
            _check_privacy_text(raw, field, issues)


def _check_privacy_text(raw: str, field: str, issues: list[dict]) -> None:
    for match in PHONE_RE.finditer(raw):
        value = match.group(0)
        issues.append(_issue(
            "error", "privacy-phone",
            f"正文疑似包含手机号（{_mask(value)}），发布前请确认是否需要公开。",
            line=_line_of(raw, match.start()), field=field,
        ))

    id_spans: list[tuple[int, int]] = []
    for match in ID_RE.finditer(raw):
        value = match.group(0)
        id_spans.append((match.start(), match.end()))
        issues.append(_issue(
            "error", "privacy-id",
            f"正文疑似包含身份证号（{_mask(value)}）；18 位银行卡号也会命中此规则，请确认是否需要公开。",
            line=_line_of(raw, match.start()), field=field,
        ))

    for match in BANK_RE.finditer(raw):
        start, end = match.start(), match.end()
        if any(start < id_end and id_start < end for id_start, id_end in id_spans):
            continue  # 18 位数字已按身份证号报告，不重复
        value = match.group(0)
        issues.append(_issue(
            "error", "privacy-bank",
            f"正文疑似包含银行卡号（{_mask(value)}），发布前请确认是否需要公开。",
            line=_line_of(raw, start), field=field,
        ))

    for match in EMAIL_RE.finditer(raw):
        value = match.group(0)
        issues.append(_issue(
            "warn", "privacy-email",
            f"正文疑似包含邮箱地址（{_mask(value)}），如非有意公开的联系方式，建议移除或脱敏。",
            line=_line_of(raw, match.start()), field=field,
        ))


# ---------------------------------------------------------------------------
# 栏目 / 系列 / 来源规则
# ---------------------------------------------------------------------------


def _source_url(item: object) -> tuple[str, str, bool]:
    """返回 (机构, 链接, 是否提供了链接栏位)。"""

    if isinstance(item, dict):
        org = _text(item.get("org"))
        url = _text(item.get("url"))
        return org, url, bool(url)
    text = _text(item)
    if not text:
        return "", "", False
    parts = [part.strip() for part in text.split("|", 3)]
    if len(parts) >= 2:
        return parts[0], parts[1], True
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", text):
        return "", text, True
    return text, "", False


def _check_section_rules(data: dict, issues: list[dict]) -> None:
    raw_section = _text(data.get("section"))
    section = _section_key(raw_section)
    if raw_section and raw_section.lower() != "none" and not section:
        options = "、".join(SECTION_NAMES)
        issues.append(_issue("warn", "unknown-section", f"未知栏目「{_short(raw_section, 30)}」，构建时会报错；可选值：{options}", field="section"))

    as_of_text = _iso_date(data.get("as_of")) or _text(data.get("as_of"))
    if section in AS_OF_SECTIONS and not as_of_text:
        issues.append(_issue("warn", "missing-as-of", f"「{SECTION_NAMES.get(section, section)}」栏目的文章建议填写数据截止日 as_of（YYYY-MM-DD），方便读者判断时效。", field="as_of"))

    series = _text(data.get("series"))
    if series:
        order = _series_order(data.get("series_order"))
        if order <= 0:
            raw_order = data.get("series_order")
            shown = "未填写" if raw_order in (None, "") else _short(raw_order, 20)
            issues.append(_issue("warn", "missing-series-order", f"文章属于系列「{_short(series, 30)}」，但 series_order 不是 1–9999 的正整数（当前：{shown}）；排序时会排到系列末尾。", field="series_order"))

    if section == "economics":
        content = _text(data.get("content"))
        for number, spec in enumerate(re.findall(r"(?ms)^~~~chart[ \t]*\n(.*?)^~~~[ \t]*$", content),1):
            missing = [label for key,label in (("source","来源"),("as_of","截止日期"),("method","口径"),("unit","单位"))
                       if not re.search(r"(?mi)^ *"+key+r" *: *\S",spec)]
            if missing:
                issues.append(_issue("warn","chart-context",f"图表 {number} 建议核对："+"、".join(missing),field="content"))
        if "~~~backtest" in content and not re.search("样本外|out.of.sample",content,re.I):
            issues.append(_issue("warn","out-of-sample","请说明样本外验证情况及回测局限",field="content"))
        if re.search(r"synthetic|模拟数据",content,re.I) and not re.search("合成示例|仅供演示|illustrative",content,re.I):
            issues.append(_issue("warn","synthetic-label","如为合成数据，请清楚标注示例性质",field="content"))
    sources = data.get("sources")
    if isinstance(sources, str):
        sources = [line for line in sources.splitlines() if line.strip()]
    if isinstance(sources, (list, tuple)):
        for index, item in enumerate(sources):
            org, url, has_slot = _source_url(item)
            if not has_slot or not url:
                continue
            if not SOURCE_URL_RE.match(url):
                label = f"来源「{_short(org, 30)}」" if org else f"第 {index + 1} 条来源"
                issues.append(_issue("warn", "invalid-source-url", f"{label}的链接不是有效的 http(s) 地址：{_short(url, 60)}", field="sources"))


# ---------------------------------------------------------------------------
# 日期格式
# ---------------------------------------------------------------------------


def _check_dates(data: dict, issues: list[dict]) -> None:
    raw_date = data.get("date")
    if not _iso_date(raw_date):
        shown = _short(raw_date, 40) if raw_date not in (None, "") else "（空）"
        issues.append(_issue("error", "bad-date", f"date 不是有效的 ISO 日期（应为 YYYY-MM-DD）：{shown}", field="date"))
    raw_as_of = data.get("as_of")
    if raw_as_of not in (None, "") and _text(raw_as_of) and not _iso_date(raw_as_of):
        issues.append(_issue("error", "bad-as-of", f"as_of 不是有效的 ISO 日期（应为 YYYY-MM-DD）：{_short(raw_as_of, 40)}", field="as_of"))


# ---------------------------------------------------------------------------
# 排序 / 汇总 / 文本
# ---------------------------------------------------------------------------


def _sorted(issues: list[dict]) -> list[dict]:
    """字段级问题（line=None）在前，正文问题按行号升序；同级保持检查顺序。"""

    indexed = list(enumerate(issues))
    indexed.sort(key=lambda pair: (0 if pair[1].get("line") is None else 1, pair[1].get("line") or 0, pair[0]))
    return [item for _, item in indexed]


def _iter_issues(issues: object) -> list[dict]:
    items: list[dict] = []
    try:
        for item in issues or []:  # type: ignore[union-attr]
            if isinstance(item, dict):
                items.append(item)
    except TypeError:
        return []
    return items


def summarize(issues: list[dict]) -> dict:
    """统计各级别数量：``{"errors": n, "warnings": n, "infos": n}``。"""

    counts = {"errors": 0, "warnings": 0, "infos": 0}
    for item in _iter_issues(issues):
        level = item.get("level")
        if level == "error":
            counts["errors"] += 1
        elif level == "warn":
            counts["warnings"] += 1
        elif level == "info":
            counts["infos"] += 1
    return counts


def has_errors(issues: list[dict]) -> bool:
    """是否存在阻断发布的 error。"""

    return summarize(issues)["errors"] > 0


def to_text(issues: list[dict]) -> str:
    """把问题列表渲染成可直接打印的中文文本。"""

    items = _iter_issues(issues)
    counts = summarize(items)
    header = f"发布前检查：{counts['errors']} 个错误，{counts['warnings']} 个警告，{counts['infos']} 条提示"
    if not items:
        return header + "\n未发现问题。"
    lines = [header]
    for item in items:
        level = LEVEL_LABELS.get(str(item.get("level")), "提示")
        code = item.get("code") or "-"
        where: list[str] = []
        line = item.get("line")
        if isinstance(line, int) and line > 0:
            where.append(f"第 {line} 行")
        field = item.get("field")
        if field:
            where.append(str(field))
        location = f"（{' · '.join(where)}）" if where else ""
        lines.append(f"{level} [{code}]{location}：{item.get('message') or ''}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def run(payload: dict, *, posts: list | None = None, base: Path | None = None) -> list[dict]:
    """对 Studio 的 collectPayload 结构执行全部发布前检查。

    :param payload: ``title,title_en,summary,summary_en,content,content_en,slug,date,
        section,tags,cover,draft,as_of,series,series_order,sources``（缺字段按空处理）。
    :param posts: 可选的全部文章（Post 或含 slug/content/content_en 的 dict），
        用于在未构建的站点上校验文章链接与锚点。
    :param base: 可选站点根目录（含 posts/、static/、dist/）；None 时跳过存在性检查。
    :return: 问题列表，字段级问题在前、正文问题按行号升序。
    """

    issues: list[dict] = []
    try:
        if not isinstance(payload, dict):
            issues.append(_issue("info", "invalid-payload", "检查入参不是字典（应为 Studio 的 collectPayload 结构），已按空内容处理。"))
            data: dict = {}
        else:
            data = payload
        base_path = _base_path(base, issues)
        ctx = _Context(data, base_path, posts)
        _check_fields(data, issues)
        _check_links_and_images(data, issues, ctx)
        _check_formulas(data, issues)
        _check_privacy(data, issues)
        _check_section_rules(data, issues)
        _check_dates(data, issues)
    except Exception as exc:  # noqa: BLE001 - 发布前检查不允许把异常抛给调用方
        issues.append(_issue("info", "preflight-incomplete", f"检查过程中出现异常，部分检查未完成：{type(exc).__name__}。请检查 payload 字段类型。"))
    return _sorted(issues)
