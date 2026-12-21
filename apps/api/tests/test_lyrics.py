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
