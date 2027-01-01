# 本地提交前钩子（pre-commit）

`tools/hooks/pre-commit` 是一个 Git Bash 可运行的提交前钩子，把 CI 里**最快**的
三步提前到本地：

1. Python 语法编译（`git ls-files` 找到的 `*.py`，含未跟踪的新文件）；
2. 所有 `*.js` 的 `node --check`；
3. `node tools/check_i18n.js` 双语文案完整性。

刻意**不**包含：

* `python build.py`——会重写仓库里的 `dist/`，不该在提交钩子里做；
* 全量单元测试——太慢（本机约 24 秒），留给 CI。需要时见下文「加严」。

检查失败会以非 0 退出码阻止提交，并打印具体文件。

## 安装（Git Bash）

在仓库根目录执行：

```bash
cp tools/hooks/pre-commit .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
```

验证：

```bash
.git/hooks/pre-commit
```

## 安装（Windows PowerShell）

```powershell
Copy-Item tools\hooks\pre-commit .git\hooks\pre-commit -Force
```

Windows 的 NTFS 没有可执行位，Git for Windows 会用自带的 `sh` 直接执行
`.git/hooks` 里的脚本，所以不需要额外 `chmod`。只有一点必须注意：脚本本身
用的是 `#!/usr/bin/env bash`，请不要把它改成 `.bat`/`.cmd`。

## Windows 注意事项

* **node 可能不在 Git Bash 的 PATH 里**（例如用 fnm 管理的 Node）。这时钩子
  会打印提示并跳过 JS 检查，Python 部分照常执行。想强制检查，用绝对路径指定：

  ```bash
  export NODE="$(cygpath -u 'C:\Users\<你>\AppData\Roaming\fnm\node-versions\v24.24.0\installation\node.exe')"
  ```

  也可以把它写进 `~/.bashrc`，或安装钩子时直接：
  ```bash
  NODE="$(cygpath -u 'C:\...\node.exe')" .git/hooks/pre-commit
  ```
* 设置了 `git config core.hooksPath` 时，`.git/hooks` 里的脚本不会生效；把
  `pre-commit` 复制到该配置指向的目录即可。
* 钩子不会联网、不会写 `dist/`；Python 字节码缓存在 `$TMPDIR` 下的临时目录，
  退出时删除，不会在仓库里留 `__pycache__`。
* 环境变量 `EDWARD_HOOKS_STRICT=1` 可把「找不到 node」从跳过改成失败（CI 或
  强制环境用）。

## 加严（可选）

本地也想在提交前跑全量单元测试：

```bash
STRICT_TESTS=1 .git/hooks/pre-commit
```

或把 `tools/hooks/pre-commit` 末尾 `STRICT_TESTS` 那段判断取消注释/改成无条件
执行（注意：全量测试在本机约 24 秒，其中 Git 相关用例占大头）。

## 临时跳过与卸载

```bash
git commit --no-verify -m "..."     # 单次跳过
rm .git/hooks/pre-commit            # 卸载
```

## 与 CI 的关系

钩子是 CI 的**子集**，不是替代品：CI 还会安装依赖、运行
`python -m unittest discover -s tests -t . -v`、构建站点并校验产物。钩子只负责
让明显坏掉的语法和文案不进历史。
