import assert from "node:assert/strict";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH, headless: true,
  args: ["--no-sandbox", "--disable-dev-shm-usage"] });
const page = await browser.newPage({ viewport: { width: 1300, height: 1100 } });
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));
const initial = Array.from({ length: 8 }, (_, i) => ({
  id: `n${i}`, pitch_midi: 60 + i, source_start_ms: i * 500, source_end_ms: (i + 1) * 500,
  quantized_start: i === 3 ? 3.5 : i, quantized_duration: 1, source_note_ids: [`source-${i}`],
  confidence: 0.9, origin: "model",
}));
const project = {
  schema_version: "1.0", project_id: "jianpu-check", project_group_id: "jianpu-upload",
  project_name: "简谱编辑验收", score_name: "交互测试", revision: 1, engine: "fake",
  source: { file_name: "synthetic.wav", duration_ms: 4000, audio_object_key: "synthetic.wav" },
  analysis: { tempo_map: [{ time_ms: 0, bpm: 120 }], meter_map: [{ beat: 0, numerator: 4, denominator: 4 }],
    key_map: [{ beat: 0, tonic: 0, mode: "major" }], confidence: {} },
  notes: structuredClone(initial), pipeline: [],
};
let saves = 0, failNext = false;
await page.route("https://fonts.googleapis.com/**", (route) => route.abort());
await page.route("**/api/**", async (route) => {
  const req = route.request(), path = new URL(req.url()).pathname;
  if (path === "/api/v1/project-catalog") return route.fulfill({ json: [{
    ...project, upload_id: "jianpu-upload", note_count: project.notes.length,
    file_name: project.source.file_name, updated_at: new Date().toISOString(),
  }] });
  if (path === "/api/v1/projects/jianpu-check") {
    if (req.method() === "PATCH") {
      saves++;
      if (failNext) { failNext = false; return route.fulfill({ status: 503, json: { detail: "test unavailable" } }); }
      const body = req.postDataJSON();
      assert.equal(body.expected_revision, project.revision);
      assert.equal(new Set(body.notes.map((note) => note.id)).size, body.notes.length);
      project.notes = body.notes;
      project.revision++;
    }
    return route.fulfill({ json: project });
  }
  return route.fulfill({ status: 404, json: { detail: "test route" } });
});
const note = (id) => page.locator(`#jianpu [data-note-id="${id}"]`).first();
const count = async (n) => page.waitForFunction((expected) =>
  document.querySelector("[data-jp-count]").textContent === (expected ? `已选 ${expected} 个音符` : "未选中音符"), n);
async function edit(action) {
  const previous = saves;
  const response = page.waitForResponse((r) => r.url().includes("/projects/jianpu-check") && r.request().method() === "PATCH");
  await action();
  const result = await response;
  assert.equal(saves, previous + 1, "one save per edit");
  await page.waitForFunction(() => !document.querySelector("#example").disabled);
  if (result.status() === 200) await page.waitForFunction((revision) =>
    document.querySelector("#status").textContent.includes(`修订 ${revision}`), project.revision);
}
async function drag(id, barNumber, beatIndex = 0, cancel = false) {
  const source = await note(id).locator(".jp-digit").boundingBox();
  const target = await page.locator(`[data-measure="${barNumber}"]`).evaluate((element, index) => {
    const line = element.querySelectorAll(".jp-beat-guide")[index];
    const box = line.getBBox();
    const point = new DOMPoint(box.x, box.y + 26).matrixTransform(element.ownerSVGElement.getScreenCTM());
    return { x: point.x, y: point.y };
  }, beatIndex);
  await page.mouse.move(source.x + source.width / 2, source.y + source.height / 2);
  await page.mouse.down();
  await page.mouse.move(target.x, target.y, { steps: 12 });
  if (cancel) await page.keyboard.press("Escape");
  await page.mouse.up();
}
try {
  const url = new URL(process.env.SCORE_URL || "http://127.0.0.1:8888");
  url.searchParams.set("project", project.project_id);
  await page.goto(url.toString(), { waitUntil: "domcontentloaded" });
  await page.click('[data-view="jianpu"]');
  await note("n0").waitFor();
  await note("n0").click();
  const beforeBlocked = saves;
  await page.selectOption("#quantize-grid", "1");
  await page.click("#move-later");
  await page.waitForFunction(() => document.querySelector("#status").textContent.includes("不能重叠放置"));
  assert.equal(saves, beforeBlocked);
  assert.equal(project.notes[0].quantized_start, 0);
  assert.equal(await page.locator("#undo").isDisabled(), true);
  await drag("n0", 1, 1);
  assert.match(await page.locator(".jp-editor-hint").textContent(), /不能重叠放置/);
  assert.equal(saves, beforeBlocked, "invalid drag must not save or create history");
  await page.click("#longer");
  assert.equal(saves, beforeBlocked, "lengthening into the next note must also be rejected");
  await page.selectOption("#quantize-grid", "0.25");
  await note("n0").click();
  await note("n2").click({ modifiers: ["Control"] });
  await count(2);
  assert.equal(await page.locator("#piano [data-note].selected").count(), 2);
  await edit(() => page.keyboard.press("Delete"));
  assert.deepEqual(project.notes.map((n) => n.id), ["n1", "n3", "n4", "n5", "n6", "n7"]);
  assert.equal(project.notes[0].quantized_start, 1, "deletion leaves a rest, not a ripple edit");
  await edit(() => page.keyboard.press("Control+z"));
  assert.equal(project.notes.length, 8, "one undo restores the whole group");
  await note("n1").click();
  await note("n4").click({ modifiers: ["Shift"] });
  await count(4);
  const starts = new Map(project.notes.map((n) => [n.id, n.quantized_start]));
  await edit(() => page.click("#shorter"));
  await edit(() => page.click("#move-later"));
  for (const n of project.notes)
    assert.equal(n.quantized_start, starts.get(n.id) + (["n1", "n2", "n3", "n4"].includes(n.id) ? 0.25 : 0));
  await count(4);
  await edit(() => page.click("#undo"));
  await edit(() => page.click("#undo"));
  await page.setViewportSize({ width: 1000, height: 1100 });
  await page.waitForFunction(() =>
    document.querySelector('[data-measure="3"]').getBBox().y >
    document.querySelector('[data-measure="1"]').getBBox().y);
  await note("n0").click();
  await edit(() => drag("n0", 3));
  assert.equal(project.notes.find((n) => n.id === "n0").quantized_start, 8, "cross-row drop updates musical time");
  await count(1);
  assert.equal(await note("n0").getAttribute("aria-pressed"), "true", "selection follows ID after sorting");
  await edit(() => page.click("#undo"));
  await note("n0").click();
  await note("n1").click({ modifiers: ["Control"] });
  await edit(() => drag("n0", 3));
  assert.equal(project.notes.find((n) => n.id === "n0").quantized_start, 8);
  assert.equal(project.notes.find((n) => n.id === "n1").quantized_start, 9);
  await count(2);
  await edit(() => page.click("#undo"));
  const beforeCancel = saves;
  await drag("n0", 2, 0, true);
  assert.equal(saves, beforeCancel, "Escape cancels a drag without saving");

  await page.click("[data-jp-clear]");
  const a = await note("n0").locator(".jp-note-hit").boundingBox();
  const b = await note("n1").locator(".jp-note-hit").boundingBox();
  await page.mouse.move(a.x - 4, a.y - 4);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width + 1, b.y + b.height + 2, { steps: 10 });
  await page.mouse.up();
  await count(2);
  assert.equal(await note("n0").getAttribute("aria-pressed"), "true");
  assert.equal(await note("n1").getAttribute("aria-pressed"), "true");
  await edit(() => page.keyboard.press("Delete"));
  await edit(() => page.click("#undo"));
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.click('[data-view="jianpu"]');
  await note("n0").click();
  await note("n1").click({ modifiers: ["Control"] });
  failNext = true;
  await edit(() => page.keyboard.press("Delete"));
  await page.waitForFunction(() => document.querySelector("#status").textContent.includes("保存失败，已恢复"));
  await count(2);
  assert.equal(await page.locator("#undo").isDisabled(), true, "failed save restores history");
  assert.equal(await note("n0").count(), 1);
  const beforeInput = saves;
  await page.locator("#bpm").focus();
  await page.keyboard.press("Delete");
  assert.equal(saves, beforeInput, "input Delete never deletes notes");
  await page.locator("#bpm").fill("120");
  await page.locator(".jp-editor-canvas").focus();
  await page.keyboard.press("Control+a");
  await count(8);
  await page.keyboard.press("Escape");
  await count(0);
  await page.screenshot({ path: `${process.env.SCREENSHOT_DIR || "/tmp"}/jianpu-editor-desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 1000 });
  await page.screenshot({ path: `${process.env.SCREENSHOT_DIR || "/tmp"}/jianpu-editor-mobile.png`, fullPage: true });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.deepEqual(errors, []);
  console.log("PASS: Jianpu multi/range/marquee selection, atomic delete/undo, single/group cross-bar drag, stable IDs, Escape, save rollback, input protection, desktop/mobile");
} finally { await browser.close(); }
