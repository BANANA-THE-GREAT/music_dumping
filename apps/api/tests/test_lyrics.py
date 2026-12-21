from app.lyrics import align_project_lyrics, parse_lyrics, tokenize_syllables
from app.main import app
from app.renderers import render_jianpu_svg
from app.schemas import (
    Analysis,
    KeyPoint,
    MeterPoint,
    ScoreNote,
    ScoreProject,
    SourceAudio,
    TempoPoint,
)
from fastapi.testclient import TestClient

client = TestClient(app)


def _sample_project() -> ScoreProject:
    # 5 notes in a 4-char Chinese phrase: note 2 is a 90ms stepwise grace scoop into note 3.
    notes = [
        ScoreNote(
            id="n0",
            source_start_ms=10_000,
            source_end_ms=10_450,
            pitch_midi=62,
            confidence=0.95,
            quantized_start=15.0,
            quantized_duration=0.75,
            origin="model",
        ),
        ScoreNote(
            id="n1",
            source_start_ms=10_500,
            source_end_ms=10_950,
            pitch_midi=65,
            confidence=0.95,
            quantized_start=15.75,
            quantized_duration=0.75,
            origin="model",
        ),
        ScoreNote(
            id="n2-grace",
            source_start_ms=11_000,
            source_end_ms=11_090,
            pitch_midi=67,
            confidence=0.80,
            quantized_start=16.5,
            quantized_duration=0.25,
            origin="model",
        ),
        ScoreNote(
            id="n3-host",
            source_start_ms=11_100,
            source_end_ms=11_650,
            pitch_midi=69,
            confidence=0.98,
            quantized_start=16.75,
            quantized_duration=0.75,
            origin="model",
        ),
        ScoreNote(
            id="n4",
            source_start_ms=11_700,
            source_end_ms=12_250,
            pitch_midi=72,
            confidence=0.95,
            quantized_start=17.5,
            quantized_duration=0.75,
            origin="model",
        ),
    ]
    return ScoreProject(
        project_id="lyrics-test",
        score_name="不堪人间",
        source=SourceAudio(file_name="test.mp3", duration_ms=13_000, audio_object_key=""),
        analysis=Analysis(
            tempo_map=[TempoPoint(time_ms=0, bpm=90)],
            meter_map=[MeterPoint(beat=0, numerator=4, denominator=4)],
            key_map=[KeyPoint(beat=0, tonic=2, mode="minor")],
            confidence={},
        ),
        notes=notes,
        pipeline=[],
        revision=1,
    )


def test_parse_lrc_handles_credits_offsets_and_multi_timestamps() -> None:
    lrc = """
[ti:不堪人间]
[offset:100]
[00:01.00]作词：测试
[00:10.10][01:00.10]不堪人间
"""
    parsed = parse_lyrics(lrc)
    assert parsed.fmt == "lrc"
    assert len(parsed.lines) == 2
    assert parsed.lines[0].time_ms == 10_000
    assert parsed.lines[1].time_ms == 60_000
    assert parsed.lines[0].syllables == ("不", "堪", "人", "间")
    assert tokenize_syllables("Hello 不堪, world!") == ("Hello", "不", "堪", "world")


def test_lrc_dp_aligns_chinese_lyrics_and_flags_grace_note() -> None:
    project = _sample_project()
    lrc = "[00:10.00]不堪人间"
    align_project_lyrics(project, lrc, detect_ornaments=True)
    assert [n.lyric for n in project.notes] == ["不", "堪", None, "人", "间"]
    assert project.notes[2].ornament == "grace_before"
    assert project.lyrics_source is not None
    assert project.lyrics_source.format == "lrc"
    assert project.lyrics_source.matched_syllables == 4
    assert project.lyrics_source.detected_grace_notes == 1

    svg = render_jianpu_svg(project).decode()
    assert 'class="jp-lyric"' in svg
    assert ">不</text>" in svg
    assert 'data-ornament="grace_before"' in svg


def test_lyrics_endpoint_persists_and_clears_and_survives_requantize() -> None:
    upload = client.post(
        "/v1/uploads", files={"file": ("song.wav", b"RIFF-test", "audio/wav")}
    ).json()
    draft = client.post("/v1/projects", json={"upload_id": upload["id"]}).json()
    notes = [n.model_dump() for n in _sample_project().notes]
    patched = client.patch(
        f"/v1/projects/{draft['project_id']}",
        json={"expected_revision": draft["revision"], "notes": notes},
    ).json()

    # Draft project defaults to 120 BPM, so beat 15.0 maps to 7,500 ms.
    aligned = client.post(
        f"/v1/projects/{draft['project_id']}/lyrics",
        json={
            "expected_revision": patched["revision"],
            "text": "[00:07.50]不堪人间",
            "detect_ornaments": True,
        },
    )
    assert aligned.status_code == 200
    body = aligned.json()
    assert [n["lyric"] for n in body["notes"]] == ["不", "堪", None, "人", "间"]
    assert body["notes"][2]["ornament"] == "grace_before"

    # Requantizing must preserve aligned lyrics and ornaments.
    requantized = client.post(
        f"/v1/projects/{draft['project_id']}/requantize",
        json={
            "expected_revision": body["revision"],
            "bpm": 90,
            "numerator": 4,
            "denominator": 4,
            "tonic": 2,
            "mode": "minor",
            "grid": 0.25,
        },
    ).json()
    assert [n["lyric"] for n in requantized["notes"]] == ["不", "堪", None, "人", "间"]
    assert requantized["notes"][2]["ornament"] == "grace_before"

    cleared = client.post(
        f"/v1/projects/{draft['project_id']}/lyrics",
        json={
            "expected_revision": requantized["revision"],
            "text": "",
            "clear_existing": True,
        },
    ).json()
    assert all(n["lyric"] is None and n["ornament"] is None for n in cleared["notes"])
    assert cleared["lyrics_source"] is None


def test_asr_timed_syllables_prevent_drift_across_interludes_and_extra_notes() -> None:
    project = _sample_project()
    # Add a second verse 30 seconds later after an interlude, plus an extra melisma note.
    project.notes.extend(
        [
            ScoreNote(
                id="n5-melisma",
                source_start_ms=12_300,
                source_end_ms=12_650,
                pitch_midi=69,
                confidence=0.9,
                quantized_start=18.25,
                quantized_duration=0.5,
                origin="model",
            ),
            ScoreNote(
                id="n6-v2",
                source_start_ms=42_000,
                source_end_ms=42_500,
                pitch_midi=62,
                confidence=0.95,
                quantized_start=63.0,
                quantized_duration=0.75,
                origin="model",
            ),
            ScoreNote(
                id="n7-v2",
                source_start_ms=42_550,
                source_end_ms=43_100,
                pitch_midi=65,
                confidence=0.95,
                quantized_start=63.75,
                quantized_duration=0.75,
                origin="model",
            ),
        ]
    )
    asr_alignment = {
        "model": "whisper-small",
        "generated_lrc": "[00:10.00]不堪人间\n[00:42.00]苦海",
        "syllables": [
            {"text": "不", "start_ms": 10_020, "end_ms": 10_420},
            {"text": "堪", "start_ms": 10_480, "end_ms": 10_920},
            {"text": "人", "start_ms": 11_120, "end_ms": 11_620},
            {"text": "间", "start_ms": 11_710, "end_ms": 12_220},
            {"text": "苦", "start_ms": 42_010, "end_ms": 42_480},
            {"text": "海", "start_ms": 42_560, "end_ms": 43_080},
        ],
    }
    align_project_lyrics(
        project,
        "不堪人间\n苦海",
        detect_ornaments=True,
        asr_alignment=asr_alignment,
    )
    assert [n.lyric for n in project.notes] == ["不", "堪", None, "人", "间", None, "苦", "海"]
    assert project.notes[2].ornament == "grace_before"
    assert project.notes[5].lyric_melisma is True
    assert project.lyrics_source is not None
    assert project.lyrics_source.method == "whisper_forced_align_dp"
    assert project.lyrics_source.generated_lrc == "[00:10.00]不堪人间\n[00:42.00]苦海"


def test_asr_repairs_interlude_drag_and_prevents_cross_line_bleed() -> None:
    project = _sample_project()
    # Last note of line 1 at 11_700..12_250, followed by a 25s interlude, then line 2 at 38_000.
    project.notes.extend(
        [
            ScoreNote(
                id="n5-tail",
                source_start_ms=12_300,
                source_end_ms=12_600,
                pitch_midi=69,
                confidence=0.9,
                quantized_start=18.25,
                quantized_duration=0.5,
                origin="model",
            ),
            ScoreNote(
                id="n6-line2-a",
                source_start_ms=38_000,
                source_end_ms=38_450,
                pitch_midi=62,
                confidence=0.95,
                quantized_start=57.0,
                quantized_duration=0.75,
                origin="model",
            ),
            ScoreNote(
                id="n7-line2-b",
                source_start_ms=38_500,
                source_end_ms=38_950,
                pitch_midi=65,
                confidence=0.95,
                quantized_start=57.75,
                quantized_duration=0.75,
                origin="model",
            ),
        ]
    )
    # Simulate Whisper dragging "间" across the 25s interlude right up to line 2 ("苦").
    asr_alignment = {
        "model": "whisper-small",
        "generated_lrc": "[00:10.00]不堪人间\n[00:38.00]苦海",
        "lines": [
            {
                "text": "不堪人间",
                "start_ms": 10_000,
                "end_ms": 37_950,
                "syllables": [
                    {"text": "不", "start_ms": 10_000, "end_ms": 10_450},
                    {"text": "堪", "start_ms": 10_500, "end_ms": 10_950},
                    {"text": "人", "start_ms": 11_100, "end_ms": 11_650},
                    {"text": "间", "start_ms": 37_700, "end_ms": 37_950},
                ],
            },
            {
                "text": "苦海",
                "start_ms": 38_000,
                "end_ms": 38_950,
                "syllables": [
                    {"text": "苦", "start_ms": 38_000, "end_ms": 38_450},
                    {"text": "海", "start_ms": 38_500, "end_ms": 38_950},
                ],
            },
        ],
    }
    align_project_lyrics(
        project,
        "不堪人间\n苦海",
        detect_ornaments=True,
        asr_alignment=asr_alignment,
    )
    assert project.notes[4].lyric == "间"
    assert project.notes[5].lyric is None
    assert project.notes[6].lyric == "苦"
    assert project.notes[7].lyric == "海"


def test_asr_restores_stitched_same_pitch_raw_notes_for_repeated_syllables() -> None:
    project = _sample_project()
    # Replace notes with 3 notes where note 2 is a stitched same-pitch note (raw_notes has both).
    project.notes = [
        ScoreNote(
            id="n0",
            source_start_ms=10_000,
            source_end_ms=10_200,
            source_note_ids=["game-0"],
            pitch_midi=69,
            confidence=1.0,
            quantized_start=15.0,
            quantized_duration=0.25,
            origin="model",
        ),
        ScoreNote(
            id="n1",
            source_start_ms=10_200,
            source_end_ms=10_400,
            source_note_ids=["game-1"],
            pitch_midi=65,
            confidence=1.0,
            quantized_start=15.25,
            quantized_duration=0.25,
            origin="model",
        ),
        ScoreNote(
            id="n2-merged",
            source_start_ms=10_400,
            source_end_ms=10_900,
            source_note_ids=["game-2+game-3"],
            pitch_midi=67,
            confidence=1.0,
            quantized_start=15.5,
            quantized_duration=0.75,
            origin="model",
        ),
    ]
    project.raw_notes = [
        project.notes[0].model_copy(deep=True),
        project.notes[1].model_copy(deep=True),
        ScoreNote(
            id="raw-2",
            source_start_ms=10_400,
            source_end_ms=10_720,
            source_note_ids=["game-2"],
            pitch_midi=67,
            confidence=1.0,
            quantized_start=15.5,
            quantized_duration=0.5,
            origin="model",
        ),
        ScoreNote(
            id="raw-3",
            source_start_ms=10_720,
            source_end_ms=10_900,
            source_note_ids=["game-3"],
            pitch_midi=67,
            confidence=1.0,
            quantized_start=16.0,
            quantized_duration=0.25,
            origin="model",
        ),
    ]
    asr_alignment = {
        "model": "whisper-small",
        "generated_lrc": "[00:10.00]非是劫非",
        "lines": [
            {
                "text": "非是劫非",
                "start_ms": 10_000,
                "end_ms": 10_900,
                "syllables": [
                    {"text": "非", "start_ms": 10_000, "end_ms": 10_200},
                    {"text": "是", "start_ms": 10_200, "end_ms": 10_400},
                    {"text": "劫", "start_ms": 10_400, "end_ms": 10_680},
                    {"text": "非", "start_ms": 10_680, "end_ms": 10_900},
                ],
            }
        ],
    }
    align_project_lyrics(project, "非是劫非", detect_ornaments=False, asr_alignment=asr_alignment)
    assert len(project.notes) == 4
    assert [n.lyric for n in project.notes] == ["非", "是", "劫", "非"]
    assert project.notes[2].quantized_duration == 0.5
    assert project.notes[3].quantized_start == 16.0
    assert project.notes[3].quantized_duration == 0.25


def test_zero_drop_splits_or_preserves_multi_syllable_notes_and_merges_same_pitch_melisma() -> None:
    project = _sample_project()
    # Keep only 2 notes (0.75 + 0.75 beats) for a 3-character phrase without raw_notes split.
    project.notes = project.notes[:2]
    asr_alignment = {
        "model": "whisper-small",
        "generated_lrc": "[00:10.00]非是劫",
        "lines": [
            {
                "text": "非是劫",
                "start_ms": 10_000,
                "end_ms": 10_950,
                "syllables": [
                    {"text": "非", "start_ms": 10_000, "end_ms": 10_250},
                    {"text": "是", "start_ms": 10_250, "end_ms": 10_450},
                    {"text": "劫", "start_ms": 10_500, "end_ms": 10_950},
                ],
            }
        ],
    }
    # With adjust_notes=False, notes stay intact and multi-char lyric renders with jp-lyric-multi.
    align_project_lyrics(
        project,
        "非是劫",
        detect_ornaments=False,
        adjust_notes=False,
        asr_alignment=asr_alignment,
    )
    assert len(project.notes) == 2
    assert "".join(n.lyric or "" for n in project.notes) == "非是劫"
    assert project.lyrics_source is not None
    assert project.lyrics_source.matched_syllables == 3
    svg = render_jianpu_svg(project).decode()
    assert "jp-lyric-multi" in svg

    # With adjust_notes=True (default), the multi-char note splits cleanly into 1 char per note.
    align_project_lyrics(
        project,
        "非是劫",
        detect_ornaments=False,
        adjust_notes=True,
        asr_alignment=asr_alignment,
    )
    assert len(project.notes) == 3
    assert [n.lyric for n in project.notes] == ["非", "是", "劫"]
    assert round(sum(n.quantized_duration for n in project.notes), 6) == 1.5

    # Same-pitch contiguous melisma merges into the host syllable; different-pitch melisma stays.
    melisma_project = _sample_project()
    melisma_project.notes = [
        ScoreNote(
            id="m0",
            source_start_ms=10_000,
            source_end_ms=10_200,
            source_note_ids=["g0"],
            pitch_midi=57,
            confidence=1.0,
            quantized_start=0.0,
            quantized_duration=0.25,
            origin="model",
        ),
        ScoreNote(
            id="m1-same",
            source_start_ms=10_200,
            source_end_ms=10_550,
            source_note_ids=["g1"],
            pitch_midi=57,
            confidence=1.0,
            quantized_start=0.25,
            quantized_duration=0.5,
            origin="model",
        ),
        ScoreNote(
            id="m2-diff",
            source_start_ms=10_550,
            source_end_ms=10_900,
            source_note_ids=["g2"],
            pitch_midi=60,
            confidence=1.0,
            quantized_start=0.75,
            quantized_duration=0.5,
            origin="model",
        ),
    ]
    align_project_lyrics(
        melisma_project,
        "[00:10.00]偏",
        detect_ornaments=False,
        adjust_notes=True,
    )
    assert len(melisma_project.notes) == 2
    assert melisma_project.notes[0].lyric == "偏"
    assert melisma_project.notes[0].quantized_duration == 0.75
    assert melisma_project.notes[1].pitch_midi == 60
    assert melisma_project.notes[1].lyric_melisma is True
