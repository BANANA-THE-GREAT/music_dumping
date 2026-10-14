import type { EditableNote, ScoreCommand } from "@vocal-score/score-core";

/** Stable IDs survive sorting, tied fragments, and switching score views. */
export class NoteSelection {
  ids = new Set<string>();
  anchor: string | null = null;

  set(ids: Iterable<string>) {
    this.ids = new Set(ids);
    this.anchor = this.ids.values().next().value ?? null;
  }

  select(id: string, order: string[], toggle = false, range = false) {
    if (range && this.anchor && order.includes(this.anchor)) {
      const ends = [order.indexOf(this.anchor), order.indexOf(id)].sort((a, b) => a - b);
      const ids = order.slice(ends[0], ends[1] + 1);
      this.ids = new Set(toggle ? [...this.ids, ...ids] : ids);
    } else if (toggle) {
      if (this.ids.has(id)) this.ids.delete(id);
      else this.ids.add(id);
      this.anchor = id;
    } else this.set([id]);
  }

  reconcile(order: string[]) {
    const valid = new Set(order);
    this.ids = new Set([...this.ids].filter((id) => valid.has(id)));
    if (this.anchor && !valid.has(this.anchor)) this.anchor = null;
  }
}

/** Clamp a shared displacement, preserving relative timing and pitch of a group. */
export function moveSelection(
  notes: EditableNote[], ids: Set<string>, deltaBeat: number, deltaPitch = 0,
): ScoreCommand {
  const selected = notes.filter((note) => ids.has(note.id));
  if (!selected.length) return { type: "batch", commands: [] };
  const beat = Math.max(deltaBeat, -Math.min(...selected.map((note) => note.quantized_start)));
  const pitch = Math.max(-Math.min(...selected.map((note) => note.pitch_midi)),
    Math.min(deltaPitch, 127 - Math.max(...selected.map((note) => note.pitch_midi))));
  return { type: "batch", commands: selected.map((note) => ({
    type: "move", noteId: note.id,
    start: note.quantized_start + beat, pitch: note.pitch_midi + pitch,
  })) };
}
