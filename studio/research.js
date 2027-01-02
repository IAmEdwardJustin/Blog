/* Edward's Notes — 研究工具（V4.2 财经与量化研究工作台）。
 *
 * 原生 JavaScript、无依赖、无构建步骤、不联网上传。加载后若页面存在写作工具栏
 * （[data-writing-tools] 或 .writing-tools），就在工具栏追加「研究工具」按钮；点开是
 * 自建的 <dialog class="research-tool">，内含五个标签页：
 *
 *   图表 / 回测 / 复盘 / 快照 / 数据快照库
 *
 * 前四页把表单拼成 ~~~chart / ~~~backtest / ~~~review / ~~~snapshot 块并插入正文
 * （格式与 charts.py / research.py 的解析器严格对应）；「数据快照库」通过本机
 * Studio 的 POST /api/manage/research（op: list / get / save / compare / export）读写
 * research/snapshots/ 下的本地 JSON 快照。数据只在本机浏览器内处理，文件选择用
 * FileReader 读取、不上传；插入的块文本会随正文公开，请勿粘贴持仓、客户信息等敏感数据。
 *
 * V4.2：图表页在块文本预览旁增加实时 SVG 预览——POST /api/manage/chart-preview
 * {spec, lang} → {ok, html}；服务端 HTML 只写入 sandbox="" 的 iframe.srcdoc（不执行
 * 脚本、不触碰主文档），输入去抖约 300ms，前端校验失败显示中文错误且不发请求，接口
 * 缺失/出错时回退到块文本预览。CSV 解析支持 RFC 4180 引号字段（含字段内逗号/换行、
 * "" 转义、BOM、CRLF）并兼容旧版逗号/制表符/全角逗号；回测表单新增 oos_start /
 * oos_end / param_freeze / test_evidence 可选字段（旧 oos 仍兼容）。
 *
 * 与 Studio 的关系：不修改 studio.js。优先使用可选的桥 window.Studio（若 lead 在
 * studio.js 暴露了 {insertBlock, api, toast}）；没有桥时自带等价回退：
 *   - 插入：textarea.setRangeText + 派发冒泡的 input 事件（与 studio.js 的
 *     notifyEditorChanged 完全同款，能触发自动保存/预览刷新）；编辑现有块时替换原块。
 *   - 请求：同源 fetch("/api/manage/research", {method:"POST", body: JSON})。
 * 接口不存在（404/405/501）或连不上时给出中文提示，其余四个标签页照常可用。
 *
 * 所有用户文本都经 textContent / value 写入，不使用 innerHTML；没有 eval、没有外部资源。
 * 纯函数挂在 window.ResearchTool 上，并兼容 module.exports（便于 Node 测试）。
 */
(function (root, factory) {
  "use strict";
  var api = factory(root || {});
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.ResearchTool = api;
})(
  typeof window !== "undefined"
    ? window
    : typeof globalThis !== "undefined"
      ? globalThis
      : this,
  function (win) {
    "use strict";

    /* ------------------------------------------------------------------ *
     * 常量与基础小工具
     * ------------------------------------------------------------------ */

    var VERSION = "4.2.0";
    var BLOCK_KINDS = ["chart", "backtest", "review", "snapshot"];
    var CHART_TYPES = ["line", "bar", "area", "equity", "drawdown", "volume", "candlestick", "dual"];
    var CHART_TYPE_LABELS = {
      line: "line · 折线",
      bar: "bar · 柱状",
      area: "area · 面积",
      equity: "equity · 净值曲线",
      drawdown: "drawdown · 回撤",
      volume: "volume · 成交量",
      candlestick: "candlestick · K 线（日期, 开, 高, 低, 收）",
      dual: "dual · 双轴（至少两个序列）"
    };
    var KIND_LABEL = { chart: "~~~chart", backtest: "~~~backtest", review: "~~~review", snapshot: "~~~snapshot" };
    var PANEL_LABEL = { chart: "图表", backtest: "回测", review: "复盘", snapshot: "快照", library: "数据快照库" };
    var TAB_DEFS = [
      { name: "chart", label: "图表" },
      { name: "backtest", label: "回测" },
      { name: "review", label: "复盘" },
      { name: "snapshot", label: "快照" },
      { name: "library", label: "数据快照库" }
    ];
    var RESEARCH_API = "/api/manage/research";
    var CHART_PREVIEW_API = "/api/manage/chart-preview";
    var CHART_PREVIEW_DEBOUNCE_MS = 300;
    var MAX_FILE_BYTES = 2 * 1024 * 1024;
    var SLUG_RE = /^[a-z0-9_-]{1,64}$/;
    var RESERVED_NAMES = /^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])$/;
    var NUMBER_RE = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/;
    var DATE_RE = /^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$/;
    var HEADER_RE = /^([A-Za-z_][A-Za-z0-9_]*)\s*[:：]\s*(.*)$/;
    var CHART_HEADER_KEYS = {
      title: 1, unit: 1, unit_right: 1, currency: 1, source: 1, as_of: 1,
      type: 1, note: 1, method: 1, series: 1, right: 1, axis: 1
    };
    var CHART_FIELD_ORDER = ["title", "unit", "unit_right", "currency", "source", "as_of", "method", "note"];

    var doc = null;
    var ui = null;

    var state = {
      mounted: false,
      activeTab: "chart",
      editing: null,
      initError: "",
      library: {
        loaded: false,
        available: true,
        snapshots: [],
        selected: null,
        compare: null,
        exportResult: null
      }
    };

    function trim(value) {
      return String(value == null ? "" : value).trim();
    }

    /** 单行化：折叠所有空白（含换行），用于写入 `键: 值` 的字段。 */
    function oneLine(value) {
      return trim(value).replace(/\s+/g, " ");
    }

    /** 截短后放进错误消息，避免把整段数据贴进提示。 */
    function clip(value, limit) {
      var text = String(value == null ? "" : value).replace(/\s+/g, " ").trim();
      var max = limit || 24;
      return text.length > max ? text.slice(0, max) + "…" : text;
    }

    function messageOf(error) {
      return error && error.message ? String(error.message) : String(error || "未知错误");
    }

    /** 按逗号 / 全角逗号 / 竖线拆列表（与 charts.py 的 series 分隔规则一致）。 */
    function splitList(value) {
      return String(value == null ? "" : value)
        .split(/[,，|｜]/)
        .map(function (part) { return part.trim(); })
        .filter(function (part) { return part !== ""; });
    }

    function isNumeric(text) {
      return NUMBER_RE.test(trim(text));
    }

    function pad2(number) {
      return (number < 10 ? "0" : "") + number;
    }

    /** 把 YYYY-MM-DD / YYYY/M/D / YYYY.M.D 规范成 ISO 日期；非法返回 ""。 */
    function normalizeDate(value) {
      var match = DATE_RE.exec(trim(value));
      if (!match) return "";
      var year = Number(match[1]);
      var month = Number(match[2]);
      var day = Number(match[3]);
      var probe = new Date(Date.UTC(year, month - 1, day));
      if (
        probe.getUTCFullYear() !== year ||
        probe.getUTCMonth() !== month - 1 ||
        probe.getUTCDate() !== day
      ) {
        return "";
      }
      return String(year) + "-" + pad2(month) + "-" + pad2(day);
    }

    function todayISO() {
      var now = new Date();
      return now.getFullYear() + "-" + pad2(now.getMonth() + 1) + "-" + pad2(now.getDate());
    }

    /** 校验单元格为有限数字，返回 {text（原样文本）, value（Number）}；失败抛中文 Error。 */
    function numberText(cell, where) {
      var text = trim(cell);
      if (!text) throw new Error(where + "为空：请检查 CSV 是否缺少单元格。");
      if (!NUMBER_RE.test(text)) {
        throw new Error(
          where + "不是数字：「" + clip(text) + "」；数值不要带千分位逗号、百分号或货币符号。"
        );
      }
      var value = Number(text);
      if (!isFinite(value)) throw new Error(where + "不是有限数字：「" + clip(text) + "」。");
      return { text: text, value: value };
    }

    /**
     * 自动序列名：取 CSV 列名，把不能出现在 series: 里的分隔符（逗号、竖线、全角逗号）
     * 换成空格，空名补「序列N」，重名追加序号；用户手填的序列名不走这里（会直接校验报错）。
     */
    function autoSeriesNames(names, fallbackPrefix) {
      var seen = {};
      var prefix = fallbackPrefix || "序列";
      return names.map(function (name, index) {
        var base = trim(String(name == null ? "" : name).replace(/[,，|｜]/g, " "));
        if (!base) base = prefix + (index + 1);
        var candidate = base;
        var suffix = 2;
        while (seen[candidate]) {
          candidate = base + " " + suffix;
          suffix += 1;
        }
        seen[candidate] = true;
        return candidate;
      });
    }

    /* ------------------------------------------------------------------ *
     * CSV 解析（RFC 4180 引号字段；兼容旧版逗号 / 制表符 / 全角逗号）
     * ------------------------------------------------------------------ */

    /**
     * 把粘贴/读取的 CSV 文本解析成 {header, rows, width, error}。
     * 标准 RFC 4180：字段可用双引号包裹，字段内可含逗号、制表符、全角逗号与换行，
     * 连续两个双引号 `""` 表示一个字面引号；支持 BOM 与 CRLF/CR/LF 换行。
     * 兼容旧版简单 CSV（逗号/制表符/全角逗号分隔、未加引号、行尾空白）。
     * 未加引号的单元格去首尾空白，引号字段保留字段内内容；空行忽略；第一行是表头；
     * 短行补空串、长行把表头补成「列N」；没有内容时 error 为中文提示。
     */
    function parseCsv(text) {
      var source = String(text == null ? "" : text)
        .replace(/^\uFEFF/, "")
        .replace(/\r\n?/g, "\n");
      var records = [];
      var row = [];
      var field = "";
      var quoted = false;
      var i = 0;
      var n = source.length;
      function endField() {
        row.push(quoted ? field : field.trim());
        field = "";
        quoted = false;
      }
      function endRow() {
        endField();
        var blank = true;
        for (var k = 0; k < row.length; k++) {
          if (row[k] !== "") { blank = false; break; }
        }
        if (!blank) records.push(row);
        row = [];
      }
      while (i < n) {
        var ch = source.charAt(i);
        if (ch === '"' && !quoted && field.trim() === "") {
          // 只在字段开头尝试完整引号字段；``"引号" & <b>`` 这类旧的字面引号写法因闭合引号后
          // 不是分隔符而退回普通文本，保持与旧 CSV / 旧图表标签的兼容。
          var parsed = parseQuotedCell(source, i);
          if (parsed) {
            field = parsed.value;
            quoted = true;
            i = parsed.next;
            continue;
          }
        }
        if (ch === "\t") {
          // 行尾空白（空格/制表符）不是分隔符：兼容旧 CSV 每行末尾的空格/制表符。
          var look = i + 1;
          while (look < n && (source.charAt(look) === " " || source.charAt(look) === "\t")) look += 1;
          if (look >= n || source.charAt(look) === "\n") { i = look; continue; }
          endField();
          i += 1;
          continue;
        }
        if (ch === "," || ch === "，") { endField(); i += 1; continue; }
        if (ch === "\n") { endRow(); i += 1; continue; }
        field += ch;
        i += 1;
      }
      if (quoted || field !== "" || row.length) endRow();
      var table = records;
      if (!table.length) {
        return { header: [], rows: [], width: 0, error: "还没有数据：请粘贴带表头的 CSV，或选择本机 CSV 文件。" };
      }
      var header = table[0].slice();
      var rows = table.slice(1);
      var width = header.length;
      rows.forEach(function (row) { if (row.length > width) width = row.length; });
      for (var k = header.length; k < width; k++) header.push("列" + (k + 1));
      rows.forEach(function (row) {
        while (row.length < width) row.push("");
      });
      return { header: header, rows: rows, width: width, error: "" };
    }

    /**
     * 尝试解析一个完整的引号单元格（``""`` → 字面引号）。闭合引号后（跳过空格）必须紧跟
     * 分隔符或行尾才算引号字段，否则返回 null 按字面文本处理（兼容旧标签里的字面引号）。
     */
    function parseQuotedCell(text, start) {
      var out = "";
      var i = start + 1;
      var n = text.length;
      while (i < n) {
        var ch = text.charAt(i);
        if (ch === '"') {
          if (text.charAt(i + 1) === '"') { out += '"'; i += 2; continue; }
          i += 1;
          while (i < n && text.charAt(i) === " ") i += 1;
          if (
            i >= n ||
            text.charAt(i) === "," ||
            text.charAt(i) === "\t" ||
            text.charAt(i) === "，" ||
            text.charAt(i) === "\n"
          ) {
            return { value: out, next: i };
          }
          return null;
        }
        out += ch;
        i += 1;
      }
      return null;
    }

    /**
     * 拆一行块数据（~~~chart 数据行 / 回测「日期, 净值」行）：兼容旧的逗号、制表符、全角
     * 逗号分隔与字面引号，也支持 RFC 4180 引号单元格（字段内逗号不拆列）。
     */
    function splitCells(line) {
      var text = String(line == null ? "" : line).replace(/\s+$/, "");
      var cells = [];
      var i = 0;
      var n = text.length;
      while (true) {
        while (i < n && text.charAt(i) === " ") i += 1;
        if (i < n && text.charAt(i) === '"') {
          var parsed = parseQuotedCell(text, i);
          if (parsed) {
            cells.push(parsed.value);
            i = parsed.next;
            if (i >= n) break;
            i += 1;
            if (i >= n) { cells.push(""); break; }
            continue;
          }
        }
        var end = i;
        while (end < n && text.charAt(end) !== "," && text.charAt(end) !== "\t" && text.charAt(end) !== "，") end += 1;
        cells.push(text.slice(i, end).trim());
        if (end >= n) break;
        i = end + 1;
        if (i >= n) { cells.push(""); break; }
      }
      return cells;
    }

    /** 把单元格写回 CSV 文本（编辑现有块回填表单时用）：含分隔符/引号/换行/首尾空白时加引号。 */
    function csvCellText(value) {
      var text = String(value == null ? "" : value);
      if (/[",\r\n\t，]/.test(text) || text !== text.trim()) {
        return '"' + text.replace(/"/g, '""') + '"';
      }
      return text;
    }

    /* ------------------------------------------------------------------ *
     * ~~~chart / ~~~backtest / ~~~review / ~~~snapshot 块定位与解析
     * ------------------------------------------------------------------ */

    var OPEN_FENCE_RE = /^ {0,3}(~{3,}|`{3,})[ \t]*([^\s`]*)(?:[ \t]+.*)?$/;

    function closeFenceRegex(fence) {
      var char = fence.charAt(0) === "~" ? "~" : "`";
      return new RegExp("^ {0,3}" + char + "{" + fence.length + ",}[ \\t]*$");
    }

    /**
     * 扫描正文里的研究块（仅 `~~~chart/backtest/review/snapshot`），返回：
     *   [{kind, start, end, openEnd, closeStart, content, text, terminated}]
     * start/end 是块在原文中的字符偏移（end 不含闭合围栏后的换行）；content 是围栏之间的
     * 文本；其它围栏（``` 或 ~~~ 后跟其它类型）整体跳过，避免把代码示例里的 ~~~chart 当真块。
     */
    function parseBlocks(text) {
      var source = String(text == null ? "" : text).replace(/\r\n?/g, "\n");
      var lines = source.split("\n");
      var offsets = [];
      var cursor = 0;
      for (var n = 0; n < lines.length; n++) {
        offsets.push(cursor);
        cursor += lines[n].length + 1;
      }
      var blocks = [];
      var i = 0;
      while (i < lines.length) {
        var open = OPEN_FENCE_RE.exec(lines[i]);
        if (!open) {
          i += 1;
          continue;
        }
        var fence = open[1];
        var info = String(open[2] || "").toLowerCase();
        var isTilde = fence.charAt(0) === "~";
        if (isTilde && Object.prototype.hasOwnProperty.call(KIND_LABEL, info)) {
          var kind = info;
          var closeRe = closeFenceRegex(fence);
          var contentLines = [];
          var j = i + 1;
          var closed = false;
          for (; j < lines.length; j++) {
            if (closeRe.test(lines[j])) {
              closed = true;
              break;
            }
            contentLines.push(lines[j]);
          }
          var start = offsets[i];
          var end = closed ? offsets[j] + lines[j].length : source.length;
          blocks.push({
            kind: kind,
            start: start,
            end: end,
            openEnd: offsets[i] + lines[i].length,
            closeStart: closed ? offsets[j] : source.length,
            content: contentLines.join("\n"),
            text: source.slice(start, end),
            terminated: closed
          });
          i = closed ? j + 1 : j;
          continue;
        }
        // 其它围栏：跳到同字符、不短于开围栏的闭合行；未闭合则到文末。
        var skipRe = closeFenceRegex(fence);
        var k = i + 1;
        while (k < lines.length && !skipRe.test(lines[k])) k += 1;
        i = k < lines.length ? k + 1 : k;
      }
      return blocks;
    }

    /** 返回包含光标位置（含围栏本身；光标在闭合围栏末尾也算）的研究块，找不到返回 null。 */
    function blockAt(text, cursor) {
      var source = String(text == null ? "" : text);
      var blocks = parseBlocks(source);
      var pos = typeof cursor === "number" && isFinite(cursor) ? Math.floor(cursor) : source.length;
      pos = Math.max(0, Math.min(source.length, pos));
      for (var i = 0; i < blocks.length; i++) {
        if (pos >= blocks[i].start && pos <= blocks[i].end) return blocks[i];
      }
      return null;
    }

    /** 解析 ~~~chart 的配置行与数据行（配置行只在第一条数据行之前有效，与 charts.py 一致）。 */
    function parseChartContent(content) {
      var lines = String(content == null ? "" : content).replace(/\r\n?/g, "\n").split("\n");
      var meta = {};
      var dataLines = [];
      var dataStarted = false;
      lines.forEach(function (raw) {
        var line = raw.trim();
        if (!line) return;
        if (!dataStarted) {
          var match = HEADER_RE.exec(line);
          if (match && CHART_HEADER_KEYS[match[1].toLowerCase()]) {
            meta[match[1].toLowerCase()] = match[2].trim();
            return;
          }
        }
        dataStarted = true;
        dataLines.push(line);
      });
      var rows = dataLines.map(function (line) { return splitCells(line); });
      return { meta: meta, rows: rows };
    }

    /** 解析 ~~~backtest：返回 {meta, inline:{equity,benchmark}, blocks:{equity:[], benchmark:[]}}。 */
    function parseBacktestContent(content) {
      var lines = String(content == null ? "" : content).replace(/\r\n?/g, "\n").split("\n");
      var meta = {};
      var inline = { equity: "", benchmark: "" };
      var blocks = { equity: null, benchmark: null };
      var current = null;
      lines.forEach(function (raw) {
        var line = raw.trim();
        if (!line) return;
        var match = HEADER_RE.exec(line);
        if (match) {
          var key = match[1].toLowerCase();
          var value = match[2].trim();
          if (key === "equity" || key === "benchmark") {
            if (value) {
              inline[key] = value;
              blocks[key] = null;
              current = null;
            } else {
              blocks[key] = [];
              current = key;
            }
            return;
          }
          current = null;
          meta[key] = value;
          return;
        }
        if (current) blocks[current].push(line);
      });
      return { meta: meta, inline: inline, blocks: blocks };
    }

    function navText(parsed, key) {
      if (parsed.inline[key]) return parsed.inline[key];
      var rows = parsed.blocks[key];
      if (rows && rows.length) return "日期, 净值\n" + rows.join("\n");
      return "";
    }

    /** 解析纯 `键: 值` 块（review / snapshot）；revision 允许重复，收集成数组。 */
    function parseFieldLines(content) {
      var fields = {};
      var revisions = [];
      String(content == null ? "" : content)
        .replace(/\r\n?/g, "\n")
        .split("\n")
        .forEach(function (raw) {
          var line = raw.trim();
          if (!line) return;
          var match = HEADER_RE.exec(line);
          if (!match) return;
          var key = match[1].toLowerCase();
          var value = match[2].trim();
          if (key === "revision") {
            if (value) revisions.push(value);
            return;
          }
          fields[key] = value;
        });
      return { fields: fields, revisions: revisions };
    }

    /** 把 ~~~chart 的 axis: 写法换算成右轴序列名，编辑时回填到「右轴序列」输入框。 */
    function rightFromAxis(meta, names) {
      var raw = trim(meta.axis);
      if (!raw) return "";
      var tokens = raw.split(/[,，|｜]/).map(function (token) { return token.trim(); }).filter(function (token) { return token !== ""; });
      if (!tokens.length) return "";
      var right = [];
      if (tokens.every(function (token) { return token.indexOf("=") !== -1; })) {
        tokens.forEach(function (token) {
          var parts = token.split("=");
          if (trim(parts[1] || "").toLowerCase() === "right") right.push(trim(parts[0] || ""));
        });
      } else if (tokens.length === 1 && tokens[0].toLowerCase() === "right") {
        right = names.slice(1);
      } else if (tokens.length === names.length) {
        tokens.forEach(function (token, index) {
          if (token.toLowerCase() === "right") right.push(names[index]);
        });
      }
      return right.filter(function (name) { return names.indexOf(name) !== -1; }).join(", ");
    }

    /**
     * 把块内容解析成表单字段（纯函数，供「编辑现有块」回填与 Node 测试）。
     * kind 取 chart / backtest / review / snapshot；未知类型抛中文 Error。
     */
    function fillFormFromBlock(kind, content) {
      var type = String(kind || "").toLowerCase();
      if (type === "chart") {
        var parsed = parseChartContent(content);
        var meta = parsed.meta;
        var chartType = trim(meta.type || "line").toLowerCase();
        if (CHART_TYPES.indexOf(chartType) === -1) chartType = "line";
        var rows = parsed.rows;
        var width = 0;
        rows.forEach(function (row) { if (row.length > width) width = row.length; });
        var isCandle = chartType === "candlestick";
        var seriesNames = splitList(meta.series || "");
        var header;
        var csvRows;
        if (isCandle) {
          header = ["日期", "开", "高", "低", "收"];
          for (var extra = 5; extra < width; extra++) header.push("列" + (extra + 1));
          csvRows = [header].concat(rows.map(function (row) {
            var copy = row.slice();
            while (copy.length < header.length) copy.push("");
            return copy;
          }));
        } else {
          var count = Math.max(1, width - 1, seriesNames.length);
          header = ["标签"];
          for (var n = 0; n < count; n++) header.push(seriesNames[n] || "数值" + (n + 1));
          csvRows = [header].concat(rows.map(function (row) {
            var copy = row.slice();
            while (copy.length < header.length) copy.push("");
            return copy;
          }));
        }
        var data = csvRows.map(function (row) {
          return row.map(csvCellText).join(", ");
        }).join("\n");
        var valueCols = [];
        if (!isCandle) {
          for (var col = 1; col < header.length; col++) valueCols.push(col);
        }
        var right = trim(meta.right) || rightFromAxis(meta, seriesNames);
        return {
          type: chartType,
          data: data,
          title: meta.title || "",
          unit: meta.unit || "",
          unitRight: meta.unit_right || "",
          currency: meta.currency || "",
          source: meta.source || "",
          asOf: meta.as_of || "",
          method: meta.method || "",
          note: meta.note || "",
          series: meta.series || "",
          right: right,
          labelCol: 0,
          valueCols: valueCols,
          openCol: 1,
          highCol: 2,
          lowCol: 3,
          closeCol: 4
        };
      }
      if (type === "backtest") {
        var bt = parseBacktestContent(content);
        var m = bt.meta;
        return {
          title: m.title || "",
          source: m.source || "",
          asOf: m.as_of || "",
          method: m.method || "",
          note: m.note || "",
          equity: navText(bt, "equity"),
          benchmark: navText(bt, "benchmark"),
          rf: m.rf || m.risk_free || "",
          periods: m.periods || "",
          fees: m.fees || "",
          slippage: m.slippage || "",
          oos: m.oos || "",
          oosStart: m.oos_start || "",
          oosEnd: m.oos_end || "",
          paramFreeze: m.param_freeze || "",
          testEvidence: m.test_evidence || "",
          outOfSample: m.out_of_sample || ""
        };
      }
      if (type === "review") {
        var review = parseFieldLines(content).fields;
        return {
          title: review.title || "",
          published: review.published || "",
          reviewDate: review.review_date || "",
          assumptions: review.assumptions || "",
          judgement: review.judgement || "",
          indicators: review.indicators || "",
          outcome: review.outcome || "",
          verdict: review.verdict || "",
          note: review.note || ""
        };
      }
      if (type === "snapshot") {
        var snap = parseFieldLines(content);
        return {
          source: snap.fields.source || "",
          period: snap.fields.period || "",
          asOf: snap.fields.as_of || "",
          rows: snap.fields.rows || "",
          revisions: snap.revisions.join("\n"),
          note: snap.fields.note || ""
        };
      }
      throw new Error("不支持的块类型：" + clip(kind, 20) + "（可用：chart、backtest、review、snapshot）。");
    }

    /* ------------------------------------------------------------------ *
     * 纯函数：由表单字段生成四类块文本（格式与 charts.py / research.py 严格对应）
     * ------------------------------------------------------------------ */

    function chartMetaLines(type, fields, seriesNames, rightNames) {
      var f = fields || {};
      var meta = {};
      meta.title = oneLine(f.title);
      meta.unit = oneLine(f.unit);
      if (type === "dual") meta.unit_right = oneLine(f.unitRight);
      meta.currency = oneLine(f.currency);
      meta.source = oneLine(f.source);
      meta.as_of = oneLine(f.asOf);
      meta.method = oneLine(f.method);
      meta.note = oneLine(f.note);
      var lines = [];
      CHART_FIELD_ORDER.forEach(function (key) {
        if (meta[key]) lines.push(key + ": " + meta[key]);
      });
      lines.push("type: " + type);
      if (seriesNames && seriesNames.length) lines.push("series: " + seriesNames.join(", "));
      if (type === "dual" && rightNames && rightNames.length) lines.push("right: " + rightNames.join(", "));
      return lines;
    }

    /**
     * 图表表单 → `~~~chart … ~~~` 块文本。
     * fields: {title, type, unit, unitRight, currency, source, asOf, method, note, series, right,
     *          data, labelCol, valueCols[], openCol, highCol, lowCol, closeCol}
     * 校验失败抛中文 Error（含行号/标签），不产生半成品。
     */
    function chartSpec(fields) {
      var f = fields || {};
      var type = trim(f.type || "line").toLowerCase();
      if (CHART_TYPES.indexOf(type) === -1) {
        throw new Error("图表类型不支持：「" + clip(type || "（空）") + "」；可用：" + CHART_TYPES.join("、") + "。");
      }
      var csv = parseCsv(f.data);
      if (csv.error) throw new Error(csv.error);
      var header = csv.header;
      var rows = csv.rows;
      if (rows.length < 2) {
        throw new Error("图表至少需要两行数据（当前 " + rows.length + " 行，不含表头）；请检查 CSV 是否只有表头。");
      }
      var width = header.length;
      function columnIndex(value, fallback, label) {
        var number = value === "" || value == null ? fallback : Number(value);
        if (!isFinite(number) || Math.floor(number) !== number || number < 0 || number >= width) {
          throw new Error(label + "不在 CSV 的列范围内（共 " + width + " 列）：请重新选择列。");
        }
        return number;
      }
      function cellOf(row, index) {
        return index >= 0 && index < row.length ? row[index] : "";
      }
      /** 图表块的一行以逗号分隔：标签含逗号/制表符/引号时按 RFC 4180 加引号，换行直接拒绝。 */
      function quoteChartCell(text, where) {
        var value = String(text == null ? "" : text);
        if (/[\r\n]/.test(value)) {
          throw new Error(where + "不能包含换行：~~~chart 的数据行每行一条，请把换行改成空格或删去。");
        }
        if (/[",\t，]/.test(value)) return '"' + value.replace(/"/g, '""') + '"';
        return value;
      }

      if (type === "candlestick") {
        if (width < 5) {
          throw new Error("K 线需要至少 5 列：日期、开、高、低、收（当前 CSV 只有 " + width + " 列）。");
        }
        var dateCol = columnIndex(f.labelCol, 0, "K 线日期列");
        var openCol = columnIndex(f.openCol, 1, "K 线开盘价列");
        var highCol = columnIndex(f.highCol, 2, "K 线最高价列");
        var lowCol = columnIndex(f.lowCol, 3, "K 线最低价列");
        var closeCol = columnIndex(f.closeCol, 4, "K 线收盘价列");
        var mapping = { 日期: dateCol, 开盘: openCol, 最高: highCol, 最低: lowCol, 收盘: closeCol };
        var used = {};
        Object.keys(mapping).forEach(function (label) {
          if (used[mapping[label]]) {
            throw new Error("K 线的 5 个列（日期、开、高、低、收）必须互不相同，请检查列映射。");
          }
          used[mapping[label]] = true;
        });
        var candleRows = [];
        rows.forEach(function (row, index) {
          var where = "K 线第 " + (index + 1) + " 行";
          var dateText = trim(cellOf(row, dateCol));
          if (!dateText) throw new Error(where + "缺少日期：请检查日期列。");
          var open = numberText(cellOf(row, openCol), where + "开盘价");
          var high = numberText(cellOf(row, highCol), where + "最高价");
          var low = numberText(cellOf(row, lowCol), where + "最低价");
          var close = numberText(cellOf(row, closeCol), where + "收盘价");
          if (high.value < Math.max(open.value, close.value)) {
            throw new Error(where + "（" + dateText + "）最高价不能低于开盘价或收盘价：" + high.text + "。");
          }
          if (low.value > Math.min(open.value, close.value)) {
            throw new Error(where + "（" + dateText + "）最低价不能高于开盘价或收盘价：" + low.text + "。");
          }
          candleRows.push(
            [quoteChartCell(dateText, where + "日期"), open.text, high.text, low.text, close.text].join(", ")
          );
        });
        var candleLines = ["~~~chart"].concat(chartMetaLines("candlestick", f, [], []), candleRows, ["~~~"]);
        return candleLines.join("\n");
      }

      var labelCol = columnIndex(f.labelCol, 0, "标签列");
      var rawValues = f.valueCols;
      if (rawValues == null || rawValues === "") rawValues = [];
      if (!Array.isArray(rawValues)) rawValues = String(rawValues).split(",");
      var valueCols = [];
      rawValues.forEach(function (value) {
        var index = columnIndex(value, NaN, "数值列");
        if (index === labelCol) return;
        if (valueCols.indexOf(index) === -1) valueCols.push(index);
      });
      valueCols.sort(function (a, b) { return a - b; });
      if (!valueCols.length) {
        throw new Error("请至少选择一个数值列（不能只选标签列）；CSV 需要一行表头和至少两行数据。");
      }
      var userSeries = splitList(f.series);
      var names;
      var emitSeries = false;
      if (valueCols.length === 1) {
        if (userSeries.length > 1) {
          throw new Error(
            "序列名有 " + userSeries.length + " 个，但只选了 1 个数值列；请用逗号分隔并为每个数值列写一个名称（或清空序列名让工具自动取列名）。"
          );
        }
        if (userSeries.length === 1) {
          if (/[\r\n]/.test(userSeries[0])) throw new Error("序列名不能包含换行：请写成单行名称。");
          names = [userSeries[0]];
          emitSeries = true;
        } else {
          names = [""];
        }
      } else {
        if (userSeries.length) {
          if (userSeries.length !== valueCols.length) {
            throw new Error(
              "序列名有 " + userSeries.length + " 个，但选了 " + valueCols.length + " 个数值列；请用逗号分隔并为每个数值列写一个名称（或清空序列名让工具自动取列名）。"
            );
          }
          names = userSeries.slice();
        } else {
          names = autoSeriesNames(valueCols.map(function (index) { return header[index]; }), "序列");
          names.forEach(function (name) {
            if (/[,，|｜\r\n]/.test(name)) {
              throw new Error(
                "CSV 列名「" + clip(name, 24) + "」含有逗号、竖线或换行，无法自动作为序列名；" +
                  "请在「序列名」里手动填写（用逗号分隔，名称本身不含逗号/竖线）。"
              );
            }
          });
        }
        var seenNames = {};
        names.forEach(function (name) {
          if (!trim(name)) throw new Error("序列名不能为空：请用逗号分隔并为每个数值列写一个名称。");
          if (/[\r\n]/.test(name)) throw new Error("序列名不能包含换行：请写成单行名称。");
          if (seenNames[name]) throw new Error("序列名重复：「" + clip(name, 24) + "」；请改成不同的名称。");
          seenNames[name] = true;
        });
        emitSeries = true;
      }

      var rightNames = [];
      if (type === "dual") {
        if (valueCols.length < 2 || names.length < 2) {
          throw new Error("双轴图（type: dual）至少需要选择两个数值列，并在「序列名」中为每个序列命名。");
        }
        var requested = splitList(f.right);
        requested.forEach(function (name) {
          if (names.indexOf(name) === -1) {
            throw new Error("右轴序列「" + clip(name, 24) + "」不在序列名中；可选：" + names.join("、") + "。");
          }
          if (rightNames.indexOf(name) === -1) rightNames.push(name);
        });
        if (rightNames.length && rightNames.length === names.length) {
          throw new Error("双轴图至少需要一个左轴序列：请把其中一个序列留在左轴（从「右轴序列」里去掉）。");
        }
      }

      var dataRows = [];
      rows.forEach(function (row, index) {
        var where = "图表第 " + (index + 1) + " 行";
        var label = trim(cellOf(row, labelCol));
        if (!label) {
          throw new Error(where + "缺少标签（第 " + (labelCol + 1) + " 列为空）；请检查标签列是否选对。");
        }
        var parts = [quoteChartCell(label, where + "标签")];
        valueCols.forEach(function (column, position) {
          var columnName = header[column] || "第 " + (column + 1) + " 列";
          var parsedNumber = numberText(
            cellOf(row, column),
            where + "「" + clip(label, 16) + "」的「" + clip(columnName, 16) + "」"
          );
          if (type === "equity" || type === "drawdown") {
            if (parsedNumber.value <= 0) {
              throw new Error(
                where + "「" + clip(label, 16) + "」的净值必须大于 0：" + parsedNumber.text + "。"
              );
            }
          }
          if (type === "volume" && parsedNumber.value < 0) {
            throw new Error(where + "「" + clip(label, 16) + "」的成交量不能为负：" + parsedNumber.text + "。");
          }
          parts.push(parsedNumber.text);
          void position;
        });
        dataRows.push(parts.join(", "));
      });

      var seriesForMeta = emitSeries ? names : [];
      var lines = ["~~~chart"].concat(chartMetaLines(type, f, seriesForMeta, rightNames), dataRows, ["~~~"]);
      return lines.join("\n");
    }

    /**
     * 解析 backtest 的 equity / benchmark 输入：内联（1.00, 1.05, 1.21）或块（每行「日期, 净值」）。
     * 返回 {mode:"inline"|"block", tokens:[], rows:[[iso, valueText]]}；非法抛中文 Error。
     */
    function parseNavSeries(raw, key) {
      var label = key === "equity" ? "equity（策略净值）" : "benchmark（基准净值）";
      var text = String(raw == null ? "" : raw).replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n").trim();
      if (!text) {
        throw new Error(
          label + " 不能为空：请粘贴净值序列。内联写法如「1.00, 1.05, 1.21」，或每行「日期, 净值」。"
        );
      }
      var lines = text.split("\n").map(function (line) { return line.trim(); }).filter(function (line) { return line !== ""; });
      if (!lines.length) throw new Error(label + " 不能为空：请粘贴净值序列。");
      function tokensOf(line) {
        return line.split(/[,\t，\s]+/).filter(function (token) { return token !== ""; });
      }
      var allInline = lines.every(function (line) {
        var tokens = tokensOf(line);
        return tokens.length >= 1 && tokens.every(isNumeric);
      });
      if (allInline) {
        var values = [];
        lines.forEach(function (line) {
          tokensOf(line).forEach(function (token) { values.push(token); });
        });
        if (values.length < 2) {
          throw new Error(label + " 至少需要两个净值点（当前 " + values.length + " 个）。");
        }
        values.forEach(function (token, index) {
          var number = Number(token);
          if (!(number > 0)) {
            throw new Error(label + " 第 " + (index + 1) + " 个净值必须大于 0：" + token + "。");
          }
        });
        return { mode: "inline", tokens: values, rows: [] };
      }
      if (lines.length === 1) {
        var singleTokens = tokensOf(lines[0]);
        // 只有「一半是数字、一半不是」才按内联写错处理；像 "date, nav" 这种纯表头
        // 交给下面的表头判断，给出「只有表头，缺少数据行」的更准确提示。
        if (singleTokens.length >= 2 && !normalizeDate(singleTokens[0]) && singleTokens.some(isNumeric)) {
          var bad = singleTokens.filter(function (token) { return !isNumeric(token); })[0] || singleTokens[0];
          throw new Error(
            label + " 内联数据无法识别为数字：「" + clip(bad) + "」（内联只放净值，如 1.00, 1.05, 1.21；带日期的数据请每行写「日期, 净值」）。"
          );
        }
      }
      var first = splitCells(lines[0]);
      var hasHeader = first.length >= 1 && !isNumeric(first[0]) && !normalizeDate(first[0]);
      var dataLines = hasHeader ? lines.slice(1) : lines;
      if (!dataLines.length) {
        throw new Error(label + " 只有表头，缺少「日期, 净值」数据行。");
      }
      var rows = [];
      dataLines.forEach(function (line, index) {
        var where = key + " 第 " + (index + 1) + " 行";
        var cells = splitCells(line);
        if (cells.length !== 2 || !cells[0] || !cells[1]) {
          throw new Error(where + "应为「日期, 净值」：收到「" + clip(line, 40) + "」。");
        }
        var iso = normalizeDate(cells[0]);
        if (!iso) {
          throw new Error(
            where + "日期无法识别：「" + clip(cells[0]) + "」（应为 YYYY-MM-DD、YYYY/M/D 或 YYYY.M.D）。"
          );
        }
        var parsed = numberText(cells[1], where + "净值");
        if (!(parsed.value > 0)) {
          throw new Error(where + "净值必须大于 0：" + parsed.text + "（" + iso + "）。");
        }
        rows.push([iso, parsed.text]);
      });
      if (rows.length < 2) {
        throw new Error(key + " 至少需要两个净值点（当前 " + rows.length + " 个）。");
      }
      for (var i = 1; i < rows.length; i++) {
        if (rows[i][0] <= rows[i - 1][0]) {
          throw new Error(key + " 日期乱序或重复：" + rows[i - 1][0] + " 之后出现 " + rows[i][0] + "。");
        }
      }
      return { mode: "block", tokens: [], rows: rows };
    }

    /**
     * 回测表单 → `~~~backtest … ~~~` 块文本。
     * fields: {title, source, asOf, method, note, equity, benchmark, rf, periods, fees, slippage, oos, outOfSample}
     */
    function backtestSpec(fields) {
      var f = fields || {};
      var lines = ["~~~backtest"];
      function add(key, value) {
        var text = oneLine(value);
        if (text) lines.push(key + ": " + text);
      }
      add("title", f.title);
      add("source", f.source);
      if (trim(f.asOf)) {
        var asOf = normalizeDate(f.asOf);
        if (!asOf) throw new Error("as_of（数据截止）应为合法日期（YYYY-MM-DD）：「" + clip(f.asOf) + "」。");
        lines.push("as_of: " + asOf);
      }
      add("method", f.method);
      var equity = parseNavSeries(f.equity, "equity");
      if (equity.mode === "inline") {
        lines.push("equity: " + equity.tokens.join(", "));
      } else {
        lines.push("equity:");
        equity.rows.forEach(function (row) { lines.push(row[0] + ", " + row[1]); });
      }
      if (trim(f.benchmark)) {
        var benchmark = parseNavSeries(f.benchmark, "benchmark");
        if (benchmark.mode === "inline") {
          lines.push("benchmark: " + benchmark.tokens.join(", "));
        } else {
          lines.push("benchmark:");
          benchmark.rows.forEach(function (row) { lines.push(row[0] + ", " + row[1]); });
        }
      }
      if (trim(f.rf)) {
        numberText(f.rf, "rf（年化无风险利率，如 0.02）");
        lines.push("rf: " + trim(f.rf));
      }
      if (trim(f.periods)) {
        var periods = trim(f.periods);
        if (!/^\d+$/.test(periods) || Number(periods) <= 0) {
          throw new Error("periods 应为正整数（年化交易日，如 252）：「" + clip(periods) + "」。");
        }
        lines.push("periods: " + periods);
      }
      if (trim(f.fees)) {
        var fees = numberText(f.fees, "fees（单边费率，如 0.0003）");
        if (fees.value < 0) throw new Error("fees 不能为负数：「" + fees.text + "」。");
        lines.push("fees: " + fees.text);
      }
      if (trim(f.slippage)) {
        var slippage = numberText(f.slippage, "slippage（单边滑点，如 0.0005）");
        if (slippage.value < 0) throw new Error("slippage 不能为负数：「" + slippage.text + "」。");
        lines.push("slippage: " + slippage.text);
      }
      var oos = "";
      if (trim(f.oos)) {
        oos = normalizeDate(f.oos);
        if (!oos) throw new Error("oos（样本外起点）应为合法日期（YYYY-MM-DD）：「" + clip(f.oos) + "」。");
        lines.push("oos: " + oos);
      }
      var oosStart = "";
      if (trim(f.oosStart)) {
        oosStart = normalizeDate(f.oosStart);
        if (!oosStart) throw new Error("oos_start（样本外起始日）应为合法日期（YYYY-MM-DD）：「" + clip(f.oosStart) + "」。");
        if (oos && oos !== oosStart) {
          throw new Error("oos 与 oos_start 不一致（" + oos + " ≠ " + oosStart + "）：请只保留一个样本外起始日。");
        }
        lines.push("oos_start: " + oosStart);
      }
      var oosEnd = "";
      if (trim(f.oosEnd)) {
        oosEnd = normalizeDate(f.oosEnd);
        if (!oosEnd) throw new Error("oos_end（样本外结束日）应为合法日期（YYYY-MM-DD）：「" + clip(f.oosEnd) + "」。");
        if (!oos && !oosStart) {
          throw new Error("提供了 oos_end（样本外结束日）但缺少 oos_start（样本外起始日）：请同时填写样本外起始日。");
        }
        if ((oosStart || oos) > oosEnd) {
          throw new Error("样本外区间不合法：oos_start " + (oosStart || oos) + " 晚于 oos_end " + oosEnd + "。");
        }
        lines.push("oos_end: " + oosEnd);
      }
      if (trim(f.paramFreeze)) {
        var paramFreeze = normalizeDate(f.paramFreeze);
        if (!paramFreeze) throw new Error("param_freeze（参数冻结日期）应为合法日期（YYYY-MM-DD）：「" + clip(f.paramFreeze) + "」。");
        lines.push("param_freeze: " + paramFreeze);
      }
      if (trim(f.testEvidence)) {
        lines.push("test_evidence: " + oneLine(f.testEvidence));
      }
      var flag = trim(f.outOfSample);
      if (flag) {
        if (flag !== "是" && flag !== "否") throw new Error("out_of_sample 只能填「是」或「否」。");
        lines.push("out_of_sample: " + flag);
      }
      add("note", f.note);
      lines.push("~~~");
      return lines.join("\n");
    }

    /**
     * 观点复盘表单 → `~~~review … ~~~` 块文本。
     * fields: {title, published, reviewDate, assumptions, judgement, indicators, outcome, verdict, note}
     */
    function reviewSpec(fields) {
      var f = fields || {};
      var lines = ["~~~review"];
      var defs = [
        ["title", "title"],
        ["published", "published"],
        ["review_date", "reviewDate"],
        ["assumptions", "assumptions"],
        ["judgement", "judgement"],
        ["indicators", "indicators"],
        ["outcome", "outcome"],
        ["verdict", "verdict"],
        ["note", "note"]
      ];
      defs.forEach(function (pair) {
        var value = oneLine(f[pair[1]]);
        if (value) lines.push(pair[0] + ": " + value);
      });
      if (lines.length === 1) {
        throw new Error("~~~review 内容为空：至少填写一个字段（如 title、assumptions、judgement 或 outcome）。");
      }
      lines.push("~~~");
      return lines.join("\n");
    }

    /**
     * 数据快照卡片表单 → `~~~snapshot … ~~~` 块文本。
     * fields: {source, period, asOf, rows, revisions（多行文本，每行一条）, note}
     */
    function snapshotSpec(fields) {
      var f = fields || {};
      var lines = ["~~~snapshot"];
      function add(key, value) {
        var text = oneLine(value);
        if (text) lines.push(key + ": " + text);
      }
      add("source", f.source);
      add("period", f.period);
      add("as_of", f.asOf);
      add("rows", f.rows);
      var revisions = String(f.revisions == null ? "" : f.revisions).replace(/\r\n?/g, "\n").split("\n");
      revisions.forEach(function (raw) {
        var value = oneLine(raw);
        if (value) lines.push("revision: " + value);
      });
      add("note", f.note);
      if (lines.length === 1) {
        throw new Error("~~~snapshot 内容为空：至少填写 source、period、as_of、rows、revision 或 note 之一。");
      }
      lines.push("~~~");
      return lines.join("\n");
    }

    function specFromForm(kind, fields) {
      var type = String(kind || "").toLowerCase();
      if (type === "chart") return chartSpec(fields);
      if (type === "backtest") return backtestSpec(fields);
      if (type === "review") return reviewSpec(fields);
      if (type === "snapshot") return snapshotSpec(fields);
      throw new Error("不支持的块类型：" + clip(kind, 20) + "（可用：chart、backtest、review、snapshot）。");
    }

    /** 解析单块文本或 {kind, content}，返回带 kind 的表单字段（纯函数）。 */
    function parseBlockFields(input) {
      var kind = "";
      var content = "";
      if (input && typeof input === "object" && typeof input.kind === "string") {
        kind = input.kind;
        content = input.content == null ? "" : String(input.content);
      } else if (typeof input === "string") {
        var blocks = parseBlocks(input);
        if (!blocks.length) throw new Error("没有找到 ~~~chart / ~~~backtest / ~~~review / ~~~snapshot 块。");
        kind = blocks[0].kind;
        content = blocks[0].content;
      } else {
        throw new Error("parseBlockFields 需要块文本或 {kind, content}。");
      }
      var values = fillFormFromBlock(kind, content);
      values.kind = String(kind).toLowerCase();
      return values;
    }

    /* ------------------------------------------------------------------ *
     * 快照库的纯函数：slug 校验与保存 payload
     * ------------------------------------------------------------------ */

    /** 前端预校验快照名称；返回 "" 表示通过，否则返回中文提示（与 research_store.py 规则一致）。 */
    function slugError(name) {
      var value = trim(name);
      if (!value) return "请填写快照名称（小写字母、数字、连字符或下划线）。";
      if (!SLUG_RE.test(value)) {
        return "快照名称只允许小写字母、数字、连字符（-）和下划线（_），长度 1–64；不能包含中文、空格、点号或斜杠。";
      }
      if (RESERVED_NAMES.test(value)) return "「" + value + "」是系统保留名，请换一个名称（例如加后缀 -data）。";
      return "";
    }

    /** 快照库保存表单 → POST /api/manage/research 的 payload（op:"save"）。 */
    function buildSnapshotPayload(fields) {
      var f = fields || {};
      return {
        name: trim(f.name),
        source: trim(f.source),
        collected_at: trim(f.collectedAt),
        period: trim(f.period),
        data: f.data == null ? "" : String(f.data),
        note: trim(f.note)
      };
    }

    /* ------------------------------------------------------------------ *
     * DOM 小工具
     * ------------------------------------------------------------------ */

    function make(tag, className, text) {
      var node = doc.createElement(tag);
      if (className) node.className = className;
      if (text != null) node.textContent = String(text);
      return node;
    }

    function setAttr(node, name, value) {
      if (value === false || value == null) return;
      node.setAttribute(name, value === true ? "" : String(value));
    }

    function inputControl(type, fieldName, placeholder) {
      var node = make("input", "rt-input");
      node.type = type || "text";
      setAttr(node, "data-rt-field", fieldName);
      setAttr(node, "placeholder", placeholder || "");
      setAttr(node, "autocomplete", "off");
      setAttr(node, "spellcheck", "false");
      return node;
    }

    function textareaControl(fieldName, rows, placeholder) {
      var node = make("textarea", "rt-input rt-textarea");
      setAttr(node, "data-rt-field", fieldName);
      setAttr(node, "rows", rows || 4);
      setAttr(node, "spellcheck", "false");
      setAttr(node, "placeholder", placeholder || "");
      return node;
    }

    function selectControl(fieldName, multiple, size) {
      var node = make("select", "rt-input rt-select");
      setAttr(node, "data-rt-field", fieldName);
      if (multiple) {
        node.multiple = true;
        setAttr(node, "size", size || 4);
      }
      return node;
    }

    /** 重建下拉选项并设置选中项；selectedValues 是值数组。 */
    function fillOptions(node, options, selectedValues) {
      var chosen = {};
      (selectedValues || []).forEach(function (value) { chosen[String(value)] = true; });
      node.replaceChildren();
      (options || []).forEach(function (item) {
        var option = make("option");
        option.value = String(item.value);
        option.textContent = String(item.label);
        if (chosen[String(item.value)]) option.selected = true;
        node.appendChild(option);
      });
      if (!node.multiple && selectedValues && selectedValues.length) {
        node.value = String(selectedValues[0]);
      }
    }

    /** 读取下拉当前值：单选返回 [value]，多选按 options 的 selected 顺序返回。 */
    function selectedValues(node) {
      if (!node) return [];
      if (!node.multiple) {
        return node.value === "" || node.value == null ? [] : [String(node.value)];
      }
      var result = [];
      var options = node.options || [];
      for (var i = 0; i < options.length; i++) {
        if (options[i].selected) result.push(String(options[i].value));
      }
      return result;
    }

    function setControlValue(control, value) {
      if (control) control.value = value == null ? "" : String(value);
    }

    function getBridge() {
      return (win && (win.Studio || win.StudioBridge || win.EdwardStudio)) || {};
    }

    function getEditor() {
      var editor = doc && typeof doc.querySelector === "function" ? doc.querySelector("[data-editor]") : null;
      if (!editor) {
        var bridge = getBridge();
        if (bridge.els && bridge.els.editor) editor = bridge.els.editor;
      }
      return editor || null;
    }

    function notifyToast(title, text, kind) {
      var bridge = getBridge();
      if (typeof bridge.toast === "function") {
        try { bridge.toast(title, text, kind || "info"); } catch (error) { void error; }
      }
    }

    function setStatus(text, kind) {
      if (!ui || !ui.status) return;
      ui.status.textContent = String(text == null ? "" : text);
      ui.status.className = "rt-status" + (kind ? " is-" + kind : "");
    }

    function setLibraryNotice(text, kind) {
      if (!ui) return;
      var node = ui.controls["library.notice"];
      if (!node) return;
      node.textContent = String(text == null ? "" : text);
      node.className = "rt-library-note" + (kind ? " is-" + kind : "");
    }

    /* ------------------------------------------------------------------ *
     * 表单读取（DOM → 纯函数字段）
     * ------------------------------------------------------------------ */

    function readValue(name) {
      var control = ui.controls[name];
      return control && control.value != null ? String(control.value) : "";
    }

    function readForm(kind) {
      if (kind === "chart") {
        return {
          title: readValue("chart.title"),
          type: readValue("chart.type") || "line",
          unit: readValue("chart.unit"),
          unitRight: readValue("chart.unitRight"),
          currency: readValue("chart.currency"),
          source: readValue("chart.source"),
          asOf: readValue("chart.asOf"),
          method: readValue("chart.method"),
          note: readValue("chart.note"),
          series: readValue("chart.series"),
          right: readValue("chart.right"),
          data: readValue("chart.data"),
          labelCol: readValue("chart.labelCol"),
          valueCols: selectedValues(ui.controls["chart.valueCols"]),
          openCol: readValue("chart.openCol"),
          highCol: readValue("chart.highCol"),
          lowCol: readValue("chart.lowCol"),
          closeCol: readValue("chart.closeCol")
        };
      }
      if (kind === "backtest") {
        return {
          title: readValue("backtest.title"),
          equity: readValue("backtest.equity"),
          benchmark: readValue("backtest.benchmark"),
          periods: readValue("backtest.periods"),
          rf: readValue("backtest.rf"),
          fees: readValue("backtest.fees"),
          slippage: readValue("backtest.slippage"),
          oos: readValue("backtest.oos"),
          oosStart: readValue("backtest.oosStart"),
          oosEnd: readValue("backtest.oosEnd"),
          paramFreeze: readValue("backtest.paramFreeze"),
          testEvidence: readValue("backtest.testEvidence"),
          method: readValue("backtest.method"),
          source: readValue("backtest.source"),
          asOf: readValue("backtest.asOf"),
          outOfSample: readValue("backtest.outOfSample"),
          note: readValue("backtest.note")
        };
      }
      if (kind === "review") {
        return {
          title: readValue("review.title"),
          published: readValue("review.published"),
          reviewDate: readValue("review.reviewDate"),
          assumptions: readValue("review.assumptions"),
          judgement: readValue("review.judgement"),
          indicators: readValue("review.indicators"),
          outcome: readValue("review.outcome"),
          verdict: readValue("review.verdict"),
          note: readValue("review.note")
        };
      }
      if (kind === "snapshot") {
        return {
          source: readValue("snapshot.source"),
          period: readValue("snapshot.period"),
          asOf: readValue("snapshot.asOf"),
          rows: readValue("snapshot.rows"),
          revisions: readValue("snapshot.revisions"),
          note: readValue("snapshot.note")
        };
      }
      if (kind === "library") {
        return {
          name: readValue("library.name"),
          source: readValue("library.source"),
          collectedAt: readValue("library.collectedAt"),
          period: readValue("library.period"),
          note: readValue("library.note"),
          data: readValue("library.data")
        };
      }
      return {};
    }

    /* ------------------------------------------------------------------ *
     * 预览
     * ------------------------------------------------------------------ */

    function refreshPreview(kind) {
      if (!ui || !ui.previews[kind]) return;
      var preview = ui.previews[kind];
      var note = ui.previewNotes[kind];
      try {
        var text = specFromForm(kind, readForm(kind));
        var previewText = text;
        if (text.length > 60000) {
          // 超大数据只截断「预览」；点击插入时仍写入完整块。
          previewText =
            text.slice(0, 60000) +
            "\n…（预览已截断：完整块共 " + text.length + " 字符、" + text.split("\n").length + " 行，插入时会写入完整内容）";
        }
        preview.textContent = previewText;
        if (preview.classList) preview.classList.remove("is-error");
        if (note) note.textContent = "共 " + text.split("\n").length + " 行 · 插入前请确认数据可公开";
      } catch (error) {
        preview.textContent = "无法生成：" + messageOf(error);
        if (preview.classList) preview.classList.add("is-error");
        if (note) note.textContent = "请按提示修正表单";
      }
      if (kind === "chart") scheduleChartPreview();
    }

    /* ------------------------------------------------------------------ *
     * 图表实时预览：POST /api/manage/chart-preview → sandbox="" 的 iframe.srcdoc
     *
     * 安全约束：服务端返回的 HTML 只写入 iframe 的 srcdoc 属性，iframe 固定 sandbox=""
     * （不授予脚本执行或同源权限），脚本不会执行、也无法触碰主文档；绝不把返回的 HTML
     * 写进主文档的 innerHTML/textContent。接口缺失或出错时回退到块文本预览。
     * ------------------------------------------------------------------ */

    function chartPreviewLang() {
      var editor = getEditor();
      var raw = editor && typeof editor.lang === "string" ? editor.lang : "";
      if (!raw && doc && doc.documentElement) raw = String(doc.documentElement.lang || "");
      return /^en\b/i.test(raw) ? "en" : "zh";
    }

    function chartPreviewError(error) {
      if (error && error.network) return "无法连接 Local Studio，请确认 studio.py 仍在运行。";
      var status = error && error.status;
      if (status === 404 || status === 405 || status === 501) {
        return "当前 Studio 后端尚未接入图表预览接口（" + CHART_PREVIEW_API + "）。";
      }
      return messageOf(error) || "图表预览请求失败。";
    }

    function showChartFallback(text) {
      if (!ui || !ui.chartPreview) return;
      var cp = ui.chartPreview;
      cp.frame.srcdoc = "";
      cp.frame.hidden = true;
      cp.fallback.hidden = false;
      cp.fallback.textContent = text;
      if (cp.fallback.classList) cp.fallback.classList.add("is-error");
      cp.status = "fallback";
      cp.error = text;
      cp.note.textContent = "已回退到块文本预览";
    }

    /** chartSpec 产出的是带 ~~~chart 围栏的完整块；预览接口按 charts.render(spec) 只接收块正文。 */
    function chartPreviewSpec(blockText) {
      var lines = String(blockText == null ? "" : blockText).replace(/\r\n?/g, "\n").split("\n");
      if (lines.length >= 2 && lines[0].indexOf("~~~") === 0 && lines[lines.length - 1] === "~~~") {
        return lines.slice(1, -1).join("\n");
      }
      return lines.join("\n");
    }

    function runChartPreview() {
      if (!ui || !ui.chartPreview) return;
      var cp = ui.chartPreview;
      var spec;
      try {
        spec = chartPreviewSpec(chartSpec(readForm("chart")));
      } catch (error) {
        // 前端校验失败：显示中文错误，不发送预览请求。
        cp.seq += 1;
        cp.lastSpec = "";
        cp.lastLang = "";
        showChartFallback("无法生成图表预览：" + messageOf(error));
        cp.status = "invalid";
        cp.error = messageOf(error);
        cp.note.textContent = "请先修正表单（未发送预览请求）";
        return;
      }
      var lang = chartPreviewLang();
      if (spec === cp.lastSpec && lang === cp.lastLang && cp.status === "ready") return;
      var token = (cp.seq += 1);
      cp.status = "loading";
      cp.error = "";
      if (cp.note.classList) cp.note.classList.remove("is-error");
      cp.note.textContent = "正在生成预览…";
      callApi(CHART_PREVIEW_API, { method: "POST", body: { spec: spec, lang: lang } }).then(
        function (data) {
          if (!ui || !ui.chartPreview || token !== cp.seq) return;
          var html = data && typeof data.html === "string" ? data.html : "";
          if (!data || data.ok !== true || !html) {
            showChartFallback("图表预览接口返回了无法识别的数据，已回退到块文本预览。");
            return;
          }
          // 只进沙箱 iframe 的 srcdoc；sandbox="" 在 addPreview 里固定设置，这里不解除。
          cp.frame.srcdoc = html;
          cp.frame.hidden = false;
          cp.fallback.hidden = true;
          cp.fallback.textContent = "";
          if (cp.fallback.classList) cp.fallback.classList.remove("is-error");
          cp.lastSpec = spec;
          cp.lastLang = lang;
          cp.status = "ready";
          cp.error = "";
          cp.note.textContent = "已生成 SVG 预览（沙箱 iframe，不执行脚本）";
        },
        function (error) {
          if (!ui || !ui.chartPreview || token !== cp.seq) return;
          cp.lastSpec = "";
          cp.lastLang = "";
          showChartFallback(
            "实时预览暂不可用：" + chartPreviewError(error) + " 仍可查看上方块文本预览并插入正文。"
          );
        }
      );
    }

    function scheduleChartPreview() {
      if (!ui || !ui.chartPreview) return;
      var cp = ui.chartPreview;
      var timerFn = win && typeof win.setTimeout === "function" ? win.setTimeout : null;
      var clearFn = win && typeof win.clearTimeout === "function" ? win.clearTimeout : null;
      if (typeof timerFn !== "function") return;
      if (cp.timer && typeof clearFn === "function") clearFn.call(win, cp.timer);
      cp.timer = timerFn.call(win, function () {
        cp.timer = 0;
        runChartPreview();
      }, CHART_PREVIEW_DEBOUNCE_MS);
    }

    /* ------------------------------------------------------------------ *
     * 图表页：CSV 列选择与联动
     * ------------------------------------------------------------------ */

    function updateChartModeVisibility() {
      if (!ui) return;
      var type = readValue("chart.type") || "line";
      var candle = type === "candlestick";
      var dual = type === "dual";
      if (ui.wraps["chart.valueCols"]) ui.wraps["chart.valueCols"].hidden = candle;
      if (ui.wraps["chart.series"]) ui.wraps["chart.series"].hidden = candle;
      if (ui.wraps["chart.right"]) ui.wraps["chart.right"].hidden = !dual;
      if (ui.wraps["chart.unitRight"]) ui.wraps["chart.unitRight"].hidden = !dual;
      if (ui.chart && ui.chart.candleWrap) ui.chart.candleWrap.hidden = !candle;
    }

    function updateChartSeriesAuto() {
      if (!ui || !ui.chart) return;
      var type = readValue("chart.type") || "line";
      if (type === "candlestick") return;
      var csv = parseCsv(readValue("chart.data"));
      var header = csv.header;
      var labelIdx = Number(readValue("chart.labelCol"));
      var values = selectedValues(ui.controls["chart.valueCols"]).filter(function (value) {
        return Number(value) !== labelIdx;
      });
      var names = autoSeriesNames(
        values.map(function (value) {
          var index = Number(value);
          return header[index] || "数值" + (index + 1);
        }),
        "序列"
      );
      var auto = names.join(", ");
      var current = trim(readValue("chart.series"));
      if (current === "" || current === ui.chart.seriesAuto) {
        setControlValue(ui.controls["chart.series"], auto);
        ui.chart.seriesAuto = auto;
      }
    }

    /** 按当前 CSV 重建标签列/数值列/K 线映射下拉；keepLabel/keepValues 决定是否保留原选择。 */
    function refreshChartColumns(options) {
      if (!ui) return;
      var opts = options || {};
      var controls = ui.controls;
      var csv = parseCsv(readValue("chart.data"));
      var header = csv.header;
      var previousLabel = opts.keepLabel ? readValue("chart.labelCol") : "";
      var previousValues = opts.keepValues ? selectedValues(controls["chart.valueCols"]) : [];
      var labelOptions = header.map(function (name, index) { return { value: index, label: name }; });
      var wantedLabel =
        previousLabel !== "" && header[Number(previousLabel)] !== undefined ? previousLabel : "0";
      fillOptions(controls["chart.labelCol"], labelOptions, [wantedLabel]);
      var labelIdx = Number(controls["chart.labelCol"].value);
      if (!isFinite(labelIdx) || labelIdx < 0 || labelIdx >= header.length) labelIdx = 0;
      var valueOptions = header.map(function (name, index) {
        return { value: index, label: name + (index === labelIdx ? "（当前标签列）" : "") };
      });
      var candidates = [];
      for (var i = 0; i < header.length; i++) if (i !== labelIdx) candidates.push(String(i));
      var chosen = previousValues.filter(function (value) {
        return Number(value) !== labelIdx && header[Number(value)] !== undefined;
      });
      if (!chosen.length && candidates.length) chosen = [candidates[0]];
      fillOptions(controls["chart.valueCols"], valueOptions, chosen);
      var candleKeys = ["openCol", "highCol", "lowCol", "closeCol"];
      var candleDefaults = { openCol: 1, highCol: 2, lowCol: 3, closeCol: 4 };
      var candleWants = {};
      candleKeys.forEach(function (key) {
        var control = controls["chart." + key];
        var previous = opts.keepValues ? String(control.value) : "";
        var want =
          previous !== "" && header[Number(previous)] !== undefined
            ? Number(previous)
            : candleDefaults[key];
        if (!header.length) want = 0;
        else if (want > header.length - 1) want = header.length - 1;
        candleWants[key] = want;
      });
      // 切到 K 线或换了 CSV 后，旧映射可能重复（例如 1,2,2,2）或与日期列冲突；
      // 这时回到默认的 1/2/3/4（按列数截断），避免沿用旧列号导致“列必须互不相同”。
      function candleMappingValid(wants) {
        var seen = {};
        for (var k = 0; k < candleKeys.length; k++) {
          var index = wants[candleKeys[k]];
          if (index === labelIdx || seen[index]) return false;
          seen[index] = true;
        }
        return true;
      }
      if (!candleMappingValid(candleWants)) {
        candleKeys.forEach(function (key) {
          var want = candleDefaults[key];
          if (!header.length) want = 0;
          else if (want > header.length - 1) want = header.length - 1;
          candleWants[key] = want;
        });
      }
      candleKeys.forEach(function (key) {
        fillOptions(controls["chart." + key], labelOptions, [String(candleWants[key])]);
      });
      updateChartModeVisibility();
      updateChartSeriesAuto();
      refreshPreview("chart");
    }

    /** 把 fillFormFromBlock("chart", …) 的结果回填到图表表单（编辑现有块用）。 */
    function fillChartForm(values) {
      var controls = ui.controls;
      setControlValue(controls["chart.type"], values.type || "line");
      setControlValue(controls["chart.title"], values.title || "");
      setControlValue(controls["chart.unit"], values.unit || "");
      setControlValue(controls["chart.unitRight"], values.unitRight || "");
      setControlValue(controls["chart.currency"], values.currency || "");
      setControlValue(controls["chart.source"], values.source || "");
      setControlValue(controls["chart.asOf"], values.asOf || "");
      setControlValue(controls["chart.method"], values.method || "");
      setControlValue(controls["chart.note"], values.note || "");
      setControlValue(controls["chart.data"], values.data || "");
      setControlValue(controls["chart.series"], values.series || "");
      setControlValue(controls["chart.right"], values.right || "");
      var csv = parseCsv(values.data || "");
      var header = csv.header;
      var labelOptions = header.map(function (name, index) { return { value: index, label: name }; });
      fillOptions(controls["chart.labelCol"], labelOptions, [String(values.labelCol == null ? 0 : values.labelCol)]);
      fillOptions(controls["chart.valueCols"], labelOptions, (values.valueCols || []).map(String));
      var fallbacks = { openCol: 1, highCol: 2, lowCol: 3, closeCol: 4 };
      Object.keys(fallbacks).forEach(function (key) {
        var wanted = values[key] == null ? fallbacks[key] : values[key];
        fillOptions(controls["chart." + key], labelOptions, [String(wanted)]);
      });
      ui.chart.seriesAuto = trim(values.series) ? null : "";
      updateChartModeVisibility();
      refreshPreview("chart");
    }

    function handleChartFile(event) {
      var input = event && event.target;
      var file = input && input.files && input.files[0];
      if (!file) return;
      if (typeof file.size === "number" && file.size > MAX_FILE_BYTES) {
        setStatus("CSV 文件超过 2 MB：请先在本地精简数据（单份快照的上限也是 2 MB）。", "error");
        return;
      }
      var Reader = (win && win.FileReader) || (typeof FileReader !== "undefined" ? FileReader : null);
      if (!Reader) {
        setStatus("当前浏览器不支持读取本机文件，请直接粘贴 CSV 文本。", "error");
        return;
      }
      setStatus("正在读取本机文件（只在本机浏览器内处理，不会上传）…", "");
      var reader = new Reader();
      reader.onload = function () {
        var text = String(reader.result == null ? "" : reader.result);
        setControlValue(ui.controls["chart.data"], text);
        refreshChartColumns({ keepLabel: false, keepValues: false });
        var parsed = parseCsv(text);
        setStatus(
          "已读取本机文件「" + (file.name || "CSV") + "」：" + parsed.rows.length +
            " 行数据、表头 " + parsed.header.length + " 列（仅在本机浏览器内处理，未上传）。",
          "ok"
        );
      };
      reader.onerror = function () {
        setStatus("读取失败：请确认文件是 UTF-8 编码的 CSV，或直接粘贴文本。", "error");
      };
      reader.readAsText(file, "utf-8");
    }

    /* ------------------------------------------------------------------ *
     * 编辑现有块：读取光标处块、插入/替换
     * ------------------------------------------------------------------ */

    function updateEditingBar() {
      if (!ui || !ui.editBar) return;
      var editing = state.editing;
      if (editing) {
        ui.editBar.hidden = false;
        ui.editBarText.textContent =
          "正在编辑光标处的 " + KIND_LABEL[editing.kind] + " 块：点击「插入正文」将替换原块，而不是追加。";
      } else {
        ui.editBar.hidden = true;
        ui.editBarText.textContent = "";
      }
    }

    function fillFormFromValues(kind, values) {
      var controls = ui.controls;
      if (kind === "chart") {
        fillChartForm(values);
        return;
      }
      if (kind === "backtest") {
        setControlValue(controls["backtest.title"], values.title || "");
        setControlValue(controls["backtest.source"], values.source || "");
        setControlValue(controls["backtest.asOf"], values.asOf || "");
        setControlValue(controls["backtest.method"], values.method || "");
        setControlValue(controls["backtest.note"], values.note || "");
        setControlValue(controls["backtest.equity"], values.equity || "");
        setControlValue(controls["backtest.benchmark"], values.benchmark || "");
        setControlValue(controls["backtest.rf"], values.rf || "");
        setControlValue(controls["backtest.periods"], values.periods || "");
        setControlValue(controls["backtest.fees"], values.fees || "");
        setControlValue(controls["backtest.slippage"], values.slippage || "");
        setControlValue(controls["backtest.oos"], values.oos || "");
        setControlValue(controls["backtest.oosStart"], values.oosStart || "");
        setControlValue(controls["backtest.oosEnd"], values.oosEnd || "");
        setControlValue(controls["backtest.paramFreeze"], values.paramFreeze || "");
        setControlValue(controls["backtest.testEvidence"], values.testEvidence || "");
        setControlValue(controls["backtest.outOfSample"], values.outOfSample || "");
        refreshPreview("backtest");
        return;
      }
      if (kind === "review") {
        setControlValue(controls["review.title"], values.title || "");
        setControlValue(controls["review.published"], values.published || "");
        setControlValue(controls["review.reviewDate"], values.reviewDate || "");
        setControlValue(controls["review.assumptions"], values.assumptions || "");
        setControlValue(controls["review.judgement"], values.judgement || "");
        setControlValue(controls["review.indicators"], values.indicators || "");
        setControlValue(controls["review.outcome"], values.outcome || "");
        setControlValue(controls["review.verdict"], values.verdict || "");
        setControlValue(controls["review.note"], values.note || "");
        refreshPreview("review");
        return;
      }
      if (kind === "snapshot") {
        setControlValue(controls["snapshot.source"], values.source || "");
        setControlValue(controls["snapshot.period"], values.period || "");
        setControlValue(controls["snapshot.asOf"], values.asOf || "");
        setControlValue(controls["snapshot.rows"], values.rows || "");
        setControlValue(controls["snapshot.revisions"], values.revisions || "");
        setControlValue(controls["snapshot.note"], values.note || "");
        refreshPreview("snapshot");
      }
    }

    /** 读取光标处的块，回填对应表单并进入「替换原块」状态；返回是否找到。 */
    function loadBlockAtCursor(showMessage) {
      var editor = getEditor();
      if (!editor) {
        if (showMessage) setStatus("找不到正文编辑器：请先在 Studio 里打开一篇文章。", "error");
        return false;
      }
      var value = String(editor.value == null ? "" : editor.value);
      var cursor = typeof editor.selectionStart === "number" ? editor.selectionStart : value.length;
      var found = blockAt(value, cursor);
      if (!found) {
        state.editing = null;
        updateEditingBar();
        if (showMessage) {
          setStatus(
            "光标不在 ~~~chart / ~~~backtest / ~~~review / ~~~snapshot 块内：可以直接填写表单后插入新块。",
            ""
          );
        }
        return false;
      }
      var values;
      try {
        values = fillFormFromBlock(found.kind, found.content);
      } catch (error) {
        state.editing = null;
        updateEditingBar();
        setStatus("无法读取光标处的块：" + messageOf(error), "error");
        return false;
      }
      fillFormFromValues(found.kind, values);
      state.editing = { kind: found.kind, start: found.start, end: found.end, text: found.text };
      updateEditingBar();
      activateTab(found.kind);
      if (showMessage) {
        setStatus(
          "已读取光标处的 " + KIND_LABEL[found.kind] + " 块；修改后点击「插入正文」会替换原块。",
          "ok"
        );
      }
      return true;
    }

    function dispatchEditorInput(editor) {
      var EventCtor = (win && win.Event) || (typeof Event !== "undefined" ? Event : null);
      try {
        if (EventCtor) editor.dispatchEvent(new EventCtor("input", { bubbles: true }));
        else editor.dispatchEvent({ type: "input", bubbles: true });
      } catch (error) {
        try { editor.dispatchEvent({ type: "input", bubbles: true }); } catch (ignored) { void ignored; }
      }
    }

    /** 用 text 替换 [start, end)，并把光标放到 collapseTo；派发 input 事件通知 Studio。 */
    function replaceRange(editor, start, end, text, collapseTo) {
      var value = String(editor.value == null ? "" : editor.value);
      if (typeof editor.setRangeText === "function") {
        editor.setRangeText(text, start, end, "end");
      } else {
        editor.value = value.slice(0, start) + text + value.slice(end);
      }
      var caret = typeof collapseTo === "number" ? collapseTo : start + text.length;
      try {
        editor.selectionStart = caret;
        editor.selectionEnd = caret;
      } catch (error) { void error; }
      try { if (typeof editor.focus === "function") editor.focus(); } catch (error) { void error; }
      dispatchEditorInput(editor);
    }

    function locateBlock(after, kind, text, around) {
      var blocks = parseBlocks(after);
      var best = null;
      var bestDistance = Infinity;
      blocks.forEach(function (block) {
        if (block.kind !== kind) return;
        if (after.slice(block.start, block.end) !== text) return;
        var distance = Math.abs(block.start - around);
        if (distance < bestDistance) {
          best = block;
          bestDistance = distance;
        }
      });
      return best;
    }

    /**
     * 把块文本写入编辑器：
     *   - 若 state.editing 指向的同类块仍存在（按起始偏移与 kind 匹配），替换原块；
     *   - 否则在光标/选区处插入（与 studio.js 的 insertBlock 相同的换行规则）。
     * 返回 {ok, replaced, start, end} 或 {ok:false, message}。
     */
    function insertOrReplace(editor, kind, text) {
      var value = String(editor.value == null ? "" : editor.value);
      var editing = state.editing;
      if (editing && editing.kind === kind) {
        var blocks = parseBlocks(value);
        for (var i = 0; i < blocks.length; i++) {
          if (blocks[i].kind === kind && blocks[i].start === editing.start) {
            var replaceStart = blocks[i].start;
            var replaceEnd = blocks[i].end;
            replaceRange(editor, replaceStart, replaceEnd, text, replaceStart + text.length);
            return { ok: true, replaced: true, start: replaceStart, end: replaceStart + text.length };
          }
        }
      }
      var selStart = typeof editor.selectionStart === "number" ? editor.selectionStart : value.length;
      var selEnd = typeof editor.selectionEnd === "number" ? editor.selectionEnd : selStart;
      selStart = Math.max(0, Math.min(value.length, selStart));
      selEnd = Math.max(selStart, Math.min(value.length, selEnd));
      var bridge = getBridge();
      if (typeof bridge.insertBlock === "function") {
        try {
          bridge.insertBlock(text);
          var after = String(editor.value == null ? "" : editor.value);
          var inserted = locateBlock(after, kind, text, selStart);
          if (inserted) {
            try {
              editor.selectionStart = inserted.end;
              editor.selectionEnd = inserted.end;
            } catch (error) { void error; }
            return { ok: true, replaced: false, start: inserted.start, end: inserted.end };
          }
        } catch (error) {
          /* 桥不可用：退回自有插入。 */
        }
      }
      var leading = selStart > 0 && value.charAt(selStart - 1) !== "\n" ? "\n" : "";
      var trailing = value.charAt(selEnd) === "\n" ? "" : "\n";
      var insertion = leading + text + trailing;
      var blockStart = selStart + leading.length;
      replaceRange(editor, selStart, selEnd, insertion, blockStart + text.length);
      return { ok: true, replaced: false, start: blockStart, end: blockStart + text.length };
    }

    function handleInsert(kind) {
      var editor = getEditor();
      if (!editor) {
        setStatus("找不到正文编辑器：请先在 Studio 里打开一篇文章。", "error");
        return;
      }
      var text;
      try {
        text = specFromForm(kind, readForm(kind));
      } catch (error) {
        refreshPreview(kind);
        setStatus("无法插入：" + messageOf(error), "error");
        return;
      }
      var result = insertOrReplace(editor, kind, text);
      if (!result.ok) {
        setStatus(result.message || "插入失败。", "error");
        return;
      }
      state.editing = { kind: kind, start: result.start, end: result.end, text: text };
      updateEditingBar();
      var label = KIND_LABEL[kind];
      setStatus(
        (result.replaced ? "已替换原 " : "已插入 ") + label + " 块（共 " + text.split("\n").length + " 行）。" +
          (result.replaced ? "" : "再次点击「插入正文」会替换刚插入的块，不会重复追加。"),
        "ok"
      );
      notifyToast("研究工具", (result.replaced ? "已替换 " : "已插入 ") + label + " 块", "success");
    }

    function cancelEditing() {
      state.editing = null;
      updateEditingBar();
      setStatus("已取消编辑：接下来会在光标处插入新块。", "");
    }

    function clearPanel(kind) {
      if (!ui) return;
      var prefix = kind + ".";
      Object.keys(ui.controls).forEach(function (name) {
        if (name.indexOf(prefix) !== 0) return;
        var control = ui.controls[name];
        if (name === "chart.file") return;
        if (name === kind + ".outOfSample") {
          control.value = "";
          return;
        }
        if (control.tagName === "SELECT") return;
        if (name === kind + ".type") {
          control.value = "line";
          return;
        }
        control.value = "";
      });
      if (kind === "chart") {
        ui.chart.seriesAuto = "";
        refreshChartColumns({ keepLabel: false, keepValues: false });
      } else {
        refreshPreview(kind);
      }
      setStatus("已清空「" + PANEL_LABEL[kind] + "」表单。", "");
    }

    /* ------------------------------------------------------------------ *
     * 快照库：/api/manage/research 请求
     * ------------------------------------------------------------------ */

    async function callApi(path, options) {
      var bridge = getBridge();
      if (typeof bridge.api === "function") return bridge.api(path, options);
      var settings = options || {};
      var fetchFn = (win && win.fetch) || (typeof fetch !== "undefined" ? fetch : null);
      if (typeof fetchFn !== "function") throw new Error("当前环境无法发起本机请求。");
      var headers = { Accept: "application/json" };
      var init = { method: settings.method || "GET", headers: headers, cache: "no-store" };
      if (settings.body !== undefined) {
        headers["Content-Type"] = "application/json";
        init.body = JSON.stringify(settings.body);
      }
      var response;
      try {
        response = await fetchFn(path, init);
      } catch (error) {
        var networkError = new Error("无法连接 Local Studio，请确认 studio.py 仍在运行。");
        networkError.network = true;
        throw networkError;
      }
      var raw = "";
      try { raw = await response.text(); } catch (error) { raw = ""; }
      var data = null;
      try { data = raw ? JSON.parse(raw) : {}; } catch (error) { data = null; }
      if (!response.ok) {
        var requestError = new Error(
          (data && (data.error || data.message)) || "请求失败（HTTP " + response.status + "）"
        );
        requestError.status = response.status;
        requestError.detail = data && data.detail;
        throw requestError;
      }
      return data || {};
    }

    function friendlyError(error) {
      if (error && error.network) {
        return "无法连接 Local Studio，请确认 studio.py 仍在运行；快照库暂不可用，其余四个标签页不受影响。";
      }
      var status = error && error.status;
      if (status === 404 || status === 405 || status === 501) {
        return (
          "当前 Studio 后端尚未接入研究快照接口（/api/manage/research）。" +
          "图表、回测、复盘与快照块仍可正常插入；接入后即可在这里保存、对比与导出快照。"
        );
      }
      return messageOf(error) || "研究快照请求失败。";
    }

    async function researchRequest(body) {
      var data = await callApi(RESEARCH_API, { method: "POST", body: body });
      if (!data || typeof data !== "object") {
        throw new Error("研究快照接口返回了无法识别的数据。");
      }
      return data;
    }

    function validSummary(item) {
      return item && typeof item === "object" && typeof item.name === "string" && isFinite(Number(item.version));
    }

    function setLibraryOutput(text) {
      if (ui && ui.controls["library.output"]) ui.controls["library.output"].textContent = String(text == null ? "" : text);
    }

    function renderSnapshotList() {
      if (!ui) return;
      var list = ui.controls["library.list"];
      if (!list) return;
      var library = state.library;
      list.replaceChildren();
      if (!library.snapshots.length) {
        var emptyText = !library.loaded
          ? "正在读取本地快照…"
          : library.available
            ? "还没有快照。把公开数据填入上面的数据框，点击「保存为快照」会生成 v1。"
            : "快照库接口暂不可用；接入 /api/manage/research 后这里会列出本地快照。";
        list.appendChild(make("p", "rt-empty", emptyText));
        return;
      }
      library.snapshots.forEach(function (snapshot) {
        var item = make("button", "rt-snap-item");
        item.type = "button";
        item.setAttribute("data-rt-snap", String(snapshot.name));
        item.setAttribute("data-rt-version", String(snapshot.version));
        if (
          library.selected &&
          library.selected.name === snapshot.name &&
          library.selected.version === Number(snapshot.version)
        ) {
          item.className += " is-selected";
        }
        item.appendChild(make("strong", "rt-snap-name", snapshot.name + " · v" + snapshot.version));
        item.appendChild(
          make(
            "small",
            "rt-snap-meta",
            (snapshot.row_count != null ? snapshot.row_count : "?") + " 行 · 采集 " +
              (snapshot.collected_at || "未填") + " · " + String(snapshot.hash || "").slice(0, 10) + "…"
          )
        );
        if (snapshot.revision && snapshot.revision.summary) {
          item.appendChild(make("span", "rt-snap-rev", String(snapshot.revision.summary)));
        }
        item.addEventListener("click", function () {
          selectSnapshot(snapshot.name, Number(snapshot.version));
        });
        list.appendChild(item);
      });
    }

    function selectSnapshot(name, version) {
      var library = state.library;
      var number = Number(version);
      var versions = library.snapshots
        .filter(function (item) { return item.name === name; })
        .slice()
        .sort(function (a, b) { return Number(a.version) - Number(b.version); });
      library.selected = { name: name, version: number };
      var options = versions.map(function (item) {
        return { value: item.version, label: "v" + item.version + (item.collected_at ? " · " + item.collected_at : "") };
      });
      var index = -1;
      for (var i = 0; i < versions.length; i++) {
        if (Number(versions[i].version) === number) index = i;
      }
      var previous = index > 0 ? Number(versions[index - 1].version) : number;
      fillOptions(ui.controls["library.compareA"], options, [String(previous)]);
      fillOptions(ui.controls["library.compareB"], options, [String(number)]);
      setControlValue(ui.controls["library.compareA"], String(previous));
      setControlValue(ui.controls["library.compareB"], String(number));
      var snapshot = index >= 0 ? versions[index] : null;
      ui.controls["library.selected"].textContent = snapshot
        ? "已选：" + snapshot.name + " · v" + snapshot.version + " · " + snapshot.row_count + " 行 · 哈希 " +
          String(snapshot.hash || "").slice(0, 16) + "… · 保存于 " + (snapshot.saved_at || "未知")
        : "请选择左侧的一个快照版本。";
      library.compare = null;
      setLibraryOutput("");
      renderSnapshotList();
    }

    async function refreshLibrary() {
      if (!ui) return;
      var library = state.library;
      setLibraryNotice("正在读取本地快照…", "");
      try {
        var data = await researchRequest({ op: "list" });
        if (!Array.isArray(data.snapshots)) {
          throw new Error("研究快照接口返回格式不符合约定（缺少 snapshots 列表）。");
        }
        library.snapshots = data.snapshots.filter(validSummary);
        library.available = true;
        library.loaded = true;
        if (library.selected) {
          var stillThere = library.snapshots.some(function (item) {
            return item.name === library.selected.name && Number(item.version) === library.selected.version;
          });
          if (!stillThere) {
            library.selected = null;
            ui.controls["library.selected"].textContent = "请选择左侧的一个快照版本。";
          }
        }
        renderSnapshotList();
        if (library.selected) selectSnapshot(library.selected.name, library.selected.version);
        setLibraryNotice(
          "共 " + library.snapshots.length + " 个版本。保存位置：research/snapshots/<名称>/vN.json（只保存你明确提供的公开数据）。",
          ""
        );
      } catch (error) {
        library.available = false;
        library.loaded = true;
        library.snapshots = [];
        library.selected = null;
        renderSnapshotList();
        setLibraryOutput("");
        var text = friendlyError(error);
        setLibraryNotice(text, "error");
        setStatus(text, "error");
      }
    }

    async function saveSnapshotFromLibrary() {
      if (!ui) return;
      var values = readForm("library");
      var problem = slugError(values.name);
      if (problem) {
        setStatus(problem, "error");
        setLibraryNotice(problem, "error");
        return;
      }
      var csv = parseCsv(values.data);
      if (csv.error || !csv.rows.length) {
        var emptyText = "快照数据为空：请在数据框里粘贴含表头的 CSV（至少一行表头和一行数据），或点击「带入「图表」页 CSV」。";
        setStatus(emptyText, "error");
        setLibraryNotice(emptyText, "error");
        return;
      }
      var payload = buildSnapshotPayload(values);
      setStatus("正在保存快照…", "");
      try {
        var data = await researchRequest({ op: "save", payload: payload });
        var snapshot = data.snapshot || data;
        if (!snapshot || typeof snapshot !== "object" || !snapshot.version) {
          throw new Error("研究快照接口返回格式不符合约定（缺少 snapshot）。");
        }
        var text =
          "已保存快照 " + snapshot.name + " v" + snapshot.version + "（" + snapshot.row_count + " 行，哈希 " +
          String(snapshot.hash || "").slice(0, 12) + "…）。" +
          (snapshot.revision && snapshot.revision.summary ? snapshot.revision.summary : "");
        setStatus(text, "ok");
        state.library.loaded = false;
        await refreshLibrary();
        if (state.library.snapshots.some(function (item) {
          return item.name === snapshot.name && Number(item.version) === Number(snapshot.version);
        })) {
          selectSnapshot(snapshot.name, Number(snapshot.version));
        }
        notifyToast("研究工具", "已保存快照 " + snapshot.name + " v" + snapshot.version, "success");
      } catch (error) {
        var message = "保存快照失败：" + friendlyError(error);
        setStatus(message, "error");
        setLibraryNotice(friendlyError(error), "error");
      }
    }

    function formatCompare(result) {
      var lines = [];
      lines.push("对比 " + result.name + "：" + "v" + result.v1 + " → v" + result.v2);
      lines.push("摘要：" + result.summary);
      lines.push(
        "新增 " + result.added + " 行、删除 " + result.removed + " 行、修改 " + result.changed +
          " 行；行数 " + result.rows_before + " → " + result.rows_after
      );
      (result.added_rows || []).forEach(function (row) {
        lines.push("+ " + row.key + "：" + (row.cells || []).join(", "));
      });
      (result.removed_rows || []).forEach(function (row) {
        lines.push("- " + row.key + "：" + (row.cells || []).join(", "));
      });
      (result.changed_rows || []).forEach(function (row) {
        lines.push("~ " + row.key + "：" + (row.before || []).join(", ") + " → " + (row.after || []).join(", "));
      });
      if (result.identical) lines.push("两版哈希一致，数据完全相同。");
      return lines.join("\n");
    }

    async function compareSelected() {
      if (!ui) return;
      var library = state.library;
      if (!library.selected) {
        setStatus("请先在「本地快照」列表中选择一个版本，再点「对比」。", "error");
        return;
      }
      var name = library.selected.name;
      var first = readValue("library.compareA");
      var second = readValue("library.compareB");
      if (first === "" || second === "") {
        setStatus("请选择要对比的两个版本。", "error");
        return;
      }
      setStatus("正在对比 " + name + " v" + first + " 与 v" + second + "…", "");
      try {
        var data = await researchRequest({ op: "compare", name: name, v1: Number(first), v2: Number(second) });
        var compared = data.compare || data;
        if (!compared || typeof compared !== "object" || typeof compared.summary !== "string") {
          throw new Error("研究快照接口返回格式不符合约定（缺少 compare 摘要）。");
        }
        library.compare = compared;
        setLibraryOutput(formatCompare(compared));
        setStatus("对比完成：" + compared.summary, "ok");
      } catch (error) {
        var message = "对比失败：" + friendlyError(error);
        setStatus(message, "error");
        setLibraryOutput(message);
      }
    }

    function mimeFor(format) {
      if (format === "json") return "application/json;charset=utf-8";
      if (format === "markdown" || format === "md") return "text/markdown;charset=utf-8";
      return "text/csv;charset=utf-8";
    }

    /** 触发浏览器下载；环境不支持（或测试 stub）时返回 false，内容仍显示在输出区。 */
    function downloadText(filename, content, mime) {
      try {
        if (typeof Blob === "undefined" || typeof URL === "undefined" || typeof URL.createObjectURL !== "function") return false;
        if (!doc || typeof doc.createElement !== "function" || !doc.body) return false;
        var blob = new Blob([content], { type: mime || "text/plain;charset=utf-8" });
        var url = URL.createObjectURL(blob);
        var link = doc.createElement("a");
        link.setAttribute("href", url);
        link.setAttribute("download", filename);
        link.style.display = "none";
        doc.body.appendChild(link);
        if (typeof link.click === "function") link.click();
        if (link.parentNode) link.parentNode.removeChild(link);
        if (typeof URL.revokeObjectURL === "function") {
          (win && win.setTimeout ? win.setTimeout : setTimeout)(function () { URL.revokeObjectURL(url); }, 1500);
        }
        return true;
      } catch (error) {
        return false;
      }
    }

    async function exportSelected() {
      if (!ui) return;
      var library = state.library;
      if (!library.selected) {
        setStatus("请先在「本地快照」列表中选择一个版本，再点「导出选中版本」。", "error");
        return;
      }
      var format = readValue("library.exportFormat") || "csv";
      setStatus("正在导出 " + library.selected.name + " v" + library.selected.version + "（" + format + "）…", "");
      try {
        var data = await researchRequest({
          op: "export",
          name: library.selected.name,
          version: library.selected.version,
          format: format
        });
        var exported = data.export || data;
        if (!exported || typeof exported.filename !== "string" || typeof exported.content !== "string") {
          throw new Error("研究快照接口返回格式不符合约定（缺少 filename/content）。");
        }
        library.exportResult = exported;
        setLibraryOutput("导出文件：" + exported.filename + "\n\n" + exported.content);
        var downloaded = downloadText(exported.filename, exported.content, exported.media_type || mimeFor(format));
        setStatus(
          "已导出 " + exported.filename + (downloaded ? "（已开始下载，同时显示在下方）" : "（内容显示在下方，可手动复制保存）"),
          "ok"
        );
      } catch (error) {
        var message = "导出失败：" + friendlyError(error);
        setStatus(message, "error");
        setLibraryOutput(message);
      }
    }

    function fillSnapshotFromSelected() {
      if (!ui) return;
      var library = state.library;
      if (!library.selected) {
        setStatus("请先在「本地快照」列表中选择一个版本，再点「填入「快照块」表单」。", "error");
        return;
      }
      var snapshot = null;
      library.snapshots.forEach(function (item) {
        if (item.name === library.selected.name && Number(item.version) === library.selected.version) snapshot = item;
      });
      if (!snapshot) {
        setStatus("找不到选中的快照摘要，请先刷新列表。", "error");
        return;
      }
      var controls = ui.controls;
      setControlValue(controls["snapshot.source"], snapshot.source || "");
      setControlValue(controls["snapshot.period"], snapshot.period || "");
      var asOf = snapshot.collected_at || (snapshot.saved_at ? String(snapshot.saved_at).slice(0, 10) : "");
      setControlValue(controls["snapshot.asOf"], asOf);
      setControlValue(controls["snapshot.rows"], snapshot.row_count != null ? String(snapshot.row_count) : "");
      var revisions = [];
      if (snapshot.revision && snapshot.revision.summary) {
        var when = snapshot.saved_at ? String(snapshot.saved_at).slice(0, 10) : snapshot.collected_at || "";
        revisions.push((when ? when + " | " : "") + snapshot.revision.summary);
      }
      setControlValue(controls["snapshot.revisions"], revisions.join("\n"));
      setControlValue(controls["snapshot.note"], snapshot.note || "");
      refreshPreview("snapshot");
      activateTab("snapshot");
      setStatus(
        "已把 " + snapshot.name + " v" + snapshot.version + " 的元信息填入「快照」表单；请检查后点击「插入正文」。",
        "ok"
      );
    }

    function pullChartData() {
      if (!ui) return;
      var text = readValue("chart.data");
      if (!trim(text)) {
        setStatus("「图表」页还没有 CSV 数据：请先粘贴或选择 CSV 文件。", "error");
        return;
      }
      setControlValue(ui.controls["library.data"], text);
      var parsed = parseCsv(text);
      setStatus(
        "已把「图表」页的 CSV 数据带入快照数据框（" + parsed.rows.length + " 行、表头 " + parsed.header.length + " 列）。",
        "ok"
      );
    }

    /* ------------------------------------------------------------------ *
     * 对话框与面板构建
     * ------------------------------------------------------------------ */

    function addField(grid, labelText, control, hint) {
      var wrap = make("label", "rt-field");
      wrap.appendChild(make("span", "rt-label", labelText));
      wrap.appendChild(control);
      if (hint) wrap.appendChild(make("small", "rt-hint", hint));
      grid.appendChild(wrap);
      var name = typeof control.getAttribute === "function" ? control.getAttribute("data-rt-field") : "";
      if (name) {
        ui.controls[name] = control;
        ui.wraps[name] = wrap;
      }
      return wrap;
    }

    function addButton(parent, text, action, primary) {
      var button = make("button", "rt-btn" + (primary ? " rt-btn-primary" : ""), text);
      button.type = "button";
      button.setAttribute("data-rt-action", action);
      parent.appendChild(button);
      ui.actions[action] = button;
      return button;
    }

    function addPreview(panel, kind) {
      var wrap = make("div", "rt-preview-wrap");
      var head = make("div", "rt-preview-head");
      head.appendChild(make("span", "rt-preview-title", "块文本预览（将插入正文的内容）"));
      var note = make("span", "rt-preview-note", "");
      head.appendChild(note);
      wrap.appendChild(head);
      var pre = make("pre", "rt-preview");
      pre.setAttribute("data-rt-preview", kind);
      wrap.appendChild(pre);
      if (kind !== "chart") {
        panel.appendChild(wrap);
        ui.previews[kind] = pre;
        ui.previewNotes[kind] = note;
        return;
      }
      // 图表页：块文本预览与实时 SVG 预览并排。服务端 HTML 只进 sandbox="" 的 iframe.srcdoc。
      var row = make("div", "rt-preview-row");
      row.appendChild(wrap);
      var live = make("div", "rt-preview-wrap rt-live-wrap");
      var liveHead = make("div", "rt-preview-head");
      liveHead.appendChild(make("span", "rt-preview-title", "实时图表预览（沙箱 iframe，不执行脚本）"));
      var liveNote = make("span", "rt-preview-note", "");
      liveNote.setAttribute("data-rt-chart-live-note", "");
      liveHead.appendChild(liveNote);
      live.appendChild(liveHead);
      var frame = make("iframe", "rt-chart-frame");
      frame.setAttribute("data-rt-chart-preview", "");
      frame.setAttribute("sandbox", "");
      frame.setAttribute("title", "图表实时预览（沙箱 iframe，不执行脚本）");
      frame.setAttribute("referrerpolicy", "no-referrer");
      frame.setAttribute("loading", "lazy");
      frame.srcdoc = "";
      frame.hidden = true;
      live.appendChild(frame);
      var fallback = make(
        "p",
        "rt-chart-fallback",
        "填写有效数据后在此显示实时 SVG 预览（沙箱 iframe，不执行脚本）。"
      );
      fallback.setAttribute("data-rt-chart-fallback", "");
      live.appendChild(fallback);
      row.appendChild(live);
      panel.appendChild(row);
      ui.previews[kind] = pre;
      ui.previewNotes[kind] = note;
      ui.chartPreview = {
        frame: frame,
        note: liveNote,
        fallback: fallback,
        timer: 0,
        seq: 0,
        lastSpec: "",
        lastLang: "",
        status: "idle",
        error: ""
      };
    }

    function addActions(panel, kind) {
      var actions = make("div", "rt-actions");
      addButton(actions, "插入正文", kind + ".insert", true);
      addButton(actions, "读取光标处块", kind + ".read", false);
      addButton(actions, "清空表单", kind + ".clear", false);
      panel.appendChild(actions);
      return actions;
    }

    function panelFor(name) {
      var panel = make("section", "rt-panel");
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("data-rt-panel", name);
      panel.hidden = name !== "chart";
      ui.panels[name] = panel;
      ui.body.appendChild(panel);
      return panel;
    }

    function buildChartPanel() {
      var panel = panelFor("chart");
      panel.appendChild(
        make(
          "p",
          "rt-note",
          "把带表头的 CSV 变成 ~~~chart 图表。数据只在本机浏览器内处理、不上传；插入后数据会随正文公开，请勿粘贴真实持仓、客户信息或未公开的私稿。"
        )
      );
      var grid = make("div", "rt-grid");
      addField(grid, "标题", inputControl("text", "chart.title", "如：沪深 300 收盘走势"));
      var typeSelect = selectControl("chart.type", false);
      fillOptions(
        typeSelect,
        CHART_TYPES.map(function (type) { return { value: type, label: CHART_TYPE_LABELS[type] }; }),
        ["line"]
      );
      addField(grid, "图表类型", typeSelect);
      addField(grid, "单位", inputControl("text", "chart.unit", "如：点、亿元、%"));
      addField(grid, "右轴单位（仅双轴图）", inputControl("text", "chart.unitRight", "如：亿元"));
      addField(grid, "币种", inputControl("text", "chart.currency", "如：CNY"));
      addField(grid, "数据来源", inputControl("text", "chart.source", "如：中证指数有限公司"));
      addField(grid, "数据截止", inputControl("text", "chart.asOf", "YYYY-MM-DD（可选）"));
      addField(grid, "口径说明", inputControl("text", "chart.method", "如：收盘价，不复权"));
      addField(grid, "说明 / 免责声明", inputControl("text", "chart.note", "如：仅作研究记录，不构成投资建议"));
      addField(
        grid,
        "序列名（逗号分隔）",
        inputControl("text", "chart.series", "留空则自动取 CSV 列名；多序列用逗号分隔"),
        "对应所选数值列；留空时自动用列名填充。"
      );
      addField(
        grid,
        "右轴序列（仅双轴图）",
        inputControl("text", "chart.right", "逗号分隔；留空则第一个左轴、其余右轴"),
        "只能填「序列名」里已有的名称。"
      );
      panel.appendChild(grid);

      // ---- 数据输入 ----
      var dataCard = make("div", "rt-card");
      dataCard.appendChild(make("p", "rt-card-title", "数据输入（CSV：第一行表头，第一列作标签）"));
      addField(
        dataCard,
        "粘贴 CSV 数据",
        textareaControl("chart.data", 7, "日期, 收盘\n2026-12-30, 4011.07\n2026-12-31, 4012.00"),
        "支持逗号、制表符或全角逗号分隔；数值不要写千分位逗号。"
      );
      var fileField = make("label", "rt-field rt-file-field");
      fileField.appendChild(make("span", "rt-label", "选择本机 CSV 文件（仅在本机浏览器读取，不上传）"));
      var fileInput = make("input", "rt-file");
      fileInput.type = "file";
      fileInput.setAttribute("accept", ".csv,.tsv,.txt,text/csv,text/plain");
      fileInput.setAttribute("data-rt-field", "chart.file");
      fileField.appendChild(fileInput);
      dataCard.appendChild(fileField);
      ui.controls["chart.file"] = fileInput;
      panel.appendChild(dataCard);

      // ---- 列选择 ----
      var columnCard = make("div", "rt-card");
      columnCard.appendChild(make("p", "rt-card-title", "选择 CSV 列"));
      var columnGrid = make("div", "rt-grid rt-grid-3");
      addField(columnGrid, "标签列（横轴；K 线时为日期列）", selectControl("chart.labelCol", false));
      addField(
        columnGrid,
        "数值列（可多选）",
        selectControl("chart.valueCols", true, 4),
        "按住 Ctrl / ⌘ 可多选；选几列就需要几个序列名。"
      );
      columnCard.appendChild(columnGrid);
      var candleWrap = make("div", "rt-candle-map");
      candleWrap.hidden = true;
      candleWrap.appendChild(make("p", "rt-card-title", "K 线列映射（每行输出：日期, 开, 高, 低, 收）"));
      var candleGrid = make("div", "rt-grid rt-grid-3");
      addField(candleGrid, "开盘价列", selectControl("chart.openCol", false));
      addField(candleGrid, "最高价列", selectControl("chart.highCol", false));
      addField(candleGrid, "最低价列", selectControl("chart.lowCol", false));
      addField(candleGrid, "收盘价列", selectControl("chart.closeCol", false));
      candleWrap.appendChild(candleGrid);
      columnCard.appendChild(candleWrap);
      panel.appendChild(columnCard);

      ui.chart = { seriesAuto: "", candleWrap: candleWrap };
      addActions(panel, "chart");
      addPreview(panel, "chart");

      function onChartEvent(event) {
        var target = event && event.target ? event.target : null;
        var name = target && typeof target.getAttribute === "function" ? target.getAttribute("data-rt-field") || "" : "";
        if (name === "chart.file") {
          handleChartFile(event);
          return;
        }
        if (name === "chart.data" || name === "chart.labelCol" || name === "chart.type") {
          refreshChartColumns({ keepLabel: true, keepValues: true });
          return;
        }
        if (name === "chart.valueCols") {
          updateChartSeriesAuto();
          refreshPreview("chart");
          return;
        }
        if (name === "chart.series") {
          ui.chart.seriesAuto = null;
          refreshPreview("chart");
          return;
        }
        refreshPreview("chart");
      }
      panel.addEventListener("input", onChartEvent);
      panel.addEventListener("change", onChartEvent);
    }

    function buildBacktestPanel() {
      var panel = panelFor("backtest");
      panel.appendChild(
        make(
          "p",
          "rt-note",
          "把净值序列变成 ~~~backtest 回测报告：累计/年化收益、波动率、最大回撤、夏普、基准与 Beta 全部由引擎现算。equity 必填，benchmark 与费用、滑点、样本外均可留空。"
        )
      );
      var grid = make("div", "rt-grid");
      addField(grid, "标题", inputControl("text", "backtest.title", "如：红利低波轮动策略"));
      addField(grid, "数据来源", inputControl("text", "backtest.source", "如：内部研究记录"));
      addField(grid, "数据截止", inputControl("text", "backtest.asOf", "YYYY-MM-DD（可选）"));
      addField(grid, "口径说明", inputControl("text", "backtest.method", "如：月末收盘净值，已扣交易成本"));
      addField(grid, "年化交易日 periods", inputControl("text", "backtest.periods", "252"));
      addField(grid, "无风险利率 rf", inputControl("text", "backtest.rf", "如 0.02 表示 2%"));
      addField(grid, "单边费率 fees", inputControl("text", "backtest.fees", "如 0.0003（仅标注，不另扣）"));
      addField(grid, "单边滑点 slippage", inputControl("text", "backtest.slippage", "如 0.0005（仅标注，不另扣）"));
      addField(grid, "样本外起点 oos", inputControl("text", "backtest.oos", "YYYY-MM-DD（可选）"));
      addField(
        grid,
        "样本外起始日 oos_start",
        inputControl("text", "backtest.oosStart", "YYYY-MM-DD（新写法，可选）"),
        "与 oos_end、param_freeze、test_evidence 一起填写，报告才会写「已构成样本外验证」；只填 oos 起始日会明确写「未构成样本外验证」。"
      );
      addField(grid, "样本外结束日 oos_end", inputControl("text", "backtest.oosEnd", "YYYY-MM-DD（可选）"));
      addField(grid, "参数冻结日期 param_freeze", inputControl("text", "backtest.paramFreeze", "YYYY-MM-DD（可选）"));
      addField(
        grid,
        "测试证据 test_evidence",
        inputControl("text", "backtest.testEvidence", "如：样本外区间未参与参数拟合（可选）")
      );
      var flagSelect = selectControl("backtest.outOfSample", false);
      fillOptions(
        flagSelect,
        [
          { value: "", label: "未填写" },
          { value: "是", label: "是" },
          { value: "否", label: "否" }
        ],
        [""]
      );
      addField(grid, "是否样本外 out_of_sample", flagSelect);
      addField(grid, "说明 note", inputControl("text", "backtest.note", "如：历史回测不代表未来收益"));
      panel.appendChild(grid);
      var dataCard = make("div", "rt-card");
      dataCard.appendChild(make("p", "rt-card-title", "净值序列"));
      addField(
        dataCard,
        "equity 策略净值（必填）",
        textareaControl(
          "backtest.equity",
          6,
          "内联：1.00, 1.05, 1.21\n或每行：\n2026-01-02, 1.0000\n2026-01-30, 1.0120"
        ),
        "可粘贴带「日期, 净值」表头的 CSV，或直接写逗号/空格分隔的净值；净值必须大于 0，日期严格递增。"
      );
      addField(
        dataCard,
        "benchmark 基准净值（可选）",
        textareaControl("backtest.benchmark", 5, "留空则基准指标显示「未提供基准数据」；格式同 equity"),
        "有日期时两边日期序列需一致；内联时按点数对齐。"
      );
      panel.appendChild(dataCard);
      addActions(panel, "backtest");
      addPreview(panel, "backtest");
      panel.addEventListener("input", function () { refreshPreview("backtest"); });
      panel.addEventListener("change", function () { refreshPreview("backtest"); });
    }

    function buildReviewPanel() {
      var panel = panelFor("review");
      panel.appendChild(
        make(
          "p",
          "rt-note",
          "把「发表时的观点」与「复盘结果」并排成 ~~~review 卡片。每个字段占一行，值里可以包含冒号或竖线；缺失字段会显示「未填写」。"
        )
      );
      var grid = make("div", "rt-grid");
      addField(grid, "标题", inputControl("text", "review.title", "如：2026 年一季度社融前瞻"));
      addField(grid, "发表日 published", inputControl("text", "review.published", "YYYY-MM-DD（可选）"));
      addField(grid, "复盘日 review_date", inputControl("text", "review.reviewDate", "YYYY-MM-DD（可选）"));
      addField(grid, "复盘结论 verdict", inputControl("text", "review.verdict", "对 / 部分对 / 错（也可写自己的结论）"));
      addField(
        grid,
        "核心假设 assumptions",
        textareaControl("review.assumptions", 2, "如：财政前置发力，一季度社融同比回升")
      );
      addField(
        grid,
        "当时判断 judgement",
        textareaControl("review.judgement", 2, "如：10 年期国债收益率上行至 2.1% 附近")
      );
      addField(
        grid,
        "观察指标 indicators",
        textareaControl("review.indicators", 2, "如：社融存量同比、10 年期国债收益率、票据利率")
      );
      addField(
        grid,
        "实际结果 outcome",
        textareaControl("review.outcome", 2, "如：社融同比回升，但 10 年期国债收益率下行至 1.85%")
      );
      addField(
        grid,
        "复盘说明 note",
        textareaControl("review.note", 2, "如：方向判断正确，利率判断错误；下次需区分信贷与政府债的贡献")
      );
      panel.appendChild(grid);
      addActions(panel, "review");
      addPreview(panel, "review");
      panel.addEventListener("input", function () { refreshPreview("review"); });
      panel.addEventListener("change", function () { refreshPreview("review"); });
    }

    function buildSnapshotPanel() {
      var panel = panelFor("snapshot");
      panel.appendChild(
        make(
          "p",
          "rt-note",
          "生成 ~~~snapshot 数据快照说明卡片：来源、区间、截止日、行数、修订记录与说明。它只描述数据，不包含数据本体；要保存数据本体请用「数据快照库」。"
        )
      );
      var grid = make("div", "rt-grid");
      addField(grid, "数据来源 source", inputControl("text", "snapshot.source", "如：中国人民银行、国家统计局"));
      addField(grid, "统计区间 period", inputControl("text", "snapshot.period", "如：2015-01 至 2026-12"));
      addField(grid, "数据截至 as_of", inputControl("text", "snapshot.asOf", "YYYY-MM-DD（可选）"));
      addField(grid, "数据行数 rows", inputControl("text", "snapshot.rows", "如：144"));
      addField(
        grid,
        "修订记录 revision（每行一条：日期 | 说明）",
        textareaControl("snapshot.revisions", 4, "2026-06-30 | 修订 2026-01 社融存量同比\n2026-12-31 | 补充 2026-12 数据"),
        "可以写多行；每行会生成一条 revision:。"
      );
      addField(grid, "说明 note", inputControl("text", "snapshot.note", "如：月度频率；社融存量同比为期末值"));
      panel.appendChild(grid);
      addActions(panel, "snapshot");
      addPreview(panel, "snapshot");
      panel.addEventListener("input", function () { refreshPreview("snapshot"); });
      panel.addEventListener("change", function () { refreshPreview("snapshot"); });
    }

    function buildLibraryPanel() {
      var panel = panelFor("library");
      var notice = make("p", "rt-library-note", "");
      notice.setAttribute("data-rt-library-note", "");
      panel.appendChild(notice);
      ui.controls["library.notice"] = notice;
      panel.appendChild(
        make(
          "p",
          "rt-note",
          "快照保存在本机仓库的 research/snapshots/<名称>/vN.json（v1、v2……只增不改），只应保存你明确选定的公开数据；不要保存真实持仓、客户信息或未公开的私稿。接口：POST /api/manage/research。"
        )
      );

      var saveCard = make("div", "rt-card");
      saveCard.appendChild(make("p", "rt-card-title", "保存当前数据为快照"));
      var grid = make("div", "rt-grid rt-grid-3");
      addField(
        grid,
        "快照名称（小写字母/数字/-/_）",
        inputControl("text", "library.name", "如：csi300-daily"),
        "名称同时是目录名；中文、空格、点号与斜杠不允许。"
      );
      addField(grid, "数据来源", inputControl("text", "library.source", "如：中证指数有限公司"));
      addField(grid, "采集日期", inputControl("date", "library.collectedAt"));
      addField(grid, "统计区间", inputControl("text", "library.period", "如：2026-01 至 2026-12"));
      addField(grid, "备注", inputControl("text", "library.note", "如：收盘价，不复权；仅作研究记录"));
      saveCard.appendChild(grid);
      addField(
        saveCard,
        "快照数据（CSV，首行表头；第一列是行键）",
        textareaControl("library.data", 6, "日期, 收盘\n2026-12-30, 4011.07\n2026-12-31, 4012.00"),
        "同一份数据重复保存会得到相同哈希；保存前会与上一版做行级对比并写入修订摘要。单份上限 2 MB。"
      );
      var saveActions = make("div", "rt-actions");
      addButton(saveActions, "带入「图表」页 CSV", "library.pull", false);
      addButton(saveActions, "保存为快照", "library.save", true);
      saveCard.appendChild(saveActions);
      panel.appendChild(saveCard);

      var columns = make("div", "rt-lib-columns");
      var listCard = make("div", "rt-card rt-lib-card");
      var listHead = make("div", "rt-card-head");
      listHead.appendChild(make("strong", "rt-card-title", "本地快照"));
      addButton(listHead, "刷新列表", "library.refresh", false);
      listCard.appendChild(listHead);
      var list = make("div", "rt-snap-list");
      list.setAttribute("data-rt-snap-list", "");
      listCard.appendChild(list);
      ui.controls["library.list"] = list;
      columns.appendChild(listCard);

      var detailCard = make("div", "rt-card rt-lib-card");
      detailCard.appendChild(make("p", "rt-card-title", "查看 / 对比 / 导出"));
      var selected = make("p", "rt-selected", "请选择左侧的一个快照版本。");
      selected.setAttribute("data-rt-selected", "");
      detailCard.appendChild(selected);
      ui.controls["library.selected"] = selected;
      var compareRow = make("div", "rt-inline rt-inline-fields");
      addField(compareRow, "基准版本", selectControl("library.compareA", false));
      addField(compareRow, "对比版本", selectControl("library.compareB", false));
      addButton(compareRow, "对比", "library.compare", false);
      detailCard.appendChild(compareRow);
      var exportRow = make("div", "rt-inline rt-inline-fields");
      var formatSelect = selectControl("library.exportFormat", false);
      fillOptions(
        formatSelect,
        [
          { value: "csv", label: "csv · 规范化 CSV" },
          { value: "json", label: "json · 单版本快照 JSON" },
          { value: "markdown", label: "markdown · 带元信息与表格" }
        ],
        ["csv"]
      );
      addField(exportRow, "导出格式", formatSelect);
      addButton(exportRow, "导出选中版本", "library.export", false);
      addButton(exportRow, "填入「快照块」表单", "library.fillSnapshot", false);
      detailCard.appendChild(exportRow);
      var output = make("pre", "rt-preview rt-library-output");
      output.setAttribute("data-rt-library-output", "");
      detailCard.appendChild(output);
      ui.controls["library.output"] = output;
      columns.appendChild(detailCard);
      panel.appendChild(columns);
      panel.appendChild(
        make(
          "p",
          "rt-hint rt-library-foot",
          "只导出选中的单一版本（不打包其它版本）；「对比」按第一列行键统计新增/删除/修改行。若接口尚未接入，这里会给出提示，前四个标签页仍可正常使用。"
        )
      );
    }

    function bindActions() {
      var handlers = {
        close: function () { closeDialog(); },
        "cancel-edit": function () { cancelEditing(); },
        "library.refresh": function () { refreshLibrary(); },
        "library.save": function () { saveSnapshotFromLibrary(); },
        "library.pull": function () { pullChartData(); },
        "library.compare": function () { compareSelected(); },
        "library.export": function () { exportSelected(); },
        "library.fillSnapshot": function () { fillSnapshotFromSelected(); }
      };
      ["chart", "backtest", "review", "snapshot"].forEach(function (kind) {
        handlers[kind + ".insert"] = function () { handleInsert(kind); };
        handlers[kind + ".read"] = function () { loadBlockAtCursor(true); };
        handlers[kind + ".clear"] = function () { clearPanel(kind); };
      });
      Object.keys(handlers).forEach(function (action) {
        var button = ui.actions[action];
        if (!button) return;
        button.addEventListener("click", function (event) {
          if (event && typeof event.preventDefault === "function") event.preventDefault();
          handlers[action](event);
        });
      });
    }

    function buildUi() {
      var dialog = make("dialog", "research-tool");
      dialog.setAttribute("aria-label", "研究工具");
      dialog.setAttribute("data-rt-dialog", "");
      var shell = make("div", "rt-shell");
      dialog.appendChild(shell);

      var head = make("header", "rt-head");
      var heading = make("div", "rt-heading");
      heading.appendChild(make("strong", "rt-title", "研究工具"));
      heading.appendChild(
        make("span", "rt-sub", "图表 · 回测 · 复盘 · 数据快照｜数据只在本机浏览器内处理，不上传")
      );
      head.appendChild(heading);
      var closeButton = make("button", "rt-btn rt-close", "关闭 ×");
      closeButton.type = "button";
      closeButton.setAttribute("data-rt-action", "close");
      closeButton.setAttribute("aria-label", "关闭研究工具");
      head.appendChild(closeButton);
      shell.appendChild(head);

      var tabbar = make("div", "rt-tabs");
      tabbar.setAttribute("role", "tablist");
      tabbar.setAttribute("aria-label", "研究工具面板");
      shell.appendChild(tabbar);

      var body = make("div", "rt-body");
      shell.appendChild(body);

      var editBar = make("div", "rt-editbar");
      editBar.hidden = true;
      var editText = make("span", "rt-editbar-text", "");
      editText.setAttribute("data-rt-editing-text", "");
      editBar.appendChild(editText);
      var cancelEdit = make("button", "rt-btn rt-btn-small", "改为追加新块");
      cancelEdit.type = "button";
      cancelEdit.setAttribute("data-rt-action", "cancel-edit");
      editBar.appendChild(cancelEdit);
      body.appendChild(editBar);

      var foot = make("footer", "rt-foot");
      var status = make("output", "rt-status", "");
      status.setAttribute("data-rt-status", "");
      status.setAttribute("aria-live", "polite");
      foot.appendChild(status);
      shell.appendChild(foot);

      ui = {
        dialog: dialog,
        shell: shell,
        tabs: {},
        panels: {},
        body: body,
        editBar: editBar,
        editBarText: editText,
        status: status,
        controls: {},
        wraps: {},
        actions: {},
        previews: {},
        previewNotes: {},
        chart: null,
        chartPreview: null
      };
      ui.actions["close"] = closeButton;
      ui.actions["cancel-edit"] = cancelEdit;

      TAB_DEFS.forEach(function (def) {
        var button = make("button", "rt-tab", def.label);
        button.type = "button";
        button.setAttribute("role", "tab");
        button.setAttribute("data-rt-tab", def.name);
        button.setAttribute("aria-selected", def.name === "chart" ? "true" : "false");
        button.addEventListener("click", function () { activateTab(def.name); });
        tabbar.appendChild(button);
        ui.tabs[def.name] = button;
      });

      buildChartPanel();
      buildBacktestPanel();
      buildReviewPanel();
      buildSnapshotPanel();
      buildLibraryPanel();
      bindActions();

      // 库表单默认采集日期为今天（可改）。
      setControlValue(ui.controls["library.collectedAt"], todayISO());

      dialog.addEventListener("click", function (event) {
        if (event && event.target === dialog) closeDialog();
      });
      dialog.addEventListener("close", function () {
        state.editing = null;
        updateEditingBar();
      });
      doc.body.appendChild(dialog);
    }

    function activateTab(name) {
      if (!ui) return;
      var target = ui.tabs[name] ? name : "chart";
      state.activeTab = target;
      Object.keys(ui.tabs).forEach(function (key) {
        ui.tabs[key].setAttribute("aria-selected", key === target ? "true" : "false");
        if (ui.panels[key]) ui.panels[key].hidden = key !== target;
      });
      if (target === "library") refreshLibrary();
      else refreshPreview(target);
    }

    function openDialog() {
      if (!ui) init();
      if (!ui || !ui.dialog) return;
      var editor = getEditor();
      var found = false;
      if (editor) {
        var value = String(editor.value == null ? "" : editor.value);
        var cursor = typeof editor.selectionStart === "number" ? editor.selectionStart : value.length;
        if (blockAt(value, cursor)) found = loadBlockAtCursor(false);
      }
      if (!found) {
        state.editing = null;
        updateEditingBar();
        setStatus("", "");
      }
      if (typeof ui.dialog.showModal === "function") {
        if (!ui.dialog.open) {
          try { ui.dialog.showModal(); } catch (error) { ui.dialog.setAttribute("open", ""); }
        }
      } else {
        ui.dialog.setAttribute("open", "");
      }
      activateTab(state.activeTab || "chart");
      if (found) {
        setStatus(
          "已读取光标处的 " + KIND_LABEL[state.editing.kind] + " 块；修改后点击「插入正文」会替换原块。",
          ""
        );
      }
    }

    function closeDialog() {
      if (!ui || !ui.dialog) return;
      if (typeof ui.dialog.close === "function" && ui.dialog.open) {
        try { ui.dialog.close(); } catch (error) { ui.dialog.removeAttribute("open"); }
      } else {
        ui.dialog.removeAttribute("open");
      }
      state.editing = null;
      updateEditingBar();
    }

    /* ------------------------------------------------------------------ *
     * 初始化与自动挂载
     * ------------------------------------------------------------------ */

    function init() {
      if (ui && ui.dialog) {
        state.mounted = true;
        return publicApi;
      }
      if (!win || !win.document) return publicApi;
      doc = win.document;
      if (!doc.body || typeof doc.querySelector !== "function") return publicApi;
      // 优先用实际的工具栏容器 .writing-tools（即使 data-writing-tools 标在外层包装上），
      // 没有该 class 时再退回 [data-writing-tools]。
      var toolbar = doc.querySelector(".writing-tools") || doc.querySelector("[data-writing-tools]");
      if (!toolbar) return publicApi;
      buildUi();
      var launcher = doc.querySelector("[data-research-tool]");
      if (!launcher) {
        launcher = make("button", "rt-launch", "研究工具");
        launcher.type = "button";
        launcher.setAttribute("data-research-tool", "");
        launcher.setAttribute("title", "图表、回测、复盘与数据快照（本机处理，不上传）");
        toolbar.appendChild(launcher);
      }
      launcher.addEventListener("click", function (event) {
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        openDialog();
      });
      ui.launcher = launcher;
      state.mounted = true;
      return publicApi;
    }

    function autoInit() {
      if (!win || !win.document) return;
      try {
        init();
      } catch (error) {
        state.initError = messageOf(error);
      }
    }

    /* ------------------------------------------------------------------ *
     * 公开 API（纯函数 + UI 控制）
     * ------------------------------------------------------------------ */

    var publicApi = {
      version: VERSION,
      BLOCK_KINDS: BLOCK_KINDS.slice(),
      CHART_TYPES: CHART_TYPES.slice(),
      // 纯函数
      parseCsv: parseCsv,
      parseBlocks: parseBlocks,
      blockAt: blockAt,
      parseBlockFields: parseBlockFields,
      fillFormFromBlock: fillFormFromBlock,
      chartSpec: chartSpec,
      backtestSpec: backtestSpec,
      reviewSpec: reviewSpec,
      snapshotSpec: snapshotSpec,
      specFromForm: specFromForm,
      slugError: slugError,
      buildSnapshotPayload: buildSnapshotPayload,
      // UI 控制
      init: init,
      open: openDialog,
      close: closeDialog,
      isOpen: function () { return !!(ui && ui.dialog && ui.dialog.open); },
      /** 测试/调试用的只读状态快照。 */
      getState: function () {
        return {
          mounted: state.mounted,
          activeTab: state.activeTab,
          editing: state.editing ? { kind: state.editing.kind, start: state.editing.start, end: state.editing.end } : null,
          initError: state.initError,
          libraryAvailable: state.library.available,
          libraryLoaded: state.library.loaded,
          snapshotCount: state.library.snapshots.length,
          selected: state.library.selected ? { name: state.library.selected.name, version: state.library.selected.version } : null,
          chartPreview: ui && ui.chartPreview
            ? { status: ui.chartPreview.status, error: ui.chartPreview.error }
            : null
        };
      }
    };

    if (win && win.document) {
      if (win.document.readyState === "loading") {
        win.document.addEventListener("DOMContentLoaded", autoInit);
      } else {
        autoInit();
      }
    }

    return publicApi;
  }
);
