export interface EditableNote {
  id: string;
  source_start_ms: number;
  source_end_ms: number;
  source_note_ids?: string[];
  pitch_midi: number;
  confidence: number;
  quantized_start: number;
  quantized_duration: number;
  origin: "model" | "user";
  lyric?: string | null;
  lyric_melisma?: boolean;
  ornament?: "grace_before" | null;
}

export type ScoreCommand =
  | { type: "batch"; commands: ScoreCommand[] }
  | { type: "add"; note: EditableNote }
  | { type: "delete"; noteId: string }
  | { type: "move"; noteId: string; start: number; pitch: number }
  | { type: "resize"; noteId: string; duration: number }
  | { type: "split"; noteId: string; at: number; rightId: string }
  | { type: "merge"; leftId: string; rightId: string }
  | { type: "set_ornament"; noteId: string; ornament: "grace_before" | null }
  | { type: "set_lyric"; noteId: string; lyric: string | null; lyricMelisma?: boolean };

const clone = (notes: EditableNote[]) =>
  notes.map((note) => ({
    ...note,
    source_note_ids: note.source_note_ids ? [...note.source_note_ids] : undefined,
  }));
const positive = (value: number) => Math.max(0.125, value);

/** Reject newly introduced/increased time overlaps, but allow repairing existing polyphony. */
export function increasedTimingOverlap(before: EditableNote[], after: EditableNote[]) {
  const previous = new Map(before.map((note) => [note.id, note]));
  const sorted = [...after].sort((a, b) => a.quantized_start - b.quantized_start);
  const overlap = (a: EditableNote, b: EditableNote) => Math.max(0,
    Math.min(a.quantized_start + a.quantized_duration, b.quantized_start + b.quantized_duration)
      - Math.max(a.quantized_start, b.quantized_start));
  for (let i = 0; i < sorted.length; i++) {
    const left = sorted[i];
    for (let j = i + 1; j < sorted.length; j++) {
      const right = sorted[j];
      if (right.quantized_start >= left.quantized_start + left.quantized_duration - 1e-8) break;
      const oldLeft = previous.get(left.id), oldRight = previous.get(right.id);
      const oldOverlap = oldLeft && oldRight ? overlap(oldLeft, oldRight) : 0;
      if (overlap(left, right) > oldOverlap + 1e-8)
        return { noteIds: [left.id, right.id], beat: Math.max(left.quantized_start, right.quantized_start) };
    }
  }
  return null;
}

export function applyCommand(notes: EditableNote[], command: ScoreCommand): EditableNote[] {
  const next = clone(notes);
  switch (command.type) {
    case "batch":
      return command.commands.reduce(applyCommand, next);
    case "add":
      return [...next, { ...command.note, origin: "user" as const }].sort(
        (left, right) => left.quantized_start - right.quantized_start,
      );
    case "delete":
      return next.filter((note) => note.id !== command.noteId);
    case "move":
      return next
        .map((note) =>
          note.id === command.noteId
            ? {
                ...note,
                quantized_start: Math.max(0, command.start),
                pitch_midi: Math.max(0, Math.min(127, command.pitch)),
                origin: "user" as const,
              }
            : note,
        )
        .sort((left, right) => left.quantized_start - right.quantized_start);
    case "resize":
      return next.map((note) =>
        note.id === command.noteId
          ? { ...note, quantized_duration: positive(command.duration), origin: "user" }
          : note,
      );
    case "split":
      return next.flatMap((note) => {
        if (note.id !== command.noteId) return note;
        const offset = command.at - note.quantized_start;
        if (offset < 0.125 || note.quantized_duration - offset < 0.125) return note;
        const sourceSplit = Math.round(
          note.source_start_ms +
            ((note.source_end_ms - note.source_start_ms) * offset) /
              note.quantized_duration,
        );
        return [
          {
            ...note,
            source_end_ms: sourceSplit,
            quantized_duration: offset,
            origin: "user" as const,
          },
          {
            ...note,
            id: command.rightId,
            source_start_ms: sourceSplit,
            quantized_start: command.at,
            quantized_duration: note.quantized_duration - offset,
            origin: "user" as const,
          },
        ];
      });
    case "set_ornament":
      return next.map((note) =>
        note.id === command.noteId
          ? {
              ...note,
              ornament: command.ornament,
              lyric: command.ornament === "grace_before" ? null : note.lyric,
              lyric_melisma: command.ornament === "grace_before" ? false : note.lyric_melisma,
              origin: "user" as const,
            }
          : note,
      );
    case "set_lyric":
      return next.map((note) =>
        note.id === command.noteId
          ? {
              ...note,
              lyric: command.lyric,
              lyric_melisma: command.lyricMelisma ?? false,
              origin: "user" as const,
            }
          : note,
      );
    case "merge": {
      const left = next.find((note) => note.id === command.leftId);
      const right = next.find((note) => note.id === command.rightId);
      if (!left || !right || left.pitch_midi !== right.pitch_midi) return next;
      const end = Math.max(
        left.quantized_start + left.quantized_duration,
        right.quantized_start + right.quantized_duration,
      );
      return next
        .filter((note) => note.id !== right.id)
        .map((note) =>
          note.id === left.id
            ? {
                ...note,
                source_end_ms: Math.max(left.source_end_ms, right.source_end_ms),
                source_note_ids: [
                  ...new Set([
                    ...(left.source_note_ids ?? []),
                    ...(right.source_note_ids ?? []),
                  ]),
                ],
                quantized_duration: end - left.quantized_start,
                origin: "user" as const,
              }
            : note,
        );
    }
  }
}

export class ScoreHistory {
  private past: EditableNote[][] = [];
  private future: EditableNote[][] = [];

  constructor(private current: EditableNote[]) {
    this.current = clone(current);
  }

  checkpoint() {
    return { current: clone(this.current), past: this.past.map(clone), future: this.future.map(clone) };
  }

  restore(checkpoint: ReturnType<ScoreHistory["checkpoint"]>) {
    this.current = clone(checkpoint.current);
    this.past = checkpoint.past.map(clone);
    this.future = checkpoint.future.map(clone);
  }

  execute(command: ScoreCommand): EditableNote[] {
    this.past.push(clone(this.current));
    this.current = applyCommand(this.current, command);
    this.future = [];
    return this.value;
  }

  undo(): EditableNote[] {
    const previous = this.past.pop();
    if (!previous) return this.value;
    this.future.push(clone(this.current));
    this.current = previous;
    return this.value;
  }

  redo(): EditableNote[] {
    const next = this.future.pop();
    if (!next) return this.value;
    this.past.push(clone(this.current));
    this.current = next;
    return this.value;
  }

  synchronize(notes: EditableNote[]): void {
    this.current = clone(notes);
  }

  replace(notes: EditableNote[]): EditableNote[] {
    this.current = clone(notes);
    this.past = [];
    this.future = [];
    return this.value;
  }

  get canUndo(): boolean {
    return this.past.length > 0;
  }

  get canRedo(): boolean {
    return this.future.length > 0;
  }

  get value(): EditableNote[] {
    return clone(this.current);
  }
}
