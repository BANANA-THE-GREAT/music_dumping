#!/usr/bin/env python3
"""Download and verify required model weights for the portable local edition.

Does not bundle weights into Git or public releases; fetches official releases directly
and verifies SHA-256 checksums per docs/model-licenses.md.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

GAME_RELEASE_URL = (
    "https://github.com/openvpi/GAME/releases/download/v1.0.0/GAME-1.0-medium.zip"
)
GAME_ZIP_SHA256 = "8c5b3e531e2905b935e664e2f533921cd637243770fab5282413bdb5051ca60c"
GAME_MODEL_SHA256 = "e9904159fb0646e1a352b9d2bc74615547cfa3e32d45c7464d440ac142846d93"

WHISPER_SMALL_URL = (
    "https://openaipublic.azureedge.net/main/whisper/models/"
    "9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794/small.pt"
)
WHISPER_SMALL_SHA256 = "9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_file(url: str, dest: Path, label: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"正在下载 {label}：\n  {url}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "VocalScoreStudio-Portable/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, tmp.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        last_pct = -1
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total > 0:
                pct = int(done * 100 / total)
                if pct != last_pct and (pct % 5 == 0 or pct == 100):
                    mb_done = done / (1024 * 1024)
                    mb_total = total / (1024 * 1024)
                    print(f"  进度: {pct:3d}% ({mb_done:.1f} / {mb_total:.1f} MB)", flush=True)
                    last_pct = pct
    tmp.replace(dest)


def ensure_game_medium(models_dir: Path) -> None:
    target = models_dir / "game" / "GAME-1.0-medium" / "model.pt"
    if target.is_file() and sha256_file(target) == GAME_MODEL_SHA256:
        print(f"[已就绪] GAME-1.0-medium: {target}")
        return
    print("\n[许可提示] GAME 1.0 官方权重遵循 CC BY-NC-SA 4.0（仅限非商业学习/研究使用）。")
    with tempfile.TemporaryDirectory() as tmp_dir:
        zip_path = Path(tmp_dir) / "GAME-1.0-medium.zip"
        download_file(GAME_RELEASE_URL, zip_path, "GAME-1.0-medium 权重包")
        actual_zip = sha256_file(zip_path)
        if actual_zip != GAME_ZIP_SHA256:
            raise RuntimeError(
                f"GAME zip SHA-256 校验失败: expected {GAME_ZIP_SHA256}, got {actual_zip}"
            )
        target_dir = target.parent
        target_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                name = Path(member.filename).name
                if not name:
                    continue
                with archive.open(member) as src, (target_dir / name).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    actual_pt = sha256_file(target)
    if actual_pt != GAME_MODEL_SHA256:
        raise RuntimeError(
            f"GAME model.pt SHA-256 校验失败: expected {GAME_MODEL_SHA256}, got {actual_pt}"
        )
    print(f"[完成] GAME-1.0-medium 校验通过: {target}")


def ensure_whisper_small(models_dir: Path) -> None:
    target = models_dir / "whisper" / "small.pt"
    if target.is_file() and sha256_file(target) == WHISPER_SMALL_SHA256:
        print(f"[已就绪] Whisper small.pt: {target}")
        return
    print("\n[许可提示] OpenAI Whisper small 权重遵循 MIT 许可证。")
    download_file(WHISPER_SMALL_URL, target, "Whisper small.pt 语音对齐权重")
    actual = sha256_file(target)
    if actual != WHISPER_SMALL_SHA256:
        target.unlink(missing_ok=True)
        raise RuntimeError(
            f"Whisper small.pt SHA-256 校验失败: expected {WHISPER_SMALL_SHA256}, got {actual}"
        )
    print(f"[完成] Whisper small.pt 校验通过: {target}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="下载并校验拾音便携版所需模型权重")
    parser.add_argument(
        "--models-dir",
        help="模型保存目录（默认自动定位便携包 models/ 或 data/models/）",
    )
    parser.add_argument("--skip-game", action="store_true", help="跳过 GAME-1.0-medium")
    parser.add_argument("--skip-whisper", action="store_true", help="跳过 Whisper small.pt")
    args = parser.parse_args(argv)

    if args.models_dir:
        models_dir = Path(args.models_dir).resolve()
    else:
        here = Path(__file__).resolve()
        if here.parent.name == "scripts" and here.parent.parent.name == "app":
            models_dir = here.parent.parent.parent / "models"
        else:
            models_dir = here.parent.parent / "data" / "models"

    models_dir.mkdir(parents=True, exist_ok=True)
    print(f"模型目录: {models_dir}")
    try:
        if not args.skip_game:
            ensure_game_medium(models_dir)
        if not args.skip_whisper:
            ensure_whisper_small(models_dir)
    except Exception as error:
        print(f"\n[下载失败] {error}", file=sys.stderr)
        print(
            "如因网络受限，可配置代理后重试，或按 docs/model-licenses.md 手动放入 models/ 目录。",
            file=sys.stderr,
        )
        return 1
    print("\n全部模型已就绪，现在可以直接启动拾音了！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
