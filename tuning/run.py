"""VS Code 启动入口：``python run.py``。

等价于 ``python -m ohcg serve``。默认只监听 127.0.0.1，不向局域网/公网暴露。
"""

from __future__ import annotations

from ohcg.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
