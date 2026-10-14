import { defaultStructure, beatAtSeconds, secondsAtBeat, keyFifths } from "./score-structure";
import { structuredMeasures } from "./notation";
import { Midi } from "@tonejs/midi";
import type { MusicalAnalysis, ScoreNote } from "./types";

function download(blob: Blob, name: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
export function buildMidiBytes(
  notes: ScoreNote[],
  analysis: MusicalAnalysis,
  version: "score" | "performance" = "score",
) {
  const midi = new Midi();
  const structure = defaultStructure(analysis);
  midi.header.tempos = structure.tempo_map.map((point) => ({
    ticks: Math.round(beatAtSeconds(point.time_ms / 1000, structure.tempo_map) * midi.header.ppq), bpm: point.bpm,
  }));
  midi.header.timeSignatures = structure.meter_map.map((point) => ({
    ticks: Math.round(point.beat * midi.header.ppq), timeSignature: [point.numerator, point.denominator],
  }));
  const signatureKeys = ["Cb", "Gb", "Db", "Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#", "C#"];
  midi.header.keySignatures = structure.key_map.map((point) => ({
    ticks: Math.round(point.beat * midi.header.ppq), key: signatureKeys[keyFifths(point) + 7], scale: point.mode,
  }));
  midi.header.update();
  const track = midi.addTrack();
  notes.forEach((n) =>
    track.addNote({
      midi: n.pitchMidi,
      time:
        version === "performance"
          ? n.startTimeSeconds
          : secondsAtBeat(n.startBeat, structure.tempo_map),
      duration:
        version === "performance"
          ? n.durationSeconds
          : secondsAtBeat(n.startBeat + n.durationBeats, structure.tempo_map) - secondsAtBeat(n.startBeat, structure.tempo_map),
      velocity: n.amplitude,
    }),
  );
  return new Uint8Array(midi.toArray());
}
export function exportMidi(
  notes: ScoreNote[],
  analysis: MusicalAnalysis,
  version: "score" | "performance" = "score",
) {
  download(
    new Blob([buildMidiBytes(notes, analysis, version)], { type: "audio/midi" }),
    version === "performance" ? "vocal-performance.mid" : "vocal-score.mid",
  );
}
export function buildMusicXml(notes: ScoreNote[], a: MusicalAnalysis) {
  const divisions = 24;
  const structure = defaultStructure(a);
  const pitchNames: [string, number][] = [["C",0],["C",1],["D",0],["D",1],["E",0],["F",0],["F",1],["G",0],["G",1],["A",0],["A",1],["B",0]];
  const duration = (beats: number) => `<duration>${Math.max(1, Math.round(beats * divisions))}</duration>`;
  const rest = (beats: number) => `<note><rest/>${duration(beats)}</note>`;
  const body = structuredMeasures(notes, structure).map((bar, i) => {
    let xml = `<measure number="${i + 1}"${bar.duration < bar.meter.numerator * 4 / bar.meter.denominator - 1e-8 ? ' implicit="yes"' : ''}>`;
    if (!i) xml += `<attributes><divisions>${divisions}</divisions><clef><sign>G</sign><line>2</line></clef></attributes>`;
    const changes = [...bar.changes];
    const emit = (beat: number) => {
      while (changes.length && changes[0].beat <= beat + 1e-8) {
        const event = changes.shift()!;
        if (event.key || event.meter) {
          xml += '<attributes>';
          if (event.key) xml += `<key><fifths>${keyFifths(event.key)}</fifths><mode>${event.key.mode}</mode></key>`;
          if (event.meter) xml += `<time><beats>${event.meter.numerator}</beats><beat-type>${event.meter.denominator}</beat-type></time>`;
          xml += '</attributes>';
        }
        if (event.bpm) xml += `<direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>${event.bpm}</per-minute></metronome></direction-type><sound tempo="${event.bpm}"/></direction>`;
      }
    };
    let cursor = bar.start;
    let previous = -1;
    for (const segment of bar.segments) {
      const chord = segment.index !== null && Math.abs(previous - segment.start) < 1e-8;
      if (!chord && segment.start < cursor - 1e-8)
        xml += `<backup>${duration(cursor - segment.start)}</backup>`;
      if (!chord && segment.start > cursor + 1e-8) xml += rest(segment.start - cursor);
      emit(segment.start);
      if (segment.index === null) { xml += rest(segment.duration); previous = -1; }
      else {
        const note = notes[segment.index];
        const [step, alter] = pitchNames[note.pitchMidi % 12];
        const stop = segment.start > note.startBeat + 1e-8;
        xml += `<note>${chord ? '<chord/>' : ''}<pitch><step>${step}</step>${alter ? `<alter>${alter}</alter>` : ''}<octave>${Math.floor(note.pitchMidi / 12) - 1}</octave></pitch>${duration(segment.duration)}`;
        if (stop) xml += '<tie type="stop"/>';
        if (segment.continues) xml += '<tie type="start"/>';
        if (stop || segment.continues) xml += `<notations>${stop ? '<tied type="stop"/>' : ''}${segment.continues ? '<tied type="start"/>' : ''}</notations>`;
        xml += '</note>';
        previous = segment.start;
      }
      if (!chord) cursor = segment.start + segment.duration;
    }
    emit(Infinity);
    return xml + '</measure>';
  }).join('');
  return `<?xml version="1.0" encoding="UTF-8"?><score-partwise version="4.0"><work><work-title>人声转录结果</work-title></work><part-list><score-part id="P1"><part-name>Vocal</part-name></score-part></part-list><part id="P1">${body}</part></score-partwise>`;
}
export function exportMusicXml(notes: ScoreNote[], a: MusicalAnalysis) {
  download(
    new Blob([buildMusicXml(notes, a)], {
      type: "application/vnd.recordare.musicxml+xml",
    }),
    "vocal-score.musicxml",
  );
}
