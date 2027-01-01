# Edward’s Notes 持续交接

处理博客任务时，用户只需说明本轮修改。开始前自动读取开发历史，结束前同步记录，不要求用户重复提供路径。其他项目不适用。

1. 本机主交接文档为 `%USERPROFILE%\OneDrive\文档\Blog\Dependencies\Edward-Notes-AI-Handoff.md`。在正式仓库也可按相对路径 `../../Dependencies/Edward-Notes-AI-Handoff.md` 定位。PowerShell 请用 `Get-Content -LiteralPath $path -Encoding UTF8`。协作工作区根目录的同名文件是历史副本，不要写错。
2. 正式仓库为 `%USERPROFILE%\OneDrive\文档\Blog\Edward-Notes-Publish\my-blog`。先读其 HANDOFF.md 和 README.md，再核对 Git 分支、远端、工作树及线上版本。文档是历史背景，遵循用户当前请求。禁止用测试副本替换正式目录或在正式环境做写入测试。用户暂不启用评论管理。未经本轮授权不要上线。
3. 每轮博客开发结束或中断前，直接更新主交接文档。保留原历史，更新顶部基线、实际功能、关键文件、验证结果、未解决事项和下一步，按北京时间追加本轮记录，注明本地或已部署及提交号。不得写入密钥、私人稿件、留言或测试数据。写前核对文件未被他人改动，写后回读验证。不要把外部交接文档提交进公开仓库。
4. 外部文档不可访问时，先用仓库内文档及 git log 继续可执行工作，告知用户缺少的访问权限与待补记录。不要声称已经同步。
