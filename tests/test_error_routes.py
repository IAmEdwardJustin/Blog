"""Pages uses the request URL as the base even when serving a shared 404."""
from dataclasses import replace
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urljoin, urlsplit

import build
from tools.check_site import target_path


class References(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ("href", "src", "action") and not value.startswith("#"):
                self.refs.append((key, value))


class ErrorRoutes(unittest.TestCase):
    def check_language(self, english):
        root = "/en/" if english else "/"
        post = build.Post(Path("fixture.md"), "hello", "Example", date(2027, 1, 1),
                          [], "Summary", "", False, "Body", section="code")
        with build.language(english):
            page = build.render_404([post, replace(post, slug="secret", draft=True)])
        self.assertNotIn("posts/secret", page)
        refs = References()
        refs.feed(page)
        self.assertIn(("action", root + "#writing"), refs.refs)
        self.assertIn(("href", root + "sections#archive"), refs.refs)
        self.assertIn(("href", root + "posts/hello"), refs.refs)
        self.assertIn(("href", root + "sections/code"), refs.refs)
        self.assertIn(("href", "/" if english else "/en/"), refs.refs)
        self.assertIn('data-error-home href="' + root + '"', page)
        for suffix in ("missing", "posts/gone", "sections/gone", "old/2026/page/", "x/y/z?a=1"):
            base = "https://example.org" + root + suffix
            for kind, value in refs.refs:
                with self.subTest(base=base, attr=kind, ref=value):
                    resolved = urlsplit(urljoin(base, value))
                    self.assertEqual(resolved.netloc, "example.org")
                    self.assertEqual(resolved.path, urlsplit(value).path)
                    self.assertNotIn("..", value)
                    if kind == "src" or value.endswith((".css", ".svg")):
                        self.assertTrue(resolved.path.startswith("/static/"))

    def test_chinese(self):
        self.check_language(False)

    def test_english(self):
        self.check_language(True)

    def test_footnote_backlink_needs_a_target(self):
        orphan = build.markdown_to_html("Hello\n\n[^1]: Keep this note", "")[0]
        self.assertIn("Keep this note", orphan)
        self.assertNotIn('href="#fnref:1"', orphan)
        linked = build.markdown_to_html("Hello[^1]\n\n[^1]: Note", "")[0]
        self.assertIn('href="#fnref:1"', linked)

    def test_sections_directory_and_page_coexist(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp)
            (dist / "sections").mkdir()
            page = dist / "sections.html"
            page.touch()
            self.assertEqual(target_path(dist / "404.html", "/sections#archive", dist), page)
            self.assertEqual(target_path(dist / "404.html", "/sections/", dist),
                             dist / "sections/index.html")
