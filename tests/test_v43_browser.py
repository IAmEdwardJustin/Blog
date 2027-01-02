"""V4.3 browser acceptance (optional: skipped when Edge / Node are unavailable).

Two local-only checks:

* Real interactive sample: import the author's private Glade HTML into a
  temporary base, serve its processed preview with the Studio CSP/sandbox
  headers, and drive it with headless Edge over CDP.  Verifies real playback,
  score-following, the real loop submit button, the cadenza jump, sandbox
  storage denial and that no external network request is made.  The source file
  is read-only and its SHA-256 is checked before/after; nothing is copied into
  the repository.
* Studio creation hub: copy the repository to a temporary directory, start a
  throwaway local Studio on a free port, open the hub in headless Edge and
  check the seven tabs, no console errors, 390px no overflow and Escape/focus
  return.

The tests never touch the real Studio state, the production site or cloud
services.  They are intentionally skipped on machines without Edge/Node.
"""

from __future__ import annotations

import hashlib
import http.server
import json
import mimetypes
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from tests.support import REPO_ROOT, remove_tree

EDGE_CANDIDATES = (
    os.environ.get("EDGE_BIN", ""),
    shutil.which("msedge") or "",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)
NODE_CANDIDATES = (
    os.environ.get("NODE", ""),
    shutil.which("node") or "",
    os.path.expandvars(r"%APPDATA%\fnm\node-versions\v24.24.0\installation\node.exe"),
)
GLADE_SOURCE = Path(
    r"C:/Users/q1778/OneDrive/文档/ChatGPT/古典乐/The Glade 林间空地/超技华彩版/The Glade 超技华彩版.html"
)
GLADE_SHA256 = "ff0aa4ea82f5c5e09039e68320e9cf4fb79765accf5e0182927d3cfa8ceaef77"


def _first_existing(candidates) -> str:
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return ""


EDGE_BIN = _first_existing(EDGE_CANDIDATES)
NODE_BIN = _first_existing(NODE_CANDIDATES)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


GLADE_DRIVER = r"""
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
const [edge, url] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const profile = mkdtempSync(path.join(tmpdir(), "v43-glade-edge-"));
const child = spawn(edge, [
  "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  "--disable-extensions", "--hide-scrollbars", "--autoplay-policy=no-user-gesture-required",
  "--mute-audio", `--user-data-dir=${profile}`, "--remote-debugging-port=0", "about:blank",
], { stdio: "ignore" });
const out = { ok: false, errors: [], requests: [], checks: {} };
let ws;
try {
  const portFile = path.join(profile, "DevToolsActivePort");
  let port = "";
  for (let i = 0; i < 250 && !port; i++) {
    if (existsSync(portFile)) {
      const lines = readFileSync(portFile, "utf8").split(/\r?\n/);
      if (lines[0]) port = lines[0].trim();
    }
    if (!port) await sleep(100);
  }
  if (!port) throw new Error("DevToolsActivePort missing");
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const target = targets.find((x) => x.type === "page");
  if (!target) throw new Error("no page target");
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error("ws failed")); });
  let seq = 0; const pending = new Map(); const waiters = [];
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const p = pending.get(msg.id); pending.delete(msg.id);
      if (msg.error) p.reject(new Error(msg.error.message)); else p.resolve(msg.result);
      return;
    }
    if (msg.method === "Runtime.exceptionThrown") {
      const d = msg.params.exceptionDetails || {};
      out.errors.push((d.exception && d.exception.description) || d.text || "exception");
    }
    if (msg.method === "Network.requestWillBeSent") out.requests.push(msg.params.request.url);
    for (let i = waiters.length - 1; i >= 0; i--) {
      if (waiters[i].method === msg.method) { waiters[i].resolve(msg.params); waiters.splice(i, 1); }
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq; pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  const waitFor = (method, timeout = 45000) => new Promise((resolve, reject) => {
    const w = { method, resolve }; waiters.push(w);
    setTimeout(() => { const i = waiters.indexOf(w); if (i >= 0) { waiters.splice(i, 1); reject(new Error(`timeout ${method}`)); } }, timeout);
  });
  const evaluate = async (expression) => {
    const res = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (res.exceptionDetails) throw new Error("eval: " + JSON.stringify(res.exceptionDetails.exception || res.exceptionDetails));
    return res.result.value;
  };
  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  const loaded = waitFor("Page.loadEventFired");
  await send("Page.navigate", { url });
  await loaded;
  await sleep(1800);
  out.checks.initial = await evaluate(`(() => {
    const a = document.querySelector('#sound');
    return { title: document.title, readyState: a ? a.readyState : -1, duration: a ? a.duration : -1,
      paused: a ? a.paused : null, playBtn: !!document.querySelector('#play'),
      mode: (document.querySelector('#mode') || {}).textContent || '', staff: !!document.querySelector('#staff'),
      storage: (() => { try { localStorage.getItem('x'); return 'allowed'; } catch (e) { return e.name; } })(),
      cookie: (() => { try { return document.cookie; } catch (e) { return e.name; } })() };
  })()`);
  await evaluate(`document.querySelector('#play').click()`);
  await sleep(2500);
  out.checks.playing = await evaluate(`(() => { const a = document.querySelector('#sound'); return { paused: a.paused, currentTime: a.currentTime, title: (document.querySelector('#title') || {}).textContent || '', bar: (document.querySelector('#bar') || {}).textContent || '' }; })()`);
  // Score-following: seek to 60s and let paint/seek update the current bar/title.
  await evaluate(`(() => { const a=document.querySelector('#sound'); a.currentTime=60; a.dispatchEvent(new Event('seeked')); })()`);
  await sleep(700);
  out.checks.scoreFollow = await evaluate(`(() => { const a=document.querySelector('#sound'); return { currentTime: a.currentTime, bar: (document.querySelector('#bar') || {}).textContent || '', title: (document.querySelector('#title') || {}).textContent || '', paused: a.paused }; })()`);
  // Real loop button: open dialog, fill 1-4, click the real submit button.
  await evaluate(`(() => { document.querySelector('#cycle').click(); document.querySelector('#start').value='1'; document.querySelector('#stop').value='4'; document.querySelector('#rangeForm button[type=submit]').click(); })()`);
  await sleep(400);
  out.checks.loopSetup = await evaluate(`(() => { let rep=null; try{rep=repeat}catch(e){}; return { repeat: rep, dialogOpen: document.querySelector('#repeatDlg').open, label: (document.querySelector('#cycleLabel') || {}).textContent || '', end: startBar(5) }; })()`);
  await evaluate(`(() => { const a=document.querySelector('#sound'); a.currentTime = startBar(5) - 0.35; })()`);
  await sleep(2200);
  out.checks.looped = await evaluate(`(() => { const a=document.querySelector('#sound'); let rep=null; try{rep=repeat}catch(e){}; return { currentTime: a.currentTime, paused: a.paused, repeat: rep, bar: (document.querySelector('#bar') || {}).textContent || '', title: (document.querySelector('#title') || {}).textContent || '' }; })()`);
  await evaluate(`document.querySelector('#hearCad').click()`);
  await sleep(900);
  out.checks.cadenza = await evaluate(`(() => { const a=document.querySelector('#sound'); let target=null; try{target=startBar(173)}catch(e){}; return { currentTime: a.currentTime, target, title: (document.querySelector('#title') || {}).textContent || '', eng: (document.querySelector('#engTitle') || {}).textContent || '', paused: a.paused }; })()`);
  out.ok = out.errors.length === 0;
  out.externalRequests = [...new Set(out.requests.filter((u) => !u.startsWith("http://127.0.0.1") && !u.startsWith("blob:") && !u.startsWith("data:")))];
} catch (e) {
  out.errors.push(String((e && e.stack) || e));
} finally {
  try { ws && ws.close(); } catch {}
  try { child.kill(); } catch {}
}
console.log(JSON.stringify(out));
"""

STUDIO_DRIVER = r"""
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
const [edge, url] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const profile = mkdtempSync(path.join(tmpdir(), "v43-studio-edge-"));
const child = spawn(edge, [
  "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
  "--disable-extensions", "--hide-scrollbars", "--mute-audio",
  `--user-data-dir=${profile}`, "--remote-debugging-port=0", "about:blank",
], { stdio: "ignore" });
const out = { ok: false, errors: [], requests: [], checks: {} };
let ws;
try {
  const portFile = path.join(profile, "DevToolsActivePort");
  let port = "";
  for (let i = 0; i < 250 && !port; i++) {
    if (existsSync(portFile)) {
      const lines = readFileSync(portFile, "utf8").split(/\r?\n/);
      if (lines[0]) port = lines[0].trim();
    }
    if (!port) await sleep(100);
  }
  if (!port) throw new Error("DevToolsActivePort missing");
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const target = targets.find((x) => x.type === "page");
  if (!target) throw new Error("no page target");
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error("ws failed")); });
  let seq = 0; const pending = new Map(); const waiters = [];
  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      const p = pending.get(msg.id); pending.delete(msg.id);
      if (msg.error) p.reject(new Error(msg.error.message)); else p.resolve(msg.result);
      return;
    }
    if (msg.method === "Runtime.exceptionThrown") {
      const d = msg.params.exceptionDetails || {};
      out.errors.push((d.exception && d.exception.description) || d.text || "exception");
    }
    if (msg.method === "Network.requestWillBeSent") out.requests.push(msg.params.request.url);
    for (let i = waiters.length - 1; i >= 0; i--) {
      if (waiters[i].method === msg.method) { waiters[i].resolve(msg.params); waiters.splice(i, 1); }
    }
  };
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq; pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  const waitFor = (method, timeout = 45000) => new Promise((resolve, reject) => {
    const w = { method, resolve }; waiters.push(w);
    setTimeout(() => { const i = waiters.indexOf(w); if (i >= 0) { waiters.splice(i, 1); reject(new Error(`timeout ${method}`)); } }, timeout);
  });
  const evaluate = async (expression) => {
    const res = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (res.exceptionDetails) throw new Error("eval: " + JSON.stringify(res.exceptionDetails.exception || res.exceptionDetails));
    return res.result.value;
  };
  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  const loaded = waitFor("Page.loadEventFired");
  await send("Page.navigate", { url });
  await loaded;
  await sleep(1600);
  await evaluate(`document.querySelector('[data-platform-open]').click()`);
  await sleep(1800);
  out.checks.open = await evaluate(`(() => { const hub=document.querySelector('#platform-hub'); const tabs=[...document.querySelectorAll('[data-pf-tab]')].map(b=>b.getAttribute('data-pf-tab')); return { open: !!hub && hub.open, tabs, panels: document.querySelectorAll('[data-pf-panel]').length, title: (document.querySelector('#platform-hub-title')||{}).textContent||'' }; })()`);
  const visited = [];
  for (const id of ["profile", "inbox", "media", "imports", "interactive", "portfolio", "publish"]) {
    await evaluate(`document.querySelector('[data-pf-tab="${id}"]').click()`);
    await sleep(450);
    visited.push(await evaluate(`(() => { const p=document.querySelector('[data-pf-panel="${id}"]'); return { id: "${id}", hidden: p ? p.hidden : null, chars: p ? p.innerText.length : 0 }; })()`));
  }
  out.checks.tabs = visited;
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await sleep(400);
  out.checks.mobile = await evaluate(`(() => ({ docScrollWidth: document.documentElement.scrollWidth, docClientWidth: document.documentElement.clientWidth, open: !!document.querySelector('#platform-hub') && document.querySelector('#platform-hub').open }))()`);
  await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27 });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27, nativeVirtualKeyCode: 27 });
  await sleep(650);
  out.checks.afterEscape = await evaluate(`(() => { const hub=document.querySelector('#platform-hub'), active=document.activeElement; return { open: !!hub && hub.open, focusReturned: !!(active && active.matches && active.matches('[data-platform-open]')) }; })()`);
  out.ok = out.errors.length === 0;
  out.externalRequests = [...new Set(out.requests.filter((u) => !u.startsWith("http://127.0.0.1") && !u.startsWith("blob:") && !u.startsWith("data:")))];
} catch (e) {
  out.errors.push(String((e && e.stack) || e));
} finally {
  try { ws && ws.close(); } catch {}
  try { child.kill(); } catch {}
}
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(EDGE_BIN and NODE_BIN, "本机缺少 Edge 或 Node，跳过可选浏览器验收")
class RealGladeBrowserTests(unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        if not GLADE_SOURCE.is_file():
            self.skipTest("真实交互作品源文件不在本机；已跳过真实 Glade 浏览器验收")
        self.tmp = Path(tempfile.mkdtemp(prefix="v43-browser-"))
        self.addCleanup(remove_tree, self.tmp)
        self.base = self.tmp / "base"
        self.base.mkdir()

    def test_playback_score_follow_loop_cadenza_and_sandbox(self) -> None:
        import interactive

        before = _sha256(GLADE_SOURCE)
        self.assertEqual(before, GLADE_SHA256, "真实 Glade 源文件哈希应与基线一致")
        source = GLADE_SOURCE.read_bytes()
        result = interactive.import_source(
            self.base,
            filename=GLADE_SOURCE.name,
            data=source,
            title="The Glade 林间空地（本地验收）",
            title_en="The Glade (local acceptance)",
            summary="仅本地验收，不公开。",
            summary_en="Local acceptance only.",
            date="2027-01-02",
        )
        wid = result["work"]["id"]
        report = result["report"]
        self.assertTrue(report["ok"], f"预检应通过：{report.get('issues')}")
        self.assertEqual(report["entry"], "index.html")
        self.assertEqual(len(report["assets"]), 12)
        self.assertLessEqual(report["max_file_bytes"], 25 * 1024 * 1024)
        self.assertEqual(_sha256(GLADE_SOURCE), before, "导入不应修改真实源文件")

        csp = (
            "sandbox allow-scripts; default-src 'none'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob: data:; "
            "style-src 'self' 'unsafe-inline' blob: data:; img-src 'self' data: blob:; media-src 'self' data: blob:; "
            "font-src 'self' data: blob:; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; "
            "form-action 'none'; worker-src 'self' blob:; child-src 'none'"
        )
        base = self.base

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                rel = self.path.split("?", 1)[0].lstrip("/") or "index.html"
                try:
                    path = interactive.preview_file(base, wid, rel)
                    data = path.read_bytes()
                except Exception:
                    self.send_error(404)
                    return
                ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                start, end, status = 0, len(data) - 1, 200
                rng = self.headers.get("Range", "")
                if rng.startswith("bytes=") and data:
                    spec = rng[6:].split(",", 1)[0]
                    left, _, right = spec.partition("-")
                    try:
                        if left:
                            start = int(left)
                            end = min(len(data) - 1, int(right)) if right else len(data) - 1
                        elif right:
                            start = max(0, len(data) - int(right))
                            end = len(data) - 1
                    except ValueError:
                        start, end = 0, len(data) - 1
                    if start <= end:
                        status = 206
                chunk = data[start:end + 1]
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("Accept-Ranges", "bytes")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.send_header("Content-Security-Policy", csp)
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(chunk)

            def log_message(self, *args):
                return

        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        driver = self.tmp / "glade_driver.mjs"
        driver.write_text(GLADE_DRIVER, encoding="utf-8")
        env = os.environ.copy()
        env["TEMP"] = str(self.tmp)
        env["TMP"] = str(self.tmp)
        proc = subprocess.run(
            [NODE_BIN, str(driver), EDGE_BIN, f"http://127.0.0.1:{port}/index.html"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, f"浏览器驱动失败：{proc.stderr[-1500:]}")
        try:
            data = json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception:  # noqa: BLE001
            self.fail(f"浏览器输出不是 JSON：{proc.stdout[-1500:]} {proc.stderr[-1000:]}")
        self.assertTrue(data.get("ok"), f"浏览器脚本报错：{data.get('errors')}")
        checks = data["checks"]
        initial, playing = checks["initial"], checks["playing"]
        self.assertGreater(initial["duration"], 470, "音频时长应约 477 秒")
        self.assertEqual(initial["mode"], "跟谱")
        self.assertTrue(initial["staff"], "跟谱谱面应存在")
        self.assertEqual(initial["storage"], "SecurityError", "沙箱内 localStorage 必须不可用")
        self.assertEqual(initial["cookie"], "SecurityError", "沙箱内 document.cookie 必须不可用")
        self.assertFalse(playing["paused"], "点击播放后音频应处于播放状态")
        self.assertGreater(playing["currentTime"], 1.0, "播放后 currentTime 应前进")
        follow = checks["scoreFollow"]
        self.assertGreater(follow["bar"], "1", "跳到 60 秒后当前小节应跟随变化")
        loop = checks["loopSetup"]
        self.assertEqual(loop["repeat"], [1, 4], "真实点击循环提交按钮应设置 1–4 小节循环")
        self.assertFalse(loop["dialogOpen"], "循环提交后对话框应关闭")
        looped = checks["looped"]
        self.assertEqual(looped["repeat"], [1, 4], "循环设置应保持")
        self.assertLess(looped["currentTime"], loop["end"], "越过第 5 小节边界后应回绕")
        self.assertEqual(looped["bar"], "1", "回绕后应回到第 1 小节")
        self.assertFalse(looped["paused"], "回绕后应继续播放")
        cad = checks["cadenza"]
        self.assertLess(abs(cad["currentTime"] - cad["target"]), 2.5, "听华彩应跳到第 173 小节附近")
        self.assertIn("华彩", cad["title"], "华彩段落标题应显示")
        self.assertEqual(data.get("externalRequests"), [], "预览不得发起外部网络请求")
        self.assertEqual(_sha256(GLADE_SOURCE), before, "验收后真实源文件哈希必须不变")
        self.assertFalse((REPO_ROOT / "static" / "interactive").exists(), "正式仓库不应出现交互公开目录")
        self.assertNotIn(wid, (REPO_ROOT / "works.json").read_text(encoding="utf-8"), "真实作品不应进入正式 works.json")


@unittest.skipUnless(EDGE_BIN and NODE_BIN, "本机缺少 Edge 或 Node，跳过可选 Studio 浏览器验收")
class StudioHubBrowserTests(unittest.TestCase):
    def test_creation_hub_opens_all_tabs_without_overflow_or_external_requests(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="v43-studio-browser-"))
        self.addCleanup(remove_tree, tmp)
        repo = tmp / "repo"
        shutil.copytree(
            REPO_ROOT,
            repo,
            ignore=shutil.ignore_patterns(
                ".git", ".studio-state", "dist", ".dist-build", ".dist-old", "__pycache__",
                "*.pyc", "tests", ".tmp-*", ".venv", "venv",
            ),
        )
        port = _free_port()
        env = os.environ.copy()
        env["TEMP"] = str(tmp)
        env["TMP"] = str(tmp)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        log_path = tmp / "studio.log"
        log = open(log_path, "wb")
        proc = subprocess.Popen(
            [sys.executable, "-B", "studio.py", "--no-browser", "--port", str(port)],
            cwd=str(repo),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            ready = False
            for _ in range(120):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as response:
                        if response.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.15)
            self.assertTrue(ready, f"临时 Studio 未启动：{log_path.read_text(encoding='utf-8', errors='replace')[-1000:]}")
            driver = tmp / "studio_driver.mjs"
            driver.write_text(STUDIO_DRIVER, encoding="utf-8")
            result = subprocess.run(
                [NODE_BIN, str(driver), EDGE_BIN, f"http://127.0.0.1:{port}/"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                env=env,
            )
            self.assertEqual(result.returncode, 0, f"Studio 浏览器驱动失败：{result.stderr[-1500:]}")
            data = json.loads(result.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), f"Studio 浏览器脚本报错：{data.get('errors')}")
            checks = data["checks"]
            self.assertTrue(checks["open"]["open"], "创作中心应打开")
            self.assertEqual(checks["open"]["title"], "创作中心")
            self.assertEqual(checks["open"]["tabs"], ["profile", "inbox", "media", "imports", "interactive", "portfolio", "publish"])
            self.assertEqual(checks["open"]["panels"], 7)
            for tab in checks["tabs"]:
                with self.subTest(tab=tab["id"]):
                    self.assertFalse(tab["hidden"], f"{tab['id']} 面板应可切换显示")
                    self.assertGreater(tab["chars"], 10, f"{tab['id']} 面板应有内容")
            mobile = checks["mobile"]
            self.assertTrue(mobile["open"], "移动视口下创作中心仍应打开")
            self.assertLessEqual(mobile["docScrollWidth"], mobile["docClientWidth"] + 1, "390px 不应出现横向溢出")
            self.assertFalse(checks["afterEscape"]["open"], "Escape 应关闭创作中心")
            self.assertTrue(checks["afterEscape"]["focusReturned"], "关闭后焦点应归还触发按钮")
            self.assertEqual(data.get("externalRequests"), [], "创作中心不得请求外部资源")
            self.assertEqual(_sha256((REPO_ROOT / "works.json")), _sha256((repo / "works.json")), "临时 Studio 不应改动正式 works.json")
        finally:
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            log.close()


if __name__ == "__main__":
    unittest.main()
