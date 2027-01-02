"""摄影 / 音乐元数据的解析与渲染（V4.1，V4.2 增加英文标签）。

供 ``build.py`` 与 ``studio.py`` 调用；只依赖标准库与同仓库的 ``library.py``。

* ``parse_album_meta(value)``  白名单解析摄影元数据（shot_date / camera / lens / film / caption）。
  ``gps``、``location``、经纬度、海拔、城市、地址等位置字段无论以什么形式出现都会被丢弃，
  返回值里连键名都不会留下。
* ``parse_music_meta(value)``  白名单解析音乐元数据（work / artist / album / year / score / audio / notes）。
  ``score`` / ``audio`` / ``notes`` 只接受 ``http(s)://`` 外链或站内相对路径；
  ``javascript:`` / ``data:`` / ``vbscript:`` / ``file:`` 等协议、协议相对地址 ``//host``、
  含 ``..``（包括 ``%2e%2e`` 这类编码形式）或反斜杠的路径一律丢弃。
* ``album_markup(meta, lang=None)``  复用 ``library.album_meta_markup``；
  ``lang="en"`` 时字段标签为 Shot / Camera / Lens / Film / Caption，默认中文。
* ``music_markup(meta, lang=None)``  复用 ``library.music_links_markup`` 渲染站内相对链接，
  并额外显示 work / artist / album / year；http(s) 外链单独渲染为带 ``rel="noopener"`` 的链接。
  ``lang="en"`` 时标签为 Work / Artist / Album / Year / Score / Recording / Notes，默认中文。

``lang`` 的取值规则见 ``library.resolve_lang``：``"en"`` 强制英文，``"zh"`` 强制中文，
省略或 ``None`` 时跟随 ``languages.en()`` 上下文（默认中文）。无论语言如何，白名单与
链接校验规则完全相同，GPS / 位置字段永远不会被输出。

Front matter 约定
=================

``build.parse_front_matter`` 只支持标量、行内列表与缩进 ``- item`` 列表，不支持嵌套映射，
因此 ``album`` / ``music`` 都写成「键=值」字符串列表（推荐缩进列表，与 ``sources`` / ``revisions`` 一致）::

    album:
      - "shot_date=2025-10-01"
      - "camera=Nikon FM2"
      - "lens=50mm f/1.4"
      - "film=Kodak Portra 400"
      - "caption=秋日午后，窗边的光。"
    music:
      - "work=夜曲"
      - "artist=Edward"
      - "album=夜曲集"
      - "year=2026"
      - "score=static/music/nocturne.pdf"
      - "audio=https://example.com/nocturne.mp3"

也接受行内列表（``album: ["shot_date=2025-10-01", "camera=Nikon FM2"]``）。
列表项按第一个 ``=`` 切分，值里可以再出现 ``=``；也兼容 ``键: 值`` 写法。
调用方也可以直接把 payload 里的 dict 交给 ``parse_*``，无需先转成字符串。

写 front matter 时可用 :func:`album_front_matter` / :func:`music_front_matter` 取得
规范化的 ``键=值`` 行，再逐行 ``json.dumps(..., ensure_ascii=False)``。
"""

from __future__ import annotations

import html
import json
import re
from urllib.parse import unquote

import library

__all__ = [
    "ALBUM_KEYS",
    "MUSIC_KEYS",
    "MUSIC_LINK_KEYS",
    "MUSIC_INFO_LABELS",
    "MUSIC_INFO_LABELS_EN",
    "parse_album_meta",
    "parse_music_meta",
    "album_markup",
    "music_markup",
    "album_front_matter",
    "music_front_matter",
]

#: 摄影元数据白名单（顺序即返回字典与页面的展示顺序）。
ALBUM_KEYS = ("shot_date", "camera", "lens", "film", "caption")

#: 音乐元数据白名单：作品信息 + 关联链接。
MUSIC_KEYS = ("work", "artist", "album", "year", "score", "audio", "notes")

#: 音乐关联链接字段：只接受 http(s) 外链或站内相对路径。
MUSIC_LINK_KEYS = ("score", "audio", "notes")

#: 音乐作品信息的展示标签与顺序（链接字段的标签复用 library.MUSIC_FIELDS）。
MUSIC_INFO_LABELS = (
    ("work", "作品"),
    ("artist", "艺术家"),
    ("album", "专辑"),
    ("year", "发行年份"),
)

#: 音乐作品信息在英文页面的展示标签与顺序（V4.2）。
MUSIC_INFO_LABELS_EN = (
    ("work", "Work"),
    ("artist", "Artist"),
    ("album", "Album"),
    ("year", "Year"),
)

#: 单个元数据值的最大长度（字符）。超长部分截断，避免把整篇正文塞进 front matter。
MAX_VALUE_LENGTH = 500

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):")
_HTTP_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
_YEAR_RE = re.compile(r"^[0-9]{4}$")
_QUOTES = "\"'"


# ---------------------------------------------------------------------------
# 基础清洗
# ---------------------------------------------------------------------------


def _text(value: object) -> str:
    """把任意标量收敛成单行文本：折叠空白、去掉控制字符、限制长度。

    容器（list / dict / set 等）、布尔与 None 视为空；int / float 转成字符串
    （``year: 2026`` 与 ``year: "2026"`` 等价）。与 ``library._text`` 的口径一致，
    额外做了控制字符清洗与长度上限。
    """

    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, str):
        text = value
    elif isinstance(value, (int, float)):
        text = str(value)
    else:
        return ""
    text = _CONTROL_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_VALUE_LENGTH]


def _key(value: object) -> str:
    """键名归一：小写、去空白，连字符/空格折成下划线（``Shot-Date`` → ``shot_date``）。"""

    if not isinstance(value, str):
        return ""
    return re.sub(r"[\s\-]+", "_", value.strip().lower())


def _find_separator(text: str, separator: str) -> int:
    """在引号之外找第一个分隔符；找不到返回 -1。"""

    quote = ""
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = ""
            continue
        if char in _QUOTES:
            quote = char
        elif char == separator:
            return index
    return -1


def _unquote(text: str) -> str:
    """去掉成对的外层引号；双引号内容按 JSON 字符串还原转义。"""

    value = text.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in _QUOTES:
        if value[0] == '"':
            try:
                parsed = json.loads(value)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, str):
                return parsed
        return value[1:-1]
    return value


def _split_quoted(text: str, separators: str) -> list[str]:
    """按分隔符切分，但不切分引号内的内容。"""

    parts: list[str] = []
    buffer: list[str] = []
    quote = ""
    for char in text:
        if quote:
            buffer.append(char)
            if char == quote:
                quote = ""
            continue
        if char in _QUOTES:
            quote = char
            buffer.append(char)
        elif char in separators:
            parts.append("".join(buffer))
            buffer = []
        else:
            buffer.append(char)
    parts.append("".join(buffer))
    return [part.strip() for part in parts if part.strip()]


def _pair_from_text(text: object) -> tuple[str, str] | None:
    """把 ``键=值`` / ``键: 值`` 文本解析成 ``(key, raw_value)``；无法识别返回 None。"""

    if not isinstance(text, str):
        return None
    raw = _unquote(text.strip())
    if not raw:
        return None
    index = _find_separator(raw, "=")
    if index < 0:
        index = _find_separator(raw, ":")
    if index <= 0:
        return None
    key = _key(raw[:index])
    if not key:
        return None
    return key, _unquote(raw[index + 1 :])


def _pairs(value: object) -> list[tuple[str, object]]:
    """把 dict / 列表 / 字符串统一展开成 ``(key, raw_value)`` 列表。

    支持的输入形态：

    * ``dict``（payload / post 对象）；
    * ``list`` / ``tuple``：元素可以是 ``"键=值"`` 字符串、``(键, 值)`` 二元组或 dict；
    * ``str``：JSON 对象 / JSON 数组字符串、``{键: 值, ...}`` 宽松映射、
      以换行 / ``;`` / ``；`` 分隔的 ``键=值`` 串；单行 ``a=1, b=2`` 只有在每一段
      都能解析成键值对时才按逗号切分（避免把含逗号的 caption 切碎）。
    """

    if value is None or isinstance(value, bool):
        return []
    if isinstance(value, dict):
        pairs: list[tuple[str, object]] = []
        for raw_key, raw_value in value.items():
            key = _key(raw_key)
            if key:
                pairs.append((key, raw_value))
        return pairs
    if isinstance(value, (list, tuple)):
        pairs = []
        for item in value:
            if isinstance(item, dict):
                pairs.extend(_pairs(item))
            elif isinstance(item, (list, tuple)):
                if len(item) == 2 and isinstance(item[0], str):
                    pairs.append((_key(item[0]), item[1]))
            elif isinstance(item, str):
                pair = _pair_from_text(item)
                if pair:
                    pairs.append(pair)
        return pairs
    if not isinstance(value, str):
        return []

    text = value.lstrip("\ufeff").strip()
    if not text:
        return []

    if text[0] in "{[":
        parsed: object = None
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, (dict, list)):
            return _pairs(parsed)
        if text[0] == "{":
            # 宽松的 {key: value, ...} 写法：去掉花括号后按引号外的逗号切分。
            inner = text[1:-1] if text.endswith("}") else text[1:]
            pairs = []
            for chunk in _split_quoted(inner, ",，"):
                pair = _pair_from_text(chunk)
                if pair:
                    pairs.append(pair)
            return pairs

    chunks = _split_quoted(text, "\n;；")
    if len(chunks) == 1 and ("," in text or "，" in text):
        comma_chunks = _split_quoted(text, ",，")
        if len(comma_chunks) > 1 and all(_pair_from_text(chunk) for chunk in comma_chunks):
            chunks = comma_chunks
    pairs = []
    for chunk in chunks:
        pair = _pair_from_text(chunk)
        if pair:
            pairs.append(pair)
    return pairs


# ---------------------------------------------------------------------------
# 摄影元数据
# ---------------------------------------------------------------------------


def parse_album_meta(value: object) -> dict[str, str]:
    """解析摄影元数据，只保留白名单键，返回 ``str -> str``。

    ``value`` 可以是 dict（payload / post 对象）、front matter 字符串或字符串列表。
    白名单：``shot_date`` / ``camera`` / ``lens`` / ``film`` / ``caption``。
    ``gps`` / ``location`` / ``lat`` / ``lng`` / ``coordinates`` / ``altitude`` /
    ``city`` / ``address`` / ``geo`` 等位置字段不在白名单内，直接丢弃（值不会被读取或保存）。
    空值、布尔、容器值会被跳过；键名大小写与连字符写法会被归一；返回值按白名单顺序排列。
    """

    collected: dict[str, str] = {}
    for key, raw in _pairs(value):
        if key not in ALBUM_KEYS:
            continue
        text = _text(raw)
        if text:
            collected[key] = text
    return {key: collected[key] for key in ALBUM_KEYS if key in collected}


def album_markup(meta: object, lang: object = None) -> str:
    """把摄影元数据渲染成 ``<dl class="album-meta">``；复用 ``library.album_meta_markup``。

    先经 :func:`parse_album_meta` 过白名单，再交给 library 转义与排版；没有可展示字段时返回空串。
    ``lang="en"`` 时标签为 Shot / Camera / Lens / Film / Caption；默认（省略 / ``"zh"``）中文。
    GPS / 位置字段在两种语言下都会被丢弃，不会出现在返回值里。
    """

    clean = parse_album_meta(meta)
    if not clean:
        return ""
    return library.album_meta_markup(clean, lang=lang)


def album_front_matter(meta: object) -> list[str]:
    """返回可写入 front matter 的 ``键=值`` 行（只含白名单内的非空字段，顺序固定）。

    ``studio.serialize_post`` 建议写成缩进列表::

        album:
          - "shot_date=2025-10-01"
          - "camera=Nikon FM2"
    """

    clean = parse_album_meta(meta)
    return [f"{key}={clean[key]}" for key in ALBUM_KEYS if clean.get(key)]


# ---------------------------------------------------------------------------
# 音乐元数据
# ---------------------------------------------------------------------------


def _music_link(value: object) -> str:
    """校验音乐关联链接：只放行 http(s) 外链与站内相对路径，其余返回空串。

    * 协议地址：只接受 ``http://`` / ``https://``，且中间不能有空白；
    * 相对路径：不允许 ``//host``、反斜杠、控制字符；逐段解码后不允许 ``..``、
      编码后的斜杠/反斜杠；去掉开头的 ``/`` 与 ``./`` 统一成站内相对路径；
      查询串与锚点原样保留（路径段由 library 渲染时做百分号编码）。
    """

    raw = _text(value)
    if not raw:
        return ""
    if raw.startswith("//"):
        return ""
    scheme = _SCHEME_RE.match(raw)
    if scheme:
        if scheme.group(1).lower() not in {"http", "https"}:
            return ""
        return raw if _HTTP_RE.match(raw) else ""
    if "\\" in raw:
        return ""
    path_part = re.split(r"[?#]", raw, maxsplit=1)[0]
    suffix = raw[len(path_part) :]
    segments = [segment for segment in path_part.split("/") if segment not in ("", ".")]
    if not segments:
        return ""
    for segment in segments:
        plain = unquote(segment)
        if not plain or plain in {".", ".."}:
            return ""
        if "/" in plain or "\\" in plain or _CONTROL_RE.search(plain):
            return ""
    return "/".join(segments) + suffix


def _is_external(link: str) -> bool:
    """判断已通过校验的链接是否为 http(s) 外链。"""

    return bool(_HTTP_RE.match(link))


def _year(value: object) -> str:
    """发行年份只接受四位数字（``2026`` 或 ``"2026"``），其余丢弃。"""

    text = _text(value)
    return text if _YEAR_RE.match(text) else ""


def parse_music_meta(value: object) -> dict[str, str]:
    """解析音乐元数据，只保留白名单键，返回 ``str -> str``。

    白名单：``work`` / ``artist`` / ``album`` / ``year`` / ``score`` / ``audio`` / ``notes``。
    ``year`` 必须是四位数字；``score`` / ``audio`` / ``notes`` 只接受 http(s) 外链或
    站内相对路径（见 :func:`_music_link`）。空值与非法值会被跳过，返回值按白名单顺序排列。
    """

    collected: dict[str, str] = {}
    for key, raw in _pairs(value):
        if key not in MUSIC_KEYS:
            continue
        if key in MUSIC_LINK_KEYS:
            text = _music_link(raw)
        elif key == "year":
            text = _year(raw)
        else:
            text = _text(raw)
        if text:
            collected[key] = text
    return {key: collected[key] for key in MUSIC_KEYS if key in collected}


def music_markup(meta: object, lang: object = None) -> str:
    """渲染音乐元数据：作品信息 ``<dl class="music-meta">`` + 关联链接 ``<ul class="music-links">``。

    * 作品 / 艺术家 / 专辑 / 发行年份：转义后输出为 ``<dl class="music-meta">`` 的
      ``<div class="music-meta-row"><dt>标签</dt><dd>值</dd></div>``；
    * 站内相对链接：完全交给 ``library.music_links_markup``（逐段百分号编码、转义）；
    * http(s) 外链：library 只接受站内相对路径，因此外链在这里单独渲染成
      ``<ul class="music-links music-links--external">``，带 ``target="_blank"`` 与
      ``rel="noopener noreferrer"``；
    * ``lang="en"`` 时标签为 Work / Artist / Album / Year / Score / Recording / Notes，
      列表 ``aria-label`` 也切英文；默认（省略 / ``"zh"``）中文；
    * 没有任何有效字段时返回空串。
    """

    clean = parse_music_meta(meta)
    if not clean:
        return ""
    english = library.resolve_lang(lang) == "en"
    info_labels = MUSIC_INFO_LABELS_EN if english else MUSIC_INFO_LABELS
    link_fields = library.MUSIC_FIELDS_EN if english else library.MUSIC_FIELDS
    parts: list[str] = []

    info_rows: list[str] = []
    for key, label in info_labels:
        value = clean.get(key, "")
        if not value:
            continue
        info_rows.append(
            f'<div class="music-meta-row"><dt>{label}</dt><dd>{html.escape(value)}</dd></div>'
        )
    if info_rows:
        parts.append(f'<dl class="music-meta">{"".join(info_rows)}</dl>')

    relative: dict[str, str] = {}
    external: dict[str, str] = {}
    for key in MUSIC_LINK_KEYS:
        link = clean.get(key, "")
        if not link:
            continue
        if _is_external(link):
            external[key] = link
        else:
            relative[key] = link
    if relative:
        parts.append(library.music_links_markup(relative, lang=lang))
    if external:
        items: list[str] = []
        for key, label in link_fields:
            href = external.get(key, "")
            if not href:
                continue
            items.append(
                f'<li class="music-link-item"><a class="music-link" href="{html.escape(href)}" '
                f'data-music-kind="{key}" target="_blank" rel="noopener noreferrer">{label}</a></li>'
            )
        if items:
            external_label = "Related score and recording" if english else "关联乐谱与录音"
            parts.append(
                f'<ul class="music-links music-links--external" aria-label="{external_label}">'
                f'{"".join(items)}</ul>'
            )
    return "".join(parts)


def music_front_matter(meta: object) -> list[str]:
    """返回可写入 front matter 的 ``键=值`` 行（只含白名单内的非空字段，顺序固定）。"""

    clean = parse_music_meta(meta)
    return [f"{key}={clean[key]}" for key in MUSIC_KEYS if clean.get(key)]
