"""Local Whisper + stable-ts forced alignment for plain Chinese/multilingual lyrics."""

from __future__ import annotations

import os
import re
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, TypedDict

from vss_worker.device import resolve_inference_device


class TimedSyllableDict(TypedDict):
    text: str
    start_ms: int
    end_ms: int


class TimedLineDict(TypedDict):
    text: str
    start_ms: int
    end_ms: int
    syllables: list[TimedSyllableDict]

_SYLLABLE_RE = re.compile(r"[\u4e00-\u9fff]|[A-Za-z][A-Za-z']*")
_LRC_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_LRC_META_RE = re.compile(r"^\[(ti|ar|al|by|re|ve|length|tool|offset):.*\]$", re.IGNORECASE)
_CREDIT_PREFIX_RE = re.compile(
    r"^(作词|作曲|编曲|词|曲|演唱|原唱|翻唱|歌手|制作人|混音|母带|和声|策划|监制|调教|PV|曲绘|题字|统筹|出品|鸣谢)\s*[:：\-/]"
)


class AsrNotConfiguredError(RuntimeError):
    """Raised when Whisper / stable-ts dependencies are not installed in this Worker."""


def clean_lyric_lines(raw_text: str) -> list[str]:
    """Extract singable lyric lines (stripping LRC tags, metadata, and credit headers)."""
    lines: list[str] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or _LRC_META_RE.match(line):
            continue
        text = _LRC_TIME_RE.sub("", line).strip()
        if not text or _CREDIT_PREFIX_RE.match(text):
            continue
        if _SYLLABLE_RE.search(text):
            lines.append(text)
    return lines


def format_lrc_timestamp(time_ms: int) -> str:
    clamped = max(0, int(time_ms))
    minutes = clamped // 60_000
    seconds = (clamped % 60_000) // 1000
    centis = (clamped % 1000) // 10
    return f"[{minutes:02d}:{seconds:02d}.{centis:02d}]"


@lru_cache(maxsize=2)
def _load_whisper_model(model_name: str, device: str, download_root: str) -> Any:
    try:
        import stable_whisper  # type: ignore[import-not-found]
    except ImportError as error:
        raise AsrNotConfiguredError(
            "Whisper / stable-ts is not installed in this Worker"
        ) from error
    Path(download_root).mkdir(parents=True, exist_ok=True)
    return stable_whisper.load_model(model_name, device=device, download_root=download_root)


def _split_word_to_syllables(
    word_text: str, start_ms: int, end_ms: int
) -> list[TimedSyllableDict]:
    tokens = _SYLLABLE_RE.findall(word_text)
    if not tokens:
        return []
    span = max(1, end_ms - start_ms)
    count = len(tokens)
    result: list[TimedSyllableDict] = []
    for index, token in enumerate(tokens):
        seg_start = start_ms + round(span * index / count)
        seg_end = start_ms + round(span * (index + 1) / count)
        result.append(
            {
                "text": token,
                "start_ms": seg_start,
                "end_ms": max(seg_start + 1, seg_end),
            }
        )
    return result


def align_lyrics_audio(
    audio_path: Path,
    raw_text: str,
    *,
    language: str = "zh",
    model_name: str | None = None,
) -> dict[str, object]:
    """Force-align plain lyric lines to vocals audio and return timed syllables + LRC."""
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")
    lines = clean_lyric_lines(raw_text)
    if not lines:
        return {
            "model": model_name or os.environ.get("VSS_WHISPER_MODEL", "small"),
            "device": "none",
            "elapsed_ms": 0.0,
            "generated_lrc": "",
            "lines": [],
            "syllables": [],
        }

    chosen_model = model_name or os.environ.get("VSS_WHISPER_MODEL", "small")
    default_cache = (
        "/models/whisper" if Path("/models").is_dir() else str(Path("data/models/whisper"))
    )
    download_root = os.environ.get("WHISPER_CACHE_DIR", default_cache)
    device = resolve_inference_device()
    started = time.perf_counter()
    model = _load_whisper_model(chosen_model, device, download_root)

    # Joining with newlines + original_split=True preserves the user's exact line structure.
    align_text = "\n".join(lines)
    result = model.align(
        str(audio_path),
        align_text,
        language=language,
        original_split=True,
        verbose=False,
    )

    timed_lines: list[TimedLineDict] = []
    all_syllables: list[TimedSyllableDict] = []
    lrc_rows: list[str] = []

    for index, segment in enumerate(result.segments):
        line_text = lines[index] if index < len(lines) else segment.text.strip()
        line_syllables: list[TimedSyllableDict] = []
        for word in getattr(segment, "words", []) or []:
            w_start = max(0, round(float(word.start) * 1000))
            w_end = max(w_start + 1, round(float(word.end) * 1000))
            line_syllables.extend(_split_word_to_syllables(str(word.word), w_start, w_end))

        seg_start = (
            line_syllables[0]["start_ms"]
            if line_syllables
            else max(0, round(float(segment.start) * 1000))
        )
        seg_end = (
            line_syllables[-1]["end_ms"]
            if line_syllables
            else max(seg_start + 1, round(float(segment.end) * 1000))
        )
        timed_lines.append(
            {
                "text": line_text,
                "start_ms": seg_start,
                "end_ms": seg_end,
                "syllables": line_syllables,
            }
        )
        all_syllables.extend(line_syllables)
        lrc_rows.append(f"{format_lrc_timestamp(seg_start)}{line_text}")

    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    return {
        "model": f"whisper-{chosen_model}",
        "device": device,
        "elapsed_ms": elapsed_ms,
        "generated_lrc": "\n".join(lrc_rows),
        "lines": timed_lines,
        "syllables": all_syllables,
    }
