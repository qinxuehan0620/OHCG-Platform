"""命令行入口：启动工作台或查看运行环境信息。"""

from __future__ import annotations

import argparse
import os
import platform
import sys
import threading
import webbrowser
from pathlib import Path

from . import __version__
from .constants import SDK_VERSION

ROOT = Path(__file__).resolve().parent.parent


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m ohcg",
        description="OHCG —— 面向航天地面终端的 OpenHarmony 服务卡片生成与调优平台（秦雪涵工作线原型）",
    )
    parser.add_argument("--version", action="version", version=f"OHCG {__version__}")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="启动 Web 原型（默认命令）")
    serve.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机 127.0.0.1）")
    serve.add_argument("--port", type=int, default=5000, help="端口（默认 5000）")
    serve.add_argument("--data-dir", default=None, help="运行时数据目录（默认项目 data/）")
    serve.add_argument("--draft", action="store_true", help="以草稿态启动，不自动预热调优报告")
    serve.add_argument("--debug", action="store_true", help="使用 Flask 调试服务器（仅开发）")
    serve.add_argument("--open", action="store_true", help="启动后打开默认浏览器")

    sub.add_parser("info", help="打印 Python 与项目环境信息")
    return parser


def _cmd_serve(args: argparse.Namespace) -> int:
    # 延迟导入，使 info 命令无需加载 Flask 即可运行。
    from .web import create_app

    data_dir = args.data_dir or os.environ.get("OHCG_DATA_DIR") or str(ROOT / "data")
    app = create_app(data_dir=data_dir, auto_bootstrap=not args.draft)
    url_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{url_host}:{args.port}"
    print("=" * 68)
    print("  OHCG 调优与验证工作台 · 秦雪涵工作线 Python 参考实现")
    print(f"  Python {platform.python_version()} · SDK {SDK_VERSION} · OHCG {__version__}")
    print(f"  本地访问：{url}")
    print(f"  数据目录：{Path(data_dir).resolve()}")
    print("  按 Ctrl+C 停止服务")
    print("=" * 68)
    if args.open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    if args.debug:
        app.run(host=args.host, port=args.port, debug=True, use_reloader=False)
    else:
        try:
            from waitress import serve
        except ImportError:
            print("未安装 waitress，回退到 Flask 开发服务器。请执行 pip install -r requirements.txt")
            app.run(host=args.host, port=args.port, debug=False, use_reloader=False)
        else:
            serve(app, host=args.host, port=args.port, threads=8, ident="OHCG")
    return 0


def _cmd_info() -> int:
    print(f"OHCG            : {__version__}")
    print(f"Python          : {platform.python_version()} ({platform.python_implementation()})")
    print(f"Executable      : {sys.executable}")
    print(f"Target SDK      : {SDK_VERSION}")
    print(f"Project root    : {ROOT}")
    print(f"Data directory  : {Path(os.environ.get('OHCG_DATA_DIR') or ROOT / 'data').resolve()}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    raw = list(sys.argv[1:] if argv is None else argv)
    # 默认命令为 serve：允许 `python run.py --port 5000` 直接启动。
    # 顶层仅保留 --help/--version，且 `info` 必须显式给出。
    if not raw or raw[0] not in ("serve", "info", "-h", "--help", "--version"):
        raw = ["serve", *raw]
    args = parser.parse_args(raw)
    if args.command == "serve":
        return _cmd_serve(args)
    if args.command == "info":
        return _cmd_info()
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
