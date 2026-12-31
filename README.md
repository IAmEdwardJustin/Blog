# Edward's Notes

## 一键发布

双击「启动写作后台.cmd」，写好标题和正文，点击右上角「发布到本地」。它会保存这篇文章、退出草稿状态、重新生成网站并给出文章链接。普通「保存」只更新本机文件。左栏可筛选全部文章、草稿和非草稿。

### 首次连接公网

1. 安装 Git 并确保 GitHub 账号有写入权限。用 GitHub 创建一个专用空仓库，在左栏「发布设置」填写 用户名/仓库名，点击「检查并保存」。按本机 Git 凭据管理器的提示登录。无需把密码或令牌写进博客。
2. 检查所有非草稿文章。首次「发布到网站」会建立 edward-pages 分支，提交整个 dist、评论函数、版本号和分支标记。不要手动维护这个专用分支。未使用的 Studio 上传图片会被排除。手工放在 static 下的其他文件将公开。以前的提交仍可能含有历史文件。
3. 在 Cloudflare Pages 中通过 Git 连接仓库，生产分支选 edward-pages，构建命令填 exit 0，输出目录填 dist，开启自动部署。该分支已包含构建产物，不需要 Python。评论数据库按本文 D1 章节配置，在本地源码目录运行建表命令。
4. 回到「发布设置」填入项目的 pages.dev 地址。此后直接点击「发布到网站」，等待结果。后台仅在该地址返回本次版本号时显示已上线。切换文章或离开后台会停止核对，部署仍可能继续。若项目重定向到自定义域名，请在 Pages 查看部署状态。
5. 改为草稿或删除后，下次发布任一非草稿文章会一并更新网站。发布失败时本机保存的文章可能已经变为非草稿，重试前请检查。切换回「仅本机」不会撤回已发布内容。目标配置保存在 .studio-publish.json，不进入发布仓库。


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
- 首次部署后，把 `build.py` 里的 `SITE_URL` 改成你的正式域名，就可以生成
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

## 可选方案：用源码仓库直接构建（不适用于上面的一键发布分支）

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
| `DELETE` | `/api/posts/<slug>` | 删除文章 |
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



