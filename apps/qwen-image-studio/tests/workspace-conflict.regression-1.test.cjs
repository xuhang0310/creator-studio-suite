const test = require("node:test");
const assert = require("node:assert/strict");
const { createRenderer } = require("vue");

function storage() {
  const values = new Map();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key),
  };
}

function replaceGlobal(t, key, value) {
  const previous = Object.getOwnPropertyDescriptor(globalThis, key);
  Object.defineProperty(globalThis, key, { configurable: true, value });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, key, previous);
    else delete globalThis[key];
  });
}

const board = (prompt) => ({
  nodes: [{ id: "note", x: 10, y: 10, status: "text", prompt }],
  edges: [],
  zoom: 1,
  pan: { x: 0, y: 0 },
});

test("A reloaded conflicting draft cannot overwrite a newer canvas", async (t) => {
  const { createServer } = await import("vite");
  const vite = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
    logLevel: "error",
  });
  t.after(() => vite.close());
  const { useWorkbench } = await vite.ssrLoadModule(
    "/src/composables/useWorkbench.js",
  );
  const renderer = createRenderer({
    createComment: () => ({}),
    insert() {},
    remove() {},
  });
  let app;
  const mount = () => {
    let store;
    app = renderer.createApp({
      setup() {
        store = useWorkbench();
        return () => null;
      },
    });
    app.mount({});
    return store;
  };
  t.after(() => app?.unmount());
  const eventTarget = { addEventListener() {}, removeEventListener() {} };
  let confirmReload = false;
  replaceGlobal(t, "window", { ...eventTarget, confirm: () => confirmReload });
  replaceGlobal(t, "document", eventTarget);
  const shared = storage();
  replaceGlobal(t, "localStorage", shared);
  replaceGlobal(t, "sessionStorage", storage());
  const backupKey = "qwen-image-gallery-project-v2:default";
  let project = {
    id: "default",
    name: "项目",
    revision: 1,
    board: board("共同版本"),
    jobs: [],
    videoJobs: [],
  };
  let saveAttempts = 0;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (url === "/api/project" && options.method === "PUT") {
      saveAttempts++;
      const data = JSON.parse(options.body);
      if (data.revision !== project.revision)
        return Response.json({ error: "保存冲突" }, { status: 409 });
      project = { ...project, ...data, revision: project.revision + 1 };
      return Response.json({ revision: project.revision });
    }
    if (url === "/api/projects/default") return Response.json(project);
    if (url === "/api/projects")
      return Response.json({
        projects: [{ id: project.id }],
        activeProjectId: project.id,
      });
    if (["/api/jobs", "/api/videos/jobs"].includes(url))
      return Response.json({ jobs: [] });
    if (
      [
        "/api/config",
        "/api/videos/config",
        "/api/projects/default/activate",
        "/api/health?provider=local",
      ].includes(url)
    )
      return Response.json({});
    throw new Error("Unexpected request: " + url);
  });

  let store = mount();
  await store.initialize();
  await store.flush();
  assert.equal(saveAttempts, 0);
  project = { ...project, revision: 2, board: board("另一个窗口保存的新版") };
  store.s.board.nodes[0].prompt = "当前窗口的未保存草稿";
  await store.flush();
  assert.equal(saveAttempts, 1);
  assert.equal(store.s.saved, "error");

  app.unmount();
  app = null;
  // A second window may write its own backup to shared local storage.
  shared.setItem(backupKey, JSON.stringify({ ...project, dirty: false }));
  store = mount();
  await store.initialize();
  await store.flush();
  assert.equal(saveAttempts, 1);
  assert.equal(project.revision, 2);
  assert.equal(project.board.nodes[0].prompt, "另一个窗口保存的新版");
  assert.equal(store.s.board.nodes[0].prompt, "当前窗口的未保存草稿");
  assert.equal(store.s.saveConflict, true);

  assert.equal(await store.reloadSavedProject(), false);
  assert.equal(store.s.board.nodes[0].prompt, "当前窗口的未保存草稿");
  confirmReload = true;
  assert.equal(await store.reloadSavedProject(), true);
  assert.equal(store.s.board.nodes[0].prompt, "另一个窗口保存的新版");
  assert.equal(store.s.saveConflict, false);
  store.s.board.nodes[0].prompt = "载入新版后继续编辑";
  await store.flush();
  assert.equal(project.revision, 3);
  assert.equal(project.board.nodes[0].prompt, "载入新版后继续编辑");
});
