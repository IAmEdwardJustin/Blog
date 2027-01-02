"""V4.2 阅读细节回归测试（只读仓库；生成物全部落在内存，不运行 build.py）。

覆盖范围：

* 模板契约：``templates/post.html`` 的 ``READING_MODE`` / ``KEY_POINTS`` / ``CHART_TOC`` 与阅读时长标记；
* 数据契约：``works.json`` 中《晴空的叹息》的无剧透梗概（≤120 字、保留虚构声明）、EPUB 留空自动生成；
* 样式契约：``static/style.css`` 的紧凑标题（只作用于 ``data-reading-mode="compact"``）、核心结论、
  图表目录/数据口径、书架作品入口、深色、390px、打印、``focus-visible`` 与 ``prefers-reduced-motion``；
* 字典契约：``static/i18n.js`` 新增键中英齐全、``static/main.js`` 真实引用，``node tools/check_i18n.js`` 通过；
* 真实渲染（只读）：示例文章紧凑阅读与区块顺序；小说/随笔保持原版式；作品页无剧透梗概与 EPUB 入口；
* EPUB3 实测：``export_tools.article_epub`` 对《晴空的叹息》与示例文章生成真实字节，检查 mimetype 第一且
  STORED、container.xml、package.opf、nav.xhtml 目录条目、content.xhtml 良构、图片条目、公式（临时 Post）、
  UTF-8 / ``dc:language`` / ``lang``、章节顺序与 nav 一致；
* dist 存在时（构建后）：书架卡片、作品页、EPUB 文件、示例文章紧凑标记/核心结论/图表目录；dist 不存在时
  整类 skip。默认读取仓库 ``dist/``；本地可用环境变量 ``V42_DIST_DIR`` 指向临时构建快照做验证。
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import build
import export_tools
import library
from languages import language

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "static"
TEMPLATES_DIR = REPO_ROOT / "templates"
DIST_DIR = Path(os.environ.get("V42_DIST_DIR") or (REPO_ROOT / "dist"))

SAMPLE_SLUG = "market-watch-sample"
NOVEL_SLUG = "unsospironelcielosereno"
NOVEL_WORK_ID = "unsospironelcielosereno"
NOVEL_TITLE = "晴空的叹息"
FICTION_NOTE = "人物与情节均属虚构"

#: V4.2 新增文案键：必须中英文同时存在，且都被 main.js 引用。
NEW_I18N_KEYS = (
    "reading.keyPoints",
    "reading.chartToc",
    "reading.dataNotes",
    "reading.estimate",
    "reading.minutes",
    "work.details",
    "work.epub",
    "work.summary",
)

XHTML = "http://www.w3.org/1999/xhtml"
EPUB_NS = "http://www.idpf.org/2007/ops"
OPF_NS = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
CONTAINER_NS = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def find_node() -> str | None:
    """优先 PATH 里的 node；否则在 fnm 的安装目录里找（本机开发环境）。"""

    found = shutil.which("node")
    if found:
        return found
    appdata = os.environ.get("APPDATA")
    if appdata:
        for candidate in sorted((Path(appdata) / "fnm" / "node-versions").glob("*/installation/node.exe"), reverse=True):
            if candidate.is_file():
                return str(candidate)
    return None


def open_epub(data: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(data))


def source_h2_headings(markdown: str) -> list[str]:
    """正文里 ``## `` 二级标题的文字（与文章目录/EPUB nav 的章节一一对应）。"""

    rows: list[str] = []
    for line in markdown.splitlines():
        match = re.match(r"^##[ \t]+(.+?)[ \t]*#*[ \t]*$", line)
        if match:
            rows.append(match.group(1).strip())
    return rows


def content_h2_headings(content_xhtml: str) -> list[tuple[str, str]]:
    """带 id 的二级标题（只有这些才会进入 nav；研究块/来源卡片的 h2 没有 id）。"""

    root = ElementTree.fromstring(content_xhtml.encode("utf-8"))
    rows: list[tuple[str, str]] = []
    for node in root.iter(f"{{{XHTML}}}h2"):
        anchor = node.get("id") or ""
        if not anchor:
            continue
        text = " ".join("".join(node.itertext()).split())
        rows.append((anchor, text))
    return rows


def nav_toc_links(nav_xhtml: str) -> list[tuple[str, str]]:
    root = ElementTree.fromstring(nav_xhtml.encode("utf-8"))
    toc = None
    for node in root.iter(f"{{{XHTML}}}nav"):
        if node.get(f"{{{EPUB_NS}}}type") == "toc":
            toc = node
            break
    if toc is None:
        raise AssertionError('nav.xhtml 缺少 epub:type="toc" 的 <nav>')
    links: list[tuple[str, str]] = []
    for anchor in toc.iter(f"{{{XHTML}}}a"):
        links.append((anchor.get("href") or "", " ".join("".join(anchor.itertext()).split())))
    return links


def package_image_items(package: ElementTree.Element) -> list[ElementTree.Element]:
    return [
        item
        for item in package.findall(".//opf:manifest/opf:item", OPF_NS)
        if (item.get("media-type") or "").startswith("image/")
    ]


# ---------------------------------------------------------------------------
# 静态契约
# ---------------------------------------------------------------------------


class TemplateContractTests(unittest.TestCase):
    """post.html：紧凑阅读只靠构建层 token 驱动，模板不写死中文文案。"""

    @classmethod
    def setUpClass(cls):
        cls.html = read(TEMPLATES_DIR / "post.html")

    def test_article_carries_reading_mode_data_attribute(self):
        article = re.search(r"<article\b[^>]*>", self.html)
        self.assertIsNotNone(article, "post.html 缺少 <article> 根节点")
        tag = article.group(0)
        self.assertIn('class="post"', tag, "文章根节点应保持 class=\"post\"，不叠加旧 .compact 类")
        self.assertIn('data-reading-mode="{{READING_MODE}}"', tag, "文章根节点应输出 READING_MODE 供 CSS/JS 判断")
        self.assertIn('data-article', tag)
        self.assertIn('data-post="{{SLUG}}"', tag)

    def test_key_points_and_chart_toc_tokens_are_placed_in_reading_order(self):
        for token in ("{{KEY_POINTS}}", "{{CHART_TOC}}", "{{READING_MODE}}"):
            self.assertEqual(self.html.count(token), 1, f"post.html 中 {token} 应恰好出现一次")
        summary = self.html.index('class="post-summary"')
        key_points = self.html.index("{{KEY_POINTS}}")
        reader_actions = self.html.index('class="reader-actions"')
        self.assertLess(summary, key_points, "核心结论应位于标题摘要之后")
        self.assertLess(key_points, reader_actions, "核心结论应位于阅读按钮之前")
        main = self.html.index('class="post-main"')
        chart_toc = self.html.index("{{CHART_TOC}}")
        prose = self.html.index('class="prose"')
        self.assertLess(main, chart_toc, "图表目录应在 .post-main 内")
        self.assertLess(chart_toc, prose, "图表目录应位于正文 .prose 之前")

    def test_reading_time_has_a_hook_for_accessible_label(self):
        self.assertRegex(
            self.html,
            r'<span data-reading-time>\{\{READING_MINUTES\}\} 分钟阅读</span>',
            "阅读时长应带 data-reading-time，main.js 据此补「预计阅读」提示",
        )

    def test_new_visible_copy_comes_from_tokens_not_hardcoded_chinese(self):
        # 模板里写死中文不会经过 languages.py 的英文替换；新文案全部由构建层 ui() 提供。
        for phrase in ("核心结论", "图表目录", "数据口径", "作品详情", "下载 EPUB", "预计阅读"):
            self.assertNotIn(phrase, self.html, f"post.html 不应写死「{phrase}」，应由 token/字典提供")


class WorksDataTests(unittest.TestCase):
    """works.json：《晴空的叹息》无剧透梗概、虚构声明与 EPUB 留空。"""

    @classmethod
    def setUpClass(cls):
        cls.works = library.load_works(REPO_ROOT)
        cls.by_id = {str(work.get("id")): work for work in cls.works}
        cls.posts, _ = build.load_posts()
        cls.slugs = {post.slug for post in cls.posts}

    def test_novel_entry_exists_and_maps_to_real_post(self):
        self.assertIn(NOVEL_WORK_ID, self.by_id, "works.json 应保留《晴空的叹息》条目")
        work = self.by_id[NOVEL_WORK_ID]
        self.assertEqual(work.get("title"), NOVEL_TITLE)
        self.assertEqual(work.get("post"), NOVEL_SLUG, "作品的 post 应指向真实文章 slug")
        self.assertIn(work.get("post"), self.slugs, "作品的主文章必须存在（EPUB 自动生成依赖它）")

    def test_novel_summary_is_spoiler_free_and_bounded(self):
        work = self.by_id[NOVEL_WORK_ID]
        summary = str(work.get("summary") or "").strip()
        self.assertTrue(summary, "《晴空的叹息》缺少 summary（无剧透梗概）")
        self.assertLessEqual(len(summary), 120, f"无剧透梗概应 ≤120 字，当前 {len(summary)} 字")
        self.assertGreaterEqual(len(summary), 20, "梗概过短，无法承担作品页介绍")
        self.assertIn(FICTION_NOTE, summary, "梗概必须保留「人物与情节均属虚构」的虚构声明")
        # 梗概是作品页文案，不应复述正文的章节标题（避免剧透）。
        for heading in source_h2_headings(next(p for p in self.posts if p.slug == NOVEL_SLUG).content):
            self.assertNotIn(heading, summary, f"梗概不应出现正文章节名「{heading}」")

    def test_work_page_description_carries_the_same_spoiler_free_blurb(self):
        work = self.by_id[NOVEL_WORK_ID]
        summary = str(work.get("summary") or "").strip()
        description = str(work.get("description") or "").strip()
        self.assertEqual(
            description,
            summary,
            "library.work_page 只渲染 description；两者保持一致，作品页才能显示无剧透梗概且不重复",
        )

    def test_epub_is_left_empty_so_build_generates_it(self):
        work = self.by_id[NOVEL_WORK_ID]
        self.assertIn(work.get("epub"), ("", None), "epub 应留空，由 build.py 自动生成 works/<id>.epub")
        self.assertEqual(work.get("kind"), "novel")

    def test_other_works_remain_intact(self):
        self.assertIn("market-watch-sample", self.by_id, "示例作品条目不应被删除")
        self.assertEqual(self.by_id["market-watch-sample"].get("post"), SAMPLE_SLUG)


class StyleContractTests(unittest.TestCase):
    """style.css：新增阅读细节规则齐全，且紧凑标题严格限定在紧凑阅读文章。"""

    @classmethod
    def setUpClass(cls):
        cls.css = read(STATIC_DIR / "style.css")
        marker = "V4.2 阅读细节"
        if marker not in cls.css:
            raise AssertionError("style.css 缺少 V4.2 阅读细节样式段")
        cls.v42 = cls.css[cls.css.index(marker):]

    def test_compact_typography_is_scoped_to_compact_articles_only(self):
        self.assertIn('.post[data-reading-mode="compact"] .post-hero h1{', self.v42)
        self.assertIn('.post[data-reading-mode="compact"] .post-summary{', self.v42)
        self.assertIn('.post[data-reading-mode="compact"] .chart-figure{', self.v42)
        self.assertIn('.post[data-reading-mode="compact"] .post-hero h1{max-width:860px;font-size:clamp(1.95rem,3.6vw,3.05rem)', self.v42)
        # 默认文学版式仍保留大标题（紧凑规则只是覆盖，不改普通文章）。
        self.assertIn("font-size: clamp(2.6rem, 6vw, 5rem);", self.css, "普通文章的大标题版式不应被改动")
        # V4.2 段里所有 .post-hero h1 规则都必须带 data-reading-mode="compact" 前缀。
        for match in re.finditer(r"\.post-hero h1\{", self.v42):
            prefix = self.v42[max(0, match.start() - 110):match.start()]
            self.assertIn(
                'data-reading-mode="compact"',
                prefix,
                "V4.2 段里不得出现不限定紧凑阅读的 .post-hero h1 覆盖规则",
            )

    def test_key_points_and_chart_toc_styles(self):
        for needle in (
            ".key-points{max-width:720px",
            ".key-points h2{",
            ".key-points li{",
            ".key-points li::before{",
            ".chart-toc{margin:0 0 1.9rem",
            ".chart-toc h2{",
            ".chart-toc li{",
            ".chart-toc strong{",
            ".chart-toc small{",
            ".chart-toc li::before{",
            "overflow-wrap:anywhere",
        ):
            self.assertIn(needle, self.v42, f"style.css 缺少阅读区块规则：{needle}")

    def test_bookshelf_and_work_page_entries_are_styled(self):
        for needle in (
            ".folio-detail,.folio-epub{display:inline-flex",
            ".folio-detail:hover,.folio-detail:focus-visible{",
            ".folio-epub{border-color:",
            ".folio-epub:hover,.folio-epub:focus-visible{",
            ".work-page .work-summary{",
            ".folio-info :is(.folio-open,.folio-detail,.folio-epub,[data-book-resume]){vertical-align:middle}",
        ):
            self.assertIn(needle, self.v42, f"style.css 缺少作品入口规则：{needle}")

    def test_dark_mode_mobile_print_focus_and_reduced_motion(self):
        for needle in (
            '[data-theme="dark"] .key-points{',
            '[data-theme="dark"] .chart-toc small{',
            "@media(max-width:640px){\n  .key-points{margin:1rem auto 1.1rem",
            "@media(max-width:540px){\n  .folio-detail,.folio-epub{min-height:38px",
            "@media(max-width:620px){\n  .post[data-reading-mode=\"compact\"] .post-hero h1{",
            ".folio-detail:focus-visible,.folio-epub:focus-visible,.folio-open:focus-visible,.folio-cover:focus-visible{outline:2px solid var(--accent);outline-offset:3px",
            ".folio-toc a:focus-visible{outline:2px solid var(--accent);outline-offset:2px",
            "@media (prefers-reduced-motion: reduce) {\n  .folio-detail,.folio-epub{transition:none}\n}",
        ):
            self.assertIn(needle, self.v42, f"style.css 缺少深色/手机/焦点/动效规则：{needle!r}")

    def test_print_keeps_conclusions_charts_sources_and_avoids_splits(self):
        self.assertIn("@media print {", self.v42)
        for needle in (
            ".folio-detail,.folio-epub,.folio-open,.folio-info [data-book-resume],.work-actions,.work-progress,.reader-actions,.reader-dock,.reader-dialog,.continue-strip{display:none!important}",
            ".key-points,.chart-toc,.chart-figure,.post-sources,.post-series,.post-changelog,.backtest-report,.data-snapshot,.review-card,.folio-cover,.folio-info{break-inside:avoid;page-break-inside:avoid}",
            ".key-points li,.chart-toc li{break-inside:avoid;page-break-inside:avoid}",
            ".prose h2,.prose h3,.prose h4{break-after:avoid;page-break-after:avoid}",
            ".key-points,.chart-toc,.chart-figure,.post-sources,.post-changelog,.backtest-report,.data-snapshot,.review-card{background:#fff!important;color:#111!important",
            ".post[data-reading-mode=\"compact\"] .post-hero h1{font-size:24pt;line-height:1.28}",
        ):
            self.assertIn(needle, self.v42, f"打印样式缺少规则：{needle}")


class I18nContractTests(unittest.TestCase):
    """双语字典：V4.2 新键中英文齐全、main.js 真实引用，check_i18n.js 通过。"""

    def test_new_keys_have_both_languages(self):
        source = read(STATIC_DIR / "i18n.js")
        for key in NEW_I18N_KEYS:
            match = re.search(
                r'"%s"\s*:\s*\{\s*zh:\s*"([^"]*)"\s*,\s*en:\s*"([^"]*)"\s*\}' % re.escape(key), source
            )
            self.assertIsNotNone(match, f"static/i18n.js 缺少键 {key}")
            self.assertTrue(match.group(1).strip(), f"{key} 缺中文文案")
            self.assertTrue(match.group(2).strip(), f"{key} 缺英文文案")
            self.assertNotEqual(match.group(1), match.group(2), f"{key} 的中英文不应相同")

    def test_expected_chinese_copy_is_present(self):
        source = read(STATIC_DIR / "i18n.js")
        for key, zh in (
            ("reading.keyPoints", "核心结论"),
            ("reading.chartToc", "图表目录"),
            ("reading.dataNotes", "数据口径"),
            ("reading.estimate", "预计阅读"),
            ("work.details", "作品详情"),
            ("work.epub", "下载 EPUB"),
            ("work.summary", "无剧透梗概"),
        ):
            match = re.search(r'"%s"\s*:\s*\{\s*zh:\s*"([^"]*)"' % re.escape(key), source)
            self.assertIsNotNone(match, f"缺少键 {key}")
            self.assertEqual(match.group(1), zh, f"{key} 的中文文案应为「{zh}」")

    def test_main_js_references_every_new_key(self):
        source = read(STATIC_DIR / "main.js")
        for key in NEW_I18N_KEYS:
            self.assertIn('i18n.t("%s")' % key, source, f"main.js 未引用新文案键 {key}")

    def test_main_js_adds_accessibility_hooks(self):
        source = read(STATIC_DIR / "main.js")
        for needle in (
            "data-reading-mode",
            "compact-reading",
            "data-reading-time",
            ".folio-detail",
            ".folio-epub",
            ".work-actions a[download]",
            "application/epub+zip",
            ".key-points",
            ".chart-toc",
        ):
            self.assertIn(needle, source, f"main.js 缺少 V4.2 阅读细节钩子：{needle}")

    def test_main_js_syntax(self):
        node = find_node()
        if not node:
            self.skipTest("未找到 Node，跳过 node --check")
        result = subprocess.run(
            [node, "--check", str(STATIC_DIR / "main.js")],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 0, f"static/main.js 语法检查失败：\n{result.stdout}\n{result.stderr}")

    def test_check_i18n_script_passes(self):
        node = find_node()
        if not node:
            self.skipTest("未找到 Node，跳过 tools/check_i18n.js")
        result = subprocess.run(
            [node, str(REPO_ROOT / "tools" / "check_i18n.js")],
            cwd=str(REPO_ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 0, f"check_i18n.js 失败：\n{result.stdout}\n{result.stderr}")
        self.assertIn("字典检查通过", result.stdout)


# ---------------------------------------------------------------------------
# 真实渲染（只读，不写仓库）
# ---------------------------------------------------------------------------


class RenderedReadingTests(unittest.TestCase):
    """用当前 build.py / library.py 只读渲染，核对紧凑阅读与文学版式的分流。"""

    @classmethod
    def setUpClass(cls):
        cls.posts, _ = build.load_posts()
        cls.sample = next(p for p in cls.posts if p.slug == SAMPLE_SLUG)
        cls.novel = next(p for p in cls.posts if p.slug == NOVEL_SLUG)
        cls.works = library.load_works(REPO_ROOT)
        cls.sample_html = build.render_post_page(cls.sample, posts=cls.posts)
        cls.novel_html = build.render_post_page(cls.novel, posts=cls.posts)
        cls.essay = next(p for p in cls.posts if p.slug == "hello-world")
        cls.essay_html = build.render_post_page(cls.essay, posts=cls.posts)

    def test_sample_article_is_compact_reading(self):
        article = re.search(r"<article\b[^>]*>", self.sample_html).group(0)
        self.assertIn('data-reading-mode="compact"', article, "示例（财经）文章应启用紧凑阅读")
        self.assertIn('class="key-points"', self.sample_html, "紧凑阅读应渲染核心结论块")
        self.assertIn('class="chart-toc"', self.sample_html, "紧凑阅读应渲染图表目录/数据口径块")
        self.assertIn("核心结论", self.sample_html)
        self.assertIn("图表与数据口径", self.sample_html)

    def test_compact_blocks_sit_in_the_right_places(self):
        html = self.sample_html
        summary = html.index('class="post-summary"')
        key_points = html.index('class="key-points"')
        reader_actions = html.index('class="reader-actions"')
        self.assertLess(summary, key_points, "核心结论应在标题摘要之后")
        self.assertLess(key_points, reader_actions, "核心结论应在阅读按钮之前")
        main = html.index('class="post-main"')
        chart_toc = html.index('class="chart-toc"')
        prose = html.index('class="prose"')
        self.assertLess(main, chart_toc, "图表目录应在 .post-main 内")
        self.assertLess(chart_toc, prose, "图表目录应在正文之前")
        # 图表目录列出正文里的研究块与口径。
        toc_block = html[chart_toc:prose]
        self.assertIn("权益与利率（双轴示意）", toc_block)
        self.assertIn("数据截至", toc_block)
        self.assertIn("口径", toc_block)
        self.assertIn("来源", toc_block)

    def test_key_points_lists_are_real_list_items(self):
        block = re.search(r'<section class="key-points".*?</section>', self.sample_html, re.S)
        self.assertIsNotNone(block, "核心结论应是带 aria-labelledby 的 <section>")
        section = block.group(0)
        self.assertIn('aria-labelledby="key-points-title"', section)
        self.assertIn('<h2 id="key-points-title">', section)
        self.assertRegex(section, r"<ol><li>.+?</li>", "核心结论应使用有序列表")

    def test_novel_keeps_literary_layout(self):
        article = re.search(r"<article\b[^>]*>", self.novel_html).group(0)
        self.assertIn('data-reading-mode=""', article, "小说不应启用紧凑阅读")
        self.assertNotIn('data-reading-mode="compact"', article)
        self.assertNotIn('class="key-points"', self.novel_html, "小说不应出现核心结论块")
        self.assertNotIn('class="chart-toc"', self.novel_html, "小说不应出现图表目录块")
        self.assertIn("<h1", self.novel_html)
        self.assertIn("晴空的叹息", self.novel_html)
        self.assertIn('class="post-summary"', self.novel_html)

    def test_essay_keeps_literary_layout(self):
        article = re.search(r"<article\b[^>]*>", self.essay_html).group(0)
        self.assertIn('data-reading-mode=""', article, "普通随笔不应启用紧凑阅读")
        self.assertNotIn('class="key-points"', self.essay_html)
        self.assertNotIn('class="chart-toc"', self.essay_html)

    def test_bookshelf_card_links_to_work_detail_and_epub(self):
        shelf = build.bookshelf(self.posts, "", works=self.works)
        card = re.search(
            r'<article class="folio" data-book="%s".*?</article>' % re.escape(NOVEL_SLUG), shelf, re.S
        )
        self.assertIsNotNone(card, "书架应包含《晴空的叹息》folio 卡片")
        block = card.group(0)
        self.assertIn('class="folio-detail" href="works/%s.html"' % NOVEL_WORK_ID, block, "书架应提供作品详情入口")
        self.assertIn('class="folio-epub" href="works/%s.epub" download' % NOVEL_WORK_ID, block, "书架应提供 EPUB 下载入口")
        self.assertIn("作品详情", block)
        self.assertIn("下载 EPUB", block)
        self.assertIn("开始阅读", block, "主阅读入口应保留")

    def test_work_page_shows_spoiler_free_summary_and_epub_download(self):
        work = next(item for item in self.works if item["id"] == NOVEL_WORK_ID)
        view = dict(work)
        view["epub"] = f"works/{NOVEL_WORK_ID}.epub"  # 复刻 build_site 自动生成后的视图
        page = library.work_page(view, self.posts, "../")
        self.assertTrue(page, "作品页应能渲染")
        summary = str(work["summary"]).strip()
        article = re.search(r'<article class="work-page".*?</article>', page, re.S).group(0)
        self.assertIn(summary, article, "作品页应显示无剧透梗概")
        self.assertEqual(article.count(summary), 1, "无剧透梗概不应重复出现")
        self.assertIn(FICTION_NOTE, article)
        self.assertIn('class="button button--line work-download" href="../works/%s.epub" download' % NOVEL_WORK_ID, article)
        self.assertIn("下载 EPUB", article)
        self.assertIn('class="work-chapters"', article, "章节目录应保留")
        self.assertIn("章节目录", article)

    def test_english_edition_compact_labels_are_translated(self):
        with language(True):
            edition = build.localized(self.sample)
            self.assertTrue(build.is_compact_reading(edition), "英文版示例文章同样应启用紧凑阅读")
            self.assertIn("Key takeaways", build.key_points_markup(edition))
            self.assertIn("Charts and data notes", build.chart_toc_markup(edition))
            self.assertNotIn("核心结论", build.key_points_markup(edition))
            novel = build.localized(self.novel)
            self.assertFalse(build.is_compact_reading(novel), "英文版小说不应启用紧凑阅读")
            self.assertEqual(build.key_points_markup(novel), "")
            self.assertEqual(build.chart_toc_markup(novel), "")


# ---------------------------------------------------------------------------
# EPUB3 实测
# ---------------------------------------------------------------------------


class EpubReadingTests(unittest.TestCase):
    """真实调用 export_tools.article_epub，核查《晴空的叹息》与示例文章的 EPUB3。"""

    @classmethod
    def setUpClass(cls):
        posts, _ = build.load_posts()
        cls.novel = next(p for p in posts if p.slug == NOVEL_SLUG)
        cls.sample = next(p for p in posts if p.slug == SAMPLE_SLUG)
        cls.novel_bytes = export_tools.article_epub(cls.novel, base=REPO_ROOT)
        cls.sample_bytes = export_tools.article_epub(cls.sample, base=REPO_ROOT)

    def _books(self):
        return (("novel", self.novel, self.novel_bytes), ("sample", self.sample, self.sample_bytes))

    def test_mimetype_is_first_and_stored_for_both_books(self):
        for label, post, data in self._books():
            with self.subTest(book=label):
                self.assertEqual(data[:2], b"PK", "应返回 zip 字节串")
                archive = open_epub(data)
                self.assertIsNone(archive.testzip(), "zip 校验不应有损坏条目")
                names = archive.namelist()
                self.assertEqual(names[0], "mimetype", "mimetype 必须是第一个条目")
                first = archive.infolist()[0]
                self.assertEqual(first.compress_type, zipfile.ZIP_STORED, "mimetype 必须不压缩")
                self.assertEqual(first.extra, b"", "mimetype 不应带 extra 字段")
                self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
                self.assertEqual(
                    names[:6],
                    [
                        "mimetype",
                        "META-INF/container.xml",
                        "OEBPS/package.opf",
                        "OEBPS/nav.xhtml",
                        "OEBPS/content.xhtml",
                        "OEBPS/style.css",
                    ],
                    "EPUB 条目顺序应保持固定结构",
                )
                self.assertEqual(archive.getinfo("OEBPS/content.xhtml").compress_type, zipfile.ZIP_DEFLATED)

    def test_container_xml_points_at_package_opf(self):
        for label, post, data in self._books():
            with self.subTest(book=label):
                archive = open_epub(data)
                container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
                rootfile = container.find(".//c:rootfile", CONTAINER_NS)
                self.assertIsNotNone(rootfile, "container.xml 缺少 rootfile")
                self.assertEqual(rootfile.get("full-path"), "OEBPS/package.opf")
                self.assertEqual(rootfile.get("media-type"), "application/oebps-package+xml")

    def test_package_opf_metadata_manifest_and_spine(self):
        for label, post, data in self._books():
            with self.subTest(book=label):
                archive = open_epub(data)
                package = ElementTree.fromstring(archive.read("OEBPS/package.opf"))
                self.assertEqual(package.tag, "{http://www.idpf.org/2007/opf}package")
                self.assertEqual(package.get("version"), "3.0", "应为 EPUB3")
                self.assertEqual(package.get("unique-identifier"), "pub-id")

                def text_of(tag: str) -> str:
                    node = package.find(f".//dc:{tag}", OPF_NS)
                    self.assertIsNotNone(node, f"package.opf 缺少 dc:{tag}")
                    return (node.text or "").strip()

                self.assertTrue(text_of("identifier").startswith("urn:uuid:"), "dc:identifier 应为 urn:uuid")
                self.assertEqual(text_of("title"), post.title)
                self.assertEqual(text_of("creator"), build.AUTHOR)
                self.assertEqual(text_of("language"), "zh-CN", "中文书的 dc:language 应为 zh-CN")
                self.assertEqual(text_of("date"), post.date_iso)
                self.assertEqual(text_of("description"), post.summary)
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
                for item in items.values():
                    href = item.get("href")
                    self.assertIn(f"OEBPS/{href}", archive.namelist(), f"manifest 里的 {href} 必须真实存在于 zip 中")

                spine = package.findall(".//opf:spine/opf:itemref", OPF_NS)
                self.assertEqual(len(spine), 1)
                self.assertEqual(items[spine[0].get("idref")].get("href"), "content.xhtml")

    def test_content_is_well_formed_xhtml_with_utf8_and_language(self):
        for label, post, data in self._books():
            with self.subTest(book=label):
                archive = open_epub(data)
                raw = archive.read("OEBPS/content.xhtml")
                text = raw.decode("utf-8")  # 严格 UTF-8 解码
                root = ElementTree.fromstring(raw)  # 良构 XML
                self.assertEqual(root.tag, f"{{{XHTML}}}html")
                self.assertEqual(root.get("{http://www.w3.org/XML/1998/namespace}lang"), "zh-CN")
                self.assertEqual(root.get("lang"), "zh-CN")
                self.assertIn('charset="utf-8"', text)
                self.assertIn(f"<title>{post.title}</title>", text)
                self.assertIn('class="book-title"', text)
                self.assertIn('epub:type="bodymatter"', text)
                self.assertIn("晴空" if label == "novel" else "市场观察", text, "中文正文应完整保留")
                self.assertIn(post.summary, text, "摘要应写入 EPUB 标题页")

    def test_nav_toc_matches_content_headings_in_order(self):
        for label, post, data in self._books():
            with self.subTest(book=label):
                archive = open_epub(data)
                nav = archive.read("OEBPS/nav.xhtml").decode("utf-8")
                content = archive.read("OEBPS/content.xhtml").decode("utf-8")
                ElementTree.fromstring(nav.encode("utf-8"))
                links = nav_toc_links(nav)
                self.assertGreaterEqual(len(links), 2, "nav 应包含书名与至少一章")
                self.assertEqual(links[0], ("content.xhtml", post.title), "nav 第一项应是书名并指向 content.xhtml")

                headings = content_h2_headings(content)
                expected = source_h2_headings(post.content)
                self.assertEqual([text for _, text in headings], expected, "content.xhtml 的章节顺序应与原文一致")
                self.assertEqual([text for _, text in links[1:]], expected, "nav 目录顺序应与正文标题一致")
                self.assertEqual(
                    [href for href, _ in links[1:]],
                    [f"content.xhtml#{anchor}" for anchor, _ in headings],
                    "nav 锚点应逐条指向正文标题 id",
                )
                ids = {anchor for anchor, _ in headings}
                self.assertTrue(ids, "正文应有带 id 的章节标题")
                self.assertNotIn("", ids, "章节标题不应缺少锚点 id")
                for anchor, _ in headings:
                    self.assertIn(f'id="{anchor}"', content, f"content.xhtml 缺少锚点 {anchor}")

    def test_novel_chapter_order_is_preserved(self):
        archive = open_epub(self.novel_bytes)
        links = nav_toc_links(archive.read("OEBPS/nav.xhtml").decode("utf-8"))
        titles = [text for _, text in links[1:]]
        expected = ["自序", "第一手札", "第二手札：前生物竞赛生的长信", "第三手札：明德楼的光反应", "附匣：407室的暗反应", "尾声", "后记"]
        self.assertEqual(titles, expected, "《晴空的叹息》EPUB 章节顺序应与正文一致")

    def test_sample_chapter_order_is_preserved(self):
        archive = open_epub(self.sample_bytes)
        links = nav_toc_links(archive.read("OEBPS/nav.xhtml").decode("utf-8"))
        titles = [text for _, text in links[1:]]
        expected = ["本期看点", "市场快照", "策略回测示例", "上期判断复盘", "数据快照说明", "风险与说明"]
        self.assertEqual(titles, expected, "示例文章 EPUB 章节顺序应与正文一致")

    def test_novel_epub_packages_illustration(self):
        archive = open_epub(self.novel_bytes)
        names = archive.namelist()
        package = ElementTree.fromstring(archive.read("OEBPS/package.opf"))
        images = package_image_items(package)
        self.assertGreaterEqual(len(images), 1, "小说 EPUB 应打包正文插图")
        expected = re.findall(r"!\[[^\]]*\]\((images/[^)\s]+)\)", self.novel.content)
        self.assertTrue(expected, "小说正文应至少有一张本地插图")
        content = archive.read("OEBPS/content.xhtml").decode("utf-8")
        for rel in expected:
            self.assertIn(f"OEBPS/{rel}", names, f"正文插图 {rel} 应作为独立条目打包")
            self.assertIn(f'src="{rel}"', content, f"content.xhtml 应引用 {rel}")
        for item in images:
            href = item.get("href") or ""
            self.assertTrue(href.startswith("images/"), f"图片应放在 OEBPS/images/ 下：{href}")
            self.assertIn(f"OEBPS/{href}", names)
            blob = archive.read(f"OEBPS/{href}")
            self.assertGreater(len(blob), 1000, f"图片 {href} 不应为空")
            if href.lower().endswith((".jpg", ".jpeg")):
                self.assertEqual(item.get("media-type"), "image/jpeg")
                self.assertEqual(blob[:3], b"\xff\xd8\xff", "JPEG 应保留原始字节")
            elif href.lower().endswith(".png"):
                self.assertEqual(item.get("media-type"), "image/png")
                self.assertEqual(blob[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn("讲台逆光", "".join(names), "小说正文插图（讲台逆光）应进入 EPUB")

    def test_sample_epub_keeps_charts_sources_and_demo_disclaimer(self):
        archive = open_epub(self.sample_bytes)
        content = archive.read("OEBPS/content.xhtml").decode("utf-8")
        self.assertGreaterEqual(content.count('class="chart-figure"'), 2, "示例文章的图表应保留为 chart-figure")
        self.assertGreaterEqual(content.count("<svg"), 2, "示例文章的图表 SVG 应保留")
        for marker in ("backtest-report", "review-card", "data-snapshot", 'class="sources"'):
            self.assertIn(marker, content, f"示例文章 EPUB 应保留 {marker} 研究块/来源")
        self.assertIn("合成演示", content, "合成数据声明应保留")
        self.assertIn("不构成投资建议", content, "不构成投资建议声明应保留")
        self.assertIn("示例数据说明", content, "来源卡片应保留")

    def test_formula_post_keeps_tex_source_and_chinese_encoding(self):
        post = build.post_from_payload(
            {
                "title": "公式与编码核查",
                "title_en": "",
                "summary": "行内与块级公式均应保留 TeX 源码。",
                "summary_en": "",
                "content": "行内公式 $E=mc^2$，块级公式如下：\n\n$$\n\\left( a + b \\right)^2 = a^2 + 2ab + b^2\n$$\n\n## 公式小节\n\n中文正文与标点：，。！\n",
                "content_en": "",
                "slug": "v42-formula-check",
                "date": "2027-01-02",
                "section": "economics",
                "tags": ["示例"],
                "cover": "",
                "draft": False,
                "as_of": "",
                "series": "",
                "series_order": 0,
                "sources": [],
            }
        )
        data = export_tools.article_epub(post, base=REPO_ROOT)
        archive = open_epub(data)
        content = archive.read("OEBPS/content.xhtml").decode("utf-8")
        ElementTree.fromstring(content.encode("utf-8"))
        self.assertIn('class="formula"', content, "行内公式应保留 formula 标记")
        self.assertIn("formula-block", content, "块级公式应保留 formula-block 标记")
        self.assertIn("E=mc^2", content, "行内公式 TeX 源码应原样保留")
        self.assertIn("\\left( a + b \\right)^2 = a^2 + 2ab + b^2", content, "块级公式 TeX 源码应原样保留")
        self.assertIn("中文正文与标点：，。！", content, "中文与全角标点应按 UTF-8 原样保留")
        self.assertIn('xml:lang="zh-CN"', content)
        self.assertIn('lang="zh-CN"', content)
        self.assertIn('charset="utf-8"', content)
        package = ElementTree.fromstring(archive.read("OEBPS/package.opf"))
        self.assertEqual(package.find(".//dc:language", OPF_NS).text, "zh-CN")
        self.assertEqual([text for _, text in nav_toc_links(archive.read("OEBPS/nav.xhtml").decode("utf-8"))][1:], ["公式小节"])

    def test_epub_identifier_is_stable_for_the_same_article(self):
        first = ElementTree.fromstring(open_epub(self.novel_bytes).read("OEBPS/package.opf"))
        second = ElementTree.fromstring(open_epub(export_tools.article_epub(self.novel, base=REPO_ROOT)).read("OEBPS/package.opf"))
        self.assertEqual(
            first.find(".//dc:identifier", OPF_NS).text,
            second.find(".//dc:identifier", OPF_NS).text,
            "同一篇文章重复导出应得到相同的 urn:uuid，阅读器才能更新而不是新增一本",
        )


# ---------------------------------------------------------------------------
# dist 条件断言（构建后才有；不运行 build.py）
# ---------------------------------------------------------------------------


class DistReadingTests(unittest.TestCase):
    """dist 存在时核对真实构建产物；不存在则整类 skip（CI 在 build 之前跑测试）。"""

    @classmethod
    def setUpClass(cls):
        if not DIST_DIR.is_dir():
            raise unittest.SkipTest("dist 尚未构建（先运行 python build.py），跳过 dist 断言")
        cls.works = library.load_works(REPO_ROOT)
        cls.novel_work = next(work for work in cls.works if work["id"] == NOVEL_WORK_ID)
        cls.summary = str(cls.novel_work["summary"]).strip()

    def _read(self, relative: str) -> str:
        path = DIST_DIR / relative
        self.assertTrue(path.is_file(), f"dist 缺少 {relative}（需要重新构建）")
        return read(path)

    def test_bookshelf_novel_card_has_work_detail_and_epub_entries(self):
        html = self._read("bookshelf.html")
        card = re.search(
            r'<article class="folio" data-book="%s".*?</article>' % re.escape(NOVEL_SLUG), html, re.S
        )
        self.assertIsNotNone(card, "dist/bookshelf.html 应包含《晴空的叹息》folio 卡片")
        block = card.group(0)
        self.assertIn('class="folio-detail" href="works/%s.html"' % NOVEL_WORK_ID, block)
        self.assertIn('class="folio-epub" href="works/%s.epub" download' % NOVEL_WORK_ID, block)
        self.assertIn("作品详情", block)
        self.assertIn("下载 EPUB", block)
        self.assertIn('class="folio-open"', block)
        for href in ("works/%s.html" % NOVEL_WORK_ID, "works/%s.epub" % NOVEL_WORK_ID):
            self.assertTrue((DIST_DIR / href).is_file(), f"书架链接 {href} 应指向真实产物")
        # 其它书卡不误挂《晴空的叹息》的入口。
        for other in re.findall(r'<article class="folio" data-book="([^"]+)"', html):
            if other != NOVEL_SLUG:
                self.assertNotIn("works/%s.epub" % NOVEL_WORK_ID, html)

    def test_work_page_shows_spoiler_free_summary_and_epub_link(self):
        html = self._read(f"works/{NOVEL_WORK_ID}.html")
        article = re.search(r'<article class="work-page".*?</article>', html, re.S)
        self.assertIsNotNone(article, "作品页应输出 work-page")
        block = article.group(0)
        self.assertIn(self.summary, block, "作品页应显示无剧透梗概")
        self.assertEqual(block.count(self.summary), 1, "无剧透梗概不应重复出现")
        self.assertIn(FICTION_NOTE, block)
        self.assertIn(
            'class="button button--line work-download" href="../works/%s.epub" download' % NOVEL_WORK_ID,
            block,
            "作品页应提供 EPUB 下载入口",
        )
        self.assertIn("下载 EPUB", block)
        self.assertIn('class="work-chapters"', block)
        target = (DIST_DIR / "works" / f"{NOVEL_WORK_ID}.html").parent / f"../works/{NOVEL_WORK_ID}.epub"
        self.assertTrue(target.resolve().is_file(), "作品页的 EPUB 相对链接应能解析到真实文件")

    def test_novel_epub_in_dist_is_a_valid_epub(self):
        path = DIST_DIR / "works" / f"{NOVEL_WORK_ID}.epub"
        self.assertTrue(path.is_file(), "dist 应自动生成 works/<id>.epub")
        data = path.read_bytes()
        archive = open_epub(data)
        self.assertIsNone(archive.testzip(), "dist EPUB 不应有损坏条目")
        names = archive.namelist()
        self.assertEqual(names[0], "mimetype")
        self.assertEqual(archive.infolist()[0].compress_type, zipfile.ZIP_STORED)
        self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
        for required in ("META-INF/container.xml", "OEBPS/package.opf", "OEBPS/nav.xhtml", "OEBPS/content.xhtml", "OEBPS/style.css"):
            self.assertIn(required, names)
        content = archive.read("OEBPS/content.xhtml").decode("utf-8")
        ElementTree.fromstring(content.encode("utf-8"))
        self.assertIn("晴空的叹息", content)
        links = nav_toc_links(archive.read("OEBPS/nav.xhtml").decode("utf-8"))
        self.assertEqual(links[0], ("content.xhtml", NOVEL_TITLE))
        self.assertEqual(len(links) - 1, 7, "小说 EPUB 应有 7 章目录")
        package = ElementTree.fromstring(archive.read("OEBPS/package.opf"))
        self.assertGreaterEqual(len(package_image_items(package)), 1, "小说 EPUB 应包含正文插图")
        self.assertEqual(package.find(".//dc:language", OPF_NS).text, "zh-CN")

    def test_sample_post_has_compact_reading_marker_and_blocks(self):
        html = self._read(f"posts/{SAMPLE_SLUG}.html")
        article = re.search(r"<article\b[^>]*>", html).group(0)
        self.assertIn('data-reading-mode="compact"', article, "示例文章应启用紧凑阅读")
        self.assertIn('class="key-points"', html, "示例文章应渲染核心结论")
        self.assertIn('class="chart-toc"', html, "示例文章应渲染图表目录/口径")
        self.assertIn("核心结论", html)
        self.assertIn("图表与数据口径", html)
        self.assertLess(html.index('class="post-summary"'), html.index('class="key-points"'))
        self.assertLess(html.index('class="key-points"'), html.index('class="reader-actions"'))
        self.assertLess(html.index('class="chart-toc"'), html.index('class="prose"'))
        self.assertIn("权益与利率（双轴示意）", html[html.index('class="chart-toc"'):html.index('class="prose"')])

    def test_novel_post_keeps_literary_layout_in_dist(self):
        html = self._read(f"posts/{NOVEL_SLUG}.html")
        article = re.search(r"<article\b[^>]*>", html).group(0)
        self.assertIn('data-reading-mode=""', article, "小说不应启用紧凑阅读")
        self.assertNotIn('class="key-points"', html)
        self.assertNotIn('class="chart-toc"', html)
        self.assertIn("晴空的叹息", html)

    def test_english_pages_epub_links_resolve(self):
        """英文书架与英文作品页的 EPUB 入口也应指向真实文件（EPUB 只发布在 /works/ 下）。"""

        bookshelf = DIST_DIR / "en" / "bookshelf.html"
        self.assertTrue(bookshelf.is_file(), "dist 应生成英文书架 en/bookshelf.html")
        html = read(bookshelf)
        card = re.search(
            r'<article class="folio" data-book="%s".*?</article>' % re.escape(NOVEL_SLUG), html, re.S
        )
        self.assertIsNotNone(card, "英文书架应包含《晴空的叹息》卡片")
        href = re.search(r'class="folio-epub" href="([^"]+)"', card.group(0))
        self.assertIsNotNone(href, "英文书架应提供 EPUB 下载入口")
        target = (bookshelf.parent / href.group(1)).resolve()
        self.assertTrue(target.is_file(), f"英文书架 EPUB 链接 {href.group(1)} 解析到 {target}，但文件不存在")
        self.assertEqual(target.name, f"{NOVEL_WORK_ID}.epub")

        work_page = DIST_DIR / "en" / "works" / f"{NOVEL_WORK_ID}.html"
        self.assertTrue(work_page.is_file(), "dist 应生成英文作品页")
        download = re.search(r'class="button button--line work-download" href="([^"]+)"', read(work_page))
        self.assertIsNotNone(download, "英文作品页应提供 EPUB 下载入口")
        target = (work_page.parent / download.group(1)).resolve()
        self.assertTrue(target.is_file(), f"英文作品页 EPUB 链接 {download.group(1)} 解析到 {target}，但文件不存在")


if __name__ == "__main__":
    unittest.main()
