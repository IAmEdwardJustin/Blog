# HANDOFF — Edward's Notes

## V4.4.1 · 创作体验完善版

本地分支 `feature/creation-441`，基于 `56d2f02`，未合并、未部署。日常步骤见[创作指南](docs/DAILY_CREATION_GUIDE.md)。构建仍只依赖 Markdown，后台读取 Excel 另用 `python -m pip install -r requirements-studio.txt`。无需 Excel 时可以直接粘贴表格。

- 写作台可选上期研究、交互作品和素材库图片。创作中心支持私有手记、作品资料更新和按哈希预选已公开资源。栏目直接显示作品，点击开始后才加载沙箱。
- 发布与迁移列出已保存的非草稿文章和交互作品改动。每次只处理一个目标，核对文件后确认。作品登记混合修改会停止，关联文章需先上线。历史 V4.3 的“仅本地发布”仍适用于导入、排期和本地发布按钮。
- 维护入口包括 studio/platform.js、studio/studio.js、sheet_import.py、platform_ops.py、publisher.py、work_release.py、build.py 和 portfolio.py。只在合成仓库验证推送失败与重试，生产部署未验证。真实作品验收默认关闭。
- 本地验收覆盖 Edge 桌面与 375px、预览断网重试、表格校验、双语作品卡、私有手记和全屏。隔离 Git 接收端实测新增、更新、下架与范围隔离。浏览器断网和推送失败均使用合成数据。构建 76 页、2470 处本地引用、160 个公开文件审计通过。测试入口为 `python -m unittest discover -s tests -t . -v`，专项为 `python -m unittest tests.test_creation441`。
- 版本冻结后只处理影响日常创作的问题。以下为历史记录。

验收记录见文末。

## V4.3 · 创作平台定型版

### V4.3.1 · 稳定性修复

V4.3 功能 `21e7d1b`，Linux CI 修复 `97adf9f`，V4.3 部署记录 `409d415`。V4.3.1 修复 `f3f5ff9`，本地验收文档 `d8790e4` 已于 2027-01-02 快进至 main，Cloudflare Pages 部署成功。GitHub Actions #23 检出两份文档顶部标题与基线约定冲突，本次文档提交恢复主标题并保留补丁记录。官网核验 `d8790e4`，check_live 81/81 通过。双语入口与作品集、示例排序另验 16 页通过。

本节按验收时点记录。最新文档提交用 `git log -1 -- README.md HANDOFF.md` 查询，实际部署以官网 `/studio-version.txt` 为准。后续建议冻结功能，优先创作。

- Studio 恢复备份时请确认并使用新目录或空目录。非空目标统一返回 409，旧调用传入 `overwrite=True` 同样受保护。恢复后请在独立目录核对文件。
- 启动器热修复 `e03aef1`：Windows Store `python` 应用别名失效时，`启动写作后台.cmd` 回退到真实 Store Python 包路径；`launcher.py` 将本地端口 `TimeoutError` 按“未启动”处理并启动 Studio。修复后实际启动 Studio 核对 `/api/health`、`/api/posts` 与创作中心 dashboard；新增 4 项启动器回归，全量 1401 项通过（skipped=5）。
- 主导航可直接进入作品集。文章按时间浏览，作品集汇总创作，书架用于连续阅读，书房保存本机阅读记录。音乐与摄影空栏提供作品集入口。
- 作品集保留作者填写的分类和日期。缺省时按作品类型及已关联的公开文章栏目、日期补齐，英文页用 Chinese original 标明中文回退。示例保留原链接，首页优先推荐正式文章。

### 回归记录

本地隔离副本共运行 1397 项，跳过 35 项，失败和错误均为 0。跳过涉及外部主交接路径、符号链接权限、构建前产物、隔离副本缺 Git 和可选浏览器测试。构建后补测产物与安全契约、无 PyYAML 回退共 55 项（跳过 1 项）。另跑 Edge 创作中心和 153 项定向回归（跳过 2 项）。各轮有重叠，计数分别记录。

本地隔离验证覆盖备份写入故障、旧覆盖参数、作品关联与双语回退、首页示例排序、导航和创作中心。Edge 在 1280、901、390、320 px 实测中英文首页、作品集、文章及作品详情跳转，按年份、分类、类型和搜索筛选。作品集共 8 项，其中 2027 年 2 项，2026 年 6 项。构建 52 页、1824 处站内引用，公开审计 122 文件零错误零警告。JS 语法、绘图、163 条双语字典、无 PyYAML 回退通过。

本轮仅本地分支验收。正式 Studio 使用新代码需切到获准版本后重启。发布前按当轮授权核对远端、工作树、CI 和版本端点；当前建议功能冻结。

### V4.3 历史验收

> 基线：V4.2 稳定版 `0c3bd0c`（CI 已通过）。本轮在本地分支 `v4.3` 完成并通过全量验收，**已合并 `main`、推送并部署上线：上线代码提交 `97adf9f`（功能提交 `21e7d1b`；CI 诊断 `27a3445`；Linux 符号链接修复 `97adf9f`）**；**真实 Glade 仅本地隔离验收，不公开、不进入正式 `works.json`/`static/`/dist**。部署后文档提交与最终 HEAD 见外部主交接及 Git 历史。

### 分工与交付

- **Agent interactive · 交互作品导入与沙箱**：`interactive.py`（单 HTML/资源 ZIP 安全导入、ZIP 路径/符号链接/加密/重复条目/zip bomb/可执行扩展名检查、静态资源白名单、相对路径修复、大 base64 拆分与 `__edwardResolveData` resolver、CSP + referrer + 合成 submit shim、预检/显式公开资源/发布/版本/回滚/下架、`player_attrs`、R2 可选接口说明）、`docs/R2-optional.md`、`tests/test_v43_interactive.py`。真实 Glade 拆分：入口 6.66 MB + 11 段音频，最大 18.22 MB，总量 27.62 MB，均 <25 MiB；源文件 SHA-256 前后一致。**关键修复**：真实点击 Glade“循环播放”提交按钮在 `form-action 'none'`（以及 sandbox 下 `'self'`）不会触发 `onsubmit`；注入在原始脚本前运行的 form shim，捕获 submit 按钮 click 并派发可取消的合成 `SubmitEvent`，同时覆盖 `requestSubmit`；CSP 保持 `form-action 'none'`，真实循环按钮恢复可用。
- **Agent media · 素材库、收件箱与批量导入**：`media_library.py`（本地图片/音频/视频/PDF/乐谱/EPUB，SHA-256 去重，Pillow 去 EXIF/限边压缩，ffmpeg 可选音视频，源件保留，显式公开/取消公开引用保护，引用/孤儿/体积/25 MiB 报告，安全预览路径）、`creation_inbox.py`（灵感/图片/草稿/参考文献，图片自动入素材库，promote 到草稿/素材）、`creation_importers.py`（Markdown 文件夹非破坏导入、Word 复用既有 DOCX 解析、图片合集去重），测试 `test_v43_media/inbox/importers.py`（62 项）。
- **Agent portfolio · 作品集元数据、模板、参考文献与公开前台**：`works_registry.py`（`works.json` 兼容、私有记录、发布/下架/版本/回滚、未知字段保留、扩展 kind、相关作品）、`creation_templates.py`（8 类模板，复用图表/公式/引文/脚注/媒体/双语，默认 references）、`references.py`（五段式参考文献解析与文末 HTML，仅 http(s) 可点，与 sources 并存）、`portfolio.py`（作品+已发布文章统一目录、中英文索引/详情、搜索/分类/年份/系列专题/相关、iframe 沙箱、文章↔作品互链、legacy 回退）、`static/portfolio.js|css`，测试 `test_v43_works/templates/references/portfolio.py`（108 项）。
- **Agent ops · 私有草稿、发布检查、版本、备份与排期**：`creation_drafts.py`（私有草稿 CRUD/版本/回滚、无脚本预览、检查、确认发布到 `posts/` 与公开图片、发布快照、文章回滚；同一草稿同 slug 再发布为修订，其他 slug 冲突 409）、`platform_ops.py`（统一检查、交互/非交互作品发布、下架、资源+元数据回滚、JSON/Markdown/HTML/ZIP 导出）、`platform_backup.py`（完整 ZIP+manifest/CRC/哈希校验、恢复到新目录、冲突/穿越/符号链接保护、排除凭据/排期/备份自身）、`platform_schedule.py`（持久队列+锁+内容哈希；到期只做本地发布，不 push/deploy；内容变化暂停；下次启动补发），测试 `test_v43_drafts/ops/backup/schedule.py`（128 项，2 项符号链接用例在无权限 Windows 上 skip）。
- **Agent studio-ui · Studio 创作中心**：`studio/platform.js|css`（创作档案、收件箱、素材库、导入、交互作品、作品集、发布与迁移七个页签；私有草稿编辑器/预览/检查/发布/版本；媒体上传/预览/压缩/显式公开/引用与体积；交互作品导入、预检、资源显式勾选、预览、发布/回滚；备份/导出/本地排期；确认与状态反馈、键盘/移动端、无外部资源/无危险 HTML 注入），测试 `test_v43_studio_ui.py`（48 项）。
- **Agent qa · 独立验收**：独立全流程、真实 Glade 浏览器/沙箱、Studio UI、隐私/文档/CI 回退测试；不修改实现、不放宽断言。
- **Lead · 公共接口与集成**：`creation_common.py`（本机状态/原子写/路径安全/25 MiB 常量）、`platform_schema.py`（统一可扩展元数据）、`platform_api.py`（`/api/manage/platform` 调度、备份下载）、`studio.py`（大 JSON 导入上限、预览 Range+CSP/sandbox 响应头、平台锁、排期线程）、`studio/studio.html`（创作中心入口与资源）、`build.py`（`/works` 中英文索引、作品详情新/旧回退、文章↔作品互链、参考文献、`/static/interactive/*` CSP/sandbox 响应头、sitemap）、`library.py` 兼容、`tools/check_public_assets.py` 既有审计、README/HANDOFF/外部主交接/日常创作指南。

### 本轮验证（lead 最终集成实测）

- 基线：V4.2 `python -m unittest discover -s tests -t .` → **948 tests OK（skipped=2）**；本机需先安装 `markdown`、Pillow、PyYAML，并把 TEMP/TMP 指向可写目录（原首轮失败均为环境缺依赖/临时目录权限，不是代码回归）。
- 最终全量：`python -m unittest discover -s tests -t .` → **Ran 1394 tests — OK（skipped=5）**；V4.2 基线 948 项全部通过，新增 V4.3 模块 445 项 + 既有 `test_preflight` 新增 1 项小数/卡号边界回归（共 446 项）。分项：interactive 33、media+inbox+importers 62、works+templates+references+portfolio 108、drafts+ops+backup+schedule 128、studio-ui 50、QA acceptance 11 + browser 2 + security 22 + ci 3 + docs 26 = 64。5 项 skip 为：Windows 符号链接权限（interactive 2、backup 2）与既有基线 1 项环境 skip；无失败。
- 真实 Glade（临时副本、无头 Edge，`tests/test_v43_browser.py` 2 项 OK，约 98s）：源文件 SHA-256 前后一致；预检 0 error/0 warn；入口 6.66 MB、11 段音频（最大 18.22 MB）、总量 27.62 MB；音频 `duration=476.979688`、点击播放后 `currentTime` 前进、跳到 60s 后跟谱小节变化；真实点击“循环播放”提交按钮后 `repeat=[1,4]`、越过 5 小节边界回绕到第 1 小节；点击“听华彩”后 `currentTime≈startBar(173)`、标题“华彩 · 右手下行”；沙箱内 `localStorage`/`document.cookie` 均 `SecurityError`；无外部网络请求（CDP 仅 127.0.0.1/blob/data）。Studio 创作中心七页签、390px 无横向溢出、Esc 关闭且焦点归还触发按钮、无外部请求。
- 独立 QA acceptance 11 项（约 105s）通过：文章全流程/不自动 commit、研究报告（图表+回测+公式+参考文献）、真实 Glade 导入→平台发布→构建→升级（少选音频）→回滚、摄影合集去重/压缩去 EXIF/显式公开/发布、双语作品与草稿更新/回滚、完整备份/校验/新目录恢复/冲突/篡改拒绝、本地排期（到期发布/变更暂停/不 push）、交互与非交互作品回滚、作品集页签改交互元数据发布不丢改动。
- 构建与检查：`build.py` → 122 文件 / 52 页 / 1772 处站内引用 / 32 条 sitemap；`check_site.py dist` 通过；`check_public_assets.py dist` 0 error / 0 warn；`audit_performance.py dist` 提示“无”；`check_i18n` 163 条双语；18 个 JS `node --check` 通过；Python `py_compile` 新模块与 `build.py`/`studio.py` 通过；无 PyYAML 回退 15 项（8 skip、7 文本断言通过、无 FAIL/ERROR）。
- 上线核验：`main` 推送后 GitHub Actions run #21（id `53271652398`，提交 `97adf9f`）**success**；Cloudflare Pages `/studio-version.txt` = `97adf9f7ceb3081f125777e5983df617c85b47cb`；`tools/check_live.py --base https://edwardjustin.com --sha 97adf9f…` → **81/81 通过**（含 `/works`、`/en/works` 与 sitemap）。首次 Linux CI 暴露“恢复到符号链接目标未拒绝”的真实安全缺陷（Windows 无权限跳过），已修复并重跑通过；失败诊断步骤保留用于后续 CI 失败时输出可读注释。

### 仍存在的限制（V4.3）

- **真实 Glade 不公开**：只在临时副本完成本地导入/预览/发布/回滚验收，未加入正式 `works.json`、`static/`、dist 或线上；是否公开、公开哪个版本由作者日后明确选择并确认。
- **R2 仅接口/文档**：默认本地；未开通 R2、未实现上传、未产生费用/计费配置。单个公开文件 >25 MiB 时本地发布会阻止并提示；需要 R2 时由作者另行配置，本轮未验证真实 R2。
- **音视频压缩**：本机未安装 ffmpeg，真实转码命令未实跑，仅覆盖缺失/失败/成功 mock；实际 ffmpeg 不可用时明确 skipped 并保留源件。GIF/动图、AVIF 解码失败、压缩未变小也 skipped；PDF/EPUB/乐谱不压缩。
- **Word 导入**：复用既有 `books.docx` 限制（≤8 MB；常见标题/段落/列表/简单表格/脚注/JPEG PNG GIF；复杂分页/样式/公式可能降级）；图片作为私有草稿素材，不自动公开；仅被引用素材在发布时复制到公开图片目录。
- **本地排期**：仅在 Studio 运行时每 15 秒检查；关机/休眠/退出不执行，下次启动补发本地发布；不做远程 push/deploy；不替代既有 Studio 定时发布，也不修改其队列/凭据。POSIX 文件锁分支本机未运行，待 Linux CI/后续验证。
- **备份**：单 ZIP 全量、不加密、不分卷；包含私有草稿/作品/素材/收件箱/交互作品/版本历史，请妥善保管；不包含凭据、排期、备份自身或真实私稿目录。恢复默认写新目录，不覆盖当前工作区；跨机恢复需手动合并。
- **回滚语义**：作品回滚到 `public=False` 快照时会恢复私有草稿并从 `works.json` 移除该 id；交互作品同时恢复当时公开资源与元数据；回滚只增历史、不删除当前文件。文章草稿修订若改变日期会改变目标文件名，同 slug 不同日期会被拒绝；`rollback_post` 不删除人工另建的同 slug 文件。
- **旧式作品**：现有两条 `works.json` 条目仍走旧版 `library.work_page`（章节/EPUB）；经 Studio 保存并发布后会写入新字段并切到新式详情（不再显示旧章节目录，但保留文章链接）。
- **模板占位符**：模板中的示例图片/音频引用是待替换占位符，未替换即发布会由检查提示缺失资源。
- **浏览器/设备**：真实 Glade 与 Studio UI 在无头 Edge 验证；Firefox/Safari、真实移动设备与真实 EPUB 阅读器未验证；Linux CI 的无 PyYAML 回退在本地以 import hook 模拟，真实 Linux CI 结果以推送后 Actions 为准。
- **既有 V4.2 限制延续**：回测 CSV 行格式、`~~~chart` 标签换行、翻译同步哈希判断、隐私审计为只读静态扫描（不替代人工审阅）、EXIF 仅 JPEG/PNG 等，见下方 V4.2 记录。

### 下一步

1. 作者在 Studio 创作中心按日常创作指南试用；真实 Glade 是否公开、公开版本由作者确认。
2. 建议 V4.3 后进入**功能冻结**：只修影响实际创作的问题（导入失败、检查误报/漏报、发布/回滚/恢复可靠性、阅读/移动端可用性），不再为“可能有用的新功能”扩面。

## V4.2 · 研究可信度与阅读细节（已上线，`e2020ce`）

> 基线：V4.1 `c04db69`。本轮 4 个 subagent 分工交付、lead 统一集成，**已合并 `main` 并部署上线：`e2020ce`（`e2020ce26d1496bcab8e945a274e7e0981ac49f1`）**；线上 `check_live.py` 79/79 通过。外部主交接文档顶部已整理为唯一 V4.2 当前基线，历史记录归档保留。

### Agent A · 研究可信度
- 示例文章统一为**月频 12 期**口径（修正原文「日频」与 `periods: 12` 不一致；回测块使用带日期的月度 equity/benchmark）；合成示例继续醒目标注（保留「示例 · 合成数据」提示，不删文章、不改 URL）。
- 回测校验加强：日期顺序、重复、缺失、基准对齐、频率、年化口径、样本外起止与证据；缺数据仍显示「未提供/数据不足」，不虚构指标。
- Studio 图表工具改为实时安全 SVG 预览（复用 `charts.py` 引擎，覆盖 8 类图与错误输入；不执行用户输入、不注入 HTML）。
- CSV 解析支持引号、逗号转义、BOM 与 CRLF，并兼容旧数据格式（旧快照哈希不变）；由 `tests/test_v42_research.py`（58 项）覆盖。

### Agent B · 阅读细节
- 书架《晴空的叹息》补作品详情与 EPUB 入口；财经文章可选紧凑标题、核心结论、图表目录与口径说明；小说与随笔保持原风格。
- 中英文、手机、深色、键盘与打印核查；EPUB 结构/目录/封面/图片/公式由 `tests/test_reading_v42.py` 与 `tests/test_frontend_v41.py` 验证；`/en/works/<id>.epub` 已同步生成（修复英文站 EPUB 链接 404）。真实 EPUB 阅读器与 Firefox/Safari 未验证。

### Agent C · 本地书房与双语
- `/library` 的 JSON 导出补本地导入恢复：版本检查、预览、去重、冲突安全合并、大小限制与无效提示；默认不覆盖、不上传、不执行脚本。
- Studio 翻译同步状态改为本地持久化 + 内容哈希，并兼容旧数据。
- 摄影/音乐元数据补英文标签，系列/专题补英文标签；不自动翻译既有文章。

### Agent D · 工程、安全、测试与文档
- 外部主交接文档顶部整理为唯一「当前基线 · V4.2」，V3.6 等过时“当前”描述移入历史归档并保留原文；V4.0.x/V4.1 记录保留，新增 V4.2 记录。
- README/HANDOFF 顶部同步 V4.2 并清理过时状态；公开文档中的本机私有状态目录名、私稿目录名、加密备份扩展名与本机绝对路径等私有边界字样改为通用说明（历史事实保留，不删记录）。
- 新增 `tests/test_v42_security.py`（标准库 unittest，只读）：公开仓库内容（`posts/`、`static/`、`templates/`、`research/topics.json`、`works.json`、README/HANDOFF）与 `dist/` 的隐私边界审计——私稿/快照/私有修订/凭据/本机路径/GPS/原始数据；`research/snapshots/` 仅允许 `.gitkeep`（公开示例须登记白名单）；草稿标题、草稿 slug、`private` 修订摘要不得进入 dist HTML / feed / `search.*.js` / sitemap / EPUB；每条规则在 tempfile 正反样例上自检。
- 新增 `tests/test_v42_docs.py`；`tests/test_v41_build_contract.py` 版本正则扩到 `V4.(0.3|1|2)`；CI 在构建后新增 `python -m unittest tests.test_v41_build_contract tests.test_v42_security -v`，让 dist 契约在 CI 真正运行。
- 只读巡检：`tools/audit_performance.py dist` 通过；`tools/check_live.py --sha c04db69…` 79/79（线上仍为 V4.1）。

### 本轮验证（lead 最终集成实测）
- 全量 `python -m unittest discover -s tests -t .` → **Ran 948 tests — OK (skipped=1)**（V4.1 的 747 项无回归；新增 201 项）。
- Python 编译（build/studio/charts/research/research_store/revisions/library/media_meta/preflight/export_tools/workbench）通过；12 个 JS `node --check` 通过；`check_i18n` → 163 条双语文案（前台 127、后台 36）。
- `python build.py` → 118 文件 / 50 页 / 1626 处站内引用 / 30 条 sitemap；`check_site.py dist` 通过；`check_public_assets.py dist` 0 error / 0 warn；`audit_performance.py dist` 通过。
- Studio 已重启（版本 `2f5374c4…`）；`/api/manage/chart-preview` 冒烟：line/candlestick 返回 200 含 `<svg>`，NaN 返回中文 400；`/api/manage/research` 的 `list` 200、不存在快照中文 400。
- 构建产物核对：书架页含 `.folio-detail` 与 `.folio-epub`；中英文作品页含无剧透梗概与 EPUB 链接；`dist/works/` 与 `dist/en/works/` 均有 `unsospironelcielosereno.epub`（296.9 KB）；示例文章 `data-reading-mode="compact"`、`.key-points`、`.chart-toc`、`data-oos-status` 与「2026-07-31 至 2026-12-31」；书房页含 `data-library-import` 导入面板；英文 `/en/library` 标题为 `Study`、`/en/works/...` 标题为 `Sigh of the Clear Sky`。
- 部署：`main` = GitHub = 线上 = `e2020ce`；`check_live.py --base https://edwardjustin.com --sha e2020ce…` → **79/79 通过**；线上抽查书架/英文 EPUB（200）/示例文章紧凑阅读/书房导入 UI 均符合预期。

### 仍存在的限制（V4.2）
- 回测数据行仍只按「日期, 净值」逗号/制表符/全角逗号拆分（Studio 表单输出无引号格式）；`~~~chart` 标签不能含换行（含逗号/引号/制表符可引号转义）。
- 翻译同步状态基于内容哈希；列表项无正文时用源文件 `version` + 英文头指纹判断，手工绕开 Studio 改非正文元数据可能显示「待核对/待同步」，不会误报完成；换浏览器/清站点数据需重新确认。
- 隐私审计为只读静态扫描，不替代人工审阅；`research/snapshots/` 新增公开示例须先人工确认不含私稿/持仓并登记 `PUBLIC_SNAPSHOT_ALLOWLIST`；EXIF 检查只覆盖 JPEG/PNG。
- 未在真实 EPUB 阅读器、Firefox/Safari 验证；`check_live.py` 仍需部署后手动运行；`test_v42_docs` 在 CI 因外部文档不存在会 skip 外部文档 6 项。
- 图表工具实时预览经本机只读接口渲染（iframe `sandbox=""`），离线/接口不可用时回退块文本预览；快照库仍无删除/重命名/打包导出。
- B subagent 在收尾阶段因 AI 错误中断，其代码/测试已落盘并由 lead 重建 dist 后全量回归通过；真实浏览器手工点击级验证未由 B 完成（DOM/静态/无头断言与 lead 产物核对已覆盖）。

## V4.1 · 体验完善、研究工作台与工程收尾（已上线，`c04db69`）

基于 V4.0.3（`1a529e7`），4 个 subagent 分工交付、lead 统一集成。**全量 747 个 unittest 通过（1 项符号链接用例在无权限 Windows 上 skip）**；构建 116 文件 / 50 页 / 1622 处引用 / 30 条 sitemap；`tools/check_public_assets.py dist` 0 error / 0 warn；`node --check` 13 个 JS、`check_i18n` 154 条双语文案通过；Studio 已重启（版本 `1c912cd9…`）。

### Agent A · 前台体验与数字出版
- 主导航「书房」改为指向阅读中心 `{{LIBRARY_URL}}`（`/library`、`/en/library`）；页脚保留首页书房区 `#study` 入口并新增阅读中心链接；首页书房卡片加入「进入阅读中心」静态入口（中英文均正确）。
- 示例文章（标签含「示例」）在卡片与文章页显示「示例 · 合成数据」徽标与提示条（由 `static/main.js` 根据 `data-tags`/标签胶囊识别，不改 URL、不删文章）。
- 文章页 `post-pager` 补 `rel=prev/next` 与可访问名称、移动端单列；专题/系列/追踪页在移动端生成可折叠 `.page-outline` 目录与「回到顶部」。
- 移动端抽屉可滚动、链接 44px、收起时 `inert`、Escape 关闭归还焦点；长标题换行；图表 ≤640px 可横向滚动、宽表格包 `.table-scroll`；深色对比与 focus-visible、reduced-motion 统一。
- `static/i18n.js` 新增 12 个双语键（demo.*、study.library、library.label、pager.*、outline.*、chart.scroll、table.scroll）。

### Agent B · 财经与量化研究工作台
- 新模块 `research_store.py`：本地研究快照版本管理（`research/snapshots/<name>/vN.json`，只增版本、数据规范化 CSV 的 SHA-256、行级修订摘要、compare 明细、csv/json/markdown 选择性导出、路径安全/2MB 上限/损坏校验）。`/api/manage/research` 已接入 `studio.py`（只读 op 不占发布锁，`save` 在 MUTATION_LOCK 内）。
- `studio/research.js` + `research.css`：工具栏新增「研究工具」弹层，五个标签页 **图表 / 回测 / 复盘 / 快照 / 数据快照库**；图表支持 8 种类型、CSV 粘贴或本机文件读取、列选择（K 线映射开高低收）、实时块文本预览；可读取光标处现有块并替换编辑；快照库支持保存、列表、对比、导出。不发起上传、不写文件（保存经本机接口）、无 `innerHTML` 注入。
- 回测仍由 `research.backtest_report` 计算，缺基准/样本外时显示「未提供/数据不足」，不虚构指标。

### Agent C · 双语、摄影、音乐及写作体验
- Studio 新增「翻译进度」面板（侧栏与工具栏入口）：按 `state.posts` 与浏览器本地 `edward-translation-sync:<slug>` 记录判定 未翻译 / 翻译中 / 已完成 / 原文更新后待同步 / 待核对，支持确认已同步与点击打开文章。
- 修正英文编辑态下「缺译」徽章/提示仍为中文的问题；`studio/i18n.js` 新增 30 个中英键（共 35 条）。
- 摄影元数据（`shot_date/camera/lens/film/caption`，**绝不采集 GPS/位置**）与音乐元数据（`work/artist/album/year/score/audio/notes`，链接白名单校验）接入「摘要与封面」表单；`studio.py` 保存/读取 `album_meta`/`music_meta`；`build.py` 解析 front matter `album:`/`music:`（每项 `键=值` 的缩进列表）并渲染到文章页（`media_meta.py`）。无字段的旧文章输出不变。
- `media_meta.py` 提供 `parse_album_meta/parse_music_meta/album_markup/music_markup/album_front_matter/music_front_matter`。

### Agent D · 工程、性能、安全及测试
- 新增 `tools/check_public_assets.py`：只读扫描 `dist/` 的隐私/安全审计（草稿/私稿/私有文件、原始 CSV、凭据模式、GPS/EXIF、草稿标题、本机路径），退出码 0/1/2；真实 dist 0 error / 0 warn。
- 新增 `tests/test_check_public_assets.py`、`tests/test_v41_build_contract.py`；CI 增加 Pillow、`studio/research.js` 语法检查、公开产物审计（14 步）。
- 检查结论：现有 5 张 JPG 均无 EXIF GPS；全量文本扫描无凭据/本机路径；`requirements.txt` 仍只含 markdown。

### 本轮验证
- Python 编译（含 media_meta/research_store/charts/research/revisions/library/preflight/export_tools/workbench）；13 个 JS `node --check` 通过；`check_i18n` 154 条；`build.py` 116 文件 / 50 页；`check_site` 1622 处引用通过；`check_public_assets` 通过。
- `python -m unittest discover -s tests -t .`：**Ran 747 tests — OK (skipped=1)**。
- Studio 无头 Edge 冒烟：工具栏含「研究工具」「翻译进度」；研究工具弹层打开且五个标签页存在；翻译进度显示 8 篇未翻译；无脚本错误。`/api/manage/research` 的 `list` 返回 200、不存在快照返回中文 400。
- 前台构建产物：中英文首页导航「书房」均指向 `library.html`；首页含阅读中心入口；示例文章含 `#示例` 标签（徽标由 JS 运行时添加）。

### 当时仍存在的限制（V4.1 记录；V4.2 进展见文首）
> 以下是 V4.1 交付时的限制，保留作历史。V4.2 的分工已针对其中多项：图表实时 SVG 预览与 CSV 引号/逗号/BOM/CRLF 解析由 A 负责，摄影/音乐英文标签与翻译同步本地持久化 + 内容哈希由 C 负责；快照库删除/重命名/打包导出、整站 Studio 全量英文化、真实 EPUB 阅读器与 Firefox/Safari 验证不在本轮范围。最终以文首 V4.2 记录与 lead 验证为准。
- 图表工具预览为块文本预览（非 SVG 缩略图）；快照库不提供删除/重命名/打包导出（只增版本语义）。
- 翻译进度依赖浏览器本地记录与文件 mtime，换浏览器/清站点数据会显示「待核对」；未做整站 Studio 全量英文化。
- 摄影/音乐展示标签沿用中文（英文文章页如需英文标签需改 `library.py`/`media_meta.py`）。
- 数据格式与 `charts.py` 一致：不支持单元格内逗号/引号转义；快照首列作行键须唯一。
- 未在真实 EPUB 阅读器、Firefox/Safari 验证；`check_live.py` 仍需部署后手动运行。

## V4.0.3 · 移除数学栏目页的示例函数图像

- 删除 `build.py` 的 `render_sections()` 中为 `math` 栏目页硬编码追加的示例 `~~~plot`（`a*sin(x)` 与 `cos(x)`）。数学栏目页不再渲染「函数图像」演示卡片，也不再加载 `plot.js`。
- 文章正文里的 `~~~plot` 函数图能力保留（`static/plot.js`、Studio 的函数绘图/数学试卷均未改动）。
- 验证：中英文 `/sections/math` 均无 `language-plot` / `function-plot` / `plot.js` / `a*sin`；构建 116 文件 / 50 页 / 1570 处引用通过；549 项单测通过。

## V4.0.2 · 发布确认合并为一层

- 问题：单篇「发布到网站」会先弹「发布前预览」窗口，点「继续发布」后又弹一个确认框，一次操作连续出现两层窗口。
- 修复：`studio/manager.js` 的 `preview()` 中「继续发布」按钮改为直接执行发布（预览窗口本身就是确认层），不再调用 `confirmAction` 叠第二个确认框；批量发布、下架、删除、撤销等仍保留各自原有确认逻辑。
- 验证：`node --check studio/manager.js` 通过；其余对话框（文章管理、写作工具、数据图表、导出、插入模板、公式、数学工具等）经无头浏览器逐个点击确认均只打开一个窗口。

## V4.0.1 · 独立书架页与「市场追踪」页

- **书架独立成页**：新增 `/bookshelf`（中文）与 `/en/bookshelf`；首页不再渲染书架区（保留书房区 `#study` 与文章列表）。主导航「书架」改为指向 `bookshelf.html`。
  - 书架页没有首页文章卡片，因此页面内置一份隐藏目录 `[data-shelf-catalog]`；`static/main.js` 的 `refreshShelf()` 在没有 `.post-card` 时改读它，保证「我的收藏」与续读进度仍正常。
  - 长文页底部的「返回书架」链接由 `../index.html#bookshelf` 改为 `../bookshelf.html`。
- **新增「市场追踪」页**：`/tracking` 与 `/en/tracking`，页面标题「市场追踪 / Market Watch」，导航新增「追踪」入口。内容来自经济与金融（`economics`）栏目：
  - **追踪系列**：所有带 `series` 的经济类文章按系列分组，显示最新数据截止日、篇数、每期标题/日期/`as_of`，并链接到系列汇总页与文章。
  - **研究专题**：读取 `research/topics.json`，显示专题标题、摘要、最新更新与专题页链接。
  - 空状态有中文/英文提示；无新数据时不会报错。
- **sitemap**：加入 bookshelf、tracking、library、topics、works 的中英文地址（共 30 条）。
- **样式**：`static/style.css` 新增 `.tracking-page/.track-card/.track-list` 等与独立页顶部留白；桌面 1360、1024（7 项导航不换行）与手机 390 均检查过；`/tracking` 高亮「追踪」、`/bookshelf` 高亮「书架」。
- **验证**：549 个 unittest 全过；构建 116 文件 / 50 页 / 1572 处站内引用 / 30 条 sitemap；`check_site` 通过；截图确认书架页（《晴空的叹息》7 章节目录）与追踪页（市场观察示例系列 + 专题卡片）排版正常。
- **文章管理核对**：用无头浏览器打开 Studio「文章管理」面板，显示「已核对官网 · 48e8ddc5 · 8 篇公开」，8 篇状态均为「已上线」，无冲突提示；`management.edit_metadata` 对含 `topics/revisions/sources/as_of/series` 的示例文章执行置顶改写后，新字段仍能正确解析。**用户提到「后端文章管理也有一些冲突」但未给出具体提示，本轮未复现；如下一轮仍出现，请提供截图或提示文字。**

## V3.8–V4.0 第二轮 · Studio 接入补齐 + 金融栏目示例文章

在 V3.8–V4.0 第一轮集成基础上补齐了 Studio 侧接入，并新增一篇示例文章（本轮按用户「先补齐，再上线」授权部署）。

- **插入模板新增研究块骨架**：「回测报告」「观点复盘」「数据快照」「K线图」「双轴对比图」「净值与回撤」，点一下即可插入对应的 `~~~backtest` / `~~~review` / `~~~snapshot` / `~~~chart` 块（中英双版）。
- **统一发布前检查接入 Studio**：`POST /api/manage/preflight` 只读接口；「写作工具 → 发布检查」现在会同时调用服务端 `preflight.py`，把缺译、断链、缺图、公式、隐私、as_of 等问题合并进原有检查结果（error 以「【必改】」开头）。
- **导出接入 Studio**：工具行新增「导出」按钮 → 弹层可下载当前已保存文章的 Markdown、可打印 HTML、EPUB3（`POST /api/manage/export`，仅本机下载，不上传）。
- **作品 EPUB 自动生成**：`works.json` 中未指定 `epub` 的作品，构建时用主文章自动生成 `dist/works/<id>.epub`（`export_tools.article_epub`）并在作品页显示下载入口。
- **文章页显示关联专题入口**：有 `topics` 字段的文章在标题下显示专题 chips，链接到 `/topics/<id>.html`。
- **示例文章**：`posts/2027-01-02-market-watch-sample.md`（经济与金融栏目，系列「市场观察示例」，专题 `market-watch`）。全部数据为**合成演示数据**并明确标注不构成投资建议；演示了 `as_of`、来源卡片、公开修订、双轴图、K 线图、成交量图、回测报告（累计 8.50%、年化 9.31%、波动率 3.07%、最大回撤 0.66%、夏普 2.38、基准 3.40%、超额 5.10%、Beta 2.21）、观点复盘、数据快照与专题入口。同时 `research/topics.json` 新增 `market-watch` 专题，`works.json` 新增「市场观察示例集」与既有小说《晴空的叹息》两个作品。
- **测试**：`tests/test_research.py` 的随仓库专题断言更新为「合法且包含 market-watch」；全量 549 项通过；构建 112 文件 / 46 页 / 1420 处引用 / 18 条 sitemap；`preflight` 对示例文章仅 2 条警告（缺英文稿、缺封面）；Studio 已重启（版本 `57b10efe…`），preflight/export 接口冒烟通过。
- **当时仍未完成（均已由 V4.1 补齐，见下方 V4.1 记录；原文保留）**：数据快照独立版本库/差异 UI、双语翻译进度面板、摄影/音乐元数据接入模板（函数与测试已有）、扩展图表的可视化编辑面板（现有模板 + 手写规格可用）。

## V3.8–V4.0（开发分支 `workbench-v3.8-v4.0`）· 研究、出版与私人书房

> **当时状态（历史）：本地开发分支已验证，尚未 push、未部署；该分支随后已合并上线，见下方「V3.8–V4.0 已上线」记录。** 线上与 `main` 仍为 `a9b5395`（V3.7.1）。本分支基于 `a9b5395`，在 4 个 subagent 分工交付后由 lead 统一集成。测试：549 个 unittest 全过、JS 语法全过、113 条双语文案、构建 100 文件 / 36 页、1158 处站内引用通过；隔离副本端到端 20/20。

### 新增模块（均为标准库 + markdown，无新依赖）

| 模块 | 职责 |
|---|---|
| `charts.py` | 扩展图表引擎：line/bar/area/equity/drawdown/volume/candlestick/dual，多序列、双轴、图例、单位/币种/口径；`~~~chart` 由 `build.markdown_to_html` 调用 |
| `research.py` | 专题（`research/topics.json`）、回测报告 `~~~backtest`、观点复盘 `~~~review`、数据快照 `~~~snapshot` |
| `revisions.py` | 文章修订日志解析与渲染（`revisions:` 文件头，`public/private` 控制是否公开） |
| `preflight.py` + `tools/preflight.py` | 统一发布前检查（缺译、断链、缺图、公式、隐私脱敏、草稿状态、as_of/来源/系列等），CLI 可直接运行 |
| `export_tools.py` | 单篇 Markdown 导出、独立可打印 HTML、EPUB3（图片打包/公式源码保留） |
| `library.py` + `static/library.js/css` | 作品主页（`works.json`）、章节提取、书房阅读中心（收藏/摘录/批注/进度，浏览器本地） |
| `tools/check_live.py` | 发布后只读巡检（版本、页面、资源、404、sitemap） |
| `tools/audit_performance.py` | 构建产物体积/gzip/缓存规则审计 |

### 集成到构建的文章/页面

- **文件头新字段**（Studio「摘要与封面」可编辑，旧文章不受影响）：`topics: [专题id]`、`revisions:`（每行 `日期 | 摘要 | public/private`）。保存时 `studio.py` 会保留/序列化这些字段。
- **专题页**：`research/topics.json` 中每个专题生成 `/topics/<id>.html` 与 `/en/topics/<id>.html`，列出核心结论、历史更新、关联文章、数据快照与来源。
- **系列汇总页**：有 `series` 的已发布文章自动生成 `/series/<系列名>.html`（按 `series_order` 排序，显示日期与数据截止）。
- **作品主页**：`works.json` 中的作品生成 `/works/<id>.html`（章节列表、续读钩子、可选 EPUB 下载入口）。
- **书房页**：生成 `/library.html` 与 `/en/library.html`，由 `static/library.js` 读取本机 localStorage（`saved:*`、`notes-position:*`、`marginalia:notes-position:*`、`notes-last`），支持搜索、分类、Markdown/JSON 导出与二次确认清空。
- **文章页**：`~~~chart` 用新引擎（旧格式仍兼容）；`~~~backtest/~~~review/~~~snapshot` 渲染为静态卡片；有公开修订时显示「更新于」与「修订记录」；无这些字段的旧文章输出与之前一致。
- **JSON-LD/元数据**：专题/系列/作品/书房页复用现有 `base_mapping`/canonical/hreflang 生成。

### 明确的使用方法

- 写图表：`~~~chart` 后写 `type: candlestick` 等与数据行（详见 `research/README.md` 与 `charts.py` 顶部说明；`dual` 需 `series:` 与 `right:`）。
- 回测：`~~~backtest` 写 `equity:`（内联或日期行）、可选 `benchmark/rf/periods/fees/slippage/oos/method`；**缺数据时显示「未提供/数据不足」，不会编造指标**。
- 修订：front matter `revisions:` 每行 `2027-02-02 | 修正图表单位 | public`；`private` 不展示。
- 专题：编辑 `research/topics.json`（当前为空 `{"topics": []}`，不要放私稿/持仓）；文章 `topics: [id]`。
- 作品：编辑 `works.json`（当前为空 `{"works": []}`）。
- 发布前检查：`python tools/preflight.py posts/xxx.md`（或 `--json`）；也可 `import preflight; preflight.run(payload, posts=..., base=BASE_DIR)`。
- 导出：`export_tools.markdown_export(post)` / `print_html(post)` / `article_epub(post, base=BASE_DIR)`。
- 发布后巡检：`python tools/check_live.py --base https://edwardjustin.com --sha <40位>`；体积审计：`python tools/audit_performance.py dist`。

### 当时已知边界（本轮未做/未接入；其中多数已由 V4.0 第二轮与 V4.1 补齐，见下方记录）

- **Studio 界面**：`~~~backtest/~~~review/~~~snapshot` 与扩展图表目前通过**手写 Markdown 块**使用，Studio 没有专门的可视化编辑面板；「数据图表」工具仍只生成旧版单序列 line/bar 规格（与新引擎兼容）。`preflight` 尚未接入 Studio 的发布检查按钮（CLI 与模块可用）；`export_tools` 尚未接到界面按钮。
- **数据快照版本管理**：已支持 `~~~snapshot` 元信息与 `revisions:` 修订历史；尚未做独立的原始数据文件版本库/差异对比 UI。原始 CSV 仍只在浏览器内读取，不写入仓库。
- **翻译进度管理**：`preflight` 会检查缺译；尚无独立的双语翻译进度面板。现有 7 篇文章仍全部没有英文稿。
- **摄影/音乐字段**：`library.album_meta_markup`/`music_links_markup` 已提供并通过单测（白名单、隐藏 GPS），但尚未接入文章/栏目模板。
- **作品 EPUB**：作品页只渲染 `epub` 下载入口；不会自动生成 EPUB 文件到站点。
- **发布后只读巡检**未接入 CI（避免 CI 访问生产），部署后手动运行；`check_live` 只接受站点根地址。
- 性能审计显示最大资源仍是 MathJax `tex-svg-full.js`（约 2.17 MB，仅公式页按需加载）；`library.js/css` 已加入指纹与长缓存。
- 线上仍为 `a9b5395`；**push/部署需用户确认后执行**（`git push origin HEAD:refs/heads/main` 或合并到 main 再推）。

## V3.7.1 · 全屏阅读与上传自动压缩

### 全屏

- **站点**：文章页「阅读设置」弹层新增一行「全屏 / 退出全屏」（`data-fullscreen`，仅在浏览器支持 Fullscreen API 时显示）。点击对 `document.documentElement` 请求全屏，按 Esc 或再点一次退出；状态由 `fullscreenchange` 同步。文案键 `reader.fullscreen` / `reader.exitFullscreen`（`static/i18n.js`）。
- **Studio**：顶栏保存状态旁新增全屏图标按钮（`data-studio-fullscreen`），行为同上；浏览器不支持时提示可用 F11。实现位于 `studio/studio.js` 的 `bindEvents`，样式沿用 `.icon-btn`。

### 自动压缩图片

- `workbench.optimize_ex(base, source)`：上传与私稿转出时调用（`studio.py save_upload` 与 `books.py` 转出）。顺序是**先压缩原图，再生成 WebP/AVIF 变体**。
- 规则：最长边超过 2000 px 先等比缩到 2000；JPEG/WebP 质量 82、PNG `optimize=True`；**至少省 5% 且原图 ≥ 8 KB 才替换**。替换前把原始文件备份到本机 Studio 状态目录的 `originals/<文件名>`（已被 gitignore，本机保留）；重新编码会去掉 EXIF/GPS 等元数据。没有被替换的小图保持原样。
- 记录本机 Studio 状态目录的 `variants/<文件名>.json` 增加 `compressed: {before, after, width, height}`；`/api/upload` 返回新增 `compressed` 字段，Studio 上传后的提示会显示「原图 3.1 MB → 759 KB」。
- 只作用于新上传 / 新转出的图片，**不会回头修改 `static/images` 里已有的图片**；Pillow 或 AVIF 编码器不可用时优雅跳过，上传仍成功。
- 新增 `tests/test_image_compress.py`（4 个用例：大图压缩+备份+去 EXIF、小图不动、GIF 跳过、小 JPEG 保留元数据），合计 114 个单测。实测 3000×2000 JPEG 从 3.26 MB 压到 0.78 MB（省 76%）。

## V3.7.0 · 栏目写作字段：数据截止、来源卡片、系列导航、数据图表与跟踪稿

为经济金融、时评、量化与市场跟踪类文章准备的写作能力。**全部是可选字段，旧文章不写这些字段时渲染结果与之前一致。**

### 文件头字段（唯一事实来源，Studio 表单只是编辑器）

```yaml
as_of: 2026-12-31                 # 数据截止日，标题上方显示「数据截至 2026-12-31」
series: "市场周记"                 # 所属系列
series_order: 2                   # 系列内序号，小的在前
sources:                          # 来源清单，每行一条
  - "国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比，月度，未季调"
  - "中证指数 | https://www.csindex.com.cn/ | 2026-12-30"
```

- `sources` 每行四段用 `|` 分隔：**机构 | 链接 | 截止日 | 口径说明**，后两段可省略。链接只接受 `http(s)://`，否则自动降级为文字（不生成坏链接、不阻断构建）。
- 没有 `as_of` 就不显示徽标；没有 `series` 就不显示系列导航；没有 `sources` 就不显示来源卡片。
- `as_of` 也写入 JSON-LD 的 `temporalCoverage`，`sources` 写入 `citation`，`series` 写入 `isPartOf`。

### 系列导航

同 `series` 的非草稿文章按 `(series_order, 日期)` 排序，文章页在封面下显示「系列 · 名称 · 第 N 篇 / 共 M 篇」与上一篇 / 下一篇。草稿不参与计数；只有一篇时不显示。预览里只按当前文章计算（显示 1/1 或空）。

### 数据图表（`~~~chart` 代码块）

正文里写一个 `~~~chart` 围栏，构建时渲染为**内联 SVG**（不加载任何脚本，打印与全文 RSS 都保留）：

```
~~~chart
title: 沪深300 收盘
unit: 点
source: 中证指数有限公司
as_of: 2026-12-31
type: line          # line 或 bar
2026-12-25, 3920.1
2026-12-26, 3941.5
~~~
```

- 开头若干行 `键: 值`（title / unit / source / as_of / type），之后每行 `标签, 数值`（也接受制表符）。
- 至少两行数据；数值非法、类型不是 line/bar 会抛 `BuildError`，构建失败并给出中文原因。
- Studio 的「数据图表」工具可以读本机 CSV（**只在浏览器内处理，不上传、不写入仓库**），选标签列与数值列、图表类型、标题、单位、来源、数据截止、最多数据点，预览条数后把 `~~~chart` 块插入光标处。原始 CSV 留在本机，只有选中的那些数据点进入正文。

### Studio 新增

- 「摘要与封面」面板新增四个字段：**数据截止**（date）、**系列**（文本）、**系列序号**（数字）、**资料来源**（多行文本）。
- 顶部工具行新增「**数据图表**」与「**跟踪稿**」两个按钮。
- 插入模板新增：**经济与金融**、**量化研究**、**市场跟踪**，并把原来的「时评」升级为政策评论结构（时间线 / 政策原文与适用范围 / 各方主张 / 我的判断 / 反方证据 / 待核实问题）。
- **跟踪稿**：以当前打开的文章为上期，创建同系列下一篇草稿——带入系列、`series_order = 最大序号 + 1`、来源清单、栏目与标签；清空 `as_of`、摘要与本期数值；正文为市场跟踪结构（截止时间 / 观察对象 / 上期判断（待复核）/ 本期变化 / 可能原因 / 下一观察点），并在「上期判断（待复核）」里注明上期标题。需要当前文章已保存且填写了系列。
- 发布检查新增：财经/时评缺 `as_of` 的提示、`as_of` 格式、系列序号冲突、来源链接格式、经济金融缺来源的提示。

### 涉及文件

`build.py`（字段解析、`chart_figure`、`as_of_markup`、`series_nav_markup`、`sources_markup`、JSON-LD）、`templates/post.html`（`{{AS_OF}}`/`{{SERIES_NAV}}`/`{{SOURCES_BLOCK}}`）、`static/style.css`（新组件样式）、`studio.py`（`normalize_sources`/`source_lines`、`normalize_payload`/`post_to_dict`/`serialize_post`/`update_post`）、`studio/studio.html`、`studio/studio.js`、`studio/desk.js`、`studio/studio.css`、`tests/test_column_fields.py`（12 个新用例，合计 110）。

## V3.6.2 · 写作台界面收拢

纯本机 Studio 的界面调整，**不改变站点的公开产物**（`build.py` 不会把 `studio/` 打进 `dist`）。

- **顶部工具行不再截断**：`.writing-tools` 由「横向滚动」改为**允许换行**（`flex-wrap:wrap` + `row-gap`），12 个控件在 1440、1200 宽度下全部可见，不再出现最右项被切掉。同时按用途重排为三组，用 `.tools-sep` 竖线分隔：内容工具（函数绘图 / 数学试卷 / 双语·查找替换 / 插入模板 / 提取摘要）→ 查看对照（大纲 / 联动预览 / 发布对比）→ 导出与发布（导出 EPUB / 定时发布 / 写作工具），专注写作仍靠右。
- **大纲下拉收窄**：`clamp(145px,20vw,270px)` → `clamp(120px,15vw,200px)`，单行能容纳更多控件。
- **预览页脚去重**：原本同一组字数在编辑器底部、写作计量条、预览页脚各出现一次，且页脚还显示「共享 style.css」这类工程说明。现隐藏预览页脚的重复字数与主题说明（节点保留，JS 写入不受影响），只留「由 build.py 同源渲染」。
- **文章列表去噪**：无标签文章不再显示「未添加标签」占位（`studio.js` 该分支返回空串，配 `.post-item-tags:empty{display:none}`）。
- 验证：`node --check studio/studio.js` 通过；无头 Edge 在 1440×900 与 1200×860 截图确认控件全可见、列表副标题干净；Studio 直接从磁盘读 `studio/`，**无需重启服务**即生效。

## V3.6.1 · 导航与空栏目呈现

- 首页栏目卡片：计数为 0 的栏目改显示淡破折号 `—`（并带 `is-empty` 类），不再显示「00」。计数大于 0 的仍显示两位数。动机是七个栏目里有五个长期为空，一排「00」会让站点看起来没建完。
- 主导航新增「书房」，指向首页 `#study`；英文页自动显示 `Study`（`languages.py` 的模板翻译表新增 `书房 → Study`）。导航变为 6 项，≤900px 仍收进抽屉，1360 与 1024 宽度下排版正常。
- `/archive`、`/posts` 及英文对应入口的别名跳转由 **302 改为 301**（这是永久别名；文章级旧 slug 重定向本来已是 301）。

## V3.6 · 函数绘图与数学试卷

数学栏目可直接改写函数。Studio「函数绘图」支持选中完整图块重编、平移、缩放、参数 a、键盘左右取值和 PNG。每行一个表达式，最多四条，角度用弧度。曲线由数值采样生成，间断点附近请核对原式。

~~~plot
range: -6 6 -3.5 3.5
a: 1
a*sin(x)
cos(x)
~~~

Studio「数学试卷」可插入按前文题目数编号的模板，也可选中答案标记为解答。当前语言独立导出。试题卷只移除独立成行的 [solution] 与 [/solution] 之间的内容，未标记文字仍会出现，发卷前务必预览。解析卷展开解答。离线 HTML 内嵌公式、函数图和本地图片，打印时选择另存为 PDF。网页多组解答可统一展开或收起，折叠不保密。

## V3.2–3.5 · 写作、阅读与书房

- **写作仪表盘**。侧栏「站点管理」显示最近编辑、排期、缺译、28 天历史快照日历和按文章日期汇总的字数。快照按普通稿保留记录计算，不代表每日新增字数。备份与检查可核对本机和官网版本、最近普通 ZIP 的 CRC、站内链接。
- **私稿室**。按虚拟文件夹、标签、星标整理，支持排序、搜索和独立回收站。只移动本机私稿，公开文章不变。加密备份包含私稿目录中的回收站。明文私稿请妥善保管。
- **双语 · 查找替换**。并排编辑中英文标题、摘要和正文，可联动滚动。普通或正则查找仅处理所选正文，替换为字面文本，预览后确认，可撤销最近一次替换。窗口内未应用的改动不自动写盘。应用后使用普通编辑器自动保存，Ctrl+S 可直接保存。
- **发布对比**。先保存再点「发布对比」，逐行展示 Markdown 与已部署提交的同路径文件差异，最多 800 行。官网未核实时明确标明本机基准。仅对比，不提交。
- **图片**。本机已安装 Pillow 时，上传 JPEG、PNG 及私稿转出新增图片尝试生成不超过原宽的 480、960、1440 像素 WebP 和 AVIF。只保留更小的派生文件。编解码器不可用时原图仍能使用。仅自动提交经本机 Studio 状态目录的 `variants` 记录核对且对应新增原图的派生图。原图仍随稿公开，含定位的照片请先使用脱敏相册。Cloudflare 构建无需 Pillow。
- **旧链接**。redirects.json 是旧 slug 到新 slug 的映射，例 {"old-name":"hello-world"}。只指向已公开文章，禁止覆盖现有地址。构建写入 dist/_redirects，需随源码提交。另提供 /archive、/posts 和英文对应入口。不自动更改文章、迁移评论或猜测改名。
- **读书笔记**。选中文字可保存摘录和批注，阅读菜单能在当前位置加书签。按文章标识与正文语言存在当前浏览器，不上传。清理站点数据会丢失笔记。脚注点击预览，公式点击放大并可复制 TeX。
- **书房**。首页 #study 展示年度文章和读书笔记入口。公开文章添加「近况」「阅读书单」「唱片收藏」或 Now、Books、Records 标签时自动收录。内容仍由作者提供。深色和移动端继承现有主题。

## V3.1 · 404 导航与可分享的归档

- 错误页保留 HTTP 404。首页、归档、栏目、最近文章、RSS、语言切换和资源都从站点根路径解析。回首页和原生搜索无需 JavaScript，搜索结果定位在 #writing。有同站来源且浏览器存在历史时才显示「返回上一页」。
- 归档支持组合筛选并分享链接，例如 /sections?month=2026-11&section=code&q=Python#archive 。切换中英文保留月份、栏目与关键词。正文搜索也会把关键词带到另一语言版本。
- 文章里没有对应引用的脚注仍保留文字，构建时省略悬空的返回链接。原始 Markdown 不变。
- 维护时运行 python -m unittest tests.test_error_routes 和 python tools/check_site.py dist。验收 404 必须请求实际不存在的多层地址，按浏览器地址检查链接、表单和静态资源，单独打开 dist/404.html 不能验证线上路由。

## V3.0 · 分享卡片、双语 SEO、全文 RSS、搜索深链、写作计量、发布体验与自动化测试

> 状态：**本轮已获作者批准推送上线**。基线为 `71268a0`（V2.9）。`static/images/*-w*.avif` 与 `tests/`、`tools/hooks/` 必须随源码提交。

### 阅读与分享
- **每篇文章独立的分享图**：`og:image` / `twitter:image` / JSON-LD `image` 现在取该文封面（变体文件名会换回原始位图），无封面用默认插画。**SVG 封面（`cover-*.svg`）会回退到 `journal-river.jpg`**，因为社交平台不渲染 SVG。改分享图逻辑见 `build.py` 的 `share_cover_url()`。
- **双语 SEO**：文章页与列表页都有 3 条 `<link rel="alternate" hreflang">`（`zh-CN` / `en` / `x-default→中文`）与 `og:locale` / `og:locale:alternate`。
- **结构化数据**：`BlogPosting` 补齐 `datePublished`、`dateModified`、`wordCount`、`mainEntityOfPage`、`author.url`、每篇 `image`。`inLanguage` 跟随**实际正文语言**（英文页缺译回退中文时输出 `zh-CN`），不是页面语言。
- **全文 RSS**：新增 `/feed-full.xml` 与 `/en/feed-full.xml`，条目 `description` 是完整正文 HTML 且图片已绝对化；摘要 feed 保持不变，两者都在 `<head>` 有 link。`_headers` 已给新 feed 配 Content-Type 与 10 分钟缓存。
- **404 页升级**：搜索表单（原生 GET 到 `index.html?q=`）+ 最近 3 篇 + 有文章的栏目入口，中英两版都在，相对链接按所在目录正确解析。
- **搜索可分享**：首页/栏目页的关键词会同步到 `?q=`（`replaceState`，不堆历史），打开带 `?q=` 的链接会自动回填并筛选，清空即移除参数。
- **标题锚点可复制**：悬停标题旁的 `#` 点击复制该节绝对链接（`navigator.clipboard` 失败时静默退回跳转）。
- **AVIF**：`picture` 现在按 `avif → webp → 原图` 三级降级；13 个 AVIF 变体已生成，同尺寸比 WebP 小约 35%。

### 写作台
- **发布检查扩充**（`studio/desk.js`）：除原有服务端检查（本地图/链接/锚点/公式）外，新增 6 类前端规则——图片缺替代文字、中文里夹半角标点、重复 slug、草稿与发布意图冲突（含卡片要素缺失）、超长段落（>400 字）、图片文件名含空格或特殊字符。结果合并去重，末尾固定给「共 N 处需处理」汇总。
- **缺译提示前置**：英文正文为空时，`English` 标签显示「缺译」标记，切到英文标签有提示条。**注意：现有 7 篇文章全部没有英文稿**，所以该标记当前对每篇都会显示，属正确行为。
- **写作计量**：编辑器底部显示当前语言字数与预计阅读时长（口径与 `build.py` 的 `count_words` / `estimate_reading_minutes` 一致）、本次会话增量、今日累计（`localStorage`，按日滚动）。全部本地计算。
- **私稿室全文搜索**：新动作 `search-manuscripts`，按标题与正文子串匹配（大小写不敏感），返回纯文本片段，前端用 `textContent` + `<mark>` 安全高亮。只搜正稿、不搜 `history/` 快照；进程内按 mtime+size 缓存，**索引不落盘**。

### 发布体验
- **发布前影响预览**：单篇发布会先弹预览，列出将提交的文件、会影响的页面 URL、上次发布信息与前置条件，可取消。对应只读接口 `POST /api/manage/impact`。
- **部署状态自动反馈**：推送后前端每 8 秒轮询（上限 120 秒、页面隐藏时暂停），显示「已上线 / 仍在部署 / 超时未确认」与耗时。轮询走本机只读代理 `POST /api/manage/deploy`（浏览器跨域读不到官网，由本机代取版本文件与首页 `data-deploy`）。
- **本地发布日志**：本机 Studio 状态目录的 `publish-log.json` 保留最近 50 条（时间、slug、标题、提交号、结果、文件数、耗时），在「站点管理 → 备份与检查 → 最近发布」展示。日志写失败**不会**影响发布。
- **安全撤销**：`POST /api/manage/revert` 只针对「最近一次发布」且要求工作树完全干净、本地与远端同步，执行 `git revert --no-commit` → 重建本地预览 → 生成本地撤销提交，**绝不自动 push**，之后由「重试推送」决定是否上线。冲突或校验失败会中止并恢复原状（不 reset、不改写历史）。

### 工程
- **单元测试**：`tests/` 共 86 个用例（标准库 `unittest`，无新依赖），覆盖 front matter、`versioned_asset` 的 CRLF/LF 同指纹回归、图片尺寸与响应式标记、封面解析、字数与阅读时长、`publisher.check_main`（临时仓库 + 本地裸远端）、加密备份往返（Windows 限定）、`check_site` 正反例、`languages.ui`。运行：`python -m unittest discover -s tests -t .`（约 20–30 秒）。
- **提交前钩子**：`tools/hooks/pre-commit` 跑 Python 编译、全部 JS `node --check`、文案字典校验。安装方式见 `tools/hooks/README.md`；本机 `node` 不在 PATH 时默认只警告并跳过 JS，可用 `EDWARD_HOOKS_STRICT=1` 强制。
- **CI**：新增单元测试步骤（放在构建之前，逻辑回归先失败可省一次构建），现为 10 步。
- **MathJax**：评估过精简构建 `tex-svg.js`，它缺 `boldsymbol / cancel / color / mhchem / mathtools` 五个包（配错时只会静默进入 `.formula-error`，无控制台报错），只省 7.3% 体积，且当前**没有任何页面用公式**。**决定维持 `tex-svg-full.js`**，理由与证据记录在主交接文档里。

### 新增接口一览（均为 `/api/manage/*`，要求同源 Origin）
`books: search-manuscripts`、`impact`、`deploy`、`publish-log`、`revert`。

### 本轮必须知道的坑
1. **改了 Python 必须重启 Studio**，否则后台仍跑旧代码（本轮已重启，`/api/instance` 的 version 应变为新值）。
2. 新增或替换原图后要重跑 `python tools/make_image_variants.py` 生成 WebP 与 AVIF 并一起提交；否则页面自动退回 JPG。
3. AVIF 需要本机 Pillow 具备 AVIF 支持（`features.check("avif")`），不支持时脚本只跳过 AVIF、不影响 WebP。
4. 撤销功能只在「本地与远端同步且工作树干净」时可用；有未跟踪文件也会被拒绝。
5. `?q=` 目前覆盖文章列表搜索，`sections.html` 的归档/月份筛选仍只存 `history.state`。

## V2.9 · CI、长缓存、图片流水线、双语文案字典与私稿室加密备份

> 状态：**本轮已获作者批准推送上线**。基线为 `fcf28c8`（V2.8），本次提交包含下述全部改动。`static/images/*-w*.webp` 与新目录 `.github/`、`tools/` 必须随源码一起提交，缺少变体时页面会自动退回 JPG。

- **CI**：`.github/workflows/ci.yml`。依次执行 Python 编译、11 个 JS 的 `node --check`、`node tools/check_i18n.js`、`python build.py`、`python tools/check_site.py dist`。目的是让语法或构建错误在进入 main 之前失败，而不是等 Pages 构建失败。**推送后才生效。**
- **长缓存**：`build.py` 按实际指纹文件名动态生成 `_headers`。`style / main / i18n / search` 的指纹文件为一年 `immutable`；`/static/images/*` 一天；`/static/vendor/*` 30 天；`/static/*` 仍一小时。Cloudflare 是后续规则覆盖前者，新增规则时不要把 `/static/*` 放到具体规则后面。`dist/static/` 里仍保留未指纹的 `style.css`、`main.js`、`i18n.js` 供 Studio 预览与旧引用使用。指纹在取哈希前先把 CRLF 归一化成 LF，因此 Windows 本地构建与 Pages 的 LF 检出会得到相同文件名（2027-01-01 实测过不一致：本地 `main.e756…` vs 线上 `main.a26f…`，已修）。
- **图片流水线**：`tools/make_image_variants.py` 是**本机开发工具**，用 Pillow 生成 `<stem>-w480/960/1440.webp`，**不参与构建**，因此 `requirements.txt` 仍只有 markdown，Pages 不需要 Pillow。`build.py` 只用标准库解析图片头取宽高、发现同名变体，输出 `<picture><source type="image/webp" srcset=...><img src=原图 width height>`。已覆盖首页 hero、关于区静物、卡片封面、文章封面、正文图片与摄影相册。新增或替换原图后重跑该脚本并提交新变体；没有变体的图片会自动退回单张 `<img>`。`static/style.css` 的首字下沉规则已补 `:has(> picture)`。
- **双语文案字典**：`static/i18n.js`（90 条，`window.JournalI18n`）与 `studio/i18n.js`（3 条，`window.StudioI18n`）。前台按 `<html lang>` 选语言，后台由调用方显式传 `isEnglish`。`static/main.js` 的 67 处中英三元已全部改写为 `i18n.t("ns.key")`，文案逐字未变（多重集合校验）。**Studio 的 manager/console/desk 目前是中文单语**，没有英文文案可抽，不要误以为漏做。新增文案时两个语言必须同时补齐，`node tools/check_i18n.js` 会拦住只有一种语言的键和不存在的键。
- **私稿室加密备份**：私稿室面板内新增「加密备份 / 恢复加密备份」。加密备份容器（ENBX 格式）= `ENBX1` + 版本 + 算法 + iterations + salt + iv + AES-256-CBC 密文 + HMAC-SHA256 标签；KDF 为 PBKDF2-HMAC-SHA256 20 万次派生 64 字节，认证方式为 encrypt-then-MAC 且先验标签再解密。AES 走 Windows CNG（`bcrypt.dll`），**不用 DPAPI**，所以凭口令可跨机恢复。备份写入 `%LOCALAPPDATA%\EdwardNotes\Backups`；恢复只解压到私稿目录同级的新恢复目录（名称带时间戳），**绝不覆盖现有私稿室**，也不会自动并入私稿列表，需要手动移动。口令至少 12 字符且不可找回，忘记即永久无法恢复。仅 Windows 可用；非 Windows 会给出中文错误。
- **本轮已知边界**：CI 未在 GitHub 上实际运行过；`_headers` 未在 Cloudflare 上验证；加密恢复只做过同机不同目录的往返，未做真实跨机；私稿室当前为空，全部测试用临时目录；灯箱与四季控件只用选择器分析确认 `<picture>` 内的 `img` 仍可命中，未做实体交互回归。

## V2.8 · 私稿室、电子书、启动器与四季

- 「私稿室」是独立、本机明文的双语编辑区，目录为 Windows 用户本地数据目录 `%LOCALAPPDATA%\EdwardNotes\` 下的私稿文件夹（仓库之外，不进入 Git 或构建）。它不进入网站 Git、构建、普通 ZIP 备份、排期或公开列表。请自行安全备份该目录。带标题的私稿停笔约 3 秒自动保存，Ctrl+S 手动保存。历史版本可另存，包含图片的历史会占用额外磁盘空间。
- 既有普通草稿仍在仓库内。私稿室只读列出它们，不自动迁移。「复制到普通草稿」保留私稿，复制双语内容及所引用的导入图片到网站仓库，之后由普通编辑器处理排期、发布和回收。此时副本可被 OneDrive 和 Git 收录，发布前请检查正文、图片元数据与授权。
- 导入可信、未加密的标准 DOCX（最多 8 MB），在私稿室预览 Markdown 后保存。支持常见标题、段落、简单表格、脚注及内嵌 JPEG、PNG、GIF。不会请求外部资源。复杂格式、分页和样式可能丢失，Word 公式仅保留线性文字，须逐一核对。
- 普通编辑器与私稿室都可导出当前语言的 EPUB 3，包含章节导航和可读取的本地 JPEG、PNG、GIF。远程图片、WebP、音频和附件不打包。公式保留源码。下载文件在私稿室之外，请留意隐私。
- 双击启动器会核对 18647 端口服务所属目录和代码指纹。其他目录或旧服务占用时停止并提示。保存所有窗口后，可通过「站点管理 → 备份与检查 → 停止本机后台」关闭，再双击启动器重启。存在等待排期或待推送记录时停止按钮会拒绝操作。
- 首页与栏目页按北京时间自动选季，点击季节按钮轮换春、夏、秋、冬及自动。采用既有插画与本地 SVG 装饰，无新增外部请求。

## V2.7 · 书架与持续交接

- 在主导航点击「书架」进入首页 #bookshelf。非草稿在该语言版预计阅读时间达到 15 分钟，或标签包含「书架」或「Bookshelf」时收录。若要确保两种语言都收录，请使用标签。复用文章封面与原网址，独立的二级标题生成章节链接。
- 文章阅读菜单支持上一章、下一章。书架显示当前浏览器内的收藏及续读进度，缺译时沿用原文阅读位置。未改变文章栏目、网址、评论与 Markdown 源文件。
- 维护者请先读 AGENTS.md。在作者电脑上开发前读取仓库外的主交接文档，结束或中断时同步进度。外部文档不随源码发布。

## V2.4–2.6 · 阅读、作品与维护

- 首页或栏目搜索加载对应语言的全文索引并显示命中片段。文章页的收藏在本浏览器按网址标识保存，中英文共用，同一设备清除浏览器数据会丢失。栏目总览可按月份筛选。页尾 RSS 对应 /feed.xml 和 /en/feed.xml，各含最近 50 篇的摘要与正式链接。
- 「写作工具 → 作品」导入 MP3、PDF、MID、MusicXML，每个文件上限 10 MB。保留自动插入的独立附件行和前后空行，选择音乐栏目后随文章发布。请确认附件可以公开，公开仓库历史会保留旧版本。单篇、批量及定时发布都会提交文章中实际渲染的新增附件，作品馆从公开文章生成。
- 摄影栏目从正文的本地插图生成相册，灯箱支持方向键。仅「插入脱敏相册」通过浏览器转为 JPEG 并移除原文件元数据，最长边 3200 像素。普通插图和原文件未作脱敏。数学支持定义、定理、引理、推论、证明、折叠解答和独立公式编号。引用式 (2) 可写为 [式 (2)](#eq-2)，调整公式顺序后请复核编号。
- 「站点管理 → 评论管理」直接操作正式网站。先在 Windows 用户环境变量设置与 Pages Production 相同的 COMMENTS_ADMIN_TOKEN，重新启动后台。另在 Pages 核对 COMMENTS_IP_SALT。密钥不要写入文件、网址、截图或聊天。首次管理员访问会自动创建独立 comment_notes 表，无须重跑原 schema.sql。评论默认公开，隐藏可恢复，删除不可撤销，每条留言可维护一条作者回复。普通网站读者仅看到公开留言。管理员列表按 200 条分页。
- 后台运行时每天首次检查在本机 Studio 状态目录的 `backups` 子目录写入并校验 ZIP，之后每小时检查是否跨日。含本机文章、图片、作品、历史、回收站与排期等。管理员密钥可用时导出留言和回复，查看 status.txt 确认结果。留言导出不含 IP 哈希和删除凭证，不是 D1 数据库完整快照。备份不自动删除，注意磁盘容量、OneDrive 同步和访问权限。恢复请先解压到独立文件夹核对，避免覆盖当前文件或直接恢复过期排期。
- 「备份与检查」本机构建并核对站内页面和资源路径，不检查外站。访问分析只在本地读取 UTF-8 CSV，表头 path,views 或 路径,浏览量，上限 5 MB。官网没有新增访问追踪。

## V2.1–2.3 · 本机写作与网站阅读

- 有标题后停笔 3 秒自动保存到本机，改网址标识或日期需要手动保存。「写作工具 → 历史版本」可关闭自动保存、逐行对照和恢复为草稿。按原网址标识保留最近 40 份编辑前的内容，恢复保留当前文件日期和网址。改名后应从原标识查找旧历史。请单独备份本机 Studio 状态目录，不要提交。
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

下架和删除保留 Git 历史、图片和评论。原标识重新上线时仍会关联原评论。回收站位于本机 Studio 状态目录的 `trash` 子目录，仅在本地保存，不自动清空，请独立备份。下架后的草稿可能是未跟踪文件，手动提交前请核对范围，避免整目录加入 Git。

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

## 双语与栏目

首页与七个栏目共用模板，languages.py 负责英文界面与个人介绍。中文路径保持不变，英文首页为 /en/。build.py 按语言生成页面，Studio 在同一 Markdown 内保存中英文，单篇发布收集两版新增图片。详细操作和栏目键见 README。下面的原交接记录仅供追溯。

## 本地新版使用说明

1. Windows 双击「启动写作后台.cmd」，保持启动窗口打开。启动器使用独立端口，浏览器会打开 http://127.0.0.1:18647/ 。
2. 选择「写一篇新文章」，或导入可信的 UTF-8 Markdown / TXT 文件（不超过 2 MB）。导入会新建草稿，支持本项目的文章头。外部图片需另行上传。正文区可粘贴截图。底部可在自动换行和行号之间切换。
3. 按 Ctrl+S 保存到 posts。标题上方的下拉框控制该篇文章是否进入网站。选「纳入下次生成」并保存后，点「生成本地网站」和「查看生成的网站」。本地生成不会发布到互联网。
4. 浏览器只保留最近一份未保存的修改，同一浏览器、地址和端口重新打开时可恢复为新草稿。避免多窗口同时编辑。清除浏览器数据会移除暂存，请及时保存。
5. 首页按 / 搜索，可组合正文关键词并按标签筛选，按发布时间或字数排序。卡片和列表偏好保存在当前浏览器。


最后更新：2027-01-02（Asia/Shanghai）

## 原交接记录（以下为首次上线前的历史状态，当前配置以文首为准）

项目已从零完成，位于：

```text
%USERPROFILE%\OneDrive\文档\DeepSeek\Edward's Website\my-blog
```

状态：**代码完成，本地端到端验证通过；尚未实际部署到线上 Cloudflare Pages。**

交付内容：

- 高颜值静态博客前台（原生 HTML / CSS / JS）
- 本地写作后台 Local Studio（文章管理 + 分屏 Markdown 编辑器 + iframe 实时预览）
- 自建评论系统（Cloudflare Pages Functions + D1，无 npm 依赖）
- 5 篇示例文章、5 张手绘 SVG 封面
- 已构建的 `dist/`（5 篇文章，18 个文件）

下一个 AI 请先读本文件，再读 `README.md`。

## 必须保持的技术约束

1. **禁止任何前端框架或 UI 库**：不能引入 React、Vue、Tailwind、Bootstrap、
   jQuery、Alpine、htmx、图标字体等。前台、Studio、评论区都必须是原生
   HTML/CSS/Vanilla JS。
2. Python 端只允许标准库 + `markdown`（见 `requirements.txt`）。
3. 线上评论后端必须是 `functions/` 下的原生 Pages Functions，直接操作
   `env.DB`，不新增 npm 依赖。
4. **预览一致性是核心设计**：Studio 预览必须继续复用
   `build.render_post_page()` 与 `static/style.css`，不要另写一套 Markdown
   渲染器或预览样式。
5. `studio.py` 只能监听 loopback（当前固定 `127.0.0.1`），不能公网部署。

## 架构与数据流

### 1. 静态构建

```text
posts/*.md
  -> build.py: 解析 front matter + markdown 扩展
  -> templates/base.html + index.html / post.html
  -> dist/index.html + dist/posts/*.html
  -> 复制 static/*、生成 404 / robots / _headers / .nojekyll
```

关键点：

- 先写入 `.dist-build/`，再以 `.dist-old/` 做回滚备份，最后原子替换
  `dist/`。Windows 目录被占用时会保留旧版本而不是删掉站点。
- 标题 `title_markup()` 会在中文逗号/冒号处插入 `<wbr>` + `title-part`，
  避免「之间」这类词被拦腰折断。
- 正文图片路径 `images/foo.png` 会自动改写为当前页面深度下的
  `../static/images/foo.png`。
- 默认跳过 `draft: true`；`--include-drafts` 可强制包含。
- `SITE_URL` 目前为空。设置后才会生成标准绝对域名的 `sitemap.xml`，
  并在 `robots.txt` 中写入 Sitemap 行。

### 2. 本地写作后台

```text
studio/studio.html + studio.css + studio.js
  -> studio.py  (http.server, 127.0.0.1:8000)
  -> GET/POST/PUT/DELETE /api/posts
  -> POST /api/preview -> build.render_post_page(..., preview=True)
  -> POST /api/build -> build.build_site()
  -> POST /api/upload -> static/images/
```

Studio 实时预览通过 `iframe.srcdoc` 加载服务端返回的完整文章 HTML，
同一份 `static/style.css` 由 `/static/style.css` 提供，因此视觉与线上
文章页一致。预览带 `data-preview="true"`，会禁用主题持久化和链接跳转。

编辑器特性：

- 文章列表搜索、草稿标记、新建/改名/删除
- 标题自动生成 ASCII slug（中文标题保留日期 slug，可手动改）
- 日期、标签、摘要、封面、草稿状态
- 分屏 / 仅编辑 / 仅预览、桌面 / 手机预览宽度
- 行号、Tab/Shift+Tab、Ctrl/Cmd+S、Ctrl/Cmd+B/I/K
- 工具栏：加粗、斜体、H2、引用、列表、链接、代码块、图片、分隔线
- 图片上传格式：PNG / JPEG / GIF / WebP，最大 8MB
- 构建前如有未保存内容会询问是否保存

### 3. 评论系统

生产：

```text
文章页 comments-section
  -> static/main.js
  -> /api/comments
  -> functions/api/comments.js
  -> env.DB (Cloudflare D1)
```

本地：

```text
同一个 /api/comments 合同
  -> studio.py
  -> .studio-comments.json（已 gitignore，交接时已删除）
```

接口：

- `GET /api/comments?slug=...`
- `POST /api/comments`：`{slug, author, content}`，成功返回
  `{comment, deleteToken}`
- `DELETE /api/comments`：`{id, token}`；或管理员
  `Authorization: Bearer $COMMENTS_ADMIN_TOKEN`

安全设计：

- 用户内容只通过 `textContent` 写入 DOM，避免 XSS
- 删除 token 只返回一次，D1 只保存 SHA-256 哈希
- 同源 Origin 校验、honeypot、名字/内容长度校验
- 同一 IP 哈希 60 秒内最多 3 条
- D1 缺失返回 503 + 可读提示
- `COMMENTS_IP_SALT` 建议设置为随机值

## 关键文件

| 文件 | 职责 |
| --- | --- |
| `build.py` | 站点配置、front matter、Markdown、模板、构建、原子替换 |
| `studio.py` | 本地写作 API、图片上传、构建 API、本地评论模拟、静态托管 |
| `studio/studio.js` | Studio 全栈前端状态、编辑器、预览、保存、构建、删除 |
| `templates/base.html` | 共用骨架、导航、主题启动脚本、页脚 |
| `templates/index.html` | 首页 hero、标签筛选、文章网格 |
| `templates/post.html` | 文章页、目录、上下篇、相关文章、评论区 |
| `static/style.css` | 前台 + 评论区 + Studio iframe 的共享视觉层 |
| `static/main.js` | 主题、阅读进度、代码复制、TOC、搜索筛选、评论 UI |
| `functions/api/comments.js` | Pages Function，直连 D1 |
| `schema.sql` | comments 表、索引、约束 |
| `README.md` | 使用、部署、D1 配置、接口说明 |

## 如何运行

```powershell
cd "%USERPROFILE%\OneDrive\文档\DeepSeek\Edward's Website\my-blog"
python -m pip install -r requirements.txt
python build.py
python studio.py --no-browser
```

打开：

- Studio：http://127.0.0.1:8000/
- 已构建站点：http://127.0.0.1:8000/site/
- 直接看静态文件：在 `dist/` 中启动任意静态服务器

`python studio.py` 默认会自动打开浏览器；`--port` 可改端口。

## 已验证结果（首次上线前历史记录，数字已过时；当前验证见文首 V4.2 与各版本记录）

运行环境：Python 3.13.14、markdown 3.11.5、Edge 159.0.4402.78。

已通过：

1. `python -m py_compile build.py studio.py`
2. Node 语法检查：
   `static/main.js`、`studio/studio.js`、`functions/api/comments.js`
3. 构建：5 篇文章、2,766 字、18 个输出文件、无未替换模板占位符
4. Local Studio API 冒烟测试：文章列表、单篇读取、预览、本地评论
   GET/POST/DELETE、错误 token 拒绝、文章新建/更新/改名/删除、图片上传、
   路径穿越防护、非本地 Host 拒绝、构建 API、临时文件清理
5. Studio 浏览器 UI 集成测试：
   打开最新文章 -> 初始预览 -> 新建文章 -> 自动 slug
   `ui-integration-test` -> 编辑正文 -> 实时预览更新 -> 保存成功 ->
   文件名更新 -> 视图切换 -> 深色模式切换
6. 前台 UI 集成测试：
   标签筛选（CSS）、搜索（python）、深色模式、评论表单发表、
   删除凭证本地保存、评论删除、本地模式提示
7. Pages Function 独立测试：用 Node 内置 SQLite 模拟 D1，覆盖
   503、空列表、创建、列表、跨站拒绝、honeypot、空作者拒绝、
   错误删除凭证、正确删除、管理员删除、IP 限流、schema 建表
8. 无界面 Edge 实际渲染检查：亮色首页、暗色首页、文章页、评论区、
   Local Studio 分屏界面

临时测试脚本、截图、测试文章、测试留言均已删除，项目目录只保留
源码、示例内容、构建产物和文档。

## 尚未验证 / 需要用户完成（首次上线前历史记录：部署与 D1 早已完成，当前状态见文首）

**没有实际登录 Cloudflare 部署，也没有创建线上 D1 数据库。**

下一 AI 若要上线，需要用户提供/完成：

1. Cloudflare Pages 项目（建议 Git 集成）。
2. 构建命令：

   ```bash
   python -m pip install -r requirements.txt && python build.py
   ```

   输出目录：`dist`。
3. 创建 D1 并执行 `schema.sql`：

   ```bash
   npx wrangler d1 create edward-notes-comments
   npx wrangler d1 execute edward-notes-comments --remote --file=./schema.sql
   ```

4. 在 Pages 的 Production 与 Preview 环境中绑定 D1：

   - variable name: `DB`
   - database: `edward-notes-comments`

5. 可选环境变量：

   - `COMMENTS_IP_SALT`：随机长字符串
   - `COMMENTS_ADMIN_TOKEN`：管理员删除密钥，**不要**放进前端
   - `PYTHON_VERSION=3.12`（或 Cloudflare 当前支持的 Python 3.x）

6. 部署后设置 `build.py` 的 `SITE_URL` 为正式域名，重新构建。

## 已知限制 / 可选后续（首次上线前历史记录，多项已不适用）

- 编辑器关闭软换行（为了行号对齐）；超长段落需要横向滚动。若改成软换行，
  必须同步处理行号，当前是最简单可靠方案。
- 没有自动保存/崩溃恢复，仅有未保存离开提示。
- 评论没有回复、分页或审核后台；管理员删除只能调用 API。
- 评论绑定 `post_slug`。文章改 slug 后，旧 slug 的评论不会迁移。
- 本地评论数据 `.studio-comments.json` 被忽略，不进入部署。
- `dist/` 已构建但被 `.gitignore` 忽略；交接 ZIP 中已附带当前构建结果。
- 本机没有可用的 Node/Playwright 依赖；UI 验证使用无界面 Edge + CDP，
  相关临时脚本已删除。

## 建议的下一轮动作（首次上线前历史建议，已不适用）

1. 先跑 `python build.py` 和 `python studio.py --no-browser`，确认环境。
2. 如果继续改 UI/功能，遵守技术约束，改完必须至少重新构建，并检查：
   - 首页 5 张卡片
   - 文章页评论区
   - Studio 保存新文章 + 预览
3. 得到用户 Cloudflare 授权后，按上面的 D1/Pages 步骤上线。
4. 上线后第一件事：在正式域名发一条测试留言，刷新并删除，确认
   Functions、D1、环境变量、CORS/Origin 全部正常。

## 交接判断（首次上线前历史判断，已不适用）

核心需求已实现并验证。剩余工作主要是**实际部署与线上 D1 联调**，不是代码
开发。若接手者只看到代码而没有 Cloudflare 权限，应先完成本地复核，然后
把部署清单交给用户，不要擅自修改架构或引入依赖。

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

## V4.4.1 本地验收补记

### 本机开发注意事项

- 历史验收脚本不再默认读取作者作品。只有本轮明确授权后，才可通过 EDWARD_GLADE_TEST_FILE 指定源件。合成测试不可复制生产私有状态。不要以测试副本覆盖主工作树。
- Excel 仅处理首张工作表，最多 200 行数据、100 列，拒绝公式和错误单元格。引用写入文章资料来源，图表仍使用原渲染器。历史研究关联由作者选择，不推断上期判断。
- 作品发布采用本地登记快照和文件摘要，单次只接受一件作品的登记差异。原稿关联提示保留在创建手记的浏览器，确认本地发布后才写作品资料。更改文章地址后需要重新选择关联，旧地址不会自动迁移。真实 GitHub、CI、Pages 及跨设备状态未验收。
- 版本标题检查更新至 V4.4.1，回滚模拟器同步作品编辑资料。历史版本的能力和上线记录见下文。

全量发现 1416 项，17 项因外部文档、符号链接权限或未授权真实素材跳过。运行期间修复的旧标题匹配和回滚模拟器在独立进程复验。未向生产远端写入。
