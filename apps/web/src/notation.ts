import type { ScoreStructure } from "@vocal-score/contracts";
import { measureGrid, structureChanges, type ScoreMeasure } from "./score-structure";
import type { ScoreNote } from "./types";

export interface ScoreSegment {
  index: number | null;
  start: number;
  duration: number;
  continues: boolean;
}

export interface RestSegment {
  start: number;
  duration: number;
}

export function scoreRests(notes: ScoreNote[]): RestSegment[] {
  const rests: RestSegment[] = [];
  let cursor = 0;
  for (const note of [...notes].sort((a, b) => a.startBeat - b.startBeat)) {
    if (note.startBeat > cursor)
      rests.push({ start: cursor, duration: note.startBeat - cursor });
    cursor = Math.max(cursor, note.startBeat + note.durationBeats);
  }
  return rests;
}

function partitionNotes(notes: ScoreNote[], bars: ScoreMeasure[], cuts: number[] = [], fillEnd = false) {
  const measures: ScoreSegment[][] = bars.map(() => []);
  const append = (index: number | null, start: number, finish: number) => {
    for (const [barIndex, bar] of bars.entries()) {
      const left = Math.max(start, bar.start), right = Math.min(finish, bar.start + bar.duration);
      if (right <= left + 1e-8) continue;
      const points = [left, ...cuts.filter((beat) => beat > left + 1e-8 && beat < right - 1e-8), right];
      for (let i = 0; i < points.length - 1; i++) measures[barIndex].push({
        index, start: points[i], duration: points[i + 1] - points[i], continues: points[i + 1] < finish - 1e-8,
      });
    }
  };
  let cursor = 0;
  notes.map((note, index) => ({ note, index })).sort((a, b) => a.note.startBeat - b.note.startBeat)
    .forEach(({ note, index }) => {
      if (note.startBeat > cursor) append(null, cursor, note.startBeat);
      append(index, note.startBeat, note.startBeat + note.durationBeats);
      cursor = Math.max(cursor, note.startBeat + note.durationBeats);
    });
  if (fillEnd && bars.length) append(null, cursor, bars.at(-1)!.start + bars.at(-1)!.duration);
  return measures.map((segments) => segments.sort((a, b) => a.start - b.start));
}
export function scoreMeasures(notes: ScoreNote[], beats: number): ScoreSegment[][] {
  if (!notes.length) return [];
  const end = Math.max(...notes.map((note) => note.startBeat + note.durationBeats));
  return partitionNotes(notes, measureGrid(end, [{ beat: 0, numerator: beats, denominator: 4 }]));
}
export function structuredMeasures(notes: ScoreNote[], structure: ScoreStructure) {
  const changes = structureChanges(structure);
  const end = Math.max(0, ...notes.map((note) => note.startBeat + note.durationBeats),
    ...changes.map((point) => point.beat + 1e-6));
  const bars = measureGrid(end, structure.meter_map);
  const segments = partitionNotes(notes, bars, changes.map((point) => point.beat), true);
  return bars.map((bar, index) => ({ ...bar, segments: segments[index],
    changes: changes.filter((event) => event.beat >= bar.start - 1e-8 && event.beat < bar.start + bar.duration - 1e-8),
  }));
}

/**
 * Format a Jianpu degree label with measure-scoped accidental state.
 * Within one measure, an accidental on (degree, octave) stays active until the barline
 * or a key change, so returning to the diatonic pitch displays an explicit natural sign (♮).
 */
export function formatJianpuDegree(
  degree: number,
  octave: number,
  accidental: number,
  measureAccidentals: Map<string, number>,
  isContinuation = false,
): string {
  if (isContinuation) return String(degree);
  const slot = `${degree}:${octave}`;
  const active = measureAccidentals.get(slot) ?? 0;
  if (accidental === active) return String(degree);
  measureAccidentals.set(slot, accidental);
  const prefix = accidental > 0 ? "♯" : accidental < 0 ? "♭" : "♮";
  return `${prefix}${degree}`;
}

export function renderJianpu(notes: ScoreNote[], beats: number): string {
  return scoreMeasures(notes, beats)
    .map((segments, bar) => {
      const measureAccidentals = new Map<string, number>();
      return `<div class="jp-measure" aria-label="Measure ${bar + 1}">${segments
        .flatMap((segment) => {
          let cursor = segment.start;
          return rhythmParts(segment.duration).map((part, index, parts) => {
            const item = {
              ...segment,
              ...part,
              start: cursor,
              continues: segment.continues || index < parts.length - 1,
            };
            cursor += part.duration;
            return item;
          });
        })
        .map((segment) => {
          const n = segment.index === null ? null : notes[segment.index];
          const label = n
            ? formatJianpuDegree(
                n.degree,
                n.octave,
                n.accidental,
                measureAccidentals,
                segment.start > n.startBeat + 1e-8,
              )
            : "0";
          const restTiming = n
            ? ""
            : `data-rest-start="${segment.start}" data-rest-end="${segment.start + segment.duration}"`;
          return `<span class="jp-note${n ? "" : " rest"}" ${n ? `data-note="${segment.index}" tabindex="0" role="button" aria-label="Note ${segment.index! + 1}"` : restTiming}><b>${label}${"&middot;".repeat(segment.dots)}</b><em>${n && n.octave > 0 ? "&middot;".repeat(n.octave) : ""}</em><i>${n && n.octave < 0 ? "&middot;".repeat(-n.octave) : ""}</i><small>${"&#9473;".repeat(segment.underlines)}</small>${n && segment.continues ? '<sup class="jp-tie">&#8994;</sup>' : ""}</span>${'<span class="jp-extension">&#8212;</span>'.repeat(segment.extensions)}`;
        })
        .join("")}</div>`;
    })
    .join("");
}

export function rhythmParts(duration: number) {
  const parts: Array<{
    duration: number;
    dots: number;
    underlines: number;
    extensions: number;
  }> = [];
  let remaining = duration;
  while (remaining > 1e-8) {
    if (remaining >= 2) {
      const whole = Math.floor(remaining);
      parts.push({
        duration: whole,
        dots: 0,
        underlines: 0,
        extensions: whole - 1,
      });
      remaining -= whole;
      continue;
    }
    let base = 1;
    while (base > remaining + 1e-8) base /= 2;
    const dots =
      remaining >= base * 1.75 - 1e-8
        ? 2
        : remaining >= base * 1.5 - 1e-8
          ? 1
          : 0;
    const length = base * (dots === 2 ? 1.75 : dots === 1 ? 1.5 : 1);
    parts.push({
      duration: length,
      dots,
      underlines: Math.round(Math.log2(1 / base)),
      extensions: 0,
    });
    remaining -= length;
  }
  return parts;
}
