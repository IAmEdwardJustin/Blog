/* 写作后台双语字典：t(key, isEnglish)。新增文案时两个语言必须同时补齐。Studio 语言是运行期动态切换的，故语言由显式参数传入，而不是读页面 lang。 */
window.StudioI18n = (function () {
  var DICT = {
    "editor.title.placeholder": { zh: "给这篇文章一个标题", en: "English title" },
    "editor.summary.placeholder": { zh: "一两句话，说明这篇文章在讲什么。", en: "Optional English summary" },
    "editor.content.placeholder": { zh: "从这里开始写，留空时会展示英文原文。", en: "Write here or import an English draft. Leave blank to show the Chinese original." },
    "editor.translation.missing": { zh: "缺译", en: "Missing" },
    "editor.translation.hint": { zh: "这篇还没有英文稿：留空时英文站会显示中文原文，可从上方导入英文稿。", en: "No English draft yet. The English site shows the Chinese original while this body is empty." }
  };
  function t(key, isEnglish) {
    var entry = DICT[key];
    if (!entry) return key;
    return isEnglish ? entry.en : entry.zh;
  }
  return { dict: DICT, t: t };
})();
