import assert from "node:assert/strict";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox", "--disable-dev-shm-usage"] });
const page = await browser.newPage({ viewport: { width: 1400, height: 1100 } });
const base = process.env.SCORE_URL || "http://127.0.0.1:8888";
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));
await page.route("https://fonts.googleapis.com/**", (route) => route.abort());
await page.addInitScript(() => {
  const Native = window.AudioContext;
  window.scheduledStarts = [];
  window.AudioContext = class extends Native {
    createOscillator() {
      const oscillator = super.createOscillator();
      const start = oscillator.start.bind(oscillator);
      oscillator.start = (time) => { window.scheduledStarts.push(time); start(time); };
      return oscillator;
    }
  };
});
const wav = Buffer.alloc(44 + 16000 * 2 * 8);
wav.write("RIFF"); wav.writeUInt32LE(wav.length - 8, 4); wav.write("WAVEfmt ", 8);
wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
wav.writeUInt32LE(16000, 24); wav.writeUInt32LE(32000, 28); wav.writeUInt16LE(2, 32);
wav.writeUInt16LE(16, 34); wav.write("data", 36); wav.writeUInt32LE(wav.length - 44, 40);
let projectId, uploadId;
const projectUrl = () => `${base}/api/v1/projects/${projectId}`;
async function getProject() {
  const response = await page.request.get(projectUrl());
  assert.equal(response.status(), 200);
  return response.json();
}
async function save(action, suffix) {
  const pending = page.waitForResponse((response) => response.url() === projectUrl() + suffix && response.request().method() !== "GET");
  await action();
  const response = await pending;
  assert.equal(response.status(), 200, await response.text());
  await page.waitForFunction(() => !document.querySelector("#apply-structure").disabled);
  return response.json();
}
const initialNotes = Array.from({ length: 11 }, (_, i) => ({
  id: `structure-${i}`, pitch_midi: 62, confidence: 1, origin: "user",
  quantized_start: i, quantized_duration: 0.75,
  source_start_ms: i * 500, source_end_ms: i * 500 + 375,
}));
try {
  const upload = await page.request.post(`${base}/api/v1/uploads`, {
    multipart: { file: { name: "structure-regression.wav", mimeType: "audio/wav", buffer: wav } },
  });
  assert.equal(upload.status(), 201);
  uploadId = (await upload.json()).id;
  const draft = await page.request.post(`${base}/api/v1/projects`, { data: { upload_id: uploadId } });
  assert.equal(draft.status(), 201);
  projectId = (await draft.json()).project_id;
  const seed = await page.request.patch(projectUrl(), { data: { expected_revision: 1, notes: initialNotes } });
  assert.equal(seed.status(), 200);
  const original = await seed.json();
  await page.goto(`${base}/?project=${projectId}`, { waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => !document.querySelector("#transcribe").disabled);
  await page.click('[data-view="jianpu"]');
  await page.locator('#jianpu [data-note-id="structure-4"]').click();
  await page.click('#add-meter-point');
  assert.equal(await page.locator('[data-meter-beat="1"]').inputValue(), '5');
  await page.locator('[data-meter-numerator="1"]').fill('3');
  await page.locator('#jianpu [data-note-id="structure-7"]').click();
  await page.click('#add-meter-point');
  await page.locator('[data-meter-numerator="2"]').fill('6');
  await page.selectOption('[data-meter-denominator="2"]', '8');
  await page.locator('#jianpu [data-note-id="structure-5"]').click();
  await page.click('#add-key-point');
  await page.selectOption('[data-key-tonic="1"]', '2');
  await page.locator('#jianpu [data-note-id="structure-7"]').click();
  await page.click('#add-key-point');
  await page.selectOption('[data-key-tonic="2"]', '9');
  await page.selectOption('[data-key-mode="2"]', 'minor');
  let project = await save(() => page.click('#apply-structure'), '/structure');
  assert.deepEqual(project.notes, original.notes, 'key/meter edits must not requantize or transpose');
  assert.deepEqual(project.performance_notes, original.performance_notes);
  assert.deepEqual(project.analysis.meter_map.map((p) => [p.beat, p.numerator, p.denominator]), [[0,4,4],[4,3,4],[7,6,8]]);
  assert.deepEqual(project.analysis.key_map.map((p) => [p.beat, p.tonic]), [[0,0],[5,2],[7,9]]);
  await page.waitForFunction(() => document.querySelector('#jianpu [data-measure="3"]').dataset.startBeat === '7');
  assert.match(await page.locator('#jianpu [data-note-id="structure-5"] .jp-digit').first().textContent(), /^1/);
  assert.match(await page.locator('#jianpu [data-change-beat="7"]').textContent(), /6\/8.*A/);
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => document.querySelectorAll('[data-meter-beat]').length === 3);
  assert.equal(await page.locator('[data-key-beat="1"]').inputValue(), '6');
  // Changing the opening key must preserve subsequent changes and exact note timings.
  project = await save(() => page.selectOption('#key', '7'), '/structure');
  assert.equal(project.analysis.key_map.length, 3);
  assert.equal(project.analysis.key_map[1].tonic, 2);
  assert.deepEqual(project.notes, original.notes);
  await save(() => page.selectOption('#key', '0'), '/structure');

  await page.click('[data-view="jianpu"]');
  await page.locator('#jianpu [data-note-id="structure-4"]').click();
  await page.click('#add-tempo-point');
  assert.equal(await page.locator('[data-tempo-time="1"]').inputValue(), '2000');
  await page.locator('[data-tempo-bpm="1"]').fill('60');
  project = await save(() => page.click('#apply-tempo-map'), '/requantize');
  assert.equal(project.analysis.meter_map.length, 3);
  assert.equal(project.analysis.key_map.length, 3);
  assert.deepEqual(project.performance_notes, original.performance_notes);
  assert.equal(project.notes.find((note) => note.id === 'structure-6').quantized_start, 5);
  await page.selectOption('#playback-mode', 'score');
  await page.selectOption('#playback-version', 'score');
  await page.click('#play');
  await page.waitForFunction(() => window.scheduledStarts.length === 11);
  const starts = await page.evaluate(() => window.scheduledStarts);
  assert.ok(Math.abs(starts[6] - starts[0] - 3) < 0.01, 'piecewise playback schedules beat 5 at 3 seconds');
  await page.click('#play');
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => document.querySelectorAll('[data-tempo-time]').length === 2);
  assert.equal(await page.locator('[data-tempo-bpm="1"]').inputValue(), '60');
  const beforeRefine = await getProject();
  await page.selectOption('#melody-mode', 'raw');
  project = await save(() => page.click('#refine-melody'), '/melody');
  assert.deepEqual(project.analysis, beforeRefine.analysis);
  assert.deepEqual(project.notes, beforeRefine.notes, 'raw restore retains piecewise quantization');

  const xml = await page.request.get(projectUrl() + '/exports/musicxml');
  assert.equal(xml.status(), 200);
  const content = await xml.text();
  assert.equal((content.match(/<time>/g) || []).length, 3);
  assert.equal((content.match(/<key>/g) || []).length, 3);
  assert.match(content, /<beats>6<\/beats><beat-type>8<\/beat-type>/);
  const staff = await page.request.get(projectUrl() + '/exports/staff.svg');
  assert.equal(staff.status(), 200, await staff.text());
  assert.match(await staff.text(), /<svg/);
  const jianpu = await page.request.get(projectUrl() + '/exports/jianpu.svg');
  assert.equal(jianpu.status(), 200);
  assert.match(await jianpu.text(), /data-change-beat="7"/);
  const midi = await page.request.get(projectUrl() + '/exports/midi');
  assert.equal(midi.status(), 200);
  const bytes = await midi.body();
  const occurrences = (marker) => { let count = 0, index = -1; while ((index = bytes.indexOf(marker, index + 1)) !== -1) count++; return count; };
  assert.equal(occurrences(Buffer.from([255,88,4])), 3);
  assert.equal(occurrences(Buffer.from([255,89,2])), 3);
  assert.equal(occurrences(Buffer.from([255,81,3])), 2);

  // Reject duplicate positions in the browser without writing a new revision.
  const beforeInvalid = (await getProject()).revision;
  await page.locator('[data-key-beat="1"]').fill('1');
  await page.click('#apply-structure');
  await page.waitForFunction(() => document.querySelector('#structure-result').textContent.includes('不能重复'));
  assert.equal((await getProject()).revision, beforeInvalid);
  await page.locator('[data-key-beat="1"]').fill('6');
  await page.click('[data-remove-key="2"]');
  project = await save(() => page.click('#apply-structure'), '/structure');
  assert.equal(project.analysis.key_map.length, 2);
  // Failed writes restore controls to persisted state.
  await page.route('**/api/v1/projects/*/structure', (route) => route.fulfill({ status: 503, json: { detail: 'test unavailable' } }));
  await page.selectOption('#key', '5');
  await page.waitForFunction(() => document.querySelector('#structure-result').textContent.includes('保存失败'));
  assert.equal(await page.locator('#key').inputValue(), '0');
  await page.unroute('**/api/v1/projects/*/structure');
  await page.click('[data-view="jianpu"]');
  await page.screenshot({ path: `${process.env.SCREENSHOT_DIR || '/tmp'}/score-structure-desktop.png`, fullPage: true });
  await page.setViewportSize({ width: 390, height: 1000 });
  await page.screenshot({ path: `${process.env.SCREENSHOT_DIR || '/tmp'}/score-structure-mobile.png`, fullPage: true });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.deepEqual(errors, []);
  console.log('PASS: real API meter/key editing, selection anchors, exact pitch/timing preservation, tempo requantization, playback clock, reload, MIDI/MusicXML/Verovio/Jianpu export, validation and rollback');
} finally {
  if (projectId) assert.equal((await page.request.delete(projectUrl())).status(), 204);
  else if (uploadId) await page.request.delete(`${base}/api/v1/uploads/${uploadId}`);
  await browser.close();
}
