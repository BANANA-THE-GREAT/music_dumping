import { describe, expect, it } from "vitest";
import { cleanAndQuantize, demoNotes } from "./music";
import { beatAtPoint, intersectingNotes, layoutJianpu, noteTargetAtPoint, xAtBeat } from "./jianpu-layout";

const base = cleanAndQuantize(demoNotes(), 120)[0];
describe("jianpu editing geometry", () => {
  it("maps a drop on another line back to a musical beat", () => {
    const layout = layoutJianpu([{ ...base, startBeat: 0, durationBeats: 12 }], 300, 4);
    const bar = layout.measures[2];
    expect(bar.y).toBeGreaterThan(layout.measures[0].y);
    expect(beatAtPoint(layout, { x: xAtBeat(bar, 9.5), y: bar.y + 60 })).toBeCloseTo(9.5);
    expect(layout.measures.at(-1)?.extra).toBe(true);
  });
  it("deduplicates tied fragments and ignores rests in a marquee", () => {
    const layout = layoutJianpu([{ ...base, startBeat: 3, durationBeats: 6 }], 700, 4);
    expect(layout.measures.filter((m) => m.glyphs.some((g) => g.index === 0))).toHaveLength(3);
    expect(intersectingNotes(layout, { x: 0, y: 0, width: layout.width, height: layout.height })).toEqual([0]);
  });
  it("keeps short notes apart and supports a compound meter", () => {
    const notes = Array.from({ length: 12 }, (_, i) => ({ ...base, startBeat: i / 8, durationBeats: 0.125 }));
    const layout = layoutJianpu(notes, 300, 3);
    const bar = layout.measures[0];
    expect(layout.measures[1].start).toBe(3);
    for (let i = 1; i < bar.glyphs.length; i++)
      expect(bar.glyphs[i].x - bar.glyphs[i - 1].x).toBeGreaterThanOrEqual(26);
  });
  it("attaches leading grace notes to their host note without leaving a rest", () => {
    const notes = [
      { ...base, startBeat: 0, durationBeats: 0.75, lyric: "不" },
      { ...base, startBeat: 0.75, durationBeats: 0.25, ornament: "grace_before" as const },
      { ...base, startBeat: 1, durationBeats: 1, lyric: "堪" },
    ];
    const layout = layoutJianpu(notes, 600, 4);
    const bar = layout.measures[0];
    const hostGlyph = bar.glyphs.find((g) => g.index === 2);
    expect(hostGlyph?.graceNotes).toEqual([1]);
    // Previous note absorbed the 0.25 pickup beat so no spurious rest appears before beat 1.
    expect(bar.glyphs.some((g) => g.index === null && g.start < 1)).toBe(false);
    expect(intersectingNotes(layout, { x: 0, y: 0, width: layout.width, height: layout.height })).toEqual([0, 2, 1]);
  });
  it("resolves nearest note target when dragging a lyric under another note", () => {
    const notes = [
      { ...base, startBeat: 0, durationBeats: 1, lyric: "人" },
      { ...base, startBeat: 1, durationBeats: 1 },
    ];
    const layout = layoutJianpu(notes, 600, 4);
    const bar = layout.measures[0];
    const secondGlyph = bar.glyphs.find((g) => g.index === 1)!;
    const hit = noteTargetAtPoint(layout, { x: secondGlyph.x + 14, y: secondGlyph.y + 44 });
    expect(hit?.noteIndex).toBe(1);
    expect(hit?.measure.number).toBe(1);
    expect(noteTargetAtPoint(layout, { x: 580, y: 500 })).toBeNull();
  });
});
