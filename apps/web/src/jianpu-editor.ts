import type { ScoreStructure } from "@vocal-score/contracts";
import { atBeat } from "./score-structure";
import { decorateNote } from "./music";
import { formatJianpuDegree } from "./notation";
import { layoutJianpuTies } from "./jianpu-ties";
import type { ScoreNote } from "./types";
import { beatAtPoint, intersectingNotes, layoutJianpu, measureAtBeat, xAtBeat,
  type JianpuLayout, type Point } from "./jianpu-layout";

interface EditorCallbacks {
  select(id: string, toggle: boolean, range: boolean): void;
  selectMany(ids: string[]): void;
  move(deltaBeat: number): void;
  moveError(deltaBeat: number): string | null;
  canEdit(): boolean;
  grid(): number;
}
interface Gesture {
  pointerId: number;
  origin: Point;
  current: Point;
  clientX: number;
  clientY: number;
  moved: boolean;
  noteId: string | null;
  selected: Set<string>;
  additive: boolean;
  delta: number;
}
const escape = (value: string) => value.replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

export class JianpuEditor {
  private notes: ScoreNote[] = [];
  private ids: string[] = [];
  private selection = new Set<string>();
  private beats = 4;
  private structure?: ScoreStructure;
  private layout: JianpuLayout = layoutJianpu([], 600, 4);
  private gesture: Gesture | null = null;
  private svg: SVGSVGElement;
  private overlay: SVGGElement;
  private caption: HTMLElement;
  private count: HTMLElement;
  private hint: HTMLElement;
  private width = 0;

  constructor(private host: HTMLElement, private callbacks: EditorCallbacks) {
    host.innerHTML = `<div class="jianpu-meta"></div><div class="jp-editor-toolbar"><button type="button" data-jp-all>全选</button><button type="button" data-jp-clear>取消选择</button><output data-jp-count>未选中音符</output></div><p class="jp-editor-help">拖动音符改拍位 · 空白处框选 · Ctrl/⌘ 多选 · Shift 连选 · Delete 删除 · ↑↓ 改音高</p><div class="jp-editor-viewport"><svg class="jp-editor-canvas" tabindex="0" role="group" aria-label="简谱编辑区"></svg></div><output class="jp-editor-hint" aria-live="polite"></output>`;
    this.svg = host.querySelector("svg")!;
    this.caption = host.querySelector(".jianpu-meta")!;
    this.count = host.querySelector("[data-jp-count]")!;
    this.hint = host.querySelector(".jp-editor-hint")!;
    this.overlay = document.createElementNS("http://www.w3.org/2000/svg", "g");
    host.querySelector("[data-jp-all]")!.addEventListener("click", () => {
      if (callbacks.canEdit()) callbacks.selectMany(this.ids);
      this.svg.focus({ preventScroll: true });
    });
    host.querySelector("[data-jp-clear]")!.addEventListener("click", () => {
      if (callbacks.canEdit()) callbacks.selectMany([]);
      this.svg.focus({ preventScroll: true });
    });
    this.svg.addEventListener("pointerdown", (event) => this.down(event));
    this.svg.addEventListener("pointermove", (event) => this.move(event));
    this.svg.addEventListener("pointerup", (event) => this.up(event));
    this.svg.addEventListener("pointercancel", () => this.cancel());
    this.svg.addEventListener("lostpointercapture", () => {
      if (this.gesture) this.cancel();
    });
    this.svg.addEventListener("click", (event) => {
      if (event.detail !== 0 || !callbacks.canEdit()) return;
      const id = (event.target as Element).closest<SVGElement>("[data-note-id]")?.dataset.noteId;
      if (id) callbacks.select(id, event.ctrlKey || event.metaKey, event.shiftKey);
    });
    this.svg.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this.gesture) {
        event.stopPropagation();
        event.preventDefault();
        this.cancel();
      }
    });
    new ResizeObserver(() => {
      const width = host.clientWidth;
      if (width > 0 && Math.abs(width - this.width) > 1) { this.cancel(); this.paint(); }
    }).observe(host);
  }

  render(notes: ScoreNote[], ids: string[], beats: number, caption: string, structure?: ScoreStructure) {
    this.cancel();
    this.notes = notes;
    this.ids = ids;
    this.beats = beats;
    this.structure = structure;
    this.caption.textContent = caption;
    this.paint();
  }

  setSelection(ids: Set<string>) {
    this.selection = new Set(ids);
    this.svg.querySelectorAll<SVGElement>("[data-note-id]").forEach((element) => {
      const selected = ids.has(element.dataset.noteId!);
      element.classList.toggle("selected", selected);
      element.setAttribute("aria-pressed", String(selected));
    });
    this.count.textContent = ids.size ? `已选 ${ids.size} 个音符` : "未选中音符";
    this.svg.querySelectorAll<SVGElement>("[data-tie-note]").forEach((element) =>
      element.classList.toggle("selected", ids.has(this.ids[Number(element.dataset.tieNote)])));
    const disabled = !this.callbacks.canEdit();
    this.host.querySelectorAll<HTMLButtonElement>("button").forEach((button) => button.disabled = disabled);
    this.svg.setAttribute("aria-disabled", String(disabled));
  }

  private paint() {
    const keepFocus = this.svg.contains(document.activeElement);
    const focusedId = (document.activeElement as SVGElement | null)?.dataset?.noteId;
    this.width = this.host.clientWidth || this.host.parentElement?.clientWidth || 600;
    this.layout = layoutJianpu(this.notes, this.width, this.beats, this.structure);
    this.svg.setAttribute("viewBox", `0 0 ${this.layout.width} ${this.layout.height}`);
    this.svg.style.width = `${this.layout.width}px`;
    this.svg.style.height = `${this.layout.height}px`;
    this.svg.innerHTML = this.layout.measures.map((measure) => {
      const measureAccidentals = new Map<string, number>();
      let lastKeySignature = "";
      const glyphs = measure.glyphs.map((glyph) => {
        let note = glyph.index === null ? null : this.notes[glyph.index];
        if (note && this.structure) {
          const key = atBeat(this.structure.key_map, glyph.start);
          const signature = `${key.tonic}:${key.mode}`;
          if (lastKeySignature && signature !== lastKeySignature) measureAccidentals.clear();
          lastKeySignature = signature;
          note = decorateNote(note, note.id, note.startBeat, note.durationBeats, 60 + key.tonic, key.mode);
        }
        const isContinuation = note ? glyph.start > note.startBeat + 1e-8 : false;
        const label = note
          ? formatJianpuDegree(note.degree, note.octave, note.accidental, measureAccidentals, isContinuation)
          : "0";
        const cx = glyph.x + 12;
        const cy = glyph.y + 23;
        const id = glyph.index === null ? null : this.ids[glyph.index];
        const attributes = id !== null
          ? `data-note="${glyph.index}" data-note-id="${escape(id)}" tabindex="0" role="button" aria-label="音符 ${glyph.index! + 1}，第 ${measure.number} 小节，${label}"`
          : `data-rest-start="${glyph.start}" data-rest-end="${glyph.start + glyph.duration}"`;
        const octave = note?.octave ?? 0;
        return `<g class="jp-note${note ? "" : " rest"}" ${attributes}><rect class="jp-note-hit" x="${glyph.x}" y="${glyph.y - 5}" width="${glyph.width}" height="${glyph.height + 10}" rx="5"/><text class="jp-digit" x="${cx}" y="${cy}">${label}${"·".repeat(glyph.dots)}</text>${Array.from({ length: Math.abs(octave) }, (_, i) => `<circle class="jp-octave" cx="${cx}" cy="${octave > 0 ? cy - 29 - i * 5 : cy + 12 + glyph.underlines * 4 + i * 5}" r="1.6"/>`).join("")}${Array.from({ length: glyph.underlines }, (_, i) => `<path class="jp-stroke" d="M ${cx - 8} ${cy + 5 + i * 4} h 18"/>`).join("")}${Array.from({ length: glyph.extensions }, (_, i) => `<text class="jp-extension-text" x="${cx + (glyph.width - 12) * (i + 1) / (glyph.extensions + 1)}" y="${cy}">−</text>`).join("")}</g>`;
      }).join("");
      const grid = Array.from({ length: Math.ceil(measure.duration / measure.beatUnit) }, (_, i) => {
        const x = xAtBeat(measure, measure.start + i * measure.beatUnit);
        return `<path class="jp-beat-guide" d="M ${x} ${measure.y + 27} v ${measure.height - 43}"/><text class="jp-beat-number" x="${x}" y="${measure.y + measure.height - 4}">${i + 1}</text>`;
      }).join("");
      const changes = measure.changes.filter((event) => event.beat > 0).map((event, index) =>
        `<text class="jp-change-label" data-change-beat="${event.beat}" x="${xAtBeat(measure, event.beat)}" y="${measure.y + 17 + index * 13}">${escape(event.labels.join(" · "))}</text>`).join("");
      return `<g class="${measure.extra ? "jp-drop-measure" : "jp-measure"}" data-measure="${measure.number}" data-start-beat="${measure.start}"><rect class="jp-measure-bg" x="${measure.x}" y="${measure.y}" width="${measure.width}" height="${measure.height}"/><text class="jp-bar-number" x="${measure.x + 8}" y="${measure.y + 17}">${measure.number}</text>${changes}${grid}${glyphs}${measure.extra ? `<text class="jp-drop-label" x="${measure.x + measure.width / 2}" y="${measure.y + 62}">拖至此处延长谱面</text>` : ""}<path class="jp-barline" d="M ${measure.x + measure.width - 1} ${measure.y + 30} v ${measure.height - 55}"/></g>`;
    }).join("");
    // Draw after every measure background so cross-bar arcs remain continuous.
    const ties = layoutJianpuTies(this.layout, this.notes, this.structure);
    this.svg.insertAdjacentHTML("beforeend", `<g class="jp-tie-layer" aria-hidden="true">${ties.map((tie) =>
      `<path class="jp-tie-path" data-tie-note="${tie.index}" data-tie-from-previous="${tie.fromPreviousLine}" data-tie-to-next="${tie.toNextLine}" d="${tie.path}"/>`,
    ).join("")}</g>`);
    this.overlay = document.createElementNS("http://www.w3.org/2000/svg", "g");
    this.overlay.classList.add("jp-interaction-layer");
    this.svg.append(this.overlay);
    this.setSelection(this.selection);
    if (keepFocus) {
      const target = [...this.svg.querySelectorAll<SVGElement>("[data-note-id]")]
        .find((element) => element.dataset.noteId === focusedId);
      (target ?? this.svg).focus({ preventScroll: true });
    }
  }

  private point(event: PointerEvent): Point {
    const matrix = this.svg.getScreenCTM();
    if (!matrix) return { x: 0, y: 0 };
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    return { x: point.x, y: point.y };
  }

  private down(event: PointerEvent) {
    if (event.button !== 0 || !this.callbacks.canEdit()) return;
    const target = (event.target as Element).closest<SVGElement>("[data-note-id]");
    const id = target?.dataset.noteId ?? null;
    const additive = event.ctrlKey || event.metaKey;
    if (id && (additive || event.shiftKey)) {
      this.callbacks.select(id, additive, event.shiftKey);
      target?.focus({ preventScroll: true });
      event.preventDefault();
      return;
    }
    if (id && !this.selection.has(id)) this.callbacks.select(id, false, false);
    const origin = this.point(event);
    this.gesture = { pointerId: event.pointerId, origin, current: origin, moved: false,
      clientX: event.clientX, clientY: event.clientY, noteId: id,
      selected: new Set(this.selection), additive, delta: 0 };
    this.svg.focus({ preventScroll: true });
    this.svg.setPointerCapture(event.pointerId);
    event.preventDefault();
  }

  private move(event: PointerEvent) {
    const gesture = this.gesture;
    if (!gesture || gesture.pointerId !== event.pointerId) return;
    gesture.current = this.point(event);
    if (Math.hypot(event.clientX - gesture.clientX, event.clientY - gesture.clientY) >= 4) gesture.moved = true;
    if (!gesture.moved) return;
    if (gesture.noteId) {
      const primary = this.notes[this.ids.indexOf(gesture.noteId)];
      const step = this.callbacks.grid();
      const beat = primary.startBeat + beatAtPoint(this.layout, gesture.current) - beatAtPoint(this.layout, gesture.origin);
      const earliest = Math.min(...this.notes.filter((_, i) => gesture.selected.has(this.ids[i])).map((note) => note.startBeat));
      gesture.delta = Math.max(-earliest, Math.round(beat / step) * step - primary.startBeat);
      const target = primary.startBeat + gesture.delta;
      const measure = measureAtBeat(this.layout, target);
      const x = xAtBeat(measure, target);
      this.overlay.innerHTML = `<path class="jp-drop-cursor" d="M ${x} ${measure.y + 25} v ${measure.height - 40}"/>`;
      for (const id of gesture.selected) {
        const note = this.notes[this.ids.indexOf(id)];
        const start = note.startBeat + gesture.delta;
        const bar = measureAtBeat(this.layout, start);
        this.overlay.innerHTML += `<text class="jp-drag-ghost" x="${xAtBeat(bar, start)}" y="${bar.y + 57}">${note.degree}</text>`;
      }
      const error = this.callbacks.moveError(gesture.delta);
      this.overlay.classList.toggle("jp-drop-blocked", Boolean(error));
      this.hint.textContent = error ?? `移动 ${gesture.selected.size} 个音符 → 第 ${measure.number} 小节，第 ${(target - measure.start + 1).toFixed(2)} 拍`;
    } else {
      const area = this.area(gesture);
      this.overlay.innerHTML = `<rect class="jp-selection-box" x="${area.x}" y="${area.y}" width="${area.width}" height="${area.height}"/>`;
      const ids = intersectingNotes(this.layout, area).map((index) => this.ids[index]);
      this.callbacks.selectMany([...new Set([...(gesture.additive ? gesture.selected : []), ...ids])]);
    }
  }

  private area(gesture: Gesture) {
    return { x: Math.min(gesture.origin.x, gesture.current.x), y: Math.min(gesture.origin.y, gesture.current.y),
      width: Math.abs(gesture.current.x - gesture.origin.x), height: Math.abs(gesture.current.y - gesture.origin.y) };
  }

  private up(event: PointerEvent) {
    if (this.gesture?.pointerId !== event.pointerId) return;
    this.move(event);
    const gesture = this.gesture!;
    this.gesture = null;
    this.overlay.innerHTML = "";
    this.hint.textContent = "";
    if (this.svg.hasPointerCapture(event.pointerId)) this.svg.releasePointerCapture(event.pointerId);
    if (!this.callbacks.canEdit()) return;
    if (gesture.noteId && gesture.moved && gesture.delta) {
      const error = this.callbacks.moveError(gesture.delta);
      if (error) this.hint.textContent = error;
      this.callbacks.move(gesture.delta);
    }
    else if (!gesture.moved) {
      if (gesture.noteId) this.callbacks.select(gesture.noteId, false, false);
      else if (!gesture.additive) this.callbacks.selectMany([]);
    }
  }

  cancel() {
    const gesture = this.gesture;
    this.gesture = null;
    if (gesture) {
      if (!gesture.noteId) this.callbacks.selectMany([...gesture.selected]);
      if (this.svg.hasPointerCapture(gesture.pointerId)) this.svg.releasePointerCapture(gesture.pointerId);
    }
    this.overlay.innerHTML = "";
    this.overlay.classList.remove("jp-drop-blocked");
    this.hint.textContent = "";
  }
}
