#!/usr/bin/env python3
"""Edward's Notes 本地研究快照库（V4.1 财经与量化研究工作台）。

把作者**明确提供**的公开研究数据（CSV 文本或行列表）按名称保存为带版本的 JSON 快照，
全部只依赖标准库：不联网、不读取文章/私稿/``.studio-state/``，也不会写
``<base>/research/snapshots`` 之外的任何路径。快照文件可以随仓库公开提交，因此只应
放入作者选定的公开数据（例如公开指数收盘价、公开宏观序列），不要放真实持仓、客户
信息或未公开的私稿内容。

公开接口
--------
* ``StoreError``：所有校验/读写错误（``ValueError`` 子类，消息为中文）。
* ``snapshot_dir(base)``：快照根目录 ``<base>/research/snapshots``（只拼路径，不创建目录）。
* ``save_snapshot(base, payload)``：保存为新版本，返回快照字典（含 id/name/version/hash/path/revision…）。
* ``list_snapshots(base, name=None)``：摘要列表；先按 name 升序，同一 name 下 version 倒序（最新在前）。
* ``get_snapshot(base, name, version)``：读取单个版本（含 rows 与 data）。
* ``compare_snapshots(base, name, v1, v2)``：按第一列行键做行级 diff。
* ``export_snapshot(base, name, version, fmt="csv")``：只导出选中的单一版本，返回 ``{filename, content, …}``。
* ``handle(base, request)``：``/api/manage/research`` 的 op 分发（list/get/save/compare/export），
  成功返回响应字典，失败抛 ``StoreError``。

数据约定
--------
``payload``::

    {"name": "csi300-daily",          # 必填，slug：小写字母/数字/-/_，1–64 个字符
     "source": "中证指数有限公司",     # 选填，最多 500 字
     "collected_at": "2026-12-31",    # 选填，YYYY-MM-DD
     "period": "2026-01 至 2026-12",  # 选填，最多 200 字
     "data": "date, close\\n2026-12-30, 4011.07\\n2026-12-31, 4011.07",  # 必填
     "note": "收盘价，不复权"}         # 选填，最多 4000 字

* ``data`` 为 CSV 文本（逗号、制表符或全角逗号分隔）或行列表；**第一行是表头**，其余每行
  是一条数据，第一列是行键（非空且唯一）。列表写法示例：
  ``[["date", "close"], ["2026-12-30", "4011.07"], ["2026-12-31", "4011.07"]]``；
  也接受 ``[{"date": "2026-12-30", "close": "4011.07"}, …]``（键按首次出现顺序作表头）。
* 与 ``charts.py`` 的 ``~~~chart`` 数据行一致：单元格内不支持逗号或引号转义，数值不要写
  千分位逗号。行列表里的数字会转成文本保存。
* 规范化：每个单元格去首尾空白，每行写成 ``", ".join(单元格)``，行尾无空白，行间用 ``\\n``
  连接且末尾不带换行。哈希 = 规范化 CSV 文本的 UTF-8 SHA-256；同一数据重复保存哈希一致。
* 大小上限：规范化 CSV 文本 UTF-8 字节数 ≤ 2 MB（``MAX_DATA_BYTES = 2 * 1024 * 1024``）。
* 版本文件 ``research/snapshots/<name>/v<version>.json`` 用独占创建写入，已存在则绝不覆盖；
  版本号取该名称下现有 ``vN.json`` 的最大 N + 1（``v1``、``v2``……）。
* 快照 JSON 只包含作者提供的数据与元信息，不写入服务器绝对路径；``path`` 是相对 ``base``
  的 POSIX 路径（如 ``research/snapshots/csi300-daily/v1.json``）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

__all__ = [
    "StoreError",
    "MAX_DATA_BYTES",
    "snapshot_dir",
    "save_snapshot",
    "list_snapshots",
    "get_snapshot",
    "compare_snapshots",
    "export_snapshot",
    "handle",
]

# 快照文件结构版本；以后改字段时递增，并在读取时给出中文提示。
SCHEMA = 1
# 单份快照规范化 CSV 文本的 UTF-8 字节上限（2 MB）。
MAX_DATA_BYTES = 2 * 1024 * 1024
MAX_NAME_LENGTH = 64
MAX_SOURCE_LENGTH = 500
MAX_PERIOD_LENGTH = 200
MAX_NOTE_LENGTH = 4000
MAX_COLLECTED_LENGTH = 32

# 快照名称即目录名：只允许小写字母、数字、连字符、下划线，天然排除 "."、".."、斜杠与盘符。
_NAME_RE = re.compile(r"^[a-z0-9_-]{1,64}$")
# 版本文件：v1.json、v2.json……（不接受 v0、v01 或其它后缀）。
_VERSION_FILE_RE = re.compile(r"^v([1-9][0-9]*)\.json$")
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
# 与 charts.py 一致：半角逗号、制表符、全角逗号都是单元格分隔符。
# CSV 分隔符：半角逗号（RFC 4180）、制表符、全角逗号（旧版兼容）。
_CSV_DELIMITERS = ",\t，"
# Windows 保留设备名（con、nul、com1……）无法作为目录名，提前拒绝，保证快照可跨平台提交。
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{index}" for index in range(1, 10)}
    | {f"lpt{index}" for index in range(1, 10)}
)
# 导出格式别名；键为小写输入，值为规范格式名。
_EXPORT_FORMATS = {"csv": "csv", "json": "json", "md": "markdown", "markdown": "markdown"}
# 列表/摘要里返回的字段（不含 rows/data，避免列表接口过大）。
_SUMMARY_KEYS = (
    "id",
    "name",
    "version",
    "label",
    "hash",
    "source",
    "collected_at",
    "period",
    "note",
    "saved_at",
    "row_count",
    "columns",
    "revision",
)


class StoreError(ValueError):
    """研究快照库的校验/读写错误。消息为中文，调用方（Studio 路由）可直接展示。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _clip(value: Any, limit: int = 32) -> str:
    """把任意值收成一段适合放进错误消息的短文本（去掉控制字符，超长截断）。"""

    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)).strip()
    if len(text) > limit:
        text = text[:limit] + "…"
    return text or "（空）"


def _base_path(base: Any) -> Path:
    """把 ``base`` 收成 Path；明显无效时抛中文 ``StoreError``。"""

    if base is None:
        raise StoreError("仓库目录不能为空：请传入仓库根目录。")
    if isinstance(base, (bytes, bytearray)):
        raise StoreError("仓库目录无效：应为路径（str 或 pathlib.Path），不能是字节串。")
    if isinstance(base, str) and not base.strip():
        raise StoreError("仓库目录不能为空：请传入仓库根目录。")
    try:
        path = Path(base)
    except TypeError as exc:
        raise StoreError("仓库目录无效：应为路径（str 或 pathlib.Path）。") from exc
    if not str(path).strip():
        raise StoreError("仓库目录不能为空：请传入仓库根目录。")
    return path


def _utc_now() -> str:
    """当前 UTC 时间（秒精度 ISO 8601，带 Z）。"""

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(text: str) -> str:
    """规范化 CSV 文本的 SHA-256 十六进制摘要。"""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _store_root(base: Any) -> tuple[Path, Path]:
    """返回 ``(仓库根, 快照根)`` 的绝对路径；快照根若指向仓库之外则拒绝。"""

    root = _base_path(base).resolve()
    snap_root = (root / "research" / "snapshots").resolve()
    if snap_root == root or not snap_root.is_relative_to(root):
        raise StoreError("快照目录不在仓库内（research/snapshots 指向了仓库之外），已拒绝访问。")
    return root, snap_root


def _validate_name(name: Any) -> str:
    """校验并返回快照名称（slug）。"""

    if name is None:
        raise StoreError("缺少快照名称 name：请填写小写字母、数字、连字符（-）或下划线（_）。")
    if not isinstance(name, str):
        raise StoreError("快照名称必须是文本：只允许小写字母、数字、连字符（-）和下划线（_）。")
    clean = name.strip()
    if not clean:
        raise StoreError("快照名称不能为空：请填写小写字母、数字、连字符（-）或下划线（_）。")
    if not _NAME_RE.match(clean):
        raise StoreError(
            f"快照名称不合法：「{_clip(clean)}」；只允许小写字母、数字、连字符（-）和下划线（_），"
            f"长度 1–{MAX_NAME_LENGTH}，不能包含路径分隔符、点号、空格或中文。"
        )
    if clean in _RESERVED_NAMES:
        raise StoreError(f"快照名称「{clean}」是系统保留名，请换一个名称（例如加后缀 -data）。")
    return clean


def _coerce_version(value: Any, what: str = "version") -> int:
    """把版本号收成正整数；接受 int 或纯数字字符串，拒绝 bool、0、负数与小数。"""

    if value is None:
        raise StoreError(f"缺少 {what}：必须是正整数（如 1、2）。")
    if isinstance(value, bool):
        raise StoreError(f"{what} 必须是正整数（如 1、2）：收到「{_clip(value)}」。")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        number = int(value.strip())
    else:
        raise StoreError(f"{what} 必须是正整数（如 1、2）：收到「{_clip(value)}」。")
    if number < 1:
        raise StoreError(f"{what} 必须是正整数（如 1、2）：收到「{_clip(value)}」。")
    return number


def _text_field(
    payload: dict,
    key: str,
    label: str,
    limit: int,
    *,
    multiline: bool = False,
) -> str:
    """读取一个选填文本字段：统一换行、去首尾空白、单行字段折叠换行、限制长度。"""

    value = payload.get(key)
    if value is None:
        return ""
    if isinstance(value, bool):
        raise StoreError(f"{label} 必须是文本，不能是布尔值。")
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        raise StoreError(f"{label} 必须是文本。")
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    if not multiline:
        text = re.sub(r"[\n\t]+", " ", text)
    text = text.strip()
    if len(text) > limit:
        raise StoreError(f"{label} 过长：最多 {limit} 个字符（当前 {len(text)} 个）。")
    return text


def _validate_collected_at(value: str) -> str:
    """校验采集日期（选填；非空时必须是真实存在的 YYYY-MM-DD）。"""

    if not value:
        return ""
    match = _DATE_RE.match(value)
    if not match:
        raise StoreError(f"采集日期 collected_at 应为 YYYY-MM-DD：收到「{_clip(value)}」。")
    try:
        date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError as exc:
        raise StoreError(f"采集日期 collected_at 不是真实存在的日期：「{_clip(value)}」。") from exc
    return value


# ---------------------------------------------------------------------------
# 数据规范化
# ---------------------------------------------------------------------------


def _parse_quoted(text: str, start: int) -> tuple[str, int] | None:
    """从 ``text[start] == '"'`` 尝试解析一个完整的引号字段（RFC 4180 双引号转义）。

    只有闭合引号后面（跳过空格）紧跟分隔符或行尾，才算合法的引号字段并返回
    ``(字段值, 分隔符/行尾位置)``；否则返回 ``None``，按普通文本处理（兼容旧数据里
    把引号当字面字符的写法，例如标签 ``"引号" & <b>``）。
    """

    out: list[str] = []
    index = start + 1
    length = len(text)
    while index < length:
        char = text[index]
        if char == '"':
            if index + 1 < length and text[index + 1] == '"':
                out.append('"')
                index += 2
                continue
            index += 1
            while index < length and text[index] == " ":
                index += 1
            if index >= length or text[index] in _CSV_DELIMITERS or text[index] == "\n":
                return "".join(out), index
            return None
        out.append(char)
        index += 1
    return None


def _split_cells(line: str) -> list[str]:
    """拆一行 CSV：支持 RFC 4180 引号字段，同时兼容旧的逗号/制表符/全角逗号与字面引号。

    未加引号的单元格去首尾空白；引号字段保留内部逗号、制表符、全角逗号与转义后的双引号。
    行尾的空格/制表符视为空白（旧快照的行尾空白写法等价），不产生额外空列。
    """

    text = str(line)
    cells: list[str] = []
    index = 0
    length = len(text)
    while True:
        while index < length and text[index] == " ":
            index += 1
        if index < length and text[index] == '"':
            parsed = _parse_quoted(text, index)
            if parsed is not None:
                value, index = parsed
                cells.append(value)
                if index >= length:
                    break
                if text[index] == "\t" and not text[index + 1:].strip(" \t"):
                    break
                index += 1
                if index >= length:
                    cells.append("")
                    break
                continue
        end = index
        while end < length and text[end] not in _CSV_DELIMITERS:
            end += 1
        cells.append(text[index:end].strip())
        if end >= length:
            break
        if text[end] == "\t" and not text[end + 1:].strip(" \t"):
            break
        index = end + 1
        if index >= length:
            cells.append("")
            break
    return cells


def _parse_csv_text(text: str) -> list[list[str]]:
    """把 CSV 文本解析成行列表（RFC 4180 引号、``""`` 转义、字段内逗号/换行、BOM、CRLF）。

    * 引号字段：以 ``"`` 开头、``""`` 表示字面引号、闭合引号后只能是分隔符/行尾/空白；
      字段内可含逗号、制表符、全角逗号与换行（换行保留在单元格内）。
    * 未加引号的字段去首尾空白，兼容旧版的逗号/制表符/全角逗号分隔与行尾空白。
    * 空行（所有单元格都为空）忽略；末尾无换行也可解析。
    """

    text = str(text).lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    rows: list[list[str]] = []
    row: list[str] = []
    field: list[str] = []
    quoted = False
    index = 0
    length = len(text)

    def end_field() -> None:
        nonlocal field, quoted
        value = "".join(field)
        row.append(value if quoted else value.strip())
        field = []
        quoted = False

    def end_row() -> None:
        end_field()
        if any(cell != "" for cell in row):
            rows.append(list(row))
        row.clear()

    while index < length:
        char = text[index]
        if char == '"' and not quoted and not "".join(field).strip():
            # 只在字段开头尝试引号字段；``"引号" & <b>`` 这类旧的字面引号写法因闭合引号后
            # 不是分隔符而退回普通文本，保持与旧快照/旧图表标签的兼容。
            parsed = _parse_quoted(text, index)
            if parsed is not None:
                value, index = parsed
                field = list(value)
                quoted = True
                continue
        if char == "\t":
            # 行尾空白（空格/制表符）不算分隔符：旧快照允许行尾有空白。
            look = index + 1
            while look < length and text[look] in " \t":
                look += 1
            if look >= length or text[look] == "\n":
                index = look
                continue
            end_field()
            index += 1
            continue
        if char in ",，":
            end_field()
            index += 1
            continue
        if char == "\n":
            end_row()
            index += 1
            continue
        field.append(char)
        index += 1
    if quoted or field or row:
        end_row()
    return rows


def _normalize_rows(data: Any) -> tuple[list[str], list[list[str]]]:
    """把 CSV 文本或行列表规范化成 ``(表头, 数据行)``。

    * 文本：去 BOM、统一换行、丢弃空行，按 RFC 4180 解析（引号、``""`` 转义、字段内逗号/
      换行），并兼容旧的逗号/制表符/全角逗号分隔；第一行是表头。
    * 行列表：第一行是表头（数组或文本行）；也接受整表为对象列表（键作表头）。
    * 表头每列非空；每条数据行列数与表头一致；第一列（行键）非空且唯一；至少一行数据。
    """

    if isinstance(data, str):
        text = data.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
        raw_size = len(text.encode("utf-8"))
        if raw_size > MAX_DATA_BYTES * 2:
            raise StoreError(
                f"数据过大：CSV 文本约 {raw_size} 字节，超过 {MAX_DATA_BYTES} 字节（2 MB）上限。"
                "请精简数据或拆分成多份快照。"
            )
        table = _parse_csv_text(text)
        if not table:
            raise StoreError("数据为空：请提供含表头的 CSV 文本（至少一行表头和一行数据）。")
    elif isinstance(data, (list, tuple)):
        if not data:
            raise StoreError("数据为空：请提供至少一行表头和一行数据。")
        if all(isinstance(item, dict) for item in data):
            header: list[str] = []
            for item in data:
                for key in item.keys():
                    column = str(key).strip()
                    if column and column not in header:
                        header.append(column)
            if not header:
                raise StoreError("数据为空：行对象没有任何可用字段。")
            table = [header]
            for index, item in enumerate(data, 1):
                row: list[str] = []
                # 键名去首尾空白后再匹配表头（" date " 与 "date" 视为同一列）。
                lookup: dict[str, Any] = {}
                for raw_key, raw_value in item.items():
                    lookup[str(raw_key).strip()] = raw_value
                for key in header:
                    value = lookup.get(key, "")
                    if value is None:
                        row.append("")
                    elif isinstance(value, bool):
                        row.append("true" if value else "false")
                    elif isinstance(value, (list, tuple, dict, set)):
                        raise StoreError(
                            f"数据第 {index} 行的「{key}」应为单个值，不能是列表或对象。"
                        )
                    else:
                        row.append(str(value))
                table.append(row)
        else:
            table = []
            for index, item in enumerate(data, 1):
                if isinstance(item, str):
                    line = item.strip()
                    if line:
                        table.append(_split_cells(line))
                    continue
                if isinstance(item, (list, tuple)):
                    cells: list[str] = []
                    for cell in item:
                        if cell is None:
                            cells.append("")
                        elif isinstance(cell, bool):
                            cells.append("true" if cell else "false")
                        elif isinstance(cell, (list, tuple, dict, set)):
                            raise StoreError(
                                f"数据第 {index} 行的单元格应为文本或数字，不能嵌套列表或对象。"
                            )
                        else:
                            cells.append(str(cell))
                    if any(cell.strip() for cell in cells):
                        table.append(cells)
                    continue
                if isinstance(item, dict):
                    raise StoreError(
                        "数据行格式不一致：行列表要么全部是对象，要么全部是数组或 CSV 文本行。"
                    )
                raise StoreError(
                    f"数据第 {index} 行格式不支持：应为单元格数组或 CSV 文本行。"
                )
        if not table:
            raise StoreError("数据为空：请提供至少一行表头和一行数据。")
    else:
        raise StoreError("数据格式不支持：data 应为 CSV 文本或行列表（第一行是表头）。")

    header = [str(cell).strip() for cell in table[0]]
    if not any(header):
        raise StoreError("数据为空：表头没有任何列名。")
    for index, column in enumerate(header, 1):
        if not column:
            raise StoreError(f"表头第 {index} 列为空：请为每一列填写列名。")

    rows: list[list[str]] = []
    seen: dict[str, int] = {}
    for offset, raw_row in enumerate(table[1:], 1):
        row = [str(cell).strip() for cell in raw_row]
        if len(row) != len(header):
            raise StoreError(
                f"数据第 {offset} 行有 {len(row)} 列，与表头 {len(header)} 列不一致；"
                "请检查是否有未加引号的逗号、空列或缺失的单元格。"
            )
        key = row[0]
        if not key:
            raise StoreError(f"数据第 {offset} 行第一列为空：第一列是行键，不能为空。")
        if key in seen:
            raise StoreError(
                f"数据第 {offset} 行的行键「{_clip(key)}」与第 {seen[key]} 行重复："
                "第一列作为行键必须唯一。"
            )
        seen[key] = offset
        rows.append(row)
    if not rows:
        raise StoreError("数据为空：只有表头，至少还需要一行数据。")
    return header, rows


def _csv_cell(cell: str) -> str:
    """规范化 CSV 的单元格：含分隔符/引号/换行时按 RFC 4180 加引号并转义 ``"``。

    普通单元格原样输出，因此旧快照（单元格不含这些字符）的规范文本与哈希完全不变。
    """

    if any(char in cell for char in ',"\n\r\t，'):
        return '"' + cell.replace('"', '""') + '"'
    return cell


def _legacy_csv(columns: list[str], rows: list[list[str]]) -> str:
    """V4.1 及以前的规范化文本（不做引号转义），仅用于校验/兼容旧快照文件。"""

    return "\n".join([", ".join(columns)] + [", ".join(row) for row in rows])


def _canonical_csv(columns: list[str], rows: list[list[str]]) -> str:
    """规范化的 CSV 行文本：每行 ``", ".join(单元格)``（特殊字符按 RFC 4180 加引号），
    行间 ``\\n``，末尾无换行。普通单元格的输出与旧版完全一致。"""

    return "\n".join(
        [", ".join(_csv_cell(cell) for cell in columns)]
        + [", ".join(_csv_cell(cell) for cell in row) for row in rows]
    )


# ---------------------------------------------------------------------------
# 行级 diff
# ---------------------------------------------------------------------------


def _diff_rows(
    columns_before: list[str],
    rows_before: list[list[str]],
    columns_after: list[str],
    rows_after: list[list[str]],
) -> dict[str, Any]:
    """按第一列行键对比两版数据，返回新增/删除/修改的行数与明细。"""

    before = {row[0]: row for row in rows_before}
    after = {row[0]: row for row in rows_after}
    added = [{"key": row[0], "cells": list(row)} for row in rows_after if row[0] not in before]
    removed = [{"key": row[0], "cells": list(row)} for row in rows_before if row[0] not in after]
    changed = [
        {"key": row[0], "before": list(before[row[0]]), "after": list(row)}
        for row in rows_after
        if row[0] in before and before[row[0]] != list(row)
    ]
    return {
        "added": len(added),
        "removed": len(removed),
        "changed": len(changed),
        "rows_before": len(rows_before),
        "rows_after": len(rows_after),
        "added_rows": added,
        "removed_rows": removed,
        "changed_rows": changed,
        "columns_before": list(columns_before),
        "columns_after": list(columns_after),
        "header_changed": list(columns_before) != list(columns_after),
        "order_changed": [row[0] for row in rows_before] != [row[0] for row in rows_after],
    }


def _diff_summary(
    diff: dict[str, Any],
    left_label: str,
    right_label: str,
    *,
    identical: bool,
) -> str:
    """把 diff 写成一句中文摘要。"""

    added, removed, changed = diff["added"], diff["removed"], diff["changed"]
    before, after = diff["rows_before"], diff["rows_after"]
    if identical:
        return f"{left_label} 与 {right_label} 相同：无变化（{after} 行）"
    if not (added or removed or changed):
        if diff["header_changed"] and diff["order_changed"]:
            reason = "表头与行顺序不同"
        elif diff["header_changed"]:
            reason = "仅表头不同"
        else:
            reason = "行顺序不同"
        return f"{right_label} 较 {left_label}：行内容无变化（{reason}）；行数 {before} → {after}"
    parts: list[str] = []
    if added:
        parts.append(f"新增 {added} 行")
    if removed:
        parts.append(f"删除 {removed} 行")
    if changed:
        parts.append(f"修改 {changed} 行")
    return f"{right_label} 较 {left_label}：" + "、".join(parts) + f"；行数 {before} → {after}"


def _build_revision(
    previous: dict[str, Any] | None,
    columns: list[str],
    rows: list[list[str]],
    new_version: int,
) -> dict[str, Any]:
    """生成新版本的修订摘要（与上一版对比；首个版本全部计为新增）。"""

    if previous is None:
        count = len(rows)
        return {
            "base_version": None,
            "added": count,
            "removed": 0,
            "changed": 0,
            "rows_before": 0,
            "rows_after": count,
            "summary": f"首个版本：共 {count} 行（全部为新增）",
        }
    diff = _diff_rows(previous["columns"], previous["rows"], columns, rows)
    current_hash = _sha256(_canonical_csv(columns, rows))
    summary = _diff_summary(
        diff,
        f"v{previous['version']}",
        f"v{new_version}",
        identical=previous["hash"] == current_hash,
    )
    return {
        "base_version": previous["version"],
        "added": diff["added"],
        "removed": diff["removed"],
        "changed": diff["changed"],
        "rows_before": diff["rows_before"],
        "rows_after": diff["rows_after"],
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# 读写快照文件
# ---------------------------------------------------------------------------


def _slug_dir(snap_root: Path, name: str) -> Path:
    """返回 ``<snap_root>/<name>`` 的真实路径；若目录链接指向快照库之外则拒绝。"""

    candidate = snap_root / name
    resolved = candidate.resolve()
    if resolved == snap_root or not resolved.is_relative_to(snap_root):
        raise StoreError(f"快照目录「{name}」指向快照库之外，已拒绝访问。")
    return resolved


def _read_record(path: Path, slug_dir: Path, name: str, version: int) -> dict[str, Any]:
    """读取并校验单个版本文件；不存在、损坏、被篡改或链接越界都抛中文 ``StoreError``。"""

    rel_name = f"{name}/v{version}.json"
    resolved = path.resolve()
    if resolved == slug_dir or not resolved.is_relative_to(slug_dir):
        raise StoreError(f"快照文件「{path.name}」指向快照库之外，已拒绝读取。")
    if not resolved.is_file():
        raise StoreError(f"快照不存在：{name} v{version}（未找到 {rel_name}）。")
    try:
        raw = resolved.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise StoreError(f"快照文件不是 UTF-8 文本：{rel_name}。") from exc
    except OSError as exc:
        raise StoreError(f"无法读取快照文件 {rel_name}：{exc.strerror or exc}。") from exc
    try:
        record = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StoreError(
            f"快照文件不是合法 JSON：{rel_name}（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）。"
        ) from exc
    return _validate_record(record, name, version, rel_name)


def _validate_record(record: Any, name: str, version: int, rel_name: str) -> dict[str, Any]:
    """校验快照文件结构、行数据与哈希；返回补全 id/label 后的字典。"""

    def corrupt(detail: str) -> StoreError:
        return StoreError(
            f"快照文件损坏：{rel_name}（{detail}）。请恢复该版本文件，或删除后重新保存快照。"
        )

    if not isinstance(record, dict):
        raise corrupt("顶层应为 JSON 对象")
    if record.get("schema") != SCHEMA:
        raise corrupt(f"schema 应为 {SCHEMA}，实际为「{_clip(record.get('schema'))}」")
    if record.get("name") != name or record.get("version") != version:
        raise corrupt("name/version 与文件所在位置不一致")
    stored_hash = record.get("hash")
    if not isinstance(stored_hash, str) or not _HEX_RE.match(stored_hash):
        raise corrupt("hash 缺失或格式错误")
    columns = record.get("columns")
    if (
        not isinstance(columns, list)
        or not columns
        or not all(isinstance(column, str) and column for column in columns)
    ):
        raise corrupt("columns 缺失或格式错误")
    rows = record.get("rows")
    if (
        not isinstance(rows, list)
        or not rows
        or not all(
            isinstance(row, list)
            and len(row) == len(columns)
            and all(isinstance(cell, str) for cell in row)
            for row in rows
        )
    ):
        raise corrupt("rows 缺失或格式错误")
    keys = [row[0] for row in rows]
    if any(not key for key in keys) or len(set(keys)) != len(keys):
        raise corrupt("rows 的行键为空或重复")
    data = record.get("data")
    if not isinstance(data, str):
        raise corrupt("data 缺失或不是文本")
    canonical = _canonical_csv(columns, rows)
    legacy = _legacy_csv(columns, rows)
    # 兼容旧快照：V4.1 的 data 是不加引号的 ", " 连接文本；普通单元格两种写法完全相同，
    # 只有单元格含逗号/引号/换行时才会不同，此时任一规范文本与 data 一致即可。
    if canonical != data and legacy != data:
        raise corrupt("data 与 rows 不一致，文件可能被手动修改")
    if stored_hash not in {_sha256(canonical), _sha256(legacy)}:
        raise corrupt("数据哈希校验失败，文件可能被手动修改")
    if record.get("row_count") != len(rows):
        raise corrupt("row_count 与 rows 数量不一致")
    revision = record.get("revision")
    if not isinstance(revision, dict) or not isinstance(revision.get("summary"), str):
        raise corrupt("revision 摘要缺失")
    for key in ("source", "collected_at", "period", "note", "saved_at"):
        if not isinstance(record.get(key), str):
            raise corrupt(f"{key} 缺失或不是文本")
    # id/label 是冗余字段，按 name/version 重新生成，不信任文件里的旧值。
    record["id"] = f"{name}-v{version}"
    record["label"] = f"v{version}"
    return record


def _load(base: Any, name: Any, version: Any) -> tuple[dict[str, Any], Path, Path]:
    """内部读取：返回 ``(快照, 文件路径, 仓库根)``。"""

    clean_name = _validate_name(name)
    number = _coerce_version(version)
    root, snap_root = _store_root(base)
    slug_dir = _slug_dir(snap_root, clean_name)
    path = slug_dir / f"v{number}.json"
    record = _read_record(path, slug_dir, clean_name, number)
    return record, path, root


def _existing_versions(slug_dir: Path) -> list[int]:
    """列出目录下所有 ``vN.json`` 条目的版本号（含同名目录/链接，用于避开版本号冲突）。"""

    versions: list[int] = []
    try:
        with os.scandir(slug_dir) as entries:
            for entry in entries:
                match = _VERSION_FILE_RE.match(entry.name)
                if match:
                    versions.append(int(match.group(1)))
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise StoreError(f"无法读取快照目录：{exc.strerror or exc}。") from exc
    return versions


def _summary(record: dict[str, Any], root: Path, path: Path) -> dict[str, Any]:
    """列表接口返回的摘要（不含 rows/data）。"""

    summary = {key: record[key] for key in _SUMMARY_KEYS}
    summary["path"] = path.relative_to(root).as_posix()
    summary["size"] = len(record["data"].encode("utf-8"))
    return summary


# ---------------------------------------------------------------------------
# 公开接口
# ---------------------------------------------------------------------------


def snapshot_dir(base: Path) -> Path:
    """返回快照根目录 ``<base>/research/snapshots``（只拼路径，不创建目录）。"""

    return _base_path(base) / "research" / "snapshots"


def save_snapshot(base: Path, payload: dict) -> dict:
    """把作者提供的公开数据保存为新的快照版本，返回快照字典。

    * 只写入 ``<base>/research/snapshots/<name>/v<version>.json``；版本号递增且独占创建，
      已有版本绝不覆盖（并发冲突时自动重试下一个版本号）。
    * 保存前与上一版做行级 diff，写入 ``revision`` 摘要（首个版本全部计为新增）。
    * 校验失败、数据为空、超过 2 MB、名称为非法 slug 等一律抛中文 ``StoreError``。
    """

    root, snap_root = _store_root(base)
    if not root.is_dir():
        raise StoreError("仓库目录不存在，无法保存快照。")
    if not isinstance(payload, dict):
        raise StoreError("快照内容必须是对象（至少包含 name 与 data）。")
    name = _validate_name(payload.get("name"))
    source = _text_field(payload, "source", "数据来源 source", MAX_SOURCE_LENGTH)
    period = _text_field(payload, "period", "统计区间 period", MAX_PERIOD_LENGTH)
    note = _text_field(payload, "note", "说明 note", MAX_NOTE_LENGTH, multiline=True)
    collected_at = _validate_collected_at(
        _text_field(payload, "collected_at", "采集日期 collected_at", MAX_COLLECTED_LENGTH)
    )
    if payload.get("data") is None:
        raise StoreError("数据为空：请提供 CSV 文本（含表头）或行列表。")
    header, rows = _normalize_rows(payload.get("data"))
    data_text = _canonical_csv(header, rows)
    size = len(data_text.encode("utf-8"))
    if size > MAX_DATA_BYTES:
        raise StoreError(
            f"数据过大：规范化后 {size} 字节，超过上限 {MAX_DATA_BYTES} 字节（2 MB）。"
            "请精简数据或拆分成多份快照。"
        )
    digest = _sha256(data_text)

    # ---- 只允许落在 <base>/research/snapshots/<slug>/ 内 ----
    try:
        snap_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StoreError(f"无法创建快照目录：{exc.strerror or exc}。") from exc
    resolved_snap = snap_root.resolve()
    if resolved_snap == root or not resolved_snap.is_relative_to(root):
        raise StoreError("快照目录不在仓库内（research/snapshots 指向了仓库之外），已拒绝写入。")
    snap_root = resolved_snap
    candidate = snap_root / name
    if candidate.is_symlink():
        target = candidate.resolve()
        if target == snap_root or not target.is_relative_to(snap_root):
            raise StoreError(f"快照目录「{name}」指向快照库之外，已拒绝写入。")
        if not target.is_dir():
            raise StoreError(f"快照目录「{name}」不是文件夹，无法保存。")
        slug_dir = target
    else:
        if candidate.exists() and not candidate.is_dir():
            raise StoreError(f"快照名称「{name}」已被同名文件占用，无法保存。")
        try:
            candidate.mkdir(exist_ok=True)
        except OSError as exc:
            raise StoreError(f"无法创建快照目录「{name}」：{exc.strerror or exc}。") from exc
        slug_dir = candidate.resolve()
    if slug_dir == snap_root or not slug_dir.is_relative_to(snap_root):
        raise StoreError(f"快照目录「{name}」指向快照库之外，已拒绝写入。")

    # ---- 版本号递增 + 独占创建：绝不覆盖已有版本 ----
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
    )
    for _ in range(8):
        existing = _existing_versions(slug_dir)
        version = (max(existing) if existing else 0) + 1
        previous: dict[str, Any] | None = None
        if existing:
            prev_version = max(existing)
            try:
                previous = _read_record(
                    slug_dir / f"v{prev_version}.json", slug_dir, name, prev_version
                )
            except StoreError as exc:
                raise StoreError(
                    f"无法与上一版 v{prev_version} 对比生成修订摘要：{exc}"
                ) from exc
        saved_at = _utc_now()
        revision = _build_revision(previous, header, rows, version)
        record: dict[str, Any] = {
            "schema": SCHEMA,
            "id": f"{name}-v{version}",
            "name": name,
            "version": version,
            "label": f"v{version}",
            "hash": digest,
            "source": source,
            "collected_at": collected_at,
            "period": period,
            "note": note,
            "saved_at": saved_at,
            "row_count": len(rows),
            "columns": header,
            "rows": rows,
            "data": data_text,
            "revision": revision,
        }
        blob = (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        target = slug_dir / f"v{version}.json"
        try:
            fd = os.open(str(target), flags, 0o600)
        except FileExistsError:
            # 并发写入抢先占用了这个版本号：重新扫描，换下一个版本号。
            continue
        except OSError as exc:
            raise StoreError(
                f"无法写入快照文件 {name}/v{version}.json：{exc.strerror or exc}。"
            ) from exc
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(blob)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as exc:
            try:
                target.unlink()
            except OSError:
                pass
            raise StoreError(
                f"写入快照文件 {name}/v{version}.json 失败：{exc.strerror or exc}。"
            ) from exc
        result = dict(record)
        result["path"] = target.relative_to(root).as_posix()
        result["size"] = size
        return result
    raise StoreError(f"保存快照失败：{name} 的版本号被并发占用，请重试。")


def list_snapshots(base: Path, name: str | None = None) -> list[dict]:
    """列出快照摘要；先按 name 升序，同一 name 下按 version 倒序（最新在前）。

    ``name`` 给定时只列该名称的版本。快照目录不存在时返回 ``[]``；目录里的
    ``.gitkeep`` 等非版本文件会被忽略；版本文件损坏或被篡改时抛中文 ``StoreError``。
    摘要不含 ``rows``/``data``（避免列表过大），需要数据请用 ``get_snapshot``。
    """

    root, snap_root = _store_root(base)
    wanted = _validate_name(name) if name is not None else None
    if not snap_root.is_dir():
        return []
    try:
        entries = sorted(snap_root.iterdir(), key=lambda item: item.name)
    except OSError as exc:
        raise StoreError(f"无法读取快照目录：{exc.strerror or exc}。") from exc
    items: list[dict[str, Any]] = []
    for entry in entries:
        slug = entry.name
        if not _NAME_RE.match(slug):
            continue
        if wanted is not None and slug != wanted:
            continue
        if entry.is_symlink():
            resolved = entry.resolve()
            if resolved == snap_root or not resolved.is_relative_to(snap_root):
                raise StoreError(f"快照目录「{slug}」指向快照库之外，已拒绝读取。")
        if not entry.is_dir():
            continue
        slug_dir = entry.resolve()
        # 无论符号链接还是 Windows 目录联接（junction），解析后都必须仍落在快照库内。
        if slug_dir == snap_root or not slug_dir.is_relative_to(snap_root):
            raise StoreError(f"快照目录「{slug}」指向快照库之外，已拒绝读取。")
        try:
            files = sorted(slug_dir.iterdir(), key=lambda item: item.name)
        except OSError as exc:
            raise StoreError(f"无法读取快照目录「{slug}」：{exc.strerror or exc}。") from exc
        for file_entry in files:
            match = _VERSION_FILE_RE.match(file_entry.name)
            if not match or not file_entry.is_file():
                continue
            version = int(match.group(1))
            record = _read_record(file_entry, slug_dir, slug, version)
            items.append(_summary(record, root, file_entry))
    items.sort(key=lambda item: (item["name"], -item["version"]))
    return items


def get_snapshot(base: Path, name: str, version: int) -> dict:
    """读取单个快照版本（含 columns/rows/data/revision），并附带相对路径 ``path``。"""

    record, path, root = _load(base, name, version)
    result = dict(record)
    result["path"] = path.relative_to(root).as_posix()
    result["size"] = len(record["data"].encode("utf-8"))
    return result


def compare_snapshots(base: Path, name: str, v1: int, v2: int) -> dict:
    """按第一列行键对比同名的两个版本。

    返回 ``{added, removed, changed, rows_before, rows_after, summary, …}``：
    ``added/removed/changed`` 是行数；``added_rows/removed_rows/changed_rows`` 是明细；
    另含 ``identical``（哈希相同）、``header_changed``、``order_changed``、前后哈希与保存时间。
    ``summary`` 为中文一句话摘要。
    """

    clean_name = _validate_name(name)
    first = _coerce_version(v1, "v1")
    second = _coerce_version(v2, "v2")
    before, _, _ = _load(base, clean_name, first)
    after, _, _ = _load(base, clean_name, second)
    diff = _diff_rows(before["columns"], before["rows"], after["columns"], after["rows"])
    identical = before["hash"] == after["hash"]
    summary = _diff_summary(diff, f"v{first}", f"v{second}", identical=identical)
    result: dict[str, Any] = {
        "name": clean_name,
        "v1": first,
        "v2": second,
        "identical": identical,
        "hash_before": before["hash"],
        "hash_after": after["hash"],
        "saved_at_before": before.get("saved_at", ""),
        "saved_at_after": after.get("saved_at", ""),
    }
    result.update(diff)
    result["summary"] = summary
    return result


def _md_inline(text: str) -> str:
    """Markdown 导出的单行文本：折叠换行与连续空白。"""

    return re.sub(r"\s+", " ", text).strip()


def _md_cell(text: str) -> str:
    """Markdown 表格单元格：折叠空白并转义竖线。"""

    return _md_inline(text).replace("|", "\\|")


def _markdown_export(record: dict[str, Any]) -> str:
    """把单个版本渲染成带元信息与数据表的 Markdown 文本。"""

    lines: list[str] = [f"# 数据快照：{record['name']} · v{record['version']}", ""]
    lines.append(f"- 数据哈希（SHA-256）：`{record['hash']}`")
    if record.get("source"):
        lines.append(f"- 数据来源：{_md_inline(record['source'])}")
    if record.get("period"):
        lines.append(f"- 统计区间：{_md_inline(record['period'])}")
    if record.get("collected_at"):
        lines.append(f"- 采集日期：{record['collected_at']}")
    lines.append(f"- 保存时间：{record['saved_at']}")
    lines.append(f"- 数据行数：{record['row_count']} 行（不含表头）")
    revision = record.get("revision") or {}
    if revision.get("summary"):
        lines.append(f"- 修订摘要：{_md_inline(revision['summary'])}")
    if record.get("note"):
        lines.extend(["", "## 说明", "", record["note"]])
    lines.extend(["", "## 数据", ""])
    columns = record["columns"]
    lines.append("| " + " | ".join(_md_cell(cell) for cell in columns) + " |")
    lines.append("| " + " | ".join("---" for _ in columns) + " |")
    for row in record["rows"]:
        lines.append("| " + " | ".join(_md_cell(cell) for cell in row) + " |")
    return "\n".join(lines) + "\n"


def export_snapshot(base: Path, name: str, version: int, fmt: str = "csv") -> dict:
    """只导出选中的单一版本（不打包其它版本），返回 ``{filename, content, …}``。

    ``fmt`` 支持 ``csv``（规范化 CSV 文本）、``json``（该版本的快照 JSON）、
    ``markdown``（别名 ``md``；带元信息与数据表的 Markdown）。``content`` 带末尾换行。
    """

    record, _, _ = _load(base, name, version)
    if fmt is None:
        fmt = "csv"
    if not isinstance(fmt, str):
        raise StoreError("导出格式必须是文本：csv、json 或 markdown。")
    kind = _EXPORT_FORMATS.get(fmt.strip().lower())
    if kind is None:
        raise StoreError(f"不支持的导出格式：「{_clip(fmt)}」；可用：csv、json、markdown。")
    stem = f"{record['name']}-v{record['version']}"
    if kind == "csv":
        filename = stem + ".csv"
        content = record["data"] + "\n"
        media_type = "text/csv; charset=utf-8"
    elif kind == "json":
        filename = stem + ".json"
        content = json.dumps(record, ensure_ascii=False, indent=2) + "\n"
        media_type = "application/json; charset=utf-8"
    else:
        filename = stem + ".md"
        content = _markdown_export(record)
        media_type = "text/markdown; charset=utf-8"
    return {
        "filename": filename,
        "content": content,
        "format": kind,
        "media_type": media_type,
        "name": record["name"],
        "version": record["version"],
        "hash": record["hash"],
    }


# ---------------------------------------------------------------------------
# /api/manage/research 的 op 分发
# ---------------------------------------------------------------------------

_RESEARCH_OPS = ("list", "get", "save", "compare", "export")


def handle(base: Path, request: dict) -> dict:
    """处理 Studio 的 ``/api/manage/research`` 请求，返回响应字典（均带 ``ok: True``）。

    请求是 JSON 对象，``op`` 取值：

    * ``{"op": "list", "name": 可选}`` → ``{"ok": True, "snapshots": [摘要…]}``
    * ``{"op": "get", "name": "csi300-daily", "version": 1}`` → ``{"ok": True, "snapshot": {…}}``
    * ``{"op": "save", "payload": {name, source, collected_at, period, data, note}}``
      → ``{"ok": True, "snapshot": {…}}``（也接受把 payload 字段平铺在顶层）
    * ``{"op": "compare", "name": "...", "v1": 1, "v2": 2}``
      → ``{"ok": True, "compare": {added, removed, changed, rows_before, rows_after, summary, …}}``
    * ``{"op": "export", "name": "...", "version": 1, "format": "csv"}``
      → ``{"ok": True, "export": {"filename", "content", …}}``（``format`` 也接受别名 ``fmt``）

    任何校验/读写错误都抛中文 ``StoreError``，由路由层转成 HTTP 400。
    """

    if not isinstance(request, dict):
        raise StoreError("研究快照请求必须是 JSON 对象（至少包含 op）。")
    raw_op = request.get("op")
    if not isinstance(raw_op, str) or not raw_op.strip():
        raise StoreError("缺少 op：请指定 list、get、save、compare 或 export。")
    op = raw_op.strip().lower()
    if op == "list":
        name = request.get("name")
        return {"ok": True, "snapshots": list_snapshots(base, name if name not in (None, "") else None)}
    if op == "get":
        return {"ok": True, "snapshot": get_snapshot(base, request.get("name"), request.get("version"))}
    if op == "save":
        payload = request.get("payload")
        if payload is None:
            payload = {key: value for key, value in request.items() if key != "op"}
        return {"ok": True, "snapshot": save_snapshot(base, payload)}
    if op == "compare":
        result = compare_snapshots(base, request.get("name"), request.get("v1"), request.get("v2"))
        return {"ok": True, "compare": result}
    if op == "export":
        fmt = request.get("format", request.get("fmt", "csv"))
        return {
            "ok": True,
            "export": export_snapshot(base, request.get("name"), request.get("version"), fmt),
        }
    raise StoreError(f"未知的研究快照操作：「{_clip(op)}」；支持：list、get、save、compare、export。")
