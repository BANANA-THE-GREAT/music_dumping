import type { ScoreStructure } from "@vocal-score/contracts";
export interface RawNote {
  pitchMidi: number;
  amplitude: number;
  startTimeSeconds: number;
  durationSeconds: number;
}

export interface ScoreNote extends RawNote {
  id: number;
  startBeat: number;
  durationBeats: number;
  degree: number;
  accidental: number;
  octave: number;
  lyric?: string | null;
  lyricMelisma?: boolean;
  ornament?: "grace_before" | null;
}

export interface MusicalAnalysis {
  bpm: number;
  meter: number;
  meterDenominator: 2 | 4 | 8 | 16;
  structure?: ScoreStructure;
  keyPitchClass: number;
  mode: "major" | "minor";
  confidence: { bpm: number; meter: number; key: number };
}
