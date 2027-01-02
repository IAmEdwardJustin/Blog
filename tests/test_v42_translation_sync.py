"""V4.2 Studio 翻译同步状态（内容哈希 + 本地持久化）的单元测试。

用 Node DOM stub + 假 localStorage 加载 ``studio/i18n.js`` 与 ``studio/studio.js``，
验证 V4.2 状态机与保存 / 确认 / 旧数据兼容规则：

* 稳定哈希：``hashSyncText`` 对规范化文本（CRLF、行尾空白、首尾空白）不敏感，
  且与 Python 参考实现逐位一致（算法被钉住，跨版本稳定）；
* 记录：``edward-translation-sync-v2:<slug>`` = ``{zhHash, enHash, syncedAt, version, enHead, basis}``；
  旧键 ``edward-translation-sync:<slug>`` 只读不写；
* 状态机：未翻译 / 翻译中 / 已完成 / 原文更新后待同步 / 待核对；完整文章走真实内容哈希，
  列表项（无正文）走源文件摘要 version + 英文标题 / 摘要指纹；
* 保存：英文变化或中英都没变 → 写当前哈希；只改中文 → 保留旧记录（→待同步）；
  英文清空 → 删记录；改 slug → 迁移；旧 v1 时间记录 → 仍可读但只显示「待核对」；
* 面板「确认已同步」写当前哈希（完整文章写内容哈希，列表项写版本锚定记录）；
* 面板显示 / 统计 / 点击打开 / 确认回调保持现有功能；中英 i18n 键齐全，``check_i18n.js`` 通过。

不启动 Studio 服务、不写仓库文件、不访问网络；所有 localStorage 都是内存里的假对象。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.support import REPO_ROOT, remove_tree

STUDIO = REPO_ROOT / "studio"
STUDIO_JS = STUDIO / "studio.js"
STUDIO_I18N = STUDIO / "i18n.js"

V2_PREFIX = "edward-translation-sync-v2:"
V1_PREFIX = "edward-translation-sync:"
FIXED_NOW = "2027-01-02T12:00:00.000Z"


def find_node() -> str | None:
    candidates: list[str | None] = [
        os.environ.get("STUDIO_NODE"),
        os.environ.get("NODE"),
        shutil.which("node"),
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.extend(
            str(path)
            for path in sorted(Path(appdata).glob("fnm/node-versions/*/installation/node.exe"), reverse=True)
        )
    candidates.extend([r"C:\Program Files\nodejs\node.exe", r"C:\Program Files (x86)\nodejs\node.exe"])
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def run_node(node: str, args: list[str], *, stdin: str | None = None, timeout: int = 90):
    return subprocess.run(
        [node, *args],
        cwd=str(REPO_ROOT),
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


# ---------------------------------------------------------------------------
# 哈希参考实现（与 studio/studio.js 的 FNV-1a + djb2 逐位一致）
# ---------------------------------------------------------------------------


def normalize_text(value) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip(" \t") for line in text.split("\n"))
    return text.strip()


def utf16_units(text: str) -> list[int]:
    """按 UTF-16 码元拆分（与 JS 的 charCodeAt 一致；BMP 外的字符会拆成代理对）。"""

    raw = text.encode("utf-16-le")
    return [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]


def fnv1a32(text: str, seed: int) -> int:
    digest = seed & 0xFFFFFFFF
    for unit in utf16_units(text):
        digest ^= unit
        digest = (digest * 16777619) & 0xFFFFFFFF
    return digest


def djb2(text: str, seed: int) -> int:
    digest = seed & 0xFFFFFFFF
    for unit in utf16_units(text):
        digest = ((digest << 5) + digest + unit) & 0xFFFFFFFF
    return digest


def hex8(value: int) -> str:
    return format(value & 0xFFFFFFFF, "08x")


def py_hash(value) -> str:
    text = normalize_text(value)
    return hex8(fnv1a32(text, 2166136261)) + hex8(djb2(text, 5381)) + hex8(fnv1a32(text, 2654435769))


def py_zh_hash(post: dict) -> str:
    return py_hash("\x00".join(normalize_text(post.get(key, "")) for key in ("title", "summary", "content")))


def py_en_hash(post: dict) -> str:
    return py_hash("\x00".join(normalize_text(post.get(key, "")) for key in ("title_en", "summary_en", "content_en")))


def py_en_head(post: dict) -> str:
    if isinstance(post.get("content_en"), str):
        body = bool(post["content_en"].strip())
    else:
        body = bool(post.get("has_en"))
    return py_hash("\x00".join([normalize_text(post.get("title_en", "")), normalize_text(post.get("summary_en", "")), "body" if body else "no-body"]))


# ---------------------------------------------------------------------------
# 数据构造
# ---------------------------------------------------------------------------


def full_post(**overrides) -> dict:
    """与 /api/posts/<slug> 或保存回包（include_content=True）形状一致的完整文章。"""

    post = {
        "slug": "sample",
        "title": "示例文章",
        "summary": "中文摘要",
        "content": "中文正文第一段。\n\n中文正文第二段。",
        "title_en": "Sample Post",
        "summary_en": "English summary",
        "content_en": "English body first paragraph.\n\nEnglish body second paragraph.",
        "draft": False,
        "has_zh": True,
        "has_en": True,
        "version": "v1",
        "updated_at": "2027-01-02T12:00:00+08:00",
    }
    post.update(overrides)
    return post


def list_item(**overrides) -> dict:
    """与 /api/posts 列表项形状一致的文章（没有 content / content_en，有 version）。"""

    item = {
        "slug": "sample",
        "title": "示例文章",
        "title_en": "Sample Post",
        "summary_en": "English summary",
        "has_zh": True,
        "has_en": True,
        "draft": False,
        "version": "v1",
        "updated_at": "2027-01-02T12:00:00+08:00",
    }
    item.update(overrides)
    return item


def payload(**overrides) -> dict:
    """与 studio.js collectPayload() 形状一致的保存载荷（含 content / content_en）。"""

    data = {
        "slug": "a",
        "title": "中文标题",
        "summary": "",
        "content": "中文正文",
        "title_en": "English title",
        "summary_en": "",
        "content_en": "English body",
    }
    data.update(overrides)
    return data


def remember(previous, previous_slug, saved, new_payload, *, name=None, wait=5):
    op = {
        "op": "remember",
        "previous": previous,
        "previousSlug": previous_slug,
        "saved": saved,
        "payload": new_payload,
        "wait": wait,
    }
    if name:
        op["name"] = name
    return op


def list_for(data: dict, **overrides) -> dict:
    """按保存载荷构造与之匹配的 /api/posts 列表项（英文标题 / 摘要 / 是否有正文一致）。"""

    item = list_item(
        slug=data.get("slug", "a"),
        title=data.get("title", ""),
        title_en=data.get("title_en", ""),
        summary_en=data.get("summary_en", ""),
        has_en=bool(str(data.get("content_en", "")).strip()),
        has_zh=bool(str(data.get("content", "")).strip()),
    )
    item.update(overrides)
    return item


# ---------------------------------------------------------------------------
# Node harness
# ---------------------------------------------------------------------------

NODE_HARNESS = r'''
"use strict";
const fs = require("fs");
const vm = require("vm");

const studioPath = process.argv[2];
const i18nPath = process.argv[3];
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const store = new Map();
const fakeStorage = {
  getItem: (key) => (store.has(String(key)) ? store.get(String(key)) : null),
  setItem: (key, value) => { store.set(String(key), String(value)); },
  removeItem: (key) => { store.delete(String(key)); },
};

class FakeNode {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.className = "";
    this._text = "";
    this.type = "";
    this.title = "";
    this.parentNode = null;
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  appendChild(child) { this.children.push(child); child.parentNode = this; return child; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { (this.listeners.click || []).slice().forEach((fn) => fn({ target: this, currentTarget: this })); }
}

const sandbox = {
  console,
  localStorage: fakeStorage,
  navigator: { platform: "Win32", userAgent: "node-test" },
  setTimeout: () => 0,
  clearTimeout: () => {},
  document: {
    documentElement: { lang: "zh-CN", getAttribute: () => null, setAttribute: () => {} },
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: (tag) => new FakeNode(tag),
  },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(i18nPath, "utf8"), sandbox, { filename: "i18n.js" });
vm.runInContext(fs.readFileSync(studioPath, "utf8"), sandbox, { filename: "studio.js" });

const T = sandbox.window.StudioTranslation;
if (!T || typeof T.translationStatus !== "function" || typeof T.buildSyncRecord !== "function") {
  console.error("studio.js 没有导出 window.StudioTranslation 的 V4.2 纯函数");
  process.exit(2);
}
const I18n = sandbox.window.StudioI18n;

function serialize(node) {
  return {
    tag: node.tagName.toLowerCase(),
    className: node.className,
    attrs: Object.assign({}, node.attributes),
    text: node.textContent,
    type: node.type || "",
    title: node.title || "",
    children: node.children.map(serialize),
  };
}
function walk(node, out) { out.push(node); node.children.forEach((child) => walk(child, out)); return out; }

function listView(post) {
  return {
    slug: post.slug,
    title: post.title,
    summary: post.summary,
    title_en: post.title_en,
    summary_en: post.summary_en,
    has_en: typeof post.content_en === "string" ? Boolean(post.content_en.trim()) : Boolean(post.has_en),
    has_zh: typeof post.content === "string" ? Boolean(post.content.trim()) : post.has_zh !== false,
    version: post.version,
    draft: Boolean(post.draft),
  };
}

function runRows(spec) {
  const posts = spec.posts || [];
  const records = {};
  const legacy = {};
  const now = spec.now || "2027-01-02T12:00:00.000Z";
  posts.forEach((post) => {
    const slug = String(post.slug || "");
    const recSpec = spec.records ? spec.records[slug] : undefined;
    const recBase = (spec.recordPosts && spec.recordPosts[slug]) || post;
    if (recSpec === "auto") records[slug] = T.buildSyncRecord(recBase, { now });
    else if (recSpec === "auto-old") records[slug] = T.buildSyncRecord(Object.assign({}, recBase, { version: "old-version-" + String(recBase.version || "") }), { now });
    else if (recSpec === "auto-version") records[slug] = T.buildSyncRecord(listView(recBase), { now });
    else if (recSpec && typeof recSpec === "object") records[slug] = recSpec;
    if (spec.legacy && Object.prototype.hasOwnProperty.call(spec.legacy, slug)) legacy[slug] = spec.legacy[slug];
  });
  const options = { isEnglish: Boolean(spec.isEnglish) };
  if (spec.useStorage) {
    options.record = T.readTranslationSync;
    options.legacy = T.readLegacyTranslationSync;
  } else if (spec.useSyncAt) {
    options.syncAt = (slug) => (Object.prototype.hasOwnProperty.call(spec.useSyncAt, slug) ? spec.useSyncAt[slug] : null);
  } else {
    options.record = (slug) => (Object.prototype.hasOwnProperty.call(records, slug) ? records[slug] : null);
    options.legacy = (slug) => (Object.prototype.hasOwnProperty.call(legacy, slug) ? legacy[slug] : null);
  }
  const rows = T.translationRows(posts, options);
  const counts = T.translationSummary(rows);
  const container = new FakeNode("div");
  const opened = [];
  const confirmed = [];
  T.renderTranslationRows(container, rows, {
    isEnglish: Boolean(spec.isEnglish),
    onOpen: (slug) => opened.push(slug),
    onConfirm: (slug) => confirmed.push(slug),
  });
  const all = walk(container, []);
  all.filter((n) => n.className === "translation-row-main").forEach((n) => n.click());
  all.filter((n) => n.className === "translation-confirm").forEach((n) => n.click());
  return {
    rows: rows.map((row) => ({
      slug: row.slug,
      title: row.title,
      status: row.status,
      statusLabel: row.statusLabel,
      detail: row.detail,
      syncLabel: row.syncLabel,
      syncAt: row.syncAt,
      legacy: row.legacy,
      hasRecord: row.hasRecord,
      canConfirm: row.canConfirm,
    })),
    counts,
    opened,
    confirmed,
    tree: serialize(container),
  };
}

function runI18n() {
  const keys = [
    "translation.title",
    "translation.intro",
    "translation.note",
    "translation.confirmHint",
    "translation.syncAt",
    "translation.syncLegacy",
    "translation.detail.done",
    "translation.detail.stale",
    "translation.detail.unverified",
    "translation.detail.draft",
    "translation.detail.partial",
    "translation.detail.untranslated",
    "translation.toast.confirmedBody",
  ];
  const out = {};
  keys.forEach((key) => { out[key] = { zh: I18n.t(key, false), en: I18n.t(key, true) }; });
  return out;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

(async () => {
  const output = { ops: [], store: {}, i18n: runI18n() };
  for (const op of input.ops || []) {
    let value;
    if (op.op === "hash") value = T.hashSyncText(op.text);
    else if (op.op === "record") value = T.buildSyncRecord(op.post, op.now === undefined ? {} : { now: op.now });
    else if (op.op === "status") {
      let record = op.record === undefined ? null : op.record;
      if (record === "__READ__") record = T.readTranslationSync(op.slug);
      value = T.translationStatus(op.post, record);
    }
    else if (op.op === "detail") value = T.translationDetail(op.post, op.status, Boolean(op.en));
    else if (op.op === "remember") {
      value = T.rememberTranslationSync(
        op.previous === undefined ? null : op.previous,
        op.previousSlug === undefined ? null : op.previousSlug,
        op.saved,
        op.payload
      );
    } else if (op.op === "set") fakeStorage.setItem(op.key, op.value);
    else if (op.op === "del") fakeStorage.removeItem(op.key);
    else if (op.op === "write") value = T.writeTranslationSync(op.slug, op.record);
    else if (op.op === "forget") T.forgetTranslationSync(op.slug);
    else if (op.op === "read") value = { record: T.readTranslationSync(op.slug), legacy: T.readLegacyTranslationSync(op.slug) };
    else if (op.op === "confirm") value = T.confirmTranslationSync(op.slug, op.post === undefined ? undefined : op.post);
    else if (op.op === "rows") value = runRows(op);
    else throw new Error("unknown op " + op.op);
    await sleep(op.wait || 0);
    const entry = { op: op.op, value: value === undefined ? null : value, store: Object.fromEntries(store) };
    if (op.name) entry.name = op.name;
    output.ops.push(entry);
  }
  output.store = Object.fromEntries(store);
  process.stdout.write(JSON.stringify(output));
})().catch((error) => {
  console.error(error && error.stack ? error.stack : error);
  process.exit(3);
});
'''


class TranslationSyncNodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = find_node()
        if not cls.node:
            raise unittest.SkipTest("找不到 Node 可执行文件，跳过需要 Node 的用例")
        cls.tmp = Path(tempfile.mkdtemp(prefix="edward-v42-sync-"))
        cls.harness = cls.tmp / "harness.cjs"
        cls.harness.write_text(NODE_HARNESS, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "tmp", None):
            remove_tree(cls.tmp)

    def run_ops(self, ops: list[dict]) -> dict:
        result = run_node(
            self.node,
            [str(self.harness), str(STUDIO_JS), str(STUDIO_I18N)],
            stdin=json.dumps({"ops": ops}, ensure_ascii=False),
        )
        self.assertEqual(
            result.returncode,
            0,
            f"Node harness 失败：\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}",
        )
        output = json.loads(result.stdout)
        output["byName"] = {op["name"]: op for op in output["ops"] if op.get("name")}
        return output

    # -- 哈希 ------------------------------------------------------------------

    def test_hash_matches_reference_and_normalizes_text(self):
        texts = [
            "",
            "中文正文",
            "中文 正文\r\n第二行  \r\n\r\n",
            "中文 正文\n第二行",
            "English body.\n\nSecond paragraph.",
            "Emoji 🚀 与全角（括号）",
        ]
        output = self.run_ops([{"op": "hash", "text": text} for text in texts])
        hashes = [op["value"] for op in output["ops"]]
        for text, actual in zip(texts, hashes):
            with self.subTest(text=text):
                self.assertEqual(actual, py_hash(text), "JS 哈希应与参考实现逐位一致")
                self.assertRegex(actual, r"^[0-9a-f]{24}$")
        self.assertEqual(hashes[2], hashes[3], "CRLF、行尾空白与末尾空行不应改变哈希")
        self.assertEqual(hashes[0], py_hash(""), "空文本也有确定的哈希")
        self.assertEqual(len(set(hashes)), len(hashes) - 1, "只有空白差异的两段文本哈希相同，其余互不相同")
        self.assertNotEqual(hashes[1], hashes[4])

    def test_build_sync_record_uses_content_hashes(self):
        post = full_post()
        output = self.run_ops([
            {"op": "record", "post": post, "now": FIXED_NOW},
            {"op": "record", "post": full_post(version=""), "now": 1767326400000},
        ])
        record = output["ops"][0]["value"]
        self.assertEqual(record["basis"], "content")
        self.assertEqual(record["zhHash"], py_zh_hash(post))
        self.assertEqual(record["enHash"], py_en_hash(post))
        self.assertEqual(record["enHead"], py_en_head(post))
        self.assertEqual(record["syncedAt"], FIXED_NOW)
        self.assertEqual(record["version"], "v1")
        second = output["ops"][1]["value"]
        self.assertNotIn("version", second, "文章没有 version 时不写 version 字段")
        self.assertEqual(second["syncedAt"], "2026-01-02T04:00:00.000Z", "数字时间戳按毫秒转 ISO")
        # 只改正文以外的字段（标签 / 封面 / mtime）不影响内容哈希。
        other = full_post(version="v9", tags=["新标签"], updated_at="2028-01-01T00:00:00+08:00")
        self.assertEqual(py_zh_hash(other), record["zhHash"])
        self.assertEqual(py_en_hash(other), record["enHash"])

    # -- 完整文章：真实内容哈希状态机 -----------------------------------------

    def test_state_machine_with_full_posts(self):
        base = full_post()
        zh_changed = full_post(content="中文正文第一段。\n\n中文正文第二段（改过）。", version="v2")
        zh_title_changed = full_post(title="示例文章（改名）", version="v2")
        zh_summary_changed = full_post(summary="中文摘要（改过）", version="v2")
        en_changed = full_post(content_en="English body rewritten.", version="v2")
        both_changed = full_post(content="中文也改了。", content_en="English also changed.", version="v2")
        whitespace = full_post(content="中文正文第一段。   \r\n\r\n中文正文第二段。\r\n\r\n", version="v2")
        untranslated = full_post(title_en="", summary_en="", content_en="")
        title_only = full_post(summary_en="", content_en="")
        summary_only = full_post(title_en="", content_en="")
        draft_en = full_post(draft=True)
        english_only = full_post(title="", summary="", content="", title_en="English only", content_en="English body only.", has_zh=False)

        cases = [
            # (说明, 当前文章, 记录来源, 期望状态)
            ("没有英文 → 未翻译", untranslated, None, "untranslated"),
            ("只有英文标题 → 翻译中", title_only, None, "in_progress"),
            ("只有英文摘要 → 翻译中", summary_only, None, "in_progress"),
            ("英文正文但仍是草稿 → 翻译中", draft_en, "auto", "in_progress"),
            ("英文完整但没有记录 → 待核对", base, None, "unverified"),
            ("只有 V4.1 时间戳 → 待核对", base, 1767326400000, "unverified"),
            ("记录与当前内容一致 → 已完成", base, "auto", "done"),
            ("仅中文正文变化 → 待同步", zh_changed, "auto", "stale"),
            ("仅中文标题变化 → 待同步", zh_title_changed, "auto", "stale"),
            ("仅中文摘要变化 → 待同步", zh_summary_changed, "auto", "stale"),
            ("仅英文变化（外部改动）→ 待核对，不误报完成", en_changed, "auto", "unverified"),
            ("中英文都变化 → 待核对", both_changed, "auto", "unverified"),
            ("仅空白 / 换行差异 → 已完成", whitespace, "auto", "done"),
            ("只有英文、没有中文原文 → 已完成", english_only, None, "done"),
            ("草稿 + 记录 → 仍为翻译中", draft_en, "auto", "in_progress"),
        ]
        ops = []
        for index, (_, post, record_source, _) in enumerate(cases):
            if record_source == "auto":
                # 记录由基准文章 base 生成，再拿当前文章判定。
                ops.append({"op": "status", "post": post, "record": "__AUTO_BASE__", "name": f"case-{index}"})
            else:
                ops.append({"op": "status", "post": post, "record": record_source, "name": f"case-{index}"})
        # 先在 JS 里用基准文章生成一条真实记录，再替换占位符：拆成两步执行。
        record_output = self.run_ops([{"op": "record", "post": base, "now": FIXED_NOW}])
        base_record = record_output["ops"][0]["value"]
        for op in ops:
            if op["record"] == "__AUTO_BASE__":
                op["record"] = base_record
        output = self.run_ops(ops)
        for index, (label, _, _, expected) in enumerate(cases):
            with self.subTest(label=label):
                self.assertEqual(output["byName"][f"case-{index}"]["value"], expected, label)

    def test_version_anchored_record_with_full_post(self):
        base = full_post()
        zh_changed = full_post(content="中文改了。", version="v2")
        en_title_changed = full_post(title_en="New English Title", version="v2")
        same_version = full_post(tags=["only-meta"], version="v1")
        ops = [
            {"op": "rows", "posts": [base], "records": {"sample": "auto-version"}, "name": "done"},
            {"op": "rows", "posts": [zh_changed], "records": {"sample": "auto-version"}, "recordPosts": {"sample": base}, "name": "stale"},
            {"op": "rows", "posts": [en_title_changed], "records": {"sample": "auto-version"}, "recordPosts": {"sample": base}, "name": "enChanged"},
            {"op": "rows", "posts": [same_version], "records": {"sample": "auto-version"}, "recordPosts": {"sample": base}, "name": "sameVersion"},
        ]
        output = self.run_ops(ops)
        self.assertEqual(output["byName"]["done"]["value"]["rows"][0]["status"], "done", "version 锚定记录 + 同一文件 → 已完成")
        self.assertFalse(output["byName"]["done"]["value"]["rows"][0]["legacy"])
        self.assertEqual(output["byName"]["stale"]["value"]["rows"][0]["status"], "stale", "文件变了但英文标题 / 摘要未变 → 待同步")
        self.assertEqual(output["byName"]["enChanged"]["value"]["rows"][0]["status"], "unverified", "英文标题变了 → 待核对")
        self.assertEqual(output["byName"]["sameVersion"]["value"]["rows"][0]["status"], "done", "同一 version 即同一文件 → 已完成")

    # -- 列表项（/api/posts 无正文）：version + 英文指纹状态机 -------------------

    def test_state_machine_with_list_items(self):
        base = list_item()
        zh_only = list_item(version="v2")
        en_title_changed = list_item(title_en="New English Title", version="v2")
        en_summary_changed = list_item(summary_en="New summary", version="v2")
        untranslated = list_item(title_en="", summary_en="", has_en=False)
        title_only = list_item(summary_en="", has_en=False)
        summary_only = list_item(title_en="", has_en=False)
        draft_en = list_item(draft=True)
        english_only = list_item(title="", has_zh=False)
        no_version = list_item(version="")
        cases = [
            ("没有英文 → 未翻译", untranslated, None, "untranslated"),
            ("只有英文标题 → 翻译中", title_only, None, "in_progress"),
            ("只有英文摘要 → 翻译中", summary_only, None, "in_progress"),
            ("英文正文但草稿 → 翻译中", draft_en, "auto", "in_progress"),
            ("英文完整但没有记录 → 待核对", base, None, "unverified"),
            ("只有旧时间戳 → 待核对", base, 1767326400000, "unverified"),
            ("记录与当前文件一致 → 已完成", base, "auto", "done"),
            ("中文改了（version 变）→ 待同步", zh_only, "auto-old", "stale"),
            ("英文标题改了（version 变）→ 待核对", en_title_changed, "auto-old", "unverified"),
            ("英文摘要改了（version 变）→ 待核对", en_summary_changed, "auto-old", "unverified"),
            ("只有英文、没有中文原文 → 已完成", english_only, None, "done"),
            ("列表项缺 version → 无法核对，待核对", no_version, "auto", "unverified"),
        ]
        ops = []
        for index, (_, post, record_source, _) in enumerate(cases):
            if record_source == "auto":
                ops.append({"op": "rows", "posts": [post], "records": {post["slug"]: "auto"}, "name": f"case-{index}"})
            elif record_source == "auto-old":
                # 记录由原稿（version=v1）生成，再用改过的列表项判定。
                ops.append({
                    "op": "rows",
                    "posts": [post],
                    "records": {post["slug"]: "auto-old"},
                    "recordPosts": {post["slug"]: base},
                    "name": f"case-{index}",
                })
            else:
                ops.append({"op": "rows", "posts": [post], "records": {post["slug"]: record_source}, "name": f"case-{index}"})
        output = self.run_ops(ops)
        for index, (label, _, _, expected) in enumerate(cases):
            with self.subTest(label=label):
                row = output["byName"][f"case-{index}"]["value"]["rows"][0]
                self.assertEqual(row["status"], expected, label)

    # -- 旧 v1 数据兼容 --------------------------------------------------------

    def test_legacy_v1_time_record_is_readable_but_never_done(self):
        legacy_iso = "2027-01-01T00:00:00.000Z"
        legacy_ms = 1798761600000
        ops = [
            {"op": "set", "key": V1_PREFIX + "old-post", "value": legacy_iso},
            {"op": "set", "key": V2_PREFIX + "bad-json", "value": "not-json"},
            {"op": "set", "key": V2_PREFIX + "bad-shape", "value": json.dumps({"zhHash": "abc"})},
            {"op": "set", "key": V2_PREFIX + "bad-types", "value": json.dumps({"zhHash": 1, "enHash": 2})},
            {"op": "set", "key": V1_PREFIX + "bad-legacy", "value": "not-a-date"},
            {"op": "read", "slug": "old-post", "name": "old"},
            {"op": "read", "slug": "bad-json", "name": "badJson"},
            {"op": "read", "slug": "bad-shape", "name": "badShape"},
            {"op": "read", "slug": "bad-types", "name": "badTypes"},
            {"op": "read", "slug": "bad-legacy", "name": "badLegacy"},
            {"op": "read", "slug": "missing", "name": "missing"},
            {
                "op": "rows",
                "posts": [list_item(slug="old-post")],
                "useStorage": True,
                "name": "legacyRow",
            },
            {
                "op": "rows",
                "posts": [list_item(slug="bad-json"), list_item(slug="bad-shape")],
                "useStorage": True,
                "name": "brokenRows",
            },
        ]
        output = self.run_ops(ops)
        old = output["byName"]["old"]["value"]
        self.assertIsNone(old["record"], "旧 v1 键不是 V4.2 记录")
        self.assertEqual(old["legacy"], legacy_ms, "旧时间记录仍可读（毫秒）")
        self.assertIsNone(output["byName"]["badJson"]["value"]["record"])
        self.assertIsNone(output["byName"]["badShape"]["value"]["record"], "字段不全的记录按损坏处理")
        self.assertIsNone(output["byName"]["badTypes"]["value"]["record"], "字段类型不对的记录按损坏处理")
        self.assertIsNone(output["byName"]["badLegacy"]["value"]["legacy"], "无法解析的旧时间按无记录处理")
        self.assertIsNone(output["byName"]["missing"]["value"]["record"])
        self.assertIsNone(output["byName"]["missing"]["value"]["legacy"])
        row = output["byName"]["legacyRow"]["value"]["rows"][0]
        self.assertEqual(row["status"], "unverified", "旧时间记录只能显示「待核对」，不能误报已完成")
        self.assertTrue(row["legacy"])
        self.assertFalse(row["hasRecord"])
        self.assertTrue(row["canConfirm"])
        self.assertIn("旧版时间记录", row["syncLabel"])
        self.assertNotIn("英文上次保存", row["syncLabel"])
        self.assertEqual(row["syncAt"], legacy_ms)
        for broken in output["byName"]["brokenRows"]["value"]["rows"]:
            self.assertEqual(broken["status"], "unverified")
            self.assertEqual(broken["syncLabel"], "")
        # 读取 / 展示旧记录不会写新键。
        self.assertEqual(sorted(k for k in output["store"] if k.startswith(V2_PREFIX)), [V2_PREFIX + "bad-json", V2_PREFIX + "bad-shape", V2_PREFIX + "bad-types"])

    def test_rows_accepts_v41_syncAt_injection_without_trusting_it(self):
        posts = [list_item(slug="a"), list_item(slug="b")]
        output = self.run_ops([
            {"op": "rows", "posts": posts, "useSyncAt": {"a": 1767326400000, "b": None}, "name": "rows"},
        ])
        rows = output["byName"]["rows"]["value"]["rows"]
        self.assertEqual([row["status"] for row in rows], ["unverified", "unverified"], "V4.1 的时间注入不再能证明已同步")
        self.assertTrue(rows[0]["legacy"])
        self.assertEqual(rows[1]["syncLabel"], "")
        self.assertEqual(output["byName"]["rows"]["value"]["counts"]["unverified"], 2)

    # -- 保存规则 --------------------------------------------------------------

    def test_save_rules_only_chinese_then_english_then_clear(self):
        p1 = payload(title="中文标题", content="中文正文", title_en="English title", content_en="English body")
        p2 = payload(title="中文标题", content="中文正文（改）", title_en="English title", content_en="English body")
        p3 = payload(title="中文标题", content="中文正文（改）", title_en="English title", content_en="English body v2")
        cleared = payload(title="中文标题", content="中文正文（改）", title_en="", summary_en="", content_en="")
        ops = [
            # 1. 新稿首次保存，英文非空 → 写入 V4.2 记录（内容哈希 + version）
            remember(None, None, {"slug": "a", "version": "v1"}, p1, name="first"),
            {"op": "rows", "posts": [list_for(p1, version="v1")], "useStorage": True, "name": "afterFirst"},
            # 2. 只改中文、英文没动 → 保留旧记录；列表 version 变成 v2 → 待同步
            remember(p1, "a", {"slug": "a", "version": "v2"}, p2, name="zhOnly"),
            {"op": "rows", "posts": [list_for(p2, version="v2")], "useStorage": True, "name": "afterZhOnly"},
            # 3. 英文更新 → 写入新哈希 + 新 version → 已完成
            remember(p2, "a", {"slug": "a", "version": "v3"}, p3, name="enUpdated"),
            {"op": "rows", "posts": [list_for(p3, version="v3")], "useStorage": True, "name": "afterEn"},
            # 4. 中英文都没变（例如只改标签）→ 刷新记录到新 version → 仍已完成
            remember(p3, "a", {"slug": "a", "version": "v4"}, p3, name="unchanged"),
            {"op": "rows", "posts": [list_for(p3, version="v4")], "useStorage": True, "name": "afterUnchanged"},
            # 5. 英文清空 → 删除记录 → 未翻译
            remember(p3, "a", {"slug": "a", "version": "v5"}, cleared, name="cleared"),
            {"op": "rows", "posts": [list_for(cleared, version="v5")], "useStorage": True, "name": "afterClear"},
        ]
        output = self.run_ops(ops)
        by = output["byName"]

        first = by["first"]
        self.assertIn(V2_PREFIX + "a", first["store"])
        self.assertNotIn(V1_PREFIX + "a", first["store"], "新保存只写 v2 键，不再写 V4.1 的 ISO 时间键")
        r1 = first["value"]
        self.assertEqual(r1["basis"], "content")
        self.assertEqual(r1["zhHash"], py_zh_hash(p1))
        self.assertEqual(r1["enHash"], py_en_hash(p1))
        self.assertEqual(r1["version"], "v1")
        self.assertRegex(r1["syncedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
        self.assertEqual(by["afterFirst"]["value"]["rows"][0]["status"], "done")
        self.assertFalse(by["afterFirst"]["value"]["rows"][0]["legacy"])

        zh_only = by["zhOnly"]
        self.assertIsNone(zh_only["value"], "只改中文时不写新记录（返回 null）")
        r2 = json.loads(zh_only["store"][V2_PREFIX + "a"])
        self.assertEqual(r2, r1, "只改中文时记录必须原样保留（旧 zhHash、旧 version、旧 syncedAt）")
        self.assertEqual(json.loads(zh_only["store"][V2_PREFIX + "a"])["version"], "v1", "存储里的 version 不应被中文保存刷新")
        row2 = by["afterZhOnly"]["value"]["rows"][0]
        self.assertEqual(row2["status"], "stale")
        self.assertIn("英文上次保存", row2["syncLabel"])
        self.assertFalse(row2["legacy"])
        self.assertTrue(row2["canConfirm"])

        en_updated = by["enUpdated"]
        r3 = en_updated["value"]
        self.assertEqual(r3["version"], "v3")
        self.assertEqual(r3["zhHash"], py_zh_hash(p2), "zhHash 应更新为当前中文内容（含第 2 步的修改）")
        self.assertEqual(r3["enHash"], py_en_hash(p3))
        self.assertNotEqual(r3["enHash"], r1["enHash"])
        self.assertEqual(by["afterEn"]["value"]["rows"][0]["status"], "done")

        unchanged = by["unchanged"]
        r4 = unchanged["value"]
        self.assertEqual(r4["version"], "v4")
        self.assertEqual(r4["zhHash"], r3["zhHash"])
        self.assertEqual(r4["enHash"], r3["enHash"])
        self.assertEqual(by["afterUnchanged"]["value"]["rows"][0]["status"], "done", "中英文都没变时应刷新记录，避免误报待同步")

        cleared_op = by["cleared"]
        self.assertNotIn(V2_PREFIX + "a", cleared_op["store"], "英文清空后应删除记录")
        self.assertNotIn(V1_PREFIX + "a", cleared_op["store"])
        row5 = by["afterClear"]["value"]["rows"][0]
        self.assertEqual(row5["status"], "untranslated")
        self.assertEqual(row5["syncLabel"], "")

    def test_slug_change_migrates_record(self):
        p1 = payload(slug="a", title="中文标题", content="中文正文", title_en="English title", content_en="English body")
        p_zh = payload(slug="b", title="中文标题", content="中文正文（改）", title_en="English title", content_en="English body")
        p_en = payload(slug="b", title="中文标题", content="中文正文（改）", title_en="English title", content_en="English body v2")
        p_unchanged = dict(p_zh)
        ops = [
            remember(None, None, {"slug": "a", "version": "v1"}, p1, name="first"),
            # 改 slug 且只改中文 → 旧记录迁移到新键（保留旧哈希 / 旧 version），旧键清掉
            remember(p1, "a", {"slug": "b", "version": "v2"}, p_zh, name="migrateZhOnly"),
            {"op": "rows", "posts": [list_for(p_zh, version="v2")], "useStorage": True, "name": "rowAfterMigrate"},
            # 再改 slug（b → c）且英文也更新 → 写新哈希到新键
            remember(p_zh, "b", {"slug": "c", "version": "v3"}, p_en, name="migrateEnChanged"),
            # 再改 slug（c → d）且中英文都没变 → 刷新记录到新键
            remember(p_en, "c", {"slug": "d", "version": "v4"}, dict(p_en, slug="d"), name="migrateUnchanged"),
        ]
        output = self.run_ops(ops)
        by = output["byName"]
        r1 = by["first"]["value"]
        migrated = by["migrateZhOnly"]
        self.assertIn(V2_PREFIX + "b", migrated["store"])
        self.assertNotIn(V2_PREFIX + "a", migrated["store"], "旧 slug 的记录必须清掉")
        self.assertEqual(migrated["value"], r1, "只改中文时迁移的记录保留旧哈希 / 旧 version")
        row = by["rowAfterMigrate"]["value"]["rows"][0]
        self.assertEqual(row["status"], "stale", "迁移后列表 version 已变 → 继续提示待同步")
        self.assertIn("英文上次保存", row["syncLabel"])

        en_changed = by["migrateEnChanged"]
        self.assertIn(V2_PREFIX + "c", en_changed["store"])
        self.assertNotIn(V2_PREFIX + "b", en_changed["store"])
        self.assertEqual(en_changed["value"]["version"], "v3")
        self.assertEqual(en_changed["value"]["enHash"], py_en_hash(p_en))
        self.assertEqual(en_changed["value"]["zhHash"], py_zh_hash(p_zh))

        unchanged = by["migrateUnchanged"]
        self.assertIn(V2_PREFIX + "d", unchanged["store"])
        self.assertNotIn(V2_PREFIX + "c", unchanged["store"])
        self.assertEqual(unchanged["value"]["version"], "v4")
        self.assertEqual(unchanged["value"]["enHash"], py_en_hash(p_en))

    def test_old_article_only_chinese_changed_stays_unverified(self):
        old_prev = payload(title="旧标题", content="旧正文", title_en="Old English", content_en="Old body")
        new_payload = payload(title="旧标题", content="旧正文（改）", title_en="Old English", content_en="Old body")
        ops = [
            # 旧文章没有本机记录，只在 Studio 里改了中文 → 不写记录，保持待核对
            remember(old_prev, "legacy", {"slug": "legacy", "version": "v1"}, new_payload, name="legacyZhOnly"),
            {"op": "rows", "posts": [list_item(slug="legacy", version="v1", title_en="Old English", summary_en="")], "useStorage": True, "name": "row"},
            # 旧文章首次保存且英文有变化 → 正常写记录
            remember(old_prev, "legacy2", {"slug": "legacy2", "version": "v2"}, payload(title="旧标题", content="旧正文（改）", title_en="Old English", content_en="Old body v2"), name="legacyEnChanged"),
        ]
        output = self.run_ops(ops)
        by = output["byName"]
        self.assertNotIn(V2_PREFIX + "legacy", by["legacyZhOnly"]["store"], "没有旧记录且只改中文时不应写入记录")
        self.assertEqual(by["row"]["value"]["rows"][0]["status"], "unverified")
        self.assertIn(V2_PREFIX + "legacy2", by["legacyEnChanged"]["store"])

    def test_english_cleared_also_removes_legacy_key_and_previous_slug(self):
        prev = payload(title="中文", content="正文", title_en="English", content_en="Body")
        cleared = payload(title="中文", content="正文", title_en="", summary_en="", content_en="")
        ops = [
            {"op": "set", "key": V1_PREFIX + "old-a", "value": "2027-01-01T00:00:00.000Z"},
            {"op": "set", "key": V2_PREFIX + "old-a", "value": json.dumps({"zhHash": "z", "enHash": "e", "syncedAt": "2027-01-01T00:00:00.000Z", "version": "v1", "basis": "content"})},
            # 英文清空且改了 slug：新键与旧 slug 的 v2 / v1 键都要清掉
            remember(prev, "old-a", {"slug": "new-b", "version": "v2"}, cleared, name="cleared"),
            # 保存非空英文时写 v2 并清掉同名旧 v1 键
            {"op": "set", "key": V1_PREFIX + "c", "value": "2027-01-01T00:00:00.000Z"},
            remember(prev, "c", {"slug": "c", "version": "v3"}, prev, name="upgraded"),
        ]
        output = self.run_ops(ops)
        by = output["byName"]
        for key in (V2_PREFIX + "new-b", V1_PREFIX + "new-b", V2_PREFIX + "old-a", V1_PREFIX + "old-a"):
            self.assertNotIn(key, by["cleared"]["store"], f"英文清空后不应残留 {key}")
        self.assertIn(V2_PREFIX + "c", by["upgraded"]["store"])
        self.assertNotIn(V1_PREFIX + "c", by["upgraded"]["store"], "写入 v2 后旧 v1 时间键应被清掉")

    # -- 「确认已同步」写当前哈希 -------------------------------------------------

    def test_confirm_writes_current_hashes(self):
        post = full_post(slug="p", version="v7")
        stale_list = list_item(slug="p", version="v7")
        ops = [
            {"op": "set", "key": V1_PREFIX + "p", "value": "2027-01-01T00:00:00.000Z"},
            {"op": "rows", "posts": [stale_list], "useStorage": True, "name": "beforeConfirm"},
            {"op": "confirm", "slug": "p", "post": post, "name": "confirmFull"},
            {"op": "rows", "posts": [stale_list], "useStorage": True, "name": "afterConfirm"},
            {"op": "status", "slug": "p", "post": post, "record": "__READ__", "name": "statusFull"},
        ]
        output = self.run_ops(ops)
        by = output["byName"]
        before = by["beforeConfirm"]["value"]["rows"][0]
        self.assertEqual(before["status"], "unverified")
        self.assertTrue(before["legacy"])
        record = by["confirmFull"]["value"]
        self.assertEqual(record["basis"], "content", "已打开的完整文章确认时写真实内容哈希")
        self.assertEqual(record["zhHash"], py_zh_hash(post))
        self.assertEqual(record["enHash"], py_en_hash(post))
        self.assertEqual(record["version"], "v7")
        self.assertEqual(by["confirmFull"]["store"][V2_PREFIX + "p"], json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        self.assertNotIn(V1_PREFIX + "p", by["confirmFull"]["store"], "确认后旧 v1 时间键应被清掉")
        after = by["afterConfirm"]["value"]["rows"][0]
        self.assertEqual(after["status"], "done")
        self.assertFalse(after["legacy"])
        self.assertTrue(after["hasRecord"])
        self.assertIn("英文上次保存", after["syncLabel"])
        self.assertFalse(after["canConfirm"])
        expected_sync_ms = int(datetime.fromisoformat(record["syncedAt"].replace("Z", "+00:00")).timestamp() * 1000)
        self.assertEqual(after["syncAt"], expected_sync_ms, "syncAt 取自记录的 syncedAt")
        self.assertEqual(by["statusFull"]["value"], "done", "确认后完整文章按内容哈希判定为已完成")

        # 确认后如果中文又改了（完整文章）→ 待同步；只改英文 → 待核对。
        zh_changed = full_post(slug="p", version="v8", content="中文改了。")
        en_changed = full_post(slug="p", version="v8", content_en="English rewritten.")
        output2 = self.run_ops([
            {"op": "write", "slug": "p", "record": record},
            {"op": "status", "slug": "p", "post": zh_changed, "record": "__READ__", "name": "zhChanged"},
            {"op": "status", "slug": "p", "post": en_changed, "record": "__READ__", "name": "enChanged"},
        ])
        self.assertEqual(output2["byName"]["zhChanged"]["value"], "stale")
        self.assertEqual(output2["byName"]["enChanged"]["value"], "unverified")

    def test_confirm_from_list_item_writes_version_anchored_record(self):
        item = list_item(slug="q", version="v9", title_en="English title", summary_en="")
        ops = [
            {"op": "confirm", "slug": "q", "post": item, "name": "confirm"},
            {"op": "rows", "posts": [item], "useStorage": True, "name": "rows"},
            {"op": "confirm", "slug": "missing", "name": "missing"},
        ]
        output = self.run_ops(ops)
        by = output["byName"]
        record = by["confirm"]["value"]
        self.assertEqual(record["basis"], "version", "列表项没有正文，确认时写版本锚定记录")
        self.assertEqual(record["version"], "v9")
        self.assertEqual(record["enHead"], py_en_head(item))
        self.assertRegex(record["zhHash"], r"^[0-9a-f]{24}$")
        self.assertRegex(record["enHash"], r"^[0-9a-f]{24}$")
        self.assertEqual(by["rows"]["value"]["rows"][0]["status"], "done")
        self.assertIsNone(by["missing"]["value"], "找不到文章时确认不应写任何记录")
        self.assertNotIn(V2_PREFIX + "missing", output["store"])

    # -- 面板行、统计、回调、中英文案 -------------------------------------------

    def test_rows_panel_display_counts_and_callbacks(self):
        posts = [
            list_item(slug="done-post", title="已完成篇"),
            list_item(slug="draft-post", title="草稿篇", draft=True),
            list_item(slug="raw-post", title="未译篇", has_en=False, title_en="", summary_en=""),
            list_item(slug="stale-post", title="待同步篇"),
            list_item(slug="unverified-post", title="待核对篇"),
            list_item(slug="legacy-post", title="旧记录篇"),
        ]
        records = {"done-post": "auto", "draft-post": "auto", "stale-post": "auto-old"}
        legacy = {"legacy-post": 1767326400000}
        output = self.run_ops([{"op": "rows", "posts": posts, "records": records, "legacy": legacy, "name": "panel"}])
        panel = output["byName"]["panel"]["value"]
        self.assertEqual(
            [row["status"] for row in panel["rows"]],
            ["done", "in_progress", "untranslated", "stale", "unverified", "unverified"],
        )
        self.assertEqual(
            [row["statusLabel"] for row in panel["rows"]],
            ["已完成", "翻译中", "未翻译", "原文更新后待同步", "待核对", "待核对"],
        )
        self.assertEqual([row["title"] for row in panel["rows"]], ["已完成篇", "草稿篇", "未译篇", "待同步篇", "待核对篇", "旧记录篇"])
        self.assertEqual(
            panel["counts"],
            {"total": 6, "untranslated": 1, "in_progress": 1, "done": 1, "stale": 1, "unverified": 2},
        )
        self.assertEqual([row["canConfirm"] for row in panel["rows"]], [False, False, False, True, True, True])
        self.assertEqual(panel["opened"], ["done-post", "draft-post", "raw-post", "stale-post", "unverified-post", "legacy-post"])
        self.assertEqual(panel["confirmed"], ["stale-post", "unverified-post", "legacy-post"])
        self.assertIn("英文上次保存", panel["rows"][0]["syncLabel"])
        self.assertEqual(panel["rows"][2]["syncLabel"], "")
        self.assertEqual(panel["rows"][4]["syncLabel"], "")
        self.assertIn("旧版时间记录", panel["rows"][5]["syncLabel"])
        self.assertTrue(panel["rows"][5]["legacy"])
        self.assertEqual(panel["rows"][3]["detail"], "中文内容在上次英文保存之后又更新了，请核对英文")
        self.assertEqual(panel["rows"][4]["detail"], "还没有可用的内容哈希记录，无法确认是否同步")
        self.assertEqual(panel["rows"][0]["detail"], "英文稿已完成，内容哈希与记录一致")

        # 渲染树：仍是 div.translation-row > button.translation-row-main + span.translation-row-side。
        tree = panel["tree"]
        rows = [child for child in tree["children"] if child["className"] == "translation-row"]
        self.assertEqual(len(rows), 6)
        self.assertEqual(
            [row["attrs"]["data-status"] for row in rows],
            ["done", "in_progress", "untranslated", "stale", "unverified", "unverified"],
        )
        self.assertEqual([row["attrs"]["data-slug"] for row in rows], [post["slug"] for post in posts])
        for row in rows:
            self.assertEqual(row["tag"], "div")
            main, side = row["children"][0], row["children"][1]
            self.assertEqual(main["className"], "translation-row-main")
            self.assertEqual(main["tag"], "button")
            self.assertEqual(main["type"], "button")
            self.assertEqual(main["attrs"]["data-translation-open"], row["attrs"]["data-slug"])
            self.assertEqual(main["title"], "打开这篇文章")
            badge = side["children"][0]
            self.assertEqual(badge["className"], "translation-badge is-" + row["attrs"]["data-status"])
            confirm = [child for child in side["children"] if child["className"] == "translation-confirm"]
            if row["attrs"]["data-status"] in ("stale", "unverified"):
                self.assertEqual(len(confirm), 1)
                self.assertEqual(confirm[0]["text"], "确认已同步")
                self.assertEqual(confirm[0]["attrs"]["data-translation-confirm"], row["attrs"]["data-slug"])
                self.assertIn("内容哈希", confirm[0]["title"])
            else:
                self.assertEqual(confirm, [])

    def test_rows_render_xss_title_as_text(self):
        posts = [list_item(slug="xss-post", title='<img src=x onerror="alert(1)">')]
        output = self.run_ops([{"op": "rows", "posts": posts, "records": {"xss-post": "auto"}, "name": "panel"}])
        tree = output["byName"]["panel"]["value"]["tree"]
        rows = [child for child in tree["children"] if child["className"] == "translation-row"]
        self.assertEqual(len(rows), 1)
        title = rows[0]["children"][0]["children"][0]
        self.assertEqual(title["text"], '<img src=x onerror="alert(1)">')
        self.assertEqual(title["children"], [], "标题只能是文本，不能变成子节点")
        tags = []
        attrs = []

        def collect(node):
            tags.append(node["tag"])
            attrs.extend(node["attrs"].values())
            for child in node["children"]:
                collect(child)

        collect(tree)
        self.assertNotIn("img", tags)
        self.assertFalse(any("onerror" in value for value in attrs))
        self.assertNotIn("innerHTML", json.dumps(tree, ensure_ascii=False))

    def test_rows_summary_for_empty_list(self):
        output = self.run_ops([{"op": "rows", "posts": [], "name": "panel"}])
        panel = output["byName"]["panel"]["value"]
        self.assertEqual(panel["rows"], [])
        self.assertEqual(panel["counts"], {"total": 0, "untranslated": 0, "in_progress": 0, "done": 0, "stale": 0, "unverified": 0})
        self.assertEqual(panel["tree"]["children"], [])
        self.assertEqual(panel["opened"], [])
        self.assertEqual(panel["confirmed"], [])

    def test_english_panel_labels_and_legacy_label(self):
        posts = [
            list_item(slug="en-done", title="", title_en="English Only Title", has_zh=False),
            list_item(slug="en-empty", title="", title_en="", summary_en="", has_en=False),
            list_item(slug="en-stale", title="中文标题", title_en="Stale Title", has_en=True),
            list_item(slug="en-legacy", title="旧记录", title_en="Legacy Title"),
        ]
        records = {"en-stale": "auto-old"}
        legacy = {"en-legacy": 1767326400000}
        output = self.run_ops([{
            "op": "rows",
            "posts": posts,
            "records": records,
            "recordPosts": {"en-stale": list_item(slug="en-stale", title="中文标题", title_en="Stale Title")},
            "legacy": legacy,
            "isEnglish": True,
            "name": "panel",
        }])
        panel = output["byName"]["panel"]["value"]
        self.assertEqual([row["status"] for row in panel["rows"]], ["done", "untranslated", "stale", "unverified"])
        self.assertEqual([row["statusLabel"] for row in panel["rows"]], ["Done", "Untranslated", "Needs sync", "Unverified"])
        self.assertEqual([row["title"] for row in panel["rows"]], ["English Only Title", "Untitled", "中文标题", "旧记录"])
        self.assertEqual(panel["rows"][0]["detail"], "English is complete and matches the recorded content hashes")
        self.assertEqual(panel["rows"][1]["detail"], "No English draft yet")
        self.assertEqual(panel["rows"][2]["detail"], "The Chinese content changed after the last English save; review the English")
        self.assertEqual(panel["rows"][3]["detail"], "No usable content-hash record yet, so sync cannot be confirmed")
        self.assertTrue(panel["rows"][2]["syncLabel"].startswith("English last saved"))
        self.assertTrue(panel["rows"][3]["syncLabel"].startswith("Legacy time record"))
        tree = panel["tree"]
        rows = [child for child in tree["children"] if child["className"] == "translation-row"]
        confirm = [c for c in rows[2]["children"][1]["children"] if c["className"] == "translation-confirm"]
        self.assertEqual(confirm[0]["text"], "Mark as synced")
        self.assertEqual(
            confirm[0]["title"],
            "Confirm the English covers the latest Chinese and record the current Chinese and English content hashes as synced",
        )
        self.assertEqual(rows[1]["children"][0]["children"][0]["text"], "Untitled")

    def test_i18n_dictionary_has_new_keys_in_both_languages(self):
        output = self.run_ops([{"op": "rows", "posts": [], "name": "noop"}])
        i18n = output["i18n"]
        for key, entry in i18n.items():
            with self.subTest(key=key):
                self.assertTrue(entry["zh"].strip(), f"{key} 缺中文")
                self.assertTrue(entry["en"].strip(), f"{key} 缺英文")
                self.assertNotEqual(entry["zh"], entry["en"], f"{key} 中英文不应相同")
                self.assertNotEqual(entry["zh"], key, f"{key} 不应回退成键名")
        self.assertIn("内容哈希", i18n["translation.detail.done"]["zh"])
        self.assertIn("content hashes", i18n["translation.detail.done"]["en"])
        self.assertIn("旧版", i18n["translation.syncLegacy"]["zh"])
        self.assertIn("Legacy", i18n["translation.syncLegacy"]["en"])


class TranslationSyncStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = STUDIO_JS.read_text(encoding="utf-8")
        cls.i18n = STUDIO_I18N.read_text(encoding="utf-8")

    def test_node_check_and_i18n_checker_pass(self):
        node = find_node()
        if not node:
            self.skipTest("找不到 Node 可执行文件")
        for target in (STUDIO_JS, STUDIO_I18N):
            result = run_node(node, ["--check", str(target)])
            self.assertEqual(result.returncode, 0, f"node --check {target.name} 失败：{result.stderr}")
        result = run_node(node, [str(REPO_ROOT / "tools" / "check_i18n.js")])
        self.assertEqual(result.returncode, 0, f"check_i18n 失败：\n{result.stdout}\n{result.stderr}")
        self.assertIn("字典检查通过", result.stdout)
        self.assertIn("studio/i18n.js:", result.stdout)

    def test_studio_js_uses_v2_prefix_and_keeps_v1_read_only(self):
        for needle in (
            'TRANSLATION_SYNC_V2_PREFIX = "edward-translation-sync-v2:"',
            'TRANSLATION_SYNC_PREFIX = "edward-translation-sync:"',
            "TRANSLATION_SYNC_V2_PREFIX + slug",
            "TRANSLATION_SYNC_PREFIX + slug",
            "readLegacyTranslationSync",
            "buildSyncRecord",
            "rememberTranslationSync",
            "confirmTranslationSync",
            "hashSyncText",
        ):
            self.assertIn(needle, self.js, f"studio.js 缺少 {needle}")
        # V4.2 写入只出现在 v2 键上；旧键只用于读取 / 删除。
        self.assertNotIn("storageSet(TRANSLATION_SYNC_PREFIX", self.js, "不应再往 V4.1 旧键写时间")
        self.assertIn("storageSet(TRANSLATION_SYNC_V2_PREFIX + slug", self.js)
        # 不再用 updated_at mtime 做同步判定。
        self.assertNotIn("updatedAt > Number(syncAt)", self.js)
        self.assertNotIn("Date.parse(item.updated_at", self.js)

    def test_translation_section_adds_no_network_or_html_injection(self):
        start = self.js.index("翻译进度（双语状态面板")
        end = self.js.index("Editor state", start)
        section = self.js[start:end]
        for forbidden in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function"):
            self.assertNotIn(forbidden, section, f"翻译同步逻辑不应出现 {forbidden}")
        self.assertNotIn("api(", section, "翻译同步逻辑不应发起 Studio API 请求")
        # 整个 studio.js 仍保持无 HTML 字符串注入。
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
            self.assertNotIn(forbidden, self.js)

    def test_i18n_keys_used_by_studio_exist_in_both_languages(self):
        dictionary = {}
        for match in re.finditer(
            r'"([A-Za-z0-9_.]+)"\s*:\s*\{\s*zh:\s*"((?:[^"\\]|\\.)*)"\s*,\s*en:\s*"((?:[^"\\]|\\.)*)"\s*\}',
            self.i18n,
        ):
            dictionary[match.group(1)] = (match.group(2), match.group(3))
        self.assertGreaterEqual(len(dictionary), 30)
        for key in sorted(set(re.findall(r'StudioI18n\.t\(\s*"([^"]+)"', self.js))):
            self.assertIn(key, dictionary, f"studio.js 引用了不存在的 i18n 键 {key}")
        for key in (
            "translation.intro",
            "translation.note",
            "translation.confirmHint",
            "translation.syncAt",
            "translation.syncLegacy",
            "translation.toast.confirmedBody",
            "translation.detail.done",
            "translation.detail.stale",
            "translation.detail.unverified",
        ):
            self.assertIn(key, dictionary, f"缺少 i18n 键 {key}")
            zh, en = dictionary[key]
            self.assertTrue(zh.strip() and en.strip(), f"{key} 中英文都必须非空")
            self.assertNotEqual(zh, en, f"{key} 中英文不应相同")
        for status in ("untranslated", "in_progress", "done", "stale", "unverified"):
            self.assertIn(f"translation.status.{status}", dictionary)


if __name__ == "__main__":
    unittest.main()
