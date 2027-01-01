"""Edward's Notes 单元测试包。

约定：
* 只用标准库 ``unittest``，不引入 pytest / npm 等新依赖；
* 一律在 ``$env:TEMP`` 下造临时目录，用例结束自清理；
* 绝不调用 ``build.build_site()``，不写 ``dist/``、``posts/``、``.studio-state/``，
  不访问网络与真实私稿目录 ``%LOCALAPPDATA%\\EdwardNotes\\Manuscripts``。

运行方式（仓库根目录）：

    python -m unittest discover -s tests -t . -v
"""

import sys

# Windows 控制台的默认编码常常是 cp1252/cp936，含中文的失败信息在打印时
# 会抛 UnicodeEncodeError，把真正的断言信息吞掉。这里只放宽输出编码，
# 不改动任何测试逻辑。
for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if _reconfigure is not None:
        try:
            _reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass
