/* Edward's Notes — native interactions. No dependencies. */
/* 双语文案统一放在 static/i18n.js（window.JournalI18n），须在本文件之前加载。 */
/* 万一字典缺失，退化为直接返回键名，避免整站脚本在这里中断。 */
var i18n = window.JournalI18n || { dict: {}, t: function (key) { return key; }, lang: function () { return "zh"; } };
(function () {
  "use strict";

  var root = document.documentElement;

  var answers = Array.from(document.querySelectorAll(".prose details.solution"));
  if (answers.length > 1) {
    var toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "solution-toggle";
    function syncAnswers() {
      var open = answers.every(function (item) { return item.open; });
      toggle.textContent = root.lang === "en" ? (open ? "Hide all solutions" : "Show all solutions") :
        (open ? "收起全部解答" : "展开全部解答");
    }
    toggle.onclick = function () {
      var show = answers.some(function (item) { return !item.open; });
      answers.forEach(function (item) { item.open = show; });
      syncAnswers();
    };
    answers.forEach(function (item) { item.addEventListener("toggle", syncAnswers); });
    answers[0].closest(".prose").prepend(toggle);
    syncAnswers();
  }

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
  var english = i18n.lang() === "en";
  const backLink = document.querySelector("[data-error-back]");
  if (backLink && document.referrer && history.length > 1) {
    const previous = new URL(document.referrer);
    if (previous.origin === location.origin && previous.pathname !== location.pathname) {
      backLink.hidden = false;
      backLink.onclick = () => history.back();
    }
  }
  var switcher = document.querySelector(".lang-switch");
  if (switcher) {
    function updateLanguageLink() {
      if (document.body.classList.contains("page-error")) return;
      switcher.hash = ["#writing", "#about", "#comments", "#bookshelf", "#archive", "#study"].includes(location.hash) ? location.hash : "";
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
        theme === "dark" ? i18n.t("theme.switchToLight") : i18n.t("theme.switchToDark")
      );
      button.setAttribute("title", theme === "dark" ? i18n.t("theme.light") : i18n.t("theme.dark"));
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
      navToggle.setAttribute("aria-label", i18n.t("menu.open"));
    }
  }

  if (navToggle && header) {
    navToggle.addEventListener("click", function () {
      var open = !header.classList.contains("nav-open");
      header.classList.toggle("nav-open", open);
      body.classList.toggle("nav-open", open);
      navToggle.setAttribute("aria-expanded", String(open));
      navToggle.setAttribute("aria-label", open ? i18n.t("menu.close") : i18n.t("menu.open"));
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
     Site-wide public search
     --------------------------------------------------------------------- */

  var searchTriggers = $all("[data-search-open]");
  var siteSearch = $("[data-site-search]");
  (function initSiteSearch() {
    if (searchTriggers.length && siteSearch && typeof siteSearch.showModal === "function") {
    var searchInput = $("[data-search-global-input]", siteSearch);
    var searchResults = $("[data-search-results]", siteSearch);
    var searchStatus = $("[data-search-status]", siteSearch);
    var searchClose = $("[data-search-close]", siteSearch);
    var searchLabel = $("[data-search-label]", siteSearch);
    var searchTitle = $("[data-search-title]", siteSearch);
    var searchHint = $("[data-search-hint]", siteSearch);
    var searchState = "idle";
    var searchPromise = null;
    var searchItems = [];
    var searchLastFocus = null;
    var searchTimer = null;
    var groupOrder = ["post", "work", "topic", "series", "tag", "section"];
    var groupLabels = {
      post: "globalSearch.groupPost", work: "globalSearch.groupWork",
      topic: "globalSearch.groupTopic", series: "globalSearch.groupSeries",
      tag: "globalSearch.groupTag", section: "globalSearch.groupSection"
    };

    function setSearchCopy() {
      searchTriggers.forEach(function (trigger) {
        trigger.setAttribute("aria-label", i18n.t("globalSearch.open"));
        trigger.setAttribute("title", i18n.t("globalSearch.open"));
      });
      searchTitle.textContent = i18n.t("globalSearch.title");
      searchLabel.textContent = i18n.t("globalSearch.label");
      searchInput.placeholder = i18n.t("globalSearch.placeholder");
      $("[data-search-close-label]", siteSearch).textContent = i18n.t("globalSearch.close");
      searchClose.setAttribute("aria-label", i18n.t("globalSearch.close"));
      searchHint.textContent = i18n.t("globalSearch.hint");
    }

    function searchTerms(value) {
      return String(value || "").trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    }

    function makeNode(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined) node.textContent = text;
      return node;
    }

    function appendHighlighted(parent, value, terms) {
      var text = String(value || "");
      var safe = terms.map(function (term) {
        return term.replace(/[.*+?^$()|[\]\\]/g, "\\$&");
      }).filter(Boolean);
      if (!safe.length) { parent.textContent = text; return; }
      text.split(new RegExp("(" + safe.join("|") + ")", "ig")).forEach(function (piece, index) {
        if (!piece) return;
        if (index % 2) parent.appendChild(makeNode("mark", "", piece));
        else parent.appendChild(document.createTextNode(piece));
      });
    }

    function searchSnippet(item, terms) {
      var summary = String(item.summary || "").trim();
      var lowerSummary = summary.toLocaleLowerCase();
      if (summary && terms.some(function (term) { return lowerSummary.includes(term); })) return summary;
      var text = String(item.search || "");
      var lower = text.toLocaleLowerCase();
      var hit = terms.map(function (term) { return lower.indexOf(term); }).find(function (index) { return index >= 0; });
      if (typeof hit !== "number") return summary;
      var start = Math.max(0, hit - 46);
      var end = Math.min(text.length, hit + 130);
      return (start ? "…" : "") + text.slice(start, end) + (end < text.length ? "…" : "");
    }

    function scoreSearchItem(item, terms) {
      var haystack = String(item.search || "").toLocaleLowerCase();
      if (!terms.every(function (term) { return haystack.includes(term); })) return -1;
      var title = String(item.title || "").toLocaleLowerCase();
      var summary = String(item.summary || "").toLocaleLowerCase();
      var score = 0;
      terms.forEach(function (term) {
        if (title === term) score += 100;
        else if (title.startsWith(term)) score += 70;
        else if (title.includes(term)) score += 48;
        if (summary.includes(term)) score += 16;
        score += Math.min(12, (haystack.split(term).length - 1) * 2);
      });
      if (item.type === "work") score += 4;
      if (item.type === "topic" || item.type === "series") score += 3;
      return score;
    }
    function renderSearchResults() {
      var terms = searchTerms(searchInput.value);
      searchResults.replaceChildren();
      if (!terms.length) {
        searchStatus.textContent = i18n.t("globalSearch.initial");
        return;
      }
      if (searchState !== "ready") {
        searchStatus.textContent = i18n.t(searchState === "error" ? "globalSearch.error" : "globalSearch.loading");
        return;
      }
      var matches = searchItems.map(function (item) {
        return { item: item, score: scoreSearchItem(item, terms) };
      }).filter(function (entry) { return entry.score >= 0; }).sort(function (a, b) {
        return b.score - a.score || String(a.item.title).localeCompare(String(b.item.title));
      });
      searchStatus.textContent = matches.length + i18n.t(matches.length === 1 ? "globalSearch.resultOne" : "globalSearch.resultMany");
      if (!matches.length) {
        searchResults.appendChild(makeNode("p", "site-search-empty", i18n.t("globalSearch.noResults")));
        return;
      }
      groupOrder.forEach(function (type) {
        var all = matches.filter(function (entry) { return entry.item.type === type; });
        if (!all.length) return;
        var section = makeNode("section", "site-search-group");
        section.dataset.searchGroup = type;
        var heading = makeNode("h3", "", i18n.t(groupLabels[type]));
        heading.appendChild(makeNode("span", "", String(all.length)));
        section.appendChild(heading);
        var list = makeNode("ol");
        all.slice(0, 6).forEach(function (entry) {
          var item = entry.item;
          var li = makeNode("li");
          var link = makeNode("a", "site-search-result");
          link.href = item.url;
          link.appendChild(makeNode("span", "site-search-result-meta", item.meta || i18n.t(groupLabels[type])));
          var title = makeNode("strong");
          appendHighlighted(title, item.title, terms);
          link.appendChild(title);
          var snippet = makeNode("p");
          appendHighlighted(snippet, searchSnippet(item, terms), terms);
          link.appendChild(snippet);
          li.appendChild(link);
          list.appendChild(li);
        });
        section.appendChild(list);
        searchResults.appendChild(section);
      });
    }

    function loadSearchIndex() {
      if (searchState === "ready" || searchState === "loading") return searchPromise || Promise.resolve();
      searchState = "loading";
      renderSearchResults();
      searchPromise = fetch(siteSearch.dataset.searchIndex, {
        credentials: "same-origin", headers: { Accept: "application/json" }
      }).then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      }).then(function (payload) {
        searchItems = Array.isArray(payload && payload.items) ? payload.items : [];
        searchState = "ready";
        renderSearchResults();
        return searchItems;
      }).catch(function () {
        searchState = "error";
        renderSearchResults();
        return [];
      });
      return searchPromise;
    }

    function openSiteSearch(event) {
      if (event) event.preventDefault();
      closeNavigation();
      searchLastFocus = document.activeElement;
      setSearchCopy();
      if (!siteSearch.open) siteSearch.showModal();
      body.classList.add("search-open");
      try {
        var query = new URLSearchParams(location.search).get("q");
        if (query && !searchInput.value) searchInput.value = query;
      } catch (_) {}
      loadSearchIndex();
      window.setTimeout(function () { searchInput.focus(); searchInput.select(); }, 0);
    }
    setSearchCopy();
    searchTriggers.forEach(function (trigger) { trigger.addEventListener("click", openSiteSearch); });
    searchClose.addEventListener("click", function () { siteSearch.close(); });
    siteSearch.addEventListener("close", function () {
      body.classList.remove("search-open");
      window.clearTimeout(searchTimer);
      if (searchLastFocus && typeof searchLastFocus.focus === "function") searchLastFocus.focus();
    });
    siteSearch.addEventListener("click", function (event) {
      if (event.target === siteSearch) siteSearch.close();
    });
    searchResults.addEventListener("click", function (event) {
      if (event.target.closest("a[href]")) siteSearch.close();
    });
    searchInput.addEventListener("input", function () {
      window.clearTimeout(searchTimer);
      searchTimer = window.setTimeout(renderSearchResults, 80);
    });
    searchInput.addEventListener("search", renderSearchResults);
    document.addEventListener("keydown", function (event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLocaleLowerCase() === "k") {
        event.preventDefault();
        if (!siteSearch.open) openSiteSearch(event);
        else { searchInput.focus(); searchInput.select(); }
      }
    });
  }
  })();
  /* ---------------------------------------------------------------------
     Scroll UI: header state, reading progress, back to top
     --------------------------------------------------------------------- */

  var article = $("[data-article]");
  var prose = $(".prose");
  var updateReader = null;
  var progress = $("[data-reading-progress] span");
  var toTop = $("[data-to-top]");
  var ticking = false;

  function updateScrollUI() {
    var scrollY = window.scrollY || window.pageYOffset;
    if (header) header.classList.toggle("is-scrolled", scrollY > 14);
    if (toTop) toTop.classList.toggle("is-visible", scrollY > 720);

    if (prose && progress) {
      var rect = prose.getBoundingClientRect();
      var inset = header ? header.offsetHeight + 16 : 80;
      var total = Math.max(1, rect.height - window.innerHeight + inset + 40);
      var ratio = clamp((inset - rect.top) / total, 0, 1);
      if (updateReader) updateReader(ratio, rect, inset);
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
    const month=$("[data-month]");
    const section=$("[data-archive-section]");
    section.hidden=false;
    section.onchange=filterArchive;
    month.hidden=false;
    for(const value of new Set(rows.map(row=>$("time",row).dateTime.slice(0,7)))) month.add(new Option(value,value));
    month.onchange=filterArchive;
    archiveSearch.hidden = false;
    const params=new URLSearchParams(location.search);
    archiveSearch.value=params.get("q") ?? history.state?.archive ?? "";
    const requested=params.get("month") ?? history.state?.month ?? "";
    const collection=params.get("section") ?? history.state?.section ?? "";
    if(Array.from(section.options).some(option=>option.value===collection))section.value=collection;
    if(Array.from(month.options).some(option=>option.value===requested))month.value=requested;
    function filterArchive() {
      var terms = archiveSearch.value.trim().toLowerCase().split(/\s+/);
      var visibleYears = new Set();
      var count = 0;
      rows.forEach(function (row) {
        var text = row.dataset.terms.toLowerCase();
        row.hidden = (section.value!=="" && section.value!==row.dataset.section) ||
          !$("time",row).dateTime.startsWith(month.value) || !terms.every(function (term) { return text.includes(term); });
        if (!row.hidden) {
          visibleYears.add($("time", row).dateTime.slice(0, 4));
          count++;
        }
      });
      years.forEach(function (year) { year.hidden = !visibleYears.has(year.textContent); });
      $("[data-archive-count]").textContent = count + (count === 1 ? i18n.t("archive.countOne") : i18n.t("archive.countMany"));
      $("[data-archive-empty]").hidden = count > 0;
      const url=new URL(location.href);
      const q=archiveSearch.value.trim();
      if(q)url.searchParams.set("q",q);else url.searchParams.delete("q");
      if(month.value)url.searchParams.set("month",month.value);else url.searchParams.delete("month");
      if(section.value)url.searchParams.set("section",section.value);else url.searchParams.delete("section");
      if(q||month.value||section.value)url.hash="archive";
      try {
        history.replaceState({...history.state,archive:archiveSearch.value,month:month.value,section:section.value},"",url);
      } catch (_) {}
      if(switcher){
        const pair=new URLSearchParams();
        if(q)pair.set("q",q);
        if(month.value)pair.set("month",month.value);
        if(section.value)pair.set("section",section.value);
        switcher.search=pair.toString();
        switcher.hash=url.hash;
      }
    }
    archiveSearch.addEventListener("input", filterArchive);
    $("[data-archive-reset]").onclick = function () {
      section.value="";month.value="";archiveSearch.value = "";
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
    // 搜索关键词同时写进 ?q=：刷新页面、把链接发给别人，都能还原同一批筛选结果。
    function readQueryFromUrl() {
      try {
        var raw = new URLSearchParams(location.search).get("q");
        return raw === null ? null : raw.trim();
      } catch (_) {
        return null;
      }
    }
    function writeQueryToUrl(value) {
      if (!window.history || !history.replaceState) return;
      var query = String(value || "").trim();
      var raw = null;
      try { raw = new URLSearchParams(location.search).get("q"); } catch (_) { return; }
      if (raw === query || (raw === null && !query)) return;
      try {
        var url = new URL(location.href);
        if (query) url.searchParams.set("q", query);
        else url.searchParams.delete("q");
        // replaceState 不产生历史记录，浏览器返回行为保持不变。
        history.replaceState(history.state, "", url.pathname + url.search + url.hash);
      } catch (_) {}
    }
    // 输入停下约 250ms 再写地址栏，避免每个按键都替换一次 URL。
    var urlWriteTimer;
    function syncQueryToUrl(value, immediate) {
      syncSearchLanguage(value);
      window.clearTimeout(urlWriteTimer);
      if (immediate) { writeQueryToUrl(value); return; }
      urlWriteTimer = window.setTimeout(function () { writeQueryToUrl(value); }, 250);
    }
    function syncSearchLanguage(value) {
      if(!switcher)return;
      const q=value.trim();
      switcher.search=q?new URLSearchParams({q}).toString():"";
      if(q)switcher.hash="writing";
    }
    var urlQuery = readQueryFromUrl();
    var activeQuery = urlQuery !== null ? urlQuery : (storedList.query || "");
    syncSearchLanguage(activeQuery);
    var indexState = "idle";
    function loadSearchText() {
      if (indexState !== "idle" || !postGrid.dataset.indexSrc) return;
      indexState = "loading";
      var script = document.createElement("script");
      script.src = postGrid.dataset.indexSrc;
      script.onload = function () {
        indexState = window.journalText ? "ready" : "error";
        syncFilters();
      };
      script.onerror = function () { indexState = "error"; syncFilters(); };
      document.head.appendChild(script);
    }
    const fav=document.createElement("button");
    fav.className="fav-filter";
    fav.type="button";
    let onlySaved=false;
    const translatedToggle=$("[data-translated-only]");
    let onlyTranslated=false;
    if(translatedToggle) translatedToggle.addEventListener("change",()=>{onlyTranslated=translatedToggle.checked;syncFilters();});
    function showFav(){
      const total=cards.filter(c=>recall("saved:"+c.dataset.slug)).length;
      fav.textContent=(onlySaved?"★ ":"☆ ")+i18n.t("listing.favSaved")+total;
      fav.setAttribute("aria-pressed",String(onlySaved));
    }
    fav.onclick=()=>{onlySaved=!onlySaved;syncFilters();};
    $(".display-options").prepend(fav);
    window.addEventListener("pageshow",()=>syncFilters());
    window.addEventListener("storage",()=>syncFilters());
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
      ordered.sort((a,b) => Number(b.dataset.pinned) - Number(a.dataset.pinned));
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
      showFav();
      var query = activeQuery.trim().toLowerCase();
      if (query) loadSearchText();
      var words = query.split(/\s+/);
      var visible = 0;

      cards.forEach(function (card) {
        var tags = (card.getAttribute("data-tags") || "").split("|");
        var haystack = card.getAttribute("data-search") || "";
        var matchesTag = (!onlySaved || recall("saved:"+card.dataset.slug)) && (activeTag === "all" || tags.indexOf(activeTag) !== -1);
        var matchesTranslation = !onlyTranslated || card.dataset.translated === "true";
        var text = window.journalText?.[card.dataset.slug];
        var matchesQuery = words.every(function (word) {
          return haystack.includes(word) || (typeof text === "string" && text.toLowerCase().includes(word));
        });
        const excerpt=$(".card-excerpt",card);
        if(excerpt){
          excerpt.dataset.original ??= excerpt.textContent;
          excerpt.textContent=excerpt.dataset.original;
          if(query && matchesQuery && typeof text==="string"){
            const hit=words.find(w=>text.toLowerCase().includes(w));
            const source=hit?text:excerpt.dataset.original;
            const pos=Math.max(0,source.toLowerCase().indexOf(hit||words[0]));
            const part=(pos>36?"…":"")+source.slice(Math.max(0,pos-36),pos+90)+(source.length>pos+90?"…":"");
            excerpt.replaceChildren();
            const escaped=words.slice(0,12).map(w=>w.replace(/[.*+?^$()|[\]\\]/g,"\\$&"));
            part.split(new RegExp("("+escaped.join("|")+")","ig")).forEach((piece,i)=>{
              if(i%2){const mark=document.createElement("mark");mark.textContent=piece;excerpt.append(mark);}
              else excerpt.append(piece);
            });
          }
        }
        card.classList.toggle("is-hidden", !(matchesTag && matchesQuery && matchesTranslation));
        if (matchesTag && matchesQuery && matchesTranslation) visible += 1;
      });

      var first = $(".post-card:not(.is-hidden):not([data-demo=true])", postGrid);
      var latest = $(".card-latest", postGrid);
      if (latest) latest.hidden = sort.value !== "new";
      cards.forEach(function (card) { card.classList.toggle("post-card--featured", card === first); });
      filterButtons.forEach(function (button) {
        var selected = button.getAttribute("data-filter") === activeTag;
        button.classList.toggle("is-active", selected);
        button.setAttribute("aria-pressed", String(selected));
      });

      if (resultCount) {
        resultCount.textContent = visible + (visible === 1 ? i18n.t("search.countOne") : i18n.t("search.countMany"));
      }
      if (query && indexState === "loading") resultCount.textContent = i18n.t("search.searching");
      if (query && indexState === "error") resultCount.textContent += i18n.t("search.fullTextUnavailable");
      if (noResults) {
        noResults.hidden = visible !== 0 || cards.length === 0 || indexState === "loading";
      }
      resetButtons.forEach(function (button) {
        button.hidden = activeTag === "all" && !query && !onlySaved && !onlyTranslated;
      });
    }

    filterButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        activeTag = button.getAttribute("data-filter") || "all";
        syncFilters();
      });
    });

    if (searchInput) {
      searchInput.addEventListener("focus", function () {
        if (indexState === "error") indexState = "idle";
        loadSearchText();
      });
      var searchTimer;
      searchInput.addEventListener("input", function () {
        window.clearTimeout(searchTimer);
        activeQuery = searchInput.value;
        syncQueryToUrl(activeQuery);
        searchTimer = window.setTimeout(syncFilters, 90);
      });
      searchInput.addEventListener("search", function () {
        activeQuery = searchInput.value;
        syncQueryToUrl(activeQuery, true);
        syncFilters();
      });
    }

    resetButtons.forEach(function (button) {
      button.addEventListener("click", function () {
        activeTag = "all";
        activeQuery = "";
        onlySaved=false;
        onlyTranslated=false;
        if (translatedToggle) translatedToggle.checked = false;
        if (searchInput) searchInput.value = "";
        syncQueryToUrl("", true);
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
    button.innerHTML = copyIcon + "<span>" + i18n.t("code.copy") + "</span>";
    button.setAttribute("aria-label", i18n.t("code.copyLabel"));
    pre.appendChild(button);

    var resetTimer;
    button.addEventListener("click", function () {
      var text = code.textContent || "";
      function showCopied(success) {
        button.classList.toggle("is-copied", success);
        button.innerHTML = (success ? checkIcon : copyIcon) + "<span>" + (success ? i18n.t("code.copied") : i18n.t("code.copyFailed")) + "</span>";
        window.clearTimeout(resetTimer);
        resetTimer = window.setTimeout(function () {
          button.classList.remove("is-copied");
          button.innerHTML = copyIcon + "<span>" + i18n.t("code.copy") + "</span>";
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

  var headings = prose
    ? $all("h2[id], h3[id]", prose)
    : [];

  headings.forEach(function (heading) {
    var anchor = document.createElement("a");
    anchor.className = "heading-anchor";
    anchor.href = "#" + heading.id;
    anchor.setAttribute("aria-label", i18n.t("heading.link"));
    anchor.textContent = "#";
    heading.appendChild(anchor);
    // 点击锚点时顺手把这一节的完整地址复制下来；剪贴板不可用就只做默认的锚点跳转。
    var anchorTimer;
    anchor.addEventListener("click", function () {
      if (!navigator.clipboard || !navigator.clipboard.writeText) return;
      navigator.clipboard.writeText(anchor.href).then(
        function () {
          anchor.classList.add("is-copied");
          anchor.setAttribute("aria-label", i18n.t("heading.copied"));
          anchor.textContent = "✓";
          window.clearTimeout(anchorTimer);
          anchorTimer = window.setTimeout(function () {
            anchor.classList.remove("is-copied");
            anchor.setAttribute("aria-label", i18n.t("heading.link"));
            anchor.textContent = "#";
          }, 1600);
        },
        function () { /* 复制失败时静默保留跳转 */ }
      );
    });
  });

  // Positions and display preferences stay in this browser.
  function recall(key) {
    try { return JSON.parse(localStorage.getItem(key)); } catch (_) { return null; }
  }
  function storeLocal(key, value) {
    try {
      if (value === null) localStorage.removeItem(key);
      else localStorage.setItem(key, JSON.stringify(value));
    } catch (_) { /* Reading works without storage. */ }
  }
  function positionKey(slug, lang) { return "notes-position:" + slug + ":" + lang; }

  const shuffle = $("[data-shuffle]");
  if (shuffle) shuffle.onclick = () => {
    const cards = $all("a.post-card");
    if(cards.length) location.href=cards[Math.floor(Math.random()*cards.length)].href;
  };
  const shelf = $("#bookshelf");
  if (shelf) {
    function refreshShelf(){
      const list=$("[data-saved-list]",shelf);
      list.replaceChildren();
      // 书架独立页没有首页文章卡片，改读页面里的隐藏目录。
      const cards=$all("a.post-card").length?$all("a.post-card"):$all("[data-shelf-catalog] a");
      for(const card of cards){
        if(!recall("saved:"+card.dataset.slug))continue;
        const a=document.createElement("a");
        a.href=card.href;
        a.textContent=$(".card-title",card).textContent+" ↗";
        list.append(a);
      }
      $(".my-shelf",shelf).hidden=!list.childElementCount;
      const library=$("[data-my-notes]");
      if(library){
        library.querySelectorAll("a").forEach(a=>a.remove());
        for(const card of cards){
          const entries=recall("marginalia:"+positionKey(card.dataset.slug,card.dataset.language));
          if(!Array.isArray(entries)||!entries.length)continue;
          const link=document.createElement("a");
          link.textContent=$(".card-title",card).textContent+" · "+entries.length;
          link.href=card.href+"#notebook";library.append(link);
        }
        library.hidden=!library.querySelector("a");
      }
      for(const book of $all("[data-book]",shelf)){
        const saved=recall(positionKey(book.dataset.book,book.dataset.lang));
        const link=$("[data-book-resume]",book);
        link.hidden=recall("notes-remember")===false||!(saved?.percent>0&&saved.percent<100);
        if(!link.hidden){
          link.href=$(".folio-open",book).href+"#resume";
          link.textContent=i18n.t("shelf.continue")+saved.percent+"%";
        }
      }
    }
    refreshShelf();
    window.addEventListener("pageshow",refreshShelf);
    window.addEventListener("storage",refreshShelf);
  }
  var recent = $("[data-recent]");
  if (recent) {
    function showRecent() {
      recent.hidden = true;
      var key = recall("notes-last");
      var card = $all(".post-card").find(function (c) {
        return positionKey(c.dataset.slug, c.dataset.language) === key;
      });
      var saved = card && recall(key);
      if (recall("notes-remember") === false || !saved || !(saved.percent > 0 && saved.percent < 100)) return;
      recent.href = card.href + "#resume";
      $("[data-recent-label]").textContent = i18n.t("recent.continue");
      $("[data-recent-title]").textContent = $(".card-title", card).textContent;
      $("[data-recent-progress]").textContent = saved.percent + "%";
      recent.hidden = false;
    }
    showRecent();
    window.addEventListener("pageshow", showRecent);
    window.addEventListener("storage", showRecent);
  }

  if (prose && article && !isPreview) {
    const labels = {
      start: i18n.t("reader.start"), resume: i18n.t("reader.resume"), menu: i18n.t("reader.menu"),
      contents: i18n.t("reader.contents"), size: i18n.t("reader.size"), face: i18n.t("reader.face"),
      serif: i18n.t("reader.serif"), sans: i18n.t("reader.sans"), close: i18n.t("reader.close"),
      clear: i18n.t("reader.clear"), settings: i18n.t("reader.settings"),
      smaller: i18n.t("reader.smaller"), larger: i18n.t("reader.larger"), normal: i18n.t("reader.normal"),
      bookmark: i18n.t("reader.bookmark"), stop: i18n.t("reader.stop"), enable: i18n.t("reader.enable")
    };
    const key = positionKey(article.dataset.post, prose.lang);
    const longPost = prose.children.length>0;
    let tracking = longPost && recall("notes-remember") !== false;
    let saved = tracking ? recall(key) : null;
    const blocks = Array.from(prose.children);
    const actions = $(".reader-actions");
    const start = $("[data-start-reading]");
    const clear = $("[data-reader-clear]");
    const opener = $("[data-reader-open]");
    const toc = $(".toc-panel");
    const dock = document.createElement("button");
    dock.type = "button";
    dock.className = "reader-dock";
    dock.hidden = true;
    dock.setAttribute("aria-label", labels.menu);
    dock.innerHTML = '<svg width="17" height="17" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M1 4h2m2 0h12M1 9h2m2 0h12M1 14h2m2 0h12"/></svg><span></span><b></b>';
    const dockLabel = $("span", dock);
    const percent = $("b", dock);
    document.body.append(dock);
    const dialog = document.createElement("dialog");
    dialog.className = "reader-dialog";
    dialog.setAttribute("aria-label", labels.menu);
    dialog.innerHTML = '<header><strong></strong><button type="button" data-close>×</button></header>' +
      '<div class="reader-pref"><span></span><div><button data-smaller>A−</button><output></output><button data-larger>A+</button></div></div>' +
      '<div class="reader-pref"><span></span><div><button data-serif></button><button data-sans></button></div></div>' +
      '<div class="reader-local"><button data-default></button><button data-remember></button></div>';
    document.body.append(dialog);
    $("strong", dialog).textContent = labels.menu;
    const close = $("[data-close]",dialog);
    close.setAttribute("aria-label",labels.close);
    close.onclick = () => dialog.close();
    dialog.addEventListener("click", e => {
      if (e.target !== dialog) return;
      const r = dialog.getBoundingClientRect();
      if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) dialog.close();
    });
    const sizes = $all(".reader-pref span",dialog);
    sizes[0].textContent = labels.size;
    sizes[1].textContent = labels.face;
    const smaller = $("[data-smaller]",dialog), larger = $("[data-larger]",dialog);
    const serif = $("[data-serif]",dialog), sans = $("[data-sans]",dialog);
    const reset = $("[data-default]",dialog), remember = $("[data-remember]",dialog);
    smaller.setAttribute("aria-label",labels.smaller);
    larger.setAttribute("aria-label",labels.larger);
    serif.textContent = labels.serif;
    sans.textContent = labels.sans;
    reset.textContent = labels.normal;
    remember.hidden = !longPost;
    remember.title = labels.bookmark;
    const tocLinks = [];
    let activeHeading;
    if (toc) {
      const list = toc.cloneNode(true);
      list.className = "reader-chapters";
      $(".toc-label", list).textContent = labels.contents;
      dialog.append(list);
      $all("a",list).forEach(link => {
        link.onclick = () => dialog.close();
      });
      for (const entry of [toc,list]) {
        $all("a",entry).forEach(link => {
          const index = headings.findIndex(h => h.id === decodeURIComponent(link.hash.slice(1)));
          if (index >= 0) tocLinks.push({link,index});
        });
      }
    }
    const chapters=headings.filter(h=>h.tagName==="H2" && blocks.includes(h));
    if(Number(article.dataset.minutes)>=15 && chapters.length>1){
      article.classList.add("bound-volume");
      const end=$(".post-end",article);
      if(end){
        const shelfLink=document.createElement("a");
        shelfLink.href="../bookshelf.html";
        shelfLink.className="text-link";
        shelfLink.textContent=i18n.t("notes.shelf");
        end.append(shelfLink);
      }
    }
    const initialChapter=chapters.find(h=>"#"+encodeURIComponent(h.id)===location.hash);
    if(initialChapter)window.addEventListener("load",()=>{
      if(location.hash==="#"+encodeURIComponent(initialChapter.id))
        initialChapter.scrollIntoView({behavior:"instant"});
    },{once:true});
    const turn=document.createElement("div");
    if(chapters.length>1){
      turn.className="turn-pages";
      for(const step of [-1,1]){
        const b=document.createElement("button");
        b.type="button";
        b.textContent=step<0?i18n.t("reader.chapterPrevious"):i18n.t("reader.chapterNext");
        b.onclick=()=>{
          const h=chapters[Number(b.dataset.chapter)];
          if(!h)return;
          dialog.close();
          history.pushState(null,"","#"+encodeURIComponent(h.id));
          goTo({index:blocks.indexOf(h)},false);
          h.tabIndex=-1;
          h.focus({preventScroll:true});
        };
        turn.append(b);
      }
      $("header",dialog).after(turn);
    }
    function openMenu() {
      let currentChapter=-1;
      const threshold=(header?.offsetHeight||0)+Math.max(68,innerHeight*.22);
      chapters.forEach((h,i)=>{if(h.getBoundingClientRect().top<=threshold)currentChapter=i;});
      Array.from(turn.children).forEach((b,i)=>{
        const n=currentChapter+(i?1:-1);
        b.dataset.chapter=n;
        b.disabled=!chapters[n];
        b.title=chapters[n]?.textContent||"";
        if(i)b.textContent=currentChapter<0?i18n.t("reader.chapterFirst"):i18n.t("reader.chapterNext");
      });
      dialog.showModal();

      dialog.scrollTop=0;
    }
    dock.onclick = opener.onclick = openMenu;
    opener.textContent = toc ? labels.contents + " · Aa" : labels.menu;
    const saveKey="saved:"+article.dataset.post;
    const star=document.createElement("button");
    star.type="button";
    function reflectSaved(){
      const yes=!!recall(saveKey);
      star.textContent=yes?i18n.t("reader.saved"):i18n.t("reader.save");
      star.setAttribute("aria-pressed",String(yes));
      star.title=i18n.t("reader.saveHint");
    }
    star.onclick=()=>{storeLocal(saveKey,recall(saveKey)?null:true);reflectSaved();};
    actions.append(star);reflectSaved();
    actions.hidden = false;

    function pointAt(inset) {
      let left = 0, right = blocks.length;
      while (left < right) {
        const mid = (left + right) >> 1;
        if (blocks[mid].getBoundingClientRect().bottom <= inset) left = mid + 1;
        else right = mid;
      }
      const block = blocks[left];
      if (!block) return null;
      const r = block.getBoundingClientRect();
      return {index:left, fraction:clamp((inset - r.top) / Math.max(r.height,1),0,1)};
    }
    function goTo(point, smooth) {
      const target = blocks[point?.index] || prose;
      const r = target.getBoundingClientRect();
      const offset = (header?.offsetHeight || 0) + 16;
      const delta = (point?.fraction || 0) * r.height;
      window.scrollBy({top:r.top + delta - offset,behavior:smooth && !reduceMotion ? "smooth" : "instant"});
    }
    // Annotations are scoped to the article and its actual language, not the UI.
    const localKey="marginalia:"+key;
    const notebook=document.createElement("dialog");
    notebook.className="reader-dialog notebook";
    document.body.append(notebook);
    const button=(parent,text,fn)=>{
      const b=document.createElement("button");b.type="button";b.textContent=text;b.onclick=fn;parent.append(b);return b;
    };
    function notes(){
      const saved=recall(localKey);
      return Array.isArray(saved)?saved:[];
    }
    function persist(items){
      try{localStorage.setItem(localKey,JSON.stringify(items));return true;}
      catch{alert(i18n.t("notes.full"));return false;}
    }
    function passage(item){
      const text=b=>b?.textContent.trim().slice(0,72);
      const original=blocks[item.index];
      return text(original)===item.lead?original:blocks.find(b=>text(b)===item.lead);
    }
    function showNotes(){
      notebook.replaceChildren();
      const top=document.createElement("header"),title=document.createElement("strong");
      title.textContent=i18n.t("notes.title")+" · "+notes().length;
      notebook.append(top);top.append(title);button(top,"×",()=>notebook.close()).setAttribute("aria-label",labels.close);
      const hint=document.createElement("p");hint.textContent=i18n.t("notes.hint");notebook.append(hint);
      for(const item of notes()){
        const row=document.createElement("article"),q=document.createElement("blockquote"),p=document.createElement("p");
        q.textContent=item.quote||item.lead;p.textContent=item.comment;
        notebook.append(row);row.append(q,p);
        const block=passage(item);
        button(row,block?i18n.t("notes.goto"):i18n.t("notes.moved"),()=>{
          notebook.close();goTo({index:blocks.indexOf(block),fraction:item.fraction},false);
          block.classList.add("noted");setTimeout(()=>block.classList.remove("noted"),2000);
        }).disabled=!block;
        button(row,i18n.t("notes.edit"),()=>{
          const value=prompt(i18n.t("notes.memo"),item.comment);
          if(value!==null&&persist(notes().map(n=>n.id===item.id?{...n,comment:value.slice(0,2000)}:n)))showNotes();
        });
        button(row,i18n.t("notes.delete"),()=>{
          if(confirm(i18n.t("notes.confirm"))&&persist(notes().filter(n=>n.id!==item.id)))showNotes();
        });
      }
      if(!notebook.open)notebook.showModal();
    }
    function addNote(point,quote=""){
      if(!point||!blocks[point.index])return;
      const comment=prompt(i18n.t("notes.memo"),"");
      if(comment===null)return;
      const item={...point,id:Date.now(),lead:blocks[point.index].textContent.trim().slice(0,72),
        quote:quote.slice(0,2000),comment:comment.slice(0,2000)};
      if(persist([item,...notes()]))showNotes();
    }
    button(actions,i18n.t("notes.title"),showNotes).className="open-notes";
    if(location.hash==="#notebook")showNotes();
    const tools=document.createElement("div");tools.className="reader-local note-tools";
    dialog.querySelector("header").after(tools);
    button(tools,i18n.t("notes.place"),()=>{
      const inset=(header?.offsetHeight||0)+18;
      const point=pointAt(inset);
      dialog.close();addNote(point||{index:0,fraction:0});
    });
    button(tools,i18n.t("notes.title"),()=>{dialog.close();showNotes();});
    const clip=button(document.body,i18n.t("notes.clip"),()=>{
      const value=selectedText;clip.hidden=true;getSelection()?.removeAllRanges();
      if(value)addNote({index:value.index,fraction:0},value.quote);
    });
    clip.className="clip-note";clip.hidden=true;
    let selectedText;
    document.addEventListener("selectionchange",()=>{
      const s=getSelection();
      clip.hidden=true;
      if(!s?.rangeCount||s.isCollapsed||!prose.contains(s.anchorNode)||!prose.contains(s.focusNode))return;
      const range=s.getRangeAt(0),index=blocks.findIndex(b=>b.contains(range.startContainer));
      const quote=s.toString().trim();
      if(index<0||!quote)return;
      selectedText={index,quote};
      clip.hidden=false;
    });
    clip.onmousedown=e=>e.preventDefault();
    function peek(label,paragraph,formula){
      notebook.replaceChildren();
      const top=document.createElement("header"),h=document.createElement("strong");
      h.textContent=label;top.append(h);notebook.append(top);
      button(top,"×",()=>notebook.close()).setAttribute("aria-label",labels.close);
      if(formula)notebook.append(formula.cloneNode(true));
      const p=document.createElement("p");p.textContent=paragraph;notebook.append(p);
      if(formula)button(notebook,i18n.t("notes.copy"),async e=>{
        try{await navigator.clipboard.writeText(paragraph);e.target.textContent=i18n.t("code.copied");}
        catch{prompt(i18n.t("notes.copy"),paragraph);}
      });
      notebook.showModal();
    }
    for(const ref of prose.querySelectorAll("a.footnote-ref")){
      const foot=document.getElementById(decodeURIComponent(ref.hash.slice(1)));
      if(!foot)continue;
      const copy=foot.cloneNode(true);copy.querySelectorAll(".footnote-backref").forEach(b=>b.remove());
      ref.title=copy.textContent.trim();
      ref.onclick=e=>{
        if(e.ctrlKey||e.metaKey||e.shiftKey)return;
        e.preventDefault();peek(i18n.t("notes.foot")+" "+ref.textContent,ref.title);
        button(notebook,i18n.t("notes.goto"),()=>{notebook.close();location.hash=ref.hash;});
      };
    }
    for(const formula of prose.querySelectorAll(".formula")){
      formula.tabIndex=0;formula.setAttribute("role","button");
      formula.onclick=()=>peek(i18n.t("notes.formula"),formula.title||formula.textContent,formula);
      formula.onkeydown=e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();formula.click();}};
    }
    let prefs = recall("notes-type") || {};
    function applyType(step, face, preserve) {
      const inset = (header?.offsetHeight || 0) + 16;
      const point = preserve && prose.getBoundingClientRect().top <= inset ? pointAt(inset) : null;
      prefs = {step:clamp(Number(step)||0,-2,4), sans:!!face};
      prose.style.setProperty("--reader-step",prefs.step + "px");
      prose.classList.toggle("read-sans",prefs.sans);
      serif.setAttribute("aria-pressed", String(!prefs.sans));
      sans.setAttribute("aria-pressed", String(prefs.sans));
      $("output",dialog).textContent = Math.round(parseFloat(getComputedStyle(prose).fontSize)) + " px";
      smaller.disabled = prefs.step <= -2;
      larger.disabled = prefs.step >= 4;
      if (preserve) storeLocal("notes-type",prefs);
      if (point) goTo(point,false);
      requestScrollUpdate();
    }
    smaller.onclick = () => applyType(prefs.step-1,prefs.sans,true);
    larger.onclick = () => applyType(prefs.step+1,prefs.sans,true);
    serif.onclick = () => applyType(prefs.step,false,true);
    sans.onclick = () => applyType(prefs.step,true,true);
    const options = recall("notes-layout") || {};
    const controls = [];
    function preference(key,label,choices) {
      const row=document.createElement("div");
      row.className="reader-pref";
      const title=document.createElement("span"), group=document.createElement("div");
      title.textContent=label;
      row.append(title,group);
      $(".reader-local:not(.note-tools)",dialog).before(row);
      choices.forEach((name,index)=>{
        const b=document.createElement("button");
        b.textContent=name;
        group.append(b);
        controls.push(()=>b.setAttribute("aria-pressed",String((options[key]||0)===index)));
        b.onclick=()=>{options[key]=index;layout(true);};
      });
    }
    preference("leading",i18n.t("reader.spacing"),["1.7","1.95","2.2"]);
    preference("width",i18n.t("reader.width"),[i18n.t("reader.widthSlim"),i18n.t("reader.widthBook"),i18n.t("reader.widthWide")]);
    preference("paper",i18n.t("reader.page"),[i18n.t("reader.paperIvory"),i18n.t("reader.paperWhite"),i18n.t("reader.paperSage"),i18n.t("reader.paperDark")]);
    preference("focus",i18n.t("reader.focus"),[i18n.t("reader.focusOff"),i18n.t("reader.focusOn")]);
    // 全屏阅读：浏览器支持 Fullscreen API 时才显示；按 Esc 或再点一次退出。
    (function fullscreenRow(){
      const doc=document, rootEl=doc.documentElement;
      const supported=!!(rootEl.requestFullscreen||rootEl.webkitRequestFullscreen);
      if(!supported)return;
      const row=doc.createElement("div");row.className="reader-pref";
      const title=doc.createElement("span"),group=doc.createElement("div");
      title.textContent=i18n.t("reader.fullscreen");
      const b=doc.createElement("button");b.type="button";b.dataset.fullscreen="";
      group.append(b);row.append(title,group);
      $(".reader-local:not(.note-tools)",dialog).before(row);
      const active=()=>!!(doc.fullscreenElement||doc.webkitFullscreenElement);
      const sync=()=>{b.textContent=active()?i18n.t("reader.exitFullscreen"):i18n.t("reader.fullscreen");b.setAttribute("aria-pressed",String(active()));};
      b.onclick=()=>{
        if(active()){(doc.exitFullscreen||doc.webkitExitFullscreen||function(){}).call(doc);return;}
        const request=rootEl.requestFullscreen||rootEl.webkitRequestFullscreen;
        try{const p=request.call(rootEl);if(p&&p.catch)p.catch(()=>{});}catch(_){}
      };
      doc.addEventListener("fullscreenchange",sync);
      doc.addEventListener("webkitfullscreenchange",sync);
      sync();
    })();
    function layout(persist) {
      const inset=(header?.offsetHeight||0)+16;
      const point=persist && prose.getBoundingClientRect().top<=inset ? pointAt(inset):null;
      options.leading ??= 1;
      options.width ??= 1;
      options.paper ??= currentTheme()==="dark"?3:0;
      if(persist) setTheme(options.paper===3?"dark":"light",true);
      root.dataset.stock=String(options.paper);
      prose.style.lineHeight=[1.7,1.95,2.2][options.leading];
      article.dataset.measure=String(options.width);
      document.body.classList.toggle("quiet-reading",!!options.focus);
      controls.forEach(update=>update());
      if(persist)storeLocal("notes-layout",options);
      if(point) goTo(point,false);
      requestScrollUpdate();
    }
    if(currentTheme()==="dark") options.paper=3;
    else if(options.paper===3)options.paper=0;
    layout(false);
    themeButtons.forEach(b=>b.addEventListener("click",()=>{
      options.paper=currentTheme()==="dark"?3:0;
      layout(false);storeLocal("notes-layout",options);
    }));
    reset.onclick = () => {
      Object.assign(options,{width:1,leading:1,paper:0,focus:0});
      layout(true);applyType(0,false,true);
    };
    applyType(prefs.step,prefs.sans,false);

    function refreshStart() {
      start.textContent = saved ? labels.resume + " · " + saved.percent + "%" : labels.start + " ↓";
      clear.textContent = labels.clear;
      clear.hidden = !saved;
      remember.textContent = tracking ? labels.stop : labels.enable;
    }
    function forget() {
      saved = null;
      storeLocal(key,null);
      if (recall("notes-last") === key) storeLocal("notes-last",null);
      refreshStart();
    }
    remember.onclick = () => {
      tracking = !tracking;
      storeLocal("notes-remember",tracking);
      if (!tracking) forget();
      refreshStart();
    };
    clear.onclick = forget;
    start.onclick = () => goTo(saved,false);
    refreshStart();
    if (saved && location.hash === "#resume") {
      const resume = () => {
        goTo(saved,false);
        history.replaceState(history.state,"",location.pathname + location.search);
      };
      if (document.readyState === "complete") resume();
      else window.addEventListener("load",resume,{once:true});
    }
    let saveTimer, progressValue = 0, lastY = window.scrollY;
    function savePosition() {
      clearTimeout(saveTimer);
      if (!tracking || !progressValue) return;
      if (progressValue >= 100) { if (saved) forget(); return; }
      const point = pointAt((header?.offsetHeight || 0)+16);
      if (!point) return;
      saved = {...point,percent:progressValue};
      storeLocal(key,saved);
      storeLocal("notes-last",key);
      refreshStart();
    }
    window.addEventListener("pagehide",savePosition);
    updateReader = (ratio,rect,inset) => {
      const value = Math.floor(ratio*100);
      dock.hidden = rect.top > inset + 20 || rect.bottom < window.innerHeight * .52;
      if (Math.abs(window.scrollY - lastY) > 8) {
        dock.classList.toggle("dock-quiet", window.innerWidth <= 900 && window.scrollY > lastY);
        lastY = window.scrollY;
      }
      if (value !== progressValue) {
        progressValue = value;
        percent.textContent = value + "%";
      }
      if (!percent.textContent) percent.textContent = "0%";
      if (tracking) {
        clearTimeout(saveTimer);
        saveTimer = setTimeout(savePosition,400);
      }
      let current = 0;
      for (let i=0;i<headings.length;i++) {
        if (headings[i].getBoundingClientRect().top > inset+48) break;
        current=i;
      }
      if (current !== activeHeading) {
        activeHeading = current;
        let label = labels.settings;
        tocLinks.forEach(({link,index}) => {
          link.classList.toggle("is-active", index === current);
          if (index === current) {
            link.setAttribute("aria-current","location");
            label=link.textContent;
          } else link.removeAttribute("aria-current");
        });
        dockLabel.textContent = label;
      }
    };
    if ("ResizeObserver" in window) new ResizeObserver(requestScrollUpdate).observe(prose);
    requestScrollUpdate();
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
      name.textContent = comment.author || i18n.t("comments.anonymous");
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
      if(comment.pinned)name.prepend(i18n.t("comments.pinned"));
      if(comment.reply){
        const reply=document.createElement("blockquote");
        reply.className="author-note";
        reply.textContent=i18n.t("comments.reply")+comment.reply;
        body.append(reply);
      }

      if (canDelete) {
        var remove = document.createElement("button");
        remove.type = "button";
        remove.className = "comment-delete";
        remove.textContent = i18n.t("comments.delete");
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
      empty.textContent = i18n.t("comments.empty");
      commentList.replaceChildren(empty);
    }

    function renderCommentError(message) {
      if (!commentList) return;
      var box = document.createElement("div");
      box.className = "comment-error";
      var text = document.createElement("span");
      text.textContent =
        message ||
        i18n.t("comments.loadFailed");
      var retry = document.createElement("button");
      retry.type = "button";
      retry.className = "comment-retry";
      retry.textContent = i18n.t("comments.retry");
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
            i18n.t("comments.httpError") + response.status + i18n.t("comments.httpErrorEnd")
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
        renderCommentError(i18n.t("comments.missingSlug"));
        return;
      }
      commentList.setAttribute("aria-busy", "true");
      commentList.innerHTML =
        '<div class="comment-loading"><span></span>' + i18n.t("comments.loading") + '</div>';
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
              ? i18n.t("comments.localPreview")
              : i18n.t("comments.storedInD1");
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
            ? i18n.t("comments.dbMissing")
            : i18n.t("comments.unavailable")
        );
      }
    }

    async function deleteComment(id, article, button) {
      var tokens = readCommentTokens();
      var token = tokens[String(id)];
      if (!token) return;
      if (!window.confirm(i18n.t("comments.deleteConfirm"))) return;

      button.disabled = true;
      setCommentStatus(i18n.t("comments.deleting"), "");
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
        setCommentStatus(i18n.t("comments.deleted"), "success");
      } catch (error) {
        button.disabled = false;
        setCommentStatus(
          (error && error.message) || i18n.t("comments.deleteFailed"),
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
          setCommentStatus(i18n.t("comments.formEmpty"), "error");
          return;
        }
        if (commentHoneypot && commentHoneypot.value) {
          setCommentStatus(i18n.t("comments.received"), "success");
          commentForm.reset();
          return;
        }

        setCommentStatus(i18n.t("comments.posting"), "");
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
          setCommentStatus(i18n.t("comments.posted"), "success");
        } catch (error) {
          var message = (error && error.message) || i18n.t("comments.postFailed");
          if (error && error.status === 429) {
            message = i18n.t("comments.rateLimited");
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

;(()=>{
  const imgs=Array.from(document.querySelectorAll(".album img,.prose img:not(a img)"));
  if(imgs.length&&!document.documentElement.dataset.preview){
    const dialog=document.createElement("dialog");
    dialog.className="lightbox";
    dialog.setAttribute("aria-label",i18n.t("lightbox.label"));
    const image=document.createElement("img"),nav=document.createElement("div"),caption=document.createElement("span");
    document.body.append(dialog);dialog.append(image,nav);
    let index=0;
    function change(i){
      index=(i+imgs.length)%imgs.length;
      image.src=imgs[index].src;image.alt=imgs[index].alt;
      caption.textContent=(index+1)+" / "+imgs.length+" · "+image.alt;
    }
    function button(label,fn){
      const b=document.createElement("button");b.textContent=label;b.onclick=fn;nav.append(b);
    }
    button("←",()=>change(index-1));nav.append(caption);button("→",()=>change(index+1));
    button(i18n.t("lightbox.close"),()=>dialog.close());
    dialog.onkeydown=e=>{if(e.key==="ArrowLeft")change(index-1);if(e.key==="ArrowRight")change(index+1);};
    imgs.forEach((img,i)=>{
      img.tabIndex=0;img.setAttribute("role","button");
      img.setAttribute("aria-label",i18n.t("lightbox.zoom")+(img.alt||i+1));
      img.onclick=()=>{change(i);dialog.showModal();};
      img.onkeydown=e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();img.click();}};
    });
  }
  document.querySelectorAll(".score audio").forEach(a=>a.onplay=()=>{
    document.querySelectorAll(".score audio").forEach(b=>{if(a!==b)b.pause();});
  });
  document.querySelectorAll(".prose .formula-block").forEach((f,i)=>{
    f.id="eq-"+(i+1);
    const link=document.createElement("a");link.href="#"+f.id;link.className="eq-number";
    link.textContent="("+(i+1)+")";f.after(link);
  });
})();

;(()=>{
  const scene=document.querySelector(".landscape"),heading=document.querySelector(".directory-head");
  if(!scene&&!heading)return;
  const root=document.documentElement;
  const names=[i18n.t("season.spring"),i18n.t("season.summer"),i18n.t("season.autumn"),i18n.t("season.winter")];
  const paths=[
    '<path d="M30 32Q13 14 27 12Q36 9 33 27Q46 5 51 20Q53 29 35 31Q57 36 44 46Q37 49 32 35Q28 55 17 44Q12 35 28 32Q6 31 11 21Q17 13 30 32Z"/><circle cx="31" cy="31" r="3"/>',
    '<circle cx="32" cy="24" r="13"/><path d="M6 42Q13 37 20 42T34 42T48 42T62 42M9 51Q16 46 23 51T37 51T51 51"/>',
    '<path d="M14 46Q6 14 51 10Q53 55 14 46ZM8 53L43 19M24 37L23 25M32 30L43 31"/>',
    '<path d="M32 5V59M9 18L55 46M9 46L55 18M24 11L32 19L40 11M24 53L32 45L40 53M10 28L20 25L18 14M46 50L44 39L54 36M10 36L20 39L18 50M46 14L44 25L54 28"/>'
  ];
  const control=document.createElement("button");
  control.type="button";control.className="season-dial";
  const place=scene?scene.parentElement:heading;
  place.append(control);
  const month=new Date(Date.now()+28800000).getUTCMonth();
  let selected=-1;
  try{selected=Number(localStorage.getItem("edward-season")??-1);}catch{}
  function render(){
    const i=Number.isInteger(selected)&&selected>=0&&selected<4?selected:Math.floor(((month+10)%12)/3);
    root.dataset.season=["spring","summer","autumn","winter"][i];
    if(heading){
      const icon=document.querySelector(".bar [aria-current] .volume-art svg");
      if(icon&&!heading.querySelector(".study-emblem")){
        const emblem=icon.cloneNode(true);
        emblem.classList.add("study-emblem");emblem.setAttribute("aria-hidden","true");
        heading.prepend(emblem);
      }
    }
    const auto=selected<0;
    const label=names[i]+(auto?i18n.t("season.auto"):"");
    control.innerHTML='<svg aria-hidden="true" viewBox="0 0 64 64">'+paths[i]+'</svg><span>'+label+'</span>';
    control.title=i18n.t("season.title");
    control.setAttribute("aria-label",label+" · "+control.title);
    if(scene){
      scene.querySelector(".season-print")?.remove();
      const layer=document.createElement("div");layer.className="season-print";
      for(let n=0;n<14;n++){
        const motif=document.createElement("i");
        motif.innerHTML='<svg viewBox="0 0 64 64">'+paths[i]+'</svg>';
        motif.style.cssText="left:"+(17+n*37%81)+"%;top:"+(4+n*19%84)+"%;width:"+(8+n*11%17)+"px;transform:rotate("+(i===1?0:n*53)+"deg)";
        layer.append(motif);
      }
      scene.append(layer);
    }
  }
  control.onclick=()=>{
    selected=selected>=3?-1:selected+1;
    try{localStorage.setItem("edward-season",String(selected));}catch{}
    render();
  };
  render();
})();

/* =========================================================================
   V4.1 前台体验：示例文章标注、书房入口、阅读导航、移动端目录与滚动容器
   以下逻辑都只增强现有 DOM，不依赖构建层新增占位符；缺少目标节点时直接跳过。
   ========================================================================= */

;(() => {
  /* 带「示例」标签的卡片（data-tags="市场跟踪|示例"）与文章页显示醒目标注。
     文章页优先读取构建层可能补上的 data-tags / data-demo；没有时退回标签胶囊文本。
     示例文章的 URL、正文与评论都不动，只做可见标注。 */
  const DEMO_TAGS = ["示例", "demo", "sample", "合成数据", "演示"];
  const normalizeTag = (value) => String(value || "").trim().replace(/^#+/, "").toLowerCase();
  const hasDemoTag = (tags) => tags.some((tag) => DEMO_TAGS.includes(normalizeTag(tag)));

  function makeDemoBadge() {
    const badge = document.createElement("span");
    badge.className = "demo-badge";
    badge.setAttribute("data-demo-badge", "");
    badge.textContent = i18n.t("demo.badge");
    return badge;
  }

  document.querySelectorAll(".post-card").forEach((card) => {
    const tags = (card.getAttribute("data-tags") || "").split("|");
    const marked = card.getAttribute("data-demo") === "true" || hasDemoTag(tags);
    if (!marked) return;
    card.classList.add("is-demo");
    card.setAttribute("data-demo", "true");
    const host = card.querySelector(".card-topline") || card.querySelector(".card-body");
    if (host && !host.querySelector(".demo-badge")) host.prepend(makeDemoBadge());
  });

  const demoArticle = document.querySelector("article[data-article]");
  if (!demoArticle) return;
  let articleTags = (demoArticle.getAttribute("data-tags") || "").split("|").filter(Boolean);
  if (!articleTags.length) {
    articleTags = Array.from(
      demoArticle.querySelectorAll(".post-tags .tag-chip, .post-end-tags .tag-chip")
    ).map((chip) => chip.textContent || "");
  }
  if (demoArticle.getAttribute("data-demo") !== "true" && !hasDemoTag(articleTags)) return;
  demoArticle.classList.add("is-demo");
  demoArticle.setAttribute("data-demo", "true");
  const kicker = demoArticle.querySelector(".post-kicker");
  if (kicker && !kicker.querySelector(".demo-badge")) kicker.prepend(makeDemoBadge());
  const articleHeading = demoArticle.querySelector(".post-hero h1");
  if (articleHeading && !demoArticle.querySelector(".demo-notice")) {
    const notice = document.createElement("p");
    notice.className = "demo-notice";
    notice.setAttribute("role", "note");
    notice.setAttribute("aria-label", i18n.t("demo.noticeLabel"));
    const mark = document.createElement("span");
    mark.className = "demo-notice-mark";
    mark.setAttribute("aria-hidden", "true");
    mark.textContent = "✳";
    const text = document.createElement("span");
    text.textContent = i18n.t("demo.notice");
    notice.append(mark, text);
    articleHeading.after(notice);
  }
})();

;(() => {
  /* 首页书房区（build.py 生成的 .study）补一个「进入阅读中心」入口：
     templates/index.html 里的静态链接先保证无脚本可点，这里再把它收进书房卡片并本地化。 */
  // 页脚「阅读中心」入口：静态文案是 STUDY_LABEL（书房 / Study），这里换成更明确的名称。
  const footerLibrary = document.querySelector("[data-footer-library]");
  if (footerLibrary) footerLibrary.textContent = i18n.t("library.label");
  const bridge = document.querySelector("[data-study-bridge]");
  if (!bridge) return;
  const label = bridge.querySelector("[data-study-library-label]");
  if (label) label.textContent = i18n.t("study.library");
  const study = document.querySelector(".study");
  const link = bridge.querySelector("a");
  if (study && link && study.firstElementChild) {
    link.classList.add("study-library");
    study.firstElementChild.append(link);
    bridge.remove();
  }
})();

;(() => {
  /* 统一导航：按当前路径补 aria-current（阅读中心等页面构建层没有 CURRENT 占位符）；
     移动端抽屉收起时把导航设为 inert，键盘焦点不会落进看不见的菜单。 */
  const nav = document.querySelector("[data-site-nav]");
  if (!nav) return;
  const header = document.querySelector("[data-header]");
  const toggle = document.querySelector("[data-nav-toggle]");
  const trimPath = (value) => {
    const clean = String(value || "").replace(/\/index\.html$/, "/").replace(/\/+$/, "");
    return clean || "/";
  };
  const here = trimPath(location.pathname);
  nav.querySelectorAll("a[href]").forEach((link) => {
    if (link.hasAttribute("aria-current")) return;
    let target;
    try {
      target = new URL(link.getAttribute("href"), location.href);
    } catch (_) {
      return;
    }
    if (target.origin !== location.origin || target.hash) return;
    if (trimPath(target.pathname) === here) link.setAttribute("aria-current", "page");
  });

  if (!header || !("inert" in nav)) return;
  const narrow = window.matchMedia("(max-width: 900px)");
  const syncNav = () => {
    nav.inert = narrow.matches && !header.classList.contains("nav-open");
  };
  if ("MutationObserver" in window) {
    new MutationObserver(syncNav).observe(header, { attributes: true, attributeFilter: ["class"] });
  }
  if (toggle) toggle.addEventListener("click", syncNav);
  if (narrow.addEventListener) narrow.addEventListener("change", syncNav);
  else if (narrow.addListener) narrow.addListener(syncNav);
  syncNav();

  // 抽屉关闭后把焦点还给开关，键盘用户不会掉回页面顶部。
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !toggle) return;
    if (nav.contains(document.activeElement)) toggle.focus();
  });
})();

;(() => {
  /* 文章页上下篇：构建层已输出 .post-pager（PREV_NEXT），这里只补 rel / aria-label
     与单篇空状态处理，不再生成第二套导航，也不碰系列内的 .post-series。 */
  const pager = document.querySelector(".post-pager");
  if (!pager) return;
  const links = Array.from(pager.querySelectorAll("a.pager-link"));
  links.forEach((link) => {
    const direction = ((link.querySelector("small") || {}).textContent || "").trim();
    const title = ((link.querySelector("strong") || {}).textContent || "").trim();
    const isPrevious = /^(上一篇|older|prev)/i.test(direction);
    link.rel = isPrevious ? "prev" : "next";
    if (title) {
      link.setAttribute(
        "aria-label",
        (isPrevious ? i18n.t("pager.prev") : i18n.t("pager.next")) + " · " + title
      );
    }
  });
  if (!links.length) pager.hidden = true;
})();

;(() => {
  /* 专题 / 系列 / 追踪页：移动端折叠目录 + 返回顶部（桌面端由样式隐藏）。
     这些页面的 h2 由构建脚本直接输出、没有锚点 id，这里按需补上。 */
  const page = document.querySelector(".topic-page, .series-page, .tracking-page");
  if (!page || !page.parentElement) return;
  // 只收结构性的 h2（专题分节 / 追踪分区），卡片里的 h2 标题不算目录项。
  const headings = Array.from(page.querySelectorAll("h2")).filter(
    (heading) => heading.textContent.trim() && !heading.closest(".track-card")
  );
  const usedIds = new Set(Array.from(document.querySelectorAll("[id]")).map((node) => node.id));
  headings.forEach((heading, index) => {
    if (heading.id) return;
    let id = "v41-section-" + (index + 1);
    while (usedIds.has(id)) id += "-x";
    heading.id = id;
    usedIds.add(id);
  });
  const box = document.createElement("div");
  box.className = "page-outline";
  box.setAttribute("data-page-outline", "");
  if (headings.length >= 2) {
    const details = document.createElement("details");
    details.className = "page-outline-details";
    const summary = document.createElement("summary");
    summary.textContent = i18n.t("outline.title");
    const count = document.createElement("span");
    count.className = "page-outline-count";
    count.setAttribute("aria-hidden", "true");
    count.textContent = String(headings.length);
    summary.append(count);
    const list = document.createElement("ol");
    headings.forEach((heading) => {
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = "#" + heading.id;
      link.textContent = heading.textContent.replace(/\s+/g, " ").trim();
      item.append(link);
      list.append(item);
    });
    details.append(summary, list);
    box.append(details);
  }
  const backTop = document.createElement("button");
  backTop.type = "button";
  backTop.className = "page-backtop";
  backTop.textContent = "↑ " + i18n.t("outline.backTop");
  backTop.addEventListener("click", () => {
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: 0, behavior: calm ? "auto" : "smooth" });
  });
  box.append(backTop);
  page.parentElement.insertBefore(box, page);
})();

;(() => {
  /* 图表与宽表格：小屏横向滚动而不是撑破版面；确实可滚动时才让它可聚焦并带上说明。 */
  const scrollers = [];
  document.querySelectorAll(".chart-figure").forEach((figure) => {
    scrollers.push({ node: figure, label: i18n.t("chart.scroll") });
  });
  document.querySelectorAll(".prose table").forEach((table) => {
    if (!table.parentElement || table.parentElement.classList.contains("table-scroll")) return;
    const wrap = document.createElement("div");
    wrap.className = "table-scroll";
    table.parentElement.insertBefore(wrap, table);
    wrap.append(table);
    scrollers.push({ node: wrap, label: i18n.t("table.scroll") });
  });
  if (!scrollers.length) return;
  function syncScrollers() {
    scrollers.forEach(({ node, label }) => {
      const scrollable = node.scrollWidth > node.clientWidth + 1;
      node.classList.toggle("is-scrollable", scrollable);
      if (scrollable) {
        if (!node.hasAttribute("tabindex")) {
          node.tabIndex = 0;
          node.setAttribute("data-scroll-focus", "");
        }
        node.setAttribute("role", "group");
        node.setAttribute("aria-label", label);
      } else if (node.hasAttribute("data-scroll-focus")) {
        node.removeAttribute("tabindex");
        node.removeAttribute("data-scroll-focus");
        node.removeAttribute("role");
        node.removeAttribute("aria-label");
      }
    });
  }
  window.addEventListener("resize", syncScrollers, { passive: true });
  window.addEventListener("load", syncScrollers);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(syncScrollers).catch(() => {});
  syncScrollers();
})();

/* =========================================================================
   V4.2 阅读细节：作品入口的可访问名称、紧凑阅读标记与预计阅读提示
   只增强构建层已渲染的 DOM；缺少节点时直接跳过，不改动任何正文内容。
   ========================================================================= */

;(() => {
  const article = document.querySelector("article[data-article]");
  if (article) {
    /* 紧凑阅读：无脚本时由 data-reading-mode 属性直接生效；这里再补一个 body 级钩子，
       供样式/后续脚本复用。小说与随笔的 READING_MODE 为空，不会命中。 */
    if (article.getAttribute("data-reading-mode") === "compact") {
      article.classList.add("is-compact-reading");
      document.body.classList.add("compact-reading");
    }
    /* 预计阅读：给「N 分钟阅读」补上完整提示（中英文取自字典），悬停与读屏都能读到。 */
    const minutes = (article.getAttribute("data-minutes") || "").trim();
    const readingTime = article.querySelector("[data-reading-time]");
    if (readingTime && minutes) {
      const label = i18n.t("reading.estimate") + " " + minutes + " " + i18n.t("reading.minutes");
      readingTime.setAttribute("title", label);
      readingTime.setAttribute("aria-label", label);
    }
    /* 核心结论 / 图表目录：构建层已用 aria-labelledby 关联标题；缺失时才用字典补名称。 */
    const keyPoints = article.querySelector(".key-points");
    if (keyPoints && !keyPoints.hasAttribute("aria-labelledby") && !keyPoints.hasAttribute("aria-label")) {
      keyPoints.setAttribute("aria-label", i18n.t("reading.keyPoints"));
    }
    const chartToc = article.querySelector(".chart-toc");
    if (chartToc && !chartToc.hasAttribute("aria-labelledby") && !chartToc.hasAttribute("aria-label")) {
      chartToc.setAttribute("aria-label", i18n.t("reading.chartToc") + " · " + i18n.t("reading.dataNotes"));
    }
  }

  /* 书架作品卡片：给「作品详情」「下载 EPUB」补上作品名，读屏时不必回看上下文。 */
  const shelf = document.querySelector("#bookshelf");
  if (shelf) {
    shelf.querySelectorAll(".folio").forEach((folio) => {
      const heading = folio.querySelector(".folio-info h3");
      const title = heading ? heading.textContent.replace(/\s+/g, " ").trim() : "";
      if (!title) return;
      const detail = folio.querySelector(".folio-detail");
      if (detail) detail.setAttribute("aria-label", i18n.t("work.details") + " · " + title);
      const epub = folio.querySelector(".folio-epub");
      if (epub) {
        epub.setAttribute("aria-label", i18n.t("work.epub") + " · " + title);
        epub.setAttribute("type", "application/epub+zip");
      }
    });
  }

  /* 作品页：下载 EPUB 按钮补上作品名与 MIME 类型；无剧透梗概加悬停说明。 */
  const work = document.querySelector(".work-page");
  if (work) {
    const titleNode = work.querySelector(".work-title");
    const title = titleNode ? titleNode.textContent.replace(/\s+/g, " ").trim() : "";
    if (title) {
      work.querySelectorAll(".work-actions a[download]").forEach((link) => {
        link.setAttribute("aria-label", i18n.t("work.epub") + " · " + title);
        link.setAttribute("type", "application/epub+zip");
      });
    }
    const summary = work.querySelector(".work-summary, .work-description");
    if (summary && !summary.hasAttribute("title")) summary.setAttribute("title", i18n.t("work.summary"));
  }
})();
