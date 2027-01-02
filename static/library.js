/*!
 * Edward's Notes · 书房 LibraryHub（V4.0，V4.2 增加本地导入恢复与英文运行时文案）
 *
 * 原生 JS，无依赖、无网络请求、无上传。读取 static/main.js 写入当前浏览器
 * localStorage 的阅读数据，在书房页（[data-library-root]）聚合展示，并支持
 * 搜索、按类型筛选、导出 Markdown / JSON、导入恢复（只读本机文件）与二次确认清空；在作品页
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
 * 导入恢复（V4.2）同样只写上面这几类书房键：文件由 <input type=file> + FileReader 在
 * 浏览器本地读取，不上传、不执行其中的任何内容；默认只补充缺失项，已有键 / 同 id 或
 * 同 quote+comment 的批注一律跳过并计数，绝不静默覆盖。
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

  // 导入恢复（V4.2）：只接受本页「导出 JSON」生成的格式；上限 2 MB，超出直接拒绝。
  var IMPORT_MAX_BYTES = 2 * 1024 * 1024;
  var IMPORT_MODES = ["fill", "merge"];
  var IMPORT_MODE_FILL = "fill";
  var IMPORT_MODE_MERGE = "merge";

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

  /* 运行时文案：默认中文（V4.0–V4.1 行为）；英文页面（<html lang="en"> 或预览面板的
     data-library-lang="en"）切英文。纯函数 importJSON / parseImport 用 options.lang。 */
  function translator(english) {
    return function (zh, en) {
      return english ? en : zh;
    };
  }

  var zhT = translator(false);

  function isEnglishCode(value) {
    return /^en\b/i.test(String(value == null ? "" : value).trim());
  }

  function utf8ByteLength(text) {
    var bytes = 0;
    for (var i = 0; i < text.length; i += 1) {
      var code = text.charCodeAt(i);
      if (code < 0x80) bytes += 1;
      else if (code < 0x800) bytes += 2;
      else if (
        code >= 0xd800 &&
        code <= 0xdbff &&
        i + 1 < text.length &&
        text.charCodeAt(i + 1) >= 0xdc00 &&
        text.charCodeAt(i + 1) <= 0xdfff
      ) {
        bytes += 4;
        i += 1;
      } else bytes += 3;
    }
    return bytes;
  }

  function formatMegabytes(bytes) {
    var mb = bytes / (1024 * 1024);
    return (Math.round(mb * 10) / 10).toFixed(1) + " MB";
  }

  // 短稳定哈希（FNV-1a 32 位）：只用于给缺少 id 的导入批注生成确定性的本地 id。
  function shortHash(text) {
    var hash = 2166136261;
    var value = String(text == null ? "" : text);
    for (var i = 0; i < value.length; i += 1) {
      hash ^= value.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(16);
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
        noteId: note.id,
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
      // 原始批注 id（数字时间戳或自定义字符串）：导入时据此恢复去重身份；旧导出没有该字段时
      // 由 importNoteId 从复合 id「note:<slug>:<lang>:<id>」里还原。
      out.noteId = entry.noteId || "";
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
     导入恢复（V4.2）：解析、校验、预览、去重与安全合并

     只接受本页「导出 JSON」生成的格式：
       {generator, version, exportedAt, counts, entries:[...]}
     也兼容没有 generator / version、但带 entries 数组的极简导出；其它 JSON 一律拒绝。
     合并只写书房键：saved:* / notes-position:* / marginalia:notes-position:* / notes-last。
     默认（fill）只补充缺失项；merge 模式也只把「新的」摘录 / 批注追加进已有的
     marginalia 数组。已存在的收藏 / 进度 / 批注内容永不改写；同 id 但内容不同、
     或同键不同值的条目计入「冲突」并跳过。全程不发起网络请求、不执行文件里的内容。
     --------------------------------------------------------------------- */

  function normalizeImportMode(mode) {
    return mode === IMPORT_MODE_MERGE ? IMPORT_MODE_MERGE : IMPORT_MODE_FILL;
  }

  function isUsableImportText(value, maxLength) {
    return (
      typeof value === "string" &&
      value.length > 0 &&
      value.length <= maxLength &&
      !/[\u0000-\u001f\u007f]/.test(value)
    );
  }

  // 从导出条目里还原原始批注 id：优先 noteId；旧导出从复合 id 里剥离前缀与去重后缀。
  function importNoteId(raw, slug, lang) {
    var candidate = "";
    if (typeof raw.noteId === "string" || typeof raw.noteId === "number") {
      candidate = String(raw.noteId).trim();
    } else if (typeof raw.id === "string" || typeof raw.id === "number") {
      candidate = String(raw.id).trim();
      var prefix = "note:" + slug + ":" + lang + ":";
      if (candidate.indexOf(prefix) === 0) candidate = candidate.slice(prefix.length);
      candidate = candidate.replace(/~\d+$/, "");
    }
    return candidate;
  }

  // 把文件里的一条 entry 规整成可导入项；不认识 / 缺关键字段的返回 null（计入 invalid）。
  function normalizeImportEntry(raw) {
    if (!isPlainObject(raw)) return null;
    var type = raw.type;
    var slug = typeof raw.slug === "string" ? raw.slug.trim() : "";
    if (type === "saved") {
      if (!isUsableSlug(slug)) return null;
      return { type: "saved", slug: slug, key: SAVED_PREFIX + slug };
    }
    if (type === "progress") {
      var lang = typeof raw.lang === "string" ? raw.lang.trim() : "";
      if (!isUsableSlug(slug) || !isUsableSlug(lang)) return null;
      var percent = toFiniteNumber(raw.percent, NaN);
      if (!Number.isFinite(percent) || percent <= 0 || percent >= 100) return null;
      var value = {
        index: Math.trunc(toFiniteNumber(raw.index, 0)),
        fraction: Math.min(1, Math.max(0, toFiniteNumber(raw.fraction, 0))),
        percent: Math.min(99, Math.max(1, Math.round(percent)))
      };
      return {
        type: "progress",
        slug: slug,
        lang: lang,
        key: POSITION_PREFIX + slug + ":" + lang,
        value: value,
        last: raw.last === true
      };
    }
    if (type === "note") {
      var noteLang = typeof raw.lang === "string" ? raw.lang.trim() : "";
      if (!isUsableSlug(slug) || !isUsableSlug(noteLang)) return null;
      var quote = firstText(raw.quote, raw.text, raw.excerpt);
      var comment = firstText(raw.comment, raw.note, raw.annotation);
      if (!quote && !comment) return null;
      var lead = firstText(raw.lead);
      var noteId = importNoteId(raw, slug, noteLang);
      if (!isUsableImportText(noteId, 200)) noteId = "";
      if (!noteId) {
        // 手写 / 极简导出没有 id：用内容生成确定性的本地 id，重复导入仍能按 quote+comment 去重。
        noteId = "imp-" + shortHash(slug + "\u0000" + noteLang + "\u0000" + quote + "\u0000" + comment);
      }
      return {
        type: "note",
        slug: slug,
        lang: noteLang,
        key: MARGINALIA_PREFIX + slug + ":" + noteLang,
        note: {
          id: noteId,
          quote: quote,
          comment: comment,
          lead: lead,
          index: Math.trunc(toFiniteNumber(raw.index, 0)),
          fraction: Math.min(1, Math.max(0, toFiniteNumber(raw.fraction, 0)))
        }
      };
    }
    return null;
  }

  /**
   * 解析并校验导入文本（不读写 storage，纯函数）。
   * options: {lang: "zh"|"en", maxBytes, bytes}。返回 {ok, errors, data}。
   * data: {version, exportedAt, items, total, invalid, byType:{saved,notes,progress}, last}。
   */
  function parseImport(text, options) {
    options = options || {};
    var T = translator(options.lang === "en");
    function fail(message) {
      return { ok: false, errors: [message], data: null };
    }

    var maxBytes = toFiniteNumber(options.maxBytes, IMPORT_MAX_BYTES);
    if (!(maxBytes > 0)) maxBytes = IMPORT_MAX_BYTES;

    if (typeof text !== "string") {
      return fail(T("无法读取文件内容，请重新选择书房导出的 JSON 文件。", "Could not read the file. Please choose the JSON file exported from the study again."));
    }
    var source = text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
    if (!source.trim()) {
      return fail(T("文件是空的，没有可导入的内容。", "The file is empty, so there is nothing to import."));
    }
    var reported = toFiniteNumber(options.bytes, NaN);
    var size = utf8ByteLength(source);
    if (Number.isFinite(reported) && reported > size) size = reported;
    if (size > maxBytes) {
      return fail(
        T(
          "文件太大（约 " + formatMegabytes(size) + "），超过 " + formatMegabytes(maxBytes) + " 的大小上限，已拒绝导入。请只导出需要的书房数据后再试。",
          "The file is too large (about " + formatMegabytes(size) + "), over the " + formatMegabytes(maxBytes) + " limit, so it was rejected. Export only the study data you need and try again."
        )
      );
    }

    var root;
    try {
      root = JSON.parse(source);
    } catch (error) {
      return fail(T("文件不是合法的 JSON，无法读取。请确认选择的是书房导出的 .json 文件，且内容没有被改动。", "The file is not valid JSON. Please make sure it is a .json file exported from the study and that its contents were not changed."));
    }
    if (!isPlainObject(root)) {
      return fail(T("文件内容不是书房导出格式：顶层应为 JSON 对象。", "This is not a study export: the top level should be a JSON object."));
    }
    if (root.generator !== undefined && root.generator !== null && root.generator !== GENERATOR) {
      return fail(T("这不是书房导出的文件（generator 不匹配）。请选择由「导出 JSON」生成的文件。", "This file was not exported from the study (generator mismatch). Please choose a file created by “Export JSON”."));
    }
    if (!Array.isArray(root.entries)) {
      return fail(T("文件缺少 entries 数组，不是书房导出格式。", "The file has no entries array, so it is not a study export."));
    }

    var version = root.version;
    if (version === undefined) {
      // 极简导出（只有 entries 数组）没有版本号，按当前版本处理。
      version = EXPORT_VERSION;
    } else if (typeof version !== "number" || !Number.isFinite(version) || Math.floor(version) !== version) {
      return fail(T("无法识别的导出版本（version 字段应为整数），已拒绝导入。", "Unrecognised export version (the version field should be an integer); the import was rejected."));
    } else if (version > EXPORT_VERSION) {
      return fail(
        T(
          "这个文件来自更新版本的书房导出（version " + version + "），当前页面只支持 version " + EXPORT_VERSION + "，已拒绝导入。请更新页面后再试。",
          "This file comes from a newer study export (version " + version + "), while this page only supports version " + EXPORT_VERSION + ". Update the page and try again."
        )
      );
    } else if (version < EXPORT_VERSION) {
      return fail(
        T(
          "这个文件来自旧版本的书房导出（version " + version + "），当前页面只支持 version " + EXPORT_VERSION + "，已拒绝导入。请在当前页面重新导出后再试。",
          "This file comes from an older study export (version " + version + "), while this page only supports version " + EXPORT_VERSION + ". Export again from this page and try again."
        )
      );
    }

    var items = [];
    var invalid = 0;
    var byType = { saved: 0, notes: 0, progress: 0 };
    var last = "";
    for (var i = 0; i < root.entries.length; i += 1) {
      var item = normalizeImportEntry(root.entries[i]);
      if (!item) {
        invalid += 1;
        continue;
      }
      items.push(item);
      if (item.type === "saved") byType.saved += 1;
      else if (item.type === "progress") {
        byType.progress += 1;
        if (item.last && !last) last = item.key;
      } else byType.notes += 1;
    }
    return {
      ok: true,
      errors: [],
      data: {
        version: version,
        exportedAt: typeof root.exportedAt === "string" ? root.exportedAt : "",
        items: items,
        total: items.length,
        invalid: invalid,
        byType: byType,
        last: last
      }
    };
  }

  function importNoteFields(raw) {
    if (!isPlainObject(raw)) return { id: "", quote: "", comment: "" };
    var id = "";
    if (typeof raw.id === "string") id = raw.id.trim();
    else if (typeof raw.id === "number" && Number.isFinite(raw.id)) id = String(raw.id);
    return {
      id: id,
      quote: firstText(raw.quote, raw.text, raw.excerpt),
      comment: firstText(raw.comment, raw.note, raw.annotation)
    };
  }

  function sameImportedNote(a, b) {
    return a.id === b.id && a.quote === b.quote && a.comment === b.comment;
  }

  // 两条批注是否指向同一条：同 id，或同 quote + comment（兼容旧数据 / 手写导出）。
  function notesMatch(existingRaw, incoming) {
    var existing = importNoteFields(existingRaw);
    if (incoming.id && existing.id && incoming.id === existing.id) return true;
    return (
      Boolean(incoming.quote || incoming.comment) &&
      existing.quote === incoming.quote &&
      existing.comment === incoming.comment
    );
  }

  /**
   * 把一批待导入批注合并进某个 marginalia 键。
   * existingRaw 为当前存储里的原始字符串（null 表示键不存在）；mode 为 "fill" | "merge"。
   * 返回 {add:[...], duplicate, conflict, existing:[...], valid}。
   * 已有数组里的元素原样保留；只有 add 里的新批注会被追加。同 id 不同内容计入 conflict。
   */
  function mergeNotes(existingRaw, incoming, mode) {
    var list = Array.isArray(incoming) ? incoming : [];
    var result = { add: [], duplicate: 0, conflict: 0, existing: [], valid: true };
    var hasExisting = existingRaw !== null && existingRaw !== undefined;
    var existing = [];
    if (hasExisting) {
      var parsed = parseStored(existingRaw);
      if (Array.isArray(parsed)) existing = parsed;
      else {
        // 已有键不是数组：数据形态异常，一律不碰、不覆盖，全部计入冲突。
        result.valid = false;
        result.conflict = list.length;
        return result;
      }
    }
    result.existing = existing;
    var fillOnly = mode !== IMPORT_MODE_MERGE;
    for (var i = 0; i < list.length; i += 1) {
      var note = list[i];
      var matched = null;
      var j;
      for (j = 0; j < existing.length; j += 1) {
        if (notesMatch(existing[j], note)) {
          matched = existing[j];
          break;
        }
      }
      if (!matched) {
        for (j = 0; j < result.add.length; j += 1) {
          if (notesMatch(result.add[j], note)) {
            matched = result.add[j];
            break;
          }
        }
      }
      if (matched) {
        if (sameImportedNote(importNoteFields(matched), note)) result.duplicate += 1;
        else result.conflict += 1;
        continue;
      }
      if (hasExisting && fillOnly) {
        // 仅补充缺失项：这个批注键已存在，即使内容不同也不追加（计入冲突，不覆盖）。
        result.conflict += 1;
        continue;
      }
      result.add.push(note);
    }
    return result;
  }

  function samePositionValue(existingRaw, slug, lang, key, wanted) {
    var current = normalizePosition(parseStored(existingRaw), slug, lang, key);
    if (!current) return false;
    return (
      current.percent === wanted.percent &&
      current.index === wanted.index &&
      Math.abs(current.fraction - wanted.fraction) < 1e-9
    );
  }

  /**
   * 针对当前 storage 生成合并计划（不写入）。
   * 返回 {mode, stats, ops, last}；stats.add + stats.skip === stats.total（不含 invalid）。
   * stats.conflict 是 stats.skip 的子集；last.action ∈ add | duplicate | conflict | none。
   */
  function planImportItems(items, storage, options) {
    options = options || {};
    var mode = normalizeImportMode(options.mode);
    var last = typeof options.last === "string" ? options.last : "";
    var list = Array.isArray(items) ? items : [];
    var stats = {
      total: list.length,
      add: 0,
      skip: 0,
      conflict: 0,
      addByType: { saved: 0, notes: 0, progress: 0 },
      skipByType: { saved: 0, notes: 0, progress: 0 },
      conflictByType: { saved: 0, notes: 0, progress: 0 }
    };
    var ops = [];
    var noteGroups = {};
    var noteOrder = [];

    function mark(type, outcome) {
      if (outcome === "add") {
        stats.add += 1;
        stats.addByType[type] += 1;
        return;
      }
      stats.skip += 1;
      stats.skipByType[type] += 1;
      if (outcome === "conflict") {
        stats.conflict += 1;
        stats.conflictByType[type] += 1;
      }
    }

    list.forEach(function (item) {
      if (item.type === "note") {
        if (!Object.prototype.hasOwnProperty.call(noteGroups, item.key)) {
          noteGroups[item.key] = { key: item.key, notes: [] };
          noteOrder.push(item.key);
        }
        noteGroups[item.key].notes.push(item.note);
        return;
      }
      var existingRaw = readItem(storage, item.key);
      if (existingRaw === null || existingRaw === undefined) {
        if (item.type === "saved") {
          ops.push({ kind: "saved", key: item.key, value: "true", add: 1, skip: 0, conflict: 0 });
        } else {
          ops.push({ kind: "progress", key: item.key, value: JSON.stringify(item.value), add: 1, skip: 0, conflict: 0 });
        }
        mark(item.type, "add");
        return;
      }
      var same = false;
      if (item.type === "saved") same = Boolean(parseStored(existingRaw));
      else same = samePositionValue(existingRaw, item.slug, item.lang, item.key, item.value);
      mark(item.type, same ? "duplicate" : "conflict");
    });

    noteOrder.forEach(function (key) {
      var group = noteGroups[key];
      var merged = mergeNotes(readItem(storage, key), group.notes, mode);
      stats.add += merged.add.length;
      stats.addByType.notes += merged.add.length;
      stats.skip += merged.duplicate + merged.conflict;
      stats.skipByType.notes += merged.duplicate + merged.conflict;
      stats.conflict += merged.conflict;
      stats.conflictByType.notes += merged.conflict;
      if (merged.add.length) {
        ops.push({
          kind: "notes",
          key: key,
          notes: group.notes,
          mode: mode,
          add: merged.add.length,
          skip: merged.duplicate + merged.conflict,
          conflict: merged.conflict
        });
      }
    });

    var lastPlan = { present: Boolean(last), action: "none", key: last };
    if (last) {
      var currentLast = readItem(storage, LAST_KEY);
      if (currentLast === null || currentLast === undefined) {
        lastPlan.action = "add";
        ops.push({ kind: "last", key: LAST_KEY, value: JSON.stringify(last), add: 0, skip: 0, conflict: 0 });
      } else if (parseStored(currentLast) === last) {
        lastPlan.action = "duplicate";
      } else {
        lastPlan.action = "conflict";
      }
    }
    return { mode: mode, stats: stats, ops: ops, last: lastPlan };
  }

  /**
   * 解析 + 校验 + 预览（不写入 storage）。返回 {ok, errors, preview}。
   * preview: {lang, mode, version, exportedAt, total, byType, add, skip, conflict, invalid,
   *           addByType, skipByType, conflictByType, last:{present,action}, items, lastKey}。
   * 校验失败时 preview 为 null，storage 不会被改动。
   */
  function previewImport(text, storage, options) {
    options = options || {};
    var parsed = parseImport(text, options);
    if (!parsed.ok) return { ok: false, errors: parsed.errors, preview: null, applied: null };
    var data = parsed.data;
    var plan = planImportItems(data.items, storage, { mode: options.mode, last: data.last });
    var stats = plan.stats;
    var preview = {
      lang: options.lang === "en" ? "en" : "zh",
      mode: plan.mode,
      version: data.version,
      exportedAt: data.exportedAt,
      total: stats.total,
      byType: { saved: data.byType.saved, notes: data.byType.notes, progress: data.byType.progress },
      add: stats.add,
      skip: stats.skip,
      conflict: stats.conflict,
      invalid: data.invalid,
      addByType: stats.addByType,
      skipByType: stats.skipByType,
      conflictByType: stats.conflictByType,
      last: { present: plan.last.present, action: plan.last.action },
      items: data.items,
      lastKey: data.last
    };
    return { ok: true, errors: [], preview: preview, applied: null };
  }

  /**
   * 按预览写入 storage（只写书房键）。写入前会按当前 storage 重新核对一遍，
   * 已存在的键 / 批注不覆盖；任何一次写入抛错都会回滚本次写入的新键。
   * 返回 {ok, errors, applied}；applied: {added, skipped, conflicts, invalid,
   * addByType:{saved,notes,progress}, keys, last, changed, rolledBack}。
   */
  function applyImport(preview, storage) {
    var english = Boolean(preview && preview.lang === "en");
    var T = translator(english);
    var result = {
      ok: false,
      errors: [],
      applied: {
        added: 0,
        skipped: 0,
        conflicts: 0,
        invalid: 0,
        addByType: { saved: 0, notes: 0, progress: 0 },
        keys: [],
        last: "none",
        changed: false,
        rolledBack: false
      }
    };
    if (!preview || !Array.isArray(preview.items)) {
      result.errors.push(T("没有可导入的预览数据，请重新选择文件。", "No import preview is available. Please choose the file again."));
      return result;
    }
    if (!storage) {
      result.errors.push(T("当前浏览器无法使用本机存储（可能处于隐私模式），没有写入任何数据。", "Local storage is unavailable in this browser (private mode?), so nothing was written."));
      return result;
    }
    var applied = result.applied;
    applied.invalid = toFiniteNumber(preview.invalid, 0);
    var mode = normalizeImportMode(preview.mode);
    var plan = planImportItems(preview.items, storage, {
      mode: mode,
      last: typeof preview.lastKey === "string" ? preview.lastKey : ""
    });
    applied.last = plan.last.action === "add" ? "none" : plan.last.action;
    // 计划里已经判定为跳过 / 冲突的条目不会出现在 ops 中，这里先计入；
    // 下面执行 ops 时再按「写入前的实际状态」修正（正常情况下修正量为 0）。
    applied.skipped = plan.stats.skip;
    applied.conflicts = plan.stats.conflict;
    // 记录每次写入前的旧值：回滚时把「已有键」恢复成旧值，而不是把旧数据删掉。
    var written = [];

    function write(key, value) {
      var previous = readItem(storage, key);
      if (typeof storage.setItem === "function") storage.setItem(key, value);
      else storage[key] = value;
      written.push({ key: key, previous: previous });
    }

    try {
      plan.ops.forEach(function (op) {
        if (op.kind === "notes") {
          var merged = mergeNotes(readItem(storage, op.key), op.notes, mode);
          applied.skipped += merged.duplicate + merged.conflict - (op.skip || 0);
          applied.conflicts += merged.conflict - (op.conflict || 0);
          if (!merged.add.length) return;
          write(op.key, JSON.stringify(merged.existing.concat(merged.add)));
          applied.added += merged.add.length;
          applied.addByType.notes += merged.add.length;
          applied.keys.push(op.key);
          return;
        }
        var existing = readItem(storage, op.key);
        if (existing !== null && existing !== undefined) {
          // 预览之后本机数据又变了：不覆盖，按跳过 / 冲突处理。
          applied.skipped += 1;
          if (op.kind === "saved") {
            if (!parseStored(existing)) applied.conflicts += 1;
          } else if (op.kind === "progress") {
            applied.conflicts += 1;
          } else if (op.kind === "last") {
            if (parseStored(existing) !== parseStored(op.value)) applied.conflicts += 1;
          }
          return;
        }
        write(op.key, op.value);
        if (op.kind === "saved") {
          applied.added += 1;
          applied.addByType.saved += 1;
        } else if (op.kind === "progress") {
          applied.added += 1;
          applied.addByType.progress += 1;
        } else if (op.kind === "last") {
          applied.last = "added";
        }
        applied.keys.push(op.key);
      });
    } catch (error) {
      // 写入失败（配额不足 / 隐私模式）：回滚本次写入的新键，原有数据保持不动。
      written.forEach(function (entry) {
        try {
          if (entry.previous === null || entry.previous === undefined) {
            if (typeof storage.removeItem === "function") storage.removeItem(entry.key);
            else delete storage[entry.key];
          } else if (typeof storage.setItem === "function") {
            storage.setItem(entry.key, entry.previous);
          } else {
            storage[entry.key] = entry.previous;
          }
        } catch (ignored) {
          /* 单个键回滚失败不影响其它键。 */
        }
      });
      result.applied = {
        added: 0,
        skipped: 0,
        conflicts: 0,
        invalid: applied.invalid,
        addByType: { saved: 0, notes: 0, progress: 0 },
        keys: [],
        last: "none",
        changed: false,
        rolledBack: true
      };
      result.errors.push(T("写入本机存储失败（可能空间不足或处于隐私模式），已回滚，原有数据没有变化。", "Writing to local storage failed (quota or private mode). Changes were rolled back and existing data is unchanged."));
      return result;
    }
    applied.changed = applied.added > 0 || applied.last === "added";
    result.ok = true;
    return result;
  }

  /**
   * 一步完成导入：校验 → 预览 → 写入。纯函数（只读写传入的 storage），不碰 DOM / 网络。
   * 返回 {ok, errors, preview, applied}；任何校验失败都不会改动 storage（applied 为 null）。
   * options: {mode: "fill"|"merge"（默认 fill）, lang: "zh"|"en", bytes, maxBytes}。
   */
  function importJSON(text, storage, options) {
    options = options || {};
    var prepared = previewImport(text, storage, options);
    if (!prepared.ok) {
      return { ok: false, errors: prepared.errors, preview: null, applied: null };
    }
    var outcome = applyImport(prepared.preview, storage);
    return {
      ok: outcome.ok,
      errors: outcome.errors,
      preview: prepared.preview,
      applied: outcome.applied
    };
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

  function renderCard(entry, doc, t) {
    var T = typeof t === "function" ? t : zhT;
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
      badges.appendChild(makeEl(doc, "span", "library-badge", T("收藏", "Saved")));
    } else if (entry.type === "progress") {
      badges.appendChild(makeEl(doc, "span", "library-badge", T("阅读进度", "Reading progress")));
      if (entry.last) {
        badges.appendChild(makeEl(doc, "span", "library-badge library-badge--soft", T("最近阅读", "Last read")));
      }
    } else {
      if (entry.hasQuote) badges.appendChild(makeEl(doc, "span", "library-badge library-badge--quote", T("摘录", "Excerpt")));
      if (entry.hasComment) badges.appendChild(makeEl(doc, "span", "library-badge library-badge--note", T("批注", "Note")));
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
      savedFoot.appendChild(makeLink(doc, entry.url, T("阅读原文 →", "Read post →")));
      card.appendChild(savedFoot);
      return card;
    }

    if (entry.type === "progress") {
      var bar = makeEl(doc, "div", "library-progress");
      bar.setAttribute("role", "progressbar");
      bar.setAttribute("aria-valuemin", "0");
      bar.setAttribute("aria-valuemax", "100");
      bar.setAttribute("aria-valuenow", String(entry.percent));
      bar.setAttribute("aria-label", T("阅读进度", "Reading progress"));
      var fill = makeEl(doc, "span", "library-progress-fill");
      fill.style.width = entry.percent + "%";
      bar.appendChild(fill);
      card.appendChild(bar);

      var progressFoot = makeEl(doc, "footer", "library-card-foot");
      progressFoot.appendChild(
        makeEl(doc, "span", "library-card-meta", T("已读 " + entry.percent + "%", entry.percent + "% read"))
      );
      progressFoot.appendChild(makeLink(doc, entry.url, T("继续阅读 →", "Continue reading →")));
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
      comment.appendChild(makeEl(doc, "span", "library-comment-label", T("批注", "Note")));
      comment.appendChild(makeEl(doc, "p", "library-comment-text", entry.comment));
      card.appendChild(comment);
    }
    var noteFoot = makeEl(doc, "footer", "library-card-foot");
    var lang = langLabel(entry.lang);
    if (lang) noteFoot.appendChild(makeEl(doc, "span", "library-card-meta", lang));
    noteFoot.appendChild(makeLink(doc, entry.url, T("回到原文 →", "Back to post →")));
    card.appendChild(noteFoot);
    return card;
  }

  function renderList(listEl, entries, doc, t) {
    if (typeof listEl.replaceChildren === "function") listEl.replaceChildren();
    else listEl.textContent = "";
    entries.forEach(function (entry) {
      listEl.appendChild(renderCard(entry, doc, t));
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
  // 书房页语言：优先预览面板上的 data-library-lang（library.py 按 lang 输出），
  // 其次 <html lang>；默认中文。
  function hubEnglish(hub, doc) {
    var attr = "";
    try {
      var panel = typeof hub.querySelector === "function" ? hub.querySelector("[data-library-import-panel]") : null;
      if (panel && typeof panel.getAttribute === "function") attr = panel.getAttribute("data-library-lang") || "";
    } catch (error) {
      attr = "";
    }
    if (!attr) {
      try {
        attr = (doc && doc.documentElement && doc.documentElement.lang) || "";
      } catch (error) {
        attr = "";
      }
    }
    return isEnglishCode(attr);
  }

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
    var english = hubEnglish(hub, doc);
    var T = translator(english);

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

      renderList(listEl, visible, doc, T);
      listEl.hidden = visible.length === 0;
      if (emptyEl) {
        var isEmpty = visible.length === 0;
        emptyEl.hidden = !isEmpty;
        if (isEmpty) {
          if (totalCounts.all === 0) {
            if (emptyTitleEl) emptyTitleEl.textContent = T("书房还是空的", "The study is empty");
            if (emptyHintEl) {
              emptyHintEl.textContent = T(
                "去文章页收藏一篇，或在阅读时选中一段话做摘录、写一条批注，它们会出现在这里。",
                "Save a post from any article, or select a passage while reading to add an excerpt or a note. They will show up here."
              );
            }
          } else {
            if (emptyTitleEl) emptyTitleEl.textContent = T("没有找到匹配的内容", "Nothing matched your search");
            if (emptyHintEl) {
              emptyHintEl.textContent = state.query.trim()
                ? T("换个关键词试试，或切回「全部」看看。", "Try another keyword, or switch back to “All”.")
                : T("这一类暂时还是空的，切回「全部」看看别的。", "Nothing in this category yet. Switch back to “All” to see the rest.");
            }
          }
        }
      }
      return { entries: entries, visible: visible, matched: matchedCounts, total: totalCounts };
    }

    function exportEntries(kind) {
      var entries = currentEntries();
      if (!entries.length) {
        setStatus(T("书房里还没有可以导出的内容。", "There is nothing in the study to export yet."));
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
        setStatus(
          ok
            ? T("已导出 JSON，共 " + entries.length + " 条。", "Exported JSON with " + entries.length + " entries.")
            : T("浏览器不支持直接下载，请换一个浏览器再试。", "This browser cannot download files directly. Please try another browser.")
        );
      } else {
        ok = downloadFile(
          doc,
          win,
          EXPORT_FILENAME_PREFIX + stamp + ".md",
          toMarkdown(entries, { now: now }),
          "text/markdown"
        );
        setStatus(
          ok
            ? T("已导出 Markdown，共 " + entries.length + " 条。", "Exported Markdown with " + entries.length + " entries.")
            : T("浏览器不支持直接下载，请换一个浏览器再试。", "This browser cannot download files directly. Please try another browser.")
        );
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
      clearEl.textContent = T("再点一次确认清空", "Click again to clear");
      setStatus(
        T(
          "将清除本机的收藏、摘录、批注与阅读进度；主题、阅读偏好与评论凭证不受影响。再点一次按钮即可清空。",
          "This will clear saved posts, excerpts, notes and reading progress on this device. Theme, reading preferences and comment tokens are left untouched. Click the button again to clear."
        )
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
            ? T(
                "已清空本机阅读数据，共移除 " + removed + " 项；主题与阅读偏好保持不变。",
                "Cleared local reading data: " + removed + " items removed. Theme and reading preferences are unchanged."
              )
            : T("本机没有需要清空的阅读数据。", "There is no local reading data to clear.")
        );
        refresh();
      });
      clearEl.addEventListener("blur", function () {
        if (armed) disarmClear();
      });
    }

    /* ---- 导入恢复（V4.2）：本机文件 → 预览 → 确认写入 ---------------------- */
    var importBtn = hub.querySelector("[data-library-import]");
    var importInput = hub.querySelector("[data-library-import-input]");
    var importPanel = hub.querySelector("[data-library-import-panel]");
    var importFileEl = hub.querySelector("[data-library-import-file]");
    var importConfirmEl = hub.querySelector("[data-library-import-confirm]");
    var importCancelEl = hub.querySelector("[data-library-import-cancel]");
    var importModeEls = toArray(hub.querySelectorAll("[data-library-import-mode]"));
    var importCountEls = {};
    toArray(hub.querySelectorAll("[data-library-import-count]")).forEach(function (node) {
      var key = node.getAttribute("data-library-import-count");
      if (key) importCountEls[key] = node;
    });
    var pendingImport = null;

    function importLang() {
      return english ? "en" : "zh";
    }

    function hideImportPanel() {
      if (importPanel) importPanel.hidden = true;
    }

    function renderImportPreview(preview, fileName) {
      if (!importPanel || !preview) return;
      var values = {
        total: preview.total,
        saved: preview.byType.saved,
        notes: preview.byType.notes,
        progress: preview.byType.progress,
        add: preview.add,
        skip: preview.skip,
        conflict: preview.conflict
      };
      Object.keys(values).forEach(function (key) {
        if (importCountEls[key]) importCountEls[key].textContent = String(values[key]);
      });
      if (importFileEl) importFileEl.textContent = fileName ? T("文件：", "File: ") + fileName : "";
      importModeEls.forEach(function (radio) {
        radio.checked = (radio.value === "merge" ? "merge" : "fill") === preview.mode;
      });
      importPanel.hidden = false;
    }

    function importSummaryMessage(applied) {
      var text = T(
        "已导入：新增 " + applied.added + " 条，跳过 " + applied.skipped + " 条",
        "Imported: " + applied.added + " added, " + applied.skipped + " skipped"
      );
      if (applied.conflicts) {
        text += T("（其中冲突 " + applied.conflicts + " 条）", " (" + applied.conflicts + " conflicts)");
      }
      if (applied.invalid) {
        text += T("；无效条目 " + applied.invalid + " 条未导入", "; " + applied.invalid + " invalid entries ignored");
      }
      if (applied.last === "added") {
        text += T("；最近阅读标记已更新", "; last-read marker updated");
      } else if (applied.last === "conflict") {
        text += T("；最近阅读标记保持原样（冲突未覆盖）", "; last-read marker kept as it was (conflict, not overwritten)");
      }
      text += T("。", ".");
      return text;
    }

    function handleImportText(text, name, size) {
      var prepared = previewImport(text, storage, { lang: importLang(), bytes: size });
      if (!prepared.ok) {
        pendingImport = null;
        hideImportPanel();
        setStatus(prepared.errors.join(" "));
        return;
      }
      pendingImport = { text: text, name: name || "", size: size };
      renderImportPreview(prepared.preview, pendingImport.name);
      setStatus(
        T(
          "已读取文件，尚未写入任何数据。核对预览后点「确认导入」。",
          "The file has been read and nothing has been written yet. Check the preview, then choose “Confirm import”."
        )
      );
    }

    if (importBtn && importInput) {
      importBtn.addEventListener("click", function () {
        pendingImport = null;
        hideImportPanel();
        try {
          importInput.click();
        } catch (error) {
          setStatus(
            T(
              "当前浏览器无法打开文件选择框，请换一个浏览器再试。",
              "This browser could not open the file picker. Please try another browser."
            )
          );
        }
      });
      importInput.addEventListener("change", function () {
        var file = importInput.files && importInput.files.length ? importInput.files[0] : null;
        if (!file) return;
        var name = typeof file.name === "string" ? file.name : "";
        var size = typeof file.size === "number" ? file.size : NaN;
        // 先按文件大小粗筛；读取后 parseImport 还会按 UTF-8 字节数再校验一次。
        if (Number.isFinite(size) && size > IMPORT_MAX_BYTES) {
          pendingImport = null;
          hideImportPanel();
          setStatus(
            T(
              "文件太大（约 " + formatMegabytes(size) + "），超过 " + formatMegabytes(IMPORT_MAX_BYTES) + " 的大小上限，已拒绝导入。本机数据没有变化。",
              "The file is too large (about " + formatMegabytes(size) + "), over the " + formatMegabytes(IMPORT_MAX_BYTES) + " limit, so it was rejected. Nothing changed."
            )
          );
          try {
            importInput.value = "";
          } catch (error) {
            /* 忽略 */
          }
          return;
        }
        var Reader = (win && win.FileReader) || (typeof FileReader !== "undefined" ? FileReader : null);
        if (!Reader) {
          pendingImport = null;
          hideImportPanel();
          setStatus(
            T(
              "当前浏览器不支持读取本地文件，请换一个浏览器再试。",
              "This browser cannot read local files. Please try another browser."
            )
          );
          return;
        }
        try {
          var reader = new Reader();
          reader.onload = function () {
            handleImportText(typeof reader.result === "string" ? reader.result : "", name, size);
          };
          reader.onerror = function () {
            pendingImport = null;
            hideImportPanel();
            setStatus(
              T(
                "读取文件失败，本机数据没有变化。请确认文件没有被其它程序占用后重试。",
                "Reading the file failed. Nothing changed. Make sure no other program is using the file and try again."
              )
            );
          };
          reader.readAsText(file, "utf-8");
        } catch (error) {
          pendingImport = null;
          hideImportPanel();
          setStatus(T("读取文件失败，本机数据没有变化。", "Reading the file failed. Nothing changed."));
        }
        // 允许连续选择同一个文件。
        try {
          importInput.value = "";
        } catch (error) {
          /* 忽略 */
        }
      });
    } else if (importBtn) {
      importBtn.addEventListener("click", function () {
        setStatus(
          T("这个页面缺少文件选择控件，无法导入。", "This page has no file input, so importing is unavailable.")
        );
      });
    }

    importModeEls.forEach(function (radio) {
      radio.addEventListener("change", function () {
        if (!radio.checked || !pendingImport) return;
        var mode = radio.value === "merge" ? "merge" : "fill";
        var prepared = previewImport(pendingImport.text, storage, {
          lang: importLang(),
          mode: mode,
          bytes: pendingImport.size
        });
        if (!prepared.ok) {
          pendingImport = null;
          hideImportPanel();
          setStatus(prepared.errors.join(" "));
          return;
        }
        renderImportPreview(prepared.preview, pendingImport.name);
        setStatus(T("已切换合并方式，尚未写入任何数据。", "Merge mode changed; nothing has been written yet."));
      });
    });

    if (importConfirmEl) {
      importConfirmEl.addEventListener("click", function () {
        if (!pendingImport) {
          hideImportPanel();
          return;
        }
        var mode = "fill";
        importModeEls.forEach(function (radio) {
          if (radio.checked) mode = radio.value === "merge" ? "merge" : "fill";
        });
        var outcome = importJSON(pendingImport.text, storage, {
          lang: importLang(),
          mode: mode,
          bytes: pendingImport.size
        });
        if (!outcome.ok) {
          setStatus(outcome.errors.join(" "));
          return;
        }
        pendingImport = null;
        hideImportPanel();
        setStatus(importSummaryMessage(outcome.applied));
        refresh();
      });
    }

    if (importCancelEl) {
      importCancelEl.addEventListener("click", function () {
        pendingImport = null;
        hideImportPanel();
        setStatus(T("已取消导入，本机数据没有变化。", "Import cancelled. Nothing changed."));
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
    var english = false;
    try {
      english = isEnglishCode((doc.documentElement && doc.documentElement.lang) || "");
    } catch (error) {
      english = false;
    }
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
      if (label) {
        label.textContent = english
          ? "Last read " + progress.percent + "%"
          : "上次读到 " + progress.percent + "%";
      }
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
    version: "1.2",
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
    importMaxBytes: IMPORT_MAX_BYTES,
    importModes: IMPORT_MODES.slice(),
    parseImport: parseImport,
    normalizeImportEntry: normalizeImportEntry,
    planImportItems: planImportItems,
    mergeNotes: mergeNotes,
    previewImport: previewImport,
    applyImport: applyImport,
    importJSON: importJSON,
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
