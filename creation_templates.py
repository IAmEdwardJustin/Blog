"""V4.3 创作模板：8 类通用骨架（中英双语），不包含任何私人内容。

每个模板::

    {
      "id", "name", "name_en", "description", "description_en",
      "kind",                    # platform_schema 的作品类型
      "defaults": {...},         # 新建草稿/作品时的默认元数据（含 references）
      "content": "中文 Markdown 正文骨架",
      "content_en": "English Markdown skeleton",
    }

正文骨架覆盖现有能力：摘要（front matter ``summary``）、图表（``~~~chart``）、
公式（``$...$`` / ``$$...$$``）、引文（``>``）、脚注（``[^1]``）、媒体插入
（``![alt](static/portfolio/...)`` 与 ``[work:asset-<24位十六进制>.<ext>]``）、
双语（``content_en`` 字段；若合并到单个正文则用 ``<!-- edward:en -->`` 分隔）与
默认 ``references`` 条目。所有文字都是可替换的示例/占位内容。
"""

from __future__ import annotations

import copy
from typing import Any

__all__ = ["TEMPLATE_IDS", "TEMPLATE_ALIASES", "list_templates", "get_template"]

TEMPLATE_IDS = (
    "article",
    "reading",
    "finance",
    "math",
    "photography",
    "music",
    "interactive",
    "original",
)

#: 类型名 → 模板 id 的兼容别名（platform_schema 的 DEFAULT_KINDS 里 novel 等复用 article）。
TEMPLATE_ALIASES = {
    "essay": "article",
    "literature": "article",
    "novel": "article",
    "essays": "article",
    "collection": "article",
    "research": "finance",
    "reading-notes": "reading",
    "photography-album": "photography",
    "music-appreciation": "music",
}

_GENERIC_REFERENCE = "作者（示例，请替换或删除） | 文献标题 | 年份 | https://example.com | 示例条目，发布前请替换为真实来源"


def _base_defaults(template: str, kind: str, category: str, tags: list[str], tags_en: list[str], references: list[str]) -> dict[str, Any]:
    return {
        "title": "",
        "title_en": "",
        "summary": "",
        "summary_en": "",
        "kind": kind,
        "category": category,
        "tags": list(tags),
        "tags_en": list(tags_en),
        "series": "",
        "series_order": 0,
        "date": "",
        "cover": "",
        "license": "",
        "credits": "",
        "template": template,
        "references": list(references),
    }


_ARTICLE_CONTENT = r"""# 在此填写文章标题

> 用一句话写下这篇文章想回答的问题；摘要也可以写在 front matter 的 summary 中。

## 引子

在这里写下开篇。可以引用一段值得反复咀嚼的话，并注明出处：

> 引文示例：把一句值得反复咀嚼的话放在这里。—— 出处

## 正文

### 小节一

展开你的论述。需要强调时使用 **加粗**，需要补充说明时使用脚注[^1]。

### 小节二

如果文章需要配图，把图片上传到素材库并公开后，按下面的方式插入：

![示例配图：请替换为你的图片](static/portfolio/example-image.jpg)

## 结语

回到开头的问题，写下你的结论，或仍然存在的疑问。

[^1]: 脚注示例：在这里补充出处、延伸阅读或技术说明。

<!-- 文末参考文献：推荐写在 front matter 的 references 列表里，每行「作者 | 标题 | 年份 | 链接 | 说明」。 -->
"""

_ARTICLE_CONTENT_EN = r"""# Your article title

> In one sentence, what question does this article try to answer? You can also fill the summary in front matter.

## Opening

Start here. Quote something worth returning to, with its source:

> Sample quotation: put a line worth re-reading here. — Source

## Body

### Section one

Develop your argument. Use **bold** for emphasis and a footnote for side notes[^1].

### Section two

To include an image, upload it to the media library, publish it, then insert it like this:

![Sample image: replace with your own](static/portfolio/example-image.jpg)

## Closing

Return to the opening question and write down your conclusion, or what remains open.

[^1]: Sample footnote: add a source, further reading or a technical note here.

<!-- References belong in the front matter `references` list: "Author | Title | Year | Link | Note". -->
"""

_READING_CONTENT = r"""# 在此填写读书笔记标题

> 书名、作者与版本；一句话写下这本书给你的第一印象。

## 为什么读这本书

写下拿起这本书的缘由，以及读之前的期待。

## 摘录与批注

> 摘录示例：把书中值得反复回看的段落抄在这里，并标注页码或章节。

**批注：** 在这里写下你的理解、疑问或联想[^1]。

## 几个关键词

- 关键词一：它在这本书里意味着什么。
- 关键词二：它与你的经验如何呼应。
- 关键词三：它还可以和哪些书对读。

## 延伸阅读

记下这本书引出的其他书目或问题，方便日后重读。

[^1]: 脚注示例：版本差异、译者说明或页码。

<!-- 参考文献写在 front matter 的 references 列表里，例如「作者 | 书名 | 出版年份 | | 出版社/译者」。 -->
"""

_READING_CONTENT_EN = r"""# Reading notes title

> Book, author and edition; one sentence on your first impression.

## Why this book

Write down what made you pick it up and what you expected before reading.

## Excerpts and notes

> Sample excerpt: copy a passage worth returning to, with page or chapter reference.

**Note:** Write your reading, a question, or a connection here[^1].

## Keywords

- Keyword one: what it means in this book.
- Keyword two: how it echoes your own experience.
- Keyword three: what other books it might be read alongside.

## Further reading

List the books and questions this one opened up for later.

[^1]: Sample footnote: edition differences, translator notes or page numbers.

<!-- Put references in the front matter `references` list: "Author | Book title | Year | | Publisher/Translator". -->
"""

_FINANCE_CONTENT = r"""# 在此填写研究标题

> 核心观点：用一两句话写清结论、适用范围与主要风险。

- 结论一：……
- 结论二：……
- 结论三：……

## 一、研究问题与数据口径

写明研究问题、样本区间与数据来源。数据截止日写在 front matter 的 as_of 中（如 2026-01-01）。

## 二、数据与图表

把下面的示例数据替换为你的数据；图表类型可用 line / bar / area / candlestick / volume / drawdown / equity / dual。

~~~chart
title: 示例图表：请替换为你的数据
unit: 点
source: 示例来源（请替换）
as_of: 2026-01-01
method: 示例口径，请替换
note: 示例数据，仅作演示，不构成投资建议
type: line
series: 序列 A, 序列 B
2026-01-01, 100.0, 90.0
2026-02-01, 102.5, 91.5
2026-03-01, 101.0, 93.0
2026-04-01, 104.8, 94.2
2026-05-01, 106.2, 96.0
~~~

## 三、分析与讨论

> 引文示例：把一句值得回看的判断或引文放在这里，并注明出处。

结合图表展开分析。需要时写公式，例如区间收益率 $r_t = \frac{p_t - p_{t-1}}{p_{t-1}}$。

## 四、风险与局限

说明结论的适用边界、数据局限与可能的反例。

## 参考资料

[^1]: 口径说明示例：样本筛选、复权方式或数据缺失的处理方式。

<!-- 资料来源卡片写在 front matter 的 sources；参考文献写在 references，两者可同时存在。 -->
"""

_FINANCE_CONTENT_EN = r"""# Research title

> Thesis: state the conclusion, scope and main risks in one or two sentences.

- Finding one: ...
- Finding two: ...
- Finding three: ...

## 1. Question and data scope

State the research question, sample period and data sources. Put the data cut-off date in front matter `as_of` (e.g. 2026-01-01).

## 2. Data and chart

Replace the sample data below with your own; chart types: line / bar / area / candlestick / volume / drawdown / equity / dual.

~~~chart
title: Sample chart: replace with your data
unit: pts
source: Sample source (replace)
as_of: 2026-01-01
method: Sample methodology (replace)
note: Sample data for demonstration only, not investment advice
type: line
series: Series A, Series B
2026-01-01, 100.0, 90.0
2026-02-01, 102.5, 91.5
2026-03-01, 101.0, 93.0
2026-04-01, 104.8, 94.2
2026-05-01, 106.2, 96.0
~~~

## 3. Analysis

> Sample quotation: put a judgement or a line worth returning to here, with its source.

Discuss the chart. Use a formula when needed, e.g. the period return $r_t = \frac{p_t - p_{t-1}}{p_{t-1}}$.

## 4. Risks and limitations

Explain the boundaries of the conclusion, data limitations and possible counterexamples.

## Notes

[^1]: Sample methodology note: sample filters, adjustment method or how missing data is handled.

<!-- Source cards belong in front matter `sources`; references belong in `references`. Both can coexist. -->
"""

_MATH_CONTENT = r"""# 在此填写数学随笔标题

> 一句话概括本文想说明的结论、动机或直觉。

## 问题

陈述问题。行内公式写作 $a^2 + b^2 = c^2$，独立公式写作：

$$
\int_0^1 x^2 \, dx = \frac{1}{3}
$$

**定理**（示例） 对任意实数 $x$，有 $(x+1)^2 = x^2 + 2x + 1$。

**证明** 展开左边即可得到右边。$\square$

> 引文示例：把一句值得回看的数学家原话放在这里，并注明出处。

## 例子与直觉

给出一个具体例子，说明定理中的条件为什么必要[^1]。

## 推广与注记

写下可能的推广、反例或仍未解决的问题。

[^1]: 脚注示例：补充一个边界情形或参考文献。

<!-- 参考文献写在 front matter 的 references 列表里，例如「作者 | 文献标题 | 年份 | 链接 | 说明」。 -->
"""

_MATH_CONTENT_EN = r"""# Math essay title

> In one sentence: the result, motivation or intuition behind this note.

## Problem

State the problem. Inline math uses $a^2 + b^2 = c^2$; display math looks like:

$$
\int_0^1 x^2 \, dx = \frac{1}{3}
$$

**Theorem** (sample) For every real number $x$, $(x+1)^2 = x^2 + 2x + 1$.

**Proof** Expand the left-hand side to obtain the right-hand side. $\square$

> Sample quotation: put a line from a mathematician worth returning to here, with its source.

## Example and intuition

Give a concrete example showing why the hypotheses are needed[^1].

## Generalisation and remarks

Record possible generalisations, counterexamples or open questions.

[^1]: Sample footnote: add an edge case or a reference.

<!-- References belong in the front matter `references` list: "Author | Title | Year | Link | Note". -->
"""

_PHOTOGRAPHY_CONTENT = r"""# 在此填写图集标题

> 用一两句话写下这组照片的主题、拍摄时间与想留下的感受。

![示例照片 01：请替换为你的作品](static/portfolio/example-photo-01.jpg)

*图注 01：在这里写第一张照片的说明。*

![示例照片 02：请替换为你的作品](static/portfolio/example-photo-02.jpg)

*图注 02：在这里写第二张照片的说明。*

## 拍摄手记

> 引文示例：摄影是把光写下来的方式。—— 出处（示例）

记录拍摄时的光线、器材与取舍。可以在 front matter 的 album 中填写 shot_date / camera / lens / film / caption；位置与 GPS 信息不会被读取或公开。

## 整理与呈现

说明这组照片的编排顺序、选片标准与后期原则[^1]。

[^1]: 脚注示例：补充拍摄参数或背景信息。

<!-- 图片上传到素材库并公开后，路径形如 static/portfolio/<hash>-<name>.jpg；封面写在 cover。 -->
"""

_PHOTOGRAPHY_CONTENT_EN = r"""# Photo series title

> One or two sentences on the theme, when the photos were taken and what you hoped to keep.

![Sample photo 01: replace with your own](static/portfolio/example-photo-01.jpg)

*Caption 01: write the caption for the first photo here.*

![Sample photo 02: replace with your own](static/portfolio/example-photo-02.jpg)

*Caption 02: write the caption for the second photo here.*

## Field notes

> Sample quotation: photography is a way of writing with light. — Source (sample)

Record the light, gear and trade-offs. Front matter `album` accepts shot_date / camera / lens / film / caption; location and GPS data are never read or published.

## Editing and sequence

Explain the order, selection criteria and editing approach[^1].

[^1]: Sample footnote: add shooting parameters or background.

<!-- After publishing images from the media library, paths look like static/portfolio/<hash>-<name>.jpg; set the cover in `cover`. -->
"""

_MUSIC_CONTENT = r"""# 在此填写音乐赏析标题

> 一句话写下这首作品最打动你的地方。

## 作品信息

在 front matter 的 music 中填写 work / artist / album / year，并可用 score / audio / notes 关联乐谱、录音与手记。

## 聆听笔记

描述你听到的段落、结构与情绪变化。引用一段乐评或歌词：

> 引文示例：把一句值得回看的乐评或歌词放在这里。—— 出处

## 片段与乐谱

把乐谱或录音上传到素材库并公开后，在正文中单独一行插入（asset- 后为 24 位十六进制素材标识，扩展名支持 mp3 / pdf / mid / musicxml）：

[work:asset-000000000000000000000000.mp3]

## 延伸

[^1]: 脚注示例：补充版本、录音或演奏者信息。

<!-- 参考文献写在 front matter 的 references 列表里，例如「作者 | 乐评或文献标题 | 年份 | 链接 | 说明」。 -->
"""

_MUSIC_CONTENT_EN = r"""# Music appreciation title

> One sentence on what moved you most in this piece.

## Work information

Fill work / artist / album / year in front matter `music`, and link score / audio / notes when available.

## Listening notes

Describe the passages, structure and shifts in mood. Quote a review or lyric:

> Sample quotation: put a review line or lyric worth returning to here. — Source

## Excerpts and score

After uploading a score or recording to the media library and publishing it, place it on its own line (asset- followed by a 24-hex asset id; extensions mp3 / pdf / mid / musicxml):

[work:asset-000000000000000000000000.mp3]

## Further listening

[^1]: Sample footnote: add edition, recording or performer details.

<!-- References belong in the front matter `references` list: "Author | Review or title | Year | Link | Note". -->
"""

_INTERACTIVE_CONTENT = r"""# 在此填写交互作品标题

> 一句话介绍这件交互作品：它是什么、可以怎么玩、怎么听或怎么看。

## 作品说明

说明交互方式、操作提示与推荐设备。交互入口 HTML 与资源通过「交互作品」导入、预检并显式选择公开后，发布到 static/interactive/<id>/；本页会用 sandbox="allow-scripts" 的 iframe 嵌入入口。

## 操作提示

- 操作一：……
- 操作二：……

## 制作说明

> 引文示例：把一句关于创作或技术的札记放在这里，并注明出处。

在这里写明素材来源、使用的工具与致谢（也可填写在 front matter 的 credits 中）。

## 许可

写明作品的使用许可（也可填写在 front matter 的 license 中）[^1]。

[^1]: 脚注示例：补充兼容性说明或已知限制。

<!-- 下载文件可列在 front matter 的 downloads；封面写在 cover；入口与尺寸在 interactive 中设置。 -->
"""

_INTERACTIVE_CONTENT_EN = r"""# Interactive work title

> One sentence on what this interactive piece is and how to play, listen or view it.

## About the work

Explain the interaction, controls and recommended devices. After the entry HTML and assets are imported, preflighted and explicitly selected for publication, they go to static/interactive/<id>/; this page embeds the entry in an iframe with sandbox="allow-scripts".

## Controls

- Control one: ...
- Control two: ...

## Production notes

> Sample quotation: put a note about the making or the technique here, with its source.

List asset sources, tools and acknowledgements here (or fill front matter `credits`).

## Licence

State the licence for the work here (or fill front matter `license`)[^1].

[^1]: Sample footnote: add compatibility notes or known limitations.

<!-- Downloads can be listed in front matter `downloads`; set the cover in `cover`; configure the entry and size in `interactive`. -->
"""

_ORIGINAL_CONTENT = r"""# 在此填写原创作品标题

> 一句话简介这件原创作品：体裁、篇幅或创作时间。

## 缘起

写下创作的动机与最初的画面。

## 正文

在这里展开作品正文。需要时使用引文、脚注与图片：

> 引文示例：把一句值得回看的句子放在这里。

![示例配图：请替换为你的图片](static/portfolio/example-image.jpg)

[^1]: 脚注示例：补充背景或说明。

## 后记

写下完成后的想法、修改记录或致谢。

<!-- 原创作品的封面写在 cover；许可写在 license；制作说明写在 credits。 -->
"""

_ORIGINAL_CONTENT_EN = r"""# Original work title

> One sentence introducing this original piece: form, length or date of creation.

## Origin

Write down what prompted the work and the first image in your mind.

## The work

Develop the piece here. Use quotations, footnotes and images when needed:

> Sample quotation: put a line worth returning to here.

![Sample image: replace with your own](static/portfolio/example-image.jpg)

[^1]: Sample footnote: add background or notes.

## Afterword

Record your thoughts after finishing, revision notes or acknowledgements.

<!-- Set the cover in `cover`, the licence in `license`, and production notes in `credits`. -->
"""


def _templates() -> list[dict[str, Any]]:
    article_defaults = _base_defaults("article", "article", "writing", ["随笔"], ["Essay"], [_GENERIC_REFERENCE])
    reading_defaults = _base_defaults(
        "reading",
        "reading",
        "notes",
        ["读书笔记"],
        ["Reading Notes"],
        [
            "作者（示例，请替换） | 书名 | 出版年份 | | 出版社 / 译者",
            "作者（示例） | 书评或延伸阅读标题 | 年份 | https://example.com | 延伸阅读（请替换）",
        ],
    )
    finance_defaults = _base_defaults(
        "finance",
        "research",
        "research",
        ["财经研究"],
        ["Research"],
        [
            "机构名称（示例，请替换） | 报告或数据标题 | 2026-01-01 | https://example.com | 口径与数据截止日说明",
            "作者（示例） | 文献标题 | 年份 | | 出版信息",
        ],
    )
    finance_defaults.update({"as_of": "", "series": "", "series_order": 0})
    math_defaults = _base_defaults(
        "math",
        "math",
        "math",
        ["数学"],
        ["Mathematics"],
        [
            "作者（示例，请替换） | 定理、教材或论文标题 | 年份 | https://example.com | 延伸阅读",
        ],
    )
    photography_defaults = _base_defaults(
        "photography",
        "photography",
        "photography",
        ["摄影"],
        ["Photography"],
        [
            "作者（示例，请替换） | 摄影集或文章标题 | 年份 | https://example.com | 灵感来源或延伸阅读",
        ],
    )
    photography_defaults.update(
        {
            "album": {
                "shot_date": "",
                "camera": "",
                "lens": "",
                "film": "",
                "caption": "",
            }
        }
    )
    music_defaults = _base_defaults(
        "music",
        "music",
        "music",
        ["音乐"],
        ["Music"],
        [
            "作者（示例，请替换） | 乐评或音乐学文献标题 | 年份 | https://example.com | 延伸阅读",
        ],
    )
    music_defaults.update(
        {
            "music": {
                "work": "",
                "artist": "",
                "album": "",
                "year": "",
                "score": "",
                "audio": "",
                "notes": "",
            }
        }
    )
    interactive_defaults = _base_defaults(
        "interactive",
        "interactive",
        "interactive",
        ["交互"],
        ["Interactive"],
        [
            "作者（示例，请替换） | 交互作品说明或技术文档标题 | 年份 | https://example.com | 制作参考",
        ],
    )
    interactive_defaults.update(
        {
            "interactive": {
                "entry": "index.html",
                "width": 960,
                "height": 640,
                "allow_downloads": False,
            },
            "downloads": [],
            "license": "",
            "credits": "",
        }
    )
    original_defaults = _base_defaults(
        "original",
        "original",
        "original",
        ["原创"],
        ["Original"],
        [
            "作者（示例，请替换） | 作品说明或参考来源标题 | 年份 | https://example.com | 说明（请替换）",
        ],
    )
    return [
        {
            "id": "article",
            "name": "文章",
            "name_en": "Article",
            "description": "通用文章骨架：引子、正文、引文、脚注、配图与参考文献。",
            "description_en": "General article skeleton: opening, body, quotations, footnotes, images and references.",
            "kind": "article",
            "defaults": article_defaults,
            "content": _ARTICLE_CONTENT,
            "content_en": _ARTICLE_CONTENT_EN,
        },
        {
            "id": "reading",
            "name": "读书笔记",
            "name_en": "Reading Notes",
            "description": "读书笔记骨架：摘录与批注、关键词、延伸阅读与书籍类参考文献。",
            "description_en": "Reading-notes skeleton: excerpts and notes, keywords, further reading and book references.",
            "kind": "reading",
            "defaults": reading_defaults,
            "content": _READING_CONTENT,
            "content_en": _READING_CONTENT_EN,
        },
        {
            "id": "finance",
            "name": "财经研究",
            "name_en": "Finance Research",
            "description": "财经研究骨架：核心结论、数据口径、~~~chart 图表、公式、风险与参考文献。",
            "description_en": "Finance research skeleton: key findings, data scope, ~~~chart block, formula, risks and references.",
            "kind": "research",
            "defaults": finance_defaults,
            "content": _FINANCE_CONTENT,
            "content_en": _FINANCE_CONTENT_EN,
        },
        {
            "id": "math",
            "name": "数学随笔",
            "name_en": "Math Essay",
            "description": "数学随笔骨架：问题、行内与独立公式、定理与证明、例子、脚注与参考文献。",
            "description_en": "Math essay skeleton: problem, inline and display formulas, theorem and proof, example, footnotes and references.",
            "kind": "math",
            "defaults": math_defaults,
            "content": _MATH_CONTENT,
            "content_en": _MATH_CONTENT_EN,
        },
        {
            "id": "photography",
            "name": "摄影图集",
            "name_en": "Photography Series",
            "description": "摄影图集骨架：图片插入、图注、拍摄手记、album 元数据与参考文献。",
            "description_en": "Photography series skeleton: image embeds, captions, field notes, album metadata and references.",
            "kind": "photography",
            "defaults": photography_defaults,
            "content": _PHOTOGRAPHY_CONTENT,
            "content_en": _PHOTOGRAPHY_CONTENT_EN,
        },
        {
            "id": "music",
            "name": "音乐赏析",
            "name_en": "Music Appreciation",
            "description": "音乐赏析骨架：作品信息、聆听笔记、[work:...] 音频/乐谱插入、music 元数据与参考文献。",
            "description_en": "Music appreciation skeleton: work info, listening notes, [work:...] audio/score embed, music metadata and references.",
            "kind": "music",
            "defaults": music_defaults,
            "content": _MUSIC_CONTENT,
            "content_en": _MUSIC_CONTENT_EN,
        },
        {
            "id": "interactive",
            "name": "原创 / 交互作品",
            "name_en": "Interactive Work",
            "description": "交互作品骨架：作品说明、操作提示、制作说明、许可与交互元数据默认值。",
            "description_en": "Interactive work skeleton: about the work, controls, production notes, licence and interactive metadata defaults.",
            "kind": "interactive",
            "defaults": interactive_defaults,
            "content": _INTERACTIVE_CONTENT,
            "content_en": _INTERACTIVE_CONTENT_EN,
        },
        {
            "id": "original",
            "name": "原创作品",
            "name_en": "Original Work",
            "description": "原创作品骨架：缘起、正文、引文、脚注、配图、后记与参考文献。",
            "description_en": "Original work skeleton: origin, body, quotations, footnotes, images, afterword and references.",
            "kind": "original",
            "defaults": original_defaults,
            "content": _ORIGINAL_CONTENT,
            "content_en": _ORIGINAL_CONTENT_EN,
        },
    ]


def list_templates() -> list[dict[str, Any]]:
    """返回 8 类模板的深拷贝列表（调用方修改不会污染内置模板）。"""

    return copy.deepcopy(_templates())


def get_template(template_id: Any) -> dict[str, Any] | None:
    """按 id 取模板深拷贝；未知 id 返回 None。兼容常见 kind 别名（如 research → finance）。"""

    key = str(template_id or "").strip().lower().replace("_", "-")
    if not key:
        return None
    key = TEMPLATE_ALIASES.get(key, key)
    for template in _templates():
        if template["id"] == key:
            return copy.deepcopy(template)
    return None
