#!/usr/bin/env python3
"""Single-process portable launcher for Vocal Score Studio (拾音).

Starts FastAPI + built web UI + in-process thread worker (SQLite + Demucs/GAME/Whisper)
without requiring Docker, PostgreSQL, Redis, or Nginx.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path


def _detect_root(explicit_root: str | None) -> Path:
    if explicit_root:
        return Path(explicit_root).resolve()
    here = Path(__file__).resolve()
    # Inside portable bundle: <root>/app/scripts/launch-portable.py
    if here.parent.name == "scripts" and here.parent.parent.name == "app":
        candidate = here.parent.parent.parent
        if (candidate / "web").is_dir() or (candidate / "runtime").is_dir():
            return candidate
    # Inside source repo: <repo>/scripts/launch-portable.py
    return here.parent.parent


def _sqlite_url(db_path: Path) -> str:
    resolved = db_path.resolve().as_posix()
    # Windows paths like C:/foo/vss.db become sqlite:///C:/foo/vss.db
    # POSIX paths like /foo/vss.db become sqlite:////foo/vss.db
    return f"sqlite:///{resolved}"


def _pick_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"无法在 {preferred}–{preferred + 39} 范围内找到空闲端口")


def _configure_environment(root: Path) -> dict[str, Path | None]:
    # Support both portable bundle (<root>/app/apps/api) and repo checkout (<root>/apps/api).
    code_root = root / "app" if (root / "app" / "apps" / "api").is_dir() else root
    api_dir = code_root / "apps" / "api"
    worker_dir = code_root / "workers" / "transcription"
    for extra in (api_dir, worker_dir):
        if extra.is_dir() and str(extra) not in sys.path:
            sys.path.insert(0, str(extra))

    # Prepend bundled ffmpeg directory to PATH if present.
    for ffmpeg_dir in (root / "ffmpeg" / "bin", root / "ffmpeg"):
        if ffmpeg_dir.is_dir():
            os.environ["PATH"] = f"{ffmpeg_dir}{os.pathsep}{os.environ.get('PATH', '')}"
            break

    data_dir = root / "data"
    models_dir = root / "models" if (root / "models").is_dir() else data_dir / "models"
    data_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)

    web_dir: Path | None = None
    for candidate in (root / "web", code_root / "apps" / "web" / "dist"):
        if (candidate / "index.html").is_file():
            web_dir = candidate
            break

    opt_dir = root / "opt"
    game_root = opt_dir / "game" if (opt_dir / "game").is_dir() else Path("/opt/game")
    torchcrepe_root = (
        opt_dir / "torchcrepe" if (opt_dir / "torchcrepe").is_dir() else Path("/opt/torchcrepe")
    )
    game_model = models_dir / "game" / "GAME-1.0-medium" / "model.pt"
    whisper_dir = models_dir / "whisper"

    os.environ.setdefault("VSS_DATA_DIR", str(data_dir))
    os.environ.setdefault("VSS_DATABASE_URL", _sqlite_url(data_dir / "vss.db"))
    os.environ.setdefault("VSS_WORKER_BACKEND", "thread")
    os.environ.setdefault("VSS_AUTO_CREATE_SCHEMA", "true")
    os.environ.setdefault("VSS_GAME_ROOT", str(game_root))
    os.environ.setdefault("VSS_GAME_MODEL_PATH", str(game_model))
    os.environ.setdefault("VSS_TORCHCREPE_ROOT", str(torchcrepe_root))
    os.environ.setdefault("WHISPER_CACHE_DIR", str(whisper_dir))
    os.environ.setdefault("TORCH_HOME", str(models_dir / "torch"))
    os.environ.setdefault("HF_HOME", str(models_dir / "huggingface"))
    os.environ.setdefault("XDG_CACHE_HOME", str(models_dir))
    if web_dir is not None:
        os.environ.setdefault("VSS_STATIC_WEB_DIR", str(web_dir))

    return {
        "root": root,
        "data_dir": data_dir,
        "models_dir": models_dir,
        "web_dir": web_dir,
        "game_model": game_model,
        "whisper_model": whisper_dir / "small.pt",
    }


def _print_startup_summary(paths: dict[str, Path | None], url: str) -> None:
    print("=" * 62)
    print("  拾音 · Vocal Score Studio（便携本地版）")
    print("=" * 62)
    print(f"  访问地址 : {url}")
    print(f"  数据目录 : {paths['data_dir']}")
    print(f"  模型目录 : {paths['models_dir']}")

    ffmpeg_bin = shutil.which("ffmpeg")
    print(f"  FFmpeg   : {ffmpeg_bin or '未检测到（请检查 ffmpeg 目录或系统 PATH）'}")

    try:
        import torch  # type: ignore[import-not-found]

        if torch.cuda.is_available():
            print(f"  计算设备 : CUDA GPU ({torch.cuda.get_device_name(0)})")
        else:
            print(f"  计算设备 : CPU (PyTorch {torch.__version__})")
    except Exception:
        print("  计算设备 : 未安装 PyTorch（仅可浏览与编辑已有谱面）")

    game_model = paths["game_model"]
    whisper_model = paths["whisper_model"]
    game_ok = bool(game_model and game_model.is_file())
    whisper_ok = bool(whisper_model and whisper_model.is_file())
    print(f"  GAME 权重 : {'已就绪' if game_ok else '未下载（请先运行 下载模型.bat）'}")
    print(f"  Whisper  : {'已就绪' if whisper_ok else '首次对齐纯歌词时自动下载 small.pt'}")
    if paths["web_dir"] is None:
        print("  [提示] 未找到前端构建目录 web/index.html，当前仅提供 API 服务。")
    print("  关闭此窗口将停止本地服务。")
    print("=" * 62, flush=True)


def _open_browser_when_ready(url: str) -> None:
    health_url = f"{url}/health/live"
    for _ in range(80):
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.25)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="启动拾音便携本地版")
    parser.add_argument("--root", help="便携包根目录（默认自动检测）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=8888, help="首选端口，默认 8888")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args(argv)

    root = _detect_root(args.root)
    paths = _configure_environment(root)
    port = _pick_port(args.host, args.port)
    url = f"http://{args.host}:{port}"
    _print_startup_summary(paths, url)

    if not args.no_browser:
        threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()

    import uvicorn

    uvicorn.run("app.main:app", host=args.host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
