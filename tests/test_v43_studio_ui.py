"""V4.3 创作中心界面测试（studio/platform.js + studio/platform.css）。

只做静态断言 + Node 语法检查 + Node 纯函数小测（不需要 jsdom / 浏览器）。
真实浏览器交互由 QA / lead 的验收测试覆盖。

运行：
    python -m unittest tests.test_v43_studio_ui -v
    python -m pytest tests/test_v43_studio_ui.py -q
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
STUDIO_DIR = REPO_ROOT / "studio"
JS_PATH = STUDIO_DIR / "platform.js"
CSS_PATH = STUDIO_DIR / "platform.css"
HTML_PATH = STUDIO_DIR / "studio.html"

NODE_CANDIDATES = [
    os.environ.get("NODE"),
    shutil.which("node"),
    r"C:\Users\q1778\AppData\Roaming\fnm\node-versions\v24.24.0\installation\node.exe",
]


def find_node() -> str | None:
    for candidate in NODE_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def read_js() -> str:
    return JS_PATH.read_text(encoding="utf-8")


def read_css() -> str:
    return CSS_PATH.read_text(encoding="utf-8")


def strip_block_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def strip_css_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def function_body(js: str, name: str) -> str:
    """取 IIFE 内某个具名函数的源码（到下一个顶层函数定义为止）。"""

    pattern = re.compile(r"(?:async\s+)?function\s+" + re.escape(name) + r"\s*\(")
    match = pattern.search(js)
    if not match:
        return ""
    following = re.compile(r"\n  (?:async\s+)?function\s+[A-Za-z0-9_$]+\s*\(")
    nxt = following.search(js, match.end())
    return js[match.start() : nxt.start() if nxt else len(js)]


class StudioUiStaticTests(unittest.TestCase):
    """静态检查：协议动作、确认、沙箱、无外部资源、无 HTML 注入、样式质量。"""

    @classmethod
    def setUpClass(cls):
        cls.js = read_js()
        cls.css = read_css()
        cls.js_nocomment = strip_block_comments(cls.js)
        cls.css_nocomment = strip_css_comments(cls.css)
        cls.html = HTML_PATH.read_text(encoding="utf-8") if HTML_PATH.is_file() else ""

    # ---- 文件与集成 -----------------------------------------------------

    def test_files_exist_and_are_substantial(self):
        self.assertTrue(JS_PATH.is_file(), "studio/platform.js 缺失")
        self.assertTrue(CSS_PATH.is_file(), "studio/platform.css 缺失")
        self.assertGreater(len(self.js), 80_000, "platform.js 过短，疑似未完整实现")
        self.assertGreater(len(self.css), 15_000, "platform.css 过短")
        self.assertNotIn("\ufeff", self.js, "platform.js 不应带 BOM")
        self.assertNotIn("\ufeff", self.css, "platform.css 不应带 BOM")
        self.assertIn("V4.3", self.js[:600])

    def test_studio_html_integration_hooks(self):
        self.assertIn('href="/studio/platform.css"', self.html)
        self.assertIn('src="/studio/platform.js"', self.html)
        self.assertIn("data-platform-open", self.html)
        # 不依赖固定按钮数量：用事件委托绑定所有 [data-platform-open]。
        self.assertIn('closest("[data-platform-open]")', self.js)
        self.assertIn('document.addEventListener("click", onDocumentClick)', self.js)

    def test_javascript_syntax_with_node(self):
        node = find_node()
        if not node:
            self.skipTest("未找到 Node，可跳过 node --check")
        proc = subprocess.run(
            [node, "--check", str(JS_PATH)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
        self.assertEqual(proc.returncode, 0, "node --check 失败：\n" + proc.stderr[-2000:])

    # ---- 无外部资源 -----------------------------------------------------

    def test_no_external_urls_or_network_resources(self):
        self.assertIsNone(re.search(r"https?://", self.js_nocomment), "platform.js 不应包含外部 http(s) URL")
        self.assertIsNone(re.search(r"https?://", self.css_nocomment), "platform.css 不应包含外部 URL")
        self.assertIsNone(re.search(r"@import", self.css_nocomment), "CSS 不应使用 @import")
        self.assertIsNone(re.search(r"url\s*\(", self.css_nocomment), "CSS 不应引用外部/图片 url()")
        self.assertNotIn("@font-face", self.css_nocomment)
        self.assertNotIn("//cdn", self.js_nocomment.lower())
        self.assertNotIn("cdn.", self.js_nocomment.lower())
        for token in ("XMLHttpRequest", "WebSocket", "sendBeacon", "EventSource", "importScripts", "navigator.sendBeacon"):
            self.assertNotIn(token, self.js, f"不应使用 {token}（无外部请求）")
        # 唯一网络出口：同源 POST /api/manage/platform。
        self.assertEqual(self.js.count("fetch("), 1, "只应有一处 fetch 调用")
        self.assertIn('var API_URL = "/api/manage/platform";', self.js)
        self.assertIn("method: \"POST\"", self.js)
        self.assertIn('"Content-Type": "application/json"', self.js)
        self.assertIn("credentials: \"same-origin\"", self.js)
        self.assertIn("cache: \"no-store\"", self.js)

    def test_only_same_origin_preview_and_backup_urls(self):
        self.assertIn('var MEDIA_PREVIEW_URL = "/media-preview/";', self.js)
        self.assertIn('var INTERACTIVE_PREVIEW_URL = "/interactive-preview/";', self.js)
        self.assertIn('var BACKUP_URL = "/api/manage/platform/backup/";', self.js)
        self.assertIn("encodeURIComponent", self.js)
        self.assertIn("mediaPreviewUrl", self.js)
        self.assertIn("interactivePreviewUrl", self.js)
        self.assertIn("backupDownloadUrl", self.js)

    # ---- 无 HTML 注入 ---------------------------------------------------

    def test_no_html_string_injection(self):
        for token in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "document.writeln"):
            self.assertNotIn(token, self.js, f"platform.js 不应使用 {token}")
        self.assertIsNone(re.search(r"\beval\s*\(", self.js), "不应使用 eval")
        self.assertNotIn("new Function", self.js, "不应使用 new Function")
        self.assertIsNone(re.search(r"\balert\s*\(", self.js), "不应使用 alert")
        self.assertIsNone(re.search(r"\bprompt\s*\(", self.js), "不应使用 prompt")
        self.assertNotIn("window.confirm", self.js, "确认使用自建 dialog，不用 window.confirm")
        self.assertNotIn(".confirm(", self.js, "确认使用自建 dialog")
        # 用户文本走 textContent / createTextNode。
        self.assertGreaterEqual(self.js.count("textContent"), 25, "用户数据应通过 textContent 写入")
        self.assertGreaterEqual(self.js.count("text:"), 100, "大量文本应通过 h(..., {text}) 走 textContent")
        self.assertIn("document.createTextNode", self.js)
        self.assertIn('else if (key === "text") node.textContent = String(value);', self.js)
        self.assertIn("function append(parent, child)", self.js)

    # ---- 对话框 / 触发器 / 键盘 / 焦点 -----------------------------------

    def test_dialog_shell_and_trigger_delegation(self):
        self.assertIn('id: "platform-hub"', self.js)
        self.assertIn('class: "pf-dialog"', self.js)
        self.assertIn("document.body.appendChild(hub)", self.js)
        self.assertIn("openHub(trigger)", self.js)
        self.assertIn("function openHub(", self.js)
        self.assertIn("showModal", self.js)
        self.assertIn("lastTrigger", self.js)
        self.assertIn("document.contains(lastTrigger)", self.js)
        self.assertIn(".focus()", self.js)
        self.assertIn('hub.addEventListener("cancel"', self.js)
        self.assertIn("event.preventDefault()", self.js)
        self.assertIn("requestCloseHub", self.js)
        self.assertIn("function closeHub(", self.js)
        self.assertIn("root.StudioPlatform = {", self.js)
        self.assertIn("openTab:", self.js)

    def test_tabs_are_accessible_and_complete(self):
        for tab in ("profile", "inbox", "media", "imports", "interactive", "portfolio", "publish"):
            self.assertIn(f'id: "{tab}"', self.js, f"缺少标签定义 {tab}")
            self.assertIn(f'data-pf-tab', self.js)
        for label in ("创作档案", "收件箱", "素材库", "导入", "交互作品", "作品集", "发布与迁移"):
            self.assertIn(label, self.js, f"缺少标签文案：{label}")
        self.assertIn('role: "tablist"', self.js)
        self.assertIn('role: "tab"', self.js)
        self.assertIn('role: "tabpanel"', self.js)
        self.assertIn('"aria-selected"', self.js)
        self.assertIn('"aria-controls"', self.js)
        self.assertIn('"aria-labelledby"', self.js)
        self.assertIn('tabindex: def.id === state.activeTab ? "0" : "-1"', self.js)
        for key in ('"ArrowRight"', '"ArrowLeft"', '"Home"', '"End"'):
            self.assertIn(key, self.js, f"标签键盘导航缺少 {key}")
        self.assertIn("panelSection(", self.js)
        self.assertIn('hidden: name !== state.activeTab', self.js)

    def test_confirm_dialog_is_separate_accessible_and_defaults_to_cancel(self):
        self.assertIn('id: "platform-confirm"', self.js)
        self.assertIn('class: "pf-confirm"', self.js)
        self.assertIn("function askConfirm(", self.js)
        self.assertIn("function settleConfirm(", self.js)
        self.assertIn('"aria-describedby": "pf-confirm-message"', self.js)
        self.assertIn('"aria-labelledby": "pf-confirm-title"', self.js)
        self.assertIn('role: "alert"', self.js)
        self.assertIn("if (opts.focus === \"confirm\") ui.confirmOk.focus();", self.js)
        self.assertIn("else ui.confirmCancel.focus();", self.js)
        self.assertIn('confirmDlg.addEventListener("close"', self.js)
        self.assertIn('confirmDlg.addEventListener("click"', self.js)
        self.assertIn("pending.resolve({ confirmed: false, values: {} })", self.js)

    # ---- 协议动作 -------------------------------------------------------

    def test_all_platform_api_actions_are_used(self):
        actions = [
            "dashboard",
            "templates",
            "draft.get",
            "draft.save",
            "draft.preview",
            "draft.check",
            "draft.publish",
            "draft.versions",
            "draft.rollback",
            "inbox.list",
            "inbox.add",
            "inbox.delete",
            "inbox.promote",
            "media.list",
            "media.add",
            "media.compress",
            "media.select_public",
            "media.unselect_public",
            "media.delete",
            "media.references",
            "import.markdown",
            "import.word",
            "import.images",
            "interactive.list",
            "interactive.import",
            "interactive.get",
            "interactive.update",
            "interactive.preflight",
            "interactive.publish",
            "interactive.rollback",
            "interactive.versions",
            "interactive.remove_public",
            "work.list",
            "work.get",
            "work.save",
            "work.publish",
            "work.unpublish",
            "work.rollback",
            "work.export",
            "ops.check",
            "ops.backup.create",
            "ops.backup.list",
            "ops.backup.verify",
            "ops.backup.restore",
            "ops.export",
            "ops.schedule.add",
            "ops.schedule.list",
            "ops.schedule.cancel",
        ]
        for action in actions:
            self.assertIn(f'"{action}"', self.js, f"缺少 API 动作：{action}")
        # 不调用契约外 / 未实现的动作。
        for absent in ("ops.schedule.tick", "draft.delete", "post.check", "system.info"):
            self.assertNotIn(f'api("{absent}"', self.js, f"不应调用未在 UI 范围内使用的动作：{absent}")

    def test_api_errors_are_localized_for_413_409_400(self):
        for status in (413, 409, 400):
            self.assertIn(f"HTTP {status}", self.js)
        self.assertIn("内容过大（HTTP 413）", self.js)
        self.assertIn("状态冲突（HTTP 409）", self.js)
        self.assertIn("请求有误（HTTP 400）", self.js)
        self.assertIn("无法连接 Local Studio", self.js)
        self.assertIn("defaultHttpMessage", self.js)
        self.assertIn("data.detail", self.js)
        self.assertIn("response.ok", self.js)

    # ---- 写操作确认 -----------------------------------------------------

    CONFIRMED_FLOWS = {
        "draft.publish": "publishDraftFlow",
        "draft.rollback": "rollbackDraftFlow",
        "inbox.delete": "deleteInboxFlow",
        "media.select_public": "selectPublicFlow",
        "media.unselect_public": "unselectPublicFlow",
        "media.delete": "deleteMediaFlow",
        "interactive.publish": "publishInteractiveFlow",
        "interactive.rollback": "rollbackInteractiveFlow",
        "interactive.remove_public": "unpublishInteractiveFlow",
        "work.publish": "publishWorkFlow",
        "work.unpublish": "unpublishWorkFlow",
        "work.rollback": "rollbackWorkFlow",
        "ops.backup.restore": "restoreBackupFlow",
        "ops.schedule.cancel": "cancelScheduleFlow",
    }

    def test_write_actions_confirm_then_send_confirm_true(self):
        for action, flow in self.CONFIRMED_FLOWS.items():
            body = function_body(self.js, flow)
            self.assertTrue(body, f"找不到确认流程函数：{flow}")
            self.assertIn("askConfirm(", body, f"{flow} 应先弹出确认层")
            pattern = re.compile(r'api\("' + re.escape(action) + r'",\s*\{[^}]*confirm:\s*true')
            self.assertRegex(body, pattern, f"{action} 请求必须带 confirm: true，且位于 {flow} 内")
        self.assertGreaterEqual(self.js.count("await askConfirm("), 14, "确认层调用次数不足")

    def test_additional_writes_are_explicitly_confirmed(self):
        # 这些写操作后端不强制 confirm: true，但 UI 仍先弹出确认层。
        for flow in (
            "promoteEntryFlow",
            "compressMediaFlow",
            "createBackupFlow",
            "addScheduleFlow",
            "newDraftFlow",
        ):
            body = function_body(self.js, flow)
            self.assertTrue(body, f"找不到流程函数：{flow}")
            self.assertIn("askConfirm(", body, f"{flow} 应显式确认")
        # 切换/关闭时若有未保存修改也要确认，避免静默丢失。
        self.assertIn("放弃未保存的草稿修改", self.js)
        self.assertIn("放弃未保存的修改", self.js)
        self.assertIn("放弃未保存的作品修改", self.js)

    def test_publish_confirmations_mention_no_auto_push(self):
        for flow in ("publishDraftFlow", "publishInteractiveFlow", "publishWorkFlow", "publishDraftFlow"):
            body = function_body(self.js, flow)
            self.assertIn("不会自动", body, f"{flow} 的确认文案应说明不会自动推送/部署")
        self.assertIn("不会自动 git commit / push / 部署", self.js)
        self.assertIn("confirmLabel: \"确认发布\"", self.js)
        self.assertIn("confirmLabel: \"确认发布所选资源\"", self.js)
        self.assertIn("confirmLabel: \"确认回滚\"", self.js)
        self.assertIn("confirmLabel: \"确认下架\"", self.js)
        self.assertIn("confirmLabel: \"确认删除\"", self.js)
        self.assertIn("confirmLabel: \"确认取消公开\"", self.js)
        self.assertIn("confirmLabel: \"确认恢复备份\"", self.js)
        self.assertIn("confirmLabel: \"确认取消排期\"", self.js)
        self.assertIn("confirmLabel: \"确认公开\"", self.js)
        self.assertIn("confirmLabel: \"确认恢复备份\"", self.js)

    # ---- 沙箱 iframe 与预览 --------------------------------------------

    def test_sandboxed_iframes(self):
        # 草稿预览：sandbox="" + srcdoc（不执行脚本）。
        self.assertIn('attrs: { "data-pf-draft-frame": "", sandbox: "" }', self.js)
        self.assertIn("ui.previewFrame.srcdoc = html;", self.js)
        self.assertIn('title: "草稿预览（只读沙箱，不执行脚本）"', self.js)
        # 交互预览：sandbox="allow-scripts"，绝不授予同源。
        self.assertIn('sandbox: "allow-scripts"', self.js)
        self.assertNotIn("allow-same-origin", self.js)
        self.assertNotIn("allow-forms", self.js)
        self.assertNotIn("allow-popups", self.js)
        self.assertNotIn("allow-top-navigation", self.js)
        self.assertIn('"data-pf-live-frame": ""', self.js)
        self.assertIn("frame.src = \"about:blank\"", self.js)
        # 预览 URL 拼接与路径清洗。
        self.assertIn("function safeEntry(", self.js)
        self.assertIn('if (part === "." || part === ".."', self.js)
        self.assertIn("function interactivePreviewUrl(", self.js)
        self.assertIn("function mediaPreviewUrl(", self.js)

    def test_interactive_assets_default_unchecked_and_entry_required(self):
        self.assertIn("checked: state.interactive.checked[path] === true", self.js)
        self.assertIn("state.interactive.checked = {};", self.js)
        self.assertIn('"入口 · 必选"', self.js)
        self.assertIn("入口 HTML 必须勾选后才能发布", self.js)
        self.assertIn("selected.indexOf(entryPath) < 0", self.js)
        self.assertIn("默认全部不勾选", self.js)
        self.assertIn("默认不勾选任何资源", self.js)
        self.assertIn("public_assets: selected", self.js)
        self.assertIn("confirm: true", self.js)
        # 不应存在把资源默认勾上的写法。
        self.assertNotIn("checked: true", function_body(self.js, "renderInteractiveDetail"))
        # 入口识别：优先报告标记，其次路径匹配；public_assets 原样回传报告 path。
        self.assertIn("flagged.is_entry === true || flagged.entry === true", self.js)
        self.assertIn("function entryAssetPath(", self.js)
        self.assertIn("function effectiveAssets(", self.js)

    def test_media_preview_elements(self):
        self.assertIn('h("audio", { class: "pf-media-audio", controls: true, preload: "metadata"', self.js)
        self.assertIn('h("video", { class: "pf-media-video", controls: true, preload: "metadata"', self.js)
        self.assertIn('h("img", { class: "pf-media-image"', self.js)
        self.assertIn('"在新窗口打开 " + label + " ↗"', self.js)
        self.assertIn("mediaPreviewUrl(id, \"original\")", self.js)
        self.assertIn("variant === \"derivative\" ? \"derivative\" : \"original\"", self.js)
        self.assertIn('target: "_blank", rel: "noopener"', self.js)
        self.assertIn("rel: \"noopener noreferrer\"", self.js)

    # ---- 各分区功能点 ---------------------------------------------------

    def test_profile_features(self):
        for field in (
            "draft-title",
            "draft-title-en",
            "draft-summary",
            "draft-summary-en",
            "draft-kind",
            "draft-date",
            "draft-tags",
            "draft-references",
            "draft-content",
            "draft-content-en",
        ):
            self.assertIn(f'"{field}"', self.js, f"草稿编辑器缺字段 {field}")
        for label in ("新建草稿", "保存草稿", "预览", "检查", "发布…", "回滚…", "待翻译", "最近更新", "已发布"):
            self.assertIn(label, self.js, f"创作档案缺文案：{label}")
        self.assertIn('api("draft.save"', self.js)
        self.assertIn('api("draft.preview"', self.js)
        self.assertIn('api("draft.check"', self.js)
        self.assertIn("draftPayloadFromTemplate", self.js)
        self.assertIn("draftVersions", self.js)
        self.assertIn("已自动保存当前修改后再预览", self.js)
        self.assertIn("已自动保存当前修改后再检查", self.js)

    def test_inbox_features(self):
        for kind in ("inspiration", "reference", "image", "draft"):
            self.assertIn(f'id: "{kind}"', self.js)
        for label in ("添加到收件箱", "转为草稿", "转为素材", "删除…", "收件箱"):
            self.assertIn(label, self.js, f"收件箱缺文案：{label}")
        self.assertIn('api("inbox.add"', self.js)
        self.assertIn("data_base64: base64", self.js)
        self.assertIn("entry: { kind: \"image\"", self.js)
        self.assertIn("source_url: sourceUrl", self.js)
        self.assertIn("function isHttpUrl(", self.js)
        self.assertIn('api("inbox.promote"', self.js)
        self.assertIn('api("inbox.delete"', self.js)

    def test_media_features(self):
        for action in (
            "media-upload",
            "media-compress",
            "media-select-public",
            "media-unselect-public",
            "media-delete",
            "media-preview",
            "media-refresh",
        ):
            self.assertIn(f'"{action}"', self.js, f"素材库缺动作 {action}")
        self.assertIn("multiple: true", self.js)
        self.assertIn("25 MiB 提醒", self.js)
        self.assertIn("单文件公开上限", self.js)
        self.assertIn("static/portfolio/", self.js)
        self.assertIn("孤儿素材", self.js)
        self.assertIn("refs.orphans", self.js)
        self.assertIn("取消公开", self.js)
        self.assertIn("readAsDataURL", self.js)
        self.assertIn("上传完成", self.js)
        self.assertIn("重复", self.js)

    def test_import_features(self):
        self.assertIn("webkitdirectory: true", self.js)
        self.assertIn("directory: true", self.js)
        self.assertIn('accept: ".md,.markdown,.txt"', self.js)
        self.assertIn('accept: ".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document"', self.js)
        self.assertIn('accept: "image/*"', self.js)
        self.assertIn('accept: ".html,.htm,.zip,text/html,application/zip"', self.js)
        for action in ("import-markdown", "import-word", "import-images", "import-interactive"):
            self.assertIn(f'"{action}"', self.js, f"导入缺动作 {action}")
        for label in ("读取并导入 Markdown", "读取并导入 Word", "读取并导入图片合集", "读取并导入交互作品"):
            self.assertIn(label, self.js, f"导入缺按钮：{label}")
        self.assertIn("WORD_LIMIT", self.js)
        self.assertIn("8 MB", self.js)
        self.assertIn("ARCHIVE_LIMIT", self.js)
        self.assertIn("FileReader", self.js)
        self.assertIn("onprogress", self.js)
        self.assertIn("setProgress(", self.js)
        self.assertIn("正在读取", self.js)
        self.assertIn("正在导入", self.js)
        self.assertIn("created", self.js)
        self.assertIn("skipped", self.js)
        self.assertIn("warnings", self.js)
        self.assertIn("errors", self.js)

    def test_interactive_features(self):
        for action in (
            "interactive-select",
            "interactive-preflight",
            "interactive-save",
            "interactive-publish",
            "interactive-rollback",
            "interactive-unpublish",
            "interactive-import-open",
            "interactive-open-imported",
            "interactive-check-entry",
            "interactive-check-all",
            "interactive-check-none",
        ):
            self.assertIn(f'"{action}"', self.js, f"交互作品缺动作 {action}")
        for field in ("iw-title", "iw-title-en", "iw-summary", "iw-summary-en", "iw-category", "iw-cover", "iw-license", "iw-date", "iw-tags", "iw-credits", "iw-version-note"):
            self.assertIn(f'"{field}"', self.js, f"交互元数据缺字段 {field}")
        for field in ("import-interactive-title", "import-interactive-title-en", "import-interactive-summary", "import-interactive-summary-en", "import-interactive-category", "import-interactive-date", "import-interactive-license", "import-interactive-credits"):
            self.assertIn(f'"{field}"', self.js, f"交互导入缺字段 {field}")
        self.assertIn("预检报告与公开资源选择", self.js)
        self.assertIn("version_note", self.js)
        self.assertIn("interactive-rollback", self.js)
        self.assertIn("releaseList", self.js)
        self.assertIn("只写入私有暂存", self.js)
        self.assertIn('api("interactive.import"', self.js)
        self.assertIn('api("interactive.update"', self.js)
        self.assertIn('api("interactive.preflight"', self.js)

    def test_portfolio_features(self):
        for field in ("work-title", "work-title-en", "work-summary", "work-summary-en", "work-kind", "work-category", "work-tags", "work-series", "work-series-order", "work-date", "work-cover", "work-downloads", "work-related", "work-license", "work-credits"):
            self.assertIn(f'"{field}"', self.js, f"作品集编辑器缺字段 {field}")
        for action in ("work-save", "work-publish", "work-unpublish", "work-rollback", "work-export-json", "work-export-markdown", "work-export-html", "work-open-interactive"):
            self.assertIn(f'"{action}"', self.js, f"作品集缺动作 {action}")
        self.assertIn("downloadsToText", self.js)
        self.assertIn("parseDownloads", self.js)
        self.assertIn("downloadExport", self.js)
        self.assertIn("URL.createObjectURL", self.js)
        self.assertIn("link.download", self.js)
        self.assertIn("base64ToBytes", self.js)
        self.assertIn("交互作品请在「交互作品」分区预览、预检并显式勾选公开资源后发布", self.js)
        self.assertIn("function isInteractiveWork(", self.js)

    def test_publish_and_migration_features(self):
        for action in (
            "ops-check",
            "ops-export",
            "backup-create",
            "backup-verify",
            "backup-restore",
            "backup-download",
            "schedule-add",
            "schedule-cancel",
        ):
            self.assertIn(f'"{action}"', self.js, f"发布与迁移缺动作 {action}")
        for label in ("发布前检查", "本地备份与恢复", "导出下载", "本地定时发布", "运行检查", "创建备份…", "校验", "恢复…", "生成导出并下载", "添加排期…", "取消排期…"):
            self.assertIn(label, self.js, f"发布与迁移缺文案：{label}")
        self.assertIn("仅在本机 Studio 运行时执行", self.js)
        self.assertIn("不推送、不部署", self.js)
        self.assertIn("关机或退出期间不会执行", self.js)
        self.assertIn("下次启动会补发本地发布", self.js)
        self.assertIn("不是云端定时任务", self.js)
        self.assertIn("type: \"datetime-local\"", self.js)
        self.assertIn("北京时间", self.js)
        self.assertIn("restored_to", self.js)
        self.assertIn("恢复目录", self.js)
        self.assertIn("下载 ZIP", self.js)
        self.assertIn("download: true", self.js)
        self.assertIn("backupDownloadUrl(id)", self.js)
        self.assertIn('h("a", { class: "pf-btn pf-btn-sm", href: backupDownloadUrl(id)', self.js)
        self.assertIn("zip", self.js)
        self.assertIn("restoreBackupFlow", self.js)
        self.assertIn("verifyBackupFlow", self.js)
        self.assertIn("createBackupFlow", self.js)

    def test_platform_requests_are_serialized_and_retry_lock_conflicts(self):
        # /api/manage/platform 用非阻塞发布锁；UI 必须串行发请求，避免自相 409。
        self.assertIn("var apiChain = Promise.resolve();", self.js)
        self.assertIn("function apiWithRetry(action, payload, options, attempt)", self.js)
        self.assertIn("apiChain.then(run, run)", self.js)
        self.assertIn("正在同步|请稍后|请等待|稍后再试", self.js)
        self.assertIn("attempt < 5", self.js)
        self.assertIn("业务 409 不重试", self.js)
        self.assertEqual(self.js.count("fetch("), 1, "仍应只有一个 fetch 出口（apiOnce）")
        self.assertIn("function apiOnce(action, payload, options)", self.js)

    def test_interactive_publish_result_reads_nested_publish_payload(self):
        # platform_ops.publish_work 把交互资源结果放在 data.interactive 里。
        self.assertIn('var pub = payload.interactive && typeof payload.interactive === "object" ? payload.interactive : payload;', self.js)
        self.assertIn("交互资源版本", self.js)
        self.assertIn("pub.public_dir", self.js)
        self.assertIn("pub.entry_url", self.js)
        self.assertIn("pub.total_bytes", self.js)

    def test_anti_double_submit_and_busy_states(self):
        self.assertIn("function runAction(button, task)", self.js)
        self.assertIn('if (button && button.dataset.pfBusy === "1") return Promise.resolve();', self.js)
        self.assertIn('button.disabled = true;', self.js)
        self.assertIn('button.setAttribute("aria-busy", "true")', self.js)
        self.assertIn('button.classList.add("is-busy")', self.js)
        self.assertIn("restoreButton(button)", self.js)
        self.assertIn("function actionButton(", self.js)
        self.assertIn("function readFile(file, mode, onProgress)", self.js)
        self.assertIn("is-indeterminate", self.js)

    def test_error_and_status_feedback(self):
        self.assertIn("function notify(message, kind)", self.js)
        self.assertIn("function setPanelStatus(name, message, kind)", self.js)
        self.assertIn("function setStatusNode(node, message, kind)", self.js)
        self.assertIn("function showLoading(node, text)", self.js)
        self.assertIn("function showEmpty(node, text)", self.js)
        self.assertIn('"data-pf-toasts": "", "aria-live": "polite"', self.js)
        self.assertIn('role: type === "error" ? "alert" : "status"', self.js)
        self.assertIn("pf-toast is-", self.js)

    def test_stable_qa_hooks(self):
        for hook in (
            "data-pf-hub",
            "data-pf-tab",
            "data-pf-panel",
            "data-pf-confirm-ok",
            "data-pf-confirm-cancel",
            "data-pf-confirm-body",
            "data-pf-field",
            "data-pf-action",
            "data-pf-drafts",
            "data-pf-inbox",
            "data-pf-media",
            "data-pf-iw-list",
            "data-pf-iw-detail",
            "data-pf-iw-resources",
            "data-pf-iw-selection",
            "data-pf-asset",
            "data-pf-entry",
            "data-pf-works",
            "data-pf-work-detail",
            "data-pf-backups",
            "data-pf-schedule",
            "data-pf-check-result",
            "data-pf-export-result",
            "data-pf-restore-result",
            "data-pf-draft-frame",
            "data-pf-iw-frame",
            "data-pf-iw-publish-result",
            "data-pf-schedule-note",
        ):
            self.assertIn(hook, self.js, f"缺少稳定 QA 钩子：{hook}")
        for field in ("inbox-kind", "inbox-title", "inbox-text", "inbox-source", "inbox-tags", "inbox-file", "media-files", "media-title", "media-tags", "media-search", "media-kind-filter", "check-type", "check-target", "export-type", "export-target", "export-format", "backup-note", "schedule-type", "schedule-target", "schedule-due"):
            self.assertIn(f'"{field}"', self.js, f"缺少稳定字段钩子：{field}")

    # ---- CSS ------------------------------------------------------------

    def test_css_uses_warm_paper_variables_with_fallbacks(self):
        for snippet in (
            "var(--surface, #fbf8f1)",
            "var(--surface-2, #f4efe5)",
            "var(--ink, #1b211c)",
            "var(--ink-soft, #596158)",
            "var(--accent, #c65a3d)",
            "var(--accent-deep, #9d3e27)",
            "var(--accent-soft, #f0d9cf)",
            "var(--moss, #4b6758)",
            "var(--gold, #aa7b39)",
            "var(--serif,",
            "var(--sans,",
            "var(--mono,",
        ):
            self.assertIn(snippet, self.css, f"CSS 缺少变量回退：{snippet}")

    def test_css_dark_theme_mobile_focus_and_reduced_motion(self):
        self.assertIn('[data-theme="dark"] #platform-hub', self.css)
        self.assertIn('[data-theme="dark"] .pf-confirm', self.css)
        self.assertIn('[data-theme="dark"] .pf-preview', self.css)
        self.assertIn("@media (max-width: 1080px)", self.css)
        self.assertIn("@media (max-width: 940px)", self.css)
        self.assertIn("@media (max-width: 760px)", self.css)
        self.assertIn("@media (max-width: 420px)", self.css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css)
        self.assertIn(":focus-visible", self.css)
        self.assertIn("animation: none !important", self.css)
        self.assertIn("transition-duration: 0.001ms !important", self.css)
        self.assertIn("width: 100vw;", self.css)
        self.assertIn("height: 100dvh;", self.css)
        self.assertIn("overflow-x: auto;", self.css)
        self.assertIn("min-width: 0;", self.css)
        self.assertIn("overflow-wrap: anywhere;", self.css)

    def test_css_braces_balanced_and_scoped(self):
        self.assertEqual(self.css.count("{"), self.css.count("}"), "CSS 花括号不平衡")
        self.assertEqual(self.css.count("("), self.css.count(")"), "CSS 圆括号不平衡")
        self.assertIn("#platform-hub.pf-dialog", self.css)
        self.assertIn("#platform-hub.pf-dialog::backdrop", self.css)
        self.assertIn(".pf-confirm::backdrop", self.css)
        self.assertIn(".pf-preview::backdrop", self.css)
        self.assertIn(".pf-iw-frame", self.css)
        self.assertIn(".pf-media-audio", self.css)
        self.assertIn(".pf-media-video", self.css)
        self.assertIn(".pf-toasts", self.css)
        self.assertIn(".pf-progress", self.css)
        self.assertIn(".pf-dialog input[type=\"checkbox\"]", self.css)
        # 样式必须限定在创作中心作用域内，不污染 Studio 其他区域。
        unscoped = []
        for match in re.finditer(r"(^|\n)([^\n@{}]+)\{", self.css_nocomment):
            selector = match.group(2).strip()
            if not selector or selector.startswith(("from", "to", "0%", "100%", "50%", "30%")):
                continue
            for part in selector.split(","):
                part = part.strip()
                if not part:
                    continue
                if not re.search(r"(#platform-hub|\.pf-|platform-confirm|platform-draft-preview|platform-media-preview|data-theme)", part):
                    unscoped.append(part)
        self.assertEqual(unscoped[:10], [], f"存在未限定作用域的 CSS 选择器：{unscoped[:10]}")

    def test_no_external_fonts_or_images_in_css(self):
        self.assertNotIn("fonts.googleapis", self.css)
        self.assertNotIn("fonts.gstatic", self.css)
        self.assertNotIn("data:image", self.css)
        self.assertNotIn("cdnjs", self.css)
        self.assertNotIn("unpkg", self.css)
        self.assertNotIn("jsdelivr", self.css)

    # ---- 文案覆盖 -------------------------------------------------------

    def test_required_user_facing_copy(self):
        for text in (
            "创作中心",
            "私有草稿、素材与作品只存本机",
            "发布前检查",
            "本地备份与恢复",
            "本地定时发布",
            "只读沙箱",
            "只写入本机",
            "不推送、不部署",
            "不自动推送或部署",
            "仅在本机 Studio 运行时执行",
            "关机或退出期间不会执行",
            "下次启动会补发本地发布",
            "25 MiB",
            "Cloudflare Pages",
            "入口 · 必选",
            "入口 HTML 必须勾选后才能发布",
            "默认全部不勾选",
            "默认不勾选任何资源",
            "仅勾选入口",
            "全选",
            "清空",
            "公开版本",
            "派生版本（推荐）",
            "原始文件",
            "取消公开",
            "孤儿素材",
            "待翻译",
            "最近更新",
            "已发布",
            "版本记录",
            "回滚…",
            "确认发布",
            "确认回滚",
            "确认下架",
            "确认删除",
            "确认取消公开",
            "确认恢复备份",
            "确认取消排期",
            "确认公开",
        ):
            self.assertIn(text, self.js, f"缺少用户可见文案：{text}")


class StudioUiPureFunctionTests(unittest.TestCase):
    """Node 中加载 platform.js（无 document），测试纯函数行为。"""

    HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[1], "utf8");
const ctx = {};
vm.createContext(ctx);
vm.runInContext(src, ctx, { filename: "platform.js" });
const p = ctx.StudioPlatformPure;
if (!p) { console.log(JSON.stringify({ __error: "StudioPlatformPure missing" })); process.exit(0); }
const out = {};
function safe(name, fn) {
  try { out[name] = fn(); } catch (e) { out[name] = { __error: String(e && e.message || e) }; }
}
safe("formatBytes", () => [p.formatBytes(0), p.formatBytes(1024), p.formatBytes(1536), p.formatBytes(1048576), p.formatBytes(26214400), p.formatBytes(1073741824), p.formatBytes(-1), p.formatBytes("x")]);
safe("formatTime", () => [p.formatTime("2027-01-02T15:10:00"), p.formatTime("2027-01-02T15:10:00Z"), p.formatTime("2027-01-02T15:27:00+08:00"), p.formatTime("2027-01-02T15:10:00.123456+08:00"), p.formatTime(""), p.formatTime(null)]);
safe("parseTags", () => [p.parseTags("a, b，c\n a"), p.parseTags(["x", " y ", "x", ""]), p.parseTags("")]);
safe("parseReferences", () => p.parseReferences("  A | B | 2020  \n\n C \n"));
safe("referencesToText", () => [p.referencesToText("x\ny"), p.referencesToText([{ author: "A", title: "T", year: "2020", url: "u" }]), p.referencesToText([{ author: "A", title: "T" }]), p.referencesToText("")]);
safe("downloads", () => [p.parseDownloads("PDF 下载 | static/a.pdf\nstatic/b.pdf\n\n| nopath\nlabel |"), p.downloadsToText(p.parseDownloads("PDF 下载 | static/a.pdf\nstatic/b.pdf")), p.downloadsToText([{ label: "X", path: "p" }, "q"]), p.downloadsToText(null)]);
safe("safeFilename", () => [p.safeFilename("a/b:c*?.zip"), p.safeFilename("..."), p.safeFilename(""), p.safeFilename("normal-file.md")]);
safe("guessMime", () => [p.guessMime("a.json"), p.guessMime("a.md"), p.guessMime("a.html"), p.guessMime("a.zip"), p.guessMime("a.bin")]);
safe("entryAssetPath", () => [
  p.entryAssetPath({ entry: "index.html", assets: [{ path: "index.html", kind: "html", entry: true }, { path: "app.js", kind: "js" }] }, { interactive: { entry: "index.html" } }),
  p.entryAssetPath({ entry: "sub/index.html", assets: [{ path: "sub/index.html", kind: "html", entry: true }, { path: "sub/a.js", kind: "js" }] }, { interactive: { entry: "sub/index.html" } }),
  p.entryAssetPath({ assets: [{ path: "index.html", kind: "html" }, { path: "a.js", kind: "js" }] }, { interactive: { entry: "index.html" } }),
  p.entryAssetPath({ entry: "index.html", assets: [{ path: "", kind: "html" }, { path: "app.js", kind: "js" }] }, { interactive: { entry: "index.html" } }),
  p.entryAssetPath({ entry: "app.html", assets: [{ path: "x.js", kind: "js" }] }, {}),
  p.entryAssetPath({ assets: [{ path: "a.html", kind: "html" }, { path: "b.js", kind: "js" }] }, {}),
  p.entryAssetPath({ assets: [{ path: "a.html", kind: "html" }, { path: "b.html", kind: "html" }] }, { interactive: { entry: "b.html" } })
]);
safe("effectiveAssets", () => [
  p.effectiveAssets({ assets: [{ path: "index.html", kind: "html", size: 5 }] }, { interactive: { entry: "index.html" } }).map(a => a.path),
  p.effectiveAssets({ assets: [{ path: "a.js", kind: "js", size: 3 }] }, { interactive: { entry: "index.html" } }).map(a => a.path + ":" + (a.synthetic === true)),
  p.effectiveAssets(null, { interactive: { entry: "index.html" } }).map(a => a.path + ":" + (a.synthetic === true))
]);
safe("selectedAssetPaths", () => [
  p.selectedAssetPaths([{ path: "index.html" }, { path: "a.js" }, { path: "b.css" }], {}),
  p.selectedAssetPaths([{ path: "index.html" }, { path: "a.js" }, { path: "b.css" }], { "b.css": true, "index.html": true, "nope": true }),
  p.selectedAssetPaths([{ path: "" }, { path: "a.js" }], { "": true, "a.js": true })
]);
safe("isEntryAsset", () => [p.isEntryAsset({ path: "index.html" }, "index.html"), p.isEntryAsset({ path: "" }, ""), p.isEntryAsset({ path: "a.js" }, "index.html")]);
safe("interactivePreviewUrl", () => [
  p.interactivePreviewUrl("glade", "index.html"),
  p.interactivePreviewUrl("a b", "sub/entry x.html"),
  p.interactivePreviewUrl("x", "../secret.html"),
  p.interactivePreviewUrl("x", "a/../../b.html"),
  p.interactivePreviewUrl("x", "/abs/index.html"),
  p.interactivePreviewUrl("x", ""),
  p.interactivePreviewUrl("x", "a\\b.html")
]);
safe("mediaPreviewUrl", () => [p.mediaPreviewUrl("a b", "derivative"), p.mediaPreviewUrl("id", "original"), p.mediaPreviewUrl("id", "weird")]);
safe("backupDownloadUrl", () => p.backupDownloadUrl("20270102-abc"));
safe("errorText", () => [
  p.errorText(Object.assign(new Error("文件过大。"), { status: 413, detail: "单个导入文件上限 160.0 MB" })),
  p.errorText(Object.assign(new Error("slug 已存在"), { status: 409 })),
  p.errorText(Object.assign(new Error("参数错误"), { status: 400 })),
  p.errorText(Object.assign(new Error("boom"), { status: 500 })),
  p.errorText(new Error("plain")),
  p.errorText(null),
  p.errorText(Object.assign(new Error("已有 HTTP 413 标记"), { status: 413 }))
]);
safe("draftPayloadFromTemplate", () => {
  const tpl = { id: "article", name: "文章", kind: "article", defaults: { tags: ["a"], references: ["r"], series: "S", title: "旧标题", content: "旧" }, content: "# 中文", content_en: "# EN" };
  return p.draftPayloadFromTemplate(tpl, "未命名草稿");
});
safe("normalizeIssue", () => [
  p.normalizeIssue("plain string"),
  p.normalizeIssue({ level: "warning", code: "c1", message: "m1" }),
  p.normalizeIssue({ level: "ERROR", message: "m2" }),
  p.normalizeIssue({ level: "info", message: "m3" }),
  p.normalizeIssue({ message: "m4" }),
  p.normalizeIssue(null)
]);
safe("issueList", () => [p.issueList(null), p.issueList("s"), p.issueList([{ level: "warn", message: "w" }, "i"])]);
safe("normalizeSummary", () => [p.normalizeSummary(null, [{ level: "error" }, { level: "warn" }, { level: "warn" }, { level: "info" }]), p.normalizeSummary({ errors: 1, warnings: 2, infos: 3 }, []), p.normalizeSummary({}, [{ level: "error" }])]);
safe("collectCheckIssues", () => [
  p.collectCheckIssues({ ok: false, errors: ["e1"], warnings: [{ message: "w1" }], issues: [] }),
  p.collectCheckIssues({ issues: [{ level: "error", message: "only" }], errors: ["ignored"] }),
  p.collectCheckIssues(null)
]);
safe("names", () => [p.isMarkdownName("a.md"), p.isMarkdownName("a.MARKDOWN"), p.isMarkdownName("a.txt"), p.isMarkdownName("a.docx"), p.isWordName("a.docx"), p.isWordName("a.doc"), p.isInteractiveName("a.html"), p.isInteractiveName("a.htm"), p.isInteractiveName("a.zip"), p.isInteractiveName("a.js")]);
safe("urls", () => [p.isHttpUrl("https://example.com/x"), p.isHttpUrl("http://example.com"), p.isHttpUrl("javascript:alert(1)"), p.isHttpUrl("/static/x"), p.isHttpUrl("data:text/html,x"), p.isHttpUrl("")]);
safe("labels", () => [p.kindLabel("article"), p.kindLabel("interactive"), p.kindLabel("custom-kind"), p.versionLabel({ version: 3 }), p.versionLabel({ id: "v-abc" }), p.versionLabel({}), p.draftId({ id: "d-1" }), p.draftId({ draft_id: "d-2" }), p.draftTitle({ title: "" , title_en: "EN" }), p.draftTitle({}), p.workTitle({ title: "W" }), p.workTitle({})]);
safe("normalizeAssetPath", () => [p.normalizeAssetPath("./a/b"), p.normalizeAssetPath("/a/b"), p.normalizeAssetPath("a\\b"), p.normalizeAssetPath(null)]);
console.log(JSON.stringify(out));
"""

    @classmethod
    def setUpClass(cls):
        cls.node = find_node()
        if not cls.node:
            raise unittest.SkipTest("未找到 Node，跳过纯函数测试")
        proc = subprocess.run(
            [cls.node, "-e", cls.HARNESS, str(JS_PATH)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
        if proc.returncode != 0:
            raise AssertionError("Node 纯函数测试失败：\n" + proc.stderr[-3000:])
        cls.out = json.loads(proc.stdout.strip().splitlines()[-1])
        if "__error" in cls.out:
            raise AssertionError("platform.js 在无 DOM 环境下未暴露纯函数：" + str(cls.out["__error"]))

    def test_format_bytes(self):
        self.assertEqual(
            self.out["formatBytes"],
            ["0 B", "1.0 KB", "1.5 KB", "1.00 MB", "25.0 MB", "1.00 GB", "—", "—"],
        )

    def test_format_time(self):
        self.assertEqual(
            self.out["formatTime"],
            ["2027-01-02 15:10:00", "2027-01-02 15:10:00", "2027-01-02 15:27:00", "2027-01-02 15:10:00", "", ""],
        )

    def test_parse_tags(self):
        self.assertEqual(self.out["parseTags"], [["a", "b", "c"], ["x", "y"], []])

    def test_references_roundtrip(self):
        self.assertEqual(self.out["parseReferences"], ["A | B | 2020", "C"])
        self.assertEqual(self.out["referencesToText"], ["x\ny", "A | T | 2020 | u", "A | T", ""])

    def test_downloads_parse_and_serialize(self):
        parsed, serialized, list_text, empty = self.out["downloads"]
        self.assertEqual(parsed, [{"label": "PDF 下载", "path": "static/a.pdf"}, {"path": "static/b.pdf"}, {"path": "nopath"}])
        self.assertEqual(serialized, "PDF 下载 | static/a.pdf\nstatic/b.pdf")
        self.assertEqual(list_text, "X | p\nq")
        self.assertEqual(empty, "")

    def test_safe_filename_and_mime(self):
        self.assertEqual(self.out["safeFilename"], ["a_b_c__.zip", "download", "download", "normal-file.md"])
        self.assertEqual(
            self.out["guessMime"],
            ["application/json;charset=utf-8", "text/markdown;charset=utf-8", "text/html;charset=utf-8", "application/zip", "application/octet-stream"],
        )

    def test_entry_asset_path_prefers_report_flags_and_preserves_raw_path(self):
        self.assertEqual(
            self.out["entryAssetPath"],
            ["index.html", "sub/index.html", "index.html", "", "app.html", "a.html", "b.html"],
        )

    def test_effective_assets_adds_entry_placeholder_only_when_missing(self):
        self.assertEqual(self.out["effectiveAssets"], [["index.html"], ["index.html:true", "a.js:false"], ["index.html:true"]])

    def test_selected_assets_never_default_checked(self):
        self.assertEqual(self.out["selectedAssetPaths"], [[], ["index.html", "b.css"], ["", "a.js"]])

    def test_is_entry_asset(self):
        self.assertEqual(self.out["isEntryAsset"], [True, True, False])

    def test_interactive_preview_url_is_safe(self):
        self.assertEqual(
            self.out["interactivePreviewUrl"],
            [
                "/interactive-preview/glade/index.html",
                "/interactive-preview/a%20b/sub/entry%20x.html",
                "",
                "",
                "/interactive-preview/x/abs/index.html",
                "/interactive-preview/x/index.html",
                "/interactive-preview/x/a/b.html",
            ],
        )

    def test_media_preview_and_backup_urls(self):
        self.assertEqual(self.out["mediaPreviewUrl"], ["/media-preview/a%20b?variant=derivative", "/media-preview/id?variant=original", "/media-preview/id?variant=original"])
        self.assertEqual(self.out["backupDownloadUrl"], "/api/manage/platform/backup/20270102-abc")

    def test_error_text_localizes_http_status(self):
        self.assertEqual(
            self.out["errorText"],
            [
                "内容过大（HTTP 413）：文件过大。 · 单个导入文件上限 160.0 MB",
                "状态冲突（HTTP 409）：slug 已存在",
                "请求有误（HTTP 400）：参数错误",
                "本地服务出错（HTTP 500）：boom",
                "plain",
                "操作失败。",
                "已有 HTTP 413 标记",
            ],
        )

    def test_template_payload(self):
        self.assertEqual(
            self.out["draftPayloadFromTemplate"],
            {
                "tags": ["a"],
                "references": ["r"],
                "series": "S",
                "title": "未命名草稿",
                "kind": "article",
                "content": "# 中文",
                "content_en": "# EN",
                "summary": "",
                "source": "studio",
            },
        )

    def test_issue_normalization_and_summary(self):
        self.assertEqual(self.out["normalizeIssue"][0], {"level": "info", "code": "", "message": "plain string"})
        self.assertEqual(self.out["normalizeIssue"][1], {"level": "warn", "code": "c1", "message": "m1"})
        self.assertEqual(self.out["normalizeIssue"][2]["level"], "error")
        self.assertEqual(self.out["normalizeIssue"][4]["level"], "info")
        self.assertEqual(self.out["normalizeIssue"][5], None)
        self.assertEqual(self.out["issueList"], [[], [{"level": "info", "code": "", "message": "s"}], [{"level": "warn", "code": "", "message": "w"}, {"level": "info", "code": "", "message": "i"}]])
        self.assertEqual(self.out["normalizeSummary"], [{"errors": 1, "warnings": 2, "infos": 1}, {"errors": 1, "warnings": 2, "infos": 3}, {"errors": 1, "warnings": 0, "infos": 0}])
        collected = self.out["collectCheckIssues"]
        self.assertEqual([(i["level"], i["message"]) for i in collected[0]], [("error", "e1"), ("warn", "w1")])
        self.assertEqual([(i["level"], i["message"]) for i in collected[1]], [("error", "only")])
        self.assertEqual(collected[2], [])

    def test_name_helpers_and_labels(self):
        self.assertEqual(self.out["names"], [True, True, True, False, True, False, True, True, True, False])
        self.assertEqual(self.out["urls"], [True, True, False, False, False, False])
        self.assertEqual(self.out["labels"], ["文章", "交互作品", "custom-kind", "v3", "v-abc", "—", "d-1", "d-2", "EN", "未命名草稿", "W", "未命名作品"])
        self.assertEqual(self.out["normalizeAssetPath"], ["a/b", "a/b", "a/b", ""])


if __name__ == "__main__":
    unittest.main()
