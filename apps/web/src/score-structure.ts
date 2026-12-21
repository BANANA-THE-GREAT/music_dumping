import type { KeyPoint, MeterPoint, ScoreStructure, TempoPoint } from "@vocal-score/contracts";
import type { MusicalAnalysis } from "./types";

export const KEY_NAMES = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"];
export function defaultStructure(analysis: MusicalAnalysis): ScoreStructure {
  return analysis.structure ?? {
    tempo_map: [{ time_ms: 0, bpm: analysis.bpm }],
    meter_map: [{ beat: 0, numerator: analysis.meter, denominator: analysis.meterDenominator }],
    key_map: [{ beat: 0, tonic: analysis.keyPitchClass, mode: analysis.mode }],
  };
}
export function atBeat<T extends { beat: number }>(points: T[], beat: number): T {
  return [...points].reverse().find((point) => point.beat <= beat + 1e-8) ?? points[0];
}
export function normalizeBeatMap<T extends { beat: number }>(points: T[]): T[] {
  const sorted = points.map((point) => ({ ...point })).sort((a, b) => a.beat - b.beat);
  if (!sorted.length || sorted[0].beat !== 0 || sorted.some((p, i) =>
    !Number.isFinite(p.beat) || p.beat < 0 || (i > 0 && p.beat - sorted[i - 1].beat < 1e-6)))
    throw new Error("首个变化点必须位于第 1 拍，后续位置不能重复");
  return sorted;
}
export function secondsAtBeat(beat: number, points: TempoPoint[]): number {
  if (beat < 0) return beat * 60 / points[0].bpm;
  let remaining = beat;
  for (let i = 0; i < points.length; i++) {
    const point = points[i];
    const length = i + 1 < points.length ? (points[i + 1].time_ms - point.time_ms) * point.bpm / 60000 : Infinity;
    if (remaining <= length) return point.time_ms / 1000 + remaining * 60 / point.bpm;
    remaining -= length;
  }
  throw new Error("缺少速度设置");
}
export function beatAtSeconds(seconds: number, points: TempoPoint[]): number {
  if (seconds < 0) return seconds * points[0].bpm / 60;
  let beat = 0;
  for (let i = 0; i < points.length; i++) {
    const start = points[i].time_ms / 1000;
    if (seconds <= start) break;
    const end = Math.min(seconds, points[i + 1]?.time_ms / 1000 || Infinity);
    beat += (end - start) * points[i].bpm / 60;
  }
  return beat;
}
export interface ScoreMeasure { start: number; duration: number; meter: MeterPoint }
export function measureGrid(end: number, meters: MeterPoint[]): ScoreMeasure[] {
  const bars: ScoreMeasure[] = [];
  let start = 0;
  while (start < end - 1e-8 || !bars.length) {
    const meter = atBeat(meters, start);
    const next = meters.find((p) => p.beat > start + 1e-8)?.beat ?? Infinity;
    const duration = Math.min(meter.numerator * 4 / meter.denominator, next - start);
    bars.push({ start, duration, meter });
    start += duration;
  }
  return bars;
}
export function jianpuMajorTonic(key: Pick<KeyPoint, "tonic" | "mode">) {
  const tonic = ((key.tonic % 12) + 12) % 12;
  return key.mode === "minor" ? (tonic + 3) % 12 : tonic;
}
export function keyLabel(key: KeyPoint) {
  const tonic = KEY_NAMES[((key.tonic % 12) + 12) % 12];
  return key.mode === "minor"
    ? `1 = ${KEY_NAMES[jianpuMajorTonic(key)]}（${tonic} 小调）`
    : `1 = ${tonic}`;
}
export function abcKey(key: KeyPoint) {
  return KEY_NAMES[key.tonic].replace("♯", "#").replace("♭", "b") + (key.mode === "minor" ? "m" : "");
}
export function keyFifths(key: KeyPoint) {
  const major = key.mode === "minor" ? (key.tonic + 3) % 12 : key.tonic;
  const index = [0, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10, 5].indexOf(major);
  return index <= 6 ? index : index - 12;
}
export function structureChanges(structure: ScoreStructure) {
  const changes = new Map<number, { beat: number; labels: string[]; meter?: MeterPoint; key?: KeyPoint; bpm?: number }>();
  const get = (beat: number) => {
    if (!changes.has(beat)) changes.set(beat, { beat, labels: [] });
    return changes.get(beat)!;
  };
  for (const meter of structure.meter_map) {
    const event = get(meter.beat);
    event.meter = meter;
    event.labels.push(`${meter.numerator}/${meter.denominator}`);
  }
  for (const key of structure.key_map) {
    const event = get(key.beat);
    event.key = key;
    event.labels.push(keyLabel(key));
  }
  for (const tempo of structure.tempo_map) {
    const event = get(beatAtSeconds(tempo.time_ms / 1000, structure.tempo_map));
    event.bpm = tempo.bpm;
    event.labels.push(`♩ = ${tempo.bpm}`);
  }
  return [...changes.values()].sort((a, b) => a.beat - b.beat);
}
