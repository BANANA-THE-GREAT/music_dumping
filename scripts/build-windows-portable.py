#!/usr/bin/env python3
"""Build a self-contained Windows portable bundle for Vocal Score Studio (拾音).

Run on Windows (locally or in GitHub Actions `windows-latest`) after building `apps/web/dist`.
Produces a folder (and optional .zip) containing:
  - 拾音.exe            (tiny native Windows launcher compiled from scripts/portable/launcher.cs)
  - 启动拾音.bat        (batch fallback launcher)
  - 下载模型.bat        (downloads & SHA-256 verifies GAME-1.0-medium + Whisper small.pt)
  - runtime/           (official Python 3.11 Windows embeddable + PyTorch + Demucs + Whisper + API)
  - ffmpeg/            (ffmpeg.exe + ffprobe.exe)
  - opt/game, opt/torchcrepe (pinned upstream commits)
  - app/               (backend & worker Python code + launcher scripts)
  - web/               (built static frontend from apps/web/dist)
  - data/, models/     (empty directories populated at runtime; no copyrighted weights bundled)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

PYTHON_EMBED_URL = "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip"
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"
FFMPEG_WIN_URL = (
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
)

GAME_REPO = "https://github.com/openvpi/GAME.git"
GAME_COMMIT = "e66c31251605e334b1bf0f565252d4987a9065c0"
TORCHCREPE_REPO = "https://github.com/maxrmorrison/torchcrepe.git"
TORCHCREPE_COMMIT = "19e2ec3d494c0797a5ff2a11408ec5838fba6681"


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print(f"+ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        return
    print(f"Downloading {url} -> {dest}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "VocalScoreStudio-Builder/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as out:
        shutil.copyfileobj(resp, out)


def _bootstrap_embeddable_python(runtime_dir: Path, cache_dir: Path) -> Path:
    py_zip = cache_dir / "python-3.11.9-embed-amd64.zip"
    _download(PYTHON_EMBED_URL, py_zip)
    runtime_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(py_zip) as archive:
        archive.extractall(runtime_dir)

    # Enable `import site` and add Lib/site-packages in python311._pth
    pth_file = runtime_dir / "python311._pth"
    lines = pth_file.read_text(encoding="utf-8").splitlines()
    updated = [
        "import site" if line.strip() == "#import site" else line
        for line in lines
    ]
    if "Lib\\site-packages" not in updated:
        updated.insert(1, "Lib\\site-packages")
    pth_file.write_text("\n".join(updated) + "\n", encoding="utf-8")

    python_exe = runtime_dir / "python.exe"
    get_pip = cache_dir / "get-pip.py"
    _download(GET_PIP_URL, get_pip)
    _run([str(python_exe), str(get_pip), "--no-warn-script-location"])
    return python_exe


def _install_dependencies(
    python_exe: Path,
    repo_root: Path,
    opt_dir: Path,
    *,
    variant: str,
    pip_index_url: str | None,
) -> None:
    pip_base = [
        str(python_exe),
        "-m",
        "pip",
        "install",
        "--no-cache-dir",
        "--no-warn-script-location",
    ]
    if pip_index_url:
        pip_base.extend(["-i", pip_index_url])

    # 1. Install locked API dependencies (filtering out Linux-only uvloop).
    api_lock = repo_root / "requirements" / "api.lock"
    win_api_reqs = [
        line.strip()
        for line in api_lock.read_text(encoding="utf-8").splitlines()
        if line.strip()
        and not line.strip().startswith("#")
        and not line.strip().lower().startswith("uvloop==")
    ]
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
        tmp.write("\n".join(win_api_reqs) + "\n")
        tmp_req = Path(tmp.name)
    try:
        _run([*pip_base, "-r", str(tmp_req)])
    finally:
        tmp_req.unlink(missing_ok=True)

    # 2. Install PyTorch + torchaudio (CPU or CUDA 12.8).
    if variant == "cu128":
        torch_index = "https://download.pytorch.org/whl/cu128"
        torch_pkgs = ["torch==2.8.0+cu128", "torchaudio==2.8.0+cu128"]
    else:
        torch_index = "https://download.pytorch.org/whl/cpu"
        torch_pkgs = ["torch==2.8.0+cpu", "torchaudio==2.8.0+cpu"]
    _run(
        [
            str(python_exe),
            "-m",
            "pip",
            "install",
            "--no-cache-dir",
            "--no-warn-script-location",
            "--index-url",
            torch_index,
            *torch_pkgs,
        ]
    )

    # 3. Install audio / transcription / GAME / Whisper deps without replacing torch.
    _run(
        [
            *pip_base,
            "numpy==2.0.2",
            "scipy==1.15.3",
            "soundfile==0.13.1",
            "librosa==0.11.0",
            "einops==0.8.1",
            "julius==0.2.7",
            "dora-search==0.1.12",
            "lameenc==1.8.1",
            "openunmix==1.3.0",
            "tqdm==4.67.1",
            "lightning==2.6.1",
            "loguru==0.7.3",
            "omegaconf==2.3.0",
            "torchmetrics==1.8.2",
            "colorednoise==2.2.0",
            "tiktoken==0.14.0",
            "more-itertools==11.2.1",
            "regex==2026.12.19",
            "resampy==0.4.3",
            "mir-eval==0.8.2",
            "pretty-midi==0.2.10",
            "onnxruntime==1.21.1",
        ]
    )
    _run(
        [
            *pip_base,
            "--no-deps",
            "demucs==4.0.1",
            "basic-pitch==0.4.0",
            "openai-whisper==20250625",
            "stable-ts==2.19.1",
        ]
    )

    # 4. Install pinned torchcrepe from opt/torchcrepe and local project package.
    _run([*pip_base, "--no-deps", str(opt_dir / "torchcrepe")])
    _run([*pip_base, "--no-deps", "--no-build-isolation", str(repo_root)])


def _prepare_opt_sources(opt_dir: Path) -> None:
    opt_dir.mkdir(parents=True, exist_ok=True)
    for name, repo, commit in (
        ("game", GAME_REPO, GAME_COMMIT),
        ("torchcrepe", TORCHCREPE_REPO, TORCHCREPE_COMMIT),
    ):
        target = opt_dir / name
        if target.exists():
            shutil.rmtree(target)
        _run(["git", "clone", "--filter=blob:none", repo, str(target)])
        _run(["git", "-C", str(target), "checkout", commit])
        # Remove .git metadata to save space in the portable bundle.
        git_meta = target / ".git"
        if git_meta.exists():
            shutil.rmtree(git_meta, ignore_errors=True)

    # Keep torchcrepe independent of torchaudio load path (same as Dockerfile.worker-quality).
    load_py = opt_dir / "torchcrepe" / "torchcrepe" / "load.py"
    if load_py.is_file():
        cleaned = "\n".join(
            line
            for line in load_py.read_text(encoding="utf-8").splitlines()
            if line.strip() != "import torchaudio"
        )
        load_py.write_text(cleaned + "\n", encoding="utf-8")


def _bundle_ffmpeg(ffmpeg_dir: Path, cache_dir: Path, explicit_dir: Path | None) -> None:
    ffmpeg_dir.mkdir(parents=True, exist_ok=True)
    if explicit_dir is not None:
        for exe in ("ffmpeg.exe", "ffprobe.exe"):
            src = explicit_dir / exe
            if not src.is_file():
                raise FileNotFoundError(f"Missing {exe} in {explicit_dir}")
            shutil.copy2(src, ffmpeg_dir / exe)
        return

    ff_zip = cache_dir / "ffmpeg-release-essentials.zip"
    _download(FFMPEG_WIN_URL, ff_zip)
    with zipfile.ZipFile(ff_zip) as archive:
        for member in archive.infolist():
            name = Path(member.filename).name.lower()
            if name in {"ffmpeg.exe", "ffprobe.exe"}:
                with archive.open(member) as src, (ffmpeg_dir / name).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    if not (ffmpeg_dir / "ffmpeg.exe").is_file():
        raise RuntimeError("Failed to extract ffmpeg.exe from essentials archive")


def _compile_native_exe(repo_root: Path, bundle_dir: Path) -> bool:
    cs_source = repo_root / "scripts" / "portable" / "launcher.cs"
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates = [
        windir / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe",
        windir / "Microsoft.NET" / "Framework" / "v4.0.30319" / "csc.exe",
    ]
    csc = next((path for path in candidates if path.is_file()), None)
    if csc is None:
        print("[warn] csc.exe not found; skipping native 拾音.exe compilation", flush=True)
        return False
    # Compile to an ASCII temp filename first so csc.exe works under any Windows locale,
    # then rename via Unicode Win32 API to 拾音.exe.
    ascii_exe = bundle_dir / "vss-launcher.exe"
    out_exe = bundle_dir / "拾音.exe"
    _run(
        [
            str(csc),
            "/nologo",
            "/optimize+",
            "/target:exe",
            "/codepage:65001",
            "/utf8output",
            f"/out:{ascii_exe}",
            str(cs_source),
        ]
    )
    if ascii_exe.is_file():
        ascii_exe.replace(out_exe)
    return out_exe.is_file()


def _write_helper_files(bundle_dir: Path, variant: str) -> None:
    launch_cmd = (
        '"%~dp0runtime\\python.exe" -s "%~dp0app\\scripts\\launch-portable.py" '
        '--root "%~dp0." %*\r\n'
    )
    (bundle_dir / "启动拾音.bat").write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "setlocal\r\n"
        "set PYTHONUTF8=1\r\n"
        + launch_cmd
        + "if errorlevel 1 pause\r\n",
        encoding="utf-8",
    )
    download_cmd = (
        '"%~dp0runtime\\python.exe" -s '
        '"%~dp0app\\scripts\\download-portable-models.py" '
        '--models-dir "%~dp0models" %*\r\n'
    )
    (bundle_dir / "下载模型.bat").write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "setlocal\r\n"
        "set PYTHONUTF8=1\r\n"
        + download_cmd
        + "pause\r\n",
        encoding="utf-8",
    )
    variant_label = "NVIDIA CUDA 12.8 加速" if variant == "cu128" else "通用 CPU 版"
    (bundle_dir / "使用说明.txt").write_text(
        "拾音 · Vocal Score Studio（Windows 便携本地版）\r\n"
        f"构建变体: {variant}（{variant_label}）\r\n"
        "\r\n"
        "使用步骤：\r\n"
        "1. 将整个压缩包完整解压到任意目录（不要把 拾音.exe 单独拖出）。\r\n"
        "2. 首次使用前双击「下载模型.bat」，下载并校验 GAME 与 Whisper 权重（约 900 MB）。\r\n"
        "   - 首次人声分离时 Demucs 会自动缓存约 80 MB 权重到 models\\ 目录，之后离线复用。\r\n"
        "3. 双击「拾音.exe」（或「启动拾音.bat」），等待几秒自动打开 http://127.0.0.1:8888。\r\n"
        "4. 关闭命令行窗口即停止本地服务；所有项目和谱面都保存在本目录 data\\ 中。\r\n"
        "\r\n"
        "导出说明：\r\n"
        "- 便携版直接支持导出：简谱 SVG、标准 MIDI、MusicXML。\r\n"
        "- 如需导出简谱 PDF，可用浏览器打开简谱 SVG 后按 Ctrl+P 另存为 PDF。\r\n"
        "\r\n"
        "非商业与第三方许可说明：\r\n"
        "- 本工具仅供个人学习、研究与非商业使用。\r\n"
        "- GAME 官方权重遵循 CC BY-NC-SA 4.0（https://github.com/openvpi/GAME）。\r\n"
        "- Whisper / stable-ts / Demucs / torchcrepe 遵循各自许可，"
        "详见 docs/model-licenses.md。\r\n",
        encoding="utf-8",
    )


def _copy_app_and_web(repo_root: Path, bundle_dir: Path, web_dist: Path) -> None:
    if not (web_dist / "index.html").is_file():
        raise FileNotFoundError(
            f"Built frontend not found at {web_dist}. Run `npm run build` first."
        )
    shutil.copytree(web_dist, bundle_dir / "web")

    app_dir = bundle_dir / "app"
    shutil.copytree(
        repo_root / "apps" / "api",
        app_dir / "apps" / "api",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests"),
    )
    shutil.copytree(
        repo_root / "workers" / "transcription",
        app_dir / "workers" / "transcription",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests"),
    )
    scripts_dir = app_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo_root / "scripts" / "launch-portable.py", scripts_dir / "launch-portable.py")
    shutil.copy2(
        repo_root / "scripts" / "download-portable-models.py",
        scripts_dir / "download-portable-models.py",
    )
    (bundle_dir / "data").mkdir(exist_ok=True)
    (bundle_dir / "models").mkdir(exist_ok=True)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        description="Build Windows portable bundle for Vocal Score Studio"
    )
    parser.add_argument("--variant", choices=["cpu", "cu128"], default="cpu")
    parser.add_argument("--output-dir", default="dist/windows-portable")
    parser.add_argument("--web-dist", default="apps/web/dist")
    parser.add_argument(
        "--ffmpeg-dir", help="Optional local folder containing ffmpeg.exe & ffprobe.exe"
    )
    parser.add_argument("--pip-index-url", help="Optional PyPI mirror URL")
    parser.add_argument(
        "--include-models",
        action="store_true",
        help="Pre-download models into bundle (private sharing only)",
    )
    parser.add_argument(
        "--zip", dest="make_zip", action="store_true", help="Also create a .zip archive"
    )
    args = parser.parse_args(argv)

    if os.name != "nt":
        print(
            "[错误] 构建 Windows 便携包需在 Windows 环境执行"
            "（或运行 GitHub Actions `build-windows-portable`）。",
            file=sys.stderr,
        )
        return 1

    repo_root = Path(__file__).resolve().parent.parent
    out_root = (repo_root / args.output_dir).resolve()
    bundle_name = f"vocal-score-studio-windows-{args.variant}-portable"
    bundle_dir = out_root / bundle_name
    cache_dir = out_root / "_cache"
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)
    bundle_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    _copy_app_and_web(repo_root, bundle_dir, (repo_root / args.web_dist).resolve())
    _prepare_opt_sources(bundle_dir / "opt")
    python_exe = _bootstrap_embeddable_python(bundle_dir / "runtime", cache_dir)
    _install_dependencies(
        python_exe,
        repo_root,
        bundle_dir / "opt",
        variant=args.variant,
        pip_index_url=args.pip_index_url,
    )
    _bundle_ffmpeg(
        bundle_dir / "ffmpeg",
        cache_dir,
        Path(args.ffmpeg_dir).resolve() if args.ffmpeg_dir else None,
    )
    _compile_native_exe(repo_root, bundle_dir)
    _write_helper_files(bundle_dir, args.variant)

    if args.include_models:
        _run(
            [
                str(python_exe),
                str(bundle_dir / "app" / "scripts" / "download-portable-models.py"),
                "--models-dir",
                str(bundle_dir / "models"),
            ]
        )

    # Smoke test imports inside the bundled runtime.
    smoke_code = (
        "import sys, torch, stable_whisper, whisper, demucs.separate, "
        "torchcrepe, fastapi, uvicorn; "
        "sys.path.insert(0, 'opt/game'); import inference.api; "
        "print('Portable runtime OK:', torch.__version__, 'cuda:', torch.version.cuda)"
    )
    _run([str(python_exe), "-s", "-c", smoke_code], cwd=bundle_dir)

    # Remove download cache before archiving so CI runners keep ample free disk space.
    shutil.rmtree(cache_dir, ignore_errors=True)

    if args.make_zip:
        archive_path = shutil.make_archive(
            str(out_root / bundle_name), "zip", out_root, bundle_name
        )
        print(f"Created portable archive: {archive_path}", flush=True)

    print(f"Portable bundle ready: {bundle_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
