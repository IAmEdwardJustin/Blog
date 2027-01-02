"""V4.3 创作模板（creation_templates）单元测试。

不写任何文件、不访问网络：校验 8 类模板的字段完整性、双语内容、通用骨架覆盖的
能力（摘要、~~~chart、公式、引文、脚注、媒体插入、references），并把每段正文真的
交给 build.markdown_to_html 渲染，确认不会抛错且关键块真实生成。
"""

from __future__ import annotations

import re
import unittest

import build
import creation_templates
import references
from platform_schema import DEFAULT_KINDS

EXPECTED_IDS = ["article", "reading", "finance", "math", "photography", "music", "interactive", "original"]
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
REQUIRED_KEYS = {
    "id",
    "name",
    "name_en",
    "description",
    "description_en",
    "kind",
    "defaults",
    "content",
    "content_en",
}


class TemplateListTests(unittest.TestCase):
    def test_eight_templates_with_required_fields(self):
        templates = creation_templates.list_templates()
        self.assertEqual([t["id"] for t in templates], EXPECTED_IDS)
        self.assertEqual(len(templates), 8)
        for template in templates:
            with self.subTest(template=template["id"]):
                self.assertTrue(REQUIRED_KEYS.issubset(template.keys()), REQUIRED_KEYS - set(template.keys()))
                for key in ("id", "name", "name_en", "description", "description_en", "content", "content_en"):
                    self.assertIsInstance(template[key], str)
                    self.assertTrue(template[key].strip(), f"{key} 不能为空")
                self.assertIn(template["kind"], DEFAULT_KINDS)
                self.assertEqual(template["defaults"]["template"], template["id"])
                self.assertEqual(template["defaults"]["kind"], template["kind"])
                self.assertIsInstance(template["defaults"], dict)
                self.assertNotEqual(template["content"].strip(), template["content_en"].strip())

    def test_list_and_get_return_copies(self):
        first = creation_templates.list_templates()
        first[0]["name"] = "被篡改"
        first[0]["defaults"]["tags"].append("污染")
        first[0]["content"] = "changed"
        second = creation_templates.list_templates()
        self.assertEqual(second[0]["name"], "文章")
        self.assertNotIn("污染", second[0]["defaults"]["tags"])
        self.assertNotEqual(second[0]["content"], "changed")
        got = creation_templates.get_template("article")
        got["content"] = "changed again"
        self.assertNotEqual(creation_templates.get_template("article")["content"], "changed again")

    def test_get_template_unknown_and_aliases(self):
        self.assertIsNone(creation_templates.get_template("no-such-template"))
        self.assertIsNone(creation_templates.get_template(""))
        self.assertIsNone(creation_templates.get_template(None))
        for alias, target in (
            ("research", "finance"),
            ("essay", "article"),
            ("novel", "article"),
            ("literature", "article"),
            ("essays", "article"),
            ("collection", "article"),
            ("reading-notes", "reading"),
        ):
            with self.subTest(alias=alias):
                template = creation_templates.get_template(alias)
                self.assertIsNotNone(template)
                self.assertEqual(template["id"], target)
        for template_id in EXPECTED_IDS:
            self.assertEqual(creation_templates.get_template(template_id)["id"], template_id)


class TemplateDefaultsTests(unittest.TestCase):
    def test_defaults_include_references_and_metadata(self):
        for template in creation_templates.list_templates():
            with self.subTest(template=template["id"]):
                defaults = template["defaults"]
                for key in ("kind", "category", "tags", "tags_en", "references", "template", "title", "summary"):
                    self.assertIn(key, defaults)
                self.assertIsInstance(defaults["tags"], list)
                self.assertIsInstance(defaults["tags_en"], list)
                self.assertIsInstance(defaults["references"], list)
                self.assertGreaterEqual(len(defaults["references"]), 1, "每个模板都应带默认 references 条目")
                parsed = references.parse_references(defaults["references"])
                self.assertEqual(len(parsed), len(defaults["references"]))
                for entry in parsed:
                    self.assertTrue(entry["title"] or entry["author"], "默认参考文献不应为空行")
                # 默认参考文献必须能在文末渲染成 HTML
                markup = references.references_markup({"references": defaults["references"]}, "zh")
                self.assertIn('class="post-references"', markup)
                self.assertIn("<ol", markup)

    def test_domain_specific_defaults(self):
        by_id = {t["id"]: t for t in creation_templates.list_templates()}
        self.assertEqual(by_id["finance"]["kind"], "research")
        self.assertEqual(by_id["finance"]["defaults"]["category"], "research")
        self.assertIn("as_of", by_id["finance"]["defaults"])
        self.assertEqual(by_id["math"]["kind"], "math")
        self.assertEqual(by_id["photography"]["kind"], "photography")
        album = by_id["photography"]["defaults"]["album"]
        for key in ("shot_date", "camera", "lens", "film", "caption"):
            self.assertIn(key, album)
        self.assertNotIn("gps", album)
        self.assertNotIn("location", album)
        music = by_id["music"]["defaults"]["music"]
        for key in ("work", "artist", "album", "year", "score", "audio", "notes"):
            self.assertIn(key, music)
        interactive = by_id["interactive"]["defaults"]["interactive"]
        self.assertEqual(interactive["entry"], "index.html")
        self.assertNotIn("sandbox", interactive, "沙箱由渲染层固定为 allow-scripts，不交给模板配置")
        self.assertFalse(interactive["allow_downloads"])
        self.assertEqual(by_id["interactive"]["kind"], "interactive")
        self.assertEqual(by_id["original"]["kind"], "original")
        self.assertEqual(by_id["reading"]["kind"], "reading")
        self.assertEqual(by_id["article"]["kind"], "article")


class TemplateContentTests(unittest.TestCase):
    def setUp(self):
        self.templates = {t["id"]: t for t in creation_templates.list_templates()}

    def test_common_skeleton_features(self):
        for template_id, template in self.templates.items():
            with self.subTest(template=template_id):
                content = template["content"]
                self.assertIn("[^1]:", content, "每个模板都应有脚注定义")
                self.assertIn("[^1]", content)
                self.assertIn("> ", content, "每个模板都应有引文")
                self.assertRegex(content, r"(?m)^#\s+\S", "应有一级标题")
                self.assertRegex(content, r"(?m)^##\s+\S", "应有二级标题")
                self.assertIn("references", template["defaults"])

    def test_bilingual_content(self):
        for template_id, template in self.templates.items():
            with self.subTest(template=template_id):
                self.assertTrue(CJK_RE.search(template["content"]), "中文正文应为中文")
                self.assertFalse(CJK_RE.search(template["content_en"]), "content_en 不应混入中文")
                self.assertIn("# ", template["content_en"])
                self.assertIn("[^1]:", template["content_en"])
                self.assertGreater(len(template["content_en"]), 200)

    def test_template_specific_features(self):
        finance = self.templates["finance"]
        self.assertIn("~~~chart", finance["content"])
        self.assertIn("~~~chart", finance["content_en"])
        self.assertIn("$", finance["content"])
        self.assertIn("$", finance["content_en"])
        self.assertIn("series:", finance["content"])
        math = self.templates["math"]
        self.assertIn("$$", math["content"])
        self.assertIn("$$", math["content_en"])
        self.assertIn("$a^2 + b^2 = c^2$", math["content"])
        self.assertIn("定理", math["content"])
        self.assertIn("证明", math["content"])
        self.assertIn("Theorem", math["content_en"])
        self.assertIn("Proof", math["content_en"])
        for template_id in ("article", "photography", "original"):
            with self.subTest(template=template_id):
                self.assertIn("![", self.templates[template_id]["content"])
                self.assertIn("](static/portfolio/", self.templates[template_id]["content"])
                self.assertIn("](static/portfolio/", self.templates[template_id]["content_en"])
        music = self.templates["music"]
        self.assertRegex(music["content"], r"\[work:asset-[a-f0-9]{24}\.(?:mp3|pdf|mid|musicxml)\]")
        self.assertRegex(music["content_en"], r"\[work:asset-[a-f0-9]{24}\.(?:mp3|pdf|mid|musicxml)\]")
        self.assertIn("album", self.templates["photography"]["defaults"])

    def test_templates_contain_no_private_content(self):
        forbidden = ["Glade", "glade", "晴空", "unsospironelcielosereno", "market-watch-sample", "Edward", "q1778"]
        for template in creation_templates.list_templates():
            blob = "\n".join(
                [
                    template["name"],
                    template["description"],
                    template["content"],
                    template["content_en"],
                    str(template["defaults"]),
                ]
            )
            for word in forbidden:
                with self.subTest(template=template["id"], word=word):
                    self.assertNotIn(word, blob, "模板不应包含真实私人内容或真实作品标识")

    def test_content_renders_with_build_markdown(self):
        for template_id, template in self.templates.items():
            with self.subTest(template=template_id, lang="zh"):
                body, _toc = build.markdown_to_html(template["content"], "../")
                self.assertIn("<h1", body)
                self.assertIn('class="footnote"', body, "脚注应被 build 渲染")
                self.assertIn("<blockquote>", body, "引文应被 build 渲染")
                self.assertNotIn("<script", body.lower())
            with self.subTest(template=template_id, lang="en"):
                body_en, _toc = build.markdown_to_html(template["content_en"], "../")
                self.assertIn("<h1", body_en)
                self.assertIn('class="footnote"', body_en)
                self.assertIn("<blockquote>", body_en)

    def test_finance_chart_and_math_formula_render(self):
        finance = self.templates["finance"]["content"]
        body, _ = build.markdown_to_html(finance, "../")
        self.assertIn('class="chart-figure"', body, "~~~chart 应被渲染成图表")
        self.assertIn("<svg", body)
        self.assertIn('class="formula', body)
        self.assertIn("示例图表", body)
        math_body, _ = build.markdown_to_html(self.templates["math"]["content"], "../")
        self.assertIn('class="formula formula-block"', math_body)
        self.assertIn('class="formula"', math_body)

    def test_music_media_placeholder_renders(self):
        body, _ = build.markdown_to_html(self.templates["music"]["content"], "../")
        self.assertIn('class="score"', body)
        self.assertIn("<audio", body)
        self.assertIn("static/media/asset-000000000000000000000000.mp3", body)

    def test_photo_and_article_images_render_as_local_static(self):
        for template_id in ("article", "photography", "original"):
            with self.subTest(template=template_id):
                body, _ = build.markdown_to_html(self.templates[template_id]["content"], "../")
                self.assertIn('src="../static/portfolio/', body)
                self.assertNotIn("http://", body)
                self.assertNotIn("https://", body)

    def test_default_references_render_with_expected_language(self):
        for template in creation_templates.list_templates():
            with self.subTest(template=template["id"]):
                markup_zh = references.references_markup({"references": template["defaults"]["references"]}, "zh")
                markup_en = references.references_markup({"references": template["defaults"]["references"]}, "en")
                self.assertIn("参考文献", markup_zh)
                self.assertIn("References", markup_en)
                self.assertIn('rel="noopener noreferrer"', markup_zh)


if __name__ == "__main__":
    unittest.main()
