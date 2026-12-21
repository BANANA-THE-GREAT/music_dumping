import type { ScoreStructure } from "@vocal-score/contracts";
import { atBeat, jianpuMajorTonic } from "./score-structure";
import { rhythmParts, scoreMeasures, structuredMeasures } from "./notation";
import type { ScoreNote } from "./types";

export interface Point { x: number; y: number }
export interface Bounds extends Point { width: number; height: number }
export interface JianpuGlyph extends Bounds {
  index: number | null;
  start: number;
  duration: number;
  dots: number;
  underlines: number;
  extensions: number;
  continues: boolean;
  graceNotes?: number[];
}
export interface JianpuMeasure extends Bounds {
  number: number;
  start: number;
  duration: number;
  extra: boolean;
  anchors: Array<{ beat: number; x: number }>;
  glyphs: JianpuGlyph[];
  changes: Array<{ beat: number; labels: string[] }>;
  beatUnit: number;
}
export interface JianpuLayout { width: number; height: number; measures: JianpuMeasure[] }
export interface LyricDropTarget {
  noteIndex: number;
  measure: JianpuMeasure;
  cx: number;
  cy: number;
  lyricY: number;
  isGrace: boolean;
}
const PADDING = 14;
const SLOT_MIN = 26;

function beatStrength(beat: number) {
  const frac = ((beat % 1) + 1) % 1;
  if (frac < 1e-4 || frac > 1 - 1e-4) return 3;
  if (Math.abs(frac - 0.5) < 1e-4) return 2;
  return 1;
}

/**
 * Separate leading grace notes (ornament === "grace_before") from main beat occupancy so they
 * render as compact superscript ornaments attached to their host note without leaving 16th rests.
 */
function prepareLayoutNotes(notes: ScoreNote[]) {
  const ordered = notes
    .map((note, originalIndex) => ({ note, originalIndex }))
    .sort((a, b) => a.note.startBeat - b.note.startBeat || a.originalIndex - b.originalIndex);

  const graceByHost = new Map<number, number[]>();
  const skipIndices = new Set<number>();
  const visualOverrides = new Map<number, { startBeat: number; durationBeats: number }>();

  for (let i = 0; i < ordered.length; i++) {
    const entry = ordered[i];
    if (entry.note.ornament !== "grace_before") continue;
    let hostPos = i + 1;
    while (hostPos < ordered.length && ordered[hostPos].note.ornament === "grace_before") {
      hostPos++;
    }
    if (hostPos >= ordered.length) continue;
    const host = ordered[hostPos];
    skipIndices.add(entry.originalIndex);
    const list = graceByHost.get(host.originalIndex) ?? [];
    list.push(entry.originalIndex);
    graceByHost.set(host.originalIndex, list);

    // Absorb the grace note's beat slice cleanly into either host (if grace ate the beat) or prev.
    const gStart = entry.note.startBeat;
    const gEnd = gStart + entry.note.durationBeats;
    const hostCur = visualOverrides.get(host.originalIndex) ?? {
      startBeat: host.note.startBeat,
      durationBeats: host.note.durationBeats,
    };
    if (Math.abs(gEnd - hostCur.startBeat) < 1e-6 && beatStrength(gStart) > beatStrength(hostCur.startBeat)) {
      visualOverrides.set(host.originalIndex, {
        startBeat: gStart,
        durationBeats: hostCur.durationBeats + entry.note.durationBeats,
      });
    } else if (i > 0) {
      let prevPos = i - 1;
      while (prevPos >= 0 && skipIndices.has(ordered[prevPos].originalIndex)) prevPos--;
      if (prevPos >= 0) {
        const prev = ordered[prevPos];
        const prevCur = visualOverrides.get(prev.originalIndex) ?? {
          startBeat: prev.note.startBeat,
          durationBeats: prev.note.durationBeats,
        };
        if (Math.abs(prevCur.startBeat + prevCur.durationBeats - gStart) < 1e-6) {
          visualOverrides.set(prev.originalIndex, {
            startBeat: prevCur.startBeat,
            durationBeats: prevCur.durationBeats + entry.note.durationBeats,
          });
        }
      }
    }
  }

  const mainNotes: ScoreNote[] = [];
  const mainToOriginal: number[] = [];
  for (let i = 0; i < notes.length; i++) {
    if (skipIndices.has(i)) continue;
    const override = visualOverrides.get(i);
    mainNotes.push(override ? { ...notes[i], ...override } : notes[i]);
    mainToOriginal.push(i);
  }
  return { mainNotes, mainToOriginal, graceByHost };
}

function interpolate(value: number, points: Array<[number, number]>) {
  const clamped = Math.max(points[0][0], Math.min(points.at(-1)![0], value));
  const index = Math.max(0, points.findIndex((point) => point[0] >= clamped) - 1);
  const [a, b] = [points[index], points[index + 1] ?? points[index]];
  return a[1] + (b[0] === a[0] ? 0 : (clamped - a[0]) / (b[0] - a[0]) * (b[1] - a[1]));
}
export function xAtBeat(measure: JianpuMeasure, beat: number) {
  return interpolate(beat, measure.anchors.map((point) => [point.beat, point.x]));
}
export function beatAtPoint(layout: JianpuLayout, point: Point): number {
  let nearest = layout.measures[0];
  let distance = Infinity;
  for (const measure of layout.measures) {
    const dx = Math.max(measure.x - point.x, 0, point.x - measure.x - measure.width);
    const dy = Math.max(measure.y - point.y, 0, point.y - measure.y - measure.height);
    const d = dx * dx + dy * dy * 4;
    if (d < distance) { nearest = measure; distance = d; }
  }
  return interpolate(point.x, nearest.anchors.map((anchor) => [anchor.x, anchor.beat]));
}
export function measureAtBeat(layout: JianpuLayout, beat: number) {
  return layout.measures.find((measure) => beat >= measure.start && beat < measure.start + measure.duration)
    ?? layout.measures.at(-1)!;
}
export function intersectingNotes(layout: JianpuLayout, area: Bounds) {
  const ids = new Set<number>();
  for (const measure of layout.measures) for (const glyph of measure.glyphs) {
    if (glyph.index !== null && glyph.x < area.x + area.width && glyph.x + glyph.width > area.x &&
        glyph.y < area.y + area.height && glyph.y + glyph.height > area.y) {
      ids.add(glyph.index);
      for (const graceIndex of glyph.graceNotes ?? []) ids.add(graceIndex);
    }
  }
  return [...ids];
}

/** Geometry is independent of SVG and input events; beat coordinates remain authoritative. */
export function layoutJianpu(notes: ScoreNote[], availableWidth: number, beats: number, structure?: ScoreStructure): JianpuLayout {
  const { mainNotes, mainToOriginal, graceByHost } = prepareLayoutNotes(notes);
  const bars = structure ? structuredMeasures(mainNotes, structure) : scoreMeasures(mainNotes, beats).map((segments, i) => ({
    start: i * beats, duration: beats, meter: { denominator: 4 }, segments, changes: [] as Array<{ beat: number; labels: string[] }>,
  }));
  const end = bars.length ? bars.at(-1)!.start + bars.at(-1)!.duration : 0;
  const meter = structure ? atBeat(structure.meter_map, end) : { numerator: beats, denominator: 4 };
  const all = [...bars, { start: end, duration: meter.numerator * 4 / meter.denominator,
    meter, segments: [], changes: [] }];
  const hasLyrics = notes.some((note) => Boolean(note.lyric));
  const attachedHosts = new Set<number>();
  const prepared = all.map((bar) => {
    const items = bar.segments;
    const parts = items.flatMap((segment) => {
      const originalIndex = segment.index === null ? null : mainToOriginal[segment.index];
      let start = segment.start;
      return rhythmParts(segment.duration).map((part, i, sequence) => {
        const isHostFirst = originalIndex !== null && i === 0 && !attachedHosts.has(originalIndex);
        const graceNotes = isHostFirst ? graceByHost.get(originalIndex) : undefined;
        if (isHostFirst) attachedHosts.add(originalIndex);
        const result = {
          ...part,
          index: originalIndex,
          start,
          continues: segment.continues || i < sequence.length - 1,
          graceNotes,
        };
        start += part.duration;
        return result;
      });
    });
    const { start, duration } = bar;
    const positions = [...new Set([start, start + duration, ...parts.map((part) => part.start), ...bar.changes.map((event) => event.beat)])].sort((a, b) => a - b);
    const voices = new Map<number, number>();
    for (const part of parts) voices.set(part.start, (voices.get(part.start) ?? 0) + 1);
    const octaveClearance = Math.max(0, ...parts.map((part) => {
      if (part.index === null) return 0;
      const note = notes[part.index];
      return structure ? Math.floor((note.pitchMidi - 60 - jianpuMajorTonic(atBeat(structure.key_map, part.start))) / 12)
        : note.octave;
    })) * 5;
    const hasTie = parts.some((part) => part.index !== null &&
      (part.continues || part.start > notes[part.index].startBeat + 1e-8));
    const hasGrace = parts.some((part) => Boolean(part.graceNotes?.length));
    const graceTotal = parts.reduce((sum, part) => sum + (part.graceNotes?.length ?? 0), 0);
    const changeClearance = Math.max(0, bar.changes.filter((event) => event.beat > 0).length - 1) * 13;
    const noteTop = (hasTie ? 30 : 22) + octaveClearance + changeClearance + (hasTie ? 20 : hasGrace ? 10 : 0);
    const lyricExtra = hasLyrics ? 20 : 0;
    return {
      parts, positions, start, duration, changes: bar.changes,
      noteTop,
      beatUnit: 4 / bar.meter.denominator,
      width: Math.max(150, positions.length * SLOT_MIN + PADDING * 2 + graceTotal * 14),
      height: Math.max(92 + lyricExtra, noteTop + 34 + lyricExtra + Math.max(1, ...voices.values()) * 36),
    };
  });
  const width = Math.max(300, availableWidth, ...prepared.map((measure) => measure.width));
  const measures: JianpuMeasure[] = [];
  let rowY = 8;
  let offset = 0;
  while (offset < prepared.length) {
    let count = 1;
    let used = prepared[offset].width;
    while (offset + count < prepared.length && used + prepared[offset + count].width <= width) {
      used += prepared[offset + count].width;
      count++;
    }
    const row = prepared.slice(offset, offset + count);
    const height = Math.max(...row.map((measure) => measure.height));
    const noteTop = Math.max(...row.map((measure) => measure.noteTop));
    let x = 0;
    for (const item of row) {
      const measureWidth = item.width + (width - used) / count;
      const room = Math.max(0, measureWidth - 2 * PADDING - (item.positions.length - 1) * SLOT_MIN);
      const measure: JianpuMeasure = {
        x, y: rowY, width: measureWidth, height, number: measures.length + 1,
        start: item.start, duration: item.duration, extra: measures.length === bars.length,
        changes: item.changes, beatUnit: item.beatUnit,
        anchors: item.positions.map((beat, index) => ({
          beat, x: x + PADDING + index * SLOT_MIN + room * (beat - item.start) / item.duration,
        })), glyphs: [],
      };
      const lanes = new Map<number, number>();
      for (const part of item.parts) {
        const lane = lanes.get(part.start) ?? 0;
        lanes.set(part.start, lane + 1);
        const left = xAtBeat(measure, part.start);
        const right = xAtBeat(measure, part.start + part.duration);
        measure.glyphs.push({ ...part, x: left - 12, y: rowY + noteTop + lane * 36,
          width: Math.max(22, right - left - 2), height: 36 });
      }
      measures.push(measure);
      x += measureWidth;
    }
    rowY += height;
    offset += count;
  }
  return { width, height: rowY + 8, measures };
}

export function noteTargetAtPoint(layout: JianpuLayout, point: Point): LyricDropTarget | null {
  let best: LyricDropTarget | null = null;
  let bestDist = Infinity;
  for (const measure of layout.measures) {
    if (measure.extra) continue;
    if (point.y < measure.y - 12 || point.y > measure.y + measure.height + 16) continue;
    for (const glyph of measure.glyphs) {
      if (glyph.index === null) continue;
      const cx = glyph.x + 12;
      const cy = glyph.y + 23;
      const lyricY = cy + 19 + glyph.underlines * 4;
      const dx = Math.abs(point.x - cx);
      if (dx <= 32 && dx < bestDist) {
        bestDist = dx;
        best = { noteIndex: glyph.index, measure, cx, cy, lyricY, isGrace: false };
      }
      const graces = glyph.graceNotes ?? [];
      for (let pos = 0; pos < graces.length; pos++) {
        const gx = glyph.x + 12 - 13 - (graces.length - 1 - pos) * 12;
        const gy = glyph.y + 8;
        const gdx = Math.abs(point.x - gx);
        const gdy = Math.abs(point.y - gy);
        if (gdx <= 10 && gdy <= 14 && gdx < bestDist) {
          bestDist = gdx;
          best = { noteIndex: graces[pos], measure, cx: gx, cy: gy, lyricY: gy + 16, isGrace: true };
        }
      }
    }
  }
  return best;
}
