from copy import deepcopy
from xml.etree.ElementTree import fromstring

import pytest
from app.exporters import project_to_midi, project_to_musicxml
from app.main import app
from app.renderers import _jianpu_pitch, render_jianpu_svg
from app.schemas import KeyPoint, MeterPoint, ScoreProject, StructurePatch
from app.structure import measures_until, project_measures
from fastapi.testclient import TestClient
from pydantic import ValidationError

client = TestClient(app)
METERS = [
    {"beat": 0, "numerator": 4, "denominator": 4},
    {"beat": 4, "numerator": 3, "denominator": 4},
    {"beat": 7, "numerator": 6, "denominator": 8},
]
KEYS = [
    {"beat": 0, "tonic": 0, "mode": "major"},
    {"beat": 5, "tonic": 2, "mode": "major"},
    {"beat": 7, "tonic": 9, "mode": "minor"},
]


def saved_project() -> dict:
    upload = client.post(
        "/v1/uploads", files={"file": ("structure.wav", b"RIFF-test", "audio/wav")}
    ).json()
    draft = client.post("/v1/projects", json={"upload_id": upload["id"]}).json()
    response = client.patch(
        f"/v1/projects/{draft['project_id']}",
        json={
            "expected_revision": 1,
            "notes": [
                {
                    "id": "held",
                    "pitch_midi": 62,
                    "confidence": 1,
                    "source_start_ms": 0,
                    "source_end_ms": 1000,
                    "quantized_start": 3.5,
                    "quantized_duration": 5.5,
                    "origin": "user",
                }
            ],
        },
    )
    assert response.status_code == 200
    return response.json()


def test_structure_edit_preserves_notes_and_requantize_preserves_changes() -> None:
    original = saved_project()
    url = f"/v1/projects/{original['project_id']}"
    response = client.patch(
        url + "/structure",
        json={
            "expected_revision": original["revision"],
            "meter_map": METERS,
            "key_map": KEYS,
        },
    )
    assert response.status_code == 200
    changed = response.json()
    assert changed["notes"] == original["notes"]
    assert changed["performance_notes"] == original["performance_notes"]
    assert changed["analysis"]["tempo_map"] == original["analysis"]["tempo_map"]
    assert (
        client.patch(url + "/structure", json={"expected_revision": 1, "key_map": KEYS}).status_code
        == 409
    )
    result = client.post(
        url + "/requantize",
        json={
            "expected_revision": changed["revision"],
            "bpm": 100,
            "numerator": 4,
            "denominator": 4,
            "tonic": 0,
            "mode": "major",
            "tempo_map": [{"time_ms": 0, "bpm": 100}, {"time_ms": 2000, "bpm": 60}],
        },
    )
    assert result.status_code == 200
    quantized = result.json()
    assert quantized["analysis"]["meter_map"] == METERS
    assert quantized["analysis"]["key_map"] == KEYS
    assert quantized["performance_notes"] == original["performance_notes"]
    # An older client changing the opening BPM must not erase later tempo events.
    result = client.post(
        url + "/requantize",
        json={
            "expected_revision": quantized["revision"],
            "bpm": 120,
            "numerator": 4,
            "denominator": 4,
            "tonic": 0,
            "mode": "major",
        },
    )
    assert result.status_code == 200
    assert result.json()["analysis"]["tempo_map"][1] == {"time_ms": 2000, "bpm": 60}
    assert client.get(url).json()["analysis"]["key_map"] == KEYS
    # Refinement/restoring raw notes must continue to use the saved tempo map.
    last = result.json()
    restored = client.post(url + "/melody", json={
        "expected_revision": last["revision"], "mode": "raw",
    })
    assert restored.status_code == 200
    assert restored.json()["analysis"] == last["analysis"]
    assert restored.json()["notes"] == last["notes"]


def test_measure_changes_include_partial_bars() -> None:
    points = [
        MeterPoint(beat=0, numerator=4, denominator=4),
        MeterPoint(beat=1, numerator=3, denominator=4),
        MeterPoint(beat=7, numerator=6, denominator=8),
    ]
    assert [(m.start, m.duration) for m in measures_until(11, points)] == [
        (0, 1),
        (1, 3),
        (4, 3),
        (7, 3),
        (10, 3),
    ]


@pytest.mark.parametrize(
    "points",
    [
        [],
        [{"beat": 1, "tonic": 0, "mode": "major"}],
        [KEYS[0], KEYS[0]],
        [{**KEYS[0], "beat": float("inf")}],
    ],
)
def test_invalid_change_positions_are_rejected(points) -> None:
    with pytest.raises(ValidationError):
        StructurePatch(expected_revision=1, key_map=points)


def test_exports_preserve_variable_meter_key_and_sustained_note_identity() -> None:
    data = saved_project()
    data["analysis"]["meter_map"] = deepcopy(METERS)
    data["analysis"]["key_map"] = deepcopy(KEYS)
    data["analysis"]["tempo_map"] = [{"time_ms": 0, "bpm": 120}, {"time_ms": 2000, "bpm": 60}]
    project = ScoreProject.model_validate(data)
    assert [(bar.start, bar.duration) for bar in project_measures(project)] == [
        (0, 4),
        (4, 3),
        (7, 3),
    ]
    assert _jianpu_pitch(62, project, 0) == (2, 0, 0)
    assert _jianpu_pitch(62, project, 5) == (1, 0, 0)
    assert _jianpu_pitch(62, project, 7) == (2, 0, 0)  # A minor -> 1 = C, so D4 is 2
    xml = fromstring(project_to_musicxml(project))
    assert [
        node.findtext("time/beats")
        for node in xml.findall(".//attributes")
        if node.find("time") is not None
    ] == ["4", "3", "6"]
    assert [node.findtext("fifths") for node in xml.findall(".//key")] == ["0", "2", "0"]
    assert [node.findtext("mode") for node in xml.findall(".//key")] == ["major", "major", "minor"]
    tied = xml.findall(".//note[pitch]")
    assert len(tied) == 4  # split at bar 4, key 5, and bar/key 7
    assert len({node.attrib["id"] for node in tied}) == 4
    assert all(node.attrib["id"].startswith("vss-held-segment-") for node in tied)
    assert sum(int(node.findtext("duration")) for node in tied) == round(5.5 * 24)
    midi = project_to_midi(project)
    assert midi.count(b"\xff\x58\x04") == 3
    assert midi.count(b"\xff\x59\x02") == 3
    assert midi.count(b"\xff\x51\x03") == 2
    svg = render_jianpu_svg(project).decode()
    assert 'data-change-beat="5"' in svg and "1 = D" in svg
    assert 'data-change-beat="7"' in svg and "1 = C（A 小调）" in svg
    assert "6/8" in svg and "♩ = 60" in svg
    assert 'data-segment-start="7" data-segment-end="9" data-measure="3"' in svg


def test_partial_measure_is_exported_as_implicit() -> None:
    project = ScoreProject.model_validate(saved_project())
    project.analysis.meter_map = [
        MeterPoint(beat=0, numerator=4, denominator=4),
        MeterPoint(beat=1, numerator=3, denominator=4),
    ]
    project.analysis.key_map = [KeyPoint(beat=0, tonic=0, mode="major")]
    root = fromstring(project_to_musicxml(project))
    assert root.find("./part/measure").attrib["implicit"] == "yes"
