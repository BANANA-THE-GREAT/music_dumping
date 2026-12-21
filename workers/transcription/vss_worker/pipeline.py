import math
import statistics
import time
from pathlib import Path
from uuid import uuid4

from vss_worker.adapters import (
    AudioNormalizer,
    DetectedNote,
    EvidenceTranscriber,
    MelodyTranscriber,
    Progress,
    VocalSeparator,
)
from vss_worker.melody import quantized_notes, refine_melody


def _read_mono_rms_frames(audio_path: Path, frame_ms: int = 20) -> tuple[list[float], int]:
    """Return 20ms RMS frame energies and duration_ms for a WAV/audio file."""
    try:
        import soundfile as sf  # type: ignore[import-not-found]

        samples, sample_rate = sf.read(audio_path, always_2d=False, dtype="float32")
        if getattr(samples, "ndim", 1) > 1:
            samples = samples.mean(axis=1)
        frame_size = max(1, int(sample_rate * frame_ms / 1000))
        energies = [
            float((frame * frame).mean() ** 0.5)
            for frame in (
                samples[start : start + frame_size]
                for start in range(0, len(samples), frame_size)
            )
            if len(frame)
        ]
        return energies, round(len(samples) / sample_rate * 1000)
    except Exception:
        pass
    try:
        import array
        import wave

        with wave.open(str(audio_path), "rb") as wav:
            channels = wav.getnchannels()
            sample_width = wav.getsampwidth()
            sample_rate = wav.getframerate()
            frame_count = wav.getnframes()
            if sample_width != 2 or sample_rate <= 0 or frame_count <= 0:
                return [], 0
            pcm = array.array("h")
            pcm.frombytes(wav.readframes(frame_count))
        mono = (
            [
                sum(pcm[i : i + channels]) / (channels * 32768.0)
                for i in range(0, len(pcm), channels)
            ]
            if channels > 1
            else [value / 32768.0 for value in pcm]
        )
        frame_size = max(1, int(sample_rate * frame_ms / 1000))
        energies = []
        for start in range(0, len(mono), frame_size):
            chunk = mono[start : start + frame_size]
            if chunk:
                energies.append(math.sqrt(sum(v * v for v in chunk) / len(chunk)))
        return energies, round(len(mono) / sample_rate * 1000)
    except Exception:
        return [], 0


def _filter_low_energy_notes(
    vocal_path: Path, notes: list[DetectedNote]
) -> tuple[list[DetectedNote], int]:
    """Drop ghost notes detected in near-silent Demucs intro/interlude bleed regions."""
    if not notes or not vocal_path.exists():
        return notes, 0
    energies, duration_ms = _read_mono_rms_frames(vocal_path)
    if not energies or duration_ms < 200:
        return notes, 0
    active = sorted(energy for energy in energies if energy > 1e-4)
    if not active:
        return notes, 0
    p95 = active[min(len(active) - 1, int(len(active) * 0.95))]
    gate = max(0.004, p95 * 0.05)
    kept: list[DetectedNote] = []
    for note in notes:
        start_frame = max(0, min(len(energies) - 1, int(note.start_seconds * 50)))
        end_frame = max(start_frame + 1, min(len(energies), int(note.end_seconds * 50)))
        window = sorted(energies[start_frame:end_frame])
        note_energy = window[min(len(window) - 1, int(len(window) * 0.75))] if window else 0.0
        if note_energy >= gate:
            kept.append(note)
    return kept, len(notes) - len(kept)


def _transcription_diagnostics(vocal_path: Path, notes: list[DetectedNote]) -> dict[str, object]:
    try:
        import soundfile as sf

        samples, sample_rate = sf.read(vocal_path, always_2d=False, dtype="float32")
        if getattr(samples, "ndim", 1) > 1:
            samples = samples.mean(axis=1)
        frame_size = max(1, int(sample_rate * 0.02))
        energies = [
            float((frame * frame).mean() ** 0.5)
            for frame in (
                samples[start : start + frame_size] for start in range(0, len(samples), frame_size)
            )
            if len(frame)
        ]
        peak = max(energies, default=0.0)
        threshold = max(0.003, peak * 0.08)
        first_loud = next(
            (index for index, energy in enumerate(energies) if energy >= threshold), len(energies)
        )
        leading_silence_ms = round(first_loud * 20)
        low_energy_notes = (
            [
                note
                for note in notes
                if note.start_seconds < len(samples) / sample_rate
                and energies[min(len(energies) - 1, max(0, int(note.start_seconds * 50)))]
                < threshold
            ]
            if energies
            else []
        )
        leading_notes = [note for note in notes if note.start_seconds * 1000 < leading_silence_ms]
        return {
            "input_duration_ms": round(len(samples) / sample_rate * 1000),
            "leading_silence_ms": leading_silence_ms,
            "low_energy_threshold": round(threshold, 6),
            "notes_in_leading_silence": len(leading_notes),
            "low_energy_note_count": len(low_energy_notes),
        }
    except Exception:
        return {
            "input_duration_ms": round(max((note.end_seconds for note in notes), default=0) * 1000),
            "leading_silence_ms": 0,
            "low_energy_threshold": 0,
            "notes_in_leading_silence": 0,
            "low_energy_note_count": 0,
        }


def _runtime_device(adapter: object) -> str:
    device = getattr(adapter, "device", None)
    return device if isinstance(device, str) else "worker-default"


def _circular_coherence(times: list[float], step: float) -> tuple[float, float]:
    """Return (coherence R in [0, 1], phase offset in [0, step)) on a periodic grid."""
    if not times or step <= 0:
        return 0.0, 0.0
    two_pi_over_step = 2.0 * math.pi / step
    cos_sum = sum(math.cos(t * two_pi_over_step) for t in times)
    sin_sum = sum(math.sin(t * two_pi_over_step) for t in times)
    coherence = math.hypot(cos_sum, sin_sum) / len(times)
    phase_fraction = (math.atan2(sin_sum, cos_sum) / (2.0 * math.pi)) % 1.0
    return coherence, phase_fraction * step


def _extract_audio_beats(audio_path: Path | None) -> tuple[float | None, list[float]]:
    """Run full-mix beat tracking via librosa when available on a real audio file."""
    if audio_path is None or not audio_path.exists():
        return None, []
    try:
        import librosa  # type: ignore[import-not-found]
        import soundfile as sf

        samples, sample_rate = sf.read(audio_path, always_2d=False, dtype="float32")
        if getattr(samples, "ndim", 1) > 1:
            samples = samples.mean(axis=1)
        if len(samples) < sample_rate * 3:
            return None, []
        target_sr = 22050
        if sample_rate != target_sr:
            samples = librosa.resample(samples, orig_sr=sample_rate, target_sr=target_sr)
        onset_env = librosa.onset.onset_strength(y=samples, sr=target_sr)
        tempo, beat_frames = librosa.beat.beat_track(
            onset_envelope=onset_env, sr=target_sr, trim=False
        )
        tempo_value = float(tempo[0]) if getattr(tempo, "ndim", 0) > 0 else float(tempo)
        beat_times = [float(t) for t in librosa.frames_to_time(beat_frames, sr=target_sr)]
        if not math.isfinite(tempo_value) or tempo_value <= 0 or len(beat_times) < 4:
            return None, []
        while tempo_value < 65:
            tempo_value *= 2
        while tempo_value > 175:
            tempo_value /= 2
        return tempo_value, beat_times
    except Exception:
        return None, []


def _estimate_bpm_median(notes: list[DetectedNote]) -> float:
    onsets = sorted({note.start_seconds for note in notes})
    intervals = [
        right - left for left, right in zip(onsets, onsets[1:], strict=False) if right - left > 0.1
    ]
    if not intervals:
        return 120.0
    bpm = 60 / statistics.median(intervals)
    while bpm < 70:
        bpm *= 2
    while bpm > 180:
        bpm /= 2
    return round(bpm, 2)


def _estimate_bpm_and_offset(
    notes: list[DetectedNote], audio_path: Path | None = None
) -> tuple[float, int, float, str]:
    """Estimate BPM and beat-0 offset (ms) using audio beats and note-onset phase coherence."""
    onsets = sorted({note.start_seconds for note in notes})
    audio_bpm, audio_beats = _extract_audio_beats(audio_path)

    if len(onsets) < 8 and not audio_beats:
        return _estimate_bpm_median(notes), 0, 0.55, "median_onset_interval"

    def score_bpm(bpm: float) -> float:
        beat_sec = 60.0 / bpm
        pop_prior = math.exp(-0.5 * (math.log2(bpm / 100.0) / 0.45) ** 2)
        if onsets:
            r16, _ = _circular_coherence(onsets, beat_sec / 4.0)
            r8, _ = _circular_coherence(onsets, beat_sec / 2.0)
        else:
            r16, r8 = 0.0, 0.0
        if audio_bpm is not None and audio_beats:
            r_audio, _ = _circular_coherence(audio_beats, beat_sec)
            audio_octave_prior = max(
                math.exp(-0.5 * (math.log2(bpm / ref) / 0.08) ** 2)
                for ref in (audio_bpm, audio_bpm / 2.0, audio_bpm * 2.0)
                if 60.0 <= ref <= 185.0
            )
            coherence = (
                (0.55 * r16 + 0.15 * r8 + 0.30 * r_audio) if onsets else r_audio
            )
            return coherence * (0.35 + 0.65 * audio_octave_prior) * (0.7 + 0.3 * pop_prior)
        return (0.75 * r16 + 0.25 * r8) * pop_prior

    coarse = [(score_bpm(step / 4.0), step / 4.0) for step in range(260, 701)]  # 65.0..175.0
    coarse.sort(reverse=True)
    peaks: list[float] = []
    for _, candidate in coarse:
        if all(abs(candidate - existing) >= 3.0 for existing in peaks):
            peaks.append(candidate)
        if len(peaks) >= 4:
            break

    best_score, best_bpm = -1.0, 120.0
    for peak in peaks:
        low = max(65.0, peak - 0.6)
        high = min(175.0, peak + 0.6)
        steps = int(round((high - low) / 0.02))
        for index in range(steps + 1):
            candidate = low + index * 0.02
            candidate_score = score_bpm(candidate)
            if candidate_score > best_score:
                best_score, best_bpm = candidate_score, candidate

    # Snap near-integer DAW tempos when doing so preserves onset phase coherence.
    nearest_int = round(best_bpm)
    if abs(best_bpm - nearest_int) <= 0.15 and onsets:
        r_best, _ = _circular_coherence(onsets, 60.0 / best_bpm / 4.0)
        r_int, _ = _circular_coherence(onsets, 60.0 / nearest_int / 4.0)
        if r_int >= 0.97 * r_best:
            best_bpm = float(nearest_int)

    best_bpm = round(best_bpm, 2)
    beat_sec = 60.0 / best_bpm
    sixteenth_sec = beat_sec / 4.0
    r16, phase16 = _circular_coherence(onsets, sixteenth_sec) if onsets else (0.0, 0.0)
    r_audio, phase_audio = _circular_coherence(audio_beats, beat_sec) if audio_beats else (0.0, 0.0)

    offset_ms = 0
    if max(r16, r_audio) >= 0.25:
        if onsets:
            best_slot_score = -1.0
            best_offset_sec = phase16
            slot_weights = (1.0, 0.1, 0.7, 0.05)
            for slot_shift in range(4):
                cand_offset = (phase16 + slot_shift * sixteenth_sec) % beat_sec
                slot_score = 0.0
                for t in onsets:
                    slot = round((t - cand_offset) / sixteenth_sec) % 4
                    slot_score += slot_weights[slot]
                slot_score /= len(onsets)
                if audio_beats:
                    # Reward alignment with full-mix beat phase on slot 0.
                    wrapped = (cand_offset - phase_audio + beat_sec / 2) % beat_sec
                    phase_diff = abs(wrapped - beat_sec / 2)
                    audio_align = max(0.0, 1.0 - phase_diff / (beat_sec * 0.25))
                    slot_score = 0.6 * slot_score + 0.4 * audio_align
                if slot_score > best_slot_score:
                    best_slot_score = slot_score
                    best_offset_sec = cand_offset
            offset_ms = round(best_offset_sec * 1000)
        else:
            offset_ms = round(phase_audio * 1000)
        if offset_ms < 15 or offset_ms > round(beat_sec * 1000) - 15:
            offset_ms = 0

    confidence = round(min(0.95, max(0.3, max(r16, r_audio))), 3)
    method = "audio_beat_and_onset_phase" if audio_beats else "onset_phase_coherence"
    return best_bpm, offset_ms, confidence, method


def _estimate_bpm(notes: list[DetectedNote]) -> float:
    bpm, _, _, _ = _estimate_bpm_and_offset(notes)
    return bpm


def _estimate_key(notes: list[DetectedNote]) -> tuple[int, str]:
    if not notes:
        return 0, "major"
    weights = [0.0] * 12
    for note in notes:
        weights[note.pitch_midi % 12] += (note.end_seconds - note.start_seconds) * note.confidence
    major = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
    minor = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
    candidates = [
        (
            sum(weights[(pitch + tonic) % 12] * value for pitch, value in enumerate(profile)),
            tonic,
            mode,
        )
        for mode, profile in (("major", major), ("minor", minor))
        for tonic in range(12)
    ]
    _, tonic, mode = max(candidates)
    return tonic, mode


def estimate_meter(notes: list[DetectedNote]) -> tuple[int, int, float]:
    ordered = sorted(notes, key=lambda note: note.start_seconds)
    if len(ordered) < 6:
        return 4, 4, 0.2
    best: tuple[float, int] = (0.0, 4)
    for period in (2, 3, 4, 6):
        phase_scores = []
        for phase in range(period):
            accented = [
                note.confidence for index, note in enumerate(ordered) if index % period == phase
            ]
            unaccented = [
                note.confidence for index, note in enumerate(ordered) if index % period != phase
            ]
            contrast = statistics.fmean(accented) - statistics.fmean(unaccented)
            phase_scores.append(contrast)
        score = max(phase_scores)
        if score > best[0]:
            best = score, period
    contrast, numerator = best
    if contrast < 0.08:
        return 4, 4, 0.25
    denominator = 8 if numerator == 6 else 4
    confidence = min(0.9, 0.35 + contrast)
    return numerator, denominator, round(confidence, 3)


def build_real_project(
    *,
    upload_id: str,
    file_name: str,
    object_key: str,
    source_path: Path,
    work_dir: Path,
    normalizer: AudioNormalizer,
    separator: VocalSeparator,
    transcriber: MelodyTranscriber,
    evidence_transcriber: EvidenceTranscriber | None = None,
    progress: Progress,
) -> dict[str, object]:
    pipeline_steps: list[dict[str, object]] = []
    progress("preprocessing", 0.1)
    started = time.perf_counter()
    normalized = normalizer.normalize(source_path, work_dir / "normalized.wav")
    pipeline_steps.append(
        {
            "stage": "normalize",
            "version": "1",
            "parameters": {
                "implementation": type(normalizer).__name__,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                "device": "cpu",
            },
        }
    )
    progress("separating", 0.3)
    started = time.perf_counter()
    vocal = separator.separate(normalized, work_dir / "stems")
    pipeline_steps.append(
        {
            "stage": "separate_vocals",
            "version": "1",
            "parameters": {
                "implementation": type(separator).__name__,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                "device": _runtime_device(separator),
            },
        }
    )
    progress("transcribing", 0.65)
    started = time.perf_counter()
    transcription_evidence = None
    active_transcriber: object = transcriber
    if evidence_transcriber is None:
        detected = sorted(transcriber.transcribe(vocal), key=lambda note: note.start_seconds)
    else:
        active_transcriber = evidence_transcriber
        result = evidence_transcriber.transcribe(vocal, work_dir / "evidence")
        detected = sorted(result.notes, key=lambda note: note.start_seconds)
        transcription_evidence = result.transcription_evidence
    detected, energy_filtered = _filter_low_energy_notes(vocal, detected)
    engine_name = type(active_transcriber).__name__
    pipeline_steps.append(
        {
            "stage": "transcribe_notes",
            "version": "1",
            "parameters": {
                "implementation": engine_name,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                "device": _runtime_device(active_transcriber),
                "detected_notes": len(detected),
                "energy_filtered_notes": energy_filtered,
            },
        }
    )
    progress("tracking_beats", 0.76)
    started = time.perf_counter()
    melody = refine_melody(detected)
    bpm, offset_ms, tempo_confidence, tempo_method = _estimate_bpm_and_offset(melody, normalized)
    tonic, mode = _estimate_key(melody)
    numerator, denominator, meter_confidence = estimate_meter(melody)
    pipeline_steps.append(
        {
            "stage": "analyze_music",
            "version": "2",
            "parameters": {
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                "tempo_method": tempo_method,
                "tempo_offset_ms": offset_ms,
                "key_method": "krumhansl_schmuckler",
                "meter_method": "accent_cycle",
                "device": "cpu",
            },
        }
    )
    progress("postprocessing", 0.86)
    notes = quantized_notes(melody, bpm, offset_ms=offset_ms)
    performance_source = quantized_notes(melody, bpm, monophonic=False, offset_ms=offset_ms)
    performance_notes = [
        {
            key: value
            for key, value in note.items()
            if key not in {"quantized_start", "quantized_duration"}
        }
        for note in performance_source
    ]
    pipeline_steps.append(
        {
            "stage": "melody_refinement",
            "version": "1",
            "parameters": {
                "method": "confidence_continuity_viterbi",
                "mode": "balanced",
                "input_notes": len(detected),
                "output_notes": len(notes),
            },
        }
    )
    progress("rendering", 0.96)
    project_id = str(uuid4())
    duration_ms = round(max((note.end_seconds for note in detected), default=0) * 1000)
    base_name = file_name.rsplit(".", 1)[0] or file_name
    return {
        "schema_version": "1.0",
        "project_id": project_id,
        "project_group_id": upload_id,
        "project_name": base_name,
        "score_name": f"{base_name} · {engine_name}",
        "engine": engine_name,
        "source": {
            "file_name": file_name,
            "duration_ms": duration_ms,
            "audio_object_key": object_key,
            "vocal_object_key": f"work/{work_dir.name}/{vocal.relative_to(work_dir).as_posix()}",
        },
        "transcription_input": {
            "variant": "vocal_stem",
            "object_key": f"work/{work_dir.name}/{vocal.relative_to(work_dir).as_posix()}",
            "separator": type(separator).__name__,
        },
        "transcription_diagnostics": _transcription_diagnostics(vocal, detected),
        "analysis": {
            "tempo_map": [{"time_ms": 0, "bpm": bpm}],
            "meter_map": [{"beat": 0, "numerator": numerator, "denominator": denominator}],
            "key_map": [{"beat": 0, "tonic": tonic, "mode": mode}],
            "confidence": {"tempo": tempo_confidence, "meter": meter_confidence, "key": 0.6},
        },
        "notes": notes,
        "performance_notes": performance_notes,
        "quantization": {
            "enabled": True,
            "grid": 0.25,
            "strength": 1.0,
            "offset_ms": offset_ms,
            "conflicts": [],
        },
        "raw_notes": quantized_notes(detected, bpm, monophonic=False, offset_ms=offset_ms),
        "transcription_evidence": transcription_evidence,
        "pipeline": [
            {
                "stage": "audio_to_melody",
                "version": "1.0.0",
                "parameters": {"upload_id": upload_id},
            },
            *pipeline_steps,
        ],
        "revision": 1,
    }
