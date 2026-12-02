const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const express = require("express");
const sharp = require("sharp");
const {
  createColabVideo,
  buildStoreZip,
  DEFAULT_IDLE_RELEASE_MINUTES,
} = require("../lib/colab-video");
const { createVideos } = require("../lib/videos");

async function createColabHarness(
  t,
  {
    cliOk = true,
    fakeMp4Bytes = "FAKE_MP4_PAYLOAD_0123456789",
    failFirstRunWs = false,
  } = {},
) {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "qwen-colab-test-"));
  const jobs = new Map();
  const storage = {
    get: (id) => jobs.get(id) || null,
    put: (id, value) => jobs.set(id, structuredClone(value)),
    list: () => [...jobs.values()],
  };
  const calls = [];
  let waveCount = 0;
  let runExecAttempts = 0;

  const execRunner = async (_exe, args, { onLine } = {}) => {
    calls.push([...args]);
    const cmd = args[0];
    if (cmd === "version") {
      return cliOk
        ? { code: 0, stdout: "colab 0.8.0\n", stderr: "" }
        : { code: 1, stdout: "", stderr: "not found" };
    }
    if (cmd === "sessions") {
      return { code: 0, stdout: "No active sessions.\n", stderr: "" };
    }
    if (cmd === "status") {
      return { code: 1, stdout: "", stderr: "Session not found" };
    }
    if (cmd === "new") {
      return { code: 0, stdout: "Session READY.\n", stderr: "" };
    }
    if (cmd === "upload") {
      return { code: 0, stdout: "Uploaded.\n", stderr: "" };
    }
    if (cmd === "exec") {
      const fIdx = args.indexOf("-f");
      const launcher =
        fIdx >= 0 ? fs.readFileSync(args[fIdx + 1], "utf8") : "";
      if (launcher.includes("bootstrap")) {
        onLine?.("@@H3_ATTACH_START");
        onLine?.(
          '@@H3_EVENT {"type":"gpu","gpuName":"NVIDIA A100-SXM4-40GB","vramGb":42.47}',
        );
        onLine?.('@@H3_EVENT {"type":"bootstrap_done"}');
        return { code: 0, stdout: "", stderr: "" };
      }
      runExecAttempts++;
      if (failFirstRunWs && runExecAttempts === 1) {
        onLine?.("RuntimeError: Connection was lost.");
        return {
          code: 1,
          stdout: "",
          stderr: "RuntimeError: Connection was lost.",
          connectionLost: true,
        };
      }
      waveCount++;
      onLine?.("@@H3_ATTACH_START");
      const waveJobs = [...jobs.values()].filter(
        (j) =>
          j.provider === "colab" &&
          j.status === "queued" &&
          j.stage !== "staged",
      );
      for (const j of waveJobs) {
        onLine?.(
          `@@H3_EVENT ${JSON.stringify({ type: "stage", jobId: j.id, stage: "preparing" })}`,
        );
        onLine?.(
          `@@H3_EVENT ${JSON.stringify({ type: "step", jobId: j.id, step: 4, total: 8 })}`,
        );
        onLine?.(
          `@@H3_EVENT ${JSON.stringify({ type: "step", jobId: j.id, step: 8, total: 8 })}`,
        );
        onLine?.(
          `@@H3_EVENT ${JSON.stringify({ type: "stage", jobId: j.id, stage: "decoding" })}`,
        );
        onLine?.(
          `@@H3_EVENT ${JSON.stringify({ type: "decoded", jobId: j.id, remotePath: `/content/out_${j.id}.mp4`, bytes: fakeMp4Bytes.length })}`,
        );
      }
      onLine?.(
        `@@H3_EVENT ${JSON.stringify({ type: "batch_done", count: waveJobs.length })}`,
      );
      return { code: 0, stdout: "", stderr: "" };
    }
    if (cmd === "download") {
      const localDst = args[args.length - 1];
      fs.mkdirSync(path.dirname(localDst), { recursive: true });
      fs.writeFileSync(localDst, fakeMp4Bytes);
      return { code: 0, stdout: "Downloaded.\n", stderr: "" };
    }
    if (cmd === "rm" || cmd === "stop") {
      return { code: 0, stdout: "OK\n", stderr: "" };
    }
    return { code: 0, stdout: "", stderr: "" };
  };

  const app = express();
  app.use(express.json());
  const colabVideo = createColabVideo({
    app,
    dataDir: tmpDir,
    storage,
    execRunner,
  });
  const pngBuf = await sharp({
    create: { width: 320, height: 180, channels: 3, background: "#224466" },
  })
    .png()
    .toBuffer();

  createVideos({
    app,
    storage,
    comfyJson: async () => {
      throw new Error("Local ComfyUI must NOT be called in Colab video mode");
    },
    withComfy: async () => {
      throw new Error("Local ComfyUI stream must NOT be called for Colab media");
    },
    apiImages: {
      validSource: (s) => s?.name === "ref.png",
      sourceBuffer: async () => pngBuf,
    },
    validSourceImage: () => false,
    isBusy: () => false,
    translateScene: async (text) => `English scene: ${text}`,
    workflowPreset: "beta3-lite",
    colabVideo,
  });

  const server = await new Promise((resolve) => {
    const s = app.listen(0, "127.0.0.1", () => resolve(s));
  });
  const baseUrl = `http://127.0.0.1:${server.address().port}`;
  t.after(async () => {
    colabVideo.close();
    await new Promise((r) => server.close(r));
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  const api = async (urlPath, opts = {}) => {
    const res = await fetch(baseUrl + urlPath, {
      ...opts,
      headers: { "Content-Type": "application/json", ...opts.headers },
    });
    const text = await res.text();
    let json = null;
    try {
      json = JSON.parse(text);
    } catch {
      /* non-json */
    }
    return { status: res.status, headers: res.headers, text, json };
  };

  async function waitForState(targetState, maxTries = 80) {
    for (let i = 0; i < maxTries; i++) {
      const st = await api("/api/videos/colab/status");
      if (st.json.state === targetState) return st.json;
      await new Promise((r) => setTimeout(r, 30));
    }
    return (await api("/api/videos/colab/status")).json;
  }

  return {
    api,
    calls,
    colabVideo,
    storage,
    waitForState,
    getWaveCount: () => waveCount,
    getRunExecAttempts: () => runExecAttempts,
    fakeMp4Bytes,
  };
}

test("buildStoreZip creates valid ZIP archive with PK header and EOCD", () => {
  const buf = buildStoreZip([
    { name: "batch_spec.json", data: Buffer.from('{"jobs":[]}', "utf8") },
    { name: "inputs/a/ref_0.png", data: Buffer.from([1, 2, 3, 4]) },
  ]);
  assert.equal(buf.readUInt32LE(0), 0x04034b50);
  assert.ok(buf.includes(Buffer.from("batch_spec.json")));
  assert.ok(buf.includes(Buffer.from("inputs/a/ref_0.png")));
  assert.equal(buf.readUInt32LE(buf.length - 22), 0x06054b50);
});

test("Decoupled lifecycle: allocate -> server_ready -> deploy -> ready (15m idle) -> direct canvas batch & single generation -> release", async (t) => {
  assert.equal(DEFAULT_IDLE_RELEASE_MINUTES, 15);
  const { api, calls, waitForState, getWaveCount, fakeMp4Bytes } =
    await createColabHarness(t);

  // Switch provider to colab (default idleReleaseMinutes must be 15)
  const putRes = await api("/api/videos/colab/settings", {
    method: "PUT",
    body: JSON.stringify({ provider: "colab" }),
  });
  assert.equal(putRes.status, 200);
  assert.equal(putRes.json.provider, "colab");
  assert.equal(putRes.json.idleReleaseMinutes, 15);

  // Generating video BEFORE allocating server must cleanly return 409 COLAB_NOT_READY
  const earlyGen = await api("/api/videos/generate", {
    method: "POST",
    body: JSON.stringify({
      prompt: "Too early shot",
      dialogue: "",
      quality: "480P",
      ratio: "16:9",
      seconds: 4,
      framing: "contain",
    }),
  });
  assert.equal(earlyGen.status, 409);
  assert.equal(earlyGen.json.code, "COLAB_NOT_READY");
  assert.equal(calls.filter((c) => c[0] === "new").length, 0);

  // Deploying model BEFORE allocating server must reject with 400
  const earlyDeploy = await api("/api/videos/colab/deploy", {
    method: "POST",
    body: "{}",
  });
  assert.equal(earlyDeploy.status, 400);

  // Step 1: Allocate server independently
  const allocRes = await api("/api/videos/colab/allocate", {
    method: "POST",
    body: "{}",
  });
  assert.equal(allocRes.status, 202);
  const serverReadySt = await waitForState("server_ready");
  assert.equal(serverReadySt.state, "server_ready");
  assert.equal(serverReadySt.serverAllocated, true);
  assert.equal(serverReadySt.modelDeployed, false);
  assert.equal(serverReadySt.canGenerate, false);
  assert.ok(serverReadySt.idleReleaseAt > Date.now() + 14 * 60 * 1000);
  assert.equal(calls.filter((c) => c[0] === "new").length, 1);
  assert.equal(calls.filter((c) => c[0] === "exec").length, 0);

  // Generating video while server_ready (before deploying model) must still return 409
  const preDeployGen = await api("/api/videos/generate", {
    method: "POST",
    body: JSON.stringify({
      prompt: "Pre-deploy shot",
      dialogue: "",
      quality: "480P",
      ratio: "16:9",
      seconds: 4,
      framing: "contain",
    }),
  });
  assert.equal(preDeployGen.status, 409);
  assert.equal(preDeployGen.json.code, "COLAB_NOT_READY");

  // Step 2: Deploy model independently
  const deployRes = await api("/api/videos/colab/deploy", {
    method: "POST",
    body: "{}",
  });
  assert.equal(deployRes.status, 202);
  const readySt = await waitForState("ready");
  assert.equal(readySt.state, "ready");
  assert.equal(readySt.bootstrapped, true);
  assert.equal(readySt.canGenerate, true);
  assert.equal(readySt.gpuName, "NVIDIA A100-SXM4-40GB");
  assert.equal(readySt.vramGb, 42.47);
  assert.ok(readySt.idleReleaseAt > Date.now() + 14 * 60 * 1000);

  // Step 3: Pure canvas usage — batch submit 3 videos directly onto ready server in 1 wave!
  const batch = await api("/api/videos/batch-generate", {
    method: "POST",
    body: JSON.stringify({
      items: [
        {
          prompt: "Shot 1 walking on street",
          dialogue: "第一条台词",
          quality: "480P",
          ratio: "16:9",
          seconds: 6,
          framing: "contain",
          sourceImage: { name: "ref.png", subfolder: "api", type: "input" },
        },
        {
          prompt: "Shot 2 turning around",
          dialogue: "第二条台词",
          quality: "480P",
          ratio: "16:9",
          seconds: 6,
          framing: "contain",
          sourceImage: { name: "ref.png", subfolder: "api", type: "input" },
        },
        {
          prompt: "Shot 3 waving goodbye",
          dialogue: "第三条台词",
          quality: "480P",
          ratio: "16:9",
          seconds: 6,
          framing: "contain",
          sourceImage: { name: "ref.png", subfolder: "api", type: "input" },
        },
      ],
    }),
  });
  assert.equal(batch.status, 202);
  assert.equal(batch.json.jobs.length, 3);
  assert.equal(batch.json.started, true);

  for (let i = 0; i < 80; i++) {
    const doneAll = await Promise.all(
      batch.json.jobs.map((j) => api(`/api/videos/jobs/${j.id}`)),
    );
    if (doneAll.every((r) => r.json.status === "completed")) break;
    await new Promise((r) => setTimeout(r, 30));
  }

  const afterBatch = await waitForState("ready");
  assert.equal(afterBatch.state, "ready");
  assert.equal(calls.filter((c) => c[0] === "new").length, 1);
  assert.equal(getWaveCount(), 1, "All 3 batch videos must run in 1 shared GPU wave");

  // Local Range streaming works permanently
  const firstId = batch.json.jobs[0].id;
  const mediaRange = await api(`/api/videos/media/${firstId}`, {
    headers: { Range: "bytes=0-7" },
  });
  assert.equal(mediaRange.status, 206);
  assert.equal(mediaRange.text, fakeMp4Bytes.slice(0, 8));

  // Follow-up single video generates directly on same ready server!
  const single = await api("/api/videos/generate", {
    method: "POST",
    body: JSON.stringify({
      prompt: "Direct follow-up shot",
      dialogue: "",
      quality: "720P",
      ratio: "9:16",
      seconds: 4,
      framing: "contain",
    }),
  });
  assert.equal(single.status, 202);
  assert.equal(single.json.stage, "batch_queued");

  for (let i = 0; i < 80; i++) {
    const j = await api(`/api/videos/jobs/${single.json.id}`);
    if (j.json.status === "completed") break;
    await new Promise((r) => setTimeout(r, 30));
  }
  assert.equal(calls.filter((c) => c[0] === "new").length, 1);
  assert.equal(getWaveCount(), 2);

  // Manual release stops server cleanly, while local video still plays offline
  const rel = await api("/api/videos/colab/release", {
    method: "POST",
    body: "{}",
  });
  assert.equal(rel.status, 200);
  assert.equal(rel.json.state, "idle");
  assert.equal(calls.filter((c) => c[0] === "stop").length, 1);

  const afterReleaseMedia = await api(`/api/videos/media/${single.json.id}`);
  assert.equal(afterReleaseMedia.status, 200);
  assert.equal(afterReleaseMedia.text, fakeMp4Bytes);
});

test("Detached Colab worker auto-recovers from transient WebSocket Connection was lost without losing job", async (t) => {
  const { api, waitForState, getRunExecAttempts } = await createColabHarness(
    t,
    { failFirstRunWs: true },
  );
  await api("/api/videos/colab/settings", {
    method: "PUT",
    body: JSON.stringify({ provider: "colab" }),
  });
  await api("/api/videos/colab/allocate", { method: "POST", body: "{}" });
  await waitForState("server_ready");
  await api("/api/videos/colab/deploy", { method: "POST", body: "{}" });
  await waitForState("ready");

  const gen = await api("/api/videos/generate", {
    method: "POST",
    body: JSON.stringify({
      prompt: "Resilient shot after WS drop",
      dialogue: "你好世界",
      quality: "480P",
      ratio: "16:9",
      seconds: 4,
      framing: "contain",
    }),
  });
  assert.equal(gen.status, 202);

  // Wait for 3s reconnect delay + completion
  let finalJob = null;
  for (let i = 0; i < 120; i++) {
    const j = await api(`/api/videos/jobs/${gen.json.id}`);
    if (["completed", "failed"].includes(j.json.status)) {
      finalJob = j.json;
      break;
    }
    await new Promise((r) => setTimeout(r, 60));
  }
  assert.equal(finalJob?.status, "completed");
  assert.equal(getRunExecAttempts(), 2, "Should reconnect once after WS drop");
});

test("High-clarity Colab pipeline preserves high-res portrait ref, routes first_frame to fl2va, uses Watermelon prompt format and qualityMode steps", async (t) => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "qwen-colab-clarity-"));
  const jobs = new Map();
  const storage = {
    get: (id) => jobs.get(id) || null,
    put: (id, value) => jobs.set(id, structuredClone(value)),
    list: () => [...jobs.values()],
  };
  let capturedZipBuf = null;
  let capturedBootLauncher = "";

  const execRunner = async (_exe, args, { onLine } = {}) => {
    const cmd = args[0];
    if (cmd === "version")
      return { code: 0, stdout: "colab 0.8.0\n", stderr: "" };
    if (cmd === "status")
      return { code: 1, stdout: "", stderr: "Session not found" };
    if (cmd === "new") return { code: 0, stdout: "Session READY.\n", stderr: "" };
    if (cmd === "upload") {
      const src = args[3];
      if (src && src.endsWith(".zip") && fs.existsSync(src)) {
        capturedZipBuf = fs.readFileSync(src);
      }
      return { code: 0, stdout: "Uploaded.\n", stderr: "" };
    }
    if (cmd === "exec") {
      const fIdx = args.indexOf("-f");
      const launcher =
        fIdx >= 0 ? fs.readFileSync(args[fIdx + 1], "utf8") : "";
      if (launcher.includes("bootstrap")) {
        capturedBootLauncher = launcher;
        onLine?.("@@H3_ATTACH_START");
        onLine?.(
          '@@H3_EVENT {"type":"gpu","gpuName":"NVIDIA RTX PRO 6000 Blackwell","vramGb":101.97}',
        );
        onLine?.(
          '@@H3_EVENT {"type":"bootstrap_done","qualityMode":"cinema_bf16"}',
        );
        return { code: 0, stdout: "", stderr: "" };
      }
      onLine?.("@@H3_ATTACH_START");
      for (const j of jobs.values()) {
        if (j.provider === "colab" && j.status === "queued") {
          onLine?.(
            `@@H3_EVENT ${JSON.stringify({ type: "decoded", jobId: j.id, remotePath: `/content/out_${j.id}.mp4`, bytes: 16 })}`,
          );
        }
      }
      onLine?.('@@H3_EVENT {"type":"batch_done","count":1}');
      return { code: 0, stdout: "", stderr: "" };
    }
    if (cmd === "download") {
      const dst = args[args.length - 1];
      fs.mkdirSync(path.dirname(dst), { recursive: true });
      fs.writeFileSync(dst, "MP4_HIGH_CLARITY");
      return { code: 0, stdout: "OK\n", stderr: "" };
    }
    return { code: 0, stdout: "OK\n", stderr: "" };
  };

  const app = express();
  app.use(express.json());
  const colabVideo = createColabVideo({
    app,
    dataDir: tmpDir,
    storage,
    execRunner,
  });
  // High-res vertical portrait reference (928x1664) — must NOT be crushed to 428x768!
  const portraitPng = await sharp({
    create: { width: 928, height: 1664, channels: 3, background: "#334455" },
  })
    .png()
    .toBuffer();

  createVideos({
    app,
    storage,
    comfyJson: async () => {
      throw new Error("Local ComfyUI must NOT run");
    },
    withComfy: async () => {
      throw new Error("Local ComfyUI stream must NOT run");
    },
    apiImages: {
      validSource: (s) => s?.name === "portrait.png",
      sourceBuffer: async () => portraitPng,
    },
    validSourceImage: () => false,
    isBusy: () => false,
    translateScene: async () =>
      "A young woman walks forward smiling naturally in warm sunlight.",
    workflowPreset: "beta3-lite",
    colabVideo,
  });

  const server = await new Promise((resolve) => {
    const s = app.listen(0, "127.0.0.1", () => resolve(s));
  });
  const baseUrl = `http://127.0.0.1:${server.address().port}`;
  t.after(async () => {
    colabVideo.close();
    await new Promise((r) => server.close(r));
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });
  const api = async (urlPath, opts = {}) => {
    const res = await fetch(baseUrl + urlPath, {
      ...opts,
      headers: { "Content-Type": "application/json", ...opts.headers },
    });
    return { status: res.status, json: await res.json() };
  };
  async function waitState(target) {
    for (let i = 0; i < 80; i++) {
      const st = await api("/api/videos/colab/status");
      if (st.json.state === target) return st.json;
      await new Promise((r) => setTimeout(r, 25));
    }
    return (await api("/api/videos/colab/status")).json;
  }

  // Default qualityMode is "hd"; switch to "cinema_bf16"
  const initCfg = await api("/api/videos/colab/settings");
  assert.equal(initCfg.json.qualityMode, "hd");

  const putCfg = await api("/api/videos/colab/settings", {
    method: "PUT",
    body: JSON.stringify({ provider: "colab", qualityMode: "cinema_bf16" }),
  });
  assert.equal(putCfg.status, 200);
  assert.equal(putCfg.json.qualityMode, "cinema_bf16");

  await api("/api/videos/colab/allocate", { method: "POST", body: "{}" });
  await waitState("server_ready");
  await api("/api/videos/colab/deploy", { method: "POST", body: "{}" });
  await waitState("ready");
  assert.ok(
    capturedBootLauncher.includes("cinema_bf16"),
    "Bootstrap must receive --quality cinema_bf16",
  );

  // Submit 1080P video with single first_frame reference and Chinese dialogue
  const gen = await api("/api/videos/generate", {
    method: "POST",
    body: JSON.stringify({
      prompt: '女生边走边笑，说道："这画质真的太清晰了！"',
      dialogue: "",
      quality: "1080P",
      ratio: "16:9",
      seconds: 6,
      framing: "contain",
      references: [
        {
          role: "first_frame",
          sourceImage: { name: "portrait.png", subfolder: "api", type: "input" },
        },
      ],
    }),
  });
  assert.equal(gen.status, 202);
  for (let i = 0; i < 80; i++) {
    const j = await api(`/api/videos/jobs/${gen.json.id}`);
    if (j.json.status === "completed") break;
    await new Promise((r) => setTimeout(r, 25));
  }

  // Inspect uploaded ZIP payload: batch_spec.json & high-res ref_0.png!
  assert.ok(capturedZipBuf, "Batch ZIP should be captured");
  const specMarker = Buffer.from("batch_spec.json");
  const specNamePos = capturedZipBuf.indexOf(specMarker);
  assert.ok(specNamePos > 0);
  const specLen = capturedZipBuf.readUInt32LE(specNamePos - 12);
  const specStart = specNamePos + specMarker.length;
  const specJson = JSON.parse(
    capturedZipBuf.subarray(specStart, specStart + specLen).toString("utf8"),
  );
  assert.equal(specJson.qualityMode, "cinema_bf16");
  assert.equal(specJson.jobs.length, 1);
  assert.equal(specJson.jobs[0].mode, "fl2va");
  assert.equal(specJson.jobs[0].steps, 20);
  assert.ok(
    specJson.jobs[0].prompt.includes(
      "at 0.00 seconds into the target video, <Picture 1>",
    ),
    "first_frame should emit FL2VA keyframe anchor header",
  );
  assert.ok(
    specJson.jobs[0].prompt.includes("<d>[Chinese] 这画质真的太清晰了！</d>"),
    "Dialogue should be inline <d>[Chinese] ...</d>",
  );
  assert.ok(
    specJson.jobs[0].prompt.includes("Mandarin Chinese speech"),
    "Soundscape should explicitly instruct Mandarin Chinese speech",
  );
  assert.ok(
    !/lips\s+(?:stay|remain|kept)?\s*closed/i.test(specJson.jobs[0].prompt),
    "Must NOT inject T8 closed-lips hack",
  );

  // Extract ref_0.png from the 2nd local ZIP entry and verify it kept full 928x1664 resolution!
  const imgHeaderPos = capturedZipBuf.indexOf(
    Buffer.from([0x50, 0x4b, 0x03, 0x04]),
    1,
  );
  assert.ok(imgHeaderPos > 0);
  const imgNameLen = capturedZipBuf.readUInt16LE(imgHeaderPos + 26);
  const imgDataLen = capturedZipBuf.readUInt32LE(imgHeaderPos + 18);
  const imgBuf = capturedZipBuf.subarray(
    imgHeaderPos + 30 + imgNameLen,
    imgHeaderPos + 30 + imgNameLen + imgDataLen,
  );
  const meta = await sharp(imgBuf).metadata();
  assert.equal(meta.width, 928, "Portrait ref width must remain 928 (not crushed to 428!)");
  assert.equal(meta.height, 1664, "Portrait ref height must remain 1664 (not crushed to 768!)");
});
