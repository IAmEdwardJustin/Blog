"""V4.0 书房模块的单元测试：library.py、works.json 与 static/library.{js,css} 的静态契约。

只读参考 build.markdown_to_html（不调用 build_site、不写 dist/posts），
所有临时文件都落在 tempfile 目录，不访问网络与真实私稿。
"""

import json
import re
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
import library

from tests.support import REPO_ROOT, TempDirMixin


def make_post(slug="demo", title="示例文章", content="", *, draft=False, fallback=False, tags=None):
    """最小 Post 替身：library 只读 slug / title / content / draft / fallback / tags。"""

    return SimpleNamespace(
        slug=slug,
        title=title,
        content=content,
        draft=draft,
        fallback=fallback,
        tags=list(tags or []),
    )


class _TextExtractor(HTMLParser):
    """把 build 渲染出的 h2 内部 HTML 还原成纯文本（正确处理属性里的 > 与实体）。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(markup):
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    return re.sub(r"\s+", " ", "".join(parser.parts)).strip()


def build_h2(content):
    """用真实的 build.markdown_to_html 取得 h2 的 (锚点, 标题) 列表（只读）。

    注意：build.markdown_to_html 返回的 toc 片段只截取到第一个 </ul>，遇到
    嵌套的三级标题会提前结束，所以这里从 body 的 <h2> 取标题，而不是从 toc 取。
    """

    body, _ = build.markdown_to_html(content, "")
    pairs = re.findall(r'<h2\b[^>]*\bid="([^"]+)"[^>]*>(.*?)</h2>', body, re.S)
    return [(anchor, plain_text(inner)) for anchor, inner in pairs]


# 覆盖中文、重复标题、三级/四级标题占号、行内强调、链接、自定义 id、代码块、
# Setext、引用/列表里的标题、smarty 标点、公式（含 * _ < >）、Emoji、空标题。
ANCHOR_CASES = [
    "## 第一章 起点\n\n正文\n\n## 第二章 归途\n",
    "## 第一章 起点\n\n## 第一章 起点\n\n### 小节\n\n## Hello, World! (v2)\n",
    "## 重复\n\n### 三级标题\n\n## 重复\n\n#### 四级\n\n## 重复\n",
    "## 带 *强调* 和 `code` 的标题\n\n## 带 [链接](https://example.com) 的标题\n",
    "## C++ & Rust\n\n## 1.2 数字与标点：A/B 测试\n\n## Café déjà vu — naïve\n",
    "## 标题 {#custom-id}\n\n## 标题 {#自定义}\n",
    "Setext 二级标题\n---\n\n正文\n\n```\n## 代码块里的不是标题\n```\n\n"
    "> ## 引用里的二级\n\n- ## 列表里的二级\n",
    '## "引号" 与 -- 破折号 和 ... 省略\n\n## It\'s a test\n',
    "## 公式 $x^2$ 与 $a * b * c$\n\n## $a _b_ c$\n\n## $a<b$ 与 $c>d$\n",
    "## $\\frac{a}{b}$ 与 $\\sqrt{x}$\n\n## 价格 $5 和 $6 元\n\n## \\(a^2\\) 行内\n",
    "## Emoji 🚀 与全角（括号）\n\n## 结尾 ##\n",
    '## 标题 <b>粗</b> 与 <span title="a>b">提示</span>\n\n## a < b > c\n\n## 实体 &lt;b&gt; 字面\n',
    "## \n\n## 正文\n\n## \n",
    "## 标题 <img src=x onerror=alert(1)>\n",
]


class LoadWorksTests(TempDirMixin, unittest.TestCase):
    def write_works(self, text):
        path = self.path("works.json")
        path.write_text(text, encoding="utf-8")
        return self.tmp

    def test_missing_file_returns_empty_list(self):
        self.assertEqual(library.load_works(self.tmp), [], "works.json 不存在时应返回空列表")

    def test_empty_and_whitespace_file_returns_empty_list(self):
        for text in ("", "   \n\t\n", "\ufeff\n"):
            with self.subTest(text=repr(text)):
                base = self.write_works(text)
                self.assertEqual(library.load_works(base), [], "空文件或只有空白应视为没有作品")

    def test_example_shape_returns_empty_list(self):
        base = self.write_works('{"works": []}')
        self.assertEqual(library.load_works(base), [], '{"works": []} 是合法的空清单')

    def test_valid_works_are_returned_in_order(self):
        payload = {
            "works": [
                {
                    "id": "chang-ye",
                    "title": "长夜",
                    "title_en": "The Long Night",
                    "subtitle": "一部关于归途的长篇小说",
                    "description": "写在冬夜里的故事。",
                    "post": "chang-ye",
                    "epub": "static/works/chang-ye.epub",
                    "cover": "static/works/chang-ye.jpg",
                    "kind": "novel",
                    "status": "连载",
                },
                {"id": "essays", "title": "灯下随笔", "post": "essays", "kind": "essays", "status": "完结"},
            ]
        }
        base = self.write_works(json.dumps(payload, ensure_ascii=False))
        works = library.load_works(base)
        self.assertEqual(works, payload["works"], "应原样返回作品条目并保持顺序")
        self.assertEqual([work["id"] for work in works], ["chang-ye", "essays"])

    def test_bom_and_crlf_are_tolerated(self):
        text = "\ufeff{\r\n  \"works\": [{\"id\": \"a\", \"title\": \"甲\"}]\r\n}\r\n"
        base = self.write_works(text)
        self.assertEqual(library.load_works(base), [{"id": "a", "title": "甲"}], "带 BOM 与 CRLF 的文件也应能解析")

    def test_invalid_json_raises_value_error(self):
        for text in ("{", '{"works": [}', "not json"):
            with self.subTest(text=text):
                base = self.write_works(text)
                with self.assertRaises(ValueError) as caught:
                    library.load_works(base)
                self.assertIn("JSON", str(caught.exception), "错误消息应说明是 JSON 解析失败")

    def test_top_level_must_be_object(self):
        for text in ("[]", '"works"', "null", "42"):
            with self.subTest(text=text):
                base = self.write_works(text)
                with self.assertRaises(ValueError):
                    library.load_works(base)

    def test_works_must_be_list(self):
        for text in ('{"works": {}}', '{"works": "a"}', '{"works": null}'):
            with self.subTest(text=text):
                base = self.write_works(text)
                with self.assertRaises(ValueError):
                    library.load_works(base)

    def test_entries_must_be_objects_with_id_and_title(self):
        bad_payloads = [
            {"works": ["x"]},
            {"works": [{"title": "没有 id"}]},
            {"works": [{"id": "only-id"}]},
            {"works": [{"id": "  ", "title": "空 id"}]},
            {"works": [{"id": "x", "title": "  "}]},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                base = self.write_works(json.dumps(payload, ensure_ascii=False))
                with self.assertRaises(ValueError):
                    library.load_works(base)

    def test_duplicate_ids_are_rejected(self):
        payload = {"works": [{"id": "same", "title": "甲"}, {"id": "same", "title": "乙"}]}
        base = self.write_works(json.dumps(payload, ensure_ascii=False))
        with self.assertRaises(ValueError) as caught:
            library.load_works(base)
        self.assertIn("same", str(caught.exception), "重复 id 的错误消息应指出是哪个 id")

    def test_returned_entries_are_copies(self):
        base = self.write_works('{"works": [{"id": "a", "title": "甲"}]}')
        first = library.load_works(base)
        first[0]["title"] = "被调用方改掉了"
        first.append({"id": "extra", "title": "多出来的"})
        second = library.load_works(base)
        self.assertEqual(second, [{"id": "a", "title": "甲"}], "修改返回值不应影响下一次读取")

    def test_repository_works_file_is_valid(self):
        works = library.load_works(REPO_ROOT)
        self.assertIsInstance(works, list, "仓库根目录的 works.json 应能正常加载")


class ChaptersTests(unittest.TestCase):
    def test_plain_chinese_headings_use_markdown_toc_ids(self):
        post = make_post(content="## 第一章 起点\n\n正文。\n\n## 第二章 归途\n\n正文。\n")
        self.assertEqual(
            library.chapters_of(post),
            [
                {"id": "_1", "title": "第一章 起点", "anchor": "_1"},
                {"id": "_2", "title": "第二章 归途", "anchor": "_2"},
            ],
            "纯中文标题按 build 的 toc 规则得到 _1、_2 锚点",
        )

    def test_mixed_ascii_and_punctuation(self):
        content = "## Hello, World! (v2)\n\n## 1.2 数字与标点：A/B 测试\n"
        chapters = library.chapters_of(make_post(content=content))
        self.assertEqual([c["id"] for c in chapters], ["hello-world-v2", "12-ab"])
        self.assertEqual([c["title"] for c in chapters], ["Hello, World! (v2)", "1.2 数字与标点：A/B 测试"])
        for chapter in chapters:
            self.assertEqual(chapter["id"], chapter["anchor"], "id 与 anchor 应相同")

    def test_duplicate_headings_and_deeper_headings_consume_ids(self):
        content = "## 重复\n\n### 三级标题\n\n## 重复\n\n#### 四级\n\n## 重复\n"
        chapters = library.chapters_of(make_post(content=content))
        self.assertEqual([c["anchor"] for c in chapters], ["_1", "_3", "_5"], "重复标题按 toc 的 _N 规则顺延")
        self.assertEqual([c["title"] for c in chapters], ["重复", "重复", "重复"], "三级及以下标题不进入章节列表")

    def test_code_fence_is_ignored_and_setext_blockquote_list_are_included(self):
        content = (
            "Setext 二级标题\n---\n\n正文\n\n```\n## 代码块里的不是标题\n```\n\n"
            "> ## 引用里的二级\n\n- ## 列表里的二级\n"
        )
        chapters = library.chapters_of(make_post(content=content))
        self.assertEqual(
            [(c["anchor"], c["title"]) for c in chapters],
            [("setext", "Setext 二级标题"), ("_1", "引用里的二级"), ("_2", "列表里的二级")],
            "代码块里的 ## 不算标题；Setext、引用与列表里的二级标题与 build 一致",
        )

    def test_attr_list_custom_id_wins(self):
        chapters = library.chapters_of(make_post(content="## 标题 {#custom-id}\n"))
        self.assertEqual(chapters, [{"id": "custom-id", "title": "标题", "anchor": "custom-id"}])

    def test_inline_markup_becomes_plain_title(self):
        chapters = library.chapters_of(make_post(content="## 带 *强调* 和 `code` 的标题\n"))
        self.assertEqual(chapters, [{"id": "code", "title": "带 强调 和 code 的标题", "anchor": "code"}])

    def test_empty_heading_is_skipped_without_breaking_anchor_alignment(self):
        chapters = library.chapters_of(make_post(content="## \n\n## 正文\n"))
        self.assertEqual(chapters, [{"id": "_2", "title": "正文", "anchor": "_2"}], "空标题不展示，但后续锚点仍按 build 的序号")

    def test_no_second_level_headings_returns_empty(self):
        for content in ("", "   \n", "只有正文。", "### 只有三级标题\n", "```\n## 代码块\n```\n"):
            with self.subTest(content=content):
                self.assertEqual(library.chapters_of(make_post(content=content)), [])

    def test_missing_or_non_string_content_is_tolerated(self):
        self.assertEqual(library.chapters_of(SimpleNamespace(slug="x")), [], "没有 content 属性时返回空列表")
        self.assertEqual(library.chapters_of({"content": None}), [], "content 为 None 时返回空列表")
        self.assertEqual(library.chapters_of(None), [], "post 为 None 时返回空列表")

    def test_accepts_mapping_and_alternate_field(self):
        self.assertEqual(library.chapters_of({"content": "## Hello\n"})[0]["id"], "hello", "应兼容 dict 形式的文章")
        post = SimpleNamespace(content="## 中文\n", content_en="## English Chapter\n")
        self.assertEqual(library.chapters_of(post)[0]["anchor"], "_1")
        self.assertEqual(library.chapters_of(post, field="content_en")[0]["anchor"], "english-chapter", "field 可指向 content_en")

    def test_anchors_and_titles_match_build_markdown_to_html(self):
        for index, content in enumerate(ANCHOR_CASES):
            with self.subTest(case=index, content=content[:36]):
                pairs = build_h2(content)
                ids = [anchor for anchor, _ in pairs]
                expected = [(anchor, title) for anchor, title in pairs if title]
                chapters = library.chapters_of(make_post(content=content))
                self.assertEqual(
                    [(c["anchor"], c["title"]) for c in chapters],
                    expected,
                    "章节锚点与标题必须与 build.markdown_to_html 的 h2 id / toc 文本一致",
                )
                self.assertEqual([c["id"] for c in chapters], [c["anchor"] for c in chapters])
                # 每个章节锚点都必须是 build 渲染出的 h2 id。
                for chapter in chapters:
                    self.assertIn(chapter["anchor"], ids)


CHAPTER_CONTENT = (
    "## 第一章 起点\n\n正文。\n\n"
    "## 第二章 归途\n\n正文。\n\n"
    "### 附录\n\n小节。\n\n"
    "## 第三章 尾声\n\n正文。\n"
)


def full_work(**overrides):
    work = {
        "id": "chang-ye",
        "title": "长夜",
        "title_en": "The Long Night",
        "subtitle": "一部关于归途的长篇小说",
        "description": "写在冬夜里的故事。",
        "post": "chang-ye",
        "kind": "novel",
        "status": "连载",
        "epub": "static/works/chang-ye.epub",
        "cover": "static/works/chang-ye.jpg",
    }
    work.update(overrides)
    return work


class WorkPageTests(unittest.TestCase):
    def setUp(self):
        self.post = make_post(slug="chang-ye", title="长夜", content=CHAPTER_CONTENT)
        self.html = library.work_page(full_work(), [self.post])

    def test_renders_article_shell_and_metadata(self):
        out = self.html
        self.assertTrue(out.startswith('<article class="work-page" data-work="chang-ye">'), "应以作品页 article 开头")
        self.assertTrue(out.rstrip().endswith("</article>"), "应以 </article> 结束")
        self.assertIn('<h1 class="work-title" lang="zh-CN">长夜</h1>', out)
        self.assertIn('<p class="work-title-en" lang="en">The Long Night</p>', out)
        self.assertIn('<p class="work-subtitle">一部关于归途的长篇小说</p>', out)
        self.assertIn('<p class="work-description">写在冬夜里的故事。</p>', out)
        self.assertIn("作者：<strong>Edward</strong>", out, "未提供 author 时署名默认 Edward")
        self.assertIn("<dt>体裁</dt><dd>长篇小说</dd>", out)
        self.assertIn("<dt>状态</dt><dd>连载</dd>", out)
        self.assertIn("<dt>章节</dt><dd>3 章</dd>", out)
        self.assertIn("共 3 章 · 按原文顺序", out)

    def test_chapters_link_to_post_anchors_in_order(self):
        out = self.html
        self.assertIn('href="posts/chang-ye.html#_1"', out)
        self.assertIn('href="posts/chang-ye.html#_2"', out)
        self.assertIn('href="posts/chang-ye.html#_4"', out)
        self.assertNotIn('href="posts/chang-ye.html#_3"', out, "三级标题不进入章节链接")
        self.assertNotIn("附录", out, "三级标题的文字不应出现在章节列表里")
        positions = [out.index('href="posts/chang-ye.html#_%s"' % anchor) for anchor in ("1", "2", "4")]
        self.assertEqual(positions, sorted(positions), "章节顺序应与原文一致")
        for number, title in (("01", "第一章 起点"), ("02", "第二章 归途"), ("03", "第三章 尾声")):
            self.assertIn(f'<span class="work-chapter-no" aria-hidden="true">{number}</span>', out)
            self.assertIn(f'<span class="work-chapter-title">{title}</span>', out)
        self.assertEqual(out.count('class="work-chapter-link"'), 3)

    def test_start_and_resume_links(self):
        self.assertIn('class="button button--ink work-start" href="posts/chang-ye.html"', self.html)
        self.assertIn('href="posts/chang-ye.html#resume" data-work-resume>续读 →</a>', self.html)

    def test_progress_hook_attributes(self):
        out = self.html
        self.assertIn("data-work-progress", out)
        self.assertIn('data-work-post="chang-ye"', out)
        self.assertIn('data-work-lang="zh-CN"', out)
        self.assertIn("data-work-progress-label", out)
        self.assertIn("data-work-progress-fill", out)
        self.assertRegex(out, r'<p class="work-progress"[^>]*data-work-progress[^>]*hidden>', "续读钩子默认 hidden，由 library.js 填充后显示")

    def test_fallback_post_uses_en_progress_language(self):
        post = make_post(slug="chang-ye", title="长夜", content=CHAPTER_CONTENT, fallback=True)
        out = library.work_page(full_work(), [post])
        self.assertIn('data-work-lang="en"', out, "英文原文（fallback）文章的进度键语言段是 en")

    def test_root_prefix_is_applied_to_every_link_and_asset(self):
        out = library.work_page(full_work(), [self.post], "../")
        self.assertIn('href="../posts/chang-ye.html#_1"', out)
        self.assertIn('href="../posts/chang-ye.html"', out)
        self.assertIn('href="../posts/chang-ye.html#resume"', out)
        self.assertIn('href="../static/works/chang-ye.epub" download', out)
        self.assertIn('src="../static/works/chang-ye.jpg"', out)

    def test_epub_download_only_rendered_when_present(self):
        self.assertIn('<a class="button button--line work-download" href="static/works/chang-ye.epub" download>下载 EPUB</a>', self.html)
        for value in (None, "", "   "):
            with self.subTest(epub=value):
                out = library.work_page(full_work(epub=value), [self.post])
                self.assertNotIn("download", out, "没有 epub 时不应出现 download 属性")
                self.assertNotIn("EPUB", out, "没有 epub 时不应出现 EPUB 下载入口")

    def test_unsafe_epub_values_are_not_rendered(self):
        for value in (
            "javascript:alert(1)",
            "data:text/html;base64,PHNjcmlwdD4=",
            "vbscript:msgbox(1)",
            "//evil.example/a.epub",
            "../secret.epub",
            "static/../../secret.epub",
        ):
            with self.subTest(epub=value):
                out = library.work_page(full_work(epub=value), [self.post])
                self.assertNotIn("download", out, "不安全的 epub 地址不应渲染下载入口")
                self.assertNotIn("javascript:", out)
                self.assertNotIn("evil.example", out)
                self.assertNotIn("secret", out)

    def test_https_epub_is_kept_verbatim(self):
        out = library.work_page(full_work(epub="https://example.com/chang-ye.epub"), [self.post])
        self.assertIn('href="https://example.com/chang-ye.epub" download', out)

    def test_post_cover_is_used_when_work_cover_is_missing(self):
        post = make_post(slug="chang-ye", title="长夜", content=CHAPTER_CONTENT)
        post.cover = "images/chang-ye-cover.jpg"
        out = library.work_page(full_work(cover=None), [post], "../")
        self.assertIn('src="../static/images/chang-ye-cover.jpg"', out)
        explicit = library.work_page(full_work(cover="static/works/custom.jpg"), [post], "../")
        self.assertIn('src="../static/works/custom.jpg"', explicit)
        self.assertNotIn("images/chang-ye-cover.jpg", explicit)
    def test_cover_rendering_and_safety(self):
        self.assertIn('<figure class="work-cover"><img src="static/works/chang-ye.jpg" alt="" loading="lazy" decoding="async"></figure>', self.html)
        for value in (None, "", "javascript:alert(1)", "data:image/svg+xml,<svg/>", "//evil.example/c.jpg"):
            with self.subTest(cover=value):
                out = library.work_page(full_work(cover=value), [self.post])
                self.assertNotIn("work-cover", out, "没有可用封面时不渲染封面块")
                self.assertNotIn("javascript:", out)
                self.assertNotIn("evil.example", out)

    def test_draft_main_post_is_not_rendered(self):
        draft = make_post(slug="chang-ye", title="长夜", content=CHAPTER_CONTENT, draft=True)
        self.assertEqual(library.work_page(full_work(), [draft]), "", "主文章是草稿时作品页不渲染")
        visible = make_post(slug="other", title="另一篇", content="## 章\n")
        self.assertEqual(library.work_page(full_work(), [draft, visible]), "", "只匹配 work['post'] 指定的主文章")
        self.assertEqual(library.work_page(full_work(), []), "", "没有文章时返回空串")
        self.assertEqual(library.work_page(full_work(post="missing"), [self.post]), "", "主文章不存在时返回空串")

    def test_invalid_work_dict_returns_empty(self):
        for work in (
            None,
            "chang-ye",
            {},
            full_work(id=""),
            full_work(title="  "),
            full_work(post=""),
        ):
            with self.subTest(work=work):
                self.assertEqual(library.work_page(work, [self.post]), "")

    def test_dynamic_text_and_attributes_are_escaped(self):
        evil_post = make_post(slug="evil", content="## A & B < C\n\n正文\n")
        evil_work = {
            "id": 'x" onmouseover="alert(1)',
            "title": "<script>alert('t')</script>",
            "title_en": 'A & "B" <i>',
            "subtitle": "<b>副题</b>",
            "description": '5 < 6 & "quoted"',
            "author": "<em>某人</em>",
            "post": "evil",
            "kind": "essays",
            "status": "<u>连载</u>",
            "epub": "static/works/a.epub",
        }
        out = library.work_page(evil_work, [evil_post])
        self.assertNotIn("<script", out, "作品字段里的脚本标签必须被转义")
        self.assertNotIn("<em>", out)
        self.assertNotIn("<b>", out)
        self.assertNotIn("<u>", out)
        self.assertNotIn("<i>", out)
        self.assertIn("&lt;script&gt;alert(&#x27;t&#x27;)&lt;/script&gt;", out)
        self.assertIn('data-work="x&quot; onmouseover=&quot;alert(1)"', out)
        self.assertNotIn('data-work="x" onmouseover="', out, "id 中的引号不能逃出属性")
        self.assertIn("A &amp; &quot;B&quot; &lt;i&gt;", out)
        self.assertIn("&lt;b&gt;副题&lt;/b&gt;", out)
        self.assertIn("5 &lt; 6 &amp; &quot;quoted&quot;", out)
        self.assertIn("&lt;em&gt;某人&lt;/em&gt;", out)
        self.assertIn("&lt;u&gt;连载&lt;/u&gt;", out)
        self.assertIn('<span class="work-chapter-title">A &amp; B &lt; C</span>', out, "章节标题也要转义")
        self.assertIn('data-chapter-anchor="a-b-c"', out)
        self.assertNotIn("onmouseover=\"alert", out)

    def test_raw_html_in_heading_is_stripped_from_title(self):
        post = make_post(slug="raw", content="## 标题 <img src=x onerror=alert(1)>\n\n正文\n")
        out = library.work_page(full_work(id="raw", post="raw", epub=None, cover=None), [post])
        self.assertNotIn("onerror", out)
        self.assertNotIn("<img", out)
        self.assertIn('<span class="work-chapter-title">标题</span>', out)

    def test_no_inline_scripts_or_event_handlers(self):
        self.assertNotIn("<script", self.html)
        self.assertNotIn("javascript:", self.html)
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", self.html), "输出不应包含内联事件属性")

    def test_work_without_chapters_has_empty_notice(self):
        post = make_post(slug="plain", content="只有正文，没有二级标题。\n")
        work = {"id": "plain", "title": "无章节", "post": "plain", "kind": "essays", "status": "完结"}
        out = library.work_page(work, [post])
        self.assertIn("这部作品还没有可列出的章节。", out)
        self.assertNotIn("work-chapter-link", out)
        self.assertNotIn("章节</dt>", out, "没有章节时不显示章节数量一栏")
        self.assertNotIn("work-title-en", out)
        self.assertNotIn("work-subtitle", out)
        self.assertNotIn("work-description", out)
        self.assertIn("作者：<strong>Edward</strong>", out)

    def test_unknown_kind_is_omitted_but_status_still_shown(self):
        out = library.work_page(full_work(kind="poetry"), [self.post])
        self.assertNotIn("体裁", out)
        self.assertNotIn("<dt>体裁</dt>", out)
        self.assertIn("<dt>状态</dt><dd>连载</dd>", out)

    def test_posts_may_be_dicts(self):
        post = {"slug": "chang-ye", "draft": False, "content": "## 唯一一章\n\n正文\n"}
        out = library.work_page(full_work(epub=None, cover=None), [post])
        self.assertIn('href="posts/chang-ye.html#_1"', out)
        self.assertIn('<span class="work-chapter-title">唯一一章</span>', out)


class WorkPageEnglishTests(unittest.TestCase):
    """V4.2：作品页英文标签（lang="en" / languages.en() 上下文）。"""

    def setUp(self):
        self.post = make_post(slug="chang-ye", title="长夜", content=CHAPTER_CONTENT)
        self.work = full_work()

    def test_english_labels_and_buttons(self):
        out = library.work_page(self.work, [self.post], lang="en")
        self.assertIn('<h1 class="work-title" lang="en">The Long Night</h1>', out)
        self.assertNotIn("work-title-en", out, "英文页用 title_en 做主标题，不再重复第二行")
        self.assertIn("By <strong>Edward</strong>", out)
        self.assertNotIn("作者：", out)
        for needle in (
            "<dt>Genre</dt><dd>Novel</dd>",
            "<dt>Status</dt><dd>Ongoing</dd>",
            "<dt>Chapters</dt><dd>3 chapters</dd>",
            "Start reading",
            "Download EPUB",
            ">Resume →</a>",
            ">Chapters</h2>",
            "3 chapters · in original order",
            'class="button button--line work-download" href="static/works/chang-ye.epub" download>Download EPUB</a>',
            'data-work-resume>Resume →</a>',
        ):
            self.assertIn(needle, out, f"英文作品页缺少 {needle}")
        for leaked in ("体裁", "开始阅读", "下载 EPUB", "续读", "章节目录", "作者：", "共 3 章"):
            self.assertNotIn(leaked, out, f"英文作品页不应残留中文标签 {leaked}")
        self.assertNotIn("<script", out)
        self.assertNotIn("javascript:", out)
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", out), "英文输出同样不能有内联事件属性")
        # 结构与中文版一致：章节锚点 / 进度钩子 / data-work 不变。
        self.assertIn('data-work-progress data-work-post="chang-ye"', out)
        self.assertIn('data-work-lang="zh-CN"', out)
        for anchor in ("_1", "_2", "_4"):
            self.assertIn(f'href="posts/chang-ye.html#{anchor}"', out)

    def test_english_deep_page_uses_site_static_root(self):
        out = library.work_page(self.work, [self.post], "../", lang="en")
        self.assertIn('src="../../static/works/chang-ye.jpg"', out)
        self.assertIn('href="../../static/works/chang-ye.epub" download', out)
        self.assertIn('href="../posts/chang-ye.html"', out)
    def test_english_falls_back_to_chinese_title_without_title_en(self):
        out = library.work_page(full_work(title_en=""), [self.post], lang="en")
        self.assertIn('<h1 class="work-title" lang="zh-CN">长夜</h1>', out)
        self.assertNotIn("work-title-en", out)
        self.assertIn("Start reading", out)
        self.assertIn("<dt>Genre</dt><dd>Novel</dd>", out)

    def test_english_prefers_subtitle_en_and_description_en(self):
        out = library.work_page(
            full_work(
                subtitle_en="A novel about the way home",
                description_en="A story written on a winter night.",
            ),
            [self.post],
            lang="en",
        )
        self.assertIn('<p class="work-subtitle">A novel about the way home</p>', out)
        self.assertIn('<p class="work-description">A story written on a winter night.</p>', out)
        self.assertNotIn("写在冬夜里的故事", out)
        self.assertNotIn("一部关于归途的长篇小说", out)
        # 没有 description_en 时退回 description，不会丢简介。
        fallback = library.work_page(self.work, [self.post], lang="en")
        self.assertIn('<p class="work-description" lang="zh-CN">写在冬夜里的故事。</p>', fallback)
        self.assertIn("Chinese original", fallback)

    def test_english_status_mapping_and_unknown_values(self):
        for raw, expected in (("连载", "Ongoing"), ("连载中", "Ongoing"), ("完结", "Completed"), ("已完结", "Completed")):
            with self.subTest(status=raw):
                out = library.work_page(full_work(status=raw), [self.post], lang="en")
                self.assertIn(f"<dt>Status</dt><dd>{expected}</dd>", out)
        unknown = library.work_page(full_work(status="暂停"), [self.post], lang="en")
        self.assertIn("<dt>Status</dt><dd>暂停</dd>", unknown, "未知状态原样保留（数据，不是标签）")
        no_genre = library.work_page(full_work(kind="poetry"), [self.post], lang="en")
        self.assertNotIn("Genre", no_genre, "未知体裁不渲染体裁一栏")
        self.assertIn("<dt>Status</dt><dd>Ongoing</dd>", no_genre)

    def test_english_singular_chapter_and_empty_notice(self):
        one = make_post(slug="one", title="One", content="## Only Chapter\n\nBody\n")
        out = library.work_page(
            full_work(id="one", post="one", title_en="One Work", epub=None, cover=None), [one], lang="en"
        )
        self.assertIn("<dt>Chapters</dt><dd>1 chapter</dd>", out)
        self.assertIn("1 chapter · in original order", out)
        self.assertNotIn("1 chapters", out)
        plain = make_post(slug="plain", title="Plain", content="没有二级标题。\n")
        out = library.work_page(
            full_work(id="plain", post="plain", title_en="Plain Work", epub=None, cover=None), [plain], lang="en"
        )
        self.assertIn("This work has no chapters to list yet.", out)
        self.assertNotIn("章节目录", out)
        self.assertNotIn("Chapters</dt>", out, "没有章节时不显示章节数量一栏")
        self.assertNotIn("download", out)

    def test_english_output_is_still_escaped(self):
        evil_post = make_post(slug="evil", content="## A & B < C\n\n正文\n")
        evil_work = {
            "id": 'x" onmouseover="alert(1)',
            "title": "<script>alert('t')</script>",
            "title_en": 'A & "B" <i>',
            "subtitle_en": "<b>subtitle</b>",
            "description_en": '5 < 6 & "quoted"',
            "author": "<em>someone</em>",
            "post": "evil",
            "kind": "essays",
            "status": "<u>连载</u>",
            "epub": "static/works/a.epub",
        }
        out = library.work_page(evil_work, [evil_post], lang="en")
        self.assertNotIn("<script", out)
        for tag in ("<em>", "<b>", "<u>", "<i>"):
            self.assertNotIn(tag, out, f"英文作品页的动态字段 {tag} 必须被转义")
        self.assertNotIn("alert('t')", out, "有 title_en 时英文页不输出中文标题")
        self.assertIn("A &amp; &quot;B&quot; &lt;i&gt;", out)
        self.assertIn("&lt;em&gt;someone&lt;/em&gt;", out)
        self.assertIn("&lt;u&gt;连载&lt;/u&gt;", out)
        self.assertIn('<span class="work-chapter-title">A &amp; B &lt; C</span>', out)
        self.assertIn('data-work="x&quot; onmouseover=&quot;alert(1)"', out)
        self.assertNotIn('data-work="x" onmouseover="', out)
        # 属性值里的 onmouseover 文本已被转义成 &quot;，不会形成真实的事件属性。
        self.assertIsNone(re.search(r'\son[a-z]+\s*=\s*"', out))
        self.assertNotIn(" onmouseover=\"alert", out)
        # 没有 title_en 时英文页回退中文标题，动态标题仍必须转义。
        fallback = library.work_page(dict(evil_work, title_en=""), [evil_post], lang="en")
        self.assertIn("&lt;script&gt;alert(&#x27;t&#x27;)&lt;/script&gt;", fallback)
        self.assertNotIn("<script", fallback)
        self.assertIsNone(re.search(r'\son[a-z]+\s*=\s*"', fallback))
        self.assertNotIn(" onmouseover=\"alert", fallback)

    def test_lang_defaults_to_chinese_and_follows_language_context(self):
        zh = library.work_page(self.work, [self.post])
        self.assertIn("开始阅读", zh)
        self.assertNotIn("Start reading", zh)
        self.assertIn("开始阅读", library.work_page(self.work, [self.post], lang="zh"))
        with build.language(True):
            auto = library.work_page(self.work, [self.post])
            self.assertIn("Start reading", auto, "省略 lang 时跟随 languages.en() 上下文")
            self.assertIn("开始阅读", library.work_page(self.work, [self.post], lang="zh"), "显式 lang='zh' 覆盖英文上下文")
        self.assertIn("开始阅读", library.work_page(self.work, [self.post]), "退出英文上下文后恢复中文")
        self.assertIn("Start reading", library.work_page(self.work, [self.post], lang="en"))


class LibraryPageTests(unittest.TestCase):
    def test_container_shell_and_hooks(self):
        out = library.library_page()
        self.assertIn('<section id="library-hub" class="library-hub" data-library-root="" aria-labelledby="library-title">', out)
        self.assertTrue(out.rstrip().endswith("</section>"))
        self.assertEqual(out.count("<section"), 1)
        for hook in (
            'data-library-search',
            'type="search"',
            'placeholder="搜索标题、摘录或批注…"',
            'data-library-export="md"',
            'data-library-export="json"',
            "data-library-clear",
            "data-library-list",
            "data-library-empty",
            "data-library-empty-title",
            "data-library-empty-hint",
            "data-library-status",
            'aria-live="polite"',
        ):
            self.assertIn(hook, out, f"书房容器缺少钩子：{hook}")
        for value, label in (
            ("all", "全部"),
            ("saved", "收藏"),
            ("excerpt", "摘录"),
            ("annotation", "批注"),
            ("progress", "阅读进度"),
        ):
            self.assertIn(f'data-library-filter="{value}"', out)
            self.assertIn(f'data-library-count="{value}"', out)
            self.assertIn(label, out)
        self.assertIn("导出 Markdown", out)
        self.assertIn("导出 JSON", out)
        self.assertIn("清空本机数据", out)
        self.assertIn('href="index.html#writing"', out)
        self.assertIn("去读文章", out)
        self.assertIn("不会上传", out)
        self.assertIn("localStorage", out)

    def test_default_has_no_catalog_template(self):
        out = library.library_page()
        self.assertNotIn("<template", out)
        self.assertNotIn("data-library-catalog", out)

    def test_root_prefix_is_applied(self):
        out = library.library_page("../")
        self.assertIn('data-library-root="../"', out)
        self.assertIn('href="../index.html#writing"', out)
        out = library.library_page("/")
        self.assertIn('data-library-root="/"', out)
        self.assertIn('href="/index.html#writing"', out)

    def test_posts_catalog_is_embedded_and_drafts_are_excluded(self):
        posts = [
            make_post(slug="a", title="第一篇", tags=["随笔", "书房"]),
            make_post(slug="b", title='第二篇 & "引号" <x>', tags=[]),
            make_post(slug="draft-one", title="未公开的草稿", draft=True),
            make_post(slug="c", title="第三篇", tags=["Reading"]),
        ]
        out = library.library_page("", posts)
        self.assertIn("<template data-library-catalog>", out)
        self.assertIn(
            '<span data-slug="a" data-title="第一篇" data-url="posts/a.html" data-tags="随笔|书房" data-kind="post"></span>',
            out,
        )
        self.assertIn(
            '<span data-slug="b" data-title="第二篇 &amp; &quot;引号&quot; &lt;x&gt;" data-url="posts/b.html" data-kind="post"></span>',
            out,
        )
        self.assertIn(
            '<span data-slug="c" data-title="第三篇" data-url="posts/c.html" data-tags="Reading" data-kind="post"></span>',
            out,
        )
        self.assertNotIn("draft-one", out, "草稿 slug 不应进入标题索引")
        self.assertNotIn("未公开的草稿", out, "草稿标题不应泄露到书房页")
        self.assertEqual(out.count("data-library-catalog"), 1)

    def test_catalog_urls_follow_root_prefix(self):
        out = library.library_page("../", [make_post(slug="a", title="第一篇")])
        self.assertIn('data-url="../posts/a.html"', out)
        self.assertIn('data-library-root="../"', out)

    def test_catalog_omitted_when_no_visible_posts(self):
        for posts in (None, [], [make_post(slug="d", title="草稿", draft=True)]):
            with self.subTest(posts=posts):
                out = library.library_page("", posts)
                self.assertNotIn("<template", out)
                self.assertNotIn("draft", out)

    def test_catalog_deduplicates_and_accepts_dict_posts(self):
        posts = [
            {"slug": "a", "title": "第一篇", "draft": False, "tags": ["甲"]},
            {"slug": "a", "title": "重复的一篇", "draft": False, "tags": ["乙"]},
            {"slug": "", "title": "没有 slug", "draft": False},
            {"slug": "no-title", "title": "  ", "draft": False},
        ]
        out = library.library_page("", posts)
        self.assertEqual(out.count('data-slug="a"'), 1, "同一 slug 只保留第一条")
        self.assertNotIn("重复的一篇", out)
        self.assertNotIn("没有 slug", out)
        self.assertNotIn("no-title", out)

    def test_malicious_post_fields_are_escaped(self):
        posts = [make_post(slug='a" onmouseover="alert(1)', title='"><script>alert(1)</script>', tags=['<b>'])]
        out = library.library_page("", posts)
        self.assertNotIn("<script", out)
        self.assertNotIn('a" onmouseover="', out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", out)
        self.assertIn("&lt;b&gt;", out)

    def test_no_inline_scripts_or_event_handlers(self):
        out = library.library_page("../", [make_post(slug="a", title="第一篇")])
        self.assertNotIn("<script", out)
        self.assertNotIn("javascript:", out)
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", out), "书房容器不应包含内联事件属性")


class AlbumMetaTests(unittest.TestCase):
    def test_whitelisted_fields_are_rendered_in_order(self):
        meta = {
            "shot_date": "2025-10-01",
            "camera": "Nikon FM2",
            "lens": "50mm f/1.4",
            "film": "Kodak Portra 400",
            "caption": "秋日午后，窗边的光。",
        }
        out = library.album_meta_markup(meta)
        self.assertTrue(out.startswith('<dl class="album-meta">'))
        self.assertTrue(out.endswith("</dl>"))
        rows = re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", out)
        self.assertEqual(
            rows,
            [
                ("拍摄时间", "2025-10-01"),
                ("相机", "Nikon FM2"),
                ("镜头", "50mm f/1.4"),
                ("胶片", "Kodak Portra 400"),
                ("题注", "秋日午后，窗边的光。"),
            ],
        )

    def test_gps_and_location_fields_are_never_output(self):
        clean = {"shot_date": "2025-10-01", "camera": "Nikon FM2"}
        meta = dict(clean)
        meta.update(
            {
                "gps": "30.5728,104.0668",
                "location": "成都 · 玉林路",
                "lat": 30.5728,
                "latitude": 30.5728,
                "lng": 104.0668,
                "longitude": 104.0668,
                "coordinates": "30.5728N 104.0668E",
                "altitude": 500,
                "city": "成都",
                "address": "某条街 1 号",
                "geo": {"lat": 30.5728, "lng": 104.0668},
            }
        )
        out = library.album_meta_markup(meta)
        self.assertEqual(out, library.album_meta_markup(clean), "GPS / 位置字段必须被完全忽略，输出与干净数据一致")
        for leaked in ("30.5728", "104.0668", "成都", "玉林路", "某条街", "coordinates", "altitude", "gps", "location"):
            self.assertNotIn(leaked, out, f"摄影元数据不应泄露 {leaked}")

    def test_only_gps_fields_yields_empty_string(self):
        meta = {"gps": "30.5728,104.0668", "location": "成都", "lat": 30.5728, "lng": 104.0668}
        self.assertEqual(library.album_meta_markup(meta), "", "只有位置信息时不应输出任何内容")

    def test_caption_and_values_are_escaped(self):
        out = library.album_meta_markup(
            {"camera": 'Fujifilm <X-T5> & "friends"', "caption": "<script>alert(1)</script>"}
        )
        self.assertNotIn("<script", out)
        self.assertNotIn("<X-T5>", out)
        self.assertIn("Fujifilm &lt;X-T5&gt; &amp; &quot;friends&quot;", out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", out)

    def test_empty_or_non_dict_returns_empty_string(self):
        for meta in (None, "x", [], {}, {"camera": "", "lens": "   "}, {"camera": None}):
            with self.subTest(meta=meta):
                self.assertEqual(library.album_meta_markup(meta), "")

    def test_numeric_values_are_stringified(self):
        out = library.album_meta_markup({"shot_date": 20251001})
        self.assertIn("<dd>20251001</dd>", out)


class MusicLinksTests(unittest.TestCase):
    def test_score_audio_notes_are_linked(self):
        out = library.music_links_markup(
            {
                "score": "static/music/nocturne.pdf",
                "audio": "static/music/nocturne.mp3",
                "notes": "posts/nocturne.html",
            }
        )
        self.assertTrue(out.startswith('<ul class="music-links"'))
        self.assertTrue(out.endswith("</ul>"))
        links = re.findall(r'<a class="music-link" href="([^"]+)" data-music-kind="([^"]+)">([^<]+)</a>', out)
        self.assertEqual(
            links,
            [
                ("static/music/nocturne.pdf", "score", "乐谱"),
                ("static/music/nocturne.mp3", "audio", "录音"),
                ("posts/nocturne.html", "notes", "手记"),
            ],
        )

    def test_relative_paths_are_percent_encoded_per_segment(self):
        out = library.music_links_markup({"score": "static/乐谱/第一页 乐谱.pdf", "audio": "static/录音/夜曲.mp3"})
        self.assertIn('href="static/%E4%B9%90%E8%B0%B1/%E7%AC%AC%E4%B8%80%E9%A1%B5%20%E4%B9%90%E8%B0%B1.pdf"', out)
        self.assertIn('href="static/%E5%BD%95%E9%9F%B3/%E5%A4%9C%E6%9B%B2.mp3"', out)

    def test_absolute_and_unsafe_links_are_skipped(self):
        for value in (
            "javascript:alert(1)",
            "JavaScript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "https://example.com/score.pdf",
            "http://example.com/audio.mp3",
            "//evil.example/score.pdf",
            "../secret.pdf",
            "static/../../secret.pdf",
            "#only-fragment",
            "?only=query",
            "   ",
        ):
            with self.subTest(value=value):
                out = library.music_links_markup({"score": value, "audio": "static/music/ok.mp3"})
                if value.strip():
                    self.assertNotIn(value.strip(), out, "不安全或非相对路径不应被渲染")
                self.assertNotIn("javascript:", out)
                self.assertNotIn("evil.example", out)
                self.assertNotIn("secret", out)
                self.assertNotIn('data-music-kind="score"', out, "被拒绝的 score 不应生成链接")
                self.assertIn('href="static/music/ok.mp3"', out, "同一组里合法的字段仍应渲染")

    def test_quotes_in_path_cannot_break_out_of_attribute(self):
        out = library.music_links_markup({"score": 'static/a"onclick="alert(1).pdf'})
        self.assertNotIn('onclick="', out)
        self.assertNotIn("alert(1)", out)
        self.assertIn("static/a%22onclick%3D%22alert%281%29.pdf", out)

    def test_unknown_fields_are_ignored(self):
        out = library.music_links_markup({"score": "static/music/a.pdf", "gps": "30.5,104.0", "video": "x.mp4"})
        self.assertIn('data-music-kind="score"', out)
        self.assertNotIn("gps", out)
        self.assertNotIn("30.5", out)
        self.assertNotIn("video", out)

    def test_empty_or_non_dict_returns_empty_string(self):
        for meta in (None, "x", [], {}, {"score": "", "audio": None}, {"notes": "javascript:void(0)"}):
            with self.subTest(meta=meta):
                self.assertEqual(library.music_links_markup(meta), "")


class FrontendAssetContractTests(unittest.TestCase):
    """静态契约：确保前端模块满足「无 innerHTML、无网络、键名与 main.js 一致」等硬约束。"""

    @classmethod
    def setUpClass(cls):
        cls.js = (REPO_ROOT / "static" / "library.js").read_text(encoding="utf-8")
        cls.css = (REPO_ROOT / "static" / "library.css").read_text(encoding="utf-8")

    def test_js_exposes_libraryhub_and_pure_functions(self):
        self.assertIn("window.LibraryHub = api", self.js)
        for name in (
            "parseStored",
            "readStore",
            "collect",
            "counts",
            "search",
            "toMarkdown",
            "toJSON",
            "clearLocal",
            "catalogFromDocument",
            "mount",
            "enhanceWorkPages",
        ):
            self.assertIn(name, self.js, f"library.js 应公开 {name}")
        for hook in ("[data-library-root]", "[data-work-progress]", "DOMContentLoaded"):
            self.assertIn(hook, self.js)

    def test_js_reads_the_same_storage_keys_as_main_js(self):
        for literal in (
            '"saved:"',
            '"notes-position:"',
            '"marginalia:notes-position:"',
            '"notes-last"',
            '"notes-remember"',
        ):
            self.assertIn(literal, self.js, f"library.js 应读取 {literal}")
        # 与 main.js 的实际写法交叉核对，防止键名漂移。
        main_js = (REPO_ROOT / "static" / "main.js").read_text(encoding="utf-8")
        for literal in ('"saved:"', '"notes-position:"', '"marginalia:"', '"notes-last"', '"notes-remember"'):
            self.assertIn(literal, main_js, f"main.js 里应仍能读到 {literal}")

    def test_js_does_not_inject_html_or_touch_the_network(self):
        for forbidden in (
            ".innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "fetch(",
            "XMLHttpRequest",
            "sendBeacon",
            "WebSocket",
            "EventSource",
            "eval(",
            "new Function",
        ):
            self.assertNotIn(forbidden, self.js, f"library.js 不应使用 {forbidden}")
        self.assertNotIn("http://", self.js)
        self.assertNotIn("https://", self.js)

    def test_css_uses_existing_theme_variables_only(self):
        for variable in (
            "--paper",
            "--paper-raised",
            "--ink",
            "--ink-soft",
            "--ink-faint",
            "--line",
            "--accent",
            "--accent-deep",
            "--serif",
            "--sans",
            "--mono",
        ):
            self.assertIn(f"var({variable})", self.css, f"library.css 应沿用 {variable}")
        for selector in (
            ".library-hub",
            ".library-toolbar",
            ".library-tab",
            ".library-card",
            ".library-quote",
            ".library-comment",
            ".library-progress",
            ".library-empty",
            ".work-page",
            ".work-hero",
            ".work-chapters",
            ".work-chapter-link",
            ".work-progress",
            ".album-meta",
            ".music-links",
        ):
            self.assertIn(selector, self.css, f"library.css 缺少 {selector} 的样式")
        self.assertIn("[hidden]", self.css, "hidden 元素需要有显式隐藏规则")
        self.assertIn("max-width: 720px", self.css, "需要手机断点")
        self.assertIn("max-width: 420px", self.css, "需要 390px 级别的断点")
        self.assertIn("prefers-reduced-motion", self.css)

    def test_css_has_no_external_resources(self):
        for forbidden in ("@import", "url(", "http://", "https://"):
            self.assertNotIn(forbidden, self.css, f"library.css 不应包含 {forbidden}")


if __name__ == "__main__":
    unittest.main()
