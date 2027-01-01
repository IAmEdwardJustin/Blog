/* Edward's Notes — native interactions. No dependencies. */
(function () {
  "use strict";

  var root = document.documentElement;

  // Keep cached pages current even when no build runs at New Year.
  function updateCopyrightYear() {
    var year = document.querySelector("[data-copyright-year]");
    if (!year) return;
    var current = new Date(Date.now() + 8 * 60 * 60 * 1000).getUTCFullYear();
    if (current > Number(year.textContent)) year.textContent = String(current);
  }
  updateCopyrightYear();
  window.addEventListener("pageshow", updateCopyrightYear);
  document.addEventListener("visibilitychange", updateCopyrightYear);
  var english = root.lang === "en";
  var switcher = document.querySelector(".lang-switch");
  if (switcher) {
    function updateLanguageLink() {
      switcher.hash = ["#writing", "#about", "#comments"].includes(location.hash) ? location.hash : "";
    }
    window.addEventListener("hashchange", updateLanguageLink);
    updateLanguageLink();
  }
  var body = document.body;
  var isPreview = root.hasAttribute("data-preview");
  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var themeKey = "edward-theme";

  function $(selector, scope) {
    return (scope || document).querySelector(selector);
  }

  function $all(selector, scope) {
    return Array.prototype.slice.call((scope || document).querySelectorAll(selector));
  }

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  /* ---------------------------------------------------------------------
     Theme
     --------------------------------------------------------------------- */

  var themeButtons = $all("[data-theme-toggle]");
  var themeMeta = $('meta[name="theme-color"]');

  function currentTheme() {
    return root.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function reflectTheme(theme) {
    if (themeMeta) {
      themeMeta.setAttribute("content", theme === "dark" ? "#111612" : "#f4f0e6");
    }
    themeButtons.forEach(function (button) {
      button.setAttribute(
        "aria-label",
        theme === "dark" ? (english ? "Switch to light mode" : "切换到浅色主题") : (english ? "Switch to dark mode" : "切换到深色主题")
      );
      button.setAttribute("title", theme === "dark" ? (english ? "Light theme" : "浅色主题") : (english ? "Dark theme" : "深色主题"));
    });
  }

  function setTheme(theme, persist) {
    var next = theme === "dark" ? "dark" : "light";
    root.setAttribute("data-theme", next);
    reflectTheme(next);
    if (persist && !isPreview) {
      try {
        localStorage.setItem(themeKey, next);
      } catch (error) {
        /* Private mode may deny storage. */
      }
    }
    if (isPreview && window.parent !== window) {
      window.parent.postMessage({ type: "preview-theme", theme: next }, "*");
    }
  }

  reflectTheme(currentTheme());

  themeButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      setTheme(currentTheme() === "dark" ? "light" : "dark", true);
    });
  });

  if (!isPreview) {
    try {
      window.addEventListener("storage", function (event) {
        if (event.key === themeKey && event.newValue) {
          setTheme(event.newValue, false);
        }
      });
    } catch (error) {
      /* Ignore unavailable storage. */
    }
  }

  /* ---------------------------------------------------------------------
     Header and mobile navigation
     --------------------------------------------------------------------- */

  var header = $("[data-header]");
  var navToggle = $("[data-nav-toggle]");
  var siteNav = $("[data-site-nav]");

  function closeNavigation() {
    if (!header) return;
    header.classList.remove("nav-open");
    body.classList.remove("nav-open");
    if (navToggle) {
      navToggle.setAttribute("aria-expanded", "false");
      navToggle.setAttribute("aria-label", (english ? "Open menu" : "打开导航"));
    }
  }

  if (navToggle && header) {
    navToggle.addEventListener("click", function () {
      var open = !header.classList.contains("nav-open");
      header.classList.toggle("nav-open", open);
      body.classList.toggle("nav-open", open);
      navToggle.setAttribute("aria-expanded", String(open));
      navToggle.setAttribute("aria-label", open ? (english ? "Close menu" : "关闭导航") : (english ? "Open menu" : "打开导航"));
    });
  }

  if (siteNav) {
    $all("a", siteNav).forEach(function (link) {
      link.addEventListener("click", closeNavigation);
    });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") closeNavigation();
  });

  window.addEventListener("resize", function () {
    if (window.innerWidth > 900) closeNavigation();
  });

  /* ---------------------------------------------------------------------
     Scroll UI: header state, reading progress, back to top
     --------------------------------------------------------------------- */

  var article = $("[data-article]");
  var progress = $("[data-reading-progress] span");
  var toTop = $("[data-to-top]");
  var ticking = false;

  function updateScrollUI() {
    var scrollY = window.scrollY || window.pageYOffset;
    if (header) header.classList.toggle("is-scrolled", scrollY > 14);
    if (toTop) toTop.classList.toggle("is-visible", scrollY > 720);

    if (article && progress) {
      var rect = article.getBoundingClientRect();
      var top = rect.top + scrollY;
      var height = Math.max(rect.height, 1);
      var viewport = window.innerHeight;
      var travelled = scrollY - top + 70;
      var total = Math.max(height - viewport + 140, 1);
      var ratio = clamp(travelled / total, 0, 1);
      progress.style.transform = "scaleX(" + ratio.toFixed(4) + ")";
    }
    ticking = false;
  }

  function requestScrollUpdate() {
    if (!ticking) {
      window.requestAnimationFrame(updateScrollUI);
      ticking = true;
    }
  }

  window.addEventListener("scroll", requestScrollUpdate, { passive: true });
  window.addEventListener("resize", requestScrollUpdate, { passive: true });
  updateScrollUI();

  if (toTop) {
    toTop.addEventListener("click", function () {
      window.scrollTo({ top: 0, behavior: reduceMotion ? "auto" : "smooth" });
    });
  }

  /* ---------------------------------------------------------------------
     Post filters and search
     --------------------------------------------------------------------- */

  // Keep searches local to this history entry. Returning from an article restores the list.
  function rememberList(values) {
    try { history.replaceState(Object.assign({}, history.state, values), ""); } catch (_) {}
  }

  var archiveSearch = $("[data-archive-search]");
  if (archiveSearch) {
    var rows = $all(".archive-row");
    var years = $all(".year-list h3");
    archiveSearch.hidden = false;
    archiveSearch.value = history.state?.archive || "";
    function filterArchive() {
      var terms = archiveSearch.value.trim().toLowerCase().split(/\s+/);
      var visibleYears = new Set();
      var count = 0;
      rows.forEach(function (row) {
        var text = row.dataset.terms.toLowerCase();
        row.hidden = !terms.every(function (term) { return text.includes(term); });
        if (!row.hidden) {
          visibleYears.add($("time", row).dateTime.slice(0, 4));
          count++;
        }
      });
      years.forEach(function (year) { year.hidden = !visibleYears.has(year.textContent); });
      $("[data-archive-count]").textContent = count + (english ? (count === 1 ? " post" : " posts") : " 篇");
      $("[data-archive-empty]").hidden = count > 0;
      rememberList({archive:archiveSearch.value});
    }
    archiveSearch.addEventListener("input", filterArchive);
    $("[data-archive-reset]").onclick = function () {
      archiveSearch.value = "";
      filterArchive();
      archiveSearch.focus();
    };
    window.addEventListener("pageshow", filterArchive);
    filterArchive();
  }

  var postGrid = $("[data-post-grid]");

  if (postGrid) {
    var cards = $all(".post-card", postGrid);
    var filterButtons = $all("[data-filter]");
    var searchInput = $("[data-search-input]");
    var resetButtons = $all("[data-reset-filter]");
    var resultCount = $("[data-result-count]");
    var noResults = $("[data-no-results]");
    var storedList = history.state?.listing || {};
    var activeTag = filterButtons.some(function (b) { return b.dataset.filter === storedList.tag; })
      ? storedList.tag : "all";
    var activeQuery = storedList.query || "";
    searchInput.value = activeQuery;
    var sort = $("[data-sort]");
    if (["old", "new", "long"].includes(storedList.sort)) sort.value = storedList.sort;
    var layouts = $all("[data-layout]");
    function setLayout(mode) {
      postGrid.classList.toggle("compact", mode === "list");
      layouts.forEach(function (button) {
        button.setAttribute("aria-pressed", String(button.dataset.layout === mode));
      });
    }
    layouts.forEach(function (button) {
      button.onclick = function () {
        setLayout(button.dataset.layout);
        try { localStorage.setItem("notes-view", button.dataset.layout); } catch (_) {}
      };
    });
    try { if (localStorage.getItem("notes-view") === "list") setLayout("list"); } catch (_) {}
    function reorder() {
      var ordered = cards.slice();
      if (sort.value === "old") ordered.reverse();
      if (sort.value === "long") ordered.sort(function (a,b) { return b.dataset.words - a.dataset.words; });
      ordered.forEach(function (card) { postGrid.appendChild(card); });
      syncFilters();
    }
    sort.onchange = reorder;
    window.addEventListener("pageshow", function () {
      activeQuery = searchInput.value;
      reorder();
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey && !event.target.matches("input,textarea,select,[contenteditable]")) {
        event.preventDefault();
        searchInput.focus();
      }
    });

    function syncFilters() {
      rememberList({listing:{tag:activeTag,query:activeQuery,sort:sort.value}});
      var query = activeQuery.trim().toLowerCase();
      var visible = 0;

      cards.forEach(function (card) {
        var tags = (card.getAttribute("data-tags") || "").split("|");
        var haystack = card.getAttribute("data-search") || "";
        var matchesTag = activeTag === "all" || tags.indexOf(activeTag) !== -1;
        var matchesQuery = query.split(/\s+/).every(function (word) { return haystack.includes(word); });
        card.classList.toggle("is-hidden", !(matchesTag && matchesQuery));
        if (matchesTag && matchesQuery) visible += 1;
      });

      var first = $(".post-card:not(.is-hidden)", postGrid);
      cards.forEach(function (card) { card.classList.toggle("post-card--featured", card === first); });
      filterButtons.forEach(function (button) {
        var selected = button.getAttribute("data-filter") === activeTag;
        button.classList.toggle("is-active", selected);
        button.setAttribute("aria-pressed", String(selected));
      });

      if (resultCount) {
        resultCount.textContent = visible + (english ? (visible === 1 ? " post" : " posts") : " 篇文章");
      }
      if (noResults) {
        noResults.hidden = visible !== 0 || cards.length === 0;
      }
      resetButtons.forEach(function (button) {
        button.hidden = activeTag === "all" && !query;
      });
    }

    filterButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        activeTag = button.getAttribute("data-filter") || "all";
        syncFilters();
      });
    });

    if (searchInput) {
      var searchTimer;
      searchInput.addEventListener("input", function () {
        window.clearTimeout(searchTimer);
        activeQuery = searchInput.value;
        searchTimer = window.setTimeout(syncFilters, 90);
      });
      searchInput.addEventListener("search", function () {
        activeQuery = searchInput.value;
        syncFilters();
      });
    }

    resetButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        activeTag = "all";
        activeQuery = "";
        if (searchInput) searchInput.value = "";
        syncFilters();
      });
    });

    syncFilters();
  }

  /* ---------------------------------------------------------------------
     Code copy buttons
     --------------------------------------------------------------------- */

  var copyIcon =
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><rect x="8" y="8" width="10" height="11" rx="1.5" stroke="currentColor" stroke-width="1.5"/><path d="M15 8V5.8c0-.9-.7-1.6-1.6-1.6H6.6C5.7 4.2 5 4.9 5 5.8v9.1c0 .9.7 1.6 1.6 1.6H8" stroke="currentColor" stroke-width="1.5"/></svg>';
  var checkIcon =
    '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m5 12.5 4.2 4L19 6.8" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  function fallbackCopy(text) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    var copied = false;
    try {
      copied = document.execCommand("copy");
    } catch (error) {
      copied = false;
    }
    document.body.removeChild(area);
    return copied;
  }

  $all(".prose pre").forEach(function (pre) {
    var code = pre.querySelector("code");
    if (!code) return;

    var language = "";
    var languageClass = Array.prototype.find.call(code.classList, function (name) {
      return name.indexOf("language-") === 0;
    });
    if (languageClass) language = languageClass.replace("language-", "");

    if (language) {
      var badge = document.createElement("span");
      badge.className = "code-language";
      badge.textContent = language;
      pre.appendChild(badge);
    }

    var button = document.createElement("button");
    button.type = "button";
    button.className = "code-copy";
    button.innerHTML = copyIcon + (english ? "<span>Copy</span>" : "<span>复制</span>");
    button.setAttribute("aria-label", (english ? "Copy code" : "复制代码"));
    pre.appendChild(button);

    var resetTimer;
    button.addEventListener("click", function () {
      var text = code.textContent || "";
      function showCopied(success) {
        button.classList.toggle("is-copied", success);
        button.innerHTML = (success ? checkIcon : copyIcon) + "<span>" + (success ? (english ? "Copied" : "已复制") : (english ? "Copy failed" : "复制失败")) + "</span>";
        window.clearTimeout(resetTimer);
        resetTimer = window.setTimeout(function () {
          button.classList.remove("is-copied");
          button.innerHTML = copyIcon + (english ? "<span>Copy</span>" : "<span>复制</span>");
        }, 1800);
      }

      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(
          function () {
            showCopied(true);
          },
          function () {
            showCopied(fallbackCopy(text));
          }
        );
      } else {
        showCopied(fallbackCopy(text));
      }
    });
  });

  /* ---------------------------------------------------------------------
     Heading anchors and table-of-contents highlighting
     --------------------------------------------------------------------- */

  var prose = $(".prose");
  var headings = prose
    ? $all("h2[id], h3[id]", prose)
    : [];

  headings.forEach(function (heading) {
    var anchor = document.createElement("a");
    anchor.className = "heading-anchor";
    anchor.href = "#" + heading.id;
    anchor.setAttribute("aria-label", (english ? "Link to this section" : "链接到这一节"));
    anchor.textContent = "#";
    heading.appendChild(anchor);
  });

  var tocLinks = $all(".toc a");
  if (headings.length && tocLinks.length) {
    var activeToc = "";
    var tocTicking = false;

    function updateToc() {
      var marker = window.scrollY + window.innerHeight * 0.24;
      var current = headings[0];
      headings.forEach(function (heading) {
        var headingTop = heading.getBoundingClientRect().top + window.scrollY;
        if (headingTop + heading.offsetHeight * 0.4 <= marker) {
          current = heading;
        }
      });
      headings.forEach(function (heading) {
        var isCurrent = heading === current;
        var link = tocLinks.find(function (item) {
          return item.getAttribute("href") === "#" + heading.id;
        });
        if (!link) return;
        if (isCurrent && activeToc !== heading.id) {
          activeToc = heading.id;
          link.classList.add("is-active");
          link.setAttribute("aria-current", "location");
        } else if (!isCurrent) {
          link.classList.remove("is-active");
          link.removeAttribute("aria-current");
        }
      });
      tocTicking = false;
    }

    window.addEventListener(
      "scroll",
      function () {
        if (!tocTicking) {
          window.requestAnimationFrame(updateToc);
          tocTicking = true;
        }
      },
      { passive: true }
    );
    updateToc();
  }

  /* ---------------------------------------------------------------------
     Gentle reveal-on-scroll
     --------------------------------------------------------------------- */

  var revealItems = $all("[data-reveal]");
  if (revealItems.length && !reduceMotion && "IntersectionObserver" in window) {
    var observer = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
          }
        });
      },
      { rootMargin: "0px 0px -8% 0px", threshold: 0.06 }
    );

    revealItems.forEach(function (item) {
      item.classList.add("will-reveal");
      observer.observe(item);
    });
  }

  /* ---------------------------------------------------------------------
     Comments — Cloudflare D1 in production, local mock in Studio
     --------------------------------------------------------------------- */

  var commentsSection = $("[data-comments]");

  if (commentsSection) {
    var commentsSlug = commentsSection.getAttribute("data-slug") || "";
    var commentList = $("[data-comment-list]", commentsSection);
    var commentForm = $("[data-comment-form]", commentsSection);
    var commentCount = $("[data-comment-count]", commentsSection);
    var commentsMode = $("[data-comments-mode]", commentsSection);
    var commentStatus = $("[data-comment-status]", commentsSection);
    var commentCounter = $("[data-comment-counter]", commentsSection);
    var commentSubmit = $("[data-comment-submit]", commentsSection);
    var commentTextarea = commentForm ? commentForm.elements.content : null;
    var commentAuthor = commentForm ? commentForm.elements.author : null;
    var commentHoneypot = commentForm ? commentForm.elements.website : null;
    var commentTokensKey = "edward-comment-tokens";
    var commentAuthorKey = "edward-comment-author";
    var totalComments = 0;

    function readCommentTokens() {
      try {
        var parsed = JSON.parse(localStorage.getItem(commentTokensKey) || "{}");
        return parsed && typeof parsed === "object" ? parsed : {};
      } catch (error) {
        return {};
      }
    }

    function writeCommentTokens(tokens) {
      try {
        localStorage.setItem(commentTokensKey, JSON.stringify(tokens));
      } catch (error) {
        /* Storage can be unavailable in private browsing. */
      }
    }

    function setCommentCount(value) {
      totalComments = Math.max(0, value);
      if (commentCount) {
        commentCount.textContent = String(totalComments).padStart(2, "0");
      }
    }

    function setCommentStatus(message, kind) {
      if (!commentStatus) return;
      commentStatus.textContent = message || "";
      commentStatus.classList.toggle("is-success", kind === "success");
      commentStatus.classList.toggle("is-error", kind === "error");
    }

    function formatCommentDate(value) {
      if (!value) return "";
      var parsedDate = new Date(value);
      if (Number.isNaN(parsedDate.getTime())) return value;
      try {
        return new Intl.DateTimeFormat((english ? "en-US" : "zh-CN"), {
          year: "numeric",
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
        }).format(parsedDate);
      } catch (error) {
        return parsedDate.toLocaleString();
      }
    }

    function commentTone(author) {
      var total = 0;
      Array.from(author || "?").forEach(function (character) {
        total += character.codePointAt(0) || 0;
      });
      return (total % 3) + 1;
    }

    function makeCommentElement(comment, canDelete) {
      var article = document.createElement("article");
      article.className = "comment-item";
      article.setAttribute("data-comment-id", String(comment.id));

      var avatar = document.createElement("span");
      avatar.className = "comment-avatar tone-" + commentTone(comment.author);
      avatar.setAttribute("aria-hidden", "true");
      avatar.textContent = Array.from(comment.author || "?")[0] || "?";

      var body = document.createElement("div");
      body.className = "comment-body";

      var top = document.createElement("header");
      top.className = "comment-top";
      var name = document.createElement("strong");
      name.textContent = comment.author || (english ? "Anonymous" : "匿名读者");
      var time = document.createElement("time");
      if (comment.created_at) time.setAttribute("datetime", comment.created_at);
      time.textContent = formatCommentDate(comment.created_at);
      top.appendChild(name);
      top.appendChild(time);

      var text = document.createElement("p");
      text.className = "comment-text";
      text.textContent = comment.content || "";

      body.appendChild(top);
      body.appendChild(text);

      if (canDelete) {
        var remove = document.createElement("button");
        remove.type = "button";
        remove.className = "comment-delete";
        remove.textContent = (english ? "Delete comment" : "删除这条留言");
        remove.addEventListener("click", function () {
          deleteComment(comment.id, article, remove);
        });
        body.appendChild(remove);
      }

      article.appendChild(avatar);
      article.appendChild(body);
      return article;
    }

    function renderEmptyComments() {
      if (!commentList) return;
      var empty = document.createElement("div");
      empty.className = "comment-empty";
      empty.textContent = (english ? "No comments yet. Be the first to write one." : "还没有留言。你可以成为第一个在这里留下回声的人。");
      commentList.replaceChildren(empty);
    }

    function renderCommentError(message) {
      if (!commentList) return;
      var box = document.createElement("div");
      box.className = "comment-error";
      var text = document.createElement("span");
      text.textContent =
        message ||
        (english ? "Comments could not be loaded." : "留言暂时没有加载出来。请确认站点已部署 Cloudflare Pages，并已绑定 D1。");
      var retry = document.createElement("button");
      retry.type = "button";
      retry.className = "comment-retry";
      retry.textContent = (english ? "Try again" : "重试");
      retry.addEventListener("click", loadComments);
      box.appendChild(text);
      box.appendChild(retry);
      commentList.replaceChildren(box);
    }

    async function requestCommentApi(url, options) {
      var settings = options || {};
      settings.cache = "no-store";
      settings.headers = Object.assign(
        { Accept: "application/json" },
        settings.headers || {}
      );
      var response = await fetch(url, settings);
      var data = null;
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
      if (!response.ok) {
        var apiError = new Error(
          (!english && data && (data.error || data.message)) ||
            (english ? "Request failed (HTTP " : "请求失败（HTTP ") + response.status + (english ? ")" : "）")
        );
        apiError.status = response.status;
        apiError.detail = data && data.detail;
        throw apiError;
      }
      return data || {};
    }

    async function loadComments() {
      if (!commentList) return;
      if (!commentsSlug) {
        renderCommentError((english ? "This post is missing its identifier." : "这篇文章缺少 slug，暂时无法加载留言。"));
        return;
      }
      commentList.setAttribute("aria-busy", "true");
      commentList.innerHTML =
        '<div class="comment-loading"><span></span>' + (english ? 'Loading comments…' : '正在翻找留言…') + '</div>';
      try {
        var data = await requestCommentApi(
          "/api/comments?slug=" + encodeURIComponent(commentsSlug)
        );
        var comments = Array.isArray(data.comments) ? data.comments : [];
        var tokens = readCommentTokens();
        commentList.replaceChildren();
        setCommentCount(
          typeof data.count === "number" ? data.count : comments.length
        );

        if (commentsMode) {
          commentsMode.classList.toggle("is-local", data.mode === "local");
          commentsMode.textContent =
            data.mode === "local"
              ? (english ? "Local preview · Comments stay on this computer." : "本地模拟模式 · 留言只保存在这台电脑上。")
              : (english ? "Comments are stored in Cloudflare D1." : "评论保存在 Cloudflare D1 数据库。");
        }

        if (comments.length === 0) {
          renderEmptyComments();
        } else {
          comments.forEach(function (comment) {
            var canDelete = Boolean(comment.id && tokens[String(comment.id)]);
            commentList.appendChild(makeCommentElement(comment, canDelete));
          });
        }
        commentList.setAttribute("aria-busy", "false");
      } catch (error) {
        commentList.setAttribute("aria-busy", "false");
        setCommentCount(0);
        renderCommentError(
          error && error.status === 503
            ? (english ? "The comments database is not connected." : "评论数据库还没有连接。请在 Cloudflare Pages 中绑定 D1，并执行 schema.sql。")
            : (english ? "Comments are unavailable. Try again later." : "留言暂时没有加载出来。请通过 Cloudflare Pages 或 Local Studio 访问这个页面。")
        );
      }
    }

    async function deleteComment(id, article, button) {
      var tokens = readCommentTokens();
      var token = tokens[String(id)];
      if (!token) return;
      if (!window.confirm((english ? "Delete this comment permanently?" : "确定删除这条留言吗？删除后无法恢复。"))) return;

      button.disabled = true;
      setCommentStatus((english ? "Deleting…" : "正在删除…"), "");
      try {
        await requestCommentApi("/api/comments", {
          method: "DELETE",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: id, token: token }),
        });
        delete tokens[String(id)];
        writeCommentTokens(tokens);
        article.classList.add("is-removing");
        window.setTimeout(function () {
          article.remove();
          setCommentCount(totalComments - 1);
          if (!totalComments) renderEmptyComments();
        }, 300);
        setCommentStatus((english ? "Comment deleted." : "留言已删除。"), "success");
      } catch (error) {
        button.disabled = false;
        setCommentStatus(
          (error && error.message) || (english ? "Unable to delete this comment. Try again later." : "删除失败，请稍后再试。"),
          "error"
        );
      }
    }

    if (commentTextarea && commentCounter) {
      var updateCommentCounter = function () {
        commentCounter.textContent = commentTextarea.value.length + " / 2000";
      };
      commentTextarea.addEventListener("input", updateCommentCounter);
      updateCommentCounter();
    }

    if (commentAuthor) {
      try {
        commentAuthor.value = localStorage.getItem(commentAuthorKey) || "";
      } catch (error) {
        /* Ignore unavailable storage. */
      }
    }

    if (commentForm) {
      commentForm.addEventListener("submit", async function (event) {
        event.preventDefault();
        if (!commentForm.reportValidity()) return;
        var author = (commentAuthor.value || "").trim();
        var content = (commentTextarea.value || "").trim();
        if (!author || !content) {
          setCommentStatus((english ? "Enter both a name and a comment." : "名字和留言内容都不能为空。"), "error");
          return;
        }
        if (commentHoneypot && commentHoneypot.value) {
          setCommentStatus((english ? "Comment received." : "留言已收到。"), "success");
          commentForm.reset();
          return;
        }

        setCommentStatus((english ? "Posting…" : "正在发表…"), "");
        commentSubmit.disabled = true;
        try {
          var data = await requestCommentApi("/api/comments", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              slug: commentsSlug,
              author: author,
              content: content,
            }),
          });

          if (data.comment) {
            var tokens = readCommentTokens();
            if (data.deleteToken) {
              tokens[String(data.comment.id)] = data.deleteToken;
              writeCommentTokens(tokens);
            }
            var empty = commentList.querySelector(".comment-empty");
            if (empty) empty.remove();
            var errorBox = commentList.querySelector(".comment-error");
            if (errorBox) errorBox.remove();
            commentList.appendChild(
              makeCommentElement(data.comment, Boolean(data.deleteToken))
            );
            setCommentCount(totalComments + 1);
          }
          try {
            localStorage.setItem(commentAuthorKey, author);
          } catch (error) {
            /* Ignore unavailable storage. */
          }
          commentTextarea.value = "";
          if (commentCounter) commentCounter.textContent = "0 / 2000";
          setCommentStatus((english ? "Thanks for your comment." : "留言已发表，谢谢你的回声。"), "success");
        } catch (error) {
          var message = (error && error.message) || (english ? "Unable to post. Please try again." : "发表失败，请稍后再试。");
          if (error && error.status === 429) {
            message = (english ? "Please wait a minute before posting again." : "留言太频繁了，请稍后再试。");
          } else if (error && error.detail) {
            message += " " + error.detail;
          }
          setCommentStatus(message, "error");
        } finally {
          commentSubmit.disabled = false;
        }
      });
    }

    if (commentTextarea && commentForm) {
      commentTextarea.addEventListener("keydown", function (event) {
        if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
          event.preventDefault();
          if (commentForm.requestSubmit) {
            commentForm.requestSubmit();
          } else {
            commentForm.dispatchEvent(
              new Event("submit", { cancelable: true, bubbles: true })
            );
          }
        }
      });
    }

    loadComments();
  }
})();
