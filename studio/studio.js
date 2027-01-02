/* Edward's Notes — Local Studio.
   Native JavaScript. No frameworks, no build step, no npm. */
(function () {
  "use strict";

  var $ = function (selector, scope) {
    return (scope || document).querySelector(selector);
  };
  var $$ = function (selector, scope) {
    return Array.prototype.slice.call((scope || document).querySelectorAll(selector));
  };

  /* Node DOM stub 单测只加载本文件里的纯函数：没有真实 Studio 页面（[data-post-list]）时，
     不启动文章管理、私稿室等插件，也不绑定任何事件。 */
  var hasStudioPage =
    typeof document !== "undefined" &&
    typeof document.querySelector === "function" &&
    !!document.querySelector("[data-post-list]");

  var isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
  var themeKey = "edward-theme";
  var viewKey = "edward-studio-view";
  var viewportKey = "edward-studio-viewport";

  var els = {
    body: document.body,
    root: document.documentElement,
    sidebar: $("[data-sidebar]"),
    sidebarBackdrop: $("[data-sidebar-backdrop]"),
    sidebarToggle: $("[data-sidebar-toggle]"),
    sidebarClose: $("[data-sidebar-close]"),
    sidebarSearch: $("[data-sidebar-search]"),
    statTotal: $("[data-stat-total]"),
    serverState: $("[data-server-state]"),
    listCount: $("[data-list-count]"),
    postList: $("[data-post-list]"),
    newPostButtons: $$("[data-new-post]"),
    buildButtons: $$("[data-build-site]"),
    buildLabel: $("[data-build-label]"),
    viewSiteLinks: $$("[data-view-site]"),
    workspaceTitle: $("[data-workspace-title]"),
    viewModeButtons: $$("[data-view-mode]"),
    themeToggle: $("[data-theme-toggle]"),
    fullscreenToggle: $("[data-studio-fullscreen]"),
    detailsToggles: $$("[data-toggle-details]"),
    saveButton: $("[data-save]"),
    saveButtonLabel: $("[data-save-button-label]"),
    saveState: $("[data-save-state]"),
    saveLabel: $("[data-save-label]"),
    welcome: $("[data-welcome]"),
    editorShell: $("[data-editor-shell]"),
    documentFile: $("[data-document-file]"),
    draftBadge: $("[data-draft-badge]"),
    titleInput: $("[data-title-input]"),
    dateInput: $("[data-date-input]"),
    pin: $("[data-pin]"),
    column: $("[data-column]"),
    columnFilter: $("[data-column-filter]"),
    tagsInput: $("[data-tags-input]"),
    slugInput: $("[data-slug-input]"),
    summaryInput: $("[data-summary-input]"),
    coverInput: $("[data-cover-input]"),
    asOfInput: $("[data-as-of-input]"),
    seriesInput: $("[data-series-input]"),
    seriesOrderInput: $("[data-series-order-input]"),
    sourcesInput: $("[data-sources-input]"),
    topicsInput: $("[data-topics-input]"),
    revisionsInput: $("[data-revisions-input]"),
    draftInput: $("[data-draft-input]"),
    detailsPanel: $("[data-details-panel]"),
    coverPreview: $("[data-cover-preview]"),
    coverPreviewImage: $("[data-cover-preview] img"),
    uploadCoverButton: $("[data-upload-cover]"),
    deletePostButton: $("[data-delete-post]"),
    urlPreview: $("[data-url-preview]"),
    splitView: $("[data-split-view]"),
    lineNumbers: $("[data-line-numbers]"),
    editor: $("[data-editor]"),
    editorStats: $("[data-editor-stats]"),
    previewFrame: $("[data-preview]"),
    previewViewport: $(".preview-viewport"),
    previewPlaceholder: $("[data-preview-placeholder]"),
    previewError: $("[data-preview-error]"),
    previewErrorMessage: $("[data-preview-error-message]"),
    previewState: $("[data-preview-state]"),
    previewUrl: $("[data-preview-url]"),
    previewMeta: $("[data-preview-meta]"),
    previewStage: $("[data-preview-stage]"),
    previewViewportButtons: $$("[data-preview-viewport]"),
    refreshButtons: $$("[data-refresh-preview]"),
    toastRegion: $("[data-toast-region]"),
    confirmModal: $("[data-confirm-modal]"),
    confirmMark: $("[data-confirm-mark]"),
    confirmTitle: $("[data-confirm-title]"),
    confirmMessage: $("[data-confirm-message]"),
    confirmOk: $("[data-confirm-ok]"),
    confirmCancel: $("[data-confirm-cancel]"),
    bodyImageInput: $("[data-body-image-input]"),
    coverImageInput: $("[data-cover-image-input]"),
    toolbar: $(".format-toolbar"),
    /* 翻译进度面板 */
    translationPanel: $("[data-translation-panel]"),
    translationHeading: $("[data-translation-heading]"),
    translationIntro: $("[data-translation-intro]"),
    translationNote: $("[data-translation-note]"),
    translationSummary: $("[data-translation-summary]"),
    translationList: $("[data-translation-list]"),
    translationRefresh: $("[data-translation-refresh]"),
    translationClose: $("[data-translation-close]"),
    /* 摄影 / 音乐元数据（可选字段，旧文章没有时保持空白） */
    albumInputs: {
      shot_date: $("[data-album-shot-date]"),
      camera: $("[data-album-camera]"),
      lens: $("[data-album-lens]"),
      film: $("[data-album-film]"),
      caption: $("[data-album-caption]"),
    },
    musicInputs: {
      work: $("[data-music-work]"),
      artist: $("[data-music-artist]"),
      album: $("[data-music-album]"),
      year: $("[data-music-year]"),
      score: $("[data-music-score]"),
      audio: $("[data-music-audio]"),
      notes: $("[data-music-notes]"),
    },
  };

  var state = {
    posts: [],
    stats: { total: 0, published: 0, drafts: 0, words: 0 },
    current: null,
    originalSlug: null,
    isNew: false,
    dirty: false,
    saving: false,
    building: false,
    slugTouched: false,
    detailsOpen: false,
    view: "split",
    viewport: "desktop",
    revision: 0,
    previewTimer: null,
    previewAbort: null,
    previewSequence: 0,
    previewReady: false,
    confirmResolver: null,
    confirmPreviousFocus: null,
    search: "",
    uploadTarget: "body",
    lastSavedAt: null,
  };

  function storageGet(key, fallback) {
    try {
      var value = localStorage.getItem(key);
      return value === null ? fallback : value;
    } catch (error) {
      return fallback;
    }
  }

  function storageSet(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (error) {
      /* Private mode may deny storage. */
    }
  }

  function node(tag, className, text) {
    var element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = text;
    return element;
  }

  function localDateISO() {
    var now = new Date();
    now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
    return now.toISOString().slice(0, 10);
  }

  function formatNumber(value) {
    return Number(value || 0).toLocaleString("zh-CN");
  }

  function formatClock(date) {
    try {
      return new Intl.DateTimeFormat("zh-CN", {
        hour: "2-digit",
        minute: "2-digit",
      }).format(date || new Date());
    } catch (error) {
      return "";
    }
  }

  function shortDate(value) {
    var months = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"];
    var parts = String(value || "").split("-");
    if (parts.length < 3) return value || "";
    var month = Number(parts[1]);
    return (months[month - 1] || parts[1]) + " " + parts[2];
  }

  function parseTags(value) {
    var seen = {};
    return String(value || "")
      .split(/[,，、#\n]/)
      .map(function (tag) {
        return tag.trim();
      })
      .filter(function (tag) {
        if (!tag) return false;
        var key = tag.toLowerCase();
        if (seen[key]) return false;
        seen[key] = true;
        return true;
      });
  }

  function slugifyTitle(value) {
    return String(value || "")
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/['’"]/g, "")
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 80);
  }

  function normalizeSlug(value) {
    return String(value || "")
      .normalize("NFC")
      .trim()
      .toLowerCase()
      .replace(/[^\p{L}\p{N}_-]+/gu, "-")
      .replace(/-{2,}/g, "-")
      .replace(/^[-._]+|[-._]+$/g, "")
      .slice(0, 80);
  }

  function defaultSlug() {
    return "post-" + localDateISO().replace(/-/g, "");
  }

  function formatError(error) {
    if (!error) return "未知错误";
    var message = error.message || String(error);
    if (error.detail && error.detail !== message) {
      message += " · " + error.detail;
    }
    return message;
  }

  async function api(url, options) {
    var settings = options || {};
    var headers = Object.assign({ Accept: "application/json" }, settings.headers || {});
    var init = {
      method: settings.method || "GET",
      headers: headers,
      cache: "no-store",
    };
    if (settings.signal) init.signal = settings.signal;
    if (settings.body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(settings.body);
    }

    var response;
    try {
      response = await fetch(url, init);
    } catch (error) {
      if (error && error.name === "AbortError") throw error;
      throw new Error("无法连接 Local Studio，请确认 studio.py 仍在运行。");
    }

    var text = await response.text();
    var data = null;
    try {
      data = text ? JSON.parse(text) : {};
    } catch (error) {
      data = null;
    }

    if (!response.ok) {
      var requestError = new Error(
        (data && (data.error || data.message)) || "请求失败（HTTP " + response.status + "）"
      );
      requestError.status = response.status;
      requestError.detail = data && data.detail;
      throw requestError;
    }
    return data || {};
  }

  /* ---------------------------------------------------------------------
     Toasts
     --------------------------------------------------------------------- */

  function dismissToast(element) {
    if (!element || !element.parentNode) return;
    element.classList.remove("is-visible");
    window.setTimeout(function () {
      if (element.parentNode) element.parentNode.removeChild(element);
    }, 260);
  }

  function toast(title, message, kind, duration) {
    if (!els.toastRegion) return;
    var type = kind || "success";
    var existing = $$(".toast", els.toastRegion);
    if (existing.length >= 4) dismissToast(existing[0]);

    var card = node("div", "toast is-" + type);
    var icon = node("span", "toast-icon", type === "error" ? "!" : type === "info" ? "i" : "✓");
    var content = node("div", "toast-content");
    content.appendChild(node("strong", "", title));
    if (message) content.appendChild(node("p", "", message));
    var close = node("button", "toast-close", "×");
    close.type = "button";
    close.setAttribute("aria-label", "关闭提示");
    close.addEventListener("click", function () {
      dismissToast(card);
    });

    card.appendChild(icon);
    card.appendChild(content);
    card.appendChild(close);
    els.toastRegion.appendChild(card);
    window.requestAnimationFrame(function () {
      card.classList.add("is-visible");
    });
    window.setTimeout(function () {
      dismissToast(card);
    }, duration || (type === "error" ? 7000 : 4200));
  }

  /* ---------------------------------------------------------------------
     Small UI state helpers
     --------------------------------------------------------------------- */

  function setTheme(theme, options) {
    var settings = options || {};
    var next = theme === "dark" ? "dark" : "light";
    els.root.setAttribute("data-theme", next);
    if (settings.persist !== false) storageSet(themeKey, next);
    if (els.themeToggle) {
      els.themeToggle.setAttribute(
        "aria-label",
        next === "dark" ? "切换到浅色模式" : "切换到深色模式"
      );
    }
    if (settings.refresh !== false && state.current) {
      schedulePreview(80);
    }
  }

  function toggleTheme() {
    setTheme(els.root.getAttribute("data-theme") === "dark" ? "light" : "dark");
  }

  function setServerState(kind) {
    if (!els.serverState) return;
    els.serverState.className = "server-state is-" + kind;
    var label = els.serverState.querySelector("span");
    if (label) {
      label.textContent = kind === "online" ? "已连接" : kind === "offline" ? "连接失败" : "连接中";
    }
  }

  function setSaveStatus(kind, label) {
    if (!els.saveState) return;
    els.saveState.className = "save-state" + (kind ? " is-" + kind : "");
    if (els.saveLabel) els.saveLabel.textContent = label;
  }

  var target = null, publishing = false, filterMode = "all", checkId = 0;
  /* 这些插件在 boot 时由其它 studio/*.js 注入；先声明，便于纯函数单测跳过 boot。 */
  var manager = null, books = null, desk = null;
  var publishButton = $("[data-publish]");
  var panel = $("[data-publish-panel]");

  var banner = $("[data-publish-result]");

  function showResult(text, url) {
    banner.hidden = false;
    $("[data-publish-text]").textContent = text;
    var link = $("[data-publish-link]");
    link.hidden = !url;
    if (url) link.href = url;
  }

  function setTarget(value) {
    if (value.branch !== "main" || value.repo !== "IAmEdwardJustin/Blog") throw new Error("发布目标不匹配");
    target = value;
    $("[data-target]").textContent = value.branch;
    publishButton.title = "保存当前文章并推送到 " + value.repo + " / " + value.branch;
    updateSaveControls();
  }

  async function verifyLive(id, cfg, revision, slug) {
    var url = cfg.site + "/posts/" + encodeURIComponent(slug);
    for (var i = 0; i < 18 && checkId === id; i++) {
      await new Promise(function (done) { setTimeout(done, 5000); });
      if (checkId !== id) return;
      try {
        var check = await api("/api/publish/check", {method:"POST", body:{target:cfg,revision:revision,slug:slug}});
        if (checkId !== id) return;
        if (check.live) {
          showResult("已上线 · " + cfg.site, url);
          return;
        }
      } catch (_) { /* Temporary network failure. */ }
    }
    if (checkId === id) showResult("已提交，尚未确认上线。请检查 Pages 部署记录及项目名。");
  }

  async function publish() {
    if (!target || publishing || state.saving || state.building || !state.current) return;
    var snapshot = collectPayload();
    if (!(snapshot.title || snapshot.title_en) || !(snapshot.content.trim() || snapshot.content_en.trim())) {
      toast("还不能发布", "请填写标题和正文。", "error");
      (els.titleInput.value.trim() ? els.editor : els.titleInput).focus();
      return;
    }
    if (!await desk.check(snapshot)) return;
    if (JSON.stringify(snapshot)!==JSON.stringify(collectPayload()) || state.saving || publishing) return;
    var id = ++checkId, cfg = target;
    publishing = true;
    var oldChoice = els.draftInput.value;
    els.draftInput.value = "publish";
    els.draftInput.disabled = true;
    updateSaveControls();
    showResult("正在保存文章…");
    try {
      if (!await savePost({silent:true,fromPublish:true})) {
        els.draftInput.value = oldChoice;
        showResult("保存失败，未提交发布。");
        return;
      }
      if (state.dirty) {
        showResult("编辑内容已变化，请确认后再次发布。");
        return;
      }
      var slug = state.originalSlug;
      const {manifest}=await window.StudioPlatform.api("release.article",{slug});
      if(state.dirty || !confirm(["确认提交并推送到 "+cfg.repo+" / main？",snapshot.title||snapshot.title_en,
        "封面 · "+(snapshot.cover||"无"),...Object.keys(manifest)].join("\n"))){
        showResult("已本地保存 · 未推送");return;
      }
      showResult("正在构建并推送当前文章至 main…");
      var result = await api("/api/publish", {method:"POST", body:{slug:slug, version:state.current.version, target:cfg, manifest}});
      showResult("已推送 " + result.revision.slice(0, 8) + " · 等待 Pages 上线…");
      verifyLive(id, cfg, result.revision, slug);
    } catch (error) {
      showResult("文章已保存，未确认发布成功。" + formatError(error));
    } finally {
      publishing = false;
      els.draftInput.disabled = false;
      updateSaveControls();
    }
  }

  function updateSaveControls() {
    $("[data-library]").disabled = state.saving || publishing || state.building;
    publishButton.disabled = !state.current || !target || state.saving || publishing || state.building;
    publishButton.textContent = publishing ? "发布中…" : "发布到网站 ↑";
    $("[data-open-publish]").disabled = publishing;
    els.deletePostButton.disabled = publishing || state.saving;
    els.deletePostButton.textContent = state.isNew ? "丢弃未保存的新稿" : "移入回收站";
    els.buildButtons.forEach(function (b) { b.disabled = publishing || state.building; });
    if (!els.saveButton) return;
    els.saveButton.disabled = !state.current || state.saving || publishing;
    if (els.saveButtonLabel) {
      els.saveButtonLabel.textContent = state.saving ? "保存中…" : "保存";
    }
  }

  function updateDocumentTitle() {
    var title = state.current ? (els.titleInput.value.trim() || "未命名文章") : "Writing Room";
    document.title = (state.dirty ? "● " : "") + title + " · Edward's Notes";
  }

  function updateWorkspaceMeta() {
    if (!state.current) {
      els.workspaceTitle.textContent = "写作台";
      return;
    }
    var title = els.titleInput.value.trim() || "未命名文章";
    els.workspaceTitle.textContent = title;
    els.documentFile.textContent = state.current.filename || (state.isNew ? "尚未保存" : "");
    els.draftBadge.hidden = els.draftInput.value !== "draft";
    var displaySlug = normalizeSlug(els.slugInput.value) || "preview";
    if (els.urlPreview) els.urlPreview.textContent = (edition === "en" ? "/en/posts/" : "/posts/") + displaySlug + ".html";
    if (els.previewUrl) els.previewUrl.textContent = (edition === "en" ? "/en/posts/" : "/posts/") + displaySlug + ".html";
    updateDocumentTitle();
  }

  // Keep the recovery copy separate from posts on disk.
  var recoveryKey = "edward-studio-recovery-v1";
  var recoveryTimer, recoveryWarning = false;
  function stash() {
    clearTimeout(recoveryTimer);
    if (!state.current || !state.dirty) return;
    try {
      var post = collectPayload();
      post[edition === "en" ? "title_en" : "title"] = els.titleInput.value;
      post[edition === "en" ? "summary_en" : "summary"] = els.summaryInput.value;
      localStorage.setItem(recoveryKey, JSON.stringify({
        post: post, slug: state.originalSlug, time: new Date().toLocaleString()
      }));
    } catch (_) {
      if (!recoveryWarning) toast("无法暂存", "浏览器存储不可用，请及时保存到文件。", "error");
      recoveryWarning = true;
    }
  }
  function clearBackup() {
    clearTimeout(recoveryTimer);
    try { localStorage.removeItem(recoveryKey); } catch (_) {}
  }
  async function restore() {
    var copy;
    try { copy = JSON.parse(storageGet(recoveryKey, "null")); } catch (_) { return false; }
    if (!copy || !copy.post) return false;
    var accepted = await askConfirm({
      title:"发现未保存的修改",
      message:copy.time + " · " + (copy.post.title || copy.post.title_en || "未命名文章") + "。恢复为一篇新草稿，原文件保持不变。",
      confirmText:"恢复草稿", cancelText:"暂不恢复", mark:"↺"
    });
    if (!accepted) return false;
    loadDraft(copy.post, copy.slug ? uniqueNewSlug() : copy.post.slug);
    return true;
  }
  function loadDraft(post, slug) {
    post = normalizePost(Object.assign({}, post, {slug:slug, draft:true}));
    state.isNew = true;
    state.originalSlug = null;
    state.current = post;
    state.lastSavedAt = null;
    state.revision = 0;
    state.slugTouched = false;
    fillForm(post);
    showEditor();
    toggleDetails(false);
    renderPostList();
    closeSidebar();
    markDirty();
    runPreview();
  }
  async function importDraft(file) {
    if(file && /\.docx$/i.test(file.name))return books.word(file).catch(e=>toast("导入失败",formatError(e),"error"));
    if (!file) return;
    if (file.size > 2*1024*1024) return toast("文件过大","请选择 2 MB 以内的文本。","error");
    try {
      var text = new TextDecoder("utf-8", {fatal:true}).decode(await file.arrayBuffer());
      var post = await api("/api/import", {method:"POST",body:{text:text,name:file.name.replace(/\.[^.]+$/, "")}});
      if (!(await ensureCanLeave())) return;
      loadDraft(post, uniqueNewSlug());
      toast("已导入新草稿","检查内容后按 Ctrl + S 保存。","success");
    } catch (error) { toast("导入失败",formatError(error),"error"); }
  }

  let autosave;
  function markDirty() {
    clearTimeout(autosave);
    autosave = setTimeout(function attempt() {
      if (!state.dirty || !state.current || !desk.auto()) return;
      if (publishing || state.saving || state.building || document.querySelector("dialog[open]") || !els.confirmModal.hidden) {
        autosave=setTimeout(attempt,1500);
        return;
      }
      const p=collectPayload();
      if (!(p.title || p.title_en) || (!state.isNew && (p.slug!==state.originalSlug || p.date!==state.current.date))) return;
      savePost({silent:true});
    },3000);
    clearTimeout(recoveryTimer);
    recoveryTimer = setTimeout(stash, 350);
    if (!state.current) return;
    state.dirty = true;
    state.revision += 1;
    setSaveStatus("dirty", state.saving ? "有新修改" : "未保存");
    updateDocumentTitle();
    updateSaveControls();
  }

  function setView(mode, options) {
    var settings = options || {};
    var allowed = ["split", "edit", "preview"];
    if (allowed.indexOf(mode) === -1) mode = "split";
    if (window.innerWidth <= 860 && mode === "split") mode = "edit";
    state.view = mode;
    els.splitView.setAttribute("data-view", mode);
    els.viewModeButtons.forEach(function (button) {
      var active = button.getAttribute("data-view-mode") === mode;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    if (settings.persist !== false) storageSet(viewKey, mode);
  }

  function setViewport(viewport, options) {
    var settings = options || {};
    var next = viewport === "phone" ? "phone" : "desktop";
    state.viewport = next;
    els.previewStage.setAttribute("data-viewport", next);
    els.previewViewportButtons.forEach(function (button) {
      var active = button.getAttribute("data-preview-viewport") === next;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    if (settings.persist !== false) storageSet(viewportKey, next);
  }

  function toggleDetails(force) {
    if (!state.current) return;
    var open = typeof force === "boolean" ? force : !state.detailsOpen;
    state.detailsOpen = open;
    els.detailsPanel.hidden = !open;
    els.detailsToggles.forEach(function (button) {
      button.classList.toggle("is-open", open);
      button.setAttribute("aria-expanded", String(open));
    });
    if (open) updateCoverPreview();
  }

  function openSidebar() {
    if (window.innerWidth > 860) return;
    els.body.classList.add("sidebar-open");
    if (els.sidebarToggle) els.sidebarToggle.setAttribute("aria-expanded", "true");
    if (els.sidebarSearch) {
      window.setTimeout(function () {
        els.sidebarSearch.focus();
      }, 180);
    }
  }

  function closeSidebar() {
    els.body.classList.remove("sidebar-open");
    if (els.sidebarToggle) els.sidebarToggle.setAttribute("aria-expanded", "false");
  }

  /* ---------------------------------------------------------------------
     Confirmation dialog
     --------------------------------------------------------------------- */

  function closeConfirm(result) {
    if (!els.confirmModal || els.confirmModal.hidden) return;
    var resolver = state.confirmResolver;
    var previousFocus = state.confirmPreviousFocus;
    state.confirmResolver = null;
    state.confirmPreviousFocus = null;
    els.confirmModal.hidden = true;
    els.body.classList.remove("modal-open");
    if (resolver) resolver(Boolean(result));
    if (previousFocus && typeof previousFocus.focus === "function") {
      previousFocus.focus();
    }
  }

  function askConfirm(options) {
    var config = options || {};
    if (state.confirmResolver) {
      state.confirmResolver(false);
      state.confirmResolver = null;
    }
    return new Promise(function (resolve) {
      state.confirmResolver = resolve;
      state.confirmPreviousFocus = document.activeElement;
      els.confirmMark.textContent = config.mark || "!";
      els.confirmTitle.textContent = config.title || "请确认";
      els.confirmMessage.textContent = config.message || "";
      els.confirmOk.textContent = config.confirmText || "确定";
      els.confirmCancel.textContent = config.cancelText || "取消";
      els.confirmOk.classList.toggle("confirm-danger", Boolean(config.danger));
      els.confirmModal.hidden = false;
      els.body.classList.add("modal-open");
      window.setTimeout(function () {
        els.confirmOk.focus();
      }, 30);
    });
  }

  async function ensureCanLeave() {
    if (publishing) return false;
    if (state.saving) {
      toast("正在保存", "请等保存完成后再切换文章。", "info");
      return false;
    }
    if (!state.dirty) return true;
    var leave = await askConfirm({
      title: "还有未保存的文字",
      message: "离开后，当前文章里尚未保存的修改会消失。要先保存吗？可先取消，再按保存。",
      confirmText: "放弃修改",
      danger: true,
      mark: "!",
    });
    if (leave) clearBackup();
    return leave;
  }

  /* ---------------------------------------------------------------------
     Post list
     --------------------------------------------------------------------- */

  var columns = {};
  function renderPostList() {
    var query = state.search.trim().toLowerCase();
    var filtered = state.posts.filter(function (post) {
      if (filterMode === "pinned" && !post.pinned) return false;
      if (["draft","ready"].includes(filterMode) && post.draft !== (filterMode === "draft")) return false;
      var chosen = els.columnFilter.value;
      if (chosen && (post.section || "none") !== chosen) return false;
      if (!query) return true;
      var haystack = [
        post.title,
        post.slug,
        post.title_en, post.summary_en, post.summary, columns[post.section] || "未分类",
        Array.isArray(post.tags) ? post.tags.join(" ") : "",
      ]
        .join(" ")
        .toLowerCase();
      return haystack.indexOf(query) !== -1;
    });

    Array.from(els.columnFilter.options).forEach(function (option) {
      var count = state.posts.filter(function (post) {
        return !option.value || (post.section || "none") === option.value;
      }).length;
      var label = option.value ? columns[option.value] || "未分类" : "全部栏目";
      option.textContent = label + " · " + count;
    });
    els.postList.replaceChildren();
    if (els.statTotal) {
      els.statTotal.textContent = String(state.stats.total || state.posts.length).padStart(2, "0");
    }
    if (els.listCount) {
      els.listCount.textContent = String(filtered.length).padStart(2, "0");
    }

    if (filtered.length === 0) {
      els.postList.appendChild(
        node(
          "div",
          "post-list-empty",
          query || els.columnFilter.value || filterMode !== "all" ? "没有找到相符的文章。\n换个关键词试试。" : "纸页还是空的。\n写下第一篇吧。"
        )
      );
      return;
    }

    var fragment = document.createDocumentFragment();
    filtered.sort((a,b) => Number(b.pinned) - Number(a.pinned));
    filtered.forEach(function (post) {
      var button = node("button", "post-item");
      button.type = "button";
      button.setAttribute("data-slug", post.slug);
      var active =
        state.current &&
        !state.isNew &&
        post.slug === state.originalSlug;
      button.classList.toggle("is-active", Boolean(active));
      button.title = post.title || "未命名文章";

      var top = node("span", "post-item-top");
      top.appendChild(node("span", "post-item-date", shortDate(post.date)));
      top.appendChild(node("span", "post-item-dot"));
      top.appendChild(node("span", "", post.reading_minutes ? post.reading_minutes + " MIN" : "—"));
      if (post.has_en) top.appendChild(node("span", "column-badge", post.has_zh ? StudioI18n.t("sidebar.bilingual", uiIsEnglish()) : "EN"));
      if (post.section) top.appendChild(node("span", "column-badge", columns[post.section]));
      if (post.draft) top.appendChild(node("span", "post-item-badge", "草稿"));

      var title = node("strong", "post-item-title", post.title || "未命名文章");
      if (post.pinned) title.prepend(node("span","pin-tag","置顶"));
      var meta = node("span", "post-item-meta");
      var tags = Array.isArray(post.tags) ? post.tags : [];
      var tagText = tags.length
        ? tags.slice(0, 2).map(function (tag) { return "#" + tag; }).join("  ")
        : "";
      meta.appendChild(node("span", "post-item-tags", tagText));
      meta.appendChild(
        node("span", "post-item-words", formatNumber(post.word_count) + " 字")
      );

      button.appendChild(top);
      button.appendChild(title);
      button.appendChild(meta);
      button.addEventListener("click", function () {
        openPost(post.slug);
      });
      const row = node("div","sidebar-item");
      const more = node("button","item-more","···");
      more.type = "button";
      more.title = "管理这篇文章";
      more.setAttribute("aria-label","管理 " + button.title);
      more.onclick = function () { openManager(post.slug); };
      row.append(button, more);
      fragment.appendChild(row);
    });
    els.postList.appendChild(fragment);
  }

  async function loadPosts(options) {
    var settings = options || {};
    setServerState("pending");
    try {
      var data = await api("/api/posts");
      if (!Object.keys(columns).length && data.sections) {
        columns = data.sections;
        Object.entries(columns).forEach(function ([key, label]) {
          els.column.add(new Option(label, key));
          els.columnFilter.add(new Option(label, key));
        });
        els.columnFilter.add(new Option("未分类", "none"));
      }
      state.posts = Array.isArray(data.posts) ? data.posts : [];
      state.stats = data.stats || {
        total: state.posts.length,
        drafts: state.posts.filter(function (post) { return post.draft; }).length,
      };
      renderPostList();
      setServerState("online");
      return true;
    } catch (error) {
      setServerState("offline");
      if (!settings.silent) {
        els.postList.replaceChildren(
          node(
            "div",
            "post-list-empty",
            "无法连接 Local Studio。\n请确认 studio.py 正在运行。"
          )
        );
        toast("无法读取文章列表", formatError(error), "error");
      }
      return false;
    }
  }

  /* ---------------------------------------------------------------------
     摄影 / 音乐元数据（可选字段）

     只采集下面这些白名单键，绝不采集 GPS / 位置；规则与 media_meta.py 保持一致：
       album_meta: shot_date / camera / lens / film / caption
       music_meta: work / artist / album / year / score / audio / notes
     旧文章没有这些字段时输入框保持空白，不要求填写；只有非空值才会写进 payload。
     --------------------------------------------------------------------- */

  var ALBUM_META_KEYS = ["shot_date", "camera", "lens", "film", "caption"];
  var MUSIC_META_KEYS = ["work", "artist", "album", "year", "score", "audio", "notes"];
  var MUSIC_LINK_KEYS = ["score", "audio", "notes"];

  /* 把标量收敛成单行文本；容器、布尔、null 视为空。 */
  function cleanMetaText(value) {
    if (value === null || value === undefined || typeof value === "boolean") return "";
    if (typeof value === "number") return isFinite(value) ? String(value) : "";
    if (typeof value !== "string") return "";
    return value.replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim();
  }

  /* 音乐关联链接：只放行 http(s) 外链与站内相对路径。
     拒绝 javascript: / data: / vbscript: / file: 等协议、协议相对地址 //host、
     含 ..（包括 %2e%2e 这类编码形式）或反斜杠的路径；相对路径去掉开头的 / 与 ./。 */
  function safeMusicLink(value) {
    var raw = cleanMetaText(value);
    if (!raw) return "";
    if (raw.indexOf("//") === 0) return "";
    if (/^[A-Za-z][A-Za-z0-9+.-]*:/.test(raw)) {
      return /^https?:\/\/[^\s]+$/i.test(raw) ? raw : "";
    }
    if (raw.indexOf("\\") !== -1) return "";
    var pathPart = raw.split(/[?#]/)[0];
    var suffix = raw.slice(pathPart.length);
    var segments = pathPart.split("/").filter(function (segment) {
      return segment && segment !== ".";
    });
    if (!segments.length) return "";
    for (var index = 0; index < segments.length; index += 1) {
      var plain;
      try {
        plain = decodeURIComponent(segments[index]);
      } catch (_) {
        return "";
      }
      if (!plain || plain === "." || plain === "..") return "";
      if (plain.indexOf("/") !== -1 || plain.indexOf("\\") !== -1) return "";
    }
    return segments.join("/") + suffix;
  }

  function normalizeAlbumMeta(value) {
    var source = value && typeof value === "object" && !Array.isArray(value) ? value : {};
    var result = {};
    ALBUM_META_KEYS.forEach(function (key) {
      var text = cleanMetaText(source[key]);
      if (text) result[key] = text;
    });
    return result;
  }

  function normalizeMusicMeta(value) {
    var source = value && typeof value === "object" && !Array.isArray(value) ? value : {};
    var result = {};
    MUSIC_META_KEYS.forEach(function (key) {
      var text = cleanMetaText(source[key]);
      if (!text) return;
      if (MUSIC_LINK_KEYS.indexOf(key) !== -1) text = safeMusicLink(text);
      else if (key === "year" && !/^\d{4}$/.test(text)) text = "";
      if (text) result[key] = text;
    });
    return result;
  }

  /* 把 post.album_meta / post.music_meta 填回输入框；缺字段的旧文章清空输入框。 */
  function fillMetaInputs(inputs, meta) {
    if (!inputs) return;
    var source = meta && typeof meta === "object" ? meta : {};
    Object.keys(inputs).forEach(function (key) {
      var input = inputs[key];
      if (input) input.value = typeof source[key] === "string" ? source[key] : "";
    });
  }

  function readMetaInputs(inputs, keys) {
    var result = {};
    if (!inputs) return result;
    keys.forEach(function (key) {
      var input = inputs[key];
      if (input) result[key] = input.value;
    });
    return result;
  }

  function collectAlbumMeta() {
    return normalizeAlbumMeta(readMetaInputs(els.albumInputs, ALBUM_META_KEYS));
  }

  function collectMusicMeta() {
    return normalizeMusicMeta(readMetaInputs(els.musicInputs, MUSIC_META_KEYS));
  }

  /* 元数据输入：改动即标脏并刷新预览；非法链接 / 年份在失焦时提示（不会写入 payload）。 */
  function bindMetaInputs() {
    function markMetaDirty() {
      markDirty();
      schedulePreview();
    }
    ALBUM_META_KEYS.forEach(function (key) {
      var input = els.albumInputs && els.albumInputs[key];
      if (input) input.addEventListener("input", markMetaDirty);
    });
    MUSIC_META_KEYS.forEach(function (key) {
      var input = els.musicInputs && els.musicInputs[key];
      if (!input) return;
      input.addEventListener("input", markMetaDirty);
      if (MUSIC_LINK_KEYS.indexOf(key) !== -1) {
        input.addEventListener("blur", function () {
          var raw = cleanMetaText(input.value);
          if (raw && !safeMusicLink(raw)) {
            var english = uiIsEnglish();
            toast(
              StudioI18n.t("meta.music.invalidLinkTitle", english),
              StudioI18n.t("meta.music.invalidLinkBody", english),
              "info"
            );
          }
        });
      } else if (key === "year") {
        input.addEventListener("blur", function () {
          var raw = cleanMetaText(input.value);
          if (raw && !/^\d{4}$/.test(raw)) {
            var english = uiIsEnglish();
            toast(
              StudioI18n.t("meta.music.invalidYearTitle", english),
              StudioI18n.t("meta.music.invalidYearBody", english),
              "info"
            );
          }
        });
      }
    });
  }

  /* ---------------------------------------------------------------------
     翻译进度（双语状态面板，V4.2：内容哈希 + 本地持久化）

     状态判定只看 /api/posts 列表项里能拿到的字段（has_en / has_zh / title_en /
     summary_en / draft / version）以及本机保存的内容哈希记录，不额外请求正文：
       untranslated 未翻译   —— 没有英文正文，也没有英文标题/摘要；
       in_progress  翻译中   —— 有英文但还没完成：只有英文标题/摘要而正文未译，
                                或英文正文已有但文章仍是草稿；
       done         已完成   —— 非草稿且有英文正文，且当前中文 / 英文内容哈希与
                                本机记录的 zhHash / enHash 一致（列表项没有正文时用
                                源文件内容摘要 version 校验：文件未变即视为一致）；
       stale        原文更新后待同步 —— 记录仍在，中文内容哈希变了而英文哈希没变
                                （列表项：源文件 version 变了，但英文标题/摘要指纹未变）；
       unverified   待核对   —— 英文已完成，但本机没有可用的内容哈希记录（或只有
                                V4.1 的旧时间记录、记录损坏、无法比较），不误报为已同步。

     V4.1 的旧键 edward-translation-sync:<slug>（ISO 时间）只读不写：仍能读出时间
     用于展示，但一律按「待核对」处理，绝不据此判定「已完成」。
     V4.2 的记录键是 edward-translation-sync-v2:<slug>，值为 JSON：
       {zhHash, enHash, syncedAt, version?, enHead?, basis:"content"|"version"}
     · zhHash = 稳定短哈希(规范化(标题) + 分隔 + 规范化(摘要) + 分隔 + 规范化(正文))；
       enHash 同理（title_en / summary_en / content_en）；规范化 = 统一换行、去掉行尾
       空白、去首尾空白；哈希 = FNV-1a 32 位 + djb2 + 另一组 FNV-1a 拼成的 24 位十六进制，
       同步计算、不依赖异步 SubtleCrypto，也不依赖 mtime / 系统时钟（syncedAt 只用于展示）。
     · basis="content"：保存 / 在已打开且未修改的文章上确认时写入的真实中英文内容哈希；
     · basis="version"：列表项没有正文可哈希，确认时写入的版本锚定记录，靠
       version（源文件 sha256）+ enHead（英文标题 / 摘要 / 是否有正文的指纹）判断。
     记录只存在本机 localStorage，不上传、不写入文章文件。
     --------------------------------------------------------------------- */

  var TRANSLATION_SYNC_PREFIX = "edward-translation-sync:";
  var TRANSLATION_SYNC_V2_PREFIX = "edward-translation-sync-v2:";
  /* V4.1 遗留常量：V4.2 不再用 mtime 与记录时间比较，仅为导出兼容保留。 */
  var TRANSLATION_SYNC_TOLERANCE_MS = 2000;
  var TRANSLATION_STATUSES = ["untranslated", "in_progress", "done", "stale", "unverified"];
  var TRANSLATION_SUMMARY_ORDER = ["total", "done", "in_progress", "untranslated", "stale", "unverified"];
  var TRANSLATION_HASH_SEPARATOR = "\u0000";

  /* Studio 界面语言：跟随 <html lang>。当前界面以中文为主（zh-CN），没有全局语言开关；
     若以后在顶部加了界面语言切换，只需让它同步 <html lang>，翻译进度面板与双语徽章会自动跟随。 */
  function uiIsEnglish() {
    var lang = "";
    try {
      lang = String(document.documentElement.lang || "");
    } catch (_) {
      lang = "";
    }
    return /^en\b/i.test(lang);
  }

  /* 规范化要哈希的文本：统一换行、去行尾空白、去首尾空白。 */
  function normalizeSyncText(value) {
    return String(value == null ? "" : value)
      .replace(/\r\n?/g, "\n")
      .split("\n")
      .map(function (line) {
        return line.replace(/[ \t]+$/g, "");
      })
      .join("\n")
      .trim();
  }

  function fnv1a32(text, seed) {
    var hash = seed >>> 0;
    for (var i = 0; i < text.length; i += 1) {
      hash ^= text.charCodeAt(i);
      hash = Math.imul(hash, 16777619) >>> 0;
    }
    return hash >>> 0;
  }

  function djb2Hash(text, seed) {
    var hash = seed >>> 0;
    for (var i = 0; i < text.length; i += 1) {
      hash = ((hash << 5) + hash + text.charCodeAt(i)) >>> 0;
    }
    return hash >>> 0;
  }

  function hex8(value) {
    var text = (value >>> 0).toString(16);
    while (text.length < 8) text = "0" + text;
    return text;
  }

  /* 稳定短哈希（同步、纯函数、跨会话一致）：三段 32 位混合 → 24 位十六进制。 */
  function hashSyncText(value) {
    var text = normalizeSyncText(value);
    return (
      hex8(fnv1a32(text, 2166136261)) +
      hex8(djb2Hash(text, 5381)) +
      hex8(fnv1a32(text, 2654435769))
    );
  }

  /* 中文 / 英文内容哈希：标题、摘要、正文按固定分隔符拼接后规范化再哈希。 */
  function syncZhHash(post) {
    var item = post && typeof post === "object" ? post : {};
    return hashSyncText(
      [item.title, item.summary, item.content].map(normalizeSyncText).join(TRANSLATION_HASH_SEPARATOR)
    );
  }

  function syncEnHash(post) {
    var item = post && typeof post === "object" ? post : {};
    return hashSyncText(
      [item.title_en, item.summary_en, item.content_en].map(normalizeSyncText).join(TRANSLATION_HASH_SEPARATOR)
    );
  }

  /* 英文标题 / 摘要 / 是否有正文的指纹：列表项没有正文时用来判断英文是否被改过。 */
  function syncEnHead(post) {
    var item = post && typeof post === "object" ? post : {};
    var body = typeof item.content_en === "string" ? Boolean(item.content_en.trim()) : Boolean(item.has_en);
    return hashSyncText(
      [normalizeSyncText(item.title_en), normalizeSyncText(item.summary_en), body ? "body" : "no-body"].join(
        TRANSLATION_HASH_SEPARATOR
      )
    );
  }

  function hasSyncContent(post) {
    return (
      Boolean(post) &&
      typeof post === "object" &&
      (typeof post.content === "string" || typeof post.content_en === "string")
    );
  }

  /* 纯函数：根据文章当前内容（完整文章，或带 version 的列表项）生成一条 V4.2 记录。
     options.now 可注入固定时间（毫秒或 ISO 字符串）。 */
  function buildSyncRecord(post, options) {
    var item = post && typeof post === "object" ? post : {};
    var settings = options || {};
    var nowValue = settings.now === undefined || settings.now === null ? Date.now() : settings.now;
    var nowMs = typeof nowValue === "number" ? nowValue : Date.parse(nowValue);
    if (!isFinite(nowMs)) nowMs = Date.now();
    var version = typeof item.version === "string" ? item.version : "";
    var full = hasSyncContent(item);
    var record;
    if (full) {
      record = {
        zhHash: syncZhHash(item),
        enHash: syncEnHash(item),
        enHead: syncEnHead(item),
        syncedAt: new Date(nowMs).toISOString(),
        basis: "content"
      };
    } else {
      // 列表项没有正文：记录列表可见字段的指纹，并标明 basis="version"（判定时以 version 为准）。
      record = {
        zhHash: hashSyncText(
          ["list-zh", normalizeSyncText(item.title), normalizeSyncText(item.summary), item.has_zh === false ? "0" : "1", version].join(
            TRANSLATION_HASH_SEPARATOR
          )
        ),
        enHash: hashSyncText(
          ["list-en", normalizeSyncText(item.title_en), normalizeSyncText(item.summary_en), item.has_en ? "1" : "0", version].join(
            TRANSLATION_HASH_SEPARATOR
          )
        ),
        enHead: syncEnHead(item),
        syncedAt: new Date(nowMs).toISOString(),
        basis: "version"
      };
    }
    if (version) record.version = version;
    return record;
  }

  /* 校验并规整一条记录；不是合法 V4.2 记录返回 null（V4.1 的 ISO 字符串 / 时间戳都不算）。 */
  function normalizeSyncRecord(record) {
    if (!record || typeof record !== "object" || Array.isArray(record)) return null;
    if (typeof record.zhHash !== "string" || !record.zhHash) return null;
    if (typeof record.enHash !== "string" || !record.enHash) return null;
    return {
      zhHash: record.zhHash,
      enHash: record.enHash,
      enHead: typeof record.enHead === "string" ? record.enHead : "",
      version: typeof record.version === "string" ? record.version : "",
      syncedAt: typeof record.syncedAt === "string" ? record.syncedAt : "",
      basis: record.basis === "content" ? "content" : "version",
    };
  }

  /* 读取 V4.2 内容哈希记录；没有记录 / JSON 损坏 / 字段不全返回 null。 */
  function readTranslationSync(slug) {
    if (!slug) return null;
    var raw = storageGet(TRANSLATION_SYNC_V2_PREFIX + slug, "");
    if (!raw) return null;
    var parsed;
    try {
      parsed = JSON.parse(raw);
    } catch (_) {
      return null;
    }
    return normalizeSyncRecord(parsed);
  }

  /* 写入 V4.2 记录并返回规整后的记录；记录不合法时返回 null、不写任何东西。
     V4.1 的旧键只读不写：这里只写 edward-translation-sync-v2:<slug>。 */
  function writeTranslationSync(slug, record) {
    if (!slug) return null;
    var normalized = normalizeSyncRecord(record);
    if (!normalized) return null;
    if (!normalized.syncedAt) normalized.syncedAt = new Date().toISOString();
    storageSet(TRANSLATION_SYNC_V2_PREFIX + slug, JSON.stringify(normalized));
    // 写入 V4.2 记录后，V4.1 的旧时间键已被取代，顺手清掉，避免旧键残留造成误读。
    try {
      localStorage.removeItem(TRANSLATION_SYNC_PREFIX + slug);
    } catch (_) {
      /* 隐私模式下 localStorage 可能不可用。 */
    }
    return normalized;
  }

  /* 删除某篇文章的 V4.2 记录与 V4.1 旧记录（英文清空 / 改 slug 后清理旧键）。 */
  function forgetTranslationSync(slug) {
    if (!slug) return;
    try {
      localStorage.removeItem(TRANSLATION_SYNC_V2_PREFIX + slug);
    } catch (_) {
      /* 隐私模式下 localStorage 可能不可用。 */
    }
    try {
      localStorage.removeItem(TRANSLATION_SYNC_PREFIX + slug);
    } catch (_) {
      /* 同上。 */
    }
  }

  /* 读取 V4.1 旧时间记录（毫秒）；只用于展示与「待核对」提示，不参与同步判定。 */
  function readLegacyTranslationSync(slug) {
    if (!slug) return null;
    var raw = storageGet(TRANSLATION_SYNC_PREFIX + slug, "");
    if (!raw) return null;
    var parsed = Date.parse(raw);
    return isNaN(parsed) ? null : parsed;
  }

  /* 纯函数：判定单篇文章的翻译状态。record 为 V4.2 记录对象（或 null）。
     兼容 V4.1 调用：第二参数若是数字（旧时间戳）或 undefined，一律按「没有可用的内容哈希
     记录」处理 → 待核对，绝不误报为已完成。 */
  function translationStatus(post, record) {
    var item = post && typeof post === "object" ? post : {};
    var titleEn = String(item.title_en || "").trim();
    var summaryEn = String(item.summary_en || "").trim();
    /* 列表项没有 content_en，英文正文是否存在以 has_en 为准；调用方若给了 content_en 字符串则以正文为准。 */
    var hasBodyField = typeof item.content_en === "string";
    var bodyEn = hasBodyField ? item.content_en.trim() : "";
    var englishBody = hasBodyField ? Boolean(bodyEn) : Boolean(item.has_en);
    var englishAny = englishBody || Boolean(titleEn) || Boolean(summaryEn);
    if (!englishBody) return englishAny ? "in_progress" : "untranslated";
    if (item.draft) return "in_progress";
    /* 只有英文、没有中文原文的文章不存在「原文更新」，直接算完成。 */
    var hasZh;
    if (typeof item.has_zh === "boolean") hasZh = item.has_zh;
    else if (typeof item.content === "string") hasZh = Boolean(item.content.trim());
    else hasZh = true;
    if (!hasZh) return "done";
    var rec = normalizeSyncRecord(record);
    if (!rec) return "unverified";

    if (hasSyncContent(item)) {
      // 完整文章：直接比较中英文内容哈希。
      if (rec.basis === "content") {
        var currentZh = syncZhHash(item);
        var currentEn = syncEnHash(item);
        if (rec.zhHash === currentZh) return rec.enHash === currentEn ? "done" : "unverified";
        return rec.enHash === currentEn ? "stale" : "unverified";
      }
      // 版本锚定记录（面板对列表项点过「确认已同步」）：有完整正文时按 version + 英文指纹校验。
      var fullVersion = typeof item.version === "string" ? item.version : "";
      if (rec.version && fullVersion) {
        if (rec.version === fullVersion) return "done";
        return rec.enHead && rec.enHead !== syncEnHead(item) ? "unverified" : "stale";
      }
      return "unverified";
    }

    // 列表项（/api/posts 不含正文）：用源文件内容摘要 version + 英文标题 / 摘要指纹校验。
    var version = typeof item.version === "string" ? item.version : "";
    if (rec.version && version) {
      if (rec.version === version) return "done";
      if (rec.enHead && rec.enHead !== syncEnHead(item)) return "unverified";
      return "stale";
    }
    return "unverified";
  }

  /* 纯函数：状态对应的补充说明（与状态判定配套，供面板与单测使用）。 */
  function translationDetail(post, status, isEnglish) {
    var item = post && typeof post === "object" ? post : {};
    if (status === "in_progress") {
      var body = typeof item.content_en === "string" ? Boolean(item.content_en.trim()) : Boolean(item.has_en);
      return StudioI18n.t(body ? "translation.detail.draft" : "translation.detail.partial", Boolean(isEnglish));
    }
    if (status === "stale") return StudioI18n.t("translation.detail.stale", Boolean(isEnglish));
    if (status === "unverified") return StudioI18n.t("translation.detail.unverified", Boolean(isEnglish));
    if (status === "done") return StudioI18n.t("translation.detail.done", Boolean(isEnglish));
    return StudioI18n.t("translation.detail.untranslated", Boolean(isEnglish));
  }

  function formatSyncStamp(ms, isEnglish) {
    try {
      return new Intl.DateTimeFormat(isEnglish ? "en-US" : "zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(new Date(ms));
    } catch (_) {
      return new Date(ms).toISOString().slice(5, 16).replace("T", " ");
    }
  }

  /* 纯函数：把文章列表转成面板要显示的行数据（标题、状态、说明、记录时间）。
     options.record 可注入 (slug) => V4.2 记录|null，默认读 localStorage；
     options.legacy 可注入 (slug) => 旧版毫秒时间戳|null，默认读 V4.1 旧键；
     options.syncAt 为 V4.1 的注入方式（(slug) => 毫秒|null），仍接受：只当旧版记录展示与
     「待核对」，绝不据此判定已完成；options.isEnglish 控制文案语言。 */
  function translationRows(posts, options) {
    var settings = options || {};
    var isEnglish = Boolean(settings.isEnglish);
    var readRecord = typeof settings.record === "function" ? settings.record : readTranslationSync;
    var readLegacy = typeof settings.legacy === "function" ? settings.legacy : readLegacyTranslationSync;
    if (!settings.record && typeof settings.syncAt === "function") {
      readRecord = function () {
        return null;
      };
      readLegacy = settings.syncAt;
    }
    var rows = [];
    (Array.isArray(posts) ? posts : []).forEach(function (post) {
      if (!post || typeof post !== "object") return;
      var slug = String(post.slug || "");
      var record = readRecord(slug);
      if (record === undefined) record = null;
      if (!record || typeof record !== "object") record = null;
      var legacyAt = null;
      if (!record) {
        legacyAt = readLegacy(slug);
        if (legacyAt === undefined) legacyAt = null;
      }
      var status = translationStatus(post, record);
      var title = String(post.title || post.title_en || "").trim();
      if (!title) title = StudioI18n.t("translation.untitled", isEnglish);
      /* 状态文案的键名是动态拼出来的；check_i18n 只校验字面量键，字典里 translation.status.* 五个键都在。 */
      var statusKey = "translation.status." + status;
      var syncAt = null;
      var legacy = false;
      if (record && record.syncedAt) {
        var parsed = Date.parse(record.syncedAt);
        if (!isNaN(parsed)) syncAt = parsed;
      } else if (typeof legacyAt === "number" && isFinite(legacyAt)) {
        syncAt = legacyAt;
        legacy = true;
      }
      var syncLabel = "";
      if (syncAt !== null) {
        syncLabel =
          StudioI18n.t(legacy ? "translation.syncLegacy" : "translation.syncAt", isEnglish) +
          " " +
          formatSyncStamp(syncAt, isEnglish);
      }
      rows.push({
        slug: slug,
        title: title,
        status: status,
        statusLabel: StudioI18n.t(statusKey, isEnglish),
        detail: translationDetail(post, status, isEnglish),
        syncAt: syncAt,
        syncLabel: syncLabel,
        legacy: legacy,
        hasRecord: Boolean(record),
        canConfirm: status === "stale" || status === "unverified",
        draft: Boolean(post.draft),
      });
    });
    return rows;
  }

  /* 纯函数：统计各状态数量。 */
  function translationSummary(rows) {
    var counts = { total: 0, untranslated: 0, in_progress: 0, done: 0, stale: 0, unverified: 0 };
    (Array.isArray(rows) ? rows : []).forEach(function (row) {
      counts.total += 1;
      var status = row && row.status;
      if (typeof status === "string" && Object.prototype.hasOwnProperty.call(counts, status) && status !== "total") {
        counts[status] += 1;
      }
    });
    return counts;
  }

  /* 纯函数（只依赖传入的容器与回调）：把状态行渲染进容器。
     全部用 textContent / 属性写入，不拼接 HTML；回调由调用方注入，方便 Node DOM stub 单测。 */
  function renderTranslationRows(container, rows, options) {
    if (!container) return;
    var settings = options || {};
    var isEnglish = Boolean(settings.isEnglish);
    var onOpen = typeof settings.onOpen === "function" ? settings.onOpen : function () {};
    var onConfirm = typeof settings.onConfirm === "function" ? settings.onConfirm : function () {};
    (Array.isArray(rows) ? rows : []).forEach(function (row) {
      var item = node("div", "translation-row");
      item.setAttribute("data-status", row.status || "");
      item.setAttribute("data-slug", row.slug || "");
      var main = node("button", "translation-row-main");
      main.type = "button";
      main.setAttribute("data-translation-open", row.slug || "");
      main.title = StudioI18n.t("translation.openHint", isEnglish);
      main.appendChild(node("span", "translation-row-title", row.title || ""));
      var meta = node("span", "translation-row-meta", row.detail || "");
      if (row.syncLabel) meta.appendChild(node("span", "translation-row-sync", " · " + row.syncLabel));
      main.appendChild(meta);
      main.addEventListener("click", function () {
        onOpen(row.slug);
      });
      item.appendChild(main);
      var side = node("span", "translation-row-side");
      side.appendChild(node("span", "translation-badge is-" + (row.status || "unknown"), row.statusLabel || row.status || ""));
      if (row.canConfirm) {
        var confirm = node("button", "translation-confirm", StudioI18n.t("translation.confirm", isEnglish));
        confirm.type = "button";
        confirm.title = StudioI18n.t("translation.confirmHint", isEnglish);
        confirm.setAttribute("data-translation-confirm", row.slug || "");
        confirm.addEventListener("click", function () {
          onConfirm(row.slug);
        });
        side.appendChild(confirm);
      }
      item.appendChild(side);
      container.appendChild(item);
    });
  }

  /* 用 state.posts 重绘面板（打开时与「确认已同步」后调用）。 */
  function renderTranslationPanel() {
    if (!els.translationPanel || !els.translationList || !els.translationSummary) return;
    var isEnglish = uiIsEnglish();
    if (els.translationHeading) els.translationHeading.textContent = StudioI18n.t("translation.title", isEnglish);
    if (els.translationIntro) els.translationIntro.textContent = StudioI18n.t("translation.intro", isEnglish);
    if (els.translationNote) els.translationNote.textContent = StudioI18n.t("translation.note", isEnglish);
    if (els.translationRefresh) els.translationRefresh.textContent = StudioI18n.t("translation.refresh", isEnglish);
    if (els.translationClose) els.translationClose.setAttribute("aria-label", StudioI18n.t("translation.close", isEnglish));
    var rows = translationRows(state.posts, {
      isEnglish: isEnglish,
      record: readTranslationSync,
      legacy: readLegacyTranslationSync,
    });
    var counts = translationSummary(rows);
    els.translationSummary.replaceChildren();
    TRANSLATION_SUMMARY_ORDER.forEach(function (key) {
      var chip = node("span", "translation-chip is-" + key);
      chip.setAttribute("data-translation-count", key);
      chip.appendChild(node("strong", "", String(counts[key] || 0)));
      var labelKey = key === "total" ? "translation.summary.total" : "translation.status." + key;
      chip.appendChild(node("span", "translation-chip-label", StudioI18n.t(labelKey, isEnglish)));
      els.translationSummary.appendChild(chip);
    });
    els.translationList.replaceChildren();
    if (!rows.length) {
      els.translationList.appendChild(node("p", "translation-empty", StudioI18n.t("translation.empty", isEnglish)));
      return;
    }
    renderTranslationRows(els.translationList, rows, {
      isEnglish: isEnglish,
      onOpen: openTranslationTarget,
      onConfirm: confirmTranslationSync,
    });
  }

  function openTranslationPanel() {
    if (!els.translationPanel) return;
    renderTranslationPanel();
    if (!els.translationPanel.open) els.translationPanel.showModal();
  }

  async function refreshTranslationPanel() {
    if (els.translationRefresh) els.translationRefresh.disabled = true;
    try {
      await loadPosts({ silent: true });
      renderTranslationPanel();
    } finally {
      if (els.translationRefresh) els.translationRefresh.disabled = false;
    }
  }

  /* 点标题：关闭面板并复用现有 openPost（若当前稿有未保存修改，openPost 会先弹确认）。 */
  function openTranslationTarget(slug) {
    if (!slug) return;
    if (els.translationPanel && els.translationPanel.open) els.translationPanel.close();
    openPost(slug);
  }

  /* 找「确认已同步」要写入的当前内容：已打开且未修改的文章用完整内容（真实中英文内容哈希）；
     否则用 /api/posts 列表项（版本锚定记录：version + 英文指纹）。 */
  function syncSourcePost(slug) {
    if (
      state.current &&
      !state.isNew &&
      state.current.slug === slug &&
      !state.dirty &&
      typeof state.current.content === "string"
    ) {
      return state.current;
    }
    for (var i = 0; i < state.posts.length; i += 1) {
      var item = state.posts[i];
      if (item && String(item.slug || "") === slug) return item;
    }
    // 有未保存修改时不用编辑器里的草稿内容哈希，避免把未落盘的内容记为「已同步」。
    if (state.current && state.current.slug === slug && !state.dirty) return state.current;
    return null;
  }

  /* 「确认已同步」：把当前中英文内容哈希写成本机记录，之后该篇回到「已完成」。
     第二个参数仅供单测注入文章数据；页面上从 state.current / state.posts 里找。 */
  function confirmTranslationSync(slug, post) {
    if (!slug) return null;
    var source = post && typeof post === "object" ? post : syncSourcePost(slug);
    if (!source) return null;
    var record = writeTranslationSync(slug, buildSyncRecord(source, { now: Date.now() }));
    renderTranslationPanel();
    var english = uiIsEnglish();
    toast(
      StudioI18n.t("translation.toast.confirmed", english),
      StudioI18n.t("translation.toast.confirmedBody", english),
      "success"
    );
    return record;
  }

  function bindTranslationProgress() {
    $$("[data-translation-progress]").forEach(function (button) {
      button.addEventListener("click", openTranslationPanel);
    });
    if (els.translationClose) {
      els.translationClose.addEventListener("click", function () {
        els.translationPanel.close();
      });
    }
    if (els.translationRefresh) {
      els.translationRefresh.addEventListener("click", refreshTranslationPanel);
    }
  }

  /* 保存成功后更新 V4.2 内容哈希记录（键 edward-translation-sync-v2:<slug>），供翻译进度判断同步：
       - 英文标题/摘要/正文全空：删掉记录（v2 与旧 v1 键都清），面板显示「未翻译」；
       - 英文内容相对上次已保存版本有变化：写入当前 zhHash / enHash（连同 saved.version）；
       - 中英文都没变（只改标签/封面，或原样保存）：同样刷新记录与 version，避免误报待同步；
       - 只有中文有变化、英文没动：保留旧记录（旧 zhHash / 旧 version），面板据此提示
         「原文更新后待同步」；若此时没有旧记录（旧文章首次只改中文），不写记录，保持「待核对」；
       - 文章改了 slug：把旧记录迁移到新 slug（保留旧哈希 → 继续待同步），并清掉旧键；
       - 英文清空且旧 slug 有记录：一并清掉旧键。 */
  function rememberTranslationSync(previous, previousSlug, saved, payload) {
    var slug = saved && saved.slug ? String(saved.slug) : "";
    if (!slug) return null;
    var data = payload || {};
    var englishText = [data.title_en, data.summary_en, data.content_en].map(function (value) {
      return String(value || "").trim();
    });
    if (!englishText[0] && !englishText[1] && !englishText[2]) {
      forgetTranslationSync(slug);
      if (previousSlug && previousSlug !== slug) forgetTranslationSync(previousSlug);
      return null;
    }
    var prev = previous || {};
    var englishChanged =
      !previous ||
      String(prev.title_en || "").trim() !== englishText[0] ||
      String(prev.summary_en || "").trim() !== englishText[1] ||
      String(prev.content_en || "").trim() !== englishText[2];
    var chineseChanged =
      !previous ||
      String(prev.title || "").trim() !== String(data.title || "").trim() ||
      String(prev.summary || "").trim() !== String(data.summary || "").trim() ||
      String(prev.content || "").trim() !== String(data.content || "").trim();
    var existing = readTranslationSync(slug);
    var migrated = null;
    if (!existing && previousSlug && previousSlug !== slug) {
      migrated = readTranslationSync(previousSlug);
    }
    if (englishChanged || !chineseChanged) {
      var record = buildSyncRecord(data, { now: Date.now() });
      if (saved && typeof saved.version === "string" && saved.version) record.version = saved.version;
      var written = writeTranslationSync(slug, record);
      if (previousSlug && previousSlug !== slug) forgetTranslationSync(previousSlug);
      return written;
    } else if (migrated) {
      /* 英文没动、中文改了、只是改了 slug：把旧记录挪到新键（保留旧哈希），继续提示待同步。 */
      var moved = writeTranslationSync(slug, migrated);
      if (previousSlug && previousSlug !== slug) forgetTranslationSync(previousSlug);
      return moved;
    }
    if (previousSlug && previousSlug !== slug) forgetTranslationSync(previousSlug);
    return null;
  }

  /* ---------------------------------------------------------------------
     Editor state
     --------------------------------------------------------------------- */

  function normalizePost(post) {
    return {
      version: post.version,
      title_en: post.title_en || "",
      summary_en: post.summary_en || "",
      content_en: post.content_en || "",
      slug: String(post.slug || ""),
      title: String(post.title || ""),
      date: String(post.date || localDateISO()),
      section: post.section || "",
      pinned: Boolean(post.pinned),
      tags: Array.isArray(post.tags) ? post.tags : [],
      summary: String(post.summary || ""),
      cover: String(post.cover || ""),
      as_of: String(post.as_of || ""),
      series: String(post.series || ""),
      series_order: Number(post.series_order || 0),
      sources: Array.isArray(post.sources) ? post.sources.map(String) : [],
      topics: Array.isArray(post.topics) ? post.topics.map(String) : [],
      revisions: Array.isArray(post.revisions) ? post.revisions.map(String) : [],
      draft: Boolean(post.draft),
      word_count: Number(post.word_count || 0),
      reading_minutes: Number(post.reading_minutes || 0),
      /* 摄影 / 音乐元数据：只保留白名单键；兼容 payload 命名（album_meta）与 front matter 命名（album）。 */
      album_meta: normalizeAlbumMeta(post.album_meta !== undefined ? post.album_meta : post.album),
      music_meta: normalizeMusicMeta(post.music_meta !== undefined ? post.music_meta : post.music),
      filename: String(post.filename || ""),
      content: String(post.content || ""),
    };
  }

  function clearPreview() {
    state.previewReady = false;
    els.previewViewport.classList.remove("has-preview");
    els.previewError.hidden = true;
    if (els.previewFrame) els.previewFrame.removeAttribute("srcdoc");
    if (els.previewMeta) els.previewMeta.textContent = "—";
    if (els.previewState) {
      els.previewState.className = "preview-state";
      els.previewState.textContent = "等待同步";
    }
  }

  var edition = "zh";
  var editions = {};
  function captureEdition() {
    editions[edition] = {title:els.titleInput.value, summary:els.summaryInput.value, content:els.editor.value};
  }

  function selectEdition(next) {
    edition = next;
    var english = edition === "en";
    var draft = editions[edition];
    els.titleInput.value = draft.title;
    els.summaryInput.value = draft.summary;
    els.editor.value = draft.content;
    els.titleInput.placeholder = StudioI18n.t("editor.title.placeholder", english);
    els.summaryInput.placeholder = StudioI18n.t("editor.summary.placeholder", english);
    els.editor.placeholder = StudioI18n.t("editor.content.placeholder", english);
    els.editor.lang = english ? "en" : "zh-CN";
    $("[data-import-en]").hidden = !english;
    $$("[data-edition]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.dataset.edition === edition));
    });
    els.editor.scrollTop = 0;
    updateEditorStats();
    updateWorkspaceMeta();
  }

  async function importTranslation(file) {
    if (!file || !state.current) return;
    var original = state.current;
    var version = state.revision;
    try {
      if (file.size > 2*1024*1024) throw new Error("英文稿不能超过 2 MB");
      var text = new TextDecoder("utf-8", {fatal:true}).decode(await file.arrayBuffer());
      var data = await api("/api/import",{method:"POST",body:{text:text,name:file.name.replace(/\\.[^.]+$/,"")}});
      if (original !== state.current || state.revision !== version || edition !== "en") return;
      captureEdition();
      if (Object.values(editions.en).some(Boolean) && !await askConfirm({
        title:"替换英文稿？",message:"仅替换这篇文章的英文标题、摘要和正文。中文原稿保持不变。",confirmText:"替换英文稿"
      })) return;
      if (original !== state.current || state.revision !== version || edition !== "en") return;
      editions.en = data.content_en
        ? {title:data.title_en || data.title,summary:data.summary_en || "",content:data.content_en}
        : {title:data.title,summary:data.summary,content:data.content};
      selectEdition("en");
      markDirty();
      runPreview();
      toast("已载入英文稿","核对后保存。中文版本和栏目保持不变。","success");
    } catch (error) { toast("导入失败",formatError(error),"error"); }
  }

  function fillForm(post, options) {
    checkId++;
    banner.hidden = true;
    var settings = options || {};
    els.titleInput.value = (edition === "en" ? post.title_en : post.title) || "";
    els.dateInput.value = post.date || localDateISO();
    setPinned(post.pinned);
    els.column.value = post.section || "";
    els.tagsInput.value = Array.isArray(post.tags) ? post.tags.join(", ") : "";
    els.slugInput.value = post.slug || "";
    els.summaryInput.value = (edition === "en" ? post.summary_en : post.summary) || "";
    els.coverInput.value = post.cover || "";
    els.asOfInput.value = post.as_of || "";
    els.seriesInput.value = post.series || "";
    els.seriesOrderInput.value = post.series_order ? String(post.series_order) : "";
    els.sourcesInput.value = Array.isArray(post.sources) ? post.sources.join("\n") : "";
    els.topicsInput.value = Array.isArray(post.topics) ? post.topics.join(", ") : "";
    els.revisionsInput.value = Array.isArray(post.revisions) ? post.revisions.join("\n") : "";
    els.draftInput.value = post.draft ? "draft" : "publish";
    fillMetaInputs(els.albumInputs, post.album_meta);
    fillMetaInputs(els.musicInputs, post.music_meta);
    editions = {
      zh:{title:post.title || "",summary:post.summary || "",content:post.content || ""},
      en:{title:post.title_en || "",summary:post.summary_en || "",content:post.content_en || ""}
    };
    selectEdition(!post.content && post.content_en ? "en" : "zh");
    els.editor.scrollTop = 0;
    els.editor.scrollLeft = 0;
    updateLineNumbers();
    updateEditorStats();
    resetWritingMeters();
    updateWorkspaceMeta();
    updateCoverPreview();
    if (settings.clearPreview !== false) clearPreview();
    window.requestAnimationFrame(syncEditorScroll);
  }

  function syncMetadataFromPost(post) {
    els.titleInput.value = (edition === "en" ? post.title_en : post.title) || "";
    els.dateInput.value = post.date || localDateISO();
    setPinned(post.pinned);
    els.column.value = post.section || "";
    els.tagsInput.value = Array.isArray(post.tags) ? post.tags.join(", ") : "";
    els.slugInput.value = post.slug || "";
    els.summaryInput.value = (edition === "en" ? post.summary_en : post.summary) || "";
    els.coverInput.value = post.cover || "";
    els.asOfInput.value = post.as_of || "";
    els.seriesInput.value = post.series || "";
    els.seriesOrderInput.value = post.series_order ? String(post.series_order) : "";
    els.sourcesInput.value = Array.isArray(post.sources) ? post.sources.join("\n") : "";
    els.topicsInput.value = Array.isArray(post.topics) ? post.topics.join(", ") : "";
    els.revisionsInput.value = Array.isArray(post.revisions) ? post.revisions.join("\n") : "";
    els.draftInput.value = post.draft ? "draft" : "publish";
    fillMetaInputs(els.albumInputs, post.album_meta);
    fillMetaInputs(els.musicInputs, post.music_meta);
    updateWorkspaceMeta();
    updateCoverPreview();
  }

  function showWelcome() {
    state.current = null;
    state.originalSlug = null;
    state.isNew = false;
    state.dirty = false;
    state.detailsOpen = false;
    els.welcome.hidden = false;
    els.editorShell.hidden = true;
    els.detailsPanel.hidden = true;
    els.detailsToggles.forEach(function (button) {
      button.classList.remove("is-open");
      button.setAttribute("aria-expanded", "false");
    });
    els.workspaceTitle.textContent = "写作台";
    setSaveStatus("", "就绪");
    updateSaveControls();
    renderPostList();
    updateDocumentTitle();
  }

  function showEditor() {
    els.welcome.hidden = true;
    els.editorShell.hidden = false;
  }

  async function openPost(slug, options) {
    var settings = options || {};
    if (!slug) return;
    if (
      !settings.force &&
      state.current &&
      !state.isNew &&
      slug === state.originalSlug
    ) {
      closeSidebar();
      return;
    }
    if (!settings.skipConfirm && !(await ensureCanLeave())) return;

    try {
      var data = await api("/api/posts/" + encodeURIComponent(slug));
      var post = normalizePost(data.post || {});
      state.current = post;
      state.originalSlug = post.slug;
      state.isNew = false;
      state.slugTouched = true;
      state.dirty = false;
      state.revision = 0;
      state.lastSavedAt = new Date();
      fillForm(post);
      showEditor();
      toggleDetails(false);
      renderPostList();
      setSaveStatus("saved", "已保存 · " + formatClock(state.lastSavedAt));
      updateSaveControls();
      closeSidebar();
      runPreview();
    } catch (error) {
      toast("打开文章失败", formatError(error), "error");
    }
  }

  function uniqueNewSlug() {
    var base = defaultSlug();
    var candidate = base;
    var index = 2;
    var existing = {};
    state.posts.forEach(function (post) {
      existing[post.slug] = true;
    });
    while (existing[candidate]) {
      candidate = base + "-" + index;
      index += 1;
    }
    return candidate;
  }

  async function newPost() {
    if (!(await ensureCanLeave())) return;
    var today = localDateISO();
    var post = {
      slug: uniqueNewSlug(),
      title: "",
      date: today,
      section: columns[els.columnFilter.value] ? els.columnFilter.value : "",
      tags: [],
      summary: "",
      cover: "",
      as_of: "",
      series: "",
      series_order: 0,
      sources: [],
      topics: [],
      revisions: [],
      draft: true,
      word_count: 0,
      reading_minutes: 0,
      album_meta: {},
      music_meta: {},
      filename: "",
      content: "",
    };
    state.current = post;
    state.originalSlug = null;
    state.isNew = true;
    state.dirty = false;
    state.slugTouched = false;
    state.lastSavedAt = null;
    state.revision = 0;
    fillForm(post);
    showEditor();
    toggleDetails(false);
    renderPostList();
    setSaveStatus("", "新文章");
    updateSaveControls();
    closeSidebar();
    window.requestAnimationFrame(function () {
      els.titleInput.focus();
    });
    runPreview();
  }

  function currentSlug() {
    var slug = normalizeSlug(els.slugInput.value);
    if (slug) return slug;
    if (state.originalSlug) return state.originalSlug;
    return defaultSlug();
  }

  function collectPayload() {
    captureEdition();
    return {
      language: edition,
      title_en: editions.en.title.trim(),
      summary_en: editions.en.summary.trim(),
      content_en: editions.en.content,
      slug: currentSlug(),
      title: editions.zh.title.trim(),
      date: els.dateInput.value || localDateISO(),
      pinned: els.pin.getAttribute("aria-pressed") === "true",
      section: els.column.value,
      tags: parseTags(els.tagsInput.value),
      summary: editions.zh.summary.trim(),
      cover: els.coverInput.value.trim(),
      as_of: els.asOfInput.value || "",
      series: els.seriesInput.value.trim(),
      series_order: Number(els.seriesOrderInput.value || 0),
      sources: els.sourcesInput.value.split(/\r?\n/).map(function (line) { return line.trim(); }).filter(Boolean),
      topics: els.topicsInput.value.split(/[,，\s]+/).map(function (item) { return item.trim(); }).filter(Boolean),
      revisions: els.revisionsInput.value.split(/\r?\n/).map(function (line) { return line.trim(); }).filter(Boolean),
      draft: els.draftInput.value === "draft",
      /* 始终发送对象（可能为空）：清空全部字段时服务端才能把旧的 album/music 一起删掉；
         非空值已在 collect* 里按白名单与链接规则过滤，绝不会带上 GPS / 位置。 */
      album_meta: collectAlbumMeta(),
      music_meta: collectMusicMeta(),
      content: editions.zh.content,
    };
  }

  async function savePost(options) {
    if (publishing && !options?.fromPublish) return false;
    var settings = options || {};
    if (!state.current || state.saving) return false;
    var payload = collectPayload();
    if (!state.isNew) payload.version = state.current.version;
    if (!payload.title && !payload.title_en) {
      toast("还不能保存", "请先给文章写一个标题。", "error");
      els.titleInput.focus();
      return false;
    }
    if (!payload.slug) {
      payload.slug = defaultSlug();
      els.slugInput.value = payload.slug;
    }
    if (!els.slugInput.value.trim()) {
      els.slugInput.value = payload.slug;
    }

    var revision = state.revision;
    var previousOriginalSlug = state.originalSlug;
    var previousSaved = state.current;
    var url = state.isNew
      ? "/api/posts"
      : "/api/posts/" + encodeURIComponent(state.originalSlug);
    var method = state.isNew ? "POST" : "PUT";

    state.saving = true;
    setSaveStatus("saving", "保存中…");
    updateSaveControls();

    try {
      var data = await api(url, { method: method, body: payload });
      var saved = data.post || {};
      /* 服务端回包若还没带 album_meta / music_meta（studio.py 尚未集成时），沿用刚提交的值，
         避免保存后输入框被清空；集成后以服务端回包为准。 */
      if (saved.album_meta === undefined && saved.album === undefined) saved.album_meta = payload.album_meta;
      if (saved.music_meta === undefined && saved.music === undefined) saved.music_meta = payload.music_meta;
      var post = normalizePost(saved);
      var changedWhileSaving = state.revision !== revision;

      state.originalSlug = post.slug;
      state.isNew = false;
      state.lastSavedAt = new Date();
      /* 记录最近一次英文保存/确认时间（只有英文非空时才有记录），供「翻译进度」判断待同步。 */
      rememberTranslationSync(previousSaved, previousOriginalSlug, post, payload);

      if (!changedWhileSaving) {
        clearBackup();
        state.current = post;
        state.dirty = false;
        state.slugTouched = true;
        syncMetadataFromPost(post);
        setSaveStatus("saved", "已保存 · " + formatClock(state.lastSavedAt));
      } else {
        state.current.version = post.version;
        state.current.filename = post.filename;
        state.current.slug = post.slug;
        state.dirty = true;
        setSaveStatus("dirty", "有新修改");
      }

      await loadPosts({ silent: true });
      if (els.columnFilter.value && els.columnFilter.value !== (post.section || "none")) {
        els.columnFilter.value = post.section || "none";
      }
      renderPostList();
      updateWorkspaceMeta();
      updateSaveControls();

      if (changedWhileSaving) {
        toast(
          "已保存上一版本",
          "保存期间又有新的修改，当前内容仍标记为未保存。",
          "info"
        );
      } else if (!settings.silent) {
        toast("文章已保存", "写入 posts/" + (post.filename || post.slug + ".md"), "success");
      }
      schedulePreview(100);
      return true;
    } catch (error) {
      setSaveStatus("error", "保存失败");
      updateSaveControls();
      toast("保存失败", formatError(error), "error");
      return false;
    } finally {
      state.saving = false;
      updateSaveControls();
    }
  }

  async function deleteCurrentPost() {
    if (publishing || state.saving) return;
    if (!state.current) return;
    if (state.isNew) {
      if (state.dirty) {
        var discard = await askConfirm({
          title: "丢弃这篇新文章？",
          message: "还没有保存的文字会消失。这个操作无法撤销。",
          confirmText: "丢弃草稿",
          danger: true,
        });
        if (!discard) return;
        clearBackup();
      }
      showWelcome();
      toast("草稿已丢弃", "没有写入任何文件。", "info");
      return;
    }

    await openManager(state.originalSlug, true);
  }

  async function openManager(slug, removing) {
    if (state.saving || publishing || state.building || !els.confirmModal.hidden) return;
    if (state.dirty) {
      const save = await askConfirm({
        title:"先保存当前编辑？",message:"管理操作使用磁盘上的文章。保存只写入本机，不会推送。",
        confirmText:"保存后继续",cancelText:"继续编辑"
      });
      if (!save) return;
      const previous = state.originalSlug;
      if (!await savePost() || state.dirty) return;
      if (slug && previous === slug) slug = state.originalSlug;
    }
    closeSidebar();
    await manager.open(slug, removing);
  }

  if (hasStudioPage) manager = createArticleManager({
    api, formatError, toast,
    columns: () => columns, target: () => target,
    onEdit: async function (slug) {
      if (els.body.classList.contains("focus-writing")) toggleFocus();
      await openPost(slug, {force:true});
    },
    onChange: async function (changed, removed) {
      checkId++;
      await loadPosts({silent:true});
      if (!state.originalSlug || !changed.includes(state.originalSlug)) return;
      if (removed || !state.posts.some(p => p.slug === state.originalSlug)) {
        if (state.posts.length) await openPost(state.posts[0].slug, {force:true,skipConfirm:true});
        else showWelcome();
      } else {
        await openPost(state.originalSlug, {force:true,skipConfirm:true});
      }
    }
  });

  /* ---------------------------------------------------------------------
     Live preview
     --------------------------------------------------------------------- */

  function setPreviewState(kind, label) {
    if (!els.previewState) return;
    els.previewState.className = "preview-state" + (kind ? " is-" + kind : "");
    els.previewState.textContent = label;
  }

  function schedulePreview(delay) {
    if (!state.current) return;
    window.clearTimeout(state.previewTimer);
    setPreviewState("rendering", "等待同步…");
    state.previewTimer = window.setTimeout(function () {
      runPreview();
    }, typeof delay === "number" ? delay : 420);
  }

  async function runPreview() {
    if (!state.current) return;
    window.clearTimeout(state.previewTimer);
    if (state.previewAbort) {
      state.previewAbort.abort();
      state.previewAbort = null;
    }
    var controller = new AbortController();
    state.previewAbort = controller;
    var sequence = ++state.previewSequence;
    setPreviewState("rendering", "渲染中…");

    var payload = collectPayload();
    payload.theme = els.root.getAttribute("data-theme") || "light";
    payload.title = payload.title || payload.title_en || "未命名文章";

    try {
      var data = await api("/api/preview", {
        method: "POST",
        body: payload,
        signal: controller.signal,
      });
      if (sequence !== state.previewSequence) return;
      els.previewFrame.onload = function () {
        if (sequence === state.previewSequence) { setPreviewState("", "已同步"); syncChapter(true); }
      };
      if (!data.html) throw Error("预览为空，请重试");
      els.previewFrame.srcdoc = data.html;
      state.previewReady = true;
      els.previewViewport.classList.add("has-preview");
      els.previewError.hidden = true;
      setPreviewState("loading", "加载中…");
      if (els.previewMeta) {
        els.previewMeta.textContent =
          formatNumber(data.word_count) +
          " 字 · " +
          (data.reading_minutes || 1) +
          " 分钟阅读";
      }
      updateWorkspaceMeta();
    } catch (error) {
      if (error && error.name === "AbortError") return;
      if (sequence !== state.previewSequence) return;
      setPreviewState("error", "预览失败");
      if (els.previewError) {
        els.previewErrorMessage.textContent = formatError(error);
        els.previewError.hidden = false;
      }
    } finally {
      if (state.previewAbort === controller) state.previewAbort = null;
    }
  }

  /* ---------------------------------------------------------------------
     Markdown editor
     --------------------------------------------------------------------- */

  function syncEditorScroll() {
    els.lineNumbers.scrollTop = els.editor.scrollTop;
  }

  function updateLineNumbers() {
    var count = els.editor.value.split("\n").length;
    var numbers = [];
    for (var index = 1; index <= count; index += 1) numbers.push(index);
    els.lineNumbers.textContent = numbers.join("\n");
    syncEditorScroll();
  }

  /* ---------------------------------------------------------------------
     Writing meters · 字数、预计阅读时长、本次会话增量、今日写作量

     口径与 build.py 的 count_words / estimate_reading_minutes 一致：
     先按 strip_markdown 去掉代码、公式、链接、HTML 与 Markdown 标记，
     再让中文按字符计、英文按词计；阅读时长 = ceil(中文 / 380 + 英文 / 220)，
     最少 1 分钟。这里独立实现（前台脚本无法调用 Python 侧），全部本地计算，
     不发网络请求；数字变化节流 400 毫秒，只在真正有新增时才写 localStorage。
     --------------------------------------------------------------------- */

  var dailyWordsKey = "edward-studio-daily-words-v1";
  var CJK_PATTERN = /[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/g;
  // 与 build.py:TEX_PATTERN 等价的公式匹配，用于从字数统计里剔除公式。
  var TEX_PATTERN = /(?<!\\)(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\((.+?)\\\)|(?<!\$)\$(?![\s$])((?:\\\$|[^$\n])+?)(?<![\s\\])\$(?![\d$]))/g;
  var meters = {
    base: { zh: 0, en: 0 },
    last: null,
    today: { date: "", added: 0 },
    timer: 0,
    row: null,
    words: null,
    session: null,
    daily: null,
  };
  var enMissing = null;
  var translationHint = null;

  function stripMarkdown(text) {
    var value = String(text || "");
    value = value.replace(/```[\s\S]*?```/g, " ");
    value = value.replace(/`([^`]+)`/g, "$1");
    value = value.replace(/!\[[^\]]*\]\([^)]*\)/g, " ");
    value = value.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1");
    value = value.replace(TEX_PATTERN, " ");
    value = value.replace(/<[^>]+>/g, " ");
    value = value.replace(/^[ \t]{0,3}#{1,6}[ \t]*/gm, "");
    value = value.replace(/^[ \t]*>[ \t]?/gm, "");
    value = value.replace(/[*_~>#|]+/g, " ");
    return value.replace(/\s+/g, " ").trim();
  }

  function countWords(text) {
    var plain = stripMarkdown(text);
    var cjk = (plain.match(CJK_PATTERN) || []).length;
    var latin = (plain.match(/[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*/g) || []).length;
    return cjk + latin;
  }

  function readingMinutes(words, text) {
    var plain = stripMarkdown(text);
    var cjk = (plain.match(CJK_PATTERN) || []).length;
    var latin = Math.max(0, words - cjk);
    return Math.max(1, Math.ceil(cjk / 380 + latin / 220));
  }

  function loadDailyWords(date) {
    try {
      var saved = JSON.parse(storageGet(dailyWordsKey, "null"));
      if (saved && saved.date === date) {
        return { date: date, added: Math.max(0, Number(saved.added) || 0) };
      }
    } catch (error) {
      /* 记录损坏时从零开始，不打断写作。 */
    }
    return { date: date, added: 0 };
  }

  function recordDailyWords(delta) {
    var today = localDateISO();
    if (meters.today.date !== today) meters.today = loadDailyWords(today);
    meters.today.added += delta;
    storageSet(dailyWordsKey, JSON.stringify(meters.today));
  }

  function refreshWritingMeters() {
    if (!meters.row || !els.editor) return;
    var text = els.editor.value;
    var words = countWords(text);
    var minutes = readingMinutes(words, text);
    var session = words - (meters.base[edition] || 0);
    var post = state.current || null;
    if (!meters.last || meters.last.post !== post || meters.last.lang !== edition) {
      /* 换文章或换语言时重新起算，避免把旧稿字数算成今天新增。 */
      meters.last = { post: post, lang: edition, words: words };
    } else {
      var delta = words - meters.last.words;
      meters.last.words = words;
      if (delta > 0) recordDailyWords(delta);
    }
    meters.words.textContent = formatNumber(words) + " 字 · 约 " + minutes + " 分钟";
    meters.session.textContent = "本次 " + (session >= 0 ? "+" : "-") + formatNumber(Math.abs(session));
    meters.daily.textContent = "今日 +" + formatNumber(meters.today.added);
  }

  function scheduleWritingMeters(immediate) {
    window.clearTimeout(meters.timer);
    if (immediate) {
      refreshWritingMeters();
      return;
    }
    meters.timer = window.setTimeout(refreshWritingMeters, 400);
  }

  function resetWritingMeters() {
    meters.base = {
      zh: countWords(editions.zh ? editions.zh.content : ""),
      en: countWords(editions.en ? editions.en.content : ""),
    };
    meters.last = null;
    var today = localDateISO();
    if (meters.today.date !== today) meters.today = loadDailyWords(today);
    scheduleWritingMeters(true);
  }

  /* 英文正文为空时，在 English 标签上挂「缺译」标记；切到英文标签再给一行提示。
     标记用 textContent 写入，不注入用户内容。文案跟随当前编辑语言：编辑英文稿时
     显示 Missing / 英文提示，避免英文界面里残留中文。 */
  function refreshTranslationState() {
    if (!enMissing || !translationHint) return;
    var english = edition === "en";
    var body = english ? els.editor.value : (editions.en && editions.en.content) || "";
    var missing = !String(body).trim();
    enMissing.hidden = !missing;
    translationHint.hidden = !(missing && english);
    enMissing.textContent = StudioI18n.t("editor.translation.missing", english);
    translationHint.textContent = StudioI18n.t("editor.translation.hint", english);
  }

  /* 这些节点不在 HTML 里，运行时补在编辑器底部与正文上方，避免改动 studio.html。 */
  function setupWritingMeters() {
    var foot = els.editorStats ? els.editorStats.closest(".pane-foot") : null;
    if (foot && !$("[data-editor-meters]")) {
      meters.row = node("div", "editor-meters");
      meters.row.setAttribute("data-editor-meters", "");
      meters.words = node("span", "editor-meter", "");
      meters.words.setAttribute("data-meter-words", "");
      meters.words.title = "当前语言正文的字数与预计阅读时长（口径同 build.py）";
      meters.session = node("span", "editor-meter", "");
      meters.session.setAttribute("data-meter-session", "");
      meters.session.title = "打开这篇文章以来，当前语言正文的净增字数";
      meters.daily = node("span", "editor-meter", "");
      meters.daily.setAttribute("data-meter-daily", "");
      meters.daily.title = "今天累计新增的字数，只存在本机浏览器里，按日期滚动";
      meters.row.append(meters.words, meters.session, meters.daily);
      foot.parentNode.insertBefore(meters.row, foot.nextSibling);
    }
    var enTab = $('[data-edition="en"]');
    if (enTab && !enTab.querySelector("[data-edition-missing]")) {
      enMissing = node("span", "edition-missing", StudioI18n.t("editor.translation.missing", false));
      enMissing.setAttribute("data-edition-missing", "");
      enMissing.hidden = true;
      enTab.append(enMissing);
    }
    var area = $(".editor-area");
    if (area && !$("[data-translation-hint]")) {
      translationHint = node("p", "translation-hint", StudioI18n.t("editor.translation.hint", false));
      translationHint.setAttribute("data-translation-hint", "");
      translationHint.hidden = true;
      area.parentNode.insertBefore(translationHint, area);
    }
  }

  function updateEditorStats() {
    rebuildOutline();
    var value = els.editor.value;
    var lines = value.split("\n").length;
    els.editorStats.textContent =
      formatNumber(value.length) + " 字符 · " + formatNumber(lines) + " 行";
    updateLineNumbers();
    refreshTranslationState();
    scheduleWritingMeters();
  }

  function notifyEditorChanged() {
    els.editor.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function replaceSelection(before, after, placeholder) {
    var start = els.editor.selectionStart;
    var end = els.editor.selectionEnd;
    var selected = els.editor.value.slice(start, end);
    var body = selected || placeholder || "";
    els.editor.setRangeText(before + body + after, start, end, "end");
    els.editor.selectionStart = start + before.length;
    els.editor.selectionEnd = start + before.length + body.length;
    els.editor.focus();
    notifyEditorChanged();
  }

  function transformLines(prefix, toggle) {
    var start = els.editor.selectionStart;
    var end = els.editor.selectionEnd;
    var value = els.editor.value;
    var lineStart = value.lastIndexOf("\n", start - 1) + 1;
    var lineEnd = value.indexOf("\n", end);
    if (lineEnd === -1) lineEnd = value.length;
    var block = value.slice(lineStart, lineEnd);
    var lines = block.split("\n");
    var allPrefixed = lines.every(function (line) {
      return !line.trim() || line.indexOf(prefix) === 0;
    });
    var transformed = lines
      .map(function (line) {
        if (toggle !== false && allPrefixed && line.indexOf(prefix) === 0) {
          return line.slice(prefix.length);
        }
        return line.trim() ? prefix + line : prefix;
      })
      .join("\n");
    els.editor.setRangeText(transformed, lineStart, lineEnd, "select");
    els.editor.focus();
    notifyEditorChanged();
  }

  function insertBlock(text) {
    var start = els.editor.selectionStart;
    var end = els.editor.selectionEnd;
    var value = els.editor.value;
    var leading = start > 0 && value.charAt(start - 1) !== "\n" ? "\n" : "";
    var trailing = value.charAt(end) === "\n" ? "" : "\n";
    var insertion = leading + text + trailing;
    els.editor.setRangeText(insertion, start, end, "end");
    els.editor.focus();
    notifyEditorChanged();
  }

  function handleToolbarAction(action) {
    if (!state.current) return;
    switch (action) {
      case "bold":
        replaceSelection("**", "**", "加粗文字");
        break;
      case "italic":
        replaceSelection("*", "*", "斜体文字");
        break;
      case "heading":
        transformLines("## ", true);
        break;
      case "quote":
        transformLines("> ", true);
        break;
      case "list":
        transformLines("- ", true);
        break;
      case "link":
        replaceSelection("[", "](https://example.com)", "链接文字");
        break;
      case "code":
        insertBlock("```\n" + (els.editor.value.slice(els.editor.selectionStart, els.editor.selectionEnd) || "在这里写代码") + "\n```");
        break;
      case "divider":
        insertBlock("\n---\n");
        break;
      case "image":
        state.uploadTarget = "body";
        els.bodyImageInput.click();
        break;
      default:
        break;
    }
  }

  function handleTab(event) {
    event.preventDefault();
    var start = els.editor.selectionStart;
    var end = els.editor.selectionEnd;
    var value = els.editor.value;
    if (start === end) {
      if (event.shiftKey) {
        var lineStart = value.lastIndexOf("\n", start - 1) + 1;
        var before = value.slice(lineStart, start);
        var removeCount = before.endsWith("  ") ? 2 : before.endsWith(" ") ? 1 : 0;
        if (removeCount) {
          els.editor.setRangeText("", start - removeCount, start, "end");
          notifyEditorChanged();
        }
      } else {
        els.editor.setRangeText("  ", start, end, "end");
        notifyEditorChanged();
      }
      return;
    }

    var lineStart = value.lastIndexOf("\n", start - 1) + 1;
    var lineEnd = value.indexOf("\n", end);
    if (lineEnd === -1) lineEnd = value.length;
    var block = value.slice(lineStart, lineEnd);
    var transformed = block
      .split("\n")
      .map(function (line) {
        if (event.shiftKey) return line.replace(/^ {1,2}|^\t/, "");
        return "  " + line;
      })
      .join("\n");
    var delta = transformed.length - block.length;
    els.editor.setRangeText(transformed, lineStart, lineEnd, "select");
    if (event.shiftKey) {
      els.editor.selectionStart = Math.max(lineStart, start + Math.min(delta, 0));
      els.editor.selectionEnd = Math.max(els.editor.selectionStart, end + delta);
    }
    notifyEditorChanged();
  }

  function handleEnter(event) {
    if (event.isComposing || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return;
    var start = els.editor.selectionStart;
    var end = els.editor.selectionEnd;
    if (start !== end) return;
    var value = els.editor.value;
    var lineStart = value.lastIndexOf("\n", start - 1) + 1;
    var line = value.slice(lineStart, start);
    var match = line.match(/^(\s*)([-*+]|\d+\.|>)\s+(.*)$/);
    if (!match) return;
    event.preventDefault();
    if (!match[3].trim()) {
      els.editor.setRangeText("", lineStart, start, "end");
      notifyEditorChanged();
      return;
    }
    var marker = match[2];
    if (/^\d+\.$/.test(marker)) {
      marker = String(parseInt(marker, 10) + 1) + ".";
    }
    els.editor.setRangeText("\n" + match[1] + marker + " ", start, end, "end");
    notifyEditorChanged();
  }

  function handleEditorKeydown(event) {
    var modifier = event.metaKey || event.ctrlKey;
    var key = event.key.toLowerCase();
    if (modifier && !event.altKey && (key === "b" || key === "i" || key === "k")) {
      event.preventDefault();
      handleToolbarAction(key === "b" ? "bold" : key === "i" ? "italic" : "link");
      return;
    }
    if (event.key === "Tab") {
      handleTab(event);
      return;
    }
    if (event.key === "Enter") {
      handleEnter(event);
    }
  }

  function updateCoverPreview() {
    if (!els.coverPreview || !els.coverPreviewImage) return;
    var cover = els.coverInput.value.trim();
    const thumb = $("img", quickCover);
    thumb.hidden = true;
    $("span", quickCover).textContent = cover ? "更换封面" : "＋ 封面";
    if (!cover) {
      els.coverPreview.hidden = true;
      els.coverPreviewImage.removeAttribute("src");
      return;
    }
    var url;
    if (/^(?:https?:)?\/\//i.test(cover) || /^data:/i.test(cover)) {
      url = cover;
    } else {
      var clean = cover.replace(/^\/+/, "");
      if (clean.indexOf("static/") === 0) {
        url = "/" + clean;
      } else if (clean.indexOf("images/") === 0) {
        url = "/static/" + clean;
      } else {
        url = "/static/images/" + clean;
      }
    }
    els.coverPreview.hidden = false;
    els.coverPreviewImage.onerror = function () {
      els.coverPreview.hidden = true;
    };
    els.coverPreviewImage.onload = function () {
      els.coverPreview.hidden = false;
    };
    thumb.onload = () => { thumb.hidden = false; };
    thumb.src = url;
    els.coverPreviewImage.src = url;
  }

  /* ---------------------------------------------------------------------
     Image upload
     --------------------------------------------------------------------- */

  function readFileAsDataURL(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () {
        resolve(String(reader.result || ""));
      };
      reader.onerror = function () {
        reject(new Error("无法读取图片文件。"));
      };
      reader.readAsDataURL(file);
    });
  }

  async function uploadImage(file) {
    if (!file) return null;
    if (file.size > 8 * 1024 * 1024) {
      toast("图片太大", "单张图片请控制在 8MB 以内。", "error");
      return null;
    }
    if (["image/png", "image/jpeg", "image/gif", "image/webp"].indexOf(file.type) === -1) {
      toast("不支持的图片格式", "请使用 PNG、JPEG、GIF 或 WebP。", "error");
      return null;
    }
    try {
      var dataUrl = await readFileAsDataURL(file);
      var data = await api("/api/upload", {
        method: "POST",
        body: { filename: file.name, data: dataUrl },
      });
      var notes = [];
      if (data.compressed && data.compressed.before > data.compressed.after) {
        var kb = function (n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.round(n / 1024) + " KB"; };
        notes.push("原图 " + kb(data.compressed.before) + " → " + kb(data.compressed.after));
      }
      if (data.variants?.length) notes.push("已生成 " + data.variants.length + " 个响应式文件");
      if (notes.length) toast("图片已优化", notes.join("，"), "success");
      return data;
    } catch (error) {
      toast("图片上传失败", formatError(error), "error");
      return null;
    }
  }

  const mathPanel = $("[data-math-panel]");
  const mathSource = $("[data-math-source]");
  const mathResult = $("[data-math-result]");
  const mathSubmit = $("[data-math-submit]");
  const quickCover = $("[data-quick-cover]");
  let mathDisplay = false, mathSequence = 0, mathTimer;

  function mathText() {
    const raw = mathSource.value.trim();
    if ((raw.startsWith("\\(") && raw.endsWith("\\)")) ||
        (raw.startsWith("\\[") && raw.endsWith("\\]"))) return raw.slice(2,-2).trim();
    return raw.replace(/^(\$\$?)([\s\S]*)\1$/, "$2").trim();
  }

  function previewMath() {
    const seq = ++mathSequence;
    const tex = mathText();
    mathSubmit.disabled = true;
    clearTimeout(mathTimer);
    mathResult.textContent = tex ? "排版中…" : "选择模板或输入公式，即可预览。";
    if (!tex) return;
    if (/\n\s*\n/.test(tex) || (!mathDisplay && tex.includes("\n"))) {
      mathResult.textContent = "多行推导请选择独立公式，行间不要留空行。";
      return;
    }
    mathTimer = setTimeout(async function () {
      try {
        const result = await window.renderJournalFormula(tex, mathDisplay);
        if (seq !== mathSequence) return;
        mathResult.replaceChildren(result);
        mathSubmit.disabled = false;
      } catch (error) {
        if (seq === mathSequence) mathResult.textContent = "请检查公式：" + error.message;
      }
    }, 160);
  }
  function chooseMode(block) {
    mathDisplay = block;
    $$("[data-math-mode]").forEach(function (button) {
      button.setAttribute("aria-pressed", String((button.dataset.mathMode === "block") === block));
    });
    previewMath();
  }
  function openMath() {
    if (!state.current || mathPanel.open) return;
    const selected = els.editor.value.slice(els.editor.selectionStart, els.editor.selectionEnd).trim();
    mathSource.value = selected;
    mathPanel.showModal();
    chooseMode(selected.startsWith("$$") || selected.startsWith("\\[") || selected.includes("\n"));
    mathSource.focus();
  }
  function bindMedia() {
    $("[data-math-open]").onclick = openMath;
    $("[data-math-close]").onclick = function () { mathPanel.close(); };
    mathSource.oninput = previewMath;
    $$("[data-math-mode]").forEach(function (button) {
      button.onclick = function () { chooseMode(button.dataset.mathMode === "block"); };
    });
    $$("[data-tex]").forEach(function (button) {
      button.onclick = function () {
        const tex = button.dataset.tex;
        mathSource.setRangeText(tex, mathSource.selectionStart, mathSource.selectionEnd, "select");
        chooseMode(mathDisplay || tex.includes("\\begin"));
        mathSource.focus();
      };
    });
    mathSource.onkeydown = function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        if (!mathSubmit.disabled) mathSubmit.click();
      }
    };
    $("[data-math-form]").onsubmit = function (event) {
      event.preventDefault();
      if (mathSubmit.disabled) return;
      const tex = mathText();
      mathPanel.close();
      const value = mathDisplay ? "\n\n$$\n" + tex + "\n$$\n\n" : "\\(" + tex + "\\)";
      els.editor.setRangeText(value, els.editor.selectionStart, els.editor.selectionEnd, "end");
      els.editor.focus();
      notifyEditorChanged();
    };
    quickCover.onclick = function () { els.coverImageInput.click(); };
    $("[data-clear-cover]").onclick = function () {
      els.coverInput.value = "";
      els.coverInput.dispatchEvent(new Event("input", {bubbles:true}));
    };
    $("[data-insert-images]").onclick = function () { els.bodyImageInput.click(); };
    [quickCover, els.editor, els.coverInput].forEach(function (zone) {
      zone.addEventListener("dragover", function (event) {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        zone.classList.add("is-drop");
      });
      zone.addEventListener("dragleave", function () { zone.classList.remove("is-drop"); });
      zone.addEventListener("drop", function (event) {
        zone.classList.remove("is-drop");
        const files = Array.from(event.dataTransfer.files);
        if (!files.length) return;
        event.preventDefault();
        if (zone === els.editor) handleBodyImages(files);
        else handleCoverImage(files[0]);
      });
    });
    els.coverInput.addEventListener("paste", function (event) {
      const file = event.clipboardData?.files[0];
      if (!file) return;
      event.preventDefault();
      handleCoverImage(file);
    });
  }

  async function handleBodyImages(files) {
    const current = state.current, lang = edition, content = els.editor.value;
    const caret = els.editor.selectionStart;
    const inserted = [];
    for (const file of files) {
      const result = await uploadImage(file);
      if (!result) continue;
      const alt = file.name.replace(/\.[^.]+$/, "").replace(/[[\]\\\n]/g, " ");
      inserted.push("![" + (alt || "图片") + "](" + result.path + ")");
    }
    if (!inserted.length) return;
    if (state.current !== current || edition !== lang) {
      toast("未插入图片", "文章或语言已切换，请回到原稿重新选择。", "info");
      return;
    }
    const pos = els.editor.value === content ? caret : els.editor.selectionStart;
    els.editor.setSelectionRange(pos,pos);
    insertBlock(inserted.join("\n\n"));
    toast("已插入 " + inserted.length + " 张图片", "可直接修改方括号中的图片说明。", "success");
  }


  async function handleCoverImage(file) {
    var current = state.current;
    var result = await uploadImage(file);
    if (state.current !== current) return;
    if (!result) return;
    els.coverInput.value = result.path;
    markDirty();
    updateCoverPreview();
    toggleDetails(true);
    schedulePreview(120);
    toast("封面已设置", "可在「摘要与封面」中更换或清除。", "success");
  }

  /* ---------------------------------------------------------------------
     Build
     --------------------------------------------------------------------- */

  function setBuilding(busy) {
    state.building = busy;
    updateSaveControls();
    els.buildButtons.forEach(function (button) {
      button.disabled = busy;
      button.classList.toggle("is-loading", busy);
    });
    if (els.buildLabel) {
      els.buildLabel.textContent = busy ? "构建中…" : "生成本地网站";
    }
  }

  async function buildSite() {
    if (state.building) return;
    if (state.dirty) {
      var proceed = await askConfirm({
        title: "先保存，再构建？",
        message: "当前文章还有未保存的修改。构建会读取磁盘上的 Markdown，建议先保存当前版本。",
        confirmText: "保存并构建",
        cancelText: "暂不构建",
        mark: "↗",
      });
      if (!proceed) return;
      if (state.current) {
        var saved = await savePost({ silent: true });
        if (!saved || state.dirty) return;
      }
    }

    setBuilding(true);
    try {
      var data = await api("/api/build", { method: "POST", body: {} });
      var result = data.result || {};
      var link = $(".preview-result") || node("a", "preview-result");
      link.href = "/site/";
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = "查看生成的网站 ↗";
      $(".build-btn").after(link);
      toast(
        "静态站点构建完成",
        result.posts +
          " 篇文章 · " +
          result.files +
          " 个文件 · " +
          result.seconds +
          "s · 在侧栏点击「浏览站点」查看。",
        "success",
        6500
      );
    } catch (error) {
      toast("构建失败", formatError(error), "error", 8000);
    } finally {
      setBuilding(false);
    }
  }

  /* ---------------------------------------------------------------------
     Events
     --------------------------------------------------------------------- */

  const outline = $("[data-outline]");
  const follow = $("[data-follow]");
  const focusMode = $("[data-focus-mode]");
  const snippetPanel = $("[data-snippet-panel]");
  let chapters = [], currentChapter = -1, previousMode = "split";

  function setPinned(value) {
    els.pin.setAttribute("aria-pressed", String(!!value));
    $("span",els.pin).textContent = value ? "已置顶" : "置顶";
  }

  // Ignore fenced code when building the Markdown navigation.
  function headingsFor(text) {
    let fence = null, offset = 0;
    const list = [];
    for (const line of text.split("\n")) {
      const delimiter = /^ {0,3}(\x60{3,}|~{3,})(.*)$/.exec(line);
      if (fence) {
        if (delimiter && delimiter[1][0] === fence[0] && delimiter[1].length >= fence.length &&
            !delimiter[2].trim()) fence = null;
      } else if (delimiter) {
        fence = delimiter[1];
      } else {
        const heading = /^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line);
        if (heading) list.push({pos:offset, level:heading[1].length, title:heading[2]});
      }
      offset += line.length + 1;
    }
    return list;
  }

  function rebuildOutline() {
    const next = headingsFor(els.editor.value);
    if (next.length !== chapters.length || !outline.options.length ||
        next.some((item,i)=>item.level !== chapters[i].level || item.title !== chapters[i].title)) {
      outline.replaceChildren(new Option(next.length ? "回到开头" : "添加 ## 标题生成大纲","-1"));
      for (const [i,item] of next.entries()) {
        outline.add(new Option("　".repeat(Math.max(0,item.level-2)) + item.title, String(i)));
      }
      outline.disabled = !next.length;
    }
    chapters = next;
    syncChapter(false);
  }

  function syncChapter(force) {
    let index = -1;
    for (let i=0;i<chapters.length && chapters[i].pos <= els.editor.selectionStart;i++) index=i;
    outline.value = String(index);
    if ((force || currentChapter !== index) && follow.getAttribute("aria-pressed")==="true" &&
        els.previewFrame.contentWindow && (index >= 0 || currentChapter >= 0)) {
      const begin = chapters[index]?.pos || 0;
      const end = chapters[index+1]?.pos || els.editor.value.length;
      const fraction = Math.max(0,Math.min(1,(els.editor.selectionStart - begin) / Math.max(1,end - begin)));
      els.previewFrame.contentWindow.postMessage({type:"studio-heading",index:index,fraction:fraction},"*");
    }
    currentChapter = index;
  }

  function jumpTo(index) {
    const editor = els.editor;
    if (state.view === "preview") setView("split");
    const pos = chapters[index]?.pos || 0;
    // Measure wrapped lines using the browser's actual textarea typography.
    const copy = editor.cloneNode(false);
    copy.removeAttribute("data-editor");
    copy.style.cssText = "position:fixed;left:-10000px;visibility:hidden;height:1px;min-height:0;padding-bottom:0;overflow:hidden";
    copy.style.width = editor.clientWidth + "px";
    copy.value = editor.value.slice(0,pos) + "x";
    editor.parentElement.appendChild(copy);
    const top = copy.scrollHeight;
    copy.remove();
    editor.focus({preventScroll:true});
    editor.setSelectionRange(pos,pos);
    editor.scrollTop = Math.max(0,top - 65);
    syncChapter(true);
  }

  function toggleFocus() {
    const on = els.body.classList.toggle("focus-writing");
    if (on) previousMode = state.view;
    setView(on ? "edit" : previousMode,{persist:false});
    focusMode.setAttribute("aria-pressed",String(on));
    focusMode.textContent = on ? "退出专注 · Esc" : "专注写作";
    els.editor.focus({preventScroll:true});
  }

  function suggestSummary() {
    const text = els.editor.value
      .replace(/^ {0,3}(\x60{3,}|~{3,})[^\n]*\n[\s\S]*?^\1\s*$/gm,"")
      .replace(/\$\$[\s\S]*?\$\$|!\[[^\]]*\]\([^)]*\)/g,"")
      .replace(/^#{1,6} .*$/gm,"")
      .replace(/\[([^\]]+)\]\([^)]*\)/g,"$1")
      .replace(/[*_~\x60>#|]/g,"").replace(/\s+/g," ").trim();
    if (!text) return "";
    const limit = edition === "en" ? 220 : 120;
    if (text.length <= limit) return text;
    let prefix = text.slice(0,limit);
    const stop = Math.max(...["。","！","？",". ","! ","? "].map(c=>prefix.lastIndexOf(c)));
    if (stop > limit/3) return prefix.slice(0,stop+1);
    if (edition === "en") prefix = prefix.replace(/\s+\S*$/,"");
    return prefix.trimEnd()+"…";
  }

  function bindWritingTools() {
    els.pin.onclick = function () {
      setPinned(els.pin.getAttribute("aria-pressed")!=="true");
      markDirty();
      schedulePreview(90);
    };
    follow.setAttribute("aria-pressed",storageGet("studio-follow","true"));
    follow.onclick = function () {
      const value = String(follow.getAttribute("aria-pressed")!=="true");
      follow.setAttribute("aria-pressed",value);
      storageSet("studio-follow",value);
      syncChapter(true);
    };
    outline.onchange = () => jumpTo(Number(outline.value));
    ["click","keyup","select","selectionchange"].forEach(name =>
      els.editor.addEventListener(name,()=>syncChapter(false)));
    focusMode.onclick = toggleFocus;
    $("[data-digest]").onclick = async function () {
      const summary = suggestSummary();
      if (!summary) return toast("暂无可提取的正文","先写几段文字再试试。","info");
      if (els.summaryInput.value.trim() && !await askConfirm({
        title:"用以下摘录替换当前摘要？",message:summary,confirmText:"替换摘要"
      })) return;
      els.summaryInput.value = summary;
      els.summaryInput.dispatchEvent(new Event("input"));
      if (els.body.classList.contains("focus-writing")) toggleFocus();
      toggleDetails(true);
      els.summaryInput.focus();
    };
    const snippets = [
      ["数学论文","## 摘要\n\n## 定义与记号\n\n## 主要定理\n\n**证明**　\n\n## 参考文献","## Abstract\n\n## Notation\n\n## Theorem\n\n**Proof**\n\n## References"],
      ["小说","## 第一章\n\n\n\n* * *\n\n","## Chapter One\n\n\n\n* * *\n\n"],
      ["随笔","## 一\n\n\n\n## 二\n\n\n\n## 三","## I\n\n\n\n## II\n\n\n\n## III"],
      ["市场观察","## 本期观察\n\n## 上期判断与本期验证\n\n## 数据快照与口径\n\n## 回测与样本外验证\n\n## 下期跟踪\n\n## 资料来源","## Market watch\n\n## Previous view and outcome\n\n## Data and definitions\n\n## Out-of-sample checks\n\n## What to watch\n\n## Sources"],
      ["经济与金融","## 问题与结论\n\n## 关键数据\n\n| 指标 | 数值 | 截止日 | 来源 |\n| --- | --- | --- | --- |\n|  |  |  |  |\n\n## 统计口径\n\n## 传导机制\n\n## 替代解释\n\n## 能改变判断的证据\n\n## 资料来源","## Question and conclusion\n\n## Key data\n\n| Indicator | Value | As of | Source |\n| --- | --- | --- | --- |\n|  |  |  |  |\n\n## Definitions\n\n## Transmission\n\n## Alternative explanations\n\n## What would change the view\n\n## Sources"],
      ["时评","## 事件时间线\n\n## 政策原文与适用范围\n\n## 各方主张\n\n## 我的判断\n\n## 反方证据\n\n## 待核实问题\n\n## 资料来源","## Timeline\n\n## The text and its scope\n\n## Positions\n\n## My judgement\n\n## Counter-evidence\n\n## Open questions\n\n## Sources"],
      ["量化研究","## 研究假设\n\n## 样本与基准\n\n## 当时可得的数据\n\n## 方法\n\n## 样本外检验\n\n## 手续费与滑点\n\n## 回撤与局限\n\n## 复现步骤\n\n## 资料来源","## Hypothesis\n\n## Sample and benchmark\n\n## Data available at the time\n\n## Method\n\n## Out-of-sample\n\n## Costs and slippage\n\n## Drawdown and limits\n\n## Reproduction\n\n## Sources"],
      ["市场跟踪","## 截止时间\n\n## 观察对象\n\n## 上期判断（待复核）\n\n> \n\n## 本期变化\n\n## 可能原因\n\n## 下一观察点\n\n## 资料来源","## As of\n\n## What I watch\n\n## Last call (to review)\n\n> \n\n## What changed\n\n## Possible reasons\n\n## Next checkpoint\n\n## Sources"],
      ["回测报告","~~~backtest\ntitle: 策略回测\nequity: 1.000, 1.050, 1.100, 1.080, 1.150\nperiods: 252\nrf: 0.02\nbenchmark: 1.000, 1.020, 1.040, 1.030, 1.060\nfees: 0.0003\nslippage: 0.0005\noos: 2026-12-31\nmethod: 日频净值，扣除费用与滑点\n~~~","~~~backtest\ntitle: Strategy backtest\nequity: 1.000, 1.050, 1.100, 1.080, 1.150\nperiods: 252\nrf: 0.02\nbenchmark: 1.000, 1.020, 1.040, 1.030, 1.060\nfees: 0.0003\nslippage: 0.0005\noos: 2026-12-31\nmethod: Daily NAV after fees and slippage\n~~~"],
      ["观点复盘","~~~review\ntitle: 上期判断复盘\npublished: 2027-01-01\nreview_date: 2027-01-31\nassumptions: \njudgement: \nindicators: \noutcome: \nverdict: 部分对\nnote: \n~~~","~~~review\ntitle: Review of last call\npublished: 2027-01-01\nreview_date: 2027-01-31\nassumptions: \njudgement: \nindicators: \noutcome: \nverdict: 部分对\nnote: \n~~~"],
      ["数据快照","~~~snapshot\nsource: \nperiod: \nas_of: \nrows: \nrevision: 2027-01-01 | 首次记录\nnote: 仅公开汇总数据\n~~~","~~~snapshot\nsource: \nperiod: \nas_of: \nrows: \nrevision: 2027-01-01 | First record\nnote: Aggregated data only\n~~~"],
      ["K线图","~~~chart\ntitle: 日线\ntype: candlestick\nunit: 点\nas_of: 2027-01-02\n2027-01-01, 100, 105, 98, 104\n2027-01-02, 104, 108, 102, 107\n~~~","~~~chart\ntitle: Daily candles\ntype: candlestick\nunit: pt\nas_of: 2027-01-02\n2027-01-01, 100, 105, 98, 104\n2027-01-02, 104, 108, 102, 107\n~~~"],
      ["双轴对比图","~~~chart\ntitle: 股债对比\ntype: dual\nseries: 沪深300, 十年国债\nright: 十年国债\nunit: 点\nunit_right: %\nas_of: 2027-01-02\n2027-01-01, 3900, 2.85\n2027-01-02, 3940, 2.80\n~~~","~~~chart\ntitle: Equity vs bonds\ntype: dual\nseries: CSI 300, 10Y CGB\nright: 10Y CGB\nunit: pt\nunit_right: %\nas_of: 2027-01-02\n2027-01-01, 3900, 2.85\n2027-01-02, 3940, 2.80\n~~~"],
      ["净值与回撤","~~~chart\ntitle: 策略净值\ntype: equity\nunit: 净值\nas_of: 2027-01-02\n2027-01-01, 1.000\n2027-01-02, 1.030\n2027-01-03, 1.010\n~~~\n\n~~~chart\ntitle: 策略回撤\ntype: drawdown\nunit: %\nas_of: 2027-01-02\n2027-01-01, 1.000\n2027-01-02, 1.030\n2027-01-03, 1.010\n~~~","~~~chart\ntitle: Equity curve\ntype: equity\nunit: NAV\nas_of: 2027-01-02\n2027-01-01, 1.000\n2027-01-02, 1.030\n2027-01-03, 1.010\n~~~\n\n~~~chart\ntitle: Drawdown\ntype: drawdown\nunit: %\nas_of: 2027-01-02\n2027-01-01, 1.000\n2027-01-02, 1.030\n2027-01-03, 1.010\n~~~"],
      ["摄影","## 拍摄手记\n\n地点 · 时间\n\n相机 · 镜头 · 胶卷\n\n## 影像","## Field notes\n\nPlace · Date\n\nCamera · Lens · Film\n\n## Photographs"],
      ["音乐","## 创作缘起\n\n调性 · 速度 · 编制\n\n## 聆听\n\n## 曲式分析","## Inspiration\n\nKey · Tempo · Scoring\n\n## Listen\n\n## Form"],
      ["竞赛题解","## 题目\n\n\n\n## 思路\n\n\n\n## 证明\n\n\n\n## 评注","## Problem\n\n\n\n## Strategy\n\n\n\n## Proof\n\n\n\n## Notes"],
      ["阅读笔记","## 摘录\n\n> \n\n## 我的理解\n\n\n\n## 待查问题","## Passage\n\n> \n\n## Reflections\n\n\n\n## Open questions"],
      ["技术笔记","## 问题\n\n\n\n## 实现\n\n~~~python\n\n~~~\n\n## 验证","## Problem\n\n\n\n## Implementation\n\n~~~python\n\n~~~\n\n## Tests"],
      ["对比表格","| 项目 | 方案一 | 方案二 |\n| --- | --- | --- |\n|  |  |  |","| Item | A | B |\n| --- | --- | --- |\n|  |  |  |"],
      ["脚注","[^1]\n\n[^1]: 注释内容","[^1]\n\n[^1]: Footnote"],
      ["分节标题","## 新章节","## New section"]
    ];
    const grid = $(".snippet-grid",snippetPanel);
    snippets.forEach(([label,zh,en]) => {
      const button = node("button","ghost-btn",label);
      button.type = "button";
      button.onclick = function () {
        snippetPanel.close();
        const cursor = els.editor.selectionEnd;
        els.editor.setSelectionRange(cursor,cursor);
        insertBlock("\n"+(edition === "en" ? en : zh)+"\n");
      };
      grid.appendChild(button);
    });
    $("[data-snippets]").onclick = ()=>snippetPanel.showModal();
    $("[data-snippet-close]").onclick = ()=>snippetPanel.close();
    document.addEventListener("keydown",function (event) {
      if (!state.current || $("dialog[open]") || !els.confirmModal.hidden || event.isComposing) return;
      const mod = event.ctrlKey || event.metaKey;
      if (mod && event.key==="/") {
        event.preventDefault();
        snippetPanel.showModal();
      } else if ((mod && event.shiftKey && event.key.toLowerCase()==="f") ||
          (event.key==="Escape" && els.body.classList.contains("focus-writing"))) {
        event.preventDefault();
        toggleFocus();
      }
    });
  }


  /* ---- 数据图表：读取本机 CSV，挑出要公开的列，插入 ~~~chart 代码块 ---- */
  function parseCsvText(text) {
    text = String(text || "").replace(/^\uFEFF/, "");
    var delimiter = text.indexOf("\t") !== -1 && (text.indexOf(",") === -1 || text.indexOf("\t") < text.indexOf(",")) ? "\t" : ",";
    var rows = [], row = [], cell = "", quoted = false;
    for (var i = 0; i < text.length; i++) {
      var ch = text[i];
      if (quoted) {
        if (ch === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else { quoted = false; } }
        else { cell += ch; }
      } else if (ch === '"') { quoted = true; }
      else if (ch === delimiter) { row.push(cell); cell = ""; }
      else if (ch === "\n") { row.push(cell); cell = ""; rows.push(row); row = []; }
      else if (ch !== "\r") { cell += ch; }
    }
    if (quoted) throw Error("引号未闭合");
    if (cell.length || row.length) { row.push(cell); rows.push(row); }
    return rows.filter(function (r) { return r.some(function (c) { return c.trim() !== ""; }); });
  }

  function setupChartTool() {
    var dialog = document.getElementById("chart-tool");
    if (!dialog) return;
    var fileInput = $("[data-chart-file]", dialog);
    var xSelect = $("[data-chart-x]", dialog);
    var ySelect = $("[data-chart-y]", dialog);
    var typeSelect = $("[data-chart-type]", dialog);
    var titleInput = $("[data-chart-title]", dialog);
    var unitInput = $("[data-chart-unit]", dialog);
    var sourceInput = $("[data-chart-source]", dialog);
    var asOfInput = $("[data-chart-asof]", dialog);
    var limitInput = $("[data-chart-limit]", dialog);
    var preview = $("[data-chart-preview]", dialog);
    var status = $("[data-chart-status]", dialog);
    var rows = [];
    let articleKey;

    function collectPoints() {
      var xi = Number(xSelect.value || 0), yi = Number(ySelect.value || 1);
      const seen = new Set(), points = [];
      const limit = Math.min(200, Number(limitInput.value));
      if (rows.length - 1 > limit) throw Error("超过 " + limit + " 点，请自行选择范围，未抽样");
      rows.slice(1).forEach((row,i)=>{
        const label = String(row[xi] ?? "").trim(), raw = String(row[yi] ?? "").trim();
        const fail = msg => { throw Error("第 " + (i+2) + " 行 · " + msg); };
        if (row.length !== rows[0].length || xi === yi) fail("列数不符或两列相同");
        if (!label || !raw) fail("存在缺失值");
        if (/[,：:\r\n~]/.test(label)) fail("标签含保留字符");
        if (seen.has(label)) fail("重复标签 " + label);
        seen.add(label);
        if (/日期|date/i.test(rows[0][xi]) || /^\d{4}[-/]\d+[-/]/.test(label)) {
          const d = new Date(label+"T00:00:00Z");
          if (!Number.isFinite(+d) || d.toISOString().slice(0,10)!==label) fail("日期请用有效的 YYYY-MM-DD");
        }
        if (!/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(raw) || !Number.isFinite(+raw)) fail("数值格式错误");
        points.push([label,raw]);
      });
      return points;
    }

    function refreshPreview() {
      var points; try { points = collectPoints(); } catch(e) { preview.textContent = status.textContent = e.message; return; }
      if (!points.length) {
        preview.textContent = "还没有可用的数值行。请确认 CSV 第一行是表头、数值列是数字。";
        return;
      }
      var sample = points.slice(0, 3).map(function (p) { return p[0] + " " + p[1]; }).join("、");
      preview.textContent = "将插入 " + points.length + " 个数据点：" + sample + (points.length > 3 ? " …" : "");
    }

    function fillColumns() {
      var header = rows[0] || [];
      var options = header.map(function (name, index) { return name.trim() || ("第 " + (index + 1) + " 列"); });
      [xSelect, ySelect].forEach(function (select, which) {
        select.replaceChildren();
        options.forEach(function (name, index) {
          var option = document.createElement("option");
          option.value = String(index);
          option.textContent = name;
          select.appendChild(option);
        });
        select.value = String(which === 0 ? 0 : Math.min(1, options.length - 1));
      });
      refreshPreview();
    }

    let generation = 0;
    function table(value) {
      rows = [];
      try { rows = Array.isArray(value) ? value : parseCsvText(value); status.textContent = ""; }
      catch(e){ status.textContent=e.message; }
      fillColumns();
    }
    $("[data-grid]",dialog).oninput = e => { generation++; table(e.target.value); };
    fileInput.onchange = async function () {
      const token = ++generation;
      var file = this.files && this.files[0];
      table([]);
      if (!file) return;
      if (file.size > 4000000) { status.textContent="请选择 4 MB 以内的文件"; return; }
      status.textContent = "正在读取本机文件…";
      if (/\.xlsx$/i.test(file.name)) {
        try { const result = await window.readLocalSheet(file); if(token===generation) table(result.rows); }
        catch(e){ if(token===generation) status.textContent=e.message; }
        return;
      }
      var reader = new FileReader();
      reader.onload = function () {
        if (token!==generation) return; table(String(reader.result || "")); if (!rows.length) return;
        if (rows.length < 3) { status.textContent = "CSV 至少需要一行表头和两行数据。"; rows = []; fillColumns(); return; }
        status.textContent = "已读取 " + (rows.length - 1) + " 行数据（仅在本机浏览器内处理）。";
        fillColumns();
      };
      reader.onerror = function () { status.textContent = "读取失败，请确认文件是 UTF-8 编码的 CSV。"; };
      reader.readAsText(file, "utf-8");
    };
    [xSelect, ySelect, limitInput].forEach(function (control) { control.addEventListener("change", refreshPreview); });
    $("[data-chart-close]", dialog).onclick = function () { dialog.close(); };
    $("[data-chart-insert]", dialog).onclick = function () {
      var points; try { points = collectPoints(); } catch(e) { preview.textContent = status.textContent = e.message; return; }
      if (points.length < 2) { status.textContent = "至少需要两个数据点。"; return; }
      const source=sourceInput.value.trim(), url=$("[data-chart-url]",dialog).value.trim();
      const context=[$("[data-method]",dialog).value.trim(),unitInput.value.trim(),$("[data-note]",dialog).value.trim()].filter(Boolean).join(" · ");
      if (url && (!/^https?:\/\//i.test(url) || !$("[data-chart-url]",dialog).checkValidity())) {
        status.textContent="来源链接须为完整的 HTTP 或 HTTPS 地址"; return;
      }
      if (source || url) {
        const citation=[source||url,url,asOfInput.value,context].join(" | ");
        const existing=els.sourcesInput.value.split(/\r?\n/).filter(v=>v.trim());
        if (source.includes("|") || url.includes("|") || citation.length>500 || (existing.length>=50&&!existing.includes(citation))) {
          status.textContent="请核对来源，名称与链接不含竖线，每条最多 500 字，最多 50 条";return;
        }
        if (!existing.includes(citation)) {
          els.sourcesInput.value+=(els.sourcesInput.value?"\n":"")+citation;
          els.sourcesInput.dispatchEvent(new Event("input",{bubbles:true}));
        }
      }
      var lines = ["~~~chart"];
      if (titleInput.value.trim()) lines.push("title: " + titleInput.value.trim());
      if (unitInput.value.trim()) lines.push("unit: " + unitInput.value.trim());
      if (source || url) lines.push("source: " + (source || url));
      if (asOfInput.value) {
        lines.push("as_of: " + asOfInput.value);
        const date = $("[data-as-of-input]");
        if (date && !date.value) {date.value=asOfInput.value;date.dispatchEvent(new Event("input",{bubbles:true}));}
      }
      const method = $("[data-method]",dialog).value.trim(), note = $("[data-note]",dialog).value.trim();
      if (method) lines.push("method: "+method);
      if (note) lines.push("note: "+note);
      lines.push("type: " + typeSelect.value);
      points.forEach(function (p) { lines.push(p[0] + ", " + p[1]); });
      lines.push("~~~");
      dialog.close();
      insertBlock("\n" + lines.join("\n") + "\n");
      toast("已插入图表", "图表数据会随正文一起公开，请确认没有敏感字段。", "success");
    };
    $("[data-chart-tool]").onclick = function () {
      if (articleKey!==state.current) {
        generation++;
        articleKey=state.current;
        for(const input of dialog.querySelectorAll("input:not([type=number]),textarea")) input.value="";
        table([]);
      }
      if (els.asOfInput.value && !asOfInput.value) asOfInput.value = els.asOfInput.value;
      status.textContent = "";
      dialog.showModal();
    };
  }

  /* ---- 导出当前已保存文章：Markdown / 可打印 HTML / EPUB3 ---- */
  function setupExportTool() {
    var dialog = document.getElementById("export-tool");
    if (!dialog) return;
    var status = $("[data-export-status]", dialog);
    function saveBlob(name, blob) {
      var url = URL.createObjectURL(blob);
      var link = document.createElement("a");
      link.href = url;
      link.download = name;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
    }
    $$("[data-export-op]", dialog).forEach(function (button) {
      button.onclick = async function () {
        var op = button.getAttribute("data-export-op");
        if (!state.originalSlug || state.isNew) { status.textContent = "请先保存这篇文章，再导出。"; return; }
        status.textContent = "正在生成…";
        try {
          var data = await api("/api/manage/export", { method: "POST", body: { op: op, slug: state.originalSlug } });
          if (op === "epub") {
            var binary = atob(data.base64 || "");
            var bytes = new Uint8Array(binary.length);
            for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
            saveBlob(data.filename, new Blob([bytes], { type: "application/epub+zip" }));
          } else {
            saveBlob(data.filename, new Blob([data.content || ""], { type: op === "print" ? "text/html;charset=utf-8" : "text/markdown;charset=utf-8" }));
          }
          status.textContent = "已下载 " + data.filename;
        } catch (error) {
          status.textContent = "导出失败：" + formatError(error);
        }
      };
    });
    $("[data-export-close]", dialog).onclick = function () { dialog.close(); };
    $("[data-export-tool]").onclick = function () {
      status.textContent = "";
      dialog.showModal();
    };
  }

  /* ---- 从上期新建跟踪稿：带入系列、来源与观察结构，清空本期数值 ---- */
  async function createTrackingPost() {
    if (!state.current) return toast("还没有打开文章", "先打开一篇要作为上期的文章。", "info");
    if (state.isNew || !state.originalSlug) return toast("请先保存当前文章", "跟踪稿以已保存的上期文章为基础。", "info");
    var current = collectPayload();
    if (!current.series) {
      toggleDetails(true);
      els.seriesInput.focus();
      return toast("请先填写系列", "在「摘要与封面 → 系列」里填写名称，例如：市场周记。", "info");
    }
    var members = state.posts.filter(function (p) { return p.series === current.series; });
    var maxOrder = current.series_order || 0;
    members.forEach(function (p) { maxOrder = Math.max(maxOrder, Number(p.series_order || 0)); });
    var order = maxOrder + 1;
    var existing = {};
    state.posts.forEach(function (p) { existing[p.slug] = true; });
    var base = current.slug + "-t" + order, slug = base, n = 2;
    while (existing[slug]) { slug = base + "-" + n; n += 1; }
    var title = (current.title || current.title_en || "未命名") + " · 跟踪";
    var ok = await askConfirm({
      title: "新建跟踪稿？",
      message: "将以《" + (current.title || "") + "》为上期，创建《" + current.series + "》第 " + order + " 篇草稿：带入系列、来源与观察结构，本期数值与数据截止留空待填。",
      confirmText: "新建草稿"
    });
    if (!ok) return;
    var body = [
      "## 截止时间", "", "（填写本期数据截止时间与时区）", "",
      "## 观察对象", "", "（沿用上期观察的指标与口径）", "",
      "## 上期判断（待复核）", "", "> 上期：《" + (current.title || "") + "》。请逐条复核上期判断，仍然成立的移到下面。", "",
      "## 本期变化", "", "（填写本期数值与变化）", "",
      "## 可能原因", "", "（填写可能原因）", "",
      "## 下一观察点", "", "（下次要看的指标与时间）", ""
    ].join("\n");
    var payload = {
      title: title, title_en: "", summary_en: "", content_en: "",
      slug: slug, date: localDateISO(), pinned: false, section: current.section,
      tags: current.tags, summary: "", cover: "", draft: true, content: body,
      as_of: "", series: current.series, series_order: order, sources: current.sources
    };
    try {
      var data = await api("/api/posts", { method: "POST", body: payload });
      await loadPosts();
      var created = (data && data.post) || data || {};
      if (created.slug) await openPost(created.slug, { skipConfirm: true, force: true });
      toast("已新建跟踪稿", "第 " + order + " 篇草稿已创建，本期数值待填。", "success");
    } catch (error) {
      toast("新建跟踪稿失败", formatError(error), "error");
    }
  }

  /* 其它 studio/*.js 提供的插件只在真实 Studio 页面里启动；Node DOM stub 单测加载本文件时
     只会定义纯函数并导出 window.StudioTranslation，不会触碰这些全局插件。 */
  if (hasStudioPage) {
    books=initBooks({api,formatError,collectPayload,loadPosts,openPost,state,toast});
    initConsole({api,formatError,state,openPost,closeSidebar});
    setupPaper({api,formatError,collectPayload,insertBlock,els,state,toast});
    setupWorkbench({api,state,formatError,toast,collectPayload,savePost,
      apply(pair){
        editions=pair;
        selectEdition(edition);
        notifyEditorChanged();
      }
    });
    desk = initDesk({api,els,state,collectPayload,savePost,formatError,insertBlock,notifyEditorChanged,
      uploadImage,target:()=>target,restore(p){
        fillForm(normalizePost({...p,slug:currentSlug(),date:els.dateInput.value,draft:true}));
        markDirty(); schedulePreview(0);
      }});
    $("[data-matrix]").onclick=()=>{
      const size=prompt("行数 × 列数（1 至 8）","3x3")?.match(/^([1-8])\s*[x×*]\s*([1-8])$/i);
      if (!size) return;
      const cells=Array.from({length:+size[1]},(_,i)=>Array.from({length:+size[2]},(_,j)=>'a_{'+(i+1)+(j+1)+'}').join(" & "));
      mathSource.setRangeText("\\begin{pmatrix}"+cells.join(" \\\\ ")+"\\end{pmatrix}",mathSource.selectionStart,mathSource.selectionEnd,"select");
      chooseMode(true); mathSource.focus();
    };
  }
  function bindEvents() {
    setupWritingMeters();
    bindTranslationProgress();
    bindMetaInputs();
    $("[data-library]").onclick = function () { openManager(); };
    bindWritingTools();
    setupChartTool();
    setupExportTool();
    $("[data-tracking-next]").onclick = createTrackingPost;
    bindMedia();
    $$("[data-edition]").forEach(function (button) {
      button.onclick = function () {
        if (edition === button.dataset.edition || state.saving) return;
        captureEdition();
        selectEdition(button.dataset.edition);
        runPreview();
      };
    });
    $("[data-import-en]").onclick = function () { $("[data-en-file]").click(); };
    $("[data-en-file]").onchange = function () { importTranslation(this.files[0]); this.value = ""; };
    document.addEventListener("studio-open-article", e=>openPost(e.detail));
    publishButton.onclick = publish;
    $("[data-dismiss-publish]").onclick = function () { checkId++; banner.hidden = true; };
    $("[data-open-publish]").onclick = function () { panel.showModal(); };
    $("[data-close-publish]").onclick = function () { panel.close(); };
    $$("[data-filter-posts]").forEach(function (button) {
      button.onclick = function () {
        filterMode = button.dataset.filterPosts;
        $$("[data-filter-posts]").forEach(function (item) { item.setAttribute("aria-pressed", String(item === button)); });
        renderPostList();
      };
    });
    var wrap = $("[data-wrap]");
    function setWrap(on) {
      els.editor.wrap = on ? "soft" : "off";
      els.lineNumbers.hidden = on;
      wrap.textContent = on ? "自动换行 ✓" : "显示行号 ✓";
      wrap.setAttribute("aria-pressed", String(on));
      syncEditorScroll();
    }
    setWrap(storageGet("studio-wrap", "on") === "on");
    wrap.onclick = function () {
      var on = els.editor.wrap !== "soft";
      setWrap(on);
      storageSet("studio-wrap", on ? "on" : "off");
    };
    $("[data-import]").onclick = function () { $("[data-import-file]").click(); };
    $("[data-import-file]").onchange = function () { importDraft(this.files[0]); this.value = ""; };
    window.addEventListener("pagehide", stash);
    document.addEventListener("visibilitychange", function () { if (document.hidden) stash(); });
    els.editor.addEventListener("paste", function (event) {
      const pasted = event.clipboardData?.getData("text/plain")?.trim();
      if (els.editor.selectionStart !== els.editor.selectionEnd && /^https?:\/\/[^\s]+$/i.test(pasted)) {
        event.preventDefault();
        replaceSelection("[", "](" + pasted.replaceAll("(", "%28").replaceAll(")", "%29") + ")", "");
        return;
      }
      var file = event.clipboardData && event.clipboardData.files[0];
      if (file && /^image\//.test(file.type)) {
        event.preventDefault();
        handleBodyImages([file]);
      }
    });
    els.newPostButtons.forEach(function (button) {
      button.addEventListener("click", newPost);
    });
    els.buildButtons.forEach(function (button) {
      button.addEventListener("click", buildSite);
    });
    els.sidebarToggle.addEventListener("click", openSidebar);
    els.sidebarClose.addEventListener("click", closeSidebar);
    els.sidebarBackdrop.addEventListener("click", closeSidebar);
    els.sidebarSearch.addEventListener("input", function () {
      state.search = els.sidebarSearch.value;
      renderPostList();
    });

    els.viewModeButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        setView(button.getAttribute("data-view-mode"));
      });
    });
    els.themeToggle.addEventListener("click", toggleTheme);
    if (els.fullscreenToggle) {
      var fsRoot = document.documentElement;
      var fsActive = function () { return !!(document.fullscreenElement || document.webkitFullscreenElement); };
      var syncFullscreen = function () {
        var on = fsActive();
        els.fullscreenToggle.setAttribute("aria-pressed", String(on));
        els.fullscreenToggle.title = on ? "退出全屏（Esc）" : "全屏（F11 也可）";
        els.fullscreenToggle.setAttribute("aria-label", on ? "退出全屏" : "全屏");
      };
      els.fullscreenToggle.addEventListener("click", function () {
        if (fsActive()) {
          (document.exitFullscreen || document.webkitExitFullscreen || function () {}).call(document);
          return;
        }
        var request = fsRoot.requestFullscreen || fsRoot.webkitRequestFullscreen;
        if (!request) { toast("浏览器不支持全屏", "可以按 F11 使用浏览器自带全屏。", "info"); return; }
        try { var p = request.call(fsRoot); if (p && p.catch) p.catch(function () {}); } catch (_) {}
      });
      document.addEventListener("fullscreenchange", syncFullscreen);
      document.addEventListener("webkitfullscreenchange", syncFullscreen);
      syncFullscreen();
    }
    els.detailsToggles.forEach(function (button) {
      button.addEventListener("click", function () {
        toggleDetails();
      });
    });
    els.saveButton.addEventListener("click", function () {
      savePost();
    });
    els.deletePostButton.addEventListener("click", deleteCurrentPost);
    els.uploadCoverButton.addEventListener("click", function () {
      els.coverImageInput.click();
    });

    els.titleInput.addEventListener("input", function () {
      if (!state.slugTouched && (edition === "zh" || !editions.zh.title)) {
        var generated = slugifyTitle(els.titleInput.value);
        if (generated) els.slugInput.value = generated;
      }
      markDirty();
      updateWorkspaceMeta();
      schedulePreview();
    });
    els.dateInput.addEventListener("input", function () {
      markDirty();
      schedulePreview();
    });
    els.columnFilter.addEventListener("change", renderPostList);
    els.column.addEventListener("change", function () {
      markDirty();
      schedulePreview();
    });
    els.tagsInput.addEventListener("input", function () {
      markDirty();
      schedulePreview();
    });
    els.slugInput.addEventListener("input", function () {
      state.slugTouched = true;
      markDirty();
      updateWorkspaceMeta();
      schedulePreview();
    });
    els.slugInput.addEventListener("blur", function () {
      var normalized = normalizeSlug(els.slugInput.value);
      if (normalized && normalized !== els.slugInput.value) {
        els.slugInput.value = normalized;
        updateWorkspaceMeta();
      }
    });
    els.summaryInput.addEventListener("input", function () {
      markDirty();
      schedulePreview();
    });
    els.coverInput.addEventListener("input", function () {
      markDirty();
      updateCoverPreview();
      schedulePreview();
    });
    els.draftInput.addEventListener("change", function () {
      markDirty();
      updateWorkspaceMeta();
    });

    els.editor.addEventListener("input", function () {
      markDirty();
      updateEditorStats();
      schedulePreview();
    });
    els.editor.addEventListener("scroll", syncEditorScroll, { passive: true });
    els.editor.addEventListener("keydown", handleEditorKeydown);

    if (els.toolbar) {
      els.toolbar.addEventListener("click", function (event) {
        var button = event.target.closest("[data-md-action]");
        if (!button) return;
        handleToolbarAction(button.getAttribute("data-md-action"));
      });
    }

    els.bodyImageInput.addEventListener("change", function () {
      var files = Array.from(els.bodyImageInput.files);
      els.bodyImageInput.value = "";
      if (files.length) handleBodyImages(files);
    });
    els.coverImageInput.addEventListener("change", function () {
      var file = els.coverImageInput.files && els.coverImageInput.files[0];
      els.coverImageInput.value = "";
      if (file) handleCoverImage(file);
    });

    els.previewViewportButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        setViewport(button.getAttribute("data-preview-viewport"));
      });
    });
    els.refreshButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        runPreview();
      });
    });

    els.confirmOk.addEventListener("click", function () {
      closeConfirm(true);
    });
    els.confirmCancel.addEventListener("click", function () {
      closeConfirm(false);
    });
    els.confirmModal.addEventListener("click", function (event) {
      if (event.target === els.confirmModal) closeConfirm(false);
    });

    document.addEventListener("keydown", function (event) { if ($("dialog[open]")) return;
      if (event.altKey && event.code === "Equal" && state.current) { event.preventDefault(); openMath(); return; }
      if (!els.confirmModal.hidden) {
        if (event.key === "Escape") {
          event.preventDefault();
          closeConfirm(false);
        }
        return;
      }

      var modifier = event.metaKey || event.ctrlKey;
      var key = event.key.toLowerCase();
      if (modifier && key === "s") {
        event.preventDefault();
        if (state.current) savePost();
        return;
      }
      if (event.key === "Escape") {
        closeSidebar();
        return;
      }

      var target = event.target;
      var tagName = target && target.tagName ? target.tagName.toLowerCase() : "";
      var editing =
        tagName === "input" ||
        tagName === "textarea" ||
        tagName === "select" ||
        (target && target.isContentEditable);
      if (!editing && !modifier && !event.altKey && key === "n") {
        event.preventDefault();
        newPost();
      }
    });

    window.addEventListener("beforeunload", function (event) {
      if (!state.dirty) return;
      stash();
      event.preventDefault();
      event.returnValue = "";
    });

    window.addEventListener("resize", function () {
      if (window.innerWidth <= 860 && state.view === "split") {
        setView("edit", { persist: false });
      }
    });
  }

  function updateShortcutLabels() {
    if (isMac) return;
    $$("kbd").forEach(function (key) {
      if (key.textContent.indexOf("⌘") !== -1) {
        key.textContent = key.textContent.replace(/⌘\s*/g, "Ctrl ");
      }
    });
    $$(".pane-shortcuts, .welcome-tips span").forEach(function (item) {
      if (item.textContent.indexOf("⌘") !== -1) {
        item.textContent = item.textContent.replace(/⌘\s*/g, "Ctrl ");
      }
    });
  }

  function setupWritingMenus() {
    const toolbar = document.querySelector(".writing-tools");
    if (!toolbar) return;
    function closeOutside(event) {
      const group = toolbar.querySelector(".tool-group[open]");
      if (group && (!group.contains(event.target) || (event.type === "click" && event.target.closest("button")))) {
        group.open = false;
      }
    }
    document.addEventListener("click", closeOutside);
    document.addEventListener("focusin", closeOutside);
    toolbar.addEventListener("keydown", event => {
      const group = toolbar.querySelector(".tool-group[open]");
      if (event.key !== "Escape" || !group) return;
      event.stopPropagation();
      group.open = false;
      group.querySelector("summary").focus();
    });
  }

  async function init() {
    setupWritingMenus();
    setTheme(els.root.getAttribute("data-theme") || "light", {
      persist: false,
      refresh: false,
    });
    bindEvents();
    updateShortcutLabels();

    var storedView = storageGet(viewKey, "split");
    var startView = ["split", "edit", "preview"].indexOf(storedView) !== -1 ? storedView : "split";
    setView(startView, { persist: false });
    setViewport(storageGet(viewportKey, "desktop"), { persist: false });
    els.dateInput.value = localDateISO();
    updateSaveControls();
    setSaveStatus("", "就绪");

    try { setTarget(await api("/api/publish")); }
    catch (_) { toast("未读取到发布设置", "请从 main 仓库重新启动后台。", "error"); }
    var loaded = await loadPosts();
    if (loaded && await restore()) return;
    if (loaded && state.posts.length > 0) {
      await openPost(state.posts[0].slug, { skipConfirm: true, force: true });
    } else if (loaded) {
      showWelcome();
    }
  }

  /* 纯函数导出：供 Node DOM stub 单测与其它脚本复用，不依赖页面 DOM / localStorage。
     翻译进度判定：translationStatus / translationDetail / translationRows / translationSummary / renderTranslationRows；
     元数据校验：normalizeAlbumMeta / normalizeMusicMeta / safeMusicLink / cleanMetaText。 */
  window.StudioTranslation = {
    ALBUM_META_KEYS: ALBUM_META_KEYS,
    MUSIC_META_KEYS: MUSIC_META_KEYS,
    MUSIC_LINK_KEYS: MUSIC_LINK_KEYS,
    TRANSLATION_SYNC_PREFIX: TRANSLATION_SYNC_PREFIX,
    TRANSLATION_SYNC_V2_PREFIX: TRANSLATION_SYNC_V2_PREFIX,
    TRANSLATION_SYNC_TOLERANCE_MS: TRANSLATION_SYNC_TOLERANCE_MS,
    TRANSLATION_STATUSES: TRANSLATION_STATUSES,
    hashSyncText: hashSyncText,
    normalizeSyncText: normalizeSyncText,
    syncZhHash: syncZhHash,
    syncEnHash: syncEnHash,
    syncEnHead: syncEnHead,
    buildSyncRecord: buildSyncRecord,
    translationStatus: translationStatus,
    translationDetail: translationDetail,
    translationRows: translationRows,
    translationSummary: translationSummary,
    renderTranslationRows: renderTranslationRows,
    cleanMetaText: cleanMetaText,
    safeMusicLink: safeMusicLink,
    normalizeAlbumMeta: normalizeAlbumMeta,
    normalizeMusicMeta: normalizeMusicMeta,
    readTranslationSync: readTranslationSync,
    writeTranslationSync: writeTranslationSync,
    readLegacyTranslationSync: readLegacyTranslationSync,
    forgetTranslationSync: forgetTranslationSync,
    confirmTranslationSync: confirmTranslationSync,
    rememberTranslationSync: rememberTranslationSync,
  };

  if (hasStudioPage) init();
})();
