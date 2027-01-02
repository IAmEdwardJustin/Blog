"""V4.3 批量导入测试。

覆盖：Markdown 文件夹（front matter 保留、双语分隔、去重、非破坏、不写 posts/static）、
Word（复用 books.docx，标题/段落/列表/表格/脚注/图片，图片改写为 assets/<name>，
>8 MB/损坏/缺依赖清晰报错，私有草稿与 assets 不公开）、图片合集（逐张入媒体库去重、
错误逐条收集）、依赖缺失（build/books/creation_drafts）提示。

全部使用临时目录；``creation_drafts`` 用测试内替身，不触碰真实 ``.studio-state``。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import creation_common
import creation_importers as imp
import media_library as ml
from tests.support import TempDirMixin

PNG_HEADER = b"\x89PNG\r\n\x1a\n"
PNG_ONE = PNG_HEADER + b"import-image-one"
PNG_TWO = PNG_HEADER + b"import-image-two"
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"fake-jpeg-body"
#: 1x1 透明 PNG（合法图片，books.image_type 只校验魔数）。
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _state(base: Path) -> Path:
    return base / ".studio-state" / "creation"


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


class FakeDrafts:
    """creation_drafts 替身：按 ops 约定保存 assets 到 state/drafts/<id>/assets/<name>。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.fail_titles: set[str] = set()
        self.drafts: dict[str, dict] = {}
        self.seq = 0
        self.module = types.ModuleType("creation_drafts")
        self.module.create_draft = self.create_draft
        self.module.list_drafts = self.list_drafts
        self.module.get_draft = self.get_draft

    def create_draft(self, base, payload):
        self.calls.append({"base": Path(base), "payload": dict(payload)})
        title = str(payload.get("title") or "")
        if title in self.fail_titles:
            raise creation_common.CreationError(f"模拟草稿失败：{title}", code="draft-failed")
        self.seq += 1
        did = f"draft-{self.seq:04d}"
        assets = payload.get("assets") or {}
        rows = []
        for name, value in assets.items():
            safe = creation_common.safe_filename(name, fallback="asset")
            raw = base64.b64decode(value.split(",", 1)[-1] if value.startswith("data:") else value)
            path = _state(Path(base)) / "drafts" / did / "assets" / safe
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            rows.append(
                {
                    "name": safe,
                    "original_name": name,
                    "path": f"assets/{safe}",
                    "size": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            )
        draft = {
            "id": did,
            "title": title,
            "content": payload.get("content", ""),
            "content_en": payload.get("content_en", ""),
            "assets": rows,
        }
        for key in ("tags", "kind", "series", "date", "collection", "source", "title_en", "summary", "summary_en", "references"):
            if key in payload:
                draft[key] = payload[key]
        path = _state(Path(base)) / "drafts" / f"{did}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        self.drafts[did] = draft
        return draft

    def list_drafts(self, base):
        return [dict(item) for item in self.drafts.values()]

    def get_draft(self, base, draft_id):
        return self.drafts.get(draft_id)


# -- minimal DOCX builder ---------------------------------------------------

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def build_docx(*, image: bytes = PNG_1X1, heading: str = "第一章 标题", body: str = "正文段落一。", footnote: str = "脚注内容") -> bytes:
    """构造最小可用的 DOCX：标题/段落/列表/表格/脚注/内嵌图片。"""
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W}" xmlns:r="{R}" xmlns:a="{A}"><w:body>'
        f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{heading}</w:t></w:r></w:p>'
        f'<w:p><w:r><w:t>{body}</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>列表项一</w:t></w:r></w:p>'
        "<w:tbl>"
        "<w:tr><w:tc><w:p><w:r><w:t>A1</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>B1</w:t></w:r></w:p></w:tc></w:tr>"
        "<w:tr><w:tc><w:p><w:r><w:t>A2</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>B2</w:t></w:r></w:p></w:tc></w:tr>"
        "</w:tbl>"
        '<w:p><w:r><w:t>带脚注的段落</w:t></w:r><w:r><w:footnoteReference w:id="2"/></w:r></w:p>'
        '<w:p><w:r><w:drawing><a:blip r:embed="rIdImg1"/></w:drawing></w:r></w:p>'
        "</w:body></w:document>"
    )
    footnotes = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:footnotes xmlns:w="{W}"><w:footnote w:id="2"><w:p><w:r><w:t>{footnote}</w:t></w:r></w:p></w:footnote></w:footnotes>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_REL}">'
        f'<Relationship Id="rIdImg1" Type="{OFFICE_REL}/image" Target="media/image1.png"/>'
        "</Relationships>"
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{PKG_REL}">'
        f'<Relationship Id="rId1" Type="{OFFICE_REL}/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("word/document.xml", document)
        archive.writestr("word/_rels/document.xml.rels", rels)
        archive.writestr("word/footnotes.xml", footnotes)
        archive.writestr("word/media/image1.png", image)
    return buf.getvalue()


def _files_snapshot(base: Path) -> list[str]:
    if not base.exists():
        return []
    return sorted(path.relative_to(base).as_posix() for path in base.rglob("*") if path.is_file())


class ImporterTests(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.base = self.tmp / "repo"
        self.base.mkdir()
        self.fake = FakeDrafts()
        patcher = patch.dict(sys.modules, {"creation_drafts": self.fake.module})
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- error class -----------------------------------------------------

    def test_error_class_is_creation_error_and_not_builtin_import_error(self):
        self.assertTrue(issubclass(imp.CreationImportError, creation_common.CreationError))
        self.assertIsNot(imp.CreationImportError, ImportError)
        error = imp.CreationImportError("提示", code="x")
        self.assertEqual(error.message, "提示")
        self.assertEqual(error.code, "x")

    # -- Markdown folder -------------------------------------------------

    def test_import_markdown_folder_creates_private_drafts_and_preserves_front_matter(self):
        full = (
            "---\n"
            "title: 完整手记\n"
            "title_en: A Full Note\n"
            "summary: 中文摘要\n"
            "summary_en: English summary\n"
            "date: 2027-01-02\n"
            "kind: reading\n"
            "tags: [读书, 笔记]\n"
            "tags_en:\n"
            "  - reading\n"
            "  - notes\n"
            "series: 年度阅读\n"
            "series_order: 2\n"
            "section: essays\n"
            "slug: full-note\n"
            "author: Edward\n"
            "subtitle: 副标题\n"
            "cover: https://example.com/cover.jpg\n"
            "references:\n"
            "  - 作者 | 某书 | 2020\n"
            "---\n"
            "\n"
            "正文第一段。\n\n## 小标题\n"
        )
        bilingual = (
            "---\n"
            "title: 双语笔记\n"
            "date: 2027-01-03\n"
            "---\n"
            "\n"
            "中文正文。\n"
            "\n"
            "<!-- edward:en -->\n"
            "\n"
            "English body.\n"
        )
        plain = "# 无前置标题\n\n只有正文。\n"
        # 源目录中的真实文件必须保持原样（非破坏）。
        notes_dir = self.base / "notes"
        notes_dir.mkdir()
        source_file = notes_dir / "01-full.md"
        source_file.write_text(full, encoding="utf-8")
        files = [
            {"path": "notes/01-full.md", "content": full},
            {"path": "notes/02-bilingual.markdown", "content": bilingual},
            {"path": "notes/03-plain.txt", "content": plain},
            {"path": "notes/04-unsupported.pdf", "content": "%PDF-1.7"},
            {"path": "notes/05-empty.md", "content": "   \n"},
        ]
        original_files = json.dumps(files, ensure_ascii=False)

        result = imp.import_markdown_folder(self.base, files, collection="测试合集")
        self.assertEqual(json.dumps(files, ensure_ascii=False), original_files, "不得修改传入的 files")
        self.assertEqual(source_file.read_text(encoding="utf-8"), full, "不得修改源目录文件")
        self.assertEqual([item["path"] for item in result["created"]], ["notes/01-full.md", "notes/02-bilingual.markdown", "notes/03-plain.txt"])
        self.assertEqual([item["path"] for item in result["skipped"]], ["notes/04-unsupported.pdf"])
        self.assertIn("不支持", result["skipped"][0]["reason"])
        self.assertEqual([item["path"] for item in result["errors"]], ["notes/05-empty.md"])
        self.assertIn("为空", result["errors"][0]["message"])
        self.assertEqual([item["draft_id"] for item in result["created"]], ["draft-0001", "draft-0002", "draft-0003"])
        self.assertEqual(len(self.fake.calls), 3)

        payloads = {call["payload"]["source"]: call["payload"] for call in self.fake.calls}
        first = payloads["markdown:notes/01-full.md"]
        self.assertEqual(first["title"], "完整手记")
        self.assertEqual(first["title_en"], "A Full Note")
        self.assertEqual(first["summary"], "中文摘要")
        self.assertEqual(first["summary_en"], "English summary")
        self.assertEqual(first["date"], "2027-01-02")
        self.assertEqual(first["kind"], "reading")
        self.assertEqual(first["tags"], ["读书", "笔记"])
        self.assertEqual(first["tags_en"], ["reading", "notes"])
        self.assertEqual(first["series"], "年度阅读")
        self.assertEqual(first["series_order"], 2)
        self.assertEqual(first["cover"], "https://example.com/cover.jpg")
        self.assertEqual(first["references"], ["作者 | 某书 | 2020"])
        self.assertEqual(first["collection"], "测试合集")
        self.assertEqual(first["section"], "essays", "section 应原样传给草稿模块")
        self.assertEqual(first["slug"], "full-note", "slug 应原样传给草稿模块")
        self.assertEqual(first["author"], "Edward", "其他 front matter 键应保留（草稿模块存入 extra）")
        self.assertEqual(first["subtitle"], "副标题")
        self.assertEqual(first["content"], "正文第一段。\n\n## 小标题\n")
        self.assertEqual(first["content_en"], "")
        self.assertNotIn("title:", first["content"], "front matter 不应残留在正文里")

        second = payloads["markdown:notes/02-bilingual.markdown"]
        self.assertEqual(second["title"], "双语笔记")
        self.assertEqual(second["content"], "中文正文。\n")
        self.assertEqual(second["content_en"], "English body.")
        self.assertEqual(second["date"], "2027-01-03")

        third = payloads["markdown:notes/03-plain.txt"]
        self.assertEqual(third["title"], "无前置标题")
        self.assertEqual(third["content"], "# 无前置标题\n\n只有正文。\n")
        plain_warnings = [item for item in result["warnings"] if item["path"] == "notes/03-plain.txt"]
        self.assertTrue(any("缺少 front matter" in item["message"] for item in plain_warnings), result["warnings"])

        # 草稿只写入私有 state/drafts；不写 posts/ 与 static/
        self.assertTrue((_state(self.base) / "drafts" / "draft-0001.json").is_file())
        self.assertTrue((_state(self.base) / "drafts" / "draft-0002.json").is_file())
        self.assertTrue((_state(self.base) / "drafts" / "draft-0003.json").is_file())
        self.assertFalse((self.base / "posts").exists(), "Markdown 导入不得写 posts/")
        self.assertFalse((self.base / "static").exists(), "Markdown 导入不得写 static/")
        self.assertFalse((_state(self.base) / "inbox.json").exists())
        outside_state = [path for path in _files_snapshot(self.base) if not path.startswith(".studio-state/")]
        self.assertEqual(outside_state, ["notes/01-full.md"], "除源文件外不应在 state 之外产生任何文件")

    def test_markdown_dedupe_within_batch_by_sha256_and_path(self):
        body = "---\ntitle: 重复\n---\n\n相同的正文内容。\n"
        files = [
            {"path": "a.md", "content": body},
            {"path": "b.md", "content": body},
            {"path": "a.md", "content": "---\ntitle: 同路径不同内容\n---\n\n另一段。\n"},
            {"path": "d.md", "content": "---\ntitle: 独立\n---\n\n独立正文。\n"},
        ]
        result = imp.import_markdown_folder(self.base, files)
        self.assertEqual([item["path"] for item in result["created"]], ["a.md", "d.md"])
        self.assertEqual(len(result["skipped"]), 2)
        reasons = {item["path"]: item["reason"] for item in result["skipped"]}
        self.assertIn("内容重复", reasons["b.md"])
        self.assertIn("a.md", reasons["b.md"])
        self.assertIn("路径重复", reasons["a.md"])
        self.assertEqual(len(self.fake.calls), 2)
        self.assertEqual(result["errors"], [])

    def test_markdown_second_run_skips_existing_drafts_by_body_hash(self):
        files = [
            {"path": "a.md", "content": "---\ntitle: 甲\n---\n\n正文甲。\n"},
            {"path": "b.md", "content": "---\ntitle: 乙\n---\n\n正文乙。\n"},
        ]
        first = imp.import_markdown_folder(self.base, files)
        self.assertEqual(len(first["created"]), 2)
        second = imp.import_markdown_folder(self.base, files)
        self.assertEqual(second["created"], [])
        self.assertEqual(len(second["skipped"]), 2)
        for item in second["skipped"]:
            self.assertIn("已存在相同正文的草稿", item["reason"])
        self.assertEqual(len(self.fake.calls), 2, "重复导入不应再次调用 create_draft")
        # 改了标题但正文相同：仍按正文去重
        changed = [{"path": "a.md", "content": "---\ntitle: 甲（改名）\n---\n\n正文甲。\n"}]
        third = imp.import_markdown_folder(self.base, changed)
        self.assertEqual(third["created"], [])
        self.assertIn("已存在相同正文的草稿", third["skipped"][0]["reason"])
        # 正文不同则正常创建
        fresh = imp.import_markdown_folder(self.base, [{"path": "c.md", "content": "---\ntitle: 丙\n---\n\n新的正文。\n"}])
        self.assertEqual(len(fresh["created"]), 1)

    def test_markdown_create_false_is_dry_run(self):
        files = [{"path": "a.md", "content": "---\ntitle: 预览\n---\n\n正文。\n"}]
        result = imp.import_markdown_folder(self.base, files, create=False)
        self.assertEqual(result["created"], [])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["skipped"], [])
        self.assertEqual(len(result["preview"]), 1)
        self.assertEqual(result["preview"][0]["title"], "预览")
        self.assertEqual(result["preview"][0]["payload"]["content"], "正文。\n")
        self.assertEqual(self.fake.calls, [], "create=False 不应调用草稿模块")
        self.assertFalse((_state(self.base) / "drafts").exists())

    def test_markdown_missing_build_dependency_gives_actionable_error(self):
        files = [{"path": "a.md", "content": "---\ntitle: 缺依赖\n---\n\n正文。\n"}]
        with patch.dict(sys.modules, {"build": None}):
            with self.assertRaises(imp.CreationImportError) as ctx:
                imp.import_markdown_folder(self.base, files)
        self.assertEqual(ctx.exception.code, "dependency-missing")
        self.assertIn("build", ctx.exception.message)
        self.assertIn("requirements.txt", ctx.exception.message)
        self.assertIn("markdown", ctx.exception.message)
        self.assertEqual(self.fake.calls, [])

    def test_markdown_missing_creation_drafts_dependency_gives_actionable_error(self):
        files = [{"path": "a.md", "content": "---\ntitle: 缺草稿模块\n---\n\n正文。\n"}]
        with patch.dict(sys.modules, {"creation_drafts": None}):
            with self.assertRaises(imp.CreationImportError) as ctx:
                imp.import_markdown_folder(self.base, files)
        self.assertEqual(ctx.exception.code, "drafts-unavailable")
        self.assertIn("creation_drafts", ctx.exception.message)
        self.assertIn("草稿", ctx.exception.message)
        self.assertFalse((_state(self.base) / "drafts").exists())

    def test_markdown_path_and_entry_validation(self):
        with self.assertRaises(imp.CreationImportError):
            imp.import_markdown_folder(self.base, "not-a-list")  # type: ignore[arg-type]
        files = [
            {"path": "../evil.md", "content": "x"},
            {"path": "C:/abs.md", "content": "x"},
            {"path": "/abs.md", "content": "x"},
            {"path": "notes/ok.md", "content": None},
            "bad-item",
            {"content": "no path"},
            {"path": "notes/ok.md", "content": "---\ntitle: 正常\n---\n\n正文。\n"},
        ]
        result = imp.import_markdown_folder(self.base, files)
        self.assertEqual(len(result["errors"]), 6)
        self.assertEqual([item["path"] for item in result["created"]], ["notes/ok.md"])
        self.assertEqual(len(self.fake.calls), 1)
        self.assertFalse((self.base.parent / "evil.md").exists(), "越界路径不得读写")
        self.assertFalse((self.base / "abs.md").exists(), "绝对路径不得被当作仓库内文件")
        self.assertFalse((self.base.parent / "abs.md").exists())
        self.assertFalse((self.base / "notes" / "ok.md").exists(), "导入不得在仓库内落源文件")
        for item in result["errors"]:
            self.assertTrue(item["message"])
        self.assertTrue(any("路径" in item["message"] for item in result["errors"]))

    def test_markdown_draft_failure_is_collected_and_other_files_continue(self):
        self.fake.fail_titles.add("坏标题")
        files = [
            {"path": "good.md", "content": "---\ntitle: 好标题\n---\n\n好正文。\n"},
            {"path": "bad.md", "content": "---\ntitle: 坏标题\n---\n\n坏正文。\n"},
        ]
        result = imp.import_markdown_folder(self.base, files)
        self.assertEqual([item["path"] for item in result["created"]], ["good.md"])
        self.assertEqual([item["path"] for item in result["errors"]], ["bad.md"])
        self.assertIn("创建草稿失败", result["errors"][0]["message"])
        self.assertIn("模拟草稿失败", result["errors"][0]["message"])
        self.assertEqual(len(self.fake.calls), 2)

    def test_markdown_non_utf8_bytes_content_is_reported(self):
        files = [
            {"path": "gbk.md", "content": "中文内容".encode("gbk")},
            {"path": "utf8.md", "content": "中文内容".encode("utf-8")},
        ]
        result = imp.import_markdown_folder(self.base, files)
        self.assertEqual([item["path"] for item in result["created"]], ["utf8.md"])
        self.assertEqual([item["path"] for item in result["errors"]], ["gbk.md"])
        self.assertIn("UTF-8", result["errors"][0]["message"])

    def test_markdown_warnings_for_kind_date_cover_and_local_image(self):
        content = (
            "---\n"
            "title: 警告测试\n"
            "kind: unknown-kind\n"
            "date: not-a-date\n"
            "cover: images/missing-cover.jpg\n"
            "tags: 甲, 乙\n"
            "---\n"
            "\n"
            "![本地图](photo.jpg)\n\n正文。\n"
        )
        result = imp.import_markdown_folder(self.base, [{"path": "warn.md", "content": content}])
        self.assertEqual(len(result["created"]), 1)
        payload = self.fake.calls[0]["payload"]
        self.assertEqual(payload["kind"], "article", "未知 kind 应回退为 article")
        self.assertEqual(payload["date"], "", "无法识别的日期应留空")
        self.assertEqual(payload["tags"], ["甲", "乙"])
        messages = [item["message"] for item in result["warnings"] if item["path"] == "warn.md"]
        joined = "\n".join(messages)
        self.assertIn("kind", joined)
        self.assertIn("日期格式无法识别", joined)
        self.assertIn("封面路径在仓库中不存在", joined)
        self.assertIn("本地图片", joined)
        self.assertIn("图片合集", joined)

    def test_markdown_unclosed_front_matter_and_missing_title(self):
        unclosed = "---\ntitle: 未闭合\n\n正文直接开始。\n"
        no_title = "---\ndate: 2027-01-01\n---\n\n# 正文里的标题\n\n正文。\n"
        result = imp.import_markdown_folder(
            self.base,
            [
                {"path": "unclosed.md", "content": unclosed},
                {"path": "no-title.md", "content": no_title},
            ],
        )
        self.assertEqual(len(result["created"]), 2)
        payloads = {call["payload"]["source"]: call["payload"] for call in self.fake.calls}
        self.assertEqual(payloads["markdown:unclosed.md"]["title"], "unclosed")
        self.assertIn("缺少结束分隔符", "\n".join(item["message"] for item in result["warnings"] if item["path"] == "unclosed.md"))
        self.assertEqual(payloads["markdown:no-title.md"]["title"], "正文里的标题")
        self.assertIn("缺少 title", "\n".join(item["message"] for item in result["warnings"] if item["path"] == "no-title.md"))

    # -- Word ------------------------------------------------------------

    def test_import_word_small_docx_creates_private_draft_with_assets(self):
        data = build_docx()
        image_key = "upload-" + hashlib.sha256(PNG_1X1).hexdigest()[:24] + ".png"
        result = imp.import_word(self.base, filename="测试文档.docx", data=data)
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["created"]), 1)
        entry = result["created"][0]
        self.assertEqual(entry["draft_id"], "draft-0001")
        self.assertEqual(entry["title"], "测试文档")
        self.assertEqual(entry["assets"], 1)
        self.assertEqual(len(self.fake.calls), 1)
        payload = self.fake.calls[0]["payload"]
        content = payload["content"]
        self.assertEqual(payload["title"], "测试文档")
        self.assertEqual(payload["source"], "word:测试文档.docx")
        self.assertEqual(payload["collection"], "Word 导入")
        self.assertEqual(payload["date"], creation_common.today_iso())
        self.assertEqual(payload["assets"], {image_key: _b64(PNG_1X1)})
        self.assertIn("## 第一章 标题", content)
        self.assertIn("正文段落一。", content)
        self.assertIn("- 列表项一", content)
        self.assertIn("| A1 | B1 |", content)
        self.assertIn("|---|---|", content)
        self.assertIn("| A2 | B2 |", content)
        self.assertIn("带脚注的段落[^2]", content)
        self.assertIn("[^2]: 脚注内容", content)
        self.assertIn(f"![](assets/{image_key})", content)
        self.assertNotIn("](images/", content, "图片引用必须改写为 assets/<name>")
        draft = entry["draft"]
        self.assertEqual(draft["assets"][0]["name"], image_key)
        self.assertEqual(draft["assets"][0]["path"], f"assets/{image_key}")
        # 草稿与图片素材都只在私有 state/drafts 下，不公开、不写 posts/static
        draft_file = _state(self.base) / "drafts" / "draft-0001.json"
        asset_file = _state(self.base) / "drafts" / "draft-0001" / "assets" / image_key
        self.assertTrue(draft_file.is_file())
        self.assertTrue(asset_file.is_file())
        self.assertEqual(asset_file.read_bytes(), PNG_1X1)
        self.assertFalse((self.base / "posts").exists(), "Word 导入不得写 posts/")
        self.assertFalse((self.base / "static").exists(), "Word 导入不得写 static/")
        self.assertEqual([path for path in _files_snapshot(self.base) if not path.startswith(".studio-state/")], [])
        self.assertEqual(result["warnings"], [])

    def test_import_word_unsupported_image_is_skipped_with_warning(self):
        data = build_docx(image=b"RIFFxxxxWEBPnot-supported-by-books")
        result = imp.import_word(self.base, filename="含WebP.docx", data=data)
        self.assertEqual(len(result["created"]), 1)
        self.assertEqual(result["created"][0]["assets"], 0)
        payload = self.fake.calls[0]["payload"]
        self.assertEqual(payload["assets"], {})
        self.assertNotIn("![](", payload["content"])
        self.assertTrue(any("跳过不支持的图片格式" in item["message"] for item in result["warnings"]), result["warnings"])
        self.assertTrue(all(item["path"] == "含WebP.docx" for item in result["warnings"]))

    def test_import_word_rejects_oversize_corrupt_and_wrong_format(self):
        with self.assertRaises(imp.CreationImportError) as ctx:
            imp.import_word(self.base, filename="big.docx", data=b"x" * (8 * 1024 * 1024 + 1))
        self.assertEqual(ctx.exception.code, "too-large")
        self.assertIn("8 MB", ctx.exception.message)
        with self.assertRaises(imp.CreationImportError) as ctx:
            imp.import_word(self.base, filename="bad.docx", data=b"this is not a zip file")
        self.assertIn("Word", ctx.exception.message)
        self.assertIn("损坏", ctx.exception.message)
        with self.assertRaises(imp.CreationImportError) as ctx:
            imp.import_word(self.base, filename="old.doc", data=b"anything")
        self.assertIn(".docx", ctx.exception.message)
        with self.assertRaises(imp.CreationImportError) as ctx:
            imp.import_word(self.base, filename="empty.docx", data=b"")
        self.assertIn("空", ctx.exception.message)
        with self.assertRaises(imp.CreationImportError):
            imp.import_word(self.base, filename="text.docx", data="not-bytes")  # type: ignore[arg-type]
        # 是合法 ZIP 但缺少 word/document.xml：books.docx 抛 KeyError，应转成可读报错
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("hello.txt", "not a docx")
        with self.assertRaises(imp.CreationImportError) as ctx:
            imp.import_word(self.base, filename="empty-zip.docx", data=buf.getvalue())
        self.assertIn("Word", ctx.exception.message)
        self.assertEqual(ctx.exception.code, "bad-docx")
        self.assertEqual(self.fake.calls, [])
        self.assertFalse((_state(self.base) / "drafts").exists())
        self.assertFalse((self.base / "posts").exists())
        self.assertFalse((self.base / "static").exists())

    def test_import_word_maps_books_errors_to_readable_messages(self):
        cases = [
            (RuntimeError("Word 文件上限 8 MB"), "8 MB", "too-large"),
            (zipfile.BadZipFile("File is not a zip file"), "损坏", "bad-docx"),
            (RuntimeError("不支持的路径或加密文档"), "加密", "bad-docx"),
            (RuntimeError("文档解压体积过大或条目重复"), "解压体积", "bad-docx"),
            (RuntimeError("没有可导入的段落"), "没有可导入", "empty-document"),
            (ValueError("unexpected token"), "无法解析 Word 文档", "bad-docx"),
        ]
        for exc, keyword, code in cases:
            with self.subTest(exc=str(exc)):
                fake_books = types.ModuleType("books")

                def _raise(_data, _title, _exc=exc):
                    raise _exc

                fake_books.docx = _raise
                with patch.dict(sys.modules, {"books": fake_books}):
                    with self.assertRaises(imp.CreationImportError) as ctx:
                        imp.import_word(self.base, filename="doc.docx", data=b"PK\x03\x04dummy")
                self.assertEqual(ctx.exception.code, code)
                self.assertIn(keyword, ctx.exception.message)
        self.assertEqual(self.fake.calls, [])

    def test_import_word_missing_books_dependency_gives_actionable_error(self):
        with patch.dict(sys.modules, {"books": None}):
            with self.assertRaises(imp.CreationImportError) as ctx:
                imp.import_word(self.base, filename="doc.docx", data=b"PK\x03\x04dummy")
        self.assertEqual(ctx.exception.code, "dependency-missing")
        self.assertIn("books", ctx.exception.message)
        self.assertIn("requirements.txt", ctx.exception.message)
        self.assertEqual(self.fake.calls, [])

    def test_import_word_missing_creation_drafts_dependency_gives_actionable_error(self):
        data = build_docx()
        with patch.dict(sys.modules, {"creation_drafts": None}):
            with self.assertRaises(imp.CreationImportError) as ctx:
                imp.import_word(self.base, filename="doc.docx", data=data)
        self.assertEqual(ctx.exception.code, "drafts-unavailable")
        self.assertIn("creation_drafts", ctx.exception.message)
        self.assertIn("草稿", ctx.exception.message)
        self.assertFalse((_state(self.base) / "drafts").exists())
        self.assertFalse((self.base / "posts").exists())

    def test_import_word_draft_failure_is_reported_in_errors(self):
        self.fake.fail_titles.add("失败文档")
        result = imp.import_word(self.base, filename="失败文档.docx", data=build_docx())
        self.assertEqual(result["created"], [])
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(result["errors"][0]["path"], "失败文档.docx")
        self.assertIn("创建草稿失败", result["errors"][0]["message"])
        self.assertIn("模拟草稿失败", result["errors"][0]["message"])
        self.assertEqual(result["warnings"], [])
        self.assertFalse((self.base / "posts").exists())

    # -- image collection ------------------------------------------------

    def test_import_images_adds_assets_and_dedupes(self):
        files = [
            {"name": "a.png", "data_base64": _b64(PNG_ONE)},
            {"name": "b.png", "data_base64": _b64(PNG_TWO)},
            {"name": "copy-of-a.png", "data_base64": _b64(PNG_ONE)},
            {"name": "c.png", "data_base64": "data:image/png;base64," + _b64(PNG_HEADER + b"third")},
        ]
        result = imp.import_images(self.base, files, title_prefix="春-")
        self.assertEqual(result["errors"], [])
        self.assertEqual([asset["original_name"] for asset in result["assets"]], ["a.png", "b.png", "c.png"])
        self.assertEqual([asset["title"] for asset in result["assets"]], ["春-a", "春-b", "春-c"])
        self.assertEqual(len(result["duplicates"]), 1)
        duplicate = result["duplicates"][0]
        self.assertEqual(duplicate["name"], "copy-of-a.png")
        self.assertEqual(duplicate["asset_id"], result["assets"][0]["id"])
        self.assertIn("重复", duplicate["reason"])
        self.assertEqual(duplicate["asset"]["title"], "春-a", "重复项不应覆盖已有素材")
        media = ml.list_assets(self.base)
        self.assertEqual(len(media), 3)
        for asset in media:
            self.assertEqual(asset["source"], "images-import")
            self.assertEqual(asset["visibility"], "private")
            self.assertIsNone(asset["public"])
            self.assertTrue((_state(self.base) / "media" / "sources" / asset["id"] / asset["original_name"]).is_file())
        self.assertFalse((self.base / "static").exists(), "图片合集导入不得公开")
        self.assertFalse((self.base / "posts").exists())
        # 再次导入同一张：全部识别为重复
        again = imp.import_images(self.base, [{"name": "again.png", "data_base64": _b64(PNG_ONE)}])
        self.assertEqual(again["assets"], [])
        self.assertEqual(len(again["duplicates"]), 1)
        self.assertEqual(again["duplicates"][0]["asset_id"], result["assets"][0]["id"])
        self.assertEqual(len(ml.list_assets(self.base)), 3)

    def test_import_images_collects_per_file_errors_and_keeps_going(self):
        files = [
            {"name": "ok.png", "data_base64": _b64(PNG_ONE)},
            {"name": "bad.png", "data_base64": "!!!not-base64!!!"},
            {"name": "noext", "data_base64": _b64(PNG_TWO)},
            {"name": "fake.jpg", "data_base64": _b64(b"this is not an image")},
            {"name": "wrong.png", "data_base64": _b64(JPEG_BYTES)},
            {"name": "missing.jpg"},
            {"name": "empty.png", "data_base64": "   "},
            "not-a-dict",
            {"name": "ok2.png", "data_base64": _b64(PNG_HEADER + b"second-ok")},
        ]
        result = imp.import_images(self.base, files)
        self.assertEqual([asset["original_name"] for asset in result["assets"]], ["ok.png", "ok2.png"])
        self.assertEqual(result["duplicates"], [])
        errors = {item["name"]: item["message"] for item in result["errors"]}
        self.assertEqual(set(errors), {"bad.png", "noext", "fake.jpg", "wrong.png", "missing.jpg", "empty.png", "#8"})
        self.assertIn("Base64", errors["bad.png"])
        self.assertIn("不是受支持的图片格式", errors["noext"])
        self.assertIn("无法识别图片格式", errors["fake.jpg"])
        self.assertIn("不一致", errors["wrong.png"])
        self.assertIn("缺少图片数据", errors["missing.jpg"])
        self.assertIn("缺少图片数据", errors["empty.png"])
        self.assertIn("格式不正确", errors["#8"])
        self.assertEqual(len(ml.list_assets(self.base)), 2)

    def test_import_images_requires_list(self):
        with self.assertRaises(imp.CreationImportError):
            imp.import_images(self.base, {"name": "a.png"})  # type: ignore[arg-type]
        self.assertEqual(ml.list_assets(self.base), [])


if __name__ == "__main__":
    unittest.main()
