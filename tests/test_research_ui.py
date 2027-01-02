"""研究工具前端（studio/research.js + studio/research.css）的测试。

用 Node + 极简 DOM stub 真实加载 ``studio/research.js``：验证工具栏按钮、对话框、五个
标签页、图表（含 dual / candlestick）/回测/复盘/快照块的生成与插入、光标处现有块的读取与
替换、数据快照库的 ``/api/manage/research`` 协议、接口缺失时的降级、FileReader 本机读取
不联网、可选的 ``window.Studio`` 桥，以及把 JS 生成的块文本交给 ``charts.py`` /
``research.py`` 真实解析渲染。另对 ``research.css`` 做静态检查（复用 Studio 变量、390px
单列、不横向溢出约束）。

不联网、不写仓库文件（harness 只写在 tempfile 临时目录里）；Node 不可用时跳过需要 Node 的
用例（仍会做源码与 CSS 的静态检查）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import charts
import research
from tests.support import REPO_ROOT, remove_tree

RESEARCH_JS = REPO_ROOT / "studio" / "research.js"
RESEARCH_CSS = REPO_ROOT / "studio" / "research.css"
CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# ---------------------------------------------------------------------------
# Node DOM stub + 场景脚本（嵌入在本文件里，运行时写到 tempfile 再交给 node 执行）
# ---------------------------------------------------------------------------

HARNESS_SOURCE = r'''
"use strict";
/* Node DOM stub 冒烟测试：不联网、不写仓库文件；只读取 studio/research.js。 */
const path = require("path");
const assert = require("assert");
const repo = process.argv[2];
const jsPath = path.join(repo, "studio", "research.js");

/* ----------------------------- 极简 DOM stub ----------------------------- */
class FakeClassList {
  constructor(el) { this.el = el; }
  _list() { return String(this.el.className || "").split(/\s+/).filter(Boolean); }
  add() { const s = new Set(this._list()); for (const n of arguments) s.add(n); this.el.className = Array.from(s).join(" "); }
  remove() { const s = new Set(this._list()); for (const n of arguments) s.delete(n); this.el.className = Array.from(s).join(" "); }
  contains(name) { return this._list().indexOf(name) !== -1; }
  toggle(name, force) {
    const has = this.contains(name);
    const want = force === undefined ? !has : !!force;
    if (want) this.add(name); else this.remove(name);
    return want;
  }
}
class FakeText {
  constructor(text) { this.nodeType = 3; this.tagName = "#text"; this._text = String(text); this.parentNode = null; }
  get textContent() { return this._text; }
}
class FakeElement {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.nodeName = this.tagName;
    this.nodeType = 1;
    this.attributes = {};
    this.children = [];
    this.parentNode = null;
    this._text = "";
    this._listeners = {};
    this._value = null;
    this.hidden = false;
    this.open = false;
    this.multiple = false;
    this.selected = false;
    this.type = "";
    this.files = null;
    this.style = {};
    this.selectionStart = 0;
    this.selectionEnd = 0;
    this.classList = new FakeClassList(this);
  }
  get className() { return this.attributes["class"] || ""; }
  set className(v) { this.attributes["class"] = String(v == null ? "" : v); }
  get id() { return this.attributes["id"] || ""; }
  set id(v) { this.attributes["id"] = String(v); }
  get textContent() {
    if (this.children.length) return this.children.map((c) => c.textContent).join("");
    return this._text;
  }
  set textContent(v) {
    this._text = String(v == null ? "" : v);
    this.children.forEach((c) => { c.parentNode = null; });
    this.children = [];
  }
  get value() {
    if (this.tagName === "SELECT") {
      if (this._value != null) return String(this._value);
      const sel = this.children.find((c) => c.tagName === "OPTION" && c.selected);
      if (sel) return sel.value;
      const first = this.children.find((c) => c.tagName === "OPTION");
      return first ? first.value : "";
    }
    return this._value == null ? "" : String(this._value);
  }
  set value(v) {
    const s = String(v == null ? "" : v);
    this._value = s;
    if (this.tagName === "SELECT") {
      this.options.forEach((o) => { o.selected = o.value === s; });
    }
  }
  get options() { return this.children.filter((c) => c.tagName === "OPTION"); }
  get firstChild() { return this.children[0] || null; }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  setAttribute(name, value) {
    const s = String(value);
    this.attributes[name] = s;
    if (name === "open") this.open = true;
    if (name === "multiple") this.multiple = true;
  }
  removeAttribute(name) {
    delete this.attributes[name];
    if (name === "open") this.open = false;
    if (name === "multiple") this.multiple = false;
  }
  appendChild(child) {
    if (!child) return child;
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  append() {
    for (const node of arguments) {
      if (node == null) continue;
      this.appendChild(typeof node === "string" ? new FakeText(node) : node);
    }
    return this;
  }
  removeChild(child) {
    const index = this.children.indexOf(child);
    if (index !== -1) { this.children.splice(index, 1); child.parentNode = null; }
    return child;
  }
  replaceChildren() {
    this.children.forEach((c) => { c.parentNode = null; });
    this.children = [];
    if (this.tagName === "SELECT") this._value = null;
    this.append.apply(this, arguments);
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  removeEventListener(type, fn) {
    const list = this._listeners[type] || [];
    const index = list.indexOf(fn);
    if (index !== -1) list.splice(index, 1);
  }
  dispatchEvent(event) {
    if (!event || !event.type) return true;
    if (!event.target) event.target = this;
    if (typeof event.preventDefault !== "function") event.preventDefault = function () {};
    if (typeof event.stopPropagation !== "function") event.stopPropagation = function () {};
    let node = this;
    while (node) {
      const list = (node._listeners[event.type] || []).slice();
      for (const fn of list) fn.call(node, event);
      const handler = node["on" + event.type];
      if (typeof handler === "function") handler.call(node, event);
      if (event.bubbles === false) break;
      node = node.parentNode;
    }
    return true;
  }
  click() { return this.dispatchEvent({ type: "click", bubbles: true, target: this }); }
  focus() {}
  blur() {}
  select() {}
  scrollIntoView() {}
  setRangeText(text, start, end, mode) {
    const value = this.value;
    const s = start == null ? this.selectionStart : start;
    const e = end == null ? this.selectionEnd : end;
    this.value = value.slice(0, s) + text + value.slice(e);
    if (mode === "end") { this.selectionStart = this.selectionEnd = s + text.length; }
    else if (mode === "select") { this.selectionStart = s; this.selectionEnd = s + text.length; }
    else { this.selectionStart = this.selectionEnd = s; }
  }
  showModal() { this.open = true; }
  close() {
    if (!this.open) return;
    this.open = false;
    this.dispatchEvent({ type: "close", bubbles: false, target: this });
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) {
    const out = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (child.nodeType === 1) {
          if (matches(child, selector)) out.push(child);
          walk(child);
        }
      }
    };
    walk(this);
    return out;
  }
}
const SIMPLE_SELECTOR = /^([a-zA-Z][a-zA-Z0-9-]*)?(?:\.([a-zA-Z0-9_-]+))?(?:\[([a-zA-Z0-9_-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\])?$/;
function matches(el, selector) {
  return String(selector).split(",").some((part) => {
    const m = SIMPLE_SELECTOR.exec(part.trim());
    if (!m) return false;
    if (m[1] && el.tagName !== m[1].toUpperCase()) return false;
    if (m[2] && !el.classList.contains(m[2])) return false;
    if (m[3]) {
      const value = el.getAttribute(m[3]);
      if (value === null) return false;
      const wanted = m[4] !== undefined ? m[4] : m[5] !== undefined ? m[5] : m[6];
      if (wanted !== undefined && value !== wanted) return false;
    }
    return true;
  });
}
class FakeDocument {
  constructor() {
    this.readyState = "complete";
    this.body = new FakeElement("body");
    this._listeners = {};
  }
  createElement(tag) { return new FakeElement(tag); }
  createElementNS(ns, tag) { return new FakeElement(tag); }
  querySelector(selector) { return this.body.querySelector(selector); }
  querySelectorAll(selector) { return this.body.querySelectorAll(selector); }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  removeEventListener() {}
  dispatchEvent(event) {
    const list = (this._listeners[event.type] || []).slice();
    for (const fn of list) fn.call(this, event);
    return true;
  }
}
class FakeEvent {
  constructor(type, init) { this.type = type; this.bubbles = !(init && init.bubbles === false); }
  preventDefault() {}
  stopPropagation() {}
}
class FakeFileReader {
  constructor() { this.result = null; this.onload = null; this.onerror = null; }
  readAsText(file) {
    this.result = file && typeof file.text === "string" ? file.text : "";
    if (typeof this.onload === "function") this.onload();
  }
}
function makeWindow() {
  const document = new FakeDocument();
  return {
    document,
    Event: FakeEvent,
    FileReader: FakeFileReader,
    setTimeout: function () { return 0; },
    clearTimeout: function () {},
    fetch: null
  };
}
function freshModule(win) {
  global.window = win;
  global.document = win.document;
  delete require.cache[require.resolve(jsPath)];
  return require(jsPath);
}
function q(win, selector) { return win.document.querySelector(selector); }
function qa(win, selector) { return win.document.querySelectorAll(selector); }
function field(win, name) { return q(win, '[data-rt-field="' + name + '"]'); }
function action(win, name) { return q(win, '[data-rt-action="' + name + '"]'); }
function fire(el, type) {
  assert(el, "fire target missing: " + type);
  el.dispatchEvent({ type: type, bubbles: true, target: el });
}
function setField(win, name, value) {
  const el = field(win, name);
  assert(el, "找不到表单控件 data-rt-field=" + name);
  el.value = value;
  fire(el, "input");
  fire(el, "change");
  return el;
}
function selectMulti(win, name, values) {
  const el = field(win, name);
  assert(el, "找不到多选控件 data-rt-field=" + name);
  el.options.forEach((option) => { option.selected = values.indexOf(option.value) !== -1; });
  fire(el, "input");
  fire(el, "change");
  return el;
}
function snapItem(win, name, version) {
  return qa(win, "[data-rt-snap]").find((el) => el.getAttribute("data-rt-snap") === name && el.getAttribute("data-rt-version") === String(version)) || null;
}
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
async function settle() { for (let i = 0; i < 8; i++) await tick(); }
function setup(win) {
  const toolbar = win.document.createElement("div");
  toolbar.className = "writing-tools";
  toolbar.setAttribute("data-writing-tools", "");
  win.document.body.appendChild(toolbar);
  const editor = win.document.createElement("textarea");
  editor.setAttribute("data-editor", "");
  editor.value = "";
  editor.selectionStart = 0;
  editor.selectionEnd = 0;
  win.document.body.appendChild(editor);
  return { toolbar, editor };
}
function blockReport(win, RT, editor) {
  return RT.parseBlocks(editor.value).map((b) => ({ kind: b.kind, content: b.content, start: b.start, end: b.end, text: b.text, terminated: b.terminated }));
}

/* ----------------------------- 场景 ----------------------------- */
const scenarios = {};
function scenario(name, fn) { scenarios[name] = fn; }
const CSV = "date, close, volume\n2026-12-29, 4002.31, 135000\n2026-12-30, 4011.07, 128000\n2026-12-31, 4012.00, 140000\n";
const OHLC = "日期, 开, 高, 低, 收\n2026-12-29, 4000, 4020, 3990, 4002.31\n2026-12-30, 4005, 4030, 4000, 4011.07\n2026-12-31, 4010, 4040, 4008, 4012.00\n";

scenario("pure", async () => {
  const win = { Event: FakeEvent };
  const RT = freshModule(win);
  assert.strictEqual(typeof win.ResearchTool, "object");
  assert.strictEqual(win.ResearchTool, RT);
  const apiNames = Object.keys(RT);
  for (const name of ["parseCsv", "parseBlocks", "blockAt", "parseBlockFields", "fillFormFromBlock", "chartSpec", "backtestSpec", "reviewSpec", "snapshotSpec", "specFromForm", "slugError", "buildSnapshotPayload", "init", "open", "close"]) {
    assert.strictEqual(typeof RT[name], "function", "缺少公开函数 " + name);
  }
  const sample = [
    "前言", "", "```", "~~~chart", "title: 代码示例里的假块", "a, 1", "b, 2", "~~~", "```", "",
    "~~~python", "print('x')", "~~~", "",
    "~~~chart", "title: 真块", "type: line", "k, v", "a, 1", "b, 2", "~~~", "",
    "~~~review", "title: 复盘", "verdict: 对", "~~~", "",
    "~~~snapshot", "source: 未闭合"
  ].join("\n");
  const blocks = RT.parseBlocks(sample);
  const blocksInfo = blocks.map((b) => ({ kind: b.kind, start: b.start, end: b.end, terminated: b.terminated, firstLine: b.content.split("\n")[0] }));
  assert.deepStrictEqual(blocks.map((b) => b.kind), ["chart", "review", "snapshot"]);
  assert.strictEqual(blocks[0].content.split("\n")[0], "title: 真块");
  assert.strictEqual(blocks[2].terminated, false);
  assert.strictEqual(sample.slice(blocks[0].start, blocks[0].end), blocks[0].text);
  const cursorInChart = sample.indexOf("a, 1", sample.indexOf("title: 真块"));
  const atChart = RT.blockAt(sample, cursorInChart);
  assert(atChart && atChart.kind === "chart");
  assert.strictEqual(RT.blockAt(sample, sample.indexOf("a, 1")), null, "代码围栏里的 ~~~chart 不应被当成真块");
  assert.strictEqual(RT.blockAt(sample, 0), null);
  const atEnd = RT.blockAt(sample, blocks[0].end);
  assert(atEnd && atEnd.kind === "chart", "光标在闭合围栏末尾也算块内");

  const specs = {};
  for (const type of RT.CHART_TYPES) {
    const f = { type, title: "测试 " + type, data: CSV, labelCol: "0", valueCols: type === "candlestick" ? [] : ["1"], openCol: "1", highCol: "2", lowCol: "3", closeCol: "4", source: "中证指数有限公司", asOf: "2026-12-31", unit: "点", method: "收盘价，不复权", note: "仅作研究记录" };
    if (type === "dual") { f.valueCols = ["1", "2"]; f.series = "沪深300, 成交额"; f.right = "成交额"; f.unitRight = "手"; }
    if (type === "candlestick") { f.data = OHLC; }
    specs[type] = RT.chartSpec(f);
    assert(specs[type].startsWith("~~~chart\n") && specs[type].endsWith("\n~~~"), type + " 块围栏");
  }
  const autoMulti = RT.chartSpec({ type: "dual", data: CSV, labelCol: "0", valueCols: ["1", "2"] });
  assert(autoMulti.indexOf("series: close, volume") !== -1, "未填序列名时应自动取列名");
  assert(autoMulti.indexOf("right:") === -1, "未填右轴时不应输出 right:");
  const errors = {};
  const expectError = (label, fn) => { try { fn(); errors[label] = ""; } catch (e) { errors[label] = e.message; } };
  expectError("onlyHeader", () => RT.chartSpec({ data: "date, close\n", labelCol: "0", valueCols: ["1"] }));
  expectError("oneRow", () => RT.chartSpec({ data: "date, close\n2026-12-30, 1.0\n", labelCol: "0", valueCols: ["1"] }));
  expectError("noValueCol", () => RT.chartSpec({ data: CSV, labelCol: "0", valueCols: [] }));
  expectError("nonNumeric", () => RT.chartSpec({ data: "k, v\na, 1\nb, abc\n", labelCol: "0", valueCols: ["1"] }));
  expectError("thousands", () => RT.chartSpec({ data: "k, v\na, \"1,234.5\"\nb, 2\n", labelCol: "0", valueCols: ["1"] }));
  expectError("equityZero", () => RT.chartSpec({ type: "equity", data: "k, v\na, 1\nb, 0\n", labelCol: "0", valueCols: ["1"] }));
  expectError("volumeNeg", () => RT.chartSpec({ type: "volume", data: "k, v\na, 1\nb, -2\n", labelCol: "0", valueCols: ["1"] }));
  expectError("dualOneSeries", () => RT.chartSpec({ type: "dual", data: CSV, labelCol: "0", valueCols: ["1"], series: "A" }));
  expectError("dualBadRight", () => RT.chartSpec({ type: "dual", data: CSV, labelCol: "0", valueCols: ["1", "2"], series: "A, B", right: "C" }));
  expectError("dualAllRight", () => RT.chartSpec({ type: "dual", data: CSV, labelCol: "0", valueCols: ["1", "2"], series: "A, B", right: "A, B" }));
  expectError("seriesMismatch", () => RT.chartSpec({ data: CSV, labelCol: "0", valueCols: ["1", "2"], series: "只有一列" }));
  expectError("candleFewCols", () => RT.chartSpec({ type: "candlestick", data: "d, o, h, l\n2026-12-30, 1, 2, 0.5\n2026-12-31, 1, 2, 0.5\n" }));
  expectError("candleHigh", () => RT.chartSpec({ type: "candlestick", data: "d, o, h, l, c\n2026-12-30, 10, 9, 8, 9.5\n2026-12-31, 10, 12, 9, 11\n" }));
  expectError("candleLow", () => RT.chartSpec({ type: "candlestick", data: "d, o, h, l, c\n2026-12-30, 10, 12, 10.5, 11\n2026-12-31, 10, 12, 9, 11\n" }));
  expectError("badType", () => RT.chartSpec({ type: "pie", data: CSV, labelCol: "0", valueCols: ["1"] }));

  const backtest = RT.backtestSpec({ title: "红利低波轮动策略", source: "内部研究记录", asOf: "2026-12-31", method: "月末收盘净值，已扣交易成本", equity: "date, nav\n2026-01-02, 1.0000\n2026-01-30, 1.0120\n2026-02-27, 0.9980\n", benchmark: "1.0000, 1.0050, 1.0010", rf: "0.02", periods: "252", fees: "0.0003", slippage: "0.0005", oos: "2026-06-30", outOfSample: "是", note: "历史回测不代表未来收益" });
  const backtestInline = RT.backtestSpec({ equity: "1.00, 1.05, 1.21" });
  const review = RT.reviewSpec({ title: "2026 年一季度社融前瞻", published: "2026-01-02", reviewDate: "2026-06-30", assumptions: "假设：财政前置发力，一季度社融同比回升", judgement: "判断：10 年期国债收益率上行至 2.1% 附近", indicators: "社融存量同比、10 年期国债收益率、票据利率", outcome: "实际：社融同比回升，但 10 年期国债收益率下行至 1.85%", verdict: "部分对", note: "方向判断正确，利率判断错误" });
  const snapshot = RT.snapshotSpec({ source: "中国人民银行、国家统计局", period: "2015-01 至 2026-12", asOf: "2026-12-31", rows: "144", revisions: "2026-06-30 | 修订 2026-01 社融存量同比\n2026-12-31 | 补充 2026-12 数据", note: "月度频率；社融存量同比为期末值" });
  expectError("backtestNoEquity", () => RT.backtestSpec({ title: "x" }));
  expectError("backtestOnePoint", () => RT.backtestSpec({ equity: "1.00" }));
  expectError("backtestNonPositive", () => RT.backtestSpec({ equity: "1.00, 0, 1.10" }));
  expectError("backtestBadPeriods", () => RT.backtestSpec({ equity: "1.00, 1.05", periods: "0" }));
  expectError("backtestBadRf", () => RT.backtestSpec({ equity: "1.00, 1.05", rf: "abc" }));
  expectError("backtestUnsorted", () => RT.backtestSpec({ equity: "2026-02-01, 1.0\n2026-01-01, 1.1\n" }));
  expectError("backtestBadOos", () => RT.backtestSpec({ equity: "1.00, 1.05", oos: "2026-13-40" }));
  expectError("reviewEmpty", () => RT.reviewSpec({ title: "  " }));
  expectError("snapshotEmpty", () => RT.snapshotSpec({ revisions: "  \n " }));

  const roundTrips = {};
  const chartFilled = RT.fillFormFromBlock("chart", specs.dual.split("\n").slice(1, -1).join("\n"));
  roundTrips.chartDual = { type: chartFilled.type, series: chartFilled.series, right: chartFilled.right, labelCol: chartFilled.labelCol, valueCols: chartFilled.valueCols, data: chartFilled.data, regenerated: RT.chartSpec(chartFilled) };
  const candleFilled = RT.fillFormFromBlock("chart", specs.candlestick.split("\n").slice(1, -1).join("\n"));
  roundTrips.chartCandle = { type: candleFilled.type, openCol: candleFilled.openCol, closeCol: candleFilled.closeCol, data: candleFilled.data, regenerated: RT.chartSpec(candleFilled) };
  const axisBlock = "type: dual\nseries: A, B\naxis: A=right\n2026-01-01, 1, 2\n2026-01-02, 1.1, 2.1";
  const axisFilled = RT.fillFormFromBlock("chart", axisBlock);
  roundTrips.chartAxis = { right: axisFilled.right, regenerated: RT.chartSpec(axisFilled) };
  const btFilled = RT.fillFormFromBlock("backtest", backtest.split("\n").slice(1, -1).join("\n"));
  roundTrips.backtest = { title: btFilled.title, equity: btFilled.equity, benchmark: btFilled.benchmark, rf: btFilled.rf, periods: btFilled.periods, outOfSample: btFilled.outOfSample, regenerated: RT.backtestSpec(btFilled) };
  const btInlineFilled = RT.fillFormFromBlock("backtest", backtestInline.split("\n").slice(1, -1).join("\n"));
  roundTrips.backtestInline = { equity: btInlineFilled.equity, regenerated: RT.backtestSpec(btInlineFilled) };
  const reviewFilled = RT.fillFormFromBlock("review", review.split("\n").slice(1, -1).join("\n"));
  roundTrips.review = { title: reviewFilled.title, reviewDate: reviewFilled.reviewDate, verdict: reviewFilled.verdict, regenerated: RT.reviewSpec(reviewFilled) };
  const snapFilled = RT.fillFormFromBlock("snapshot", snapshot.split("\n").slice(1, -1).join("\n"));
  roundTrips.snapshot = { source: snapFilled.source, revisions: snapFilled.revisions, rows: snapFilled.rows, regenerated: RT.snapshotSpec(snapFilled) };
  const parsedWhole = RT.parseBlockFields(review);
  assert.strictEqual(parsedWhole.kind, "review");
  const slug = { ok: RT.slugError("csi300-daily"), empty: RT.slugError(" "), upper: RT.slugError("CSI300"), chinese: RT.slugError("沪深300"), slash: RT.slugError("../evil"), reserved: RT.slugError("con"), tooLong: RT.slugError("a".repeat(65)), underscore: RT.slugError("csi_300-daily") };
  const payload = RT.buildSnapshotPayload({ name: " csi300-daily ", source: " 中证 ", collectedAt: "2026-12-31", period: "2026", note: " 备注 ", data: "date, close\n2026-12-30, 1\n" });
  const csv = RT.parseCsv("date, close\n2026-12-30, 1\n2026-12-31, 2\n");
  return { exported: apiNames, blocksInfo, specs, autoMulti, errors, backtest, backtestInline, review, snapshot, roundTrips, parsedWhole, slug, payload, csv: { header: csv.header, rows: csv.rows, width: csv.width } };
});

scenario("dom_chart", async () => {
  const win = makeWindow();
  const { toolbar, editor } = setup(win);
  let fetchCalls = 0;
  win.fetch = async () => { fetchCalls += 1; throw new Error("不应发起网络请求"); };
  const RT = freshModule(win);
  const st0 = RT.getState();
  assert.strictEqual(st0.mounted, true, "initError=" + st0.initError);
  const launcher = q(win, "[data-research-tool]");
  assert(launcher, "工具栏里应有「研究工具」按钮");
  assert.strictEqual(launcher.textContent, "研究工具");
  assert.strictEqual(launcher.parentNode, toolbar);
  const dialog = q(win, "dialog.research-tool");
  assert(dialog, "应创建 dialog.research-tool");
  assert.strictEqual(dialog.open, false);
  const tabs = qa(win, "[data-rt-tab]").map((b) => b.textContent);
  assert.deepStrictEqual(tabs, ["图表", "回测", "复盘", "快照", "数据快照库"]);
  launcher.click();
  assert.strictEqual(dialog.open, true, "点击后应打开对话框");
  assert.strictEqual(RT.getState().activeTab, "chart");
  const initialPreview = q(win, '[data-rt-preview="chart"]').textContent;
  setField(win, "chart.title", "沪深 300 收盘走势");
  setField(win, "chart.unit", "点");
  setField(win, "chart.source", "中证指数有限公司");
  setField(win, "chart.asOf", "2026-12-31");
  setField(win, "chart.method", "收盘价，不复权");
  setField(win, "chart.note", "仅作研究记录，不构成投资建议");
  setField(win, "chart.data", CSV);
  const autoSeries = field(win, "chart.series").value;
  const autoPreview = q(win, '[data-rt-preview="chart"]').textContent;
  const labelValue = field(win, "chart.labelCol").value;
  const valueSelected = field(win, "chart.valueCols").options.filter((o) => o.selected).map((o) => o.value);
  const inserted = [];
  for (const type of RT.CHART_TYPES) {
    action(win, "cancel-edit").click();
    setField(win, "chart.type", type);
    setField(win, "chart.data", type === "candlestick" ? OHLC : CSV);
    if (type === "candlestick") {
      /* 列映射默认 0..4 */
    } else if (type === "dual") {
      selectMulti(win, "chart.valueCols", ["1", "2"]);
      setField(win, "chart.series", "沪深300, 成交额");
      setField(win, "chart.right", "成交额");
      setField(win, "chart.unitRight", "手");
    } else {
      selectMulti(win, "chart.valueCols", ["1"]);
      setField(win, "chart.series", "沪深300");
    }
    const previewText = q(win, '[data-rt-preview="chart"]').textContent;
    const beforeCount = RT.parseBlocks(editor.value).length;
    action(win, "chart.insert").click();
    const blocks = blockReport(win, RT, editor);
    assert.strictEqual(blocks.length, beforeCount + 1, type + " 应追加一个新块");
    const block = blocks[blocks.length - 1];
    assert.strictEqual(block.kind, "chart");
    assert.strictEqual(block.content, previewText.replace(/^~~~chart\n/, "").replace(/\n~~~$/, ""), type + " 预览应与插入内容一致");
    inserted.push({ type, content: block.content, previewText, status: q(win, "[data-rt-status]").textContent });
  }
  action(win, "cancel-edit").click();
  q(win, '[data-rt-tab="backtest"]').click();
  assert.strictEqual(RT.getState().activeTab, "backtest");
  setField(win, "backtest.title", "红利低波轮动策略");
  setField(win, "backtest.source", "内部研究记录");
  setField(win, "backtest.asOf", "2026-12-31");
  setField(win, "backtest.method", "月末收盘净值，已扣交易成本");
  setField(win, "backtest.equity", "日期, 净值\n2026-01-02, 1.0000\n2026-01-30, 1.0120\n2026-02-27, 0.9980\n");
  setField(win, "backtest.benchmark", "1.0000, 1.0050, 1.0010");
  setField(win, "backtest.rf", "0.02");
  setField(win, "backtest.periods", "252");
  setField(win, "backtest.fees", "0.0003");
  setField(win, "backtest.slippage", "0.0005");
  setField(win, "backtest.oos", "2026-06-30");
  setField(win, "backtest.outOfSample", "是");
  setField(win, "backtest.note", "历史回测不代表未来收益");
  const btPreview = q(win, '[data-rt-preview="backtest"]').textContent;
  action(win, "backtest.insert").click();
  let blocks = blockReport(win, RT, editor);
  const btBlock = blocks[blocks.length - 1];
  assert.strictEqual(btBlock.kind, "backtest");
  assert.strictEqual(btBlock.content, btPreview.replace(/^~~~backtest\n/, "").replace(/\n~~~$/, ""));
  action(win, "cancel-edit").click();
  q(win, '[data-rt-tab="review"]').click();
  setField(win, "review.title", "2026 年一季度社融前瞻");
  setField(win, "review.published", "2026-01-02");
  setField(win, "review.reviewDate", "2026-06-30");
  setField(win, "review.assumptions", "假设：财政前置发力，一季度社融同比回升");
  setField(win, "review.judgement", "判断：10 年期国债收益率上行至 2.1% 附近");
  setField(win, "review.indicators", "社融存量同比、10 年期国债收益率、票据利率");
  setField(win, "review.outcome", "实际：社融同比回升，但 10 年期国债收益率下行至 1.85%");
  setField(win, "review.verdict", "部分对");
  setField(win, "review.note", "方向判断正确，利率判断错误");
  const rvPreview = q(win, '[data-rt-preview="review"]').textContent;
  action(win, "review.insert").click();
  blocks = blockReport(win, RT, editor);
  const rvBlock = blocks[blocks.length - 1];
  assert.strictEqual(rvBlock.kind, "review");
  assert.strictEqual(rvBlock.content, rvPreview.replace(/^~~~review\n/, "").replace(/\n~~~$/, ""));
  action(win, "cancel-edit").click();
  q(win, '[data-rt-tab="snapshot"]').click();
  setField(win, "snapshot.source", "中国人民银行、国家统计局");
  setField(win, "snapshot.period", "2015-01 至 2026-12");
  setField(win, "snapshot.asOf", "2026-12-31");
  setField(win, "snapshot.rows", "144");
  setField(win, "snapshot.revisions", "2026-06-30 | 修订 2026-01 社融存量同比\n2026-12-31 | 补充 2026-12 数据");
  setField(win, "snapshot.note", "月度频率；社融存量同比为期末值");
  const snPreview = q(win, '[data-rt-preview="snapshot"]').textContent;
  action(win, "snapshot.insert").click();
  blocks = blockReport(win, RT, editor);
  const snBlock = blocks[blocks.length - 1];
  assert.strictEqual(snBlock.kind, "snapshot");
  assert.strictEqual(snBlock.content, snPreview.replace(/^~~~snapshot\n/, "").replace(/\n~~~$/, ""));
    const countBefore = RT.parseBlocks(editor.value).length;
    action(win, "snapshot.insert").click();
    assert.strictEqual(RT.parseBlocks(editor.value).length, countBefore, "再次插入应替换而非追加");
    const statusAfterReplace = q(win, "[data-rt-status]").textContent;
    // 清空表单：回测的 out_of_sample 下拉也要复位
    q(win, '[data-rt-tab="backtest"]').click();
    setField(win, "backtest.outOfSample", "是");
    action(win, "backtest.clear").click();
    const cleared = {
      outOfSample: field(win, "backtest.outOfSample").value,
      equity: field(win, "backtest.equity").value,
      preview: q(win, '[data-rt-preview="backtest"]').textContent
    };
    return {
      launcher: { text: launcher.textContent, parentClass: launcher.parentNode.className, tag: launcher.tagName },
      dialog: { tag: dialog.tagName, className: dialog.className, open: dialog.open },
      tabs, initialPreview, autoSeries, autoPreview, labelValue, valueSelected,
      inserted, blocks: blockReport(win, RT, editor), editorValue: editor.value, status: q(win, "[data-rt-status]").textContent,
      statusAfterReplace, state: RT.getState(), fetchCalls, cleared
    };
  });

scenario("dom_edit_chart", async () => {
  const win = makeWindow();
  const { editor } = setup(win);
  const oldBlock = "~~~chart\ntitle: 旧标题\nunit: 点\ntype: line\nseries: 沪深300\n2026-12-29, 4000\n2026-12-30, 4010\n~~~";
  editor.value = "前言\n\n" + oldBlock + "\n\n后记\n";
  editor.selectionStart = editor.selectionEnd = editor.value.indexOf("2026-12-30");
  const RT = freshModule(win);
  q(win, "[data-research-tool]").click();
  const dialog = q(win, "dialog.research-tool");
  assert.strictEqual(dialog.open, true);
  const stateAfterOpen = RT.getState();
  assert.strictEqual(stateAfterOpen.activeTab, "chart");
  assert(stateAfterOpen.editing && stateAfterOpen.editing.kind === "chart", "应识别光标处的 chart 块");
  const fieldsBefore = {
    title: field(win, "chart.title").value, type: field(win, "chart.type").value, unit: field(win, "chart.unit").value,
    series: field(win, "chart.series").value, data: field(win, "chart.data").value,
    labelCol: field(win, "chart.labelCol").value,
    valueCols: field(win, "chart.valueCols").options.filter((o) => o.selected).map((o) => o.value),
    editingText: q(win, "[data-rt-editing-text]").textContent, editBarHidden: q(win, ".rt-editbar").hidden
  };
  setField(win, "chart.title", "新标题");
  const preview = q(win, '[data-rt-preview="chart"]').textContent;
  action(win, "chart.insert").click();
  const statusAfterInsert = q(win, "[data-rt-status]").textContent;
  const after = editor.value;
  const blocks = blockReport(win, RT, editor);
  assert.strictEqual(blocks.length, 1, "替换后仍应只有一个块");
  assert.strictEqual(blocks[0].content, preview.replace(/^~~~chart\n/, "").replace(/\n~~~$/, ""));
  assert(after.startsWith("前言\n\n~~~chart\ntitle: 新标题\n"), "前文保留且标题已更新");
  assert(after.endsWith("\n\n后记\n"), "后文保留");
  assert.strictEqual(after.indexOf("旧标题"), -1);
  action(win, "chart.insert").click();
  assert.strictEqual(RT.parseBlocks(editor.value).length, 1);
  action(win, "close").click();
  assert.strictEqual(dialog.open, false);
  q(win, "[data-research-tool]").click();
  assert.strictEqual(RT.getState().editing.kind, "chart");
  return { fieldsBefore, after, blocks: blockReport(win, RT, editor), state: RT.getState(), status: q(win, "[data-rt-status]").textContent, statusAfterInsert, preview };
});

scenario("dom_edit_others", async () => {
  const win = makeWindow();
  const { editor } = setup(win);
  const bt = "~~~backtest\ntitle: 旧回测\nequity:\n2026-01-02, 1.0000\n2026-01-30, 1.0120\nperiods: 252\n~~~";
  const rv = "~~~review\ntitle: 旧复盘\npublished: 2026-01-02\nassumptions: 旧假设\nverdict: 对\n~~~";
  const sn = "~~~snapshot\nsource: 旧来源\nperiod: 2025-01 至 2025-12\nrows: 12\nrevision: 2026-01-01 | 初版\n~~~";
  editor.value = "开头\n\n" + bt + "\n\n中间\n\n" + rv + "\n\n" + sn + "\n结尾\n";
  const RT = freshModule(win);
  const launcher = q(win, "[data-research-tool]");
  const dialog = q(win, "dialog.research-tool");
  const results = {};
  const openAt = (marker) => {
    editor.selectionStart = editor.selectionEnd = editor.value.indexOf(marker);
    launcher.click();
    assert.strictEqual(dialog.open, true);
  };
  openAt("1.0120");
  assert.strictEqual(RT.getState().activeTab, "backtest");
  results.backtest = { title: field(win, "backtest.title").value, periods: field(win, "backtest.periods").value, equity: field(win, "backtest.equity").value, activeTab: RT.getState().activeTab };
  setField(win, "backtest.title", "新回测");
  action(win, "backtest.insert").click();
  results.backtest.after = blockReport(win, RT, editor).map((b) => ({ kind: b.kind, content: b.content }));
  action(win, "close").click();
  openAt("旧假设");
  assert.strictEqual(RT.getState().activeTab, "review");
  results.review = { title: field(win, "review.title").value, published: field(win, "review.published").value, verdict: field(win, "review.verdict").value, assumptions: field(win, "review.assumptions").value };
  setField(win, "review.verdict", "部分对");
  action(win, "review.insert").click();
  action(win, "close").click();
  openAt("rows: 12");
  assert.strictEqual(RT.getState().activeTab, "snapshot");
  results.snapshot = { source: field(win, "snapshot.source").value, rows: field(win, "snapshot.rows").value, revisions: field(win, "snapshot.revisions").value, asOf: field(win, "snapshot.asOf").value };
  setField(win, "snapshot.rows", "13");
  action(win, "snapshot.insert").click();
  action(win, "close").click();
  const finalValue = editor.value;
  const blocks = blockReport(win, RT, editor);
  assert.strictEqual(blocks.length, 3, "三块各替换一次，不应多出块");
  assert(finalValue.startsWith("开头\n\n~~~backtest\ntitle: 新回测\n"));
  assert(finalValue.indexOf("中间") !== -1 && finalValue.endsWith("\n结尾\n"));
  assert(finalValue.indexOf("旧回测") === -1, "回测标题应已替换");
  assert(finalValue.indexOf("旧假设") !== -1, "复盘只改了 verdict，assumptions 应原样保留");
  assert(finalValue.indexOf("verdict: 部分对") !== -1 && finalValue.indexOf("rows: 13") !== -1);
  return { results, finalValue, blocks, state: RT.getState() };
});

scenario("dom_library", async () => {
  const win = makeWindow();
  const { editor } = setup(win);
  const calls = [];
  const snapshots = [
    { id: "csi300-daily-v1", name: "csi300-daily", version: 1, label: "v1", hash: "a".repeat(64), source: "中证指数有限公司", collected_at: "2026-12-30", period: "2026-12", note: "旧版", saved_at: "2026-12-30T08:00:00Z", row_count: 2, columns: ["date", "close"], revision: { base_version: null, added: 2, removed: 0, changed: 0, rows_before: 0, rows_after: 2, summary: "首个版本：共 2 行（全部为新增）" }, path: "research/snapshots/csi300-daily/v1.json", size: 40 },
    { id: "csi300-daily-v2", name: "csi300-daily", version: 2, label: "v2", hash: "b".repeat(64), source: "中证指数有限公司", collected_at: "2026-12-31", period: "2026-12", note: "新版", saved_at: "2026-12-31T08:00:00Z", row_count: 3, columns: ["date", "close"], revision: { base_version: 1, added: 1, removed: 0, changed: 0, rows_before: 2, rows_after: 3, summary: "v2 较 v1：新增 1 行；行数 2 → 3" }, path: "research/snapshots/csi300-daily/v2.json", size: 60 }
  ];
  win.fetch = async function (url, init) {
    const body = JSON.parse(init.body);
    calls.push({ url, method: init.method, headers: init.headers, body });
    let payload;
    if (body.op === "list") payload = { ok: true, snapshots: snapshots.slice() };
    else if (body.op === "save") {
      const snap = { id: body.payload.name + "-v1", name: body.payload.name, version: 1, label: "v1", hash: "c".repeat(64), source: body.payload.source, collected_at: body.payload.collected_at, period: body.payload.period, note: body.payload.note, saved_at: "2027-01-02T00:00:00Z", row_count: 2, columns: ["date", "close"], revision: { base_version: null, added: 2, removed: 0, changed: 0, rows_before: 0, rows_after: 2, summary: "首个版本：共 2 行（全部为新增）" }, path: "research/snapshots/" + body.payload.name + "/v1.json", size: 48 };
      snapshots.push(snap);
      payload = { ok: true, snapshot: snap };
    } else if (body.op === "compare") {
      payload = { ok: true, compare: { name: body.name, v1: body.v1, v2: body.v2, added: 1, removed: 0, changed: 0, rows_before: 2, rows_after: 3, summary: "v2 较 v1：新增 1 行；行数 2 → 3", identical: false, added_rows: [{ key: "2026-12-31", cells: ["2026-12-31", "4012.00"] }], removed_rows: [], changed_rows: [] } };
    } else if (body.op === "export") {
      payload = { ok: true, export: { filename: body.name + "-v" + body.version + "." + (body.format === "markdown" ? "md" : body.format), content: "date, close\n2026-12-30, 4011.07\n", format: body.format, media_type: "text/csv; charset=utf-8" } };
    } else payload = { ok: false, error: "未知 op" };
    return { ok: true, status: 200, text: async () => JSON.stringify(payload) };
  };
  const RT = freshModule(win);
  q(win, "[data-research-tool]").click();
  q(win, '[data-rt-tab="library"]').click();
  await settle();
  const notice1 = q(win, "[data-rt-library-note]").textContent;
  const listBefore = qa(win, "[data-rt-snap]").map((el) => el.textContent);
  assert.strictEqual(listBefore.length, 2, "应列出 2 个版本");
  snapItem(win, "csi300-daily", 2).click();
  const selectedText = q(win, "[data-rt-selected]").textContent;
  const compareA = field(win, "library.compareA").value;
  const compareB = field(win, "library.compareB").value;
  assert.strictEqual(compareA, "1", "默认基准版本应为上一版");
  assert.strictEqual(compareB, "2");
  action(win, "library.compare").click();
  await settle();
  const compareOutput = q(win, "[data-rt-library-output]").textContent;
  setField(win, "library.exportFormat", "markdown");
  action(win, "library.export").click();
  await settle();
  const exportOutput = q(win, "[data-rt-library-output]").textContent;
  setField(win, "library.name", "csi500-daily");
  setField(win, "library.source", "中证指数有限公司");
  setField(win, "library.collectedAt", "2026-12-31");
  setField(win, "library.period", "2026-12");
  setField(win, "library.note", "仅作研究记录");
  setField(win, "library.data", "date, close\n2026-12-30, 4990.00\n2026-12-31, 5000.00\n");
  action(win, "library.save").click();
  await settle();
  const statusAfterSave = q(win, "[data-rt-status]").textContent;
  const listAfter = qa(win, "[data-rt-snap]").map((el) => el.textContent);
  const selectedAfterSave = q(win, "[data-rt-selected]").textContent;
  q(win, '[data-rt-tab="chart"]').click();
  setField(win, "chart.data", CSV);
  q(win, '[data-rt-tab="library"]').click();
  await settle();
  action(win, "library.pull").click();
  const pulled = field(win, "library.data").value;
  snapItem(win, "csi300-daily", 2).click();
  action(win, "library.fillSnapshot").click();
  const snapshotForm = { source: field(win, "snapshot.source").value, period: field(win, "snapshot.period").value, asOf: field(win, "snapshot.asOf").value, rows: field(win, "snapshot.rows").value, revisions: field(win, "snapshot.revisions").value, note: field(win, "snapshot.note").value, activeTab: RT.getState().activeTab };
  const preview = q(win, '[data-rt-preview="snapshot"]').textContent;
  action(win, "snapshot.insert").click();
  const blocks = blockReport(win, RT, editor);
  return { calls, notice1, listBefore, selectedText, compareA, compareB, compareOutput, exportOutput, statusAfterSave, listAfter, selectedAfterSave, pulled, snapshotForm, preview, blocks, state: RT.getState() };
});

scenario("dom_library_missing", async () => {
  const win = makeWindow();
  const { editor } = setup(win);
  let calls = 0;
  win.fetch = async function () { calls += 1; return { ok: false, status: 404, text: async () => JSON.stringify({ error: "管理接口不存在" }) }; };
  const RT = freshModule(win);
  q(win, "[data-research-tool]").click();
  q(win, '[data-rt-tab="library"]').click();
  await settle();
  const notice = q(win, "[data-rt-library-note]").textContent;
  const state1 = RT.getState();
  setField(win, "library.name", "csi300-daily");
  setField(win, "library.data", "date, close\n2026-12-30, 4011.07\n2026-12-31, 4012.00\n");
  action(win, "library.save").click();
  await settle();
  const statusAfterSave = q(win, "[data-rt-status]").textContent;
  q(win, '[data-rt-tab="chart"]').click();
  setField(win, "chart.title", "离线仍可用");
  setField(win, "chart.data", CSV);
  action(win, "chart.insert").click();
  const blocks = blockReport(win, RT, editor);
  return { notice, state1, statusAfterSave, blocks, calls, status: q(win, "[data-rt-status]").textContent };
});

scenario("dom_file", async () => {
  const win = makeWindow();
  const { editor } = setup(win);
  let fetchCalls = 0;
  win.fetch = async () => { fetchCalls += 1; throw new Error("不应联网"); };
  const RT = freshModule(win);
  q(win, "[data-research-tool]").click();
  const file = field(win, "chart.file");
  file.files = [{ name: "csi300.csv", size: 64, text: "date, close\n2026-12-30, 4011.07\n2026-12-31, 4012.00\n" }];
  fire(file, "change");
  const dataValue = field(win, "chart.data").value;
  const statusAfterRead = q(win, "[data-rt-status]").textContent;
  const series = field(win, "chart.series").value;
  action(win, "chart.insert").click();
  const blocks = blockReport(win, RT, editor);
  return { dataValue, statusAfterRead, series, blocks, fetchCalls, status: q(win, "[data-rt-status]").textContent };
});

scenario("dom_bridge", async () => {
  const win = makeWindow();
  const { editor } = setup(win);
  const bridgeCalls = [];
  const toasts = [];
  win.Studio = {
    insertBlock: function (text) {
      bridgeCalls.push(text);
      const start = editor.selectionStart, end = editor.selectionEnd, value = editor.value;
      const leading = start > 0 && value.charAt(start - 1) !== "\n" ? "\n" : "";
      const trailing = value.charAt(end) === "\n" ? "" : "\n";
      editor.setRangeText(leading + text + trailing, start, end, "end");
      fire(editor, "input");
    },
    toast: function (title, msg, kind) { toasts.push([title, msg, kind]); }
  };
  const apiCalls = [];
  win.Studio.api = async function (path, options) {
    apiCalls.push({ path: path, options: options });
    return { ok: true, snapshots: [] };
  };
  const RT = freshModule(win);
  q(win, "[data-research-tool]").click();
  setField(win, "chart.title", "走桥插入");
  setField(win, "chart.data", CSV);
  action(win, "chart.insert").click();
  const afterFirst = { blocks: blockReport(win, RT, editor), bridgeCalls: bridgeCalls.length, toasts: toasts.slice(), editing: RT.getState().editing };
  assert.strictEqual(bridgeCalls.length, 1, "追加时应优先调用 window.Studio.insertBlock");
  assert.strictEqual(afterFirst.blocks.length, 1);
  setField(win, "chart.title", "替换后的标题");
  action(win, "chart.insert").click();
  const afterSecond = { blocks: blockReport(win, RT, editor), bridgeCalls: bridgeCalls.length, editorValue: editor.value };
    assert.strictEqual(afterSecond.blocks.length, 1);
    assert.strictEqual(bridgeCalls.length, 1, "替换原块不应再次追加");
    assert(afterSecond.editorValue.indexOf("替换后的标题") !== -1);
    // 有 window.Studio.api 时，快照库应走桥而不是自带的 window.fetch。
    q(win, '[data-rt-tab="library"]').click();
    await settle();
    const libraryViaBridge = {
      apiCalls: apiCalls.slice(),
      notice: q(win, "[data-rt-library-note]").textContent,
      listText: q(win, "[data-rt-snap-list]").textContent
    };
    assert.strictEqual(apiCalls.length, 1, "有 window.Studio.api 时应走桥，而不是 window.fetch");
    assert.strictEqual(apiCalls[0].path, "/api/manage/research");
    assert.strictEqual(apiCalls[0].options.method, "POST");
    assert.deepStrictEqual(apiCalls[0].options.body, { op: "list" });
    return { afterFirst, afterSecond, toasts, libraryViaBridge };
  });

scenario("dom_no_toolbar", async () => {
  const win = makeWindow();
  const RT = freshModule(win);
  const st = RT.getState();
  assert.strictEqual(st.mounted, false);
  assert.strictEqual(q(win, "dialog.research-tool"), null);
  assert.strictEqual(q(win, "[data-research-tool]"), null);
  const spec = RT.chartSpec({ data: CSV, labelCol: "0", valueCols: ["1"] });
  return { state: st, spec, hasDialog: !!q(win, "dialog.research-tool") };
});

(async () => {
  const report = { scenarios: {} };
  for (const name of Object.keys(scenarios)) {
    try {
      report.scenarios[name] = { ok: true, data: await scenarios[name]() };
    } catch (error) {
      report.scenarios[name] = { ok: false, error: String((error && error.stack) || error) };
    }
  }
  process.stdout.write(JSON.stringify(report));
})().catch((error) => { process.stderr.write(String((error && error.stack) || error)); process.exit(1); });
'''


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------


def find_node() -> str | None:
    """找到可用的 Node：NODE 环境变量 → 本机已知路径 → PATH。"""

    candidates: list[str] = []
    env = os.environ.get("NODE")
    if env:
        candidates.append(env)
    candidates.append(
        r"C:\Users\q1778\AppData\Roaming\fnm\node-versions\v24.24.0\installation\node.exe"
    )
    which = shutil.which("node")
    if which:
        candidates.append(which)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def block_content(text: str) -> str:
    """把 JS 生成的完整块文本（~~~kind … ~~~）拆成 charts.py / research.py 需要的规格正文。"""

    lines = text.split("\n")
    assert lines and lines[0].startswith("~~~"), lines[:1]
    assert lines[-1] == "~~~", lines[-1:]
    return "\n".join(lines[1:-1])


def block_type(text: str) -> str:
    return text.split("\n", 1)[0].strip().lstrip("~").strip()


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 测试
# ---------------------------------------------------------------------------


class ResearchUiTests(unittest.TestCase):
    """真实运行 Node harness，并用 Python 渲染引擎验证 JS 生成的块。"""

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.tmp = Path(tempfile.mkdtemp(prefix="edward-research-ui-"))
        cls.addClassCleanup(remove_tree, cls.tmp)
        cls.node = find_node()
        cls.report: dict | None = None
        cls.returncode: int | None = None
        cls.raw_stdout = ""
        cls.raw_stderr = ""
        if not RESEARCH_JS.is_file():
            raise unittest.SkipTest("studio/research.js 不存在")
        if not cls.node:
            raise unittest.SkipTest("找不到 Node.js（可用 NODE 环境变量指定），跳过前端冒烟测试")
        harness = cls.tmp / "harness.cjs"
        harness.write_text(HARNESS_SOURCE, encoding="utf-8")
        env = dict(os.environ)
        env.pop("NODE_OPTIONS", None)
        completed = subprocess.run(
            [cls.node, str(harness), str(REPO_ROOT)],
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            env=env,
        )
        cls.returncode = completed.returncode
        cls.raw_stdout = completed.stdout or ""
        cls.raw_stderr = completed.stderr or ""
        if cls.returncode == 0:
            try:
                cls.report = json.loads(cls.raw_stdout)
            except json.JSONDecodeError:
                cls.report = None

    # ---- 基础设施 ----

    def scenario(self, name: str) -> dict:
        self.assertEqual(
            self.returncode,
            0,
            f"Node harness 退出码 {self.returncode}\nSTDOUT:\n{self.raw_stdout[:1500]}\nSTDERR:\n{self.raw_stderr[:4000]}",
        )
        self.assertIsNotNone(self.report, f"harness 输出不是 JSON：{self.raw_stdout[:600]}")
        scenarios = self.report["scenarios"]
        self.assertIn(name, scenarios, f"缺少场景 {name}；已有：{list(scenarios)}")
        item = scenarios[name]
        self.assertTrue(item["ok"], f"场景 {name} 失败：\n{item.get('error', '')}")
        return item["data"]

    def assertChinese(self, text: str) -> None:
        self.assertTrue(CJK_RE.search(text), f"应包含中文提示：{text!r}")

    # ---- 语法 / 运行 ----

    def test_node_syntax_check(self) -> None:
        node = self.node or find_node()
        if not node:
            self.skipTest("找不到 Node.js")
        completed = subprocess.run(
            [node, "--check", str(RESEARCH_JS)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr or completed.stdout)

    def test_harness_exit_code(self) -> None:
        self.assertEqual(
            self.returncode,
            0,
            f"Node harness 失败\nSTDOUT:\n{self.raw_stdout[:1500]}\nSTDERR:\n{self.raw_stderr[:4000]}",
        )
        self.assertIsNotNone(self.report)

    # ---- 纯函数：四类块文本与 charts.py / research.py 兼容 ----

    def test_pure_export_surface(self) -> None:
        data = self.scenario("pure")
        exported = set(data["exported"])
        for name in (
            "parseCsv", "parseBlocks", "blockAt", "parseBlockFields", "fillFormFromBlock",
            "chartSpec", "backtestSpec", "reviewSpec", "snapshotSpec", "specFromForm",
            "slugError", "buildSnapshotPayload", "init", "open", "close", "getState",
        ):
            self.assertIn(name, exported, f"window.ResearchTool 缺少 {name}")
        info = data["blocksInfo"]
        self.assertEqual([item["kind"] for item in info], ["chart", "review", "snapshot"])
        self.assertEqual([item["terminated"] for item in info], [True, True, False])
        self.assertEqual(info[0]["firstLine"], "title: 真块")
        self.assertLess(info[0]["end"], info[1]["start"])
        self.assertLess(info[1]["end"], info[2]["start"])
        csv = data["csv"]
        self.assertEqual(csv["header"], ["date", "close"])
        self.assertEqual(csv["rows"], [["2026-12-30", "1"], ["2026-12-31", "2"]])
        self.assertEqual(csv["width"], 2)

    def test_chart_specs_render_in_python(self) -> None:
        data = self.scenario("pure")
        specs = data["specs"]
        self.assertEqual(set(specs), set(charts.CHART_TYPES))
        for kind in charts.CHART_TYPES:
            with self.subTest(type=kind):
                block = specs[kind]
                self.assertTrue(block.startswith("~~~chart\n"))
                self.assertTrue(block.endswith("\n~~~"))
                body = block_content(block)
                parsed = charts.parse(body)
                self.assertEqual(parsed["type"], kind)
                self.assertEqual(len(parsed["labels"]), 3)
                html = charts.render(body)
                self.assertIn('<figure class="chart-figure">', html)
                self.assertIn("<svg", html)
                self.assertIn("</figure>", html)
                if kind == "candlestick":
                    self.assertEqual(len(parsed["candles"]), 3)
                    first = parsed["candles"][0]
                    self.assertEqual((first["open"], first["high"], first["low"], first["close"]), (4000, 4020, 3990, 4002.31))
                    self.assertNotIn("series:", body)
                    self.assertIn("日期, 开, 高, 低, 收", data["roundTrips"]["chartCandle"]["data"])
                else:
                    # 单序列且未填「序列名」时不写 series:；双轴必写 series: 与 right:。
                    if kind == "dual":
                        self.assertIn("series:", body)
                        self.assertEqual(len(parsed["series"]), 2)
                    else:
                        self.assertEqual(len(parsed["series"]), 1)
                        self.assertNotIn("series:", body)
                if kind == "dual":
                    self.assertEqual([s["name"] for s in parsed["series"]], ["沪深300", "成交额"])
                    self.assertEqual([s["axis"] for s in parsed["series"]], ["left", "right"])
                    self.assertEqual(parsed["unit_right"], "手")
                    self.assertEqual(parsed["series"][0]["values"][0], 4002.31)
                    self.assertEqual(parsed["series"][1]["values"][0], 135000.0)
                    self.assertIn("chart-legend", html)
                if kind in ("equity", "drawdown"):
                    self.assertEqual(parsed["series"][0]["values"], [4002.31, 4011.07, 4012.0])
                    if kind == "drawdown":
                        self.assertIn("drawdown", parsed["series"][0])
                if kind == "volume":
                    self.assertEqual(parsed["series"][0]["values"], [4002.31, 4011.07, 4012.0])

    def test_auto_series_names(self) -> None:
        data = self.scenario("pure")
        body = block_content(data["autoMulti"])
        self.assertIn("series: close, volume", body)
        self.assertNotIn("right:", body)
        parsed = charts.parse(body)
        self.assertEqual([s["name"] for s in parsed["series"]], ["close", "volume"])
        self.assertEqual([s["axis"] for s in parsed["series"]], ["left", "right"])
        charts.render(body)

    def test_backtest_review_snapshot_render_in_python(self) -> None:
        data = self.scenario("pure")
        backtest = data["backtest"]
        self.assertEqual(block_type(backtest), "backtest")
        html = research.backtest_report(block_content(backtest))
        self.assertIn('class="backtest-report"', html)
        for metric in ("total_return", "annual_return", "annual_volatility", "max_drawdown", "sharpe", "benchmark_return", "excess_return", "beta"):
            self.assertIn(f'data-metric="{metric}"', html)
        self.assertIn("红利低波轮动策略", html)
        self.assertIn("2026-06-30", html)
        self.assertIn("0.03%", html)  # fees
        self.assertIn("0.05%", html)  # slippage
        self.assertNotIn("未提供基准数据", html)
        self.assertIn("data-metric=\"total_return\" data-value=\"-0.002\"", html)  # 0.998/1.000 - 1

        inline_html = research.backtest_report(block_content(data["backtestInline"]))
        self.assertIn("未提供基准数据", inline_html)
        self.assertIn('data-metric="total_return" data-value="0.21"', inline_html)

        review = data["review"]
        self.assertEqual(block_type(review), "review")
        review_html = research.review_block(block_content(review))
        self.assertIn('class="review-card"', review_html)
        self.assertIn("2026 年一季度社融前瞻", review_html)
        self.assertIn("verdict-partial", review_html)
        self.assertIn("部分对", review_html)
        self.assertIn("<time", review_html)
        self.assertIn("2026-06-30", review_html)

        snapshot = data["snapshot"]
        self.assertEqual(block_type(snapshot), "snapshot")
        snapshot_html = research.snapshot_block(block_content(snapshot))
        self.assertIn('class="data-snapshot"', snapshot_html)
        self.assertIn("中国人民银行、国家统计局", snapshot_html)
        self.assertIn("2015-01 至 2026-12", snapshot_html)
        self.assertIn("144", snapshot_html)
        self.assertIn("修订 2026-01 社融存量同比", snapshot_html)
        self.assertIn("补充 2026-12 数据", snapshot_html)
        self.assertEqual(snapshot_html.count("snapshot-revision\""), 2)

    def test_round_trip_fill_from_block(self) -> None:
        data = self.scenario("pure")
        rt = data["roundTrips"]
        specs = data["specs"]
        self.assertEqual(rt["chartDual"]["type"], "dual")
        self.assertEqual(rt["chartDual"]["series"], "沪深300, 成交额")
        self.assertEqual(rt["chartDual"]["right"], "成交额")
        self.assertEqual(rt["chartDual"]["labelCol"], 0)
        self.assertEqual(rt["chartDual"]["valueCols"], [1, 2])
        self.assertTrue(rt["chartDual"]["data"].startswith("标签, 沪深300, 成交额\n"))
        self.assertEqual(rt["chartDual"]["regenerated"], specs["dual"])

        self.assertEqual(rt["chartCandle"]["type"], "candlestick")
        self.assertEqual((rt["chartCandle"]["openCol"], rt["chartCandle"]["closeCol"]), (1, 4))
        self.assertTrue(rt["chartCandle"]["data"].startswith("日期, 开, 高, 低, 收\n"))
        self.assertEqual(rt["chartCandle"]["regenerated"], specs["candlestick"])

        self.assertEqual(rt["chartAxis"]["right"], "A")
        self.assertIn("right: A", rt["chartAxis"]["regenerated"])
        self.assertIn("series: A, B", rt["chartAxis"]["regenerated"])
        charts.render(block_content(rt["chartAxis"]["regenerated"]))

        self.assertEqual(rt["backtest"]["title"], "红利低波轮动策略")
        self.assertTrue(rt["backtest"]["equity"].startswith("日期, 净值\n2026-01-02, 1.0000\n"))
        self.assertEqual(rt["backtest"]["benchmark"], "1.0000, 1.0050, 1.0010")
        self.assertEqual((rt["backtest"]["rf"], rt["backtest"]["periods"]), ("0.02", "252"))
        self.assertEqual(rt["backtest"]["outOfSample"], "是")
        self.assertEqual(rt["backtest"]["regenerated"], data["backtest"])
        self.assertEqual(rt["backtestInline"]["equity"], "1.00, 1.05, 1.21")
        self.assertEqual(rt["backtestInline"]["regenerated"], data["backtestInline"])

        self.assertEqual(rt["review"]["title"], "2026 年一季度社融前瞻")
        self.assertEqual(rt["review"]["reviewDate"], "2026-06-30")
        self.assertEqual(rt["review"]["verdict"], "部分对")
        self.assertEqual(rt["review"]["regenerated"], data["review"])

        self.assertEqual(rt["snapshot"]["source"], "中国人民银行、国家统计局")
        self.assertEqual(rt["snapshot"]["revisions"], "2026-06-30 | 修订 2026-01 社融存量同比\n2026-12-31 | 补充 2026-12 数据")
        self.assertEqual(rt["snapshot"]["rows"], "144")
        self.assertEqual(rt["snapshot"]["regenerated"], data["snapshot"])
        self.assertEqual(data["parsedWhole"]["kind"], "review")

    def test_validation_errors_are_chinese(self) -> None:
        data = self.scenario("pure")
        errors = data["errors"]
        expected = {
            "onlyHeader": "至少需要两行",
            "oneRow": "至少需要两行",
            "noValueCol": "数值列",
            "nonNumeric": "不是数字",
            "thousands": "不是数字",
            "equityZero": "净值必须大于 0",
            "volumeNeg": "成交量不能为负",
            "dualOneSeries": "双轴",
            "dualBadRight": "右轴序列",
            "dualAllRight": "左轴",
            "seriesMismatch": "序列名",
            "candleFewCols": "5 列",
            "candleHigh": "最高价",
            "candleLow": "最低价",
            "badType": "图表类型",
            "backtestNoEquity": "equity",
            "backtestOnePoint": "至少需要两个",
            "backtestNonPositive": "必须大于 0",
            "backtestBadPeriods": "periods",
            "backtestBadRf": "rf",
            "backtestUnsorted": "乱序或重复",
            "backtestBadOos": "oos",
            "reviewEmpty": "内容为空",
            "snapshotEmpty": "内容为空",
        }
        self.assertEqual(set(errors), set(expected))
        for key, fragment in expected.items():
            with self.subTest(case=key):
                self.assertTrue(errors[key], f"{key} 应该报错")
                self.assertChinese(errors[key])
                self.assertIn(fragment, errors[key])

    def test_slug_and_payload_helpers(self) -> None:
        data = self.scenario("pure")
        slug = data["slug"]
        self.assertEqual(slug["ok"], "")
        self.assertEqual(slug["underscore"], "")
        for key in ("empty", "upper", "chinese", "slash", "reserved", "tooLong"):
            with self.subTest(case=key):
                self.assertTrue(slug[key], f"{key} 应被拒绝")
                self.assertChinese(slug[key])
        self.assertEqual(
            data["payload"],
            {
                "name": "csi300-daily",
                "source": "中证",
                "collected_at": "2026-12-31",
                "period": "2026",
                "data": "date, close\n2026-12-30, 1\n",
                "note": "备注",
            },
        )

    # ---- DOM：工具栏 / 对话框 / 插入 ----

    def test_dom_toolbar_dialog_and_insert_all_blocks(self) -> None:
        data = self.scenario("dom_chart")
        self.assertEqual(data["launcher"], {"text": "研究工具", "parentClass": "writing-tools", "tag": "BUTTON"})
        self.assertEqual(data["dialog"], {"tag": "DIALOG", "className": "research-tool", "open": True})
        self.assertEqual(data["tabs"], ["图表", "回测", "复盘", "快照", "数据快照库"])
        self.assertEqual(data["fetchCalls"], 0, "前四个标签页不应发起任何网络请求")
        self.assertIn("无法生成", data["initialPreview"])
        self.assertIn("还没有数据", data["initialPreview"])
        self.assertEqual(data["autoSeries"], "close", "选一列时序列名自动取列名")
        self.assertEqual(data["labelValue"], "0")
        self.assertEqual(data["valueSelected"], ["1"])
        self.assertIn("series: close", data["autoPreview"])
        self.assertIn("~~~chart", data["autoPreview"])

        expected_order = ["line", "bar", "area", "equity", "drawdown", "volume", "candlestick", "dual"]
        inserted = data["inserted"]
        self.assertEqual([item["type"] for item in inserted], expected_order)
        for item in inserted:
            with self.subTest(type=item["type"]):
                block = item["content"]
                self.assertEqual(block_type(item["previewText"]), "chart")
                self.assertTrue(item["previewText"].startswith("~~~chart\n"))
                self.assertEqual(item["previewText"], "~~~chart\n" + block + "\n~~~")
                self.assertIn("已插入 ~~~chart 块", item["status"])
                body = block_content(item["previewText"])
                parsed = charts.parse(body)
                self.assertEqual(parsed["type"], item["type"])
                html = charts.render(body)
                self.assertIn('class="chart-figure"', html)
                self.assertIn("数据截至 2026-12-31", html)
                self.assertIn("中证指数有限公司", html)
                if item["type"] == "dual":
                    self.assertIn("series: 沪深300, 成交额", body)
                    self.assertIn("right: 成交额", body)
                    self.assertIn("unit_right: 手", body)
                    self.assertEqual([s["axis"] for s in parsed["series"]], ["left", "right"])
                    self.assertIn("右轴单位：手", html)
                elif item["type"] == "candlestick":
                    self.assertIn("type: candlestick", body)
                    self.assertNotIn("series:", body)
                    self.assertNotIn("right:", body)
                    self.assertEqual(len(parsed["candles"]), 3)
                    self.assertEqual(parsed["candles"][1]["high"], 4030)
                    self.assertIn("chart-candle", html)
                else:
                    self.assertIn("series: 沪深300", body)
                    self.assertIn("type: " + item["type"], body)

        blocks = data["blocks"]
        self.assertEqual([b["kind"] for b in blocks], ["chart"] * 8 + ["backtest", "review", "snapshot"])
        self.assertEqual(len(blocks), 11)
        # 每个块在编辑器里的偏移与实际文本一致、按顺序排列、互不重叠，且块之间只有换行。
        editor_value = data["editorValue"]
        previous_end = 0
        for block in blocks:
            self.assertGreaterEqual(block["start"], previous_end)
            self.assertEqual(editor_value[block["start"]:block["end"]], block["text"])
            self.assertEqual(block["text"], editor_value[block["start"]:block["end"]])
            self.assertTrue(block["terminated"])
            previous_end = block["end"]
        self.assertEqual(editor_value[previous_end:].strip(), "", "最后一个块之后只应有换行")
        for gap in ("".join(editor_value[a["end"]:b["start"]] for a, b in zip(blocks, blocks[1:]))):
            self.assertEqual(gap, "\n", "块之间只应有换行，不应插入其它文字")

        # 回测块
        backtest = blocks[8]
        self.assertEqual(backtest["kind"], "backtest")
        bt_html = research.backtest_report(backtest["content"])
        self.assertIn("红利低波轮动策略", bt_html)
        self.assertIn('data-metric="sharpe"', bt_html)
        self.assertIn('data-metric="benchmark_return"', bt_html)
        self.assertIn("2026-06-30", bt_html)
        self.assertIn("0.03%", bt_html)
        self.assertIn("0.05%", bt_html)
        self.assertIn("历史回测不代表未来收益", bt_html)
        self.assertIn("月末收盘净值，已扣交易成本", bt_html)

        # 复盘块
        review = blocks[9]
        self.assertEqual(review["kind"], "review")
        rv_html = research.review_block(review["content"])
        self.assertIn("2026 年一季度社融前瞻", rv_html)
        self.assertIn("verdict-partial", rv_html)
        self.assertIn("2026-06-30", rv_html)

        # 快照块
        snapshot = blocks[10]
        self.assertEqual(snapshot["kind"], "snapshot")
        sn_html = research.snapshot_block(snapshot["content"])
        self.assertIn("中国人民银行、国家统计局", sn_html)
        self.assertIn("144", sn_html)
        self.assertEqual(sn_html.count('class="snapshot-revision"'), 2)

        self.assertEqual(data["state"]["activeTab"], "backtest", "最后一次切到了回测页做清空检查")
        self.assertEqual(data["state"]["editing"]["kind"], "snapshot")
        self.assertIn("已替换原 ~~~snapshot 块", data["statusAfterReplace"])
        self.assertIn("已清空「回测」表单", data["status"])
        self.assertEqual(data["state"]["snapshotCount"], 0)
        cleared = data["cleared"]
        self.assertEqual(cleared["outOfSample"], "", "清空表单时 out_of_sample 下拉也应复位")
        self.assertEqual(cleared["equity"], "")
        self.assertIn("无法生成", cleared["preview"])
        self.assertIn("equity", cleared["preview"])

    def test_dom_edit_existing_chart_replaces_in_place(self) -> None:
        data = self.scenario("dom_edit_chart")
        before = data["fieldsBefore"]
        self.assertEqual(before["title"], "旧标题")
        self.assertEqual(before["type"], "line")
        self.assertEqual(before["unit"], "点")
        self.assertEqual(before["series"], "沪深300")
        self.assertEqual(before["data"], "标签, 沪深300\n2026-12-29, 4000\n2026-12-30, 4010")
        self.assertEqual(before["labelCol"], "0")
        self.assertEqual(before["valueCols"], ["1"])
        self.assertIn("正在编辑光标处的 ~~~chart 块", before["editingText"])
        self.assertFalse(before["editBarHidden"])

        self.assertEqual(len(data["blocks"]), 1)
        block = data["blocks"][0]
        self.assertEqual(block["kind"], "chart")
        self.assertEqual(block["content"], block_content(data["preview"]))
        self.assertTrue(data["after"].startswith("前言\n\n~~~chart\ntitle: 新标题\nunit: 点\ntype: line\nseries: 沪深300\n"))
        self.assertTrue(data["after"].endswith("\n\n后记\n"))
        self.assertNotIn("旧标题", data["after"])
        parsed = charts.parse(block["content"])
        self.assertEqual(parsed["title"], "新标题")
        self.assertEqual(parsed["series"][0]["name"], "沪深300")
        self.assertEqual(parsed["series"][0]["values"], [4000.0, 4010.0])
        self.assertIn("新标题", charts.render(block["content"]))
        self.assertEqual(data["state"]["editing"]["kind"], "chart")
        self.assertIn("已替换原 ~~~chart 块", data["statusAfterInsert"])
        self.assertIn("已读取光标处的 ~~~chart 块", data["status"], "关闭再打开后应重新识别光标处的块")

    def test_dom_edit_backtest_review_snapshot_replaces_in_place(self) -> None:
        data = self.scenario("dom_edit_others")
        results = data["results"]
        self.assertEqual(results["backtest"]["title"], "旧回测")
        self.assertEqual(results["backtest"]["periods"], "252")
        self.assertEqual(results["backtest"]["equity"], "日期, 净值\n2026-01-02, 1.0000\n2026-01-30, 1.0120")
        self.assertEqual(results["backtest"]["activeTab"], "backtest")
        self.assertEqual(results["backtest"]["after"][0]["kind"], "backtest")
        self.assertIn("title: 新回测", results["backtest"]["after"][0]["content"])
        self.assertEqual(results["review"]["title"], "旧复盘")
        self.assertEqual(results["review"]["published"], "2026-01-02")
        self.assertEqual(results["review"]["verdict"], "对")
        self.assertEqual(results["review"]["assumptions"], "旧假设")
        self.assertEqual(results["snapshot"]["source"], "旧来源")
        self.assertEqual(results["snapshot"]["rows"], "12")
        self.assertEqual(results["snapshot"]["revisions"], "2026-01-01 | 初版")

        final_value = data["finalValue"]
        self.assertTrue(final_value.startswith("开头\n\n~~~backtest\ntitle: 新回测\n"))
        self.assertIn("\n\n中间\n\n", final_value)
        self.assertTrue(final_value.endswith("\n结尾\n"))
        self.assertNotIn("旧回测", final_value)
        self.assertIn("旧假设", final_value, "复盘只改了 verdict，assumptions 应原样保留")
        self.assertIn("verdict: 部分对", final_value)
        self.assertIn("rows: 13", final_value)

        blocks = data["blocks"]
        self.assertEqual([b["kind"] for b in blocks], ["backtest", "review", "snapshot"])
        bt_html = research.backtest_report(blocks[0]["content"])
        self.assertIn("新回测", bt_html)
        self.assertNotIn("旧回测", bt_html)
        rv_html = research.review_block(blocks[1]["content"])
        self.assertIn("部分对", rv_html)
        sn_html = research.snapshot_block(blocks[2]["content"])
        self.assertIn("旧来源", sn_html)
        self.assertIn("13", sn_html)
        self.assertIsNone(data["state"]["editing"], "关闭对话框后应清空编辑状态")

    # ---- DOM：数据快照库 ----

    def test_dom_library_protocol(self) -> None:
        data = self.scenario("dom_library")
        calls = data["calls"]
        self.assertGreaterEqual(len(calls), 5)
        for call in calls:
            self.assertEqual(call["url"], "/api/manage/research")
            self.assertEqual(call["method"], "POST")
            self.assertEqual(call["headers"]["Content-Type"], "application/json")
            self.assertEqual(call["headers"]["Accept"], "application/json")
            self.assertIsInstance(call["body"], dict)

        list_calls = [c for c in calls if c["body"]["op"] == "list"]
        self.assertGreaterEqual(len(list_calls), 3, "打开快照库、保存后、再次切回都应刷新列表")
        for call in list_calls:
            self.assertEqual(call["body"], {"op": "list"})
        compare_calls = [c for c in calls if c["body"]["op"] == "compare"]
        self.assertEqual(compare_calls[0]["body"], {"op": "compare", "name": "csi300-daily", "v1": 1, "v2": 2})
        export_calls = [c for c in calls if c["body"]["op"] == "export"]
        self.assertEqual(
            export_calls[0]["body"],
            {"op": "export", "name": "csi300-daily", "version": 2, "format": "markdown"},
        )
        save_calls = [c for c in calls if c["body"]["op"] == "save"]
        self.assertEqual(len(save_calls), 1)
        self.assertEqual(
            save_calls[0]["body"],
            {
                "op": "save",
                "payload": {
                    "name": "csi500-daily",
                    "source": "中证指数有限公司",
                    "collected_at": "2026-12-31",
                    "period": "2026-12",
                    "data": "date, close\n2026-12-30, 4990.00\n2026-12-31, 5000.00\n",
                    "note": "仅作研究记录",
                },
            },
        )

        self.assertIn("共 2 个版本", data["notice1"])
        self.assertIn("research/snapshots/<名称>/vN.json", data["notice1"])
        self.assertEqual(len(data["listBefore"]), 2)
        self.assertIn("csi300-daily · v1", data["listBefore"][0])
        self.assertIn("csi300-daily · v2", data["listBefore"][1])
        self.assertIn("v2 较 v1：新增 1 行；行数 2 → 3", data["listBefore"][1])
        self.assertIn("已选：csi300-daily · v2", data["selectedText"])
        self.assertEqual((data["compareA"], data["compareB"]), ("1", "2"))
        self.assertIn("对比 csi300-daily：v1 → v2", data["compareOutput"])
        self.assertIn("摘要：v2 较 v1：新增 1 行；行数 2 → 3", data["compareOutput"])
        self.assertIn("新增 1 行、删除 0 行、修改 0 行；行数 2 → 3", data["compareOutput"])
        self.assertIn("+ 2026-12-31：2026-12-31, 4012.00", data["compareOutput"])
        self.assertTrue(data["exportOutput"].startswith("导出文件：csi300-daily-v2.md\n\n"))
        self.assertIn("date, close\n2026-12-30, 4011.07\n", data["exportOutput"])

        self.assertIn("已保存快照 csi500-daily v1", data["statusAfterSave"])
        self.assertEqual(len(data["listAfter"]), 3)
        self.assertTrue(any("csi500-daily · v1" in text for text in data["listAfter"]))
        self.assertIn("已选：csi500-daily · v1", data["selectedAfterSave"])
        self.assertEqual(data["pulled"], "date, close, volume\n2026-12-29, 4002.31, 135000\n2026-12-30, 4011.07, 128000\n2026-12-31, 4012.00, 140000\n")

        form = data["snapshotForm"]
        self.assertEqual(form["source"], "中证指数有限公司")
        self.assertEqual(form["period"], "2026-12")
        self.assertEqual(form["asOf"], "2026-12-31")
        self.assertEqual(form["rows"], "3")
        self.assertEqual(form["revisions"], "2026-12-31 | v2 较 v1：新增 1 行；行数 2 → 3")
        self.assertEqual(form["note"], "新版")
        self.assertEqual(form["activeTab"], "snapshot")
        self.assertEqual(
            data["preview"],
            "~~~snapshot\nsource: 中证指数有限公司\nperiod: 2026-12\nas_of: 2026-12-31\nrows: 3\n"
            "revision: 2026-12-31 | v2 较 v1：新增 1 行；行数 2 → 3\nnote: 新版\n~~~",
        )
        blocks = data["blocks"]
        self.assertEqual([b["kind"] for b in blocks], ["snapshot"])
        sn_html = research.snapshot_block(blocks[0]["content"])
        self.assertIn("中证指数有限公司", sn_html)
        self.assertIn(">3<", sn_html)
        self.assertEqual(data["state"]["selected"], {"name": "csi300-daily", "version": 2})
        self.assertTrue(data["state"]["libraryAvailable"])
        self.assertEqual(data["state"]["snapshotCount"], 3)

    def test_dom_library_missing_api_degrades_gracefully(self) -> None:
        data = self.scenario("dom_library_missing")
        self.assertIn("尚未接入研究快照接口", data["notice"])
        self.assertIn("图表、回测、复盘与快照块仍可正常插入", data["notice"])
        self.assertFalse(data["state1"]["libraryAvailable"])
        self.assertIn("保存快照失败", data["statusAfterSave"])
        self.assertIn("尚未接入研究快照接口", data["statusAfterSave"])
        self.assertEqual(data["calls"], 2)
        self.assertEqual([b["kind"] for b in data["blocks"]], ["chart"])
        body = data["blocks"][0]["content"]
        self.assertIn("title: 离线仍可用", body)
        charts.render(body)
        self.assertIn("已插入 ~~~chart 块", data["status"])

    def test_dom_file_reader_never_uploads(self) -> None:
        data = self.scenario("dom_file")
        self.assertEqual(data["dataValue"], "date, close\n2026-12-30, 4011.07\n2026-12-31, 4012.00\n")
        self.assertIn("已读取本机文件「csi300.csv」", data["statusAfterRead"])
        self.assertIn("2 行数据", data["statusAfterRead"])
        self.assertIn("未上传", data["statusAfterRead"])
        self.assertEqual(data["series"], "close")
        self.assertEqual(data["fetchCalls"], 0, "读取本机文件不应发起任何网络请求")
        self.assertEqual([b["kind"] for b in data["blocks"]], ["chart"])
        parsed = charts.parse(data["blocks"][0]["content"])
        self.assertEqual(parsed["labels"], ["2026-12-30", "2026-12-31"])
        self.assertEqual(parsed["series"][0]["values"], [4011.07, 4012.0])
        charts.render(data["blocks"][0]["content"])

    def test_optional_studio_bridge_is_preferred(self) -> None:
        data = self.scenario("dom_bridge")
        first = data["afterFirst"]
        self.assertEqual(first["bridgeCalls"], 1, "追加时应优先调用 window.Studio.insertBlock")
        self.assertEqual(len(first["blocks"]), 1)
        self.assertEqual(first["blocks"][0]["kind"], "chart")
        self.assertIn("title: 走桥插入", first["blocks"][0]["content"])
        self.assertEqual(first["editing"]["kind"], "chart")
        self.assertEqual(data["toasts"][0][0], "研究工具")
        self.assertEqual(data["toasts"][0][2], "success")
        second = data["afterSecond"]
        self.assertEqual(second["bridgeCalls"], 1, "替换原块不应再次追加")
        self.assertEqual(len(second["blocks"]), 1)
        self.assertIn("title: 替换后的标题", second["blocks"][0]["content"])
        self.assertNotIn("走桥插入", second["editorValue"])
        charts.render(second["blocks"][0]["content"])
        self.assertEqual(len(data["toasts"]), 2)
        via_bridge = data["libraryViaBridge"]
        self.assertEqual(len(via_bridge["apiCalls"]), 1)
        self.assertEqual(via_bridge["apiCalls"][0]["path"], "/api/manage/research")
        self.assertEqual(via_bridge["apiCalls"][0]["options"], {"method": "POST", "body": {"op": "list"}})
        self.assertIn("共 0 个版本", via_bridge["notice"])
        self.assertIn("还没有快照", via_bridge["listText"])

    def test_no_toolbar_means_no_mount(self) -> None:
        data = self.scenario("dom_no_toolbar")
        self.assertFalse(data["state"]["mounted"])
        self.assertEqual(data["state"]["initError"], "")
        self.assertFalse(data["hasDialog"])
        self.assertTrue(data["spec"].startswith("~~~chart\n"))
        parsed = charts.parse(block_content(data["spec"]))
        self.assertEqual(parsed["type"], "line")
        charts.render(block_content(data["spec"]))

    # ---- 静态检查：安全与样式契约 ----

    def test_js_source_safety(self) -> None:
        source = read_text(RESEARCH_JS)
        self.assertIn("textContent", source)
        self.assertIn("addEventListener", source)
        self.assertIn("FileReader", source)
        self.assertIn("/api/manage/research", source)
        for pattern, label in (
            (r"\.innerHTML\s*=", "innerHTML 赋值"),
            (r"\.outerHTML\s*=", "outerHTML 赋值"),
            (r"insertAdjacentHTML", "insertAdjacentHTML"),
            (r"document\.write", "document.write"),
            (r"\beval\s*\(", "eval("),
            (r"new\s+Function\s*\(", "new Function"),
            (r"XMLHttpRequest", "XMLHttpRequest"),
            (r"sendBeacon", "sendBeacon"),
            (r"localStorage", "localStorage"),
            (r"https?://", "外部 URL"),
        ):
            with self.subTest(pattern=label):
                self.assertIsNone(re.search(pattern, source), f"research.js 不应出现 {label}")
        # 允许的接口只有本机相对路径：研究快照库与 V4.2 的只读图表预览。
        urls = set(re.findall(r'"(/[A-Za-z0-9_./-]+)"', source))
        self.assertEqual(
            {u for u in urls if u.startswith("/api/")},
            {"/api/manage/research", "/api/manage/chart-preview"},
        )
        # 用户文本只能通过 textContent / value / setAttribute 写入。
        self.assertNotIn("document.cookie", source)
        self.assertNotIn("window.open", source)

    def test_css_contract(self) -> None:
        css = read_text(RESEARCH_CSS)
        self.assertTrue(css.strip())
        self.assertIn("dialog.research-tool", css)
        self.assertIn("dialog.research-tool::backdrop", css)
        self.assertIn(".writing-tools button.rt-launch", css)
        for variable in ("--surface", "--ink", "--line", "--accent", "--serif", "--sans", "--mono"):
            self.assertIn(f"var({variable})", css, f"应复用 Studio 变量 {variable}")
        self.assertIn('[data-theme="dark"] dialog.research-tool', css)
        self.assertIn("@media (max-width: 480px)", css)
        self.assertIn("@media (max-width: 560px)", css)
        self.assertIn("@media (max-width: 760px)", css)
        self.assertIn("calc(100vw - 12px)", css)
        self.assertIn("width: min(940px, calc(100vw - 24px))", css)
        self.assertIn("grid-template-columns: minmax(0, 1fr)", css)
        self.assertIn("overflow-wrap: anywhere", css)
        self.assertIn("dialog.research-tool [hidden]", css)
        self.assertIn("overflow-x: hidden", css)
        # 不加载外部资源。
        for pattern in (r"@import", r"url\(", r"https?://"):
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, css), f"research.css 不应出现 {pattern}")
        # 390px 宽度下：对话框宽度为视口宽度减 12px；各网格在 ≤560px 收成单列。
        narrow = css[css.index("@media (max-width: 560px)"):]
        self.assertIn("grid-template-columns: minmax(0, 1fr)", narrow)
        phone = css[css.index("@media (max-width: 480px)"):]
        self.assertIn("width: calc(100vw - 12px)", phone)
        self.assertIn("max-width: calc(100vw - 12px)", phone)
        self.assertIn(".rt-tabs", phone)
        self.assertIn(".rt-grid", narrow)


if __name__ == "__main__":
    unittest.main()
