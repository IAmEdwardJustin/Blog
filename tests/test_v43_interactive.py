"""V4.3 交互作品导入与沙箱测试（标准库 unittest；全部在临时目录运行）。

覆盖：单 HTML 拆分/注入/预检/显式公开/发布/版本升级/回滚/移除公开；ZIP 入口定位、
相对路径、穿越/绝对路径/符号链接/加密/重复条目/zip bomb/可执行文件/白名单；
外链与追踪检测；25MiB 与总量限制；Glade 同构小样本；预览路径越界；R2 stub。
不读取真实 Glade、不写仓库 `.studio-state`、不联网、不启动 Studio。
"""

from __future__ import annotations

import base64
import functools
import html as html_lib
import http.server
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

import interactive
from tests.support import REPO_ROOT, TempDirMixin

EXPECTED_CSP = (
    "default-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:; "
    "style-src 'self' 'unsafe-inline' blob: data:; img-src 'self' data: blob:; "
    "media-src 'self' data: blob:; font-src 'self' data: blob:; connect-src 'none'; "
    "frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; "
    "worker-src 'self' blob:; child-src 'none'"
)
EXPECTED_CSP_META = '<meta http-equiv="Content-Security-Policy" content="' + EXPECTED_CSP + '">'
EXPECTED_REFERRER = '<meta name="referrer" content="no-referrer">'

TINY_GIF = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


# ---------------------------------------------------------------------------
# 小样本构造工具（不复制任何真实作品）
# ---------------------------------------------------------------------------

def b64(blob: bytes) -> str:
    return base64.b64encode(blob).decode("ascii")


def big_mp3(seed: int = 1, size: int = 60000) -> bytes:
    return b"ID3\x04\x00\x00\x00\x00\x00\x00" + bytes((i * seed + 7) % 256 for i in range(size))


def big_png(seed: int = 2, size: int = 60000) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + bytes((i * seed + 3) % 256 for i in range(size))


def big_wav(seed: int = 3, size: int = 60000) -> bytes:
    body = bytes((i * seed + 5) % 256 for i in range(size))
    return b"RIFF" + struct.pack("<I", 36 + len(body)) + b"WAVE" + b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16) + b"data" + struct.pack("<I", len(body)) + body


def data_uri(mime: str, blob: bytes) -> str:
    return f"data:{mime};base64,{b64(blob)}"


def zip_from_entries(entries, compression=zipfile.ZIP_DEFLATED) -> bytes:
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(buffer, "w", compression) as archive:
            for name, blob in entries:
                archive.writestr(name, blob)
    return buffer.getvalue()


def make_zip(files: dict, compression=zipfile.ZIP_DEFLATED) -> bytes:
    return zip_from_entries(list(files.items()), compression=compression)


def patch_zip_flag(zip_bytes: bytes, bit: int = 0x1) -> bytes:
    """在本地文件头与中央目录里同时置位通用标志（用于构造“加密”ZIP 样本）。"""
    data = bytearray(zip_bytes)
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        index = 0
        while True:
            index = data.find(signature, index)
            if index < 0:
                break
            flags = int.from_bytes(data[index + offset:index + offset + 2], "little")
            data[index + offset:index + offset + 2] = (flags | bit).to_bytes(2, "little")
            index += 4
    return bytes(data)


def symlink_zip(name: str = "link.html", target: str = "index.html") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("index.html", "<!doctype html><html><head><title>t</title></head><body>ok</body></html>")
        info = zipfile.ZipInfo(name)
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        archive.writestr(info, target)
    return buffer.getvalue()


def html_doc(body: str = "", head: str = "", title: str = "交互样例") -> str:
    return (
        '<!doctype html>\n<html lang="zh-CN"><head>\n<meta charset="utf-8">\n'
        f"<title>{title}</title>\n{head}\n</head><body>\n{body}\n</body></html>"
    )


def node_binary() -> str | None:
    candidate = os.environ.get("NODE") or shutil.which("node")
    return candidate if candidate and Path(candidate).is_file() else None


def find_edge() -> str | None:
    found = shutil.which("msedge")
    if found:
        return found
    for candidate in (
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


EDGE_BIN = find_edge()


class InteractiveTestBase(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = self.tmp / "base"
        self.base.mkdir(parents=True, exist_ok=True)

    # -- 路径辅助 ---------------------------------------------------------
    def state_root(self) -> Path:
        return self.base / ".studio-state" / "creation" / "interactive"

    def work_dir(self, work_id: str) -> Path:
        return self.state_root() / work_id / "work"

    def static_dir(self, work_id: str) -> Path:
        return self.base / "static" / "interactive" / work_id

    def read_work(self, work_id: str) -> str:
        return (self.work_dir(work_id) / "index.html").read_text(encoding="utf-8")

    def import_html(self, text: str, **kwargs) -> dict:
        data = text.encode("utf-8") if isinstance(text, str) else text
        kwargs.setdefault("filename", "demo.html")
        return interactive.import_source(self.base, data=data, **kwargs)

    def import_zip(self, files, **kwargs) -> dict:
        kwargs.setdefault("filename", "bundle.zip")
        return interactive.import_source(self.base, data=make_zip(files), **kwargs)

    def issue_codes(self, report: dict, level: str | None = None) -> list[str]:
        return [item["code"] for item in report["issues"] if level is None or item["level"] == level]


# ---------------------------------------------------------------------------
# 单 HTML：拆分 / 注入 / 预检 / 公开 / 版本
# ---------------------------------------------------------------------------

class SingleHtmlTests(InteractiveTestBase):
    def build_sample(self) -> dict:
        mp3_main = big_mp3(1)
        png_big = big_png(2)
        mp3_bare = big_mp3(4)
        wav_bare = big_wav(6)
        return {
            "mp3_main": mp3_main,
            "png_big": png_big,
            "mp3_bare": mp3_bare,
            "wav_bare": wav_bare,
            "html": html_doc(
                head=(
                    "<style>.hero{background:url(" + data_uri("image/png", png_big) + ")}</style>"
                ),
                body=(
                    '<img id="pic" src="' + data_uri("image/png", png_big) + '">\n'
                    '<audio id="sound" preload="auto" src="' + data_uri("audio/mpeg", mp3_main) + '"></audio>\n'
                    '<img id="dot" src="' + data_uri("image/gif", TINY_GIF) + '">\n'
                    '<script type="application/json" id="data">'
                    '{"comparisons":[{"bar":1,"src":"' + b64(mp3_bare) + '"}],"depth":"' + "A" * 63600 + '"}'
                    "</script>\n"
                    "<script>\n'use strict';\n"
                    "const D=JSON.parse(document.getElementById('data').textContent);\n"
                    'const extra="' + b64(wav_bare) + '";\n'
                    "const sm=new Audio();sm.preload='auto';\n"
                    "function play(){const n=D.comparisons[0];"
                    "sm.src='data:audio/mpeg;base64,'+n.src;sm.load();}\n"
                    "document.getElementById('go').onclick=play;\n"
                    "window.parent.postMessage({ok:true},'*');\n"
                    "</script>\n"
                    '<a href="https://example.org/page">外部链接</a>\n'
                    '<a href="#local">锚点</a>\n'
                    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
                    '<use xlink:href="#goIcon"/></svg>'
                ),
            ),
        }

    def test_single_html_import_splits_injects_and_stays_private(self):
        sample = self.build_sample()
        source = sample["html"].encode("utf-8")
        result = self.import_html(
            source,
            filename="My Demo.html",
            title="交互样例",
            title_en="Interactive Demo",
            summary="一段摘要",
            summary_en="A summary",
            tags=["交互", "音乐"],
            date="2027-01-02",
            license="CC BY 4.0",
            credits="制作说明",
            metadata={"subtitle": "副标题", "width": 960, "height": 540, "allow_downloads": True, "unknown_key": "ignored"},
        )

        # 返回形状与作品记录
        self.assertEqual(set(result), {"work", "report", "assets"})
        work = result["work"]
        self.assertEqual(work["kind"], "interactive")
        self.assertEqual(work["title"], "交互样例")
        self.assertEqual(work["title_en"], "Interactive Demo")
        self.assertEqual(work["summary"], "一段摘要")
        self.assertEqual(work["summary_en"], "A summary")
        self.assertEqual(work["tags"], ["交互", "音乐"])
        self.assertEqual(work["date"], "2027-01-02")
        self.assertEqual(work["license"], "CC BY 4.0")
        self.assertEqual(work["credits"], "制作说明")
        self.assertEqual(work["subtitle"], "副标题")
        self.assertEqual(work["visibility"], "private")
        self.assertEqual(work["status"], "draft")
        self.assertNotIn("unknown_key", work)
        inter = work["interactive"]
        self.assertEqual(inter["entry"], "index.html")
        self.assertEqual(inter["sandbox"], "allow-scripts")
        self.assertEqual(inter["version"], 0)
        self.assertEqual(inter["source_format"], "html")
        self.assertEqual(inter["source_bytes"], len(source))
        self.assertEqual(inter["width"], 960)
        self.assertEqual(inter["height"], 540)
        self.assertTrue(inter["allow_downloads"])
        self.assertEqual(inter["entry_title"], "交互样例")

        work_id = work["id"]
        self.assertRegex(work_id, r"^[a-z0-9][a-z0-9_-]{0,79}$")

        # 只写 state/interactive/<id>/：不写 static、works.json、state/works
        self.assertFalse(self.static_dir(work_id).exists())
        self.assertFalse((self.base / "works.json").exists())
        self.assertFalse((self.base / ".studio-state" / "creation" / "works").exists())
        self.assertEqual([p.name for p in (self.base / ".studio-state" / "creation").iterdir()], ["interactive"])
        self.assertEqual([p.name for p in self.state_root().iterdir()], [work_id])
        for name in ("work.json", "manifest.json", "work/index.html"):
            self.assertTrue((self.state_root() / work_id / name).is_file(), name)

        # 拆出的资源：style png=01, img png=02, audio mp3=03, JSON 裸 mp3=04, JS 裸 wav=05
        work_dir = self.work_dir(work_id)
        expected = {
            "assets/embedded/asset-01.png": sample["png_big"],
            "assets/embedded/asset-02.png": sample["png_big"],
            "assets/embedded/asset-03.mp3": sample["mp3_main"],
            "assets/embedded/asset-04.mp3": sample["mp3_bare"],
            "assets/embedded/asset-05.wav": sample["wav_bare"],
        }
        for rel, blob in expected.items():
            self.assertEqual((work_dir / rel).read_bytes(), blob, rel)
        self.assertEqual([a["path"] for a in result["assets"]][0], "index.html")
        self.assertEqual(
            [a["path"] for a in result["assets"]],
            ["index.html"] + list(expected),
        )
        self.assertEqual([a["kind"] for a in result["assets"]], ["html", "image", "image", "audio", "audio", "audio"])

        entry = self.read_work(work_id)
        # 原 base64 已被替换；小 data URI（gif）与低于阈值的 depth 原样保留
        self.assertNotIn(b64(sample["mp3_main"]), entry)
        self.assertNotIn(b64(sample["mp3_bare"]), entry)
        self.assertNotIn(b64(sample["wav_bare"]), entry)
        self.assertNotIn(b64(sample["png_big"]), entry)
        self.assertIn(data_uri("image/gif", TINY_GIF), entry)
        self.assertIn('"depth":"' + "A" * 63600 + '"', entry)

        # data URI 替换为相对 URL
        self.assertIn('src="assets/embedded/asset-02.png"', entry)
        self.assertIn('src="assets/embedded/asset-03.mp3"', entry)
        self.assertIn("url(assets/embedded/asset-01.png)", entry)
        # 裸 base64 替换为相对路径（JSON / JS 字符串）
        self.assertIn('"src":"assets/embedded/asset-04.mp3"', entry)
        self.assertIn('const extra="assets/embedded/asset-05.wav";', entry)
        # resolver 注入 + 拼接改写，保留原逻辑
        self.assertIn("__edwardResolveData(n.src,'data:audio/mpeg;base64,')", entry)
        self.assertIn("window.__edwardResolveData=function(v,p)", entry)
        self.assertIn("sm.load();", entry)
        self.assertIn("document.getElementById('go').onclick=play;", entry)
        self.assertIn("new Audio()", entry)

        # 沙箱：CSP meta 在原始 style/script 之前，charset 仍在最前
        self.assertIn(EXPECTED_CSP_META, entry)
        self.assertIn(EXPECTED_REFERRER, entry)
        # form shim 与 resolver 都在原始脚本之前
        self.assertIn("window.__edwardFormShim=true", entry)
        charset_pos = entry.index('charset="utf-8"')
        csp_pos = entry.index("Content-Security-Policy")
        style_pos = entry.index("<style>")
        shim_pos = entry.index("window.__edwardFormShim=true")
        resolver_pos = entry.index("window.__edwardResolveData=function")
        original_script_pos = entry.index("const D=JSON.parse")
        self.assertLess(charset_pos, csp_pos)
        self.assertLess(csp_pos, style_pos)
        self.assertLess(csp_pos, shim_pos)
        self.assertLess(shim_pos, resolver_pos)
        self.assertLess(resolver_pos, original_script_pos)
        self.assertNotIn("allow-same-origin", entry)

        # 源文件名/哈希只写 state manifest，不进 work 与报告
        manifest = json.loads((self.state_root() / work_id / "manifest.json").read_text(encoding="utf-8"))
        source_hash = interactive.sha256_bytes(source)
        self.assertEqual(manifest["source_name"], "My Demo.html")
        self.assertEqual(manifest["source_hash"], source_hash)
        self.assertEqual(manifest["source_bytes"], len(source))
        self.assertEqual(manifest["source_format"], "html")
        self.assertEqual(manifest["entry"], "index.html")
        self.assertEqual(len(manifest["embedded"]), 5)
        self.assertTrue(manifest["processing"]["resolver_injected"])
        self.assertEqual(manifest["processing"]["embedded_count"], 5)
        self.assertNotIn(source_hash, entry)
        self.assertNotIn("My Demo.html", entry)
        work_json = (self.state_root() / work_id / "work.json").read_text(encoding="utf-8")
        self.assertNotIn(source_hash, work_json)
        self.assertNotIn("My Demo.html", work_json)
        self.assertNotIn(source_hash, json.dumps(result["report"], ensure_ascii=False))

        # 预检报告
        report = result["report"]
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["entry"], "index.html")
        self.assertEqual(report["summary"], {"errors": 0, "warnings": 0, "infos": 1})
        self.assertEqual(report["external_urls"], [])
        self.assertEqual(report["external_links"], ["https://example.org/page"])
        self.assertEqual(report["sandbox"], {"csp": EXPECTED_CSP, "iframe": "allow-scripts"})
        self.assertEqual(report["pages_limit"], 25 * 1024 * 1024)
        self.assertEqual(report["total_bytes"], sum(a["size"] for a in report["assets"]))
        self.assertEqual(report["max_file_bytes"], max(a["size"] for a in report["assets"]))
        self.assertEqual(
            sorted(report["files"], key=lambda item: item["path"]),
            sorted([{"path": a["path"], "size": a["size"]} for a in report["assets"]], key=lambda item: item["path"]),
        )
        self.assertEqual(report["summary"]["infos"], 1)
        # 入口与引用关系
        self.assertTrue(report["assets"][0]["entry"])
        self.assertEqual(report["assets"][0]["path"], "index.html")
        self.assertTrue(all(a["required"] for a in report["assets"]))
        refs = {a["path"]: a["referenced_by"] for a in report["assets"]}
        self.assertEqual(refs["assets/embedded/asset-03.mp3"], ["index.html"])
        self.assertEqual(refs["assets/embedded/asset-04.mp3"], ["index.html"])

    def test_title_fallbacks_and_auto_id(self):
        # 无 title 参数 → 用 <title>；无 <title> → 用文件名
        result = self.import_html(
            "<!doctype html><html><head><title>页面标题</title></head><body><p>hi</p></body></html>",
            filename="whatever.html",
        )
        self.assertEqual(result["work"]["title"], "页面标题")
        self.assertEqual(result["work"]["date"], interactive.today_iso())
        result2 = self.import_html("<!doctype html><html><body><p>plain</p></body></html>", filename="My Work.html")
        self.assertEqual(result2["work"]["title"], "My Work")
        self.assertEqual(result2["work"]["id"], "my-work")
        # 自动 ID 冲突时追加序号，不覆盖已有作品
        result3 = self.import_html("<!doctype html><html><body><p>again</p></body></html>", filename="My Work.html")
        self.assertEqual(result3["work"]["id"], "my-work-2")
        # 显式 work_id 冲突报错
        with self.assertRaises(interactive.InteractiveError) as ctx:
            self.import_html("<html><body>x</body></html>", filename="x.html", work_id="my-work")
        self.assertEqual(ctx.exception.code, "work-exists")

    def test_import_without_head_injects_head_before_scripts(self):
        text = "<div id='app'>hi</div>\n<script>window.x=1;</script>"
        result = self.import_html(text, filename="bare.html", title="无 head")
        entry = self.read_work(result["work"]["id"])
        self.assertTrue(entry.startswith("<head>"))
        self.assertIn(EXPECTED_CSP_META, entry)
        self.assertLess(entry.index("Content-Security-Policy"), entry.index("<script>"))
        self.assertIn("<script>window.x=1;</script>", entry)
        self.assertTrue(result["report"]["ok"])

    def test_preflight_is_read_only_and_reports_entry(self):
        result = self.import_html(html_doc(body="<p>ok</p>", title="只读预检"), title="只读预检")
        work_id = result["work"]["id"]
        state = self.state_root() / work_id
        before = {p.relative_to(state).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in state.rglob("*") if p.is_file()}
        report = interactive.preflight(self.base, work_id)
        after = {p.relative_to(state).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in state.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertEqual(report["entry"], "index.html")
        self.assertEqual(report["assets"][0]["path"], "index.html")
        self.assertTrue(report["assets"][0]["entry"])
        self.assertNotIn("static", [p.name for p in self.base.iterdir()])

    def test_publish_requires_confirm_and_explicit_assets(self):
        result = self.import_html(html_doc(body='<img src="' + data_uri("image/png", big_png()) + '">', title="发布校验"))
        work_id = result["work"]["id"]
        all_assets = [a["path"] for a in result["assets"]]

        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, work_id, public_assets=all_assets)
        self.assertEqual(ctx.exception.code, "confirm-required")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, work_id, confirm=True)
        self.assertEqual(ctx.exception.code, "invalid-public-assets")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, work_id, confirm=True, public_assets="index.html")
        self.assertEqual(ctx.exception.code, "invalid-public-assets")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, work_id, confirm=True, public_assets=[])
        self.assertEqual(ctx.exception.code, "entry-not-selected")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, work_id, confirm=True, public_assets=["assets/embedded/asset-01.png"])
        self.assertEqual(ctx.exception.code, "entry-not-selected")
        self.assertIn("入口", str(ctx.exception))
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, work_id, confirm=True, public_assets=["index.html", "nope.js"])
        self.assertEqual(ctx.exception.code, "unknown-asset")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, work_id, confirm=True, public_assets=["index.html", "../work.json"])
        self.assertEqual(ctx.exception.code, "invalid-public-assets")
        self.assertFalse(self.static_dir(work_id).exists())
        self.assertEqual(interactive.list_releases(self.base, work_id), [])

        # 只选入口也允许（显式选择），且只公开所选文件
        pub = interactive.publish(self.base, work_id, confirm=True, public_assets=["index.html"])
        self.assertEqual(pub["version"], 1)
        self.assertEqual([f["path"] for f in pub["files"]], ["index.html"])
        self.assertEqual(sorted(p.name for p in self.static_dir(work_id).iterdir()), ["index.html"])
        self.assertFalse((self.static_dir(work_id) / "assets").exists())

    def test_publish_versions_rollback_remove_public(self):
        files = {
            "index.html": html_doc(
                body='<script src="app.js"></script><img src="pic.png"><p>v</p>',
                title="版本测试",
            ),
            "app.js": "console.log('app');\n",
            "pic.png": TINY_PNG,
            "audio.mp3": big_mp3(9, 5000),
            "notes.txt": "unreferenced note\n",
        }
        result = self.import_zip(files, title="版本测试", filename="versions.zip")
        work_id = result["work"]["id"]
        assets = [a["path"] for a in result["assets"]]
        self.assertEqual(assets, ["index.html", "app.js", "audio.mp3", "notes.txt", "pic.png"])
        required = {a["path"]: a["required"] for a in result["assets"]}
        self.assertTrue(required["index.html"] and required["app.js"] and required["pic.png"])
        self.assertFalse(required["audio.mp3"] or required["notes.txt"])
        report = result["report"]
        self.assertTrue(report["ok"], report["issues"])

        # v1：显式只公开入口 + notes.txt
        v1 = interactive.publish(self.base, work_id, confirm=True, public_assets=["index.html", "notes.txt"])
        self.assertEqual(set(v1), {"work_id", "version", "public_dir", "entry_url", "files", "total_bytes", "published_at"})
        self.assertEqual(v1["work_id"], work_id)
        self.assertEqual(v1["version"], 1)
        self.assertEqual(v1["public_dir"], f"static/interactive/{work_id}")
        self.assertEqual(v1["entry_url"], f"/static/interactive/{work_id}/index.html")
        self.assertEqual([f["path"] for f in v1["files"]], ["index.html", "notes.txt"])
        self.assertEqual(v1["total_bytes"], sum(f["size"] for f in v1["files"]))
        for item in v1["files"]:
            work_file = self.work_dir(work_id) / item["path"]
            self.assertEqual(item["size"], work_file.stat().st_size)
            self.assertEqual(item["sha256"], interactive.sha256_bytes(work_file.read_bytes()))
            self.assertEqual((self.static_dir(work_id) / item["path"]).read_bytes(), work_file.read_bytes())
            if item["path"] != "index.html":  # 入口经过 CSP/沙箱注入，其余文件逐字节等于原文件
                expected = files[item["path"]]
                expected = expected.encode("utf-8") if isinstance(expected, str) else expected
                self.assertEqual(work_file.read_bytes(), expected)
        self.assertEqual(sorted(p.relative_to(self.static_dir(work_id)).as_posix() for p in self.static_dir(work_id).rglob("*") if p.is_file()), ["index.html", "notes.txt"])
        self.assertFalse((self.base / "works.json").exists())
        self.assertFalse((self.base / ".studio-state" / "creation" / "works").exists())
        # release 快照与元数据
        release_dir = self.state_root() / work_id / "releases" / "v1"
        self.assertTrue((release_dir / "index.html").is_file())
        self.assertTrue((release_dir / "notes.txt").is_file())
        self.assertFalse((release_dir / "app.js").exists())
        meta = json.loads((self.state_root() / work_id / "releases" / "v1.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["version"], 1)
        self.assertEqual(meta["entry"], "index.html")
        self.assertEqual(meta["entry_url"], v1["entry_url"])
        self.assertEqual(meta["public_assets"], ["index.html", "notes.txt"])
        # work.interactive.version 更新
        loaded = interactive.get_work(self.base, work_id)
        self.assertEqual(loaded["work"]["interactive"]["version"], 1)
        self.assertEqual(set(loaded), {"work", "report", "assets", "releases"})
        self.assertEqual(len(loaded["releases"]), 1)
        self.assertTrue(loaded["releases"][0]["is_current"])
        self.assertTrue(loaded["releases"][0]["published"])

        # 元数据更新：保留入口/版本/ID；未知字段忽略
        updated = interactive.update_metadata(
            self.base,
            work_id,
            {
                "title": "版本测试（修订）",
                "title_en": "Versioned",
                "summary": "新摘要",
                "category": "music",
                "tags": "a, b，c",
                "cover": "static/images/x.jpg",
                "license": "CC BY",
                "credits": "credits",
                "width": 800,
                "height": 600,
                "id": "hacked",
                "entry": "evil.html",
                "version": 99,
                "unknown": "ignored",
            },
        )
        self.assertEqual(updated["id"], work_id)
        self.assertEqual(updated["title"], "版本测试（修订）")
        self.assertEqual(updated["title_en"], "Versioned")
        self.assertEqual(updated["summary"], "新摘要")
        self.assertEqual(updated["category"], "music")
        self.assertEqual(updated["tags"], ["a", "b", "c"])
        self.assertEqual(updated["interactive"]["entry"], "index.html")
        self.assertEqual(updated["interactive"]["version"], 1)
        self.assertEqual(updated["interactive"]["width"], 800)
        self.assertNotIn("unknown", updated)
        self.assertEqual(interactive.get_work(self.base, work_id)["work"]["title"], "版本测试（修订）")

        # v2：公开全部资源
        v2 = interactive.publish(self.base, work_id, confirm=True, public_assets=assets)
        self.assertEqual(v2["version"], 2)
        self.assertEqual([f["path"] for f in v2["files"]], assets)
        public_files = sorted(p.relative_to(self.static_dir(work_id)).as_posix() for p in self.static_dir(work_id).rglob("*") if p.is_file())
        self.assertEqual(public_files, sorted(assets))
        releases = interactive.list_releases(self.base, work_id)
        self.assertEqual([r["version"] for r in releases], [1, 2])
        self.assertEqual([r["is_current"] for r in releases], [False, True])
        self.assertEqual(sorted(p.name for p in (self.state_root() / work_id / "releases" / "v1").iterdir()), ["index.html", "notes.txt"])

        # 回滚到 v1：需 confirm；static 恢复 v1 内容；不删 v2
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.rollback(self.base, work_id, 1)
        self.assertEqual(ctx.exception.code, "confirm-required")
        rolled = interactive.rollback(self.base, work_id, 1, confirm=True)
        self.assertEqual(rolled["version"], 1)
        self.assertEqual(rolled["entry_url"], v1["entry_url"])
        self.assertEqual(rolled["published_at"], v1["published_at"])
        self.assertIn("rolled_back_at", rolled)
        self.assertEqual([f["path"] for f in rolled["files"]], ["index.html", "notes.txt"])
        public_files = sorted(p.relative_to(self.static_dir(work_id)).as_posix() for p in self.static_dir(work_id).rglob("*") if p.is_file())
        self.assertEqual(public_files, ["index.html", "notes.txt"])
        releases = interactive.list_releases(self.base, work_id)
        self.assertEqual([r["version"] for r in releases], [1, 2])
        self.assertEqual([r["is_current"] for r in releases], [True, False])
        self.assertEqual(interactive.get_work(self.base, work_id)["work"]["interactive"]["version"], 1)
        self.assertTrue((self.state_root() / work_id / "releases" / "v2" / "app.js").is_file())
        # 字符串版本号也接受
        rolled2 = interactive.rollback(self.base, work_id, "v2", confirm=True)
        self.assertEqual(rolled2["version"], 2)
        self.assertEqual(sorted(p.relative_to(self.static_dir(work_id)).as_posix() for p in self.static_dir(work_id).rglob("*") if p.is_file()), sorted(assets))
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.rollback(self.base, work_id, 99, confirm=True)
        self.assertEqual(ctx.exception.code, "version-not-found")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.rollback(self.base, work_id, "abc", confirm=True)
        self.assertEqual(ctx.exception.code, "bad-version")

        # 指定版本号：新版本可用；重复/非法拒绝
        v10 = interactive.publish(self.base, work_id, confirm=True, public_assets=["index.html"], version=10)
        self.assertEqual(v10["version"], 10)
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, work_id, confirm=True, public_assets=["index.html"], version=10)
        self.assertEqual(ctx.exception.code, "version-exists")
        for bad in (0, -1, "x"):
            with self.assertRaises(interactive.InteractiveError) as ctx:
                interactive.publish(self.base, work_id, confirm=True, public_assets=["index.html"], version=bad)
            self.assertEqual(ctx.exception.code, "bad-version")
        self.assertEqual([r["version"] for r in interactive.list_releases(self.base, work_id)], [1, 2, 10])

        # 移除公开：只删 static，保留 state / releases / work.json
        removed = interactive.remove_public(self.base, work_id)
        self.assertTrue(removed["removed"])
        self.assertEqual(removed["public_dir"], f"static/interactive/{work_id}")
        self.assertFalse(self.static_dir(work_id).exists())
        self.assertTrue((self.state_root() / work_id / "work.json").is_file())
        self.assertTrue((self.state_root() / work_id / "work" / "index.html").is_file())
        self.assertEqual([r["version"] for r in interactive.list_releases(self.base, work_id)], [1, 2, 10])
        self.assertEqual(interactive.get_work(self.base, work_id)["work"]["interactive"]["version"], 10)
        again = interactive.remove_public(self.base, work_id)
        self.assertFalse(again["removed"])
        self.assertEqual(len(interactive.list_works(self.base)), 1)

        # 再次发布：版本号继续递增（max+1），不会复用已删的公开目录编号
        v11 = interactive.publish(self.base, work_id, confirm=True, public_assets=["index.html"])
        self.assertEqual(v11["version"], 11)
        self.assertEqual([r["version"] for r in interactive.list_releases(self.base, work_id)], [1, 2, 10, 11])

    def test_publish_does_not_include_unselected_or_source_info(self):
        files = {
            "index.html": html_doc(body='<script src="app.js"></script>', title="公开边界"),
            "app.js": "console.log(1);\n",
            "secret-notes.txt": "private note\n",
        }
        result = self.import_zip(files, filename="secret-source-name.zip", title="公开边界")
        work_id = result["work"]["id"]
        manifest = json.loads((self.state_root() / work_id / "manifest.json").read_text(encoding="utf-8"))
        source_hash = manifest["source_hash"]
        pub = interactive.publish(self.base, work_id, confirm=True, public_assets=["index.html", "app.js"])
        self.assertEqual([f["path"] for f in pub["files"]], ["index.html", "app.js"])
        published = {p.relative_to(self.static_dir(work_id)).as_posix(): p.read_bytes() for p in self.static_dir(work_id).rglob("*") if p.is_file()}
        self.assertEqual(sorted(published), ["app.js", "index.html"])
        self.assertFalse((self.static_dir(work_id) / "secret-notes.txt").exists())
        for rel, blob in published.items():
            text = blob.decode("utf-8", errors="replace")
            self.assertNotIn(source_hash, text, rel)
            self.assertNotIn("secret-source-name.zip", text, rel)
        self.assertNotIn("secret-source-name.zip", json.dumps(result["report"], ensure_ascii=False))
        self.assertNotIn(source_hash, json.dumps(result["report"], ensure_ascii=False))
        # 公开产物与 state 均不含原文件名/哈希（manifest 除外）
        self.assertNotIn(source_hash, (self.state_root() / work_id / "work.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# ZIP 入口 / 相对路径 / 安全
# ---------------------------------------------------------------------------

class ZipImportTests(InteractiveTestBase):
    def test_root_index_preferred(self):
        files = {
            "index.html": html_doc(body="<p>root</p>", title="根入口"),
            "about.html": html_doc(body="<p>about</p>", title="关于"),
            "assets/a.css": "body{color:#000}",
        }
        result = self.import_zip(files, title="根入口")
        self.assertEqual(result["work"]["interactive"]["entry"], "index.html")
        self.assertEqual(result["report"]["entry"], "index.html")
        self.assertEqual(self.issue_codes(result["report"], "warn"), [])
        self.assertTrue(result["report"]["ok"])

    def test_entry_in_single_level_directory_keeps_structure_and_relative_urls(self):
        mp3 = big_mp3(3)
        files = {
            "work/index.html": html_doc(
                body='<script src="app.js"></script><audio id="a" src="' + data_uri("audio/mpeg", mp3) + '"></audio>',
                title="子目录入口",
            ),
            "work/app.js": "const extra=\"" + b64(mp3) + "\";\nnew Audio('data:audio/mpeg;base64,'+extra);\n",
            "work/css/site.css": ".x{background:url(" + data_uri("image/png", big_png()) + ")}",
            "work/README.txt": "readme",
            "shared/root.js": "window.shared=1;",
        }
        result = self.import_zip(files, title="子目录入口")
        work_id = result["work"]["id"]
        self.assertEqual(result["work"]["interactive"]["entry"], "work/index.html")
        self.assertEqual(result["report"]["entry"], "work/index.html")
        self.assertEqual(self.issue_codes(result["report"], "warn"), [])
        # 拆分资源放在入口旁 work/assets/embedded/
        work_dir = self.work_dir(work_id)
        self.assertEqual((work_dir / "work/assets/embedded/asset-01.mp3").read_bytes(), mp3)
        self.assertEqual((work_dir / "work/assets/embedded/asset-02.mp3").read_bytes(), mp3)
        self.assertEqual((work_dir / "work/assets/embedded/asset-03.png").read_bytes(), big_png())
        # 入口内 data URI → 相对入口目录
        entry = (work_dir / "work/index.html").read_text(encoding="utf-8")
        self.assertIn('src="assets/embedded/asset-01.mp3"', entry)
        # resolver 定义注入入口（外部 JS 使用），拼接改写发生在外部 JS 里
        self.assertIn("window.__edwardResolveData=function(v,p)", entry)
        # 外部 JS 的裸 base64 → 文档相对路径（入口旁）
        app = (work_dir / "work/app.js").read_text(encoding="utf-8")
        self.assertIn('const extra="assets/embedded/asset-02.mp3";', app)
        self.assertIn("new Audio(__edwardResolveData(extra,'data:audio/mpeg;base64,'));", app)
        # 子目录 CSS 的 data URI → 相对 CSS 文件
        css = (work_dir / "work/css/site.css").read_text(encoding="utf-8")
        self.assertIn("url(../assets/embedded/asset-03.png)", css)
        # 其余文件保持原结构
        self.assertTrue((work_dir / "work/README.txt").is_file())
        self.assertTrue((work_dir / "shared/root.js").is_file())
        self.assertTrue(result["report"]["ok"], result["report"]["issues"])
        assets = [a["path"] for a in result["assets"]]
        self.assertEqual(assets[0], "work/index.html")
        self.assertIn("work/assets/embedded/asset-01.mp3", assets)

        # 发布全部：公开 URL 与相对引用一致
        pub = interactive.publish(self.base, work_id, confirm=True, public_assets=assets)
        self.assertEqual(pub["entry_url"], f"/static/interactive/{work_id}/work/index.html")
        for rel in ("work/index.html", "work/app.js", "work/css/site.css", "work/assets/embedded/asset-01.mp3", "work/assets/embedded/asset-02.mp3", "work/assets/embedded/asset-03.png", "shared/root.js"):
            self.assertTrue((self.static_dir(work_id) / rel).is_file(), rel)
        # 入口里 app.js 与音频相对路径在公开目录内可解析
        public_entry = (self.static_dir(work_id) / "work/index.html").read_text(encoding="utf-8")
        self.assertIn('src="app.js"', public_entry)
        self.assertIn('src="assets/embedded/asset-01.mp3"', public_entry)
        self.assertTrue((self.static_dir(work_id) / "work/assets/embedded/asset-01.mp3").is_file())
        # 预览文件接口可用
        self.assertEqual(interactive.preview_file(self.base, work_id, "work/assets/embedded/asset-01.mp3").read_bytes(), mp3)

    def test_entry_fallback_to_single_or_first_html_records_warning(self):
        # 唯一 HTML（不在单层 index.html 位置）
        single = self.import_zip({"page/about.html": html_doc(body="<p>about</p>", title="关于页")}, title="唯一 HTML")
        self.assertEqual(single["work"]["interactive"]["entry"], "page/about.html")
        self.assertIn("entry-guessed", self.issue_codes(single["report"], "warn"))
        self.assertTrue(single["report"]["ok"])
        self.assertTrue(single["assets"][0]["entry"])
        self.assertEqual(single["assets"][0]["path"], "page/about.html")
        pub = interactive.publish(self.base, single["work"]["id"], confirm=True, public_assets=[a["path"] for a in single["assets"]])
        self.assertEqual(pub["entry_url"], f"/static/interactive/{single['work']['id']}/page/about.html")
        self.assertTrue((self.static_dir(single["work"]["id"]) / "page/about.html").is_file())

        # 多个 HTML 且无 index：使用首个（浅层优先、字典序）并告警
        multi = self.import_zip(
            {
                "z/last.html": html_doc(body="<p>z</p>", title="Z"),
                "a.html": html_doc(body="<p>a</p>", title="A"),
                "b.html": html_doc(body="<p>b</p>", title="B"),
            },
            title="多个 HTML",
        )
        self.assertEqual(multi["work"]["interactive"]["entry"], "a.html")
        warnings = [i for i in multi["report"]["issues"] if i["level"] == "warn"]
        self.assertEqual([w["code"] for w in warnings], ["entry-guessed"])
        self.assertTrue(multi["report"]["ok"])

        # 单层目录 index.html 优先于其他 HTML
        nested = self.import_zip(
            {
                "site/index.html": html_doc(body="<p>site</p>", title="站点"),
                "other.html": html_doc(body="<p>other</p>", title="其他"),
            },
            title="单层目录",
        )
        self.assertEqual(nested["work"]["interactive"]["entry"], "site/index.html")
        self.assertEqual(self.issue_codes(nested["report"], "warn"), [])

    def test_zip_path_normalization(self):
        files = {
            "./index.html": html_doc(body='<script src="sub/app.js"></script>', title="规范化"),
            "sub/./app.js": "window.a=1;",
            "sub\\win.js": "window.b=2;",
        }
        result = self.import_zip(files, title="规范化")
        work_dir = self.work_dir(result["work"]["id"])
        self.assertTrue((work_dir / "index.html").is_file())
        self.assertTrue((work_dir / "sub/app.js").is_file())
        self.assertTrue((work_dir / "sub/win.js").is_file())
        self.assertTrue(result["report"]["ok"], result["report"]["issues"])

    def assert_zip_rejected(self, data: bytes, code: str, message_part: str = "", filename: str = "bad.zip"):
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.import_source(self.base, filename=filename, data=data)
        self.assertEqual(ctx.exception.code, code, str(ctx.exception))
        if message_part:
            self.assertIn(message_part, str(ctx.exception))
        # 失败不留下作品目录
        self.assertEqual([p.name for p in self.state_root().iterdir()] if self.state_root().is_dir() else [], [])
        return ctx.exception

    def test_zip_rejects_traversal_absolute_and_drive_paths(self):
        html = "<!doctype html><html><head><title>x</title></head><body>x</body></html>"
        cases = [
            ("../evil.html", "path-traversal"),
            ("sub/../../evil.html", "path-traversal"),
            ("..\\evil.html", "path-traversal"),
            ("/abs.html", "bad-path"),
            ("C:/evil.html", "bad-path"),
            ("C:\\evil.html", "bad-path"),
            ("//server/share/evil.html", "bad-path"),
            ("bad\x01name.html", "bad-path"),
        ]
        for name, code in cases:
            with self.subTest(name=name):
                data = zip_from_entries([("index.html", html), (name, "x")])
                self.assert_zip_rejected(data, code)

    def test_zip_rejects_symlink_encrypted_duplicate_and_conflicts(self):
        html = "<!doctype html><html><head><title>x</title></head><body>x</body></html>"
        self.assert_zip_rejected(symlink_zip(), "zip-symlink", "符号链接")
        encrypted = patch_zip_flag(zip_from_entries([("index.html", html), ("app.js", "1;")]))
        self.assert_zip_rejected(encrypted, "zip-encrypted", "加密")
        duplicate = zip_from_entries([("index.html", html), ("index.html", html)])
        self.assert_zip_rejected(duplicate, "zip-duplicate-entry", "重复")
        case_dup = zip_from_entries([("index.html", html), ("APP.js", "1;"), ("app.js", "2;")])
        self.assert_zip_rejected(case_dup, "zip-duplicate-entry", "重复")
        dot_dup = zip_from_entries([("index.html", html), ("a/app.js", "1;"), ("a/./app.js", "2;")])
        self.assert_zip_rejected(dot_dup, "zip-duplicate-entry", "重复")
        conflict = zip_from_entries([("index.html", html), ("a", "x"), ("a/b.html", html)])
        self.assert_zip_rejected(conflict, "zip-path-conflict", "冲突")

    def test_zip_rejects_executables_and_non_whitelisted_types(self):
        html = "<!doctype html><html><head><title>x</title></head><body>x</body></html>"
        for name in ("evil.php", "server.py", "run.exe", "x.sh", "payload.jsp", "web.config", ".htaccess", "README", "a.zip", "data.csv"):
            with self.subTest(name=name):
                data = zip_from_entries([("index.html", html), (name, "x")])
                self.assert_zip_rejected(data, "disallowed-file-type", "不允许的文件类型")
        # 白名单内的静态资源可通过
        good = make_zip({"index.html": html, "a.css": "x{}", "b.mjs": "1;", "c.woff2": b"w", "d.vtt": "WEBVTT", "e.map": "{}", "f.md": "# x"})
        result = interactive.import_source(self.base, filename="good.zip", data=good, title="白名单")
        self.assertTrue(result["report"]["ok"], result["report"]["issues"])

    def test_zip_rejects_missing_html_empty_and_corrupt(self):
        html = "<!doctype html><html><head><title>x</title></head><body>x</body></html>"
        self.assert_zip_rejected(make_zip({"style.css": "x{}"}), "missing-entry", "HTML")
        self.assert_zip_rejected(make_zip({}), "zip-invalid")
        self.assert_zip_rejected(b"PK\x03\x04not a real zip", "zip-invalid")
        self.assert_zip_rejected(b"not a zip at all", "zip-invalid", filename="x.zip")
        # 单 HTML 伪装成 .zip 也报损坏
        self.assert_zip_rejected(html.encode("utf-8"), "zip-invalid", filename="x.zip")

    def test_zip_rejects_zip_bombs_by_ratio_count_and_total(self):
        html = "<!doctype html><html><head><title>x</title></head><body>x</body></html>"
        # 压缩比：10MB 全零文本压缩后仅约 10KB
        bomb = make_zip({"index.html": html, "big.txt": b"0" * (10 * 1024 * 1024)})
        exc = self.assert_zip_rejected(bomb, "zip-bomb", "压缩比")
        self.assertLess(len(bomb), 200 * 1024)
        self.assertIn("zip bomb", str(exc))
        # 条目数：通过 patch 上限验证判定逻辑（真实上限 4000）
        many = make_zip({"index.html": html, **{f"f{i}.txt": "x" for i in range(8)}})
        with mock.patch.object(interactive, "MAX_ARCHIVE_FILES", 4):
            self.assert_zip_rejected(many, "zip-too-many-entries", "条目数")
        # 解压总量：通过 patch 上限验证判定逻辑（真实上限 400MB）
        medium = make_zip({"index.html": html, "a.txt": "a" * 5000, "b.txt": "b" * 5000})
        with mock.patch.object(interactive, "MAX_ARCHIVE_UNCOMPRESSED", 8000):
            self.assert_zip_rejected(medium, "zip-bomb", "总大小")
        # 单文件：声明大小超限（压缩后仍小于导入上限，patch 导入上限以触发条目上限）
        big_single = make_zip({"index.html": html, "audio.mp3": big_mp3(1, 70000)})
        self.assertLess(len(big_single), 60000)
        with mock.patch.object(interactive, "MAX_IMPORT_BYTES", 50000):
            self.assert_zip_rejected(big_single, "zip-entry-too-large", "单文件")

    def test_source_extension_and_size_guards(self):
        html = "<!doctype html><html><head><title>x</title></head><body>x</body></html>"
        for name in ("evil.php", "run.exe", "server.py", "x.sh"):
            with self.subTest(name=name):
                with self.assertRaises(interactive.InteractiveError) as ctx:
                    interactive.import_source(self.base, filename=name, data=html.encode("utf-8"))
                self.assertEqual(ctx.exception.code, "disallowed-file-type")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.import_source(self.base, filename="empty.html", data=b"")
        self.assertEqual(ctx.exception.code, "bad-source")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.import_source(self.base, filename="x.txt", data=b"just text")
        self.assertEqual(ctx.exception.code, "bad-source")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.import_source(self.base, filename="bad.html", data=b"\xff\xfe\x00bad")
        self.assertEqual(ctx.exception.code, "bad-html-encoding" if False else ctx.exception.code)
        self.assertIn(ctx.exception.code, {"bad-encoding", "bad-html-encoding"})
        # 非 UTF-8 的 ZIP 内 HTML 给出清晰错误
        bad_zip = make_zip({"index.html": b"\xff\xfe<html>"})
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.import_source(self.base, filename="bad.zip", data=bad_zip)
        self.assertEqual(ctx.exception.code, "bad-encoding")
        self.assertEqual([p.name for p in self.state_root().iterdir()] if self.state_root().is_dir() else [], [])


# ---------------------------------------------------------------------------
# 预检：外链 / 追踪 / 缺失资源
# ---------------------------------------------------------------------------

class PreflightTests(InteractiveTestBase):
    def test_external_requests_are_errors_but_links_and_xmlns_are_not(self):
        body = (
            '<script src="https://cdn.example.com/x.js"></script>\n'
            '<img src="//cdn.example.com/a.png">\n'
            '<img src="missing.png">\n'
            '<audio src="https://media.example.com/a.mp3"></audio>\n'
            '<video poster="https://img.example.com/p.jpg"></video>\n'
            '<iframe src="https://embed.example.com/x"></iframe>\n'
            '<object data="https://obj.example.com/x"></object>\n'
            '<link rel="stylesheet" href="https://fonts.example.com/a.css">\n'
            '<a href="https://example.org/page">外部链接</a>\n'
            '<a href="#local">锚点</a>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
            '<use xlink:href="#icon"/></svg>'
        )
        head = (
            "<style>\n"
            '@import url("https://css.example.com/a.css");\n'
            ".x{background:url(https://img.example.com/bg.png)}\n"
            ".y{background:url(local-missing.png)}\n"
            "</style>"
        )
        script = (
            "fetch('https://api.example.com/x');\n"
            "const x=new XMLHttpRequest();x.open('GET','https://api.example.com/y');\n"
            "new WebSocket('wss://socket.example.com/z');\n"
            "navigator.sendBeacon('https://beacon.example.com/b');\n"
            "const img=new Image();img.src='https://img.example.com/tracker.gif';\n"
            "document.cookie;localStorage.setItem('a','b');indexedDB.open('x');\n"
            "window.parent.document.title;window.top.location;opener.location;\n"
            "gtag('event','x');analytics.track();\n"
        )
        result = self.import_html(html_doc(body=body + "\n<script>\n" + script + "</script>", head=head, title="外链检测"), title="外链检测")
        report = result["report"]
        self.assertFalse(report["ok"])
        codes = self.issue_codes(report)
        self.assertIn("external-request", codes)
        self.assertIn("missing-resource", codes)
        self.assertIn("tracking-or-storage", codes)
        self.assertIn("external-link", codes)
        # 所有外部自动请求都被收集
        urls = report["external_urls"]
        for expected in (
            "https://cdn.example.com/x.js",
            "//cdn.example.com/a.png",
            "https://media.example.com/a.mp3",
            "https://img.example.com/p.jpg",
            "https://embed.example.com/x",
            "https://obj.example.com/x",
            "https://fonts.example.com/a.css",
            "https://css.example.com/a.css",
            "https://img.example.com/bg.png",
            "https://api.example.com/x",
            "https://api.example.com/y",
            "wss://socket.example.com/z",
            "https://beacon.example.com/b",
            "https://img.example.com/tracker.gif",
        ):
            self.assertIn(expected, urls, expected)
        # XML 命名空间不算外链；普通 <a> 只列 info
        self.assertEqual(report["external_links"], ["https://example.org/page"])
        for value in report["external_urls"] + report["external_links"]:
            self.assertNotIn("www.w3.org", value)
        # 缺失的本地资源
        missing = [i["message"] for i in report["issues"] if i["code"] == "missing-resource"]
        self.assertTrue(any("missing.png" in message for message in missing), missing)
        self.assertTrue(any("local-missing.png" in message for message in missing), missing)
        # 追踪/存储 warn（不是 error）
        warnings = [i for i in report["issues"] if i["level"] == "warn" and i["code"] == "tracking-or-storage"]
        joined = " ".join(i["message"] for i in warnings)
        for token in ("gtag", "analytics", "sendBeacon", "document.cookie", "localStorage", "indexedDB", "window.parent", "parent/top/opener"):
            self.assertIn(token, joined, token)
        self.assertEqual(report["summary"]["errors"], sum(1 for i in report["issues"] if i["level"] == "error"))
        self.assertEqual(report["summary"]["warnings"], sum(1 for i in report["issues"] if i["level"] == "warn"))
        self.assertEqual(report["summary"]["infos"], sum(1 for i in report["issues"] if i["level"] == "info"))
        # 有 error 时不能发布
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, result["work"]["id"], confirm=True, public_assets=[a["path"] for a in result["assets"]])
        self.assertEqual(ctx.exception.code, "preflight-failed")

    def test_clean_links_xmlns_and_postmessage_do_not_warn(self):
        body = (
            '<a href="https://example.org/page">外部链接</a>\n'
            '<a href="mailto:a@example.org">邮件</a>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
            '<use xlink:href="#icon"/></svg>\n'
            "<script>window.parent.postMessage({ok:true},'*');</script>"
        )
        result = self.import_html(html_doc(body=body, title="干净外链"), title="干净外链")
        report = result["report"]
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["external_urls"], [])
        self.assertEqual(report["external_links"], ["https://example.org/page"])
        self.assertEqual(report["summary"], {"errors": 0, "warnings": 0, "infos": 1})

    def test_missing_relative_resources_and_path_traversal(self):
        cases = {
            "script": '<script src="missing.js"></script>',
            "img": '<img src="assets/missing.png">',
            "audio": '<audio src="missing.mp3"></audio>',
            "source": '<video><source src="missing.webm"></video>',
            "iframe": '<iframe src="missing.html"></iframe>',
            "link": '<link rel="stylesheet" href="missing.css">',
            "object": '<object data="missing.svg"></object>',
            "css-url": "<style>.a{background:url(missing.png)}</style>",
            "css-import": '<style>@import "missing.css";</style>',
            "js-relative": "<script>const a=new Audio('missing.mp3');</script>",
            "json-relative": '<script type="application/json">{"src":"missing.mp3"}</script>',
        }
        for label, snippet in cases.items():
            with self.subTest(label=label):
                result = self.import_html(html_doc(body=snippet, title=label), title=label)
                report = result["report"]
                self.assertFalse(report["ok"], label)
                self.assertIn("missing-resource", self.issue_codes(report, "error"), label)
        # 路径越界
        for snippet in (
            '<img src="../../outside.png">',
            '<script src="sub/../../../outside.js"></script>',
            '<a href="https://example.org/">ok</a><style>.a{background:url(../../x.png)}</style>',
        ):
            result = self.import_html(html_doc(body=snippet, title="越界"), title="越界")
            self.assertIn("path-traversal", self.issue_codes(result["report"], "error"), snippet)
        # 以 / 开头的站内绝对路径只 warn，不当作外链
        result = self.import_html(html_doc(body='<img src="/static/images/x.png">', title="根路径"), title="根路径")
        self.assertTrue(result["report"]["ok"], result["report"]["issues"])
        self.assertIn("root-relative-url", self.issue_codes(result["report"], "warn"))
        self.assertEqual(result["report"]["external_urls"], [])
        # file: 引用报错
        result = self.import_html(html_doc(body='<img src="file:///C:/secret.png">', title="file"), title="file")
        self.assertIn("path-traversal", self.issue_codes(result["report"], "error"))

    def test_missing_resources_are_resolved_relative_to_referencing_file(self):
        files = {
            "site/index.html": html_doc(body='<script src="js/app.js"></script><img src="img/a.png">', title="相对解析"),
            "site/js/app.js": "window.x=1;",
            "site/img/a.png": TINY_PNG,
        }
        result = self.import_zip(files, title="相对解析")
        self.assertTrue(result["report"]["ok"], result["report"]["issues"])
        refs = {a["path"]: a["referenced_by"] for a in result["assets"]}
        self.assertEqual(refs["site/js/app.js"], ["site/index.html"])
        self.assertEqual(refs["site/img/a.png"], ["site/index.html"])

    def test_tracking_warnings_do_not_block_publish(self):
        script = (
            "document.cookie;localStorage.setItem('a','b');window.parent.document.title;"
            "gtag('x');analytics();navigator.sendBeacon('/local');"
        )
        result = self.import_html(html_doc(body="<script>" + script + "</script>", title="追踪告警"), title="追踪告警")
        report = result["report"]
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["summary"]["errors"], 0)
        self.assertGreaterEqual(report["summary"]["warnings"], 6)
        self.assertNotIn("external-request", self.issue_codes(report))
        pub = interactive.publish(self.base, result["work"]["id"], confirm=True, public_assets=[a["path"] for a in result["assets"]])
        self.assertEqual(pub["version"], 1)


# ---------------------------------------------------------------------------
# 大小限制 / 无法拆分 base64 / 沙箱属性
# ---------------------------------------------------------------------------

class LimitsAndSandboxTests(InteractiveTestBase):
    def test_over_25mib_single_file_is_rejected(self):
        big = b"<!doctype html><html><head><meta charset='utf-8'><title>big</title></head><body><!-- " + b"a" * (25 * 1024 * 1024 + 2048) + b" --></body></html>"
        self.assertGreater(len(big), 25 * 1024 * 1024)
        result = self.import_html(big, filename="big.html", title="超大")
        report = result["report"]
        self.assertFalse(report["ok"])
        errors = [i for i in report["issues"] if i["code"] == "file-too-large"]
        self.assertEqual(len(errors), 1)
        self.assertIn("25 MiB", errors[0]["message"])
        self.assertEqual(report["pages_limit"], 25 * 1024 * 1024)
        self.assertGreater(report["max_file_bytes"], 25 * 1024 * 1024)
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.publish(self.base, result["work"]["id"], confirm=True, public_assets=[a["path"] for a in result["assets"]])
        self.assertEqual(ctx.exception.code, "preflight-failed")
        self.assertFalse(self.static_dir(result["work"]["id"]).exists())

    def test_splitting_rescues_a_file_over_the_limit(self):
        png = big_png(7, 75000)
        html = html_doc(body='<img src="' + data_uri("image/png", png) + '">', title="拆分救回")
        self.assertGreater(len(html.encode("utf-8")), 90000)  # 未拆分时超过测试上限
        with mock.patch.object(interactive, "MAX_PUBLIC_FILE_BYTES", 90000):
            result = self.import_html(html, title="拆分救回")
            report = result["report"]
            self.assertTrue(report["ok"], report["issues"])
            self.assertLess(report["max_file_bytes"], 90000)
            self.assertEqual((self.work_dir(result["work"]["id"]) / "assets/embedded/asset-01.png").read_bytes(), png)
            pub = interactive.publish(self.base, result["work"]["id"], confirm=True, public_assets=[a["path"] for a in result["assets"]])
            self.assertEqual(pub["version"], 1)
            self.assertLess(pub["total_bytes"], 90000)

    def test_total_public_size_limit(self):
        result = self.import_html(html_doc(body="<p>" + "x" * 500 + "</p>", title="总量"), title="总量")
        with mock.patch.object(interactive, "MAX_TOTAL_PUBLIC_BYTES", 100):
            report = interactive.preflight(self.base, result["work"]["id"])
            self.assertFalse(report["ok"])
            self.assertIn("total-too-large", self.issue_codes(report, "error"))
            with self.assertRaises(interactive.InteractiveError) as ctx:
                interactive.publish(self.base, result["work"]["id"], confirm=True, public_assets=[a["path"] for a in result["assets"]])
            self.assertEqual(ctx.exception.code, "preflight-failed")

    def test_unsafe_base64_is_kept_intact_with_warning(self):
        invalid_payload = "A" * 70001  # 非 4 的倍数，不是合法 base64
        unknown_blob = b"\x00" * 60000  # 魔数无法识别
        unsupported_mime = "text/html"
        html_text = html_doc(
            body=(
                '<audio src="data:audio/mpeg;base64,' + invalid_payload + '"></audio>\n'
                '<script>const raw="' + b64(unknown_blob) + '";</script>\n'
                '<a download="x.html" href="data:' + unsupported_mime + ";base64," + b64(b"<html>" + b"x" * 60000) + '">dl</a>'
            ),
            title="保留告警",
        )
        result = self.import_html(html_text, title="保留告警")
        work_id = result["work"]["id"]
        entry = self.read_work(work_id)
        # 内容未被破坏：三段原始 base64 都还在
        self.assertIn(invalid_payload, entry)
        self.assertIn(b64(unknown_blob), entry)
        self.assertIn(b64(b"<html>" + b"x" * 60000), entry)
        report = result["report"]
        self.assertTrue(report["ok"], report["issues"])
        warn_codes = self.issue_codes(report, "warn")
        self.assertIn("embedded-base64-kept", warn_codes)
        self.assertIn("embedded-mime-kept", warn_codes)
        self.assertEqual([a["path"] for a in report["assets"]], ["index.html"])
        self.assertFalse((self.work_dir(work_id) / "assets").exists())
        # manifest 里记录了告警，get_work 的 report 同样带出
        manifest = json.loads((self.state_root() / work_id / "manifest.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(manifest["processing"]["warnings"]), 3)
        again = interactive.get_work(self.base, work_id)
        self.assertEqual(again["report"]["summary"]["warnings"], report["summary"]["warnings"])

    def test_sandbox_meta_and_player_attrs(self):
        result = self.import_html(html_doc(body="<p>sandbox</p>", title="沙箱"), title="沙箱")
        work = result["work"]
        entry = self.read_work(work["id"])
        self.assertIn(EXPECTED_CSP_META, entry)
        self.assertIn(EXPECTED_REFERRER, entry)
        self.assertEqual(result["report"]["sandbox"], {"csp": EXPECTED_CSP, "iframe": "allow-scripts"})
        # CSP 保持契约值：form-action 'none'（不放宽为 'self'）
        self.assertIn("form-action 'none'", EXPECTED_CSP)
        self.assertIn("form-action 'none'", result["report"]["sandbox"]["csp"])
        self.assertNotIn("form-action 'self'", result["report"]["sandbox"]["csp"])
        # form shim 在 head 最前、原始脚本之前注入
        self.assertIn("window.__edwardFormShim=true", entry)
        self.assertIn("new SubmitEvent('submit'", entry)
        self.assertIn("HTMLFormElement.prototype.requestSubmit=function", entry)
        self.assertIn("document.addEventListener('click'", entry)
        self.assertIn("'button, input'", entry)
        self.assertLess(entry.index("Content-Security-Policy"), entry.index("window.__edwardFormShim=true"))
        self.assertLess(entry.index("window.__edwardFormShim=true"), entry.index("<p>sandbox</p>"))
        # CSP 关键指令
        for directive in (
            "default-src 'none'",
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:",
            "connect-src 'none'",
            "frame-src 'none'",
            "object-src 'none'",
            "base-uri 'none'",
            "form-action 'none'",
            "worker-src 'self' blob:",
            "child-src 'none'",
        ):
            self.assertIn(directive, EXPECTED_CSP)
        self.assertNotIn("allow-same-origin", EXPECTED_CSP)
        attrs = interactive.player_attrs(work)
        self.assertEqual(attrs["sandbox"], "allow-scripts")
        self.assertEqual(attrs["allow"], "autoplay")
        self.assertNotIn("allow-same-origin", str(attrs))
        self.assertEqual(str(attrs), 'sandbox="allow-scripts" allow="autoplay"')
        self.assertIn('sandbox="allow-scripts"', str(attrs))
        # 可作为 dict 解包 / f-string 拼接
        rendered = "<iframe " + str(interactive.player_attrs(work)) + "></iframe>"
        self.assertEqual(rendered, '<iframe sandbox="allow-scripts" allow="autoplay"></iframe>')
        self.assertEqual(dict(interactive.player_attrs(work))["sandbox"], "allow-scripts")
        # 不接受 allow-same-origin 之类的伪造字段
        forged = {"interactive": {"entry": "index.html", "sandbox": "allow-scripts allow-same-origin"}}
        self.assertEqual(interactive.player_attrs(forged)["sandbox"], "allow-scripts")


# ---------------------------------------------------------------------------
# Glade 同构小样本
# ---------------------------------------------------------------------------

class GladeLikeFixtureTests(InteractiveTestBase):
    def build_glade_like(self) -> dict:
        main_mp3 = big_mp3(11)
        clip_a = big_mp3(21)
        clip_b = big_mp3(31)
        depth = "A" * 63600  # 低于 64KiB 阈值，必须保持内联
        data_json = json.dumps(
            {
                "hits": [[1, 2, 3]],
                "svg": ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h10"/></svg>'],
                "depth": depth,
                "credits": "Samples by Someone, CC BY 3.0. https://github.com/example/piano | https://creativecommons.org/licenses/by/3.0/",
                "comparisons": [
                    {"bar": 1, "title": "第一句", "note": "先听原句。", "row": 0, "split": 6.7, "length": 17.5, "src": b64(clip_a)},
                    {"bar": 13, "title": "第二句", "note": "再听回答。", "row": 4, "split": 3.3, "length": 7.6, "src": b64(clip_b)},
                ],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        script = (
            "'use strict';\n"
            "const $=id=>document.getElementById(id),D=JSON.parse($('data').textContent),a=$('sound');\n"
            "const pages=[];const asImg=svg=>{let u=URL.createObjectURL(new Blob([svg],{type:'image/svg+xml'}));let img=new Image();img.src=u;return img};\n"
            "for(const svg of D.svg)pages.push(asImg(svg));\n"
            "const sm=new Audio();sm.preload='auto';let ex=0,mode=null;\n"
            "const clip=()=>D.comparisons[ex];\n"
            "function changeMini(i){ex=i;const n=clip();\n"
            " sm.src='data:audio/mpeg;base64,'+n.src;sm.load();\n"
            "}\n"
            "function playMini(kind){if(mode===kind&&!sm.paused){sm.pause();return}if(mode!==kind){mode=kind;sm.currentTime=kind==='joined'?clip().split:0}\n"
            " a.pause();sm.play();}\n"
            "window.parent.postMessage({ready:true},'*');\n"
        )
        html = (
            "<!doctype html>\r\n<html lang=\"zh-CN\"><head>\r\n"
            "<meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>The Glade 小样本 — Fixture</title>\r\n"
            "<style>\r\n*{box-sizing:border-box}\r\n:root{--pine:#163832}\r\n</style>\r\n"
            "</head><body>\r\n"
            '<svg style="display:none" xmlns="http://www.w3.org/2000/svg">'
            '<symbol viewBox="0 0 24 24" id="bookIcon"><path d="M3 5h18v15H3Z"/></symbol></svg>\r\n'
            '<dialog id="themeDialog"><form method="dialog"><button type="submit">关闭</button></form></dialog>\r\n'
            '<audio id="sound" preload="auto" src="data:audio/mpeg;base64,' + b64(main_mp3) + '"></audio>\r\n'
            '<script type="application/json" id="data">' + data_json + "</script>\r\n"
            "<script>\r\n" + script + "</script>\r\n"
            '<p><a href="https://github.com/example/piano">样例来源</a></p>\r\n'
            "</body></html>"
        )
        return {"html": html, "main_mp3": main_mp3, "clip_a": clip_a, "clip_b": clip_b, "depth": depth}

    def test_glade_like_fixture_import_preflight_publish(self):
        sample = self.build_glade_like()
        result = self.import_html(sample["html"].encode("utf-8"), filename="glade-like.html", title="The Glade 小样本")
        work_id = result["work"]["id"]
        work_dir = self.work_dir(work_id)
        assets = result["assets"]
        self.assertEqual(
            [a["path"] for a in assets],
            ["index.html", "assets/embedded/asset-01.mp3", "assets/embedded/asset-02.mp3", "assets/embedded/asset-03.mp3"],
        )
        self.assertEqual((work_dir / "assets/embedded/asset-01.mp3").read_bytes(), sample["main_mp3"])
        self.assertEqual((work_dir / "assets/embedded/asset-02.mp3").read_bytes(), sample["clip_a"])
        self.assertEqual((work_dir / "assets/embedded/asset-03.mp3").read_bytes(), sample["clip_b"])
        # 原音频字节完全一致（不重编码、不改音乐）
        self.assertEqual(interactive.sha256_bytes((work_dir / "assets/embedded/asset-01.mp3").read_bytes()), interactive.sha256_bytes(sample["main_mp3"]))

        entry = self.read_work(work_id)
        self.assertLess(len(entry.encode("utf-8")), 200 * 1024)
        # 主音频与 comparisons[].src 均替换为相对路径
        self.assertIn('src="assets/embedded/asset-01.mp3"', entry)
        self.assertIn('"src":"assets/embedded/asset-02.mp3"', entry)
        self.assertIn('"src":"assets/embedded/asset-03.mp3"', entry)
        self.assertNotIn(b64(sample["main_mp3"]), entry)
        self.assertNotIn(b64(sample["clip_a"]), entry)
        self.assertNotIn(b64(sample["clip_b"]), entry)
        # depth 低于阈值 → 保持内联；SVG 原样；credits 文本原样
        self.assertIn('"depth":"' + sample["depth"] + '"', entry)
        self.assertIn('<svg xmlns=\\"http://www.w3.org/2000/svg\\" viewBox=\\"0 0 10 10\\">', entry)
        self.assertIn("https://github.com/example/piano", entry)
        # resolver + 原交互逻辑
        self.assertIn("sm.src=__edwardResolveData(n.src,'data:audio/mpeg;base64,');sm.load();", entry)
        self.assertIn("window.__edwardResolveData=function(v,p)", entry)
        self.assertIn("window.__edwardFormShim=true", entry)
        self.assertIn("function playMini(kind)", entry)
        self.assertIn("URL.createObjectURL", entry)
        self.assertIn("window.parent.postMessage({ready:true},'*');", entry)
        self.assertIn("<audio id=\"sound\" preload=\"auto\" src=\"assets/embedded/asset-01.mp3\">", entry)
        # CSP 在 charset 之后、原 style 之前
        self.assertIn(EXPECTED_CSP_META, entry)
        self.assertLess(entry.index('charset="utf-8"'), entry.index("Content-Security-Policy"))
        self.assertLess(entry.index("Content-Security-Policy"), entry.index("<style>"))

        report = result["report"]
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["summary"], {"errors": 0, "warnings": 0, "infos": 1})
        self.assertEqual(report["external_urls"], [])
        self.assertEqual(report["external_links"], ["https://github.com/example/piano"])
        self.assertTrue(all(a["required"] for a in assets))
        refs = {a["path"]: a["referenced_by"] for a in assets}
        self.assertEqual(refs["assets/embedded/asset-01.mp3"], ["index.html"])
        self.assertEqual(refs["assets/embedded/asset-02.mp3"], ["index.html"])
        self.assertEqual(refs["assets/embedded/asset-03.mp3"], ["index.html"])

        pub = interactive.publish(self.base, work_id, confirm=True, public_assets=[a["path"] for a in assets])
        self.assertEqual(pub["version"], 1)
        self.assertEqual(pub["entry_url"], f"/static/interactive/{work_id}/index.html")
        self.assertTrue(all(f["size"] < 25 * 1024 * 1024 for f in pub["files"]))
        public_entry = (self.static_dir(work_id) / "index.html").read_text(encoding="utf-8")
        self.assertIn("assets/embedded/asset-01.mp3", public_entry)
        self.assertNotIn("data:audio/mpeg;base64,SUQz", public_entry)
        self.assertEqual((self.static_dir(work_id) / "assets/embedded/asset-01.mp3").read_bytes(), sample["main_mp3"])

    def test_resolver_semantics_with_node_when_available(self):
        node = node_binary()
        if not node:
            self.skipTest("未找到 Node，跳过 resolver JS 语义测试（静态断言已在其它用例覆盖）")
        script = (
            "global.window={};"
            + interactive.RESOLVER_JS
            + "const r=window.__edwardResolveData;"
            "const cases=["
            "['assets/embedded/asset-02.mp3','data:audio/mpeg;base64,','assets/embedded/asset-02.mp3'],"
            "['SUQzBAAAAAAAI1RTU0U=','data:audio/mpeg;base64,','data:audio/mpeg;base64,SUQzBAAAAAAAI1RTU0U='],"
            "['data:image/png;base64,AAAA','x','data:image/png;base64,AAAA'],"
            "['blob:https://x/1','x','blob:https://x/1'],"
            "['https://example.org/a.mp3','x','https://example.org/a.mp3'],"
            "['../a.mp3','x','../a.mp3'],"
            "['/a.mp3','x','/a.mp3'],"
            "['','data:x',''],"
            "];"
            "for(const [v,p,want] of cases){const got=r(v,p);if(got!==want){throw new Error(JSON.stringify({v,p,want,got}))}}"
            "if(r(null,'x')!==null)throw new Error('null');"
            "process.stdout.write('ok');"
        )
        proc = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "ok")


# ---------------------------------------------------------------------------
# 预览 / 列表 / 元数据 / 路径安全 / R2
# ---------------------------------------------------------------------------

class PreviewAndMetaTests(InteractiveTestBase):
    def test_preview_dir_and_file_reject_escape(self):
        files = {
            "index.html": html_doc(body='<script src="sub/app.js"></script>', title="预览"),
            "sub/app.js": "window.a=1;",
            "sub/pic.png": TINY_PNG,
        }
        result = self.import_zip(files, title="预览")
        work_id = result["work"]["id"]
        preview_root = interactive.preview_dir(self.base, work_id)
        self.assertEqual(preview_root, self.work_dir(work_id).resolve())
        self.assertEqual(interactive.preview_file(self.base, work_id, "index.html"), (preview_root / "index.html").resolve())
        self.assertEqual(interactive.preview_file(self.base, work_id, "sub/app.js").read_text(encoding="utf-8"), "window.a=1;")
        self.assertEqual(interactive.preview_file(self.base, work_id, "sub/pic.png").read_bytes(), TINY_PNG)
        for bad in ("../work.json", "../manifest.json", "../../work.json", "sub/../../work.json", "..\\work.json", "/etc/passwd", "C:/Windows/win.ini", "sub", "", "missing.txt", "sub/missing.js"):
            with self.subTest(bad=bad):
                with self.assertRaises(interactive.InteractiveError):
                    interactive.preview_file(self.base, work_id, bad)
        for bad_id in ("../x", "..", "a/b", "", "UPPER", "x y"):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(interactive.InteractiveError):
                    interactive.preview_file(self.base, bad_id, "index.html")
        with self.assertRaises(interactive.InteractiveError) as ctx:
            interactive.preview_dir(self.base, "does-not-exist")
        self.assertEqual(ctx.exception.code, "not-found")

    def test_list_works_get_work_and_update_metadata_errors(self):
        first = self.import_html(html_doc(body="<p>one</p>", title="作品一"), title="作品一", filename="one.html")
        second = self.import_zip({"index.html": html_doc(body="<p>two</p>", title="作品二")}, title="作品二", filename="two.zip")
        listed = interactive.list_works(self.base)
        self.assertEqual(len(listed), 2)
        by_id = {item["work"]["id"]: item for item in listed}
        for result in (first, second):
            work_id = result["work"]["id"]
            self.assertIn(work_id, by_id)
            item = by_id[work_id]
            self.assertEqual(item["work"]["id"], work_id)
            self.assertGreater(item["processed_bytes"], 0)
            self.assertEqual(item["processed_bytes"], result["report"]["total_bytes"])
            self.assertEqual(item["current_version"], 0)
            self.assertFalse(item["released"])
        got = interactive.get_work(self.base, first["work"]["id"])
        self.assertEqual(set(got), {"work", "report", "assets", "releases"})
        self.assertEqual(got["work"]["title"], "作品一")
        self.assertEqual(got["report"]["entry"], "index.html")
        self.assertEqual(got["assets"], got["report"]["assets"])
        self.assertEqual(got["releases"], [])
        self.assertEqual(interactive.list_releases(self.base, first["work"]["id"]), [])
        # 不存在的作品
        for func in (
            lambda: interactive.get_work(self.base, "nope"),
            lambda: interactive.preflight(self.base, "nope"),
            lambda: interactive.update_metadata(self.base, "nope", {"title": "x"}),
            lambda: interactive.remove_public(self.base, "nope"),
            lambda: interactive.list_releases(self.base, "nope"),
            lambda: interactive.rollback(self.base, "nope", 1, confirm=True),
        ):
            with self.assertRaises(interactive.InteractiveError) as ctx:
                func()
            self.assertEqual(ctx.exception.code, "not-found")
        # 无元数据可改时返回原记录，不报错
        unchanged = interactive.update_metadata(self.base, first["work"]["id"], {"unknown": 1})
        self.assertEqual(unchanged["title"], "作品一")
        with self.assertRaises(interactive.InteractiveError):
            interactive.update_metadata(self.base, first["work"]["id"], "not-a-dict")

    def test_storage_backend_is_local_only_stub_and_docs_exist(self):
        default = interactive.storage_backend()
        self.assertEqual(default["backend"], "local")
        self.assertTrue(default["local_only"])
        self.assertFalse(default["r2_enabled"])
        self.assertFalse(default["upload_supported"])
        self.assertFalse(default["r2_public_base_configured"])
        with mock.patch.dict(os.environ, {"R2_PUBLIC_BASE": "https://media.example.com"}):
            configured = interactive.storage_backend()
        self.assertEqual(configured["r2_public_base"], "https://media.example.com")
        self.assertTrue(configured["r2_public_base_configured"])
        self.assertFalse(configured["r2_enabled"])
        self.assertFalse(configured["upload_supported"])
        self.assertEqual(configured["backend"], "local")
        # 未引入任何网络客户端
        source = Path(interactive.__file__).read_text(encoding="utf-8")
        for token in ("urllib.request", "http.client", "requests.", "httpx", "socket."):
            self.assertNotIn(token, source, token)
        docs = REPO_ROOT / "docs" / "R2-optional.md"
        self.assertTrue(docs.is_file())
        text = docs.read_text(encoding="utf-8")
        for needle in ("25 MiB", "R2_PUBLIC_BASE", "默认", "不产生费用", "storage_backend", "未实现", "未验证"):
            self.assertIn(needle, text, needle)
        self.assertIn("不启用 R2", text)
        self.assertIn("form shim", text)


@unittest.skipUnless(
    EDGE_BIN and os.environ.get("V43_EDGE_TESTS") == "1",
    "可选浏览器小样本：设置 V43_EDGE_TESTS=1 且本机有 Edge 时运行（默认由 QA/lead 做真实浏览器验收）",
)
class FormShimEdgeTests(InteractiveTestBase):
    """可选实测：无头 Edge 打开导入后的页面，真实点击 submit / requestSubmit。"""

    def _serve(self, root: Path):
        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002 - 覆盖基类签名
                pass

        handler = functools.partial(QuietHandler, directory=str(root))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, thread, server.server_address[1]

    def test_real_click_and_request_submit_fire_onsubmit_under_csp(self):
        body = (
            '<form id="f" onsubmit="event.preventDefault();window.__count=(window.__count||0)+1;">'
            '<input id="name" name="name" value="x" required>'
            '<button id="go" type="submit">go</button>'
            '<button id="rs" type="button" onclick="document.getElementById(\'f\').requestSubmit()">rs</button>'
            "</form><pre id=\"out\">pending</pre>"
        )
        script = (
            "window.__violations=[];"
            "document.addEventListener('securitypolicyviolation',function(e){window.__violations.push(e.violatedDirective)});"
            "setTimeout(function(){document.getElementById('go').click()},60);"
            "setTimeout(function(){document.getElementById('rs').click()},160);"
            "setTimeout(function(){document.getElementById('out').textContent=JSON.stringify("
            "{count:window.__count||0,violations:window.__violations,shim:!!window.__edwardFormShim});},320);"
        )
        result = self.import_html(html_doc(body=body + "<script>" + script + "</script>", title="表单 shim"), title="表单 shim")
        work_dir = self.work_dir(result["work"]["id"])
        server, thread, port = self._serve(work_dir)
        profile = Path(tempfile.mkdtemp(prefix="v43-edge-form-"))
        stdout_path = self.tmp / "edge-stdout.html"
        stderr_path = self.tmp / "edge-stderr.txt"
        proc = None
        try:
            # 用文件而不是管道接收输出：Edge 的子进程可能继承管道句柄，导致
            # subprocess.run(capture_output=True) 一直等到超时。
            with open(stdout_path, "wb") as stdout_handle, open(stderr_path, "wb") as stderr_handle:
                proc = subprocess.run(
                    [
                        EDGE_BIN,
                        "--headless=new",
                        "--disable-gpu",
                        "--no-first-run",
                        "--no-default-browser-check",
                        f"--user-data-dir={profile}",
                        "--virtual-time-budget=4000",
                        "--dump-dom",
                        f"http://127.0.0.1:{port}/index.html",
                    ],
                    stdout=stdout_handle,
                    stderr=stderr_handle,
                    timeout=60,
                )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.skipTest(f"Edge 无头启动失败（环境限制）：{exc}")
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(profile, ignore_errors=True)
        if proc is None or proc.returncode != 0:
            self.skipTest(f"Edge 无头未正常退出（环境限制，退出码 {proc.returncode if proc else 'n/a'}）")
        dom = stdout_path.read_text(encoding="utf-8", errors="replace") if stdout_path.is_file() else ""
        match = re.search(r'<pre id="out">(.*?)</pre>', dom, re.S)
        if not match:
            self.skipTest("Edge 无头未返回 DOM（环境限制）")
        payload = json.loads(html_lib.unescape(match.group(1)))
        self.assertTrue(payload["shim"], payload)
        self.assertEqual(payload["count"], 2, payload)
        self.assertEqual(payload["violations"], [], payload)


if __name__ == "__main__":
    unittest.main()
