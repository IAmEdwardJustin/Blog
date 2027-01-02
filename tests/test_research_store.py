"""本地研究快照库 research_store.py 的单元测试。

覆盖：保存/版本递增/禁止覆盖、哈希稳定（换行、空白、BOM、行列表等等价写法）、
行级 diff 与修订摘要、compare、csv/json/markdown 导出、列表排序与过滤、路径安全
（slug 规则、目录穿越、符号链接越界）、2 MB 大小上限、空数据、非法元信息、
不存在版本、损坏/被篡改的快照文件，以及 ``handle`` 的 op 协议。

全部用例只在 ``tempfile`` 临时目录里读写，不碰真实仓库的 ``research/snapshots``。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import unittest
from pathlib import Path

import research_store
from tests.support import TempDirMixin

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
SAVED_AT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

CSV_V1 = (
    "date, close, volume\n"
    "2026-12-28, 3980.12, 120000\n"
    "2026-12-29, 4002.31, 135000\n"
    "2026-12-30, 4011.07, 128000\n"
)
CANONICAL_V1 = (
    "date, close, volume\n"
    "2026-12-28, 3980.12, 120000\n"
    "2026-12-29, 4002.31, 135000\n"
    "2026-12-30, 4011.07, 128000"
)
# v2 相对 v1：新增 2026-12-31、删除 2026-12-28、修改 2026-12-29（4002.31 → 4002.35）。
CSV_V2 = (
    "date, close, volume\n"
    "2026-12-29, 4002.35, 135000\n"
    "2026-12-30, 4011.07, 128000\n"
    "2026-12-31, 4012.00, 140000\n"
)
CSV_V3 = (
    "date, close, volume\n"
    "2026-12-31, 4012.00, 140000\n"
    "2026-12-30, 4011.07, 128000\n"
    "2026-12-29, 4002.35, 135000\n"
)
CSV_V4 = (
    "date, 收盘, volume\n"
    "2026-12-29, 4002.35, 135000\n"
    "2026-12-30, 4011.07, 128000\n"
    "2026-12-31, 4012.00, 140000\n"
)
CANONICAL_V2 = CSV_V2.rstrip("\n")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def payload(**overrides):
    """一份合法的快照 payload；测试按需覆盖字段。"""

    data = {
        "name": "csi300-daily",
        "source": "中证指数有限公司",
        "collected_at": "2026-12-31",
        "period": "2026-12-28 至 2026-12-30",
        "data": CSV_V1,
        "note": "收盘价，不复权；仅作研究记录",
    }
    data.update(overrides)
    return data


class StoreTestCase(TempDirMixin, unittest.TestCase):
    """公共断言与便捷方法；``self.tmp`` 即临时仓库根目录。"""

    def assertChinese(self, message: str, label: str = "错误消息") -> None:
        self.assertIsInstance(message, str)
        self.assertTrue(CJK_RE.search(message), f"{label}应为中文：{message!r}")

    def assertStoreError(self, func, *args, contains: str | None = None, **kwargs) -> str:
        with self.assertRaises(research_store.StoreError) as ctx:
            func(*args, **kwargs)
        message = str(ctx.exception)
        self.assertChinese(message)
        if contains is not None:
            self.assertIn(contains, message)
        return message

    def save(self, **overrides):
        return research_store.save_snapshot(self.tmp, payload(**overrides))

    def snapshot_files(self) -> list[str]:
        root = self.tmp / "research" / "snapshots"
        if not root.exists():
            return []
        return sorted(
            path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()
        )

    def make_symlink(self, link: Path, target: Path) -> bool:
        """尝试创建符号链接；Windows 无符号链接权限时对目录退回目录联接（junction）。

        两者都会被 ``Path.resolve()`` 解析到真实目标，足以验证“链接指向仓库外”的防护。
        都不可用时返回 False，由调用方 skipTest。
        """

        try:
            os.symlink(str(target), str(link), target_is_directory=target.is_dir())
            return True
        except (OSError, NotImplementedError):
            pass
        if os.name == "nt" and target.is_dir():
            import subprocess

            completed = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if completed.returncode == 0 and link.exists():
                return True
        return False


# ---------------------------------------------------------------------------
# snapshot_dir / 基础校验
# ---------------------------------------------------------------------------


class SnapshotDirTests(StoreTestCase):
    def test_snapshot_dir_is_base_research_snapshots(self):
        expected = self.tmp / "research" / "snapshots"
        self.assertEqual(research_store.snapshot_dir(self.tmp), expected)
        self.assertEqual(research_store.snapshot_dir(str(self.tmp)), expected)
        self.assertFalse(expected.exists(), "snapshot_dir 只拼路径，不应创建目录")

    def test_invalid_base_rejected(self):
        for bad in (None, "", "   ", b"repo", 123, object()):
            with self.subTest(base=repr(bad)):
                message = self.assertStoreError(research_store.snapshot_dir, bad)
                self.assertIn("仓库目录", message)

    def test_list_on_missing_store_is_empty(self):
        self.assertEqual(research_store.list_snapshots(self.tmp), [])
        self.assertEqual(research_store.list_snapshots(self.tmp, "csi300-daily"), [])
        self.assertFalse((self.tmp / "research").exists(), "只读列表不应创建目录")


# ---------------------------------------------------------------------------
# 保存：首版、递增、哈希、修订
# ---------------------------------------------------------------------------


class SaveSnapshotTests(StoreTestCase):
    def test_first_save(self):
        result = self.save()
        self.assertEqual(result["id"], "csi300-daily-v1")
        self.assertEqual(result["name"], "csi300-daily")
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["label"], "v1")
        self.assertEqual(result["hash"], sha(CANONICAL_V1))
        self.assertEqual(result["path"], "research/snapshots/csi300-daily/v1.json")
        self.assertEqual(result["size"], len(CANONICAL_V1.encode("utf-8")))
        self.assertEqual(result["row_count"], 3)
        self.assertEqual(result["columns"], ["date", "close", "volume"])
        self.assertEqual(result["data"], CANONICAL_V1)
        self.assertEqual(result["rows"][1], ["2026-12-29", "4002.31", "135000"])
        self.assertEqual(result["source"], "中证指数有限公司")
        self.assertEqual(result["collected_at"], "2026-12-31")
        self.assertEqual(result["period"], "2026-12-28 至 2026-12-30")
        self.assertEqual(result["note"], "收盘价，不复权；仅作研究记录")
        self.assertRegex(result["saved_at"], SAVED_AT_RE)
        self.assertEqual(
            result["revision"],
            {
                "base_version": None,
                "added": 3,
                "removed": 0,
                "changed": 0,
                "rows_before": 0,
                "rows_after": 3,
                "summary": "首个版本：共 3 行（全部为新增）",
            },
        )

        target = self.tmp / "research" / "snapshots" / "csi300-daily" / "v1.json"
        self.assertTrue(target.is_file())
        raw = target.read_text(encoding="utf-8")
        stored = json.loads(raw)
        self.assertEqual(stored["schema"], research_store.SCHEMA)
        self.assertEqual(stored["hash"], sha(CANONICAL_V1))
        self.assertEqual(stored["rows"], result["rows"])
        self.assertEqual(stored["revision"], result["revision"])
        self.assertNotIn("path", stored, "快照文件里不写入路径（更不写绝对路径）")
        self.assertNotIn(str(self.tmp), raw, "快照文件不应包含服务器绝对路径")
        self.assertNotIn("\\\\", result["path"])

    def test_versions_increment_and_never_overwrite(self):
        first = self.save()
        v1_path = self.tmp / "research" / "snapshots" / "csi300-daily" / "v1.json"
        v1_bytes = v1_path.read_bytes()

        second = self.save(data=CSV_V2)
        third = self.save(data=CSV_V2)
        self.assertEqual([first["version"], second["version"], third["version"]], [1, 2, 3])
        self.assertEqual(second["path"], "research/snapshots/csi300-daily/v2.json")
        self.assertEqual(third["path"], "research/snapshots/csi300-daily/v3.json")
        self.assertEqual(
            self.snapshot_files(),
            ["csi300-daily/v1.json", "csi300-daily/v2.json", "csi300-daily/v3.json"],
        )
        self.assertEqual(v1_path.read_bytes(), v1_bytes, "已有版本文件绝不能被覆盖或改写")
        self.assertEqual(json.loads(v1_bytes)["data"], CANONICAL_V1)

    def test_hash_stable_across_equivalent_formats(self):
        expected = sha(CANONICAL_V1)
        variants = {
            "CRLF 换行": CSV_V1.replace("\n", "\r\n"),
            "行尾空白": "date, close, volume   \n2026-12-28, 3980.12, 120000 \t\n"
            "2026-12-29, 4002.31, 135000  \n2026-12-30, 4011.07, 128000\t\n",
            "多余空行与首尾空行": "\n\n" + CSV_V1.replace("\n", "\n\n") + "\n\n",
            "UTF-8 BOM": "\ufeff" + CSV_V1,
            "单元格两侧空白": " date ,  close ,volume\n2026-12-28 ,  3980.12,120000 \n"
            "2026-12-29,4002.31 , 135000\n2026-12-30, 4011.07, 128000\n",
            "制表符分隔": CSV_V1.replace(", ", "\t"),
            "全角逗号分隔": CSV_V1.replace(", ", "，"),
            "行列表": [
                ["date", "close", "volume"],
                ["2026-12-28", "3980.12", "120000"],
                ["2026-12-29", "4002.31", "135000"],
                ["2026-12-30", "4011.07", "128000"],
            ],
            "文本行列表": CSV_V1.splitlines(),
            "对象列表": [
                {"date": "2026-12-28", "close": 3980.12, "volume": 120000},
                {"date": "2026-12-29", "close": 4002.31, "volume": 135000},
                {"date": "2026-12-30", "close": 4011.07, "volume": 128000},
            ],
        }
        for label, data in variants.items():
            with self.subTest(variant=label):
                result = self.save(data=data)
                self.assertEqual(result["hash"], expected, f"{label} 的哈希应与规范 CSV 一致")
                self.assertEqual(result["data"], CANONICAL_V1)
                self.assertEqual(result["rows"][0], ["2026-12-28", "3980.12", "120000"])
        # 同一数据重复保存：哈希一致，修订摘要显示无变化。
        again = self.save(data=CSV_V1)
        self.assertEqual(again["hash"], expected)
        self.assertEqual(again["revision"]["added"], 0)
        self.assertEqual(again["revision"]["removed"], 0)
        self.assertEqual(again["revision"]["changed"], 0)
        self.assertEqual(again["revision"]["base_version"], len(variants))
        self.assertIn("相同", again["revision"]["summary"])
        self.assertIn("无变化", again["revision"]["summary"])

    def test_metadata_trimmed_and_defaults(self):
        result = self.save(
            name="  csi300-daily  ",
            source="  中证指数有限公司  ",
            collected_at=" 2026-12-31 ",
            period="  2026-12-28 至 2026-12-30 ",
            note="  第一行\r\n第二行  ",
        )
        self.assertEqual(result["name"], "csi300-daily")
        self.assertEqual(result["source"], "中证指数有限公司")
        self.assertEqual(result["collected_at"], "2026-12-31")
        self.assertEqual(result["period"], "2026-12-28 至 2026-12-30")
        self.assertEqual(result["note"], "第一行\n第二行")

        minimal = self.save(
            name="minimal",
            data="k, v\na, 1\n",
            source="",
            collected_at="",
            period="",
            note="",
        )
        for key in ("source", "collected_at", "period", "note"):
            self.assertEqual(minimal[key], "")
        self.assertEqual(minimal["hash"], sha("k, v\na, 1"))
        self.assertEqual(minimal["revision"]["added"], 1)
        self.assertEqual(minimal["revision"]["summary"], "首个版本：共 1 行（全部为新增）")

    def test_revision_counts_against_previous(self):
        first = self.save()
        second = self.save(data=CSV_V2)
        revision = second["revision"]
        self.assertEqual(revision["base_version"], 1)
        self.assertEqual(revision["added"], 1)
        self.assertEqual(revision["removed"], 1)
        self.assertEqual(revision["changed"], 1)
        self.assertEqual(revision["rows_before"], 3)
        self.assertEqual(revision["rows_after"], 3)
        self.assertEqual(revision["summary"], "v2 较 v1：新增 1 行、删除 1 行、修改 1 行；行数 3 → 3")
        stored = json.loads(
            (self.tmp / "research" / "snapshots" / "csi300-daily" / "v2.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(stored["revision"], revision)
        # 与 compare 的结果一致。
        compared = research_store.compare_snapshots(self.tmp, "csi300-daily", first["version"], second["version"])
        for key in ("added", "removed", "changed", "rows_before", "rows_after"):
            self.assertEqual(compared[key], revision[key])
        # 第三版与第二版相同。
        third = self.save(data=CSV_V2)
        self.assertEqual(third["revision"]["added"], 0)
        self.assertEqual(third["revision"]["removed"], 0)
        self.assertEqual(third["revision"]["changed"], 0)
        self.assertIn("相同", third["revision"]["summary"])

    def test_multiple_names_are_independent(self):
        a = self.save(name="alpha")
        b = self.save(name="beta")
        a2 = self.save(name="alpha", data=CSV_V2)
        self.assertEqual(a["version"], 1)
        self.assertEqual(b["version"], 1)
        self.assertEqual(a2["version"], 2)
        self.assertEqual(a2["revision"]["base_version"], 1)
        self.assertEqual(
            self.snapshot_files(),
            ["alpha/v1.json", "alpha/v2.json", "beta/v1.json"],
        )

    def test_deleted_latest_version_number_is_reused_without_overwrite(self):
        self.save()
        self.save(data=CSV_V2)
        target = self.tmp / "research" / "snapshots" / "csi300-daily" / "v2.json"
        target.unlink()
        again = self.save(data=CSV_V2)
        self.assertEqual(again["version"], 2, "版本号取现有最大 + 1，不覆盖仍存在的 v1")
        self.assertEqual(again["revision"]["base_version"], 1)
        self.assertEqual(again["revision"]["added"], 1)

    def test_preexisting_higher_version_is_respected(self):
        self.save()
        # 人为放入一个合法的 v5.json：下一版必须是 v6，绝不能覆盖 v5。
        snap = self.save(name="other")
        record = research_store.get_snapshot(self.tmp, "other", snap["version"])
        record.pop("path")
        record.pop("size")
        record["version"] = 5
        record["id"] = "other-v5"
        record["label"] = "v5"
        record["name"] = "other"
        record.pop("revision")
        record["revision"] = {"base_version": None, "added": 3, "removed": 0, "changed": 0,
                              "rows_before": 0, "rows_after": 3, "summary": "首个版本：共 3 行（全部为新增）"}
        v5 = self.tmp / "research" / "snapshots" / "other" / "v5.json"
        v5.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        nxt = self.save(name="other", data="k, v\na, 2\n")
        self.assertEqual(nxt["version"], 6)
        self.assertEqual(nxt["revision"]["base_version"], 5)
        self.assertEqual(json.loads(v5.read_text(encoding="utf-8"))["version"], 5)

    def test_returns_relative_path_only(self):
        result = self.save()
        self.assertFalse(Path(result["path"]).is_absolute())
        self.assertTrue(result["path"].startswith("research/snapshots/"))
        self.assertNotIn(str(self.tmp), json.dumps(result, ensure_ascii=False))

    def test_missing_name(self):
        data = payload()
        data.pop("name")
        self.assertStoreError(research_store.save_snapshot, self.tmp, data, contains="name")
        self.assertStoreError(research_store.save_snapshot, self.tmp, payload(name=None), contains="name")
        self.assertStoreError(research_store.save_snapshot, self.tmp, payload(name=""), contains="不能为空")
        self.assertStoreError(research_store.save_snapshot, self.tmp, payload(name="   "), contains="不能为空")

    def test_invalid_names_are_rejected_before_touching_disk(self):
        bad_names = [
            "../evil",
            "..",
            ".",
            "a/b",
            "a\\b",
            "..\\evil",
            "C:\\evil",
            "/etc/passwd",
            "csi300 daily",
            "csi300.daily",
            "CSI300",
            "沪深300",
            "csi300/../x",
            "a\x00b",
            "a\nb",
            "con",
            "nul",
            "com1",
            "lpt9",
            "a" * 65,
        ]
        for bad in bad_names:
            with self.subTest(name=bad):
                message = self.assertStoreError(
                    research_store.save_snapshot, self.tmp, payload(name=bad)
                )
                self.assertIn("快照名称", message)
        self.assertEqual(self.snapshot_files(), [])
        self.assertFalse((self.tmp / "research").exists(), "非法名称不应创建任何目录")
        self.assertFalse((self.tmp / "evil").exists())
        self.assertFalse((self.tmp.parent / "evil").exists())

    def test_valid_slug_shapes(self):
        for name in ("a", "0", "_", "-", "csi300-daily", "csi_300_daily", "a" * 64, "x-1_2"):
            with self.subTest(name=name):
                result = self.save(name=name)
                self.assertEqual(result["name"], name)
                self.assertEqual(result["version"], 1)

    def test_non_dict_payload(self):
        for bad in (None, [], ["name"], "csi300-daily"):
            with self.subTest(payload=repr(bad)):
                self.assertStoreError(research_store.save_snapshot, self.tmp, bad, contains="对象")
        self.assertFalse((self.tmp / "research").exists())

    def test_empty_data_rejected(self):
        cases = {
            "缺失 data": {key: value for key, value in payload().items() if key != "data"},
            "data 为 None": payload(data=None),
            "空字符串": payload(data=""),
            "纯空白": payload(data="  \n\t\n  "),
            "空列表": payload(data=[]),
            "空行列表": payload(data=[[], []]),
            "只有表头（文本）": payload(data="date, close\n"),
            "只有表头（列表）": payload(data=[["date", "close"]]),
            "空对象列表": payload(data=[{}]),
        }
        for label, data in cases.items():
            with self.subTest(case=label):
                message = self.assertStoreError(research_store.save_snapshot, self.tmp, data)
                self.assertTrue(
                    any(word in message for word in ("数据为空", "至少", "只有表头")),
                    f"应提示数据为空：{message}",
                )
        self.assertEqual(self.snapshot_files(), [])

    def test_bad_data_type_rejected(self):
        for bad in (123, 1.5, True, {"date": "2026-12-30"}, b"date, close\n"):
            with self.subTest(data=repr(bad)):
                self.assertStoreError(research_store.save_snapshot, self.tmp, payload(data=bad), contains="数据")

    def test_inconsistent_rows_rejected(self):
        message = self.assertStoreError(
            research_store.save_snapshot,
            self.tmp,
            payload(data="date, close\n2026-12-30, 1.0, 2.0\n"),
            contains="列",
        )
        self.assertIn("不一致", message)
        message = self.assertStoreError(
            research_store.save_snapshot,
            self.tmp,
            payload(data=[["date", "close"], ["2026-12-30"], ["2026-12-31", "1.0"]]),
            contains="列",
        )
        self.assertIn("第 1 行", message)
        self.assertEqual(self.snapshot_files(), [])

    def test_empty_header_cell_rejected(self):
        message = self.assertStoreError(
            research_store.save_snapshot,
            self.tmp,
            payload(data="date, , close\n2026-12-30, 1.0, 2.0\n"),
            contains="表头",
        )
        self.assertIn("第 2 列", message)
        message = self.assertStoreError(
            research_store.save_snapshot,
            self.tmp,
            payload(data=", close\n2026-12-30, 1.0\n"),
        )
        self.assertTrue("表头" in message or "数据为空" in message)

    def test_empty_or_duplicate_row_keys_rejected(self):
        message = self.assertStoreError(
            research_store.save_snapshot,
            self.tmp,
            payload(data="date, close\n, 1.0\n2026-12-31, 2.0\n"),
            contains="行键",
        )
        self.assertIn("第 1 行", message)
        message = self.assertStoreError(
            research_store.save_snapshot,
            self.tmp,
            payload(data="date, close\n2026-12-30, 1.0\n2026-12-30, 2.0\n"),
            contains="重复",
        )
        self.assertIn("第 2 行", message)
        self.assertEqual(self.snapshot_files(), [])

    def test_nested_cells_rejected(self):
        self.assertStoreError(
            research_store.save_snapshot,
            self.tmp,
            payload(data=[["date", "close"], ["2026-12-30", ["1.0"]]]),
            contains="单元格",
        )
        self.assertStoreError(
            research_store.save_snapshot,
            self.tmp,
            payload(data=[{"date": "2026-12-30", "close": [1.0]}]),
            contains="单个值",
        )
        self.assertStoreError(
            research_store.save_snapshot,
            self.tmp,
            payload(data=[{"date": "2026-12-30", "close": 1.0}, ["2026-12-31", 2.0]]),
            contains="格式不一致",
        )

    def test_object_rows_header_order_and_numeric_cells(self):
        result = self.save(
            data=[
                {"date": "2026-12-30", "close": 4011.07, "volume": 128000},
                {"date": "2026-12-31", "close": 4012.0, "volume": 140000},
            ]
        )
        self.assertEqual(result["columns"], ["date", "close", "volume"])
        self.assertEqual(result["rows"][0], ["2026-12-30", "4011.07", "128000"])
        self.assertEqual(result["rows"][1], ["2026-12-31", "4012.0", "140000"])

    def test_bad_metadata_rejected(self):
        for bad_date in ("2026-13-40", "2026-02-30", "2026/12/31", "20261231", "昨天"):
            with self.subTest(collected_at=bad_date):
                self.assertStoreError(
                    research_store.save_snapshot,
                    self.tmp,
                    payload(collected_at=bad_date),
                    contains="collected_at",
                )
        self.assertStoreError(
            research_store.save_snapshot, self.tmp, payload(source="数" * 501), contains="过长"
        )
        self.assertStoreError(
            research_store.save_snapshot, self.tmp, payload(period="区" * 201), contains="过长"
        )
        self.assertStoreError(
            research_store.save_snapshot, self.tmp, payload(note="注" * 4001), contains="过长"
        )
        for field in ("source", "period", "note", "collected_at"):
            with self.subTest(field=field):
                self.assertStoreError(
                    research_store.save_snapshot, self.tmp, payload(**{field: ["x"]}), contains="文本"
                )
        self.assertEqual(self.snapshot_files(), [])

    def test_oversize_data_rejected(self):
        # 每行约 110 字节，约 2 万行 → 超过 2 MB。
        lines = ["id, value"] + [f"r{index:05d}, {'x' * 100}" for index in range(20000)]
        data = "\n".join(lines)
        self.assertGreater(len(data.encode("utf-8")), research_store.MAX_DATA_BYTES)
        message = self.assertStoreError(
            research_store.save_snapshot, self.tmp, payload(data=data), contains="过大"
        )
        self.assertIn("2 MB", message)
        self.assertEqual(self.snapshot_files(), [])

    def test_size_limit_boundary(self):
        header = "id, value\nk1, "
        padding = "a" * (research_store.MAX_DATA_BYTES - len(header.encode("utf-8")))
        exact = header + padding
        self.assertEqual(len(exact.encode("utf-8")), research_store.MAX_DATA_BYTES)
        result = self.save(data=exact)
        self.assertEqual(result["size"], research_store.MAX_DATA_BYTES)
        self.assertEqual(result["version"], 1)
        message = self.assertStoreError(
            research_store.save_snapshot, self.tmp, payload(data=exact + "b"), contains="过大"
        )
        self.assertIn(str(research_store.MAX_DATA_BYTES), message)
        self.assertEqual(self.snapshot_files(), ["csi300-daily/v1.json"], "超限数据不应落盘")


# ---------------------------------------------------------------------------
# 列表与读取
# ---------------------------------------------------------------------------


class ListSnapshotsTests(StoreTestCase):
    def test_empty_store(self):
        self.assertEqual(research_store.list_snapshots(self.tmp), [])
        (self.tmp / "research" / "snapshots").mkdir(parents=True)
        (self.tmp / "research" / "snapshots" / ".gitkeep").write_text("", encoding="utf-8")
        self.assertEqual(research_store.list_snapshots(self.tmp), [])

    def test_order_name_ascending_version_descending(self):
        self.save(name="zeta")
        self.save(name="zeta", data=CSV_V2)
        self.save(name="alpha")
        self.save(name="alpha", data=CSV_V2)
        self.save(name="alpha", data=CSV_V2)
        self.save(name="beta")
        items = research_store.list_snapshots(self.tmp)
        self.assertEqual(
            [(item["name"], item["version"]) for item in items],
            [("alpha", 3), ("alpha", 2), ("alpha", 1), ("beta", 1), ("zeta", 2), ("zeta", 1)],
        )
        for item in items:
            self.assertEqual(item["label"], f"v{item['version']}")
            self.assertEqual(item["id"], f"{item['name']}-v{item['version']}")

    def test_summary_shape_excludes_rows_and_data(self):
        saved = self.save()
        items = research_store.list_snapshots(self.tmp)
        self.assertEqual(len(items), 1)
        item = items[0]
        for key in ("id", "name", "version", "label", "hash", "source", "collected_at", "period",
                    "note", "saved_at", "row_count", "columns", "revision", "path", "size"):
            self.assertIn(key, item)
        self.assertNotIn("rows", item)
        self.assertNotIn("data", item)
        self.assertEqual(item["hash"], saved["hash"])
        self.assertEqual(item["row_count"], 3)
        self.assertEqual(item["columns"], ["date", "close", "volume"])
        self.assertEqual(item["path"], "research/snapshots/csi300-daily/v1.json")
        self.assertEqual(item["size"], len(CANONICAL_V1.encode("utf-8")))
        self.assertEqual(item["revision"], saved["revision"])
        self.assertEqual(item["saved_at"], saved["saved_at"])
        json.dumps(item, ensure_ascii=False)  # 必须可 JSON 序列化

    def test_filter_by_name(self):
        self.save(name="alpha")
        self.save(name="alpha", data=CSV_V2)
        self.save(name="beta")
        items = research_store.list_snapshots(self.tmp, "alpha")
        self.assertEqual([(item["name"], item["version"]) for item in items], [("alpha", 2), ("alpha", 1)])
        self.assertEqual(research_store.list_snapshots(self.tmp, "missing"), [])
        self.assertStoreError(research_store.list_snapshots, self.tmp, "../evil", contains="快照名称")
        self.assertStoreError(research_store.list_snapshots, self.tmp, "ALPHA", contains="快照名称")

    def test_ignores_stray_files_and_dirs(self):
        self.save(name="alpha")
        root = self.tmp / "research" / "snapshots"
        (root / ".gitkeep").write_text("", encoding="utf-8")
        (root / "notes.txt").write_text("随手记", encoding="utf-8")
        (root / "v9.json").write_text("{}", encoding="utf-8")
        (root / "Bad Name").mkdir()
        (root / "Bad Name" / "v1.json").write_text("{}", encoding="utf-8")
        (root / "_staging").mkdir()
        (root / "_staging" / "readme.txt").write_text("x", encoding="utf-8")
        (root / "alpha" / "notes.txt").write_text("x", encoding="utf-8")
        (root / "alpha" / "v2.json.bak").write_text("x", encoding="utf-8")
        items = research_store.list_snapshots(self.tmp)
        self.assertEqual([(item["name"], item["version"]) for item in items], [("alpha", 1)])

    def test_corrupt_snapshot_makes_list_fail_loudly(self):
        self.save(name="alpha")
        target = self.tmp / "research" / "snapshots" / "alpha" / "v2.json"
        target.write_text("{not json", encoding="utf-8")
        message = self.assertStoreError(research_store.list_snapshots, self.tmp)
        self.assertIn("不是合法 JSON", message)
        self.assertIn("alpha/v2.json", message)

    def test_tampered_snapshot_makes_list_fail_loudly(self):
        self.save(name="alpha")
        target = self.tmp / "research" / "snapshots" / "alpha" / "v1.json"
        record = json.loads(target.read_text(encoding="utf-8"))
        record["data"] = record["data"].replace("4011.07", "9999.99")
        target.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        message = self.assertStoreError(research_store.list_snapshots, self.tmp)
        self.assertIn("损坏", message)
        self.assertIn("data 与 rows 不一致", message)


class GetSnapshotTests(StoreTestCase):
    def test_get_returns_full_record(self):
        saved = self.save()
        got = research_store.get_snapshot(self.tmp, "csi300-daily", 1)
        self.assertEqual(got["id"], saved["id"])
        self.assertEqual(got["version"], 1)
        self.assertEqual(got["hash"], saved["hash"])
        self.assertEqual(got["data"], CANONICAL_V1)
        self.assertEqual(got["rows"], saved["rows"])
        self.assertEqual(got["columns"], ["date", "close", "volume"])
        self.assertEqual(got["revision"], saved["revision"])
        self.assertEqual(got["path"], "research/snapshots/csi300-daily/v1.json")
        self.assertEqual(got["size"], saved["size"])
        # 版本号接受数字字符串（前端 JSON 里可能传字符串）。
        self.assertEqual(research_store.get_snapshot(self.tmp, "csi300-daily", "1")["version"], 1)
        # 读取不产生新文件。
        self.assertEqual(self.snapshot_files(), ["csi300-daily/v1.json"])

    def test_missing_versions(self):
        self.save()
        self.save(data=CSV_V2)
        message = self.assertStoreError(
            research_store.get_snapshot, self.tmp, "csi300-daily", 3, contains="不存在"
        )
        self.assertIn("csi300-daily v3", message)
        self.assertStoreError(research_store.get_snapshot, self.tmp, "no-such-name", 1, contains="不存在")
        self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", 0, contains="正整数")
        self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", -1, contains="正整数")
        self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", None, contains="version")
        self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", True, contains="正整数")
        self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", 1.5, contains="正整数")
        self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", "v1", contains="正整数")
        self.assertStoreError(research_store.get_snapshot, self.tmp, "../evil", 1, contains="快照名称")

    def test_get_on_missing_base(self):
        missing = self.tmp / "does-not-exist"
        self.assertStoreError(research_store.get_snapshot, missing, "alpha", 1, contains="不存在")
        self.assertEqual(research_store.list_snapshots(missing), [])
        self.assertStoreError(
            research_store.save_snapshot, missing, payload(name="alpha"), contains="仓库目录不存在"
        )
        self.assertFalse(missing.exists(), "对不存在的仓库根不应创建任何目录")

    def _tamper(self, version: int, mutate) -> str:
        target = self.tmp / "research" / "snapshots" / "csi300-daily" / f"v{version}.json"
        record = json.loads(target.read_text(encoding="utf-8"))
        mutate(record)
        target.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        return self.assertStoreError(
            research_store.get_snapshot, self.tmp, "csi300-daily", version, contains="损坏"
        )

    def test_corrupt_files(self):
        self.save()
        target = self.tmp / "research" / "snapshots" / "csi300-daily" / "v1.json"
        original = target.read_text(encoding="utf-8")

        def restore():
            target.write_text(original, encoding="utf-8")

        # 非 JSON
        target.write_text("{broken", encoding="utf-8")
        message = self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", 1)
        self.assertIn("不是合法 JSON", message)
        # 非 UTF-8
        target.write_bytes(b"\xff\xfe\x00\x00")
        message = self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", 1)
        self.assertIn("UTF-8", message)
        # 顶层不是对象
        target.write_text("[1, 2, 3]", encoding="utf-8")
        message = self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", 1)
        self.assertIn("损坏", message)

        restore()
        self._tamper(1, lambda record: record.update(schema=99))
        restore()
        self._tamper(1, lambda record: record.update(name="other"))
        restore()
        self._tamper(1, lambda record: record.update(version=2))
        restore()
        self._tamper(1, lambda record: record.update(hash="not-a-hash"))
        restore()
        self._tamper(1, lambda record: record.update(hash="0" * 64))
        restore()
        self._tamper(1, lambda record: record.update(data=record["data"].replace("4011.07", "9999.99")))
        restore()
        self._tamper(1, lambda record: record.update(rows=[["2026-12-28", "3980.12", "120000"]]))
        restore()
        self._tamper(1, lambda record: record.update(row_count=4))
        restore()
        self._tamper(1, lambda record: record.pop("revision"))
        restore()
        self._tamper(1, lambda record: record.update(columns=[]))
        restore()
        self._tamper(1, lambda record: record.update(source=123))
        restore()
        # 恢复后仍可正常读取。
        self.assertEqual(research_store.get_snapshot(self.tmp, "csi300-daily", 1)["data"], CANONICAL_V1)

    def test_consistently_forged_duplicate_keys_rejected(self):
        self.save()
        target = self.tmp / "research" / "snapshots" / "csi300-daily" / "v1.json"
        record = json.loads(target.read_text(encoding="utf-8"))
        record["rows"] = [
            ["2026-12-28", "3980.12", "120000"],
            ["2026-12-28", "4002.31", "135000"],
        ]
        record["row_count"] = 2
        record["data"] = "\n".join(
            [", ".join(record["columns"])] + [", ".join(row) for row in record["rows"]]
        )
        record["hash"] = sha(record["data"])
        target.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        message = self.assertStoreError(research_store.get_snapshot, self.tmp, "csi300-daily", 1)
        self.assertIn("行键", message)


# ---------------------------------------------------------------------------
# 对比
# ---------------------------------------------------------------------------


class CompareSnapshotsTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.v1 = self.save()["version"]
        self.v2 = self.save(data=CSV_V2)["version"]

    def test_diff_counts_and_details(self):
        result = research_store.compare_snapshots(self.tmp, "csi300-daily", self.v1, self.v2)
        self.assertEqual(result["name"], "csi300-daily")
        self.assertEqual((result["v1"], result["v2"]), (1, 2))
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["removed"], 1)
        self.assertEqual(result["changed"], 1)
        self.assertEqual(result["rows_before"], 3)
        self.assertEqual(result["rows_after"], 3)
        self.assertEqual(result["summary"], "v2 较 v1：新增 1 行、删除 1 行、修改 1 行；行数 3 → 3")
        self.assertFalse(result["identical"])
        self.assertTrue(result["header_changed"] is False)
        self.assertEqual(result["hash_before"], sha(CANONICAL_V1))
        self.assertEqual(result["hash_after"], sha(CANONICAL_V2))
        self.assertEqual(result["added_rows"], [{"key": "2026-12-31", "cells": ["2026-12-31", "4012.00", "140000"]}])
        self.assertEqual(result["removed_rows"], [{"key": "2026-12-28", "cells": ["2026-12-28", "3980.12", "120000"]}])
        self.assertEqual(
            result["changed_rows"],
            [
                {
                    "key": "2026-12-29",
                    "before": ["2026-12-29", "4002.31", "135000"],
                    "after": ["2026-12-29", "4002.35", "135000"],
                }
            ],
        )
        json.dumps(result, ensure_ascii=False)

    def test_compare_is_symmetric_in_roles(self):
        forward = research_store.compare_snapshots(self.tmp, "csi300-daily", 1, 2)
        backward = research_store.compare_snapshots(self.tmp, "csi300-daily", 2, 1)
        self.assertEqual((forward["added"], forward["removed"], forward["changed"]), (1, 1, 1))
        self.assertEqual((backward["added"], backward["removed"], backward["changed"]), (1, 1, 1))
        self.assertEqual(backward["rows_before"], 3)
        self.assertEqual(backward["rows_after"], 3)
        self.assertEqual(backward["added_rows"][0]["key"], "2026-12-28")
        self.assertEqual(backward["removed_rows"][0]["key"], "2026-12-31")
        self.assertEqual(backward["changed_rows"][0]["before"], ["2026-12-29", "4002.35", "135000"])
        self.assertEqual(backward["changed_rows"][0]["after"], ["2026-12-29", "4002.31", "135000"])
        self.assertIn("v1 较 v2", backward["summary"])

    def test_compare_same_version(self):
        result = research_store.compare_snapshots(self.tmp, "csi300-daily", 2, 2)
        self.assertTrue(result["identical"])
        self.assertEqual((result["added"], result["removed"], result["changed"]), (0, 0, 0))
        self.assertEqual((result["rows_before"], result["rows_after"]), (3, 3))
        self.assertEqual(result["summary"], "v2 与 v2 相同：无变化（3 行）")
        self.assertEqual(result["added_rows"], [])
        self.assertEqual(result["removed_rows"], [])
        self.assertEqual(result["changed_rows"], [])

    def test_reorder_only_is_not_a_row_change(self):
        self.save(data=CSV_V3)  # v3 = 与 v2 行相同但顺序颠倒
        result = research_store.compare_snapshots(self.tmp, "csi300-daily", 2, 3)
        self.assertFalse(result["identical"], "行顺序不同 → 规范化哈希不同")
        self.assertEqual((result["added"], result["removed"], result["changed"]), (0, 0, 0))
        self.assertTrue(result["order_changed"])
        self.assertFalse(result["header_changed"])
        self.assertIn("行顺序不同", result["summary"])
        self.assertIn("行内容无变化", result["summary"])
        self.assertIn("3 → 3", result["summary"])

    def test_header_change_is_reported(self):
        self.save(data=CSV_V4)  # v3：列名 close → 收盘，行内容不变
        result = research_store.compare_snapshots(self.tmp, "csi300-daily", 2, 3)
        self.assertFalse(result["identical"])
        self.assertTrue(result["header_changed"])
        self.assertFalse(result["order_changed"])
        self.assertEqual((result["added"], result["removed"], result["changed"]), (0, 0, 0))
        self.assertIn("表头", result["summary"])
        self.assertEqual(result["columns_before"], ["date", "close", "volume"])
        self.assertEqual(result["columns_after"], ["date", "收盘", "volume"])

    def test_column_count_change_marks_changed_rows(self):
        self.save(data="date, close\n2026-12-29, 4002.35\n2026-12-30, 4011.07\n")  # v3 少一列
        result = research_store.compare_snapshots(self.tmp, "csi300-daily", 2, 3)
        self.assertTrue(result["header_changed"])
        self.assertEqual(result["removed"], 1)  # 2026-12-31 不在 v3
        self.assertEqual(result["changed"], 2)  # 两行都少了 volume 列
        self.assertEqual(result["added"], 0)
        self.assertEqual((result["rows_before"], result["rows_after"]), (3, 2))

    def test_compare_errors(self):
        self.assertStoreError(research_store.compare_snapshots, self.tmp, "csi300-daily", 1, 9, contains="不存在")
        self.assertStoreError(research_store.compare_snapshots, self.tmp, "csi300-daily", 0, 1, contains="v1")
        self.assertStoreError(research_store.compare_snapshots, self.tmp, "csi300-daily", 1, "x", contains="v2")
        self.assertStoreError(research_store.compare_snapshots, self.tmp, "csi300-daily", None, 1, contains="v1")
        self.assertStoreError(research_store.compare_snapshots, self.tmp, "../evil", 1, 2, contains="快照名称")
        self.assertStoreError(research_store.compare_snapshots, self.tmp, "missing", 1, 2, contains="不存在")

    def test_compare_is_read_only(self):
        before = {path: (self.tmp / "research" / "snapshots" / path).read_bytes() for path in self.snapshot_files()}
        research_store.compare_snapshots(self.tmp, "csi300-daily", 1, 2)
        after = {path: (self.tmp / "research" / "snapshots" / path).read_bytes() for path in self.snapshot_files()}
        self.assertEqual(before, after)


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


class ExportSnapshotTests(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.save()  # v1
        self.save(data=CSV_V2)  # v2

    def test_csv_export_single_version(self):
        result = research_store.export_snapshot(self.tmp, "csi300-daily", 1)
        self.assertEqual(result["filename"], "csi300-daily-v1.csv")
        self.assertEqual(result["format"], "csv")
        self.assertEqual(result["content"], CANONICAL_V1 + "\n")
        self.assertIn("2026-12-28", result["content"])
        self.assertNotIn("2026-12-31", result["content"], "只导出选中的单一版本")
        self.assertNotIn("4002.35", result["content"])
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["hash"], sha(CANONICAL_V1))
        self.assertEqual(result["media_type"], "text/csv; charset=utf-8")

    def test_json_export_single_version(self):
        result = research_store.export_snapshot(self.tmp, "csi300-daily", 2, "json")
        self.assertEqual(result["filename"], "csi300-daily-v2.json")
        self.assertEqual(result["format"], "json")
        document = json.loads(result["content"])
        self.assertEqual(document["version"], 2)
        self.assertEqual(document["name"], "csi300-daily")
        self.assertEqual(document["hash"], sha(CANONICAL_V2))
        self.assertEqual(document["rows"][0], ["2026-12-29", "4002.35", "135000"])
        # 只导出 v2：v1 才有的 2026-12-28 数据行不应出现在数据里（period 元信息里的日期不算）。
        self.assertNotIn("2026-12-28", document["data"])
        self.assertNotIn("2026-12-28", [cell for row in document["rows"] for cell in row])
        self.assertNotIn('"id": "csi300-daily-v1"', result["content"])
        self.assertNotIn('"path"', result["content"])
        self.assertNotIn(str(self.tmp), result["content"])
        self.assertTrue(result["content"].endswith("\n"))

    def test_markdown_export(self):
        result = research_store.export_snapshot(self.tmp, "csi300-daily", 1, "markdown")
        self.assertEqual(result["filename"], "csi300-daily-v1.md")
        self.assertEqual(result["format"], "markdown")
        content = result["content"]
        self.assertIn("# 数据快照：csi300-daily · v1", content)
        self.assertIn(f"`{sha(CANONICAL_V1)}`", content)
        self.assertIn("- 数据来源：中证指数有限公司", content)
        self.assertIn("- 统计区间：2026-12-28 至 2026-12-30", content)
        self.assertIn("- 采集日期：2026-12-31", content)
        self.assertIn("- 数据行数：3 行（不含表头）", content)
        self.assertIn("- 修订摘要：首个版本：共 3 行（全部为新增）", content)
        self.assertIn("收盘价，不复权；仅作研究记录", content)
        self.assertIn("| date | close | volume |", content)
        self.assertIn("| --- | --- | --- |", content)
        self.assertIn("| 2026-12-30 | 4011.07 | 128000 |", content)
        # 只导出 v1 的数据行：v2 才有的 2026-12-31 数据行与修改后的 4002.35 不应出现。
        self.assertNotIn("| 2026-12-31 |", content)
        self.assertNotIn("4002.35", content)
        self.assertNotIn("140000", content)
        self.assertTrue(content.endswith("\n"))

    def test_md_alias_and_case(self):
        markdown = research_store.export_snapshot(self.tmp, "csi300-daily", 1, "markdown")
        for fmt in ("md", "MD", "Markdown", " markdown "):
            with self.subTest(fmt=fmt):
                self.assertEqual(
                    research_store.export_snapshot(self.tmp, "csi300-daily", 1, fmt)["content"],
                    markdown["content"],
                )
        for fmt in ("CSV", " csv "):
            self.assertEqual(
                research_store.export_snapshot(self.tmp, "csi300-daily", 1, fmt)["format"], "csv"
            )
        self.assertEqual(
            research_store.export_snapshot(self.tmp, "csi300-daily", 1, None)["format"], "csv"
        )

    def test_markdown_escapes_pipes_in_cells(self):
        self.save(name="pipe", data="label, value\na|b, 1.0\nc, 2.0\n")
        content = research_store.export_snapshot(self.tmp, "pipe", 1, "markdown")["content"]
        self.assertIn("| a\\|b | 1.0 |", content)

    def test_export_errors(self):
        message = self.assertStoreError(
            research_store.export_snapshot, self.tmp, "csi300-daily", 1, "html", contains="不支持"
        )
        self.assertIn("csv", message)
        self.assertStoreError(research_store.export_snapshot, self.tmp, "csi300-daily", 1, 123, contains="文本")
        self.assertStoreError(research_store.export_snapshot, self.tmp, "csi300-daily", 9, contains="不存在")
        self.assertStoreError(research_store.export_snapshot, self.tmp, "../evil", 1, contains="快照名称")

    def test_export_does_not_write_files(self):
        before = self.snapshot_files()
        for fmt in ("csv", "json", "markdown"):
            research_store.export_snapshot(self.tmp, "csi300-daily", 1, fmt)
        self.assertEqual(self.snapshot_files(), before)


# ---------------------------------------------------------------------------
# 路径安全：符号链接越界
# ---------------------------------------------------------------------------


class PathSafetyTests(StoreTestCase):
    def test_snapshots_root_symlink_outside_is_refused(self):
        base = self.tmp / "repo"
        outside = self.tmp / "outside"
        (base / "research").mkdir(parents=True)
        outside.mkdir()
        if not self.make_symlink(base / "research" / "snapshots", outside):
            self.skipTest("当前平台/权限无法创建符号链接")
        message = self.assertStoreError(
            research_store.save_snapshot, base, payload(name="alpha"), contains="不在仓库内"
        )
        self.assertIn("拒绝", message)
        self.assertEqual(list(outside.iterdir()), [], "绝不能写到仓库之外的链接目标")
        self.assertStoreError(research_store.list_snapshots, base, contains="不在仓库内")
        self.assertStoreError(research_store.get_snapshot, base, "alpha", 1, contains="不在仓库内")

    def test_slug_dir_symlink_outside_is_refused(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        root = self.tmp / "research" / "snapshots"
        root.mkdir(parents=True)
        if not self.make_symlink(root / "alpha", outside):
            self.skipTest("当前平台/权限无法创建符号链接")
        self.assertStoreError(
            research_store.save_snapshot, self.tmp, payload(name="alpha"), contains="快照库之外"
        )
        self.assertEqual(list(outside.iterdir()), [], "绝不能写到仓库之外的链接目标")
        self.assertStoreError(research_store.list_snapshots, self.tmp, contains="快照库之外")
        self.assertStoreError(research_store.get_snapshot, self.tmp, "alpha", 1, contains="快照库之外")

    def test_version_file_symlink_outside_is_refused(self):
        saved = self.save(name="alpha")
        outside = self.tmp / "outside"
        outside.mkdir()
        real = self.tmp / "research" / "snapshots" / "alpha" / "v1.json"
        stolen = outside / "v1.json"
        real.replace(stolen)
        stolen_bytes = stolen.read_bytes()
        if not self.make_symlink(real, stolen):
            self.skipTest("当前平台/权限无法创建符号链接")
        self.assertStoreError(
            research_store.get_snapshot, self.tmp, "alpha", 1, contains="快照库之外"
        )
        self.assertStoreError(research_store.list_snapshots, self.tmp, contains="快照库之外")
        # 保存下一版需要读取上一版生成修订摘要，同样必须拒绝。
        self.assertStoreError(
            research_store.save_snapshot, self.tmp, payload(name="alpha"), contains="上一版"
        )
        self.assertEqual(stolen.read_bytes(), stolen_bytes, "仓库外的目标文件不应被改写")
        self.assertEqual(saved["version"], 1)
        self.assertEqual(
            sorted(path.name for path in (self.tmp / "research" / "snapshots" / "alpha").iterdir()),
            ["v1.json"],
            "拒绝写入后不应多出新版本文件",
        )

    def test_slug_directory_occupied_by_file(self):
        root = self.tmp / "research" / "snapshots"
        root.mkdir(parents=True)
        (root / "alpha").write_text("占位", encoding="utf-8")
        message = self.assertStoreError(
            research_store.save_snapshot, self.tmp, payload(name="alpha"), contains="同名文件"
        )
        self.assertIn("alpha", message)
        self.assertEqual((root / "alpha").read_text(encoding="utf-8"), "占位")

    def test_only_snapshot_tree_is_written(self):
        self.save(name="alpha")
        self.save(name="alpha", data=CSV_V2)
        self.save(name="beta")
        research_store.compare_snapshots(self.tmp, "alpha", 1, 2)
        for fmt in ("csv", "json", "markdown"):
            research_store.export_snapshot(self.tmp, "alpha", 1, fmt)
        written = sorted(
            path.relative_to(self.tmp).as_posix() for path in self.tmp.rglob("*") if path.is_file()
        )
        self.assertEqual(
            written,
            [
                "research/snapshots/alpha/v1.json",
                "research/snapshots/alpha/v2.json",
                "research/snapshots/beta/v1.json",
            ],
        )


# ---------------------------------------------------------------------------
# handle：/api/manage/research 的 op 协议
# ---------------------------------------------------------------------------


class HandleTests(StoreTestCase):
    def test_full_protocol_round_trip(self):
        # list（空）
        listed = research_store.handle(self.tmp, {"op": "list"})
        self.assertEqual(listed, {"ok": True, "snapshots": []})

        # save（嵌套 payload）
        saved = research_store.handle(self.tmp, {"op": "save", "payload": payload()})
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["snapshot"]["version"], 1)
        self.assertEqual(saved["snapshot"]["path"], "research/snapshots/csi300-daily/v1.json")

        # save（第二版）
        second = research_store.handle(self.tmp, {"op": "save", "payload": payload(data=CSV_V2)})
        self.assertEqual(second["snapshot"]["version"], 2)
        self.assertEqual(second["snapshot"]["revision"]["added"], 1)

        # list（带 name / 不带 name）
        listed = research_store.handle(self.tmp, {"op": "list"})
        self.assertEqual([(item["name"], item["version"]) for item in listed["snapshots"]], [("csi300-daily", 2), ("csi300-daily", 1)])
        listed = research_store.handle(self.tmp, {"op": "list", "name": "csi300-daily"})
        self.assertEqual(len(listed["snapshots"]), 2)
        self.assertEqual(research_store.handle(self.tmp, {"op": "list", "name": ""})["snapshots"], listed["snapshots"])

        # get
        got = research_store.handle(self.tmp, {"op": "get", "name": "csi300-daily", "version": 1})
        self.assertTrue(got["ok"])
        self.assertEqual(got["snapshot"]["data"], CANONICAL_V1)
        self.assertEqual(got["snapshot"]["rows"][0], ["2026-12-28", "3980.12", "120000"])

        # compare
        compared = research_store.handle(
            self.tmp, {"op": "compare", "name": "csi300-daily", "v1": 1, "v2": 2}
        )
        self.assertTrue(compared["ok"])
        self.assertEqual(
            {key: compared["compare"][key] for key in ("added", "removed", "changed", "rows_before", "rows_after")},
            {"added": 1, "removed": 1, "changed": 1, "rows_before": 3, "rows_after": 3},
        )
        self.assertIn("v2 较 v1", compared["compare"]["summary"])

        # export：format 与别名 fmt
        exported = research_store.handle(
            self.tmp, {"op": "export", "name": "csi300-daily", "version": 1, "format": "csv"}
        )
        self.assertTrue(exported["ok"])
        self.assertEqual(exported["export"]["filename"], "csi300-daily-v1.csv")
        self.assertEqual(exported["export"]["content"], CANONICAL_V1 + "\n")
        self.assertNotIn("2026-12-31", exported["export"]["content"])
        aliased = research_store.handle(
            self.tmp, {"op": "export", "name": "csi300-daily", "version": 1, "fmt": "md"}
        )
        self.assertEqual(aliased["export"]["filename"], "csi300-daily-v1.md")
        defaulted = research_store.handle(
            self.tmp, {"op": "export", "name": "csi300-daily", "version": 2}
        )
        self.assertEqual(defaulted["export"]["format"], "csv")
        self.assertEqual(defaulted["export"]["filename"], "csi300-daily-v2.csv")

        # 所有响应都可 JSON 序列化
        for response in (listed, got, compared, exported, aliased, defaulted, saved, second):
            json.dumps(response, ensure_ascii=False)

    def test_flattened_save_is_accepted(self):
        request = {"op": "save", **payload(name="flat")}
        result = research_store.handle(self.tmp, request)
        self.assertEqual(result["snapshot"]["name"], "flat")
        self.assertEqual(result["snapshot"]["version"], 1)
        self.assertEqual(research_store.list_snapshots(self.tmp, "flat")[0]["row_count"], 3)

    def test_op_is_case_insensitive_and_trimmed(self):
        saved = research_store.handle(self.tmp, {"op": " SAVE ", "payload": payload(name="ops")})
        self.assertEqual(saved["snapshot"]["name"], "ops")
        self.assertEqual(len(research_store.handle(self.tmp, {"op": "LIST"})["snapshots"]), 1)

    def test_bad_requests(self):
        for bad in (None, [], "list", 1):
            with self.subTest(request=repr(bad)):
                self.assertStoreError(research_store.handle, self.tmp, bad, contains="JSON 对象")
        self.assertStoreError(research_store.handle, self.tmp, {}, contains="缺少 op")
        self.assertStoreError(research_store.handle, self.tmp, {"op": "  "}, contains="缺少 op")
        self.assertStoreError(research_store.handle, self.tmp, {"op": 1}, contains="缺少 op")
        message = self.assertStoreError(research_store.handle, self.tmp, {"op": "delete"}, contains="未知")
        self.assertIn("list", message)

    def test_errors_propagate_as_store_error(self):
        self.assertStoreError(
            research_store.handle, self.tmp, {"op": "save", "payload": payload(name="../evil")}, contains="快照名称"
        )
        self.assertStoreError(
            research_store.handle, self.tmp, {"op": "save", "payload": payload(data="")}, contains="数据为空"
        )
        self.assertStoreError(
            research_store.handle, self.tmp, {"op": "save", "payload": "not-a-dict"}, contains="对象"
        )
        self.assertStoreError(
            research_store.handle, self.tmp, {"op": "get", "name": "csi300-daily", "version": 1}, contains="不存在"
        )
        self.assertStoreError(
            research_store.handle, self.tmp, {"op": "compare", "name": "csi300-daily", "v1": 1}, contains="v2"
        )
        # 先存一版，再验证不支持的导出格式。
        research_store.handle(self.tmp, {"op": "save", "payload": payload()})
        self.assertStoreError(
            research_store.handle,
            self.tmp,
            {"op": "export", "name": "csi300-daily", "version": 1, "format": "pdf"},
            contains="不支持",
        )
        self.assertEqual(self.snapshot_files(), ["csi300-daily/v1.json"])

    def test_store_error_is_value_error(self):
        self.assertTrue(issubclass(research_store.StoreError, ValueError))
        with self.assertRaises(ValueError):
            research_store.handle(self.tmp, {"op": "nope"})

    def test_public_api_surface(self):
        for name in ("StoreError", "snapshot_dir", "save_snapshot", "list_snapshots",
                     "get_snapshot", "compare_snapshots", "export_snapshot", "handle"):
            self.assertTrue(hasattr(research_store, name), f"缺少公开接口 {name}")
        for name in ("StoreError", "snapshot_dir", "save_snapshot", "list_snapshots",
                     "get_snapshot", "compare_snapshots", "export_snapshot", "handle"):
            self.assertIn(name, research_store.__all__)


if __name__ == "__main__":
    unittest.main()
