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
      switcher.hash = ["#writing", "#about", "#comments", "#bookshelf"].includes(location.hash) ? location.hash : "";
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
    month.hidden=false;
    for(const value of new Set(rows.map(row=>$("time",row).dateTime.slice(0,7)))) month.add(new Option(value,value));
    month.onchange=filterArchive;
    archiveSearch.hidden = false;
    archiveSearch.value = history.state?.archive || "";
    function filterArchive() {
      var terms = archiveSearch.value.trim().toLowerCase().split(/\s+/);
      var visibleYears = new Set();
      var count = 0;
      rows.forEach(function (row) {
        var text = row.dataset.terms.toLowerCase();
        row.hidden = !$("time",row).dateTime.startsWith(month.value) || !terms.every(function (term) { return text.includes(term); });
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
      month.value="";archiveSearch.value = "";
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
    function showFav(){
      const total=cards.filter(c=>recall("saved:"+c.dataset.slug)).length;
      fav.textContent=(onlySaved?"★ ":"☆ ")+(english?"Saved ":"收藏 ")+total;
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
        card.classList.toggle("is-hidden", !(matchesTag && matchesQuery));
        if (matchesTag && matchesQuery) visible += 1;
      });

      var first = $(".post-card:not(.is-hidden)", postGrid);
      var latest = $(".card-latest", postGrid);
      if (latest) latest.hidden = sort.value !== "new";
      cards.forEach(function (card) { card.classList.toggle("post-card--featured", card === first); });
      filterButtons.forEach(function (button) {
        var selected = button.getAttribute("data-filter") === activeTag;
        button.classList.toggle("is-active", selected);
        button.setAttribute("aria-pressed", String(selected));
      });

      if (resultCount) {
        resultCount.textContent = visible + (english ? (visible === 1 ? " post" : " posts") : " 篇文章");
      }
      if (query && indexState === "loading") resultCount.textContent = english ? "Searching…" : "正在搜索…";
      if (query && indexState === "error") resultCount.textContent += english ? " · Full text unavailable" : " · 全文索引未加载";
      if (noResults) {
        noResults.hidden = visible !== 0 || cards.length === 0 || indexState === "loading";
      }
      resetButtons.forEach(function (button) {
        button.hidden = activeTag === "all" && !query && !onlySaved;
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
        onlySaved=false;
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
      for(const card of $all("a.post-card")){
        if(!recall("saved:"+card.dataset.slug))continue;
        const a=document.createElement("a");
        a.href=card.href;
        a.textContent=$(".card-title",card).textContent+" ↗";
        list.append(a);
      }
      $(".my-shelf",shelf).hidden=!list.childElementCount;
      for(const book of $all("[data-book]",shelf)){
        const saved=recall(positionKey(book.dataset.book,book.dataset.lang));
        const link=$("[data-book-resume]",book);
        link.hidden=recall("notes-remember")===false||!(saved?.percent>0&&saved.percent<100);
        if(!link.hidden){
          link.href=$(".folio-open",book).href+"#resume";
          link.textContent=(english?"Continue · ":"继续阅读 · ")+saved.percent+"%";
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
      $("[data-recent-label]").textContent = english ? "Continue" : "继续阅读";
      $("[data-recent-title]").textContent = $(".card-title", card).textContent;
      $("[data-recent-progress]").textContent = saved.percent + "%";
      recent.hidden = false;
    }
    showRecent();
    window.addEventListener("pageshow", showRecent);
    window.addEventListener("storage", showRecent);
  }

  if (prose && article && !isPreview) {
    const labels = english
      ? {start:"Start reading", resume:"Continue", menu:"Reading options", contents:"Contents", size:"Text size",
         face:"Typeface", serif:"Serif", sans:"Sans", close:"Close", clear:"Clear position", settings:"Display",
         smaller:"Smaller", larger:"Larger", normal:"Reset", bookmark:"Saved on this device", stop:"Stop saving", enable:"Save progress"}
      : {start:"开始阅读",resume:"继续阅读",menu:"阅读设置",contents:"目录",size:"正文字号",
         face:"字体",serif:"宋体",sans:"黑体",close:"关闭",clear:"清除进度",settings:"阅读",
         smaller:"减小字号",larger:"增大字号",normal:"恢复默认",bookmark:"进度仅保存在本机",stop:"关闭记录",enable:"记住进度"};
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
        b.textContent=step<0?(english?"← Previous":"← 上一章"):(english?"Next →":"下一章 →");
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
        if(i)b.textContent=currentChapter<0?(english?"First chapter →":"第一章 →"):(english?"Next →":"下一章 →");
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
      star.textContent=yes?(english?"★ Saved":"★ 已收藏"):(english?"☆ Save":"☆ 收藏");
      star.setAttribute("aria-pressed",String(yes));
      star.title=english?"Stored in this browser":"仅保存在当前浏览器";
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
      $(".reader-local",dialog).before(row);
      choices.forEach((name,index)=>{
        const b=document.createElement("button");
        b.textContent=name;
        group.append(b);
        controls.push(()=>b.setAttribute("aria-pressed",String((options[key]||0)===index)));
        b.onclick=()=>{options[key]=index;layout(true);};
      });
    }
    preference("leading",english?"Spacing":"行距",["1.7","1.95","2.2"]);
    preference("width",english?"Width":"版心",english?["Slim","Book","Wide"]:["窄","标准","宽"]);
    preference("paper",english?"Page":"纸色",english?["Ivory","White","Sage","Dark"]:["米白","雪白","青绿","夜间"]);
    preference("focus",english?"Focus":"沉浸",english?["Off","On"]:["关","开"]);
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
      if(comment.pinned)name.prepend(english?"Pinned · ":"置顶 · ");
      if(comment.reply){
        const reply=document.createElement("blockquote");
        reply.className="author-note";
        reply.textContent=(english?"Edward replied · ":"Edward 回复 · ")+comment.reply;
        body.append(reply);
      }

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

;(()=>{
  const en=document.documentElement.lang==="en";
  const imgs=Array.from(document.querySelectorAll(".album img,.prose img:not(a img)"));
  if(imgs.length&&!document.documentElement.dataset.preview){
    const dialog=document.createElement("dialog");
    dialog.className="lightbox";
    dialog.setAttribute("aria-label",en?"Photographs":"照片浏览");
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
    button(en?"Close ×":"关闭 ×",()=>dialog.close());
    dialog.onkeydown=e=>{if(e.key==="ArrowLeft")change(index-1);if(e.key==="ArrowRight")change(index+1);};
    imgs.forEach((img,i)=>{
      img.tabIndex=0;img.setAttribute("role","button");
      img.setAttribute("aria-label",(en?"Zoom ":"放大 ")+(img.alt||i+1));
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
  const root=document.documentElement,en=root.lang==="en";
  const names=en?["Spring","Summer","Autumn","Winter"]:["春","夏","秋","冬"];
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
    const auto=selected<0;
    const label=names[i]+(auto?(en?" · Auto":" · 自动"):"");
    control.innerHTML='<svg aria-hidden="true" viewBox="0 0 64 64">'+paths[i]+'</svg><span>'+label+'</span>';
    control.title=en?"Switch season · after winter return to automatic":"切换四季 · 冬季之后恢复自动";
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
