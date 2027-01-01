# Edward's Notes

## V2.7 · 书架与持续交接

- 在主导航点击「书架」进入首页 #bookshelf。非草稿在该语言版预计阅读时间达到 15 分钟，或标签包含「书架」或「Bookshelf」时收录。若要确保两种语言都收录，请使用标签。复用文章封面与原网址，独立的二级标题生成章节链接。
- 文章阅读菜单支持上一章、下一章。书架显示当前浏览器内的收藏及续读进度，缺译时沿用原文阅读位置。未改变文章栏目、网址、评论与 Markdown 源文件。
- 维护者请先读 AGENTS.md。在作者电脑上开发前读取仓库外的主交接文档，结束或中断时同步进度。外部文档不随源码发布。

## V2.4–2.6 · 阅读、作品与维护

- 首页或栏目搜索加载对应语言的全文索引并显示命中片段。文章页的收藏在本浏览器按网址标识保存，中英文共用，同一设备清除浏览器数据会丢失。栏目总览可按月份筛选。页尾 RSS 对应 /feed.xml 和 /en/feed.xml，各含最近 50 篇的摘要与正式链接。
- 「写作工具 → 作品」导入 MP3、PDF、MID、MusicXML，每个文件上限 10 MB。保留自动插入的独立附件行和前后空行，选择音乐栏目后随文章发布。请确认附件可以公开，公开仓库历史会保留旧版本。单篇、批量及定时发布都会提交文章中实际渲染的新增附件，作品馆从公开文章生成。
- 摄影栏目从正文的本地插图生成相册，灯箱支持方向键。仅「插入脱敏相册」通过浏览器转为 JPEG 并移除原文件元数据，最长边 3200 像素。普通插图和原文件未作脱敏。数学支持定义、定理、引理、推论、证明、折叠解答和独立公式编号。引用式 (2) 可写为 [式 (2)](#eq-2)，调整公式顺序后请复核编号。
- 「站点管理 → 评论管理」直接操作正式网站。先在 Windows 用户环境变量设置与 Pages Production 相同的 COMMENTS_ADMIN_TOKEN，重新启动后台。另在 Pages 核对 COMMENTS_IP_SALT。密钥不要写入文件、网址、截图或聊天。首次管理员访问会自动创建独立 comment_notes 表，无须重跑原 schema.sql。评论默认公开，隐藏可恢复，删除不可撤销，每条留言可维护一条作者回复。普通网站读者仅看到公开留言。管理员列表按 200 条分页。
- 后台运行时每天首次检查在 .studio-state/backups 写入并校验 ZIP，之后每小时检查是否跨日。含本机文章、图片、作品、历史、回收站与排期等。管理员密钥可用时导出留言和回复，查看 status.txt 确认结果。留言导出不含 IP 哈希和删除凭证，不是 D1 数据库完整快照。备份不自动删除，注意磁盘容量、OneDrive 同步和访问权限。恢复请先解压到独立文件夹核对，避免覆盖当前文件或直接恢复过期排期。
- 「备份与检查」本机构建并核对站内页面和资源路径，不检查外站。访问分析只在本地读取 UTF-8 CSV，表头 path,views 或 路径,浏览量，上限 5 MB。官网没有新增访问追踪。

## V2.1–2.3 · 本机写作与网站阅读

- 有标题后停笔 3 秒自动保存到本机，改网址标识或日期需要手动保存。「写作工具 → 历史版本」可关闭自动保存、逐行对照和恢复为草稿。按原网址标识保留最近 40 份编辑前的内容，恢复保留当前文件日期和网址。改名后应从原标识查找旧历史。请单独备份 .studio-state，不要提交。
- 「定时发布」仅接受已保存草稿，按北京时间执行。确认后允许到点推送至 main。运行中的 Studio 每 15 秒检查一次，休眠、关机或退出期间错过的任务下次运行时补发。不开 Studio 无法执行。每条任务锁定稿件与引用的新增图片，修改后请取消再安排。排期时间不改变文章署名日期。暂停时检查排期记录与 Git，已有待推送提交请在文章管理中重试。已推送后请核对官网，并刷新已打开的编辑页。
- 「插入模板」提供中英文结构。「公式」支持自定义矩阵。「图片库」用 ＋ 选择多张，拖动缩略图后按顺序插入。裁剪另存新封面，不覆盖原图。未引用仅指本机文章未出现该文件名。
- 「智能排版」先对照再应用。「发布检查」检查可识别的公式、本地图、文章链接与锚点，单篇发布和排期前自动运行。批量发布前请分别检查。外部链接与专业内容仍需作者核对。
- 首页七个插画入口和「随便翻翻」支持中英文。阅读设置增加纸色、版心、行距和沉浸模式，进度和偏好仅保存在当前浏览器。点击正文浮动阅读菜单可退出沉浸。
- 服务仍限 127.0.0.1。desk.py 和 studio/desk.js 仅供本机后台使用，排期任务与历史不进入 dist。测试排期务必使用隔离仓库与本地临时远端。

## 文章管理与回收站

在本机 Studio 侧栏打开「文章管理」，或用文章旁的「···」处理单篇。可按栏目、状态和关键词筛选，再勾选文章批量操作，每次最多 100 篇。确认前请核对标题、网址标识及是否影响官网。

| 操作 | 本机 | 官网 |
| --- | --- | --- |
| 复制为新草稿 | 复制双语内容和图片引用，生成独立标识，取消置顶 | 不变 |
| 置顶或取消置顶 | 更新本机稿件 | 发布后生效 |
| 转为本地草稿 | 保留原稿 | 旧版本仍可访问 |
| 从网站下架 | 保留为草稿 | 从 main 移除，部署后双语页面下架 |
| 移入回收站 | 保留原始 Markdown | 已纳入 main 的文章同步移除，纯本地稿不推送 |
| 回收站 → 恢复 | 按原标识恢复为草稿，重名时停止 | 需另行发布 |

下架和删除保留 Git 历史、图片和评论。原标识重新上线时仍会关联原评论。回收站位于 .studio-state/trash，仅在本地保存，不自动清空，请独立备份。下架后的草稿可能是未跟踪文件，手动提交前请核对范围，避免整目录加入 Git。

「核对官网」读取首页与版本文件。管理面板推送后还会检查对应中英文文章页，移除时要求两处均返回 404。版本不同或联网失败时请稍后刷新。若本地已提交但推送未确认，在「文章管理」选择「重试推送」，仅发送原提交。远端有新提交或暂存区有修改时先核对 Git 状态。

## 当前生产环境与发布流程

- 正式站点为 https://edwardjustin.com ，Cloudflare Pages 项目名为 `blog`，默认域名为 `blog-1dq.pages.dev`。
- 生产仓库为 https://github.com/IAmEdwardJustin/Blog ，生产分支为 `main`。Pages 从仓库根目录执行 `python -m pip install -r requirements.txt && python build.py`，Python 环境变量为 `PYTHON_VERSION=3.12`，输出目录为 `dist`。本地构建产物无需提交。
- `SITE_URL` 使用正式域名。构建后检查 `dist/sitemap.xml` 与 `dist/robots.txt`，后者指向 https://edwardjustin.com/sitemap.xml 。
- 生产 D1 为 `edward-notes-comments`，已执行 `schema.sql` 并绑定为 `DB`。在 Pages 的 Production 环境核对 `COMMENTS_IP_SALT` 和 `COMMENTS_ADMIN_TOKEN` 的密钥状态，不在源码或文档中记录实际值。
- 日常写作在本机 Studio 进行，普通保存和本地构建不会推送。生产发布以 GitHub 的 main 分支为准。旧的 edward-pages 分支与 exit 0 设置不用于本站。

- 「发布到网站」将当前文章转成非草稿，只提交该 Markdown 和正文、封面引用的新增 PNG、JPEG、GIF、WebP 图片。图片应放在 static/images 下。其他文章、源码、旧图修改和 dist 不会随这次操作提交。发布前检查 main、origin、暂存区与远端版本。在管理面板外改名、删除或遇到冲突时需要手动处理。若提交成功而推送未确认，请先查看 Git 状态和 GitHub 历史。
- Studio 对照正式域名首页、当前文章和 studio-version.txt，三者均匹配 Pages 注入的 CF_PAGES_COMMIT_SHA 才显示已上线。静态页面引用按文件内容生成的 CSS 和 JS 文件名。本地构建不写此文件。超时只表示尚未核实，不能据此判断部署失败。
- 评论 POST 和普通 DELETE 要求 Origin 与请求地址同源。作者删除凭证放在 JSON 或 X-Delete-Token 请求头，管理员可用无 Origin 的 Authorization Bearer 请求。线上只读检查可用 /api/comments?slug=hello-world，写入测试使用隔离数据库。

## 置顶、长文写作与续读

- 在标题旁点「置顶」或「已置顶」切换状态。保存只更新本机，点击「发布到网站」后才更新正式网站。手工编辑可在文章头部设置 `pinned: true`。多篇置顶时默认按日期从新到旧，首页和所属栏目都优先显示置顶文章。草稿仍不公开，归档与上下篇沿用日期顺序。
- 左侧「置顶」可筛选已标记文章。编辑区的大纲识别以井号开头的 Markdown 标题，跳过围栏代码块。选中章节可以跳转，开启「联动预览」时分屏预览跟随当前章节。Ctrl + Shift + F 进入专注写作，Esc 退出。
- 「提取摘要」在本机截取当前语言的正文，已有摘要会先要求确认。Ctrl + / 打开模板，包含竞赛题解、阅读笔记、技术笔记、表格、脚注和分节标题。选中文字后粘贴 HTTP 或 HTTPS 网址可生成 Markdown 链接。
- 阅读设置提供字号与字体选择。预计阅读至少五分钟的文章会在本机记录进度，可清除或关闭。首页的「继续阅读」返回最近一篇未读完的文章。搜索索引由构建器按语言生成，仅在使用文章搜索时加载。

## 封面、插图和公式

- 在标题上方点击「＋ 封面」或将图片拖到按钮上。在「摘要与封面」里也能粘贴截图、填写外链、清除封面设置。清除不会删除图片文件。《致2027》未指定封面时展示冬夜插画，手选封面优先。
- 点击「＋ 插图」可以多选，也可以把图片拖入正文，或在正文中粘贴截图。插入位置为编辑器光标处。方括号里可以修改替代文字。支持 PNG、JPEG、GIF、WebP，单张最大 8 MB。
- 点击「∑ 公式」或按 Alt + =，在行内和独立公式之间选择，输入 LaTeX 或套用模板。预览无误后按 Ctrl + Enter 插入。可选中已有的 LaTeX 源码再打开修改。多行推导可用 aligned，公式内部不要留空行。
- Markdown 源码支持 `$x^2$`、`\(x^2\)`、`$$...$$` 与 `\[...\]`。例如

  ```latex
  $$
  \sum_{k=1}^n k = \frac{n(n+1)}{2}
  $$
  ```

- 公式使用本站托管的 [MathJax 3.2.2](https://github.com/mathjax/MathJax/tree/3.2.2/es5) tex-svg-full.js，许可文件在 static/vendor/mathjax/LICENSE。文章页仅在正文有公式时加载排版引擎，无需安装额外工具。
- 三幅 AI 生成的插画分别位于首页、关于区及《致2027》封面。

## 双语写作

中文站在根路径，英文站在 /en/。右上角的 EN 或中文按钮可切换当前页面。两种语言共用一个网址标识、发布日期、封面、栏目、标签和评论区。

1. 在 Studio 里打开原文，点 English，可直接编辑英文标题、摘要和正文，也可点「导入英文稿」载入 UTF-8 Markdown 或 TXT。替换已有英文内容前会提示。左侧的导入按钮仍然用于新建文章。
2. 切回「中文」即可检查原稿。保存和发布一次处理两个语言版本，草稿状态也由两版共用。某一版正文留空时，读者会看到标注语言的原文。已翻译的英文文章会加入站点地图。
3. 手动编辑时，文件头可填写 title_en 和 summary_en。中文正文之后另起一行写 `<!-- edward:en -->`，下方为英文 Markdown。此标记是保留分隔符，不要在正文或代码示例中单独使用。未翻译文章沿用原格式即可。

## 栏目和归档

- 「栏目」页列出数学、音乐、摄影、编程、经济与金融、时评和随笔。点封面进入栏目，按年归档支持组合搜索，例如输入「2026 编程」。返回列表时保留本次筛选。
- Studio 在标题上方选择栏目，左侧可按栏目筛选。筛选某一栏目后新建文章会默认归入该栏。草稿计入后台数量，公开网站只统计已发布文章。
- Markdown 头部可用 `section: music`，可选值为 `math`、`music`、`photography`、`code`、`economics`、`commentary`、`essays` 或 `none`（未分类）。也可填对应中文名称。栏目与标签相互独立。
- 原有六篇文章在 build.py 中按原网址标识默认归类。手动设置栏目优先。修改栏目不改网址和留言。空栏目保留入口，有公开文章后自动加入站点地图。

## 本地新版使用说明

1. Windows 双击「启动写作后台.cmd」，保持启动窗口打开。启动器使用独立端口，浏览器会打开 http://127.0.0.1:18647/ 。
2. 选择「写一篇新文章」，或导入可信的 UTF-8 Markdown / TXT 文件（不超过 2 MB）。导入会新建草稿，支持本项目的文章头。外部图片需另行上传。正文区可粘贴截图。底部可在自动换行和行号之间切换。
3. 按 Ctrl+S 保存到 posts。标题上方的下拉框控制该篇文章是否进入网站。选「纳入下次生成」并保存后，点「生成本地网站」和「查看生成的网站」。本地生成不会发布到互联网。
4. 浏览器只保留最近一份未保存的修改，同一浏览器、地址和端口重新打开时可恢复为新草稿。避免多窗口同时编辑。清除浏览器数据会移除暂存，请及时保存。
5. 首页按 / 搜索，可组合正文关键词并按标签筛选，按发布时间或字数排序。卡片和列表偏好保存在当前浏览器。


一个完全手写的个人博客系统：静态前台、本地写作后台，以及基于 Cloudflare
Pages Functions + D1 的留言区。

- 前台与后台均使用原生 HTML、CSS、JavaScript，没有前端框架。
- 构建与本地服务只依赖 Python 标准库和 `markdown`。
- 评论后端为零 npm 依赖的原生 Pages Function，数据保存在自己的 D1 数据库。
- Studio 的实时预览调用与 `build.py` 相同的渲染函数、加载同一份
  `static/style.css`，所见即所得。

## 快速开始

```bash
cd my-blog
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

python -m pip install -r requirements.txt
python build.py
python studio.py
```

默认会打开 <http://127.0.0.1:8000>。也可以手动访问：

- 写作后台：<http://127.0.0.1:8000/>
- 已构建站点：<http://127.0.0.1:8000/site/>

`studio.py` 只监听 `127.0.0.1`，不要把它部署到公网。

## 目录

```text
my-blog/
├── posts/                  Markdown 文章
├── templates/              base / index / post 模板
├── static/
│   ├── style.css           前台与评论区样式，也是 Studio 预览样式
│   ├── main.js             主题、阅读进度、代码复制、搜索、评论
│   └── images/             封面、插图与上传图片
├── studio/                 Local Studio 前端
├── functions/
│   └── api/comments.js     Pages Functions 评论接口
├── schema.sql              D1 建表 SQL
├── build.py                静态站点构建
├── studio.py               本地写作服务 + 本地评论模拟
├── requirements.txt        仅 markdown
└── dist/                   构建输出（已忽略）
```

## 写作

文章文件放在 `posts/`，命名为 `YYYY-MM-DD-slug.md`。文件头：

```markdown
---
title: "一篇文章的标题"
date: 2026-12-31
tags: ["随笔", "设计"]
summary: "可选。留空时会从正文自动截取。"
cover: "images/cover.jpg"
draft: false
---

正文从下面开始。
```

- `draft: true` 的文章会出现在 Studio 中，但默认不会进入 `dist/`。
- 正文里的图片写 `images/photo.jpg`，构建时会自动转换成正确的页面相对路径。
- 标题、站点名、作者、描述在 `build.py` 顶部的配置区修改。
- `build.py` 已配置正式域名，构建时会生成
  带绝对链接的 `sitemap.xml` 和 `robots.txt` 的 Sitemap 行。

Studio 支持新建、编辑、改名、删除、草稿标记、图片上传、键盘快捷键和实时预览。
所有保存操作都直接写入 `posts/` 下的 Markdown 文件。

## 构建

```bash
python build.py
# 可选：把草稿也一起构建进本地预览
python build.py --include-drafts
```

构建会先在 `.dist-build/` 中完成整个站点，再替换 `dist/`；如果目录被占用，
旧版本会被保留，不会留下半成品。

输出包含：首页、文章页、404 页、样式与图片、`robots.txt` 和 `_headers`；
配置 `SITE_URL` 后会额外生成 `sitemap.xml`。可直接部署到 Cloudflare Pages
等静态托管。

## main 源码构建配置参考

1. 把项目推送到 GitHub / GitLab。
2. 在 Cloudflare Pages 新建项目并连接仓库。
3. 构建命令：

   ```bash
   python -m pip install -r requirements.txt && python build.py
   ```

   输出目录填 `dist`。
4. 建议在 Pages 环境变量中设置 `PYTHON_VERSION=3.12`（或 Cloudflare
   当前支持的 3.x 版本）。
5. `functions/` 目录会被 Pages 自动识别，评论接口地址为
   `/api/comments`。

### 创建 D1 数据库

```bash
npx wrangler d1 create edward-notes-comments
npx wrangler d1 execute edward-notes-comments --remote --file=./schema.sql
```

然后在 Cloudflare Pages 项目的 **Settings → Bindings → D1 database** 中添加：

- Variable name: `DB`
- D1 database: 刚创建的 `edward-notes-comments`

Production 和 Preview 环境都要绑定。没有 `DB` 时，前台会显示可读的错误提示，
不会静默失败。

### 可选环境变量

| 变量 | 用途 |
| --- | --- |
| `COMMENTS_IP_SALT` | 对访客 IP 做单向哈希时使用的盐，建议设置一个随机长字符串。 |
| `COMMENTS_ADMIN_TOKEN` | 管理员删除令牌。设置后可通过 API 删除任意留言，不要写进前端。 |

留言删除有两种方式：发表者浏览器保存的删除凭证，或管理员令牌：

```bash
curl -X DELETE https://你的域名/api/comments \
  -H "Authorization: Bearer $COMMENTS_ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"id": 12}'
```

### 评论行为

- 无需登录；名字最多 40 字，留言最多 2000 字。
- 默认同一 IP 哈希 60 秒内最多 3 条，超过返回 `429`。
- 每条留言的删除凭证只返回一次，浏览器本地保存；数据库只保存其 SHA-256 哈希。
- 隐藏 honeypot 字段拦截简单机器人，不引入第三方验证码。
- `studio.py` 用 `.studio-comments.json` 模拟相同的 GET / POST / DELETE
  接口，本地也能完整体验评论流程；该文件已被 `.gitignore` 忽略。
- 新文章上线后若修改 slug，旧地址上的评论不会自动迁移到新 slug。

## 本地接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/posts` | 文章列表（含草稿） |
| `GET` | `/api/posts/<slug>` | 单篇文章与正文 |
| `POST` | `/api/posts` | 新建文章 |
| `PUT` | `/api/posts/<slug>` | 更新文章，可同时改 slug / 文件名 |
| `POST` | `/api/manage/list`、`/api/manage/online`、`/api/manage/verify` | 管理列表、官网版本与双语页面核对 |
| `POST` | `/api/manage/apply` | 按文件版本执行已确认的管理操作，旧 DELETE 接口已停用 |
| `POST` | `/api/preview` | 使用构建器渲染实时预览 |
| `POST` | `/api/build` | 重新构建 `dist/` |
| `POST` | `/api/upload` | 上传 PNG / JPEG / GIF / WebP |
| `GET/POST/DELETE` | `/api/comments` | 与线上一致的本地评论接口 |

## 设计说明

- **同源渲染**：预览不是第二套 Markdown 解析器，而是服务端调用
  `render_post_page(..., preview=True)`，因此样式、目录、脚注、代码块与最终页面一致。
- **渐进增强**：关闭 JavaScript 时，静态文章仍可正常阅读；主题、筛选、评论等交互才依赖 JS。
- **无框架依赖**：没有 npm、打包器或前端运行时。CSS 使用变量、Grid 与 Flexbox。
- **可迁移**：文章是普通 Markdown，站点是普通静态文件，评论是标准 SQLite 表。

## 检查

```bash
python -m py_compile build.py studio.py
python build.py
node --check static/main.js
node --check studio/studio.js
node --check functions/api/comments.js
```

<details>
<summary>历史记录：旧发布方案（已停用，请勿按此配置）</summary>

## 一键发布

双击「启动写作后台.cmd」，写好标题和正文，点击右上角「发布到本地」。它会保存这篇文章、退出草稿状态、重新生成网站并给出文章链接。普通「保存」只更新本机文件。左栏可筛选全部文章、草稿和非草稿。

### 首次连接公网

1. 安装 Git 并确保 GitHub 账号有写入权限。用 GitHub 创建一个专用空仓库，在左栏「发布设置」填写 用户名/仓库名，点击「检查并保存」。按本机 Git 凭据管理器的提示登录。无需把密码或令牌写进博客。
2. 检查所有非草稿文章。首次「发布到网站」会建立 edward-pages 分支，提交整个 dist、评论函数、版本号和分支标记。不要手动维护这个专用分支。未使用的 Studio 上传图片会被排除。手工放在 static 下的其他文件将公开。以前的提交仍可能含有历史文件。
3. 在 Cloudflare Pages 中通过 Git 连接仓库，生产分支选 edward-pages，构建命令填 exit 0，输出目录填 dist，开启自动部署。该分支已包含构建产物，不需要 Python。评论数据库按本文 D1 章节配置，在本地源码目录运行建表命令。
4. 回到「发布设置」填入项目的 pages.dev 地址。此后直接点击「发布到网站」，等待结果。后台仅在该地址返回本次版本号时显示已上线。切换文章或离开后台会停止核对，部署仍可能继续。若项目重定向到自定义域名，请在 Pages 查看部署状态。
5. 改为草稿或删除后，下次发布任一非草稿文章会一并更新网站。发布失败时本机保存的文章可能已经变为非草稿，重试前请检查。切换回「仅本机」不会撤回已发布内容。目标配置保存在 .studio-publish.json，不进入发布仓库。

</details>
