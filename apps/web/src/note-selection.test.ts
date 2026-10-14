import { describe, expect, it } from "vitest";
import { applyCommand, type EditableNote } from "@vocal-score/score-core";
import { moveSelection, NoteSelection } from "./note-selection";

const note = (id: string, start: number, pitch: number): EditableNote => ({
  id, quantized_start: start, quantized_duration: 1, pitch_midi: pitch,
  source_start_ms: start * 500, source_end_ms: (start + 1) * 500,
  confidence: 1, origin: "model",
});
describe("stable note selection", () => {
  it("toggles IDs and selects a backwards range using a persistent anchor", () => {
    const selection = new NoteSelection();
    const order = ["a", "b", "c", "d"];
    selection.select("c", order);
    selection.select("a", order, false, true);
    expect([...selection.ids]).toEqual(["a", "b", "c"]);
    selection.select("d", order, false, true);
    expect([...selection.ids]).toEqual(["c", "d"]);
    selection.select("a", order, true);
    selection.select("c", order, true);
    expect([...selection.ids]).toEqual(["d", "a"]);
    selection.reconcile(["d", "b", "a"]);
    expect([...selection.ids]).toEqual(["d", "a"]);
  });
  it("clamps the whole group while preserving spacing and pitch intervals", () => {
    const original = [note("a", 1, 125), note("b", 3, 127), note("other", 6, 60)];
    const command = moveSelection(original, new Set(["a", "b"]), -10, 4);
    const moved = applyCommand(original, command);
    expect(moved.map((n) => [n.id, n.quantized_start, n.pitch_midi])).toEqual([
      ["a", 0, 125], ["b", 2, 127], ["other", 6, 60],
    ]);
    expect(original[0].quantized_start).toBe(1);
  });
});
