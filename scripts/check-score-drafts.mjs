import assert from "node:assert/strict";
import http from "node:http";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || "playwright");

// Generated sine wave: no user audio or running API data is used by this regression.
const wav = Buffer.alloc(44 + 44100 * 2);
wav.write("RIFF");
wav.writeUInt32LE(wav.length - 8, 4);
wav.write("WAVEfmt ", 8);
wav.writeUInt32LE(16, 16);
wav.writeUInt16LE(1, 20);
wav.writeUInt16LE(1, 22);
wav.writeUInt32LE(44100, 24);
wav.writeUInt32LE(88200, 28);
wav.writeUInt16LE(2, 32);
wav.writeUInt16LE(16, 34);
wav.write("data", 36);
wav.writeUInt32LE(wav.length - 44, 40);
for (let i = 0; i < 44100; i++)
  wav.writeInt16LE(Math.round(Math.sin(i * 2 * Math.PI * 440 / 44100) * 10000), 44 + i * 2);

const projects = [];
const streams = new Set();
let job, submissions = 0, catalogReads = 0, audioUnavailable = false;
const source = { file_name: "draft.wav", duration_ms: 0, audio_object_key: "draft.wav" };
const catalog = () => projects.length ? projects.map((project) => ({
  ...project, upload_id: "draft-upload", file_name: source.file_name,
  note_count: project.notes.length, updated_at: new Date().toISOString(),
})) : [{
  project_id: null, project_group_id: "draft-upload", upload_id: "draft-upload",
  project_name: "草稿测试", score_name: null, engine: null,
  file_name: source.file_name, duration_ms: 0, note_count: 0, revision: 1,
  updated_at: new Date().toISOString(),
}];
const publish = () => {
  for (const stream of streams) stream.end(`event: progress\ndata: ${JSON.stringify(job)}\n\n`);
};
const server = http.createServer((req, res) => {
  const path = new URL(req.url, "http://local").pathname;
  const json = (value, status = 200) => {
    req.resume();
    res.writeHead(status, { "content-type": "application/json" });
    res.end(JSON.stringify(value));
  };
  if (path === "/api/v1/project-catalog") {
    catalogReads++;
    return json(catalog());
  }
  if (path === "/api/v1/projects" && req.method === "POST") {
    const project = {
      schema_version: "1.0", project_id: `draft-${projects.length + 1}`,
      project_group_id: "draft-upload", project_name: "草稿测试",
      score_name: `draft-${projects.length + 1}`, engine: "draft", revision: 1,
      source, analysis: {
        tempo_map: [{ time_ms: 0, bpm: 120 }],
        meter_map: [{ beat: 0, numerator: 4, denominator: 4 }],
        key_map: [{ beat: 0, tonic: 0, mode: "major" }], confidence: {},
      }, notes: [], pipeline: [],
    };
    projects.push(project);
    return json(project, 201);
  }
  const project = projects.find((item) => path === `/api/v1/projects/${item.project_id}`);
  if (project) return json(project);
  if (/\/projects\/draft-\d+\/audio$/.test(path)) {
    if (audioUnavailable) return json({ detail: "unavailable" }, 503);
    res.writeHead(200, { "content-type": "audio/wav" });
    return res.end(wav);
  }
  if (path === "/api/v1/jobs" && req.method === "POST") {
    let body = "";
    req.on("data", (chunk) => body += chunk);
    req.on("end", () => {
      const input = JSON.parse(body);
      assert.equal(input.upload_id, "draft-upload");
      assert.ok(projects.some((p) => p.project_id === input.project_id));
      submissions++;
      job = {
        id: `job-${submissions}`, upload_id: input.upload_id, project_id: input.project_id,
        status: "running", stage: "separating", progress: 0.3,
        error_message: null, error_code: null, retryable: false,
      };
      json(job, 202);
    });
    return;
  }
  if (job && path === `/api/v1/jobs/${job.id}/events`) {
    streams.add(res);
    res.on("close", () => streams.delete(res));
    res.writeHead(200, { "content-type": "text/event-stream" });
    res.write(`event: progress\ndata: ${JSON.stringify(job)}\n\n`);
    return;
  }
  if (job && path === `/api/v1/jobs/${job.id}/cancel`) {
    job.status = "cancelled";
    job.stage = "cancelled";
    json(job);
    publish();
    return;
  }
  if (job && path === `/api/v1/jobs/${job.id}`) return json(job);
  if (path.startsWith("/api/")) return json({ detail: "unexpected request" }, 404);
  const upstream = http.request(new URL(req.url, process.env.SCORE_URL || "http://127.0.0.1:8888"),
    { method: req.method }, (response) => {
      res.writeHead(response.statusCode, response.headers);
      response.pipe(res);
    });
  upstream.on("error", () => { res.writeHead(502); res.end(); });
  req.pipe(upstream);
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH, headless: true,
  args: ["--no-sandbox", "--disable-dev-shm-usage"],
});
const page = await browser.newPage({ viewport: { width: 1300, height: 1000 } });
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));
await page.route("https://fonts.googleapis.com/**", (route) => route.abort());
const audioReady = () => page.waitForFunction(() => !document.querySelector("#transcribe").disabled);
const hasWaveform = () => page.evaluate(() => {
  const canvas = document.querySelector("#waveform");
  const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
  return pixels.some((value, i) => i % 4 === 0 && value > pixels[i + 1] * 1.4 && pixels[i + 3] > 0);
});
try {
  await page.goto(`http://127.0.0.1:${server.address().port}`, { waitUntil: "domcontentloaded" });
  await page.click("#project-picker");
  await page.locator(".project-card summary").click();
  await page.click("[data-create-score]");
  await audioReady();
  assert.equal(submissions, 0, "creating a draft must not submit transcription");
  assert.equal(projects.length, 1);
  assert.match(await page.locator("#project-picker").innerText(), /草稿测试 \/ draft-1/);
  assert.ok(await hasWaveform(), "source waveform is drawn before transcription");
  await page.reload({ waitUntil: "domcontentloaded" });
  await audioReady();
  assert.equal(submissions, 0);
  assert.ok(await hasWaveform());
  assert.match(await page.locator("#project-picker").innerText(), /draft-1/);
  await page.click("#project-picker");
  await page.waitForSelector('[data-score-id="draft-1"]');
  assert.equal(await page.locator("[data-create-score]").count(), 1);
  await page.click("#close-project-dialog");
  await page.selectOption("#engine", "server-demo");
  await page.click("#transcribe");
  await page.waitForFunction(() => document.querySelector('[data-task="separate"]').dataset.state === "running");
  assert.equal(submissions, 1);
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForFunction(() => document.querySelector('[data-task="separate"]').dataset.state === "running");
  assert.ok(await hasWaveform(), "restoring a running task also loads draft audio");
  const readsBeforeCompletion = catalogReads;
  projects[0].engine = "fake";
  projects[0].revision++;
  projects[0].notes = [{
    id: "note-1", pitch_midi: 60, source_start_ms: 0, source_end_ms: 500,
    quantized_start: 0, quantized_duration: 1, confidence: 0.9, origin: "model",
  }];
  job.status = "completed";
  job.stage = "completed";
  job.progress = 1;
  publish();
  await page.waitForFunction(() => document.querySelector("#status").textContent.includes("任务已恢复"));
  assert.ok(catalogReads > readsBeforeCompletion, "completion refreshes the catalog without opening it");
  assert.match(await page.locator('[data-score-id="draft-1"] small').innerText(), /1 音符/);
  assert.equal(projects.length, 1, "transcription fills the same score");

  audioUnavailable = true;
  await page.click("#project-picker");
  await page.click("[data-create-score]");
  await page.waitForFunction(() => document.querySelector("#status").textContent.includes("原始音频加载失败"));
  assert.equal(projects.length, 2);
  assert.equal(submissions, 1);
  assert.equal(await page.locator("#transcribe").isDisabled(), true);
  audioUnavailable = false;
  await page.reload({ waitUntil: "domcontentloaded" });
  await audioReady();
  assert.match(await page.locator("#project-picker").innerText(), /draft-2/);
  await page.click("#transcribe");
  await page.waitForFunction(() => document.querySelector('[data-task="separate"]').dataset.state === "running");
  await page.click("#cancel-job");
  await audioReady();
  assert.match(await page.locator("#status").innerText(), /取消/);
  await page.reload({ waitUntil: "domcontentloaded" });
  await audioReady();
  assert.match(await page.locator("#project-picker").innerText(), /draft-2/);
  assert.ok(await hasWaveform());
  assert.equal(projects.length, 2);
  assert.deepEqual(errors, []);
  console.log("PASS: persistent draft, no automatic job, source waveform, reload, same-score completion, catalog refresh, audio error recovery, cancellation");
} finally {
  for (const stream of streams) stream.destroy();
  await browser.close();
  await new Promise((resolve) => server.close(resolve));
}
