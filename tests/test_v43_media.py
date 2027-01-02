"""V4.3 媒体库测试。

覆盖：原件私有保存、SHA-256 去重、显式公开（含自定义文件名/越界清理）、
压缩（Pillow 去 EXIF/限边/JPEG/WebP；ffmpeg mock；缺依赖降级；PDF/EPUB/乐谱 skipped）、
引用/孤儿/缺失扫描、25 MiB 告警与拒绝、取消公开/删除的引用保护、预览路径安全。

全部使用临时目录；不触碰真实 ``.studio-state``、私稿或线上服务。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import media_library as ml
from tests.support import TempDirMixin

try:  # Pillow 是可选依赖；缺失时相关用例自动跳过，降级分支另行 mock 覆盖。
    from PIL import Image
except ImportError:  # pragma: no cover - 取决于运行环境
    Image = None

PNG_HEADER = b"\x89PNG\r\n\x1a\n"
PNG_BYTES = PNG_HEADER + b"fake-png-body-for-media-tests"
LIMIT = 25 * 1024 * 1024


def _state(base: Path) -> Path:
    return base / ".studio-state" / "creation"


def _jpeg_bytes(width: int = 2600, height: int = 1800, exif_text: str = "TestPhone", quality: int = 95) -> bytes:
    """生成一张带 EXIF 的随机 JPEG（噪声图保证压缩有收益）。"""
    image = Image.frombytes("RGB", (width, height), os.urandom(width * height * 3))
    exif = image.getexif()
    if exif_text:
        exif[0x010F] = exif_text
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=quality, exif=exif.tobytes() if exif_text else b"")
    return buf.getvalue()


class MediaLibraryTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = self.tmp / "repo"
        self.base.mkdir()

    # -- helpers ---------------------------------------------------------

    def add(self, filename="photo.png", data=None, **kwargs):
        payload = PNG_BYTES if data is None else data
        return ml.add_asset(self.base, filename=filename, data=payload, **kwargs)["asset"]

    def source_file(self, asset):
        return _state(self.base) / "media" / "sources" / asset["id"] / asset["original_name"]

    def write_post(self, name: str, text: str) -> Path:
        posts = self.base / "posts"
        posts.mkdir(parents=True, exist_ok=True)
        path = posts / name
        path.write_text(text, encoding="utf-8")
        return path

    # -- add / dedupe ----------------------------------------------------

    def test_add_asset_stores_private_original_and_metadata(self):
        data = PNG_BYTES
        result = ml.add_asset(
            self.base,
            filename="旅行 照片.png",
            data=data,
            title="旅行",
            tags="风景, 2027",
        )
        self.assertFalse(result["duplicate"])
        asset = result["asset"]
        self.assertRegex(asset["id"], r"^med-[0-9a-f]{12}$")
        self.assertEqual(asset["title"], "旅行")
        self.assertEqual(asset["original_name"], "旅行 照片.png")
        self.assertEqual(asset["ext"], "png")
        self.assertEqual(asset["kind"], "image")
        self.assertEqual(asset["mime"], "image/png")
        self.assertEqual(asset["size"], len(data))
        self.assertEqual(asset["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(asset["tags"], ["风景", "2027"])
        self.assertEqual(asset["visibility"], "private")
        self.assertIsNone(asset["public"])
        self.assertIsNone(asset["derivative"])
        self.assertEqual(asset["references"], [])
        self.assertTrue(asset["orphan"])
        self.assertTrue(asset["created_at"])
        source = self.source_file(asset)
        self.assertTrue(source.is_file(), "原件必须保存到 state/media/sources/<id>/<name>")
        self.assertEqual(source.read_bytes(), data)
        self.assertFalse((self.base / "static").exists(), "add_asset 不得写入 static/")
        self.assertEqual(ml.get_asset(self.base, asset["id"])["id"], asset["id"])
        self.assertEqual(len(ml.list_assets(self.base)), 1)

    def test_sha256_dedupe_returns_existing_asset(self):
        first = self.add(filename="a.png", title="第一张")
        second = ml.add_asset(self.base, filename="copy.png", data=PNG_BYTES, title="副本")
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["asset"]["id"], first["id"])
        self.assertEqual(second["asset"]["title"], "第一张", "重复素材不应覆盖已有标题")
        self.assertEqual(len(ml.list_assets(self.base)), 1)
        source_dirs = list((_state(self.base) / "media" / "sources").iterdir())
        self.assertEqual(len(source_dirs), 1)
        # 不同内容得到不同素材
        other = ml.add_asset(self.base, filename="b.png", data=PNG_HEADER + b"other")
        self.assertFalse(other["duplicate"])
        self.assertNotEqual(other["asset"]["id"], first["id"])
        self.assertEqual(len(ml.list_assets(self.base)), 2)

    def test_kind_and_mime_classification(self):
        cases = [
            ("a.png", PNG_HEADER + b"1", "image", "image/png"),
            ("a.jpg", b"\xff\xd8\xff\xe0" + b"2", "image", "image/jpeg"),
            ("a.avif", b"3", "image", "image/avif"),
            ("a.mp3", b"ID3" + b"4", "audio", "audio/mpeg"),
            ("a.wav", b"RIFF" + b"5", "audio", "audio/wav"),
            ("a.flac", b"fLaC" + b"6", "audio", "audio/flac"),
            ("a.mp4", b"7", "video", "video/mp4"),
            ("a.webm", b"8", "video", "video/webm"),
            ("a.mov", b"9", "video", "video/quicktime"),
            ("a.pdf", b"%PDF-1.7" + b"a", "pdf", "application/pdf"),
            ("a.epub", b"PK" + b"b", "epub", "application/epub+zip"),
            ("a.musicxml", b"<score/>" + b"c", "score", "application/vnd.recordare.musicxml+xml"),
            ("a.mxl", b"d", "score", "application/vnd.recordare.musicxml"),
            ("a.mid", b"MThd" + b"e", "score", "audio/midi"),
            ("a.midi", b"MThd" + b"f", "score", "audio/midi"),
            ("a.ly", b"\\version" + b"g", "score", "text/plain"),
            ("a.mscz", b"h", "score", "application/octet-stream"),
            ("a.mscx", b"i", "score", "application/x-musescore"),
        ]
        for name, data, kind, mime in cases:
            with self.subTest(name=name):
                asset = self.add(filename=name, data=data)
                self.assertEqual(asset["kind"], kind)
                self.assertEqual(asset["mime"], mime)
        other = self.add(filename="mystery.bin", data=b"\x00\x01unknown")
        self.assertEqual(other["kind"], "other")
        self.assertEqual(other["mime"], "application/octet-stream")
        self.assertIn("未知文件类型", other["note"])

    def test_add_rejects_empty_and_non_bytes(self):
        with self.assertRaises(ml.MediaError) as ctx:
            ml.add_asset(self.base, filename="empty.png", data=b"")
        self.assertIn("空", ctx.exception.message)
        with self.assertRaises(ml.MediaError):
            ml.add_asset(self.base, filename="x.png", data="not-bytes")  # type: ignore[arg-type]
        self.assertEqual(ml.list_assets(self.base), [])

    # -- explicit public selection --------------------------------------

    def test_select_public_falls_back_to_original_and_copies_bytes(self):
        asset = self.add(filename="photo.png")
        pub = ml.select_public(self.base, asset["id"])
        public = pub["public"]
        expected_name = f"{asset['sha256'][:16]}-photo.png"
        self.assertEqual(public["path"], f"static/portfolio/{expected_name}")
        self.assertEqual(public["url"], f"/static/portfolio/{expected_name}")
        self.assertEqual(public["variant"], "original")
        self.assertEqual(public["sha256"], asset["sha256"])
        self.assertEqual(public["size"], len(PNG_BYTES))
        self.assertTrue(public["selected_at"])
        self.assertEqual(pub["visibility"], "public")
        public_file = self.base / "static" / "portfolio" / expected_name
        self.assertTrue(public_file.is_file())
        self.assertEqual(public_file.read_bytes(), PNG_BYTES)
        # 源件仍在私有区，未被移动
        self.assertEqual(self.source_file(asset).read_bytes(), PNG_BYTES)
        # 再次选择同一版本是幂等的
        again = ml.select_public(self.base, asset["id"])
        self.assertEqual(again["public"]["path"], public["path"])
        self.assertEqual(len(list((self.base / "static" / "portfolio").iterdir())), 1)
        with self.assertRaises(ml.MediaError) as ctx:
            ml.select_public(self.base, asset["id"], variant="huge")
        self.assertEqual(ctx.exception.code, "bad-variant")

    def test_select_public_custom_filename_is_sanitized_and_stays_in_portfolio(self):
        asset = self.add(filename="photo.png")
        pub = ml.select_public(self.base, asset["id"], filename="../../evil cover#1.png")
        name = Path(pub["public"]["path"]).name
        self.assertEqual(name, f"{asset['sha256'][:16]}-evil-cover-1.png")
        self.assertEqual(pub["public"]["path"], f"static/portfolio/{name}")
        self.assertTrue((self.base / "static" / "portfolio" / name).is_file())
        # 没有任何文件逃出 static/portfolio
        escaped = [p for p in self.base.rglob("*evil*") if p.is_file() and "portfolio" not in p.parts]
        self.assertEqual(escaped, [])
        # 自定义文件名缺扩展名时自动补上所选版本的扩展名
        other = self.add(filename="second.png", data=PNG_HEADER + b"second")
        pub2 = ml.select_public(self.base, other["id"], filename="cover")
        self.assertTrue(pub2["public"]["path"].endswith("-cover.png"))

    def test_select_public_rejects_over_25mib(self):
        big = PNG_HEADER + b"\x00" * (LIMIT + 16)
        asset = self.add(filename="huge.png", data=big, title="超大原图")
        self.assertIn("25 MiB", asset["note"])
        report = ml.size_report(self.base)
        self.assertEqual(report["count"], 1)
        self.assertTrue(any(item["asset_id"] == asset["id"] for item in report["over_limit"]))
        self.assertTrue(any("25 MiB" in message for message in report["warnings"]))
        with self.assertRaises(ml.MediaError) as ctx:
            ml.select_public(self.base, asset["id"])
        self.assertEqual(ctx.exception.code, "over-limit")
        self.assertIn("25 MiB", ctx.exception.message)
        self.assertFalse((self.base / "static" / "portfolio").exists())
        self.assertIsNone(ml.get_asset(self.base, asset["id"])["public"])

    def test_select_public_rejects_oversized_derivative(self):
        """派生副本同样受 25 MiB 限制（用伪造的 derivative 元数据验证）。"""
        asset = self.add(filename="video.mp4", data=b"\x00\x00\x00\x18ftypmp42" + b"x" * 64)
        meta_path = _state(self.base) / "media" / "assets" / f"{asset['id']}.json"
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        deriv_dir = _state(self.base) / "media" / "derivatives" / asset["id"]
        deriv_dir.mkdir(parents=True)
        deriv_file = deriv_dir / "video.mp4"
        deriv_file.write_bytes(b"y" * (LIMIT + 8))
        raw["derivative"] = {
            "path": f"derivatives/{asset['id']}/video.mp4",
            "name": "video.mp4",
            "size": LIMIT + 8,
            "sha256": hashlib.sha256(deriv_file.read_bytes()).hexdigest(),
            "kind": "video",
            "mime": "video/mp4",
            "width": 0,
            "height": 0,
            "compression": {"encoder": "ffmpeg"},
            "note": "",
        }
        meta_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ml.MediaError) as ctx:
            ml.select_public(self.base, asset["id"], variant="derivative")
        self.assertEqual(ctx.exception.code, "over-limit")
        self.assertFalse((self.base / "static" / "portfolio").exists())
        # 仍可显式选择较小的原件
        pub = ml.select_public(self.base, asset["id"], variant="original")
        self.assertEqual(pub["public"]["variant"], "original")

    # -- references / orphans / missing ---------------------------------

    def test_references_scan_posts_works_portfolio_interactive_and_missing(self):
        asset_a = self.add(filename="a.png", data=PNG_HEADER + b"A", title="A")
        pub = ml.select_public(self.base, asset_a["id"])
        name_a = Path(pub["public"]["path"]).name
        asset_b = self.add(filename="b.txt", data=b"plain notes", title="B")
        asset_c = self.add(filename="c.png", data=PNG_HEADER + b"C", title="C")

        self.write_post("2027-01-02-demo.md", f"![A](static/portfolio/{name_a})\n\n![gone](static/portfolio/deadbeefdeadbeef-gone.png)\n")
        (self.base / "works.json").write_text(
            json.dumps({"works": [{"id": "w1", "cover": f"static/portfolio/{name_a}"}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        (self.base / "static" / "portfolio" / "notes.txt").write_text(f"see asset {asset_b['id']}\n", encoding="utf-8")
        interactive = self.base / "static" / "interactive" / "demo"
        interactive.mkdir(parents=True)
        (interactive / "index.html").write_text(f'<img src="/static/portfolio/{name_a}">', encoding="utf-8")

        result = ml.references(self.base)
        rows = {row["id"]: row for row in result["assets"]}
        sources_a = {ref["source"] for ref in rows[asset_a["id"]]["references"]}
        self.assertIn("posts/2027-01-02-demo.md", sources_a)
        self.assertIn("works.json", sources_a)
        self.assertIn("static/interactive/demo/index.html", sources_a)
        self.assertEqual([ref["source"] for ref in rows[asset_b["id"]]["references"]], ["static/portfolio/notes.txt"])
        self.assertEqual(rows[asset_c["id"]]["references"], [])
        self.assertEqual(result["orphans"], [asset_c["id"]])
        self.assertEqual(result["public_unreferenced"], [])
        self.assertEqual(result["scanned"]["posts"], 1)
        self.assertTrue(result["scanned"]["works"])
        self.assertGreaterEqual(result["scanned"]["portfolio"], 1)
        self.assertGreaterEqual(result["scanned"]["interactive"], 1)
        missing_paths = {entry["path"] for entry in result["missing"]}
        self.assertIn("static/portfolio/deadbeefdeadbeef-gone.png", missing_paths)
        # references() 会把最新引用写回素材记录
        raw_meta = json.loads((_state(self.base) / "media" / "assets" / f"{asset_a['id']}.json").read_text(encoding="utf-8"))
        self.assertTrue(raw_meta["references"])
        self.assertEqual({ref["source"] for ref in raw_meta["references"]}, sources_a)
        self.assertNotIn("orphan", raw_meta)
        # 公开副本被手动删除后应报告缺失（asset 级 + 引用级）
        (self.base / pub["public"]["path"]).unlink()
        after = ml.references(self.base)
        self.assertTrue(
            any(entry["surface"] == "asset" and entry["asset_id"] == asset_a["id"] for entry in after["missing"]),
            after["missing"],
        )
        # 仍被引用 → 不允许取消公开
        with self.assertRaises(ml.MediaError):
            ml.unselect_public(self.base, asset_a["id"])

    def test_orphans_and_public_unreferenced(self):
        asset = self.add(filename="lonely.png")
        self.assertEqual(ml.references(self.base)["orphans"], [asset["id"]])
        ml.select_public(self.base, asset["id"])
        result = ml.references(self.base)
        self.assertEqual(result["orphans"], [asset["id"]])
        self.assertEqual(result["public_unreferenced"], [asset["id"]])
        self.assertEqual(ml.size_report(self.base)["orphans"], [asset["id"]])
        # 无引用时允许取消公开
        cleared = ml.unselect_public(self.base, asset["id"])
        self.assertIsNone(cleared["public"])
        self.assertFalse((self.base / "static" / "portfolio").exists() and any((self.base / "static" / "portfolio").iterdir()))

    def test_unselect_public_refuses_while_referenced_then_succeeds(self):
        asset = self.add(filename="photo.png")
        pub = ml.select_public(self.base, asset["id"])
        public_file = self.base / pub["public"]["path"]
        post = self.write_post("2027-01-02-use.md", f"![p]({pub['public']['path']})\n")
        self.assertEqual(len(ml.references(self.base)["orphans"]), 0)
        with self.assertRaises(ml.MediaError) as ctx:
            ml.unselect_public(self.base, asset["id"])
        self.assertEqual(ctx.exception.code, "in-use")
        self.assertIn("posts/2027-01-02-use.md", ctx.exception.message)
        self.assertTrue(public_file.is_file())
        self.assertIsNotNone(ml.get_asset(self.base, asset["id"])["public"])
        # 删除同样被引用保护
        with self.assertRaises(ml.MediaError) as ctx:
            ml.delete_asset(self.base, asset["id"], confirm=True)
        self.assertEqual(ctx.exception.code, "in-use")
        # 移除引用后即可取消公开
        post.unlink()
        self.assertEqual(ml.references(self.base)["orphans"], [asset["id"]])
        cleared = ml.unselect_public(self.base, asset["id"])
        self.assertIsNone(cleared["public"])
        self.assertEqual(cleared["visibility"], "private")
        self.assertFalse(public_file.exists(), "取消公开应删除 static/portfolio 副本")
        self.assertTrue(self.source_file(asset).is_file(), "取消公开不得删除私有源件")
        deleted = ml.delete_asset(self.base, asset["id"], confirm=True)
        self.assertTrue(deleted["deleted"])
        self.assertFalse(self.source_file(asset).exists())
        self.assertEqual(ml.list_assets(self.base), [])

    # -- delete safety ---------------------------------------------------

    def test_delete_requires_confirm_and_protects_public_asset(self):
        asset = self.add(filename="photo.png", data=PNG_HEADER + b"delete-me")
        with self.assertRaises(ml.MediaError) as ctx:
            ml.delete_asset(self.base, asset["id"])
        self.assertEqual(ctx.exception.code, "confirm-required")
        with self.assertRaises(ml.MediaError):
            ml.delete_asset(self.base, asset["id"], confirm=False)
        self.assertTrue(self.source_file(asset).is_file())
        pub = ml.select_public(self.base, asset["id"])
        with self.assertRaises(ml.MediaError) as ctx:
            ml.delete_asset(self.base, asset["id"], confirm=True)
        self.assertEqual(ctx.exception.code, "in-use")
        self.assertTrue(self.source_file(asset).is_file())
        self.assertTrue((self.base / pub["public"]["path"]).is_file())
        ml.unselect_public(self.base, asset["id"])
        result = ml.delete_asset(self.base, asset["id"], confirm=True)
        self.assertTrue(result["deleted"])
        self.assertEqual(result["freed_bytes"], len(PNG_HEADER + b"delete-me"))
        self.assertTrue(any("sources" in item for item in result["removed"]))
        self.assertTrue(any("assets" in item for item in result["removed"]))
        self.assertFalse(self.source_file(asset).exists())
        self.assertFalse((_state(self.base) / "media" / "assets" / f"{asset['id']}.json").exists())
        with self.assertRaises(ml.MediaError) as ctx:
            ml.delete_asset(self.base, asset["id"], confirm=True)
        self.assertEqual(ctx.exception.code, "not-found")

    def test_reselect_with_new_filename_protects_referenced_old_copy(self):
        asset = self.add(filename="photo.png")
        first = ml.select_public(self.base, asset["id"])
        old_rel = first["public"]["path"]
        old_file = self.base / old_rel
        post = self.write_post("2027-01-02-use.md", f"![p]({old_rel})\n")
        with self.assertRaises(ml.MediaError) as ctx:
            ml.select_public(self.base, asset["id"], filename="new-name.png")
        self.assertEqual(ctx.exception.code, "in-use")
        self.assertTrue(old_file.is_file())
        self.assertEqual(ml.get_asset(self.base, asset["id"])["public"]["path"], old_rel)
        post.unlink()
        changed = ml.select_public(self.base, asset["id"], filename="new-name.png")
        new_rel = changed["public"]["path"]
        self.assertNotEqual(new_rel, old_rel)
        self.assertTrue(new_rel.endswith("-new-name.png"))
        self.assertTrue((self.base / new_rel).is_file())
        self.assertFalse(old_file.exists(), "未被引用的旧公开副本应被清理")
        self.assertEqual(len(list((self.base / "static" / "portfolio").iterdir())), 1)

    # -- preview path safety --------------------------------------------

    def test_preview_path_variants_and_traversal_safety(self):
        asset = self.add(filename="photo.png")
        original = ml.preview_path(self.base, asset["id"])
        self.assertTrue(original.is_file())
        self.assertEqual(original.resolve(), self.source_file(asset).resolve())
        # 没有派生文件时 derivative 回退到原件
        self.assertEqual(ml.preview_path(self.base, asset["id"], "derivative").resolve(), original.resolve())
        with self.assertRaises(ml.MediaError) as ctx:
            ml.preview_path(self.base, asset["id"], "secret")
        self.assertEqual(ctx.exception.code, "bad-variant")
        for bad_id in ("../../etc/passwd", "..\\..\\windows\\win.ini", "med-000000000000", ""):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(ml.MediaError):
                    ml.preview_path(self.base, bad_id)
        meta_path = _state(self.base) / "media" / "assets" / f"{asset['id']}.json"
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        # 1) 篡改 original_name 为越界路径：只会被清洗成 sources 内的文件名，找不到则报错
        raw["original_name"] = "../../../outside.png"
        meta_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(ml.MediaError) as ctx:
            ml.preview_path(self.base, asset["id"])
        self.assertEqual(ctx.exception.code, "missing-source")
        # 2) 篡改 derivative.path 为越界路径：必须直接拒绝，而不是返回外部文件
        raw["original_name"] = "photo.png"
        raw["derivative"] = {"path": "../../outside.txt", "size": 1, "sha256": "x", "kind": "image", "mime": "image/png"}
        meta_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        outside = _state(self.base) / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        with self.assertRaises(ml.MediaError) as ctx:
            ml.preview_path(self.base, asset["id"], "derivative")
        self.assertEqual(ctx.exception.code, "bad-path")
        self.assertNotEqual(outside.read_text(encoding="utf-8"), "")

    def test_corrupt_metadata_is_skipped_by_list_but_get_reports_missing(self):
        good = self.add(filename="good.png")
        assets_dir = _state(self.base) / "media" / "assets"
        (assets_dir / "med-000000000000.json").write_text("{not json", encoding="utf-8")
        (assets_dir / "not-an-asset.json").write_text("{}", encoding="utf-8")
        (assets_dir / "med-ffffffffffff.json").write_text(json.dumps({"id": "someone-else"}), encoding="utf-8")
        listed = ml.list_assets(self.base)
        self.assertEqual([item["id"] for item in listed], [good["id"]])
        with self.assertRaises(ml.MediaError) as ctx:
            ml.get_asset(self.base, "med-000000000000")
        self.assertEqual(ctx.exception.code, "not-found")

    # -- size report -----------------------------------------------------

    def test_size_report_counts_private_public_largest_and_orphans(self):
        small = self.add(filename="small.png", data=PNG_HEADER + b"small")
        big = self.add(filename="big.png", data=PNG_HEADER + b"\x00" * (LIMIT + 32), title="大文件")
        orphan = self.add(filename="orphan.png", data=PNG_HEADER + b"orphan")
        pub = ml.select_public(self.base, small["id"])
        report = ml.size_report(self.base)
        self.assertEqual(report["count"], 3)
        self.assertEqual(report["public_count"], 1)
        self.assertEqual(report["total_bytes"], small["size"] + big["size"] + orphan["size"])
        self.assertEqual(report["public_bytes"], small["size"])
        self.assertEqual(report["disk_bytes"], report["total_bytes"] + report["public_bytes"])
        self.assertEqual(report["largest"][0]["asset_id"], big["id"])
        self.assertEqual(report["limit"], LIMIT)
        self.assertEqual([item["asset_id"] for item in report["over_limit"]], [big["id"]])
        # 孤儿 = 未被任何文章/作品引用的素材；已公开但尚未被引用的 small 也算孤儿，
        # 同时列入 public_unreferenced 提醒。
        self.assertEqual(set(report["orphans"]), {small["id"], big["id"], orphan["id"]})
        self.assertEqual(ml.references(self.base)["public_unreferenced"], [small["id"]])
        self.assertTrue(any("25 MiB" in message for message in report["warnings"]))
        self.assertEqual(report["by_kind"]["image"]["count"], 3)
        self.assertEqual(report["by_kind"]["image"]["bytes"], report["total_bytes"])
        self.assertTrue((self.base / pub["public"]["path"]).is_file())

    # -- compression degradation (mocked) -------------------------------

    def test_compress_skipped_when_pillow_missing(self):
        asset = self.add(filename="photo.png")
        source = self.source_file(asset)
        before = source.read_bytes()
        with patch.dict(sys.modules, {"PIL": None, "PIL.Image": None, "PIL.ImageOps": None}):
            result = ml.compress_asset(self.base, asset["id"])
        self.assertEqual(result["compression"]["status"], "skipped")
        self.assertIn("Pillow", result["compression"]["reason"])
        marker = result["derivative"]
        self.assertTrue(marker["skipped"])
        self.assertEqual(marker["status"], "skipped")
        self.assertFalse(marker.get("path"), "skipped 标记不得指向任何派生文件")
        self.assertIn("Pillow", marker["reason"])
        self.assertEqual(marker["note"], marker["reason"])
        self.assertEqual(source.read_bytes(), before, "缺少 Pillow 时原件必须原样保留")
        self.assertTrue(result["compression"]["at"])
        # 仍可回退到原件公开
        pub = ml.select_public(self.base, asset["id"])
        self.assertEqual(pub["public"]["variant"], "original")

    def test_compress_skipped_when_ffmpeg_missing(self):
        data = b"ID3" + b"\x00" * 4096
        asset = self.add(filename="voice.mp3", data=data, title="声音")
        source = self.source_file(asset)
        with patch.object(ml, "_ffmpeg_path", return_value=""):
            result = ml.compress_asset(self.base, asset["id"])
        self.assertEqual(result["compression"]["status"], "skipped")
        self.assertIn("ffmpeg", result["compression"]["reason"])
        self.assertTrue(result["derivative"]["skipped"])
        self.assertIn("ffmpeg", result["derivative"]["reason"])
        self.assertFalse(result["derivative"].get("path"))
        self.assertEqual(source.read_bytes(), data)
        self.assertEqual(ml.preview_path(self.base, asset["id"], "derivative").resolve(), source.resolve())
        pub = ml.select_public(self.base, asset["id"])
        self.assertEqual(pub["public"]["variant"], "original")

    def test_compress_ffmpeg_success_is_mocked_and_preserves_original(self):
        data = b"RIFF" + b"\x00" * 4096
        asset = self.add(filename="voice.wav", data=data, title="录音")
        aid = asset["id"]
        source = self.source_file(asset)
        calls = []

        def fake_transcode(ffmpeg, src, kind, opts):
            calls.append((ffmpeg, Path(src), kind, dict(opts)))
            self.assertTrue(Path(src).is_file())
            self.assertEqual(Path(src).read_bytes(), data)
            return b"ID3tiny"

        with patch.object(ml, "_ffmpeg_path", return_value="ffmpeg"), patch.object(
            ml, "_transcode_with_ffmpeg", side_effect=fake_transcode
        ):
            result = ml.compress_asset(self.base, aid)
        self.assertEqual(result["compression"]["status"], "ok")
        derivative = result["derivative"]
        self.assertEqual(derivative["name"], "voice.mp3")
        self.assertEqual(derivative["path"], f"derivatives/{aid}/voice.mp3")
        self.assertEqual(derivative["kind"], "audio")
        self.assertEqual(derivative["mime"], "audio/mpeg")
        self.assertEqual(derivative["size"], len(b"ID3tiny"))
        self.assertEqual(derivative["sha256"], hashlib.sha256(b"ID3tiny").hexdigest())
        self.assertEqual(derivative["compression"]["encoder"], "ffmpeg")
        self.assertEqual(derivative["compression"]["format"], "mp3")
        self.assertEqual(derivative["compression"]["original_size"], len(data))
        self.assertIn("ffmpeg", derivative["note"])
        self.assertEqual(calls[0][2], "audio")
        self.assertEqual(calls[0][3], {"format": "mp3", "bitrate": "128k"})
        self.assertEqual(source.read_bytes(), data, "原件必须保留")
        derivative_file = _state(self.base) / "media" / derivative["path"]
        self.assertEqual(derivative_file.read_bytes(), b"ID3tiny")
        self.assertEqual(ml.preview_path(self.base, aid, "derivative").resolve(), derivative_file.resolve())
        # 默认公开优先使用 derivative
        pub = ml.select_public(self.base, aid)
        self.assertEqual(pub["public"]["variant"], "derivative")
        self.assertEqual(pub["public"]["sha256"], derivative["sha256"])
        self.assertTrue(pub["public"]["path"].endswith("-voice.mp3"))
        self.assertEqual((self.base / pub["public"]["path"]).read_bytes(), b"ID3tiny")
        # 重新压缩为 m4a：旧派生文件被替换，原件仍不变
        with patch.object(ml, "_ffmpeg_path", return_value="ffmpeg"), patch.object(
            ml, "_transcode_with_ffmpeg", return_value=b"m4a-tiny"
        ):
            again = ml.compress_asset(self.base, aid, {"format": "m4a", "bitrate": "96k"})
        self.assertEqual(again["derivative"]["name"], "voice.m4a")
        self.assertEqual(again["derivative"]["mime"], "audio/mp4")
        self.assertFalse((_state(self.base) / "media" / derivative["path"]).exists(), "旧的派生文件应被清理")
        self.assertEqual(source.read_bytes(), data)
        self.assertEqual(len(ml.list_assets(self.base)), 1)
        # 公开副本尚未被引用 → 可切换到新的派生版本
        switched = ml.select_public(self.base, aid)
        self.assertEqual(switched["public"]["variant"], "derivative")
        self.assertTrue(switched["public"]["path"].endswith("-voice.m4a"))
        self.assertEqual(len(list((self.base / "static" / "portfolio").iterdir())), 1)

    def test_compress_ffmpeg_failure_degrades_and_keeps_previous_derivative(self):
        data = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4096
        asset = self.add(filename="clip.mp4", data=data, title="片段")
        aid = asset["id"]
        source = self.source_file(asset)
        with patch.object(ml, "_ffmpeg_path", return_value="ffmpeg"), patch.object(
            ml, "_transcode_with_ffmpeg", return_value=b"tiny-mp4"
        ):
            first = ml.compress_asset(self.base, aid)
        old_derivative = first["derivative"]["path"]
        self.assertEqual(first["compression"]["status"], "ok")
        with patch.object(ml, "_ffmpeg_path", return_value="ffmpeg"), patch.object(
            ml, "_transcode_with_ffmpeg", side_effect=RuntimeError("boom")
        ):
            second = ml.compress_asset(self.base, aid)
        self.assertEqual(second["compression"]["status"], "skipped")
        self.assertIn("ffmpeg", second["compression"]["reason"])
        self.assertIn("boom", second["compression"]["reason"])
        self.assertEqual(second["derivative"]["path"], old_derivative, "失败时保留上一次成功的派生文件")
        self.assertEqual(source.read_bytes(), data)

    def test_pdf_epub_score_compress_skipped_with_reasons(self):
        cases = [
            ("book.pdf", b"%PDF-1.7 body", "PDF"),
            ("book.epub", b"PK\x03\x04 epub", "EPUB"),
            ("score.musicxml", b"<score-partwise/>", "乐谱"),
            ("score.mid", b"MThd\x00\x00\x00\x06", "乐谱"),
            ("score.mscz", b"PK\x03\x04 mscz", "乐谱"),
            ("mystery.bin", b"\x00\x01\x02", "不支持"),
        ]
        for name, data, keyword in cases:
            with self.subTest(name=name):
                asset = self.add(filename=name, data=data)
                source = self.source_file(asset)
                result = ml.compress_asset(self.base, asset["id"])
                self.assertEqual(result["compression"]["status"], "skipped")
                self.assertIn(keyword, result["compression"]["reason"])
                marker = result["derivative"]
                self.assertTrue(marker["skipped"])
                self.assertEqual(marker["status"], "skipped")
                self.assertIn(keyword, marker["reason"])
                self.assertIn(keyword, marker["note"])
                self.assertFalse(marker.get("path"))
                self.assertEqual(source.read_bytes(), data)
                self.assertEqual(ml.preview_path(self.base, asset["id"]).resolve(), source.resolve())
                pub = ml.select_public(self.base, asset["id"])
                self.assertEqual(pub["public"]["variant"], "original")

    def test_invalid_compress_options_are_rejected(self):
        asset = self.add(filename="photo.png")
        bad_options = [
            {"format": "bmp"},
            {"quality": 0},
            {"quality": "high"},
            {"max_edge": -1},
            {"strip_exif": False},
        ]
        for options in bad_options:
            with self.subTest(options=options):
                with self.assertRaises(ml.MediaError) as ctx:
                    ml.compress_asset(self.base, asset["id"], options)
                self.assertEqual(ctx.exception.code, "bad-options")
        with self.assertRaises(ml.MediaError):
            ml.compress_asset(self.base, asset["id"], "not-a-dict")  # type: ignore[arg-type]
        self.assertIsNone(ml.get_asset(self.base, asset["id"])["derivative"])

    def test_audio_video_invalid_options_are_rejected(self):
        audio = self.add(filename="voice.mp3", data=b"ID3" + b"a" * 64)
        video = self.add(filename="clip.mp4", data=b"ftyp" + b"b" * 64)
        with patch.object(ml, "_ffmpeg_path", return_value="ffmpeg"):
            with self.assertRaises(ml.MediaError):
                ml.compress_asset(self.base, audio["id"], {"format": "wav"})
            with self.assertRaises(ml.MediaError):
                ml.compress_asset(self.base, audio["id"], {"bitrate": "999k"})
            with self.assertRaises(ml.MediaError):
                ml.compress_asset(self.base, video["id"], {"format": "avi"})
            with self.assertRaises(ml.MediaError):
                ml.compress_asset(self.base, video["id"], {"crf": 99})
        self.assertIsNone(ml.get_asset(self.base, audio["id"])["derivative"])
        self.assertIsNone(ml.get_asset(self.base, video["id"])["derivative"])

    # -- Pillow-backed tests (skipped when Pillow is unavailable) -------

    @unittest.skipUnless(Image is not None, "需要 Pillow 才能生成/校验压缩后的图片")
    def test_image_compress_strips_exif_resizes_and_keeps_original(self):
        data = _jpeg_bytes(2600, 1800, "TestPhone")
        self.assertIn(b"TestPhone", data, "测试素材本身应带 EXIF 厂商信息")
        asset = self.add(filename="photo.jpg", data=data, title="照片")
        aid = asset["id"]
        source = self.source_file(asset)
        before = source.read_bytes()
        result = ml.compress_asset(self.base, aid)
        self.assertEqual(result["compression"]["status"], "ok")
        derivative = result["derivative"]
        self.assertEqual(derivative["name"], "photo.jpg")
        self.assertEqual(derivative["kind"], "image")
        self.assertEqual(derivative["mime"], "image/jpeg")
        self.assertEqual(derivative["width"], 2000)
        self.assertEqual(derivative["height"], round(1800 * 2000 / 2600))
        self.assertLess(derivative["size"], len(data), "压缩副本应明显小于原件")
        self.assertEqual(derivative["size"], len(data) - derivative["compression"]["saved_bytes"])
        self.assertEqual(derivative["compression"]["encoder"], "Pillow")
        self.assertEqual(derivative["compression"]["format"], "jpeg")
        self.assertEqual(derivative["compression"]["quality"], 82)
        self.assertEqual(derivative["compression"]["max_edge"], 2000)
        self.assertTrue(derivative["compression"]["exif_removed"])
        self.assertIn("EXIF", derivative["note"])
        # 原件字节与 EXIF 原样保留
        self.assertEqual(source.read_bytes(), before, "压缩绝不能修改源件")
        with Image.open(source) as original:
            self.assertEqual(original.getexif().get(0x010F), "TestPhone")
            self.assertEqual(original.size, (2600, 1800))
        # 派生文件：限边、去 EXIF
        deriv_path = _state(self.base) / "media" / derivative["path"]
        self.assertTrue(deriv_path.is_file())
        self.assertEqual(hashlib.sha256(deriv_path.read_bytes()).hexdigest(), derivative["sha256"])
        self.assertNotIn(b"TestPhone", deriv_path.read_bytes(), "派生文件不应包含 EXIF 厂商信息")
        with Image.open(deriv_path) as compressed:
            self.assertEqual(max(compressed.size), 2000)
            self.assertEqual(compressed.size, (derivative["width"], derivative["height"]))
            self.assertFalse(bool(compressed.getexif()), "重新编码后不应保留 EXIF")
        self.assertEqual(ml.preview_path(self.base, aid, "derivative").resolve(), deriv_path.resolve())
        self.assertEqual(ml.preview_path(self.base, aid, "original").resolve(), source.resolve())
        # 默认公开使用 derivative
        pub = ml.select_public(self.base, aid)
        self.assertEqual(pub["public"]["variant"], "derivative")
        self.assertEqual(pub["public"]["sha256"], derivative["sha256"])
        self.assertEqual(pub["public"]["size"], derivative["size"])
        self.assertEqual(pub["public"]["path"], f"static/portfolio/{derivative['sha256'][:16]}-photo.jpg")
        self.assertEqual((self.base / pub["public"]["path"]).read_bytes(), deriv_path.read_bytes())
        # 体积报告计入派生副本
        report = ml.size_report(self.base)
        self.assertEqual(report["total_bytes"], len(data) + derivative["size"])
        self.assertEqual(report["public_bytes"], derivative["size"])
        self.assertEqual(report["public_count"], 1)
        # 显式选择原件仍然可行
        original_pub = ml.select_public(self.base, aid, variant="original")
        self.assertEqual(original_pub["public"]["variant"], "original")
        self.assertEqual(original_pub["public"]["sha256"], asset["sha256"])
        self.assertTrue((self.base / original_pub["public"]["path"]).is_file())
        self.assertEqual(source.read_bytes(), before)

    @unittest.skipUnless(Image is not None, "需要 Pillow")
    def test_image_compress_webp_option_and_retry_replaces_derivative(self):
        data = _jpeg_bytes(1600, 1200, "RetryPhone")
        asset = self.add(filename="pic.jpg", data=data)
        aid = asset["id"]
        source = self.source_file(asset)
        before = source.read_bytes()
        first = ml.compress_asset(self.base, aid)
        self.assertEqual(first["compression"]["status"], "ok")
        old_deriv_path = _state(self.base) / "media" / first["derivative"]["path"]
        self.assertTrue(old_deriv_path.is_file())
        second = ml.compress_asset(self.base, aid, {"format": "webp", "max_edge": 800, "quality": 70})
        self.assertEqual(second["compression"]["status"], "ok")
        derivative = second["derivative"]
        self.assertEqual(derivative["name"], "pic.webp")
        self.assertEqual(derivative["mime"], "image/webp")
        self.assertEqual((derivative["width"], derivative["height"]), (800, 600))
        self.assertEqual(derivative["compression"]["format"], "webp")
        self.assertFalse(old_deriv_path.exists(), "重新压缩后旧的派生文件应被清理")
        new_deriv_path = _state(self.base) / "media" / derivative["path"]
        self.assertTrue(new_deriv_path.is_file())
        self.assertEqual(new_deriv_path.read_bytes()[:4], b"RIFF")
        self.assertEqual(source.read_bytes(), before, "重新压缩不得修改原件")
        with Image.open(source) as original:
            self.assertEqual(original.getexif().get(0x010F), "RetryPhone")
        with Image.open(new_deriv_path) as compressed:
            self.assertEqual(compressed.size, (800, 600))
            self.assertFalse(bool(compressed.getexif()))
        pub = ml.select_public(self.base, aid)
        self.assertEqual(pub["public"]["variant"], "derivative")
        self.assertTrue(pub["public"]["path"].endswith("-pic.webp"))
        self.assertEqual((self.base / pub["public"]["path"]).read_bytes(), new_deriv_path.read_bytes())

    @unittest.skipUnless(Image is not None, "需要 Pillow")
    def test_animated_gif_compress_is_skipped(self):
        frames = [Image.new("RGB", (40, 30), (i * 60, 60, 90)) for i in range(3)]
        buf = io.BytesIO()
        frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=100, loop=0)
        data = buf.getvalue()
        asset = self.add(filename="anim.gif", data=data)
        source = self.source_file(asset)
        result = ml.compress_asset(self.base, asset["id"])
        self.assertEqual(result["compression"]["status"], "skipped")
        self.assertIn("GIF", result["compression"]["reason"])
        self.assertTrue(result["derivative"]["skipped"])
        self.assertIn("GIF", result["derivative"]["reason"])
        self.assertEqual(source.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
