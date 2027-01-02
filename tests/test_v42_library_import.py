"""V4.2 书房本地导入恢复的单元测试（static/library.js + library.py + library.css）。

全部在隔离环境里运行：Node DOM stub + 假 localStorage / 假 FileReader，不启动浏览器、
不访问网络、不读写真实 localStorage 或文章。测试覆盖：

* ``window.LibraryHub.importJSON`` / ``previewImport`` / ``parseImport`` 纯函数：
  正常导入、去重、冲突不覆盖、fill / merge 两种合并方式、旧 / 新 / 未知版本、
  超过 2 MB、非法 JSON、结构不符、无效条目计数、只写书房键；
* 导出 → 导入 → 再导出往返（含旧导出没有 ``noteId`` 时从复合 id 还原原始批注 id）；
* XSS 字符串按纯文本存储与渲染（DOM stub 里没有 IMG / SCRIPT / SVG 节点、没有事件属性）；
* 书房页挂载后的完整交互：点「导入恢复」→ 选文件 → 预览（未写入）→ 确认 → 刷新统计；
  取消、非法文件、超大文件、合并方式切换、英文页面文案；
* ``library.py`` 输出的导入入口 / 预览面板钩子，默认隐藏、无表单上传、无内联事件。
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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import library

from tests.support import REPO_ROOT, remove_tree

LIBRARY_JS = REPO_ROOT / "static" / "library.js"
LIBRARY_CSS = REPO_ROOT / "static" / "library.css"

GENERATOR = "Edward's Notes · LibraryHub"
FIXED_NOW = "2027-01-02T04:00:00.000Z"

#: 导入时只允许出现的书房键前缀 / 精确键（与 library.js 的 LIBRARY_KEY_* 一致）。
LIBRARY_PREFIXES = ("saved:", "notes-position:", "marginalia:notes-position:")
LIBRARY_EXACT = ("notes-last",)


def find_node() -> str | None:
    """按环境变量、PATH、fnm 安装目录、默认安装路径的顺序找 node.exe。"""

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
# 导出格式样例（与 static/library.js 的 toJSON 结构一致）
# ---------------------------------------------------------------------------


def saved(slug: str, **extra) -> dict:
    entry = {"id": "saved:" + slug, "type": "saved", "slug": slug, "title": slug, "url": f"posts/{slug}.html", "tags": []}
    entry.update(extra)
    return entry


def progress(slug: str, lang: str, percent: int, *, index: int = 1, fraction: float = 0.5, last: bool = False) -> dict:
    return {
        "id": f"progress:{slug}:{lang}",
        "type": "progress",
        "slug": slug,
        "title": slug,
        "url": f"posts/{slug}.html#resume",
        "percent": percent,
        "lang": lang,
        "last": last,
        "index": index,
        "fraction": fraction,
    }


def note(
    slug: str,
    lang: str,
    raw_id: str = "1700000000000",
    *,
    quote: str = "摘录一句",
    comment: str = "批注一句",
    lead: str = "段首",
    index: int = 1,
    fraction: float = 0.25,
    with_note_id: bool = True,
) -> dict:
    entry = {
        "id": f"note:{slug}:{lang}:{raw_id}",
        "type": "note",
        "slug": slug,
        "title": slug,
        "url": f"posts/{slug}.html#notebook",
        "lang": lang,
        "quote": quote,
        "comment": comment,
        "lead": lead,
        "hasQuote": bool(quote),
        "hasComment": bool(comment),
        "index": index,
        "fraction": fraction,
    }
    if with_note_id:
        entry["noteId"] = raw_id
    return entry


def payload(entries: list, **overrides) -> dict:
    data = {
        "generator": GENERATOR,
        "version": 1,
        "exportedAt": FIXED_NOW,
        "source": "localStorage",
        "note": "本文件只包含当前浏览器书房里的收藏、摘录、批注与阅读进度。",
        "counts": {"all": len(entries), "saved": 0, "excerpt": 0, "annotation": 0, "progress": 0, "notes": 0},
        "entries": entries,
    }
    data.update(overrides)
    return data


def dump(data) -> str:
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Node harness：纯函数调用 + 挂载后的 DOM 交互
# ---------------------------------------------------------------------------

NODE_HARNESS = r'''
"use strict";
const fs = require("fs");
const vm = require("vm");

const libraryPath = process.argv[2];
const input = JSON.parse(fs.readFileSync(0, "utf8"));

class FakeNode {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.className = "";
    this._text = "";
    this.hidden = false;
    this.style = {};
    this.parentNode = null;
    this.value = "";
    this.checked = false;
    this.files = [];
    this.clicked = 0;
    const self = this;
    this.classList = {
      add(name) {
        const set = new Set(self.className.split(/\s+/).filter(Boolean));
        set.add(name);
        self.className = Array.from(set).join(" ");
      },
      remove(name) {
        const set = new Set(self.className.split(/\s+/).filter(Boolean));
        set.delete(name);
        self.className = Array.from(set).join(" ");
      },
      contains(name) {
        return self.className.split(/\s+/).filter(Boolean).indexOf(name) !== -1;
      },
    };
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  appendChild(child) { this.children.push(child); child.parentNode = this; return child; }
  replaceChildren() { this.children = []; this._text = ""; }
  setAttribute(name, value) { this.attributes[name] = String(value); if (name === "class") this.className = String(value); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  dispatch(type, event) {
    const ev = Object.assign({ target: this, currentTarget: this, preventDefault() {} }, event || {});
    (this.listeners[type] || []).slice().forEach((fn) => fn(ev));
  }
  click() { this.clicked += 1; this.dispatch("click"); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}

function makeStorage(initial, failOn) {
  const map = new Map(Object.entries(initial || {}).map(([key, value]) => [String(key), String(value)]));
  return {
    get length() { return map.size; },
    key(index) { const keys = Array.from(map.keys()); return index < keys.length ? keys[index] : null; },
    getItem(key) { return map.has(String(key)) ? map.get(String(key)) : null; },
    setItem(key, value) {
      if (failOn && String(key).indexOf(failOn) !== -1) throw new Error("QuotaExceededError");
      map.set(String(key), String(value));
    },
    removeItem(key) { map.delete(String(key)); },
    dump() { return Object.fromEntries(map); },
  };
}

class FakeFileReader {
  readAsText(file) {
    this.result = String(file.content == null ? "" : file.content);
    if (typeof this.onload === "function") this.onload({ target: this });
  }
}

const sandbox = {
  console,
  document: {
    readyState: "complete",
    documentElement: { lang: "zh-CN" },
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: (tag) => new FakeNode(tag),
  },
  setTimeout: () => 0,
  clearTimeout: () => {},
  navigator: { platform: "Win32", userAgent: "node-test" },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(libraryPath, "utf8"), sandbox, { filename: "library.js" });
const Hub = sandbox.window.LibraryHub;
if (!Hub || typeof Hub.importJSON !== "function") {
  console.error("library.js 没有导出 window.LibraryHub.importJSON");
  process.exit(2);
}

function walk(node, out) {
  out.push(node);
  node.children.forEach((child) => walk(child, out));
  return out;
}

function runApi(testCase) {
  const storage = makeStorage(testCase.initial || {}, testCase.failOn || "");
  const options = testCase.options || {};
  let result;
  if (testCase.op === "importJSON") {
    result = Hub.importJSON(testCase.text, storage, options);
  } else if (testCase.op === "previewImport") {
    result = Hub.previewImport(testCase.text, storage, options);
  } else if (testCase.op === "parseImport") {
    result = Hub.parseImport(testCase.text, options);
  } else if (testCase.op === "applyImport") {
    const prepared = Hub.previewImport(testCase.text, storage, options);
    result = { preview: prepared.preview, applied: prepared.applied === undefined ? Hub.applyImport(prepared.preview, storage) : null };
  } else {
    throw new Error("unknown op " + testCase.op);
  }
  const output = { result: result, store: storage.dump() };
  if (testCase.then) {
    output.snapshot = Hub.readStore(storage);
    output.entries = Hub.collect(storage, testCase.catalog || [], { root: "" });
    output.exported = Hub.toJSON(output.entries, { now: new Date(testCase.now || "2027-01-02T04:00:00.000Z") });
  }
  return output;
}

function runUi(uiCase) {
  const storage = makeStorage(uiCase.initial || {});
  const doc = {
    readyState: "complete",
    documentElement: { lang: uiCase.lang === "en" ? "en" : "zh-CN" },
    createElement: (tag) => new FakeNode(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
    body: new FakeNode("body"),
  };
  const listEl = new FakeNode("div");
  const statusEl = new FakeNode("p");
  const emptyEl = new FakeNode("div");
  const emptyTitleEl = new FakeNode("p");
  const emptyHintEl = new FakeNode("p");
  const panel = new FakeNode("div");
  panel.setAttribute("data-library-lang", uiCase.lang === "en" ? "en" : "zh");
  panel.hidden = true;
  const fileEl = new FakeNode("p");
  const importBtn = new FakeNode("button");
  const importInput = new FakeNode("input");
  const confirmBtn = new FakeNode("button");
  const cancelBtn = new FakeNode("button");
  const fillRadio = new FakeNode("input");
  fillRadio.value = "fill";
  fillRadio.checked = true;
  const mergeRadio = new FakeNode("input");
  mergeRadio.value = "merge";
  mergeRadio.checked = false;
  const countNodes = {};
  const countKeys = ["all", "saved", "excerpt", "annotation", "progress", "notes"];
  countKeys.forEach((key) => {
    const node = new FakeNode("span");
    node.setAttribute("data-library-count", key);
    countNodes[key] = node;
  });
  const importCountNodes = {};
  ["total", "saved", "notes", "progress", "add", "skip", "conflict"].forEach((key) => {
    const node = new FakeNode("dd");
    node.setAttribute("data-library-import-count", key);
    importCountNodes[key] = node;
  });
  const nodes = {
    "[data-library-list]": listEl,
    "[data-library-status]": statusEl,
    "[data-library-empty]": emptyEl,
    "[data-library-empty-title]": emptyTitleEl,
    "[data-library-empty-hint]": emptyHintEl,
    "[data-library-import]": importBtn,
    "[data-library-import-input]": importInput,
    "[data-library-import-panel]": panel,
    "[data-library-import-file]": fileEl,
    "[data-library-import-confirm]": confirmBtn,
    "[data-library-import-cancel]": cancelBtn,
  };
  const hub = {
    getAttribute(name) { return name === "data-library-root" ? "" : null; },
    querySelector(selector) { return Object.prototype.hasOwnProperty.call(nodes, selector) ? nodes[selector] : null; },
    querySelectorAll(selector) {
      if (selector === "[data-library-import-mode]") return [fillRadio, mergeRadio];
      if (selector === "[data-library-import-count]") return Object.values(importCountNodes);
      if (selector === "[data-library-count]") return Object.values(countNodes);
      return [];
    },
  };
  const win = {
    localStorage: storage,
    FileReader: FakeFileReader,
    setTimeout: () => 0,
    clearTimeout: () => {},
    addEventListener: () => {},
  };

  const handle = Hub.mount(hub, doc, win);
  if (!handle || typeof handle.refresh !== "function") throw new Error("mount 没有返回 refresh");

  function counts() {
    const out = {};
    Object.keys(importCountNodes).forEach((key) => { out[key] = importCountNodes[key].textContent; });
    return out;
  }
  function tabCounts() {
    const out = {};
    Object.keys(countNodes).forEach((key) => { out[key] = countNodes[key].textContent; });
    return out;
  }
  function listState() {
    const cards = listEl.children.map((card) => ({ type: card.getAttribute("data-entry-type"), text: card.textContent }));
    const all = [];
    listEl.children.forEach((child) => walk(child, all));
    return {
      listHidden: Boolean(listEl.hidden),
      emptyHidden: Boolean(emptyEl.hidden),
      emptyTitle: emptyTitleEl.textContent,
      cardCount: listEl.children.length,
      cards: cards,
      tags: all.map((node) => node.tagName.toLowerCase()),
      attrs: all.reduce((acc, node) => acc.concat(Object.keys(node.attributes).map((k) => k + "=" + node.attributes[k])), []),
      text: listEl.textContent,
    };
  }

  const output = {};
  output.initial = { list: listState(), tabCounts: tabCounts(), status: statusEl.textContent };

  importBtn.click();
  output.pickerOpened = importInput.clicked;

  if (uiCase.file) {
    importInput.files = [{
      name: uiCase.file.name || "backup.json",
      size: uiCase.file.size === undefined ? Buffer.byteLength(String(uiCase.file.text || ""), "utf8") : uiCase.file.size,
      content: uiCase.file.text === undefined ? "" : uiCase.file.text,
    }];
    importInput.dispatch("change");
  }

  output.afterRead = {
    panelHidden: Boolean(panel.hidden),
    status: statusEl.textContent,
    file: fileEl.textContent,
    counts: counts(),
    store: storage.dump(),
    tabCounts: tabCounts(),
  };

  if (uiCase.mode === "merge") {
    fillRadio.checked = false;
    mergeRadio.checked = true;
    mergeRadio.dispatch("change");
    output.afterMode = { panelHidden: Boolean(panel.hidden), status: statusEl.textContent, counts: counts(), store: storage.dump() };
  }

  if (uiCase.action === "cancel") {
    cancelBtn.click();
  } else if (uiCase.action === "confirm") {
    confirmBtn.click();
  }

  output.final = {
    panelHidden: Boolean(panel.hidden),
    status: statusEl.textContent,
    store: storage.dump(),
    tabCounts: tabCounts(),
    list: listState(),
  };
  return output;
}

const output = { api: {}, ui: {} };
(input.api || []).forEach((testCase) => { output.api[testCase.name] = runApi(testCase); });
(input.ui || []).forEach((uiCase) => { output.ui[uiCase.name] = runUi(uiCase); });
process.stdout.write(JSON.stringify(output));
'''


class LibraryImportNodeTests(unittest.TestCase):
    """Node DOM stub + 假 localStorage 下的导入恢复验收。"""

    @classmethod
    def setUpClass(cls):
        cls.node = find_node()
        if not cls.node:
            raise unittest.SkipTest("找不到 Node 可执行文件，跳过需要 Node 的用例")
        cls.tmp = Path(tempfile.mkdtemp(prefix="edward-v42-library-"))
        cls.harness = cls.tmp / "harness.cjs"
        cls.harness.write_text(NODE_HARNESS, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "tmp", None):
            remove_tree(cls.tmp)

    def run_harness(self, *, api=None, ui=None) -> dict:
        payload = {"api": api or [], "ui": ui or []}
        result = run_node(
            self.node,
            [str(self.harness), str(LIBRARY_JS)],
            stdin=json.dumps(payload, ensure_ascii=False),
        )
        self.assertEqual(
            result.returncode,
            0,
            f"Node harness 失败：\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}",
        )
        return json.loads(result.stdout)

    # -- 正常导入 / 预览 -------------------------------------------------------

    def test_preview_does_not_write_and_import_applies(self):
        entries = [
            saved("hello-world"),
            saved("css-variables"),
            progress("hello-world", "zh-CN", 50, last=True),
            note("hello-world", "zh-CN", "1700000000000"),
        ]
        text = dump(payload(entries))
        initial = {
            "edward-theme": '"dark"',
            "edward-comment-token:hello-world": "secret-token",
            "notes-remember": "false",
        }
        output = self.run_harness(api=[
            {"name": "preview", "op": "previewImport", "text": text, "initial": initial},
            {"name": "import", "op": "importJSON", "text": text, "initial": initial, "then": True},
        ])
        preview = output["api"]["preview"]
        self.assertEqual(preview["store"], initial, "预览阶段绝不能写入任何数据")
        result = preview["result"]
        self.assertTrue(result["ok"])
        self.assertEqual(result["errors"], [])
        p = result["preview"]
        self.assertEqual(p["total"], 4)
        self.assertEqual(p["byType"], {"saved": 2, "notes": 1, "progress": 1})
        self.assertEqual((p["add"], p["skip"], p["conflict"], p["invalid"]), (4, 0, 0, 0))
        self.assertEqual(p["last"], {"present": True, "action": "add"})
        self.assertEqual(p["mode"], "fill")
        self.assertIsNone(result["applied"], "previewImport 不返回 applied")

        imported = output["api"]["import"]
        res = imported["result"]
        self.assertTrue(res["ok"])
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["preview"]["total"], 4)
        applied = res["applied"]
        self.assertEqual(applied["added"], 4)
        self.assertEqual(applied["skipped"], 0)
        self.assertEqual(applied["conflicts"], 0)
        self.assertEqual(applied["invalid"], 0)
        self.assertEqual(applied["addByType"], {"saved": 2, "notes": 1, "progress": 1})
        self.assertTrue(applied["changed"])
        self.assertEqual(applied["last"], "added")
        self.assertEqual(
            sorted(applied["keys"]),
            sorted([
                "saved:hello-world",
                "saved:css-variables",
                "notes-position:hello-world:zh-CN",
                "marginalia:notes-position:hello-world:zh-CN",
                "notes-last",
            ]),
        )
        store = imported["store"]
        self.assertEqual(store["saved:hello-world"], "true")
        self.assertEqual(store["saved:css-variables"], "true")
        self.assertEqual(json.loads(store["notes-position:hello-world:zh-CN"]), {"index": 1, "fraction": 0.5, "percent": 50})
        self.assertEqual(json.loads(store["notes-last"]), "notes-position:hello-world:zh-CN")
        notes = json.loads(store["marginalia:notes-position:hello-world:zh-CN"])
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["id"], "1700000000000")
        self.assertEqual(notes[0]["quote"], "摘录一句")
        self.assertEqual(notes[0]["comment"], "批注一句")
        self.assertEqual(notes[0]["lead"], "段首")
        # 主题、偏好、评论凭证等非书房键原样保留。
        for key in initial:
            self.assertEqual(store[key], initial[key], f"导入不应改动 {key}")
        # 新增键只可能是书房键。
        for key in store:
            if key in initial:
                continue
            self.assertTrue(
                key in LIBRARY_EXACT or any(key.startswith(prefix) for prefix in LIBRARY_PREFIXES),
                f"导入写了非书房键 {key}",
            )
        # 导入后聚合结果：收藏 2、进度 1、笔记 1（摘录 1、批注 1），最近阅读标记生效。
        self.assertEqual(res["preview"]["byType"], {"saved": 2, "notes": 1, "progress": 1})
        snapshot = imported["snapshot"]
        self.assertEqual(snapshot["last"], "notes-position:hello-world:zh-CN")
        self.assertEqual([item["slug"] for item in snapshot["saved"]], ["hello-world", "css-variables"])
        self.assertEqual([item["percent"] for item in snapshot["positions"]], [50])
        self.assertFalse(snapshot["remember"], "notes-remember=false 是用户的阅读偏好，导入必须原样保留")
        entries_after = imported["entries"]
        # 因为 notes-remember=false 被保留，collect 按偏好隐藏阅读进度条目；其余条目正常显示。
        self.assertEqual(
            sorted(entry["type"] for entry in entries_after),
            ["note", "saved", "saved"],
        )
        self.assertEqual(snapshot["last"], "notes-position:hello-world:zh-CN", "notes-last 已写入并指向导入的进度")

    def test_reimport_is_deduplicated_and_changes_nothing(self):
        entries = [
            saved("hello-world"),
            progress("hello-world", "zh-CN", 50, last=True),
            note("hello-world", "zh-CN", "1700000000000"),
        ]
        text = dump(payload(entries))
        output = self.run_harness(api=[
            {"name": "first", "op": "importJSON", "text": text},
            {"name": "again", "op": "importJSON", "text": text},
        ])
        # 第二次导入用第一次的结果做初始值（在 Python 侧重跑一次，保证真实往返）。
        first_store = output["api"]["first"]["store"]
        second = self.run_harness(api=[{"name": "again", "op": "importJSON", "text": text, "initial": first_store}])
        res = second["api"]["again"]["result"]
        self.assertTrue(res["ok"])
        applied = res["applied"]
        self.assertEqual((applied["added"], applied["skipped"], applied["conflicts"]), (0, 3, 0), "重复导入应全部跳过且不算冲突")
        self.assertFalse(applied["changed"])
        self.assertEqual(applied["keys"], [])
        self.assertEqual(applied["last"], "duplicate")
        self.assertEqual(second["api"]["again"]["store"], first_store, "重复导入后存储必须逐字节一致")

    def test_existing_data_is_never_overwritten(self):
        existing_note = {"index": 1, "fraction": 0.25, "id": "111", "lead": "旧段首", "quote": "旧摘录", "comment": "旧批注"}
        initial = {
            "saved:a": "true",
            "notes-position:a:zh-CN": dump({"index": 1, "fraction": 0.5, "percent": 50}),
            "marginalia:notes-position:a:zh-CN": dump([existing_note]),
            "notes-last": dump("notes-position:a:zh-CN"),
            "edward-theme": '"light"',
        }
        entries = [
            saved("a"),  # 同键同值 → 重复跳过
            saved("b"),  # 新键 → 新增
            progress("a", "zh-CN", 90),  # 同键不同值 → 冲突，不覆盖
            note("a", "zh-CN", "111", quote="旧摘录", comment="新批注"),  # 同 id 不同内容 → 冲突
            note("a", "zh-CN", "222", quote="新摘录", comment="新批注"),  # 新批注：fill 模式不追加
            progress("c", "zh-CN", 30, last=True),  # 新进度；notes-last 已存在且不同 → 冲突不覆盖
        ]
        text = dump(payload(entries))
        output = self.run_harness(api=[
            {"name": "fill", "op": "importJSON", "text": text, "initial": initial, "options": {"mode": "fill"}},
            {"name": "merge", "op": "importJSON", "text": text, "initial": initial, "options": {"mode": "merge"}},
        ])
        fill = output["api"]["fill"]
        res = fill["result"]
        self.assertTrue(res["ok"])
        applied = res["applied"]
        p = res["preview"]
        self.assertEqual(p["total"], 6)
        self.assertEqual(p["add"], 2, "只应新增 saved:b 与 notes-position:c")
        self.assertEqual(p["skip"], 4)
        self.assertEqual(p["conflict"], 3, "进度 90%、同 id 不同批注、notes-last 冲突各 1")
        self.assertEqual(applied["added"], 2)
        self.assertEqual(applied["skipped"], 4)
        self.assertEqual(applied["conflicts"], 3)
        self.assertEqual(applied["addByType"], {"saved": 1, "notes": 0, "progress": 1})
        self.assertEqual(applied["last"], "conflict")
        store = fill["store"]
        self.assertEqual(store["saved:a"], "true")
        self.assertEqual(store["saved:b"], "true")
        self.assertEqual(json.loads(store["notes-position:a:zh-CN"]), {"index": 1, "fraction": 0.5, "percent": 50}, "已有进度不得被覆盖")
        self.assertEqual(json.loads(store["notes-position:c:zh-CN"]), {"index": 1, "fraction": 0.5, "percent": 30})
        self.assertEqual(json.loads(store["marginalia:notes-position:a:zh-CN"]), [existing_note], "fill 模式不改动已有批注数组")
        self.assertEqual(json.loads(store["notes-last"]), "notes-position:a:zh-CN", "已有 notes-last 不得被覆盖")
        self.assertEqual(store["edward-theme"], '"light"')

        merge = output["api"]["merge"]
        mres = merge["result"]
        mapplied = mres["applied"]
        self.assertEqual(mres["preview"]["add"], 3, "merge 模式额外追加新批注 222")
        self.assertEqual(mres["preview"]["conflict"], 2, "merge 模式仍不覆盖冲突")
        self.assertEqual(mapplied["added"], 3)
        self.assertEqual(mapplied["addByType"], {"saved": 1, "notes": 1, "progress": 1})
        mstore = merge["store"]
        merged_notes = json.loads(mstore["marginalia:notes-position:a:zh-CN"])
        self.assertEqual(len(merged_notes), 2)
        self.assertEqual(merged_notes[0], existing_note, "已有批注必须原样保留在数组前面")
        self.assertEqual(merged_notes[1]["id"], "222")
        self.assertEqual(merged_notes[1]["comment"], "新批注")
        self.assertEqual(json.loads(mstore["notes-position:a:zh-CN"])["percent"], 50, "merge 模式同样不覆盖进度")
        self.assertEqual(json.loads(mstore["notes-last"]), "notes-position:a:zh-CN")

    def test_note_dedupe_by_quote_and_comment_when_ids_differ(self):
        initial = {
            "marginalia:notes-position:a:zh-CN": dump([
                {"index": 1, "fraction": 0.25, "id": "old-id", "lead": "", "quote": "同一句摘录", "comment": "同一条批注"}
            ])
        }
        entries = [
            note("a", "zh-CN", "new-id", quote="同一句摘录", comment="同一条批注"),
            note("a", "zh-CN", "third-id", quote="同一句摘录", comment="不同的批注"),
        ]
        output = self.run_harness(api=[
            {"name": "run", "op": "importJSON", "text": dump(payload(entries)), "initial": initial, "options": {"mode": "merge"}},
        ])
        res = output["api"]["run"]["result"]
        self.assertTrue(res["ok"])
        p = res["preview"]
        self.assertEqual(p["add"], 1, "同 quote+comment 的批注即使 id 不同也算重复")
        self.assertEqual(p["skip"], 1)
        self.assertEqual(p["conflict"], 1, "同 id 不同内容才算冲突")
        notes = json.loads(output["api"]["run"]["store"]["marginalia:notes-position:a:zh-CN"])
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0]["id"], "old-id")
        self.assertEqual(notes[1]["id"], "third-id")

    def test_write_failure_rolls_back_and_restores_existing_notes(self):
        """写入中途失败（配额 / 隐私模式）：本次新写的键删掉，已有批注数组恢复原值，不丢旧数据。"""

        existing_notes = [{"index": 1, "fraction": 0.25, "id": "111", "lead": "", "quote": "旧摘录", "comment": "旧批注"}]
        initial = {
            "saved:keep": "true",
            "marginalia:notes-position:a:zh-CN": dump(existing_notes),
            "edward-theme": '"dark"',
        }
        entries = [
            saved("new-one"),
            progress("new-one", "zh-CN", 50, last=True),
            note("a", "zh-CN", "222", quote="新摘录", comment="新批注"),
        ]
        output = self.run_harness(api=[
            {
                "name": "fails",
                "op": "importJSON",
                "text": dump(payload(entries)),
                "initial": initial,
                "options": {"mode": "merge"},
                "failOn": "notes-last",
            },
        ])["api"]["fails"]
        res = output["result"]
        self.assertFalse(res["ok"], "写入失败时 importJSON 应返回 ok=false")
        self.assertIn("写入本机存储失败", res["errors"][0])
        self.assertIn("回滚", res["errors"][0])
        self.assertTrue(res["applied"]["rolledBack"])
        self.assertEqual(res["applied"]["added"], 0)
        self.assertEqual(res["applied"]["keys"], [])
        self.assertFalse(res["applied"]["changed"])
        self.assertIsNotNone(res["preview"], "预览仍应返回，便于界面提示")
        self.assertEqual(res["preview"]["add"], 3)
        self.assertEqual(output["store"], initial, "回滚后存储必须与导入前完全一致（含已有批注数组）")
        self.assertEqual(
            json.loads(output["store"]["marginalia:notes-position:a:zh-CN"]),
            existing_notes,
            "回滚不能把已有批注键整个删掉，也不能留下追加了一半的数组",
        )
        self.assertNotIn("saved:new-one", output["store"])
        self.assertNotIn("notes-position:new-one:zh-CN", output["store"])

    # -- 版本 / 结构 / 大小 / 非法输入 -----------------------------------------

    def test_version_checks(self):
        base = payload([saved("a")])
        cases = {
            "current": dict(base),
            "missingVersion": {k: v for k, v in base.items() if k != "version"},
            "old": dict(base, version=0),
            "new": dict(base, version=2),
            "unknownString": dict(base, version="1"),
            "unknownFloat": dict(base, version=1.5),
            "unknownNull": dict(base, version=None),
        }
        api = [
            {"name": name, "op": "importJSON", "text": dump(data), "initial": {"edward-theme": '"dark"'}}
            for name, data in cases.items()
        ]
        output = self.run_harness(api=api)["api"]
        current = output["current"]["result"]
        self.assertTrue(current["ok"])
        self.assertEqual(current["applied"]["added"], 1)
        missing = output["missingVersion"]["result"]
        self.assertTrue(missing["ok"], "缺 version 但 generator / entries 正确时按当前版本处理")
        self.assertEqual(missing["preview"]["version"], 1)
        old = output["old"]["result"]
        self.assertFalse(old["ok"])
        self.assertIsNone(old["applied"])
        self.assertIn("旧版本", old["errors"][0])
        self.assertIn("version 0", old["errors"][0])
        self.assertIn("version 1", old["errors"][0])
        new = output["new"]["result"]
        self.assertFalse(new["ok"])
        self.assertIn("更新版本", new["errors"][0])
        self.assertIn("version 2", new["errors"][0])
        for name in ("unknownString", "unknownFloat", "unknownNull"):
            with self.subTest(case=name):
                res = output[name]["result"]
                self.assertFalse(res["ok"], f"{name} 应被拒绝")
                self.assertIn("无法识别的导出版本", res["errors"][0])
                self.assertIsNone(res["applied"])
        for name in ("old", "new", "unknownString", "unknownFloat", "unknownNull"):
            self.assertEqual(output[name]["store"], {"edward-theme": '"dark"'}, f"{name} 失败后不应改动存储")

    def test_structure_errors(self):
        cases = {
            "arrayTop": dump([saved("a")]),
            "stringTop": dump("hello"),
            "noEntries": dump({"generator": GENERATOR, "version": 1}),
            "entriesNotArray": dump({"generator": GENERATOR, "version": 1, "entries": {"a": 1}}),
            "wrongGenerator": dump({"generator": "Some Other App", "version": 1, "entries": [saved("a")]}),
            "generatorNumber": dump({"generator": 42, "version": 1, "entries": [saved("a")]}),
            "generatorOnly": dump({"generator": GENERATOR, "version": 1, "entries": "nope"}),
        }
        api = [
            {"name": name, "op": "importJSON", "text": text, "initial": {"edward-theme": '"dark"'}}
            for name, text in cases.items()
        ]
        output = self.run_harness(api=api)["api"]
        self.assertIn("顶层应为 JSON 对象", output["arrayTop"]["result"]["errors"][0])
        self.assertIn("顶层应为 JSON 对象", output["stringTop"]["result"]["errors"][0])
        self.assertIn("entries 数组", output["noEntries"]["result"]["errors"][0])
        self.assertIn("entries 数组", output["entriesNotArray"]["result"]["errors"][0])
        self.assertIn("generator 不匹配", output["wrongGenerator"]["result"]["errors"][0])
        self.assertIn("generator 不匹配", output["generatorNumber"]["result"]["errors"][0])
        self.assertIn("entries 数组", output["generatorOnly"]["result"]["errors"][0])
        for name in cases:
            with self.subTest(case=name):
                res = output[name]["result"]
                self.assertFalse(res["ok"])
                self.assertIsNone(res["preview"])
                self.assertIsNone(res["applied"])
                self.assertEqual(output[name]["store"], {"edward-theme": '"dark"'})

    def test_minimal_entries_only_format_is_accepted(self):
        text = dump({"entries": [saved("minimal")]})
        output = self.run_harness(api=[{"name": "run", "op": "importJSON", "text": text}])["api"]["run"]["result"]
        self.assertTrue(output["ok"])
        self.assertEqual(output["preview"]["version"], 1)
        self.assertEqual(output["applied"]["added"], 1)

    def test_invalid_json_empty_and_bom(self):
        api = [
            {"name": "bad", "op": "importJSON", "text": "{not valid json", "initial": {"saved:keep": "true"}},
            {"name": "empty", "op": "importJSON", "text": "", "initial": {"saved:keep": "true"}},
            {"name": "spaces", "op": "importJSON", "text": "  \n\t ", "initial": {"saved:keep": "true"}},
            {"name": "bom", "op": "importJSON", "text": "\ufeff" + dump(payload([saved("bom-post")]))},
            {"name": "html", "op": "importJSON", "text": "<!doctype html><html><body>not json</body></html>"},
        ]
        output = self.run_harness(api=api)["api"]
        self.assertIn("不是合法的 JSON", output["bad"]["result"]["errors"][0])
        self.assertIn("文件是空的", output["empty"]["result"]["errors"][0])
        self.assertIn("文件是空的", output["spaces"]["result"]["errors"][0])
        self.assertIn("不是合法的 JSON", output["html"]["result"]["errors"][0])
        for name in ("bad", "empty", "spaces"):
            self.assertFalse(output[name]["result"]["ok"])
            self.assertEqual(output[name]["store"], {"saved:keep": "true"}, "非法输入不得改动现有数据")
        self.assertTrue(output["bom"]["result"]["ok"], "带 UTF-8 BOM 的导出文件应能导入")
        self.assertEqual(output["bom"]["store"], {"saved:bom-post": "true"})

    def test_size_limit_two_megabytes(self):
        valid = dump(payload([saved("big")]))
        huge_text = dump(payload([saved("x" * 100), note("big", "zh-CN", "1", quote="长" * 700000)]))
        self.assertGreater(len(huge_text.encode("utf-8")), 2 * 1024 * 1024)
        api = [
            {"name": "hugeText", "op": "importJSON", "text": huge_text, "initial": {"saved:keep": "true"}},
            {"name": "hugeBytes", "op": "importJSON", "text": valid, "initial": {"saved:keep": "true"}, "options": {"bytes": 2 * 1024 * 1024 + 1}},
            {"name": "smallLimit", "op": "importJSON", "text": valid, "options": {"maxBytes": 10}},
            {"name": "underLimit", "op": "importJSON", "text": valid, "options": {"maxBytes": len(valid.encode("utf-8"))}},
        ]
        output = self.run_harness(api=api)["api"]
        for name in ("hugeText", "hugeBytes"):
            with self.subTest(case=name):
                res = output[name]["result"]
                self.assertFalse(res["ok"])
                self.assertIn("文件太大", res["errors"][0])
                self.assertIn("2.0 MB", res["errors"][0])
                self.assertIsNone(res["applied"])
                self.assertEqual(output[name]["store"], {"saved:keep": "true"})
        self.assertFalse(output["smallLimit"]["result"]["ok"])
        self.assertIn("文件太大", output["smallLimit"]["result"]["errors"][0])
        self.assertTrue(output["underLimit"]["result"]["ok"], "恰好等于上限的文件应被接受")
        self.assertEqual(output["underLimit"]["store"], {"saved:big": "true"})
        self.assertEqual(output["underLimit"]["result"]["preview"]["total"], 1)

    def test_invalid_entries_are_counted_not_imported(self):
        entries = [
            saved("good"),
            {"type": "saved", "slug": ""},
            "junk",
            None,
            {"type": "progress", "slug": "good", "lang": "zh-CN", "percent": 100},
            {"type": "progress", "slug": "good", "lang": "zh-CN", "percent": 0},
            {"type": "progress", "slug": "bad slug", "lang": "zh-CN", "percent": 50},
            {"type": "note", "slug": "good", "lang": "zh-CN", "quote": "  ", "comment": ""},
            {"type": "note", "slug": "good", "lang": "zh-CN", "quote": "只有摘录"},
            {"type": "unknown", "slug": "good"},
            {"type": "saved", "slug": "has space"},
            {"type": "saved", "slug": "ctrl\u0001"},
        ]
        output = self.run_harness(api=[
            {"name": "run", "op": "importJSON", "text": dump(payload(entries)), "then": True},
        ])["api"]["run"]
        res = output["result"]
        self.assertTrue(res["ok"])
        p = res["preview"]
        self.assertEqual(p["total"], 2, "只有 good 收藏与「只有摘录」的批注可导入")
        self.assertEqual(p["invalid"], 10)
        self.assertEqual(p["add"], 2)
        self.assertEqual(res["applied"]["added"], 2)
        self.assertEqual(res["applied"]["invalid"], 10)
        store = output["store"]
        self.assertEqual(store["saved:good"], "true")
        self.assertNotIn("notes-last", store, "没有 last 标记时不写 notes-last")
        notes = json.loads(store["marginalia:notes-position:good:zh-CN"])
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["quote"], "只有摘录")
        self.assertEqual(notes[0]["comment"], "")
        self.assertTrue(notes[0]["id"].startswith("imp-"), "缺 id 的批注应生成确定性的本地 id")
        self.assertNotIn("saved:has space", store)
        self.assertEqual(output["snapshot"]["saved"], [{"slug": "good"}])

    # -- XSS：字符串只当文本 ---------------------------------------------------

    def test_xss_strings_are_stored_and_exported_as_plain_text(self):
        xss_quote = '<img src=x onerror="alert(1)">'
        xss_comment = "<script>alert('xss')</script>"
        xss_lead = '"><svg onload=alert(2)>'
        xss_slug = "xss-post"
        entries = [note(xss_slug, "zh-CN", "1700000000001", quote=xss_quote, comment=xss_comment, lead=xss_lead)]
        output = self.run_harness(api=[
            {"name": "run", "op": "importJSON", "text": dump(payload(entries)), "then": True},
        ])["api"]["run"]
        res = output["result"]
        self.assertTrue(res["ok"])
        store = output["store"]
        stored = json.loads(store["marginalia:notes-position:xss-post:zh-CN"])
        self.assertEqual(stored[0]["quote"], xss_quote)
        self.assertEqual(stored[0]["comment"], xss_comment)
        self.assertEqual(stored[0]["lead"], xss_lead)
        collected = output["entries"]
        self.assertEqual(len(collected), 1)
        self.assertEqual(collected[0]["quote"], xss_quote)
        self.assertEqual(collected[0]["comment"], xss_comment)
        exported = json.loads(output["exported"])
        self.assertEqual(exported["entries"][0]["quote"], xss_quote)
        self.assertEqual(exported["entries"][0]["comment"], xss_comment)

    # -- 导出 → 导入 → 再导出往返 ----------------------------------------------

    def test_export_import_round_trip(self):
        initial = {
            "saved:hello-world": "true",
            "saved:css-variables": "true",
            "notes-position:hello-world:zh-CN": dump({"index": 2, "fraction": 0.5, "percent": 50}),
            "notes-position:2027:en": dump({"index": 1, "fraction": 0.25, "percent": 25}),
            "marginalia:notes-position:hello-world:zh-CN": dump([
                {"index": 1, "fraction": 0.25, "id": "1700000000000", "lead": "段首", "quote": "第一句摘录", "comment": "第一条批注"},
                {"index": 2, "fraction": 0.5, "id": "1700000000500", "lead": "另一段", "quote": "第二句摘录", "comment": ""},
            ]),
            "marginalia:notes-position:2027:en": dump([
                {"index": 0, "fraction": 0.1, "id": "1700000001000", "lead": "Lead", "quote": "Quote", "comment": "Comment"},
            ]),
            "notes-last": dump("notes-position:hello-world:zh-CN"),
            "edward-theme": '"dark"',
            "notes-type": '"serif"',
        }
        catalog = [{"slug": "hello-world", "title": "Hello World", "url": "posts/hello-world.html", "tags": ["随笔"]}]
        output = self.run_harness(api=[
            {"name": "export", "op": "parseImport", "text": dump(payload([])), "initial": initial, "then": True, "catalog": catalog},
        ])["api"]["export"]
        exported_text = output["exported"]
        exported = json.loads(exported_text)
        self.assertEqual(exported["generator"], GENERATOR)
        self.assertEqual(exported["version"], 1)
        self.assertEqual(exported["counts"]["saved"], 2)
        self.assertEqual(exported["counts"]["progress"], 2)
        self.assertEqual(exported["counts"]["notes"], 3)
        note_entries = [entry for entry in exported["entries"] if entry["type"] == "note"]
        self.assertTrue(all("noteId" in entry for entry in note_entries), "新导出应带原始 noteId 便于往返")
        self.assertEqual(sorted(entry["noteId"] for entry in note_entries), ["1700000000000", "1700000000500", "1700000001000"])
        # 导入到全新 storage（只保留非书房键）→ 再导出，应与第一次导出完全一致。
        fresh = {"edward-theme": '"dark"', "edward-comment-token:x": "token"}
        second = self.run_harness(api=[
            {"name": "import", "op": "importJSON", "text": exported_text, "initial": fresh, "then": True, "catalog": catalog},
        ])["api"]["import"]
        res = second["result"]
        self.assertTrue(res["ok"])
        self.assertEqual(res["preview"]["total"], 7)
        self.assertEqual(res["applied"]["added"], 7)
        self.assertEqual(second["store"]["edward-comment-token:x"], "token")
        reexported = json.loads(second["exported"])
        self.assertEqual(reexported["entries"], exported["entries"], "导出 → 导入 → 再导出后条目应完全一致")
        self.assertEqual(reexported["counts"], exported["counts"])
        self.assertEqual(reexported["exportedAt"], exported["exportedAt"])
        self.assertEqual(reexported["generator"], exported["generator"])

    def test_legacy_export_without_note_id_recovers_raw_id(self):
        legacy = payload([
            note("hello-world", "zh-CN", "1700000000123", with_note_id=False),
            note("hello-world", "zh-CN", "1700000000456", with_note_id=False, quote="第二句", comment="第二条"),
        ])
        output = self.run_harness(api=[
            {"name": "run", "op": "importJSON", "text": dump(legacy), "then": True},
        ])["api"]["run"]
        res = output["result"]
        self.assertTrue(res["ok"])
        notes = json.loads(output["store"]["marginalia:notes-position:hello-world:zh-CN"])
        self.assertEqual([item["id"] for item in notes], ["1700000000123", "1700000000456"])
        # 再次导入同一份旧导出：按还原后的 id 去重，不新增。
        again = self.run_harness(api=[
            {"name": "again", "op": "importJSON", "text": dump(legacy), "initial": output["store"]},
        ])["api"]["again"]["result"]
        self.assertEqual(again["applied"]["added"], 0)
        self.assertEqual(again["applied"]["skipped"], 2)

    def test_duplicate_ids_in_export_are_skipped_within_one_import(self):
        entries = [
            note("a", "zh-CN", "1700000000000", quote="同一句", comment="同一条"),
            note("a", "zh-CN", "1700000000000", quote="同一句", comment="同一条"),
            note("a", "zh-CN", "1700000000000", quote="同一句", comment="改过的批注"),
        ]
        output = self.run_harness(api=[
            {"name": "run", "op": "importJSON", "text": dump(payload(entries))},
        ])["api"]["run"]["result"]
        p = output["preview"]
        self.assertEqual(p["add"], 1)
        self.assertEqual(p["skip"], 2)
        self.assertEqual(p["conflict"], 1)
        self.assertEqual(output["applied"]["added"], 1)

    # -- UI：挂载后的完整交互 --------------------------------------------------

    def test_ui_preview_confirm_refreshes_stats(self):
        entries = [
            saved("hello-world"),
            progress("hello-world", "zh-CN", 50, last=True),
            note("hello-world", "zh-CN", "1700000000000"),
        ]
        initial = {"edward-theme": '"dark"', "edward-comment-token:hello": "token"}
        ui = self.run_harness(ui=[{
            "name": "flow",
            "initial": initial,
            "file": {"name": "edward-notes-library-20270102-1200.json", "text": dump(payload(entries))},
            "action": "confirm",
        }])["ui"]["flow"]
        self.assertEqual(ui["pickerOpened"], 1, "点「导入恢复」应打开隐藏的 file input")
        self.assertEqual(ui["afterRead"]["store"], initial, "预览阶段不得写入 localStorage")
        self.assertFalse(ui["afterRead"]["panelHidden"], "读取成功后应显示预览面板")
        self.assertIn("edward-notes-library-20270102-1200.json", ui["afterRead"]["file"])
        self.assertEqual(
            ui["afterRead"]["counts"],
            {"total": "3", "saved": "1", "notes": "1", "progress": "1", "add": "3", "skip": "0", "conflict": "0"},
        )
        self.assertIn("尚未写入", ui["afterRead"]["status"])
        self.assertEqual(ui["afterRead"]["tabCounts"]["all"], "0", "确认前列表统计不变")

        final = ui["final"]
        self.assertTrue(final["panelHidden"], "确认导入后应收起预览面板")
        self.assertIn("已导入", final["status"])
        self.assertIn("新增 3 条", final["status"])
        self.assertIn("跳过 0 条", final["status"])
        self.assertEqual(final["tabCounts"]["all"], "3")
        self.assertEqual(final["tabCounts"]["saved"], "1")
        self.assertEqual(final["tabCounts"]["progress"], "1")
        self.assertEqual(final["tabCounts"]["notes"], "1")
        self.assertEqual(final["tabCounts"]["excerpt"], "1")
        self.assertEqual(final["tabCounts"]["annotation"], "1")
        self.assertFalse(final["list"]["listHidden"])
        self.assertTrue(final["list"]["emptyHidden"])
        self.assertEqual(final["list"]["cardCount"], 3)
        self.assertEqual(sorted(card["type"] for card in final["list"]["cards"]), ["note", "progress", "saved"])
        self.assertEqual(final["store"]["edward-theme"], '"dark"')
        self.assertEqual(final["store"]["edward-comment-token:hello"], "token")
        self.assertEqual(final["store"]["saved:hello-world"], "true")
        self.assertIn("摘录一句", final["list"]["text"])
        self.assertIn("批注一句", final["list"]["text"])
        self.assertIn("已读 50%", final["list"]["text"])

    def test_ui_xss_is_rendered_as_text_only(self):
        xss_quote = '<img src=x onerror="alert(1)">'
        xss_comment = "<script>alert('xss')</script>"
        entries = [note("xss-post", "zh-CN", "1700000000002", quote=xss_quote, comment=xss_comment)]
        ui = self.run_harness(ui=[{
            "name": "xss",
            "file": {"name": "<img src=x onerror=alert(9)>.json", "text": dump(payload(entries))},
            "action": "confirm",
        }])["ui"]["xss"]
        final = ui["final"]
        self.assertIn("已导入", final["status"])
        listing = final["list"]
        self.assertEqual(listing["cardCount"], 1)
        tags = set(listing["tags"])
        for forbidden in ("img", "script", "svg"):
            self.assertNotIn(forbidden, tags, f"导入内容里的 <{forbidden}> 只能当文本，不能变成真实元素")
        for attr in listing["attrs"]:
            self.assertNotIn("onerror", attr.lower(), f"XSS 字符串不能进入属性：{attr}")
            self.assertNotIn("onload", attr.lower(), f"XSS 字符串不能进入属性：{attr}")
        self.assertIn(xss_quote, listing["text"], "尖括号原文应原样保留在 textContent 中")
        self.assertIn(xss_comment, listing["text"])
        self.assertEqual(listing["cards"][0]["type"], "note")
        self.assertEqual(listing["text"].count("<img"), 1, "只应出现文本形式的一处，不应被解析成节点")
        # 文件名同样只是文本：不产生 img 节点。
        self.assertIn("<img src=x onerror=alert(9)>.json", ui["afterRead"]["file"])
        self.assertNotIn("innerHTML", json.dumps(ui, ensure_ascii=False))

    def test_ui_cancel_invalid_and_oversized_keep_data(self):
        initial = {"saved:keep": "true", "edward-theme": '"dark"'}
        ui = self.run_harness(ui=[
            {
                "name": "cancel",
                "initial": initial,
                "file": {"text": dump(payload([saved("new-one")]))},
                "action": "cancel",
            },
            {
                "name": "invalid",
                "initial": initial,
                "file": {"name": "broken.json", "text": "{oops"},
            },
            {
                "name": "oversized",
                "initial": initial,
                "file": {"name": "huge.json", "text": dump(payload([saved("new-one")])), "size": 2 * 1024 * 1024 + 5},
            },
            {
                "name": "htmlFile",
                "initial": initial,
                "file": {"name": "page.html", "text": "<html><script>alert(1)</script></html>"},
            },
        ])["ui"]
        cancel = ui["cancel"]
        self.assertFalse(cancel["afterRead"]["panelHidden"])
        self.assertTrue(cancel["final"]["panelHidden"])
        self.assertIn("已取消导入", cancel["final"]["status"])
        self.assertEqual(cancel["final"]["store"], initial, "取消后数据不变")
        self.assertEqual(cancel["final"]["list"]["cardCount"], 1, "取消后列表仍只有原有的收藏")
        self.assertEqual(cancel["final"]["list"]["cards"][0]["type"], "saved")

        invalid = ui["invalid"]
        self.assertTrue(invalid["afterRead"]["panelHidden"], "非法 JSON 不应显示预览")
        self.assertIn("不是合法的 JSON", invalid["afterRead"]["status"])
        self.assertEqual(invalid["afterRead"]["store"], initial)
        self.assertEqual(invalid["final"]["store"], initial)

        oversized = ui["oversized"]
        self.assertTrue(oversized["afterRead"]["panelHidden"])
        self.assertIn("文件太大", oversized["afterRead"]["status"])
        self.assertIn("2.0 MB", oversized["afterRead"]["status"])
        self.assertEqual(oversized["final"]["store"], initial, "超大文件不得改动数据")

        html = ui["htmlFile"]
        self.assertTrue(html["afterRead"]["panelHidden"])
        self.assertIn("不是合法的 JSON", html["afterRead"]["status"])
        self.assertEqual(html["final"]["store"], initial)
        self.assertEqual(html["final"]["list"]["cardCount"], 1)

    def test_ui_merge_mode_switch_updates_preview_then_appends(self):
        initial = {
            "marginalia:notes-position:a:zh-CN": dump([
                {"index": 1, "fraction": 0.25, "id": "111", "lead": "", "quote": "旧摘录", "comment": "旧批注"}
            ]),
            "saved:a": "true",
        }
        entries = [
            saved("a"),
            note("a", "zh-CN", "111", quote="旧摘录", comment="旧批注"),
            note("a", "zh-CN", "222", quote="新摘录", comment="新批注"),
        ]
        ui = self.run_harness(ui=[{
            "name": "merge",
            "initial": initial,
            "file": {"text": dump(payload(entries))},
            "mode": "merge",
            "action": "confirm",
        }])["ui"]["merge"]
        self.assertEqual(
            ui["afterRead"]["counts"],
            {"total": "3", "saved": "1", "notes": "2", "progress": "0", "add": "0", "skip": "3", "conflict": "1"},
            "fill 模式下：收藏与同 id 批注跳过，新批注因键已存在而计冲突",
        )
        self.assertEqual(ui["afterRead"]["store"], initial, "切换方式前仍未写入")
        self.assertEqual(
            ui["afterMode"]["counts"],
            {"total": "3", "saved": "1", "notes": "2", "progress": "0", "add": "1", "skip": "2", "conflict": "0"},
            "merge 模式下新批注 222 变为可追加",
        )
        self.assertIn("尚未写入", ui["afterMode"]["status"])
        final = ui["final"]
        self.assertIn("新增 1 条", final["status"])
        self.assertIn("跳过 2 条", final["status"])
        notes = json.loads(final["store"]["marginalia:notes-position:a:zh-CN"])
        self.assertEqual([item["id"] for item in notes], ["111", "222"])
        self.assertEqual(notes[0]["comment"], "旧批注", "已有批注不得被覆盖")
        self.assertEqual(final["store"]["saved:a"], "true")
        self.assertEqual(final["tabCounts"]["notes"], "2")

    def test_ui_english_page_uses_english_runtime_text(self):
        entries = [saved("hello-world"), note("hello-world", "zh-CN", "1700000000000")]
        ui = self.run_harness(ui=[
            {
                "name": "en",
                "lang": "en",
                "file": {"text": dump(payload(entries))},
                "action": "confirm",
            },
            {
                "name": "enBad",
                "lang": "en",
                "file": {"text": "not json"},
            },
        ])["ui"]
        en = ui["en"]
        self.assertEqual(en["initial"]["list"]["emptyTitle"], "The study is empty")
        self.assertIn("nothing has been written", en["afterRead"]["status"])
        self.assertIn("Imported", en["final"]["status"])
        self.assertIn("2 added", en["final"]["status"])
        self.assertIn("Saved", en["final"]["list"]["text"])
        self.assertIn("Excerpt", en["final"]["list"]["text"])
        self.assertIn("Back to post", en["final"]["list"]["text"])
        self.assertIn("not valid JSON", ui["enBad"]["afterRead"]["status"])

    def test_ui_preview_after_foreign_change_does_not_overwrite(self):
        """预览之后、确认之前本机数据被别的标签页改动：确认时仍不覆盖。"""
        entries = [saved("race"), progress("race", "zh-CN", 40)]
        ui = self.run_harness(ui=[{
            "name": "race",
            "file": {"text": dump(payload(entries))},
            "action": "confirm",
        }])["ui"]["race"]
        self.assertEqual(ui["final"]["store"]["saved:race"], "true")
        self.assertEqual(json.loads(ui["final"]["store"]["notes-position:race:zh-CN"])["percent"], 40)


class LibraryImportMarkupTests(unittest.TestCase):
    """library.py / library.js / library.css 的导入入口与静态安全契约。"""

    @classmethod
    def setUpClass(cls):
        cls.html = library.library_page()
        cls.html_en = library.library_page(lang="en")
        cls.js = LIBRARY_JS.read_text(encoding="utf-8")
        cls.css = LIBRARY_CSS.read_text(encoding="utf-8")

    def test_library_page_exposes_import_hooks(self):
        for hook in (
            'data-library-import>',
            "data-library-import-input",
            'type="file"',
            'accept=".json,application/json"',
            "data-library-import-panel",
            'data-library-lang="zh"',
            'data-library-import-file',
            "data-library-import-confirm",
            "data-library-import-cancel",
        ):
            self.assertIn(hook, self.html, f"书房页缺少导入恢复钩子 {hook}")
        for key in ("total", "saved", "notes", "progress", "add", "skip", "conflict"):
            self.assertIn(f'data-library-import-count="{key}"', self.html)
        for mode in ('value="fill"', 'value="merge"', "data-library-import-mode"):
            self.assertIn(mode, self.html)
        self.assertIn("导入恢复", self.html)
        self.assertIn("导入预览", self.html)
        self.assertIn("确认导入", self.html)
        self.assertIn("仅补充缺失项（推荐）", self.html)
        self.assertIn("不覆盖", self.html)
        self.assertIn("不上传", self.html)

    def test_import_panel_is_hidden_by_default(self):
        match = re.search(r'<div class="library-import"[^>]*data-library-import-panel[^>]*>', self.html)
        self.assertIsNotNone(match, "找不到导入预览面板")
        self.assertIn(" hidden", match.group(0), "预览面板默认必须 hidden，确认前不显示")
        self.assertRegex(match.group(0), r'data-library-lang="zh"')
        # 文件输入本身也是 hidden，且不带 name / formaction 等会触发提交的属性。
        file_input = re.search(r"<input[^>]*data-library-import-input[^>]*>", self.html)
        self.assertIsNotNone(file_input)
        self.assertIn(" hidden", file_input.group(0))
        self.assertNotIn("name=", file_input.group(0))
        self.assertNotIn("formaction", file_input.group(0))

    def test_no_form_upload_or_inline_handlers(self):
        self.assertNotIn("<form", self.html, "导入恢复不应使用表单上传")
        self.assertNotIn("enctype", self.html)
        self.assertNotIn("action=", self.html)
        self.assertNotIn("javascript:", self.html)
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", self.html), "导入入口不应有内联事件属性")
        self.assertNotIn("<script", self.html)
        # 整个页面只有一个 <section>，导入面板不破坏容器结构。
        self.assertEqual(self.html.count("<section"), 1)
        self.assertEqual(self.html.count('data-library-catalog'), 0)

    def test_english_library_page_labels(self):
        for needle in (
            "Import &amp; restore",
            "Import preview",
            "Confirm import",
            "Only fill in missing items (recommended)",
            "Export JSON",
            "Clear local data",
            "Search the study",
            "Reading progress",
            'data-library-lang="en"',
        ):
            self.assertIn(needle, self.html_en, f"英文书房页缺少 {needle}")
        for leaked in ("导入恢复", "确认导入", "清空本机数据", "搜索书房", "仅补充缺失项"):
            self.assertNotIn(leaked, self.html_en, f"英文书房页不应残留中文标签 {leaked}")
        self.assertNotIn("<script", self.html_en)
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", self.html_en))
        # 中文默认页面保持旧标签。
        for needle in ("导入恢复", "导出 JSON", "清空本机数据", "搜索书房"):
            self.assertIn(needle, self.html)

    def test_js_import_uses_local_file_reader_only(self):
        for needle in (
            "window.LibraryHub = api",
            "importJSON: importJSON",
            "previewImport: previewImport",
            "parseImport: parseImport",
            "applyImport: applyImport",
            "FileReader",
            "readAsText",
            "data-library-import",
            "data-library-import-panel",
            "IMPORT_MAX_BYTES",
            "2 * 1024 * 1024",
            "仅补充缺失项",
            "导入恢复",
        ):
            self.assertIn(needle, self.js, f"library.js 缺少 {needle}")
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
            "readAsDataURL",
            "createObjectURL(file",
            "http://",
            "https://",
        ):
            self.assertNotIn(forbidden, self.js, f"library.js 不应出现 {forbidden}")

    def test_css_styles_import_panel_with_existing_variables(self):
        for selector in (
            ".library-import",
            ".library-import-stats",
            ".library-import-stat",
            ".library-import-mode",
            ".library-import-actions",
            ".library-import-input",
        ):
            self.assertIn(selector, self.css, f"library.css 缺少 {selector}")
        for forbidden in ("@import", "url(", "http://", "https://"):
            self.assertNotIn(forbidden, self.css, f"library.css 不应包含 {forbidden}")


if __name__ == "__main__":
    unittest.main()
