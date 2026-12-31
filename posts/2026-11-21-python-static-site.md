---
title: "用一台 Python 脚本，把文章变成一座小站"
date: 2026-11-21
tags: ["Python", "工程", "关于本站"]
summary: "从 Markdown 到静态 HTML，只需要 300 行标准库代码和一点点执念。记录这套博客的构建管线。"
cover: "images/cover-terminal.svg"
draft: false
---

这个博客没有数据库，也没有运行时后端。所有文章都是 `posts/` 目录里的 Markdown 文件，构建脚本把它们编译成 `dist/` 里的静态 HTML，然后交给 Cloudflare Pages 托管。

简单、便宜、可迁移。即使十年后这套工具全部过时，那些 Markdown 文件仍然可以被任何编辑器打开。

## 一次构建做了什么

构建流程比想象中更短：

1. 扫描 `posts/*.md`，解析文件头部的元信息。
2. 使用 `markdown` 将正文转换为 HTML，同时生成目录。
3. 把文章、首页、404 页填入原生 HTML 模板。
4. 复制 CSS、JavaScript 和图片到输出目录。
5. 用临时目录完成整个构建，确认无误后再替换旧的 `dist/`。

最后一点很重要。先写临时目录，再原子替换，可以避免构建中途失败时留下一个半坏不坏的网站。

## 元信息只用一个极小的解析器

为了不引入 YAML 依赖，文件头只支持够用的子集：

```text
---
title: "一篇文章的标题"
date: 2026-11-21
tags: ["Python", "工程"]
summary: "一段摘要。"
cover: "images/cover-terminal.svg"
draft: false
---
```

解析本身不过几十行。约束带来的不是不方便，而是确定性：我知道自己的输入长什么样，也知道脚本会输出什么。

## 预览为什么能完全一致

Local Studio 不重新实现一套 Markdown 渲染器。编辑器和构建脚本调用同一个 `render_preview()`，加载同一份 `static/style.css`，所以预览里看到的段落间距、代码块、目录和最终页面没有差别。

```python
def render_preview(payload, theme="light"):
    post = post_from_payload(payload)
    return render_post_page(post, preview=True, root="/", theme=theme)
```

这大概是整个项目里我最喜欢的一处设计：**不要在两个地方维护同一种真相。**

## 部署与退路

Cloudflare Pages 只需要连接 Git 仓库，把构建命令设为：

```bash
python build.py
```

输出目录设为 `dist`。之后每次推送，网站自动更新。没有服务器要维护，没有数据库要备份，也没有半夜被告警叫醒的可能。

如果哪天想换一家托管，或者干脆放到一个 U 盘里，整个网站也只是几十个静态文件。这种可携带性，是静态站点最温柔的地方。

> 好的工具应该让你忘记工具，只记得自己想写什么。
