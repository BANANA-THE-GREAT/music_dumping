import type { KeyPoint, MeterPoint } from "@vocal-score/contracts";
import { KEY_NAMES, measureGrid, normalizeBeatMap } from "./score-structure";

export class StructureEditor {
  private meters: MeterPoint[] = [{ beat: 0, numerator: 4, denominator: 4 }];
  private keys: KeyPoint[] = [{ beat: 0, tonic: 0, mode: "major" }];
  private busy = false;
  constructor(private host: HTMLElement, private callbacks: {
    selectedBeat(): number | null;
    save(meters: MeterPoint[], keys: KeyPoint[]): Promise<void>;
  }) {
    host.innerHTML = `<details open><summary>拍号与调性变化</summary><p class="context-help">位置从第 1 拍计，四分音符为 1 拍。变拍处开启新小节；修改调性只改记谱，不改变实际音高。选中音符后添加，可定位到该音符。</p><div class="structure-columns"><section><strong>拍号</strong><div id="meter-map-list"></div><button id="add-meter-point" type="button">添加变拍点</button></section><section><strong>调性</strong><div id="key-map-list"></div><button id="add-key-point" type="button">添加转调点</button></section></div><button id="apply-structure" type="button">应用拍号与调性</button><output id="structure-result" role="status"></output></details>`;
    host.querySelector("#add-meter-point")!.addEventListener("click", () => this.add("meter"));
    host.querySelector("#add-key-point")!.addEventListener("click", () => this.add("key"));
    host.addEventListener("click", (event) => {
      const button = (event.target as HTMLElement).closest<HTMLElement>("[data-remove-meter], [data-remove-key]");
      if (!button || this.busy) return;
      try {
        const [meters, keys] = this.read(false);
        const kind = button.hasAttribute("data-remove-meter") ? "meter" : "key";
        const index = Number(button.dataset[kind === "meter" ? "removeMeter" : "removeKey"]);
        if (index <= 0) return;
        (kind === "meter" ? meters : keys).splice(index, 1);
        this.render(meters, keys);
        this.message("已删除变化点，点击应用保存");
      } catch (error) { this.message(String((error as Error).message)); }
    });
    host.querySelector("#apply-structure")!.addEventListener("click", async () => {
      if (this.busy) return;
      try {
        const [meters, keys] = this.read();
        await callbacks.save(meters, keys);
      } catch (error) { this.message((error as Error).message); }
    });
    this.render(this.meters, this.keys);
  }
  message(text: string) { this.host.querySelector("#structure-result")!.textContent = text; }
  render(meters: MeterPoint[], keys: KeyPoint[]) {
    this.meters = meters.map((p) => ({ ...p }));
    this.keys = keys.map((p) => ({ ...p }));
    this.host.querySelector("#meter-map-list")!.innerHTML = meters.map((p, i) =>
      `<div class="structure-point"><label>从第几拍<input data-meter-beat="${i}" type="number" min="1" step="0.25" value="${p.beat + 1}" ${i === 0 ? 'data-fixed disabled' : ''}></label><label>每小节<input data-meter-numerator="${i}" type="number" min="1" max="16" step="1" value="${p.numerator}"></label><label>拍单位<select data-meter-denominator="${i}">${[2,4,8,16].map((d) => `<option value="${d}" ${p.denominator === d ? 'selected' : ''}>${d}</option>`).join('')}</select></label>${i ? `<button data-remove-meter="${i}" type="button" aria-label="删除变拍点">×</button>` : '<span>起点</span>'}</div>`).join("");
    this.host.querySelector("#key-map-list")!.innerHTML = keys.map((p, i) =>
      `<div class="structure-point"><label>从第几拍<input data-key-beat="${i}" type="number" min="1" step="0.25" value="${p.beat + 1}" ${i === 0 ? 'data-fixed disabled' : ''}></label><label>主音<select data-key-tonic="${i}">${KEY_NAMES.map((name, tonic) => `<option value="${tonic}" ${p.tonic === tonic ? 'selected' : ''}>${name}</option>`).join('')}</select></label><label>调式<select data-key-mode="${i}"><option value="major" ${p.mode === 'major' ? 'selected' : ''}>大调</option><option value="minor" ${p.mode === 'minor' ? 'selected' : ''}>小调</option></select></label>${i ? `<button data-remove-key="${i}" type="button" aria-label="删除转调点">×</button>` : '<span>起点</span>'}</div>`).join("");
    this.setBusy(this.busy);
  }
  setBusy(busy: boolean) {
    this.busy = busy;
    this.host.querySelectorAll<HTMLInputElement | HTMLSelectElement | HTMLButtonElement>("input, select, button")
      .forEach((input) => input.disabled = busy || input.hasAttribute("data-fixed"));
  }
  private read(normalize = true): [MeterPoint[], KeyPoint[]] {
    const number = (selector: string) => {
      const input = this.host.querySelector<HTMLInputElement>(selector)!;
      if (input.value.trim() === "") throw new Error("变化点的位置和值不能为空");
      return Number(input.value);
    };
    const meters = this.meters.map((_, i) => ({
      beat: i === 0 ? 0 : number(`[data-meter-beat="${i}"]`) - 1,
      numerator: number(`[data-meter-numerator="${i}"]`),
      denominator: number(`[data-meter-denominator="${i}"]`) as MeterPoint["denominator"],
    }));
    const keys = this.keys.map((_, i) => ({
      beat: i === 0 ? 0 : number(`[data-key-beat="${i}"]`) - 1,
      tonic: number(`[data-key-tonic="${i}"]`),
      mode: this.host.querySelector<HTMLSelectElement>(`[data-key-mode="${i}"]`)!.value as KeyPoint["mode"],
    }));
    if (meters.some((p) => !Number.isInteger(p.numerator) || p.numerator < 1 || p.numerator > 16))
      throw new Error("每小节拍数必须为 1–16 的整数");
    return normalize ? [normalizeBeatMap(meters), normalizeBeatMap(keys)] : [meters, keys];
  }
  private add(kind: "meter" | "key") {
    if (this.busy) return;
    try {
      const [meters, keys] = this.read();
      const last = kind === "meter" ? meters.at(-1)!.beat : keys.at(-1)!.beat;
      const bar = measureGrid(last + 1e-6, meters).at(-1)!;
      const beat = this.callbacks.selectedBeat() ?? bar.start + bar.duration;
      if ((kind === "meter" ? meters : keys).some((p) => Math.abs(p.beat - beat) < 1e-6))
        throw new Error("该位置已有变化点，请修改对应行");
      if (kind === "meter") meters.push({ ...meters.at(-1)!, beat });
      else keys.push({ ...keys.at(-1)!, beat });
      this.render(normalizeBeatMap(meters), normalizeBeatMap(keys));
      this.message(`已添加第 ${beat + 1} 拍的变化点，点击应用保存`);
    } catch (error) { this.message((error as Error).message); }
  }
}
