"""导出工具测试：Markdown 往返、可打印 HTML 转义、EPUB3 结构与图片打包。"""

from __future__ import annotations

import io
import re
import unittest
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import build
import export_tools
import revisions

from tests.support import TempDirMixin

OPF_NS = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
CONTAINER_NS = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}


def make_post(tmp: Path | None = None, **overrides):
    """用 build.post_from_payload 造一篇真实 Post；source 指到临时目录的 posts/ 下。"""

    data = {
        "title": "测试文章",
        "title_en": "Test Article",
        "summary": "一段摘要",
        "summary_en": "A summary",
        "content": "第一段正文。\n\n第二段正文。",
        "content_en": "First paragraph.\n\nSecond paragraph.",
        "slug": "demo-post",
        "date": "2027-01-02",
        "section": "essays",
        "tags": ["随笔", "测试"],
        "cover": "images/cover.jpg",
        "draft": False,
        "as_of": "",
        "series": "",
        "series_order": 0,
        "sources": [],
    }
    data.update(overrides)
    post = build.post_from_payload(data)
    if tmp is not None:
        post.source = tmp / "posts" / f"{data['date']}-{data['slug']}.md"
    return post


def open_epub(data: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(data))


class MarkdownExportTests(TempDirMixin, unittest.TestCase):
    def test_round_trip_through_read_post(self):
        post = make_post(
            self.tmp,
            title='测试文章 "引号" 与: 冒号',
            summary='摘要带 "引号" 与: 冒号',
            tags=["市场跟踪", "a, b"],
            pinned=True,
            as_of="2026-12-31",
            series="市场周记",
            series_order=2,
            sources=[
                "国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比",
                "无链接来源 | not-a-url | 2026-12-01 | 内部记录",
            ],
            content="# 小节\n\n正文第一段。\n\n正文第二段。",
            content_en="English body.\n\nSecond English paragraph.",
        )
        text = export_tools.markdown_export(post)
        self.assertTrue(text.startswith("---\n"), "应以 front matter 开头")
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(text.count("<!-- edward:en -->"), 1, "英文分隔标记应恰好出现一次")

        path = self.path("posts", "2027-01-02-demo-post.md")
        path.write_text(text, encoding="utf-8", newline="\n")
        back = build.read_post(path)

        self.assertEqual(back.title, post.title)
        self.assertEqual(back.title_en, post.title_en)
        self.assertEqual(back.summary, post.summary)
        self.assertEqual(back.raw_summary, post.summary)
        self.assertEqual(back.summary_en, post.summary_en)
        self.assertEqual(back.tags, post.tags)
        self.assertEqual(back.cover, post.cover)
        self.assertIs(back.draft, post.draft)
        self.assertIs(back.pinned, post.pinned)
        self.assertEqual(back.section, post.section)
        self.assertEqual(back.content, post.content)
        self.assertEqual(back.content_en, post.content_en)
        self.assertEqual(back.as_of, post.as_of)
        self.assertEqual(back.series, post.series)
        self.assertEqual(back.series_order, post.series_order)
        self.assertEqual(back.sources, post.sources)
        self.assertEqual(back.slug, post.slug)
        self.assertEqual(back.published, post.published)

    def test_revisions_round_trip_through_front_matter(self):
        post = make_post(self.tmp)
        post.revisions = [
            "2027-01-05 | 修正错别字 | public",
            "2027-01-03 | 内部记录 | private",
            "2027-01-04 | 补充数据",
        ]
        text = export_tools.markdown_export(post)
        self.assertIn("revisions:", text)
        meta, body = build.parse_front_matter(text)
        self.assertIn("revisions", meta)
        self.assertEqual(revisions.parse_revisions(meta["revisions"]), revisions.parse_revisions(post.revisions))
        self.assertIn("<!-- edward:en -->", body)
        # 写回磁盘后 build.read_post 仍能正常读取（不认识的字段被忽略）。
        path = self.path("posts", "with-revisions.md")
        path.write_text(text, encoding="utf-8", newline="\n")
        back = build.read_post(path)
        self.assertEqual(back.content, post.content)
        self.assertEqual(back.content_en, post.content_en)

    def test_revisions_omitted_when_absent_or_empty(self):
        post = make_post(self.tmp)
        self.assertNotIn("revisions:", export_tools.markdown_export(post))
        post.revisions = []
        self.assertNotIn("revisions:", export_tools.markdown_export(post))

    def test_no_english_body_means_no_marker(self):
        post = make_post(self.tmp, content_en="")
        text = export_tools.markdown_export(post)
        self.assertNotIn("<!-- edward:en -->", text)
        self.assertTrue(text.rstrip().endswith("第二段正文。"))
        path = self.path("posts", "zh-only.md")
        path.write_text(text, encoding="utf-8", newline="\n")
        back = build.read_post(path)
        self.assertEqual(back.content, post.content)
        self.assertEqual(back.content_en, "")

    def test_english_only_body_keeps_marker_before_english(self):
        post = make_post(self.tmp, content="", content_en="English only body.")
        text = export_tools.markdown_export(post)
        self.assertIn("---\n\n<!-- edward:en -->\n\nEnglish only body.\n", text)
        path = self.path("posts", "en-only.md")
        path.write_text(text, encoding="utf-8", newline="\n")
        back = build.read_post(path)
        self.assertEqual(back.content, "")
        self.assertEqual(back.content_en, "English only body.")

    def test_empty_section_written_as_none(self):
        post = make_post(self.tmp, slug="reading-notes", section="")
        self.assertEqual(post.section, "")
        text = export_tools.markdown_export(post)
        self.assertIn("section: none", text)
        path = self.path("posts", "reading-notes.md")
        path.write_text(text, encoding="utf-8", newline="\n")
        back = build.read_post(path)
        self.assertEqual(back.section, "", "显式 none 不应被 ORIGINAL_SECTIONS 兜底成 essays")

    def test_optional_fields_omitted_when_empty(self):
        text = export_tools.markdown_export(make_post(self.tmp))
        for absent in ("as_of:", "series:", "series_order:", "sources:", "revisions:"):
            self.assertNotIn(absent, text, f"空的可选字段 {absent} 不应写出")
        for present in ("title:", "date:", "section:", "pinned:", "tags:", "summary:", "cover:", "draft:"):
            self.assertIn(present, text)

    def test_duck_typed_and_dict_posts(self):
        duck = SimpleNamespace(
            title="鸭子类型", title_en="", summary="摘要", summary_en="", content="正文",
            content_en="", slug="duck", published=date(2027, 1, 3), tags="标签一, 标签二",
            cover="", draft=False, section="essays", pinned=False, as_of="",
            series="", series_order=0,
            sources=["机构 | https://example.com/x | 2026-12-31 | 说明"],
        )
        text = export_tools.markdown_export(duck)
        self.assertIn('title: "鸭子类型"', text)
        self.assertIn("date: 2027-01-03", text)
        self.assertIn('tags: ["标签一", "标签二"]', text)
        self.assertIn('  - "机构 | https://example.com/x | 2026-12-31 | 说明"', text)
        self.assertIn("draft: false", text)

        from_dict = export_tools.markdown_export({"title": "字典文章", "date": "2027-01-04", "content": "正文"})
        self.assertIn('title: "字典文章"', from_dict)
        self.assertIn("date: 2027-01-04", from_dict)
        self.assertIn("section: none", from_dict)

    def test_markdown_export_does_not_touch_disk(self):
        post = make_post(self.tmp)
        before = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        export_tools.markdown_export(post)
        after = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        self.assertEqual(before, after, "markdown_export 只应返回字符串，不写文件")


class PrintHtmlTests(TempDirMixin, unittest.TestCase):
    def test_document_shell_and_required_sections(self):
        post = make_post(
            self.tmp,
            content="## 小节标题\n\n正文段落，**加粗**。",
            content_en="",
            sources=["国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比"],
        )
        html = export_tools.print_html(post)
        self.assertTrue(html.startswith("<!doctype html>\n"))
        self.assertTrue(html.endswith("</html>\n"))
        self.assertIn('<html lang="zh-CN">', html)
        self.assertIn('<meta charset="utf-8">', html)
        self.assertIn("<style>", html)
        self.assertIn("@media print", html)
        self.assertIn('<h1 class="print-title">测试文章</h1>', html)
        self.assertIn('<time datetime="2027-01-02">2027 年 1 月 2 日</time>', html)
        self.assertIn('<p class="print-summary">一段摘要</p>', html)
        self.assertIn('<div class="print-body">', html)
        self.assertIn('<h2 id="', html)
        self.assertIn("<strong>加粗</strong>", html)
        self.assertIn('<section class="print-sources">', html)
        self.assertIn("国家统计局", html)
        self.assertIn('href="https://stats.gov.cn/cpi"', html)
        self.assertIn("数据截至 2026-12-31", html)
        self.assertIn("CPI 同比", html)

    def test_title_summary_sources_are_escaped(self):
        post = make_post(
            self.tmp,
            title='标题 <script>alert("x")</script> & 尾声',
            summary='摘要 <b>加粗</b> & "引号"',
            content_en="",
            sources=['<img src=x onerror=alert(1)> | https://example.com/a?x=1&y=2 | 2026-12-31 | 说明 <i>斜体</i>'],
        )
        html = export_tools.print_html(post)
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; 尾声", html)
        self.assertNotIn("<b>加粗</b>", html)
        self.assertIn("&lt;b&gt;加粗&lt;/b&gt; &amp; &quot;引号&quot;", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn('href="https://example.com/a?x=1&amp;y=2"', html)
        self.assertNotIn("<i>斜体</i>", html)
        self.assertIn("&lt;i&gt;斜体&lt;/i&gt;", html)

    def test_title_override_is_escaped(self):
        post = make_post(self.tmp, content_en="")
        html = export_tools.print_html(post, title="<em>覆盖标题</em> & 更多")
        self.assertIn('<h1 class="print-title">&lt;em&gt;覆盖标题&lt;/em&gt; &amp; 更多</h1>', html)
        self.assertNotIn("<em>覆盖标题</em>", html)
        self.assertNotIn("测试文章", html)

    def test_non_http_source_url_is_not_linked(self):
        post = make_post(self.tmp, content_en="", sources=["危险来源 | javascript:alert(1) | 2026-12-31 | 说明"])
        html = export_tools.print_html(post)
        self.assertNotIn('href="javascript', html)
        self.assertIn("javascript:alert(1)", html, "非 http(s) 的链接按纯文本展示，不能丢信息")

        duck = SimpleNamespace(
            title="鸭子", published=date(2027, 1, 2), content="正文", content_en="", summary="",
            summary_en="", tags=[], slug="duck", section="essays",
            sources=[{"org": "机构", "url": "javascript:alert(2)", "as_of": "", "note": ""}],
        )
        duck_html = export_tools.print_html(duck)
        self.assertNotIn('href="javascript', duck_html)
        self.assertIn("javascript:alert(2)", duck_html)

    def test_images_resolve_relative_to_root(self):
        post = make_post(self.tmp, content="![示意图](images/demo.png)\n", content_en="")
        self.assertIn('src="static/images/demo.png"', export_tools.print_html(post, root=""))
        self.assertIn('src="../static/images/demo.png"', export_tools.print_html(post, root="../"))
        self.assertIn('src="/static/images/demo.png"', export_tools.print_html(post, root="/"))
        self.assertIn('alt="示意图"', export_tools.print_html(post))

    def test_formulas_keep_tex_source_blocks(self):
        content = "行内 $E=mc^2$ 公式。\n\n$$\n\\left( a + b \\right)\n$$\n"
        post = make_post(self.tmp, content=content, content_en="")
        html = export_tools.print_html(post)
        self.assertIn('<span class="formula">E=mc^2</span>', html)
        self.assertIn('class="formula formula-block"', html)
        self.assertIn("\\left( a + b \\right)", html)
        self.assertIn(".formula {", html)
        self.assertIn(".formula-block {", html)

    def test_english_language_selection(self):
        post = make_post(self.tmp)
        english = export_tools.print_html(post, lang="en")
        self.assertIn('<html lang="en">', english)
        self.assertIn("Test Article", english)
        self.assertIn("First paragraph.", english)
        self.assertIn("Second paragraph.", english)
        self.assertIn("January 2, 2027", english)
        self.assertNotIn("第一段正文", english)
        self.assertNotIn("一段摘要", english)

        auto = export_tools.print_html(make_post(self.tmp, content="", content_en="Only English body."))
        self.assertIn('<html lang="en">', auto)
        self.assertIn("Only English body.", auto)
        self.assertIn("Test Article", auto, "中文正文为空时标题回退到 title_en")

    def test_optional_sections_are_omitted(self):
        post = make_post(self.tmp, content_en="")
        html = export_tools.print_html(post)
        self.assertNotIn('<section class="print-sources">', html, "没有来源时不输出来源区块")
        self.assertIn('<section class="print-sources">', export_tools.print_html(
            make_post(self.tmp, content_en="", sources=["机构 | https://example.com/x | 2026-12-31 | 说明"])
        ))

        bare = SimpleNamespace(
            title="只有标题", published=date(2027, 1, 2), content="", content_en="",
            summary="", summary_en="", tags=[], slug="bare", section="essays", sources=[],
        )
        bare_html = export_tools.print_html(bare)
        self.assertIn('<h1 class="print-title">只有标题</h1>', bare_html)
        self.assertIn('<time datetime="2027-01-02">2027 年 1 月 2 日</time>', bare_html)
        self.assertNotIn('<p class="print-summary">', bare_html)
        self.assertNotIn('<div class="print-body">', bare_html)
        self.assertNotIn('<section class="print-sources">', bare_html)

    def test_missing_date_omits_time_element(self):
        bare = SimpleNamespace(title="没有日期", content="正文", content_en="", summary="", summary_en="", sources=[])
        html = export_tools.print_html(bare)
        self.assertNotIn("<time", html)
        self.assertIn("正文", html)

    def test_print_html_does_not_touch_disk(self):
        post = make_post(self.tmp, content="## 小节\n\n正文", content_en="")
        before = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        export_tools.print_html(post)
        after = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        self.assertEqual(before, after, "print_html 只应返回字符串，不写文件")


class EpubStructureTests(TempDirMixin, unittest.TestCase):
    def make_site(self) -> Path:
        base = self.tmp / "site"
        (base / "static" / "images").mkdir(parents=True)
        (base / "posts").mkdir(parents=True)
        (base / "static" / "images" / "pic.jpg").write_bytes(b"\xff\xd8\xff\xe0JPEG-BYTES\xff\xd9")
        (base / "static" / "images" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\nPNG-BYTES")
        (base / "static" / "images" / "anim.gif").write_bytes(b"GIF89a-GIF-BYTES")
        (base / "static" / "images" / "pic.webp").write_bytes(b"RIFF-WEBP-BYTES")
        (base / "static" / "images" / "pic.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
        return base

    def test_container_structure_and_mimetype(self):
        data = export_tools.article_epub(make_post(self.tmp), base=self.make_site())
        self.assertIsInstance(data, bytes)
        self.assertEqual(data[:2], b"PK", "应返回 zip 字节串")
        archive = open_epub(data)
        self.assertIsNone(archive.testzip())
        names = archive.namelist()
        self.assertEqual(names[0], "mimetype", "mimetype 必须是第一个条目")
        first = archive.infolist()[0]
        self.assertEqual(first.compress_type, zipfile.ZIP_STORED, "mimetype 必须不压缩")
        self.assertEqual(first.extra, b"", "mimetype 不应带 extra 字段")
        self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
        for required in (
            "META-INF/container.xml",
            "OEBPS/package.opf",
            "OEBPS/nav.xhtml",
            "OEBPS/content.xhtml",
            "OEBPS/style.css",
        ):
            self.assertIn(required, names)
        self.assertEqual(archive.getinfo("OEBPS/content.xhtml").compress_type, zipfile.ZIP_DEFLATED)

        container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
        rootfile = container.find(".//c:rootfile", CONTAINER_NS)
        self.assertIsNotNone(rootfile)
        self.assertEqual(rootfile.get("full-path"), "OEBPS/package.opf")
        self.assertEqual(rootfile.get("media-type"), "application/oebps-package+xml")

        for name in ("OEBPS/package.opf", "OEBPS/nav.xhtml", "OEBPS/content.xhtml"):
            ElementTree.fromstring(archive.read(name))

    def test_package_opf_metadata_manifest_and_spine(self):
        post = make_post(
            self.tmp,
            content="## 小节 A\n\n正文。\n\n![图](images/pic.jpg)\n",
            content_en="",
            sources=["国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比"],
        )
        archive = open_epub(export_tools.article_epub(post, base=self.make_site()))
        package = ElementTree.fromstring(archive.read("OEBPS/package.opf"))
        self.assertEqual(package.tag, "{http://www.idpf.org/2007/opf}package")
        self.assertEqual(package.get("version"), "3.0")
        self.assertEqual(package.get("unique-identifier"), "pub-id")

        def text_of(tag: str) -> str:
            node = package.find(f".//dc:{tag}", OPF_NS)
            self.assertIsNotNone(node, f"package.opf 缺少 dc:{tag}")
            return (node.text or "").strip()

        identifier = text_of("identifier")
        self.assertTrue(identifier.startswith("urn:uuid:"), f"dc:identifier 应是 urn:uuid：{identifier}")
        self.assertEqual(text_of("title"), "测试文章")
        self.assertEqual(text_of("creator"), build.AUTHOR)
        self.assertEqual(text_of("language"), "zh-CN")
        self.assertEqual(text_of("date"), "2027-01-02")
        self.assertEqual(text_of("description"), "一段摘要")
        identifier_node = package.find(".//dc:identifier", OPF_NS)
        self.assertEqual(identifier_node.get("id"), "pub-id")

        modified = package.find(".//opf:meta[@property='dcterms:modified']", OPF_NS)
        self.assertIsNotNone(modified, "EPUB3 必须带 dcterms:modified")
        self.assertRegex(modified.text or "", r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

        items = {}
        for item in package.findall(".//opf:manifest/opf:item", OPF_NS):
            items[item.get("id")] = item
        self.assertEqual(items["nav"].get("properties"), "nav")
        self.assertEqual(items["nav"].get("href"), "nav.xhtml")
        self.assertEqual(items["content"].get("href"), "content.xhtml")
        self.assertEqual(items["style"].get("media-type"), "text/css")
        image_items = [item for item in items.values() if (item.get("media-type") or "").startswith("image/")]
        self.assertEqual(len(image_items), 1, f"应只有一张本地图进 manifest：{[(i.get('id'), i.get('href')) for i in image_items]}")
        self.assertEqual(image_items[0].get("media-type"), "image/jpeg")
        for item in items.values():
            href = item.get("href")
            self.assertIn(f"OEBPS/{href}", archive.namelist(), f"manifest 里的 {href} 必须真实存在于 zip 中")

        spine = package.findall(".//opf:spine/opf:itemref", OPF_NS)
        self.assertEqual(len(spine), 1)
        self.assertEqual(items[spine[0].get("idref")].get("href"), "content.xhtml")

    def test_content_document_has_title_date_summary_body_formula_sources(self):
        post = make_post(
            self.tmp,
            content="## 小节 A\n\n正文段落 $E=mc^2$。\n\n$$\n\\left( a + b \\right)\n$$\n",
            content_en="",
            summary="一段摘要",
            sources=["国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比"],
        )
        archive = open_epub(export_tools.article_epub(post, base=self.make_site()))
        content = archive.read("OEBPS/content.xhtml").decode("utf-8")
        self.assertIn('xml:lang="zh-CN"', content)
        self.assertIn('xmlns="http://www.w3.org/1999/xhtml"', content)
        self.assertIn('<link rel="stylesheet" type="text/css" href="style.css" />', content)
        self.assertIn('<h1 class="book-title">测试文章</h1>', content)
        self.assertIn('<time datetime="2027-01-02">2027 年 1 月 2 日</time>', content)
        self.assertIn('<p class="book-summary">一段摘要</p>', content)
        self.assertIn("正文段落", content)
        self.assertIn('<span class="formula">E=mc^2</span>', content)
        self.assertIn('<span class="formula formula-block">\\left( a + b \\right)</span>', content)
        self.assertIn('<section class="sources">', content)
        self.assertIn("国家统计局", content)
        self.assertIn('href="https://stats.gov.cn/cpi"', content)
        self.assertIn("数据截至 2026-12-31", content)
        self.assertIn("CPI 同比", content)
        self.assertIn(".formula-block", archive.read("OEBPS/style.css").decode("utf-8"))
        ElementTree.fromstring(content.encode("utf-8"))

    def test_nav_lists_title_and_headings(self):
        content = "## 小节 A\n\n### Sub Section\n\n正文。\n"
        post = make_post(self.tmp, content=content, content_en="")
        archive = open_epub(export_tools.article_epub(post, base=self.make_site()))
        nav = archive.read("OEBPS/nav.xhtml").decode("utf-8")
        self.assertIn('epub:type="toc"', nav)
        self.assertIn('<a href="content.xhtml">测试文章</a>', nav)
        self.assertIn('<a href="content.xhtml#a">小节 A</a>', nav)
        self.assertIn('<a href="content.xhtml#sub-section">Sub Section</a>', nav)
        ElementTree.fromstring(nav.encode("utf-8"))

    def test_local_jpeg_png_gif_are_packaged(self):
        base = self.make_site()
        content = "![JPG 图](images/pic.jpg)\n\n![PNG 图](images/pic.png)\n\n![GIF 图](images/anim.gif)\n"
        archive = open_epub(export_tools.article_epub(make_post(self.tmp, content=content, content_en=""), base=base))
        names = archive.namelist()
        for name, source in (
            ("OEBPS/images/pic.jpg", "static/images/pic.jpg"),
            ("OEBPS/images/pic.png", "static/images/pic.png"),
            ("OEBPS/images/anim.gif", "static/images/anim.gif"),
        ):
            self.assertIn(name, names, f"本地图片 {source} 应打包为 {name}")
            self.assertEqual(archive.read(name), (base / source).read_bytes(), "打包的图片字节应与源文件一致")

        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        self.assertIn('<img src="images/pic.jpg" alt="JPG 图" />', content_xhtml)
        self.assertIn('<img src="images/pic.png" alt="PNG 图" />', content_xhtml)
        self.assertIn('<img src="images/anim.gif" alt="GIF 图" />', content_xhtml)
        self.assertNotIn("<picture", content_xhtml)
        self.assertNotIn("<source", content_xhtml)
        self.assertNotIn("srcset", content_xhtml)
        self.assertNotIn("static/images", content_xhtml, "EPUB 内部路径应重写为相对 content.xhtml 的 images/…")

        package = ElementTree.fromstring(archive.read("OEBPS/package.opf"))
        media = {
            item.get("href"): item.get("media-type")
            for item in package.findall(".//opf:manifest/opf:item", OPF_NS)
            if (item.get("media-type") or "").startswith("image/")
        }
        self.assertEqual(
            media,
            {"images/pic.jpg": "image/jpeg", "images/pic.png": "image/png", "images/anim.gif": "image/gif"},
        )

    def test_remote_webp_svg_and_missing_images_become_placeholders(self):
        base = self.make_site()
        content = (
            "![远程图](https://example.com/a.jpg)\n\n"
            "![网页图](images/pic.webp)\n\n"
            "![矢量图](images/pic.svg)\n\n"
            "![缺失图](images/nope.png)\n\n"
            "![本地图](images/pic.jpg)\n"
        )
        archive = open_epub(export_tools.article_epub(make_post(self.tmp, content=content, content_en=""), base=base))
        names = archive.namelist()
        image_entries = [name for name in names if name.startswith("OEBPS/images/")]
        self.assertEqual(image_entries, ["OEBPS/images/pic.jpg"], f"只应打包本地 JPEG：{image_entries}")

        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        self.assertIn("［图片未收录：远程图（远程图片：https://example.com/a.jpg）］", content_xhtml)
        self.assertIn("［图片未收录：网页图（格式未收录（WEBP）", content_xhtml)
        self.assertIn("［图片未收录：矢量图（格式未收录（SVG）", content_xhtml)
        self.assertIn("［图片未收录：缺失图（本地文件缺失：", content_xhtml)
        self.assertIn('<img src="images/pic.jpg" alt="本地图" />', content_xhtml)
        self.assertNotIn('src="https://example.com', content_xhtml, "远程图片不应以 <img> 形式留在正文里")
        self.assertNotIn("image/webp", archive.read("OEBPS/package.opf").decode("utf-8"))
        self.assertNotIn("image/svg", archive.read("OEBPS/package.opf").decode("utf-8"))
        self.assertEqual(content_xhtml.count('class="image-placeholder"'), 4)
        ElementTree.fromstring(content_xhtml.encode("utf-8"))

    def test_dist_fallback_and_source_derived_base(self):
        # 1) 图片只在 dist/static 下：显式 base 时也应找到。
        base = self.tmp / "dist-site"
        (base / "dist" / "static" / "images").mkdir(parents=True)
        (base / "dist" / "static" / "images" / "dist-only.png").write_bytes(b"\x89PNG\r\n\x1a\nDIST")
        archive = open_epub(export_tools.article_epub(
            make_post(self.tmp, content="![只有构建产物](images/dist-only.png)\n", content_en=""), base=base
        ))
        self.assertIn("OEBPS/images/dist-only.png", archive.namelist())

        # 2) 不给 base 时从 post.source（…/posts/x.md）推断站点根。
        base2 = self.tmp / "auto-site"
        (base2 / "static" / "images").mkdir(parents=True)
        (base2 / "static" / "images" / "auto.png").write_bytes(b"\x89PNG\r\n\x1a\nAUTO")
        post = make_post(self.tmp, content="![自动推断](images/auto.png)\n", content_en="")
        post.source = base2 / "posts" / "2027-01-02-demo-post.md"
        archive = open_epub(export_tools.article_epub(post))
        self.assertIn("OEBPS/images/auto.png", archive.namelist())

        # 3) source 不在 posts/ 下且没有 base：无法定位本地图片，留占位文字但不崩。
        loose = make_post(self.tmp, content="![无处安放](images/auto.png)\n", content_en="")
        loose.source = self.tmp / "loose.md"
        archive = open_epub(export_tools.article_epub(loose))
        self.assertNotIn("OEBPS/images/auto.png", archive.namelist())
        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        self.assertIn("图片未收录", content_xhtml)
        self.assertIn("本地文件缺失", content_xhtml)
        ElementTree.fromstring(content_xhtml.encode("utf-8"))

    def test_root_prefix_still_packages_local_images(self):
        base = self.make_site()
        post = make_post(self.tmp, content="![图](images/pic.jpg)\n", content_en="")
        for root in ("", "../", "/"):
            archive = open_epub(export_tools.article_epub(post, base=base, root=root))
            self.assertIn("OEBPS/images/pic.jpg", archive.namelist(), f"root={root!r} 时本地图仍应打包")
            content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
            self.assertIn(
                '<img src="images/pic.jpg" alt="图" />',
                content_xhtml,
                f"root={root!r} 时 EPUB 内部路径应统一重写为 images/…",
            )
            self.assertNotIn("../static/images", content_xhtml)

    def test_same_image_referenced_twice_is_packaged_once(self):
        content = '![第一处](images/pic.jpg)\n\n![第二处](images/pic.jpg)\n\n<img src="images/pic.jpg" alt="原始 HTML">\n'
        archive = open_epub(export_tools.article_epub(make_post(self.tmp, content=content, content_en=""), base=self.make_site()))
        image_entries = [name for name in archive.namelist() if name.startswith("OEBPS/images/")]
        self.assertEqual(image_entries, ["OEBPS/images/pic.jpg"], "同一源文件多次引用只打包一份")
        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        self.assertEqual(content_xhtml.count('<img src="images/pic.jpg"'), 3)
        self.assertNotIn("<picture", content_xhtml)

    def test_xhtml_wellformed_with_raw_html_svg_chart_and_footnotes(self):
        content = (
            "## 图表\n\n"
            "~~~chart\ntitle: 试画\ntype: line\nA, 1\nB, 3\n~~~\n\n"
            "<br>\n\n"
            "<table><tr><td>手写表格</td></tr></table>\n\n"
            "文字[^1]\n\n"
            "[^1]: 注释内容\n"
        )
        archive = open_epub(export_tools.article_epub(make_post(self.tmp, content=content, content_en=""), base=self.make_site()))
        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        ElementTree.fromstring(content_xhtml.encode("utf-8"))
        self.assertIn("<svg", content_xhtml)
        self.assertIn('viewBox="0 0 720 300"', content_xhtml, "SVG 的 viewBox 驼峰属性应还原")
        self.assertNotIn("viewbox=", content_xhtml)
        self.assertIn("<br />", content_xhtml)
        self.assertIn("<table>", content_xhtml)
        self.assertIn("手写表格", content_xhtml)
        self.assertIn('id="fn:1"', content_xhtml)
        self.assertIn("注释内容", content_xhtml)
        self.assertNotIn("<picture", content_xhtml)

    def test_unclosed_raw_html_is_repaired(self):
        content = "<div><span>未闭合的原始 HTML\n\n正文段落。\n"
        archive = open_epub(export_tools.article_epub(make_post(self.tmp, content=content, content_en=""), base=self.make_site()))
        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        ElementTree.fromstring(content_xhtml.encode("utf-8"))
        self.assertIn("未闭合的原始 HTML", content_xhtml)
        self.assertIn("正文段落。", content_xhtml)
        self.assertIn("</div>", content_xhtml)

    def test_unparseable_body_falls_back_to_source_text(self):
        # 重复属性无法成为良构 XML：应退回纯文本源码，而不是产出打不开的 EPUB。
        content = '<p data-x="1" data-x="2">重复属性</p>\n\n后面的正文。\n'
        archive = open_epub(export_tools.article_epub(make_post(self.tmp, content=content, content_en=""), base=self.make_site()))
        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        ElementTree.fromstring(content_xhtml.encode("utf-8"))
        self.assertIn('class="markdown-source"', content_xhtml)
        self.assertIn("重复属性", content_xhtml)
        self.assertIn("后面的正文。", content_xhtml)
        self.assertIn("&lt;p data-x=", content_xhtml, "退回时应转义原始源码")
        ElementTree.fromstring(archive.read("OEBPS/nav.xhtml"))

    def test_math_source_text_kept_in_epub(self):
        content = "行内 $E=mc^2$ 与 $\\frac{a}{b}$，块级：\n\n$$\n\\sum_{i=1}^{n} i\n$$\n\n\\(x+y\\)\n"
        archive = open_epub(export_tools.article_epub(make_post(self.tmp, content=content, content_en=""), base=self.make_site()))
        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        ElementTree.fromstring(content_xhtml.encode("utf-8"))
        self.assertIn('<span class="formula">E=mc^2</span>', content_xhtml)
        self.assertIn('<span class="formula">\\frac{a}{b}</span>', content_xhtml)
        self.assertIn("\\sum_{i=1}^{n} i", content_xhtml)
        self.assertIn("x+y", content_xhtml)

    def test_language_selection_and_creator(self):
        base = self.make_site()
        zh = open_epub(export_tools.article_epub(make_post(self.tmp), base=base))
        zh_package = ElementTree.fromstring(zh.read("OEBPS/package.opf"))
        self.assertEqual(zh_package.find(".//dc:language", OPF_NS).text, "zh-CN")
        self.assertIn('xml:lang="zh-CN"', zh.read("OEBPS/content.xhtml").decode("utf-8"))

        en_post = make_post(self.tmp, content="", content_en="Only English body.")
        en = open_epub(export_tools.article_epub(en_post, base=base))
        en_package = ElementTree.fromstring(en.read("OEBPS/package.opf"))
        self.assertEqual(en_package.find(".//dc:language", OPF_NS).text, "en")
        en_content = en.read("OEBPS/content.xhtml").decode("utf-8")
        self.assertIn('xml:lang="en"', en_content)
        self.assertIn("Only English body.", en_content)
        self.assertIn('<h1 class="book-title">Test Article</h1>', en_content)
        self.assertIn("Contents", en.read("OEBPS/nav.xhtml").decode("utf-8"))

        forced = open_epub(export_tools.article_epub(make_post(self.tmp), base=base, lang="en"))
        forced_content = forced.read("OEBPS/content.xhtml").decode("utf-8")
        self.assertIn("First paragraph.", forced_content)
        self.assertNotIn("第一段正文", forced_content)
        self.assertIn("January 2, 2027", forced_content)

        duck = SimpleNamespace(
            title="署名文章", title_en="", summary="", summary_en="", content="正文", content_en="",
            slug="author-test", published=date(2027, 1, 2), tags=[], sources=[], author="某作者",
        )
        archive = open_epub(export_tools.article_epub(duck))
        package = ElementTree.fromstring(archive.read("OEBPS/package.opf"))
        self.assertEqual(package.find(".//dc:creator", OPF_NS).text, "某作者")

    def test_identifier_is_stable_and_unique_per_article(self):
        base = self.make_site()
        first = open_epub(export_tools.article_epub(make_post(self.tmp), base=base))
        second = open_epub(export_tools.article_epub(make_post(self.tmp), base=base))
        other = open_epub(export_tools.article_epub(make_post(self.tmp, slug="another-post"), base=base))

        def identifier(archive):
            package = ElementTree.fromstring(archive.read("OEBPS/package.opf"))
            return package.find(".//dc:identifier", OPF_NS).text

        self.assertEqual(identifier(first), identifier(second), "同一篇文章重复导出应得到相同标识")
        self.assertNotEqual(identifier(first), identifier(other), "不同文章的标识应不同")
        self.assertRegex(identifier(first), r"^urn:uuid:[0-9a-f-]{36}$")

    def test_empty_content_still_produces_valid_epub(self):
        post = make_post(self.tmp, content="", content_en="", summary="只有摘要")
        archive = open_epub(export_tools.article_epub(post, base=self.make_site()))
        self.assertIsNone(archive.testzip())
        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        ElementTree.fromstring(content_xhtml.encode("utf-8"))
        self.assertIn('<h1 class="book-title">测试文章</h1>', content_xhtml)
        self.assertIn("只有摘要", content_xhtml)
        self.assertNotIn('class="book-body"', content_xhtml)
        self.assertIn("mimetype", archive.namelist()[0])

    def test_title_with_xml_special_characters_round_trips(self):
        title = 'A & B <C> "D" \'E\''
        post = make_post(self.tmp, title=title, content="正文。", content_en="")
        archive = open_epub(export_tools.article_epub(post, base=self.make_site()))
        package = ElementTree.fromstring(archive.read("OEBPS/package.opf"))
        self.assertEqual(package.find(".//dc:title", OPF_NS).text, title)
        content_xhtml = archive.read("OEBPS/content.xhtml").decode("utf-8")
        parsed = ElementTree.fromstring(content_xhtml.encode("utf-8"))
        h1 = parsed.find(".//{http://www.w3.org/1999/xhtml}h1")
        self.assertEqual(h1.text, title)
        self.assertIn("A &amp; B &lt;C&gt;", content_xhtml)

    def test_epub_export_does_not_write_files(self):
        base = self.make_site()
        post = make_post(self.tmp, content="![图](images/pic.jpg)\n", content_en="")
        before = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        export_tools.article_epub(post, base=base)
        export_tools.print_html(post)
        export_tools.markdown_export(post)
        after = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*"))
        self.assertEqual(before, after, "导出函数只应返回字符串/字节，不应写任何文件")


class DuckTypingTests(TempDirMixin, unittest.TestCase):
    def test_duck_typed_post_supports_all_three_exports(self):
        base = self.tmp / "site"
        (base / "static" / "images").mkdir(parents=True)
        (base / "static" / "images" / "pic.jpg").write_bytes(b"\xff\xd8\xff\xe0JPEG\xff\xd9")
        duck = SimpleNamespace(
            title="鸭子类型文章",
            title_en="Duck Typed",
            summary="鸭子摘要",
            summary_en="Duck summary",
            content="## 小节\n\n正文 $x^2$。\n\n![图](images/pic.jpg)\n",
            content_en="",
            slug="duck-post",
            published=date(2027, 1, 2),
            tags=["标签"],
            cover="",
            draft=False,
            section="essays",
            pinned=False,
            sources=[{"org": "机构", "url": "https://example.com/x", "as_of": "2026-12-31", "note": "说明"}],
            as_of="",
            series="",
            series_order=0,
        )
        markdown = export_tools.markdown_export(duck)
        self.assertIn('title: "鸭子类型文章"', markdown)
        self.assertIn('  - "机构 | https://example.com/x | 2026-12-31 | 说明"', markdown)

        html = export_tools.print_html(duck)
        self.assertIn("鸭子类型文章", html)
        self.assertIn("机构", html)
        self.assertIn("https://example.com/x", html)

        archive = open_epub(export_tools.article_epub(duck, base=base))
        names = archive.namelist()
        self.assertIn("OEBPS/images/pic.jpg", names)
        self.assertIn("OEBPS/content.xhtml", names)

    def test_dict_post_supports_exports(self):
        data = {
            "title": "字典文章",
            "summary": "字典摘要",
            "content": "## 小节\n\n正文。",
            "content_en": "",
            "slug": "dict-post",
            "date": "2027-01-02",
            "tags": ["标签"],
            "sources": ["机构 | https://example.com/x | 2026-12-31 | 说明"],
            "published": date(2027, 1, 2),
        }
        self.assertIn('title: "字典文章"', export_tools.markdown_export(data))
        html = export_tools.print_html(data)
        self.assertIn("字典文章", html)
        self.assertIn("https://example.com/x", html)
        archive = open_epub(export_tools.article_epub(data))
        self.assertIn("OEBPS/content.xhtml", archive.namelist())


if __name__ == "__main__":
    unittest.main()
