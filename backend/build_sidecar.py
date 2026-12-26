"""使用 PyInstaller 将 FastAPI Sidecar 编译为单文件可执行程序。

输出位置：src-tauri/binaries/spellchecker-backend-<target-triple>[.exe]
排除 torch / transformers / onnx / pytest / pillow，控制产物体积精简（不含 .onnx 模型权重）。
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
OUT_DIR = PROJECT_ROOT / "src-tauri" / "binaries"


def detect_target_triple() -> str:
    machine = platform.machine().lower()
    if sys.platform == "win32":
        return "x86_64-pc-windows-msvc"
    if sys.platform == "darwin":
        return "aarch64-apple-darwin" if machine in ("arm64", "aarch64") else "x86_64-apple-darwin"
    return "x86_64-unknown-linux-gnu"


def main() -> int:
    triple = detect_target_triple()
    ext = ".exe" if sys.platform == "win32" else ""
    bin_name = f"spellchecker-backend-{triple}"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dist_dir = BACKEND_DIR / "dist"
    build_dir = BACKEND_DIR / "build"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        bin_name,
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir),
        "--specpath",
        str(BACKEND_DIR),
        "--paths",
        str(BACKEND_DIR),
        # 必须打包的离线数据与二进制
        "--collect-data",
        "opencc",
        "--collect-data",
        "docx",
        "--collect-binaries",
        "onnxruntime",
        "--add-data",
        f"{BACKEND_DIR / 'app' / 'converter' / 'builtin_convert_rules.json'}{';' if sys.platform == 'win32' else ':'}app/converter",
        "--add-data",
        f"{BACKEND_DIR / 'app' / 'engine' / 'data' / 'builtin_idioms.txt'}{';' if sys.platform == 'win32' else ':'}app/engine/data",
        # 显式隐式导入
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "onnxruntime.capi._pybind_state",
        "--hidden-import",
        "sqlite3",
        # 严格排除训练/导出/测试重型依赖，控制体积
        "--exclude-module",
        "torch",
        "--exclude-module",
        "transformers",
        "--exclude-module",
        "onnx",
        "--exclude-module",
        "sympy",
        "--exclude-module",
        "networkx",
        "--exclude-module",
        "PIL",
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "matplotlib",
        "--exclude-module",
        "scipy",
        "--exclude-module",
        "tkinter",
        str(BACKEND_DIR / "sidecar_entry.py"),
    ]
    if sys.platform == "win32":
        cmd.append("--noconsole")

    print("正在执行 Sidecar 打包:", " ".join(cmd[:10]), "...")
    proc = subprocess.run(cmd, cwd=str(BACKEND_DIR))
    if proc.returncode != 0:
        return proc.returncode

    built = dist_dir / f"{bin_name}{ext}"
    if not built.is_file():
        print(f"未找到打包产物: {built}", file=sys.stderr)
        return 1

    target = OUT_DIR / f"{bin_name}{ext}"
    shutil.copy2(built, target)
    size_mb = target.stat().st_size / 1024 / 1024
    print(f"[打包完成] {target} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
