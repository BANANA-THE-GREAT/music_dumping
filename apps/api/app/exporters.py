import math
import re
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, cast
from xml.etree.ElementTree import Element, SubElement, tostring

from app.schemas import KeyPoint, PerformanceNote, ScoreNote, ScoreProject, TempoPoint
from app.structure import Measure, key_fifths, project_measures
from app.tempo import beat_at_ms

TICKS_PER_QUARTER = 480
DIVISIONS = 24
PITCH_NAMES = (
    ("C", 0),
    ("C", 1),
    ("D", 0),
    ("D", 1),
    ("E", 0),
    ("F", 0),
    ("F", 1),
    ("G", 0),
    ("G", 1),
    ("A", 0),
    ("A", 1),
    ("B", 0),
)


def _variable_length(value: int) -> bytes:
    buffer = value & 0x7F
    encoded = bytearray([buffer])
    while value := value >> 7:
        buffer = (value & 0x7F) | 0x80
        encoded.insert(0, buffer)
    return bytes(encoded)


def _midi_events(notes: Iterable[ScoreNote]) -> list[tuple[int, int, bytes]]:
    events: list[tuple[int, int, bytes]] = []
    for note in notes:
        start = round(note.quantized_start * TICKS_PER_QUARTER)
        end = start + max(1, round(note.quantized_duration * TICKS_PER_QUARTER))
        events.append((start, 1, bytes((0x90, note.pitch_midi, 96))))
        events.append((end, 0, bytes((0x80, note.pitch_midi, 0))))
    return sorted(events)


def _pitch_bend_message(cents: float) -> bytes:
    value = max(0, min(16_383, 8_192 + round((cents / 200) * 8_191)))
    return bytes((0xE0, value & 0x7F, value >> 7))


def _performance_midi_events(
    notes: Iterable[PerformanceNote],
    milliseconds_per_beat: float | None = None,
    tempo_map: list[TempoPoint] | None = None,
) -> list[tuple[int, int, bytes]]:
    def to_beats(time_ms: int) -> float:
        if tempo_map is not None:
            return beat_at_ms(time_ms, tempo_map)
        if milliseconds_per_beat is None:
            raise ValueError("milliseconds_per_beat or tempo_map is required")
        return time_ms / milliseconds_per_beat

    events: list[tuple[int, int, bytes]] = []
    for note in notes:
        start = round(to_beats(note.source_start_ms) * TICKS_PER_QUARTER)
        end = max(
            start + 1,
            round(to_beats(note.source_end_ms) * TICKS_PER_QUARTER),
        )
        events.append((start, 3, bytes((0x90, note.pitch_midi, 96))))
        for bend in note.pitch_bends:
            tick = min(
                end,
                round(
                    to_beats(note.source_start_ms + bend.offset_ms) * TICKS_PER_QUARTER
                ),
            )
            events.append((tick, 2, _pitch_bend_message(bend.cents)))
        events.append((end, 0, bytes((0x80, note.pitch_midi, 0))))
        if note.pitch_bends:
            events.append((end, 1, _pitch_bend_message(0)))
    return sorted(events)


def project_to_midi(
    project: ScoreProject, version: Literal["score", "performance"] = "score"
) -> bytes:
    tempo_map = project.analysis.tempo_map
    track = bytearray()
    tempo_events = [
        (
            round(beat_at_ms(point.time_ms, tempo_map) * TICKS_PER_QUARTER),
            4,
            b"\xff\x51\x03" + round(60_000_000 / point.bpm).to_bytes(3, "big"),
        )
        for point in tempo_map
    ]
    events = (
        _performance_midi_events(project.performance_notes or [], tempo_map=tempo_map)
        if version == "performance"
        else _midi_events(project.notes)
    )
    meter_events = [
        (round(meter.beat * TICKS_PER_QUARTER), 5,
         b"\xff\x58\x04" + bytes((meter.numerator, int(math.log2(meter.denominator)),
                                     36 if meter.denominator == 8 and meter.numerator % 3 == 0
                                     else 24, 8)))
        for meter in project.analysis.meter_map
    ]
    key_events = [
        (round(key.beat * TICKS_PER_QUARTER), 6,
         b"\xff\x59\x02" + struct.pack("bB", key_fifths(key), int(key.mode == "minor")))
        for key in project.analysis.key_map
    ]
    combined = sorted([*meter_events, *key_events, *tempo_events, *events])
    previous_tick = 0
    for tick, _, message in combined:
        track.extend(_variable_length(tick - previous_tick))
        track.extend(message)
        previous_tick = tick
    track.extend(b"\x00\xff\x2f\x00")
    header = b"MThd" + struct.pack(">IHHH", 6, 0, 1, TICKS_PER_QUARTER)
    return header + b"MTrk" + struct.pack(">I", len(track)) + bytes(track)


def _append_pitch(parent: Element, midi: int) -> None:
    pitch = SubElement(parent, "pitch")
    step, alter = PITCH_NAMES[midi % 12]
    SubElement(pitch, "step").text = step
    if alter:
        SubElement(pitch, "alter").text = str(alter)
    SubElement(pitch, "octave").text = str(midi // 12 - 1)


@dataclass(frozen=True)
class XmlSegment:
    measure: int
    offset: float
    duration: float
    pitch_midi: int
    tie_stop: bool
    tie_start: bool
    note_id: str
    segment_index: int


def _segments(project: ScoreProject, measures: list[Measure]) -> list[XmlSegment]:
    result: list[XmlSegment] = []
    for note in sorted(project.notes, key=lambda item: (item.quantized_start, item.id)):
        start = note.quantized_start
        end = start + note.quantized_duration
        segment_index = 0
        for index, measure in enumerate(measures):
            left, right = max(start, measure.start), min(end, measure.end)
            if right <= left + 1e-9:
                continue
            cuts = [left, *[p.beat for p in project.analysis.key_map
                           if left + 1e-9 < p.beat < right - 1e-9], right]
            for a, b in zip(cuts, cuts[1:], strict=False):
                result.append(XmlSegment(
                    measure=index, offset=a - measure.start, duration=b - a,
                    pitch_midi=note.pitch_midi, tie_stop=a > start + 1e-9,
                    tie_start=b < end - 1e-9, note_id=note.id, segment_index=segment_index,
                ))
                segment_index += 1
    return result


def _xml_note_id(segment: XmlSegment) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9_.-]", "-", segment.note_id).strip("-.")
    if not sanitized or not sanitized[0].isalpha():
        sanitized = f"note-{sanitized}"
    return f"vss-{sanitized}-segment-{segment.segment_index}"


def _duration_notation(duration: float) -> tuple[str, int, tuple[int, int] | None] | None:
    values = (
        (4.0, "whole"),
        (2.0, "half"),
        (1.0, "quarter"),
        (0.5, "eighth"),
        (0.25, "16th"),
        (0.125, "32nd"),
    )
    for base, name in values:
        for dots, multiplier in ((0, 1.0), (1, 1.5), (2, 1.75)):
            if math.isclose(duration, base * multiplier, abs_tol=1e-7):
                return name, dots, None
        if math.isclose(duration, base * 2 / 3, abs_tol=1e-7):
            return name, 0, (3, 2)
    return None


def _append_note(parent: Element, segment: XmlSegment, *, chord: bool = False) -> None:
    note = SubElement(parent, "note", id=_xml_note_id(segment))
    if chord:
        SubElement(note, "chord")
    _append_pitch(note, segment.pitch_midi)
    SubElement(note, "duration").text = str(max(1, round(segment.duration * DIVISIONS)))
    notation = _duration_notation(segment.duration)
    if notation:
        note_type, dots, time_modification = notation
        SubElement(note, "type").text = note_type
        for _ in range(dots):
            SubElement(note, "dot")
        if time_modification:
            actual, normal = time_modification
            modification = SubElement(note, "time-modification")
            SubElement(modification, "actual-notes").text = str(actual)
            SubElement(modification, "normal-notes").text = str(normal)
    if segment.tie_stop:
        SubElement(note, "tie", type="stop")
    if segment.tie_start:
        SubElement(note, "tie", type="start")
    if segment.tie_stop or segment.tie_start:
        notations = SubElement(note, "notations")
        if segment.tie_stop:
            SubElement(notations, "tied", type="stop")
        if segment.tie_start:
            SubElement(notations, "tied", type="start")


def _append_rest(parent: Element, duration: float) -> None:
    note = SubElement(parent, "note")
    SubElement(note, "rest")
    SubElement(note, "duration").text = str(max(1, round(duration * DIVISIONS)))
    notation = _duration_notation(duration)
    if notation:
        note_type, dots, time_modification = notation
        SubElement(note, "type").text = note_type
        for _ in range(dots):
            SubElement(note, "dot")
        if time_modification:
            actual, normal = time_modification
            modification = SubElement(note, "time-modification")
            SubElement(modification, "actual-notes").text = str(actual)
            SubElement(modification, "normal-notes").text = str(normal)


def _append_tempo_direction(parent: Element, bpm: float, offset: float) -> None:
    direction = SubElement(parent, "direction", placement="above")
    direction_type = SubElement(direction, "direction-type")
    metronome = SubElement(direction_type, "metronome")
    SubElement(metronome, "beat-unit").text = "quarter"
    SubElement(metronome, "per-minute").text = f"{bpm:g}"
    if offset > 1e-9:
        SubElement(direction, "offset", sound="yes").text = str(
            round(offset * DIVISIONS)
        )
    SubElement(direction, "sound", tempo=f"{bpm:g}")


def project_to_musicxml(project: ScoreProject) -> bytes:
    root = Element("score-partwise", version="4.0")
    work = SubElement(root, "work")
    SubElement(work, "work-title").text = project.score_name or project.source.file_name
    part_list = SubElement(root, "part-list")
    score_part = SubElement(part_list, "score-part", id="P1")
    SubElement(score_part, "part-name").text = "Melody"
    part = SubElement(root, "part", id="P1")
    measures = project_measures(project)
    segments = _segments(project, measures)
    for measure_index, bar in enumerate(measures):
        measure = SubElement(part, "measure", number=str(measure_index + 1))
        if bar.duration < bar.meter.numerator * 4 / bar.meter.denominator - 1e-8:
            measure.set("implicit", "yes")
        attributes = SubElement(measure, "attributes")
        if measure_index == 0:
            SubElement(attributes, "divisions").text = str(DIVISIONS)
        if measure_index == 0 or abs(bar.meter.beat - bar.start) < 1e-8:
            time = SubElement(attributes, "time")
            SubElement(time, "beats").text = str(bar.meter.numerator)
            SubElement(time, "beat-type").text = str(bar.meter.denominator)
        if measure_index == 0:
            clef = SubElement(attributes, "clef")
            SubElement(clef, "sign").text = "G"
            SubElement(clef, "line").text = "2"
        if not len(attributes):
            measure.remove(attributes)
        for point in project.analysis.tempo_map:
            beat = beat_at_ms(point.time_ms, project.analysis.tempo_map)
            if bar.start - 1e-8 <= beat < bar.end - 1e-8:
                _append_tempo_direction(measure, point.bpm, beat - bar.start)
        events: list[tuple[float, int, KeyPoint | XmlSegment]] = [
            (point.beat - bar.start, 0, point) for point in project.analysis.key_map
            if bar.start - 1e-8 <= point.beat < bar.end - 1e-8
        ]
        events.extend((segment.offset, 1, segment) for segment in segments
                      if segment.measure == measure_index)
        cursor = 0.0
        previous_offset: float | None = None
        for offset, _, event in sorted(events, key=lambda event: (event[0], event[1])):
            chord = isinstance(event, XmlSegment) and previous_offset is not None and math.isclose(
                offset, previous_offset, abs_tol=1e-9
            )
            if not chord:
                if offset > cursor + 1e-9:
                    _append_rest(measure, offset - cursor)
                elif offset < cursor - 1e-9:
                    backup = SubElement(measure, "backup")
                    SubElement(backup, "duration").text = str(round((cursor - offset) * DIVISIONS))
                cursor = offset
            if isinstance(event, KeyPoint):
                key_attributes = SubElement(measure, "attributes")
                key = SubElement(key_attributes, "key")
                SubElement(key, "fifths").text = str(key_fifths(event))
                SubElement(key, "mode").text = event.mode
                previous_offset = None
            else:
                _append_note(measure, event, chord=chord)
                if not chord:
                    cursor = offset + event.duration
                previous_offset = offset
        if cursor < bar.duration - 1e-9:
            _append_rest(measure, bar.duration - cursor)
    xml = cast(bytes, tostring(root, encoding="utf-8"))
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + xml
