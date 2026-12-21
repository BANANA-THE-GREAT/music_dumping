import { describe, expect, it } from "vitest";
import {
  cleanAndQuantize,
  demoNotes,
  displayQuantizedNotes,
  mappedAbc,
  toAbc,
} from "./music";

describe("score pipeline", () => {
  it("maps a C major demo to numbered notation degrees", () => {
    const notes = cleanAndQuantize(demoNotes(), 120);
    expect(notes.slice(0, 4).map((n) => n.degree)).toEqual([1, 1, 5, 5]);
    expect(notes.every((n) => n.durationBeats >= 0.25)).toBe(true);
  });
  it("creates a valid ABC header and pitches", () => {
    const abc = toAbc(cleanAndQuantize(demoNotes(), 120), 120);
    expect(abc).toContain("M:4/4");
    expect(abc).toContain("Q:1/4=120");
    expect(abc).toContain("C");
  });
  it("maps staff rests to their score intervals", () => {
    const result = mappedAbc(
      [{ ...cleanAndQuantize(demoNotes(), 120)[0], startBeat: 1 }],
      120,
    );
    expect(result.restMapping).toEqual([
      expect.objectContaining({ start: 0, end: 1 }),
    ]);
  });
  it("writes compound meter with an eighth-note denominator", () => {
    const abc = toAbc(cleanAndQuantize(demoNotes(), 120), 120, 6, 8, "C");
    expect(abc).toContain("M:6/8");
  });
  it("renders every authoritative project note without local overlap filtering", () => {
    const projectNotes = [
      {
        pitch_midi: 60,
        confidence: 0.9,
        quantized_start: 0,
        quantized_duration: 2,
      },
      {
        pitch_midi: 62,
        confidence: 0.9,
        quantized_start: 1,
        quantized_duration: 1,
      },
    ];
    expect(displayQuantizedNotes(projectNotes, 120)).toHaveLength(2);
  });
  it("maps minor keys to relative-major Jianpu degrees and octaves", () => {
    const projectNotes = [62, 65, 67, 69, 72, 73].map((pitch_midi, index) => ({
      pitch_midi,
      confidence: 0.9,
      quantized_start: index,
      quantized_duration: 1,
    }));
    // D minor (tonic 2) => 1 = F (F4 = MIDI 65), so D4 is low 6, F4..C5 are 1..5, C#5 is #5.
    const notes = displayQuantizedNotes(projectNotes, 90, 62, "minor");
    expect(notes.map((n) => [n.degree, n.octave, n.accidental])).toEqual([
      [6, -1, 0],
      [1, 0, 0],
      [2, 0, 0],
      [3, 0, 0],
      [5, 0, 0],
      [5, 0, 1],
    ]);
  });
});
