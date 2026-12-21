import { describe, expect, it } from "vitest";
import { layoutJianpu } from "./jianpu-layout";
import { layoutJianpuTies } from "./jianpu-ties";
import { cleanAndQuantize, demoNotes } from "./music";

const base = cleanAndQuantize(demoNotes(), 120)[0];
describe("jianpu sustained-note curves", () => {
  it("spans every fragment on one line and covers duration extension marks", () => {
    const notes = [{ ...base, startBeat: 3, durationBeats: 4 }];
    const layout = layoutJianpu(notes, 1000, 4);
    const fragments = layout.measures.flatMap((bar) => bar.glyphs).filter((glyph) => glyph.index === 0);
    const ties = layoutJianpuTies(layout, notes);
    expect(ties).toHaveLength(1);
    expect(ties[0].start.x).toBe(fragments[0].x + 12);
    const last = fragments.at(-1)!;
    expect(ties[0].end.x).toBe(last.x + 12 + (last.width - 12) * last.extensions / (last.extensions + 1));
    expect(ties[0].end.x - ties[0].start.x).toBeGreaterThan(100);
    expect(ties[0].path).toContain(" C ");
    expect(ties[0].fromPreviousLine).toBe(false);
    expect(ties[0].toNextLine).toBe(false);
  });
  it("continues at both edges of each wrapped line without drawing diagonal page-spanning curves", () => {
    const notes = [{ ...base, startBeat: 3, durationBeats: 15 }];
    const layout = layoutJianpu(notes, 300, 4);
    const ties = layoutJianpuTies(layout, notes);
    expect(ties).toHaveLength(3);
    expect(ties.map((tie) => [tie.fromPreviousLine, tie.toNextLine])).toEqual([[false,true],[true,true],[true,false]]);
    for (const tie of ties) {
      expect(tie.end.x).toBeGreaterThan(tie.start.x);
      expect(tie.start.y).toBe(tie.end.y);
      expect(tie.start.x).toBeGreaterThanOrEqual(0);
      expect(tie.end.x).toBeLessThanOrEqual(layout.width);
    }
    expect(ties[1].start.x).toBe(6);
    expect(ties[0].end.x).toBe(layout.width - 6);
  });
  it("does not connect separate repeated pitches or rests", () => {
    const notes = [{ ...base, startBeat: 0, durationBeats: 1 }, { ...base, startBeat: 1, durationBeats: 1 },
      { ...base, startBeat: 5, durationBeats: 1 }];
    expect(layoutJianpuTies(layoutJianpu(notes, 800, 4), notes)).toEqual([]);
  });
  it("clears upper octave dots and keeps the whole arch below the measure labels", () => {
    const notes = [{ ...base, octave: 3, startBeat: 0, durationBeats: 2.5 }];
    const layout = layoutJianpu(notes, 600, 4);
    const tie = layoutJianpuTies(layout, notes)[0];
    const glyph = layout.measures[0].glyphs[0];
    const highestDot = glyph.y + 23 - 29 - 2 * 5;
    expect(tie.start.y).toBeLessThan(highestDot - 4);
    expect(tie.start.y - 18).toBeGreaterThan(layout.measures[0].y + 17);
  });
});
