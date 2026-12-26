"""PyInstaller 打包用 Sidecar 独立入口（仅监听 127.0.0.1 随机端口）。"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# 确保 Frozen/源码模式下均能导入 app.*
if getattr(sys, "frozen", False):
    base_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    if str(base_dir) not in sys.path:
        sys.path.insert(0, str(base_dir))
else:
    backend_dir = Path(__file__).resolve().parent
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))

import uvicorn  # noqa: E402

from app.main import create_app  # noqa: E402


def _ensure_safe_stdio() -> None:
    """PyInstaller --noconsole 在无管道时 sys.stdout/stderr 为 None，提前重定向防止 uvicorn 崩溃。"""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def main() -> int:
    _ensure_safe_stdio()
    parser = argparse.ArgumentParser(description="SpellCheckerApp Local Sidecar")
    parser.add_argument("--host", default="127.0.0.1", help="仅允许绑定回环地址 127.0.0.1")
    parser.add_argument("--port", type=int, default=18765, help="监听端口")
    args = parser.parse_args()

    # 安全红线：严禁监听 0.0.0.0
    host = "127.0.0.1"
    if args.host != "127.0.0.1":
        print("[安全拦截] 强制改回绑定 127.0.0.1", file=sys.stderr)

    token = os.environ.get("LOCAL_SESSION_TOKEN", "")
    app = create_app(session_token=token, auto_load_model=True)
    uvicorn.run(app, host=host, port=args.port, log_config=None, access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
