const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { randomUUID } = require("node:crypto");
const { createStorage } = require("../lib/storage");

test("Removing a video from the library preserves playback on saved canvases", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "qwen-video-retention-"));
  const id = randomUUID();
  const url = `/api/videos/media/${id}`;
  const file = path.join(root, "colab-videos", `${id}.mp4`);
  fs.mkdirSync(path.dirname(file));
  fs.writeFileSync(file, "0123456789");
  const job = {
    id,
    mediaType: "video",
    provider: "colab",
    status: "completed",
    prompt: "示例素材",
    quality: "720P",
    ratio: "16:9",
    createdAt: 1,
    localVideoPath: file,
    videoUrl: url,
    downloadUrl: `${url}?download=1`,
  };
  const snapshot = {
    jobs: [],
    videoJobs: [job],
    hiddenJobIds: [],
    board: {
      nodes: [
        {
          id: "clip",
          status: "done",
          kind: "video",
          x: 0,
          y: 0,
          jobId: id,
          url,
        },
      ],
      edges: [],
      zoom: 1,
      pan: { x: 0, y: 0 },
    },
  };
  const storage = createStorage(root);
  storage.put(id, job);
  const project = storage.createProject("引用视频的项目", snapshot);
  storage.close();

  const previousDataDir = process.env.DATA_DIR;
  const previousComfy = process.env.COMFYUI_BASE_URL;
  const previousConfig = process.env.WORKBENCH_CONFIG;
  process.env.DATA_DIR = root;
  process.env.COMFYUI_BASE_URL = "http://127.0.0.1:1";
  delete process.env.WORKBENCH_CONFIG;
  let app;
  try {
    app = require("../server");
  } finally {
    for (const [key, value] of Object.entries({
      DATA_DIR: previousDataDir,
      COMFYUI_BASE_URL: previousComfy,
      WORKBENCH_CONFIG: previousConfig,
    })) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  }
  const server = app.listen(0, "127.0.0.1");
  await new Promise((resolve) => server.once("listening", resolve));
  t.after(async () => {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
    app.closeStorage();
    fs.rmSync(root, { recursive: true, force: true });
  });
  const request = (route, options) =>
    fetch(`http://127.0.0.1:${server.address().port}${route}`, options);
  const listed = async () =>
    (await (await request("/api/videos/jobs")).json()).jobs;
  assert.equal(
    (await listed()).some((entry) => entry.id === id),
    true,
  );
  assert.equal(await (await request(url)).text(), "0123456789");
  const removed = await request(`/api/jobs/${id}?projectId=default`, {
    method: "DELETE",
  });
  assert.equal(removed.status, 200);
  assert.equal((await removed.json()).deleted, true);
  assert.equal(
    (await listed()).some((entry) => entry.id === id),
    false,
  );
  const current = await (await request(`/api/projects/${project.id}`)).json();
  assert.equal(current.board.nodes[0].url, url);
  assert.deepEqual(current.videoJobs, []);

  // An already open window can still have the old job in its working snapshot.
  const saved = await request("/api/project", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...snapshot,
      projectId: project.id,
      revision: current.revision,
    }),
  });
  assert.equal(saved.status, 200);
  assert.equal(
    (await listed()).some((entry) => entry.id === id),
    false,
  );

  const response = await request(`${url}?download=1`, {
    headers: { Range: "bytes=-3" },
  });
  assert.equal(response.status, 206);
  assert.equal(response.headers.get("Content-Range"), "bytes 7-9/10");
  assert.match(response.headers.get("Content-Disposition"), /^attachment/);
  assert.equal(await response.text(), "789");
});
