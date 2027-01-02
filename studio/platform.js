/*!
 * Edward's Notes · V4.3 创作中心（Studio 创作平台界面）
 * ---------------------------------------------------------------------------
 * 自包含前端模块：由 studio.html 以 <script src="/studio/platform.js" defer> 引入。
 * 不依赖任何外部资源、不注入用户文本（全部 textContent / createElement）。
 * 通过同源 POST /api/manage/platform 与 platform_api.py 通信；action 名以
 * platform_api.py 为准（dashboard / draft.* / inbox.* / media.* / import.* /
 * interactive.* / work.* / ops.*）。
 *
 * 安全约定：
 *  - 草稿预览 iframe：sandbox="" + srcdoc（不执行脚本）。
 *  - 交互作品预览 iframe：sandbox="allow-scripts"（不授予同源权限）。
 *  - 发布 / 删除 / 恢复 / 回滚 / 取消公开 / 取消排期 等写操作一律先弹出确认层。
 *  - 交互作品公开资源默认全部不勾选；入口 HTML 必须由用户显式勾选后才允许发布。
 *  - 不自动 git commit / push / 部署；不写真实 .studio-state（由本机 Studio 后端负责）。
 */
(function (root) {
  "use strict";

  var API_URL = "/api/manage/platform";
  var BACKUP_URL = "/api/manage/platform/backup/";
  var MEDIA_PREVIEW_URL = "/media-preview/";
  var INTERACTIVE_PREVIEW_URL = "/interactive-preview/";
  var DEFAULT_PUBLIC_LIMIT = 25 * 1024 * 1024;
  var WORD_LIMIT = 8 * 1024 * 1024;
  var IMPORT_LIMIT = 160 * 1024 * 1024;
  var ARCHIVE_LIMIT = 128 * 1024 * 1024;
  var MAX_IMAGE_BATCH = 200;

  var TAB_NAMES = ["profile", "inbox", "media", "imports", "interactive", "portfolio", "publish"];

  var KINDS = [
    { id: "article", label: "文章" },
    { id: "essay", label: "随笔" },
    { id: "literature", label: "文学" },
    { id: "novel", label: "长篇小说" },
    { id: "essays", label: "随笔集" },
    { id: "collection", label: "作品集" },
    { id: "reading", label: "读书笔记" },
    { id: "research", label: "财经研究" },
    { id: "math", label: "数学随笔" },
    { id: "photography", label: "摄影图集" },
    { id: "music", label: "音乐赏析" },
    { id: "interactive", label: "交互作品" },
    { id: "original", label: "原创作品" }
  ];
  var KIND_LABELS = {};
  KINDS.forEach(function (item) { KIND_LABELS[item.id] = item.label; });

  var INBOX_KINDS = [
    { id: "inspiration", label: "灵感" },
    { id: "reference", label: "参考文献" },
    { id: "image", label: "图片" },
    { id: "draft", label: "草稿" }
  ];

  var SCHEDULE_NOTE = "仅在本机 Studio 运行时执行 · 仅本地发布（写 posts/ 或 works.json）· 不推送、不部署 · 关机或退出期间不会执行，下次启动会补发本地发布。";

  /* =====================================================================
   * 纯函数（不触碰 DOM；可在 Node 中单独测试：globalThis.StudioPlatformPure）
   * ===================================================================== */

  function toText(value) {
    return value === null || value === undefined ? "" : String(value);
  }

  function formatBytes(value) {
    var n = Number(value);
    if (!isFinite(n) || n < 0) return "—";
    if (n < 1024) return Math.round(n) + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(n < 10 * 1024 ? 1 : 0) + " KB";
    if (n < 1024 * 1024 * 1024) return (n / 1048576).toFixed(n < 10 * 1048576 ? 2 : 1) + " MB";
    return (n / 1073741824).toFixed(2) + " GB";
  }

  function formatTime(value) {
    if (value === null || value === undefined || value === "") return "";
    var text = String(value);
    if (/^\d{10,13}$/.test(text)) {
      var ms = text.length === 10 ? Number(text) * 1000 : Number(text);
      var date = new Date(ms);
      if (!isNaN(date.getTime())) {
        var pad = function (part) { return part < 10 ? "0" + part : String(part); };
        return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate()) + " " + pad(date.getHours()) + ":" + pad(date.getMinutes());
      }
    }
    return text.replace("T", " ").replace(/\.\d+/, "").replace(/(?:Z|[+-]\d{2}:\d{2})$/, "");
  }

  function parseTags(value) {
    if (Array.isArray(value)) {
      var list = value.map(function (item) { return toText(item).trim(); }).filter(Boolean);
      var seenArray = Object.create(null);
      return list.filter(function (item) { if (seenArray[item]) return false; seenArray[item] = true; return true; });
    }
    var raw = toText(value).split(/[,，、;；\n]+/);
    var seen = Object.create(null);
    var out = [];
    raw.forEach(function (item) {
      var tag = item.trim();
      if (!tag || seen[tag]) return;
      seen[tag] = true;
      out.push(tag);
    });
    return out;
  }

  function parseReferences(text) {
    return toText(text).split(/\r?\n/).map(function (line) { return line.trim(); }).filter(Boolean);
  }

  function referencesToText(value) {
    if (!value) return "";
    if (typeof value === "string") return parseReferences(value).join("\n");
    if (!Array.isArray(value)) return "";
    return value.map(function (item) {
      if (item === null || item === undefined) return "";
      if (typeof item === "string") return item.trim();
      if (typeof item === "object") {
        var parts = [
          item.author || item.authors || item.creator || "",
          item.title || item.name || "",
          item.year || item.date || "",
          item.url || item.link || item.href || "",
          item.note || item.description || item.publisher || ""
        ];
        while (parts.length && !toText(parts[parts.length - 1]).trim()) parts.pop();
        return parts.map(function (part) { return toText(part).trim(); }).join(" | ");
      }
      return toText(item);
    }).filter(Boolean).join("\n");
  }

  function parseDownloads(text) {
    var rows = [];
    toText(text).split(/\r?\n/).forEach(function (line) {
      var raw = line.trim();
      if (!raw) return;
      var index = raw.indexOf("|");
      var label = "";
      var path = raw;
      if (index >= 0) {
        label = raw.slice(0, index).trim();
        path = raw.slice(index + 1).trim();
      }
      if (!path) return;
      rows.push(label ? { label: label, path: path } : { path: path });
    });
    return rows;
  }

  function downloadsToText(value) {
    if (!Array.isArray(value)) return "";
    return value.map(function (item) {
      if (typeof item === "string") return item;
      if (!item || typeof item !== "object") return "";
      var path = toText(item.path || item.url || "");
      var label = toText(item.label || "");
      if (!path) return "";
      return label && label !== path ? label + " | " + path : path;
    }).filter(Boolean).join("\n");
  }

  function safeFilename(name) {
    var text = toText(name).replace(/[\\/:*?"<>|\u0000-\u001f]/g, "_").replace(/^\.+/, "").trim();
    return text || "download";
  }

  function guessMime(filename) {
    var lower = toText(filename).toLowerCase();
    if (/\.json$/.test(lower)) return "application/json;charset=utf-8";
    if (/\.(md|markdown)$/.test(lower)) return "text/markdown;charset=utf-8";
    if (/\.html?$/.test(lower)) return "text/html;charset=utf-8";
    if (/\.zip$/.test(lower)) return "application/zip";
    return "application/octet-stream";
  }

  function normalizeAssetPath(value) {
    return toText(value).replace(/\\/g, "/").replace(/^\.\//, "").replace(/^\/+/, "");
  }

  /**
   * 找到预检报告 assets 中代表入口 HTML 的那一项，返回其原始 path 值
   * （public_assets 必须原样回传 assets[].path，不能自行改写）。
   */
  function entryAssetPath(report, work) {
    var entry = "";
    if (work && work.interactive && work.interactive.entry) entry = toText(work.interactive.entry);
    if (!entry && work && work.entry) entry = toText(work.entry);
    if (!entry && report && report.entry) entry = toText(report.entry);
    entry = normalizeAssetPath(entry) || "index.html";
    var assets = report && Array.isArray(report.assets) ? report.assets : [];
    var i;
    for (i = 0; i < assets.length; i++) {
      var flagged = assets[i] || {};
      if (flagged.is_entry === true || flagged.entry === true) return toText(flagged.path);
    }
    for (i = 0; i < assets.length; i++) {
      var current = assets[i] || {};
      if (normalizeAssetPath(current.path) === entry) return toText(current.path);
    }
    for (i = 0; i < assets.length; i++) {
      var bare = assets[i] || {};
      var normalized = normalizeAssetPath(bare.path);
      if (normalized === "" || normalized === ".") return toText(bare.path);
    }
    var htmls = assets.filter(function (item) {
      var asset = item || {};
      return toText(asset.kind).toLowerCase() === "html" || /\.html?$/i.test(toText(asset.path));
    });
    if (htmls.length === 1) return toText(htmls[0].path);
    return entry;
  }

  /** 资源清单；若报告未列出入口项则补一条入口占位（path 为入口相对路径）。 */
  function effectiveAssets(report, work) {
    var assets = report && Array.isArray(report.assets) ? report.assets.slice() : [];
    var entry = entryAssetPath(report, work);
    var found = assets.some(function (item) { return toText(item && item.path) === entry; });
    if (!found) assets.unshift({ path: entry, kind: "html", size: 0, synthetic: true });
    return assets;
  }

  function isEntryAsset(asset, entryPath) {
    return toText(asset && asset.path) === toText(entryPath);
  }

  /** 根据勾选表收集要公开的 assets[].path（保持报告顺序）。 */
  function selectedAssetPaths(assets, checked) {
    var out = [];
    var seen = Object.create(null);
    (Array.isArray(assets) ? assets : []).forEach(function (asset) {
      var path = toText(asset && asset.path);
      if (checked && checked[path] === true && !seen[path]) {
        seen[path] = true;
        out.push(path);
      }
    });
    return out;
  }

  function mediaPreviewUrl(id, variant) {
    var v = variant === "derivative" ? "derivative" : "original";
    return MEDIA_PREVIEW_URL + encodeURIComponent(toText(id)) + "?variant=" + v;
  }

  function safeEntry(entry) {
    var text = toText(entry).replace(/\\/g, "/").replace(/^\/+/, "");
    var parts = text.split("/").filter(function (part) { return part !== ""; });
    if (!parts.length) return "";
    var out = [];
    for (var i = 0; i < parts.length; i++) {
      var part = parts[i];
      if (part === "." || part === ".." || part.indexOf("\u0000") >= 0) return "";
      out.push(encodeURIComponent(part));
    }
    return out.join("/");
  }

  function interactivePreviewUrl(id, entry) {
    var rel = safeEntry(entry || "index.html");
    if (!rel) return "";
    return INTERACTIVE_PREVIEW_URL + encodeURIComponent(toText(id)) + "/" + rel;
  }

  function backupDownloadUrl(id) {
    return BACKUP_URL + encodeURIComponent(toText(id));
  }

  function kindLabel(kind) {
    var key = toText(kind);
    return KIND_LABELS[key] || key || "未分类";
  }

  function draftId(draft) {
    if (!draft || typeof draft !== "object") return "";
    return toText(draft.id || draft.draft_id || "");
  }

  function draftTitle(draft) {
    if (!draft || typeof draft !== "object") return "未命名草稿";
    return toText(draft.title || draft.title_en || draft.name) || "未命名草稿";
  }

  function workTitle(work) {
    if (!work || typeof work !== "object") return "未命名作品";
    return toText(work.title || work.title_en || work.id) || "未命名作品";
  }

  function draftPayloadFromTemplate(tpl, title) {
    var template = tpl && typeof tpl === "object" ? tpl : {};
    var defaults = template.defaults && typeof template.defaults === "object" ? template.defaults : {};
    var payload = {};
    Object.keys(defaults).forEach(function (key) { payload[key] = defaults[key]; });
    payload.title = title || "未命名草稿";
    payload.kind = template.kind || payload.kind || "article";
    payload.content = template.content !== undefined && template.content !== null ? template.content : "";
    payload.content_en = template.content_en !== undefined && template.content_en !== null ? template.content_en : "";
    if (payload.summary === undefined || payload.summary === null) payload.summary = "";
    if (payload.tags !== undefined && payload.tags !== null && !Array.isArray(payload.tags)) payload.tags = parseTags(payload.tags);
    if (payload.references !== undefined && payload.references !== null && !Array.isArray(payload.references)) payload.references = parseReferences(toText(payload.references));
    payload.source = "studio";
    return payload;
  }

  function normalizeIssue(item) {
    if (item === null || item === undefined) return null;
    if (typeof item === "string") return { level: "info", code: "", message: item };
    if (typeof item !== "object") return { level: "info", code: "", message: toText(item) };
    var level = toText(item.level || item.severity || "info").toLowerCase();
    if (level === "warning") level = "warn";
    if (level === "error" || level === "err" || level === "fatal") level = "error";
    else if (level === "warn") level = "warn";
    else level = "info";
    return {
      level: level,
      code: toText(item.code || item.rule || ""),
      message: toText(item.message || item.msg || item.text || item.detail || item.path || item.code) || "（无说明）"
    };
  }

  function issueList(value) {
    if (!value) return [];
    if (Array.isArray(value)) return value.map(normalizeIssue).filter(Boolean);
    if (typeof value === "string") return [{ level: "info", code: "", message: value }];
    return [];
  }

  function normalizeSummary(summary, issues) {
    var counts = { errors: 0, warnings: 0, infos: 0 };
    (Array.isArray(issues) ? issues : []).forEach(function (issue) {
      var level = issue && issue.level;
      if (level === "error") counts.errors += 1;
      else if (level === "warn" || level === "warning") counts.warnings += 1;
      else counts.infos += 1;
    });
    if (summary && typeof summary === "object") {
      if (summary.errors !== undefined) counts.errors = Number(summary.errors) || 0;
      if (summary.warnings !== undefined) counts.warnings = Number(summary.warnings) || 0;
      if (summary.infos !== undefined) counts.infos = Number(summary.infos) || 0;
    }
    return counts;
  }

  /** 从检查结果里收集问题：优先 issues；否则合并 errors/warnings/infos 数组。 */
  function collectCheckIssues(data) {
    var source = data && typeof data === "object" ? data : {};
    var issues = issueList(source.issues);
    if (issues.length) return issues;
    [["errors", "error"], ["warnings", "warn"], ["infos", "info"], ["warn", "warn"]].forEach(function (pair) {
      var list = Array.isArray(source[pair[0]]) ? source[pair[0]] : [];
      list.forEach(function (item) {
        var normalized = normalizeIssue(item);
        if (normalized) {
          if (pair[1] !== "info" && normalized.level === "info") normalized.level = pair[1];
          issues.push(normalized);
        }
      });
    });
    return issues;
  }

  function makeError(message, status, detail) {
    var error = new Error(message);
    error.status = status || 0;
    error.detail = detail || "";
    return error;
  }

  function errorText(error) {
    if (!error) return "操作失败。";
    var message = error.message ? String(error.message) : String(error);
    var detail = error.detail ? String(error.detail) : "";
    if (detail && detail !== message) message += " · " + detail;
    var status = Number(error.status) || 0;
    if (!status) return message;
    if (message.indexOf("HTTP " + status) >= 0) return message;
    if (status === 413) return "内容过大（HTTP 413）：" + message;
    if (status === 409) return "状态冲突（HTTP 409）：" + message;
    if (status === 400) return "请求有误（HTTP 400）：" + message;
    if (status === 403) return "没有权限（HTTP 403）：" + message;
    if (status === 404) return "找不到内容（HTTP 404）：" + message;
    if (status >= 500) return "本地服务出错（HTTP " + status + "）：" + message;
    return message + "（HTTP " + status + "）";
  }

  function defaultHttpMessage(status) {
    if (status === 413) return "内容过大，服务器拒绝接收。";
    if (status === 409) return "当前状态冲突，操作未执行。";
    if (status === 400) return "请求不被接受。";
    if (status === 403) return "没有权限执行此操作。";
    if (status === 404) return "接口或内容不存在。";
    if (status === 421) return "主机校验失败。";
    if (status >= 500) return "本地服务出错，请查看 Studio 终端输出。";
    return "请求失败。";
  }

  function isMarkdownName(name) {
    return /\.(md|markdown|txt)$/i.test(toText(name));
  }

  function isWordName(name) {
    return /\.docx$/i.test(toText(name));
  }

  function isInteractiveName(name) {
    return /\.(html?|zip)$/i.test(toText(name));
  }

  function isHttpUrl(value) {
    return /^https?:\/\//i.test(toText(value).trim());
  }

  function versionLabel(version) {
    if (!version || typeof version !== "object") return "—";
    if (version.version !== undefined && version.version !== null && version.version !== "") return "v" + toText(version.version);
    return toText(version.id || version.version_id || "—");
  }

  var PURE = {
    formatBytes: formatBytes,
    formatTime: formatTime,
    parseTags: parseTags,
    parseReferences: parseReferences,
    referencesToText: referencesToText,
    parseDownloads: parseDownloads,
    downloadsToText: downloadsToText,
    safeFilename: safeFilename,
    guessMime: guessMime,
    normalizeAssetPath: normalizeAssetPath,
    entryAssetPath: entryAssetPath,
    effectiveAssets: effectiveAssets,
    isEntryAsset: isEntryAsset,
    selectedAssetPaths: selectedAssetPaths,
    mediaPreviewUrl: mediaPreviewUrl,
    interactivePreviewUrl: interactivePreviewUrl,
    backupDownloadUrl: backupDownloadUrl,
    draftPayloadFromTemplate: draftPayloadFromTemplate,
    normalizeIssue: normalizeIssue,
    issueList: issueList,
    normalizeSummary: normalizeSummary,
    collectCheckIssues: collectCheckIssues,
    errorText: errorText,
    isMarkdownName: isMarkdownName,
    isWordName: isWordName,
    isInteractiveName: isInteractiveName,
    isHttpUrl: isHttpUrl,
    kindLabel: kindLabel,
    versionLabel: versionLabel,
    draftId: draftId,
    draftTitle: draftTitle,
    workTitle: workTitle
  };

  // Node 纯函数测试入口（无 document 时不触碰任何 DOM）。
  if (typeof document === "undefined" || typeof window === "undefined" || !document.createElement) {
    if (root) root.StudioPlatformPure = PURE;
    return;
  }

  /* =====================================================================
   * DOM 小工具（全部 createElement / textContent，绝不拼接 HTML 字符串）
   * ===================================================================== */

  function append(parent, child) {
    if (child === null || child === undefined || child === false) return parent;
    if (Array.isArray(child)) {
      child.forEach(function (item) { append(parent, item); });
      return parent;
    }
    if (typeof child === "string" || typeof child === "number") {
      parent.appendChild(document.createTextNode(String(child)));
      return parent;
    }
    parent.appendChild(child);
    return parent;
  }

  /**
   * h("tag", props, ...children)
   * props: class / text（textContent）/ value / checked / disabled / hidden / on:{事件:处理} /
   *        其余键作为 attribute（true → 空字符串）。
   */
  function h(tag, props) {
    var node = document.createElement(tag);
    var options = props || {};
    Object.keys(options).forEach(function (key) {
      var value = options[key];
      if (value === null || value === undefined || value === false) return;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = String(value);
      else if (key === "on") {
        Object.keys(value).forEach(function (name) {
          if (typeof value[name] === "function") node.addEventListener(name, value[name]);
        });
      } else if (key === "dataset") {
        Object.keys(value).forEach(function (name) { node.dataset[name] = value[name]; });
      } else if (key === "value") node.value = value;
      else if (key === "checked" || key === "disabled" || key === "selected" || key === "hidden" || key === "readOnly") node[key] = !!value;
      else if (key === "attrs") {
        Object.keys(value).forEach(function (name) {
          var attr = value[name];
          if (attr === null || attr === undefined || attr === false) return;
          node.setAttribute(name, attr === true ? "" : String(attr));
        });
      } else if (value === true) node.setAttribute(key, "");
      else node.setAttribute(key, String(value));
    });
    for (var i = 2; i < arguments.length; i++) append(node, arguments[i]);
    return node;
  }

  function clear(node) {
    if (!node) return node;
    while (node.firstChild) node.removeChild(node.firstChild);
    return node;
  }

  function textBlock(tag, className, text) {
    return h(tag, { class: className, text: text === null || text === undefined ? "" : String(text) });
  }

  function badge(text, tone, extraClass) {
    return h("span", { class: "pf-badge" + (tone ? " is-" + tone : "") + (extraClass ? " " + extraClass : ""), text: text });
  }

  function openDialog(dialog) {
    if (!dialog) return;
    if (typeof dialog.showModal === "function") {
      if (!dialog.open) {
        try { dialog.showModal(); } catch (error) { dialog.setAttribute("open", ""); }
      }
    } else {
      dialog.setAttribute("open", "");
    }
  }

  function closeDialog(dialog) {
    if (!dialog) return;
    if (typeof dialog.close === "function") {
      if (dialog.open) dialog.close();
    } else {
      dialog.removeAttribute("open");
    }
  }

  /* =====================================================================
   * 状态
   * ===================================================================== */

  var ui = {};
  var hub = null;
  var confirmDlg = null;
  var draftPreviewDlg = null;
  var mediaPreviewDlg = null;
  var toastRegion = null;
  var lastTrigger = null;
  var confirmPending = null;
  var initialized = false;

  var state = {
    activeTab: "profile",
    loaded: {},
    dashboard: null,
    mediaRefs: null,
    templates: null,
    limits: { public_file_bytes: DEFAULT_PUBLIC_LIMIT, import_bytes: IMPORT_LIMIT },
    drafts: [],
    selectedDraftId: "",
    draft: null,
    draftDirty: false,
    draftVersions: [],
    draftCheck: null,
    draftResult: null,
    preview: null,
    inbox: [],
    inboxLoaded: false,
    media: { assets: [], report: {}, references: {}, loaded: false },
    interactive: { works: [], loaded: false, selectedId: "", detail: null, versions: [], releases: [], checked: {}, publishResult: null, preflightError: "" },
    works: { items: [], loaded: false, selectedId: "", detail: null, versions: [], dirty: false },
    publish: { backups: [], schedule: [], loaded: false, checkResult: null, checkTarget: null, backupResult: null, verifyResult: null, exportResult: null },
    checklists: {}
  };

  /* =====================================================================
   * 网络层
   * ===================================================================== */

  // 后端 /api/manage/platform 用非阻塞发布锁串行处理请求；若 UI 并发发起多个请求，
  // 后到的会得到 409「正在同步，请等待本次操作完成」。因此所有平台请求在客户端也排成
  // 一条队列逐个发送，并对「发布锁被占用」的 409 做有限退避重试（业务 409 不重试）。
  var apiChain = Promise.resolve();
  var API_RETRY_DELAY_MS = 420;

  function api(action, payload, options) {
    var run = function () { return apiWithRetry(action, payload, options, 0); };
    var next = apiChain.then(run, run);
    apiChain = next.then(function () { return undefined; }, function () { return undefined; });
    return next;
  }

  function apiWithRetry(action, payload, options, attempt) {
    return apiOnce(action, payload, options).catch(function (error) {
      var locked = !!(error && error.status === 409 && /正在同步|请稍后|请等待|稍后再试/.test(toText(error.message)));
      if (locked && attempt < 5) {
        return new Promise(function (resolve) { window.setTimeout(resolve, API_RETRY_DELAY_MS * (attempt + 1)); }).then(function () {
          return apiWithRetry(action, payload, options, attempt + 1);
        });
      }
      throw error;
    });
  }

  function apiOnce(action, payload, options) {
    var settings = options || {};
    var body = {};
    if (payload && typeof payload === "object") {
      Object.keys(payload).forEach(function (key) { body[key] = payload[key]; });
    }
    body.action = action;
    var init = {
      method: "POST",
      headers: { "Content-Type": "application/json", "Accept": "application/json" },
      credentials: "same-origin",
      cache: "no-store",
      body: JSON.stringify(body)
    };
    if (settings.signal) init.signal = settings.signal;
    return fetch(API_URL, init).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : {}; } catch (error) { data = null; }
        if (!response.ok) {
          var message = (data && (data.error || data.message)) || defaultHttpMessage(response.status);
          throw makeError(message, response.status, data && data.detail ? data.detail : "");
        }
        if (!data || typeof data !== "object") {
          throw makeError("服务端返回了无法识别的数据（不是 JSON 对象）。", response.status, "");
        }
        return data;
      });
    }, function (error) {
      if (error && error.name === "AbortError") throw error;
      throw makeError("无法连接 Local Studio，请确认 studio.py 仍在运行。", 0, "");
    });
  }

  /* =====================================================================
   * 提示 / 忙碌 / 状态
   * ===================================================================== */

  function notify(message, kind) {
    var type = kind || "info";
    if (!toastRegion) return;
    var existing = toastRegion.querySelectorAll(".pf-toast");
    if (existing.length >= 4) toastRegion.removeChild(existing[0]);
    var mark = type === "error" ? "!" : type === "success" ? "✓" : type === "warn" ? "!" : "i";
    var close = h("button", { class: "pf-toast-close", type: "button", attrs: { "aria-label": "关闭提示" } }, "×");
    var toast = h("div", {
      class: "pf-toast is-" + type,
      attrs: { role: type === "error" ? "alert" : "status" }
    },
      h("span", { class: "pf-toast-mark", attrs: { "aria-hidden": "true" }, text: mark }),
      h("span", { class: "pf-toast-text", text: toText(message) }),
      close
    );
    var dismiss = function () {
      if (toast.parentNode === toastRegion) toastRegion.removeChild(toast);
    };
    close.addEventListener("click", dismiss);
    toastRegion.appendChild(toast);
    window.setTimeout(dismiss, type === "error" ? 9000 : type === "warn" ? 7000 : 4500);
  }

  function restoreButton(button) {
    if (!button) return;
    delete button.dataset.pfBusy;
    button.disabled = false;
    button.removeAttribute("aria-busy");
    button.classList.remove("is-busy");
  }

  /** 包装按钮动作：防重复提交（按钮 busy 时忽略再次点击）+ 统一错误提示。 */
  function runAction(button, task) {
    if (button && button.dataset.pfBusy === "1") return Promise.resolve();
    if (button) {
      button.dataset.pfBusy = "1";
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      button.classList.add("is-busy");
    }
    var promise;
    try { promise = Promise.resolve(task()); } catch (error) { promise = Promise.reject(error); }
    return promise.catch(function (error) {
      notify(errorText(error), "error");
    }).then(function (value) {
      restoreButton(button);
      return value;
    });
  }

  function actionButton(label, actionName, handler, extra) {
    var options = extra || {};
    var attrs = { "data-pf-action": actionName };
    if (options.attrs) Object.keys(options.attrs).forEach(function (key) { attrs[key] = options.attrs[key]; });
    var button = h("button", {
      class: "pf-btn" + (options.className ? " " + options.className : ""),
      type: "button",
      title: options.title || null,
      attrs: attrs
    }, label);
    button.addEventListener("click", function (event) {
      event.preventDefault();
      runAction(button, function () { return handler(button, event); });
    });
    return button;
  }

  function setPanelStatus(name, message, kind) {
    var node = hub ? hub.querySelector('[data-pf-status="' + name + '"]') : null;
    if (!node) return;
    node.textContent = toText(message);
    node.className = "pf-status" + (kind ? " is-" + kind : "");
    node.setAttribute("role", kind === "error" ? "alert" : "status");
  }

  function setStatusNode(node, message, kind) {
    if (!node) return;
    node.textContent = toText(message);
    node.className = "pf-status" + (kind ? " is-" + kind : "");
    node.setAttribute("role", kind === "error" ? "alert" : "status");
  }

  function showLoading(node, text) {
    if (!node) return;
    clear(node);
    node.appendChild(h("div", { class: "pf-loading", attrs: { role: "status" } }, h("span", { class: "pf-spinner", attrs: { "aria-hidden": "true" } }), h("span", { text: toText(text || "正在读取…") })));
  }

  function showEmpty(node, text) {
    if (!node) return;
    clear(node);
    node.appendChild(h("p", { class: "pf-empty", text: toText(text || "暂无内容。") }));
  }

  /* =====================================================================
   * 确认层（原生 dialog，Promise 化；Esc / 取消 / 点背景 都视为取消）
   * ===================================================================== */

  function buildConfirmDialog() {
    var kicker = h("small", { class: "pf-kicker", attrs: { "data-pf-confirm-kicker": "" } });
    var title = h("h3", { id: "pf-confirm-title", class: "pf-confirm-title" });
    var message = h("p", { id: "pf-confirm-message", class: "pf-confirm-message" });
    var body = h("div", { class: "pf-confirm-body", attrs: { "data-pf-confirm-body": "" } });
    var error = h("p", { class: "pf-confirm-error", attrs: { role: "alert", "data-pf-confirm-error": "" }, hidden: true });
    var cancel = h("button", { class: "pf-btn", type: "button", attrs: { "data-pf-confirm-cancel": "", "data-pf-action": "confirm-cancel" } }, "取消");
    var ok = h("button", { class: "pf-btn pf-btn-primary", type: "button", attrs: { "data-pf-confirm-ok": "", "data-pf-action": "confirm-ok" } }, "确认");
    var actions = h("div", { class: "pf-confirm-actions" }, cancel, ok);
    confirmDlg = h("dialog", { id: "platform-confirm", class: "pf-confirm", attrs: { "aria-labelledby": "pf-confirm-title", "aria-describedby": "pf-confirm-message", "data-pf-confirm": "" } },
      kicker, title, message, body, error, actions
    );
    document.body.appendChild(confirmDlg);
    ui.confirmKicker = kicker;
    ui.confirmTitle = title;
    ui.confirmMessage = message;
    ui.confirmBody = body;
    ui.confirmError = error;
    ui.confirmCancel = cancel;
    ui.confirmOk = ok;

    cancel.addEventListener("click", function () { settleConfirm({ confirmed: false, values: {} }); });
    ok.addEventListener("click", function () {
      if (!confirmPending) return;
      var options = confirmPending.options || {};
      var values = collectConfirmValues();
      if (typeof options.validate === "function") {
        var problem = "";
        try { problem = options.validate(values) || ""; } catch (error) { problem = "请检查表单填写。"; }
        if (problem) {
          ui.confirmError.textContent = problem;
          ui.confirmError.hidden = false;
          return;
        }
      }
      settleConfirm({ confirmed: true, values: values });
    });
    confirmDlg.addEventListener("click", function (event) {
      if (event.target === confirmDlg) settleConfirm({ confirmed: false, values: {} });
    });
    confirmDlg.addEventListener("close", function () {
      if (confirmPending) {
        var pending = confirmPending;
        confirmPending = null;
        pending.resolve({ confirmed: false, values: {} });
      }
    });
  }

  function collectConfirmValues() {
    var values = {};
    if (!ui.confirmBody) return values;
    Array.prototype.forEach.call(ui.confirmBody.querySelectorAll("input[type=radio]:checked"), function (input) {
      values[input.name] = input.value;
    });
    Array.prototype.forEach.call(ui.confirmBody.querySelectorAll("input[type=checkbox][data-pf-confirm-check]"), function (input) {
      values[input.name] = input.checked;
    });
    return values;
  }

  function settleConfirm(result) {
    if (!confirmPending) return;
    var pending = confirmPending;
    confirmPending = null;
    closeDialog(confirmDlg);
    pending.resolve(result || { confirmed: false, values: {} });
  }

  function renderConfirm(options) {
    var opts = options || {};
    clear(ui.confirmBody);
    ui.confirmKicker.textContent = toText(opts.kicker || "CONFIRM / 请确认");
    ui.confirmTitle.textContent = toText(opts.title || "请确认此操作");
    ui.confirmMessage.textContent = toText(opts.message || "");
    ui.confirmMessage.hidden = !opts.message;
    ui.confirmError.textContent = "";
    ui.confirmError.hidden = true;
    ui.confirmOk.textContent = toText(opts.confirmLabel || "确认");
    ui.confirmCancel.textContent = toText(opts.cancelLabel || "取消");
    ui.confirmOk.className = "pf-btn " + (opts.tone === "danger" ? "pf-btn-danger-solid" : "pf-btn-primary");
    ui.confirmOk.disabled = false;
    ui.confirmOk.removeAttribute("aria-busy");

    (Array.isArray(opts.details) ? opts.details : []).forEach(function (item) {
      if (item === null || item === undefined || item === "") return;
      if (typeof item === "object") {
        ui.confirmBody.appendChild(h("div", { class: "pf-kv" },
          h("span", { class: "pf-kv-label", text: toText(item.label) }),
          h("span", { class: "pf-kv-value", text: toText(item.value) })
        ));
      } else {
        ui.confirmBody.appendChild(h("p", { class: "pf-confirm-line", text: toText(item) }));
      }
    });

    if (opts.radios && Array.isArray(opts.radios.options) && opts.radios.options.length) {
      var group = opts.radios;
      var fieldset = h("fieldset", { class: "pf-radio-set" }, h("legend", { text: toText(group.legend || "请选择") }));
      group.options.forEach(function (option, index) {
        var inputId = "pf-confirm-radio-" + index + "-" + Math.random().toString(36).slice(2, 8);
        var input = h("input", {
          type: "radio",
          id: inputId,
          name: toText(group.name || "choice"),
          value: toText(option.value),
          checked: option.checked === true,
          disabled: option.disabled === true
        });
        var label = h("label", { class: "pf-radio-option" + (option.disabled ? " is-disabled" : ""), attrs: { for: inputId } },
          input,
          h("span", { class: "pf-radio-text" },
            h("strong", { text: toText(option.label || option.value) }),
            option.hint ? h("small", { text: toText(option.hint) }) : null
          )
        );
        fieldset.appendChild(label);
      });
      ui.confirmBody.appendChild(fieldset);
    }

    if (Array.isArray(opts.checks) && opts.checks.length) {
      var checks = h("div", { class: "pf-check-set" });
      opts.checks.forEach(function (check, index) {
        var checkId = "pf-confirm-check-" + index + "-" + Math.random().toString(36).slice(2, 8);
        var box = h("input", { type: "checkbox", id: checkId, name: toText(check.name), checked: check.checked === true, attrs: { "data-pf-confirm-check": "" } });
        checks.appendChild(h("label", { class: "pf-check-option", attrs: { for: checkId } },
          box,
          h("span", { class: "pf-radio-text" },
            h("strong", { text: toText(check.label || check.name) }),
            check.hint ? h("small", { text: toText(check.hint) }) : null
          )
        ));
      });
      ui.confirmBody.appendChild(checks);
    }

    if (opts.note) {
      ui.confirmBody.appendChild(h("p", { class: "pf-confirm-note" + (opts.tone === "danger" ? " is-danger" : ""), text: toText(opts.note) }));
    }
  }

  function askConfirm(options) {
    var opts = options || {};
    return new Promise(function (resolve) {
      if (confirmPending && confirmPending.resolve) {
        var previous = confirmPending.resolve;
        confirmPending = null;
        try { previous({ confirmed: false, values: {} }); } catch (error) { /* 忽略旧确认 */ }
      }
      confirmPending = { resolve: resolve, options: opts };
      renderConfirm(opts);
      openDialog(confirmDlg);
      window.setTimeout(function () {
        try {
          if (opts.focus === "confirm") ui.confirmOk.focus();
          else ui.confirmCancel.focus();
        } catch (error) { /* 忽略焦点失败 */ }
      }, 0);
    });
  }

  /* =====================================================================
   * 草稿预览层（iframe sandbox="" + srcdoc，只读）
   * ===================================================================== */

  function buildDraftPreviewDialog() {
    var frame = h("iframe", {
      class: "pf-preview-frame",
      title: "草稿预览（只读沙箱，不执行脚本）",
      attrs: { "data-pf-draft-frame": "", sandbox: "" }
    });
    var lang = h("select", { class: "pf-select pf-select-sm", attrs: { "aria-label": "预览语言", "data-pf-field": "preview-lang" } },
      h("option", { value: "zh" }, "中文"),
      h("option", { value: "en" }, "English")
    );
    var refresh = h("button", { class: "pf-btn pf-btn-sm", type: "button", attrs: { "data-pf-action": "preview-refresh" } }, "↻ 重新生成");
    var close = h("button", { class: "pf-btn pf-btn-ghost pf-close", type: "button", attrs: { "aria-label": "关闭草稿预览", "data-pf-action": "preview-close" } }, "×");
    var title = h("h3", { id: "pf-draft-preview-title", class: "pf-preview-title" });
    var status = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "draft-preview" } });
    var warnings = h("div", { class: "pf-preview-warnings", attrs: { "data-pf-preview-warnings": "" }, hidden: true });
    var head = h("header", { class: "pf-preview-head" },
      h("div", { class: "pf-preview-heading" },
        h("small", { class: "pf-kicker" }, "PREVIEW / 草稿预览"),
        title,
        status
      ),
      h("div", { class: "pf-preview-controls" },
        h("label", { class: "pf-inline-field" }, h("span", null, "语言"), lang),
        refresh,
        close
      )
    );
    var body = h("div", { class: "pf-preview-body" }, warnings, frame);
    var note = h("p", { class: "pf-preview-note" }, "只读沙箱：sandbox=\"\"，脚本不会执行；预览由本机渲染，不写入 posts/、不触发构建或发布。");
    draftPreviewDlg = h("dialog", { id: "platform-draft-preview", class: "pf-preview pf-draft-preview", attrs: { "aria-labelledby": "pf-draft-preview-title", "data-pf-preview": "draft" } },
      head, body, note
    );
    document.body.appendChild(draftPreviewDlg);
    ui.previewFrame = frame;
    ui.previewLang = lang;
    ui.previewRefresh = refresh;
    ui.previewClose = close;
    ui.previewTitle = title;
    ui.previewStatus = status;
    ui.previewWarnings = warnings;

    lang.addEventListener("change", function () {
      if (!state.preview) return;
      state.preview.lang = lang.value === "en" ? "en" : "zh";
      loadDraftPreview();
    });
    refresh.addEventListener("click", function () { runAction(refresh, function () { return loadDraftPreview(); }); });
    close.addEventListener("click", closeDraftPreview);
    draftPreviewDlg.addEventListener("click", function (event) {
      if (event.target === draftPreviewDlg) closeDraftPreview();
    });
    draftPreviewDlg.addEventListener("close", function () {
      try { frame.srcdoc = ""; } catch (error) { /* 忽略 */ }
    });
  }

  function closeDraftPreview() {
    if (!draftPreviewDlg) return;
    try { ui.previewFrame.srcdoc = ""; } catch (error) { /* 忽略 */ }
    closeDialog(draftPreviewDlg);
  }

  /* =====================================================================
   * 素材预览层（图片 / 音频 / 视频 / PDF·EPUB 链接）
   * ===================================================================== */

  function buildMediaPreviewDialog() {
    var title = h("h3", { id: "pf-media-preview-title", class: "pf-preview-title" });
    var meta = h("p", { class: "pf-preview-meta", attrs: { "data-pf-media-meta": "" } });
    var stage = h("div", { class: "pf-media-stage", attrs: { "data-pf-media-stage": "" } });
    var link = h("a", { class: "pf-link", attrs: { target: "_blank", rel: "noopener", "data-pf-media-open": "" } }, "在新窗口打开原始文件 ↗");
    var close = h("button", { class: "pf-btn pf-btn-ghost pf-close", type: "button", attrs: { "aria-label": "关闭素材预览", "data-pf-action": "media-preview-close" } }, "×");
    var head = h("header", { class: "pf-preview-head" },
      h("div", { class: "pf-preview-heading" },
        h("small", { class: "pf-kicker" }, "PREVIEW / 素材预览"),
        title,
        meta
      ),
      h("div", { class: "pf-preview-controls" }, close)
    );
    var body = h("div", { class: "pf-preview-body pf-media-preview-body" }, stage, h("p", { class: "pf-preview-note" }, h("span", null, "素材仅在本机 Studio 中预览（私有源件或派生版本），不会上传到外部服务。"), link));
    mediaPreviewDlg = h("dialog", { id: "platform-media-preview", class: "pf-preview pf-media-preview", attrs: { "aria-labelledby": "pf-media-preview-title", "data-pf-preview": "media" } },
      head, body
    );
    document.body.appendChild(mediaPreviewDlg);
    ui.mediaPreviewTitle = title;
    ui.mediaPreviewMeta = meta;
    ui.mediaPreviewStage = stage;
    ui.mediaPreviewLink = link;
    ui.mediaPreviewClose = close;

    close.addEventListener("click", closeMediaPreview);
    mediaPreviewDlg.addEventListener("click", function (event) {
      if (event.target === mediaPreviewDlg) closeMediaPreview();
    });
    mediaPreviewDlg.addEventListener("close", function () {
      clear(ui.mediaPreviewStage);
    });
  }

  function closeMediaPreview() {
    if (!mediaPreviewDlg) return;
    clear(ui.mediaPreviewStage);
    closeDialog(mediaPreviewDlg);
  }

  function openMediaPreview(asset) {
    if (!asset) return;
    var id = toText(asset.id);
    var kind = toText(asset.kind).toLowerCase();
    var derivative = asset.derivative && typeof asset.derivative === "object" ? asset.derivative : null;
    var hasDerivative = !!(derivative && !derivative.skipped && derivative.status !== "skipped");
    var variant = kind === "image" && hasDerivative ? "derivative" : "original";
    var url = mediaPreviewUrl(id, variant);
    clear(ui.mediaPreviewStage);
    ui.mediaPreviewTitle.textContent = toText(asset.title || asset.original_name || id) || "素材预览";
    ui.mediaPreviewMeta.textContent = [kind || "file", formatBytes(asset.size), asset.original_name || "", variant === "derivative" ? "派生版本" : "原始文件"].filter(Boolean).join(" · ");
    ui.mediaPreviewLink.setAttribute("href", mediaPreviewUrl(id, "original"));
    if (kind === "image") {
      ui.mediaPreviewStage.appendChild(h("img", { class: "pf-media-image", src: url, alt: toText(asset.title || asset.original_name || "素材图片"), loading: "lazy" }));
    } else if (kind === "audio") {
      ui.mediaPreviewStage.appendChild(h("audio", { class: "pf-media-audio", controls: true, preload: "metadata", src: mediaPreviewUrl(id, "original") }));
    } else if (kind === "video") {
      ui.mediaPreviewStage.appendChild(h("video", { class: "pf-media-video", controls: true, preload: "metadata", src: mediaPreviewUrl(id, "original") }));
    } else if (kind === "pdf" || kind === "epub") {
      var label = kind === "pdf" ? "PDF" : "EPUB";
      ui.mediaPreviewStage.appendChild(h("div", { class: "pf-media-doc" },
        h("p", { class: "pf-media-doc-title", text: (asset.title || asset.original_name || label) + "（" + label + "）" }),
        h("p", { class: "pf-media-doc-hint", text: "PDF / EPUB 由浏览器或阅读器在新窗口打开，不在页面内嵌执行。" }),
        h("a", { class: "pf-btn pf-btn-primary", attrs: { href: mediaPreviewUrl(id, "original"), target: "_blank", rel: "noopener", "data-pf-action": "media-open-doc" } }, "在新窗口打开 " + label + " ↗")
      ));
    } else {
      ui.mediaPreviewStage.appendChild(h("div", { class: "pf-media-doc" },
        h("p", { class: "pf-media-doc-title", text: asset.title || asset.original_name || "素材文件" }),
        h("p", { class: "pf-media-doc-hint", text: "此类型没有内嵌预览，可在新窗口打开原始文件。" })
      ));
    }
    openDialog(mediaPreviewDlg);
  }

  /* =====================================================================
   * 通用渲染小件
   * ===================================================================== */

  function kv(label, value) {
    return h("div", { class: "pf-kv" },
      h("span", { class: "pf-kv-label", text: toText(label) }),
      h("span", { class: "pf-kv-value", text: toText(value) })
    );
  }

  function field(labelText, control, hint, className) {
    return h("label", { class: "pf-field" + (className ? " " + className : "") },
      h("span", { class: "pf-field-label", text: toText(labelText) }),
      control,
      hint ? h("small", { class: "pf-field-hint", text: toText(hint) }) : null
    );
  }

  function summaryChips(counts, ok) {
    var chips = h("div", { class: "pf-chips" });
    if (ok === true) chips.appendChild(badge("通过", "ok"));
    if (ok === false) chips.appendChild(badge("未通过", "error"));
    chips.appendChild(badge("错误 " + toText(counts.errors), counts.errors > 0 ? "error" : "muted"));
    chips.appendChild(badge("警告 " + toText(counts.warnings), counts.warnings > 0 ? "warn" : "muted"));
    chips.appendChild(badge("提示 " + toText(counts.infos), "muted"));
    return chips;
  }

  function appendIssueList(container, issues) {
    var list = h("ul", { class: "pf-issues" });
    (Array.isArray(issues) ? issues : []).forEach(function (raw) {
      var issue = normalizeIssue(raw);
      if (!issue) return;
      var level = issue.level === "error" ? "error" : issue.level === "warn" ? "warn" : "info";
      var label = level === "error" ? "错误" : level === "warn" ? "警告" : "提示";
      var text = h("div", { class: "pf-issue-text" });
      if (issue.code) text.appendChild(h("code", { class: "pf-issue-code", text: issue.code }));
      text.appendChild(h("span", { class: "pf-issue-message", text: issue.message }));
      list.appendChild(h("li", { class: "pf-issue is-" + level }, h("span", { class: "pf-issue-level", text: label }), text));
    });
    container.appendChild(list);
    return list;
  }

  function fileNames(value) {
    if (!Array.isArray(value)) return "";
    return value.map(function (item) {
      if (typeof item === "string") return item;
      if (item && typeof item === "object") return toText(item.path || item.name || item.filename || "");
      return "";
    }).filter(Boolean).join("、");
  }

  function timeNow() {
    var date = new Date();
    var pad = function (part) { return part < 10 ? "0" + part : String(part); };
    return pad(date.getHours()) + ":" + pad(date.getMinutes()) + ":" + pad(date.getSeconds());
  }

  /* =====================================================================
   * 外壳：dialog#platform-hub、标签页、打开 / 关闭 / 焦点归还
   * ===================================================================== */

  var TAB_DEFS = [
    { id: "profile", label: "创作档案", count: true },
    { id: "inbox", label: "收件箱", count: true },
    { id: "media", label: "素材库", count: true },
    { id: "imports", label: "导入", count: false },
    { id: "interactive", label: "交互作品", count: true },
    { id: "portfolio", label: "作品集", count: true },
    { id: "publish", label: "发布与迁移", count: true }
  ];

  function buildHub() {
    var refreshBtn = actionButton("↻ 刷新", "refresh", async function () {
      var ok = await loadTab(state.activeTab, { force: true });
      if (ok !== false) notify("已刷新当前分区。", "success");
    }, { className: "pf-btn-ghost", title: "重新读取当前分区数据（不改变任何内容）" });
    var closeBtn = h("button", { class: "pf-btn pf-btn-ghost pf-close", type: "button", attrs: { "aria-label": "关闭创作中心", "data-pf-action": "hub-close" } }, "×");
    closeBtn.addEventListener("click", function () { requestCloseHub(); });
    var head = h("header", { class: "pf-head" },
      h("div", { class: "pf-head-title" },
        h("small", { class: "pf-kicker" }, "EDWARD'S NOTES / CREATION PLATFORM"),
        h("h2", { id: "platform-hub-title", class: "pf-title" }, "创作中心"),
        h("p", { class: "pf-sub" }, "导入 → 编辑与关联 → 预览检查 → 本地发布 → 发布与迁移核对上线。私有草稿、素材与作品只存本机，不自动推送或部署。")
      ),
      h("div", { class: "pf-head-actions" }, refreshBtn, closeBtn)
    );

    var tabButtons = [];
    var tabList = h("nav", { class: "pf-tabs", attrs: { role: "tablist", "aria-label": "创作中心分区", "data-pf-tabs": "" } });
    TAB_DEFS.forEach(function (def) {
      var button = h("button", {
        class: "pf-tab",
        type: "button",
        id: "pf-tab-" + def.id,
        attrs: {
          role: "tab",
          "aria-selected": def.id === state.activeTab ? "true" : "false",
          "aria-controls": "pf-panel-" + def.id,
          "data-pf-tab": def.id,
          tabindex: def.id === state.activeTab ? "0" : "-1"
        }
      },
        h("span", { class: "pf-tab-label", text: def.label }),
        def.count ? h("span", { class: "pf-count", attrs: { "data-pf-count": def.id } }) : null
      );
      button.addEventListener("click", function () {
        if (state.activeTab === def.id) return;
        setActiveTab(def.id, { focus: false });
      });
      button.addEventListener("keydown", onTabKeydown);
      tabButtons.push(button);
      tabList.appendChild(button);
    });

    var panels = [
      panelSection("profile", buildProfilePanel()),
      panelSection("inbox", buildInboxPanel()),
      panelSection("media", buildMediaPanel()),
      panelSection("imports", buildImportsPanel()),
      panelSection("interactive", buildInteractivePanel()),
      panelSection("portfolio", buildPortfolioPanel()),
      panelSection("publish", buildPublishPanel())
    ];

    toastRegion = h("div", { class: "pf-toasts", attrs: { "data-pf-toasts": "", "aria-live": "polite", "aria-atomic": "false" } });
    var shell = h("div", { class: "pf-shell" }, head, tabList, h("div", { class: "pf-body", attrs: { "data-pf-body": "" } }, panels), toastRegion);
    hub = h("dialog", { id: "platform-hub", class: "pf-dialog", attrs: { "aria-labelledby": "platform-hub-title", "data-pf-hub": "" } }, shell);
    document.body.appendChild(hub);
    ui.tabs = tabButtons;

    hub.addEventListener("cancel", function (event) {
      event.preventDefault();
      requestCloseHub();
    });
    hub.addEventListener("click", function (event) {
      if (event.target === hub) requestCloseHub();
    });
    hub.addEventListener("close", onHubClosed);
  }

  function panelSection(name, content) {
    return h("section", {
      class: "pf-panel",
      id: "pf-panel-" + name,
      role: "tabpanel",
      attrs: { "aria-labelledby": "pf-tab-" + name, "data-pf-panel": name, tabindex: "-1" },
      hidden: name !== state.activeTab
    }, content);
  }

  function onTabKeydown(event) {
    var key = event.key;
    if (key !== "ArrowRight" && key !== "ArrowLeft" && key !== "Home" && key !== "End") return;
    var index = TAB_NAMES.indexOf(state.activeTab);
    if (index < 0) index = 0;
    if (key === "ArrowRight") index = (index + 1) % TAB_NAMES.length;
    else if (key === "ArrowLeft") index = (index - 1 + TAB_NAMES.length) % TAB_NAMES.length;
    else if (key === "Home") index = 0;
    else if (key === "End") index = TAB_NAMES.length - 1;
    event.preventDefault();
    setActiveTab(TAB_NAMES[index], { focus: true });
  }

  function setActiveTab(name, options) {
    var opts = options || {};
    if (TAB_NAMES.indexOf(name) < 0) name = "profile";
    state.activeTab = name;
    if (hub) {
      Array.prototype.forEach.call(hub.querySelectorAll("[data-pf-tab]"), function (tab) {
        var on = tab.getAttribute("data-pf-tab") === name;
        tab.setAttribute("aria-selected", on ? "true" : "false");
        tab.tabIndex = on ? 0 : -1;
        tab.classList.toggle("is-active", on);
        if (on && tab.scrollIntoView && hub.open) {
          tab.scrollIntoView({block: "nearest", inline: "nearest"});
        }
        if (on && opts.focus) { try { tab.focus(); } catch (error) { /* 忽略 */ } }
      });
      Array.prototype.forEach.call(hub.querySelectorAll("[data-pf-panel]"), function (panel) {
        if (panel.getAttribute("data-pf-panel") === name) panel.removeAttribute("hidden");
        else panel.setAttribute("hidden", "");
      });
      var body = hub.querySelector(".pf-body");
      if (body) body.scrollTop = 0;
    }
    if (!opts.initial) return loadTab(name, { force: false });
    return Promise.resolve(true);
  }

  function loadTab(name, options) {
    var opts = options || {};
    if (name === "imports") { state.loaded.imports = true; return Promise.resolve(true); }
    if (name === "profile") return loadProfile(opts);
    if (name === "inbox") return loadInbox(opts);
    if (name === "media") return loadMedia(opts);
    if (name === "interactive") return loadInteractive(opts);
    if (name === "portfolio") return loadPortfolio(opts);
    if (name === "publish") return loadPublish(opts);
    return Promise.resolve(false);
  }

  function refreshActive() {
    if (state.activeTab === "imports") {
      notify("导入分区无需刷新；重新选择文件即可。", "info");
      return Promise.resolve(true);
    }
    return loadTab(state.activeTab, { force: true });
  }

  function openHub(trigger) {
    if (!initialized) init();
    lastTrigger = trigger || null;
    if (hub && hub.open) return;
    openDialog(hub);
    hub.classList.add("is-open");
    setActiveTab(state.activeTab, { initial: true });
    loadTab(state.activeTab, { force: false });
    ensureDashboard().catch(function () { /* 顶部计数失败不打断当前分区 */ });
    var active = hub.querySelector('[data-pf-tab][aria-selected="true"]');
    if (active) { try { active.focus(); } catch (error) { /* 忽略 */ } }
  }

  function requestCloseHub() {
    if (state.draftDirty && state.draft) {
      askConfirm({
        kicker: "UNSAVED / 未保存",
        title: "放弃未保存的草稿修改？",
        message: "当前草稿有尚未保存的修改。关闭创作中心会丢失这些修改。",
        confirmLabel: "放弃修改并关闭",
        tone: "danger"
      }).then(function (answer) { if (answer.confirmed) closeHub(); });
      return;
    }
    if (state.works.dirty && state.works.detail) {
      askConfirm({
        kicker: "UNSAVED / 未保存",
        title: "放弃未保存的作品修改？",
        message: "当前作品元数据有尚未保存的修改。关闭创作中心会丢失这些修改。",
        confirmLabel: "放弃修改并关闭",
        tone: "danger"
      }).then(function (answer) { if (answer.confirmed) closeHub(); });
      return;
    }
    closeHub();
  }

  function closeHub() {
    if (!hub) return;
    closeDraftPreview();
    closeMediaPreview();
    if (hub.open) closeDialog(hub);
    hub.classList.remove("is-open");
  }

  function onHubClosed() {
    if (!hub) return;
    hub.classList.remove("is-open");
    closeDraftPreview();
    closeMediaPreview();
    Array.prototype.forEach.call(hub.querySelectorAll("iframe"), function (frame) {
      try { frame.src = "about:blank"; } catch (error) { /* 忽略 */ }
    });
    state.preview = null;
    if (state.interactive.selectedId) state.loaded.interactive = false;
    window.setTimeout(function () {
      if (lastTrigger && typeof lastTrigger.focus === "function" && document.contains(lastTrigger) && document.activeElement !== lastTrigger) {
        try { lastTrigger.focus(); } catch (error) { /* 忽略 */ }
      }
    }, 0);
  }

  function onDocumentClick(event) {
    var target = event.target;
    if (!target || typeof target.closest !== "function") return;
    var trigger = target.closest("[data-platform-open]");
    if (!trigger) return;
    if (hub && hub.open) return;
    event.preventDefault();
    openHub(trigger);
  }

  /* =====================================================================
   * 仪表盘 / 计数
   * ===================================================================== */

  var dashboardPromise = null;

  function ensureDashboard(force) {
    if (state.dashboard && !force) {
      updateCounts();
      return Promise.resolve(state.dashboard);
    }
    if (dashboardPromise) return dashboardPromise;
    dashboardPromise = api("dashboard").then(function (data) {
      state.dashboard = data && typeof data === "object" ? data : {};
      state.drafts = Array.isArray(state.dashboard.drafts) ? state.dashboard.drafts : [];
      if (state.dashboard.limits && typeof state.dashboard.limits === "object") {
        if (Number(state.dashboard.limits.public_file_bytes) > 0) state.limits.public_file_bytes = Number(state.dashboard.limits.public_file_bytes);
        if (Number(state.dashboard.limits.import_bytes) > 0) state.limits.import_bytes = Number(state.dashboard.limits.import_bytes);
      }
      dashboardPromise = null;
      updateCounts();
      return state.dashboard;
    }, function (error) {
      dashboardPromise = null;
      throw error;
    });
    return dashboardPromise;
  }

  function updateCounts() {
    if (!hub) return;
    var dashboard = state.dashboard || {};
    var stats = dashboard.stats || {};
    var interactiveCount = null;
    if (state.interactive.loaded) interactiveCount = state.interactive.works.length;
    else if (Array.isArray(dashboard.works)) interactiveCount = dashboard.works.filter(function (work) { return work && (work.has_interactive || work.kind === "interactive"); }).length;
    var waiting = null;
    if (state.publish.loaded) waiting = state.publish.schedule.filter(function (task) { return task && task.status === "waiting"; }).length;
    else if (stats.scheduled !== undefined) waiting = Number(stats.scheduled) || 0;
    var counts = {
      profile: stats.drafts !== undefined ? stats.drafts : (Array.isArray(dashboard.drafts) ? dashboard.drafts.length : null),
      inbox: state.inboxLoaded ? state.inbox.length : (stats.inbox !== undefined ? stats.inbox : null),
      media: state.media.loaded ? state.media.assets.length : (stats.assets !== undefined ? stats.assets : null),
      interactive: interactiveCount,
      portfolio: state.works.loaded ? state.works.items.length : (stats.works !== undefined ? stats.works : null),
      publish: waiting
    };
    Object.keys(counts).forEach(function (name) {
      var node = hub.querySelector('[data-pf-count="' + name + '"]');
      if (!node) return;
      var value = counts[name];
      node.textContent = value === null || value === undefined || isNaN(Number(value)) ? "" : String(value);
    });
  }

  /* =====================================================================
   * 分区一：创作档案（统计 / 草稿列表 / 编辑器 / 待翻译 / 最近更新 / 已发布）
   * ===================================================================== */

  function buildProfilePanel() {
    ui.stats = h("div", { class: "pf-stats", attrs: { "data-pf-stats": "" } });
    ui.draftCount = h("span", { class: "pf-count-badge", attrs: { "data-pf-draft-count": "" } });
    ui.draftList = h("div", { class: "pf-list", attrs: { "data-pf-drafts": "", "data-pf-list": "drafts" } });
    ui.draftEditorBox = h("div", { class: "pf-editor-box", attrs: { "data-pf-draft-editor": "" } });
    ui.pendingList = h("div", { class: "pf-list pf-list-compact", attrs: { "data-pf-pending": "", "data-pf-list": "pending" } });
    ui.recentList = h("div", { class: "pf-list pf-list-compact", attrs: { "data-pf-recent": "", "data-pf-list": "recent" } });
    ui.publishedList = h("div", { class: "pf-list pf-list-compact", attrs: { "data-pf-published": "", "data-pf-list": "published" } });

    var newBtn = actionButton("＋ 新建草稿", "draft-new", newDraftFlow, { className: "pf-btn-primary" });

    var statsCard = h("section", { class: "pf-card pf-stats-card" },
      h("div", { class: "pf-card-head" },
        h("div", null,
          h("h3", { class: "pf-card-title" }, "创作档案"),
          h("p", { class: "pf-card-hint" }, "本机私有草稿、待翻译文章、最近更新、已发布作品、素材与本地排期一览。")
        )
      ),
      ui.stats,
      h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "profile" } })
    );

    var draftCard = h("section", { class: "pf-card pf-draft-list-card" },
      h("div", { class: "pf-card-head" },
        h("div", { class: "pf-card-title-row" }, h("h3", { class: "pf-card-title" }, "私有草稿"), ui.draftCount),
        h("div", { class: "pf-card-actions" }, newBtn)
      ),
      h("p", { class: "pf-card-hint" }, "草稿只保存在本机 .studio-state/creation；不会进入 posts/ 或 Git，发布需要另行确认。"),
      ui.draftList
    );

    var editorCard = h("section", { class: "pf-card pf-draft-editor-card" },
      h("div", { class: "pf-card-head" },
        h("div", null,
          h("h3", { class: "pf-card-title" }, "草稿编辑器"),
          h("p", { class: "pf-card-hint" }, "保存只写私有草稿；预览与检查会自动保存当前修改；发布前会再次确认。")
        )
      ),
      ui.draftEditorBox
    );

    var lists = h("div", { class: "pf-profile-lists" },
      h("section", { class: "pf-card" },
        h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "待翻译"), h("p", { class: "pf-card-hint" }, "已发布但还没有英文正文的文章。"))),
        ui.pendingList
      ),
      h("section", { class: "pf-card" },
        h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "最近更新"), h("p", { class: "pf-card-hint" }, "posts/ 中最近改动的文章（含草稿）。"))),
        ui.recentList
      ),
      h("section", { class: "pf-card" },
        h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "已发布"), h("p", { class: "pf-card-hint" }, "works.json 中已公开的作品。"))),
        ui.publishedList
      )
    );

    return h("div", { class: "pf-stack" },
      statsCard,
      h("div", { class: "pf-profile-main" }, draftCard, editorCard),
      lists
    );
  }

  function renderDraftEditorEmpty() {
    if (!ui.draftEditorBox) return;
    clear(ui.draftEditorBox);
    ui.editor = null;
    ui.draftEditorBox.appendChild(h("div", { class: "pf-empty pf-empty-lg" },
      h("strong", { text: "还没有选中草稿" }),
      h("span", { text: "从左侧选择一份私有草稿，或点击「＋ 新建草稿」从模板开始。草稿只存本机；发布需另行确认。" })
    ));
  }

  function statValue(value) {
    if (value === null || value === undefined) return "—";
    if (typeof value === "number" && isNaN(value)) return "—";
    return String(value);
  }

  function renderStats() {
    if (!ui.stats) return;
    var dashboard = state.dashboard || {};
    var stats = dashboard.stats || {};
    var drafts = state.drafts || [];
    var pending = Array.isArray(dashboard.pending_translation) ? dashboard.pending_translation : [];
    var recent = Array.isArray(dashboard.recent) ? dashboard.recent : [];
    var published = Array.isArray(dashboard.published) ? dashboard.published : [];
    var refs = state.mediaRefs || {};
    var orphanCount = null;
    if (Array.isArray(refs.orphans)) orphanCount = refs.orphans.length;
    else if (refs.report && typeof refs.report.orphans === "number") orphanCount = refs.report.orphans;
    var tiles = [
      { label: "私有草稿", value: stats.drafts !== undefined ? stats.drafts : drafts.length, tone: "" },
      { label: "待翻译", value: stats.pending_translation !== undefined ? stats.pending_translation : pending.length, tone: "" },
      { label: "最近更新", value: recent.length, tone: "" },
      { label: "已发布作品", value: stats.published_works !== undefined ? stats.published_works : published.length, tone: "" },
      { label: "素材", value: stats.assets !== undefined ? stats.assets : null, tone: "" },
      { label: "孤儿素材", value: orphanCount, tone: orphanCount ? "warn" : "" },
      { label: "排期等待", value: stats.scheduled, tone: "" }
    ];
    clear(ui.stats);
    tiles.forEach(function (tile) {
      ui.stats.appendChild(h("div", { class: "pf-stat" + (tile.tone ? " is-" + tile.tone : ""), attrs: { "data-pf-stat": tile.label } },
        h("span", { class: "pf-stat-value", text: statValue(tile.value) }),
        h("span", { class: "pf-stat-label", text: tile.label })
      ));
    });
  }

  function renderDraftList() {
    if (!ui.draftList) return;
    var drafts = state.drafts || [];
    if (ui.draftCount) ui.draftCount.textContent = String(drafts.length);
    clear(ui.draftList);
    if (!drafts.length) {
      ui.draftList.appendChild(h("p", { class: "pf-empty", text: "还没有私有草稿。点击「＋ 新建草稿」从模板开始。" }));
      return;
    }
    drafts.forEach(function (draft) {
      var id = draftId(draft);
      var selected = id && id === state.selectedDraftId;
      var meta = [kindLabel(draft.kind), toText(draft.date), draft.updated_at ? "更新 " + formatTime(draft.updated_at) : ""].filter(Boolean).join(" · ");
      var draftBadges = [];
      if (draft.status === "published" || draft.published_slug) draftBadges.push(badge("已发布", "ok"));
      if (draft.has_content_en === false) draftBadges.push(badge("缺英文正文", "warn"));
      if (draft.version !== undefined) draftBadges.push(badge("v" + toText(draft.version), "muted"));
      var main = h("button", {
        class: "pf-row-main",
        type: "button",
        attrs: { "data-pf-action": "draft-select", "data-pf-id": id, "aria-current": selected ? "true" : null }
      },
        h("span", { class: "pf-row-title", text: draftTitle(draft) }),
        h("span", { class: "pf-row-meta", text: meta || "—" }),
        draftBadges.length ? h("span", { class: "pf-row-badges" }, draftBadges) : null,
        draft.summary ? h("span", { class: "pf-row-sub", text: toText(draft.summary) }) : null
      );
      main.addEventListener("click", function () {
        runAction(main, function () { return selectDraft(id); });
      });
      ui.draftList.appendChild(h("div", { class: "pf-row pf-row-select" + (selected ? " is-selected" : "") }, main));
    });
  }

  function renderSideLists() {
    var dashboard = state.dashboard || {};
    var pending = Array.isArray(dashboard.pending_translation) ? dashboard.pending_translation : [];
    var recent = Array.isArray(dashboard.recent) ? dashboard.recent : [];
    var published = Array.isArray(dashboard.published) ? dashboard.published : [];

    clear(ui.pendingList);
    if (!pending.length) ui.pendingList.appendChild(h("p", { class: "pf-empty pf-empty-sm", text: "没有待翻译的已发布文章。" }));
    pending.forEach(function (item) {
      ui.pendingList.appendChild(h("div", { class: "pf-mini-row" },
        h("span", { class: "pf-mini-title", text: toText(item.title || item.slug) || "未命名" }),
        h("span", { class: "pf-mini-meta" }, badge("待翻译", "warn"), h("span", { text: [toText(item.section), toText(item.date)].filter(Boolean).join(" · ") || toText(item.slug) }))
      ));
    });

    clear(ui.recentList);
    if (!recent.length) ui.recentList.appendChild(h("p", { class: "pf-empty pf-empty-sm", text: "暂无最近更新。" }));
    recent.forEach(function (item) {
      ui.recentList.appendChild(h("div", { class: "pf-mini-row" },
        h("span", { class: "pf-mini-title", text: toText(item.title || item.slug) || "未命名" }),
        h("span", { class: "pf-mini-meta" }, badge(item.draft ? "草稿" : "已发布", item.draft ? "muted" : "ok"), h("span", { text: [toText(item.date), toText(item.slug)].filter(Boolean).join(" · ") }))
      ));
    });

    clear(ui.publishedList);
    if (!published.length) ui.publishedList.appendChild(h("p", { class: "pf-empty pf-empty-sm", text: "还没有公开作品。" }));
    published.forEach(function (work) {
      ui.publishedList.appendChild(h("div", { class: "pf-mini-row" },
        h("span", { class: "pf-mini-title", text: workTitle(work) }),
        h("span", { class: "pf-mini-meta" }, badge("已公开", "ok"), h("span", { text: [kindLabel(work.kind), toText(work.date), toText(work.id)].filter(Boolean).join(" · ") }))
      ));
    });
  }

  function renderProfile() {
    renderStats();
    renderDraftList();
    renderSideLists();
  }

  async function refreshProfile() {
    await ensureDashboard(true);
    state.loaded.profile = true;
    try { state.mediaRefs = await api("media.references"); } catch (error) { /* 孤儿统计失败不影响档案 */ }
    renderProfile();
    updateCounts();
    if (state.selectedDraftId && !state.draftDirty) {
      var exists = state.drafts.some(function (item) { return draftId(item) === state.selectedDraftId; });
      if (exists) {
        try { await loadDraft(state.selectedDraftId, { quiet: true }); } catch (error) { /* 列表仍可见，错误由下次操作提示 */ }
      } else {
        state.selectedDraftId = "";
        state.draft = null;
        state.draftVersions = [];
        state.draftCheck = null;
        state.draftResult = null;
        renderDraftEditorEmpty();
      }
    }
    return state.dashboard;
  }

  async function loadProfile(options) {
    var opts = options || {};
    if (state.loaded.profile && state.dashboard && !opts.force) {
      renderProfile();
      return true;
    }
    setPanelStatus("profile", "正在读取创作档案…", "loading");
    try {
      await refreshProfile();
      setPanelStatus("profile", "", "");
      return true;
    } catch (error) {
      setPanelStatus("profile", errorText(error), "error");
      notify(errorText(error), "error");
      return false;
    }
  }

  function markDraftDirty() {
    if (!state.draft) return;
    if (state.draftDirty) return;
    state.draftDirty = true;
    updateDraftDirtyBadge();
  }

  function updateDraftDirtyBadge() {
    if (!ui.editor || !ui.editor.dirty) return;
    var dirty = !!state.draftDirty;
    ui.editor.dirty.textContent = dirty ? "● 有未保存的修改" : "已保存";
    ui.editor.dirty.className = "pf-dirty" + (dirty ? " is-dirty" : "");
  }

  function readDraftForm() {
    var e = ui.editor;
    if (!e) return {};
    return {
      title: e.title.value.trim(),
      title_en: e.titleEn.value.trim(),
      summary: e.summary.value.trim(),
      summary_en: e.summaryEn.value.trim(),
      content: e.content.value,
      content_en: e.contentEn.value,
      kind: e.kind.value,
      date: e.date.value,
      tags: parseTags(e.tags.value),
      references: parseReferences(e.references.value)
    };
  }

  function renderDraftEditor(draft) {
    var box = ui.draftEditorBox;
    if (!box) return;
    clear(box);
    var e = {};
    e.title = h("input", { type: "text", class: "pf-input", value: toText(draft.title), placeholder: "给这篇草稿一个标题", attrs: { "data-pf-field": "draft-title", autocomplete: "off", maxlength: "200" } });
    e.titleEn = h("input", { type: "text", class: "pf-input", value: toText(draft.title_en), placeholder: "English title (optional)", attrs: { "data-pf-field": "draft-title-en", autocomplete: "off", maxlength: "200" } });
    e.summary = h("textarea", { class: "pf-input", rows: "2", value: toText(draft.summary), placeholder: "一两句话说明这篇草稿在讲什么", attrs: { "data-pf-field": "draft-summary" } });
    e.summaryEn = h("textarea", { class: "pf-input", rows: "2", value: toText(draft.summary_en || draft.description_en || ""), placeholder: "Optional English summary", attrs: { "data-pf-field": "draft-summary-en" } });
    var kindOptions = KINDS.map(function (item) { return h("option", { value: item.id, text: item.label }); });
    var currentKind = toText(draft.kind || "article");
    if (!KIND_LABELS[currentKind]) kindOptions.push(h("option", { value: currentKind, text: currentKind }));
    e.kind = h("select", { class: "pf-input", attrs: { "data-pf-field": "draft-kind" } }, kindOptions);
    e.kind.value = currentKind;
    e.date = h("input", { type: "date", class: "pf-input", value: toText(draft.date).slice(0, 10), attrs: { "data-pf-field": "draft-date" } });
    e.tags = h("input", { type: "text", class: "pf-input", value: Array.isArray(draft.tags) ? draft.tags.join(", ") : toText(draft.tags), placeholder: "标签一, 标签二", attrs: { "data-pf-field": "draft-tags", autocomplete: "off" } });
    e.references = h("textarea", { class: "pf-input", rows: "3", value: referencesToText(draft.references), placeholder: "作者 | 标题 | 年份/日期 | 链接 | 说明（后两项可省，每行一条）", attrs: { "data-pf-field": "draft-references" } });
    e.content = h("textarea", { class: "pf-input pf-content-input", rows: "14", value: toText(draft.content), placeholder: "在这里写中文 Markdown 正文…", spellcheck: "false", attrs: { "data-pf-field": "draft-content" } });
    e.contentEn = h("textarea", { class: "pf-input pf-content-input", rows: "14", value: toText(draft.content_en), placeholder: "Optional English Markdown…", spellcheck: "false", attrs: { "data-pf-field": "draft-content-en" } });
    e.dirty = h("span", { class: "pf-dirty", attrs: { "data-pf-dirty": "" } });
    e.status = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "draft-editor" } });
    e.check = h("div", { class: "pf-editor-check", attrs: { "data-pf-editor-check": "" } });
    e.result = h("div", { class: "pf-editor-result", attrs: { "data-pf-editor-result": "" } });
    e.versions = h("div", { class: "pf-list pf-list-compact", attrs: { "data-pf-editor-versions": "" } });

    var form = h("form", { class: "pf-form", novalidate: true, on: { submit: function (event) { event.preventDefault(); } } },
      h("div", { class: "pf-form-grid" },
        field("标题", e.title, null, "pf-span-2"),
        field("英文标题", e.titleEn, "用于英文站；可留空。", "pf-span-2"),
        field("摘要", e.summary, null, "pf-span-2"),
        field("英文摘要", e.summaryEn, "可选。", "pf-span-2"),
        field("类型", e.kind),
        field("日期", e.date, "留空则由后端按今天处理。"),
        field("标签", e.tags, "用逗号分隔，例如：读书, 随笔", "pf-span-2"),
        field("参考文献", e.references, "每行一条：作者 | 标题 | 年份/日期 | 链接 | 说明（后两项可省）。", "pf-span-2")
      ),
      h("div", { class: "pf-editor-columns" },
        field("正文（中文 Markdown）", e.content),
        field("英文正文（English Markdown）", e.contentEn)
      ),
      h("div", { class: "pf-editor-actions" },
        actionButton("保存草稿", "draft-save", async function () {
          await saveDraft();
          setStatusNode(e.status, "已保存 " + timeNow() + "（仅私有草稿，未发布）", "ok");
          notify("草稿已保存到本机私有区。", "success");
        }, { className: "pf-btn-primary" }),
        actionButton("预览", "draft-preview", async function () { await openDraftPreview("zh"); }, { title: "在只读沙箱中预览；有未保存修改时会先自动保存" }),
        actionButton("检查", "draft-check", async function () { await checkDraftFlow(); }, { title: "保存当前修改并运行发布前检查" }),
        actionButton("发布…", "draft-publish", async function () { await publishDraftFlow(); }, { className: "pf-btn-warn", title: "发布为公开文章（需确认）" }),
        e.dirty
      ),
      e.status,
      e.check,
      e.result,
      h("div", { class: "pf-editor-versions" },
        h("div", { class: "pf-subhead" }, h("h4", { class: "pf-subtitle" }, "版本记录"), h("span", { class: "pf-subhint" }, "每次保存前自动快照；回滚不会删除历史。")),
        e.versions
      )
    );
    box.appendChild(form);

    [e.title, e.titleEn, e.summary, e.summaryEn, e.kind, e.date, e.tags, e.references, e.content, e.contentEn].forEach(function (control) {
      control.addEventListener("input", markDraftDirty);
      control.addEventListener("change", markDraftDirty);
    });

    ui.editor = e;
    updateDraftDirtyBadge();
    if (state.draftCheck) renderDraftCheck(state.draftCheck);
    if (state.draftResult) renderDraftPublishResult(state.draftResult);
    renderDraftVersions();
  }

  async function loadDraft(id, options) {
    var opts = options || {};
    var data = await api("draft.get", { id: id });
    var draft = data && data.draft && typeof data.draft === "object" ? data.draft : data;
    if (!draft || typeof draft !== "object" || !draftId(draft)) throw makeError("找不到该草稿。", 404, "");
    var same = state.selectedDraftId === id;
    if (!same) {
      state.draftCheck = null;
      state.draftResult = null;
      state.draftVersions = [];
    }
    state.selectedDraftId = id;
    state.draft = draft;
    state.draftDirty = false;
    renderDraftList();
    renderDraftEditor(draft);
    loadDraftVersions(id);
    if (opts.focusEditor && ui.editor && ui.editor.title) { try { ui.editor.title.focus(); } catch (error) { /* 忽略 */ } }
    return draft;
  }

  async function selectDraft(id) {
    if (state.selectedDraftId === id) return;
    if (state.draftDirty) {
      var answer = await askConfirm({
        kicker: "UNSAVED / 未保存",
        title: "放弃未保存的修改？",
        message: "当前草稿有尚未保存的修改，切换到其他草稿会丢失这些修改。",
        confirmLabel: "放弃修改并切换",
        tone: "danger"
      });
      if (!answer.confirmed) return;
    }
    await loadDraft(id, { focusEditor: true });
  }

  async function saveDraft() {
    if (!state.draft) throw makeError("请先选择或新建一份草稿。", 400, "");
    var currentId = draftId(state.draft);
    var patch = readDraftForm();
    if (currentId) patch.id = currentId;
    var data = await api("draft.save", { draft: patch });
    var saved = data && data.draft && typeof data.draft === "object" ? data.draft : null;
    if (saved) state.draft = Object.assign({}, state.draft || {}, saved);
    var savedId = draftId(state.draft);
    if (!savedId) throw makeError("保存后没有返回草稿标识。", 0, "");
    state.selectedDraftId = savedId;
    state.draftDirty = false;
    updateDraftDirtyBadge();
    loadDraftVersions(savedId);
    ensureDashboard(true).then(function () { state.loaded.profile = true; renderProfile(); }).catch(function () { /* 计数刷新失败不打断保存 */ });
    return state.draft;
  }

  async function newDraftFlow(button) {
    if (state.draftDirty) {
      var discard = await askConfirm({
        kicker: "UNSAVED / 未保存",
        title: "放弃未保存的修改？",
        message: "当前草稿有尚未保存的修改，新建草稿会丢失这些修改。",
        confirmLabel: "放弃修改并新建",
        tone: "danger"
      });
      if (!discard.confirmed) return;
    }
    var templates = state.templates;
    if (!templates) {
      var data = await api("templates");
      templates = Array.isArray(data.templates) ? data.templates : [];
      state.templates = templates;
    }
    if (!templates.length) {
      notify("后端没有返回可用的草稿模板。", "warn");
      return;
    }
    var options = templates.map(function (tpl, index) {
      var value = toText(tpl.id || tpl.kind || "template-" + index);
      return {
        value: value,
        label: toText(tpl.name || tpl.id || "模板") + (tpl.name_en ? " · " + toText(tpl.name_en) : ""),
        hint: [toText(tpl.description), tpl.kind ? "类型：" + kindLabel(tpl.kind) : ""].filter(Boolean).join(" · "),
        checked: index === 0
      };
    });
    var answer = await askConfirm({
      kicker: "NEW DRAFT / 新建",
      title: "新建私有草稿",
      message: "选择一份模板作为起点。草稿只保存在本机，不会进入 posts/ 或 Git；发布需要另行确认。",
      radios: { name: "template", legend: "模板", options: options },
      confirmLabel: "创建草稿",
      focus: "confirm"
    });
    if (!answer.confirmed) return;
    var chosen = null;
    templates.forEach(function (tpl, index) {
      var value = toText(tpl.id || tpl.kind || "template-" + index);
      if (!chosen && value === answer.values.template) chosen = tpl;
    });
    if (!chosen) chosen = templates[0];
    var payload = draftPayloadFromTemplate(chosen, "未命名草稿");
    var result = await api("draft.save", { draft: payload });
    var draft = result && result.draft && typeof result.draft === "object" ? result.draft : null;
    var id = draftId(draft);
    state.draftDirty = false;
    state.selectedDraftId = "";
    state.draft = null;
    state.draftCheck = null;
    state.draftResult = null;
    state.draftVersions = [];
    notify("已从「" + toText(chosen.name || "模板") + "」创建私有草稿。", "success");
    try { await refreshProfile(); } catch (error) { /* 列表刷新失败不影响已创建草稿 */ }
    if (id) await loadDraft(id, { focusEditor: true });
  }

  function versionIdOf(version) {
    if (!version || typeof version !== "object") return "";
    return toText(version.id !== undefined && version.id !== null ? version.id : (version.version_id !== undefined && version.version_id !== null ? version.version_id : ""));
  }

  function renderDraftVersions(message) {
    if (!ui.editor || !ui.editor.versions) return;
    var box = ui.editor.versions;
    clear(box);
    if (message) {
      box.appendChild(h("p", { class: "pf-status is-error", attrs: { role: "status" }, text: message }));
      return;
    }
    if (!state.draftVersions.length) {
      box.appendChild(h("p", { class: "pf-empty pf-empty-sm", text: "还没有版本记录；保存后这里会出现可回滚的历史版本。" }));
      return;
    }
    state.draftVersions.forEach(function (version) {
      var versionId = versionIdOf(version);
      var rollback = actionButton("回滚…", "draft-rollback", function () { return rollbackDraftFlow(version); }, {
        className: "pf-btn-sm",
        attrs: { "data-pf-version-id": versionId }
      });
      if (!versionId) rollback.disabled = true;
      box.appendChild(h("div", { class: "pf-row pf-version-row" },
        h("div", { class: "pf-row-main pf-row-static" },
          h("span", { class: "pf-row-title", text: versionLabel(version) }),
          h("span", { class: "pf-row-meta", text: [formatTime(version.created_at || version.created || ""), toText(version.reason || version.note || "")].filter(Boolean).join(" · ") || "—" })
        ),
        rollback
      ));
    });
  }

  function loadDraftVersions(id) {
    return api("draft.versions", { id: id }).then(function (data) {
      if (state.selectedDraftId !== id) return;
      state.draftVersions = Array.isArray(data.versions) ? data.versions : [];
      renderDraftVersions();
    }, function (error) {
      if (state.selectedDraftId !== id) return;
      state.draftVersions = [];
      renderDraftVersions(errorText(error));
    });
  }

  async function rollbackDraftFlow(version) {
    var versionId = versionIdOf(version);
    if (!versionId) { notify("该版本缺少标识，无法回滚。", "error"); return; }
    var answer = await askConfirm({
      kicker: "ROLLBACK / 回滚草稿",
      title: "回滚草稿到 " + versionLabel(version) + "？",
      message: "将把草稿内容恢复为该版本；当前内容会先被快照保存，历史版本不会删除。回滚只影响私有草稿，不会发布。",
      details: [
        { label: "草稿", value: draftTitle(state.draft) },
        { label: "版本", value: versionLabel(version) },
        { label: "时间", value: formatTime(version.created_at || version.created || "") || "—" },
        { label: "原因", value: toText(version.reason || version.note || "—") }
      ],
      confirmLabel: "确认回滚",
      tone: "warn"
    });
    if (!answer.confirmed) return;
    var id = draftId(state.draft);
    var data = await api("draft.rollback", { id: id, version_id: versionId, confirm: true });
    var restored = data && data.draft && typeof data.draft === "object" ? data.draft : null;
    state.draftCheck = null;
    state.draftResult = null;
    state.draftDirty = false;
    if (restored) state.draft = Object.assign({}, state.draft || {}, restored);
    notify("草稿已回滚到 " + versionLabel(version) + "。", "success");
    try { await loadDraft(id); } catch (error) { /* 下方刷新会重试 */ }
    try { await refreshProfile(); } catch (error) { /* 回滚已成功 */ }
  }

  async function checkDraftFlow() {
    if (!state.draft) { notify("请先选择或新建一份草稿。", "warn"); return; }
    if (state.draftDirty) {
      await saveDraft();
      notify("已自动保存当前修改后再检查。", "info");
    }
    var id = draftId(state.draft);
    if (ui.editor && ui.editor.status) setStatusNode(ui.editor.status, "正在检查草稿…", "loading");
    var data = await api("draft.check", { id: id });
    state.draftCheck = data;
    renderDraftCheck(data);
    if (ui.editor && ui.editor.status) setStatusNode(ui.editor.status, "", "");
  }

  function renderDraftCheck(data) {
    if (!ui.editor || !ui.editor.check) return;
    var box = ui.editor.check;
    clear(box);
    if (!data) return;
    var issues = collectCheckIssues(data);
    var counts = normalizeSummary(data.summary, issues);
    var ok = data.ok !== false && counts.errors === 0;
    var card = h("div", { class: "pf-check-result " + (ok ? "is-ok" : "is-bad"), attrs: { "data-pf-draft-check-result": "" } },
      h("div", { class: "pf-check-head" }, h("h4", { class: "pf-subtitle" }, "检查结果"), summaryChips(counts, ok))
    );
    if (issues.length) appendIssueList(card, issues);
    else card.appendChild(h("p", { class: "pf-check-ok", text: ok ? "检查通过：没有发现阻塞问题。" : "检查未通过，但服务端没有返回具体问题。" }));
    box.appendChild(card);
  }

  function renderDraftPublishResult(data) {
    if (!ui.editor || !ui.editor.result) return;
    var box = ui.editor.result;
    clear(box);
    if (!data) return;
    var card = h("div", { class: "pf-result is-ok", attrs: { "data-pf-draft-publish-result": "" } },
      h("h4", { class: "pf-subtitle" }, "已发布为文章")
    );
    if (data.post_slug) card.appendChild(kv("文章标识", data.post_slug));
    if (data.path) card.appendChild(kv("写入文件", data.path));
    if (data.url) card.appendChild(kv("文章地址", data.url));
    if (data.version_id) card.appendChild(kv("快照版本", data.version_id));
    var extraFiles = (Array.isArray(data.files) ? data.files : []).filter(function (item) {
      var path = typeof item === "string" ? item : toText(item && item.path);
      return path && path !== data.path;
    });
    var files = fileNames(extraFiles);
    if (files) card.appendChild(kv("附加文件", files));
    card.appendChild(h("p", { class: "pf-result-note", text: "发布只写入本机仓库；不会自动 git commit / push / 部署。" }));
    box.appendChild(card);
  }

  async function publishDraftFlow() {
    if (!state.draft) { notify("请先选择或新建一份草稿。", "warn"); return; }
    if (state.draftDirty) {
      await saveDraft();
      notify("已自动保存当前修改。", "info");
    }
    var id = draftId(state.draft);
    var draft = state.draft;
    var answer = await askConfirm({
      kicker: "PUBLISH / 发布文章",
      title: "发布草稿《" + draftTitle(draft) + "》？",
      message: "将把草稿发布为公开文章：写入 posts/ 并生成发布快照。不会自动 git commit / push / 部署；发布后可在版本记录中回滚。",
      details: [
        { label: "标题", value: draftTitle(draft) },
        { label: "类型", value: kindLabel(draft.kind) },
        { label: "日期", value: toText(draft.date) || "（由后端按今天处理）" },
        { label: "英文标题", value: toText(draft.title_en) || "（未填写）" },
        { label: "写入位置", value: "posts/（公开文章）" }
      ],
      note: "发布后文章会进入站点构建范围。请确认内容已检查无误。",
      confirmLabel: "确认发布",
      tone: "warn"
    });
    if (!answer.confirmed) return;
    if (ui.editor && ui.editor.status) setStatusNode(ui.editor.status, "正在发布草稿…", "loading");
    var data = await api("draft.publish", { id: id, confirm: true });
    const workId=localStorage.getItem("note-work:"+id);
    if(workId && data.post_slug && confirm("保存手记关联到原作品？作品仍需单独检查发布。")){
      try {
        await api("interactive.update",{id:workId,metadata:{post:data.post_slug}});
        localStorage.removeItem("note-work:"+id);
      } catch(e){notify("文章已本地发布，关联失败 · "+errorText(e),"error");}
    }
    state.draftResult = data;
    renderDraftPublishResult(data);
    notify("草稿已发布为文章：" + toText(data.post_slug || data.path || ""), "success");
    if (ui.editor && ui.editor.status) setStatusNode(ui.editor.status, "", "");
    try { await refreshProfile(); } catch (error) { /* 发布已成功，列表刷新失败不误报 */ }
  }

  async function openDraftPreview(lang) {
    if (!state.draft) { notify("请先选择或新建一份草稿。", "warn"); return; }
    var id = draftId(state.draft);
    if (!id) { notify("草稿尚未保存，无法预览。", "warn"); return; }
    if (state.draftDirty) {
      await saveDraft();
      notify("已自动保存当前修改后再预览。", "info");
    }
    state.preview = { draftId: id, lang: lang === "en" ? "en" : "zh" };
    openDialog(draftPreviewDlg);
    await loadDraftPreview();
  }

  async function loadDraftPreview() {
    if (!state.preview) return;
    var preview = state.preview;
    var lang = preview.lang === "en" ? "en" : "zh";
    if (ui.previewLang) ui.previewLang.value = lang;
    if (ui.previewTitle) ui.previewTitle.textContent = draftTitle(state.draft) + " · 预览";
    if (ui.previewWarnings) { ui.previewWarnings.hidden = true; clear(ui.previewWarnings); }
    setStatusNode(ui.previewStatus, "正在生成预览…", "loading");
    var data = await api("draft.preview", { id: preview.draftId, lang: lang });
    if (!state.preview || state.preview.lang !== lang || state.preview.draftId !== preview.draftId) return;
    var html = typeof data.html === "string" ? data.html : "";
    if (!html) {
      setStatusNode(ui.previewStatus, "预览没有返回内容。", "error");
      return;
    }
    ui.previewFrame.srcdoc = html;
    var warnings = Array.isArray(data.warnings) ? data.warnings : [];
    if (warnings.length && ui.previewWarnings) {
      ui.previewWarnings.hidden = false;
      appendIssueList(ui.previewWarnings, warnings.map(function (item) { return { level: "warn", message: typeof item === "string" ? item : toText(item && (item.message || item.text) || item) }; }));
    }
    setStatusNode(ui.previewStatus, "预览已生成 · " + (lang === "en" ? "English" : "中文") + " · 只读沙箱（脚本不执行）", "ok");
  }

  /* =====================================================================
   * 文件读取 / 进度
   * ===================================================================== */

  function readFile(file, mode, onProgress) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onprogress = function (event) {
        if (event && event.lengthComputable && event.total > 0 && typeof onProgress === "function") {
          onProgress(Math.min(1, event.loaded / event.total));
        }
      };
      reader.onerror = function () { reject(makeError("读取文件失败：" + toText(file && file.name), 0, "请确认文件仍存在且有读取权限。")); };
      reader.onabort = function () { reject(makeError("已取消读取：" + toText(file && file.name), 0, "")); };
      reader.onload = function () {
        if (typeof onProgress === "function") onProgress(1);
        var result = reader.result;
        if (mode === "base64") {
          var text = typeof result === "string" ? result : "";
          var comma = text.indexOf(",");
          resolve(comma >= 0 ? text.slice(comma + 1) : text);
        } else {
          resolve(typeof result === "string" ? result : "");
        }
      };
      try {
        if (mode === "base64") reader.readAsDataURL(file);
        else reader.readAsText(file, "utf-8");
      } catch (error) {
        reject(makeError("无法读取文件：" + toText(file && file.name), 0, ""));
      }
    });
  }

  function makeProgress() {
    var bar = h("span", { class: "pf-progress-bar" });
    var node = h("div", { class: "pf-progress", attrs: { role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": "0", "aria-label": "处理进度" } }, bar);
    node.hidden = true;
    return { node: node, bar: bar };
  }

  function setProgress(progress, fraction, label) {
    if (!progress) return;
    if (fraction === null || fraction === undefined) {
      progress.node.hidden = true;
      progress.node.classList.remove("is-indeterminate");
      progress.bar.style.width = "0%";
      return;
    }
    progress.node.hidden = false;
    if (label) progress.node.setAttribute("aria-label", label);
    if (fraction < 0) {
      progress.node.classList.add("is-indeterminate");
      progress.node.removeAttribute("aria-valuenow");
      progress.bar.style.width = "";
      return;
    }
    var pct = Math.max(0, Math.min(100, Math.round(fraction * 100)));
    progress.node.classList.remove("is-indeterminate");
    progress.node.setAttribute("aria-valuenow", String(pct));
    progress.bar.style.width = pct + "%";
  }

  function filePathOf(file) {
    return toText(file && (file.webkitRelativePath || file.name)) || "file";
  }

  function fileCountText(files) {
    var list = Array.prototype.slice.call(files || []);
    var total = list.reduce(function (sum, file) { return sum + (Number(file.size) || 0); }, 0);
    return list.length + " 个文件 · " + formatBytes(total);
  }

  /* =====================================================================
   * 分区二：收件箱
   * ===================================================================== */

  function inboxKindLabel(kind) {
    var key = toText(kind);
    for (var i = 0; i < INBOX_KINDS.length; i++) {
      if (INBOX_KINDS[i].id === key) return INBOX_KINDS[i].label;
    }
    return key || "条目";
  }

  function inboxKindTone(kind) {
    if (kind === "image") return "ok";
    if (kind === "reference") return "info";
    if (kind === "draft") return "muted";
    return "warn";
  }

  function entryId(entry) {
    return toText(entry && (entry.id || entry.entry_id));
  }

  function entryTitle(entry) {
    var title = toText(entry && (entry.title || entry.text || entry.source_url || entry.id));
    if (!title) return "（无标题）";
    return title.length > 60 ? title.slice(0, 60) + "…" : title;
  }

  function buildInboxPanel() {
    var kind = h("select", { class: "pf-input", attrs: { "data-pf-field": "inbox-kind" } },
      INBOX_KINDS.map(function (item) { return h("option", { value: item.id, text: item.label }); })
    );
    kind.value = "inspiration";
    var title = h("input", { type: "text", class: "pf-input", placeholder: "标题（图片可留空，默认用文件名）", attrs: { "data-pf-field": "inbox-title", autocomplete: "off", maxlength: "200" } });
    var text = h("textarea", { class: "pf-input", rows: "4", placeholder: "灵感、摘录或草稿内容…", attrs: { "data-pf-field": "inbox-text" } });
    var sourceUrl = h("input", { type: "url", class: "pf-input", placeholder: "来源网址（仅 http/https 会显示为可点击链接）", attrs: { "data-pf-field": "inbox-source", autocomplete: "off" } });
    var tags = h("input", { type: "text", class: "pf-input", placeholder: "标签一, 标签二", attrs: { "data-pf-field": "inbox-tags", autocomplete: "off" } });
    var file = h("input", { type: "file", class: "pf-file", accept: "image/*", attrs: { "data-pf-field": "inbox-file" } });
    var hint = h("p", { class: "pf-card-hint", attrs: { "data-pf-inbox-hint": "" } });
    var status = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "inbox-form" } });
    var progress = makeProgress();
    var submit = actionButton("添加到收件箱", "inbox-add", addInboxFlow, { className: "pf-btn-primary" });
    var textField = field("内容", text, null, "pf-span-2");
    var sourceField = field("来源链接", sourceUrl, "可选；仅 http/https 链接会渲染为可点击链接。", "pf-span-2");
    var imageField = field("图片文件", file, "图片会存入素材库并关联 asset_id；不会自动公开。", "pf-span-2");
    var form = h("form", { class: "pf-form", novalidate: true, on: { submit: function (event) { event.preventDefault(); } } },
      h("div", { class: "pf-form-grid" },
        field("类型", kind, "图片会自动进入素材库；其余条目可稍后转为私有草稿。"),
        field("标题", title),
        textField,
        sourceField,
        imageField,
        field("标签", tags, "用逗号分隔。", "pf-span-2")
      ),
      hint, progress.node, status,
      h("div", { class: "pf-form-actions" }, submit)
    );

    ui.inbox = { kind: kind, title: title, text: text, sourceUrl: sourceUrl, tags: tags, file: file, hint: hint, status: status, progress: progress, submit: submit, textField: textField, sourceField: sourceField, imageField: imageField };
    ui.inboxCount = h("span", { class: "pf-count-badge", attrs: { "data-pf-inbox-count": "" } });
    ui.inboxList = h("div", { class: "pf-list", attrs: { "data-pf-inbox": "", "data-pf-list": "inbox" } });
    var refreshBtn = actionButton("↻ 刷新", "inbox-refresh", async function () { await refreshInbox(); notify("收件箱已刷新。", "success"); }, { className: "pf-btn-sm pf-btn-ghost" });

    kind.addEventListener("change", updateInboxFields);
    updateInboxFields();

    return h("div", { class: "pf-inbox-layout" },
      h("section", { class: "pf-card" },
        h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "添加条目"), h("p", { class: "pf-card-hint" }, "收件箱保存在本机 state/inbox.json；不公开、不进入 Git。"))),
        form
      ),
      h("section", { class: "pf-card" },
        h("div", { class: "pf-card-head" },
          h("div", { class: "pf-card-title-row" }, h("h3", { class: "pf-card-title" }, "收件箱"), ui.inboxCount),
          h("div", { class: "pf-card-actions" }, refreshBtn)
        ),
        h("p", { class: "pf-card-hint" }, "灵感、参考文献、图片与草稿先收进来；需要时再转为私有草稿或素材。"),
        h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "inbox" } }),
        ui.inboxList
      )
    );
  }

  function updateInboxFields() {
    if (!ui.inbox) return;
    var kind = ui.inbox.kind.value;
    var isImage = kind === "image";
    ui.inbox.textField.hidden = isImage;
    ui.inbox.sourceField.hidden = kind !== "reference";
    ui.inbox.imageField.hidden = !isImage;
    var hints = {
      inspiration: "灵感以文本保存；之后可一键转为私有草稿。",
      reference: "参考文献可附来源链接；之后可一键转为私有草稿（含参考文献）。",
      image: "图片会先存入素材库并关联 asset_id；不会公开，可在素材库中显式选择公开。",
      draft: "草稿条目只是文本记录；转为草稿后会生成真正的私有草稿，可继续编辑、预览与发布。"
    };
    ui.inbox.hint.textContent = hints[kind] || "";
  }

  function renderInbox() {
    if (!ui.inboxList) return;
    var entries = state.inbox || [];
    if (ui.inboxCount) ui.inboxCount.textContent = String(entries.length);
    clear(ui.inboxList);
    if (!entries.length) {
      ui.inboxList.appendChild(h("p", { class: "pf-empty", text: "收件箱还是空的。在左侧添加一条灵感、参考文献、图片或草稿。" }));
      return;
    }
    entries.forEach(function (entry) {
      var kind = toText(entry.kind || "inspiration");
      var id = entryId(entry);
      var actions = h("div", { class: "pf-item-actions" });
      var promote = actionButton(kind === "image" ? "转为素材" : "转为草稿", "inbox-promote", function () { return promoteEntryFlow(entry); }, { className: "pf-btn-sm", attrs: { "data-pf-id": id } });
      var remove = actionButton("删除…", "inbox-delete", function () { return deleteInboxFlow(entry); }, { className: "pf-btn-sm pf-btn-danger", attrs: { "data-pf-id": id } });
      actions.appendChild(promote);
      actions.appendChild(remove);

      var head = h("div", { class: "pf-item-head" },
        badge(inboxKindLabel(kind), inboxKindTone(kind)),
        h("strong", { class: "pf-item-title", text: toText(entry.title) || "（无标题）" }),
        h("span", { class: "pf-item-time", text: formatTime(entry.created_at || entry.updated_at || "") })
      );
      var body = h("div", { class: "pf-item-body" }, head);
      if (entry.text) body.appendChild(h("p", { class: "pf-item-text", text: toText(entry.text) }));
      var meta = h("div", { class: "pf-item-meta" });
      if (entry.promoted && typeof entry.promoted === "object") {
        meta.appendChild(badge("已转" + (entry.promoted.type === "asset" ? "素材" : "草稿"), "info"));
      }
      parseTags(entry.tags).forEach(function (tag) { meta.appendChild(badge(tag, "muted")); });
      if (entry.asset_id) meta.appendChild(h("span", { class: "pf-mono pf-muted", text: "素材 " + toText(entry.asset_id) }));
      if (entry.source_url) {
        if (isHttpUrl(entry.source_url)) {
          meta.appendChild(h("a", { class: "pf-link", href: toText(entry.source_url).trim(), target: "_blank", rel: "noopener noreferrer" }, "来源链接 ↗"));
        } else {
          meta.appendChild(h("span", { class: "pf-mono pf-muted", text: toText(entry.source_url) }));
        }
      }
      if (meta.childNodes.length) body.appendChild(meta);
      ui.inboxList.appendChild(h("article", { class: "pf-item", attrs: { "data-pf-entry-id": id } }, body, actions));
    });
  }

  async function refreshInbox() {
    var data = await api("inbox.list");
    state.inbox = Array.isArray(data.entries) ? data.entries : [];
    state.inboxLoaded = true;
    renderInbox();
    updateCounts();
    return state.inbox;
  }

  async function loadInbox(options) {
    var opts = options || {};
    if (state.inboxLoaded && !opts.force) {
      renderInbox();
      return true;
    }
    setPanelStatus("inbox", "正在读取收件箱…", "loading");
    showLoading(ui.inboxList, "正在读取收件箱…");
    try {
      await refreshInbox();
      setPanelStatus("inbox", "", "");
      return true;
    } catch (error) {
      setPanelStatus("inbox", errorText(error), "error");
      showEmpty(ui.inboxList, "读取收件箱失败：" + errorText(error));
      notify(errorText(error), "error");
      return false;
    }
  }

  function resetInboxForm() {
    if (!ui.inbox) return;
    ui.inbox.title.value = "";
    ui.inbox.text.value = "";
    ui.inbox.sourceUrl.value = "";
    ui.inbox.tags.value = "";
    try { ui.inbox.file.value = ""; } catch (error) { /* 忽略 */ }
  }

  async function addInboxFlow() {
    if (!ui.inbox) return;
    var kind = ui.inbox.kind.value;
    var title = ui.inbox.title.value.trim();
    var text = ui.inbox.text.value.trim();
    var sourceUrl = ui.inbox.sourceUrl.value.trim();
    var tags = parseTags(ui.inbox.tags.value);
    var status = ui.inbox.status;
    if (kind === "image") {
      var file = ui.inbox.file.files && ui.inbox.file.files[0];
      if (!file) {
        setStatusNode(status, "请选择一张图片后再添加。", "error");
        notify("请选择要添加的图片。", "warn");
        try { ui.inbox.file.focus(); } catch (error) { /* 忽略 */ }
        return;
      }
      var limit = state.limits.import_bytes || IMPORT_LIMIT;
      if (file.size > limit) {
        setStatusNode(status, "图片过大：" + formatBytes(file.size) + "，单文件上限 " + formatBytes(limit) + "。", "error");
        notify("图片过大，未添加。", "error");
        return;
      }
      setStatusNode(status, "正在读取图片 " + file.name + "（" + formatBytes(file.size) + "）…", "loading");
      setProgress(ui.inbox.progress, 0, "读取图片");
      var base64 = await readFile(file, "base64", function (fraction) {
        setProgress(ui.inbox.progress, fraction, "读取图片");
        setStatusNode(status, "正在读取图片 " + file.name + " · " + Math.round(fraction * 100) + "%", "loading");
      });
      setProgress(ui.inbox.progress, -1, "保存图片");
      setStatusNode(status, "正在保存到收件箱与素材库…", "loading");
      var data = await api("inbox.add", {
        entry: { kind: "image", title: title || file.name, text: text, tags: tags, source_url: sourceUrl, filename: file.name },
        data_base64: base64,
        filename: file.name
      });
      setProgress(ui.inbox.progress, null);
      notify("图片已加入收件箱" + (data && data.asset ? "，并存入素材库" : "") + "。", "success");
    } else {
      if (!title && !text) {
        setStatusNode(status, "请至少填写标题或内容。", "error");
        notify("请至少填写标题或内容。", "warn");
        try { ui.inbox.title.focus(); } catch (error) { /* 忽略 */ }
        return;
      }
      setStatusNode(status, "正在保存到收件箱…", "loading");
      await api("inbox.add", { entry: { kind: kind, title: title, text: text, tags: tags, source_url: sourceUrl } });
      notify("已加入收件箱。", "success");
    }
    resetInboxForm();
    setStatusNode(status, "已添加到收件箱。", "ok");
    await refreshInbox();
    ensureDashboard(true).then(updateCounts).catch(function () { /* 计数稍后刷新 */ });
  }

  async function promoteEntryFlow(entry) {
    var kind = toText(entry.kind || "inspiration");
    var isImage = kind === "image";
    var answer = await askConfirm({
      kicker: "PROMOTE / 转入",
      title: isImage ? "把这条图片转为素材？" : "把这条收件箱条目转为私有草稿？",
      message: isImage ? "将把图片加入素材库（仍为私有，不会自动公开）。" : "将生成一份私有草稿；不会写入 posts/，也不会公开。",
      details: [
        { label: "条目", value: entryTitle(entry) },
        { label: "类型", value: inboxKindLabel(kind) }
      ],
      confirmLabel: isImage ? "转为素材" : "转为草稿",
      focus: "confirm"
    });
    if (!answer.confirmed) return;
    var data = await api("inbox.promote", { id: entryId(entry) });
    if (data && data.asset) notify("已转为素材：" + toText(data.asset.title || data.asset.original_name || data.asset.id), "success");
    else if (data && data.draft) notify("已转为私有草稿：" + draftTitle(data.draft), "success");
    else notify("已转为" + (isImage ? "素材" : "私有草稿") + "。", "success");
    await refreshInbox();
    ensureDashboard(true).then(updateCounts).catch(function () { /* 计数稍后刷新 */ });
  }

  async function deleteInboxFlow(entry) {
    var answer = await askConfirm({
      kicker: "DELETE / 删除条目",
      title: "删除收件箱条目「" + entryTitle(entry) + "」？",
      message: "删除后无法恢复。若条目关联素材，素材本身不会被删除，仍保留在素材库中。",
      details: [
        { label: "类型", value: inboxKindLabel(entry.kind) },
        { label: "创建时间", value: formatTime(entry.created_at || "") || "—" }
      ],
      confirmLabel: "确认删除",
      tone: "danger"
    });
    if (!answer.confirmed) return;
    await api("inbox.delete", { id: entryId(entry), confirm: true });
    notify("已删除收件箱条目。", "success");
    await refreshInbox();
    ensureDashboard(true).then(updateCounts).catch(function () { /* 计数稍后刷新 */ });
  }

  /* =====================================================================
   * 分区三：素材库
   * ===================================================================== */

  var MEDIA_KIND_LABELS = {
    image: "图片", audio: "音频", video: "视频", pdf: "PDF", epub: "EPUB", score: "乐谱", other: "其他"
  };

  function assetKindLabel(kind) {
    var key = toText(kind).toLowerCase();
    return MEDIA_KIND_LABELS[key] || key || "文件";
  }

  function assetTitle(asset) {
    if (!asset) return "未命名素材";
    return toText(asset.title || asset.original_name || asset.id) || "未命名素材";
  }

  function assetHasDerivative(asset) {
    var derivative = asset && asset.derivative && typeof asset.derivative === "object" ? asset.derivative : null;
    return !!(derivative && derivative.skipped !== true && derivative.status !== "skipped");
  }

  function assetRefs(asset) {
    if (!asset) return [];
    if (Array.isArray(asset.references) && asset.references.length) return asset.references;
    var refs = state.media.references || {};
    var list = Array.isArray(refs.assets) ? refs.assets : [];
    var found = [];
    list.forEach(function (item) {
      if (item === null || item === undefined) return;
      if (typeof item === "string") {
        if (item === asset.id) found.push("（被引用）");
        return;
      }
      if (typeof item !== "object") return;
      var id = toText(item.id || item.asset_id || item.asset || "");
      if (id !== asset.id) return;
      if (Array.isArray(item.references)) found = found.concat(item.references);
      else if (Array.isArray(item.refs)) found = found.concat(item.refs);
      else if (Array.isArray(item.paths)) found = found.concat(item.paths);
      else if (item.path || item.file || item.source) found.push(item.path || item.file || item.source);
      else found.push("（被引用）");
    });
    return found;
  }

  function refText(item) {
    if (item === null || item === undefined) return "";
    if (typeof item === "string") return item;
    if (typeof item === "object") return toText(item.path || item.file || item.source || item.article || item.slug || item.ref || "");
    return toText(item);
  }

  function orphanIds() {
    var refs = state.media.references || {};
    if (Array.isArray(refs.orphans)) return refs.orphans.map(function (item) { return typeof item === "object" && item ? toText(item.id || item.asset_id || "") : toText(item); });
    if (Array.isArray(state.media.report && state.media.report.orphans)) return state.media.report.orphans.map(function (item) { return typeof item === "object" && item ? toText(item.id || item.asset_id || "") : toText(item); });
    return [];
  }

  function buildMediaPanel() {
    var fileInput = h("input", { type: "file", class: "pf-file", multiple: true, attrs: { "data-pf-field": "media-files" } });
    var titleInput = h("input", { type: "text", class: "pf-input", placeholder: "标题（可选；仅单文件上传时生效）", attrs: { "data-pf-field": "media-title", autocomplete: "off" } });
    var tagsInput = h("input", { type: "text", class: "pf-input", placeholder: "标签一, 标签二（可选）", attrs: { "data-pf-field": "media-tags", autocomplete: "off" } });
    var selectedInfo = h("p", { class: "pf-card-hint", attrs: { "data-pf-media-selected": "" } }, "可一次选择多个文件（图片 / 音频 / 视频 / PDF / EPUB / 乐谱等）。");
    var status = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "media-upload" } });
    var progress = makeProgress();
    var uploadBtn = actionButton("上传到素材库", "media-upload", uploadMediaFlow, { className: "pf-btn-primary" });
    fileInput.addEventListener("change", function () {
      var files = fileInput.files;
      selectedInfo.textContent = files && files.length ? "已选择 " + fileCountText(files) + "；点击「上传到素材库」开始读取并上传。" : "可一次选择多个文件（图片 / 音频 / 视频 / PDF / EPUB / 乐谱等）。";
    });
    var uploadForm = h("form", { class: "pf-form", novalidate: true, on: { submit: function (event) { event.preventDefault(); } } },
      h("div", { class: "pf-form-grid" },
        field("选择文件（可多选）", fileInput, null, "pf-span-2"),
        field("标题", titleInput),
        field("标签", tagsInput)
      ),
      selectedInfo, progress.node, status,
      h("div", { class: "pf-form-actions" }, uploadBtn)
    );

    ui.media = {
      fileInput: fileInput, title: titleInput, tags: tagsInput, selectedInfo: selectedInfo,
      status: status, progress: progress, uploadBtn: uploadBtn, report: null, list: null
    };
    ui.media.report = h("div", { class: "pf-media-report", attrs: { "data-pf-media-report": "" } });
    ui.media.search = h("input", { type: "search", class: "pf-input pf-search", placeholder: "搜索标题、文件名、标签或 ID…", attrs: { "aria-label": "搜索素材", "data-pf-field": "media-search", autocomplete: "off" } });
    ui.media.kindFilter = h("select", { class: "pf-input pf-filter", attrs: { "aria-label": "按类型筛选素材", "data-pf-field": "media-kind-filter" } },
      h("option", { value: "" }, "全部类型"),
      ["image", "audio", "video", "pdf", "epub", "score", "other"].map(function (key) { return h("option", { value: key, text: assetKindLabel(key) }); })
    );
    ui.media.count = h("span", { class: "pf-count-badge", attrs: { "data-pf-media-count": "" } });
    ui.media.list = h("div", { class: "pf-media-list", attrs: { "data-pf-media": "", "data-pf-list": "media" } });
    ui.media.search.addEventListener("input", renderMediaList);
    ui.media.kindFilter.addEventListener("change", renderMediaList);
    var refreshBtn = actionButton("↻ 刷新", "media-refresh", async function () { await refreshMedia(); notify("素材库已刷新。", "success"); }, { className: "pf-btn-sm pf-btn-ghost" });

    return h("div", { class: "pf-stack" },
      h("div", { class: "pf-media-top" },
        h("section", { class: "pf-card" },
          h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "上传素材"), h("p", { class: "pf-card-hint" }, "源件私有保存在 state/media；不会自动公开。上传只写入本机，不联网。"))),
          uploadForm
        ),
        h("section", { class: "pf-card" },
          h("div", { class: "pf-card-head" },
            h("div", null, h("h3", { class: "pf-card-title" }, "体积与公开状态"), h("p", { class: "pf-card-hint" }, "公开副本位于 static/portfolio/；源件永不自动公开。")),
            h("div", { class: "pf-card-actions" }, refreshBtn)
          ),
          h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "media" } }),
          ui.media.report
        )
      ),
      h("section", { class: "pf-card" },
        h("div", { class: "pf-card-head" },
          h("div", { class: "pf-card-title-row" }, h("h3", { class: "pf-card-title" }, "素材列表"), ui.media.count),
          h("div", { class: "pf-card-actions pf-toolbar" }, ui.media.search, ui.media.kindFilter)
        ),
        h("p", { class: "pf-card-hint" }, "「选择公开…」会让你明确选择公开原始文件还是派生版本；默认只保存在本机素材库。"),
        ui.media.list
      )
    );
  }

  function renderMediaReport() {
    var box = ui.media && ui.media.report;
    if (!box) return;
    clear(box);
    var report = state.media.report || {};
    var refs = state.media.references || {};
    var orphanList = orphanIds();
    var missing = Array.isArray(refs.missing) ? refs.missing : [];
    var publicLimit = state.limits.public_file_bytes || DEFAULT_PUBLIC_LIMIT;
    var tiles = [
      { label: "素材总计", value: formatBytes(report.total_bytes !== undefined ? report.total_bytes : null) },
      { label: "公开副本", value: formatBytes(report.public_bytes !== undefined ? report.public_bytes : null) },
      { label: "素材数", value: statValue(report.count !== undefined ? report.count : state.media.assets.length) },
      { label: "已公开", value: statValue(report.public_count !== undefined ? report.public_count : null) },
      { label: "孤儿素材", value: String(orphanList.length || (typeof report.orphans === "number" ? report.orphans : 0)), tone: orphanList.length ? "warn" : "" }
    ];
    var grid = h("div", { class: "pf-report-grid" });
    tiles.forEach(function (tile) {
      grid.appendChild(h("div", { class: "pf-report-tile" + (tile.tone ? " is-" + tile.tone : "") },
        h("span", { class: "pf-report-value", text: tile.value }),
        h("span", { class: "pf-report-label", text: tile.label })
      ));
    });
    box.appendChild(grid);

    var notes = h("div", { class: "pf-notes" });
    notes.appendChild(h("p", { class: "pf-note" }, h("strong", { text: "25 MiB 提醒：" }), "单文件公开上限为 " + formatBytes(publicLimit) + "（Cloudflare Pages 限制）。超过上限的素材不能直接公开：请先「压缩」生成派生版本后公开派生版，或降低体积；Studio 不会自动上传 R2，也不会自动公开任何素材。"));
    if (report.over_limit === true) notes.appendChild(h("p", { class: "pf-note is-warn", text: "体积报告提示：存在超过 " + formatBytes(publicLimit) + " 的素材，请检查上方列表中的体积并先压缩。" }));
    else if (Array.isArray(report.over_limit) && report.over_limit.length) {
      var over = report.over_limit.map(function (item) { return typeof item === "object" && item ? toText(item.message || item.title || item.original_name || item.asset_id || "") : toText(item); }).filter(Boolean);
      notes.appendChild(h("p", { class: "pf-note is-warn", text: "超过 " + formatBytes(publicLimit) + " 的素材：" + (over.join("；") || "存在超限项") + " 请先压缩或不要公开。" }));
    }
    if (orphanList.length) {
      var names = orphanList.map(function (id) {
        var match = state.media.assets.filter(function (item) { return toText(item.id) === id; })[0];
        return match ? assetTitle(match) : id;
      });
      notes.appendChild(h("p", { class: "pf-note is-warn", text: "孤儿素材（未被文章 / 作品引用）：" + names.join("、") + "。孤儿不一定需要删除；请自行判断。" }));
    }
    if (missing.length) {
      notes.appendChild(h("p", { class: "pf-note is-warn", text: "引用缺失：" + missing.map(function (item) {
        if (typeof item === "string") return item;
        if (!item || typeof item !== "object") return toText(item);
        return [toText(item.path || item.ref || item.id || ""), toText(item.source || ""), toText(item.reason || "")].filter(Boolean).join(" · ");
      }).join("；") + "。请检查正文或作品中的素材引用。" }));
    }
    box.appendChild(notes);
  }

  function mediaMatches(asset, query, kind) {
    if (kind && toText(asset.kind).toLowerCase() !== kind) return false;
    if (!query) return true;
    var haystack = [asset.title, asset.original_name, asset.id, asset.ext, parseTags(asset.tags).join(" "), asset.note].map(toText).join(" ").toLowerCase();
    return haystack.indexOf(query) >= 0;
  }

  function renderMediaList() {
    if (!ui.media || !ui.media.list) return;
    var assets = state.media.assets || [];
    var query = toText(ui.media.search && ui.media.search.value).trim().toLowerCase();
    var kind = toText(ui.media.kindFilter && ui.media.kindFilter.value);
    var visible = assets.filter(function (asset) { return mediaMatches(asset, query, kind); });
    if (ui.media.count) ui.media.count.textContent = visible.length === assets.length ? String(assets.length) : visible.length + " / " + assets.length;
    var box = ui.media.list;
    clear(box);
    if (!assets.length) {
      box.appendChild(h("p", { class: "pf-empty", text: "素材库还是空的。在上方选择文件上传（可多选）；源件只保存在本机，不会自动公开。" }));
      return;
    }
    if (!visible.length) {
      box.appendChild(h("p", { class: "pf-empty", text: "没有符合筛选条件的素材。" }));
      return;
    }
    var orphans = orphanIds();
    visible.forEach(function (asset) {
      var id = toText(asset.id);
      var kindKey = toText(asset.kind).toLowerCase();
      var isOrphan = orphans.indexOf(id) >= 0;
      var refs = assetRefs(asset).map(refText).filter(Boolean);
      var publicInfo = asset.public && typeof asset.public === "object" ? asset.public : null;
      var derivative = asset.derivative && typeof asset.derivative === "object" ? asset.derivative : null;
      var hasDerivative = assetHasDerivative(asset);
      var thumb;
      if (kindKey === "image") {
        thumb = h("div", { class: "pf-media-thumb" }, h("img", { src: mediaPreviewUrl(id, hasDerivative ? "derivative" : "original"), alt: "", loading: "lazy" }));
      } else {
        var glyph = kindKey === "audio" ? "AUD" : kindKey === "video" ? "VID" : kindKey === "pdf" ? "PDF" : kindKey === "epub" ? "EPUB" : kindKey === "score" ? "SCORE" : "FILE";
        thumb = h("div", { class: "pf-media-thumb is-glyph", attrs: { "aria-hidden": "true" } }, h("span", { text: glyph }));
      }

      var badges = h("div", { class: "pf-item-meta" },
        badge(assetKindLabel(kindKey), "muted"),
        publicInfo ? badge("已公开", "ok") : badge("未公开", "muted"),
        hasDerivative ? badge("有派生版本", "info") : null,
        isOrphan ? badge("孤儿", "warn") : null,
        refs.length ? badge("引用 " + refs.length, "muted") : badge("未被引用", "muted")
      );
      var info = h("div", { class: "pf-media-info" },
        h("div", { class: "pf-item-head" },
          h("strong", { class: "pf-item-title", text: assetTitle(asset) }),
          h("span", { class: "pf-item-time", text: formatTime(asset.created_at || "") })
        ),
        h("p", { class: "pf-item-text pf-mono", text: [toText(asset.original_name || asset.ext || ""), formatBytes(asset.size), derivative && derivative.width && derivative.height ? derivative.width + "×" + derivative.height : ""].filter(Boolean).join(" · ") }),
        badges
      );
      if (publicInfo) {
        var publicPath = toText(publicInfo.path || "");
        var publicUrl = toText(publicInfo.url || "");
        var publicLine = h("p", { class: "pf-media-line" },
          h("strong", { text: "公开副本：" }),
          h("span", { class: "pf-mono", text: [publicPath, publicInfo.variant === "derivative" ? "派生版本" : "原始文件", formatBytes(publicInfo.size)].filter(Boolean).join(" · ") })
        );
        if (/^\/(?!\/)/.test(publicUrl)) {
          publicLine.appendChild(document.createTextNode(" "));
          publicLine.appendChild(h("a", { class: "pf-link", href: publicUrl, target: "_blank", rel: "noopener", attrs: { "data-pf-action": "media-open-public" } }, "查看公开文件 ↗"));
        }
        info.appendChild(publicLine);
      }
      if (derivative) {
        var skipped = derivative.skipped === true || derivative.status === "skipped";
        var derivativeText = skipped
          ? "未压缩：" + toText(derivative.note || derivative.reason || "后端跳过（缺少依赖或类型不支持）")
          : "派生版本：" + [toText(derivative.kind || derivative.mime || ""), formatBytes(derivative.size), toText(derivative.note || derivative.compression || "")].filter(Boolean).join(" · ");
        info.appendChild(h("p", { class: "pf-media-line " + (skipped ? "is-muted" : "") }, h("span", { text: derivativeText })));
      }
      if (refs.length) {
        info.appendChild(h("p", { class: "pf-media-line is-muted", title: refs.join("\n") }, h("span", { text: "引用位置：" + refs.slice(0, 4).join("、") + (refs.length > 4 ? " 等 " + refs.length + " 处" : "") })));
      }
      if (asset.note) info.appendChild(h("p", { class: "pf-media-line is-muted", text: "备注：" + toText(asset.note) }));

      var actions = h("div", { class: "pf-item-actions pf-media-actions" });
      actions.appendChild(actionButton("预览", "media-preview", function () { openMediaPreview(asset); }, { className: "pf-btn-sm", attrs: { "data-pf-id": id } }));
      if (kindKey === "pdf" || kindKey === "epub") {
        actions.appendChild(h("a", { class: "pf-btn pf-btn-sm", href: mediaPreviewUrl(id, "original"), target: "_blank", rel: "noopener", attrs: { "data-pf-action": "media-open-doc", "data-pf-id": id } }, "打开 " + (kindKey === "pdf" ? "PDF" : "EPUB") + " ↗"));
      }
      actions.appendChild(actionButton("压缩…", "media-compress", function () { return compressMediaFlow(asset); }, { className: "pf-btn-sm", attrs: { "data-pf-id": id } }));
      if (publicInfo) {
        actions.appendChild(actionButton("取消公开…", "media-unselect-public", function () { return unselectPublicFlow(asset); }, { className: "pf-btn-sm pf-btn-danger", attrs: { "data-pf-id": id } }));
      } else {
        actions.appendChild(actionButton("选择公开…", "media-select-public", function () { return selectPublicFlow(asset); }, { className: "pf-btn-sm pf-btn-warn", attrs: { "data-pf-id": id } }));
      }
      actions.appendChild(actionButton("删除…", "media-delete", function () { return deleteMediaFlow(asset); }, { className: "pf-btn-sm pf-btn-danger", attrs: { "data-pf-id": id } }));

      box.appendChild(h("article", { class: "pf-media-item" + (publicInfo ? " is-public" : ""), attrs: { "data-pf-asset-id": id } },
        thumb,
        h("div", { class: "pf-media-body" }, info, actions)
      ));
    });
  }

  async function refreshMedia() {
    var data = await api("media.list");
    state.media.assets = Array.isArray(data.assets) ? data.assets : [];
    state.media.report = data.report && typeof data.report === "object" ? data.report : {};
    state.media.references = data.references && typeof data.references === "object" ? data.references : {};
    state.media.loaded = true;
    state.mediaRefs = state.media.references;
    renderMediaReport();
    renderMediaList();
    updateCounts();
    return state.media.assets;
  }

  async function loadMedia(options) {
    var opts = options || {};
    if (state.media.loaded && !opts.force) {
      renderMediaReport();
      renderMediaList();
      return true;
    }
    setPanelStatus("media", "正在读取素材库…", "loading");
    showLoading(ui.media.list, "正在读取素材库…");
    try {
      await refreshMedia();
      setPanelStatus("media", "", "");
      return true;
    } catch (error) {
      setPanelStatus("media", errorText(error), "error");
      showEmpty(ui.media.list, "读取素材库失败：" + errorText(error));
      notify(errorText(error), "error");
      return false;
    }
  }

  async function uploadMediaFlow() {
    if (!ui.media) return;
    var files = Array.prototype.slice.call(ui.media.fileInput.files || []);
    var status = ui.media.status;
    if (!files.length) {
      setStatusNode(status, "请先选择要上传的文件（可多选）。", "error");
      notify("请先选择要上传的文件。", "warn");
      try { ui.media.fileInput.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    var title = ui.media.title.value.trim();
    var tags = parseTags(ui.media.tags.value);
    var total = files.length;
    var added = 0;
    var duplicates = 0;
    var failed = [];
    var limit = state.limits.import_bytes || IMPORT_LIMIT;
    setProgress(ui.media.progress, 0, "读取文件");
    for (var i = 0; i < total; i++) {
      var file = files[i];
      var label = "正在读取 " + (i + 1) + "/" + total + " · " + file.name;
      if (file.size > limit) {
        failed.push(file.name + "（" + formatBytes(file.size) + "，超过单文件上限 " + formatBytes(limit) + "）");
        continue;
      }
      var base64 = await readFile(file, "base64", (function (position, current) {
        return function (fraction) {
          setProgress(ui.media.progress, (position + fraction) / total, "读取文件");
          setStatusNode(status, "正在读取 " + (position + 1) + "/" + total + " · " + current.name + " · " + Math.round(fraction * 100) + "%", "loading");
        };
      })(i, file));
      setStatusNode(status, "正在上传 " + (i + 1) + "/" + total + " · " + file.name + "（" + formatBytes(file.size) + "）…", "loading");
      setProgress(ui.media.progress, (i + 0.92) / total, "上传文件");
      try {
        var payload = { filename: file.name, data_base64: base64 };
        if (title && total === 1) payload.title = title;
        if (tags.length) payload.tags = tags;
        var data = await api("media.add", payload);
        if (data && data.duplicate) duplicates += 1;
        else added += 1;
      } catch (error) {
        failed.push(file.name + "：" + errorText(error));
      }
    }
    setProgress(ui.media.progress, null);
    var parts = [];
    if (added) parts.push("新增 " + added + " 个");
    if (duplicates) parts.push("重复 " + duplicates + " 个（SHA-256 已存在，未重复保存）");
    if (failed.length) parts.push("失败 " + failed.length + " 个");
    var summary = "上传完成：" + (parts.join("，") || "没有文件被处理") + "。";
    if (failed.length) {
      setStatusNode(status, summary + " " + failed.join("；"), "error");
      notify(summary, "warn");
    } else {
      setStatusNode(status, summary, "ok");
      notify(summary, "success");
    }
    try { ui.media.fileInput.value = ""; } catch (error) { /* 忽略 */ }
    ui.media.selectedInfo.textContent = "可一次选择多个文件（图片 / 音频 / 视频 / PDF / EPUB / 乐谱等）。";
    await refreshMedia();
    ensureDashboard(true).then(updateCounts).catch(function () { /* 计数稍后刷新 */ });
  }

  async function compressMediaFlow(asset) {
    var id = toText(asset.id);
    var answer = await askConfirm({
      kicker: "COMPRESS / 压缩",
      title: "为素材「" + assetTitle(asset) + "」生成压缩派生版本？",
      message: "将生成或更新派生版本（derivative），原始源件始终保留、可回退。图片会去 EXIF、最长边 2000、JPEG q82 或 WebP；音频 / 视频依赖 ffmpeg，PDF / EPUB 不支持压缩；缺少依赖时会跳过并说明原因。",
      details: [
        { label: "素材", value: assetTitle(asset) },
        { label: "引用范围", value: assetRefs(asset).map(refText).filter(Boolean).join("、") || "未发现引用" },
        { label: "类型", value: assetKindLabel(asset.kind) },
        { label: "原件", value: formatBytes(asset.size) }
      ],
      confirmLabel: "开始压缩",
      focus: "confirm"
    });
    if (!answer.confirmed) return;
    setPanelStatus("media", "正在压缩「" + assetTitle(asset) + "」…", "loading");
    var data = await api("media.compress", { id: id });
    var updated = data && data.asset && typeof data.asset === "object" ? data.asset : {};
    var derivative = updated.derivative && typeof updated.derivative === "object" ? updated.derivative : (asset.derivative || null);
    var skipped = !!(derivative && (derivative.skipped === true || derivative.status === "skipped"));
    var note = derivative ? toText(derivative.note || derivative.reason || derivative.compression || "") : "";
    if (skipped) {
      setPanelStatus("media", "未压缩：" + (note || "后端跳过了该类型。"), "warn");
      notify("未压缩：" + (note || "后端跳过了该类型。"), "warn");
    } else {
      setPanelStatus("media", "已生成派生版本" + (note ? "：" + note : "。"), "ok");
      notify("已生成派生版本" + (note ? "：" + note : "。"), "success");
    }
    await refreshMedia();
  }

  async function selectPublicFlow(asset) {
    var id = toText(asset.id);
    var derivative = asset.derivative && typeof asset.derivative === "object" ? asset.derivative : null;
    var hasDerivative = assetHasDerivative(asset);
    var options = [];
    if (hasDerivative) {
      options.push({
        value: "derivative",
        label: "派生版本（推荐）",
        hint: [toText(derivative.kind || derivative.mime || "derivative"), derivative.width && derivative.height ? derivative.width + "×" + derivative.height : "", formatBytes(derivative.size), toText(derivative.note || derivative.compression || "")].filter(Boolean).join(" · "),
        checked: true
      });
    }
    options.push({
      value: "original",
      label: "原始文件",
      hint: "保留原始质量 · " + formatBytes(asset.size) + " · " + toText(asset.original_name || asset.ext || ""),
      checked: !hasDerivative
    });
    var answer = await askConfirm({
      kicker: "PUBLISH ASSET / 选择公开",
      title: "公开素材「" + assetTitle(asset) + "」的哪个版本？",
      message: "公开会把所选版本复制到 static/portfolio/ 并生成可访问的公开副本；私有源件仍保留在素材库，不会自动删除。请确认你拥有公开该内容的权利。",
      radios: { name: "variant", legend: "公开版本", options: options },
      details: [
        { label: "素材", value: assetTitle(asset) },
        { label: "引用范围", value: assetRefs(asset).map(refText).filter(Boolean).join("、") || "未发现引用" },
        { label: "类型", value: assetKindLabel(asset.kind) },
        { label: "公开位置", value: "static/portfolio/" }
      ],
      note: "这是显式公开操作：只有你在这里确认的版本会被公开。仍被引用的素材需要先解除引用才能取消公开。",
      confirmLabel: "确认公开",
      tone: "warn"
    });
    if (!answer.confirmed) return;
    var variant = answer.values.variant === "original" ? "original" : "derivative";
    setPanelStatus("media", "正在公开素材（" + (variant === "derivative" ? "派生版本" : "原始文件") + "）…", "loading");
    var data = await api("media.select_public", { id: id, variant: variant, confirm: true });
    var updated = data && data.asset && typeof data.asset === "object" ? data.asset : {};
    var publicPath = toText(data.public_path || (updated.public && updated.public.path) || "");
    var message = "已公开：" + (publicPath || "公开副本已生成") + "（" + (variant === "derivative" ? "派生版本" : "原始文件") + "）";
    setPanelStatus("media", message, "ok");
    notify(message, "success");
    await refreshMedia();
  }

  async function unselectPublicFlow(asset) {
    var id = toText(asset.id);
    var publicInfo = asset.public && typeof asset.public === "object" ? asset.public : {};
    var answer = await askConfirm({
      kicker: "UNPUBLISH ASSET / 取消公开",
      title: "取消公开素材「" + assetTitle(asset) + "」？",
      message: "将删除 static/portfolio/ 下的公开副本，私有源件与派生版本保留。若该素材仍被文章或作品引用，后端会拒绝并保持公开状态。",
      details: [
        { label: "素材", value: assetTitle(asset) },
        { label: "引用范围", value: assetRefs(asset).map(refText).filter(Boolean).join("、") || "未发现引用" },
        { label: "公开副本", value: toText(publicInfo.path || "（未记录路径）") },
        { label: "公开版本", value: publicInfo.variant === "derivative" ? "派生版本" : "原始文件" }
      ],
      confirmLabel: "确认取消公开",
      tone: "danger"
    });
    if (!answer.confirmed) return;
    setPanelStatus("media", "正在取消公开…", "loading");
    await api("media.unselect_public", { id: id, confirm: true });
    setPanelStatus("media", "已取消公开并删除公开副本。", "ok");
    notify("已取消公开并删除公开副本。", "success");
    await refreshMedia();
  }

  async function deleteMediaFlow(asset) {
    var id = toText(asset.id);
    var answer = await askConfirm({
      kicker: "DELETE / 删除素材",
      title: "永久删除素材「" + assetTitle(asset) + "」？",
      message: "将删除素材库中的私有源件与派生版本；此操作不可恢复。已公开或仍被引用的素材需要先取消公开 / 解除引用，否则后端会拒绝删除。",
      details: [
        { label: "素材", value: assetTitle(asset) },
        { label: "引用范围", value: assetRefs(asset).map(refText).filter(Boolean).join("、") || "未发现引用" },
        { label: "类型", value: assetKindLabel(asset.kind) },
        { label: "大小", value: formatBytes(asset.size) },
        { label: "状态", value: asset.public ? "当前已公开" : "未公开" }
      ],
      confirmLabel: "确认删除",
      tone: "danger"
    });
    if (!answer.confirmed) return;
    setPanelStatus("media", "正在删除素材…", "loading");
    await api("media.delete", { id: id, confirm: true });
    setPanelStatus("media", "已删除素材。", "ok");
    notify("已删除素材「" + assetTitle(asset) + "」。", "success");
    await refreshMedia();
    ensureDashboard(true).then(updateCounts).catch(function () { /* 计数稍后刷新 */ });
  }

  /* =====================================================================
   * 分区四：导入（Markdown 文件夹 / Word / 图片合集 / 交互作品 HTML·ZIP）
   * ===================================================================== */

  var INTERACTIVE_CATEGORIES = [
    { id: "interactive", label: "交互作品" },
    { id: "music", label: "音乐赏析" },
    { id: "math", label: "数学随笔" },
    { id: "photography", label: "摄影图集" },
    { id: "research", label: "财经研究" },
    { id: "reading", label: "读书笔记" },
    { id: "original", label: "原创作品" },
    { id: "article", label: "文章" }
  ];

  function asArray(value) {
    if (Array.isArray(value)) return value;
    if (value === null || value === undefined) return [];
    return [value];
  }

  function importItemText(item) {
    if (item === null || item === undefined) return "";
    if (typeof item === "string") return item;
    if (typeof item !== "object") return String(item);
    if (item.message || item.reason) {
      return [toText(item.path || item.file || item.name || ""), toText(item.message || item.reason)].filter(Boolean).join("：");
    }
    var title = toText(item.title || item.name || item.original_name || item.originalName || item.path || item.id || "");
    var id = toText(item.id || item.draft_id || "");
    if (id && title && id !== title) return title + "（" + id + "）";
    return title || id || "（未命名）";
  }

  function appendImportSection(container, title, items, tone, main) {
    if (!items.length && !main) return;
    var section = h("div", { class: "pf-import-section is-" + tone, attrs: { "data-pf-import-section": tone } });
    section.appendChild(h("h5", { class: "pf-import-section-title", text: title + " · " + items.length }));
    if (!items.length) {
      section.appendChild(h("p", { class: "pf-empty pf-empty-sm", text: "（无）" }));
    } else {
      var list = h("ul", { class: "pf-import-list" });
      items.forEach(function (item) { list.appendChild(h("li", { text: importItemText(item) })); });
      section.appendChild(list);
    }
    container.appendChild(section);
  }

  function renderImportResult(kind, data) {
    var entry = ui.imports && ui.imports[kind];
    if (!entry || !entry.result) return;
    var box = entry.result;
    clear(box);
    if (!data) return;
    var card = h("div", { class: "pf-import-result", attrs: { "data-pf-import-result": kind } });
    if (kind === "markdown") {
      appendImportSection(card, "已创建私有草稿", asArray(data.created), "ok", true);
      appendImportSection(card, "已跳过（内容相同）", asArray(data.skipped), "muted", false);
      appendImportSection(card, "警告", asArray(data.warnings), "warn", false);
      appendImportSection(card, "错误", asArray(data.errors), "error", false);
    } else if (kind === "word") {
      appendImportSection(card, "已创建私有草稿", asArray(data.created), "ok", true);
      appendImportSection(card, "警告", asArray(data.warnings), "warn", false);
      appendImportSection(card, "错误", asArray(data.errors), "error", false);
    } else if (kind === "images") {
      appendImportSection(card, "已存入素材库（私有）", asArray(data.assets), "ok", true);
      appendImportSection(card, "重复（SHA-256 已存在，未重复保存）", asArray(data.duplicates), "muted", false);
      appendImportSection(card, "错误", asArray(data.errors), "error", false);
    } else if (kind === "interactive") {
      var work = data.work || {};
      var report = data.report || {};
      var issues = issueList(report.issues);
      var counts = normalizeSummary(report.summary, issues);
      var ok = report.ok !== false && counts.errors === 0;
      card.appendChild(h("div", { class: "pf-check-head" },
        h("h5", { class: "pf-import-section-title" }, "已导入私有暂存（尚未公开）"),
        summaryChips(counts, ok)
      ));
      card.appendChild(kv("作品", workTitle(work)));
      card.appendChild(kv("标识", toText(work.id || "")));
      card.appendChild(kv("入口", toText((work.interactive && work.interactive.entry) || "index.html")));
      if (report.total_bytes !== undefined) card.appendChild(kv("处理后体积", formatBytes(report.total_bytes)));
      if (issues.length) appendIssueList(card, issues);
      var openBtn = actionButton("前往交互作品：预览并选择公开资源 →", "interactive-open-imported", async function () {
        await openInteractiveWork(toText(work.id || ""));
      }, { className: "pf-btn-sm pf-btn-warn" });
      card.appendChild(h("div", { class: "pf-form-actions" }, openBtn));
    }
    box.appendChild(card);
  }

  function buildImportCard(kind, titleText, hintText, formChildren, buttonLabel, actionName, flow) {
    var progress = makeProgress();
    var status = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "import-" + kind } });
    var result = h("div", { class: "pf-import-result-box", attrs: { "data-pf-import-result-box": kind } });
    var button = actionButton(buttonLabel, actionName, flow, { className: "pf-btn-primary" });
    var form = h("form", { class: "pf-form", novalidate: true, on: { submit: function (event) { event.preventDefault(); } } },
      formChildren, progress.node, status,
      h("div", { class: "pf-form-actions" }, button), result
    );
    return {
      node: h("section", { class: "pf-card pf-import-card", attrs: { "data-pf-import-card": kind } },
        h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, titleText), h("p", { class: "pf-card-hint" }, hintText))),
        form
      ),
      progress: progress, status: status, result: result, button: button
    };
  }

  function buildImportsPanel() {
    ui.imports = {};

    /* ---- Markdown 文件夹 ---- */
    var mdInput = h("input", { type: "file", class: "pf-file", multiple: true, attrs: { "data-pf-field": "import-markdown-files", webkitdirectory: true, directory: true, accept: ".md,.markdown,.txt" } });
    var mdInfo = h("p", { class: "pf-card-hint", attrs: { "data-pf-import-selected": "markdown" } }, "请选择一个文件夹；只读取 .md / .markdown / .txt，保留相对路径，生成私有草稿（不写 posts/）。");
    mdInput.addEventListener("change", function () {
      var all = Array.prototype.slice.call(mdInput.files || []);
      var files = all.filter(function (file) { return isMarkdownName(file.name); });
      mdInfo.textContent = all.length ? "已选 " + all.length + " 个文件，其中 " + files.length + " 个可导入（.md/.markdown/.txt）· " + fileCountText(files) + "。" : "请选择一个文件夹；只读取 .md / .markdown / .txt，保留相对路径，生成私有草稿（不写 posts/）。";
    });
    var mdCollection = h("input", { type: "text", class: "pf-input", placeholder: "合集名称（可选），例如：读书札记", attrs: { "data-pf-field": "import-markdown-collection", autocomplete: "off" } });
    var mdForm = h("div", { class: "pf-form-grid" },
      field("Markdown 文件夹", mdInput, null, "pf-span-2"),
      field("合集名称", mdCollection, "可选；写入草稿的 collection 字段。", "pf-span-2"),
      mdInfo
    );
    var mdCard = buildImportCard("markdown", "Markdown 文件夹", "选择整个文件夹（webkitdirectory）；逐文件读取文本并解析 front matter，生成私有草稿。内容相同（SHA-256）会跳过；非破坏、不改源目录、不写 posts/。", mdForm, "读取并导入 Markdown", "import-markdown", importMarkdownFlow);
    ui.imports.markdown = { fileInput: mdInput, collection: mdCollection, info: mdInfo, progress: mdCard.progress, status: mdCard.status, result: mdCard.result, button: mdCard.button };

    /* ---- Word .docx ---- */
    var wordInput = h("input", { type: "file", class: "pf-file", accept: ".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document", attrs: { "data-pf-field": "import-word-file" } });
    var wordInfo = h("p", { class: "pf-card-hint", attrs: { "data-pf-import-selected": "word" } }, "仅支持 .docx（旧版 .doc 请先另存为 .docx）；单文件上限 8 MB。");
    wordInput.addEventListener("change", function () {
      var file = wordInput.files && wordInput.files[0];
      wordInfo.textContent = file ? "已选 " + file.name + " · " + formatBytes(file.size) + (file.size > WORD_LIMIT ? "（超过 8 MB 上限，将无法导入）" : "") : "仅支持 .docx（旧版 .doc 请先另存为 .docx）；单文件上限 8 MB。";
    });
    var wordForm = h("div", { class: "pf-form-grid" }, field("Word 文档（.docx）", wordInput, null, "pf-span-2"), wordInfo);
    var wordCard = buildImportCard("word", "Word 文档（.docx）", "复用 books.docx 解析标题 / 段落 / 列表 / 表格 / 脚注 / 内嵌 JPEG·PNG·GIF；生成私有草稿，图片只作为草稿素材保存，不公开、不写 posts/。", wordForm, "读取并导入 Word", "import-word", importWordFlow);
    ui.imports.word = { fileInput: wordInput, info: wordInfo, progress: wordCard.progress, status: wordCard.status, result: wordCard.result, button: wordCard.button };

    /* ---- 图片合集 ---- */
    var imgInput = h("input", { type: "file", class: "pf-file", multiple: true, accept: "image/*", attrs: { "data-pf-field": "import-images-files" } });
    var imgInfo = h("p", { class: "pf-card-hint", attrs: { "data-pf-import-selected": "images" } }, "可多选图片（一次最多 " + MAX_IMAGE_BATCH + " 张）；逐张读取并存入私有素材库（SHA-256 去重），不会自动公开。");
    imgInput.addEventListener("change", function () {
      var all = Array.prototype.slice.call(imgInput.files || []);
      imgInfo.textContent = all.length ? "已选 " + fileCountText(all) + "；点击按钮逐张读取并导入素材库（私有）。" : "可多选图片（一次最多 " + MAX_IMAGE_BATCH + " 张）；逐张读取并存入私有素材库（SHA-256 去重），不会自动公开。";
    });
    var imgPrefix = h("input", { type: "text", class: "pf-input", placeholder: "标题前缀（可选），例如：林间摄影 · ", attrs: { "data-pf-field": "import-images-prefix", autocomplete: "off" } });
    var imgForm = h("div", { class: "pf-form-grid" }, field("图片（可多选）", imgInput, null, "pf-span-2"), field("标题前缀", imgPrefix, "可选；加到每张素材标题前。", "pf-span-2"), imgInfo);
    var imgCard = buildImportCard("images", "图片合集", "逐张 media_library.add_asset：源件私有保存、SHA-256 去重；重复图片会列入「重复」，不重复占用空间。", imgForm, "读取并导入图片合集", "import-images", importImagesFlow);
    ui.imports.images = { fileInput: imgInput, titlePrefix: imgPrefix, info: imgInfo, progress: imgCard.progress, status: imgCard.status, result: imgCard.result, button: imgCard.button };

    /* ---- 交互作品（单 HTML / 资源 ZIP） ---- */
    var iwInput = h("input", { type: "file", class: "pf-file", accept: ".html,.htm,.zip,text/html,application/zip", attrs: { "data-pf-field": "import-interactive-file" } });
    var iwInfo = h("p", { class: "pf-card-hint", attrs: { "data-pf-import-selected": "interactive" } }, "支持单个 .html/.htm 或资源 .zip（单文件上限 " + formatBytes(ARCHIVE_LIMIT) + "，解压后另有总量限制）。导入只写私有暂存，不公开。");
    iwInput.addEventListener("change", function () {
      var file = iwInput.files && iwInput.files[0];
      iwInfo.textContent = file ? "已选 " + file.name + " · " + formatBytes(file.size) + " · 导入后只写入私有暂存 state/interactive/，不会公开。" : "支持单个 .html/.htm 或资源 .zip（单文件上限 " + formatBytes(ARCHIVE_LIMIT) + "，解压后另有总量限制）。导入只写私有暂存，不公开。";
    });
    var iwTitle = h("input", { type: "text", class: "pf-input", placeholder: "作品标题（必填）", attrs: { "data-pf-field": "import-interactive-title", autocomplete: "off", maxlength: "200" } });
    var iwTitleEn = h("input", { type: "text", class: "pf-input", placeholder: "English title (optional)", attrs: { "data-pf-field": "import-interactive-title-en", autocomplete: "off", maxlength: "200" } });
    var iwSummary = h("textarea", { class: "pf-input", rows: "2", placeholder: "中文简介（可选）", attrs: { "data-pf-field": "import-interactive-summary" } });
    var iwSummaryEn = h("textarea", { class: "pf-input", rows: "2", placeholder: "English summary (optional)", attrs: { "data-pf-field": "import-interactive-summary-en" } });
    var iwCategory = h("select", { class: "pf-input", attrs: { "data-pf-field": "import-interactive-category" } }, INTERACTIVE_CATEGORIES.map(function (item) { return h("option", { value: item.id, text: item.label }); }));
    iwCategory.value = "interactive";
    var iwDate = h("input", { type: "date", class: "pf-input", attrs: { "data-pf-field": "import-interactive-date" } });
    var iwLicense = h("input", { type: "text", class: "pf-input", placeholder: "例如：CC BY-NC-SA 4.0 / 保留所有权利", attrs: { "data-pf-field": "import-interactive-license", autocomplete: "off" } });
    var iwCover = h("input", { type: "text", class: "pf-input", placeholder: "封面路径（可选），例如 static/images/cover.jpg", attrs: { "data-pf-field": "import-interactive-cover", autocomplete: "off" } });
    var iwTags = h("input", { type: "text", class: "pf-input", placeholder: "标签一, 标签二（可选）", attrs: { "data-pf-field": "import-interactive-tags", autocomplete: "off" } });
    var iwCredits = h("textarea", { class: "pf-input", rows: "2", placeholder: "制作说明 / 素材来源 / 致谢（可选）", attrs: { "data-pf-field": "import-interactive-credits" } });
    var iwForm = h("div", { class: "pf-form-grid" },
      field("作品文件（.html / .htm / .zip）", iwInput, null, "pf-span-2"),
      field("标题", iwTitle),
      field("英文标题", iwTitleEn),
      field("简介", iwSummary, null, "pf-span-2"),
      field("英文简介", iwSummaryEn, null, "pf-span-2"),
      field("分类", iwCategory),
      field("日期", iwDate, "留空则由后端按今天处理。"),
      field("许可", iwLicense),
      field("封面", iwCover), coverPicker(iwCover),
      field("标签", iwTags),
      field("制作说明 / 致谢", iwCredits),
      iwInfo
    );
    var iwCard = buildImportCard("interactive", "交互作品（HTML / ZIP）", "单 HTML 或资源 ZIP：自动拆分内嵌 base64、注入 CSP、定位入口并运行预检。只写私有暂存；导入后到「交互作品」预览，并由你显式勾选要公开的资源后才能发布。", iwForm, "读取并导入交互作品", "import-interactive", importInteractiveFlow);
    ui.imports.interactive = {
      fileInput: iwInput, title: iwTitle, titleEn: iwTitleEn, summary: iwSummary, summaryEn: iwSummaryEn,
      category: iwCategory, date: iwDate, license: iwLicense, cover: iwCover, tags: iwTags, credits: iwCredits,
      info: iwInfo, progress: iwCard.progress, status: iwCard.status, result: iwCard.result, button: iwCard.button
    };

    return h("div", { class: "pf-stack" },
      h("section", { class: "pf-card pf-import-intro" },
        h("div", { class: "pf-card-head" },
          h("div", null,
            h("h3", { class: "pf-card-title" }, "导入到本机私有区"),
            h("p", { class: "pf-card-hint" }, "所有导入只写入本机私有状态，不会自动公开或发布；结果、警告与错误会逐条列出。大文件读取与上传期间请保持页面打开，卡片内会显示进度与等待提示。")
          )
        )
      ),
      h("div", { class: "pf-imports-grid" }, mdCard.node, wordCard.node, imgCard.node, iwCard.node)
    );
  }

  async function importMarkdownFlow() {
    var m = ui.imports.markdown;
    var all = Array.prototype.slice.call(m.fileInput.files || []);
    var files = all.filter(function (file) { return isMarkdownName(file.name); });
    if (!files.length) {
      setStatusNode(m.status, "请选择一个包含 .md / .markdown / .txt 文件的文件夹。", "error");
      notify("没有找到可导入的 Markdown 文件。", "warn");
      try { m.fileInput.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    var total = files.length;
    var payload = [];
    setProgress(m.progress, 0, "读取 Markdown");
    for (var i = 0; i < total; i++) {
      var file = files[i];
      setStatusNode(m.status, "正在读取 " + (i + 1) + "/" + total + " · " + file.name + "（" + formatBytes(file.size) + "）…", "loading");
      var content = await readFile(file, "text", (function (position, current) {
        return function (fraction) {
          setProgress(m.progress, (position + fraction) / total, "读取 Markdown");
          setStatusNode(m.status, "正在读取 " + (position + 1) + "/" + total + " · " + current.name + " · " + Math.round(fraction * 100) + "%", "loading");
        };
      })(i, file));
      payload.push({ path: filePathOf(file), content: content });
    }
    setProgress(m.progress, -1, "上传 Markdown");
    setStatusNode(m.status, "正在导入 " + total + " 个 Markdown 文件（解析 front matter，生成私有草稿）…", "loading");
    var data = await api("import.markdown", { files: payload, collection: m.collection.value.trim() });
    setProgress(m.progress, null);
    state.importResults = state.importResults || {};
    state.importResults.markdown = data;
    renderImportResult("markdown", data);
    var created = asArray(data.created).length;
    var skipped = asArray(data.skipped).length;
    var errors = asArray(data.errors).length;
    var warnings = asArray(data.warnings).length;
    var summary = "Markdown 导入完成：新建 " + created + " 份私有草稿，跳过 " + skipped + " 个，错误 " + errors + " 个，警告 " + warnings + " 个。";
    setStatusNode(m.status, summary, errors ? "error" : "ok");
    notify(summary, errors ? "warn" : "success");
    ensureDashboard(true).then(function () { renderProfile(); updateCounts(); }).catch(function () { /* 计数稍后刷新 */ });
  }

  async function importWordFlow() {
    var m = ui.imports.word;
    var file = m.fileInput.files && m.fileInput.files[0];
    if (!file) {
      setStatusNode(m.status, "请先选择一个 .docx 文件。", "error");
      notify("请选择要导入的 Word 文档。", "warn");
      try { m.fileInput.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    if (!isWordName(file.name)) {
      setStatusNode(m.status, "只支持 .docx 文件；旧版 .doc 请先用 Word 另存为 .docx。", "error");
      notify("只支持 .docx 文件。", "warn");
      return;
    }
    if (file.size > WORD_LIMIT) {
      setStatusNode(m.status, "Word 文件过大：" + formatBytes(file.size) + "，上限 " + formatBytes(WORD_LIMIT) + "。请拆分或压缩后再导入。", "error");
      notify("Word 文件超过 " + formatBytes(WORD_LIMIT) + " 上限，未导入。", "error");
      return;
    }
    setStatusNode(m.status, "正在读取 Word 文档 " + file.name + "（" + formatBytes(file.size) + "）…", "loading");
    setProgress(m.progress, 0, "读取 Word");
    var base64 = await readFile(file, "base64", function (fraction) {
      setProgress(m.progress, fraction, "读取 Word");
      setStatusNode(m.status, "正在读取 " + file.name + " · " + Math.round(fraction * 100) + "%", "loading");
    });
    setProgress(m.progress, -1, "上传 Word");
    setStatusNode(m.status, "正在导入 Word（解析标题 / 段落 / 列表 / 表格 / 脚注 / 内嵌图片，生成私有草稿）…", "loading");
    var data = await api("import.word", { filename: file.name, data_base64: base64 });
    setProgress(m.progress, null);
    state.importResults = state.importResults || {};
    state.importResults.word = data;
    renderImportResult("word", data);
    var created = asArray(data.created).length;
    var errors = asArray(data.errors).length;
    var warnings = asArray(data.warnings).length;
    var summary = "Word 导入完成：新建 " + created + " 份私有草稿，警告 " + warnings + " 个，错误 " + errors + " 个。";
    setStatusNode(m.status, summary, errors ? "error" : "ok");
    notify(summary, errors ? "warn" : "success");
    ensureDashboard(true).then(function () { renderProfile(); updateCounts(); }).catch(function () { /* 计数稍后刷新 */ });
  }

  async function importImagesFlow() {
    var m = ui.imports.images;
    var all = Array.prototype.slice.call(m.fileInput.files || []);
    var files = all.filter(function (file) { return /^image\//.test(toText(file.type)) || /\.(jpe?g|png|gif|webp|avif|bmp|tiff?|svg)$/i.test(toText(file.name)); });
    if (!files.length) {
      setStatusNode(m.status, "请先选择至少一张图片。", "error");
      notify("请选择要导入的图片。", "warn");
      try { m.fileInput.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    if (files.length > MAX_IMAGE_BATCH) {
      setStatusNode(m.status, "一次最多导入 " + MAX_IMAGE_BATCH + " 张图片；当前选择了 " + files.length + " 张，请分批导入。", "error");
      notify("图片数量超过单批上限 " + MAX_IMAGE_BATCH + " 张。", "warn");
      return;
    }
    var total = files.length;
    var payload = [];
    var limit = state.limits.import_bytes || IMPORT_LIMIT;
    var skipped = [];
    setProgress(m.progress, 0, "读取图片");
    for (var i = 0; i < total; i++) {
      var file = files[i];
      if (file.size > limit) { skipped.push(file.name + "（超过单文件上限 " + formatBytes(limit) + "）"); continue; }
      setStatusNode(m.status, "正在读取 " + (i + 1) + "/" + total + " · " + file.name + "（" + formatBytes(file.size) + "）…", "loading");
      var base64 = await readFile(file, "base64", (function (position, current) {
        return function (fraction) {
          setProgress(m.progress, (position + fraction) / total, "读取图片");
          setStatusNode(m.status, "正在读取 " + (position + 1) + "/" + total + " · " + current.name + " · " + Math.round(fraction * 100) + "%", "loading");
        };
      })(i, file));
      payload.push({ name: file.name, data_base64: base64 });
    }
    if (!payload.length) {
      setProgress(m.progress, null);
      setStatusNode(m.status, "没有可导入的图片：" + skipped.join("；"), "error");
      notify("没有可导入的图片。", "error");
      return;
    }
    setProgress(m.progress, -1, "上传图片");
    setStatusNode(m.status, "正在导入 " + payload.length + " 张图片（逐张 SHA-256 去重，存入私有素材库）…", "loading");
    var data = await api("import.images", { files: payload, title_prefix: m.titlePrefix.value.trim() });
    setProgress(m.progress, null);
    if (skipped.length) {
      data.errors = asArray(data.errors).concat(skipped);
    }
    state.importResults = state.importResults || {};
    state.importResults.images = data;
    renderImportResult("images", data);
    var stored = asArray(data.assets).length;
    var duplicates = asArray(data.duplicates).length;
    var errors = asArray(data.errors).length;
    var summary = "图片导入完成：存入素材库 " + stored + " 张，重复 " + duplicates + " 张，错误 " + errors + " 个。素材均为私有，不会自动公开。";
    setStatusNode(m.status, summary, errors ? "error" : "ok");
    notify(summary, errors ? "warn" : "success");
    ensureDashboard(true).then(updateCounts).catch(function () { /* 计数稍后刷新 */ });
  }

  async function importInteractiveFlow() {
    var m = ui.imports.interactive;
    var file = m.fileInput.files && m.fileInput.files[0];
    if (!file) {
      setStatusNode(m.status, "请先选择一个 .html / .htm 或资源 .zip 文件。", "error");
      notify("请选择要导入的交互作品文件。", "warn");
      try { m.fileInput.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    if (!isInteractiveName(file.name)) {
      setStatusNode(m.status, "只支持单个 .html / .htm 或资源 .zip 文件。", "error");
      notify("只支持 .html / .htm / .zip。", "warn");
      return;
    }
    var title = m.title.value.trim();
    if (!title) {
      setStatusNode(m.status, "请填写作品标题。", "error");
      notify("请填写交互作品标题。", "warn");
      try { m.title.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    if (file.size > ARCHIVE_LIMIT) {
      setStatusNode(m.status, "文件过大：" + formatBytes(file.size) + "，交互作品单文件上限 " + formatBytes(ARCHIVE_LIMIT) + "（ZIP 解压后另有总量限制）。", "error");
      notify("交互作品文件超过上限，未导入。", "error");
      return;
    }
    setStatusNode(m.status, "正在读取 " + file.name + "（" + formatBytes(file.size) + "）…", "loading");
    setProgress(m.progress, 0, "读取交互作品文件");
    var base64 = await readFile(file, "base64", function (fraction) {
      setProgress(m.progress, fraction, "读取交互作品文件");
      setStatusNode(m.status, "正在读取 " + file.name + " · " + Math.round(fraction * 100) + "%（大文件请稍候）", "loading");
    });
    setProgress(m.progress, -1, "上传并拆分");
    setStatusNode(m.status, "正在导入并拆分内嵌资源、注入 CSP、运行预检（只写入私有暂存，不会公开）…", "loading");
    var payload = {
      filename: file.name,
      data_base64: base64,
      source_name: file.name,
      title: title,
      title_en: m.titleEn.value.trim(),
      summary: m.summary.value.trim(),
      summary_en: m.summaryEn.value.trim(),
      category: m.category.value || "interactive",
      date: m.date.value,
      license: m.license.value.trim(),
      credits: m.credits.value.trim(),
      cover: m.cover.value.trim(),
      tags: parseTags(m.tags.value)
    };
    var data = await api("interactive.import", payload);
    setProgress(m.progress, null);
    state.importResults = state.importResults || {};
    state.importResults.interactive = data;
    renderImportResult("interactive", data);
    var work = data.work || {};
    var report = data.report || {};
    var issues = issueList(report.issues);
    var counts = normalizeSummary(report.summary, issues);
    var summary = "交互作品已导入私有暂存：" + workTitle(work) + "；预检 " + counts.errors + " 错误 / " + counts.warnings + " 警告 / " + counts.infos + " 提示。尚未公开。";
    setStatusNode(m.status, summary + " 请到「交互作品」预览，并由你显式勾选要公开的资源后再发布。", counts.errors ? "warn" : "ok");
    notify("交互作品已导入私有暂存（未公开）。", "success");
    state.interactive.loaded = false;
    state.loaded.interactive = false;
    state.interactive.selectedId = "";
    state.interactive.detail = null;
    state.interactive.checked = {};
    state.interactive.publishResult = null;
    ensureDashboard(true).then(updateCounts).catch(function () { /* 计数稍后刷新 */ });
  }

  /* =====================================================================
   * 分区五：交互作品（列表 / 预览 / 预检 / 资源勾选 / 发布 / 元数据 / 版本）
   * ===================================================================== */

  function interactiveWorkOf(item) {
    return item && item.work && typeof item.work === "object" ? item.work : (item || {});
  }

  function buildInteractivePanel() {
    ui.interactive = {};
    ui.interactive.count = h("span", { class: "pf-count-badge", attrs: { "data-pf-iw-count": "" } });
    ui.interactive.list = h("div", { class: "pf-list", attrs: { "data-pf-iw-list": "", "data-pf-list": "interactive" } });
    ui.interactive.detail = h("div", { class: "pf-iw-detail", attrs: { "data-pf-iw-detail": "" } });
    var importBtn = actionButton("＋ 导入交互作品", "interactive-import-open", async function () {
      await setActiveTab("imports", { focus: false });
      if (ui.imports && ui.imports.interactive) {
        try { ui.imports.interactive.fileInput.focus(); } catch (error) { /* 忽略 */ }
        var card = hub.querySelector('[data-pf-import-card="interactive"]');
        if (card && card.scrollIntoView) { try { card.scrollIntoView({ block: "start" }); } catch (error) { /* 忽略 */ } }
      }
    }, { className: "pf-btn-primary" });
    var refreshBtn = actionButton("↻ 刷新", "interactive-refresh", async function () {
      await refreshInteractiveList();
      if (state.interactive.selectedId) await loadInteractiveDetail(state.interactive.selectedId);
      notify("交互作品列表已刷新。", "success");
    }, { className: "pf-btn-sm pf-btn-ghost" });

    var listCard = h("aside", { class: "pf-card pf-iw-list-card" },
      h("div", { class: "pf-card-head" },
        h("div", { class: "pf-card-title-row" }, h("h3", { class: "pf-card-title" }, "交互作品"), ui.interactive.count),
        h("div", { class: "pf-card-actions" }, refreshBtn)
      ),
      h("p", { class: "pf-card-hint" }, "导入后只存私有暂存 state/interactive/；公开与发布必须由你在右侧预览、预检并显式勾选资源后确认。"),
      h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "interactive" } }),
      importBtn,
      ui.interactive.list
    );
    return h("div", { class: "pf-iw-layout" }, listCard, ui.interactive.detail);
  }

  function renderInteractiveList() {
    if (!ui.interactive || !ui.interactive.list) return;
    var works = state.interactive.works || [];
    if (ui.interactive.count) ui.interactive.count.textContent = String(works.length);
    clear(ui.interactive.list);
    if (!works.length) {
      ui.interactive.list.appendChild(h("p", { class: "pf-empty", text: "还没有交互作品。点击「＋ 导入交互作品」，选择单个 HTML 或资源 ZIP。" }));
      return;
    }
    works.forEach(function (item) {
      var work = interactiveWorkOf(item);
      var id = toText(work.id);
      var selected = id && id === state.interactive.selectedId;
      var processed = item.processed_bytes !== undefined ? item.processed_bytes : work.processed_bytes;
      var meta = [toText(work.id), kindLabel(work.kind), toText(work.date), processed ? formatBytes(processed) : ""].filter(Boolean).join(" · ");
      var badges = h("span", { class: "pf-row-badges" },
        work.public_state ? badge("已公开", "ok") : badge("未公开", "muted"),
        badge("入口 " + toText((work.interactive && work.interactive.entry) || "index.html"), "muted")
      );
      var main = h("button", {
        class: "pf-row-main",
        type: "button",
        attrs: { "data-pf-action": "interactive-select", "data-pf-id": id, "aria-current": selected ? "true" : null }
      },
        h("span", { class: "pf-row-title", text: workTitle(work) }),
        h("span", { class: "pf-row-meta", text: meta || "—" }),
        badges
      );
      main.addEventListener("click", function () {
        runAction(main, function () { return selectInteractiveWork(id); });
      });
      ui.interactive.list.appendChild(h("div", { class: "pf-row pf-row-select" + (selected ? " is-selected" : "") }, main));
    });
  }

  async function refreshInteractiveList() {
    var data = await api("interactive.list");
    state.interactive.works = Array.isArray(data.works) ? data.works : [];
    state.interactive.loaded = true;
    state.loaded.interactive = true;
    renderInteractiveList();
    updateCounts();
    return state.interactive.works;
  }

  async function loadInteractive(options) {
    var opts = options || {};
    if (state.loaded.interactive && !opts.force) {
      renderInteractiveList();
      return true;
    }
    setPanelStatus("interactive", "正在读取交互作品列表…", "loading");
    try {
      await refreshInteractiveList();
      setPanelStatus("interactive", "", "");
      var id = state.interactive.selectedId;
      if (id) {
        var exists = state.interactive.works.some(function (item) { return toText(interactiveWorkOf(item).id) === id; });
        if (exists) await loadInteractiveDetail(id);
        else { state.interactive.selectedId = ""; state.interactive.detail = null; renderInteractiveDetail(); }
      } else {
        renderInteractiveDetail();
      }
      return true;
    } catch (error) {
      setPanelStatus("interactive", errorText(error), "error");
      showEmpty(ui.interactive.list, "读取交互作品失败：" + errorText(error));
      notify(errorText(error), "error");
      return false;
    }
  }

  async function selectInteractiveWork(id) {
    if (state.interactive.selectedId === id && state.interactive.detail) return;
    state.interactive.selectedId = id;
    state.interactive.checked = {};
    state.interactive.publishResult = null;
    state.interactive.preflightError = "";
    renderInteractiveList();
    await loadInteractiveDetail(id);
  }

  async function openInteractiveWork(id) {
    if (!id) return;
    state.interactive.selectedId = id;
    state.interactive.detail = null;
    state.interactive.checked = {};
    state.interactive.publishResult = null;
    state.loaded.interactive = false;
    await setActiveTab("interactive", { focus: false });
    var detail = hub ? hub.querySelector("[data-pf-iw-detail]") : null;
    if (detail && detail.scrollIntoView) { try { detail.scrollIntoView({ block: "start" }); } catch (error) { /* 忽略 */ } }
  }

  async function loadInteractiveDetail(id, options) {
    var opts = options || {};
    if (ui.interactive && ui.interactive.detail) showLoading(ui.interactive.detail, "正在读取作品预检报告与资源清单…");
    var results = await Promise.all([
      api("interactive.get", { id: id }),
      api("interactive.versions", { id: id }).catch(function () { return null; })
    ]);
    if (state.interactive.selectedId !== id) return;
    var detail = results[0] || {};
    state.interactive.detail = {
      work: detail.work && typeof detail.work === "object" ? detail.work : {},
      report: detail.report && typeof detail.report === "object" ? detail.report : {},
      assets: Array.isArray(detail.assets) ? detail.assets : [],
      releases: Array.isArray(detail.releases) ? detail.releases : []
    };
    if (results[1]) {
      state.interactive.versions = Array.isArray(results[1].versions) ? results[1].versions : [];
      state.interactive.releases = Array.isArray(results[1].releases) ? results[1].releases : state.interactive.detail.releases;
    } else {
      state.interactive.versions = [];
      state.interactive.releases = state.interactive.detail.releases;
    }
    state.interactive.checked = {};
    const live = state.interactive.releases.find(r=>r.published);
    if (live) for (const a of state.interactive.detail.assets) {
      if (a.sha256 && live.files.some(f=>f.path===a.path && f.sha256===a.sha256)) state.interactive.checked[a.path]=true;
    }
    if (!opts.keepResult) state.interactive.publishResult = null;
    state.interactive.preflightError = "";
    renderInteractiveDetail();
  }

  function interactiveCheckedAssets() {
    var detail = state.interactive.detail;
    if (!detail) return { assets: [], entryPath: "", selected: [] };
    var assets = effectiveAssets(detail.report, detail.work);
    var entryPath = entryAssetPath(detail.report, detail.work);
    var selected = selectedAssetPaths(assets, state.interactive.checked);
    return { assets: assets, entryPath: entryPath, selected: selected };
  }

  function updateInteractiveSelection() {
    if (!ui.interactive || !ui.interactive.selection || !state.interactive.detail) return;
    var info = interactiveCheckedAssets();
    var selected = info.selected;
    var totalBytes = 0;
    var byPath = {};
    info.assets.forEach(function (asset) { byPath[toText(asset.path)] = asset; });
    selected.forEach(function (path) { totalBytes += Number(byPath[path] && byPath[path].size) || 0; });
    var entryChosen = selected.indexOf(info.entryPath) >= 0;
    var text = "已选 " + selected.length + " / " + info.assets.length + " 个资源 · 合计 " + formatBytes(totalBytes) + (entryChosen ? "" : " · 入口尚未勾选");
    ui.interactive.selection.textContent = text;
    ui.interactive.selection.className = "pf-selection" + (entryChosen ? " is-ok" : " is-warn");
    var list = hub.querySelector("[data-pf-iw-resources]");
    if (list) {
      Array.prototype.forEach.call(list.querySelectorAll("[data-pf-asset]"), function (input) {
        var row = input.closest ? input.closest(".pf-resource") : null;
        if (row) row.classList.toggle("is-checked", input.checked);
      });
    }
  }

  function setInteractiveAssetChecked(path, checked, options) {
    var opts = options || {};
    state.interactive.checked[toText(path)] = checked === true;
    var list = hub.querySelector("[data-pf-iw-resources]");
    if (list) {
      Array.prototype.forEach.call(list.querySelectorAll("[data-pf-asset]"), function (input) {
        var key = input.getAttribute("data-pf-asset");
        if (key === toText(path)) {
          input.checked = checked === true;
          var row = input.closest ? input.closest(".pf-resource") : null;
          if (row) row.classList.toggle("is-checked", input.checked);
        }
      });
    }
    if (!opts.silent) updateInteractiveSelection();
  }

  /** 只更新勾选框状态与选中摘要（不重建 iframe，避免预览重载）。 */
  function applyInteractiveChecked(map) {
    state.interactive.checked = map || {};
    var list = hub ? hub.querySelector("[data-pf-iw-resources]") : null;
    if (list) {
      Array.prototype.forEach.call(list.querySelectorAll("[data-pf-asset]"), function (input) {
        var key = input.getAttribute("data-pf-asset");
        input.checked = state.interactive.checked[key] === true;
        var row = input.closest ? input.closest(".pf-resource") : null;
        if (row) row.classList.toggle("is-checked", input.checked);
      });
    }
    updateInteractiveSelection();
  }

  function renderInteractivePublishResult(data) {
    var payload = data && typeof data === "object" ? data : {};
    // platform_ops.publish_work 把交互资源发布结果放在 interactive 字段里；
    // 同时兼容直接返回 publish 形状（work_id/version/public_dir/...）的情况。
    var pub = payload.interactive && typeof payload.interactive === "object" ? payload.interactive : payload;
    var version = pub.version !== undefined ? pub.version : (payload.interactive_version !== undefined ? payload.interactive_version : payload.version);
    var files = Array.isArray(pub.files) ? pub.files : (Array.isArray(payload.files) ? payload.files : []);
    var card = h("div", { class: "pf-result is-ok", attrs: { "data-pf-iw-publish-result": "" } },
      h("h4", { class: "pf-subtitle" }, "已发布所选资源")
    );
    var workId = toText(payload.work_id || pub.work_id || "");
    if (workId) card.appendChild(kv("作品标识", workId));
    if (version !== undefined && version !== null && version !== "") card.appendChild(kv("交互资源版本", "v" + toText(version)));
    if (payload.version !== undefined && payload.version !== null && toText(payload.version) !== toText(version)) card.appendChild(kv("作品版本", "v" + toText(payload.version)));
    if (pub.public_dir) card.appendChild(kv("公开目录", pub.public_dir));
    if (pub.entry_url) card.appendChild(kv("入口地址", pub.entry_url));
    if (files.length) card.appendChild(kv("公开文件", files.length + " 个 · " + formatBytes(pub.total_bytes !== undefined ? pub.total_bytes : payload.total_bytes)));
    if (pub.published_at || payload.published_at) card.appendChild(kv("发布时间", formatTime(pub.published_at || payload.published_at)));
    card.appendChild(h("p", { class: "pf-result-note", text: "只写入本机 static/interactive/ 与 works.json；不会自动 git commit / push / 部署。已预选内容未变的公开文件。" }));
    return card;
  }

  function renderInteractiveDetail() {
    var box = ui.interactive && ui.interactive.detail;
    if (!box) return;
    clear(box);
    var detail = state.interactive.detail;
    if (!detail || !state.interactive.selectedId) {
      box.appendChild(h("div", { class: "pf-empty pf-empty-lg" },
        h("strong", { text: "选择一件交互作品" }),
        h("span", { text: "从左侧选择作品查看预览与预检报告。导入只写私有暂存；公开资源默认全部不勾选，入口 HTML 必须由你显式勾选后才能发布。" })
      ));
      return;
    }
    var work = detail.work || {};
    var id = toText(work.id || state.interactive.selectedId);
    var report = detail.report || {};
    var entry = toText((work.interactive && work.interactive.entry) || work.entry || report.entry || "index.html");
    var info = interactiveCheckedAssets();
    var assets = info.assets;
    var entryPath = info.entryPath;
    var issues = issueList(report.issues);
    var counts = normalizeSummary(report.summary, issues);
    var reportOk = report.ok !== false && counts.errors === 0;
    var listItem = (state.interactive.works || []).filter(function (item) { return toText(interactiveWorkOf(item).id) === id; })[0];
    var isPublic = workIsPublic(work) || !!(listItem && workIsPublic(interactiveWorkOf(listItem)));
    var previewSrc = interactivePreviewUrl(id, entry);

    /* ---- 预览 ---- */
    var frame = h("iframe", {
      class: "pf-iw-frame",
      title: "交互作品预览：" + workTitle(work) + " · 沙箱",
      attrs: {
        "data-pf-live-frame": "",
        "data-pf-iw-frame": "",
        sandbox: "allow-scripts",
        allow: "autoplay 'none'",
        referrerpolicy: "no-referrer",
        src: previewSrc,
        loading: "lazy"
      }
    });
    var previewActions = h("div", { class: "pf-card-actions" },
      actionButton("手机 / 桌面","work-width",()=>{frame.style.maxWidth=frame.style.maxWidth?"":"390px";}),
      releaseTools(id),
      actionButton("↻ 刷新预检", "interactive-preflight", async function () { await refreshInteractivePreflight(id); }, { className: "pf-btn-sm" }),
      isPublic ? actionButton("下架…", "interactive-unpublish", async function () { await unpublishInteractiveFlow(id, work); }, { className: "pf-btn-sm pf-btn-danger" }) : null
    );
    var previewCard = h("section", { class: "pf-card pf-iw-preview-card" },
      h("div", { class: "pf-card-head" },
        h("div", null,
          h("div", { class: "pf-card-title-row" }, h("h3", { class: "pf-card-title" }, workTitle(work)), isPublic ? badge("已公开", "ok") : badge("未公开", "muted"), badge("入口 " + entry, "muted")),
          h("p", { class: "pf-card-hint" }, "预览加载中 · 如加载失败，请刷新预检")
        ),
        previewActions
      ),
      previewSrc ? frame : h("p", { class: "pf-note is-warn", text: "作品入口路径无效，无法生成预览地址；请检查 work.interactive.entry。" }),
      h("p", { class: "pf-card-hint" }, "沙箱：iframe sandbox=\"allow-scripts\"（仅允许脚本；不允许同源、表单、弹窗、顶层跳转）。CSP 由服务端在 /interactive-preview/ 响应头注入。")
    );

    /* ---- 预检 + 资源勾选 ---- */
    const loadState=previewCard.querySelector(".pf-card-hint");
    frame.onload=()=>{loadState.textContent="沙箱已加载 · 请检查画面、播放与交互";};
    frame.onerror=()=>{loadState.textContent="预览失败 · 点击刷新预检重试";};
    var preflightCard = h("section", { class: "pf-card pf-iw-preflight-card" });
    preflightCard.appendChild(h("div", { class: "pf-card-head" },
      h("div", null,
        h("h3", { class: "pf-card-title" }, "预检报告与公开资源选择"),
        h("p", { class: "pf-card-hint" }, "先看预检问题，再逐项勾选要公开的资源。默认全部不勾选；入口 HTML 必选。")
      ),
      h("div", { class: "pf-card-actions" }, summaryChips(counts, reportOk))
    ));
    var metaRow = h("div", { class: "pf-report-grid" },
      h("div", { class: "pf-report-tile" }, h("span", { class: "pf-report-value", text: formatBytes(report.total_bytes !== undefined ? report.total_bytes : 0) }), h("span", { class: "pf-report-label", text: "处理后总大小" })),
      h("div", { class: "pf-report-tile" }, h("span", { class: "pf-report-value", text: formatBytes(report.max_file_bytes !== undefined ? report.max_file_bytes : 0) }), h("span", { class: "pf-report-label", text: "最大单文件" })),
      h("div", { class: "pf-report-tile" }, h("span", { class: "pf-report-value", text: formatBytes(report.pages_limit || state.limits.public_file_bytes) }), h("span", { class: "pf-report-label", text: "单文件上限" })),
      h("div", { class: "pf-report-tile" }, h("span", { class: "pf-report-value", text: String(assets.length) }), h("span", { class: "pf-report-label", text: "资源数" }))
    );
    preflightCard.appendChild(metaRow);
    if (issues.length) appendIssueList(preflightCard, issues);
    else preflightCard.appendChild(h("p", { class: "pf-check-ok", text: reportOk ? "预检没有报告问题。" : "预检未通过，但没有返回具体问题。" }));
    if (Array.isArray(report.external_links) && report.external_links.length) {
      preflightCard.appendChild(h("p", { class: "pf-note", text: "外部普通超链接（<a href>，不会自动请求，仅提示）：" + report.external_links.slice(0, 8).join("、") + (report.external_links.length > 8 ? " 等 " + report.external_links.length + " 个" : "") }));
    }
    var sandboxInfo = report.sandbox && typeof report.sandbox === "object" ? report.sandbox : {};
    preflightCard.appendChild(h("p", { class: "pf-note", text: "沙箱：iframe=" + toText(sandboxInfo.iframe || "allow-scripts") + "；CSP " + (sandboxInfo.csp ? "已由服务端注入" : "由服务端注入") + "。预检中的外部自动请求 / 追踪脚本为错误或警告项，发布前请先处理。" }));

    preflightCard.appendChild(h("div", { class: "pf-resource-head" },
      h("div", null,
        h("h4", { class: "pf-subtitle" }, "公开资源勾选"),
        h("p", { class: "pf-card-hint" }, "默认不勾选任何资源。发布只会公开你勾选的文件；入口 HTML 必须勾选（否则无法发布）。未勾选的资源不会复制到公开目录，作品可能无法完整运行。")
      ),
      h("div", { class: "pf-resource-tools" },
        actionButton("仅勾选入口", "interactive-check-entry", async function () {
          var current = interactiveCheckedAssets();
          var next = {};
          next[current.entryPath] = true;
          applyInteractiveChecked(next);
          notify("已仅勾选入口：" + (current.entryPath === "" ? "（入口自身）" : current.entryPath), "info");
        }, { className: "pf-btn-sm" }),
        actionButton("全选", "interactive-check-all", async function () {
          var current = interactiveCheckedAssets();
          var next = {};
          current.assets.forEach(function (asset) { next[toText(asset.path)] = true; });
          applyInteractiveChecked(next);
          notify("已全选 " + current.assets.length + " 个资源；请再次核对后再发布。", "info");
        }, { className: "pf-btn-sm" }),
        actionButton("清空", "interactive-check-none", async function () {
          applyInteractiveChecked({});
          notify("已清空公开资源选择。", "info");
        }, { className: "pf-btn-sm" })
      )
    ));
    ui.interactive.selection = h("p", { class: "pf-selection", attrs: { role: "status", "data-pf-iw-selection": "" } });
    preflightCard.appendChild(ui.interactive.selection);
    var resourceList = h("div", { class: "pf-resource-list", attrs: { "data-pf-iw-resources": "" } });
    var ordered = assets.slice().sort(function (a, b) {
      var ae = isEntryAsset(a, entryPath) ? 0 : 1;
      var be = isEntryAsset(b, entryPath) ? 0 : 1;
      return ae - be;
    });
    ordered.forEach(function (asset) {
      var path = toText(asset && asset.path);
      var isEntry = isEntryAsset(asset, entryPath);
      var inputId = "pf-asset-" + Math.random().toString(36).slice(2, 9);
      var checkbox = h("input", { type: "checkbox", id: inputId, checked: state.interactive.checked[path] === true, attrs: { "data-pf-asset": path, "data-pf-entry": isEntry ? "true" : null } });
      checkbox.addEventListener("change", function () {
        state.interactive.checked[path] = checkbox.checked;
        updateInteractiveSelection();
      });
      var shownPath = path === "" ? "（入口自身）" + entry : path;
      var row = h("label", { class: "pf-resource" + (isEntry ? " is-entry" : "") + (state.interactive.checked[path] === true ? " is-checked" : ""), attrs: { for: inputId, "data-pf-resource": path } },
        checkbox,
        h("span", { class: "pf-resource-main" },
          h("span", { class: "pf-resource-path" }, h("code", { text: shownPath }), isEntry ? badge("入口 · 必选", "warn") : null, (!isEntry && asset.required) ? badge("入口引用", "muted") : null, asset.synthetic ? badge("报告未列出 · 入口占位", "muted") : null),
          h("span", { class: "pf-resource-meta", text: [toText(asset.kind || "file"), asset.synthetic ? "入口必含" : formatBytes(asset.size), (!isEntry && asset.required) ? "入口直接或间接引用；取消勾选可能导致作品无法完整运行" : ""].filter(Boolean).join(" · ") })
        )
      );
      resourceList.appendChild(row);
    });
    preflightCard.appendChild(resourceList);
    var publishActions = h("div", { class: "pf-publish-actions" },
      actionButton("发布所选资源…", "interactive-publish", async function () { await publishInteractiveFlow(); }, { className: "pf-btn-warn", title: "只公开你勾选的资源；发布前会再次确认" }),
      h("span", { class: "pf-card-hint" }, "发布前会弹出确认层，列出将公开的文件、体积与预检状态；不会自动 commit / push / 部署。")
    );
    preflightCard.appendChild(publishActions);
    if (state.interactive.publishResult) preflightCard.appendChild(renderInteractivePublishResult(state.interactive.publishResult));
    updateInteractiveSelection();

    /* ---- 元数据 ---- */
    var m = {};
    m.title = h("input", { type: "text", class: "pf-input", value: toText(work.title), attrs: { "data-pf-field": "iw-title", autocomplete: "off", maxlength: "200" } });
    m.titleEn = h("input", { type: "text", class: "pf-input", value: toText(work.title_en), attrs: { "data-pf-field": "iw-title-en", autocomplete: "off", maxlength: "200" } });
    m.summary = h("textarea", { class: "pf-input", rows: "2", value: toText(work.summary || work.description || ""), attrs: { "data-pf-field": "iw-summary" } });
    m.summaryEn = h("textarea", { class: "pf-input", rows: "2", value: toText(work.summary_en || work.description_en || ""), attrs: { "data-pf-field": "iw-summary-en" } });
    var categoryOptions = INTERACTIVE_CATEGORIES.map(function (item) { return h("option", { value: item.id, text: item.label }); });
    var currentCategory = toText(work.category || "interactive");
    if (!INTERACTIVE_CATEGORIES.some(function (item) { return item.id === currentCategory; })) categoryOptions.push(h("option", { value: currentCategory, text: currentCategory }));
    m.category = h("select", { class: "pf-input", attrs: { "data-pf-field": "iw-category" } }, categoryOptions);
    m.category.value = currentCategory;
    m.cover = h("input", { type: "text", class: "pf-input", value: toText(work.cover), placeholder: "static/images/…（可选）", attrs: { "data-pf-field": "iw-cover", autocomplete: "off" } });
    m.license = h("input", { type: "text", class: "pf-input", value: toText(work.license), placeholder: "例如：CC BY-NC-SA 4.0", attrs: { "data-pf-field": "iw-license", autocomplete: "off" } });
    m.date = h("input", { type: "date", class: "pf-input", value: toText(work.date).slice(0, 10), attrs: { "data-pf-field": "iw-date" } });
    m.tags = h("input", { type: "text", class: "pf-input", value: Array.isArray(work.tags) ? work.tags.join(", ") : toText(work.tags), placeholder: "标签一, 标签二", attrs: { "data-pf-field": "iw-tags", autocomplete: "off" } });
    m.credits = h("textarea", { class: "pf-input", rows: "2", value: toText(work.credits), attrs: { "data-pf-field": "iw-credits" } });
    m.versionNote = h("input", { type: "text", class: "pf-input", value: toText(work.version_note || work.versionNote || ""), placeholder: "版本说明（可选），例如：v1.2 修复循环播放", attrs: { "data-pf-field": "iw-version-note", autocomplete: "off" } });
    ui.interactive.meta = m;
    var metaForm = h("form", { class: "pf-form", novalidate: true, on: { submit: function (event) { event.preventDefault(); } } },
      h("div", { class: "pf-form-grid" },
        field("标题", m.title),
        field("英文标题", m.titleEn),
        field("简介", m.summary, null, "pf-span-2"),
        field("英文简介", m.summaryEn, null, "pf-span-2"),
        field("分类", m.category),
        field("日期", m.date),
        articlePicker(m,work), field("封面", m.cover), coverPicker(m.cover),
        field("许可", m.license),
        field("标签", m.tags, "用逗号分隔。", "pf-span-2"),
        field("制作说明 / 致谢", m.credits, null, "pf-span-2"),
        field("版本说明", m.versionNote, "可选；记录在作品元数据中。", "pf-span-2")
      ),
      h("div", { class: "pf-form-actions" },
        actionButton("保存元数据", "interactive-save", async function () { await saveInteractiveMetadataFlow(id); }, { className: "pf-btn-primary" }),
        h("span", { class: "pf-card-hint" }, "保存只更新元数据；不会自动公开或发布。")
      )
    );
    var metaCard = h("section", { class: "pf-card pf-iw-meta-card" },
      h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "作品元数据"), h("p", { class: "pf-card-hint" }, "标题 / 英文 / 简介 / 分类 / 封面 / 许可 / 日期 / 版本说明。保存不会发布。"))),
      metaForm
    );

    /* ---- 版本 / 发布记录 / 回滚 ---- */
    var versionList = h("div", { class: "pf-list pf-list-compact", attrs: { "data-pf-iw-versions": "" } });
    var versions = state.interactive.versions || [];
    if (!versions.length) versionList.appendChild(h("p", { class: "pf-empty pf-empty-sm", text: "还没有元数据版本记录。" }));
    versions.forEach(function (version) {
      var versionId = versionIdOf(version);
      var rollback = actionButton("回滚…", "interactive-rollback", function () { return rollbackInteractiveFlow(id, work, version); }, { className: "pf-btn-sm", attrs: { "data-pf-version-id": versionId } });
      if (!versionId) rollback.disabled = true;
      versionList.appendChild(h("div", { class: "pf-row pf-version-row" },
        h("div", { class: "pf-row-main pf-row-static" },
          h("span", { class: "pf-row-title" }, versionLabel(version), version.public ? badge("公开", "ok") : badge("私有", "muted")),
          h("span", { class: "pf-row-meta", text: [formatTime(version.created_at || version.created || ""), toText(version.reason || version.note || "")].filter(Boolean).join(" · ") || "—" })
        ),
        rollback
      ));
    });
    var releaseList = h("div", { class: "pf-list pf-list-compact", attrs: { "data-pf-iw-releases": "" } });
    var releases = state.interactive.releases || [];
    if (!releases.length) releaseList.appendChild(h("p", { class: "pf-empty pf-empty-sm", text: "还没有公开资源发布记录。" }));
    releases.forEach(function (release) {
      var fileCount = Array.isArray(release.files) ? release.files.length : (release.file_count !== undefined ? release.file_count : null);
      var meta = [formatTime(release.published_at || release.created_at || ""), fileCount !== null ? fileCount + " 个文件" : "", release.total_bytes !== undefined ? formatBytes(release.total_bytes) : "", toText(release.entry_url || "")].filter(Boolean).join(" · ");
      releaseList.appendChild(h("div", { class: "pf-row pf-row-static" },
        h("div", { class: "pf-row-main pf-row-static" },
          h("span", { class: "pf-row-title" }, "发布 " + versionLabel(release)),
          h("span", { class: "pf-row-meta", text: meta || "—" })
        )
      ));
    });
    var versionsCard = h("section", { class: "pf-card pf-iw-versions-card" },
      h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "版本与发布记录"), h("p", { class: "pf-card-hint" }, "回滚会恢复旧版元数据与公开资源（交互作品同时恢复 static/interactive/<id>/ 资源）；不会删除任何历史版本。"))),
      h("h4", { class: "pf-subtitle" }, "元数据版本"),
      versionList,
      h("h4", { class: "pf-subtitle pf-subtitle-gap" }, "交互资源发布版本"),
      releaseList
    );

    const guide=h("div",{class:"pf-card pf-form-actions"},
      h("strong",{},isPublic?"已本地发布 · 更新后请再次确认":"已导入 · 下一步编辑资料"),
      actionButton("1 编辑与关联","step-edit",()=>metaCard.scrollIntoView()),
      actionButton("2 预览","step-preview",()=>previewCard.scrollIntoView()),
      actionButton("3 检查与发布","step-check",()=>preflightCard.scrollIntoView()));
    metaForm.addEventListener("input",e=>{
      if(e.target.type==="search")return;
      guide.firstChild.textContent="资料有修改 · 请先保存";
      preflightCard.querySelector('[data-pf-action="interactive-publish"]').disabled=true;
    });
    box.append(guide,metaCard,previewCard,preflightCard);
    box.appendChild(versionsCard);
  }

  async function refreshInteractivePreflight(id) {
    setPanelStatus("interactive", "正在重新运行预检…", "loading");
    var data = await api("interactive.preflight", { id: id });
    if (state.interactive.selectedId !== id || !state.interactive.detail) return;
    state.interactive.detail.report = data && data.report && typeof data.report === "object" ? data.report : {};
    var assets = effectiveAssets(state.interactive.detail.report, state.interactive.detail.work);
    var next = {};
    assets.forEach(function (asset) {
      var path = toText(asset.path);
      if (state.interactive.checked[path] === true) next[path] = true;
    });
    state.interactive.checked = next;
    state.interactive.publishResult = null;
    setPanelStatus("interactive", "", "");
    renderInteractiveDetail();
    notify("预检报告已刷新；资源勾选已保留。", "success");
  }

  async function saveInteractiveMetadataFlow(id) {
    var m = ui.interactive && ui.interactive.meta;
    if (!m) return;
    var title = m.title.value.trim();
    if (!title) {
      notify("标题不能为空。", "warn");
      try { m.title.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    var metadata = {
      title: title,
      title_en: m.titleEn.value.trim(),
      summary: m.summary.value.trim(),
      summary_en: m.summaryEn.value.trim(),
      category: m.category.value || "interactive",
      cover: m.cover.value.trim(),
      post: m.post.value,
      license: m.license.value.trim(),
      date: m.date.value,
      tags: parseTags(m.tags.value),
      credits: m.credits.value.trim(),
      version_note: m.versionNote.value.trim()
    };
    setPanelStatus("interactive", "正在保存交互作品元数据…", "loading");
    await api("interactive.update", { id: id, metadata: metadata });
    notify("交互作品元数据已保存（未发布）。", "success");
    setPanelStatus("interactive", "", "");
    await refreshInteractiveList();
    await loadInteractiveDetail(id);
  }

  async function publishInteractiveFlow() {
    var detail = state.interactive.detail;
    if (!detail) { notify("请先选择一件交互作品。", "warn"); return; }
    var work = detail.work || {};
    var id = toText(work.id || state.interactive.selectedId);
    var report = detail.report || {};
    var info = interactiveCheckedAssets();
    var assets = info.assets;
    var entryPath = info.entryPath;
    var selected = info.selected;
    var entryInput = hub ? hub.querySelector('[data-pf-iw-resources] input[data-pf-entry="true"]') : null;
    if (!selected.length) {
      setPanelStatus("interactive", "尚未勾选任何资源：默认不公开任何文件。请先勾选入口 HTML 与需要公开的资源。", "warn");
      notify("请先勾选至少一个要公开的资源（入口 HTML 必选）。", "warn");
      if (entryInput) { try { entryInput.focus(); } catch (error) { /* 忽略 */ } }
      return;
    }
    if (selected.indexOf(entryPath) < 0) {
      setPanelStatus("interactive", "入口 HTML（" + (entryPath === "" ? "入口自身" : entryPath) + "）尚未勾选；入口必须公开，否则作品无法运行。", "error");
      notify("入口 HTML 必须勾选后才能发布。", "error");
      if (entryInput) { try { entryInput.focus(); } catch (error) { /* 忽略 */ } }
      return;
    }
    var byPath = {};
    var totalBytes = 0;
    assets.forEach(function (asset) { byPath[toText(asset.path)] = asset; });
    selected.forEach(function (path) { totalBytes += Number(byPath[path] && byPath[path].size) || 0; });
    var issues = issueList(report.issues);
    var counts = normalizeSummary(report.summary, issues);
    var details = [
      { label: "作品", value: workTitle(work) + "（" + id + "）" },
      { label: "将公开", value: selected.length + " 个文件 · 合计 " + formatBytes(totalBytes) },
      { label: "入口（必含）", value: entryPath === "" ? "（入口自身）" + toText((work.interactive && work.interactive.entry) || "index.html") : entryPath },
      { label:"封面",value:work.cover||"无" }, {label:"手记",value:work.post||"无"},
      { label: "公开目录", value: "static/interactive/" + id + "/" },
      { label: "预检状态", value: counts.errors + " 错误 / " + counts.warnings + " 警告 / " + counts.infos + " 提示" }
    ];
    selected.forEach(function (path) { details.push({ label: "公开文件", value: (path === "" ? "（入口自身）" : path) + " · " + formatBytes(byPath[path] && byPath[path].size) }); });
    var note = "请再次核对：只有上面列出的资源会被复制到公开目录。发布不会自动 git commit / push / 部署。";
    if (counts.errors > 0 || report.ok === false) note = "注意：预检报告仍有 " + counts.errors + " 个错误。后端可能拒绝发布；建议先修复问题。 " + note;
    var answer = await askConfirm({
      kicker: "PUBLISH / 发布交互作品",
      title: "发布「" + workTitle(work) + "」的 " + selected.length + " 个所选资源？",
      message: "将把所选资源复制到 static/interactive/" + id + "/，并登记到 works.json 成为公开作品。未勾选的资源不会公开。",
      details: details,
      note: note,
      confirmLabel: "确认发布所选资源",
      tone: "warn"
    });
    if (!answer.confirmed) return;
    setPanelStatus("interactive", "正在发布所选资源（" + selected.length + " 个文件）…", "loading");
    var data = await api("interactive.publish", { id: id, public_assets: selected, confirm: true });
    state.interactive.publishResult = data || {};
    notify("已发布交互作品 " + workTitle(work) + "（" + selected.length + " 个资源）" + (data && data.version !== undefined ? " · v" + toText(data.version) : "") + "。", "success");
    setPanelStatus("interactive", "", "");
    await refreshInteractiveList();
    await loadInteractiveDetail(id, { keepResult: true });
  }

  async function unpublishInteractiveFlow(id, work) {
    var answer = await askConfirm({
      kicker: "UNPUBLISH / 下架交互作品",
      title: "下架交互作品「" + workTitle(work) + "」？",
      message: "将移除 static/interactive/" + id + "/ 公开副本，并从 works.json 下架。私有暂存与版本历史保留，可稍后重新选择资源发布。",
      details: [
        { label: "作品", value: workTitle(work) + "（" + id + "）" },
        { label: "公开目录", value: "static/interactive/" + id + "/" }
      ],
      confirmLabel: "确认下架",
      tone: "danger"
    });
    if (!answer.confirmed) return;
    setPanelStatus("interactive", "正在下架交互作品…", "loading");
    await api("interactive.remove_public", { id: id, confirm: true });
    notify("交互作品已下架；私有暂存与版本历史保留。", "success");
    setPanelStatus("interactive", "", "");
    await refreshInteractiveList();
    await loadInteractiveDetail(id);
  }

  async function rollbackInteractiveFlow(id, work, version) {
    var versionId = versionIdOf(version);
    if (!versionId) { notify("该版本缺少标识，无法回滚。", "error"); return; }
    var answer = await askConfirm({
      kicker: "ROLLBACK / 回滚交互作品",
      title: "回滚「" + workTitle(work) + "」到 " + versionLabel(version) + "？",
      message: "将把作品元数据与公开资源恢复到该版本（交互作品会同时恢复 static/interactive/" + id + "/ 资源）；历史版本不会删除。回滚不会推送或部署。",
      details: [
        { label: "作品", value: workTitle(work) + "（" + id + "）" },
        { label: "版本", value: versionLabel(version) },
        { label: "时间", value: formatTime(version.created_at || version.created || "") || "—" },
        { label: "原因", value: toText(version.reason || version.note || "—") },
        { label: "原状态", value: version.public ? "公开" : "私有" }
      ],
      confirmLabel: "确认回滚",
      tone: "warn"
    });
    if (!answer.confirmed) return;
    setPanelStatus("interactive", "正在回滚交互作品…", "loading");
    await api("interactive.rollback", { id: id, version_id: versionId, confirm: true });
    notify("交互作品已回滚到 " + versionLabel(version) + "。", "success");
    setPanelStatus("interactive", "", "");
    await refreshInteractiveList();
    await loadInteractiveDetail(id);
  }

  /* =====================================================================
   * 下载（浏览器内 Blob；支持 {filename, content} 与 {filename, base64}）
   * ===================================================================== */

  function base64ToBytes(text) {
    var binary = atob(toText(text));
    var bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return bytes;
  }

  function downloadExport(data, fallbackName) {
    var payload = data && typeof data === "object" ? data : {};
    var filename = safeFilename(payload.filename || fallbackName || "export");
    var blob;
    if (typeof payload.base64 === "string" && payload.base64) {
      blob = new Blob([base64ToBytes(payload.base64)], { type: payload.mime || payload.content_type || guessMime(filename) });
    } else {
      var content = payload.content !== undefined && payload.content !== null ? String(payload.content) : "";
      blob = new Blob([content], { type: payload.mime || payload.content_type || guessMime(filename) });
    }
    var url = URL.createObjectURL(blob);
    var link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.rel = "noopener";
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    window.setTimeout(function () {
      if (link.parentNode) link.parentNode.removeChild(link);
      try { URL.revokeObjectURL(url); } catch (error) { /* 忽略 */ }
    }, 2000);
    return { filename: filename, size: blob.size };
  }

  /* =====================================================================
   * 分区六：作品集（works_registry / platform_ops）
   * ===================================================================== */

  var WORK_CATEGORIES = ["writing", "notes", "research", "math", "photography", "music", "interactive", "original"];

  function workIsPublic(work) {
    if (!work || typeof work !== "object") return false;
    if (work.public === true || work.public_state === true) return true;
    if (typeof work.public_state === "string") return work.public_state === "published" || work.public_state === "legacy";
    return work.visibility === "public" && work.status === "published";
  }

  function isInteractiveWork(work) {
    return !!(work && (toText(work.kind) === "interactive" || work.has_interactive === true));
  }

  function buildPortfolioPanel() {
    ui.works = {};
    ui.works.count = h("span", { class: "pf-count-badge", attrs: { "data-pf-works-count": "" } });
    ui.works.list = h("div", { class: "pf-list", attrs: { "data-pf-works": "", "data-pf-list": "works" } });
    ui.works.detail = h("div", { class: "pf-work-detail", attrs: { "data-pf-work-detail": "" } });
    ui.works.search = h("input", { type: "search", class: "pf-input pf-search", placeholder: "搜索标题、ID、分类或标签…", attrs: { "aria-label": "搜索作品", "data-pf-field": "work-search", autocomplete: "off" } });
    ui.works.filter = h("select", { class: "pf-input pf-filter", attrs: { "aria-label": "筛选作品状态", "data-pf-field": "work-filter" } },
      h("option", { value: "" }, "全部作品"),
      h("option", { value: "public" }, "已公开"),
      h("option", { value: "private" }, "私有"),
      h("option", { value: "interactive" }, "交互作品")
    );
    ui.works.search.addEventListener("input", renderWorksList);
    ui.works.filter.addEventListener("change", renderWorksList);
    var refreshBtn = actionButton("↻ 刷新", "work-refresh", async function () {
      await refreshWorksList();
      if (state.works.selectedId) {
        var exists = state.works.items.some(function (work) { return toText(work.id) === state.works.selectedId; });
        if (exists) await loadWorkDetail(state.works.selectedId);
      }
      notify("作品列表已刷新。", "success");
    }, { className: "pf-btn-sm pf-btn-ghost" });
    var listCard = h("aside", { class: "pf-card pf-works-list-card" },
      h("div", { class: "pf-card-head" },
        h("div", { class: "pf-card-title-row" }, h("h3", { class: "pf-card-title" }, "作品集"), ui.works.count),
        h("div", { class: "pf-card-actions" }, refreshBtn)
      ),
      h("p", { class: "pf-card-hint" }, "合并列出私有作品与 works.json 中的公开作品。编辑元数据只写私有记录；发布 / 下架 / 回滚都需确认。"),
      h("div", { class: "pf-toolbar pf-toolbar-wrap" }, ui.works.search, ui.works.filter),
      h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "portfolio" } }),
      ui.works.list
    );
    return h("div", { class: "pf-works-layout" }, listCard, ui.works.detail);
  }

  function workMatches(work, query, filter) {
    if (filter === "public" && !workIsPublic(work)) return false;
    if (filter === "private" && workIsPublic(work)) return false;
    if (filter === "interactive" && !isInteractiveWork(work)) return false;
    if (!query) return true;
    var haystack = [work.title, work.title_en, work.id, work.category, work.series, kindLabel(work.kind), parseTags(work.tags).join(" "), toText(work.summary)].map(toText).join(" ").toLowerCase();
    return haystack.indexOf(query) >= 0;
  }

  function renderWorksList() {
    if (!ui.works || !ui.works.list) return;
    var works = state.works.items || [];
    var query = toText(ui.works.search && ui.works.search.value).trim().toLowerCase();
    var filter = toText(ui.works.filter && ui.works.filter.value);
    var visible = works.filter(function (work) { return workMatches(work, query, filter); });
    if (ui.works.count) ui.works.count.textContent = visible.length === works.length ? String(works.length) : visible.length + " / " + works.length;
    var box = ui.works.list;
    clear(box);
    if (!works.length) {
      box.appendChild(h("p", { class: "pf-empty", text: "还没有登记的作品。可在「交互作品」导入并发布，或在创作档案中发布草稿。" }));
      return;
    }
    if (!visible.length) {
      box.appendChild(h("p", { class: "pf-empty", text: "没有符合筛选条件的作品。" }));
      return;
    }
    visible.forEach(function (work) {
      var id = toText(work.id);
      var selected = id && id === state.works.selectedId;
      var meta = [toText(work.id), kindLabel(work.kind), toText(work.category), toText(work.date), work.version !== undefined ? "v" + toText(work.version) : ""].filter(Boolean).join(" · ");
      var badges = h("span", { class: "pf-row-badges" },
        workIsPublic(work) ? badge("已公开", "ok") : badge("私有", "muted"),
        isInteractiveWork(work) ? badge("交互", "info") : null
      );
      var main = h("button", {
        class: "pf-row-main",
        type: "button",
        attrs: { "data-pf-action": "work-select", "data-pf-id": id, "aria-current": selected ? "true" : null }
      },
        h("span", { class: "pf-row-title", text: workTitle(work) }),
        h("span", { class: "pf-row-meta", text: meta || "—" }),
        badges
      );
      main.addEventListener("click", function () {
        runAction(main, function () { return selectWork(id); });
      });
      box.appendChild(h("div", { class: "pf-row pf-row-select" + (selected ? " is-selected" : "") }, main));
    });
  }

  async function refreshWorksList() {
    var data = await api("work.list");
    state.works.items = Array.isArray(data.works) ? data.works : [];
    state.works.loaded = true;
    state.loaded.portfolio = true;
    renderWorksList();
    updateCounts();
    return state.works.items;
  }

  async function loadPortfolio(options) {
    var opts = options || {};
    if (state.works.loaded && !opts.force) {
      renderWorksList();
      return true;
    }
    setPanelStatus("portfolio", "正在读取作品列表…", "loading");
    try {
      await refreshWorksList();
      setPanelStatus("portfolio", "", "");
      if (state.works.selectedId) {
        var exists = state.works.items.some(function (work) { return toText(work.id) === state.works.selectedId; });
        if (exists) await loadWorkDetail(state.works.selectedId);
        else { state.works.selectedId = ""; state.works.detail = null; state.works.versions = []; state.works.dirty = false; renderWorkDetail(); }
      } else {
        renderWorkDetail();
      }
      return true;
    } catch (error) {
      setPanelStatus("portfolio", errorText(error), "error");
      showEmpty(ui.works.list, "读取作品失败：" + errorText(error));
      notify(errorText(error), "error");
      return false;
    }
  }

  async function selectWork(id) {
    if (state.works.selectedId === id && state.works.detail) return;
    if (state.works.dirty) {
      var answer = await askConfirm({
        kicker: "UNSAVED / 未保存",
        title: "放弃未保存的作品修改？",
        message: "当前作品元数据有尚未保存的修改，切换到其他作品会丢失这些修改。",
        confirmLabel: "放弃修改并切换",
        tone: "danger"
      });
      if (!answer.confirmed) return;
    }
    state.works.selectedId = id;
    state.works.dirty = false;
    renderWorksList();
    await loadWorkDetail(id);
  }

  async function loadWorkDetail(id) {
    var data = await api("work.get", { id: id });
    if (state.works.selectedId !== id) return;
    state.works.detail = {
      work: data.work && typeof data.work === "object" ? data.work : {},
      is_private: data.is_private,
      public: data.public,
      versions: Array.isArray(data.versions) ? data.versions : []
    };
    state.works.versions = state.works.detail.versions;
    state.works.dirty = false;
    renderWorkDetail();
  }

  function markWorkDirty() {
    if (!state.works.detail) return;
    if (state.works.dirty) return;
    state.works.dirty = true;
    updateWorkDirtyBadge();
  }

  function updateWorkDirtyBadge() {
    if (!ui.works || !ui.works.form || !ui.works.form.dirty) return;
    var dirty = !!state.works.dirty;
    ui.works.form.dirty.textContent = dirty ? "● 有未保存的修改" : "已保存";
    ui.works.form.dirty.className = "pf-dirty" + (dirty ? " is-dirty" : "");
  }

  function renderWorkDetail() {
    var box = ui.works && ui.works.detail;
    if (!box) return;
    clear(box);
    var detail = state.works.detail;
    if (!detail || !state.works.selectedId) {
      box.appendChild(h("div", { class: "pf-empty pf-empty-lg" },
        h("strong", { text: "选择一件作品" }),
        h("span", { text: "从左侧选择作品查看并编辑元数据、发布 / 下架、版本回滚与导出。发布前会再次确认，不会自动 commit / push / 部署。" })
      ));
      return;
    }
    var work = detail.work || {};
    var id = toText(work.id || state.works.selectedId);
    var interactive = isInteractiveWork(work);
    var isPublic = !!(detail.public === true || workIsPublic(work));
    var f = {};
    f.title = h("input", { type: "text", class: "pf-input", value: toText(work.title), attrs: { "data-pf-field": "work-title", autocomplete: "off", maxlength: "200" } });
    f.titleEn = h("input", { type: "text", class: "pf-input", value: toText(work.title_en), attrs: { "data-pf-field": "work-title-en", autocomplete: "off", maxlength: "200" } });
    f.summary = h("textarea", { class: "pf-input", rows: "2", value: toText(work.summary || work.description || ""), attrs: { "data-pf-field": "work-summary" } });
    f.summaryEn = h("textarea", { class: "pf-input", rows: "2", value: toText(work.summary_en || work.description_en || ""), attrs: { "data-pf-field": "work-summary-en" } });
    var kindOptions = KINDS.map(function (item) { return h("option", { value: item.id, text: item.label }); });
    var currentKind = toText(work.kind || "article");
    if (!KIND_LABELS[currentKind]) kindOptions.push(h("option", { value: currentKind, text: currentKind }));
    f.kind = h("select", { class: "pf-input", attrs: { "data-pf-field": "work-kind" } }, kindOptions);
    f.kind.value = currentKind;
    f.category = h("input", { type: "text", class: "pf-input", value: toText(work.category), placeholder: "writing / notes / research / …", attrs: { "data-pf-field": "work-category", autocomplete: "off", list: "pf-work-category-list" } });
    f.tags = h("input", { type: "text", class: "pf-input", value: Array.isArray(work.tags) ? work.tags.join(", ") : toText(work.tags), placeholder: "标签一, 标签二", attrs: { "data-pf-field": "work-tags", autocomplete: "off" } });
    f.series = h("input", { type: "text", class: "pf-input", value: toText(work.series), placeholder: "系列 / 专题名称（可选）", attrs: { "data-pf-field": "work-series", autocomplete: "off" } });
    f.seriesOrder = h("input", { type: "number", class: "pf-input", value: toText(work.series_order || 0), min: "0", step: "1", attrs: { "data-pf-field": "work-series-order" } });
    f.date = h("input", { type: "date", class: "pf-input", value: toText(work.date).slice(0, 10), attrs: { "data-pf-field": "work-date" } });
    f.cover = h("input", { type: "text", class: "pf-input", value: toText(work.cover), placeholder: "static/images/… 或 static/portfolio/…", attrs: { "data-pf-field": "work-cover", autocomplete: "off" } });
    f.downloads = h("textarea", { class: "pf-input", rows: "3", value: downloadsToText(work.downloads), placeholder: "每行一条：显示名称 | 文件路径（可只写路径）\n例如：PDF 下载 | static/portfolio/xxx.pdf", attrs: { "data-pf-field": "work-downloads" } });
    f.related = h("input", { type: "text", class: "pf-input", value: Array.isArray(work.related) ? work.related.join(", ") : toText(work.related), placeholder: "相关作品 ID，用逗号分隔", attrs: { "data-pf-field": "work-related", autocomplete: "off" } });
    f.license = h("input", { type: "text", class: "pf-input", value: toText(work.license), placeholder: "例如：CC BY-NC-SA 4.0", attrs: { "data-pf-field": "work-license", autocomplete: "off" } });
    f.credits = h("textarea", { class: "pf-input", rows: "2", value: toText(work.credits), placeholder: "制作说明 / 素材来源 / 致谢（可选）", attrs: { "data-pf-field": "work-credits" } });
    f.dirty = h("span", { class: "pf-dirty", attrs: { "data-pf-dirty": "" } });
    f.status = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "work-editor" } });

    var actions = h("div", { class: "pf-editor-actions" });
    actions.appendChild(actionButton("保存元数据", "work-save", async function () { await saveWorkFlow(); }, { className: "pf-btn-primary" }));
    if (interactive) {
      actions.appendChild(actionButton("前往交互作品：选择公开资源并发布 →", "work-open-interactive", async function () { await openInteractiveWork(id); }, { className: "pf-btn-warn" }));
    } else {
      actions.appendChild(actionButton(isPublic ? "重新发布…" : "发布…", "work-publish", async function () { await publishWorkFlow(); }, { className: "pf-btn-warn", title: "发布到 works.json（需确认）" }));
    }
    if (isPublic) actions.appendChild(actionButton("下架…", "work-unpublish", async function () { await unpublishWorkFlow(id); }, { className: "pf-btn-danger" }));
    actions.appendChild(f.dirty);

    var form = h("form", { class: "pf-form", novalidate: true, on: { submit: function (event) { event.preventDefault(); } } },
      h("datalist", { id: "pf-work-category-list" }, WORK_CATEGORIES.map(function (value) { return h("option", { value: value }); })),
      h("div", { class: "pf-form-grid" },
        field("标题", f.title),
        field("英文标题", f.titleEn),
        field("简介", f.summary, null, "pf-span-2"),
        field("英文简介", f.summaryEn, null, "pf-span-2"),
        field("类型", f.kind),
        field("分类", f.category, "英文标识，如 writing / research / photography。"),
        field("标签", f.tags, "用逗号分隔。"),
        field("系列", f.series, "可选；专题 / 系列名称。"),
        field("系列序号", f.seriesOrder, "可选；数字越小越靠前。"),
        field("日期", f.date),
        field("封面", f.cover), coverPicker(f.cover),
        field("许可", f.license),
        field("下载列表", f.downloads, "每行一条：显示名称 | 文件路径（可只写路径）。", "pf-span-2"),
        field("相关作品", f.related, "相关作品 ID，用逗号分隔。", "pf-span-2"),
        field("制作说明 / 致谢", f.credits, null, "pf-span-2")
      ),
      actions,
      f.status
    );
    ui.works.form = f;
    [f.title, f.titleEn, f.summary, f.summaryEn, f.kind, f.category, f.tags, f.series, f.seriesOrder, f.date, f.cover, f.downloads, f.related, f.license, f.credits].forEach(function (control) {
      control.addEventListener("input", markWorkDirty);
      control.addEventListener("change", markWorkDirty);
    });
    updateWorkDirtyBadge();

    var editorCard = h("section", { class: "pf-card pf-work-editor-card" },
      h("div", { class: "pf-card-head" },
        h("div", null,
          h("div", { class: "pf-card-title-row" }, h("h3", { class: "pf-card-title" }, workTitle(work)), isPublic ? badge("已公开", "ok") : badge("私有", "muted"), interactive ? badge("交互作品", "info") : null, badge("ID " + id, "muted")),
          h("p", { class: "pf-card-hint" }, interactive ? "交互作品的预览、资源选择与发布请在「交互作品」中操作；此处可编辑登记元数据、下架、回滚与导出。" : "元数据保存只写私有作品记录；发布到 works.json、下架与回滚都需要确认，不会自动 commit / push / 部署。")
        )
      ),
      form
    );

    /* ---- 版本 / 回滚 / 导出 ---- */
    var versionList = h("div", { class: "pf-list pf-list-compact", attrs: { "data-pf-work-versions": "" } });
    var versions = state.works.versions || [];
    if (!versions.length) versionList.appendChild(h("p", { class: "pf-empty pf-empty-sm", text: "还没有版本记录；发布或保存时会自动快照。" }));
    versions.forEach(function (version) {
      var versionId = versionIdOf(version);
      var rollback = actionButton("回滚…", "work-rollback", function () { return rollbackWorkFlow(id, work, version, interactive); }, { className: "pf-btn-sm", attrs: { "data-pf-version-id": versionId } });
      if (!versionId) rollback.disabled = true;
      versionList.appendChild(h("div", { class: "pf-row pf-version-row" },
        h("div", { class: "pf-row-main pf-row-static" },
          h("span", { class: "pf-row-title" }, versionLabel(version), version.public ? badge("公开", "ok") : badge("私有", "muted")),
          h("span", { class: "pf-row-meta", text: [formatTime(version.created_at || version.created || ""), toText(version.reason || version.note || "")].filter(Boolean).join(" · ") || "—" })
        ),
        rollback
      ));
    });
    var exportActions = h("div", { class: "pf-form-actions" },
      actionButton("导出 JSON", "work-export-json", function () { return exportWorkFlow(id, "json"); }, { className: "pf-btn-sm", attrs: { "data-pf-format": "json" } }),
      actionButton("导出 Markdown", "work-export-markdown", function () { return exportWorkFlow(id, "markdown"); }, { className: "pf-btn-sm", attrs: { "data-pf-format": "markdown" } }),
      actionButton("导出 HTML", "work-export-html", function () { return exportWorkFlow(id, "html"); }, { className: "pf-btn-sm", attrs: { "data-pf-format": "html" } })
    );
    var exportStatus = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "work-export" } });
    var versionsCard = h("section", { class: "pf-card pf-work-versions-card" },
      h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "版本、回滚与导出"), h("p", { class: "pf-card-hint" }, interactive ? "回滚会同时恢复交互作品公开资源与元数据；历史版本不会删除。" : "回滚会恢复旧版作品记录（若旧版公开则同步更新 works.json）；历史版本不会删除。"))),
      versionList,
      h("div", { class: "pf-subhead" }, h("h4", { class: "pf-subtitle" }, "导出此作品"), h("span", { class: "pf-subhint" }, "仅导出公开安全字段，不含私有源路径或凭据；在浏览器内生成下载。")),
      exportActions,
      exportStatus
    );
    ui.works.exportStatus = exportStatus;

    box.appendChild(editorCard);
    box.appendChild(versionsCard);
  }

  function readWorkForm() {
    var f = ui.works.form;
    return {
      title: f.title.value.trim(),
      title_en: f.titleEn.value.trim(),
      summary: f.summary.value.trim(),
      summary_en: f.summaryEn.value.trim(),
      kind: f.kind.value,
      category: f.category.value.trim(),
      tags: parseTags(f.tags.value),
      series: f.series.value.trim(),
      series_order: Number(f.seriesOrder.value) || 0,
      date: f.date.value,
      cover: f.cover.value.trim(),
      downloads: parseDownloads(f.downloads.value),
      related: parseTags(f.related.value),
      license: f.license.value.trim(),
      credits: f.credits.value.trim()
    };
  }

  async function saveWorkFlow() {
    var detail = state.works.detail;
    if (!detail) return;
    var f = ui.works.form;
    if (!f) return;
    if (!f.title.value.trim()) {
      notify("作品标题不能为空。", "warn");
      try { f.title.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    var original = detail.work || {};
    var edits = readWorkForm();
    var payload = Object.assign({}, original);
    delete payload.public_state;
    delete payload.has_interactive;
    delete payload.processed_bytes;
    Object.keys(edits).forEach(function (key) { payload[key] = edits[key]; });
    setPanelStatus("portfolio", "正在保存作品元数据…", "loading");
    var data = await api("work.save", { work: payload });
    var saved = data && data.work && typeof data.work === "object" ? data.work : null;
    var newId = toText((saved && saved.id) || original.id || state.works.selectedId);
    state.works.dirty = false;
    if (saved) detail.work = Object.assign({}, original, saved);
    notify("作品元数据已保存（未发布）。", "success");
    setPanelStatus("portfolio", "", "");
    await refreshWorksList();
    state.works.selectedId = newId;
    await loadWorkDetail(newId);
  }

  async function publishWorkFlow() {
    var detail = state.works.detail;
    if (!detail) return;
    if (state.works.dirty) {
      await saveWorkFlow();
      notify("已自动保存当前修改。", "info");
    }
    detail = state.works.detail;
    var work = detail.work || {};
    var id = toText(work.id || state.works.selectedId);
    if (isInteractiveWork(work)) {
      notify("交互作品请在「交互作品」分区预览、预检并显式勾选公开资源后发布。", "warn");
      return;
    }
    var answer = await askConfirm({
      kicker: "PUBLISH / 发布作品",
      title: "发布作品《" + workTitle(work) + "》？",
      message: "将把作品登记到公开作品集 works.json 并生成版本快照；不会自动 git commit / push / 部署。若元数据校验失败，后端会拒绝并说明原因。",
      details: [
        { label: "作品", value: workTitle(work) + "（" + id + "）" },
        { label: "类型", value: kindLabel(work.kind) },
        { label: "分类", value: toText(work.category) || "—" },
        { label: "日期", value: toText(work.date) || "（未填写）" },
        { label: "写入位置", value: "works.json（公开作品集）" }
      ],
      note: "发布后作品会出现在公开作品集与站点构建中。请确认内容、封面、下载与许可信息无误。",
      confirmLabel: "确认发布",
      tone: "warn"
    });
    if (!answer.confirmed) return;
    setPanelStatus("portfolio", "正在发布作品…", "loading");
    var data = await api("work.publish", { id: id, confirm: true });
    notify("作品已发布：" + workTitle(work) + (data && data.version !== undefined ? " · v" + toText(data.version) : "") + "。", "success");
    setPanelStatus("portfolio", "", "");
    await refreshWorksList();
    await loadWorkDetail(id);
  }

  async function unpublishWorkFlow(id) {
    var detail = state.works.detail;
    var work = detail && detail.work ? detail.work : {};
    var answer = await askConfirm({
      kicker: "UNPUBLISH / 下架作品",
      title: "下架作品《" + workTitle(work) + "》？",
      message: "将把作品从 works.json 移除并标记为私有；版本历史保留。若为交互作品，同时下架其公开资源。不会自动 git commit / push / 部署。",
      details: [
        { label: "作品", value: workTitle(work) + "（" + id + "）" },
        { label: "类型", value: kindLabel(work.kind) }
      ],
      confirmLabel: "确认下架",
      tone: "danger"
    });
    if (!answer.confirmed) return;
    setPanelStatus("portfolio", "正在下架作品…", "loading");
    await api("work.unpublish", { id: id, confirm: true });
    notify("作品已下架；版本历史保留。", "success");
    setPanelStatus("portfolio", "", "");
    await refreshWorksList();
    await loadWorkDetail(id);
  }

  async function rollbackWorkFlow(id, work, version, interactive) {
    var versionId = versionIdOf(version);
    if (!versionId) { notify("该版本缺少标识，无法回滚。", "error"); return; }
    var answer = await askConfirm({
      kicker: "ROLLBACK / 回滚作品",
      title: "回滚《" + workTitle(work) + "》到 " + versionLabel(version) + "？",
      message: interactive
        ? "将把作品元数据与公开资源恢复到该版本（交互作品同时恢复 static/interactive/" + id + "/ 资源）；历史版本不会删除。"
        : "将恢复该版本的作品记录；若旧版是公开的，会同步更新 works.json；历史版本不会删除。",
      details: [
        { label: "作品", value: workTitle(work) + "（" + id + "）" },
        { label: "版本", value: versionLabel(version) },
        { label: "时间", value: formatTime(version.created_at || version.created || "") || "—" },
        { label: "原因", value: toText(version.reason || version.note || "—") },
        { label: "原状态", value: version.public ? "公开" : "私有" }
      ],
      confirmLabel: "确认回滚",
      tone: "warn"
    });
    if (!answer.confirmed) return;
    setPanelStatus("portfolio", "正在回滚作品…", "loading");
    if (interactive) await api("interactive.rollback", { id: id, version_id: versionId, confirm: true });
    else await api("work.rollback", { id: id, version_id: versionId, confirm: true });
    notify("作品已回滚到 " + versionLabel(version) + "。", "success");
    setPanelStatus("portfolio", "", "");
    await refreshWorksList();
    await loadWorkDetail(id);
  }

  async function exportWorkFlow(id, format) {
    if (ui.works && ui.works.exportStatus) setStatusNode(ui.works.exportStatus, "正在生成 " + toText(format).toUpperCase() + " 导出…", "loading");
    var data = await api("work.export", { id: id, format: format });
    var info = downloadExport(data, "work-" + id + "." + (format === "markdown" ? "md" : format));
    if (ui.works && ui.works.exportStatus) setStatusNode(ui.works.exportStatus, "已生成下载：" + info.filename + "（" + formatBytes(info.size) + "）", "ok");
    notify("导出已生成并开始下载：" + info.filename, "success");
  }

  /* =====================================================================
   * 分区七：发布与迁移（检查 / 备份 / 导出 / 本地定时发布）
   * ===================================================================== */

  function buildPublishPanel() {
    ui.publish = {};

    /* ---- 检查 ---- */
    var checkType = h("select", { class: "pf-input", attrs: { "data-pf-field": "check-type" } },
      h("option", { value: "draft" }, "私有草稿"),
      h("option", { value: "work" }, "作品（含交互作品）"),
      h("option", { value: "post" }, "文章（posts/ 最近更新）")
    );
    var checkTarget = h("select", { class: "pf-input", attrs: { "data-pf-field": "check-target" } });
    var checkStatus = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "ops-check" } });
    var checkResult = h("div", { class: "pf-check-result-box", attrs: { "data-pf-check-result": "" } });
    var checkBtn = actionButton("运行检查", "ops-check", runCheckFlow, { className: "pf-btn-primary" });
    checkType.addEventListener("change", function () { fillPublishTargets("check"); });
    var checkCard = h("section", { class: "pf-card pf-check-card" },
      h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "发布前检查"), h("p", { class: "pf-card-hint" }, "复用 platform_ops.check_target：元数据校验、资源 / 交互预检、隐私与凭据扫描。只读，不写任何文件。"))),
      h("div", { class: "pf-form-grid" },
        field("目标类型", checkType),
        field("目标", checkTarget)
      ),
      checkStatus, checkResult,
      h("div", { class: "pf-form-actions" }, checkBtn)
    );

    /* ---- 导出 ---- */
    var exportType = h("select", { class: "pf-input", attrs: { "data-pf-field": "export-type" } },
      h("option", { value: "portfolio" }, "作品集（全部公开作品与文章索引）"),
      h("option", { value: "work" }, "指定作品"),
      h("option", { value: "draft" }, "指定草稿")
    );
    var exportTarget = h("select", { class: "pf-input", attrs: { "data-pf-field": "export-target" } });
    var exportTargetField = field("目标对象", exportTarget);
    exportTargetField.hidden = true;
    var exportFormat = h("select", { class: "pf-input", attrs: { "data-pf-field": "export-format" } },
      h("option", { value: "json" }, "JSON"),
      h("option", { value: "markdown" }, "Markdown"),
      h("option", { value: "html" }, "HTML"),
      h("option", { value: "zip" }, "ZIP")
    );
    var exportStatus = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "ops-export" } });
    var exportResult = h("div", { class: "pf-check-result-box", attrs: { "data-pf-export-result": "" } });
    var exportBtn = actionButton("生成导出并下载", "ops-export", runExportFlow, { className: "pf-btn-primary" });
    exportType.addEventListener("change", function () {
      exportTargetField.hidden = exportType.value === "portfolio";
      fillPublishTargets("export");
    });
    var exportCard = h("section", { class: "pf-card pf-export-card" },
      h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "导出下载"), h("p", { class: "pf-card-hint" }, "导出仅含公开内容或指定草稿 / 作品，不含私稿、快照或凭据。JSON / Markdown / HTML / ZIP 均由后端生成；文件在浏览器内触发下载，不联网。"))),
      h("div", { class: "pf-form-grid" },
        field("导出范围", exportType),
        field("格式", exportFormat),
        exportTargetField
      ),
      exportStatus, exportResult,
      h("div", { class: "pf-form-actions" }, exportBtn)
    );

    /* ---- 备份 ---- */
    var backupNote = h("input", { type: "text", class: "pf-input", placeholder: "备份备注（可选），例如：发布摄影集之前", attrs: { "data-pf-field": "backup-note", autocomplete: "off", maxlength: "160" } });
    var backupStatus = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "ops-backup" } });
    var backupResult = h("div", { class: "pf-restore-result", attrs: { "data-pf-restore-result": "" } });
    var backupList = h("div", { class: "pf-list", attrs: { "data-pf-backups": "", "data-pf-list": "backups" } });
    var backupBtn = actionButton("创建备份…", "backup-create", createBackupFlow, { className: "pf-btn-primary" });
    var backupCard = h("section", { class: "pf-card pf-backup-card" },
      h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "本地备份与恢复"), h("p", { class: "pf-card-hint" }, "备份 ZIP 写入 state/backups/：包含 posts/、works.json、公开静态资源与私有创作状态；不包含凭据、排期、导出或备份自身；不写 Git、不联网。恢复默认写入 state/restores/ 下的新目录，不覆盖当前内容。"))),
      h("div", { class: "pf-form-grid" }, field("备份备注", backupNote, null, "pf-span-2")),
      backupStatus, backupResult,
      h("div", { class: "pf-form-actions" }, backupBtn),
      backupList
    );

    /* ---- 本地定时发布 ---- */
    var scheduleType = h("select", { class: "pf-input", attrs: { "data-pf-field": "schedule-type" } },
      h("option", { value: "draft" }, "私有草稿 → 发布为文章"),
      h("option", { value: "work" }, "作品 → 发布到作品集")
    );
    var scheduleTarget = h("select", { class: "pf-input", attrs: { "data-pf-field": "schedule-target" } });
    var scheduleDue = h("input", { type: "datetime-local", class: "pf-input", attrs: { "data-pf-field": "schedule-due" } });
    var scheduleStatus = h("p", { class: "pf-status", attrs: { role: "status", "data-pf-status": "ops-schedule" } });
    var scheduleList = h("div", { class: "pf-list", attrs: { "data-pf-schedule": "", "data-pf-list": "schedule" } });
    var scheduleAddBtn = actionButton("添加排期…", "schedule-add", addScheduleFlow, { className: "pf-btn-primary" });
    scheduleType.addEventListener("change", function () { fillPublishTargets("schedule"); });
    var scheduleNote = h("div", { class: "pf-note is-warn pf-schedule-note", attrs: { "data-pf-schedule-note": "" } }, SCHEDULE_NOTE);
    var scheduleCard = h("section", { class: "pf-card pf-schedule-card" },
      h("div", { class: "pf-card-head" }, h("div", null, h("h3", { class: "pf-card-title" }, "本地定时发布"), h("p", { class: "pf-card-hint" }, "安全本地排期：只在本机 Studio 运行时由调度线程执行；不是云端定时任务。"))),
      scheduleNote,
      h("div", { class: "pf-form-grid" },
        field("目标类型", scheduleType),
        field("目标", scheduleTarget),
        field("发布时间（北京时间 UTC+8）", scheduleDue, "格式 YYYY-MM-DDTHH:MM，按北京时间解释；必须晚于当前时间。", "pf-span-2")
      ),
      scheduleStatus,
      h("div", { class: "pf-form-actions" }, scheduleAddBtn),
      scheduleList
    );

    ui.publish = {
      checkType: checkType, checkTarget: checkTarget, checkStatus: checkStatus, checkResult: checkResult,
      exportType: exportType, exportTarget: exportTarget, exportTargetField: exportTargetField, exportFormat: exportFormat, exportStatus: exportStatus, exportResult: exportResult,
      backupNote: backupNote, backupStatus: backupStatus, backupResult: backupResult, backupList: backupList,
      scheduleType: scheduleType, scheduleTarget: scheduleTarget, scheduleDue: scheduleDue, scheduleStatus: scheduleStatus, scheduleList: scheduleList, scheduleNote: scheduleNote
    };

    ui.queue=h("div",{class:"pf-card pf-span-2"});
    return h("div", { class: "pf-publish-grid" },ui.queue,
      checkCard,
      exportCard,
      h("div", { class: "pf-span-2" }, backupCard),
      h("div", { class: "pf-span-2" }, scheduleCard)
    );
  }

  function targetOptions(type) {
    var dashboard = state.dashboard || {};
    if (type === "draft") {
      return (Array.isArray(dashboard.drafts) ? dashboard.drafts : []).map(function (draft) {
        return { id: draftId(draft), label: draftTitle(draft) + "（" + kindLabel(draft.kind) + "）" };
      }).filter(function (item) { return item.id; });
    }
    if (type === "work" || type === "interactive") {
      return (Array.isArray(dashboard.works) ? dashboard.works : []).map(function (work) {
        return { id: toText(work.id), label: workTitle(work) + "（" + kindLabel(work.kind) + (workIsPublic(work) ? " · 已公开" : " · 私有") + "）" };
      }).filter(function (item) { return item.id; });
    }
    if (type === "post") {
      return (Array.isArray(dashboard.recent) ? dashboard.recent : []).map(function (item) {
        return { id: toText(item.slug), label: toText(item.title || item.slug) + (item.draft ? "（posts 草稿）" : "（已发布）") };
      }).filter(function (item) { return item.id; });
    }
    return [];
  }

  function fillTargetSelect(select, options, emptyLabel) {
    if (!select) return;
    var previous = select.value;
    clear(select);
    if (!options.length) {
      select.appendChild(h("option", { value: "" }, emptyLabel || "（暂无可选目标）"));
      select.value = "";
      select.disabled = true;
      return;
    }
    select.disabled = false;
    options.forEach(function (item) { select.appendChild(h("option", { value: item.id, text: item.label })); });
    var still = options.some(function (item) { return item.id === previous; });
    select.value = still ? previous : options[0].id;
  }

  /** 导出格式按后端实际能力调整：作品/草稿 json|markdown|html；作品集另支持 zip。 */
  function updateExportFormats() {
    var p = ui.publish;
    if (!p || !p.exportFormat) return;
    var type = p.exportType.value;
    var formats = type === "portfolio"
      ? [["json", "JSON"], ["markdown", "Markdown"], ["html", "HTML"], ["zip", "ZIP（含三种格式）"]]
      : [["json", "JSON"], ["markdown", "Markdown"], ["html", "HTML"]];
    var previous = p.exportFormat.value;
    clear(p.exportFormat);
    formats.forEach(function (pair) { p.exportFormat.appendChild(h("option", { value: pair[0], text: pair[1] })); });
    p.exportFormat.value = formats.some(function (pair) { return pair[0] === previous; }) ? previous : formats[0][0];
  }

  function fillPublishTargets(which) {
    var p = ui.publish;
    if (!p) return;
    if (which === "check") fillTargetSelect(p.checkTarget, targetOptions(p.checkType.value), "（暂无可检查的目标）");
    else if (which === "export") {
      var type = p.exportType.value;
      p.exportTargetField.hidden = type === "portfolio";
      updateExportFormats();
      if (type !== "portfolio") fillTargetSelect(p.exportTarget, targetOptions(type), type === "work" ? "（暂无作品）" : "（暂无私有草稿）");
    } else if (which === "schedule") fillTargetSelect(p.scheduleTarget, targetOptions(p.scheduleType.value), p.scheduleType.value === "work" ? "（暂无作品）" : "（暂无私有草稿）");
  }

  function renderPublishTargets() {
    fillPublishTargets("check");
    fillPublishTargets("export");
    fillPublishTargets("schedule");
  }

  function renderCheckResult() {
    var box = ui.publish && ui.publish.checkResult;
    if (!box) return;
    clear(box);
    var data = state.publish.checkResult;
    if (!data) return;
    var issues = collectCheckIssues(data);
    var counts = normalizeSummary(data.summary, issues);
    var ok = data.ok !== false && counts.errors === 0;
    var target = state.publish.checkTarget || {};
    var card = h("div", { class: "pf-check-result " + (ok ? "is-ok" : "is-bad"), attrs: { "data-pf-ops-check-result": "" } },
      h("div", { class: "pf-check-head" }, h("h4", { class: "pf-subtitle" }, "检查结果"), summaryChips(counts, ok))
    );
    card.appendChild(kv("目标", (target.type === "draft" ? "私有草稿" : target.type === "work" ? "作品" : target.type === "post" ? "文章" : toText(target.type)) + " · " + toText(target.id)));
    if (issues.length) appendIssueList(card, issues);
    else card.appendChild(h("p", { class: "pf-check-ok", text: ok ? "检查通过：没有发现阻塞问题。" : "检查未通过，但服务端没有返回具体问题。" }));
    box.appendChild(card);
  }

  async function runCheckFlow() {
    var p = ui.publish;
    var type = p.checkType.value;
    var id = p.checkTarget.value;
    if (!id) {
      setStatusNode(p.checkStatus, "请先选择要检查的目标。", "error");
      notify("请选择检查目标。", "warn");
      try { p.checkTarget.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    setStatusNode(p.checkStatus, "正在检查（元数据 / 资源 / 隐私扫描）…", "loading");
    var data = await api("ops.check", { target_type: type, id: id });
    state.publish.checkResult = data || {};
    state.publish.checkTarget = { type: type, id: id };
    renderCheckResult();
    var issues = collectCheckIssues(data);
    var counts = normalizeSummary(data && data.summary, issues);
    var ok = !(data && data.ok === false) && counts.errors === 0;
    setStatusNode(p.checkStatus, ok ? "检查完成：未发现阻塞错误。" : "检查完成：发现 " + counts.errors + " 个错误、" + counts.warnings + " 个警告。", ok ? "ok" : "warn");
  }

  /* ---- 备份 ---- */

  function backupIdOf(backup) {
    return toText(backup && (backup.id || backup.name || backup.backup_id));
  }

  function renderBackups() {
    if (!ui.publish || !ui.publish.backupList) return;
    var box = ui.publish.backupList;
    clear(box);
    var backups = state.publish.backups || [];
    if (!backups.length) {
      box.appendChild(h("p", { class: "pf-empty", text: "还没有本地备份。点击「创建备份…」把当前公开内容与私有创作状态打包到 state/backups/。" }));
      return;
    }
    backups.forEach(function (backup) {
      var id = backupIdOf(backup);
      var verifyBox = h("div", { class: "pf-backup-verify", attrs: { "data-pf-backup-verify": id } });
      var actions = h("div", { class: "pf-item-actions" },
        actionButton("校验", "backup-verify", function () { return verifyBackupFlow(backup, verifyBox); }, { className: "pf-btn-sm", attrs: { "data-pf-id": id } }),
        actionButton("恢复…", "backup-restore", function () { return restoreBackupFlow(backup); }, { className: "pf-btn-sm pf-btn-warn", attrs: { "data-pf-id": id } })
      );
      if (id) {
        actions.appendChild(h("a", { class: "pf-btn pf-btn-sm", href: backupDownloadUrl(id), download: true, rel: "noopener", attrs: { "data-pf-action": "backup-download", "data-pf-id": id } }, "下载 ZIP"));
      }
      var title = toText(backup.name || backup.filename || id) || "备份";
      var healthy = backup.ok !== false && !backup.error;
      var meta = [formatTime(backup.created_at || ""), backup.size !== undefined ? formatBytes(backup.size) : "", backup.file_count !== undefined ? toText(backup.file_count) + " 个文件" : "", backup.total_bytes !== undefined ? "内容 " + formatBytes(backup.total_bytes) : "", backup.note ? "备注：" + toText(backup.note) : "", backup.sha256 ? "SHA-256 " + toText(backup.sha256).slice(0, 12) + "…" : ""].filter(Boolean).join(" · ");
      box.appendChild(h("article", { class: "pf-item pf-backup-item", attrs: { "data-pf-backup-id": id } },
        h("div", { class: "pf-item-body" },
          h("div", { class: "pf-item-head" }, h("strong", { class: "pf-item-title", text: title }), healthy ? badge("可用", "ok") : badge("清单异常", "error"), h("span", { class: "pf-item-time", text: formatTime(backup.created_at || "") })),
          h("p", { class: "pf-item-text pf-mono", text: meta || "—" }),
          backup.error ? h("p", { class: "pf-item-text pf-schedule-message", text: "异常：" + toText(backup.error) }) : null
        ),
        actions,
        verifyBox
      ));
    });
  }

  async function refreshBackups() {
    var data = await api("ops.backup.list");
    state.publish.backups = Array.isArray(data.backups) ? data.backups : [];
    renderBackups();
    return state.publish.backups;
  }

  async function createBackupFlow() {
    var note = ui.publish.backupNote.value.trim();
    var answer = await askConfirm({
      kicker: "BACKUP / 本地备份",
      title: "创建本地备份？",
      message: "将把 posts/、works.json、公开静态资源与私有创作状态打包为 state/backups/ 下的 ZIP。备份可能较大，需要一点时间；不包含凭据、排期、导出或备份自身，不写 Git、不联网。",
      details: [
        { label: "备注", value: note || "（无）" },
        { label: "保存位置", value: "state/backups/" }
      ],
      confirmLabel: "创建备份",
      focus: "confirm"
    });
    if (!answer.confirmed) return;
    setStatusNode(ui.publish.backupStatus, "正在创建本地备份（写入 ZIP 并计算每个文件哈希）…", "loading");
    var data = await api("ops.backup.create", { note: note });
    var backup = data && data.backup && typeof data.backup === "object" ? data.backup : {};
    var name = toText(backup.name || backup.filename || backup.id || "");
    ui.publish.backupNote.value = "";
    notify("备份已创建" + (name ? "：" + name : "") + "。", "success");
    await refreshBackups();
    setStatusNode(ui.publish.backupStatus, "备份已创建" + (name ? "：" + name : "") + "。", "ok");
  }

  async function verifyBackupFlow(backup, box) {
    var id = backupIdOf(backup);
    if (!id) { notify("该备份缺少标识，无法校验。", "error"); return; }
    clear(box);
    box.appendChild(h("p", { class: "pf-status is-loading", attrs: { role: "status" }, text: "正在校验备份（ZIP CRC + manifest 哈希）…" }));
    var data;
    try {
      data = await api("ops.backup.verify", { id: id });
    } catch (error) {
      clear(box);
      box.appendChild(h("p", { class: "pf-status is-error", attrs: { role: "status" }, text: "校验失败：" + errorText(error) }));
      throw error;
    }
    clear(box);
    var errors = [];
    if (Array.isArray(data.errors)) errors = data.errors;
    else if (Array.isArray(data.issues)) errors = data.issues.filter(function (item) { return item && item.level === "error"; });
    var ok = data.ok !== false && data.verified !== false && !errors.length;
    box.appendChild(h("p", { class: "pf-status " + (ok ? "is-ok" : "is-error"), attrs: { role: "status" }, text: ok ? "校验通过：ZIP CRC 与 manifest 哈希一致。" : "校验失败：" + toText(data.error || data.message || "备份内容与 manifest 不一致。") }));
    if (errors.length) appendIssueList(box, errors.map(function (item) { return { level: "error", message: typeof item === "string" ? item : toText(item.message || item.path || item) }; }));
    var rows = [];
    var fileCount = data.file_count !== undefined ? data.file_count : data.files;
    if (fileCount !== undefined) rows.push("文件数 " + (Array.isArray(fileCount) ? fileCount.length : toText(fileCount)));
    if (data.total_bytes !== undefined) rows.push("内容 " + formatBytes(data.total_bytes));
    if (data.checked !== undefined) rows.push("检查项 " + toText(data.checked));
    if (data.entries !== undefined) rows.push("条目 " + toText(data.entries));
    if (data.sha256) rows.push("SHA-256 " + toText(data.sha256).slice(0, 16) + "…");
    if (rows.length) box.appendChild(h("p", { class: "pf-card-hint", text: rows.join(" · ") }));
    notify(ok ? "备份校验通过。" : "备份校验失败。", ok ? "success" : "error");
  }

  function renderBackupResult(data) {
    var box = ui.publish && ui.publish.backupResult;
    if (!box) return;
    clear(box);
    if (!data) return;
    var files = data.files;
    var fileCount = Array.isArray(files) ? files.length : (files !== undefined ? toText(files) : "—");
    var restoredTo = toText(data.restored_to || data.restoredTo || data.target || "");
    var card = h("div", { class: "pf-result is-ok", attrs: { "data-pf-restore-data": "" } },
      h("h4", { class: "pf-subtitle" }, "备份已恢复"),
      kv("恢复目录", restoredTo || "（后端未返回 restored_to）"),
      kv("文件数", fileCount),
      kv("内容大小", data.total_bytes !== undefined ? formatBytes(data.total_bytes) : "—"),
      kv("逐文件哈希校验", data.verified === false ? "未通过" : "通过")
    );
    if (data.manifest_path) card.appendChild(kv("清单文件", data.manifest_path));
    card.appendChild(h("p", { class: "pf-result-note", text: "恢复写入的是新目录，不会覆盖当前仓库内容；请核对恢复目录后再手动取用其中的文件。" + (data.target_existed ? "（目标目录此前已存在。）" : "") }));
    box.appendChild(card);
  }

  async function restoreBackupFlow(backup) {
    var id = backupIdOf(backup);
    if (!id) { notify("该备份缺少标识，无法恢复。", "error"); return; }
    var name = toText(backup.name || backup.id || "");
    var answer = await askConfirm({
      kicker: "RESTORE / 恢复备份",
      title: "恢复备份「" + name + "」？",
      message: "将把备份内容恢复到 state/restores/ 下的新目录（不覆盖当前仓库内容），逐个文件校验哈希。恢复不会自动发布、推送或部署；完成后会显示恢复目录。",
      details: [
        { label: "备份", value: name },
        { label: "大小", value: backup.size !== undefined ? formatBytes(backup.size) : "—" },
        { label: "恢复位置", value: "state/restores/<时间戳>/（新目录）" }
      ],
      confirmLabel: "确认恢复备份",
      tone: "warn"
    });
    if (!answer.confirmed) return;
    setStatusNode(ui.publish.backupStatus, "正在恢复备份（逐文件校验哈希，写入新目录）…", "loading");
    var data = await api("ops.backup.restore", { id: id, confirm: true });
    state.publish.backupResult = data || {};
    renderBackupResult(data || {});
    var restoredTo = toText(data && (data.restored_to || data.restoredTo));
    notify("备份已恢复" + (restoredTo ? "到：" + restoredTo : "到新目录") + "。", "success");
    setStatusNode(ui.publish.backupStatus, "备份已恢复" + (restoredTo ? "：" + restoredTo : "。") + "（当前仓库未被覆盖）", "ok");
    try { await refreshBackups(); } catch (error) { /* 恢复已成功 */ }
  }

  /* ---- 导出 ---- */

  function renderExportResult() {
    var box = ui.publish && ui.publish.exportResult;
    if (!box) return;
    clear(box);
    var result = state.publish.exportResult;
    if (!result) return;
    var card = h("div", { class: "pf-result is-ok", attrs: { "data-pf-export-data": "" } },
      h("h4", { class: "pf-subtitle" }, "导出已生成"),
      kv("文件名", result.filename),
      kv("大小", formatBytes(result.size)),
      kv("范围", result.target === "portfolio" ? "作品集（公开索引）" : result.target === "work" ? "指定作品" : "指定草稿"),
      kv("格式", toText(result.format).toUpperCase())
    );
    card.appendChild(h("p", { class: "pf-result-note", text: "下载由浏览器在本地生成；导出不含私稿、快照或凭据。" }));
    box.appendChild(card);
  }

  async function runExportFlow() {
    var p = ui.publish;
    var type = p.exportType.value;
    var format = p.exportFormat.value;
    var payload = { target_type: type, format: format };
    if (type !== "portfolio") {
      var id = p.exportTarget.value;
      if (!id) {
        setStatusNode(p.exportStatus, "请先选择要导出的" + (type === "work" ? "作品" : "草稿") + "。", "error");
        notify("请选择导出目标。", "warn");
        try { p.exportTarget.focus(); } catch (error) { /* 忽略 */ }
        return;
      }
      payload.id = id;
    }
    setStatusNode(p.exportStatus, "正在生成 " + toText(format).toUpperCase() + " 导出…", "loading");
    var data = await api("ops.export", payload);
    var info = downloadExport(data, "edward-notes-" + type + "." + (format === "markdown" ? "md" : format));
    state.publish.exportResult = { filename: info.filename, size: info.size, target: type, format: format };
    renderExportResult();
    setStatusNode(p.exportStatus, "已生成下载：" + info.filename + "（" + formatBytes(info.size) + "）", "ok");
    notify("导出已生成并开始下载：" + info.filename, "success");
  }

  /* ---- 本地排期 ---- */

  function scheduleIdOf(task) {
    return toText(task && (task.id || task.task_id));
  }

  function scheduleStatusLabel(status) {
    var key = toText(status || "waiting");
    var map = { waiting: "等待中", running: "执行中", done: "已完成", paused: "已暂停", cancelled: "已取消" };
    return map[key] || key;
  }

  function scheduleStatusTone(status) {
    var key = toText(status || "waiting");
    if (key === "done") return "ok";
    if (key === "paused") return "warn";
    if (key === "cancelled") return "muted";
    if (key === "running") return "info";
    return "warn";
  }

  function renderSchedule() {
    if (!ui.publish || !ui.publish.scheduleList) return;
    var box = ui.publish.scheduleList;
    clear(box);
    var queue = state.publish.schedule || [];
    if (!queue.length) {
      box.appendChild(h("p", { class: "pf-empty", text: "还没有本地排期任务。到期时只有在本机 Studio 正在运行的情况下才会执行本地发布。" }));
      return;
    }
    queue.forEach(function (task) {
      var id = scheduleIdOf(task);
      var status = toText(task.status || "waiting");
      var type = toText(task.target_type || task.type || "");
      var targetId = toText(task.target_id || task.targetId || task.id_of_target || "");
      var due = toText(task.due || task.due_at || "");
      var note = toText(task.last_error || task.error || task.reason || task.note || task.message || "");
      var resultText = "";
      if (task.result && typeof task.result === "object") {
        var resultBits = [];
        ["post_slug", "path", "version", "work_id", "entry_url", "message"].forEach(function (key) { if (task.result[key] !== undefined && task.result[key] !== null && task.result[key] !== "") resultBits.push(toText(task.result[key])); });
        if (resultBits.length) resultText = "结果：" + resultBits.join(" · ");
      } else if (typeof task.result === "string" && task.result) resultText = "结果：" + task.result;
      var actions = h("div", { class: "pf-item-actions" });
      if (status === "waiting" || status === "paused") {
        actions.appendChild(actionButton("取消排期…", "schedule-cancel", function () { return cancelScheduleFlow(task); }, { className: "pf-btn-sm pf-btn-danger", attrs: { "data-pf-id": id } }));
      }
      var metaParts = [
        (type === "draft" ? "私有草稿" : type === "work" ? "作品" : type) + " · " + targetId,
        due ? "北京时间 " + due.replace("T", " ") : "",
        task.created_at ? "创建 " + formatTime(task.created_at) : "",
        task.version !== undefined ? "记录版本 v" + toText(task.version) : ""
      ].filter(Boolean);
      var body = h("div", { class: "pf-item-body" },
        h("div", { class: "pf-item-head" },
          badge(scheduleStatusLabel(status), scheduleStatusTone(status)),
          h("strong", { class: "pf-item-title", text: toText(task.title || task.target_title || targetId || "排期任务") }),
          h("span", { class: "pf-item-time", text: id })
        ),
        h("p", { class: "pf-item-text pf-mono", text: metaParts.join(" · ") }),
        note ? h("p", { class: "pf-item-text pf-schedule-message", text: note }) : null,
        resultText ? h("p", { class: "pf-item-text pf-schedule-message", text: resultText }) : null
      );
      box.appendChild(h("article", { class: "pf-item pf-schedule-item", attrs: { "data-pf-task-id": id } }, body, actions));
    });
  }

  async function refreshSchedule() {
    var data = await api("ops.schedule.list");
    var queue = data.queue !== undefined ? data.queue : data.tasks;
    state.publish.schedule = Array.isArray(queue) ? queue : [];
    renderSchedule();
    updateCounts();
    return state.publish.schedule;
  }

  async function addScheduleFlow() {
    var p = ui.publish;
    var type = p.scheduleType.value;
    var id = p.scheduleTarget.value;
    var due = p.scheduleDue.value;
    if (!id) {
      setStatusNode(p.scheduleStatus, "请先选择要排期的" + (type === "work" ? "作品" : "草稿") + "。", "error");
      notify("请选择排期目标。", "warn");
      return;
    }
    if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(due)) {
      setStatusNode(p.scheduleStatus, "请填写完整的发布时间（北京时间，格式 YYYY-MM-DDTHH:MM）。", "error");
      notify("请填写完整的发布时间。", "warn");
      try { p.scheduleDue.focus(); } catch (error) { /* 忽略 */ }
      return;
    }
    var options = targetOptions(type);
    var target = options.filter(function (item) { return item.id === id; })[0];
    var answer = await askConfirm({
      kicker: "SCHEDULE / 本地定时发布",
      title: "添加本地定时发布？",
      message: "到期时，只有在本机 Studio 仍在运行的情况下，调度线程才会执行本地发布。关机或退出期间不会执行，下次启动会补发本地发布；不会推送、不会部署生产站点。",
      details: [
        { label: "目标", value: (type === "draft" ? "私有草稿" : "作品") + " · " + (target ? target.label : id) },
        { label: "发布时间", value: due.replace("T", " ") + "（北京时间 UTC+8）" },
        { label: "执行方式", value: "仅本机 Studio 运行时 · 本地发布" }
      ],
      note: "排期不是云端定时任务：关机、退出或 Studio 未运行期间都不会执行；到期后如需补发，必须再次启动 Studio。",
      confirmLabel: "添加排期",
      focus: "confirm"
    });
    if (!answer.confirmed) return;
    setStatusNode(p.scheduleStatus, "正在添加本地排期…", "loading");
    var data = await api("ops.schedule.add", { target_type: type, id: id, due: due });
    var queue = data && Array.isArray(data.queue) ? data.queue : null;
    if (queue) { state.publish.schedule = queue; renderSchedule(); updateCounts(); }
    else await refreshSchedule();
    p.scheduleDue.value = "";
    setStatusNode(p.scheduleStatus, "已添加本地排期：" + due.replace("T", " ") + "（北京时间）。仅在本机 Studio 运行时执行。", "ok");
    notify("已添加本地排期（北京时间 " + due.replace("T", " ") + "）。", "success");
  }

  async function cancelScheduleFlow(task) {
    var id = scheduleIdOf(task);
    if (!id) { notify("该排期缺少标识，无法取消。", "error"); return; }
    var answer = await askConfirm({
      kicker: "CANCEL / 取消排期",
      title: "取消这条本地排期？",
      message: "取消后，到期时不再自动发布。已经发布的内容不受影响；任务记录会保留为已取消。",
      details: [
        { label: "任务", value: id },
        { label: "目标", value: toText(task.target_type || "") + " · " + toText(task.target_id || "") },
        { label: "发布时间", value: toText(task.due || "").replace("T", " ") + "（北京时间）" }
      ],
      confirmLabel: "确认取消排期",
      tone: "danger"
    });
    if (!answer.confirmed) return;
    setStatusNode(ui.publish.scheduleStatus, "正在取消排期…", "loading");
    await api("ops.schedule.cancel", { id: id, confirm: true });
    setStatusNode(ui.publish.scheduleStatus, "已取消排期。", "ok");
    notify("已取消本地排期。", "success");
    await refreshSchedule();
  }

  /* ---- 加载发布与迁移 ---- */

  async function refreshQueue(){
    ui.queue.replaceChildren(h("h3",{class:"pf-card-title"},"已本地发布 · 待上线"));
    try{
      const q=await api("release.queue");
      if(q.pending) ui.queue.append("上次推送未完成",releaseTools(q.pending));
      for(const p of q.articles) ui.queue.append(actionButton("文章 · "+p.title+" → 核对发布","queue-post",()=>{
        if(state.draftDirty) return notify("请先保存私稿","warn");
        requestCloseHub();
        document.dispatchEvent(new CustomEvent("studio-open-article",{detail:p.slug}));
      }));
      for(const w of q.works) ui.queue.append(actionButton("作品 · "+w.title+" → 核对发布","queue-work",()=>openInteractiveWork(w.id)));
      if(!q.pending&&!q.articles.length&&!q.works.length) ui.queue.append("暂无待上线文章或交互作品");
    } catch(e){ui.queue.append(errorText(e));}
  }

  async function loadPublish() {
    refreshQueue();
    setPanelStatus("publish", "正在读取备份、排期与可检查目标…", "loading");
    try {
      await ensureDashboard(true);
      var results = await Promise.all([api("ops.backup.list"), api("ops.schedule.list")]);
      state.publish.backups = Array.isArray(results[0].backups) ? results[0].backups : [];
      var queue = results[1].queue !== undefined ? results[1].queue : results[1].tasks;
      state.publish.schedule = Array.isArray(queue) ? queue : [];
      state.publish.loaded = true;
      if (state.dashboard && state.dashboard.schedule_note) {
        state.publish.scheduleNote = state.dashboard.schedule_note;
        if (ui.publish && ui.publish.scheduleNote) ui.publish.scheduleNote.textContent = state.publish.scheduleNote;
      }
      renderPublishTargets();
      renderBackups();
      renderSchedule();
      renderCheckResult();
      renderExportResult();
      if (state.publish.backupResult) renderBackupResult(state.publish.backupResult);
      updateCounts();
      setPanelStatus("publish", "", "");
      return true;
    } catch (error) {
      setPanelStatus("publish", errorText(error), "error");
      notify(errorText(error), "error");
      return false;
    }
  }

  /* =====================================================================
   * 初始化与对外接口
   * ===================================================================== */

  window.readLocalSheet = async file => api("sheet.read", {data_base64: await readFile(file,"base64",()=>{})});

  function coverPicker(input) {
    const file = h("input",{type:"file",accept:"image/png,image/jpeg,image/webp",hidden:true});
    const select = h("select",{class:"pf-input",attrs:{"aria-label":"素材库封面"}});
    const choose = async asset => {
      let path = asset.public && asset.public.path;
      if (!path) {
        if (!confirm("将原图复制到本机公开目录，可能含拍摄信息。确认公开 " + asset.original_name + "？")) return;
        const result = await api("media.select_public",{id:asset.id,variant:"original",confirm:true});
        path = result.public_path || result.asset.public.path;
      }
      input.value = path;
      input.dispatchEvent(new Event("input",{bubbles:true}));
    };
    file.onchange = async () => {
      try {
        const f = file.files[0];
        if (!f) return;
        const data = await api("media.add",{filename:f.name,data_base64:await readFile(f,"base64",()=>{})});
        await choose(data.asset);
      } catch(e){ notify(errorText(e),"error"); }
      finally { file.value=""; }
    };
    select.hidden=true;
    return h("div",{class:"pf-form-actions"},file,
      actionButton("本机图片","pick-local",()=>file.click()),
      actionButton("素材库","pick-library",async()=>{
        const assets=(await api("media.list")).assets.filter(a=>/\.(png|jpe?g|webp)$/i.test(a.original_name));
        select.replaceChildren(new Option(assets.length?"选择图片":"暂无图片",""));
        assets.forEach((a,i)=>select.add(new Option(a.title || a.original_name,String(i))));
        select.hidden=false;
        select.onchange=()=>{ if(select.value!=="") choose(assets[+select.value]).catch(e=>notify(errorText(e),"error")); };
      }),select);
  }

  function articlePicker(m,work) {
    const search = h("input",{type:"search",class:"pf-input",placeholder:"搜索已本地发布的文章"});
    m.post = h("select",{class:"pf-input",attrs:{"aria-label":"创作手记"}});
    m.post.add(new Option("不关联",""));
    if(work.post) m.post.add(new Option(work.post,work.post,true,true));
    api("dashboard").then(data=>{
      const selected=m.post.value;
      m.post.replaceChildren(new Option("不关联",""));
      data.articles.forEach(p=>m.post.add(new Option(p.title,p.slug)));
      if(selected && !data.articles.some(p=>p.slug===selected)) m.post.add(new Option("原关联已失效，请重新选择",selected));
      m.post.value=selected;
      search.oninput=()=>Array.from(m.post.options).forEach(o=>o.hidden=!!o.value&&!o.text.toLowerCase().includes(search.value.toLowerCase()));
    }).catch(e=>notify(errorText(e),"error"));
    return h("div",{class:"pf-field"},field("关联创作手记",search),m.post,
      actionButton("生成私有手记","note-new",async()=>{
        if(state.draftDirty || !confirm("使用已保存的作品资料创建手记？先保存当前改动。手记本地发布后再更新作品。")) return;
        const result=await api("draft.save",{draft:{kind:"article",title:work.title+" · 创作手记",
          section:["music","photography","code","economics"].includes(work.category)?work.category:"essays",
          cover:work.cover||"",content:"## 创作缘起\n\n\n## 作品与体验\n\n\n## 版本记录\n"}});
        localStorage.setItem("note-work:"+draftId(result.draft),work.id);
        await setActiveTab("profile");
        await refreshProfile();
        await loadDraft(draftId(result.draft),{focusEditor:true});
      }));
  }

  function releaseTools(id) {
    const status=h("p",{class:"pf-status",attrs:{"aria-live":"polite"}});
    const link=h("a",{href:"#",target:"_blank",rel:"noopener",hidden:true,text:"打开线上作品 ↗"});
    const run=async()=>{
      try {
        status.textContent="核对本地发布文件…";
        const result=await api("release.plan",{id});
        const plan=result.plan;
        let request;
        if(result.pending){
          if(!confirm("仅重试已确认的提交 "+result.pending.revision+"？"))return;
          request={id,confirm:true,revision:result.pending.revision,target:result.pending.target};
        } else {
          const w=plan.work;
          status.textContent=plan.withdraw?"已本地下架 · 待同步":"已本地发布 · 待上线";
          if(!confirm([plan.withdraw?"确认同步下架？":"确认上线？","提交并推送至 "+plan.target.site+" / main？",w.title,"手记 · "+(w.post||"无"),"封面 · "+(w.cover||"无"),...plan.files.map(f=>(plan.deleted.includes(f)?"删除 ":"核对 ")+f)].join("\n")))return;
          request={id,confirm:true,plan};
        }
        status.textContent="构建并推送中…";
        const {revision}=await api("release.send",request);
        localStorage.setItem("release:"+id,revision);
        await check(revision);
      } catch(e){status.textContent="未确认上线 · "+errorText(e)+" · 可重新核对或重试";}
    };
    async function check(revision){
      status.textContent="已推送 · 部署中 "+revision.slice(0,8);
      const result=await api("release.status",{revision});
      link.href=result.site+"/works/"+encodeURIComponent(id)+".html";
      link.hidden=!result.live;
      status.textContent=result.live?"已上线": "尚未确认部署 · 稍后查进度";
    }
    return h("div",{class:"pf-form-actions"},
      actionButton("待上线清单 / 重试","work-send",run),
      actionButton("查进度","work-status",()=>{const rev=localStorage.getItem("release:"+id);if(rev)return check(rev);status.textContent="本浏览器暂无推送记录";}),status,link);
  }

  function dailyTools(){
    document.querySelector("[data-create-work]").onclick=async e=>{
      document.querySelector('[data-sidebar-toggle][aria-expanded="true"]')?.click();
      openHub(e.currentTarget);
      await setActiveTab("imports");
      const file=hub.querySelector('[data-pf-field="import-interactive-file"]');
      file.scrollIntoView({block:"center"});
      file.focus();
    };
    const cover=document.querySelector("[data-cover-input]");
    if(!cover)return;
    cover.parentNode.after(coverPicker(cover));
    const slug=document.querySelector("[data-slug-input]");
    const list=h("select",{class:"pf-input",attrs:{"aria-label":"关联作品或上期文章"}});
    const picker=h("div",{class:"pf-form-actions"},
      actionButton("关联作品","link-work",async()=>{
        const current=slug.value.trim();
        const data=await api("interactive.list");
        list.replaceChildren(new Option("选择交互作品",""));
        data.works.map(interactiveWorkOf).forEach(w=>list.add(new Option(w.title,w.id)));
        list.onchange=async()=>{
          if(!list.value) return;
          try {
            const w=(await api("interactive.get",{id:list.value})).work;
            const unlink=w.post===current;
            if(!current || current!==slug.value || !(await api("dashboard")).articles.some(p=>p.slug===current)) throw Error("请先保存为非草稿文章");
            if(!confirm((unlink?"取消关联":"关联至当前文章，替换此前关联")+" · "+w.title+"？仅保存作品资料。")) return;
            await api("interactive.update",{id:w.id,metadata:{post:unlink?"":current}});
            openHub();
            await openInteractiveWork(w.id);
          } catch(e){notify(errorText(e),"error");}
        };
      }),
      actionButton("选择上期","previous-research",async()=>{
        const articles=(await api("dashboard")).articles.filter(p=>p.section==="economics"&&p.slug!==slug.value);
        list.replaceChildren(new Option("上期研究",""));
        articles.forEach(p=>list.add(new Option(p.title,p.slug)));
        list.onchange=()=>{
          if(!list.value)return;
          const editor=document.querySelector("[data-editor]");
          editor.setRangeText("\n[上期研究](../posts/"+encodeURIComponent(list.value)+".html)\n\n## 上期判断与本期验证\n\n",editor.selectionStart,editor.selectionEnd,"end");
          editor.dispatchEvent(new Event("input",{bubbles:true}));
        };
      }),list);
    slug.parentNode.after(picker);
  }

  function init() {
    if (initialized) return;
    initialized = true;
    dailyTools();
    buildConfirmDialog();
    buildDraftPreviewDialog();
    buildMediaPreviewDialog();
    buildHub();
    document.addEventListener("click", onDocumentClick);
  }

  root.StudioPlatform = {
    open: function () { openHub(null); },
    close: function () { requestCloseHub(); },
    openTab: function (name) {
      if (!hub || !hub.open) openHub(null);
      return setActiveTab(name, { focus: false });
    },
    refresh: refreshActive,
    api: api,
    pure: PURE
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})(typeof window !== "undefined" ? window : globalThis);
