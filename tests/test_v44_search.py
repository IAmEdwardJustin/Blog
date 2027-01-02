"""V4.4 site-wide search and reading-hub contracts."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import build
import library
import research
from languages import language

REPO_ROOT = Path(__file__).resolve().parents[1]
DIST = REPO_ROOT / "dist"
STATIC = REPO_ROOT / "static"
TEMPLATES = REPO_ROOT / "templates"


class GlobalSearchIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.posts, _ = build.load_posts(include_drafts=False)
        cls.works = library.load_works(REPO_ROOT)
        cls.topics = research.load_topics(REPO_ROOT)

    def test_index_covers_all_public_content_types(self):
        with language(False):
            edition = [build.localized(post) for post in self.posts]
            payload = build.global_search_index(edition, self.works, self.topics, "zh")
        items = payload["items"]
        types = {item["type"] for item in items}
        self.assertEqual({"post", "work", "topic", "series", "tag", "section"}, types)
        self.assertEqual(sum(item["type"] == "post" for item in items), len(self.posts))
        self.assertTrue(all(item["title"] and item["url"] and item["search"] for item in items))

    def test_index_has_bilingual_entries_and_public_urls(self):
        for english in (False, True):
            with self.subTest(language="en" if english else "zh"), language(english):
                edition = [build.localized(post) for post in self.posts]
                payload = build.global_search_index(edition, self.works, self.topics, "en" if english else "zh")
                prefix = "/en/" if english else "/"
                self.assertTrue(all(item["url"].startswith(prefix) for item in payload["items"]))
                text = json.dumps(payload, ensure_ascii=False)
                self.assertNotIn(str(REPO_ROOT), text)
                self.assertNotIn("secret-draft", text)
                self.assertNotIn("private-draft", text)

    def test_source_contains_safe_dialog_and_shortcuts(self):
        template = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        script = (STATIC / "main.js").read_text(encoding="utf-8")
        self.assertIn("data-site-search", template)
        self.assertIn("data-search-index=\"{{SEARCH_INDEX_URL}}\"", template)
        self.assertIn("data-search-open", template)
        self.assertIn("ctrlKey || event.metaKey", script)
        self.assertIn("fetch(siteSearch.dataset.searchIndex", script)
        self.assertIn("document.createElement", script)
        self.assertIn("textContent", script)
        self.assertIn("public content only", (STATIC / "i18n.js").read_text(encoding="utf-8").lower())

    def test_built_indexes_and_pages_exist(self):
        if not DIST.is_dir():
            self.skipTest("dist 尚未构建")
        for name, language_code in (("search-global.zh.json", "zh"), ("search-global.en.json", "en")):
            path = DIST / "static" / name
            self.assertTrue(path.is_file(), f"缺少 {path}")
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["language"], language_code)
            self.assertTrue(payload["items"])
        for page in ("index.html", "en/index.html", "library.html", "en/library.html"):
            text = (DIST / page).read_text(encoding="utf-8")
            self.assertIn("data-site-search", text)
            self.assertIn("data-search-index=", text)
            nav_match = re.search(r'<nav class="site-nav".*?</nav>', text, re.S)
            self.assertIsNotNone(nav_match, f"{page} 缺少主导航")
            nav = nav_match.group(0)
            self.assertEqual(nav.count("<a href="), 6)
            self.assertNotIn("tracking.html", nav)
            self.assertNotIn("bookshelf.html", nav)


    def test_english_translation_status_is_explicit(self):
        if not DIST.is_dir():
            self.skipTest("dist 尚未构建")
        english = (DIST / "en" / "index.html").read_text(encoding="utf-8")
        chinese = (DIST / "index.html").read_text(encoding="utf-8")
        self.assertIn("TRANSLATION STATUS", english)
        self.assertIn("0 of 8 posts have complete English text", english)
        self.assertIn('data-translated="false"', english)
        self.assertNotIn("TRANSLATION STATUS", chinese)

    def test_tag_archives_are_public_searchable_and_indexed(self):
        if not DIST.is_dir():
            self.skipTest("dist 尚未构建")
        zh_tags = sorted((DIST / "tags").glob("*.html"))
        en_tags = sorted((DIST / "en" / "tags").glob("*.html"))
        self.assertTrue(zh_tags)
        self.assertEqual(len(zh_tags), len(en_tags))
        sample = next(path for path in zh_tags if path.name != "css.html")
        html = sample.read_text(encoding="utf-8")
        self.assertIn('class="tag-page-head"', html)
        self.assertIn('class="post-card', html)
        payload = json.loads((DIST / "static" / "search-global.zh.json").read_text(encoding="utf-8"))
        self.assertTrue(any(item["type"] == "tag" for item in payload["items"]))
        sitemap = (DIST / "sitemap.xml").read_text(encoding="utf-8")
        self.assertEqual(sitemap.count("https://edwardjustin.com/tags/"), len(zh_tags))
        self.assertEqual(sitemap.count("https://edwardjustin.com/en/tags/"), len(en_tags))

    def test_section_feeds_have_localized_channels(self):
        if not DIST.is_dir():
            self.skipTest("dist 尚未构建")
        for path, expected_title in (
            (DIST / "sections" / "economics" / "feed.xml", "经济与金融"),
            (DIST / "en" / "sections" / "economics" / "feed.xml", "Economics"),
        ):
            self.assertTrue(path.is_file(), f"缺少栏目 RSS：{path}")
            text = path.read_text(encoding="utf-8")
            self.assertIn(expected_title, text)
            self.assertIn("/posts/market-watch-sample", text)
            full = path.with_name("feed-full.xml")
            self.assertTrue(full.is_file(), f"缺少栏目全文 RSS：{full}")
            self.assertIn("chart-figure", full.read_text(encoding="utf-8"))
        page = (DIST / "sections" / "economics.html").read_text(encoding="utf-8")
        self.assertIn("../sections/economics/feed.xml", page)
        self.assertIn("../sections/economics/feed-full.xml", page)

if __name__ == "__main__":
    unittest.main()