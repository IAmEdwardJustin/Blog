/*
 * V4.3 作品集：客户端搜索与筛选（渐进增强）。
 *
 * - 数据全部来自卡片上的 data-* 属性（data-search / data-kind / data-category /
 *   data-year / data-series / data-topics），不读取任何外部数据；
 * - 搜索词与筛选条件同步到地址栏（?q=&kind=&category=&year=&series=&topic=），
 *   刷新或分享链接后仍能还原；支持浏览器前进/后退；
 * - 仅使用 textContent / classList / hidden / setAttribute 更新界面，不拼接 HTML；
 * - 无网络请求、无第三方脚本；未启用 JS 时所有卡片仍在 HTML 中可直接浏览。
 *
 * 快捷键："/" 聚焦搜索框（不在输入框内时）；Esc 清空搜索或失焦；
 * 搜索框回车提交当前关键词；筛选 chip 是原生链接，Tab + 回车/空格即可操作。
 */
(function () {
  "use strict";

  var GROUPS = ["kind", "category", "year", "series", "topic"];
  var KEYS = ["q"].concat(GROUPS);

  function emptyState() {
    return { q: "", kind: "", category: "", year: "", series: "", topic: "" };
  }

  function normalizeQuery(value) {
    return String(value || "").replace(/\s+/g, " ").replace(/^\s+|\s+$/g, "");
  }

  function readUrl() {
    var state = emptyState();
    var search = "";
    try {
      search = window.location.search || "";
    } catch (error) {
      search = "";
    }
    if (!search || typeof window.URLSearchParams !== "function") return state;
    var params = new window.URLSearchParams(search);
    KEYS.forEach(function (key) {
      var value = params.get(key);
      if (typeof value === "string") state[key] = value;
    });
    state.q = normalizeQuery(state.q);
    return state;
  }

  function writeUrl(state, push) {
    if (!window.history || typeof window.history.replaceState !== "function") return;
    var params = new window.URLSearchParams();
    KEYS.forEach(function (key) {
      if (state[key]) params.set(key, state[key]);
    });
    var query = params.toString();
    var url = window.location.pathname + (query ? "?" + query : "") + (window.location.hash || "");
    try {
      if (push && typeof window.history.pushState === "function") {
        window.history.pushState({ portfolio: true }, "", url);
      } else {
        window.history.replaceState({ portfolio: true }, "", url);
      }
    } catch (error) {
      /* 某些本地预览环境不允许改写地址栏，忽略即可，筛选仍然生效。 */
    }
  }

  function matches(card, state) {
    for (var index = 0; index < GROUPS.length; index += 1) {
      var group = GROUPS[index];
      if (!state[group]) continue;
      var raw = card.getAttribute(group === "topic" ? "data-topics" : "data-" + group) || "";
      if (group === "topic") {
        if (raw.split("|").indexOf(state.topic) === -1) return false;
      } else if (raw !== state[group]) {
        return false;
      }
    }
    if (!state.q) return true;
    var haystack = (card.getAttribute("data-search") || "").toLowerCase();
    var tokens = state.q.toLowerCase().split(" ").filter(function (token) {
      return token.length > 0;
    });
    for (var i = 0; i < tokens.length; i += 1) {
      if (haystack.indexOf(tokens[i]) === -1) return false;
    }
    return true;
  }

  function initRoot(root) {
    var cards = Array.prototype.slice.call(root.querySelectorAll("[data-portfolio-card]"));
    if (!cards.length) return;
    var form = root.querySelector("[data-portfolio-search-form]");
    var input = root.querySelector("[data-portfolio-search]");
    var clearButton = root.querySelector("[data-portfolio-clear]");
    var status = root.querySelector("[data-portfolio-status]");
    var empty = root.querySelector("[data-portfolio-empty]");
    var chips = Array.prototype.slice.call(root.querySelectorAll("[data-portfolio-filter]"));
    var countTemplate = root.getAttribute("data-count-template") || "{n}";
    var state = readUrl();

    function paintChips() {
      chips.forEach(function (chip) {
        var group = chip.getAttribute("data-portfolio-filter") || "";
        var value = chip.getAttribute("data-value") || "";
        var pressed = (state[group] || "") === value;
        chip.setAttribute("aria-pressed", pressed ? "true" : "false");
        if (pressed) {
          chip.classList.add("is-active");
        } else {
          chip.classList.remove("is-active");
        }
      });
    }

    function apply() {
      var visible = 0;
      cards.forEach(function (card) {
        var show = matches(card, state);
        if (show) {
          card.hidden = false;
          visible += 1;
        } else {
          card.hidden = true;
        }
      });
      if (status) status.textContent = countTemplate.replace("{n}", String(visible));
      if (empty) empty.hidden = visible !== 0;
      if (clearButton) {
        var active =
          state.q !== "" ||
          GROUPS.some(function (group) {
            return state[group] !== "";
          });
        clearButton.hidden = !active;
      }
      paintChips();
    }

    function syncInput() {
      if (input && input.value !== state.q) input.value = state.q;
    }

    function commit(push) {
      writeUrl(state, push);
      apply();
    }

    function reset() {
      state = emptyState();
      syncInput();
      commit(false);
    }

    if (input) {
      input.addEventListener("input", function () {
        state.q = normalizeQuery(input.value);
        commit(false);
      });
      input.addEventListener("keydown", function (event) {
        if (event.key === "Escape" || event.key === "Esc") {
          if (state.q) {
            state.q = "";
            syncInput();
            commit(false);
          } else {
            input.blur();
          }
          event.preventDefault();
        }
      });
    }

    if (form) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        if (input) state.q = normalizeQuery(input.value);
        commit(true);
        if (input) input.focus();
      });
    }

    chips.forEach(function (chip) {
      chip.addEventListener("click", function (event) {
        event.preventDefault();
        var group = chip.getAttribute("data-portfolio-filter") || "";
        var value = chip.getAttribute("data-value") || "";
        if (!Object.prototype.hasOwnProperty.call(state, group)) return;
        state[group] = value !== "" && state[group] === value ? "" : value;
        commit(true);
      });
    });

    if (clearButton) {
      clearButton.addEventListener("click", function () {
        reset();
        if (input) input.focus();
      });
    }

    document.addEventListener("keydown", function (event) {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
      var target = event.target || null;
      var tag = target && target.tagName ? String(target.tagName).toLowerCase() : "";
      if (tag === "input" || tag === "textarea" || tag === "select" || (target && target.isContentEditable)) {
        return;
      }
      if (event.key === "/" && input) {
        event.preventDefault();
        input.focus();
        if (typeof input.select === "function") input.select();
      }
    });

    window.addEventListener("popstate", function () {
      state = readUrl();
      syncInput();
      apply();
    });

    syncInput();
    apply();
  }

  function init() {
    var roots = Array.prototype.slice.call(document.querySelectorAll("[data-portfolio]"));
    roots.forEach(initRoot);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();

/* Only mount authored content after a reader gesture. Keep the sandbox in full screen. */
document.querySelectorAll(".portfolio-stage").forEach(stage => {
  const start = stage.querySelector("[data-start-work]");
  const template = stage.querySelector("[data-work-template]");
  const expand = stage.querySelector(".portfolio-stage-actions a[target]");
  if (!start || !template || !expand) return;
  function mount() {
    if (!start.isConnected) return;
    const frame = template.content.querySelector("iframe").cloneNode(true);
    frame.allow = "autoplay 'none'";
    start.replaceWith(frame);
    frame.focus();
  }
  start.addEventListener("click", mount);
  const close = document.createElement("button");
  close.textContent = document.documentElement.lang.startsWith("en") ? "Exit full screen" : "退出全屏";
  close.className = "button work-exit";
  close.type = "button";
  stage.append(close);
  function leave() {
    stage.classList.remove("immersive");
    if (document.fullscreenElement === stage) document.exitFullscreen();
    expand.focus();
  }
  close.addEventListener("click", leave);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && stage.classList.contains("immersive")) leave();
  });
  expand.addEventListener("click", async e => {
    e.preventDefault();
    mount();
    try { await stage.requestFullscreen(); }
    catch { stage.classList.add("immersive"); }
  });
});
