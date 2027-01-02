/*!
 * Edward's Notes · 书房 LibraryHub（V4.0）
 *
 * 原生 JS，无依赖、无网络请求、无上传。读取 static/main.js 写入当前浏览器
 * localStorage 的阅读数据，在书房页（[data-library-root]）聚合展示，并支持
 * 搜索、按类型筛选、导出 Markdown / JSON 与二次确认清空；在作品页
 * （[data-work-progress]）填充续读进度。所有动态文本都用 textContent 写入，
 * 不使用 innerHTML。
 *
 * 实际读取的 localStorage 键（与 static/main.js 一致）：
 *   saved:<slug>                              → true                    收藏的文章
 *   notes-position:<slug>:<lang>              → {index,fraction,percent} 阅读进度（0 < percent < 100）
 *   marginalia:notes-position:<slug>:<lang>   → [{index,fraction,id,lead,quote,comment}] 摘录与批注
 *   notes-last                                → "notes-position:<slug>:<lang>" 最近阅读
 *   notes-remember                            → false 时隐藏全部阅读进度（默认 true）
 * 清空只删除 saved:* / notes-position:* / marginalia:notes-position:* / notes-last；
 * edward-theme、notes-type、notes-layout、notes-view、notes-remember、edward-comment-* 等一律保留。
 *
 * 浏览器里挂载 window.LibraryHub；在 Node 里 require 后返回同一组纯函数。
 */
(function () {
  "use strict";

  var SAVED_PREFIX = "saved:";
  var POSITION_PREFIX = "notes-position:";
  var MARGINALIA_PREFIX = "marginalia:notes-position:";
  var LAST_KEY = "notes-last";
  var REMEMBER_KEY = "notes-remember";

  // 清空本机数据时只处理这些键（前缀 + 精确键），其它键一律不动。
  var LIBRARY_KEY_PREFIXES = [SAVED_PREFIX, POSITION_PREFIX, MARGINALIA_PREFIX];
  var LIBRARY_KEY_EXACT = [LAST_KEY];

  var EXPORT_FILENAME_PREFIX = "edward-notes-library-";
  var GENERATOR = "Edward's Notes · LibraryHub";
  var EXPORT_VERSION = 1;

  /* ---------------------------------------------------------------------
     基础小工具
     --------------------------------------------------------------------- */

  function isPlainObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function isString(value) {
    return typeof value === "string";
  }

  function toArray(list) {
    return Array.prototype.slice.call(list || []);
  }

  function collapse(text) {
    return String(text == null ? "" : text).replace(/\s+/g, " ").trim();
  }

  // 取第一个非空字符串（去首尾空白）；用于兼容旧字段名。
  function firstText() {
    for (var i = 0; i < arguments.length; i += 1) {
      var value = arguments[i];
      if (typeof value === "string") {
        var text = value.trim();
        if (text) return text;
      }
    }
    return "";
  }

  function toFiniteNumber(value, fallback) {
    var number = typeof value === "number" ? value : Number(value);
    return Number.isFinite(number) ? number : fallback;
  }

  function normalizeRoot(root) {
    var value = typeof root === "string" ? root.trim() : "";
    if (!value) return "";
    return value.charAt(value.length - 1) === "/" ? value : value + "/";
  }

  function pad2(value) {
    return (value < 10 ? "0" : "") + value;
  }

  // 把 Date / 时间戳 / 可解析字符串统一成 Date；非法值退回当前时间。
  function toDate(value) {
    if (value && typeof value.getTime === "function" && Number.isFinite(value.getTime())) {
      return new Date(value.getTime());
    }
    if (typeof value === "number" || typeof value === "string") {
      var parsed = new Date(value);
      if (Number.isFinite(parsed.getTime())) return parsed;
    }
    return new Date();
  }

  function formatLocalStamp(date) {
    return (
      date.getFullYear() +
      "-" +
      pad2(date.getMonth() + 1) +
      "-" +
      pad2(date.getDate()) +
      " " +
      pad2(date.getHours()) +
      ":" +
      pad2(date.getMinutes())
    );
  }

  function fileStamp(date) {
    return (
      "" +
      date.getFullYear() +
      pad2(date.getMonth() + 1) +
      pad2(date.getDate()) +
      "-" +
      pad2(date.getHours()) +
      pad2(date.getMinutes())
    );
  }

  function langLabel(lang) {
    var value = typeof lang === "string" ? lang.trim() : "";
    if (!value) return "";
    var lower = value.toLowerCase();
    if (lower === "en" || lower.indexOf("en-") === 0) return "English";
    if (lower === "zh" || lower.indexOf("zh-") === 0) return "中文";
    return value;
  }

  /* ---------------------------------------------------------------------
     防御性解析与存储读取
     --------------------------------------------------------------------- */

  /**
   * 解析 localStorage 里的原始字符串；空值或非法 JSON 返回 null，绝不抛错。
   * 少数旧数据可能把 JSON 又编码成字符串存了一次，这里会拆一层。
   */
  function parseStored(raw) {
    if (typeof raw !== "string") return null;
    var text = raw.trim();
    if (!text) return null;
    var value;
    try {
      value = JSON.parse(text);
    } catch (error) {
      return null;
    }
    if (typeof value === "string" && /^[\[{]/.test(value.trim())) {
      try {
        return JSON.parse(value);
      } catch (error) {
        return value;
      }
    }
    return value;
  }

  function storageKeys(storage) {
    var keys = [];
    if (!storage) return keys;
    try {
      if (typeof storage.length === "number" && typeof storage.key === "function") {
        for (var i = 0; i < storage.length; i += 1) {
          var name = storage.key(i);
          if (typeof name === "string") keys.push(name);
        }
        return keys;
      }
      // 也接受普通对象 / 测试桩（没有 length/key 时按自有键枚举）。
      return Object.keys(storage);
    } catch (error) {
      return keys;
    }
  }

  function readItem(storage, key) {
    try {
      if (storage && typeof storage.getItem === "function") return storage.getItem(key);
      if (storage && Object.prototype.hasOwnProperty.call(storage, key)) return storage[key];
    } catch (error) {
      /* 隐私模式等场景下读取可能被拒绝，按缺失处理。 */
    }
    return null;
  }

  function isUsableSlug(slug) {
    if (typeof slug !== "string") return false;
    if (!slug || slug.length > 200) return false;
    if (/\s/.test(slug)) return false;
    if (/[\u0000-\u001f\u007f]/.test(slug)) return false;
    return true;
  }

  // "slug:lang" → {slug, lang}；按最后一个冒号切分，语言段不会含冒号。
  function splitPositionKey(rest) {
    if (typeof rest !== "string") return null;
    var index = rest.lastIndexOf(":");
    if (index <= 0 || index === rest.length - 1) return null;
    var slug = rest.slice(0, index);
    var lang = rest.slice(index + 1);
    if (!isUsableSlug(slug) || !isUsableSlug(lang)) return null;
    return { slug: slug, lang: lang };
  }

  function normalizePosition(value, slug, lang, key) {
    if (!isPlainObject(value)) return null;
    var rawPercent = toFiniteNumber(value.percent, NaN);
    // main.js 只保存 1–99 的整数进度；0 与 100 视为没有续读价值。
    if (!Number.isFinite(rawPercent) || rawPercent <= 0 || rawPercent >= 100) return null;
    var percent = Math.min(99, Math.max(1, Math.round(rawPercent)));
    var index = Math.trunc(toFiniteNumber(value.index, 0));
    var fraction = Math.min(1, Math.max(0, toFiniteNumber(value.fraction, 0)));
    return {
      slug: slug,
      lang: lang,
      percent: percent,
      index: index,
      fraction: fraction,
      key: key
    };
  }

  function normalizeNote(item, order, slug, lang, key) {
    if (!isPlainObject(item)) return null;
    // 现行结构是 quote / comment；text、excerpt、note、annotation 是旧字段别名。
    var quote = firstText(item.quote, item.text, item.excerpt);
    var comment = firstText(item.comment, item.note, item.annotation);
    if (!quote && !comment) return null;
    var lead = firstText(item.lead);
    var noteId = "";
    var stamp = NaN;
    if (typeof item.id === "string" && item.id.trim()) {
      noteId = item.id.trim();
      if (/^\d+$/.test(noteId)) stamp = Number(noteId);
    } else if (typeof item.id === "number" && Number.isFinite(item.id)) {
      noteId = String(item.id);
      stamp = item.id;
    }
    if (!noteId) noteId = "i" + order;
    return {
      slug: slug,
      lang: lang,
      id: noteId,
      stamp: stamp,
      order: order,
      index: Math.trunc(toFiniteNumber(item.index, 0)),
      fraction: Math.min(1, Math.max(0, toFiniteNumber(item.fraction, 0))),
      lead: lead,
      quote: quote,
      comment: comment,
      key: key
    };
  }

  /**
   * 把 Storage（或普通键值对象）快照成可测试的纯数据：
   * {saved:[{slug}], positions:[{slug,lang,percent,index,fraction,key}],
   *  notes:[{slug,lang,id,stamp,order,index,fraction,lead,quote,comment,key}],
   *  last, remember}
   * 非法 JSON、缺字段、类型不对的条目都会被跳过，不会抛错。
   */
  function readStore(storage) {
    var snapshot = { saved: [], positions: [], notes: [], last: null, remember: true };
    var keys = storageKeys(storage);
    var seenSaved = {};
    for (var i = 0; i < keys.length; i += 1) {
      var key = keys[i];
      var raw = readItem(storage, key);

      if (key === REMEMBER_KEY) {
        if (parseStored(raw) === false) snapshot.remember = false;
        continue;
      }
      if (key === LAST_KEY) {
        var last = parseStored(raw);
        if (typeof last === "string" && last) snapshot.last = last;
        continue;
      }
      if (key.indexOf(SAVED_PREFIX) === 0) {
        var savedSlug = key.slice(SAVED_PREFIX.length);
        if (!isUsableSlug(savedSlug) || seenSaved[savedSlug]) continue;
        // main.js 写的是 JSON true；任何 truthy 值都视为已收藏，null/false 忽略。
        if (parseStored(raw)) {
          seenSaved[savedSlug] = true;
          snapshot.saved.push({ slug: savedSlug });
        }
        continue;
      }
      if (key.indexOf(MARGINALIA_PREFIX) === 0) {
        var noteParts = splitPositionKey(key.slice(MARGINALIA_PREFIX.length));
        if (!noteParts) continue;
        var items = parseStored(raw);
        if (!Array.isArray(items)) continue;
        for (var n = 0; n < items.length; n += 1) {
          var note = normalizeNote(items[n], n, noteParts.slug, noteParts.lang, key);
          if (note) snapshot.notes.push(note);
        }
        continue;
      }
      if (key.indexOf(POSITION_PREFIX) === 0) {
        var posParts = splitPositionKey(key.slice(POSITION_PREFIX.length));
        if (!posParts) continue;
        var position = normalizePosition(parseStored(raw), posParts.slug, posParts.lang, key);
        if (position) snapshot.positions.push(position);
      }
    }
    return snapshot;
  }

  /* ---------------------------------------------------------------------
     标题索引（catalog）
     --------------------------------------------------------------------- */

  function normalizeCatalog(catalog) {
    var map = {};
    var list = [];
    if (Array.isArray(catalog)) list = catalog;
    else if (isPlainObject(catalog) && Array.isArray(catalog.posts)) list = catalog.posts;
    list.forEach(function (item) {
      if (!isPlainObject(item)) return;
      var slug = firstText(item.slug, typeof item.id === "string" ? item.id : "");
      if (!slug || map[slug]) return;
      var tags = [];
      if (Array.isArray(item.tags)) {
        tags = item.tags.filter(isString).map(function (tag) { return tag.trim(); }).filter(Boolean);
      } else if (typeof item.tags === "string") {
        tags = item.tags.split("|").map(function (tag) { return tag.trim(); }).filter(Boolean);
      }
      map[slug] = {
        slug: slug,
        title: collapse(firstText(item.title)) || slug,
        url: firstText(item.url),
        tags: tags,
        kind: firstText(item.kind) || "post"
      };
    });
    return map;
  }

  function tagsFromAttribute(value) {
    if (typeof value !== "string" || !value) return [];
    return value.split("|").map(function (tag) { return tag.trim(); }).filter(Boolean);
  }

  /**
   * 从当前页面收集标题索引：
   *   1. library.py 输出的 <template data-library-catalog> 惰性索引（最完整）；
   *   2. 首页 / 栏目页的文章卡片 a.post-card[data-slug]；
   *   3. 书架里的 [data-book] 卡片。
   * 返回 [{slug,title,url,tags,kind}]，交给 collect 使用。
   */
  function catalogFromDocument(doc) {
    var items = [];
    if (!doc || typeof doc.querySelectorAll !== "function") return items;

    function push(slug, title, url, tags, kind) {
      if (!slug) return;
      items.push({
        slug: slug,
        title: collapse(title),
        url: typeof url === "string" ? url : "",
        tags: Array.isArray(tags) ? tags : [],
        kind: kind || "post"
      });
    }

    toArray(doc.querySelectorAll("template[data-library-catalog]")).forEach(function (template) {
      var scope = template.content || template;
      if (!scope || typeof scope.querySelectorAll !== "function") return;
      toArray(scope.querySelectorAll("[data-slug]")).forEach(function (node) {
        push(
          node.getAttribute("data-slug") || "",
          node.getAttribute("data-title") || "",
          node.getAttribute("data-url") || "",
          tagsFromAttribute(node.getAttribute("data-tags") || ""),
          node.getAttribute("data-kind") || "post"
        );
      });
    });

    toArray(doc.querySelectorAll("a.post-card[data-slug]")).forEach(function (card) {
      var titleNode = typeof card.querySelector === "function" ? card.querySelector(".card-title") : null;
      push(
        card.getAttribute("data-slug") || "",
        titleNode ? titleNode.textContent || "" : "",
        card.getAttribute("href") || "",
        tagsFromAttribute(card.getAttribute("data-tags") || ""),
        "post"
      );
    });

    toArray(doc.querySelectorAll("[data-book]")).forEach(function (book) {
      var titleNode = typeof book.querySelector === "function"
        ? book.querySelector(".folio-info h3") || book.querySelector(".folio-cover span")
        : null;
      var open = typeof book.querySelector === "function" ? book.querySelector(".folio-open") : null;
      push(
        book.getAttribute("data-book") || "",
        titleNode ? titleNode.textContent || "" : "",
        open ? open.getAttribute("href") || "" : "",
        [],
        "work"
      );
    });

    return items;
  }

  /* ---------------------------------------------------------------------
     聚合：localStorage 快照 + 标题索引 → 条目列表
     --------------------------------------------------------------------- */

  function isSnapshot(value) {
    return (
      isPlainObject(value) &&
      Array.isArray(value.saved) &&
      Array.isArray(value.positions) &&
      Array.isArray(value.notes)
    );
  }

  function basePostUrl(slug, root) {
    return root + "posts/" + encodeURIComponent(slug) + ".html";
  }

  /**
   * 把存储快照与标题索引聚合成统一条目：
   *   note     {id,type:"note",slug,title,url(#notebook),lang,quote,comment,lead,hasQuote,hasComment,index,fraction}
   *   saved    {id,type:"saved",slug,title,url,tags}
   *   progress {id,type:"progress",slug,title,url(#resume),percent,lang,last}
   * 顺序：摘录与批注（按笔记时间倒序）→ 收藏（slug 升序）→ 阅读进度（最近阅读优先）。
   * 一条笔记只生成一个条目；同时有 quote 与 comment 时 hasQuote / hasComment 都为 true。
   * store 可以是 Storage、普通键值对象，或 readStore() 的快照。
   */
  function collect(store, catalog, options) {
    options = options || {};
    var root = normalizeRoot(options.root || "");
    var snapshot = isSnapshot(store) ? store : readStore(store);
    var titles = normalizeCatalog(catalog);
    var entries = [];
    var usedIds = {};

    function uniqueId(base) {
      var id = base;
      var count = 1;
      while (usedIds[id]) {
        id = base + "~" + count;
        count += 1;
      }
      usedIds[id] = true;
      return id;
    }

    function metaOf(slug) {
      return Object.prototype.hasOwnProperty.call(titles, slug) ? titles[slug] : null;
    }

    function titleOf(slug) {
      var meta = metaOf(slug);
      return meta && meta.title ? meta.title : slug;
    }

    function urlOf(slug) {
      var meta = metaOf(slug);
      return meta && meta.url ? meta.url : basePostUrl(slug, root);
    }

    function tagsOf(slug) {
      var meta = metaOf(slug);
      return meta && meta.tags ? meta.tags.slice() : [];
    }

    // 1. 摘录与批注：有数字 id 的按 id 倒序（main.js 用 Date.now() 作 id），否则保持读取顺序。
    var notes = snapshot.notes
      .map(function (note, seq) { return { note: note, seq: seq }; })
      .sort(function (a, b) {
        var sa = Number.isFinite(a.note.stamp) ? a.note.stamp : -Infinity;
        var sb = Number.isFinite(b.note.stamp) ? b.note.stamp : -Infinity;
        if (sa !== sb) return sb - sa;
        return a.seq - b.seq;
      })
      .map(function (item) { return item.note; });

    notes.forEach(function (note) {
      var hasQuote = Boolean(note.quote);
      var hasComment = Boolean(note.comment);
      entries.push({
        id: uniqueId("note:" + note.slug + ":" + note.lang + ":" + note.id),
        type: "note",
        slug: note.slug,
        title: titleOf(note.slug),
        url: urlOf(note.slug) + "#notebook",
        lang: note.lang,
        quote: note.quote,
        comment: note.comment,
        lead: note.lead,
        hasQuote: hasQuote,
        hasComment: hasComment,
        index: note.index,
        fraction: note.fraction
      });
    });

    // 2. 收藏：slug 升序，保证每次渲染顺序稳定。
    snapshot.saved
      .slice()
      .sort(function (a, b) { return a.slug < b.slug ? -1 : a.slug > b.slug ? 1 : 0; })
      .forEach(function (item) {
        entries.push({
          id: uniqueId("saved:" + item.slug),
          type: "saved",
          slug: item.slug,
          title: titleOf(item.slug),
          url: urlOf(item.slug),
          tags: tagsOf(item.slug)
        });
      });

    // 3. 阅读进度：notes-remember 为 false 时按用户偏好整体隐藏。
    if (snapshot.remember !== false) {
      snapshot.positions
        .slice()
        .sort(function (a, b) {
          var la = a.key === snapshot.last ? 0 : 1;
          var lb = b.key === snapshot.last ? 0 : 1;
          if (la !== lb) return la - lb;
          if (a.percent !== b.percent) return b.percent - a.percent;
          return a.slug < b.slug ? -1 : a.slug > b.slug ? 1 : 0;
        })
        .forEach(function (position) {
          entries.push({
            id: uniqueId("progress:" + position.slug + ":" + position.lang),
            type: "progress",
            slug: position.slug,
            title: titleOf(position.slug),
            url: urlOf(position.slug) + "#resume",
            percent: position.percent,
            lang: position.lang,
            last: position.key === snapshot.last
          });
        });
    }

    return entries;
  }

  /**
   * 统计各类数量。all 为条目总数（一条同时含摘录与批注的笔记只算 1 条）；
   * excerpt / annotation 按内容分别计数，因此同一条笔记可能同时计入两者。
   */
  function counts(entries) {
    var result = { all: 0, saved: 0, excerpt: 0, annotation: 0, progress: 0, notes: 0 };
    (Array.isArray(entries) ? entries : []).forEach(function (entry) {
      if (!isPlainObject(entry)) return;
      result.all += 1;
      if (entry.type === "saved") result.saved += 1;
      else if (entry.type === "progress") result.progress += 1;
      else if (entry.type === "note") {
        result.notes += 1;
        if (entry.hasQuote || entry.quote) result.excerpt += 1;
        if (entry.hasComment || entry.comment) result.annotation += 1;
      }
    });
    return result;
  }

  function matchesFilter(entry, filter) {
    switch (filter) {
      case "saved":
        return entry.type === "saved";
      case "progress":
        return entry.type === "progress";
      case "excerpt":
        return entry.type === "note" && Boolean(entry.quote || entry.hasQuote);
      case "annotation":
        return entry.type === "note" && Boolean(entry.comment || entry.hasComment);
      case "notes":
        return entry.type === "note";
      default:
        return true;
    }
  }

  /**
   * 搜索 + 筛选。query 按空白拆成多个关键词，全部命中才算匹配（不区分大小写）；
   * 匹配范围：标题、slug、摘录、批注、笔记所在段落开头（lead）。
   * options.filter ∈ all | saved | excerpt | annotation | progress | notes。
   */
  function search(entries, query, options) {
    options = options || {};
    var filter = options.filter || options.type || "all";
    var terms = String(query == null ? "" : query)
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean);
    return (Array.isArray(entries) ? entries : []).filter(function (entry) {
      if (!isPlainObject(entry) || !matchesFilter(entry, filter)) return false;
      if (!terms.length) return true;
      var haystack = [entry.title, entry.slug, entry.quote, entry.comment, entry.lead]
        .filter(isString)
        .join("\n")
        .toLowerCase();
      return terms.every(function (term) { return haystack.indexOf(term) !== -1; });
    });
  }

  /* ---------------------------------------------------------------------
     导出：Markdown / JSON
     --------------------------------------------------------------------- */

  function sanitizeEntry(entry) {
    var out = {
      id: entry.id,
      type: entry.type,
      slug: entry.slug,
      title: entry.title,
      url: entry.url
    };
    if (entry.type === "saved") {
      out.tags = Array.isArray(entry.tags) ? entry.tags.slice() : [];
    } else if (entry.type === "progress") {
      out.percent = entry.percent;
      out.lang = entry.lang;
      out.last = Boolean(entry.last);
    } else if (entry.type === "note") {
      out.lang = entry.lang;
      out.quote = entry.quote || "";
      out.comment = entry.comment || "";
      out.lead = entry.lead || "";
      out.hasQuote = Boolean(entry.hasQuote);
      out.hasComment = Boolean(entry.hasComment);
      out.index = entry.index;
      out.fraction = entry.fraction;
    }
    return out;
  }

  function markdownLink(label, url) {
    var text = String(label == null ? "" : label).replace(/\s+/g, " ").trim();
    text = text.replace(/([\[\]])/g, "\\$1");
    var href = String(url == null ? "" : url).trim();
    // 目标里出现空白 / 括号 / 尖括号时用 <…> 形式，避免破坏 Markdown 链接语法。
    if (/[\s()<>]/.test(href)) {
      href = "<" + href.replace(/>/g, "%3E") + ">";
    }
    return "[" + text + "](" + href + ")";
  }

  function markdownQuote(text) {
    return String(text == null ? "" : text)
      .replace(/\r\n?/g, "\n")
      .split("\n")
      .map(function (line) { return line ? "> " + line : ">"; })
      .join("\n");
  }

  function markdownComment(text) {
    return String(text == null ? "" : text).replace(/\r\n?/g, "\n");
  }

  /**
   * 生成 Markdown 导出文本。entries 为 collect() 的条目；options.now 可注入固定时间。
   * 结构：头部说明 → 摘录与批注（按文章分组）→ 收藏 → 阅读进度。
   */
  function toMarkdown(entries, options) {
    options = options || {};
    var list = (Array.isArray(entries) ? entries : []).filter(isPlainObject);
    var now = toDate(options.now);
    var stat = counts(list);
    var lines = [];

    lines.push("# Edward's Notes · 书房导出");
    lines.push("");
    lines.push("> 导出时间：" + formatLocalStamp(now) + "（本机时间）");
    lines.push(
      "> 共 " +
        stat.all +
        " 条：收藏 " +
        stat.saved +
        " · 阅读进度 " +
        stat.progress +
        " · 摘录 " +
        stat.excerpt +
        " · 批注 " +
        stat.annotation
    );
    lines.push("> 数据来自当前浏览器的 localStorage，未上传到任何服务器。");
    if (stat.notes > 0) {
      lines.push("> 同一条笔记可同时包含摘录与批注，因此摘录数与批注数之和可能大于笔记数。");
    }
    lines.push("");

    if (!list.length) {
      lines.push("（书房里还没有可导出的内容。）");
      return lines.join("\n") + "\n";
    }

    // 摘录与批注：同一篇文章的笔记归到同一个标题下，保持条目原有顺序。
    var notes = list.filter(function (entry) { return entry.type === "note"; });
    if (notes.length) {
      lines.push("## 摘录与批注");
      lines.push("");
      var groups = [];
      var groupIndex = {};
      notes.forEach(function (entry) {
        var key = String(entry.slug) + "\u0000" + String(entry.lang || "");
        if (!Object.prototype.hasOwnProperty.call(groupIndex, key)) {
          groupIndex[key] = groups.length;
          groups.push({ title: entry.title || entry.slug, notes: [] });
        }
        groups[groupIndex[key]].notes.push(entry);
      });
      groups.forEach(function (group) {
        lines.push("### 《" + group.title + "》");
        lines.push("");
        group.notes.forEach(function (entry) {
          if (entry.quote) {
            lines.push(markdownQuote(entry.quote));
            lines.push("");
          }
          if (entry.comment) {
            lines.push("批注：" + markdownComment(entry.comment));
            lines.push("");
          }
          lines.push(markdownLink("在原文中查看", entry.url));
          lines.push("");
        });
      });
    }

    var saved = list.filter(function (entry) { return entry.type === "saved"; });
    if (saved.length) {
      lines.push("## 收藏");
      lines.push("");
      saved.forEach(function (entry) {
        var line = "- " + markdownLink(entry.title || entry.slug, entry.url);
        if (Array.isArray(entry.tags) && entry.tags.length) {
          line +=
            " · " +
            entry.tags
              .map(function (tag) { return "#" + tag; })
              .join(" ");
        }
        lines.push(line);
      });
      lines.push("");
    }

    var progress = list.filter(function (entry) { return entry.type === "progress"; });
    if (progress.length) {
      lines.push("## 阅读进度");
      lines.push("");
      progress.forEach(function (entry) {
        var line =
          "- " +
          markdownLink(entry.title || entry.slug, entry.url) +
          " — 已读 " +
          entry.percent +
          "%";
        if (entry.last) line += "（最近阅读）";
        lines.push(line);
      });
      lines.push("");
    }

    return lines.join("\n").replace(/\n+$/, "") + "\n";
  }

  /**
   * 生成 JSON 导出文本（2 空格缩进）。只输出白名单字段，不含任何函数或内部状态。
   * options.now 可注入固定时间。
   */
  function toJSON(entries, options) {
    options = options || {};
    var list = (Array.isArray(entries) ? entries : []).filter(isPlainObject);
    var now = toDate(options.now);
    var payload = {
      generator: GENERATOR,
      version: EXPORT_VERSION,
      exportedAt: now.toISOString(),
      source: "localStorage",
      note: "本文件只包含当前浏览器书房里的收藏、摘录、批注与阅读进度。",
      counts: counts(list),
      entries: list.map(sanitizeEntry)
    };
    return JSON.stringify(payload, null, 2) + "\n";
  }

  /* ---------------------------------------------------------------------
     清空本机书房数据（只动书房相关键）
     --------------------------------------------------------------------- */

  function isLibraryKey(key) {
    if (typeof key !== "string") return false;
    if (LIBRARY_KEY_EXACT.indexOf(key) !== -1) return true;
    for (var i = 0; i < LIBRARY_KEY_PREFIXES.length; i += 1) {
      if (key.indexOf(LIBRARY_KEY_PREFIXES[i]) === 0) return true;
    }
    return false;
  }

  /**
   * 删除书房相关键：saved:* / notes-position:* / marginalia:notes-position:* / notes-last。
   * 主题（edward-theme）、阅读偏好（notes-type / notes-layout / notes-view / notes-remember）、
   * 评论凭证（edward-comment-*）等其它键保持不动。返回移除的键数量。
   */
  function clearLocal(storage) {
    var removed = 0;
    if (!storage) return removed;
    storageKeys(storage)
      .filter(isLibraryKey)
      .forEach(function (key) {
        try {
          if (typeof storage.removeItem === "function") storage.removeItem(key);
          else delete storage[key];
          removed += 1;
        } catch (error) {
          /* 单个键删除失败不影响其它键。 */
        }
      });
    return removed;
  }

  function getStorage(win) {
    if (!win) return null;
    try {
      return win.localStorage || null;
    } catch (error) {
      return null;
    }
  }

  /* ---------------------------------------------------------------------
     DOM 渲染（全部用 createElement / textContent）
     --------------------------------------------------------------------- */

  function makeEl(doc, tag, className, text) {
    var node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function makeLink(doc, href, text, className) {
    var link = makeEl(doc, "a", className || "text-link", text);
    link.setAttribute("href", href);
    return link;
  }

  function renderCard(entry, doc) {
    var card = makeEl(doc, "article", "library-card library-card--" + entry.type);
    card.setAttribute("data-entry-type", entry.type);
    card.setAttribute("data-slug", entry.slug);
    if (entry.type === "note") {
      card.setAttribute("data-has-quote", entry.hasQuote ? "true" : "false");
      card.setAttribute("data-has-comment", entry.hasComment ? "true" : "false");
    }

    var head = makeEl(doc, "header", "library-card-head");
    var badges = makeEl(doc, "div", "library-badges");
    if (entry.type === "saved") {
      badges.appendChild(makeEl(doc, "span", "library-badge", "收藏"));
    } else if (entry.type === "progress") {
      badges.appendChild(makeEl(doc, "span", "library-badge", "阅读进度"));
      if (entry.last) {
        badges.appendChild(makeEl(doc, "span", "library-badge library-badge--soft", "最近阅读"));
      }
    } else {
      if (entry.hasQuote) badges.appendChild(makeEl(doc, "span", "library-badge library-badge--quote", "摘录"));
      if (entry.hasComment) badges.appendChild(makeEl(doc, "span", "library-badge library-badge--note", "批注"));
    }
    head.appendChild(badges);
    var heading = makeEl(doc, "h3", "library-card-title");
    heading.appendChild(makeLink(doc, entry.url, entry.title || entry.slug, "library-card-link"));
    head.appendChild(heading);
    card.appendChild(head);

    if (entry.type === "saved") {
      var savedFoot = makeEl(doc, "footer", "library-card-foot");
      if (Array.isArray(entry.tags) && entry.tags.length) {
        var tagBox = makeEl(doc, "div", "library-card-tags");
        entry.tags.forEach(function (tag) {
          tagBox.appendChild(makeEl(doc, "span", "library-tag", "#" + tag));
        });
        savedFoot.appendChild(tagBox);
      }
      savedFoot.appendChild(makeLink(doc, entry.url, "阅读原文 →"));
      card.appendChild(savedFoot);
      return card;
    }

    if (entry.type === "progress") {
      var bar = makeEl(doc, "div", "library-progress");
      bar.setAttribute("role", "progressbar");
      bar.setAttribute("aria-valuemin", "0");
      bar.setAttribute("aria-valuemax", "100");
      bar.setAttribute("aria-valuenow", String(entry.percent));
      bar.setAttribute("aria-label", "阅读进度");
      var fill = makeEl(doc, "span", "library-progress-fill");
      fill.style.width = entry.percent + "%";
      bar.appendChild(fill);
      card.appendChild(bar);

      var progressFoot = makeEl(doc, "footer", "library-card-foot");
      progressFoot.appendChild(makeEl(doc, "span", "library-card-meta", "已读 " + entry.percent + "%"));
      progressFoot.appendChild(makeLink(doc, entry.url, "继续阅读 →"));
      card.appendChild(progressFoot);
      return card;
    }

    // 摘录与批注
    if (entry.quote) {
      var quote = makeEl(doc, "blockquote", "library-quote");
      quote.appendChild(makeEl(doc, "p", "library-quote-text", entry.quote));
      card.appendChild(quote);
    }
    if (entry.comment) {
      var comment = makeEl(doc, "div", "library-comment");
      comment.appendChild(makeEl(doc, "span", "library-comment-label", "批注"));
      comment.appendChild(makeEl(doc, "p", "library-comment-text", entry.comment));
      card.appendChild(comment);
    }
    var noteFoot = makeEl(doc, "footer", "library-card-foot");
    var lang = langLabel(entry.lang);
    if (lang) noteFoot.appendChild(makeEl(doc, "span", "library-card-meta", lang));
    noteFoot.appendChild(makeLink(doc, entry.url, "回到原文 →"));
    card.appendChild(noteFoot);
    return card;
  }

  function renderList(listEl, entries, doc) {
    if (typeof listEl.replaceChildren === "function") listEl.replaceChildren();
    else listEl.textContent = "";
    entries.forEach(function (entry) {
      listEl.appendChild(renderCard(entry, doc));
    });
  }

  function downloadFile(doc, win, filename, content, mime) {
    var BlobCtor = (win && win.Blob) || (typeof Blob !== "undefined" ? Blob : null);
    var urlApi = (win && win.URL) || (typeof URL !== "undefined" ? URL : null);
    if (!BlobCtor || !urlApi || typeof urlApi.createObjectURL !== "function") return false;
    var objectUrl = "";
    try {
      objectUrl = urlApi.createObjectURL(new BlobCtor([content], { type: mime + ";charset=utf-8" }));
    } catch (error) {
      return false;
    }
    var link = doc.createElement("a");
    link.setAttribute("href", objectUrl);
    link.setAttribute("download", filename);
    link.setAttribute("rel", "noopener");
    link.style.display = "none";
    var host = doc.body || doc.documentElement;
    if (!host || typeof host.appendChild !== "function" || typeof link.click !== "function") {
      if (typeof urlApi.revokeObjectURL === "function") {
        try { urlApi.revokeObjectURL(objectUrl); } catch (error) { /* 忽略 */ }
      }
      return false;
    }
    host.appendChild(link);
    link.click();
    if (link.parentNode && typeof link.parentNode.removeChild === "function") {
      link.parentNode.removeChild(link);
    }
    var release = function () {
      if (typeof urlApi.revokeObjectURL === "function") {
        try { urlApi.revokeObjectURL(objectUrl); } catch (error) { /* 忽略 */ }
      }
    };
    if (win && typeof win.setTimeout === "function") win.setTimeout(release, 1500);
    else if (typeof setTimeout === "function") setTimeout(release, 1500);
    return true;
  }

  /**
   * 挂载书房页。hub 为 [data-library-root] 元素；doc / win 便于测试注入。
   * 返回 { refresh } 以便外部在数据变化后手动刷新。
   */
  function mountHub(hub, doc, win) {
    if (!hub || !doc || typeof hub.querySelector !== "function") return null;
    var listEl = hub.querySelector("[data-library-list]");
    if (!listEl) return null;

    var emptyEl = hub.querySelector("[data-library-empty]");
    var emptyTitleEl = hub.querySelector("[data-library-empty-title]");
    var emptyHintEl = hub.querySelector("[data-library-empty-hint]");
    var statusEl = hub.querySelector("[data-library-status]");
    var searchEl = hub.querySelector("[data-library-search]");
    var clearEl = hub.querySelector("[data-library-clear]");
    var filterEls = toArray(hub.querySelectorAll("[data-library-filter]"));
    var exportEls = toArray(hub.querySelectorAll("[data-library-export]"));
    var countEls = {};
    toArray(hub.querySelectorAll("[data-library-count]")).forEach(function (node) {
      var key = node.getAttribute("data-library-count");
      if (key) countEls[key] = node;
    });

    var root = normalizeRoot(hub.getAttribute("data-library-root") || "");
    var storage = getStorage(win);
    var state = { filter: "all", query: "" };

    function setStatus(message) {
      if (statusEl) statusEl.textContent = message || "";
    }

    function currentEntries() {
      return collect(readStore(storage), catalogFromDocument(doc), { root: root });
    }

    function refresh() {
      var entries = currentEntries();
      var matched = search(entries, state.query, { filter: "all" });
      var visible = search(entries, state.query, { filter: state.filter });
      var matchedCounts = counts(matched);
      var totalCounts = counts(entries);

      Object.keys(countEls).forEach(function (key) {
        var value = matchedCounts[key];
        countEls[key].textContent = String(typeof value === "number" ? value : 0);
      });
      filterEls.forEach(function (button) {
        var active = (button.getAttribute("data-library-filter") || "all") === state.filter;
        if (active) button.classList.add("is-active");
        else button.classList.remove("is-active");
        button.setAttribute("aria-pressed", active ? "true" : "false");
      });

      renderList(listEl, visible, doc);
      listEl.hidden = visible.length === 0;
      if (emptyEl) {
        var isEmpty = visible.length === 0;
        emptyEl.hidden = !isEmpty;
        if (isEmpty) {
          if (totalCounts.all === 0) {
            if (emptyTitleEl) emptyTitleEl.textContent = "书房还是空的";
            if (emptyHintEl) {
              emptyHintEl.textContent =
                "去文章页收藏一篇，或在阅读时选中一段话做摘录、写一条批注，它们会出现在这里。";
            }
          } else {
            if (emptyTitleEl) emptyTitleEl.textContent = "没有找到匹配的内容";
            if (emptyHintEl) {
              emptyHintEl.textContent = state.query.trim()
                ? "换个关键词试试，或切回「全部」看看。"
                : "这一类暂时还是空的，切回「全部」看看别的。";
            }
          }
        }
      }
      return { entries: entries, visible: visible, matched: matchedCounts, total: totalCounts };
    }

    function exportEntries(kind) {
      var entries = currentEntries();
      if (!entries.length) {
        setStatus("书房里还没有可以导出的内容。");
        return;
      }
      var now = new Date();
      var stamp = fileStamp(now);
      var ok;
      if (kind === "json") {
        ok = downloadFile(
          doc,
          win,
          EXPORT_FILENAME_PREFIX + stamp + ".json",
          toJSON(entries, { now: now }),
          "application/json"
        );
        setStatus(ok ? "已导出 JSON，共 " + entries.length + " 条。" : "浏览器不支持直接下载，请换一个浏览器再试。");
      } else {
        ok = downloadFile(
          doc,
          win,
          EXPORT_FILENAME_PREFIX + stamp + ".md",
          toMarkdown(entries, { now: now }),
          "text/markdown"
        );
        setStatus(ok ? "已导出 Markdown，共 " + entries.length + " 条。" : "浏览器不支持直接下载，请换一个浏览器再试。");
      }
    }

    // 清空：第一次点击进入待确认状态（8 秒后自动取消），第二次点击才真正删除。
    var armed = false;
    var armTimer = 0;
    var clearLabel = clearEl ? clearEl.textContent : "";

    function disarmClear() {
      armed = false;
      if (armTimer && win && typeof win.clearTimeout === "function") win.clearTimeout(armTimer);
      armTimer = 0;
      if (!clearEl) return;
      clearEl.classList.remove("is-armed");
      clearEl.textContent = clearLabel;
    }

    function armClear() {
      armed = true;
      if (!clearEl) return;
      clearEl.classList.add("is-armed");
      clearEl.textContent = "再点一次确认清空";
      setStatus(
        "将清除本机的收藏、摘录、批注与阅读进度；主题、阅读偏好与评论凭证不受影响。再点一次按钮即可清空。"
      );
      if (win && typeof win.setTimeout === "function") {
        armTimer = win.setTimeout(disarmClear, 8000);
      }
    }

    if (searchEl) {
      var onSearch = function () {
        state.query = typeof searchEl.value === "string" ? searchEl.value : "";
        refresh();
      };
      searchEl.addEventListener("input", onSearch);
      searchEl.addEventListener("search", onSearch);
    }

    filterEls.forEach(function (button) {
      button.addEventListener("click", function () {
        var next = button.getAttribute("data-library-filter") || "all";
        if (state.filter === next) return;
        state.filter = next;
        setStatus("");
        refresh();
      });
    });

    exportEls.forEach(function (button) {
      button.addEventListener("click", function () {
        exportEntries(button.getAttribute("data-library-export") === "json" ? "json" : "md");
      });
    });

    if (clearEl) {
      clearEl.addEventListener("click", function () {
        if (!armed) {
          armClear();
          return;
        }
        disarmClear();
        var removed = clearLocal(storage);
        setStatus(
          removed > 0
            ? "已清空本机阅读数据，共移除 " + removed + " 项；主题与阅读偏好保持不变。"
            : "本机没有需要清空的阅读数据。"
        );
        refresh();
      });
      clearEl.addEventListener("blur", function () {
        if (armed) disarmClear();
      });
    }

    if (win && typeof win.addEventListener === "function") {
      // 其它标签页改了 localStorage，或页面从 bfcache 恢复时重新读取。
      win.addEventListener("storage", function () { refresh(); });
      win.addEventListener("pageshow", function () { refresh(); });
    }

    refresh();
    return { refresh: refresh, state: state };
  }

  /* ---------------------------------------------------------------------
     作品页：续读进度钩子
     --------------------------------------------------------------------- */

  function pickProgress(snapshot, slug, preferredLang) {
    if (!snapshot || snapshot.remember === false) return null;
    var candidates = snapshot.positions.filter(function (position) {
      return position.slug === slug;
    });
    if (!candidates.length) return null;
    var last = candidates.filter(function (position) {
      return position.key === snapshot.last;
    })[0];
    if (last) return last;
    if (preferredLang) {
      var preferred = candidates.filter(function (position) {
        return position.lang === preferredLang;
      })[0];
      if (preferred) return preferred;
    }
    return candidates.slice().sort(function (a, b) { return b.percent - a.percent; })[0];
  }

  /**
   * 填充作品页的 [data-work-progress]：读取 data-work-post / data-work-lang 对应的
   * 进度，写入「上次读到 N%」、进度条宽度并取消 hidden。没有进度时保持隐藏。
   * 返回填充的钩子数量。
   */
  function enhanceWorkPages(doc, win) {
    if (!doc || typeof doc.querySelectorAll !== "function") return 0;
    var hooks = toArray(doc.querySelectorAll("[data-work-progress]"));
    if (!hooks.length) return 0;
    var snapshot = readStore(getStorage(win));
    var filled = 0;
    hooks.forEach(function (hook) {
      var slug = hook.getAttribute("data-work-post") || "";
      var lang = hook.getAttribute("data-work-lang") || "";
      var progress = pickProgress(snapshot, slug, lang);
      if (!progress) {
        hook.hidden = true;
        return;
      }
      var label = hook.querySelector("[data-work-progress-label]");
      var fill = hook.querySelector("[data-work-progress-fill]");
      if (label) label.textContent = "上次读到 " + progress.percent + "%";
      if (fill && fill.style) fill.style.width = progress.percent + "%";
      hook.hidden = false;
      filled += 1;
    });
    return filled;
  }

  /* ---------------------------------------------------------------------
     初始化与导出
     --------------------------------------------------------------------- */

  function init() {
    if (typeof document === "undefined") return;
    var hub = document.querySelector("[data-library-root]");
    if (hub) mountHub(hub, document, window);
    if (document.querySelector("[data-work-progress]")) enhanceWorkPages(document, window);
  }

  var api = {
    version: "1.0",
    keys: {
      savedPrefix: SAVED_PREFIX,
      positionPrefix: POSITION_PREFIX,
      marginaliaPrefix: MARGINALIA_PREFIX,
      last: LAST_KEY,
      remember: REMEMBER_KEY
    },
    parseStored: parseStored,
    readStore: readStore,
    collect: collect,
    counts: counts,
    search: search,
    toMarkdown: toMarkdown,
    toJSON: toJSON,
    clearLocal: clearLocal,
    isLibraryKey: isLibraryKey,
    catalogFromDocument: catalogFromDocument,
    mount: mountHub,
    enhanceWorkPages: enhanceWorkPages,
    init: init
  };

  if (typeof window !== "undefined") window.LibraryHub = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
    else init();
  }
})();
