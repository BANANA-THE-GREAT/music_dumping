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
const PADDING = 24;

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
        glyph.y < area.y + area.height && glyph.y + glyph.height > area.y) ids.add(glyph.index);
  }
  return [...ids];
}

/** Geometry is independent of SVG and input events; beat coordinates remain authoritative. */
export function layoutJianpu(notes: ScoreNote[], availableWidth: number, beats: number, structure?: ScoreStructure): JianpuLayout {
  const bars = structure ? structuredMeasures(notes, structure) : scoreMeasures(notes, beats).map((segments, i) => ({
    start: i * beats, duration: beats, meter: { denominator: 4 }, segments, changes: [] as Array<{ beat: number; labels: string[] }>,
  }));
  const end = bars.length ? bars.at(-1)!.start + bars.at(-1)!.duration : 0;
  const meter = structure ? atBeat(structure.meter_map, end) : { numerator: beats, denominator: 4 };
  const all = [...bars, { start: end, duration: meter.numerator * 4 / meter.denominator,
    meter, segments: [], changes: [] }];
  const prepared = all.map((bar) => {
    const items = bar.segments;
    const parts = items.flatMap((segment) => {
      let start = segment.start;
      return rhythmParts(segment.duration).map((part, i, sequence) => {
        const result = { ...part, index: segment.index, start,
          continues: segment.continues || i < sequence.length - 1 };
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
    const changeClearance = Math.max(0, bar.changes.filter((event) => event.beat > 0).length - 1) * 13;
    const noteTop = 32 + octaveClearance + changeClearance + (hasTie ? 20 : 0);
    return { parts, positions, start, duration, changes: bar.changes,
      noteTop,
      beatUnit: 4 / bar.meter.denominator, width: Math.max(210, positions.length * 34 + PADDING * 2),
      height: Math.max(124, noteTop + 56 + Math.max(1, ...voices.values()) * 44) };
  });
  const width = Math.max(300, availableWidth, ...prepared.map((measure) => measure.width));
  const measures: JianpuMeasure[] = [];
  let rowY = 12;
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
      const room = measureWidth - 2 * PADDING - (item.positions.length - 1) * 26;
      const measure: JianpuMeasure = {
        x, y: rowY, width: measureWidth, height, number: measures.length + 1,
        start: item.start, duration: item.duration, extra: measures.length === bars.length,
        changes: item.changes, beatUnit: item.beatUnit,
        anchors: item.positions.map((beat, index) => ({
          beat, x: x + PADDING + index * 26 + room * (beat - item.start) / item.duration,
        })), glyphs: [],
      };
      const lanes = new Map<number, number>();
      for (const part of item.parts) {
        const lane = lanes.get(part.start) ?? 0;
        lanes.set(part.start, lane + 1);
        const left = xAtBeat(measure, part.start);
        const right = xAtBeat(measure, part.start + part.duration);
        measure.glyphs.push({ ...part, x: left - 12, y: rowY + noteTop + lane * 44,
          width: Math.max(24, right - left - 2), height: 42 });
      }
      measures.push(measure);
      x += measureWidth;
    }
    rowY += height;
    offset += count;
  }
  return { width, height: rowY + 12, measures };
}
