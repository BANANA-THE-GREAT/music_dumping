from pathlib import Path

from vss_worker.adapters import DetectedNote, EvidenceTranscription
from vss_worker.pipeline import (
    _estimate_bpm_and_offset,
    _filter_low_energy_notes,
    build_real_project,
    estimate_meter,
)


class FakeNormalizer:
    def normalize(self, source: Path, destination: Path) -> Path:
        destination.parent.mkdir(parents=True)
        destination.write_bytes(source.read_bytes())
        return destination


class FakeSeparator:
    device = "cuda"

    def separate(self, source: Path, output_dir: Path) -> Path:
        vocal = output_dir / "vocals.wav"
        vocal.parent.mkdir(parents=True)
        vocal.write_bytes(source.read_bytes())
        return vocal


class FakeTranscriber:
    device = "cpu"

    def transcribe(self, vocal_path: Path) -> list[DetectedNote]:
        assert vocal_path.exists()
        return [
            DetectedNote(0, 0.45, 60, 0.9),
            DetectedNote(0.5, 0.95, 64, 0.8),
            DetectedNote(1, 1.9, 67, 0.95),
        ]


class FakeEvidenceTranscriber:
    device = "cuda"

    def transcribe(self, vocal_path: Path, evidence_dir: Path) -> EvidenceTranscription:
        assert vocal_path.exists()
        evidence_dir.mkdir(parents=True)
        (evidence_dir / "f0.jsonl").write_text("{}\n", encoding="utf-8")
        return EvidenceTranscription(
            notes=[DetectedNote(0.1, 0.5, 60, 1.0, "game-0000", 6000.0)],
            transcription_evidence={
                "note_model": {
                    "name": "GAME medium",
                    "implementation": "fake",
                    "code_revision": "test",
                    "parameters": {},
                },
                "boundary_suggestions": [],
            },
        )


def test_real_pipeline_composes_adapters_and_quantizes(tmp_path: Path) -> None:
    source = tmp_path / "source.mp3"
    source.write_bytes(b"audio")
    stages: list[str] = []
    document = build_real_project(
        upload_id="upload-1",
        file_name="song.mp3",
        object_key="uploads/upload-1/source.mp3",
        source_path=source,
        work_dir=tmp_path / "work",
        normalizer=FakeNormalizer(),
        separator=FakeSeparator(),
        transcriber=FakeTranscriber(),
        progress=lambda stage, _value: stages.append(stage),
    )
    assert document["analysis"]["tempo_map"][0]["bpm"] == 120
    assert [note["pitch_midi"] for note in document["notes"]] == [60, 64, 67]
    assert document["notes"][2]["quantized_duration"] == 1.75
    assert [step["stage"] for step in document["pipeline"]] == [
        "audio_to_melody",
        "normalize",
        "separate_vocals",
        "transcribe_notes",
        "analyze_music",
        "melody_refinement",
    ]
    assert document["pipeline"][3]["parameters"]["detected_notes"] == 3
    assert document["pipeline"][2]["parameters"]["device"] == "cuda"
    assert document["pipeline"][3]["parameters"]["device"] == "cpu"
    assert document["source"]["vocal_object_key"] == "work/work/stems/vocals.wav"
    assert len(document["raw_notes"]) == 3
    assert len(document["performance_notes"]) == 3
    assert "quantized_start" not in document["performance_notes"][0]
    assert document["transcription_input"]["variant"] == "vocal_stem"
    assert "notes_in_leading_silence" in document["transcription_diagnostics"]
    assert stages == [
        "preprocessing",
        "separating",
        "transcribing",
        "tracking_beats",
        "postprocessing",
        "rendering",
    ]


def test_meter_estimator_detects_three_four_accent_cycle() -> None:
    notes = [
        DetectedNote(
            index * 0.5, index * 0.5 + 0.4, 60 + index % 5, 0.95 if index % 3 == 0 else 0.3
        )
        for index in range(12)
    ]
    assert estimate_meter(notes)[:2] == (3, 4)


def test_real_pipeline_persists_experimental_evidence_without_applying_it(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.wav"
    source.write_bytes(b"audio")
    document = build_real_project(
        upload_id="upload-2",
        file_name="voice.wav",
        object_key="uploads/upload-2/source.wav",
        source_path=source,
        work_dir=tmp_path / "job-2",
        normalizer=FakeNormalizer(),
        separator=FakeSeparator(),
        transcriber=FakeTranscriber(),
        evidence_transcriber=FakeEvidenceTranscriber(),
        progress=lambda *_: None,
    )
    assert document["raw_notes"][0]["source_note_ids"] == ["game-0000"]
    assert document["raw_notes"][0]["source_end_ms"] == 500
    assert document["transcription_evidence"]["note_model"]["name"] == "GAME medium"
    assert document["pipeline"][3]["parameters"]["implementation"] == ("FakeEvidenceTranscriber")
    assert document["pipeline"][3]["parameters"]["device"] == "cuda"


def test_meter_estimator_detects_six_eight_and_falls_back_when_unclear() -> None:
    six_eight = [
        DetectedNote(index * 0.25, index * 0.25 + 0.2, 60, 0.95 if index % 6 == 0 else 0.25)
        for index in range(18)
    ]
    assert estimate_meter(six_eight)[:2] == (6, 8)
    uniform = [DetectedNote(index * 0.5, index * 0.5 + 0.4, 60, 0.8) for index in range(8)]
    assert estimate_meter(uniform)[:2] == (4, 4)


def test_tempo_and_offset_estimator_recovers_exact_bpm_and_beat_phase() -> None:
    beat_sec = 60.0 / 90.0
    offset_sec = 0.142
    # Realistic 90 BPM vocal rhythm with mixed 8th/16th/dotted-8th intervals + small jitter.
    pattern = [0.0, 0.5, 1.0, 1.5, 1.75, 2.25, 3.0, 3.5, 3.75, 4.25, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5]
    notes: list[DetectedNote] = []
    for bar in range(6):
        for idx, b in enumerate(pattern):
            jitter = ((idx % 3) - 1) * 0.008
            start = offset_sec + (bar * 8 + b) * beat_sec + jitter
            notes.append(DetectedNote(start, start + 0.25, 62 + (idx % 5), 0.9))
    bpm, offset_ms, confidence, method = _estimate_bpm_and_offset(notes)
    assert bpm == 90.0
    assert abs(offset_ms - 142) <= 15
    assert confidence > 0.7
    assert method == "onset_phase_coherence"


def test_filter_low_energy_notes_drops_intro_silence_ghosts(tmp_path: Path) -> None:
    import math
    import struct
    import wave

    sr = 16000
    wav_path = tmp_path / "vocals.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        # 1s near-silent intro bleed + 1s loud vocal tone.
        intro = [int(3 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(sr)]
        vocal = [int(10000 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(sr)]
        wf.writeframes(struct.pack(f"<{len(intro) + len(vocal)}h", *(intro + vocal)))

    kept, dropped = _filter_low_energy_notes(
        wav_path,
        [
            DetectedNote(0.2, 0.5, 69, 0.65, "intro-ghost"),
            DetectedNote(1.1, 1.5, 69, 0.80, "real-vocal"),
        ],
    )
    assert dropped == 1
    assert [n.source_id for n in kept] == ["real-vocal"]
