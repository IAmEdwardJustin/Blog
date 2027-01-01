/*
 * 双语字典完整性检查。
 *
 * 作用：确认 static/i18n.js 与 studio/i18n.js 的每条文案都有中文和英文，
 * 并且已重构的脚本里没有残留内联双语三元表达式、也没有引用不存在的键。
 *
 * 用法：node tools/check_i18n.js
 */

"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ROOT = path.resolve(__dirname, "..");

const TARGETS = [
  {
    dictionary: "static/i18n.js",
    global: "JournalI18n",
    consumers: ["static/main.js"],
  },
  {
    dictionary: "studio/i18n.js",
    global: "StudioI18n",
    consumers: [
      "studio/studio.js",
      "studio/console.js",
      "studio/manager.js",
      "studio/desk.js",
      "studio/books.js",
    ],
  },
];

// 前台由页面 lang 决定语言，后台由调用方传 isEnglish，这里只校验键与文案。
// 只有「分支里含中文」的三元才算漏网文案；`english ? "en" : "zh-CN"` 这类
// 语言标签属于逻辑分支，应当保留。
const INLINE_TERNARY = /(?:\benglish|\ben)\s*\?\s*"[^"]*"\s*:\s*"/;
const CJK = /[\u4e00-\u9fff]/;
const KEY_REFERENCE = /(?:i18n|I18n|StudioI18n|JournalI18n)\.t\(\s*"([^"]+)"/g;

function loadDictionary(absolutePath, globalName) {
  const source = fs.readFileSync(absolutePath, "utf8");
  const sandbox = {
    window: {},
    document: { documentElement: { getAttribute: () => null } },
  };
  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: absolutePath });
  const entry = sandbox.window[globalName];
  if (!entry || typeof entry.t !== "function" || !entry.dict) {
    throw new Error(`${path.basename(absolutePath)} 没有导出 window.${globalName}.dict / .t`);
  }
  return entry.dict;
}

function check(target, problems) {
  const dictionaryFile = path.join(ROOT, target.dictionary);
  if (!fs.existsSync(dictionaryFile)) {
    problems.push(`缺少字典文件 ${target.dictionary}`);
    return { keys: 0 };
  }

  let dictionary;
  try {
    dictionary = loadDictionary(dictionaryFile, target.global);
  } catch (error) {
    problems.push(`${target.dictionary}: ${error.message}`);
    return { keys: 0 };
  }

  const keys = Object.keys(dictionary);
  for (const key of keys) {
    const entry = dictionary[key] || {};
    for (const language of ["zh", "en"]) {
      const value = entry[language];
      if (typeof value !== "string" || !value.trim()) {
        problems.push(`${target.dictionary}: 键 "${key}" 缺少 ${language} 文案`);
      }
    }
  }

  for (const consumer of target.consumers) {
    const absolute = path.join(ROOT, consumer);
    if (!fs.existsSync(absolute)) {
      // books.js 等文件可能尚未纳入本条重构，缺失不算错误。
      continue;
    }
    const source = fs.readFileSync(absolute, "utf8");
    const lines = source.split(/\r?\n/);
    lines.forEach((line, index) => {
      if (INLINE_TERNARY.test(line) && CJK.test(line)) {
        problems.push(`${consumer}:${index + 1}: 仍有内联双语三元表达式`);
      }
    });
    for (const match of source.matchAll(KEY_REFERENCE)) {
      const key = match[1];
      if (!Object.prototype.hasOwnProperty.call(dictionary, key)) {
        problems.push(`${consumer}: 引用了不存在的键 "${key}"`);
      }
    }
  }

  return { keys: keys.length };
}

function main() {
  const problems = [];
  let total = 0;
  for (const target of TARGETS) {
    const { keys } = check(target, problems);
    total += keys;
    console.log(`${target.dictionary}: ${keys} 条文案`);
  }

  if (problems.length) {
    console.error(`发现 ${problems.length} 个问题：`);
    for (const problem of problems.slice(0, 60)) {
      console.error(`  - ${problem}`);
    }
    process.exitCode = 1;
    return;
  }
  console.log(`字典检查通过，共 ${total} 条双语文案。`);
}

main();
