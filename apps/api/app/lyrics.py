"""Lyrics parsing (LRC / plain text), monotonic DP note alignment, and grace-note detection."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from app.schemas import LyricsSource, PerformanceNote, PipelineStep, ScoreNote, ScoreProject

_LRC_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_LRC_OFFSET_RE = re.compile(r"^\[offset:([+-]?\d+)\]$", re.IGNORECASE)
_LRC_META_RE = re.compile(r"^\[(ti|ar|al|by|re|ve|length|tool):.*\]$", re.IGNORECASE)
_CREDIT_PREFIX_RE = re.compile(
    r"^(作词|作曲|编曲|词|曲|演唱|原唱|翻唱|歌手|制作人|混音|母带|和声|策划|监制|调教|PV|曲绘|题字|统筹|出品|鸣谢)\s*[:：\-/]"
)
_SYLLABLE_RE = re.compile(r"[\u4e00-\u9fff]|[A-Za-z][A-Za-z']*")


@dataclass(frozen=True)
class TimedSyllable:
    text: str
    start_ms: int
    end_ms: int
    line_index: int = 0
    is_line_start: bool = False


@dataclass(frozen=True)
class TimedLyricLine:
    time_ms: int | None
    text: str
    syllables: tuple[str, ...]


@dataclass(frozen=True)
class ParsedLyrics:
    fmt: str  # "lrc" | "plain"
    lines: tuple[TimedLyricLine, ...]

    @property
    def total_syllables(self) -> int:
        return sum(len(line.syllables) for line in self.lines)


def tokenize_syllables(text: str) -> tuple[str, ...]:
    """Split Chinese characters (1 per syllable) and Latin words."""
    return tuple(_SYLLABLE_RE.findall(text))


def _is_credit_line(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    return bool(_CREDIT_PREFIX_RE.match(stripped))


def parse_lyrics(raw_text: str) -> ParsedLyrics:
    """Parse LRC (with [mm:ss.xx] tags) or plain lyrics into clean syllable lines."""
    offset_ms = 0
    timed_entries: list[tuple[int, str]] = []
    plain_entries: list[str] = []

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        offset_match = _LRC_OFFSET_RE.match(line)
        if offset_match:
            offset_ms = int(offset_match.group(1))
            continue
        if _LRC_META_RE.match(line):
            continue
        timestamps = list(_LRC_TIME_RE.finditer(line))
        if timestamps:
            lyric_text = _LRC_TIME_RE.sub("", line).strip()
            if _is_credit_line(lyric_text):
                continue
            for match in timestamps:
                minutes = int(match.group(1))
                seconds = int(match.group(2))
                frac = match.group(3) or "0"
                millis = int(frac.ljust(3, "0")[:3])
                time_ms = max(0, (minutes * 60 + seconds) * 1000 + millis - offset_ms)
                timed_entries.append((time_ms, lyric_text))
        else:
            if not _is_credit_line(line):
                plain_entries.append(line)

    if timed_entries:
        timed_entries.sort(key=lambda item: item[0])
        lines = tuple(
            TimedLyricLine(time_ms=t, text=txt, syllables=syllables)
            for t, txt in timed_entries
            if (syllables := tokenize_syllables(txt))
        )
        return ParsedLyrics(fmt="lrc", lines=lines)

    lines = tuple(
        TimedLyricLine(time_ms=None, text=txt, syllables=syllables)
        for txt in plain_entries
        if (syllables := tokenize_syllables(txt))
    )
    return ParsedLyrics(fmt="plain", lines=lines)


def _is_grace_candidate(
    notes: list[ScoreNote],
    index: int,
    *,
    strict_audio_only: bool = False,
) -> bool:
    """Detect whether notes[index] behaves like a leading grace note into notes[index + 1]."""
    if index < 0 or index + 1 >= len(notes):
        return False
    cur = notes[index]
    nxt = notes[index + 1]
    cur_dur = max(1, cur.source_end_ms - cur.source_start_ms)
    nxt_dur = max(1, nxt.source_end_ms - nxt.source_start_ms)
    gap_ms = nxt.source_start_ms - cur.source_end_ms
    interval = abs(nxt.pitch_midi - cur.pitch_midi)

    max_dur = 125 if strict_audio_only else 155
    min_next_dur = 200 if strict_audio_only else 140
    max_gap = 25 if strict_audio_only else 45
    max_interval = 2 if strict_audio_only else 3

    return (
        cur_dur <= max_dur
        and nxt_dur >= min_next_dur
        and cur_dur <= nxt_dur * 0.72
        and -30 <= gap_ms <= max_gap
        and 1 <= interval <= max_interval
    )


def _syllable_head_score(notes: list[ScoreNote], index: int) -> float:
    note = notes[index]
    dur_ms = max(1, note.source_end_ms - note.source_start_ms)
    score = 0.9 * min(1.5, math.log1p(dur_ms / 140.0))

    if index == 0:
        score += 0.9
    else:
        prev = notes[index - 1]
        gap_ms = note.source_start_ms - prev.source_end_ms
        if gap_ms >= 80:
            score += 0.85
        elif gap_ms >= 30:
            score += 0.35
        if note.pitch_midi != prev.pitch_midi:
            score += 0.15

    beat_mod = note.quantized_start % 1.0
    if beat_mod < 0.05 or beat_mod > 0.95:
        score += 0.35
    elif abs(beat_mod - 0.5) < 0.05:
        score += 0.18

    if _is_grace_candidate(notes, index, strict_audio_only=False):
        score -= 1.45

    return score


def _join_syllable_texts(texts: list[str]) -> str:
    """Join multiple syllables assigned to a single merged note cleanly."""
    if not texts:
        return ""
    out = texts[0]
    for nxt in texts[1:]:
        if out and nxt and out[-1].isascii() and nxt[0].isascii():
            out += " " + nxt
        else:
            out += nxt
    return out


def _align_segment_dp(
    segment: list[ScoreNote],
    syllables: tuple[str, ...],
    *,
    detect_ornaments: bool,
) -> tuple[int, int]:
    """Align syllables onto a chronological slice of ScoreNotes in-place.

    Returns (matched_syllables, detected_grace_notes).
    """
    n = len(segment)
    m = len(syllables)
    if n == 0 or m == 0:
        return 0, 0

    if n < m:
        # Fewer notes than syllables: distribute all syllables chronologically so no character
        # is silently dropped; longer notes absorb the extra syllables first.
        counts = [1] * n
        extra = m - n
        order = sorted(
            range(n),
            key=lambda i: (segment[i].source_end_ms - segment[i].source_start_ms, -i),
            reverse=True,
        )
        for k in range(extra):
            counts[order[k % n]] += 1
        cursor = 0
        for idx in range(n):
            chunk = list(syllables[cursor : cursor + counts[idx]])
            cursor += counts[idx]
            segment[idx].lyric = _join_syllable_texts(chunk)
            segment[idx].lyric_melisma = False
            segment[idx].ornament = None
        return m, 0

    # n >= m: monotonic DP selecting m syllable heads maximizing prominence + even pacing.
    head_scores = [_syllable_head_score(segment, i) for i in range(n)]
    neg_inf = float("-inf")
    dp = [[neg_inf] * n for _ in range(m)]
    parent = [[-1] * n for _ in range(m)]

    for i in range(n - m + 1):
        pos_pen = 0.45 * abs((i / max(1, n)) - 0.0)
        dp[0][i] = head_scores[i] - pos_pen

    for j in range(1, m):
        target_frac = j / max(1, m)
        best_prev_val = neg_inf
        best_prev_idx = -1
        for i in range(j, n - (m - 1 - j)):
            prev_i = i - 1
            if dp[j - 1][prev_i] > best_prev_val:
                best_prev_val = dp[j - 1][prev_i]
                best_prev_idx = prev_i
            if best_prev_idx >= 0:
                pos_pen = 0.45 * abs((i / max(1, n)) - target_frac)
                dp[j][i] = best_prev_val + head_scores[i] - pos_pen
                parent[j][i] = best_prev_idx

    last_idx = max(range(m - 1, n), key=lambda i: dp[m - 1][i])
    heads: list[int] = []
    cur_i = last_idx
    for j in range(m - 1, -1, -1):
        heads.append(cur_i)
        cur_i = parent[j][cur_i]
    heads.reverse()
    head_set = set(heads)

    for j, note_idx in enumerate(heads):
        segment[note_idx].lyric = syllables[j]
        segment[note_idx].lyric_melisma = False
        segment[note_idx].ornament = None

    first_head = heads[0]
    grace_count = 0
    for i in range(n):
        if i in head_set:
            continue
        if (
            detect_ornaments
            and _is_grace_candidate(segment, i, strict_audio_only=False)
            and (i + 1) in head_set
        ):
            segment[i].lyric = None
            segment[i].lyric_melisma = False
            segment[i].ornament = "grace_before"
            grace_count += 1
        elif i > first_head:
            segment[i].lyric = None
            segment[i].lyric_melisma = True
            segment[i].ornament = None
        else:
            # Unassigned note before the first syllable head (pickup scoop).
            if detect_ornaments and _is_grace_candidate(segment, i, strict_audio_only=False):
                segment[i].lyric = None
                segment[i].lyric_melisma = False
                segment[i].ornament = "grace_before"
                grace_count += 1
            else:
                segment[i].lyric = None
                segment[i].lyric_melisma = False
                segment[i].ornament = None

    return m, grace_count


def _partition_plain_phrases(notes: list[ScoreNote], line_count: int) -> list[list[ScoreNote]]:
    """Split notes into up to line_count phrases using the largest inter-note silence gaps."""
    if not notes or line_count <= 1:
        return [notes] if notes else []
    gaps = [
        (notes[i + 1].source_start_ms - notes[i].source_end_ms, i + 1)
        for i in range(len(notes) - 1)
    ]
    significant = [item for item in gaps if item[0] >= 350]
    if len(significant) < line_count - 1:
        return [notes]
    significant.sort(key=lambda item: item[0], reverse=True)
    cut_points = sorted(idx for _, idx in significant[: line_count - 1])
    phrases: list[list[ScoreNote]] = []
    start = 0
    for cut in cut_points:
        phrases.append(notes[start:cut])
        start = cut
    phrases.append(notes[start:])
    return phrases


def _repair_timed_syllables(syllables: list[TimedSyllable]) -> list[TimedSyllable]:
    """Repair common ASR forced-alignment edge artifacts (interlude drag & collapsed runs)."""
    if len(syllables) < 2:
        return syllables
    repaired = list(syllables)

    # 1. Interlude drag: last syllable(s) of a line pulled across a >= 3.5s silence
    # right up against the start of the next line.
    for idx in range(1, len(repaired)):
        cur = repaired[idx]
        prev = repaired[idx - 1]
        if cur.line_index == prev.line_index and cur.start_ms - prev.end_ms >= 3_500:
            next_is_new_line = (
                idx + 1 < len(repaired)
                and repaired[idx + 1].line_index != cur.line_index
                and abs(repaired[idx + 1].start_ms - cur.end_ms) <= 1_000
            )
            if next_is_new_line or idx == len(repaired) - 1:
                snapped_start = prev.end_ms
                repaired[idx] = TimedSyllable(
                    text=cur.text,
                    start_ms=snapped_start,
                    end_ms=snapped_start + 500,
                    line_index=cur.line_index,
                    is_line_start=cur.is_line_start,
                )

    # 2. Collapsed zero-duration runs (Whisper occasionally squishes a rapid half-line
    # into <= 30ms/char right before a later anchor, leaving a multi-second gap before it).
    idx = 0
    while idx < len(repaired):
        run_end = idx
        while (
            run_end < len(repaired)
            and repaired[run_end].end_ms - repaired[run_end].start_ms <= 25
            and repaired[run_end].line_index == repaired[idx].line_index
        ):
            run_end += 1
        run_len = run_end - idx
        if run_len >= 2:
            # Include up to 2 immediately preceding syllables of the same line if they were
            # also squished right against this collapsed block after a large gap.
            block_start = idx
            while (
                block_start > 0
                and repaired[block_start - 1].line_index == repaired[idx].line_index
                and repaired[idx].start_ms - repaired[block_start - 1].start_ms <= 450
            ):
                block_start -= 1
            prev_end = repaired[block_start - 1].end_ms if block_start > 0 else 0
            anchor_end = repaired[run_end - 1].end_ms
            avail_gap = anchor_end - prev_end
            block_len = run_end - block_start
            if avail_gap >= max(1_200, block_len * 180):
                spread_ms = min(avail_gap - 300, block_len * 340)
                start_anchor = anchor_end - spread_ms
                for offset in range(block_len):
                    item = repaired[block_start + offset]
                    s0 = start_anchor + round(spread_ms * offset / block_len)
                    s1 = start_anchor + round(spread_ms * (offset + 1) / block_len)
                    repaired[block_start + offset] = TimedSyllable(
                        text=item.text,
                        start_ms=s0,
                        end_ms=max(s0 + 1, s1),
                        line_index=item.line_index,
                        is_line_start=item.is_line_start,
                    )
        idx = max(idx + 1, run_end)

    return repaired


def _extract_asr_timed_syllables(asr_alignment: dict[str, object]) -> list[TimedSyllable]:
    """Extract TimedSyllable list with line boundaries from worker ASR output."""
    raw_lines = asr_alignment.get("lines")
    if isinstance(raw_lines, list) and raw_lines:
        extracted: list[TimedSyllable] = []
        for line_idx, line in enumerate(raw_lines):
            if not isinstance(line, dict):
                continue
            line_syls = line.get("syllables")
            if not isinstance(line_syls, list):
                continue
            first_in_line = True
            for item in line_syls:
                if not isinstance(item, dict) or not item.get("text"):
                    continue
                extracted.append(
                    TimedSyllable(
                        text=str(item["text"]),
                        start_ms=int(item["start_ms"]),
                        end_ms=int(item["end_ms"]),
                        line_index=line_idx,
                        is_line_start=first_in_line,
                    )
                )
                first_in_line = False
        if extracted:
            return _repair_timed_syllables(extracted)

    raw_syllables = asr_alignment.get("syllables")
    if isinstance(raw_syllables, list) and raw_syllables:
        extracted = [
            TimedSyllable(
                text=str(item["text"]),
                start_ms=int(item["start_ms"]),
                end_ms=int(item["end_ms"]),
                line_index=int(item.get("line_index", 0)),
                is_line_start=bool(item.get("is_line_start", False)),
            )
            for item in raw_syllables
            if isinstance(item, dict) and item.get("text")
        ]
        return _repair_timed_syllables(extracted)
    return []


def _partition_quantized_duration(
    total_dur: float, weights: list[int], grid: float
) -> list[float]:
    """Partition total_dur into len(weights) positive durations summing exactly to total_dur."""
    k = len(weights)
    if k <= 1:
        return [total_dur]
    total_w = max(1, sum(weights))
    # Prefer the project grid (e.g. 0.25) when possible, falling back to 0.125 (32nd note).
    if total_dur >= k * grid - 1e-8:
        step = grid
    elif total_dur >= k * 0.125 - 1e-8:
        step = 0.125
    else:
        step = total_dur / k
    if step <= 0:
        return [total_dur / k] * k

    raw_durs = [max(step, round((total_dur * w / total_w) / step) * step) for w in weights]
    diff = round(total_dur - sum(raw_durs), 8)
    while abs(diff) >= step / 2:
        if diff > 0:
            idx = max(range(k), key=lambda i: weights[i])
            raw_durs[idx] = round(raw_durs[idx] + step, 8)
            diff = round(diff - step, 8)
        else:
            shrinkable = [i for i in range(k) if raw_durs[i] - step >= step - 1e-8]
            if not shrinkable:
                break
            idx = max(shrinkable, key=lambda i: raw_durs[i])
            raw_durs[idx] = round(raw_durs[idx] - step, 8)
            diff = round(diff + step, 8)
    residual = round(total_dur - sum(raw_durs), 8)
    if abs(residual) > 1e-8 and raw_durs[-1] + residual > 1e-6:
        raw_durs[-1] = round(raw_durs[-1] + residual, 8)
    return raw_durs


def _restore_merged_raw_notes_for_asr(
    project: ScoreProject,
    syllables: list[TimedSyllable],
) -> int:
    """Un-stitch unedited merged same-pitch model notes when ASR confirms >= 2 syllables inside.

    This recovers repeated-pitch syllables (e.g. two 16th notes on the same degree) that melody
    stitching previously merged, without touching user-edited notes or creating beat overlaps.
    """
    if not project.raw_notes or not syllables or not project.notes:
        return 0

    raw_by_source: dict[str, ScoreNote] = {}
    for rn in project.raw_notes:
        if rn.source_note_ids:
            raw_by_source.setdefault(rn.source_note_ids[0], rn)
    if not raw_by_source:
        return 0

    # Group ASR syllables by line to check phrase-level note deficit.
    line_ranges: dict[int, tuple[int, int, int]] = {}
    by_line: dict[int, list[TimedSyllable]] = {}
    for s in syllables:
        by_line.setdefault(s.line_index, []).append(s)
    for line_idx, items in by_line.items():
        line_ranges[line_idx] = (items[0].start_ms, items[-1].end_ms, len(items))

    existing_ids = {note.id for note in project.notes}
    grid = max(0.125, min(0.25, project.quantization.grid or 0.25))

    ordered = sorted(
        project.notes, key=lambda note: (note.quantized_start, note.source_start_ms, note.id)
    )
    new_notes: list[ScoreNote] = []
    perf_replacements: dict[str, list[PerformanceNote]] = {}
    restored_count = 0

    for note in ordered:
        if (
            note.origin != "model"
            or len(note.source_note_ids) != 1
            or "+" not in note.source_note_ids[0]
        ):
            new_notes.append(note)
            continue

        part_ids = [pid for pid in note.source_note_ids[0].split("+") if pid]
        parts = [raw_by_source[pid] for pid in part_ids if pid in raw_by_source]
        if len(parts) < 2:
            new_notes.append(note)
            continue
        parts.sort(key=lambda item: item.source_start_ms)

        # Count distinct ASR syllables whose center/onset falls inside this merged note.
        overlapping_syls = [
            s
            for s in syllables
            if (
                note.source_start_ms - 80 <= (s.start_ms + s.end_ms) / 2 <= note.source_end_ms + 80
                or note.source_start_ms - 60 <= s.start_ms <= note.source_end_ms - 30
            )
        ]
        # Also check whether the parent line actually has a note deficit (syllables > notes).
        should_split = False
        if len(overlapping_syls) >= 2:
            line_idx = overlapping_syls[0].line_index
            l_start, l_end, l_syl_count = line_ranges[line_idx]
            line_note_count = sum(
                1
                for item in ordered
                if l_start - 250 <= item.source_start_ms <= l_end + 250
            )
            if line_note_count < l_syl_count:
                should_split = True

        if not should_split:
            new_notes.append(note)
            continue

        part_ms = [max(1, p.source_end_ms - p.source_start_ms) for p in parts]
        part_durs = _partition_quantized_duration(note.quantized_duration, part_ms, grid)
        beat_cursor = note.quantized_start
        replacement_perf: list[PerformanceNote] = []

        for k, (part, dur) in enumerate(zip(parts, part_durs, strict=True)):
            candidate_id = part.id
            if candidate_id in existing_ids and candidate_id != note.id:
                candidate_id = f"{note.id}-split-{k}"
            existing_ids.add(candidate_id)
            split_note = ScoreNote(
                id=candidate_id,
                source_start_ms=part.source_start_ms,
                source_end_ms=part.source_end_ms,
                source_note_ids=list(part.source_note_ids),
                pitch_midi=part.pitch_midi,
                confidence=part.confidence,
                quantized_start=round(beat_cursor, 8),
                quantized_duration=round(dur, 8),
                origin="model",
            )
            beat_cursor += dur
            new_notes.append(split_note)
            replacement_perf.append(
                PerformanceNote(
                    id=candidate_id,
                    source_start_ms=part.source_start_ms,
                    source_end_ms=part.source_end_ms,
                    source_note_ids=list(part.source_note_ids),
                    pitch_midi=part.pitch_midi,
                    confidence=part.confidence,
                    origin="model",
                )
            )
        perf_replacements[note.id] = replacement_perf
        restored_count += len(parts) - 1

    if restored_count > 0:
        project.notes = new_notes
        if project.performance_notes is not None:
            new_perf: list[PerformanceNote] = []
            for perf in project.performance_notes:
                if perf.id in perf_replacements:
                    new_perf.extend(perf_replacements[perf.id])
                else:
                    new_perf.append(perf)
            project.performance_notes = new_perf
    return restored_count


def _align_timed_syllables_dp(
    notes: list[ScoreNote],
    syllables: list[TimedSyllable],
    *,
    detect_ornaments: bool,
) -> tuple[int, int, dict[str, list[TimedSyllable]]]:
    """Globally align acoustically timestamped syllables to ScoreNotes without cumulative drift."""
    n = len(notes)
    m = len(syllables)
    if n == 0 or m == 0:
        return 0, 0, {}

    head_scores = [_syllable_head_score(notes, i) for i in range(n)]
    prev_gaps = [
        (notes[i].source_start_ms - notes[i - 1].source_end_ms) if i > 0 else 10_000
        for i in range(n)
    ]
    next_gaps = [
        (notes[i + 1].source_start_ms - notes[i].source_end_ms) if i + 1 < n else 10_000
        for i in range(n)
    ]
    skip_note_pen = -0.12
    # High skip_syl_pen prevents casually dropping real characters inside sung phrases,
    # while time_score drops below it for genuine unsung sections (>4.5s away).
    skip_syl_pen = -8.5

    # dp[j][i] = best score aligning syllables[:j] with notes[:i]
    # move: 0 = match (j-1, i-1), 1 = skip note (j, i-1), 2 = skip syllable (j-1, i)
    dp = [[0.0] * (n + 1) for _ in range(m + 1)]
    move = [[0] * (n + 1) for _ in range(m + 1)]

    for i in range(1, n + 1):
        dp[0][i] = i * skip_note_pen
        move[0][i] = 1
    for j in range(1, m + 1):
        dp[j][0] = j * skip_syl_pen
        move[j][0] = 2

    for j in range(1, m + 1):
        syl = syllables[j - 1]
        s_start = syl.start_ms
        s_end = syl.end_ms
        is_line_start = syl.is_line_start
        dp_j = dp[j]
        dp_prev = dp[j - 1]
        move_j = move[j]
        for i in range(1, n + 1):
            note = notes[i - 1]
            dt = abs(note.source_start_ms - s_start)
            # If the note starts inside a sustained syllable's span, cap effective offset.
            if s_start <= note.source_start_ms <= s_end + 150:
                dt = min(dt, 450)

            if dt <= 200:
                time_score = 3.8 - dt / 100.0
            elif dt <= 800:
                time_score = 1.8 - (dt - 200.0) / 300.0
            elif dt <= 2_400:
                time_score = -0.2 - (dt - 800.0) / 550.0
            else:
                time_score = -3.1 - min(9.5, (dt - 2_400.0) / 320.0)

            overlap = (
                0.75
                if min(note.source_end_ms, s_end) > max(note.source_start_ms, s_start)
                else 0.0
            )

            boundary_bonus = 0.0
            if is_line_start:
                if prev_gaps[i - 1] >= 280 and dt <= 1_200:
                    boundary_bonus += 1.5
                # Strongly prevent a new line's first character from jumping backward across a
                # rest onto the trailing note(s) of the previous continuous phrase.
                if (
                    note.source_end_ms + 300 < s_start
                    and prev_gaps[i - 1] < 250
                    and (next_gaps[i - 1] >= 300 or note.source_end_ms + 800 < s_start)
                ):
                    boundary_bonus -= 7.5

            match_val = (
                dp_prev[i - 1]
                + time_score
                + overlap
                + boundary_bonus
                + 0.42 * head_scores[i - 1]
            )
            skip_note_val = dp_j[i - 1] + skip_note_pen
            skip_syl_val = dp_prev[i] + skip_syl_pen

            if match_val >= skip_note_val and match_val >= skip_syl_val:
                dp_j[i] = match_val
                move_j[i] = 0
            elif skip_note_val >= skip_syl_val:
                dp_j[i] = skip_note_val
                move_j[i] = 1
            else:
                dp_j[i] = skip_syl_val
                move_j[i] = 2

    matched_pairs: list[tuple[int, int]] = []
    j, i = m, n
    while j > 0 and i > 0:
        step = move[j][i]
        if step == 0:
            matched_pairs.append((j - 1, i - 1))
            j -= 1
            i -= 1
        elif step == 1:
            i -= 1
        else:
            j -= 1
    matched_pairs.reverse()

    syl_to_note: dict[int, int] = {syl_idx: note_idx for syl_idx, note_idx in matched_pairs}
    note_syls: dict[int, list[int]] = {}
    for syl_idx, note_idx in matched_pairs:
        note_syls.setdefault(note_idx, []).append(syl_idx)

    # Zero-drop recovery: any syllable skipped inside a sung phrase (because notes < syllables)
    # is placed onto an unassigned note in its strict chronological window, or attached onto the
    # note whose time span covers it, so no character is silently eaten.
    for syl_idx in range(m):
        if syl_idx in syl_to_note:
            continue
        syl = syllables[syl_idx]
        syl_mid = (syl.start_ms + syl.end_ms) / 2.0

        prev_note: int | None = None
        for k in range(syl_idx - 1, -1, -1):
            if k in syl_to_note:
                prev_note = syl_to_note[k]
                break
        next_note: int | None = None
        for k in range(syl_idx + 1, m):
            if k in syl_to_note:
                next_note = syl_to_note[k]
                break

        lo = prev_note if prev_note is not None else 0
        hi = next_note if next_note is not None else n - 1
        if lo > hi:
            continue

        # Skip genuine unsung verses far away from any note in the window.
        best_dist = min(
            min(
                abs(notes[idx].source_start_ms - syl.start_ms),
                abs((notes[idx].source_start_ms + notes[idx].source_end_ms) / 2.0 - syl_mid),
            )
            for idx in range(lo, hi + 1)
        )
        if best_dist > 3_000:
            continue

        # 1. Prefer an unassigned note strictly between prev_note and next_note.
        strict_lo = (prev_note + 1) if prev_note is not None else 0
        strict_hi = (next_note - 1) if next_note is not None else n - 1
        empty_candidates = [
            idx
            for idx in range(strict_lo, strict_hi + 1)
            if idx not in note_syls
            and abs(notes[idx].source_start_ms - syl.start_ms) <= 2_500
        ]
        if empty_candidates:
            chosen = min(
                empty_candidates,
                key=lambda idx: abs(notes[idx].source_start_ms - syl.start_ms),
            )
        else:
            # 2. True note deficit (notes < syllables): attach to the best covering note.
            def _cover_key(
                idx: int, s_start: int = syl.start_ms, s_end: int = syl.end_ms, mid: float = syl_mid
            ) -> tuple[int, float]:
                note = notes[idx]
                overlaps = (
                    0 if min(note.source_end_ms, s_end) > max(note.source_start_ms, s_start) else 1
                )
                dist = abs((note.source_start_ms + note.source_end_ms) / 2.0 - mid)
                return (overlaps, dist)

            chosen = min(range(lo, hi + 1), key=_cover_key)

        syl_to_note[syl_idx] = chosen
        note_syls.setdefault(chosen, []).append(syl_idx)

    matched_note_indices: set[int] = set()
    assigned_syllables = 0
    note_to_timed: dict[str, list[TimedSyllable]] = {}
    for note_idx, syl_indices in note_syls.items():
        syl_indices.sort()
        items = [syllables[k] for k in syl_indices]
        notes[note_idx].lyric = _join_syllable_texts([item.text for item in items])
        notes[note_idx].lyric_melisma = False
        notes[note_idx].ornament = None
        matched_note_indices.add(note_idx)
        assigned_syllables += len(syl_indices)
        note_to_timed[notes[note_idx].id] = items

    first_matched = min(matched_note_indices) if matched_note_indices else n
    grace_count = 0
    for idx in range(n):
        if idx in matched_note_indices:
            continue
        if (
            detect_ornaments
            and _is_grace_candidate(notes, idx, strict_audio_only=False)
            and (idx + 1) in matched_note_indices
        ):
            notes[idx].lyric = None
            notes[idx].lyric_melisma = False
            notes[idx].ornament = "grace_before"
            grace_count += 1
        elif idx > first_matched:
            prev_gap = notes[idx].source_start_ms - notes[idx - 1].source_end_ms
            if prev_gap <= 500:
                notes[idx].lyric = None
                notes[idx].lyric_melisma = True
                notes[idx].ornament = None
    return assigned_syllables, grace_count, note_to_timed


def _split_multi_syllable_notes(
    project: ScoreProject,
    asr_note_syllables: dict[str, list[TimedSyllable]] | None = None,
) -> int:
    """Split unedited model notes that carry 2+ syllables into 1-syllable-per-note entries."""
    if not project.notes:
        return 0
    ordered = sorted(
        project.notes, key=lambda note: (note.quantized_start, note.source_start_ms, note.id)
    )
    existing_ids = {note.id for note in ordered}
    grid = max(0.125, min(0.25, project.quantization.grid or 0.25))
    new_notes: list[ScoreNote] = []
    perf_replacements: dict[str, list[PerformanceNote]] = {}
    added_count = 0

    for note in ordered:
        if note.origin != "model" or not note.lyric:
            new_notes.append(note)
            continue
        asr_items = (asr_note_syllables or {}).get(note.id)
        syl_texts = (
            [item.text for item in asr_items]
            if asr_items and len(asr_items) >= 2
            else list(tokenize_syllables(note.lyric))
        )
        k = len(syl_texts)
        if k < 2 or note.quantized_duration < 0.125 * k - 1e-6:
            new_notes.append(note)
            continue

        weights = (
            [max(40, item.end_ms - item.start_ms) for item in asr_items]
            if asr_items and len(asr_items) == k
            else [1] * k
        )
        part_durs = _partition_quantized_duration(note.quantized_duration, weights, grid)
        total_w = max(1, sum(weights))
        total_ms = max(k, note.source_end_ms - note.source_start_ms)

        beat_cursor = note.quantized_start
        ms_cursor = note.source_start_ms
        replacement_perf: list[PerformanceNote] = []

        for idx, (text, dur, w) in enumerate(zip(syl_texts, part_durs, weights, strict=True)):
            if idx == k - 1:
                part_end_ms = max(ms_cursor + 1, note.source_end_ms)
            else:
                part_end_ms = max(ms_cursor + 1, ms_cursor + round(total_ms * w / total_w))
            if idx == 0:
                candidate_id = note.id
            else:
                candidate_id = f"{note.id}-syl-{idx}"
                while candidate_id in existing_ids:
                    candidate_id += "x"
                existing_ids.add(candidate_id)

            split_note = ScoreNote(
                id=candidate_id,
                source_start_ms=ms_cursor,
                source_end_ms=part_end_ms,
                source_note_ids=list(note.source_note_ids),
                pitch_midi=note.pitch_midi,
                confidence=note.confidence,
                quantized_start=round(beat_cursor, 8),
                quantized_duration=round(dur, 8),
                origin="model",
                lyric=text,
                lyric_melisma=False,
                ornament=None,
            )
            new_notes.append(split_note)
            replacement_perf.append(
                PerformanceNote(
                    id=candidate_id,
                    source_start_ms=ms_cursor,
                    source_end_ms=part_end_ms,
                    source_note_ids=list(note.source_note_ids),
                    pitch_midi=note.pitch_midi,
                    confidence=note.confidence,
                    origin="model",
                )
            )
            beat_cursor += dur
            ms_cursor = part_end_ms

        perf_replacements[note.id] = replacement_perf
        added_count += k - 1

    if added_count > 0:
        project.notes = new_notes
        if project.performance_notes is not None:
            new_perf: list[PerformanceNote] = []
            for perf in project.performance_notes:
                if perf.id in perf_replacements:
                    new_perf.extend(perf_replacements[perf.id])
                else:
                    new_perf.append(perf)
            project.performance_notes = new_perf
    return added_count


def _merge_same_pitch_melisma_notes(project: ScoreProject) -> int:
    """Merge contiguous same-pitch melisma continuations back into the preceding syllable note.

    Different-pitch melismas (true pitch turns/runs) are always preserved intact.
    """
    if len(project.notes) < 2:
        return 0
    ordered = sorted(
        project.notes, key=lambda note: (note.quantized_start, note.source_start_ms, note.id)
    )
    merged_notes: list[ScoreNote] = []
    removed_ids: set[str] = set()
    perf_updates: dict[str, tuple[int, list[str]]] = {}
    merged_count = 0

    for note in ordered:
        if merged_notes:
            prev = merged_notes[-1]
            audio_gap = note.source_start_ms - prev.source_end_ms
            beat_gap = note.quantized_start - (prev.quantized_start + prev.quantized_duration)
            can_merge = (
                note.origin == "model"
                and prev.origin == "model"
                and note.lyric_melisma
                and note.lyric is None
                and note.ornament is None
                and prev.ornament is None
                and (prev.lyric is not None or prev.lyric_melisma)
                and prev.pitch_midi == note.pitch_midi
                and -30 <= audio_gap <= 80
                and -1e-6 <= beat_gap <= 0.125 + 1e-6
            )
            if can_merge:
                prev.source_end_ms = max(prev.source_end_ms, note.source_end_ms)
                prev.quantized_duration = round(
                    (note.quantized_start + note.quantized_duration) - prev.quantized_start, 8
                )
                for sid in note.source_note_ids:
                    if sid not in prev.source_note_ids:
                        prev.source_note_ids.append(sid)
                removed_ids.add(note.id)
                perf_updates[prev.id] = (prev.source_end_ms, list(prev.source_note_ids))
                merged_count += 1
                continue
        merged_notes.append(note)

    if merged_count > 0:
        project.notes = merged_notes
        if project.performance_notes is not None:
            new_perf: list[PerformanceNote] = []
            for perf in project.performance_notes:
                if perf.id in removed_ids:
                    continue
                if perf.id in perf_updates:
                    end_ms, sids = perf_updates[perf.id]
                    new_perf.append(
                        perf.model_copy(
                            update={"source_end_ms": end_ms, "source_note_ids": sids}
                        )
                    )
                else:
                    new_perf.append(perf)
            project.performance_notes = new_perf
    return merged_count


def align_project_lyrics(
    project: ScoreProject,
    raw_text: str,
    *,
    detect_ornaments: bool = True,
    adjust_notes: bool = True,
    clear_existing: bool = False,
    asr_alignment: dict[str, object] | None = None,
) -> ScoreProject:
    """Parse LRC or plain lyrics, align syllables to notes, and optionally flag grace notes."""
    ordered = sorted(
        project.notes, key=lambda note: (note.quantized_start, note.source_start_ms, note.id)
    )
    for note in ordered:
        note.lyric = None
        note.lyric_melisma = False
        note.ornament = None

    if clear_existing or (not raw_text.strip() and not detect_ornaments):
        project.lyrics_source = None
        project.pipeline.append(
            PipelineStep(
                stage="lyrics_alignment",
                version="1",
                parameters={"action": "clear"},
            )
        )
        return project

    if not raw_text.strip():
        # Pure-audio conservative grace-note detection without lyrics.
        grace_count = 0
        for idx in range(len(ordered) - 1):
            if _is_grace_candidate(ordered, idx, strict_audio_only=True) and (
                ordered[idx + 1].ornament is None
            ):
                ordered[idx].ornament = "grace_before"
                grace_count += 1
        project.lyrics_source = LyricsSource(
            raw_text="",
            format="plain",
            method="audio_ornament_only",
            matched_syllables=0,
            total_syllables=0,
            detected_grace_notes=grace_count,
        )
        project.pipeline.append(
            PipelineStep(
                stage="lyrics_alignment",
                version="1",
                parameters={"method": "audio_ornament_only", "detected_grace_notes": grace_count},
            )
        )
        return project

    parsed = parse_lyrics(raw_text)
    matched = 0
    grace_count = 0
    generated_lrc: str | None = None
    asr_model: str | None = None

    timed_syllables = (
        _extract_asr_timed_syllables(asr_alignment) if isinstance(asr_alignment, dict) else []
    )
    asr_note_syllables: dict[str, list[TimedSyllable]] | None = None
    restored_notes = 0
    split_notes = 0
    merged_melisma_notes = 0

    if timed_syllables and ordered:
        if adjust_notes:
            restored_notes = _restore_merged_raw_notes_for_asr(project, timed_syllables)
            if restored_notes > 0:
                ordered = sorted(
                    project.notes,
                    key=lambda note: (note.quantized_start, note.source_start_ms, note.id),
                )
        matched, grace_count, asr_note_syllables = _align_timed_syllables_dp(
            ordered, timed_syllables, detect_ornaments=detect_ornaments
        )
        generated_lrc = (
            str(asr_alignment.get("generated_lrc") or "") or None if asr_alignment else None
        )
        asr_model = str(asr_alignment.get("model") or "") or None if asr_alignment else None
        method = "whisper_forced_align_dp"
    elif parsed.fmt == "lrc" and parsed.lines and ordered:
        # Assign each note to its timed LRC line window (with 200ms early-tag tolerance).
        margin_ms = 200
        buckets: list[list[ScoreNote]] = [[] for _ in parsed.lines]
        times = [line.time_ms or 0 for line in parsed.lines]
        for note in ordered:
            t = note.source_start_ms
            if t < times[0] - 1_500:
                continue
            line_idx = 0
            for idx, start_ms in enumerate(times):
                if t >= start_ms - margin_ms:
                    line_idx = idx
                else:
                    break
            buckets[line_idx].append(note)

        for bucket, line in zip(buckets, parsed.lines, strict=True):
            seg_matched, seg_grace = _align_segment_dp(
                bucket, line.syllables, detect_ornaments=detect_ornaments
            )
            matched += seg_matched
            grace_count += seg_grace
        method = "lrc_dp"
    elif parsed.lines and ordered:
        phrases = _partition_plain_phrases(ordered, len(parsed.lines))
        if len(phrases) == len(parsed.lines):
            for phrase, line in zip(phrases, parsed.lines, strict=True):
                seg_matched, seg_grace = _align_segment_dp(
                    phrase, line.syllables, detect_ornaments=detect_ornaments
                )
                matched += seg_matched
                grace_count += seg_grace
            method = "plain_phrase_dp"
        else:
            all_syllables = tuple(s for line in parsed.lines for s in line.syllables)
            matched, grace_count = _align_segment_dp(
                ordered, all_syllables, detect_ornaments=detect_ornaments
            )
            method = "plain_global_dp"
    else:
        method = "empty"

    if adjust_notes and project.notes:
        split_notes = _split_multi_syllable_notes(project, asr_note_syllables)
        merged_melisma_notes = _merge_same_pitch_melisma_notes(project)

    project.lyrics_source = LyricsSource(
        raw_text=raw_text,
        format="lrc" if parsed.fmt == "lrc" else "plain",
        method=method,
        matched_syllables=matched,
        total_syllables=parsed.total_syllables,
        detected_grace_notes=grace_count,
        generated_lrc=generated_lrc,
        asr_model=asr_model,
    )
    project.pipeline.append(
        PipelineStep(
            stage="lyrics_alignment",
            version="1",
            parameters={
                "format": parsed.fmt,
                "method": method,
                "matched_syllables": matched,
                "total_syllables": parsed.total_syllables,
                "detected_grace_notes": grace_count,
                "detect_ornaments": detect_ornaments,
                "adjust_notes": adjust_notes,
                "restored_notes": restored_notes,
                "split_notes": split_notes,
                "merged_melisma_notes": merged_melisma_notes,
            },
        )
    )
    return project
