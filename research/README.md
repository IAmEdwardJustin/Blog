# research/ —— 财经与量化研究工作台的数据与规格

本目录只放**公开**的研究配置，不放私稿、密钥或真实持仓。当前 `topics.json` 是空数组
（`{"topics": []}`），等有正式专题再逐条添加；空文件不会让构建失败。

相关模块（仓库根目录）：

| 模块 | 作用 | 公开接口 |
| --- | --- | --- |
| `charts.py` | `~~~chart` 代码块 → 内联 SVG | `ChartError`、`parse(spec)`、`render(spec, lang="zh")`、`drawdown_values(values)` |
| `research.py` | 专题页、`~~~backtest`、`~~~review`、`~~~snapshot` | `ResearchError`、`load_topics(base)`、`topic_posts(topic, posts)`、`topic_page(topic, posts, root="")`、`backtest_report(spec)`、`review_block(spec)`、`snapshot_block(spec)` |

两个模块都只依赖 Python 标准库，不联网、不读写文件（`load_topics` 除外），输出不含
`<script>`、不加载外部资源；所有来自文章/配置的文本都经过 `html.escape`。

---

## 1. 专题：`research/topics.json`

顶层两种写法都支持：

```json
{ "topics": [ { "id": "…", "title": "…" } ] }
```

或直接一个数组 `[ { "id": "…", "title": "…" } ]`。文件缺失时 `load_topics` 返回 `[]`；
不是合法 JSON、顶层不是数组/`{"topics": [...]}`、条目不是对象、缺 `id` 或 `id` 重复时抛
`ResearchError`（`ValueError` 的子类），由构建层转成 `BuildError`。

### topic 字段

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `id` | string | 是 | 专题 slug（建议小写英文/数字/连字符），文章靠它关联；重复会报错 |
| `title` | string | 建议 | 当前语言标题；缺失时退回 `id`，再退回「研究专题」 |
| `title_en` | string | 否 | 英文标题；与 `title` 不同时显示在标题下方（`lang="en"`） |
| `summary` | string | 否 | 一句话摘要，显示在标题下 |
| `description` | string | 否 | 专题描述；空行分段，每段一个 `<p>` |
| `conclusions` | string[] 或 string | 否 | 核心结论列表；写字符串时按换行拆成多条 |
| `updates` | string[] 或 object[] | 否 | 历史更新，每条 `日期 \| 说明`（半角/全角竖线均可）；也接受 `{"date": "…", "note": "…"}` |
| `data` | string[] 或 object[] | 否 | 可选：数据快照说明，格式同 `updates`，有内容时才渲染「数据快照」一节 |
| `sources` | string[] 或 object[] | 否 | 资料来源，每条 `机构 \| 链接 \| 截止日 \| 口径说明`，或 `{"org","url","as_of","note"}`（与 `build.parse_sources` 同结构） |

`sources` 规则与 `build.parse_sources` 一致：只把 `http(s)://` 链接渲染成
`<a rel="noopener noreferrer" target="_blank">`；链接缺失或不合法时，原内容并入说明文字，
不丢信息也不生成坏链接。

### 文章关联

文章 front matter 写：

```yaml
topics: [china-macro, liquidity]
```

构建层把 `Post.topics` 解析成 `list[str]` 即可。`topic_posts(topic, posts)` 的规则：

- 只收 `draft` 为假的文章；
- 文章的 `topics` 包含 `topic["id"]`（大小写不敏感、两端空白忽略）；
- 按发布日期倒序，同日按 `slug` 升序；
- 兼容 `build.Post` 对象、带/不带 `.topics` 属性的旧对象，以及 dict 形式的文章；
  没有 `.topics` 的旧文章直接跳过，不抛 `AttributeError`。

### `topic_page(topic, posts, root="")`

返回 `<article class="topic-page" data-topic-id="…">…</article>`，依次包含：

1. `<header class="topic-header">`：眉题「研究专题」、`<h1 class="topic-title">`、可选
   `<p class="topic-title-en">`、可选 `<p class="topic-summary">`；
2. 可选 `<div class="topic-description">`；
3. `核心结论`（`topic-conclusions`）——空时显示「暂无结论」；
4. `历史更新`（`topic-updates`）——空时显示「暂无更新记录」；
5. 可选 `数据快照`（`topic-data`）；
6. `关联文章`（`topic-posts`）——空时显示「暂无关联文章」；每篇是
   `<li class="topic-post">`，含标题链接 `{root}posts/{slug}.html`（slug 经
   `urllib.parse.quote`，与 `build.py` 的 `posts/{quote(post.slug)}.html` 一致）、
   `<time>` 日期、`数据截至 …`、摘要；
7. `资料来源`（`topic-sources`）——空时显示「暂无资料来源」。

`root` 原样拼在 `posts/` 前面：专题页在 `dist/topics/{id}.html` 时传 `root="../"`，
在根目录时传 `root=""`（或预览时的 `"/"`）。

---

## 2. `~~~chart`（`charts.py`）

沿用旧版 `~~~chart` 格式并扩展。开头若干行 `键: 值`（键不区分大小写；冒号半角/全角均可），
之后每行一条数据。**至少两行数据**。数据分隔符：半角逗号 `,`、制表符、全角逗号 `，`。
数值本身不要写千分位逗号（逗号是分隔符）。

### 配置项

| 键 | 说明 |
| --- | --- |
| `title` | 标题，进 `<figcaption><strong>` 和 `aria-label` |
| `type` | `line`（缺省）/ `bar` / `area` / `candlestick` / `volume` / `drawdown` / `equity` / `dual` |
| `unit` | 单位（如 `点`、`亿元`、`%`），进图注；双轴图里作为左轴单位 |
| `unit_right` | 仅 `dual`：右轴单位，进图注与右轴标题 |
| `currency` | 币种（如 `CNY`），进图注 |
| `source` | 数据来源，进图注 |
| `as_of` | 数据截止日；存在时图注含「数据截至 {as_of}」 |
| `method` | 数据口径（如「收盘价，不复权」），进图注「口径：…」 |
| `note` | 说明/免责声明，进图注「说明：…」 |
| `series` | 多序列名称：`series: 名称A, 名称B`；`\|`、`｜`、全角逗号也可作分隔 |
| `right` | 仅 `dual`：画到右轴的序列名（可多个，逗号/竖线分隔） |
| `axis` | 仅 `dual`：`axis: 名称=right`（逐个指定）、`axis: left, right`（按 `series` 顺序）、或简写 `axis: right`（等价缺省：第一个左轴，其余右轴） |

未知配置项会抛 `ChartError`（避免 `curreny:` 之类笔误被静默忽略）；`right` / `axis` /
`unit_right` 用在非 `dual` 类型也会报错。

### 各类型的数据行

| type | 每行格式 | 说明 |
| --- | --- | --- |
| `line` | `标签, 数值` 或 `标签, 值A, 值B`（配合 `series`） | 折线 + 每个点一个 `<circle>`；单序列用 `currentColor`，多序列用调色板并显示图例 |
| `bar` | 同上 | 零基线柱状图，每个数据点一个 `<rect>`；多序列同标签的柱并排成组；支持负值 |
| `area` | 同上 | 折线 + 到图底部的半透明面积；支持多序列 |
| `equity` | `标签, 净值`，净值必须 > 0 | 净值曲线；第一条序列的起点画虚线基准并标注「起点 …」；支持多序列 |
| `drawdown` | `标签, 净值`，净值必须 > 0 | 引擎计算 `回撤 = 净值 / 历史峰值 − 1`（峰值含当前点），画 ≤ 0 的面积；纵轴为百分比；全 0 回撤也能正常渲染；支持多序列 |
| `volume` | `标签, 成交量`，成交量必须 ≥ 0 | 零基线量柱；支持多序列 |
| `candlestick` | `日期, 开, 高, 低, 收`（固定顺序，恰好 5 列） | 实体 + 上下影线；`收 ≥ 开` 记为 `up`（红），否则 `down`（绿）；不用 `series`；不叠加成交量（量柱请单独用 `volume`） |
| `dual` | `标签, 值A, 值B`（配合 `series`，至少 2 个序列） | 双轴折线：左右轴各自独立缩放、各自标注刻度；图例带「（左轴）/（右轴）」 |

### 颜色与主题

- 单序列：`currentColor`（跟随页面文字色，旧版行为）。
- 多序列调色板：`#2f6feb`、`#d9822b`、`#2f9e6f`、`#c04b7a`、`#7a5af8`、`#0e9aa7`、`#8a6d3b`、`#c0392b`（超过 8 个循环）。
- K 线涨跌：`var(--chart-up, #d64545)` / `var(--chart-down, #2f9e6f)`，页面可用 CSS 变量
  `--chart-up` / `--chart-down` 覆盖；实体带 `chart-candle up|down` 类，影线带 `chart-wick up|down` 类。
- 图例在 SVG 外（`<ul class="chart-legend">`），不占用 `<rect>` 计数。

### 图注与横轴

- 图注 `<figcaption>` 依次拼接：标题、`单位：…`、（双轴时）`右轴单位：…`、`币种：…`、
  `来源：…`、`数据截至 …`、`口径：…`、`说明：…`。
- 横轴标签超过约 96px 会截断并加 `…`（日期 `2026-12-31` 不会截断）；再按可用宽度自动
  抽稀，始终保留首尾，保证不重叠。
- `render(spec, lang="zh")`：`lang` 以 `en` 开头时图注与图例用英文（`Unit` / `Source` /
  `Data as of` / `Left axis` …），与旧 `build.chart_figure` 在英文页的行为对应；缺省中文。

### 校验与错误（`ChartError`，消息为中文）

- 空规格 / 无数据行 / 不足两行；
- 未知 `type`、未知配置项；
- 行长度不一致（未写 `series` 却有多列、`series` 列数与数值列数不符）、缺标签；
- 数值非数字、`NaN`、`Inf`；
- K 线列数不是 5、`最高价 < max(开盘, 收盘)`、`最低价 > min(开盘, 收盘)`；
- `volume` 出现负数；`equity` / `drawdown` 的净值 ≤ 0；
- `series` 名称为空或重复；`right` / `axis` 指向不存在的序列；`dual` 不足两个序列、没有右轴序列或没有左轴序列。

旧版 `~~~chart`（`title/unit/source/as_of/type/note` + `标签, 数值`）完全兼容：
`type: line` 仍含 `polyline` 且每个点一个 `<circle>`，`type: bar` 每个数据一个 `<rect>`，
`as_of` 存在时图注含「数据截至」。

### 输出结构

```html
<figure class="chart-figure">
  <svg class="chart-svg" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 300"
       width="100%" role="img" aria-label="标题" preserveAspectRatio="xMidYMid meet">…</svg>
  <!-- 多序列/双轴/K 线才有： -->
  <ul class="chart-legend">…<li class="chart-legend-item">…</li></ul>
  <figcaption><strong>标题</strong><span>单位：点 · 来源：… · 数据截至 …</span></figcaption>
</figure>
```

SVG 内的类：`chart-grid`（网格线）、`chart-axis`（横轴基线）、`chart-zero`（零轴）、
`chart-line`、`chart-point`、`chart-area`、`chart-bar`、`chart-candle up|down`、
`chart-wick up|down`、`chart-drawdown-area`、`chart-drawdown-line`、`chart-baseline`、
`chart-baseline-label`、`x-tick`、`y-tick`、`y-tick-right`、`axis-caption`、
`axis-caption-left`、`axis-caption-right`。不写 CSS 也能看；样式表可按这些类微调。

---

## 3. `~~~backtest`（`research.py`）

每行 `键: 值`；`equity` / `benchmark` 既可以内联，也可以写块（后面紧跟数据行）。

```text
~~~backtest
title: 红利低波轮动策略
source: 内部研究记录
as_of: 2026-12-31
method: 月末收盘净值，已扣交易成本
equity:
2026-01-02, 1.0000
2026-01-30, 1.0120
2026-02-27, 0.9980
benchmark:
2026-01-02, 1.0000
2026-01-30, 1.0050
2026-02-27, 1.0010
rf: 0.02
periods: 252
fees: 0.0003
slippage: 0.0005
oos: 2026-06-30
out_of_sample: 是
note: 历史回测不代表未来收益
~~~
```

| 键 | 必填 | 说明 |
| --- | --- | --- |
| `equity` | 是 | 净值序列。内联：`equity: 1.00, 1.05, 1.21`（逗号/空白分隔，无日期）；块：写 `equity:` 后每行 `日期, 净值`。至少 2 个点，净值必须 > 0 |
| `benchmark` | 否 | 基准净值，格式同 `equity`。缺失时基准指标显示「未提供基准数据」 |
| `rf`（别名 `risk_free`） | 否 | 年化无风险利率小数，如 `0.02` 表示 2%；缺省按 0 计并在「计算方法」注明「无风险利率未提供，按 0.00% 计」 |
| `periods` | 否 | 年化交易日数，正整数，缺省 252 |
| `fees` / `slippage` | 否 | 单边费率/滑点小数（`0.0003` → `0.03%`），只作标注，**不**从净值里另扣（净值序列视为已反映成本） |
| `oos` | 否 | 样本外起点日期（`YYYY-MM-DD`）；只写它时显示「有，样本外起点 …」 |
| `out_of_sample` | 否 | `是/否`（也认 `yes/no/true/false/有/无`）；与 `oos` 同写时显示「是（样本外起点 …）」；都没有时显示「未提供」 |
| `title` | 否 | 报告标题，缺省「回测报告」 |
| `source` / `as_of` | 否 | 来源 / 数据截止，显示在标题下的元信息行 |
| `method` | 否 | 作者的口径说明，显示为「口径说明」一行（引擎自带的公式说明始终显示） |
| `note` | 否 | 附加说明，显示为「说明」一行 |

日期接受 `YYYY-MM-DD`、`YYYY/M/D`、`YYYY.M.D`，统一成 ISO；块内日期必须**严格递增**
（乱序或重复报错）。数据行必须紧跟 `equity:` / `benchmark:` 块之后；块之间可以穿插其它
配置行。

### 指标（全部现算，`data-metric` 为键）

| 指标 | `data-metric` | 公式 / 说明 |
| --- | --- | --- |
| 累计收益 | `total_return` | `末值 / 初值 − 1` |
| 年化收益 | `annual_return` | `(末值 / 初值)^(periods / 步数) − 1`，步数 = 点数 − 1 |
| 年化波动率 | `annual_volatility` | 日收益率样本标准差（ddof=1）× `sqrt(periods)`；日收益率 `r_i = nav_i / nav_{i−1} − 1`；少于 3 个净值点（不足 2 个日收益）时显示「数据不足，未计算」 |
| 最大回撤 | `max_drawdown` | `max(1 − 净值 / 历史峰值)`，峰值含当前点，以正数百分比显示 |
| 夏普比率 | `sharpe` | `(年化收益 − rf) / 年化波动率`，两位小数；波动率为 0 显示「不可计算（波动率为 0）」；波动率数据不足显示「不可计算（波动率数据不足）」 |
| 基准累计收益 | `benchmark_return` | 基准自身净值的累计收益；无基准显示「未提供基准数据」 |
| 超额收益 | `excess_return` | 策略累计收益 − 基准累计收益；无基准显示「未提供基准数据」 |
| Beta | `beta` | `cov(策略日收益, 基准日收益) / var(基准日收益)`（分子分母同除 n−1，等价于总体形式）；至少 3 个配对日收益，否则「数据不足，未计算（…）」；基准方差为 0 时「不可计算（基准波动为 0）」 |

Beta 的配对规则：两边都是带日期的块时，日期序列必须完全一致，否则「数据不足，未计算
（基准与策略的日期序列不一致）」；任一边是内联（无日期）时按点数对齐，点数不同则
「数据不足，未计算（基准与策略的净值点数不一致）」。

数值格式：百分比两位小数（`21.00%`）；夏普、Beta 两位小数；`data-value` 是原始小数
（`21.00%` → `data-value="0.21"`），未计算时为空串。

### 输出结构

```html
<section class="backtest-report">
  <header class="backtest-header">
    <h2 class="backtest-title">…</h2>
    <p class="backtest-meta">区间 2026-01-02 至 2026-02-27 · 样本 3 个净值点 · 来源：… · 数据截至：…</p>
  </header>
  <dl class="backtest-metrics">
    <div class="backtest-metric"><dt>累计收益</dt>
      <dd class="backtest-value" data-metric="total_return" data-value="0.21">21.00%</dd></div>
    …
  </dl>
  <div class="backtest-notes">
    <p class="backtest-note backtest-costs"><strong>费用与滑点</strong><span>…</span></p>
    <p class="backtest-note backtest-oos"><strong>样本外验证</strong><span>…</span></p>
    <p class="backtest-note backtest-method"><strong>计算方法</strong><span>…</span></p>
    <p class="backtest-note backtest-method-note"><strong>口径说明</strong><span>…</span></p>  <!-- 有 method 才输出 -->
    <p class="backtest-note backtest-note-text"><strong>说明</strong><span>…</span></p>      <!-- 有 note 才输出 -->
  </div>
</section>
```

### 校验与错误（`ResearchError`，消息为中文）

缺少 `equity`、净值点不足 2 个、净值 ≤ 0、日期乱序/重复/无法识别、数据行不是
`日期, 净值`、数字非法/NaN/Inf、`periods` 非正整数、`fees`/`slippage` 为负或非数字、
`rf` 非数字、`oos` 不是合法日期、未知配置项、`equity`/`benchmark` 重复定义、空规格。
**缺少基准、费用、滑点、样本外不是错误**，对应位置显示「未提供」/「未提供基准数据」。

---

## 4. `~~~review`（`research.py`）

```text
~~~review
title: 2026 年一季度社融前瞻
published: 2026-01-02
review_date: 2026-06-30
assumptions: 假设：财政前置发力，一季度社融同比回升
judgement: 判断：10 年期国债收益率上行至 2.1% 附近
indicators: 社融存量同比、10 年期国债收益率、票据利率
outcome: 实际：社融同比回升，但 10 年期国债收益率下行至 1.85%
verdict: 部分对
note: 方向判断正确，利率判断错误；下次需区分信贷与政府债的贡献
~~~
```

每行一个 `键: 值`（单行；值里可以有冒号、竖线）。支持字段：`title`、`published`、
`review_date`、`assumptions`、`judgement`、`indicators`、`outcome`、`verdict`、`note`。
未知字段、没有冒号的行、空块（所有字段都为空）都会抛 `ResearchError`。

输出 `<aside class="review-card" data-verdict="…">`：

- `<header class="review-header">`：`<h3 class="review-title">`（缺失时用通用标题「观点复盘」）、
  发表/复盘日期（ISO 日期包 `<time>`，缺失显示「未填写」）、
  `<span class="review-verdict verdict-right|verdict-wrong|verdict-partial|verdict-other|verdict-missing">复盘结论：…</span>`；
- `<div class="review-columns">` 两栏：
  - `<section class="review-column review-original">` 发表时的观点：核心假设（assumptions）、
    当时判断（judgement）、观察指标（indicators）；
  - `<section class="review-column review-followup">` 复盘结果：实际结果（outcome）、复盘结论（verdict）；
- `<p class="review-note">` 复盘说明（note）。

任何缺失字段的 `<dd>` 带 `review-missing` 类并显示「未填写」；`verdict` 只做样式分类，
不改写作者原文（`对` / `错` / `部分对` 分别对应 `verdict-right` / `verdict-wrong` /
`verdict-partial`，其它文字为 `verdict-other`）。

---

## 5. `~~~snapshot`（`research.py`）

```text
~~~snapshot
source: 中国人民银行、国家统计局
period: 2015-01 至 2026-12
as_of: 2026-12-31
rows: 144
revision: 2026-06-30 | 修订 2026-01 社融存量同比
revision: 2026-12-31 | 补充 2026-12 数据
note: 月度频率；社融存量同比为期末值
~~~
```

| 键 | 说明 |
| --- | --- |
| `source` | 数据来源（纯文本，不自动加链接） |
| `period` | 统计区间（纯文本，如 `2015-01 至 2026-12`） |
| `as_of` | 数据截至日期（ISO 日期包 `<time>`） |
| `rows` | 数据行数（原样显示，如 `144`） |
| `revision` | 修订记录，**可多次出现**，每条 `日期 \| 说明`（半角/全角竖线）；值为空报错 |
| `note` | 说明 |

输出 `<aside class="data-snapshot">`，含 `<h3 class="snapshot-title">数据快照</h3>` 与
`<dl class="snapshot-meta">` 六行：数据来源、统计区间、数据截至、数据行数、修订记录
（`<ol class="snapshot-revisions">`）、说明。缺失字段显示「未填写」（`snapshot-missing` 类）。
未知字段、没有冒号的行、空块抛 `ResearchError`。

---

## 6. 构建层集成示例

```python
import charts
import research

# ~~~chart：替换旧 build.chart_figure 的调用
try:
    figure = charts.render(spec, lang="en" if en() else "zh")
except charts.ChartError as exc:
    raise BuildError(str(exc)) from exc

# 专题
topics = research.load_topics(BASE_DIR)              # 文件缺失 → []
for topic in topics:
    body = research.topic_page(topic, posts, root="../")

# ~~~backtest / ~~~review / ~~~snapshot
try:
    section = research.backtest_report(spec)         # 或 review_block / snapshot_block
except research.ResearchError as exc:
    raise BuildError(str(exc)) from exc
```

`ChartError` 与 `ResearchError` 都是 `ValueError` 的子类，`str(exc)` 即中文原因。

---

## 7. 已知限制

- 图表是纯 SVG 静态图，没有悬停提示/缩放/动画（不加载脚本）。
- 数据分隔符是逗号/制表符/全角逗号，因此数值不支持千分位逗号，标签不能包含逗号或制表符。
- 图注只输出中文（`render(..., lang="en")` 可切英文）；回测/复盘/快照卡片的固定标签为中文，
  英文页面请通过 `title`、`source` 等字段自行提供英文内容。
- 回测只支持单条 `equity` 与单条 `benchmark`；`fees` / `slippage` 仅标注不另扣；
  年化波动率/夏普在少于 3 个净值点时显示数据不足；Beta 至少需要 3 个配对日收益。
- `~~~review` 的每个字段只能写一行（值内可含冒号/竖线）；不支持多行文本块。
- 专题页不生成路由与列表页，路由/模板由构建层负责；`topic_page` 只输出正文
  `<article>`，`research/topics.json` 初始为空。
- 图表调色板固定 8 色，超过 8 个序列会循环复用颜色。
