import type { ScoreStructure } from "@vocal-score/contracts";
import { atBeat, jianpuMajorTonic } from "./score-structure";
import type { JianpuGlyph, JianpuLayout, JianpuMeasure, Point } from "./jianpu-layout";
import type { ScoreNote } from "./types";

export interface JianpuTie {
  index: number;
  start: Point;
  end: Point;
  fromPreviousLine: boolean;
  toNextLine: boolean;
  path: string;
}

/** A thin tapered arch, with exact note anchors and bounded curvature on long spans. */
export function tiePath(start: Point, end: Point) {
  const width = end.x - start.x;
  const rise = Math.min(18, Math.max(7, width * 0.1));
  const top = Math.min(start.y, end.y) - rise;
  const a = start.x + width * 0.22, b = end.x - width * 0.22;
  return `M ${start.x} ${start.y} C ${a} ${top} ${b} ${top} ${end.x} ${end.y} C ${b} ${top + 1.8} ${a} ${top + 1.8} ${start.x} ${start.y} Z`;
}

/** Connect fragments of a single sustained note, never separate repeated notes or rests. */
export function layoutJianpuTies(layout: JianpuLayout, notes: ScoreNote[], structure?: ScoreStructure): JianpuTie[] {
  type Fragment = { glyph: JianpuGlyph; measure: JianpuMeasure };
  const byNote = new Map<number, Fragment[]>();
  for (const measure of layout.measures) for (const glyph of measure.glyphs) {
    if (glyph.index === null) continue;
    const fragments = byNote.get(glyph.index) ?? [];
    fragments.push({ glyph, measure });
    byNote.set(glyph.index, fragments);
  }
  const ties: JianpuTie[] = [];
  for (const [index, fragments] of byNote) {
    fragments.sort((a, b) => a.glyph.start - b.glyph.start);
    let chain: Fragment[] = [];
    const finish = () => {
      if (chain.length < 2) { chain = []; return; }
      const rows: Fragment[][] = [];
      for (const fragment of chain) {
        if (rows.at(-1)?.[0].measure.y !== fragment.measure.y) rows.push([]);
        rows.at(-1)!.push(fragment);
      }
      for (const [rowIndex, row] of rows.entries()) {
        const first = row[0], last = row.at(-1)!;
        const fromPreviousLine = rowIndex > 0, toNextLine = rowIndex < rows.length - 1;
        const measures = layout.measures.filter((bar) => bar.y === first.measure.y && !bar.extra);
        const top = Math.min(...row.map(({ glyph }) => {
          const octave = structure
            ? Math.floor((notes[index].pitchMidi - 60 - jianpuMajorTonic(atBeat(structure.key_map, glyph.start))) / 12)
            : notes[index].octave;
          return glyph.y - 8 - Math.max(0, octave) * 5;
        }));
        const start = { x: fromPreviousLine ? measures[0].x + 6 : first.glyph.x + 12, y: top };
        const finalExtension = last.glyph.extensions
          ? (last.glyph.width - 12) * last.glyph.extensions / (last.glyph.extensions + 1) : 0;
        const end = { x: toNextLine ? measures.at(-1)!.x + measures.at(-1)!.width - 6
          : last.glyph.x + 12 + finalExtension, y: top };
        ties.push({ index, start, end, fromPreviousLine, toNextLine, path: tiePath(start, end) });
      }
      chain = [];
    };
    for (const fragment of fragments) {
      const previous = chain.at(-1)?.glyph;
      if (previous && (!previous.continues || Math.abs(previous.start + previous.duration - fragment.glyph.start) > 1e-7)) finish();
      chain.push(fragment);
    }
    finish();
  }
  return ties;
}
