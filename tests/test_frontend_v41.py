"""V4.1 前台体验与数字出版的回归测试。

覆盖范围（只读仓库文件，所有生成物都落在临时目录，不运行 build.py 的写盘流程）：

* 书房导航接入阅读中心：templates/base.html、templates/index.html 的静态契约，
  以及用 build.render_index / render_post_page / render_simple_page 真实渲染出的中英文页面；
* 示例文章标注：卡片 data-tags 与文章页标签胶囊是 main.js 的识别来源，示例文章不删除、URL 不变；
* 统一阅读导航：上下篇复用构建层的 PREV_NEXT（.post-pager），不与系列导航 .post-series 重复；
* i18n 双语文案完整：直接调用 tools/check_i18n.js（找不到 Node 时退回静态断言）；
* EPUB3 可读性核查：export_tools.article_epub 生成真实字节，检查 mimetype、容器、目录、
  XHTML 良构、目录锚点、图片条目与公式源码保留；
* 可选：用无头 Edge + CDP 在 390×844 视口实测临时快照，断言无横向溢出、抽屉 6 项可达、
  Escape 归焦、深色模式不溢出。环境缺少 Edge/Node 时自动跳过，不影响主流程。
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import threading
import unittest
import zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree

import build
import export_tools
import library
import research
from languages import language

from tests.support import TempDirMixin

REPO_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = REPO_ROOT / "static"
TEMPLATES_DIR = REPO_ROOT / "templates"
SAMPLE_POST = REPO_ROOT / "posts" / "2027-01-02-market-watch-sample.md"
SAMPLE_SLUG = "market-watch-sample"

#: V4.1 新增文案键：必须在 static/i18n.js 里中英文同时存在，且都被 main.js 引用。
NEW_I18N_KEYS = (
    "demo.badge",
    "demo.notice",
    "demo.noticeLabel",
    "study.library",
    "library.label",
    "pager.prev",
    "pager.next",
    "outline.title",
    "outline.backTop",
    "chart.scroll",
    "table.scroll",
)

OPF_NS = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
CONTAINER_NS = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}

#: 可选的移动端实测驱动（Node 内置 WebSocket 走 CDP），由 MobileLayoutTests 写到临时目录执行。
CDP_DRIVER = r"""// V4.1 移动端实测驱动：Node 内置 WebSocket 走 CDP，在同一个浏览器里逐页模拟 390×844 视口。
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const [edge, widthArg, heightArg, ...urls] = process.argv.slice(2);
const width = Number(widthArg || 390);
const height = Number(heightArg || 844);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const profile = mkdtempSync(path.join(tmpdir(), "v41-edge-"));
const child = spawn(edge, [
  "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  "--disable-extensions", "--hide-scrollbars", "--mute-audio",
  `--user-data-dir=${profile}`, "--remote-debugging-port=0", "about:blank",
], { stdio: "ignore" });

const out = { ok: false, width, height, pages: [], errors: [] };
let ws;
try {
  const portFile = path.join(profile, "DevToolsActivePort");
  let port = "";
  for (let i = 0; i < 200 && !port; i++) {
    if (existsSync(portFile)) {
      const lines = readFileSync(portFile, "utf8").split(/\r?\n/);
      if (lines[0]) port = lines[0].trim();
    }
    if (!port) await sleep(100);
  }
  if (!port) throw new Error("DevToolsActivePort 未出现");
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const target = targets.find((item) => item.type === "page");
  if (!target) throw new Error("找不到页面 target");
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error("WebSocket 连接失败")); });

  let seq = 0;
  const pending = new Map();
  const waiters = [];
  let bucket = out.errors;
  ws.onmessage = (event) => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const entry = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) entry.reject(new Error(message.error.message)); else entry.resolve(message.result);
      return;
    }
    if (message.method === "Runtime.exceptionThrown") {
      const details = message.params.exceptionDetails || {};
      bucket.push((details.exception && details.exception.description) || details.text || "exception");
    }
    for (let i = waiters.length - 1; i >= 0; i--) {
      if (waiters[i].method === message.method) { waiters[i].resolve(message.params); waiters.splice(i, 1); }
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  const waitFor = (method, timeout = 25000) => new Promise((resolve, reject) => {
    const waiter = { method, resolve };
    waiters.push(waiter);
    setTimeout(() => { const i = waiters.indexOf(waiter); if (i >= 0) { waiters.splice(i, 1); reject(new Error(`等待 ${method} 超时`)); } }, timeout);
  });
  const evaluate = async (expression) => {
    const res = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (res.exceptionDetails) throw new Error("evaluate 异常: " + JSON.stringify(res.exceptionDetails.exception || res.exceptionDetails));
    return res.result.value;
  };

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: true });

  const PROBE = `(() => {
    const de = document.documentElement, cw = de.clientWidth;
    const offenders = [];
    document.querySelectorAll("body *").forEach((el) => {
      const r = el.getBoundingClientRect();
      if (!(r.width > 0) || (r.right <= cw + 1 && r.left >= -1)) return;
      if (r.right < 0 || r.left > cw) return;
      const cs = getComputedStyle(el);
      if (cs.position === "fixed") return;
      let p = el.parentElement, inScroll = false;
      while (p && p !== document.body) { const pcs = getComputedStyle(p); if (/(auto|scroll)/.test(pcs.overflowX) && p.scrollWidth > p.clientWidth + 1) { inScroll = true; break; } p = p.parentElement; }
      if (inScroll) return;
      const cls = (el.className && typeof el.className === "string") ? "." + el.className.trim().split(/\\s+/).slice(0, 2).join(".") : "";
      offenders.push(el.tagName.toLowerCase() + cls + "@" + Math.round(r.left) + "-" + Math.round(r.right));
    });
    const nav = document.querySelector("[data-site-nav]");
    const studyLink = document.querySelector(".study a.study-library");
    const footerLibrary = document.querySelector("[data-footer-library]");
    const outline = document.querySelector(".page-outline");
    const figures = Array.from(document.querySelectorAll(".chart-figure"));
    const tables = Array.from(document.querySelectorAll(".table-scroll"));
    return JSON.stringify({
      clientWidth: cw,
      scrollWidth: Math.max(de.scrollWidth, document.body ? document.body.scrollWidth : 0),
      offenders: offenders.slice(0, 10),
      demoBadges: Array.from(document.querySelectorAll(".demo-badge")).map((n) => n.textContent),
      demoNotice: Array.from(document.querySelectorAll(".demo-notice")).map((n) => n.textContent.trim()),
      demoCards: document.querySelectorAll(".post-card.is-demo").length,
      pager: Array.from(document.querySelectorAll(".post-pager a.pager-link")).map((a) => ({ rel: a.rel, label: a.getAttribute("aria-label"), title: (a.querySelector("strong") || {}).textContent || "", display: getComputedStyle(a).display, height: Math.round(a.getBoundingClientRect().height) })),
      pagerEmpty: Array.from(document.querySelectorAll(".pager-link--empty")).map((n) => getComputedStyle(n).display),
      outline: outline ? { display: getComputedStyle(outline).display, links: outline.querySelectorAll("a").length, summary: (outline.querySelector("summary") || {}).textContent || "", backtop: (outline.querySelector(".page-backtop") || {}).textContent || "", firstHeadingId: (document.querySelector(".topic-page h2, .series-page h2, .tracking-page h2") || {}).id || "" } : null,
      studyLink: studyLink ? { href: studyLink.getAttribute("href"), text: studyLink.textContent.trim(), insideStudy: !!studyLink.closest(".study") } : null,
      footerLibrary: footerLibrary ? footerLibrary.textContent.trim() : null,
      navCurrent: (document.querySelector(".site-nav a[aria-current]") || {}).textContent || "",
      navInert: !!(nav && nav.inert),
      navLinks: nav ? nav.querySelectorAll("a").length : 0,
      chartScrollers: figures.filter((f) => f.classList.contains("is-scrollable")).length,
      chartFigures: figures.length,
      chartTabindex: figures.filter((f) => f.tabIndex === 0).length,
      tableScrollers: tables.filter((t) => t.classList.contains("is-scrollable")).length,
      tableWraps: tables.length,
      theme: de.getAttribute("data-theme"),
    });
  })()`;

  for (const url of urls) {
    bucket = [];
    const entry = { url, errors: bucket };
    out.pages.push(entry);
    const loaded = waitFor("Page.loadEventFired");
    await send("Page.navigate", { url });
    await loaded;
    await sleep(700);
    entry.page = JSON.parse(await evaluate(PROBE));
    if (!out.search) {
      await evaluate(`(() => { const trigger = document.querySelector("[data-search-open]"); trigger.focus(); trigger.click(); })()`);
      await sleep(700);
      await evaluate(`document.querySelector("[data-search-global-input]").focus()`);
      await send("Input.insertText", { text: "晴空" });
      await sleep(1200);
      out.search = JSON.parse(await evaluate(`(async () => {
        const dialog = document.querySelector("[data-site-search]");
        const input = document.querySelector("[data-search-global-input]");
        const results = Array.from(document.querySelectorAll(".site-search-result"));
        const snapshot = {
          open: dialog.open,
          inputValue: input.value,
          status: (document.querySelector("[data-search-status]") || {}).textContent || "",
          count: results.length,
          groups: Array.from(document.querySelectorAll(".site-search-group")).map((s) => s.dataset.searchGroup),
          titles: results.slice(0, 5).map((a) => (a.querySelector("strong") || {}).textContent || ""),
          hrefs: results.slice(0, 5).map((a) => a.getAttribute("href")),
          bodyOverflow: getComputedStyle(document.body).overflow
        };
        document.querySelector("[data-search-close]").click();
        await new Promise((r) => setTimeout(r, 80));
        snapshot.closed = !dialog.open;
        snapshot.focusReturned = document.activeElement === document.querySelector("[data-search-open]");
        return JSON.stringify(snapshot);
      })()`));
    }
    await evaluate(`document.querySelector("[data-nav-toggle]").click()`);
    await sleep(450);
    entry.drawer = JSON.parse(await evaluate(`(() => {
      const header = document.querySelector("[data-header]"), nav = document.querySelector("[data-site-nav]"), toggle = document.querySelector("[data-nav-toggle]");
      const links = Array.from(nav.querySelectorAll("a"));
      const rect = nav.getBoundingClientRect();
      nav.scrollTop = nav.scrollHeight;
      const lastAfter = links[links.length - 1].getBoundingClientRect();
      return JSON.stringify({
        open: header.classList.contains("nav-open"), expanded: toggle.getAttribute("aria-expanded"),
        inert: !!nav.inert, links: links.length, navTop: Math.round(rect.top), navBottom: Math.round(rect.bottom), viewport: window.innerHeight,
        overflowY: getComputedStyle(nav).overflowY, scrollHeight: nav.scrollHeight, clientHeight: nav.clientHeight,
        lastBottom: Math.round(lastAfter.bottom), lastReachable: lastAfter.bottom <= window.innerHeight + 1 && lastAfter.top >= 0,
      });
    })()`));

    await evaluate(`(() => { const nav = document.querySelector("[data-site-nav]"); nav.querySelector("a").focus(); document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); })()`);
    await sleep(150);
    entry.afterEscape = JSON.parse(await evaluate(`(() => { const header = document.querySelector("[data-header]"), nav = document.querySelector("[data-site-nav]"), toggle = document.querySelector("[data-nav-toggle]"); return JSON.stringify({ open: header.classList.contains("nav-open"), inert: !!nav.inert, focusOnToggle: document.activeElement === toggle }); })()`));

    await evaluate(`document.querySelector("[data-theme-toggle]").click()`);
    await sleep(200);
    entry.dark = JSON.parse(await evaluate(`(() => { const de = document.documentElement, cw = de.clientWidth; return JSON.stringify({ theme: de.getAttribute("data-theme"), overflow: Math.max(de.scrollWidth, document.body.scrollWidth) - cw, notice: (() => { const n = document.querySelector(".demo-notice"); if (!n) return ""; const cs = getComputedStyle(n); return cs.color + " on " + cs.backgroundColor; })(), badge: (() => { const b = document.querySelector(".demo-badge"); if (!b) return ""; const cs = getComputedStyle(b); return cs.color + " on " + cs.backgroundColor; })() }); })()`));
    await evaluate(`document.querySelector("[data-theme-toggle]").click()`);
    await sleep(150);
  }
  out.ok = true;
} catch (error) {
  out.errors.push(String((error && error.message) || error));
} finally {
  try { if (ws) ws.close(); } catch (_) {}
  try { child.kill(); } catch (_) {}
  await sleep(200);
  try { rmSync(profile, { recursive: true, force: true }); } catch (_) {}
}
process.stdout.write(JSON.stringify(out));"""


def read(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8")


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


def nav_block(html: str) -> str:
    match = re.search(r'<nav class="site-nav".*?</nav>', html, re.S)
    if not match:
        raise AssertionError('页面里找不到主导航 <nav class="site-nav">')
    return match.group(0)


def footer_block(html: str) -> str:
    start = html.find('<footer class="site-footer">')
    end = html.find("</footer>", start)
    if start < 0 or end < 0:
        raise AssertionError("页面里找不到页脚")
    return html[start:end]


class NavigationTemplateTests(unittest.TestCase):
    """静态契约：base.html 主导航指向阅读中心，页脚保留长篇书架入口。"""

    def test_base_nav_links_library_and_footer_keeps_study_anchor(self):
        html = read(TEMPLATES_DIR / "base.html")
        nav = nav_block(html)
        self.assertIn('href="{{LIBRARY_URL}}"', nav, "主导航的「阅读中心」应指向 library.html")
        self.assertNotIn("#study", nav, "主导航不应再指向首页书房锚点")
        self.assertNotIn("#bookshelf", html, "书架已独立成页，模板里不应残留 index.html#bookshelf")
        self.assertEqual(nav.count("<a href="), 6, "主导航应保持 6 项")
        footer = footer_block(html)
        self.assertIn('href="{{BOOKSHELF_URL}}"' , footer, "页脚应保留长篇书架入口")
        self.assertIn('href="{{LIBRARY_URL}}"', footer, "页脚应保留进入阅读中心的入口")
        self.assertIn("data-footer-library", footer, "页脚阅读中心链接需要标记，main.js 据此本地化文案")

    def test_index_has_library_entry_next_to_study(self):
        html = read(TEMPLATES_DIR / "index.html")
        bridge = re.search(r'<p class="study-bridge"[^>]*>.*?</p>', html, re.S)
        self.assertIsNotNone(bridge, "首页应在书房区旁提供进入阅读中心的入口")
        block = bridge.group(0)
        self.assertRegex(block, r'href="(library\.html|\{\{LIBRARY_URL\}\})"')
        self.assertIn("data-study-library-label", block)
        self.assertLess(html.find("{{BOOKSHELF}}"), html.find("study-bridge"), "入口应紧跟书房区（{{BOOKSHELF}}）")


class I18nContractTests(unittest.TestCase):
    """双语字典：新键中英文齐全，且 tools/check_i18n.js 通过。"""

    def test_new_keys_have_both_languages(self):
        source = read(STATIC_DIR / "i18n.js")
        for key in NEW_I18N_KEYS:
            match = re.search(
                r'"%s"\s*:\s*\{\s*zh:\s*"([^"]*)"\s*,\s*en:\s*"([^"]*)"\s*\}' % re.escape(key), source
            )
            self.assertIsNotNone(match, f"i18n 缺少键 {key}")
            self.assertTrue(match.group(1).strip(), f"{key} 缺中文文案")
            self.assertTrue(match.group(2).strip(), f"{key} 缺英文文案")
            self.assertNotEqual(match.group(1), match.group(2), f"{key} 的中英文不应相同")

    def test_check_i18n_script_passes(self):
        node = find_node()
        if not node:
            self.skipTest("未找到 Node，跳过 tools/check_i18n.js")
        result = subprocess.run(
            [node, str(REPO_ROOT / "tools" / "check_i18n.js")],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, f"check_i18n.js 失败：\n{result.stdout}\n{result.stderr}")
        self.assertIn("字典检查通过", result.stdout)


class FrontendAssetContractTests(unittest.TestCase):
    """main.js / style.css 的前端契约（不改构建层即可落地）。"""

    def test_main_js_syntax(self):
        node = find_node()
        if not node:
            self.skipTest("未找到 Node，跳过 node --check")
        result = subprocess.run(
            [node, "--check", str(STATIC_DIR / "main.js")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, f"static/main.js 语法检查失败：\n{result.stdout}\n{result.stderr}")

    def test_main_js_enhances_existing_markup(self):
        source = read(STATIC_DIR / "main.js")
        for needle in (
            "demo-badge",
            "data-tags",
            "demo-notice",
            "post-pager",
            "page-outline",
            "table-scroll",
            "chart-figure",
            "study-library",
            "data-footer-library",
            "inert",
            "aria-current",
            "prefers-reduced-motion",
        ):
            self.assertIn(needle, source, f"main.js 缺少 V4.1 逻辑：{needle}")
        self.assertIn('querySelector(".post-pager")', source, "上下篇应复用构建层已有的 .post-pager")
        self.assertNotIn('className = "post-pager"', source, "不得再生成第二套上下篇导航")
        self.assertNotIn('className = "post-series"', source, "不得与系列导航 .post-series 重复")
        self.assertNotIn('querySelector(".post-series")', source, "main.js 不应接管系列内导航")
        self.assertNotIn('querySelectorAll(".post-series")', source, "main.js 不应复制系列内导航")
        self.assertIn("data-demo", source, "示例文章识别应支持构建层可选的 data-demo 标记")
        for key in NEW_I18N_KEYS:
            self.assertIn('i18n.t("%s")' % key, source, f"main.js 未引用新文案键 {key}")

    def test_style_has_mobile_and_accessibility_rules(self):
        css = read(STATIC_DIR / "style.css")
        for needle in (
            ".demo-badge{",
            ".demo-notice{",
            ".study-bridge{",
            ".page-outline{",
            ".page-backtop{",
            ".table-scroll{",
            ".chart-figure{overflow-x:auto",
            ".pager-link--empty{display:none}",
            "overflow-wrap:anywhere",
            ".site-nav{overflow-y:auto",
            ".site-header.nav-open .site-nav{max-height:calc(100dvh",
            ".page-outline-details summary:focus-visible",
            "@media (prefers-reduced-motion: reduce)",
        ):
            self.assertIn(needle, css, f"style.css 缺少 V4.1 规则：{needle}")


class RenderedNavigationTests(TempDirMixin, unittest.TestCase):
    """真实渲染：中英文、首页/阅读中心/深度页面的导航与入口。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.posts, _ = build.load_posts()

    def test_home_nav_in_both_languages(self):
        for english in (False, True):
            with self.subTest(language="en" if english else "zh"):
                with language(english):
                    edition = [build.localized(post) for post in self.posts]
                    html = build.render_index(edition, "search.test.js")
                    self.assertNotIn("{{", html, "渲染结果不应残留占位符")
                    nav = nav_block(html)
                    self.assertIn('href="library.html"', nav, "首页导航的书房项应指向同语言的 library.html")
                    self.assertNotIn("#study", nav)
                    self.assertNotIn("#bookshelf", nav)
                    self.assertEqual(nav.count("<a href="), 6, "主导航应保持 6 项")
                    self.assertEqual(nav.count('href="works.html"'), 1)
                    self.assertIn(">Portfolio<" if english else ">作品集<", nav)
                    self.assertIn("Open the reading hub" if english else "进入阅读中心", html)
                    self.assertIn(">Reading hub<" if english else ">阅读中心<", nav)
                    footer = footer_block(html)
                    self.assertIn('href="bookshelf.html"', footer, "页脚应保留长篇书架入口")
                    self.assertIn('href="library.html"', footer)
                    self.assertIn("data-footer-library", footer)
                    bridge = re.search(r'<p class="study-bridge".*?</p>', html, re.S)
                    self.assertIsNotNone(bridge, "首页书房区旁应有进入阅读中心的入口")
                    self.assertIn('href="library.html"', bridge.group(0))

    def test_library_and_deep_pages_keep_entries(self):
        for english in (False, True):
            with self.subTest(language="en" if english else "zh"):
                with language(english):
                    edition = [build.localized(post) for post in self.posts]
                    css_tag, js_tag = build.library_assets("")
                    hub = build.render_simple_page(
                        css_tag + library.library_page("", posts=edition) + js_tag,
                        page_title="阅读中心 · Edward's Notes",
                        description="收藏、摘录、批注与阅读进度",
                        body_class="page-library",
                        route="library.html",
                        root="",
                    )
                    self.assertIn("library-hub", hub, "阅读中心正文容器应正常渲染")
                    self.assertNotIn("{{", hub)
                    nav = nav_block(hub)
                    self.assertIn('href="library.html"', nav)
                    self.assertNotIn("#study", nav)
                    footer = footer_block(hub)
                    self.assertIn('href="bookshelf.html"', footer, "阅读中心应能进入长篇书架")
                    self.assertIn('href="library.html"', footer)
                    # 深度页面（专题 / 系列 / 作品）在语言子目录下一层，root="../"。
                    deep = build.render_simple_page(
                        "<p>专题</p>",
                        page_title="专题 · Edward's Notes",
                        description="d",
                        body_class="page-topic",
                        route="topics/market-watch.html",
                        root="../",
                    )
                    nav_deep = nav_block(deep)
                    self.assertIn('href="../library.html"', nav_deep, "深度页面的书房项应带 ../ 前缀")
                    self.assertNotIn("#study", nav_deep)
                    footer_deep = footer_block(deep)
                    self.assertIn('href="../bookshelf.html"', footer_deep)
                    self.assertIn('href="../library.html"', footer_deep)
                    self.assertNotIn("{{", deep)

    def test_demo_does_not_take_the_home_lead(self):
        demo = next(p for p in self.posts if "示例" in p.tags)
        real = next(p for p in self.posts if "示例" not in p.tags)
        for english in (False, True):
            with language(english):
                page = build.render_index([build.localized(p) for p in (demo, real)])
                self.assertLess(page.index(f'data-slug="{real.slug}"'), page.index(f'data-slug="{demo.slug}"'))
                self.assertNotIn("LATEST", build.render_writing([build.localized(demo)], "", "", ""))

    def test_demo_post_is_marked_by_tags_not_removed(self):
        with language(False):
            edition = [build.localized(post) for post in self.posts]
            home = build.render_index(edition, "search.test.js")
            card = re.search(
                r'<a class="[^"]*post-card[^"]*"[^>]*data-slug="%s"[^>]*>' % SAMPLE_SLUG, home
            )
            self.assertIsNotNone(card, "首页应仍有示例文章卡片（不删除示例文章）")
            tag = card.group(0)
            self.assertIn('href="posts/%s.html"' % SAMPLE_SLUG, tag, "示例文章 URL 不应改变")
            self.assertRegex(tag, r'data-tags="[^"]*示例[^"]*"', "卡片应输出含「示例」的 data-tags 供 main.js 识别")

            post = build.read_post(SAMPLE_POST)
            page = build.render_post_page(post, posts=edition, root="../")
            self.assertNotIn("{{", page)
            self.assertIn('data-post="%s"' % SAMPLE_SLUG, page)
            self.assertRegex(page, r'<a class="tag-chip" href="\.\./tags/[^\"]+">#示例</a>', "文章页标签胶囊是 main.js 判断示例文章的可靠来源")
            self.assertIn('class="post-pager"', page, "上下篇应来自构建层 PREV_NEXT")
            self.assertIn("data-article", page)
            # 示例文章的系列只有 1 篇，构建层不会输出 SERIES_NAV；系列内导航与上下篇共存由下一个用例覆盖。
            self.assertNotIn('class="post-series"', page)

    def test_pager_and_series_nav_coexist_without_duplication(self):
        """同系列两篇：构建层同时输出 PREV_NEXT 与 SERIES_NAV，main.js 只增强前者、不复制后者。"""

        def make(slug: str, title: str, order: int, day: str):
            return build.post_from_payload(
                {
                    "title": title,
                    "title_en": "",
                    "summary": "系列测试摘要",
                    "summary_en": "",
                    "content": "## 第一节\n\n正文。\n",
                    "content_en": "",
                    "slug": slug,
                    "date": day,
                    "section": "economics",
                    "tags": ["市场跟踪"],
                    "cover": "",
                    "draft": False,
                    "as_of": "",
                    "series": "V4.1 测试系列",
                    "series_order": order,
                    "sources": [],
                }
            )

        newer = make("v41-series-b", "系列第二篇", 2, "2027-01-02")
        older = make("v41-series-a", "系列第一篇", 1, "2027-01-01")
        with language(False):
            page = build.render_post_page(newer, posts=[newer, older], root="../")
        self.assertEqual(page.count('class="post-pager"'), 1, "上下篇只应有一处 .post-pager")
        self.assertEqual(page.count('class="post-series"'), 1, "系列内导航只应有一处 .post-series")
        self.assertIn("pager-link", page)
        self.assertIn("series-links", page)
        self.assertNotIn("{{", page)


class EpubReadabilityTests(TempDirMixin, unittest.TestCase):
    """EPUB3 可读性核查：真实示例文章 + 含公式/图片的临时 Post。"""

    @staticmethod
    def open_epub(data: bytes) -> zipfile.ZipFile:
        return zipfile.ZipFile(io.BytesIO(data))

    def test_sample_article_epub_structure_and_readability(self):
        post = build.read_post(SAMPLE_POST)
        data = export_tools.article_epub(post)
        self.assertIsInstance(data, bytes)
        self.assertEqual(data[:2], b"PK", "article_epub 应返回 zip 字节串")
        archive = self.open_epub(data)
        self.addCleanup(archive.close)
        self.assertIsNone(archive.testzip())

        # mimetype 必须是第一个条目且不压缩，extra 为空（EPUB 规范要求）。
        infos = archive.infolist()
        self.assertEqual(infos[0].filename, "mimetype", "mimetype 必须是第一个条目")
        self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED, "mimetype 必须 STORED")
        self.assertEqual(infos[0].extra, b"", "mimetype 不应带 extra 字段")
        self.assertEqual(archive.read("mimetype"), b"application/epub+zip")

        names = archive.namelist()
        for required in (
            "META-INF/container.xml",
            "OEBPS/package.opf",
            "OEBPS/nav.xhtml",
            "OEBPS/content.xhtml",
            "OEBPS/style.css",
        ):
            self.assertIn(required, names, f"EPUB 缺少条目 {required}")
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
            "EPUB 条目顺序应与文档约定一致",
        )

        # container.xml 指向 package.opf。
        container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
        rootfile = container.find(".//c:rootfile", CONTAINER_NS)
        self.assertIsNotNone(rootfile)
        self.assertEqual(rootfile.get("full-path"), "OEBPS/package.opf")
        self.assertEqual(rootfile.get("media-type"), "application/oebps-package+xml")

        # nav.xhtml：良构 XML，含目录标题与指向正文的链接。
        nav_bytes = archive.read("OEBPS/nav.xhtml")
        nav_root = ElementTree.fromstring(nav_bytes)
        self.assertEqual(nav_root.tag, "{http://www.w3.org/1999/xhtml}html")
        nav_text = nav_bytes.decode("utf-8")
        self.assertIn('epub:type="toc"', nav_text, "nav.xhtml 应含 epub:type=toc 目录")
        toc_links = re.findall(r'<a href="(content\.xhtml[^"]*)"', nav_text)
        self.assertGreaterEqual(len(toc_links), 3, "目录应含文章标题与至少两个小节")

        # content.xhtml：良构 XML，目录里的锚点在正文中都存在。
        content_bytes = archive.read("OEBPS/content.xhtml")
        content_root = ElementTree.fromstring(content_bytes)
        self.assertEqual(content_root.tag, "{http://www.w3.org/1999/xhtml}html")
        content = content_bytes.decode("utf-8")
        ids = {node.get("id") for node in content_root.iter() if node.get("id")}
        for link in toc_links:
            if "#" in link:
                anchor = link.split("#", 1)[1]
                self.assertIn(anchor, ids, f"目录锚点 {anchor} 在 content.xhtml 中不存在")
        self.assertIn('class="book-title"', content, "正文应含书名标题")
        self.assertIn(post.title, content, "正文应保留文章标题")
        self.assertIn('class="book-body"', content, "正文应含 book-body 容器")
        # 可读性：纯文本长度与段落数（示例文章是长篇研究笔记）。
        plain = re.sub(r"<[^>]+>", "", content)
        self.assertGreater(len(plain), 1500, "EPUB 正文纯文本过短，可能丢内容")
        self.assertGreaterEqual(content.count("<p"), 10, "EPUB 正文段落数异常")
        self.assertIn("示例", plain, "示例文章的说明文字应保留")

        # 示例文章本身没有 TeX 公式（没有 $...$），公式保留由下一个用例的临时 Post 覆盖。
        if re.search(r"(?<!\\)\$[^$\n]+\$", post.content):
            self.assertIn('class="formula"', content, "示例文章含公式时应保留公式源码")

    def test_temp_post_keeps_formula_and_packages_image(self):
        base = self.tmp / "site"
        (base / "static" / "images").mkdir(parents=True)
        (base / "posts").mkdir(parents=True)
        (base / "static" / "images" / "v41-pic.jpg").write_bytes(b"\xff\xd8\xff\xe0V41-JPEG\xff\xd9")
        post = build.post_from_payload(
            {
                "title": "V4.1 公式与图片核查",
                "title_en": "",
                "summary": "一段摘要",
                "summary_en": "",
                "content": (
                    "行内 $E=mc^2$ 与 $\\frac{a}{b}$。\n\n"
                    "$$\n\\sum_{i=1}^{n} i\n$$\n\n"
                    "![配图](images/v41-pic.jpg)\n\n"
                    "## 小节\n\n正文段落。\n"
                ),
                "content_en": "",
                "slug": "v41-epub-check",
                "date": "2027-01-02",
                "section": "essays",
                "tags": ["示例"],
                "cover": "",
                "draft": False,
                "as_of": "",
                "series": "",
                "series_order": 0,
                "sources": [],
            }
        )
        post.source = self.tmp / "posts" / "2027-01-02-v41-epub-check.md"
        data = export_tools.article_epub(post, base=base)
        archive = self.open_epub(data)
        self.addCleanup(archive.close)
        self.assertIsNone(archive.testzip())
        self.assertEqual(archive.infolist()[0].filename, "mimetype")

        content_bytes = archive.read("OEBPS/content.xhtml")
        ElementTree.fromstring(content_bytes)
        content = content_bytes.decode("utf-8")
        # 公式：沿用 <span class="formula"> 并原样保留 TeX 源码。
        self.assertIn('<span class="formula">E=mc^2</span>', content, "行内公式源码应保留")
        self.assertIn('<span class="formula">\\frac{a}{b}</span>', content, "含反斜杠的行内公式应保留")
        self.assertIn("\\sum_{i=1}^{n} i", content, "块级公式源码应保留")

        # 图片：打包为 OEBPS/images/…，正文路径重写为相对 content.xhtml 的 images/…。
        images = [name for name in archive.namelist() if name.startswith("OEBPS/images/")]
        self.assertEqual(images, ["OEBPS/images/v41-pic.jpg"], "本地 JPEG 应打包进 EPUB")
        self.assertEqual(archive.read(images[0]), (base / "static" / "images" / "v41-pic.jpg").read_bytes())
        self.assertEqual(archive.getinfo(images[0]).compress_type, zipfile.ZIP_STORED)
        self.assertIn('src="images/v41-pic.jpg"', content)
        self.assertNotIn("static/images", content, "EPUB 内部图片路径不应带 static/ 前缀")
        self.assertNotIn("srcset", content)
        package = archive.read("OEBPS/package.opf").decode("utf-8")
        self.assertIn('media-type="image/jpeg"', package)
        self.assertIn("images/v41-pic.jpg", package)

        # 目录仍包含新加的小节。
        nav_text = archive.read("OEBPS/nav.xhtml").decode("utf-8")
        ElementTree.fromstring(archive.read("OEBPS/nav.xhtml"))
        self.assertIn("小节", nav_text)


EDGE_BIN = find_edge()
NODE_BIN = find_node()


@unittest.skipUnless(EDGE_BIN and NODE_BIN, "本机缺少 Edge 或 Node，跳过可选的移动端实测")
class MobileLayoutTests(TempDirMixin, unittest.TestCase):
    """可选实测：无头 Edge + CDP，在 390×844 视口打开临时快照。

    环境导致 Edge 启动 / CDP 失败时 skipTest（不拖累主流程）；只有真实页面指标不达标才失败。
    """

    WIDTH, HEIGHT = 390, 844

    def setUp(self):
        super().setUp()
        self.site = self.tmp / "site"
        self._build_snapshot()

    def _build_snapshot(self) -> None:
        site = self.site
        shutil.copytree(STATIC_DIR, site / "static")
        # 模板引用的是带指纹的静态文件名，快照里补一份同内容的副本（复刻 build_site 的版本化副本）。
        for name in ("style.css", "main.js", "i18n.js", "plot.js", "library.js", "library.css"):
            asset = site / "static" / name
            if asset.is_file():
                shutil.copyfile(asset, site / "static" / build.versioned_asset(asset))
        posts, _ = build.load_posts()
        with language(False):
            edition = [build.localized(post) for post in posts]
            search_payload = build.global_search_index(
                edition, library.load_works(REPO_ROOT), research.load_topics(REPO_ROOT), "zh"
            )
            (site / "static" / "search-global.zh.json").write_text(
                json.dumps(search_payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
            )
            (site / "index.html").write_text(build.render_index(edition, "search.test.js"), encoding="utf-8")
            for post in edition:
                target = site / "posts" / f"{post.slug}.html"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(build.render_post_page(post, posts=edition, root="../"), encoding="utf-8")
            css_tag, js_tag = build.library_assets("")
            (site / "library.html").write_text(
                build.render_simple_page(
                    css_tag + library.library_page("", posts=edition) + js_tag,
                    page_title="阅读中心 · Edward's Notes",
                    description="收藏、摘录、批注与阅读进度",
                    body_class="page-library",
                    route="library.html",
                    root="",
                ),
                encoding="utf-8",
            )
            (site / "tracking.html").write_text(build.render_tracking_page(edition), encoding="utf-8")

    def _probe(self) -> dict:
        driver = self.tmp / "cdp_driver.mjs"
        driver.write_text(CDP_DRIVER, encoding="utf-8")
        targets = [
            self.site / "index.html",
            self.site / "posts" / f"{SAMPLE_SLUG}.html",
            self.site / "library.html",
            self.site / "tracking.html",
        ]
        handler = partial(SimpleHTTPRequestHandler, directory=str(self.site))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        urls = [f"http://127.0.0.1:{server.server_port}/{target.relative_to(self.site).as_posix()}" for target in targets]
        try:
            result = subprocess.run(
                [NODE_BIN, str(driver), EDGE_BIN, str(self.WIDTH), str(self.HEIGHT), *urls],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.skipTest(f"无法运行无头 Edge：{exc}")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        if not result.stdout.strip():
            self.skipTest(f"CDP 驱动没有输出：{result.stderr[-500:]}")
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            self.skipTest(f"CDP 驱动输出不是 JSON：{result.stdout[:300]} {result.stderr[-300:]}")
        if not payload.get("ok"):
            self.skipTest(f"Edge 实测未完成（环境原因）：{payload.get('errors')} {result.stderr[-300:]}")
        return payload

    def test_mobile_390_no_horizontal_overflow_and_enhancements(self):
        payload = self._probe()
        pages = {Path(page["url"]).name: page for page in payload["pages"]}
        self.assertEqual(set(pages), {"index.html", "market-watch-sample.html", "library.html", "tracking.html"})

        for name, page in pages.items():
            with self.subTest(page=name):
                self.assertEqual(page["errors"], [], f"{name} 运行期脚本错误：{page['errors']}")
                self.assertEqual(page["page"]["clientWidth"], self.WIDTH, f"{name} 视口宽度不是 390")
                self.assertEqual(
                    page["page"]["scrollWidth"],
                    page["page"]["clientWidth"],
                    f"{name} 在 390px 出现横向溢出：{page['page']['offenders']}",
                )
                self.assertEqual(page["dark"]["overflow"], 0, f"{name} 深色模式出现横向溢出")
                # 移动端抽屉：6 项可达、打开后解除 inert、Escape 关闭并把焦点还给开关。
                drawer = page["drawer"]
                self.assertTrue(drawer["open"], f"{name} 抽屉未打开")
                self.assertEqual(drawer["links"], 6, f"{name} 抽屉应有 6 项导航")
                self.assertFalse(drawer["inert"], f"{name} 抽屉打开后导航仍为 inert")
                self.assertEqual(drawer["overflowY"], "auto", f"{name} 抽屉应可纵向滚动")
                self.assertTrue(drawer["lastReachable"], f"{name} 抽屉最后一项不可达：{drawer}")
                self.assertEqual(
                    page["afterEscape"],
                    {"open": False, "inert": True, "focusOnToggle": True},
                    f"{name} Escape 关闭抽屉 / 归还焦点异常",
                )

        # 首页：示例卡片徽标 + 书房入口收进 .study + 页脚阅读中心文案。
        search = payload.get("search") or {}
        self.assertTrue(search.get("open"), "全站搜索对话框未打开")
        self.assertGreaterEqual(search.get("count", 0), 2, f"关键词「晴空」应同时命中文章与作品：{search}")
        self.assertIn("post", search.get("groups", []))
        self.assertIn("work", search.get("groups", []))
        self.assertTrue(any("晴空" in title for title in search.get("titles", [])))
        self.assertTrue(all(href.startswith(("/posts/", "/works/")) for href in search.get("hrefs", [])))
        self.assertIn("项结果", search.get("status", ""))
        self.assertEqual(search.get("bodyOverflow"), "hidden", "搜索打开时应锁定正文滚动")
        self.assertTrue(search.get("closed"), "搜索关闭按钮未生效")
        self.assertTrue(search.get("focusReturned"), "关闭搜索后焦点应回到入口")
        home = pages["index.html"]
        self.assertEqual(home["page"]["demoCards"], 1, "首页示例文章卡片应被标记")
        self.assertEqual(home["page"]["demoBadges"], ["示例 · 合成数据"])
        self.assertEqual(
            home["page"]["studyLink"],
            {"href": "library.html", "text": "进入阅读中心 →", "insideStudy": True},
            "首页「进入阅读中心」应指向 library.html 并收进书房卡片",
        )
        self.assertEqual(home["page"]["footerLibrary"], "阅读中心")
        self.assertEqual(home["page"]["navCurrent"], "首页", "首页导航应标出当前项")

        # 示例文章页：徽标 + 提示条 + 唯一上下篇 + 图表横向滚动 + 深色对比。
        article = pages["market-watch-sample.html"]
        self.assertEqual(article["page"]["demoBadges"], ["示例 · 合成数据"])
        self.assertEqual(len(article["page"]["demoNotice"]), 1, "文章页标题附近应有示例提示条")
        self.assertIn("合成演示数据", article["page"]["demoNotice"][0])
        self.assertIn("不构成任何投资建议", article["page"]["demoNotice"][0])
        self.assertEqual([item["rel"] for item in article["page"]["pager"]], ["prev"], "只有更早一篇时空位应隐藏")
        self.assertNotEqual(article["page"]["pager"][0]["display"], "none")
        self.assertIn("上一篇", article["page"]["pager"][0]["label"])
        self.assertEqual(article["page"]["pagerEmpty"], ["none"], "移动端空占位应隐藏")
        self.assertEqual(article["page"]["chartFigures"], 3)
        self.assertEqual(article["page"]["chartScrollers"], 3, "小屏图表应进入横向滚动容器")
        self.assertEqual(article["page"]["chartTabindex"], 3, "可滚动图表应可聚焦")
        self.assertEqual(
            article["dark"]["badge"],
            "rgb(27, 33, 28) on rgb(239, 148, 121)",
            "深色模式徽标应为深字浅底，保证对比度",
        )
        self.assertIn("rgb(238, 232, 218)", article["dark"]["notice"], "深色提示条文字应使用亮墨色")

        # 阅读中心页：导航当前项 + 页脚返回书房区 + 本地化文案。
        hub = pages["library.html"]
        self.assertEqual(hub["page"]["navCurrent"], "阅读中心", "阅读中心页导航应标出当前项")
        self.assertEqual(hub["page"]["footerLibrary"], "阅读中心")
        self.assertEqual(hub["page"]["navLinks"], 6)

        # 追踪页：移动端折叠目录 + 返回顶部。
        tracking = pages["tracking.html"]
        outline = tracking["page"]["outline"]
        self.assertIsNotNone(outline, "追踪页应生成移动端目录")
        self.assertEqual(outline["display"], "flex")
        self.assertEqual(outline["links"], 2, "目录只收结构性分区，不含卡片标题")
        self.assertIn("本页目录", outline["summary"])
        self.assertIn("回到顶部", outline["backtop"])
        self.assertTrue(outline["firstHeadingId"].startswith("v41-section-"), "构建层 h2 没有 id 时由 main.js 补齐")


if __name__ == "__main__":
    unittest.main()
