/* 写作后台双语字典：t(key, isEnglish)。新增文案时两个语言必须同时补齐。Studio 语言是运行期动态切换的，故语言由显式参数传入，而不是读页面 lang。 */
window.StudioI18n = (function () {
  var DICT = {
    "editor.title.placeholder": { zh: "给这篇文章一个标题", en: "English title" },
    "editor.summary.placeholder": { zh: "一两句话，说明这篇文章在讲什么。", en: "Optional English summary" },
    "editor.content.placeholder": { zh: "从这里开始写，留空时会展示英文原文。", en: "Write here or import an English draft. Leave blank to show the Chinese original." },
    "editor.translation.missing": { zh: "缺译", en: "Missing" },
    "editor.translation.hint": { zh: "这篇还没有英文稿：留空时英文站会显示中文原文，可从上方导入英文稿。", en: "No English draft yet. The English site shows the Chinese original while this body is empty." },

    /* 文章列表的双语徽章（界面语言跟随 <html lang>；中文界面显示「双语」，英文界面显示 Bilingual）。 */
    "sidebar.bilingual": { zh: "双语", en: "Bilingual" },

    /* 翻译进度面板：状态、说明、统计与按钮。中英必须成对补齐（tools/check_i18n.js 会检查）。 */
    "translation.title": { zh: "翻译进度", en: "Translation progress" },
    "translation.intro": { zh: "按每篇文章的英文稿与本机保存的内容哈希记录判断进度。点标题打开文章；英文保存后中文内容又有改动时，会提示核对同步。", en: "Progress comes from each post's English draft and the content hashes stored in this browser. Click a title to open the post; if the Chinese content changed after the last English save, the row asks you to sync." },
    "translation.note": { zh: "内容哈希与同步记录只存在本机浏览器，不上传、不写入文章文件。", en: "Content hashes and sync records stay in this browser. They are never uploaded or written into post files." },
    "translation.refresh": { zh: "刷新列表", en: "Refresh list" },
    "translation.close": { zh: "关闭", en: "Close" },
    "translation.empty": { zh: "还没有文章。", en: "No posts yet." },
    "translation.untitled": { zh: "未命名文章", en: "Untitled" },
    "translation.openHint": { zh: "打开这篇文章", en: "Open this post" },
    "translation.confirm": { zh: "确认已同步", en: "Mark as synced" },
    "translation.confirmHint": { zh: "确认英文稿已经覆盖最新中文，并把当前中英文内容哈希记为已同步", en: "Confirm the English covers the latest Chinese and record the current Chinese and English content hashes as synced" },
    "translation.summary.total": { zh: "全部", en: "All" },
    "translation.status.untranslated": { zh: "未翻译", en: "Untranslated" },
    "translation.status.in_progress": { zh: "翻译中", en: "In progress" },
    "translation.status.done": { zh: "已完成", en: "Done" },
    "translation.status.stale": { zh: "原文更新后待同步", en: "Needs sync" },
    "translation.status.unverified": { zh: "待核对", en: "Unverified" },
    "translation.detail.untranslated": { zh: "还没有英文稿", en: "No English draft yet" },
    "translation.detail.partial": { zh: "只有英文标题或摘要，正文还没译", en: "English title or summary only; the body is not translated yet" },
    "translation.detail.draft": { zh: "英文稿还是草稿", en: "The English draft is still marked as draft" },
    "translation.detail.done": { zh: "英文稿已完成，内容哈希与记录一致", en: "English is complete and matches the recorded content hashes" },
    "translation.detail.stale": { zh: "中文内容在上次英文保存之后又更新了，请核对英文", en: "The Chinese content changed after the last English save; review the English" },
    "translation.detail.unverified": { zh: "还没有可用的内容哈希记录，无法确认是否同步", en: "No usable content-hash record yet, so sync cannot be confirmed" },
    "translation.syncAt": { zh: "英文上次保存", en: "English last saved" },
    "translation.syncLegacy": { zh: "旧版时间记录", en: "Legacy time record" },
    "translation.toast.confirmed": { zh: "已确认同步", en: "Marked as synced" },
    "translation.toast.confirmedBody": { zh: "已把当前中英文内容哈希记为已同步。", en: "The current Chinese and English content hashes are now recorded as synced." },

    /* 摄影 / 音乐元数据输入框的失焦提示（非法链接与年份不会写入 payload）。 */
    "meta.music.invalidLinkTitle": { zh: "这个链接不会保存", en: "This link will not be saved" },
    "meta.music.invalidLinkBody": { zh: "乐谱、录音与手记只接受 http(s) 外链或站内相对路径（如 static/music/xx.pdf），不能包含 javascript:、data: 或 ..。", en: "Score, audio and notes accept only http(s) links or site-relative paths such as static/music/xx.pdf. javascript:, data: and .. are rejected." },
    "meta.music.invalidYearTitle": { zh: "发行年份不会保存", en: "This release year will not be saved" },
    "meta.music.invalidYearBody": { zh: "请填写四位数字的年份，例如 2026。", en: "Use a four-digit year, for example 2026." }
  };
  function t(key, isEnglish) {
    var entry = DICT[key];
    if (!entry) return key;
    return isEnglish ? entry.en : entry.zh;
  }
  return { dict: DICT, t: t };
})();
