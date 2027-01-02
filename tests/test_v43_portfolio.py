"""V4.3 公开作品集（portfolio + static/portfolio.js|css）单元测试。

全部在临时目录里造 works.json / 文章对象，不写仓库文件、不访问网络。覆盖：
目录合并（作品 + 未登记文章、草稿排除、日期倒序）、首页搜索/筛选数据属性与
分类/年份/系列/专题链接、HTML 转义、新式/interactive 详情（iframe sandbox、全屏
链接、双语、版本、下载、相关、许可、制作说明）、legacy 返回 None、文章↔作品互链、
相关作品、中英文与资源路径规则、CSS 深色/390px/focus-visible/reduced-motion 静态
断言、JS 语法与 Node 行为小测（?q= 同步、筛选、无结果、键盘、popstate）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import date
from pathlib import Path

import build
import portfolio
import works_registry
from languages import language
from tests.support import REPO_ROOT, TempDirMixin

STATIC_DIR = REPO_ROOT / "static"
PORTFOLIO_JS = STATIC_DIR / "portfolio.js"
PORTFOLIO_CSS = STATIC_DIR / "portfolio.css"
REAL_WORKS = REPO_ROOT / "works.json"


def find_node() -> str | None:
    candidates = [
        os.environ.get("STUDIO_NODE"),
        os.environ.get("NODE"),
        shutil.which("node"),
        r"C:\Users\q1778\AppData\Roaming\fnm\node-versions\v24.24.0\installation\node.exe",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


NODE = find_node()


def make_post(slug: str, title: str, date_str: str = "2026-12-30", **overrides) -> dict:
    post = {
        "slug": slug,
        "title": title,
        "title_en": "",
        "summary": f"{title} 的摘要。",
        "summary_en": "",
        "date_iso": date_str,
        "published": date.fromisoformat(date_str) if date_str else None,
        "draft": False,
        "tags": [],
        "cover": "",
        "section": "essays",
        "content_en": "",
        "series": "",
        "series_order": 0,
        "topics": [],
        "content": "",
    }
    post.update(overrides)
    return post


def make_work(**overrides) -> dict:
    work = {
        "id": "photo-set",
        "title": "城市散步：胶片的十二个瞬间",
        "title_en": "City Walks: Twelve Frames on Film",
        "summary": "一组关于城市光线与影子的摄影图集。",
        "summary_en": "A photo series about light and shadow in the city.",
        "description": "这组照片拍摄于清晨与黄昏之间，记录街道、橱窗与行人的影子。",
        "description_en": "Shot between dawn and dusk, these frames record streets, shop windows and passing shadows.",
        "kind": "photography",
        "category": "photography",
        "tags": ["摄影", "城市"],
        "tags_en": ["Photography", "City"],
        "series": "城市散步",
        "series_order": 1,
        "date": "2027-01-03",
        "updated": "2027-01-04",
        "cover": "static/portfolio/photo-set-cover.jpg",
        "status": "published",
        "version": 2,
        "license": "CC BY-NC-SA 4.0",
        "credits": "摄影与后期：测试作者\n素材来源：作者自摄。",
        "downloads": [
            {"label": "图集 PDF", "label_en": "Series PDF", "path": "static/portfolio/photo-set.pdf", "kind": "pdf", "size": 2048}
        ],
        "related": ["interactive-demo"],
        "author": "测试作者",
        "language": "bilingual",
        "post": "",
        "interactive": {},
    }
    work.update(overrides)
    return work


FIXTURE_WORKS = [
    make_work(),
    make_work(
        id="photo-set-2",
        title="城市散步 II：雨后的玻璃",
        title_en="City Walks II: Glass After Rain",
        summary="雨停之后，玻璃与水面上的城市倒影。",
        summary_en="City reflections on glass and puddles after the rain.",
        series_order=2,
        date="2027-01-05",
        updated="2027-01-05",
        version=1,
        cover="",
        related=[],
        downloads=[],
    ),
    make_work(
        id="interactive-demo",
        title="交互示例：声音与光",
        title_en="Interactive Demo: Sound and Light",
        summary="一个可以点击、聆听的交互小作品。",
        summary_en="A small interactive piece to click and listen to.",
        description="在浏览器里播放合成音色，并随光标改变光点。",
        description_en="Play synthesized tones in the browser while light dots follow the cursor.",
        kind="interactive",
        category="interactive",
        tags=["交互", "声音"],
        tags_en=["Interactive", "Sound"],
        series="",
        series_order=0,
        date="2027-01-02",
        updated="2027-01-02",
        cover="",
        version=3,
        license="MIT",
        credits="使用 Web Audio API 制作。",
        downloads=[
            {"label": "源码包", "label_en": "Source bundle", "path": "static/interactive/interactive-demo/source.zip", "kind": "zip", "size": 1024}
        ],
        related=["photo-set"],
        interactive={"entry": "index.html", "width": 960, "height": 640, "allow_downloads": True, "version": 2},
        post="",
    ),
    # 纯旧式（library schema）条目：只有 id/title/title_en/subtitle/description/post/kind/status
    {
        "id": "old-novel",
        "title": "旧式长篇",
        "title_en": "Old Novel",
        "subtitle": "长篇小说",
        "description": "旧式作品描述。",
        "post": "novel-post",
        "kind": "novel",
        "status": "完结",
    },
    make_work(
        id="hello-collection",
        title="文章合集",
        title_en="Hello Collection",
        kind="collection",
        category="writing",
        tags=["随笔"],
        tags_en=["Essay"],
        series="",
        series_order=0,
        date="2026-12-20",
        updated="2026-12-20",
        cover="",
        version=2,
        license="",
        credits="",
        downloads=[],
        related=[],
        author="Edward",
        language="zh",
        post="hello",
        interactive={},
    ),
]

FIXTURE_POSTS = [
    make_post(
        "hello",
        "你好，世界",
        "2026-12-30",
        title_en="Hello World",
        summary="文章摘要。",
        summary_en="Post summary.",
        tags=["随笔", "生活"],
        cover="images/cover-dawn.svg",
        section="essays",
        content_en="English body.",
        series="随笔系列",
        series_order=2,
    ),
    make_post("novel-post", "旧式长篇", "2027-01-01", section="essays"),
    make_post(
        "photo-notes",
        "拍摄手记",
        "2027-01-01",
        summary="这组照片背后的拍摄记录。",
        tags=["摄影", "手记"],
        cover="images/cover-autumn.svg",
        section="photography",
        topics=["city-walk"],
    ),
    make_post("secret-draft", "未发布草稿", "2027-01-06", draft=True, section="essays"),
    make_post(
        "market-article",
        "市场观察",
        "2026-12-15",
        summary="一篇财经研究示例。",
        tags=["市场"],
        section="economics",
        series="市场观察示例",
        series_order=1,
        topics=["market-watch"],
    ),
]


class PortfolioBase(TempDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.real_before = REAL_WORKS.read_bytes()
        self.base = self.tmp / "site"
        self.base.mkdir(parents=True, exist_ok=True)
        (self.base / "works.json").write_text(
            json.dumps({"works": FIXTURE_WORKS}, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.posts = [dict(post) for post in FIXTURE_POSTS]

    def tearDown(self):
        self.assertEqual(REAL_WORKS.read_bytes(), self.real_before, "真实 works.json 被改动")
        super().tearDown()

    def work(self, work_id: str) -> dict:
        return next(dict(w) for w in works_registry.load_public(self.base) if w["id"] == work_id)

    def clean_base(self, works: list | None = None) -> Path:
        base = self.tmp / f"site-{len(list(self.tmp.iterdir()))}"
        base.mkdir(parents=True, exist_ok=True)
        if works is not None:
            (base / "works.json").write_text(
                json.dumps({"works": works}, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return base


class CatalogTests(PortfolioBase):
    def test_linked_metadata_and_translation_fallback(self):
        legacy = dict(id="linked", title="研究手记", post="report", kind="collection", summary="原文")
        explicit = dict(legacy, id="custom", post="other", category="music", date="2025-01-02")
        base = self.clean_base([legacy, explicit])
        posts = [make_post(slug, "研究", "2027-01-02", section="economics") for slug in ("report", "other")]
        for lang in ("zh", "en"):
            catalog = portfolio.build_catalog(base, iter(posts), lang)
            self.assertEqual(len(catalog), 2)
            self.assertEqual([(e["category"], e["date"]) for e in catalog],
                             [("research", "2027-01-02"), ("music", "2025-01-02")])
            page = portfolio.render_index(base, posts, lang)
            self.assertIn('data-year="2027"', page)
            self.assertEqual("Chinese original" in page, lang == "en")
            self.assertIn('lang="zh-CN">研究手记', page)
            self.assertIn('lang="zh-CN">原文', page)
        hidden = portfolio.build_catalog(base, [dict(posts[0], draft=True)])
        self.assertFalse(any(e["date"] == "2027-01-02" for e in hidden))

    def test_catalog_merges_works_and_unregistered_posts(self):
        catalog = portfolio.build_catalog(self.base, self.posts)
        ids = [entry["id"] for entry in catalog]
        self.assertEqual(
            ids,
            [
                "photo-set-2",
                "photo-set",
                "interactive-demo",
                "old-novel",
                "photo-notes",
                "hello-collection",
                "market-article",
            ],
        )
        # 草稿排除；已被作品引用的文章不重复出现
        self.assertNotIn("secret-draft", ids)
        self.assertNotIn("hello", ids)
        self.assertNotIn("novel-post", ids)
        # 日期倒序；关联作品继承文章日期
        dates = [entry["date"] for entry in catalog]
        non_empty = [d for d in dates if d]
        self.assertEqual(non_empty, sorted(non_empty, reverse=True))
        self.assertTrue(all(dates))
        self.assertEqual(catalog[-1]["id"], "market-article")

    def test_catalog_entry_fields(self):
        catalog = {entry["id"]: entry for entry in portfolio.build_catalog(self.base, self.posts)}
        required = {
            "id",
            "title",
            "title_en",
            "summary",
            "summary_en",
            "kind",
            "kind_label",
            "category",
            "category_label",
            "tags",
            "date",
            "updated",
            "cover",
            "url",
            "detail_url",
            "series",
            "series_order",
            "source",
            "post",
            "interactive",
            "language",
        }
        for entry in catalog.values():
            self.assertTrue(required.issubset(entry.keys()), required - set(entry.keys()))

        photo = catalog["photo-set"]
        self.assertEqual(photo["source"], "work")
        self.assertEqual(photo["kind"], "photography")
        self.assertEqual(photo["kind_label"], "摄影图集")
        self.assertEqual(photo["kind_label_en"], "Photography")
        self.assertEqual(photo["category"], "photography")
        self.assertEqual(photo["category_label"], "摄影")
        self.assertEqual(photo["tags"], ["摄影", "城市"])
        self.assertEqual(photo["date"], "2027-01-03")
        self.assertEqual(photo["updated"], "2027-01-04")
        self.assertEqual(photo["cover"], "static/portfolio/photo-set-cover.jpg")
        self.assertEqual(photo["url"], "works/photo-set.html")
        self.assertEqual(photo["detail_url"], "works/photo-set.html")
        self.assertEqual(photo["series"], "城市散步")
        self.assertEqual(photo["series_order"], 1)
        self.assertEqual(photo["post"], "")
        self.assertEqual(photo["language"], "bilingual")

        interactive = catalog["interactive-demo"]
        self.assertEqual(interactive["kind"], "interactive")
        self.assertEqual(interactive["interactive"]["entry"], "index.html")
        self.assertEqual(interactive["interactive"]["version"], 2)
        self.assertEqual(interactive["url"], "works/interactive-demo.html")

        novel = catalog["old-novel"]
        self.assertEqual(novel["source"], "work")
        self.assertEqual(novel["kind_label"], "长篇小说")
        self.assertEqual(novel["date"], "2027-01-01")
        self.assertEqual(novel["url"], "works/old-novel.html")

        collection = catalog["hello-collection"]
        self.assertEqual(collection["source"], "work")
        self.assertEqual(collection["post"], "hello")
        self.assertEqual(collection["url"], "works/hello-collection.html")

        notes = catalog["photo-notes"]
        self.assertEqual(notes["source"], "article")
        self.assertEqual(notes["kind"], "article")
        self.assertEqual(notes["kind_label"], "文章")
        self.assertEqual(notes["category"], "photography")
        self.assertEqual(notes["category_label"], "摄影")
        self.assertEqual(notes["url"], "posts/photo-notes.html")
        self.assertEqual(notes["detail_url"], "posts/photo-notes.html")
        self.assertEqual(notes["post"], "photo-notes")
        self.assertEqual(notes["topics"], ["city-walk"])
        self.assertEqual(notes["cover"], "images/cover-autumn.svg")
        self.assertEqual(notes["language"], "zh")

        market = catalog["market-article"]
        self.assertEqual(market["category"], "research")
        self.assertEqual(market["category_label"], "研究")
        self.assertEqual(market["topics"], ["market-watch"])

        hello = catalog["hello-collection"]
        self.assertEqual(hello["language"], "zh", "works.json 里显式 language=zh")
        self.assertEqual(hello["cover"], "images/cover-dawn.svg", "绑定文章的作品应继承文章封面")

    def test_article_cover_defaults_and_replacement(self):
        post = {"slug": "2027"}
        self.assertEqual(portfolio.post_cover(post), "images/journal-winter.jpg")
        post["cover"] = "new.jpg"
        self.assertEqual(portfolio.post_cover(post), "images/new.jpg")

    def test_catalog_english_labels(self):
        catalog = {entry["id"]: entry for entry in portfolio.build_catalog(self.base, self.posts, "en")}
        self.assertEqual(catalog["photo-set"]["kind_label"], "Photography")
        self.assertEqual(catalog["photo-set"]["category_label"], "Photography")
        self.assertEqual(catalog["old-novel"]["kind_label"], "Novel")
        self.assertEqual(catalog["photo-notes"]["kind_label"], "Article")
        self.assertEqual(catalog["market-article"]["category_label"], "Research")
        self.assertEqual(catalog["interactive-demo"]["kind_label"], "Interactive Work")

    def test_catalog_without_works_and_with_malformed_works(self):
        base = self.clean_base()
        catalog = portfolio.build_catalog(base, self.posts)
        # 没有 works.json 时，所有已发布文章（含 novel-post）都是独立文章条目
        self.assertEqual(
            [entry["id"] for entry in catalog], ["novel-post", "photo-notes", "hello", "market-article"]
        )
        self.assertTrue(all(entry["source"] == "article" for entry in catalog))
        self.assertEqual(portfolio.build_catalog(base, []), [])
        self.assertEqual(portfolio.build_catalog(base, None), [])
        (base / "works.json").write_text("{broken", encoding="utf-8")
        with self.assertRaises(works_registry.WorkError):
            portfolio.build_catalog(base, self.posts)

    def test_catalog_with_real_posts(self):
        """与真实 build.Post 对象集成：真实 works.json 两条旧作品 + 未登记文章。"""
        base = self.clean_base()
        shutil.copyfile(REAL_WORKS, base / "works.json")
        posts, _drafts = build.load_posts(include_drafts=True)
        catalog = portfolio.build_catalog(base, posts)
        by_id = {entry["id"]: entry for entry in catalog}
        self.assertEqual(by_id["market-watch-sample"]["source"], "work")
        self.assertEqual(by_id["unsospironelcielosereno"]["source"], "work")
        # 示例文章与小说正文已被登记为作品，不重复
        self.assertNotIn("market-watch-sample", [e["id"] for e in catalog if e["source"] == "article"])
        self.assertNotIn("unsospironelcielosereno", [e["id"] for e in catalog if e["source"] == "article"])
        article_slugs = [e["id"] for e in catalog if e["source"] == "article"]
        self.assertIn("hello-world", article_slugs)
        self.assertIn("reading-notes", article_slugs)
        self.assertEqual(len(catalog), len(article_slugs) + 2)
        self.assertTrue(all(entry["url"].endswith(".html") for entry in catalog))


class IndexTests(PortfolioBase):
    def setUp(self):
        super().setUp()
        self.index = portfolio.render_index(self.base, self.posts, "zh", "")

    def test_index_structure_and_search_controls(self):
        html = self.index
        self.assertIn('<section class="portfolio-page" data-portfolio data-lang="zh"', html)
        self.assertIn('data-count-template="共 {n} 部作品"', html)
        self.assertIn("作品集", html)
        self.assertIn('data-portfolio-search-form', html)
        self.assertIn('method="get"', html)
        self.assertIn('name="q"', html)
        self.assertIn("data-portfolio-search", html)
        self.assertIn('type="search"', html)
        self.assertIn("data-portfolio-status", html)
        self.assertIn('role="status"', html)
        self.assertIn("data-portfolio-grid", html)
        self.assertIn("data-portfolio-empty", html)
        self.assertIn("data-portfolio-clear", html)
        self.assertEqual(html.count("data-portfolio-card"), 7)
        self.assertIn('<p class="portfolio-empty" data-portfolio-empty hidden>', html)
        # 无内联脚本、无事件属性、无外链资源
        self.assertNotIn("<script", html.lower())
        self.assertNotIn("<style", html.lower())
        self.assertNotIn("javascript:", html.lower())
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", html), "不应输出内联事件属性")
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)

    def test_card_data_attributes_for_search_and_filters(self):
        html = self.index
        photo_card = re.search(r'<article class="portfolio-card"[^>]*data-id="photo-set"[^>]*>', html)
        self.assertIsNotNone(photo_card)
        tag = photo_card.group(0)
        self.assertIn('data-kind="photography"', tag)
        self.assertIn('data-category="photography"', tag)
        self.assertIn('data-year="2027"', tag)
        self.assertIn('data-series="城市散步"', tag)
        self.assertIn('data-source="work"', tag)
        self.assertIn("data-search=", tag)
        search_attr = re.search(r'data-search="([^"]*)"', tag).group(1)
        for token in ("城市散步", "city walks", "摄影", "photography", "城市"):
            self.assertIn(token, search_attr, f"data-search 应包含 {token}")
        self.assertEqual(search_attr, search_attr.lower())
        market_card = re.search(r'<article class="portfolio-card"[^>]*data-id="market-article"[^>]*>', html)
        self.assertIsNotNone(market_card)
        self.assertIn('data-topics="market-watch"', market_card.group(0))
        self.assertIn('data-kind="article"', market_card.group(0))
        self.assertIn('data-year="2026"', market_card.group(0))
        draft_card = re.search(r'data-id="secret-draft"', html)
        self.assertIsNone(draft_card)
        self.assertNotIn("未发布草稿", html)

    def test_filter_links_for_kind_category_year_series_topic(self):
        html = self.index
        for group in ("kind", "category", "year", "series", "topic"):
            self.assertIn(f'data-portfolio-filter="{group}"', html, f"缺少 {group} 筛选")
            self.assertIn(f'data-portfolio-group="{group}"', html)
        self.assertIn('href="?kind=photography"', html)
        self.assertIn('data-value="photography"', html)
        self.assertIn('href="?category=photography"', html)
        self.assertIn('href="?year=2027"', html)
        self.assertIn('href="?year=2026"', html)
        self.assertIn('href="?series=%E5%9F%8E%E5%B8%82%E6%95%A3%E6%AD%A5"', html)
        self.assertIn('href="?topic=market-watch"', html)
        self.assertIn('href="?topic=city-walk"', html)
        self.assertIn('aria-pressed="false"', html)
        self.assertIn("类型", html)
        self.assertIn("分类", html)
        self.assertIn("年份", html)
        self.assertIn("系列", html)
        self.assertIn("专题", html)
        # 年份倒序：2027 在 2026 之前
        self.assertLess(html.index('data-value="2027"'), html.index('data-value="2026"'))

    def test_cards_contain_cover_title_summary_tags(self):
        html = self.index
        self.assertIn('src="static/portfolio/photo-set-cover.jpg"', html)
        self.assertIn('src="static/images/cover-autumn.svg"', html, "文章封面应解析到 static/images/")
        self.assertIn('src="static/images/cover-dawn.svg"', html, "绑定文章的作品应继承文章封面")
        self.assertIn("城市散步：胶片的十二个瞬间", html)
        self.assertIn("City Walks: Twelve Frames on Film", html)
        self.assertIn("一组关于城市光线与影子的摄影图集。", html)
        self.assertIn("#摄影", html)
        self.assertIn('href="works/photo-set.html"', html)
        self.assertIn('href="posts/photo-notes.html"', html)
        self.assertIn('href="works/interactive-demo.html"', html)
        self.assertIn('href="posts/market-article.html"', html)
        # 旧式作品没有封面时使用字形占位
        self.assertIn("portfolio-card-cover--fallback", html)

    def test_english_index_and_asset_root(self):
        html = portfolio.render_index(self.base, self.posts, "en", "")
        self.assertIn('data-lang="en"', html)
        self.assertIn('data-count-template="{n} works"', html)
        self.assertIn("Portfolio", html)
        self.assertIn("Search works", html)
        self.assertIn("All works", html)
        self.assertIn('data-kind="photography"', html)
        self.assertIn(">Photography</span>", html)
        self.assertIn('src="../static/portfolio/photo-set-cover.jpg"', html)
        self.assertIn('src="../static/images/cover-autumn.svg"', html)
        self.assertIn('href="works/photo-set.html"', html)
        self.assertIn('href="posts/photo-notes.html"', html)
        self.assertIn(">Portfolio</h1>", html)
        self.assertNotIn(">全部作品</h2>", html)
        self.assertNotIn(">作品集</h1>", html)

    def test_root_prefix(self):
        html = portfolio.render_index(self.base, self.posts, "zh", "..")
        self.assertIn('href="../works/photo-set.html"', html)
        self.assertIn('href="../posts/photo-notes.html"', html)
        self.assertIn('src="../static/portfolio/photo-set-cover.jpg"', html)

    def test_empty_catalog(self):
        base = self.clean_base(works=[])
        html = portfolio.render_index(base, [], "zh", "")
        self.assertIn("还没有公开的作品", html)
        self.assertIn("data-portfolio-empty", html)
        self.assertNotIn("data-portfolio-card", html)
        self.assertNotIn("data-portfolio-search-form", html)
        self.assertNotIn("data-portfolio-filter", html)

    def test_malformed_works_degrades_to_articles(self):
        base = self.clean_base()
        (base / "works.json").write_text("{broken", encoding="utf-8")
        html = portfolio.render_index(base, self.posts, "zh", "")
        self.assertIn('data-id="photo-notes"', html)
        self.assertNotIn("data-id=\"photo-set\"", html)
        self.assertNotIn("secret-draft", html)

    def test_html_escaping_in_index(self):
        evil_work = make_work(
            id="evil-work",
            title='<script>alert("x")</script> & "引号"',
            title_en='"><img src=x onerror=alert(1)>',
            summary='<img src=x onerror="alert(1)"> 摘要 & <b>粗体</b>',
            summary_en="<svg onload=alert(1)>",
            kind="original",
            category="original",
            tags=["<b>标签</b>", '"><script>'],
            tags_en=["<i>tag</i>"],
            series='"><script>alert(2)</script>',
            date="2027-01-07",
            cover="javascript:alert(1)",
            post="",
            downloads=[],
            related=[],
        )
        base = self.clean_base(works=[evil_work])
        html = portfolio.render_index(base, [], "zh", "")
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("<svg onload", html)
        self.assertNotIn("<b>标签</b>", html)
        self.assertNotIn("<i>tag</i>", html)
        self.assertNotIn("javascript:alert", html.lower())
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertIn("&lt;b&gt;标签&lt;/b&gt;", html)
        # 危险 cover 不生成 img，回退到字形封面
        self.assertNotIn("<img", html)
        self.assertIn("portfolio-card-cover--fallback", html)
        self.assertIsNone(re.search(r"<script", html, re.IGNORECASE))
        self.assertIsNone(re.search(r"\son[a-z]+\s*=\s*\"", html))


class DetailTests(PortfolioBase):
    def test_linked_post_cover_is_used_when_work_cover_is_empty(self):
        html = portfolio.render_work_detail(self.work("hello-collection"), self.posts, self.base, "zh", "..")
        self.assertIsNotNone(html)
        self.assertIn('src="../static/images/cover-dawn.svg"', html)
        self.assertIn("portfolio-detail-cover", html)
        self.assertIn("portfolio-detail-hero--with-cover", html)

    def test_legacy_works_return_none(self):
        raw_novel = next(w for w in json.loads((self.base / "works.json").read_text(encoding="utf-8"))["works"] if w["id"] == "old-novel")
        self.assertIsNone(portfolio.render_work_detail(raw_novel, self.posts, self.base))
        self.assertIsNone(portfolio.render_work_detail(self.work("old-novel"), self.posts, self.base, "zh", ".."))
        self.assertIsNone(portfolio.render_work_detail(self.work("old-novel"), self.posts, self.base, "en", ".."))
        # 不在 works.json 中的纯旧式形状（只有 library schema 字段）也回退
        legacy_only = {
            "id": "legacy-only",
            "title": "旧式作品",
            "kind": "novel",
            "post": "novel-post",
            "status": "连载",
            "description": "旧式描述",
            "cover": "static/images/journal-river.jpg",
        }
        self.assertIsNone(portfolio.render_work_detail(legacy_only, self.posts, self.base))
        # 真实仓库两条旧作品（规范化后）也必须回退
        posts, _ = build.load_posts(include_drafts=True)
        for work in works_registry.load_public(REPO_ROOT):
            self.assertIsNone(
                portfolio.render_work_detail(work, posts, REPO_ROOT),
                f"旧式作品 {work['id']} 应回退 library.work_page",
            )
        self.assertIsNone(portfolio.render_work_detail("not a dict", self.posts, self.base))  # type: ignore[arg-type]

    def test_new_style_novel_with_new_fields_is_not_legacy(self):
        novel = {
            "id": "brand-new-novel",
            "title": "新式小说",
            "title_en": "New Novel",
            "kind": "novel",
            "post": "novel-post",
            "date": "2027-01-01",
            "tags": ["小说"],
            "summary": "新式作品简介。",
            "version": 1,
        }
        detail = portfolio.render_work_detail(novel, self.posts, self.base, "zh", "..")
        self.assertIsNotNone(detail)
        self.assertIn("新式小说", detail)
        self.assertIn('href="../posts/novel-post.html"', detail, "post-backed 作品应给文章链接")
        # 有 date 但没有 post 的新式小说也能渲染
        novel.pop("post")
        detail = portfolio.render_work_detail(novel, self.posts, self.base, "zh", "..")
        self.assertIsNotNone(detail)
        self.assertNotIn("阅读文章", detail)

    def test_photography_detail(self):
        detail = portfolio.render_work_detail(self.work("photo-set"), self.posts, self.base, "zh", "..")
        self.assertIsNotNone(detail)
        html = detail
        self.assertIn('<article class="portfolio-detail" data-portfolio-detail data-work-id="photo-set"', html)
        self.assertIn('data-kind="photography"', html)
        self.assertIn('<h1 class="portfolio-detail-title" lang="zh-CN">城市散步：胶片的十二个瞬间</h1>', html)
        self.assertIn('<p class="portfolio-detail-title-alt" lang="en">City Walks: Twelve Frames on Film</p>', html)
        self.assertIn("一组关于城市光线与影子的摄影图集。", html)
        self.assertIn("A photo series about light and shadow in the city.", html)
        self.assertIn('src="../static/portfolio/photo-set-cover.jpg"', html)
        self.assertIn("portfolio-detail-cover", html)
        # 元数据 / 版本 / 日期
        self.assertIn("类型", html)
        self.assertIn("摄影图集", html)
        self.assertIn("2027-01-03", html)
        self.assertIn("2027-01-04", html)
        self.assertIn("v2", html)
        self.assertIn("测试作者", html)
        self.assertIn("城市散步 · 1", html)
        # 标签
        self.assertIn("#摄影", html)
        self.assertIn("#城市", html)
        # 简介 / 下载 / 制作说明 / 许可
        self.assertIn("这组照片拍摄于清晨与黄昏之间", html)
        self.assertIn("Shot between dawn and dusk", html)
        self.assertIn("下载", html)
        self.assertIn('href="../static/portfolio/photo-set.pdf" download', html)
        self.assertIn("图集 PDF", html)
        self.assertIn("2.0 KiB", html)
        self.assertIn("制作说明", html)
        self.assertIn("摄影与后期：测试作者", html)
        self.assertIn("许可", html)
        self.assertIn("CC BY-NC-SA 4.0", html)
        # 相关作品：显式 related 优先，其次同系列/同标签；不含自身
        self.assertIn('id="portfolio-related-title">相关作品</h2>', html)
        self.assertIn('href="../works/interactive-demo.html"', html)
        self.assertIn('href="../works/photo-set-2.html"', html)
        self.assertNotIn('href="../works/photo-set.html"', html)
        # 非交互作品不渲染 iframe
        self.assertNotIn("<iframe", html)
        self.assertNotIn("<script", html.lower())
        self.assertIn('href="../works.html"', html)
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", html))

    def test_interactive_detail_iframe_and_sandbox(self):
        detail = portfolio.render_work_detail(self.work("interactive-demo"), self.posts, self.base, "zh", "..")
        self.assertIsNotNone(detail)
        html = detail
        self.assertIn("<iframe", html)
        iframe = re.search(r"<iframe\b[^>]*>", html).group(0)
        self.assertIn('src="../static/interactive/interactive-demo/index.html"', iframe)
        self.assertIn('sandbox="allow-scripts"', iframe)
        self.assertIn('loading="lazy"', iframe)
        self.assertIn('allow="autoplay"', iframe)
        self.assertIn("allowfullscreen", iframe)
        self.assertIn('referrerpolicy="no-referrer"', iframe)
        self.assertIn('title="交互示例：声音与光（交互作品）"', iframe)
        self.assertNotIn("allow-same-origin", iframe)
        self.assertNotIn("allow-top-navigation", iframe)
        self.assertNotIn("allow-popups", iframe)
        self.assertNotIn("srcdoc", iframe)
        self.assertEqual(html.count("<iframe"), 1)
        # 全屏链接：同源新窗口，带 rel=noopener
        self.assertIn(
            '<a class="button button--line" href="../static/interactive/interactive-demo/index.html" target="_blank" rel="noopener noreferrer">全屏打开',
            html,
        )
        self.assertIn("交互作品", html)
        self.assertIn("sandbox=&quot;allow-scripts&quot;", html, "沙箱说明文字应转义引号")
        # 元数据 / 简介 / 版本 / 下载 / 许可 / 制作说明 / 相关
        self.assertIn("v3", html)
        self.assertIn("交互", html)
        self.assertIn("在浏览器里播放合成音色", html)
        self.assertIn('href="../static/interactive/interactive-demo/source.zip" download', html)
        self.assertIn("源码包", html)
        self.assertIn("MIT", html)
        self.assertIn("使用 Web Audio API 制作。", html)
        self.assertIn('href="../works/photo-set.html"', html)
        self.assertNotIn('href="../works/interactive-demo.html"', html)
        self.assertNotIn("<script", html.lower())

    def test_interactive_english_asset_root_and_labels(self):
        detail = portfolio.render_work_detail(self.work("interactive-demo"), self.posts, self.base, "en", "..")
        self.assertIsNotNone(detail)
        html = detail
        iframe = re.search(r"<iframe\b[^>]*>", html).group(0)
        self.assertIn('src="../../static/interactive/interactive-demo/index.html"', iframe)
        self.assertIn('title="Interactive Demo: Sound and Light (interactive work)"', iframe)
        self.assertIn('<h1 class="portfolio-detail-title" lang="en">Interactive Demo: Sound and Light</h1>', html)
        self.assertIn('class="portfolio-detail-title-alt" lang="zh-CN"', html)
        self.assertIn("Open full screen", html)
        self.assertIn("Downloads", html)
        self.assertIn("Licence", html)
        self.assertIn("Related works", html)
        self.assertIn("Source bundle", html)
        self.assertIn('href="../../static/interactive/interactive-demo/source.zip" download', html)
        self.assertIn('href="../works/photo-set.html"', html)
        self.assertIn("Production notes", html)
        self.assertNotIn("全屏打开", html)

    def test_interactive_entry_traversal_falls_back(self):
        for entry in ("../../evil.html", "/etc/passwd", "..\\..\\evil.html", "a/../../evil.html"):
            with self.subTest(entry=entry):
                work = self.work("interactive-demo")
                work["interactive"] = dict(work["interactive"], entry=entry)
                detail = portfolio.render_work_detail(work, self.posts, self.base, "zh", "..")
                self.assertIsNotNone(detail)
                iframe = re.search(r"<iframe\b[^>]*>", detail).group(0)
                self.assertIn('src="../static/interactive/interactive-demo/index.html"', iframe)
                self.assertNotIn("evil", detail)
                self.assertNotIn("/etc/passwd", detail)
                self.assertNotIn("..\\", detail)

    def test_post_backed_article_link_only_when_post_is_public(self):
        detail = portfolio.render_work_detail(self.work("hello-collection"), self.posts, self.base, "zh", "..")
        self.assertIsNotNone(detail)
        self.assertIn('href="../posts/hello.html"', detail)
        self.assertIn("阅读文章", detail)
        self.assertNotIn("<iframe", detail)
        # 文章被标为草稿或不在列表里 → 不输出文章链接，避免泄露草稿入口
        draft_posts = [dict(post, draft=True) if post["slug"] == "hello" else post for post in self.posts]
        detail = portfolio.render_work_detail(self.work("hello-collection"), draft_posts, self.base, "zh", "..")
        self.assertNotIn("../posts/hello.html", detail)
        self.assertNotIn("阅读文章", detail)
        detail = portfolio.render_work_detail(self.work("hello-collection"), [], self.base, "zh", "..")
        self.assertNotIn("../posts/hello.html", detail)
        # 英文页文章链接与标签
        detail_en = portfolio.render_work_detail(self.work("hello-collection"), self.posts, self.base, "en", "..")
        self.assertIn('href="../posts/hello.html"', detail_en)
        self.assertIn("Read the article", detail_en)
        self.assertIn("Hello Collection", detail_en)

    def test_external_and_unsafe_downloads(self):
        work = self.work("photo-set")
        work["downloads"] = [
            {"label": "外链 PDF", "label_en": "External PDF", "path": "https://example.com/files/paper.pdf", "kind": "pdf", "size": 0},
            {"label": "危险", "path": "javascript:alert(1)", "kind": "file"},
            {"label": "穿越", "path": "../../secret.txt", "kind": "file"},
            {"label": "协议相对", "path": "//evil.example/x.zip", "kind": "zip"},
            {"label": "本地 EPUB", "path": "works/photo-set.epub", "kind": "epub", "size": 1024},
        ]
        work["epub"] = "works/photo-set.epub"
        detail = portfolio.render_work_detail(work, self.posts, self.base, "zh", "..")
        self.assertIn('href="https://example.com/files/paper.pdf" download target="_blank" rel="noopener noreferrer"', detail)
        self.assertIn('href="../works/photo-set.epub" download', detail)
        self.assertEqual(detail.count('href="../works/photo-set.epub"'), 1, "epub 与 downloads 重复时应去重")
        self.assertNotIn("javascript:alert", detail)
        self.assertNotIn("../../secret.txt", detail)
        self.assertNotIn("evil.example", detail)
        self.assertIn("EPUB", detail)

    def test_detail_html_escaping(self):
        evil = make_work(
            id="evil-detail",
            title='<script>alert("t")</script>',
            title_en='"><img src=x onerror=alert(1)>',
            summary='<img src=x onerror="alert(1)">',
            summary_en="<svg onload=alert(1)>",
            description="<script>alert('d')</script> 描述",
            description_en='<iframe src="https://evil.example"></iframe>',
            kind="original",
            category="original",
            tags=["<b>tag</b>"],
            tags_en=['"><script>'],
            series='<script>alert("s")</script>',
            cover='javascript:alert(1)',
            license='<script>alert("l")</script>',
            credits='<img src=x onerror=alert(1)>',
            downloads=[{"label": "<script>alert(1)</script>", "path": "static/portfolio/a.pdf", "kind": "pdf", "size": 1}],
            related=[],
            post="",
            date="2027-01-07",
            updated="2027-01-07",
            version=1,
            author='<script>alert("a")</script>',
            language="zh",
        )
        detail = portfolio.render_work_detail(evil, self.posts, self.base, "zh", "..")
        self.assertIsNotNone(detail)
        html = detail
        self.assertNotIn("<script>alert", html)
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("<svg onload", html)
        self.assertNotIn("<iframe src=\"https://evil.example\"", html)
        self.assertNotIn("<b>tag</b>", html)
        self.assertNotIn("javascript:alert", html.lower())
        self.assertIn("&lt;script&gt;alert(&quot;t&quot;)&lt;/script&gt;", html)
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", html)
        self.assertIn("&lt;iframe src=&quot;https://evil.example&quot;&gt;&lt;/iframe&gt;", html)
        self.assertIsNone(re.search(r"<script", html, re.IGNORECASE))
        self.assertIsNone(re.search(r"\son[a-z]+\s*=\s*\"", html))
        # 危险 cover 不渲染 <img>；没有相关作品时不输出相关区
        self.assertNotIn("<img", html)
        self.assertNotIn("portfolio-related", html)

    def test_interactive_title_escaping_in_iframe(self):
        work = self.work("interactive-demo")
        work["title"] = 'A "quoted" <script>alert(1)</script> work'
        detail = portfolio.render_work_detail(work, self.posts, self.base, "zh", "..")
        iframe = re.search(r"<iframe\b[^>]*>", detail).group(0)
        self.assertNotIn("<script>", iframe)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", iframe)
        self.assertIn("&quot;quoted&quot;", iframe)
        self.assertNotIn("<script>", detail.lower())

    def test_minimal_work_without_optional_sections(self):
        work = {
            "id": "minimal",
            "title": "最小作品",
            "kind": "original",
            "date": "2027-01-08",
            "category": "original",
            "version": 1,
        }
        detail = portfolio.render_work_detail(work, [], self.base, "zh", "..")
        self.assertIsNotNone(detail)
        self.assertIn("最小作品", detail)
        self.assertNotIn("<iframe", detail)
        self.assertNotIn("portfolio-downloads", detail)
        self.assertNotIn("portfolio-license", detail)
        self.assertNotIn("portfolio-credits", detail)
        self.assertNotIn("portfolio-related", detail)
        self.assertNotIn("<img", detail)


class CrossLinkTests(PortfolioBase):
    def test_post_work_links(self):
        hello = next(post for post in self.posts if post["slug"] == "hello")
        markup = portfolio.post_work_links(hello, self.base)
        self.assertIn('<aside class="post-work-links"', markup)
        self.assertIn("data-post-work-links", markup)
        self.assertIn("收录于作品集", markup)
        self.assertIn('href="../works/hello-collection.html"', markup)
        self.assertIn('data-work-id="hello-collection"', markup)
        self.assertIn("文章合集", markup)
        self.assertIn("作品集", markup, "collection 的 kind 标签")
        self.assertEqual(markup.count("<li"), 1)

        novel_post = next(post for post in self.posts if post["slug"] == "novel-post")
        markup = portfolio.post_work_links(novel_post, self.base, root="")
        self.assertIn('href="works/old-novel.html"', markup)
        self.assertIn("旧式长篇", markup)

        notes = next(post for post in self.posts if post["slug"] == "photo-notes")
        self.assertEqual(portfolio.post_work_links(notes, self.base), "")

        draft = dict(hello, draft=True)
        self.assertEqual(portfolio.post_work_links(draft, self.base), "")
        self.assertEqual(portfolio.post_work_links(None, self.base), "")
        self.assertEqual(portfolio.post_work_links({"slug": ""}, self.base), "")

    def test_post_work_links_english_context(self):
        hello = next(post for post in self.posts if post["slug"] == "hello")
        with language(True):
            markup = portfolio.post_work_links(hello, self.base)
        self.assertIn("In the portfolio", markup)
        self.assertIn("Hello Collection", markup)
        self.assertIn('href="../works/hello-collection.html"', markup)
        self.assertNotIn("收录于作品集", markup)

    def test_post_work_links_real_repo(self):
        post = build.read_post(REPO_ROOT / "posts" / "2027-01-02-market-watch-sample.md")
        markup = portfolio.post_work_links(post, REPO_ROOT)
        self.assertIn('href="../works/market-watch-sample.html"', markup)
        self.assertIn("市场观察示例集", markup)

    def test_related_markup(self):
        markup = portfolio.related_markup(self.work("photo-set"), self.base, "zh", "..")
        self.assertIn('<section class="portfolio-related"', markup)
        self.assertIn('id="portfolio-related-title">相关作品</h2>', markup)
        self.assertIn('href="../works/interactive-demo.html"', markup)
        self.assertIn('href="../works/photo-set-2.html"', markup)
        self.assertNotIn('href="../works/photo-set.html"', markup)
        self.assertEqual(markup.count("data-portfolio-card"), 2)
        self.assertLess(markup.index("interactive-demo"), markup.index("photo-set-2"), "显式 related 优先")
        self.assertIn('href="../works.html"', markup)

        markup_en = portfolio.related_markup(self.work("photo-set"), self.base, "en", "..")
        self.assertIn("Related works", markup_en)
        self.assertIn("All works", markup_en)
        self.assertIn("City Walks II: Glass After Rain", markup_en)

        # 没有相关项 → 空串
        lonely = {"id": "lonely-work", "title": "孤立作品", "kind": "original", "category": "original", "tags": ["孤岛"]}
        self.assertEqual(portfolio.related_markup(lonely, self.base), "")
        self.assertEqual(portfolio.related_markup("bad", self.base), "")  # type: ignore[arg-type]
        # 空 works.json → 空串
        empty = self.clean_base(works=[])
        self.assertEqual(portfolio.related_markup(self.work("photo-set"), empty), "")

    def test_related_markup_escapes_titles(self):
        works = [
            make_work(id="anchor", series="同一系列", tags=["共享"], related=[]),
            make_work(
                id="evil-related",
                title='<script>alert("r")</script>',
                title_en='"><img src=x onerror=alert(1)>',
                series="同一系列",
                tags=["共享"],
                summary="<b>坏摘要</b>",
                cover="javascript:alert(1)",
                downloads=[],
                related=[],
            ),
        ]
        base = self.clean_base(works=works)
        markup = portfolio.related_markup(works[0], base, "zh", "..")
        self.assertIn("evil-related", markup)
        self.assertNotIn("<script>alert", markup)
        self.assertNotIn("<img src=x", markup)
        self.assertNotIn("<b>坏摘要</b>", markup)
        self.assertIn("&lt;script&gt;alert(&quot;r&quot;)&lt;/script&gt;", markup)
        self.assertIsNone(re.search(r"<script", markup, re.IGNORECASE))


class AssetsTests(unittest.TestCase):
    def test_portfolio_assets_paths(self):
        with language(False):
            css, js = portfolio.portfolio_assets("")
            self.assertEqual(css, '<link rel="stylesheet" href="static/portfolio.css">')
            self.assertEqual(js, '<script src="static/portfolio.js" defer></script>')
            self.assertEqual(portfolio.portfolio_css(""), css)
            css, js = portfolio.portfolio_assets("..")
            self.assertEqual(css, '<link rel="stylesheet" href="../static/portfolio.css">')
            self.assertEqual(js, '<script src="../static/portfolio.js" defer></script>')
            css, js = portfolio.portfolio_assets("/")
            self.assertEqual(css, '<link rel="stylesheet" href="/static/portfolio.css">')
            self.assertEqual(js, '<script src="/static/portfolio.js" defer></script>')
        with language(True):
            css, js = portfolio.portfolio_assets("")
            self.assertEqual(css, '<link rel="stylesheet" href="../static/portfolio.css">')
            self.assertEqual(js, '<script src="../static/portfolio.js" defer></script>')
            css, js = portfolio.portfolio_assets("../")
            self.assertEqual(css, '<link rel="stylesheet" href="../../static/portfolio.css">')
            self.assertEqual(js, '<script src="../../static/portfolio.js" defer></script>')

    def test_static_files_exist_and_no_inline_script_in_outputs(self):
        self.assertTrue(PORTFOLIO_JS.is_file(), "缺少 static/portfolio.js")
        self.assertTrue(PORTFOLIO_CSS.is_file(), "缺少 static/portfolio.css")
        self.assertGreater(PORTFOLIO_JS.stat().st_size, 1000)
        self.assertGreater(PORTFOLIO_CSS.stat().st_size, 2000)


class CssContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = PORTFOLIO_CSS.read_text(encoding="utf-8")

    def test_uses_site_variables_with_fallbacks(self):
        for token in ("var(--paper", "var(--ink", "var(--ink-soft", "var(--accent", "var(--line", "var(--paper-raised"):
            self.assertIn(token, self.css, f"CSS 应沿用 {token}")
        self.assertIn("var(--paper, #f4f0e6)", self.css, "变量应带暖纸 fallback")
        self.assertIn("var(--accent, #c55336)", self.css)

    def test_dark_theme(self):
        self.assertIn('[data-theme="dark"]', self.css)
        self.assertIn('[data-theme="dark"] .portfolio-card', self.css)
        self.assertIn('[data-theme="dark"] .portfolio-stage-frame', self.css)
        self.assertIn("var(--paper-deep, #0c110d)", self.css)

    def test_mobile_390_no_overflow_rules(self):
        self.assertIn("@media (max-width: 390px)", self.css)
        block_start = self.css.index("@media (max-width: 390px)")
        block = self.css[block_start : block_start + 1800]
        self.assertIn("grid-template-columns: minmax(0, 1fr)", block)
        self.assertIn("overflow-wrap", self.css)
        self.assertIn("min-width: 0", self.css)
        self.assertIn(".portfolio-page,\n  .portfolio-detail {\n    padding-left: 1rem;", block)
        # 隐藏属性必须真正生效（作者 display 规则会覆盖 UA 的 [hidden]）
        self.assertIn(".portfolio-card[hidden]", self.css)
        self.assertIn(".portfolio-empty[hidden]", self.css)
        self.assertIn(".portfolio-search-clear[hidden]", self.css)

    def test_focus_visible_and_reduced_motion(self):
        self.assertIn(":focus-visible", self.css)
        self.assertIn("outline: 2px solid var(--accent, #c55336)", self.css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css)
        reduced = self.css[self.css.index("@media (prefers-reduced-motion: reduce)") :]
        self.assertIn("transition: none !important", reduced)
        self.assertIn("transform: none", reduced)

    def test_iframe_and_article_blocks_styled(self):
        for selector in (
            ".portfolio-stage-frame iframe",
            ".portfolio-card",
            ".portfolio-grid",
            ".portfolio-facts",
            ".portfolio-download-link",
            ".post-work-links",
            ".post-references",
            ".post-reference-title a",
        ):
            self.assertIn(selector, self.css, f"缺少样式 {selector}")

    def test_no_external_resources(self):
        lowered = self.css.lower()
        for forbidden in ("@import", "url(http", "https://", "http://", "fonts.googleapis", "fonts.gstatic", "cdn.", "expression("):
            self.assertNotIn(forbidden, lowered, f"CSS 不应包含 {forbidden}")
        self.assertNotIn("<script", lowered)
        self.assertIn("@media print", self.css)


class JsContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = PORTFOLIO_JS.read_text(encoding="utf-8")

    def test_uses_safe_dom_apis_and_url_sync(self):
        for token in (
            "URLSearchParams",
            "replaceState",
            "pushState",
            "popstate",
            "aria-pressed",
            "textContent",
            "classList",
            "hidden",
            "data-portfolio-card",
            "data-portfolio-filter",
            "data-portfolio-search",
            "data-search",
            "data-topics",
            "data-kind",
            "data-category",
            "data-year",
            "data-series",
            "Escape",
            'event.key === "/"',
        ):
            self.assertIn(token, self.js, f"JS 应包含 {token}")

    def test_no_unsafe_or_external_apis(self):
        lowered = self.js.lower()
        for forbidden in (
            "innerhtml",
            "outerhtml",
            "insertadjacenthtml",
            "document.write",
            "eval(",
            "new function",
            "fetch(",
            "xmlhttprequest",
            "websocket",
            "sendbeacon",
            "http://",
            "https://",
            "localstorage",
            "sessionstorage",
            "document.cookie",
            "import(",
            "<script",
            "javascript:",
        ):
            self.assertNotIn(forbidden, lowered, f"JS 不应包含 {forbidden}")
        self.assertNotIn("onclick=", lowered)
        self.assertNotIn("onerror=", lowered)

    def test_js_syntax_with_node(self):
        if not NODE:
            self.skipTest("未找到 node，跳过 JS 语法检查")
        result = subprocess.run(
            [NODE, "--check", str(PORTFOLIO_JS)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, 0, f"node --check 失败：{result.stderr}")

    def test_js_behaviour_with_dom_stub(self):
        if not NODE:
            self.skipTest("未找到 node，跳过 JS 行为小测")
        # 用系统临时目录，不污染工作树。
        temp_dir = Path(tempfile.mkdtemp(prefix="edward-portfolio-js-"))
        self.addCleanup(shutil.rmtree, temp_dir, True)
        script_path = temp_dir / "harness.cjs"
        script_path.write_text(NODE_HARNESS, encoding="utf-8")
        result = subprocess.run(
            [NODE, str(script_path), str(PORTFOLIO_JS)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(temp_dir),
        )
        self.assertEqual(result.returncode, 0, f"Node 行为测试失败：{result.stderr}\n{result.stdout}")
        data = json.loads(result.stdout)

        basic = data["basic"]
        self.assertEqual(basic["initial"]["visible"], [True, True])
        self.assertEqual(basic["initial"]["status"], "共 2 部作品")
        self.assertTrue(basic["initial"]["emptyHidden"])
        self.assertTrue(basic["initial"]["clearHidden"])
        self.assertEqual(basic["initial"]["search"], "")
        self.assertEqual(basic["initial"]["pressed"], ["true", "false", "false", "false", "true", "false"])

        self.assertEqual(basic["afterQuery"]["visible"], [True, False])
        self.assertEqual(basic["afterQuery"]["status"], "共 1 部作品")
        self.assertTrue(basic["afterQuery"]["emptyHidden"])
        self.assertFalse(basic["afterQuery"]["clearHidden"])
        self.assertEqual(basic["afterQuery"]["search"], "?q=%E5%9F%8E%E5%B8%82")

        self.assertEqual(basic["afterNoMatch"]["visible"], [False, False])
        self.assertEqual(basic["afterNoMatch"]["status"], "共 0 部作品")
        self.assertFalse(basic["afterNoMatch"]["emptyHidden"], "无结果时应显示提示")
        self.assertEqual(basic["afterNoMatch"]["search"], "?q=zzz-no-match")

        self.assertEqual(basic["afterKindClick"]["visible"], [True, False])
        self.assertEqual(basic["afterKindClick"]["search"], "?kind=photography")
        self.assertEqual(basic["afterKindClick"]["pressed"], ["false", "true", "false", "false", "true", "false"])
        self.assertEqual(basic["afterKindClick"]["status"], "共 1 部作品")
        self.assertFalse(basic["afterKindClick"]["clearHidden"])

        self.assertEqual(basic["afterKindToggleOff"]["visible"], [True, True])
        self.assertEqual(basic["afterKindToggleOff"]["search"], "")
        self.assertEqual(basic["afterKindToggleOff"]["pressed"][0], "true")
        self.assertTrue(basic["afterKindToggleOff"]["clearHidden"])

        self.assertEqual(basic["afterYearClick"]["search"], "?year=2027")
        self.assertEqual(basic["afterYearClick"]["pressed"][3], "true")
        self.assertEqual(basic["afterYearAll"]["search"], "")
        self.assertEqual(basic["afterYearAll"]["pressed"][3], "false")
        self.assertEqual(basic["afterYearAll"]["pressed"][4], "true")

        self.assertEqual(basic["afterTopicClick"]["visible"], [False, True])
        self.assertEqual(basic["afterTopicClick"]["search"], "?topic=sound")
        self.assertEqual(basic["afterTopicClick"]["status"], "共 1 部作品")
        self.assertEqual(basic["afterTopicClick"]["pressed"][5], "true")
        self.assertEqual(basic["afterTopicToggleOff"]["visible"], [True, True])
        self.assertEqual(basic["afterTopicToggleOff"]["search"], "")
        self.assertTrue(basic["afterTopicToggleOff"]["clearHidden"])

        self.assertTrue(basic["afterSlash"], '"/" 快捷键应聚焦搜索框')
        self.assertEqual(basic["afterEscape"]["visible"], [True, True])
        self.assertEqual(basic["afterEscape"]["inputValue"], "")
        self.assertEqual(basic["afterEscape"]["search"], "")
        self.assertEqual(basic["afterEscape"]["status"], "共 2 部作品")

        self.assertEqual(basic["afterPopstate"]["visible"], [True, False])
        self.assertEqual(basic["afterPopstate"]["pressed"], ["false", "true", "false", "false", "true", "false"])

        prefilled = data["prefilled"]
        self.assertEqual(prefilled["initial"]["visible"], [False, True])
        self.assertEqual(prefilled["initial"]["status"], "共 1 部作品")
        self.assertEqual(prefilled["initial"]["inputValue"], "interactive")
        self.assertEqual(prefilled["initial"]["search"], "?q=interactive&kind=interactive")
        self.assertEqual(prefilled["initial"]["pressed"], ["false", "false", "true", "false", "true", "false"])
        self.assertFalse(prefilled["initial"]["clearHidden"])


NODE_HARNESS = r"""
"use strict";
const fs = require("fs");
const vm = require("vm");
const source = fs.readFileSync(process.argv[2], "utf8");

function El(attrs) {
  this.attrs = attrs || {};
  this.hidden = false;
  this.value = "";
  this.textContent = "";
  this.focused = false;
  this.listeners = {};
  var self = this;
  this.classList = {
    _set: new Set(),
    add: function (name) { self.classList._set.add(name); },
    remove: function (name) { self.classList._set.delete(name); },
    contains: function (name) { return self.classList._set.has(name); }
  };
}
El.prototype.getAttribute = function (key) {
  return Object.prototype.hasOwnProperty.call(this.attrs, key) ? this.attrs[key] : null;
};
El.prototype.setAttribute = function (key, value) { this.attrs[key] = String(value); };
El.prototype.addEventListener = function (type, handler) {
  (this.listeners[type] = this.listeners[type] || []).push(handler);
};
El.prototype.dispatch = function (type, event) {
  var ev = event || {};
  if (!ev.preventDefault) { ev.preventDefault = function () { ev.defaultPrevented = true; }; }
  (this.listeners[type] || []).forEach(function (handler) { handler(ev); });
  return ev;
};
El.prototype.focus = function () { this.focused = true; };
El.prototype.select = function () {};
El.prototype.blur = function () { this.focused = false; };

function run(initialSearch) {
  var input = new El({ "data-portfolio-search": "" });
  var form = new El({ "data-portfolio-search-form": "" });
  var clear = new El({ "data-portfolio-clear": "" });
  clear.hidden = true;
  var status = new El({ "data-portfolio-status": "" });
  var empty = new El({ "data-portfolio-empty": "" });
  empty.hidden = true;
  var chips = [
    new El({ "data-portfolio-filter": "kind", "data-value": "" }),
    new El({ "data-portfolio-filter": "kind", "data-value": "photography" }),
    new El({ "data-portfolio-filter": "kind", "data-value": "interactive" }),
    new El({ "data-portfolio-filter": "year", "data-value": "2027" }),
    new El({ "data-portfolio-filter": "year", "data-value": "" }),
    new El({ "data-portfolio-filter": "topic", "data-value": "sound" })
  ];
  var cards = [
    new El({ "data-portfolio-card": "", "data-search": "城市散步 city walks 摄影 photography 胶片", "data-kind": "photography", "data-category": "photography", "data-year": "2027", "data-series": "城市散步", "data-topics": "" }),
    new El({ "data-portfolio-card": "", "data-search": "交互示例 interactive demo 声音 sound", "data-kind": "interactive", "data-category": "interactive", "data-year": "2027", "data-series": "", "data-topics": "sound|web" })
  ];
  var root = new El({ "data-portfolio": "", "data-count-template": "共 {n} 部作品" });
  root.querySelectorAll = function (selector) {
    if (selector === "[data-portfolio-card]") return cards;
    if (selector === "[data-portfolio-filter]") return chips;
    return [];
  };
  root.querySelector = function (selector) {
    switch (selector) {
      case "[data-portfolio-search-form]": return form;
      case "[data-portfolio-search]": return input;
      case "[data-portfolio-clear]": return clear;
      case "[data-portfolio-status]": return status;
      case "[data-portfolio-empty]": return empty;
      default: return null;
    }
  };
  var documentListeners = {};
  var document = {
    readyState: "complete",
    querySelectorAll: function (selector) { return selector === "[data-portfolio]" ? [root] : []; },
    addEventListener: function (type, handler) {
      (documentListeners[type] = documentListeners[type] || []).push(handler);
    }
  };
  var location = { search: initialSearch || "", pathname: "/works.html", hash: "" };
  function setUrl(url) {
    var index = url.indexOf("?");
    location.search = index === -1 ? "" : url.slice(index);
  }
  var history = {
    replaceState: function (state, title, url) { setUrl(url); },
    pushState: function (state, title, url) { setUrl(url); }
  };
  var windowListeners = {};
  var window = {
    location: location,
    history: history,
    URLSearchParams: URLSearchParams,
    addEventListener: function (type, handler) {
      (windowListeners[type] = windowListeners[type] || []).push(handler);
    }
  };
  var sandbox = { window: window, document: document, URLSearchParams: URLSearchParams, console: console };
  vm.runInNewContext(source, sandbox, { filename: "portfolio.js" });

  function snapshot() {
    return {
      visible: cards.map(function (card) { return !card.hidden; }),
      status: status.textContent,
      emptyHidden: empty.hidden,
      clearHidden: clear.hidden,
      inputValue: input.value,
      search: location.search,
      pressed: chips.map(function (chip) { return chip.getAttribute("aria-pressed"); })
    };
  }
  var result = { initial: snapshot() };

  input.value = "城市";
  input.dispatch("input");
  result.afterQuery = snapshot();

  input.value = "zzz-no-match";
  input.dispatch("input");
  result.afterNoMatch = snapshot();

  input.value = "";
  input.dispatch("input");
  chips[1].dispatch("click");
  result.afterKindClick = snapshot();

  chips[1].dispatch("click");
  result.afterKindToggleOff = snapshot();

  chips[3].dispatch("click");
  result.afterYearClick = snapshot();
  chips[4].dispatch("click");
  result.afterYearAll = snapshot();

  chips[5].dispatch("click");
  result.afterTopicClick = snapshot();
  chips[5].dispatch("click");
  result.afterTopicToggleOff = snapshot();

  (documentListeners.keydown || []).forEach(function (handler) {
    handler({ key: "/", target: { tagName: "BODY" }, ctrlKey: false, metaKey: false, altKey: false, defaultPrevented: false, preventDefault: function () {} });
  });
  result.afterSlash = input.focused;

  input.value = "城市";
  input.dispatch("input");
  input.dispatch("keydown", { key: "Escape" });
  result.afterEscape = snapshot();

  location.search = "?kind=photography";
  (windowListeners.popstate || []).forEach(function (handler) { handler({}); });
  result.afterPopstate = snapshot();
  return result;
}

var output = { basic: run(""), prefilled: run("?q=interactive&kind=interactive") };
process.stdout.write(JSON.stringify(output));
"""


if __name__ == "__main__":
    unittest.main()
