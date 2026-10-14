from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeVar

from app.schemas import KeyPoint, MeterPoint, ScoreProject
from app.tempo import beat_at_ms

Point = TypeVar("Point", MeterPoint, KeyPoint)


def normalize_beat_map(points: Sequence[Point]) -> list[Point]:
    ordered = sorted(points, key=lambda point: point.beat)
    if not ordered or ordered[0].beat != 0:
        raise ValueError("Change map must start at beat 0")
    if any(b.beat - a.beat < 1e-6 for a, b in zip(ordered, ordered[1:], strict=False)):
        raise ValueError("Change positions must be unique")
    return ordered


def at_beat(points: Sequence[Point], beat: float) -> Point:
    return next((point for point in reversed(points) if point.beat <= beat + 1e-8), points[0])


@dataclass(frozen=True)
class Measure:
    start: float
    duration: float
    meter: MeterPoint

    @property
    def end(self) -> float:
        return self.start + self.duration


def measures_until(end: float, meter_map: Sequence[MeterPoint]) -> list[Measure]:
    result: list[Measure] = []
    start = 0.0
    while start < end - 1e-8 or not result:
        meter = at_beat(meter_map, start)
        next_change = next((p.beat for p in meter_map if p.beat > start + 1e-8), float("inf"))
        duration = min(meter.numerator * 4 / meter.denominator, next_change - start)
        result.append(Measure(start, duration, meter))
        start += duration
    return result


def project_measures(project: ScoreProject) -> list[Measure]:
    # Include changes after the last note, so edits on an empty tail also export.
    end = max(
        [note.quantized_start + note.quantized_duration for note in project.notes]
        + [p.beat + 1e-6 for p in project.analysis.meter_map]
        + [p.beat + 1e-6 for p in project.analysis.key_map]
        + [
            beat_at_ms(p.time_ms, project.analysis.tempo_map) + 1e-6
            for p in project.analysis.tempo_map
        ]
    )
    return measures_until(end, project.analysis.meter_map)


def key_fifths(key: KeyPoint) -> int:
    major = (key.tonic + 3) % 12 if key.mode == "minor" else key.tonic
    circle = (0, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10, 5)
    index = circle.index(major)
    return index if index <= 6 else index - 12
