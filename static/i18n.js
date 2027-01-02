/* 双语文案字典。新增文案时两个语言必须同时补齐。 */
window.JournalI18n = (function () {
  "use strict";

  var DICT = {
    "notes.shelf": { zh: "返回书架 ↗", en: "Back to bookshelf ↗" },
    "notes.title": { zh: "读书笔记", en: "Notebook" },
    "notes.full": { zh: "浏览器存储不可用，请先复制笔记。", en: "Local storage unavailable." },
    "notes.hint": { zh: "选中正文可摘录，阅读设置中可添加书签。仅保存在当前浏览器。", en: "Select text to quote, or bookmark from reading options. Saved in this browser only." },
    "notes.goto": { zh: "回到原文", en: "Go to passage" },
    "notes.moved": { zh: "原文已变化", en: "Text changed" },
    "notes.edit": { zh: "编辑批注", en: "Edit" },
    "notes.memo": { zh: "添加批注（可留空，最多 2000 字）", en: "Add a note (optional, 2000 characters max)" },
    "notes.delete": { zh: "移除", en: "Remove" },
    "notes.confirm": { zh: "从此浏览器移除这条记录？", en: "Remove this entry from this browser?" },
    "notes.place": { zh: "在此处加书签", en: "Bookmark here" },
    "notes.clip": { zh: "＋ 摘录选中文字", en: "＋ Save quotation" },
    "notes.foot": { zh: "脚注", en: "Footnote" },
    "notes.formula": { zh: "公式", en: "Formula" },
    "notes.copy": { zh: "复制 LaTeX", en: "Copy LaTeX" },
    /* 主题切换 */
    "theme.switchToLight": { zh: "切换到浅色主题", en: "Switch to light mode" },
    "theme.switchToDark": { zh: "切换到深色主题", en: "Switch to dark mode" },
    "theme.light": { zh: "浅色主题", en: "Light theme" },
    "theme.dark": { zh: "深色主题", en: "Dark theme" },

    /* 导航 */
    "menu.open": { zh: "打开导航", en: "Open menu" },
    "menu.close": { zh: "关闭导航", en: "Close menu" },

    /* 归档与列表 */
    "archive.countOne": { zh: " 篇", en: " post" },
    "archive.countMany": { zh: " 篇", en: " posts" },
    "listing.favSaved": { zh: "收藏 ", en: "Saved " },
    "search.countOne": { zh: " 篇文章", en: " post" },
    "search.countMany": { zh: " 篇文章", en: " posts" },
    "search.searching": { zh: "正在搜索…", en: "Searching…" },
    "search.fullTextUnavailable": { zh: " · 全文索引未加载", en: " · Full text unavailable" },

    /* 书架与最近阅读 */
    "shelf.continue": { zh: "继续阅读 · ", en: "Continue · " },
    "recent.continue": { zh: "继续阅读", en: "Continue" },

    /* 代码块复制 */
    "code.copy": { zh: "复制", en: "Copy" },
    "code.copyLabel": { zh: "复制代码", en: "Copy code" },
    "code.copied": { zh: "已复制", en: "Copied" },
    "code.copyFailed": { zh: "复制失败", en: "Copy failed" },

    /* 标题锚点 */
    "heading.link": { zh: "链接到这一节", en: "Link to this section" },
    "heading.copied": { zh: "已复制这一节的链接", en: "Section link copied" },

    /* 阅读面板 */
    "reader.start": { zh: "开始阅读", en: "Start reading" },
    "reader.resume": { zh: "继续阅读", en: "Continue" },
    "reader.menu": { zh: "阅读设置", en: "Reading options" },
    "reader.contents": { zh: "目录", en: "Contents" },
    "reader.size": { zh: "正文字号", en: "Text size" },
    "reader.face": { zh: "字体", en: "Typeface" },
    "reader.serif": { zh: "宋体", en: "Serif" },
    "reader.sans": { zh: "黑体", en: "Sans" },
    "reader.close": { zh: "关闭", en: "Close" },
    "reader.clear": { zh: "清除进度", en: "Clear position" },
    "reader.settings": { zh: "阅读", en: "Display" },
    "reader.smaller": { zh: "减小字号", en: "Smaller" },
    "reader.larger": { zh: "增大字号", en: "Larger" },
    "reader.normal": { zh: "恢复默认", en: "Reset" },
    "reader.bookmark": { zh: "进度仅保存在本机", en: "Saved on this device" },
    "reader.stop": { zh: "关闭记录", en: "Stop saving" },
    "reader.enable": { zh: "记住进度", en: "Save progress" },
    "reader.saved": { zh: "★ 已收藏", en: "★ Saved" },
    "reader.save": { zh: "☆ 收藏", en: "☆ Save" },
    "reader.saveHint": { zh: "仅保存在当前浏览器", en: "Stored in this browser" },
    "reader.chapterFirst": { zh: "第一章 →", en: "First chapter →" },
    "reader.chapterPrevious": { zh: "← 上一章", en: "← Previous" },
    "reader.chapterNext": { zh: "下一章 →", en: "Next →" },
    "reader.spacing": { zh: "行距", en: "Spacing" },
    "reader.width": { zh: "版心", en: "Width" },
    "reader.page": { zh: "纸色", en: "Page" },
    "reader.focus": { zh: "沉浸", en: "Focus" },
    "reader.widthSlim": { zh: "窄", en: "Slim" },
    "reader.widthBook": { zh: "标准", en: "Book" },
    "reader.widthWide": { zh: "宽", en: "Wide" },
    "reader.paperIvory": { zh: "米白", en: "Ivory" },
    "reader.paperWhite": { zh: "雪白", en: "White" },
    "reader.paperSage": { zh: "青绿", en: "Sage" },
    "reader.paperDark": { zh: "夜间", en: "Dark" },
    "reader.focusOff": { zh: "关", en: "Off" },
    "reader.focusOn": { zh: "开", en: "On" },
  "reader.fullscreen": { zh: "全屏", en: "Fullscreen" },
  "reader.exitFullscreen": { zh: "退出全屏", en: "Exit fullscreen" },

    /* 留言 */
    "comments.loading": { zh: "正在翻找留言…", en: "Loading comments…" },
    "comments.anonymous": { zh: "匿名读者", en: "Anonymous" },
    "comments.pinned": { zh: "置顶 · ", en: "Pinned · " },
    "comments.reply": { zh: "Edward 回复 · ", en: "Edward replied · " },
    "comments.delete": { zh: "删除这条留言", en: "Delete comment" },
    "comments.deleteConfirm": { zh: "确定删除这条留言吗？删除后无法恢复。", en: "Delete this comment permanently?" },
    "comments.deleting": { zh: "正在删除…", en: "Deleting…" },
    "comments.deleted": { zh: "留言已删除。", en: "Comment deleted." },
    "comments.deleteFailed": { zh: "删除失败，请稍后再试。", en: "Unable to delete this comment. Try again later." },
    "comments.empty": { zh: "还没有留言。你可以成为第一个在这里留下回声的人。", en: "No comments yet. Be the first to write one." },
    "comments.loadFailed": { zh: "留言暂时没有加载出来。请确认站点已部署 Cloudflare Pages，并已绑定 D1。", en: "Comments could not be loaded." },
    "comments.unavailable": { zh: "留言暂时没有加载出来。请通过 Cloudflare Pages 或 Local Studio 访问这个页面。", en: "Comments are unavailable. Try again later." },
    "comments.dbMissing": { zh: "评论数据库还没有连接。请在 Cloudflare Pages 中绑定 D1，并执行 schema.sql。", en: "The comments database is not connected." },
    "comments.retry": { zh: "重试", en: "Try again" },
    "comments.missingSlug": { zh: "这篇文章缺少 slug，暂时无法加载留言。", en: "This post is missing its identifier." },
    "comments.localPreview": { zh: "本地模拟模式 · 留言只保存在这台电脑上。", en: "Local preview · Comments stay on this computer." },
    "comments.storedInD1": { zh: "评论保存在 Cloudflare D1 数据库。", en: "Comments are stored in Cloudflare D1." },
    "comments.httpError": { zh: "请求失败（HTTP ", en: "Request failed (HTTP " },
    "comments.httpErrorEnd": { zh: "）", en: ")" },
    "comments.formEmpty": { zh: "名字和留言内容都不能为空。", en: "Enter both a name and a comment." },
    "comments.received": { zh: "留言已收到。", en: "Comment received." },
    "comments.posting": { zh: "正在发表…", en: "Posting…" },
    "comments.posted": { zh: "留言已发表，谢谢你的回声。", en: "Thanks for your comment." },
    "comments.postFailed": { zh: "发表失败，请稍后再试。", en: "Unable to post. Please try again." },
    "comments.rateLimited": { zh: "留言太频繁了，请稍后再试。", en: "Please wait a minute before posting again." },

    /* 图片灯箱 */
    "lightbox.label": { zh: "照片浏览", en: "Photographs" },
    "lightbox.close": { zh: "关闭 ×", en: "Close ×" },
    "lightbox.zoom": { zh: "放大 ", en: "Zoom " },

    /* 四季切换 */
    "season.spring": { zh: "春", en: "Spring" },
    "season.summer": { zh: "夏", en: "Summer" },
    "season.autumn": { zh: "秋", en: "Autumn" },
    "season.winter": { zh: "冬", en: "Winter" },
    "season.auto": { zh: " · 自动", en: " · Auto" },
    "season.title": { zh: "切换四季 · 冬季之后恢复自动", en: "Switch season · after winter return to automatic" },

    /* V4.1 示例文章标注、阅读导航与移动端目录 */
    "demo.badge": { zh: "示例 · 合成数据", en: "Demo · synthetic data" },
    "demo.notice": { zh: "示例文章：文中行情、净值与回测结果均为合成演示数据，不构成任何投资建议。", en: "Demo post: all prices, NAVs and backtests are synthetic sample data, not investment advice." },
    "demo.noticeLabel": { zh: "示例文章提示", en: "Demo post notice" },
    "study.library": { zh: "进入阅读中心", en: "Open the reading hub" },
    "library.label": { zh: "阅读中心", en: "Reading hub" },
    "pager.prev": { zh: "上一篇", en: "Previous post" },
    "pager.next": { zh: "下一篇", en: "Next post" },
    "outline.title": { zh: "本页目录", en: "On this page" },
    "outline.backTop": { zh: "回到顶部", en: "Back to top" },
    "chart.scroll": { zh: "图表，可横向滚动查看", en: "Chart, scroll horizontally to explore" },
    "table.scroll": { zh: "表格，可横向滚动查看", en: "Table, scroll horizontally to explore" },

    /* V4.2 阅读细节：紧凑阅读、作品详情与 EPUB 入口 */
    "reading.keyPoints": { zh: "核心结论", en: "Key takeaways" },
    "reading.chartToc": { zh: "图表目录", en: "Chart index" },
    "reading.dataNotes": { zh: "数据口径", en: "Data notes" },
    "reading.estimate": { zh: "预计阅读", en: "Estimated reading" },
    "reading.minutes": { zh: "分钟", en: "min" },
    "work.details": { zh: "作品详情", en: "Details" },
    "work.epub": { zh: "下载 EPUB", en: "Download EPUB" },
    "work.summary": { zh: "无剧透梗概", en: "Spoiler-free summary" },

    /* V4.4 全站搜索 */
    "globalSearch.open": { zh: "搜索全站", en: "Search the site" },
    "globalSearch.title": { zh: "搜索这篇手记", en: "Search the journal" },
    "globalSearch.label": { zh: "搜索文章、作品、专题与系列", en: "Search posts, works, topics and series" },
    "globalSearch.placeholder": { zh: "输入标题、正文、标签或专题…", en: "Search titles, text, tags or topics…" },
    "globalSearch.initial": { zh: "输入关键词，搜索站内全部公开内容。", en: "Enter a keyword to search all public content." },
    "globalSearch.loading": { zh: "正在整理索引…", en: "Loading the index…" },
    "globalSearch.error": { zh: "搜索索引暂时无法加载，请稍后再试。", en: "The search index is unavailable. Please try again." },
    "globalSearch.noResults": { zh: "没有找到相符内容，试试更短的关键词。", en: "No matches. Try a shorter keyword." },
    "globalSearch.resultOne": { zh: " 项结果", en: " result" },
    "globalSearch.resultMany": { zh: " 项结果", en: " results" },
    "globalSearch.hint": { zh: "搜索只覆盖公开内容，不读取本机书房或草稿。", en: "Search covers public content only, never drafts or your local study." },
    "globalSearch.close": { zh: "关闭搜索", en: "Close search" },
    "globalSearch.groupPost": { zh: "文章", en: "Posts" },
    "globalSearch.groupWork": { zh: "作品", en: "Works" },
    "globalSearch.groupTopic": { zh: "研究专题", en: "Research topics" },
    "globalSearch.groupSeries": { zh: "系列", en: "Series" },
    "globalSearch.groupTag": { zh: "标签", en: "Tags" },
    "globalSearch.groupSection": { zh: "栏目", en: "Collections" }
  };

  /* 语言取自 <html lang>，与页面渲染语言保持一致。 */
  function lang() {
    var value = (document.documentElement.getAttribute("lang") || "").toLowerCase();
    return value.indexOf("en") === 0 ? "en" : "zh";
  }

  function t(key) {
    var entry = DICT[key];
    if (!entry) return key;
    return entry[lang()];
  }

  return { dict: DICT, t: t, lang: lang };
})();
