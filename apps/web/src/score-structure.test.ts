import { describe, expect, it } from "vitest";
import { Midi } from "@tonejs/midi";
import type { ScoreStructure } from "@vocal-score/contracts";
import { beatAtSeconds, secondsAtBeat, measureGrid, normalizeBeatMap, keyLabel, jianpuMajorTonic } from "./score-structure";
import { displayQuantizedNotes, mappedAbc } from "./music";
import { layoutJianpu, beatAtPoint, xAtBeat } from "./jianpu-layout";
import { buildMidiBytes, buildMusicXml } from "./export";
import { renderPianoRoll } from "./piano-roll";

const structure: ScoreStructure = {
  tempo_map: [{ time_ms: 0, bpm: 120 }, { time_ms: 2000, bpm: 60 }],
  meter_map: [{ beat: 0, numerator: 4, denominator: 4 }, { beat: 4, numerator: 3, denominator: 4 }, { beat: 7, numerator: 6, denominator: 8 }],
  key_map: [{ beat: 0, tonic: 0, mode: "major" }, { beat: 5, tonic: 2, mode: "major" }, { beat: 7, tonic: 9, mode: "minor" }],
};
const notes = displayQuantizedNotes([
  { pitch_midi: 62, confidence: 1, quantized_start: 3.5, quantized_duration: 5.5 },
], 120, 60, "major", structure);
const analysis = { bpm: 120, meter: 4, meterDenominator: 4 as const, keyPitchClass: 0,
  mode: "major" as const, confidence: { bpm: 0, meter: 0, key: 0 }, structure };

describe("piecewise score structure", () => {
  it("converts positions and sustained durations across tempo changes", () => {
    expect(secondsAtBeat(4, structure.tempo_map)).toBe(2);
    expect(secondsAtBeat(7, structure.tempo_map)).toBe(5);
    expect(notes[0].startTimeSeconds).toBe(1.75);
    expect(notes[0].durationSeconds).toBe(5.25);
    for (const seconds of [-0.2, 0, 1.9, 2, 2.01, 3.5, 10])
      expect(secondsAtBeat(beatAtSeconds(seconds, structure.tempo_map), structure.tempo_map)).toBeCloseTo(seconds);
  });
  it("builds variable bars and partial pickup measures without resetting beat coordinates", () => {
    expect(measureGrid(9, structure.meter_map).map((bar) => [bar.start, bar.duration])).toEqual([[0,4],[4,3],[7,3]]);
    expect(measureGrid(6, [{ beat: 0, numerator: 4, denominator: 4 }, { beat: 1, numerator: 3, denominator: 4 }])
      .map((bar) => [bar.start, bar.duration])).toEqual([[0,1],[1,3],[4,3]]);
    expect(() => normalizeBeatMap([{ beat: 1 }])).toThrow();
    expect(() => normalizeBeatMap([{ beat: 0 }, { beat: 0 }])).toThrow();
  });
  it("preserves note identity across meter, tempo, and key boundaries", () => {
    const layout = layoutJianpu(notes, 400, 4, structure);
    expect(layout.measures.slice(0,3).map((bar) => [bar.start, bar.duration])).toEqual([[0,4],[4,3],[7,3]]);
    expect(layout.measures[1].glyphs.some((glyph) => glyph.index === 0 && glyph.start === 5)).toBe(true);
    const bar = layout.measures[2];
    expect(beatAtPoint(layout, { x: xAtBeat(bar, 8.25), y: bar.y + 60 })).toBeCloseTo(8.25);
    expect(bar.beatUnit).toBe(0.5);
    const abc = mappedAbc(notes, 120, 4, 4, "C", structure);
    expect(abc.abc).toContain("[M:3/4]");
    expect(abc.abc).toContain("[M:6/8]");
    expect(abc.abc).toContain("[K:D]");
    expect(abc.abc).toContain("[K:Am]");
    expect(abc.abc).toContain("[Q:1/4=60]");
    expect(abc.mapping.every((entry) => entry.index === 0)).toBe(true);
  });
  it("exports all changes and keeps absolute note pitch unchanged", () => {
    const midi = new Midi(buildMidiBytes(notes, analysis).buffer as ArrayBuffer);
    expect(midi.header.tempos.map((p) => [p.ticks, Math.round(p.bpm)])).toEqual([[0,120],[4 * midi.header.ppq,60]]);
    expect(midi.header.timeSignatures.map((p) => p.timeSignature)).toEqual([[4,4],[3,4],[6,8]]);
    expect(midi.header.keySignatures).toHaveLength(3);
    expect(midi.header.keySignatures[2].scale).toBe("minor");
    expect(midi.tracks[0].notes[0].midi).toBe(62);
    expect(midi.tracks[0].notes[0].duration).toBeCloseTo(5.25);
    const xml = buildMusicXml(notes, analysis);
    expect(xml).toContain('<beats>3</beats>');
    expect(xml).toContain('<beats>6</beats><beat-type>8</beat-type>');
    expect(xml).toContain('<fifths>2</fifths>');
    expect(xml).toContain('<per-minute>60</per-minute>');
    expect(xml.match(/<step>D<\/step>/g)).toHaveLength(4);
    expect(xml).toContain('<tie type="stop"/>');
  });
  it("aligns performance and F0 overlays on the same piecewise beat axis", () => {
    const svg = renderPianoRoll(notes, null, 900, 280, { bpm: 120, structure,
      frames: [{ time_seconds: 3, f0_hz: 440, periodicity: 1 }, { time_seconds: 3.1, f0_hz: 440, periodicity: 1 }],
      boundaries: [], performanceNotes: [{ startSeconds: 3, endSeconds: 4, pitchMidi: 69 }],
    });
    // Beat 5 is at 3 seconds, and the roll spans 9 quarter-note beats.
    expect(svg).toContain('class="performance-note" x="500.00"');
    expect(svg).toContain('class="f0-track" points="500.00,');
  });
  it("formats minor keys using their relative major Jianpu signature", () => {
    expect(jianpuMajorTonic({ tonic: 2, mode: "minor" })).toBe(5); // D minor -> F major
    expect(jianpuMajorTonic({ tonic: 9, mode: "minor" })).toBe(0); // A minor -> C major
    expect(keyLabel({ beat: 0, tonic: 2, mode: "minor" })).toBe("1 = F（D 小调）");
    expect(keyLabel({ beat: 0, tonic: 0, mode: "major" })).toBe("1 = C");
  });
});
