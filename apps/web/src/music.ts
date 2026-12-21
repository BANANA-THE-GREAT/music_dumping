import type { ScoreStructure } from "@vocal-score/contracts";
import { atBeat, secondsAtBeat, abcKey } from "./score-structure";
import type { RawNote, ScoreNote } from "./types";
import { scoreMeasures, structuredMeasures } from "./notation";

const MAJOR_SCALE = [0, 2, 4, 5, 7, 9, 11];
const PITCH_NAMES = [
  "C",
  "^C",
  "D",
  "^D",
  "E",
  "F",
  "^F",
  "G",
  "^G",
  "A",
  "^A",
  "B",
];

export function decorateNote(
  note: RawNote,
  id: number,
  startBeat: number,
  durationBeats: number,
  keyMidi: number,
  mode: "major" | "minor",
): ScoreNote {
  // Standard movable-do Jianpu writes minor keys in their relative major (1 = relative major, 6 = minor tonic).
  const tonicPc = ((keyMidi % 12) + 12) % 12;
  const majorPc = mode === "minor" ? (tonicPc + 3) % 12 : tonicPc;
  const referenceMidi = keyMidi - tonicPc + majorPc;
  const relative = note.pitchMidi - referenceMidi;
  const octave = Math.floor(relative / 12);
  const pc = ((relative % 12) + 12) % 12;
  let degreeIndex = 0;
  let accidental = 99;
  MAJOR_SCALE.forEach((value, index) => {
    const difference = pc - value;
    if (Math.abs(difference) < Math.abs(accidental)) {
      degreeIndex = index;
      accidental = difference;
    }
  });
  return {
    ...note,
    id,
    startBeat,
    durationBeats,
    degree: degreeIndex + 1,
    accidental,
    octave,
  };
}

export function displayQuantizedNotes(
  notes: Array<{
    pitch_midi: number;
    confidence: number;
    quantized_start: number;
    quantized_duration: number;
    lyric?: string | null;
    lyric_melisma?: boolean;
    ornament?: "grace_before" | null;
  }>,
  bpm: number,
  keyMidi = 60,
  mode: "major" | "minor" = "major",
  structure?: ScoreStructure,
): ScoreNote[] {
  const tempo = structure?.tempo_map ?? [{ time_ms: 0, bpm }];
  return notes.map((note, id) => ({
    ...decorateNote(
      {
        pitchMidi: note.pitch_midi,
        amplitude: note.confidence,
        startTimeSeconds: secondsAtBeat(note.quantized_start, tempo),
        durationSeconds:
          secondsAtBeat(note.quantized_start + note.quantized_duration, tempo) -
          secondsAtBeat(note.quantized_start, tempo),
      },
      id,
      note.quantized_start,
      note.quantized_duration,
      structure ? 60 + atBeat(structure.key_map, note.quantized_start).tonic : keyMidi,
      structure ? atBeat(structure.key_map, note.quantized_start).mode : mode,
    ),
    lyric: note.lyric ?? null,
    lyricMelisma: Boolean(note.lyric_melisma),
    ornament: note.ornament ?? null,
  }));
}

export function cleanAndQuantize(
  raw: RawNote[],
  bpm: number,
  keyMidi = 60,
  mode: "major" | "minor" = "major",
): ScoreNote[] {
  const secondsPerBeat = 60 / bpm;
  const filtered = raw
    .filter(
      (n) =>
        n.durationSeconds >= 0.09 &&
        n.amplitude >= 0.18 &&
        n.pitchMidi >= 45 &&
        n.pitchMidi <= 84,
    )
    .sort(
      (a, b) =>
        a.startTimeSeconds - b.startTimeSeconds || b.amplitude - a.amplitude,
    );

  const monophonic: RawNote[] = [];
  for (const note of filtered) {
    const previous = monophonic.at(-1);
    if (
      previous &&
      note.startTimeSeconds <
        previous.startTimeSeconds + previous.durationSeconds
    ) {
      if (note.amplitude > previous.amplitude * 1.12) {
        previous.durationSeconds = Math.max(
          0.08,
          note.startTimeSeconds - previous.startTimeSeconds,
        );
        monophonic.push({ ...note });
      }
      continue;
    }
    monophonic.push({ ...note });
  }

  return monophonic.map((note, id) => {
    const startBeat =
      Math.round((note.startTimeSeconds / secondsPerBeat) * 4) / 4;
    const durationBeats = Math.max(
      0.25,
      Math.round((note.durationSeconds / secondsPerBeat) * 4) / 4,
    );
    return decorateNote(note, id, startBeat, durationBeats, keyMidi, mode);
  });
}

function abcPitch(midi: number): string {
  const octave = Math.floor(midi / 12) - 1;
  let name = PITCH_NAMES[((midi % 12) + 12) % 12];
  if (!name.startsWith("^")) name = "=" + name;
  if (octave >= 5) name = name.toLowerCase() + "'".repeat(octave - 5);
  else if (octave < 4) name += ",".repeat(4 - octave);
  return name;
}

function abcLength(beats: number): string {
  if (Math.abs(beats * 8 - Math.round(beats * 8)) > 1e-6) {
    const numerator = Math.max(1, Math.round(beats * 2 * 96));
    const gcd = (a: number, b: number): number => b ? gcd(b, a % b) : a;
    const divisor = gcd(numerator, 96);
    return `${numerator / divisor}/${96 / divisor}`;
  }
  const units = Math.max(1, Math.round(beats * 8));
  return units === 4 ? "" : `${units}/4`;
}

export function toAbc(
  notes: ScoreNote[],
  bpm: number,
  meter: number = 4,
  denominator: 2 | 4 | 8 | 16 = 4,
  key = "C",
): string {
  return mappedAbc(notes, bpm, meter, denominator, key).abc;
}

export function mappedAbc(
  notes: ScoreNote[],
  bpm: number,
  meter: number = 4,
  denominator: 2 | 4 | 8 | 16 = 4,
  key = "C",
  structure?: ScoreStructure,
) {
  let abc = `X:1\nT:人声转录结果\nM:${meter}/${denominator}\nL:1/8\nQ:1/4=${bpm}\nK:${key}\n`;
  const mapping: Array<{ offset: number; index: number }> = [];
  const restMapping: Array<{ offset: number; start: number; end: number }> = [];
  const bars = structure ? structuredMeasures(notes, structure)
    : scoreMeasures(notes, (meter * 4) / denominator).map((segments) => ({ segments, changes: [] }));
  for (const bar of bars) {
    const changes = [...bar.changes].filter((event) => event.beat > 0);
    const emit = (beat: number) => {
      while (changes.length && changes[0].beat <= beat + 1e-8) {
        const event = changes.shift()!;
        if (event.meter) abc += `[M:${event.meter.numerator}/${event.meter.denominator}] `;
        if (event.key) abc += `[K:${abcKey(event.key)}] `;
        if (event.bpm) abc += `[Q:1/4=${event.bpm}] `;
      }
    };
    for (const segment of bar.segments) {
      emit(segment.start);
      if (segment.index !== null)
        mapping.push({ offset: abc.length, index: segment.index });
      else
        restMapping.push({
          offset: abc.length,
          start: segment.start,
          end: segment.start + segment.duration,
        });
      abc += `${segment.index === null ? "z" : abcPitch(notes[segment.index].pitchMidi)}${abcLength(segment.duration)}${segment.index !== null && segment.continues ? "-" : ""} `;
    }
    emit(Infinity);
    abc += "| ";
  }
  return {
    abc: (structure || notes.length) ? abc.trimEnd() + "]" : abc + "z8 |]",
    mapping,
    restMapping,
  };
}

export function demoNotes(): RawNote[] {
  const pitches = [60, 60, 67, 67, 69, 69, 67, 65, 65, 64, 64, 62, 62, 60];
  let cursor = 0;
  return pitches.map((pitchMidi, i) => {
    const durationSeconds = i === 6 || i === 13 ? 0.92 : 0.44;
    const note = {
      pitchMidi,
      amplitude: 0.82,
      startTimeSeconds: cursor,
      durationSeconds,
    };
    cursor += i === 6 || i === 13 ? 1 : 0.5;
    return note;
  });
}
