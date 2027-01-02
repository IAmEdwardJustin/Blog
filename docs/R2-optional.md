# 交互作品与 R2 可选存储说明（V4.3）

> 适用范围：`interactive.py` 导入、预检、发布与回滚。本文只说明现状与可选设计，
> **不启用 R2、不实现上传、不产生费用、不联网**。

## 1. 默认：只用本地 `static/interactive/<id>/`

交互作品导入后先进入本地私有工作区：

```
<base>/.studio-state/creation/interactive/<id>/
  work/                 # 已处理的可预览站点（入口 HTML + 拆分出的资源）
  work.json             # 私有作品记录（不含源文件名/哈希）
  manifest.json         # 源文件名、源字节哈希、原始条目哈希、拆分记录、告警（仅本地）
  releases/v<N>/        # 每次发布所选公开资源的快照
  releases/v<N>.json    # 版本元数据（entry/files/sha256/published_at…）
  current.json          # 当前公开的 release 指针
```

只有显式调用 `publish(..., confirm=True, public_assets=[...])`（或 `rollback`）时，
才会把**所选资源**复制到公开目录 `static/interactive/<id>/`；`remove_public` 只删除
这个公开目录，state 与全部 release 历史保留。`import_source` 不写 `static/`、
`works.json`、`state/works/`；本模块也不执行 Git 提交/推送或任何远程请求。

`preflight` 的 `sandbox.csp` 固定为契约 CSP（`'self'` + `data:` + `blob:`，
`form-action 'none'`），`iframe` 固定为 `sandbox="allow-scripts"`。公开页面因此只从本站
`/static/interactive/<id>/` 加载自己的资源，不依赖任何外部 CDN/字体/追踪。

### 1.1 form shim（`form-action 'none'` 下保留表单交互）

`form-action 'none'`（以及 sandbox 无 `allow-same-origin` 时 opaque origin 对
`'self'` 不匹配）会让原生 `<button type="submit">` 点击与 `form.requestSubmit()`
**不触发** `submit` 事件；实测真实 Glade 的「循环播放」按钮依赖
`$('rangeForm').onsubmit`，原生点击会失效。因此 `interactive.py` 在每个 HTML 的
head 最前、原始脚本之前注入一小段 `FORM_SHIM_JS`（`window.__edwardFormShim`）：

- 捕获 `button[type=submit]` / `input[type=submit]` 的 `click`（capture），
  `preventDefault()` 后向所属 form 派发可取消的合成
  `SubmitEvent('submit', {bubbles:true, cancelable:true, submitter})`（旧浏览器回退
  `Event` + `submitter` 属性）；**不真正导航**，CSP 保持 `form-action 'none'`；
- 覆盖 `HTMLFormElement.prototype.requestSubmit` 为派发同一合成 submit 事件；
- 仍先跑原生约束校验（`checkValidity`/`reportValidity`，`formnovalidate` 可跳过）；
- `method="dialog"` 表单若 submit 未被 `preventDefault()`，按原生语义关闭所属 dialog。

因此 `onsubmit`/`addEventListener('submit')` 的原交互（Glade 的 repeat=[1,4]、循环
回绕）在沙箱里继续工作；不执行表单导航，也不放宽 CSP。该 shim 与 resolver 一样是
内联脚本，受 CSP `script-src 'unsafe-inline'` 允许。

未覆盖：在输入框按 Enter 触发的隐式提交、直接调用 `form.submit()`（原生提交仍被
`form-action 'none'` 拦截，且不会触发 `submit` 事件）。作品若依赖这些方式，请改为
提交按钮点击或 `form.requestSubmit()`；其余原生校验（required/min/max）仍由 shim
先行调用 `checkValidity()`/`reportValidity()` 保留。

## 2. Cloudflare Pages 限制与本仓库的 25 MiB 硬上限

- **单文件 25 MiB**（`25 * 1024 * 1024 = 26,214,400` 字节）：这是 Cloudflare Pages
  的静态单文件上限。本仓库在 `creation_common.MAX_PUBLIC_FILE_BYTES` 定义同一数值；
  `interactive.preflight` 的 `pages_limit`、`sandbox` 报告与 `publish` 的校验都使用它。
- 超过 25 MiB 的文件：
  - `import_source` 仍可导入（导入上限见 `creation_common.MAX_IMPORT_BYTES`，单文件
    160 MiB；ZIP 另有条目数/总解压体积/压缩比等限制），因为导入只写私有 state；
  - `preflight` 对 `work/` 中**任意**超过 25 MiB 的文件报 `error`（`file-too-large`），
    `ok=false`；
  - `publish` 即使绕过预检也会再次校验所选文件，超限直接拒绝（`file-too-large`，
    不复制、不生成 release），**不会自动上传到 R2**，也不会自动压缩或重编码。
- **总量**：Cloudflare Pages 的单文件限制之外，本模块还设了本地安全阀
  `interactive.MAX_TOTAL_PUBLIC_BYTES = 200 MiB`（所选公开资源总量）。它只是本地
  保护，不是 Cloudflare 的计费/配额；超出报 `total-too-large`。
- **文件数量**：Cloudflare Pages 每个部署的静态文件数有上限（官方文档为 20,000 个，
  请以 Cloudflare 当前文档为准）。本模块 ZIP 导入上限为
  `MAX_ARCHIVE_FILES = 4000`，低于该值；未在真实部署中验证文件数上限。

> 以上 Cloudflare 数值来自公开文档的常见值，本次改动未联网复核；真实部署以
> Cloudflare 控制台/官方文档为准。

## 3. 超过 25 MiB 时的处理流程

1. **优先拆分**：单 HTML 里的超大内嵌资源会在导入时被自动拆出：
   - `data:<mime>;base64,<...>`（HTML/CSS/JS/JSON，base64 长度 ≥
     `BASE64_SPLIT_THRESHOLD = 64 KiB`）→ `assets/embedded/asset-NN.<ext>`；
   - JS/JSON 字符串中的裸 base64（按魔数识别 mp3/wav/ogg/flac/png/jpg/gif/webp/svg/pdf
     等）→ 同样拆出并替换为相对路径；
   - `'data:<mime>;base64,'+expr` → `__edwardResolveData(expr, 'data:<mime>;base64,')`
     （head 注入 resolver，保留未拆分时的原始行为）。
   拆分后入口 HTML 与每个资源分别受 25 MiB 限制。例如真实 Glade 源文件约
   36.3 MB（单 HTML），拆分后入口约 7.0 MB、最大单个音频约 19.1 MB，全部低于
   25 MiB（真实文件不进入仓库，仅作本地验收；见 QA/lead 记录）。
2. **仍超限时**：`preflight` 会报 `file-too-large`，UI 应展示问题并阻止发布。作者可：
   - 压缩/切片音频或视频（本模块不做转码、不重编码、不改音乐内容）；
   - 减少内嵌大图/大音频，或改为多个较小资源；
   - 在作品外单独托管大文件（见下一节的 R2 可选设计；当前**未实现**）。
3. 任何情况下都不会“静默截断/重编码/自动上传”；无法安全拆分的超大 base64 会原样
   保留并记录 `warning`（`embedded-base64-kept` / `embedded-mime-kept`），若因此
   导致入口超过 25 MiB，预检会以 `file-too-large` 明确阻断。

## 4. R2 可选接口设计（仅说明，不实现、不默认启用）

目标：给确实需要 >25 MiB 单文件的音频/视频/大资源留一个**显式选择**的远程存储
方案，同时保持默认完全本地、零费用、零联网。

- 配置（仅说明，当前无任何代码读取后上传）：
  - `R2_PUBLIC_BASE`：R2 公共访问域名（例如 `https://media.example.com`），用于把
    资源键拼成公开 URL；**当前只在 `interactive.storage_backend()` 里读取并回显**，
    不参与发布、不改写作品、不发请求。
  - 凭据（S3 API token / Cloudflare API token）只应放在部署环境/本地 `.env` 等
    仓库外位置；不得写入 `works.json`、state、公开产物或 Git。
- `interactive.storage_backend()`（stub）当前返回：

  ```python
  {
      "backend": "local",
      "local_only": True,
      "r2_enabled": False,
      "upload_supported": False,
      "r2_public_base": "<env R2_PUBLIC_BASE 或空>",
      "r2_public_base_configured": bool,
      "note": "默认仅本地 static/interactive/<id>/；R2 上传未实现，不会自动上传，也不会产生费用。",
  }
  ```

- 未来若启用，建议的边界（尚未实现，仅设计）：
  1. **显式 opt-in**：每个作品/资源单独选择“本地公开”或“R2 公开”，默认本地；
     未显式选择时 `publish` 行为与现在完全一致。
  2. **独立上传步骤**：先上传到 R2 并校验 ETag/SHA-256，再在 `publish` 的
     `public_assets` 中记录该资源为 R2 URL；`publish` 仍只写本地 `static/` 与
     release 元数据，失败可回滚。
  3. **预检区分**：本地资源仍受 25 MiB 硬限制；标记为 R2 的资源不复制到
     `static/`，但需校验远程可达性/内容哈希（需要联网，默认关闭）。
  4. **CSP 影响（关键）**：当前契约 CSP 的 `media-src`/`img-src`/`font-src` 只有
     `'self' data: blob:`，**会阻止 R2 公共域名**。启用 R2 必须显式扩展 CSP
     （例如把 `R2_PUBLIC_BASE` 的源加入 `media-src`/`img-src`），这属于安全策略
     变更，需要单独评审与更新契约；默认不启用，故本次不修改 CSP。
  5. **费用**：R2 可能产生存储/操作/出口费用（即使有免费额度）。任何上传都必须由
     用户显式开启并自行承担；本模块不自动上传、不后台重试、不产生费用。
- 当前 `interactive.py` 中**不存在**任何 R2 上传、网络请求或凭据读取代码；
  `R2_PUBLIC_BASE` 只影响 `storage_backend()` 的展示字段。

## 5. 未验证项 / 已知限制

- 未在真实 Cloudflare Pages 部署中验证：25 MiB 边界、20,000 文件数、构建产物大小、
  以及 `entry_url`（`/static/interactive/<id>/<entry>`）在正式站点上的实际可访问性；
  真实 Glade 的线上播放、Range 请求、移动端表现由 QA/lead 在本地与部署后验收。
- 未验证 R2：未实现上传、未验证 CORS/Range/缓存/自定义域名、未验证与 CSP 的配合；
  也没有任何费用估算或计费测试。
- 拆分只处理 `data:<mime>;base64,` 与 JS/JSON 字符串里整段裸 base64；以下情况
  原样保留并告警/不处理：分段拼接的 base64、URL-safe base64（`-_`）、
  `data:;base64,`（无 MIME）、`text/html` 的 data URI（拆出会成为独立可导航页面，
  故不拆）、位于 XML/SVG/文本文件里的 base64。
- 预检对外链的 JS 检测基于静态模式（`fetch(...)`、`XMLHttpRequest.open`、
  `new WebSocket`、`sendBeacon`、`new Audio/Image/Worker`、`.src=` 等字面量 URL）；
  变量拼接/运行时生成的绝对 URL 无法静态识别，但沙箱 CSP 的 `connect-src 'none'`
  仍会在运行时阻止。
- `preflight` 对以 `/` 开头的站内绝对路径只报 `warn`（作品发布在
  `/static/interactive/<id>/` 子路径下，建议相对路径），不当作外链；对 `file:`、
  盘符、`..` 越界引用报 `error`。
- 本地总量上限 `MAX_TOTAL_PUBLIC_BYTES = 200 MiB` 与 `MAX_EMBEDDED_ASSETS = 600`
  是本地保护值，不属于 Cloudflare 配额；可按需在 `interactive.py` 调整。
- 单文件导入只接受 UTF-8 HTML；ZIP 中的 HTML/CSS/JS/JSON 需为 UTF-8，其他二进制
  资源原样保留。
- ZIP 白名单很严格：`LICENSE`、`.DS_Store`、`__MACOSX/` 等无扩展名或非白名单条目
  会被拒绝（错误信息会列出文件名）；打包前请清理。
