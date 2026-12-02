const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const DEFAULT_GPU_CASCADE = ["A100", "A100_HIGH", "G4", "H100"];
const DEFAULT_MAX_ROUNDS = 3;
const DEFAULT_IDLE_RELEASE_MINUTES = 15;
const DEFAULT_MIN_VRAM_GB = 40;
const DEFAULT_DEPLOY_PRESET = "standard"; // standard (FP16 VAE + FL2VA) | full (+ Ref2VA)
const DEFAULT_QUALITY_MODE = "hd"; // hd (14-step FP16 VAE) | cinema_bf16 (20-step full BF16 >=80G) | fast (8-step FP16 VAE)
const QUALITY_MODES = {
  hd: {
    id: "hd",
    label: "高清标准档（默认推荐）",
    badge: "14 步 · FP16 VAE",
    steps: 14,
    minVramGb: 40,
    desc: "全精度 FP16 VAE + 全密集注意力 + res_multistep 14 步，去掉模糊 4 步 LoRA，40G/80G/102G 均清晰锐利",
  },
  cinema_bf16: {
    id: "cinema_bf16",
    label: "电影满血 BF16（西瓜摊同款）",
    badge: "20 步 · >=80G 专享",
    steps: 20,
    minVramGb: 80,
    desc: "未剪枝全量 BF16 权重（TE 51GB + DiT 66GB + FP16 VAE）+ 20 步采样，G4 102G/H100 旗舰画质，显存不足自动降档",
  },
  fast: {
    id: "fast",
    label: "极速试镜档",
    badge: "8 步 · 快速出片",
    steps: 8,
    minVramGb: 40,
    desc: "FP16 VAE + 全注意力 + 8 步 res_multistep，兼顾清晰度与快速试稿",
  },
};
const VRAM_TIERS = {
  40: {
    id: 40,
    label: ">= 40 GB（默认推荐）",
    hint: "A100 40G+ / A100 High 80G / G4 102G / H100 80G",
    cascade: ["A100", "A100_HIGH", "G4", "H100"],
  },
  80: {
    id: 80,
    label: ">= 80 GB（旗舰大显存）",
    hint: "G4 102G / A100 High 80G / H100 80G",
    cascade: ["G4", "A100_HIGH", "H100"],
  },
  96: {
    id: 96,
    label: ">= 96 GB（仅 G4 Blackwell）",
    hint: "G4 102G / G4 High-RAM",
    cascade: ["G4", "G4_HIGH"],
  },
};
const GPU_ARGS = {
  G4: { label: "G4 (102GB Blackwell)", vramGb: 102, args: ["--gpu", "G4"] },
  G4_HIGH: {
    label: "G4 High-RAM",
    vramGb: 102,
    args: ["--gpu", "G4", "--high-mem"],
  },
  H100: { label: "H100 (80GB)", vramGb: 80, args: ["--gpu", "H100"] },
  A100_HIGH: {
    label: "A100 High-RAM (80GB)",
    vramGb: 80,
    args: ["--gpu", "A100", "--high-mem"],
  },
  A100: { label: "A100 (40GB+)", vramGb: 40, args: ["--gpu", "A100"] },
};

// Pure-JS CRC-32 + STORE ZIP archive builder (zero external dependencies)
const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[i] = c >>> 0;
  }
  return table;
})();

function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++)
    c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function buildStoreZip(entries) {
  const localParts = [];
  const centralParts = [];
  let offset = 0;
  for (const entry of entries) {
    const nameBuf = Buffer.from(entry.name.replaceAll("\\", "/"), "utf8");
    const data = Buffer.isBuffer(entry.data)
      ? entry.data
      : Buffer.from(entry.data);
    const sum = crc32(data);

    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x0800, 6); // UTF-8 filename flag
    local.writeUInt16LE(0, 8); // STORE
    local.writeUInt16LE(0, 10);
    local.writeUInt16LE(0, 12);
    local.writeUInt32LE(sum, 14);
    local.writeUInt32LE(data.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(nameBuf.length, 26);
    local.writeUInt16LE(0, 28);
    localParts.push(local, nameBuf, data);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0x0800, 8);
    central.writeUInt16LE(0, 10);
    central.writeUInt16LE(0, 12);
    central.writeUInt16LE(0, 14);
    central.writeUInt32LE(sum, 16);
    central.writeUInt32LE(data.length, 20);
    central.writeUInt32LE(data.length, 24);
    central.writeUInt16LE(nameBuf.length, 28);
    central.writeUInt16LE(0, 30);
    central.writeUInt16LE(0, 32);
    central.writeUInt16LE(0, 34);
    central.writeUInt16LE(0, 36);
    central.writeUInt32LE(0, 38);
    central.writeUInt32LE(offset, 42);
    centralParts.push(central, nameBuf);

    offset += local.length + nameBuf.length + data.length;
  }
  const centralBuf = Buffer.concat(centralParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(0, 4);
  eocd.writeUInt16LE(0, 6);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(centralBuf.length, 12);
  eocd.writeUInt32LE(offset, 16);
  eocd.writeUInt16LE(0, 20);
  return Buffer.concat([...localParts, centralBuf, eocd]);
}

function discoverColabExe(configured = "") {
  const candidates = [
    configured && configured.trim(),
    process.env.COLAB_EXE && process.env.COLAB_EXE.trim(),
    path.join(os.homedir(), ".local", "bin", "colab.exe"),
    path.join(os.homedir(), ".local", "bin", "colab"),
  ].filter(Boolean);
  for (const candidate of candidates) {
    try {
      if (fs.existsSync(candidate)) return candidate;
    } catch {
      /* ignore */
    }
  }
  return configured.trim() || (process.platform === "win32" ? "colab.exe" : "colab");
}

function killProcessTree(child) {
  if (!child) return;
  const pid = child.pid;
  try {
    child.kill("SIGTERM");
  } catch {
    /* ignore */
  }
  if (process.platform === "win32" && pid) {
    try {
      const killer = spawn("taskkill", ["/PID", String(pid), "/T", "/F"], {
        windowsHide: true,
        stdio: "ignore",
      });
      if (typeof killer.unref === "function") killer.unref();
    } catch {
      /* ignore */
    }
  }
}

function defaultExecRunner(exe, args, { onLine, timeoutMs, onChild } = {}) {
  return new Promise((resolve, reject) => {
    const env = {
      ...process.env,
      PYTHONUNBUFFERED: "1",
      // Google Colab's /tun/m/assign proxy times out at 30s while a cold GPU VM takes 34-119s to boot.
      // Keeping RETRIES=3 with BACKOFF=1 lets colab-cli poll the SAME nbh UUID across 30s gateway 503s!
      COLAB_CLI_ASSIGN_RETRIES: "3",
      COLAB_CLI_RETRY_BACKOFF: "1",
    };
    const child = spawn(exe, args, {
      env,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    if (onChild) onChild(child);
    let stdout = "";
    let stderr = "";
    let lineBuf = "";
    let timer = null;
    let fatalKillTimer = null;
    let timedOut = false;
    let connectionLost = false;

    if (timeoutMs && timeoutMs > 0) {
      timer = setTimeout(() => {
        timedOut = true;
        killProcessTree(child);
      }, timeoutMs);
    }

    const pushChunk = (chunk, isErr) => {
      const text = chunk.toString("utf8");
      if (isErr) stderr += text;
      else stdout += text;
      if (
        !connectionLost &&
        /RuntimeError:\s*(Connection was lost|Kernel\s+\w+\s+before the code finished)|WebSocketConnectionClosedException|ConnectionResetError/i.test(
          stderr + "\n" + stdout,
        )
      ) {
        connectionLost = true;
        // Upstream colab-cli on Windows can hang after RuntimeError due to a non-daemon websocket thread.
        fatalKillTimer = setTimeout(() => {
          killProcessTree(child);
        }, 2500);
      }
      if (onLine) {
        lineBuf += text;
        const lines = lineBuf.split(/\r?\n/);
        lineBuf = lines.pop() || "";
        for (const line of lines) {
          if (line.trim()) onLine(line);
        }
      }
    };

    child.stdout.on("data", (d) => pushChunk(d, false));
    child.stderr.on("data", (d) => pushChunk(d, true));
    child.on("error", (err) => {
      if (timer) clearTimeout(timer);
      if (fatalKillTimer) clearTimeout(fatalKillTimer);
      reject(err);
    });
    child.on("close", (code) => {
      if (timer) clearTimeout(timer);
      if (fatalKillTimer) clearTimeout(fatalKillTimer);
      if (onLine && lineBuf.trim()) onLine(lineBuf);
      if (timedOut) {
        const err = new Error(`Colab 命令执行超时 (${Math.round(timeoutMs / 1000)}s)`);
        err.code = "ETIMEDOUT";
        return reject(err);
      }
      if (connectionLost) {
        return resolve({
          code: code || 1,
          stdout,
          stderr,
          connectionLost: true,
        });
      }
      resolve({ code: code ?? 0, stdout, stderr, connectionLost: false });
    });
  });
}

function createColabVideo({
  app,
  dataDir,
  storage,
  workerScriptPath = path.join(__dirname, "../scripts/colab-h3-worker.py"),
  execRunner = defaultExecRunner,
}) {
  const settingsFile = path.join(dataDir, "colab-video-settings.json");
  const videosDir = path.join(dataDir, "colab-videos");
  const inputsDir = path.join(dataDir, "colab-inputs");
  fs.mkdirSync(videosDir, { recursive: true });
  fs.mkdirSync(inputsDir, { recursive: true });

  let settings = {
    provider: "local",
    colabExe: "",
    sessionName: "qwen_gallery_video",
    idleReleaseMinutes: DEFAULT_IDLE_RELEASE_MINUTES,
    maxAllocRounds: DEFAULT_MAX_ROUNDS,
    minVramGb: DEFAULT_MIN_VRAM_GB,
    deployPreset: DEFAULT_DEPLOY_PRESET,
    qualityMode: DEFAULT_QUALITY_MODE,
    gpuCascade: [...DEFAULT_GPU_CASCADE],
  };
  try {
    const saved = JSON.parse(fs.readFileSync(settingsFile, "utf8"));
    const savedMinVram = [40, 80, 96].includes(Number(saved.minVramGb))
      ? Number(saved.minVramGb)
      : DEFAULT_MIN_VRAM_GB;
    settings = {
      ...settings,
      ...saved,
      idleReleaseMinutes: Number.isFinite(Number(saved.idleReleaseMinutes))
        ? Math.max(0, Math.min(120, Math.round(Number(saved.idleReleaseMinutes))))
        : DEFAULT_IDLE_RELEASE_MINUTES,
      maxAllocRounds: Number.isFinite(Number(saved.maxAllocRounds))
        ? Math.max(1, Math.min(10, Math.round(Number(saved.maxAllocRounds))))
        : DEFAULT_MAX_ROUNDS,
      minVramGb: savedMinVram,
      deployPreset: ["standard", "full"].includes(saved.deployPreset)
        ? saved.deployPreset
        : DEFAULT_DEPLOY_PRESET,
      qualityMode: Object.hasOwn(QUALITY_MODES, saved.qualityMode)
        ? saved.qualityMode
        : DEFAULT_QUALITY_MODE,
      gpuCascade:
        Array.isArray(saved.gpuCascade) && saved.gpuCascade.length
          ? saved.gpuCascade.filter((k) => Object.hasOwn(GPU_ARGS, k))
          : [...VRAM_TIERS[savedMinVram].cascade],
    };
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }

  let cliCache = null;
  let cliCheckedAt = 0;
  let accountCache = null;
  let accountCheckedAt = 0;

  // Decoupled Cloud Server Lifecycle:
  // idle -> allocating -> server_ready -> deploying -> ready <-> running -> stopping -> idle
  let sessionState = "idle";
  let bootstrapped = false;
  let gpuName = "";
  let vramGb = null;
  let activeJobId = null;
  let idleReleaseAt = null;
  let idleTimer = null;
  let pumping = false;
  let allocating = false;
  let deploying = false;
  let releaseRequested = false;
  let activeChild = null;
  let lastError = "";
  let closed = false;
  const recentLogs = [];

  let allocation = {
    active: false,
    allocated: false,
    round: 0,
    maxRounds: settings.maxAllocRounds || DEFAULT_MAX_ROUNDS,
    currentGpu: "",
    allocatedGpu: "",
    startedAt: null,
    attempts: [],
  };
  let progress = {
    phase: "idle", // idle | allocating | server_ready | deploying | ready | running | downloading | stopping
    percent: 0,
    detail: "",
    download: null,
    batchIndex: 0,
    batchTotal: 0,
    updatedAt: Date.now(),
  };

  function setProgress(patch) {
    progress = { ...progress, ...patch, updatedAt: Date.now() };
  }

  function resetTelemetry() {
    allocation = {
      active: false,
      allocated: false,
      round: 0,
      maxRounds: settings.maxAllocRounds || DEFAULT_MAX_ROUNDS,
      currentGpu: "",
      allocatedGpu: "",
      startedAt: null,
      attempts: [],
    };
    progress = {
      phase: "idle",
      percent: 0,
      detail: "",
      download: null,
      batchIndex: 0,
      batchTotal: 0,
      updatedAt: Date.now(),
    };
  }

  function pushLog(line) {
    const clean = String(line || "").trim();
    if (!clean) return;
    recentLogs.push({ at: Date.now(), text: clean.slice(0, 300) });
    if (recentLogs.length > 60) recentLogs.splice(0, recentLogs.length - 60);
  }

  function resolvedExe() {
    return discoverColabExe(settings.colabExe);
  }

  async function saveSettings(input) {
    const next = { ...settings };
    if (input.provider !== undefined) {
      if (!["local", "colab"].includes(input.provider))
        throw new Error("视频引擎仅支持 local 或 colab");
      next.provider = input.provider;
    }
    if (input.colabExe !== undefined) {
      const v = String(input.colabExe || "").trim();
      if (v.length > 500 || /[\r\n\0]/.test(v))
        throw new Error("colab.exe 路径格式无效");
      next.colabExe = v;
    }
    if (input.sessionName !== undefined) {
      const v = String(input.sessionName || "").trim();
      if (!/^[a-zA-Z0-9_-]{3,40}$/.test(v))
        throw new Error("会话名称需为 3-40 位字母、数字、下划线或连字符");
      next.sessionName = v;
    }
    if (input.idleReleaseMinutes !== undefined) {
      const m = Number(input.idleReleaseMinutes);
      if (!Number.isFinite(m) || m < 0 || m > 120)
        throw new Error("空闲自动关闭时间需为 0-120 分钟");
      next.idleReleaseMinutes = Math.round(m);
    }
    if (input.maxAllocRounds !== undefined) {
      const r = Number(input.maxAllocRounds);
      if (!Number.isFinite(r) || r < 1 || r > 10)
        throw new Error("抢卡轮次需为 1-10 轮");
      next.maxAllocRounds = Math.round(r);
    }
    if (input.minVramGb !== undefined) {
      const v = Number(input.minVramGb);
      if (!Object.hasOwn(VRAM_TIERS, v))
        throw new Error("显存档位仅支持 40、80 或 96 GB");
      next.minVramGb = v;
      if (input.gpuCascade === undefined) {
        next.gpuCascade = [...VRAM_TIERS[v].cascade];
      }
    }
    if (input.deployPreset !== undefined) {
      if (!["standard", "full"].includes(input.deployPreset))
        throw new Error("模型部署套餐仅支持 standard 或 full");
      next.deployPreset = input.deployPreset;
    }
    if (input.qualityMode !== undefined) {
      if (!Object.hasOwn(QUALITY_MODES, input.qualityMode))
        throw new Error("画质档位仅支持 hd、cinema_bf16 或 fast");
      next.qualityMode = input.qualityMode;
    }
    if (input.gpuCascade !== undefined) {
      if (
        !Array.isArray(input.gpuCascade) ||
        !input.gpuCascade.length ||
        input.gpuCascade.some((k) => !Object.hasOwn(GPU_ARGS, k))
      )
        throw new Error("GPU 申请顺序包含不支持的型号");
      next.gpuCascade = [...new Set(input.gpuCascade)];
    }
    await fs.promises.writeFile(
      settingsFile + ".tmp",
      JSON.stringify(next, null, 2),
    );
    await fs.promises.rename(settingsFile + ".tmp", settingsFile);
    const idleChanged = next.idleReleaseMinutes !== settings.idleReleaseMinutes;
    settings = next;
    cliCache = null;
    cliCheckedAt = 0;
    if (idleChanged && ["server_ready", "ready"].includes(sessionState)) {
      scheduleIdleRelease(sessionState);
    }
    return publicSettings();
  }

  async function checkCli(force = false) {
    if (!force && cliCache && Date.now() - cliCheckedAt < 30000)
      return cliCache;
    const exe = resolvedExe();
    try {
      const res = await execRunner(exe, ["version"], { timeoutMs: 15000 });
      const text = (res.stdout + "\n" + res.stderr).trim();
      if (res.code !== 0) {
        cliCache = {
          cliFound: false,
          cliPath: exe,
          cliVersion: "",
          error: text.slice(0, 200) || "colab CLI 返回异常",
        };
      } else {
        const ver =
          text.match(/\b\d+\.\d+[^\s]*/)?.[0] ||
          text.split(/\r?\n/)[0]?.slice(0, 40) ||
          "installed";
        cliCache = {
          cliFound: true,
          cliPath: exe,
          cliVersion: ver,
          error: "",
        };
      }
    } catch (error) {
      cliCache = {
        cliFound: false,
        cliPath: exe,
        cliVersion: "",
        error:
          error.code === "ENOENT"
            ? `未找到 colab CLI（${exe}），请先安装 google-colab-cli 或手动填写路径`
            : error.message,
      };
    }
    cliCheckedAt = Date.now();
    return cliCache;
  }

  function listColabJobs() {
    return storage
      .list()
      .filter((j) => j.mediaType === "video" && j.provider === "colab");
  }

  function getStatus() {
    const colabJobs = listColabJobs();
    const stagedCount = colabJobs.filter(
      (j) => j.status === "queued" && j.stage === "staged",
    ).length;
    const queuedCount = colabJobs.filter(
      (j) => j.status === "queued" && j.stage !== "staged",
    ).length;
    const runningCount = colabJobs.filter((j) => j.status === "running").length;
    const serverAllocated = [
      "server_ready",
      "deploying",
      "ready",
      "running",
    ].includes(sessionState);
    const modelDeployed =
      bootstrapped && ["ready", "running"].includes(sessionState);
    return {
      provider: settings.provider,
      state: sessionState,
      sessionName: settings.sessionName,
      qualityMode: settings.qualityMode,
      gpuName,
      vramGb,
      bootstrapped,
      serverAllocated,
      modelDeployed,
      canGenerate: modelDeployed,
      activeJobId,
      stagedCount,
      queuedCount,
      runningCount,
      idleReleaseMinutes: settings.idleReleaseMinutes,
      idleReleaseAt,
      lastError,
      allocation: { ...allocation, attempts: allocation.attempts.slice(-60) },
      progress: { ...progress },
      recentLogs: recentLogs.slice(-50),
    };
  }

  async function publicSettings(forceCheck = false) {
    const cli = await checkCli(forceCheck);
    return {
      ...settings,
      resolvedExe: resolvedExe(),
      vramTiers: Object.values(VRAM_TIERS),
      qualityModes: Object.values(QUALITY_MODES),
      gpuOptions: Object.entries(GPU_ARGS).map(([id, info]) => ({
        id,
        label: info.label,
        vramGb: info.vramGb,
      })),
      cli,
      status: getStatus(),
    };
  }

  function localVideoStats() {
    let count = 0;
    let totalBytes = 0;
    try {
      for (const name of fs.readdirSync(videosDir)) {
        if (!name.endsWith(".mp4")) continue;
        try {
          const st = fs.statSync(path.join(videosDir, name));
          if (st.isFile()) {
            count += 1;
            totalBytes += st.size;
          }
        } catch {
          /* ignore */
        }
      }
    } catch {
      /* ignore */
    }
    return {
      count,
      totalMb: Math.round((totalBytes / (1024 * 1024)) * 10) / 10,
    };
  }

  async function getAccountSummary(force = false) {
    if (!force && accountCache && Date.now() - accountCheckedAt < 25000) {
      return { ...accountCache, localVideos: localVideoStats() };
    }
    const exe = resolvedExe();
    const cli = await checkCli(false);
    const localVideos = localVideoStats();
    if (!cli.cliFound) {
      return {
        ok: false,
        balance: null,
        usageRate: null,
        activeAssignments: 0,
        email: "",
        tokenExpiresIn: "",
        sessions: [],
        localVideos,
        fetchedAt: Date.now(),
        error: cli.error || "Colab CLI 未就绪",
      };
    }
    const [usageRes, whoamiRes, sessRes] = await Promise.all([
      execRunner(exe, ["usage"], { timeoutMs: 18000 }).catch((err) => ({
        code: 1,
        stdout: "",
        stderr: err.message,
      })),
      execRunner(exe, ["whoami"], { timeoutMs: 18000 }).catch((err) => ({
        code: 1,
        stdout: "",
        stderr: err.message,
      })),
      execRunner(exe, ["sessions"], { timeoutMs: 18000 }).catch((err) => ({
        code: 1,
        stdout: "",
        stderr: err.message,
      })),
    ]);
    const usageTxt = `${usageRes.stdout || ""}\n${usageRes.stderr || ""}`;
    const whoTxt = `${whoamiRes.stdout || ""}\n${whoamiRes.stderr || ""}`;
    const sessTxt = `${sessRes.stdout || ""}\n${sessRes.stderr || ""}`;

    const balMatch = /Current balance:\s*([0-9]+(?:\.[0-9]+)?)/i.exec(usageTxt);
    const rateMatch = /Usage rate:\s*([0-9]+(?:\.[0-9]+)?)/i.exec(usageTxt);
    const activeMatch = /Active assignments:\s*(\d+)/i.exec(usageTxt);
    const emailMatch = /Email:\s*([^\s\r\n]+)/i.exec(whoTxt);
    const expMatch = /Expires in:\s*([^\r\n]+)/i.exec(whoTxt);

    const sessions = [];
    for (const line of sessTxt.split(/\r?\n/)) {
      const m =
        /^\s*\[([^\]]+)\]\s+(\S+)\s*\|\s*Hardware:\s*([^|]+)\|\s*Shape:\s*([^|]+)\|\s*Variant:\s*(.+)$/.exec(
          line.trim(),
        );
      if (m) {
        sessions.push({
          name: m[1].trim(),
          endpoint: m[2].trim(),
          hardware: m[3].trim(),
          shape: m[4].trim(),
          variant: m[5].trim(),
        });
      }
    }

    const balance = balMatch ? Number(balMatch[1]) : null;
    const usageRate = rateMatch ? Number(rateMatch[1]) : null;
    const activeAssignments = activeMatch
      ? Number(activeMatch[1])
      : sessions.length;
    const ok = balance !== null || !!emailMatch || sessRes.code === 0;
    const error =
      ok
        ? ""
        : (usageTxt || whoTxt || "无法查询 Colab 余额，请检查登录状态")
            .trim()
            .slice(-220);

    accountCache = {
      ok,
      balance,
      usageRate,
      activeAssignments,
      email: emailMatch ? emailMatch[1].trim() : "",
      tokenExpiresIn: expMatch ? expMatch[1].trim() : "",
      sessions,
      localVideos,
      fetchedAt: Date.now(),
      error,
    };
    accountCheckedAt = Date.now();
    return accountCache;
  }

  function clearIdleTimer() {
    if (idleTimer) {
      clearTimeout(idleTimer);
      idleTimer = null;
    }
    idleReleaseAt = null;
  }

  function scheduleIdleRelease(targetState = bootstrapped ? "ready" : "server_ready") {
    clearIdleTimer();
    if (closed) return;
    if (settings.idleReleaseMinutes <= 0) {
      void releaseNow();
      return;
    }
    sessionState = targetState;
    const ms = settings.idleReleaseMinutes * 60 * 1000;
    idleReleaseAt = Date.now() + ms;
    setProgress({
      phase: targetState,
      percent: 100,
      download: null,
      detail:
        targetState === "ready"
          ? `服务器与量化模型已就绪，可直接前往画布生成视频（空闲 ${settings.idleReleaseMinutes} 分钟后自动关闭）`
          : `服务器已申请成功，请点击「部署模型」（空闲 ${settings.idleReleaseMinutes} 分钟后自动关闭）`,
    });
    pushLog(
      targetState === "ready"
        ? `[colab] 服务就绪，空闲 ${settings.idleReleaseMinutes} 分钟无人操作将自动关闭`
        : `[colab] 服务器已启动待部署模型，空闲 ${settings.idleReleaseMinutes} 分钟后将自动关闭`,
    );
    idleTimer = setTimeout(() => {
      idleTimer = null;
      idleReleaseAt = null;
      if (
        ["server_ready", "ready"].includes(sessionState) &&
        !pumping &&
        !allocating &&
        !deploying
      ) {
        pushLog(
          `[colab] 空闲已满 ${settings.idleReleaseMinutes} 分钟，自动关闭并释放 Colab 服务器`,
        );
        void releaseNow();
      }
    }, ms);
    if (typeof idleTimer.unref === "function") idleTimer.unref();
  }

  function updateJob(id, patch) {
    const current = storage.get(id);
    if (!current || ["cancelled", "completed"].includes(current.status)) return;
    storage.put(id, { ...current, ...patch });
  }

  function handleWorkerLine(line) {
    const trimmed = String(line || "").trim();
    if (
      !trimmed ||
      /^@@H3_(ATTACH_START|PING|PROBE)\b/.test(trimmed) ||
      /^(A new version of Colab CLI is available|Run 'colab update'|To silence this check)/i.test(
        trimmed,
      )
    )
      return;
    const idx = line.indexOf("@@H3_EVENT ");
    if (idx < 0) {
      if (!/^\.+$/.test(trimmed)) pushLog(line);
      return;
    }
    try {
      const ev = JSON.parse(line.slice(idx + 11));
      if (ev.type === "gpu") {
        gpuName = ev.gpuName || gpuName;
        vramGb = ev.vramGb ?? vramGb;
        allocation.allocated = true;
        allocation.allocatedGpu = `${gpuName}${vramGb ? ` (${vramGb} GB)` : ""}`;
        setProgress({
          phase: "deploying",
          percent: Math.max(progress.percent, 10),
          detail: `检测到 ${allocation.allocatedGpu}，正在部署模型环境…`,
        });
        pushLog(`[gpu] ${gpuName} (${vramGb} GB VRAM)`);
      } else if (ev.type === "bootstrap_step" && ev.message) {
        setProgress({
          phase: "deploying",
          percent: Math.max(progress.percent, ev.percent || 15),
          detail: ev.message,
        });
        pushLog(`[deploy] ${ev.message}`);
      } else if (ev.type === "download_progress" && ev.file) {
        const idxN = Number(ev.index) || 1;
        const totN = Number(ev.total) || 4;
        const filePct = Math.max(0, Math.min(100, Number(ev.percent) || 0));
        const overallDeployPct = Math.round(
          15 + (((idxN - 1) + filePct / 100) / totN) * 80,
        );
        const dlInfo = {
          file: ev.file,
          index: idxN,
          total: totN,
          doneGb: ev.doneGb ?? 0,
          totalGb: ev.totalGb ?? 0,
          percent: filePct,
          cached: !!ev.cached,
        };
        const isRunning = sessionState === "running";
        if (ev.cached) {
          if (!isRunning) {
            setProgress({
              phase: "deploying",
              percent: overallDeployPct,
              download: dlInfo,
              detail: `权重 ${idxN}/${totN} 已命中缓存：${ev.file}`,
            });
            pushLog(
              `[cache ${idxN}/${totN}] 已命中云端缓存：${ev.file} (${dlInfo.doneGb} GB)`,
            );
          }
          return;
        }
        setProgress({
          phase: isRunning ? "running" : "deploying",
          percent: isRunning ? Math.max(progress.percent, 12) : overallDeployPct,
          download: dlInfo,
          detail: isRunning
            ? `按需拉取缺失权重 ${idxN}/${totN}：${ev.file} (${dlInfo.doneGb}/${dlInfo.totalGb} GB · ${filePct}%)`
            : `正在部署权重 ${idxN}/${totN}：${ev.file} (${dlInfo.doneGb}/${dlInfo.totalGb} GB · ${filePct}%)`,
        });
        if (filePct === 0 || filePct === 100) {
          pushLog(
            `[${isRunning ? "fetch" : "deploy"} ${idxN}/${totN}] ${ev.file} ${filePct === 100 ? `就绪 (${dlInfo.doneGb} GB)` : "开始下载…"}`,
          );
        }
      } else if (ev.type === "download" && ev.file) {
        setProgress({
          phase: sessionState === "running" ? "running" : "deploying",
          detail: `正在拉取权重：${ev.file}`,
        });
        pushLog(`[deploy] 拉取权重 ${ev.file}`);
      } else if (ev.type === "bootstrap_done") {
        bootstrapped = true;
        const doneLabel =
          QUALITY_MODES[ev.qualityMode || settings.qualityMode]?.label ||
          "高清标准档";
        setProgress({
          phase: "ready",
          percent: 100,
          download: null,
          detail: `MiniMax-H3（${doneLabel}）部署完成！`,
        });
        pushLog(`[deploy] MiniMax-H3（${doneLabel}）模型部署完成`);
      } else if (ev.type === "stage" && ev.jobId) {
        activeJobId = ev.jobId;
        const stageText =
          {
            preparing: "编码提示词与参考图",
            sampling: "采样生成视频与原生音频",
            decoding: "解码视频画面",
            encoding: "解码音频并封装 MP4",
          }[ev.stage] || ev.stage;
        const stagePct =
          { preparing: 15, sampling: 25, decoding: 82, encoding: 92 }[
            ev.stage
          ] || 50;
        setProgress({
          phase: "running",
          percent: stagePct,
          detail: `视频推理中（${progress.batchIndex || 1}/${progress.batchTotal || 1}）：${stageText}…`,
        });
        updateJob(ev.jobId, { status: "running", stage: ev.stage });
      } else if (ev.type === "step" && ev.jobId) {
        activeJobId = ev.jobId;
        const stepPct = Math.round(
          25 + (Number(ev.step || 0) / Math.max(1, Number(ev.total || 8))) * 55,
        );
        setProgress({
          phase: "running",
          percent: stepPct,
          detail: `正在采样第 ${ev.step} / ${ev.total} 步…`,
        });
        updateJob(ev.jobId, {
          status: "running",
          stage: "sampling",
          sampleStep: ev.step,
          sampleTotal: ev.total,
        });
      }
    } catch {
      /* ignore malformed lines */
    }
  }

  function buildDetachedLauncher(taskTag, workerArgs, startLine) {
    const pyArgs = JSON.stringify([
      "/content/colab_h3_worker.py",
      ...workerArgs,
    ]);
    return (
      [
        "import os, subprocess, sys, time",
        `tag = ${JSON.stringify(taskTag)}`,
        `start_line = ${Number(startLine) || 0}`,
        `cmd = [sys.executable, "-u"] + ${pyArgs}`,
        'log_p = f"/content/.h3_{tag}.log"',
        'rc_p = f"/content/.h3_{tag}.rc"',
        'pid_p = f"/content/.h3_{tag}.pid"',
        'wrap_p = f"/content/.h3_{tag}_wrap.py"',
        "def pid_alive(p):",
        "    try:",
        "        pid_i = int(p)",
        "        os.kill(pid_i, 0)",
        '        stat_p = f"/proc/{pid_i}/stat"',
        "        if os.path.exists(stat_p):",
        '            if ") Z " in open(stat_p, "r", errors="ignore").read():',
        "                return False",
        "        return True",
        "    except Exception:",
        "        return False",
        "running = False",
        "if os.path.exists(pid_p):",
        "    try:",
        "        running = pid_alive(open(pid_p).read().strip())",
        "    except Exception:",
        "        running = False",
        "if not os.path.exists(rc_p) and not running:",
        '    open(log_p, "a", encoding="utf-8").close()',
        "    wrap_code = (",
        '        "import os, subprocess, sys\\n"',
        '        f"cmd = {cmd!r}\\n"',
        '        f"with open({log_p!r}, \'ab\', buffering=0) as lf:\\n"',
        '        "    env = os.environ.copy()\\n"',
        '        "    env[\'PYTHONUNBUFFERED\'] = \'1\'\\n"',
        '        "    rc = subprocess.call(cmd, stdout=lf, stderr=subprocess.STDOUT, env=env)\\n"',
        '        f"with open({rc_p!r} + \'.tmp\', \'w\') as rf:\\n"',
        '        "    rf.write(str(rc))\\n"',
        '        f"os.replace({rc_p!r} + \'.tmp\', {rc_p!r})\\n"',
        "    )",
        '    with open(wrap_p, "w", encoding="utf-8") as wf:',
        "        wf.write(wrap_code)",
        "    p = subprocess.Popen(",
        "        [sys.executable, '-u', wrap_p],",
        "        stdin=subprocess.DEVNULL,",
        "        stdout=subprocess.DEVNULL,",
        "        stderr=subprocess.DEVNULL,",
        "        start_new_session=True,",
        "    )",
        '    with open(pid_p, "w") as pf:',
        "        pf.write(str(p.pid))",
        'print("@@H3_ATTACH_START", flush=True)',
        "line_no = 0",
        "last_ping = time.monotonic()",
        'with open(log_p, "r", encoding="utf-8", errors="replace") as f:',
        "    while True:",
        "        pos = f.tell()",
        "        line = f.readline()",
        "        if line:",
        '            if not line.endswith("\\n") and not os.path.exists(rc_p):',
        "                f.seek(pos)",
        "                time.sleep(0.2)",
        "                continue",
        "            if line_no >= start_line:",
        '                print(line.rstrip("\\r\\n"), flush=True)',
        "                last_ping = time.monotonic()",
        "            line_no += 1",
        "            continue",
        "        if os.path.exists(rc_p):",
        '            rc = int(open(rc_p).read().strip() or "1")',
        "            for fp in (pid_p, wrap_p, rc_p, log_p):",
        "                try:",
        "                    os.remove(fp)",
        "                except OSError:",
        "                    pass",
        "            if rc != 0:",
        '                raise RuntimeError(f"worker exited with code {rc}")',
        "            break",
        "        if time.monotonic() - last_ping >= 12.0:",
        '            print(f"@@H3_PING {line_no}", flush=True)',
        "            last_ping = time.monotonic()",
        "        time.sleep(0.25)",
      ].join("\n") + "\n"
    );
  }

  async function runDetachedRemoteWorker(
    sName,
    taskTag,
    workerArgs,
    { onLine, maxAttachAttempts = 6 } = {},
  ) {
    const exe = resolvedExe();
    let resumeLine = 0;
    let lastErr;
    for (let att = 1; att <= maxAttachAttempts; att++) {
      const launcher = path.join(
        os.tmpdir(),
        `qwen-colab-${taskTag}-${att}.py`,
      );
      await fs.promises.writeFile(
        launcher,
        buildDetachedLauncher(taskTag, workerArgs, resumeLine),
        "utf8",
      );
      let attached = false;
      const wrappedOnLine = (line) => {
        const trimmed = String(line || "").trim();
        if (trimmed === "@@H3_ATTACH_START") {
          attached = true;
          return;
        }
        const pingMatch = /^@@H3_PING (\d+)/.exec(trimmed);
        if (pingMatch) {
          resumeLine = Math.max(resumeLine, Number(pingMatch[1]));
          return;
        }
        if (attached) resumeLine += 1;
        if (onLine) onLine(line);
      };
      try {
        const res = await execRunner(
          exe,
          ["exec", "-s", sName, "--timeout", "0", "-f", launcher],
          {
            timeoutMs: 0,
            onLine: wrappedOnLine,
            onChild: (child) => {
              activeChild = child;
            },
          },
        );
        activeChild = null;
        if (res.code === 0) return res;
        const combined = `${res.stderr || ""}\n${res.stdout || ""}`;
        const isWorkerFailure = /worker exited with code \d+/i.test(combined);
        const msg = combined.trim().slice(-400);
        const err = new Error(msg || `colab exec 退出码 ${res.code}`);
        if (isWorkerFailure || releaseRequested || closed) throw err;
        lastErr = err;
      } catch (err) {
        activeChild = null;
        if (
          releaseRequested ||
          closed ||
          /worker exited with code \d+/i.test(err.message || "")
        ) {
          throw err;
        }
        lastErr = err;
      } finally {
        await fs.promises.unlink(launcher).catch(() => {});
      }
      if (att < maxAttachAttempts) {
        pushLog(
          `[colab] 云端连接瞬断，3 秒后无损重连并续接进度（第 ${att + 1}/${maxAttachAttempts} 次，已读 ${resumeLine} 行）…`,
        );
        await new Promise((r) => setTimeout(r, 3000));
      }
    }
    throw lastErr || new Error("Colab 远端任务重连失败");
  }

  async function runColabRetry(args, { retries = 3, timeoutMs = 0, onLine } = {}) {
    const exe = resolvedExe();
    let lastErr;
    for (let att = 1; att <= retries; att++) {
      try {
        const res = await execRunner(exe, args, {
          timeoutMs,
          onLine,
          onChild: (child) => {
            activeChild = child;
          },
        });
        activeChild = null;
        if (res.code === 0) return res;
        const msg = (res.stderr || res.stdout || "").trim().slice(-400);
        throw new Error(msg || `colab ${args[0]} 退出码 ${res.code}`);
      } catch (err) {
        activeChild = null;
        lastErr = err;
        if (releaseRequested || closed) throw err;
        if (att < retries) {
          pushLog(`[retry ${att}/${retries}] ${args[0]} 失败，稍后重试…`);
          await new Promise((r) => setTimeout(r, 2500 * att));
        }
      }
    }
    throw lastErr;
  }

  async function probeRemoteState(sName) {
    const exe = resolvedExe();
    const probeFile = path.join(
      os.tmpdir(),
      `qwen-colab-probe-${crypto.randomUUID().slice(0, 8)}.py`,
    );
    const py = [
      "import json, os, subprocess",
      "gpu, vram = '', None",
      "try:",
      '    out = subprocess.check_output(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], text=True, timeout=6).strip().splitlines()',
      "    if out:",
      '        parts = [p.strip() for p in out[0].split(",")]',
      "        gpu = parts[0]",
      "        if len(parts) > 1:",
      "            vram = round(float(parts[1]) * 1048576 / 1e9, 2)",
      "except Exception:",
      "    pass",
      'worker_p = "/content/colab_h3_worker.py"',
      'worker_ok = os.path.exists(worker_p) and ("minimax_h3_video_vae_fp16.safetensors" in open(worker_p, "r", errors="ignore").read())',
      "base_vaes = [",
      '    "/content/ComfyUI/models/vae/minimax_h3_video_vae_fp16.safetensors",',
      '    "/content/ComfyUI/models/vae/minimax_h3_audio_vae_fp32.safetensors",',
      "]",
      "quant_ok = all(os.path.exists(f) for f in base_vaes + [",
      '    "/content/ComfyUI/models/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",',
      '    "/content/ComfyUI/models/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",',
      "])",
      "bf16_ok = all(os.path.exists(f) for f in base_vaes + [",
      '    "/content/ComfyUI/models/text_encoders/qwen3vl_32b_minimax_h3_bf16.safetensors",',
      '    "/content/ComfyUI/models/diffusion_models/minimax_h3_fl2va_bf16.safetensors",',
      "])",
      'print("@@H3_PROBE " + json.dumps({"gpuName": gpu, "vramGb": vram, "deployed": bool(worker_ok and (quant_ok or bf16_ok)), "workerOk": worker_ok, "bf16Ready": bf16_ok}))',
    ].join("\n") + "\n";
    let result = { gpuName: "", vramGb: null, deployed: false };
    try {
      await fs.promises.writeFile(probeFile, py, "utf8");
      const res = await execRunner(
        exe,
        ["exec", "-s", sName, "--timeout", "25", "-f", probeFile],
        {
          timeoutMs: 30000,
          onLine: (ln) => {
            const idx = ln.indexOf("@@H3_PROBE ");
            if (idx >= 0) {
              try {
                result = { ...result, ...JSON.parse(ln.slice(idx + 11)) };
              } catch {
                /* ignore */
              }
            }
          },
        },
      ).catch(() => ({ code: 1, stdout: "", stderr: "" }));
      const combined = `${res.stdout || ""}\n${res.stderr || ""}`;
      for (const ln of combined.split(/\r?\n/)) {
        const idx = ln.indexOf("@@H3_PROBE ");
        if (idx >= 0) {
          try {
            result = { ...result, ...JSON.parse(ln.slice(idx + 11)) };
          } catch {
            /* ignore */
          }
        }
      }
    } finally {
      await fs.promises.unlink(probeFile).catch(() => {});
    }
    return result;
  }

  async function runAllocateTask() {
    const exe = resolvedExe();
    const sName = settings.sessionName;
    const maxRounds = settings.maxAllocRounds || DEFAULT_MAX_ROUNDS;
    try {
      const statusRes = await execRunner(exe, ["status", "-s", sName], {
        timeoutMs: 20000,
      }).catch(() => ({ code: 1, stdout: "", stderr: "" }));
      const outTxt = `${statusRes.stdout || ""}\n${statusRes.stderr || ""}`;
      let allocated =
        statusRes.code === 0 &&
        !/not found/i.test(outTxt) &&
        outTxt.includes(sName);
      let reused = allocated;

      if (!allocated) {
        const cascade = settings.gpuCascade?.length
          ? settings.gpuCascade
          : DEFAULT_GPU_CASCADE;
        const totalSlots = maxRounds * cascade.length;
        for (let round = 1; round <= maxRounds && !allocated; round++) {
          allocation.round = round;
          for (const gpuKey of cascade) {
            if (releaseRequested || closed) {
              throw new Error("已取消申请 Colab 服务器");
            }
            const spec = GPU_ARGS[gpuKey];
            if (!spec) continue;
            allocation.currentGpu = spec.label;
            const attemptRec = {
              round,
              gpuKey,
              label: spec.label,
              status: "trying",
              subTry: 1,
              reason: "",
              startedAt: Date.now(),
              finishedAt: null,
            };
            allocation.attempts.push(attemptRec);
            setProgress({
              phase: "allocating",
              percent: Math.min(
                92,
                Math.round(
                  8 +
                    (allocation.attempts.length / Math.max(1, totalSlots)) * 84,
                ),
              ),
              detail: `第 ${round}/${maxRounds} 轮申请：正在申请 ${spec.label}（冷启动需 30-90 秒）…`,
            });
            pushLog(
              `[server] 第 ${round}/${maxRounds} 轮：正在申请高显存 GPU ${spec.label}（同实例最多等待 4 次 30s 冷启动）…`,
            );
            const r = await execRunner(exe, ["new", "-s", sName, ...spec.args], {
              timeoutMs: 210000,
              onLine: (ln) => {
                const t = ln.trim();
                if (!t) return;
                if (/Assignment request failed;\s*retrying in/i.test(t)) {
                  attemptRec.subTry = Math.min(4, (attemptRec.subTry || 1) + 1);
                  setProgress({
                    phase: "allocating",
                    detail: `第 ${round}/${maxRounds} 轮：${spec.label} 正在冷启动开机（同实例续连 ${attemptRec.subTry}/4）…`,
                  });
                  pushLog(
                    `[server] ${spec.label} 冷启动中（30s 网关续连，同实例第 ${attemptRec.subTry}/4 次等待）…`,
                  );
                  return;
                }
                if (
                  !/^[│┌└├]/.test(t) &&
                  /Creating session|Session READY|Service Unavailable|TooMany|ColabRequestError/i.test(
                    t,
                  )
                ) {
                  pushLog(`[server] ${t}`);
                }
              },
              onChild: (child) => {
                activeChild = child;
              },
            }).catch((err) => ({ code: 1, stdout: "", stderr: err.message }));
            activeChild = null;
            attemptRec.finishedAt = Date.now();
            if (releaseRequested || closed) {
              throw new Error("已取消申请 Colab 服务器");
            }
            if (r.code === 0) {
              allocated = true;
              attemptRec.status = "allocated";
              attemptRec.reason = "已抢到";
              allocation.allocated = true;
              allocation.active = false;
              allocation.allocatedGpu = spec.label;
              gpuName = spec.label;
              pushLog(`[server] 成功申请到 ${spec.label}（会话 ${sName}）`);
              break;
            }
            const errTxt = `${r.stderr || ""}\n${r.stdout || ""}`;
            const shortReason = /Service Unavailable/i.test(errTxt)
              ? "资源池暂满 (503)"
              : /TooManyAssignments/i.test(errTxt)
                ? "账号活跃会话已达上限"
                : /超时|ETIMEDOUT/i.test(errTxt)
                  ? "冷启动响应超时"
                  : "当前不可用";
            attemptRec.status = "unavailable";
            attemptRec.reason = shortReason;
            setProgress({
              phase: "allocating",
              detail: `${spec.label} 暂未抢到（${shortReason}），切换下一档位…`,
            });
            pushLog(`[server] ${spec.label} 未抢到：${shortReason}`);
          }
          if (!allocated && round < maxRounds && !releaseRequested && !closed) {
            setProgress({
              phase: "allocating",
              detail: `第 ${round}/${maxRounds} 轮暂未抢到，8 秒后自动发起第 ${round + 1}/${maxRounds} 轮…`,
            });
            await new Promise((r) => setTimeout(r, 8000));
          }
        }
      } else {
        const hwMatch = /Hardware:\s*([^\|\r\n]+)/i.exec(outTxt);
        if (hwMatch) gpuName = hwMatch[1].trim();
        allocation.allocated = true;
        allocation.active = false;
        allocation.allocatedGpu = gpuName || `复用会话 ${sName}`;
        pushLog(`[server] 检测到已有活跃云端会话 ${sName}，直接复用`);
      }

      if (!allocated) {
        allocation.active = false;
        allocation.allocated = false;
        sessionState = "idle";
        lastError =
          "Colab 高显存 GPU（A100 / G4 / H100）当前资源池均满载（503），请稍后再点击「申请服务器」重试";
        setProgress({
          phase: "idle",
          percent: 0,
          detail: lastError,
        });
        pushLog(`[server] ${lastError}`);
        return;
      }

      bootstrapped = false;
      if (reused && execRunner === defaultExecRunner) {
        setProgress({
          phase: "allocating",
          percent: 96,
          detail: "正在检查云端显卡与模型部署状态…",
        });
        const probed = await probeRemoteState(sName);
        if (probed.gpuName) gpuName = probed.gpuName;
        if (probed.vramGb) vramGb = probed.vramGb;
        if (probed.gpuName) {
          allocation.allocatedGpu = `${probed.gpuName}${probed.vramGb ? ` (${probed.vramGb} GB)` : ""}`;
        }
        bootstrapped = !!probed.deployed;
      }

      lastError = "";
      scheduleIdleRelease(bootstrapped ? "ready" : "server_ready");
    } catch (err) {
      if (!releaseRequested && !closed) {
        lastError = err.message || "申请 Colab 服务器失败";
        pushLog(`[error] ${lastError}`);
        allocation.active = false;
        sessionState = "idle";
        setProgress({ phase: "idle", percent: 0, detail: lastError });
      }
    } finally {
      allocating = false;
    }
  }

  function allocateServer() {
    if (closed) throw new Error("服务正在关闭");
    if (sessionState === "stopping") {
      const err = new Error("服务器正在关闭中，请稍候再申请");
      err.status = 409;
      throw err;
    }
    if (allocating || sessionState === "allocating") {
      return { started: false, status: getStatus() };
    }
    if (["server_ready", "deploying", "ready", "running"].includes(sessionState)) {
      return { started: false, alreadyAllocated: true, status: getStatus() };
    }
    clearIdleTimer();
    releaseRequested = false;
    lastError = "";
    allocating = true;
    sessionState = "allocating";
    const maxRounds = settings.maxAllocRounds || DEFAULT_MAX_ROUNDS;
    allocation = {
      active: true,
      allocated: false,
      round: 1,
      maxRounds,
      currentGpu: "",
      allocatedGpu: "",
      startedAt: Date.now(),
      attempts: [],
    };
    setProgress({
      phase: "allocating",
      percent: 5,
      detail: "正在检查已有会话并向 Colab 申请高显存服务器…",
      download: null,
    });
    void runAllocateTask();
    return { started: true, status: getStatus() };
  }

  async function runDeployTask() {
    const sName = settings.sessionName;
    const includeRef2va = settings.deployPreset === "full";
    const qualityMode = Object.hasOwn(QUALITY_MODES, settings.qualityMode)
      ? settings.qualityMode
      : DEFAULT_QUALITY_MODE;
    const qLabel = QUALITY_MODES[qualityMode].label;
    const bootArgs = ["bootstrap", "--quality", qualityMode];
    if (includeRef2va) bootArgs.push("--include-ref2va");
    try {
      pushLog(
        `[deploy] 开始上传高清推理脚本并部署 MiniMax-H3（${qLabel} · ${includeRef2va ? "含多图参考 Ref2VA" : "首帧 + 文生基础套"}）…`,
      );
      await runColabRetry(
        ["upload", "-s", sName, workerScriptPath, "/content/colab_h3_worker.py"],
        { retries: 4, timeoutMs: 60000 },
      );
      await runDetachedRemoteWorker(
        sName,
        `boot_${crypto.randomUUID().slice(0, 8)}`,
        bootArgs,
        { onLine: handleWorkerLine, maxAttachAttempts: 6 },
      );
      bootstrapped = true;
      lastError = "";
      scheduleIdleRelease("ready");
    } catch (err) {
      if (!releaseRequested && !closed) {
        lastError = err.message || "部署模型失败";
        pushLog(`[error] 部署模型失败：${lastError}`);
        // Keep the allocated server alive on 15-min countdown so user can retry deploy directly
        scheduleIdleRelease(bootstrapped ? "ready" : "server_ready");
        setProgress({
          phase: bootstrapped ? "ready" : "server_ready",
          percent: 0,
          detail: `部署失败：${lastError}`,
        });
      }
    } finally {
      deploying = false;
    }
  }

  function deployModel() {
    if (closed) throw new Error("服务正在关闭");
    if (sessionState === "idle") {
      const err = new Error("请先点击「申请服务器」，拿到云端 GPU 后再部署模型");
      err.status = 400;
      throw err;
    }
    if (sessionState === "allocating" || allocating) {
      const err = new Error("正在申请服务器，请等待申请完成后再部署模型");
      err.status = 409;
      throw err;
    }
    if (sessionState === "deploying" || deploying) {
      return { started: false, status: getStatus() };
    }
    if (sessionState === "running" || pumping) {
      const err = new Error("当前正在生成视频，模型已部署就绪");
      err.status = 409;
      throw err;
    }
    if (sessionState === "stopping") {
      const err = new Error("服务器正在关闭中");
      err.status = 409;
      throw err;
    }
    clearIdleTimer();
    releaseRequested = false;
    lastError = "";
    deploying = true;
    sessionState = "deploying";
    setProgress({
      phase: "deploying",
      percent: 5,
      download: null,
      detail: `正在向 ${allocation.allocatedGpu || gpuName || "云端 GPU"} 上传脚本并部署量化模型…`,
    });
    void runDeployTask();
    return { started: true, status: getStatus() };
  }

  function assertReadyForGeneration() {
    if (bootstrapped && ["ready", "running"].includes(sessionState)) return;
    const messages = {
      idle: "云端服务器未启动，请先前往「云端算力」点击「申请服务器」并「部署模型」",
      allocating: "云端服务器正在申请中，请等待申请完成并部署模型后再生成视频",
      server_ready: "云端服务器已就绪但尚未部署模型，请先前往「云端算力」点击「部署模型」",
      deploying: "量化模型正在部署中，请等待部署完成后再生成视频",
      stopping: "云端服务器正在关闭中，请稍后重新申请",
    };
    const err = new Error(
      messages[sessionState] ||
        "云端视频服务尚未就绪，请先前往「云端算力」申请服务器并部署模型",
    );
    err.status = 409;
    err.code = "COLAB_NOT_READY";
    err.colabState = sessionState;
    throw err;
  }

  async function processWave(waveJobs) {
    const sName = settings.sessionName;
    const waveId = crypto.randomUUID().slice(0, 8);
    const entries = [];
    const jobSpecs = [];

    const qualityMode = Object.hasOwn(QUALITY_MODES, settings.qualityMode)
      ? settings.qualityMode
      : DEFAULT_QUALITY_MODE;
    const defaultSteps = QUALITY_MODES[qualityMode].steps;

    for (const job of waveJobs) {
      const current = storage.get(job.id);
      if (!current || current.status === "cancelled") continue;
      const images = [];
      const jobInputDir = path.join(inputsDir, job.id);
      if (Array.isArray(current.colabInputFiles)) {
        for (const fname of current.colabInputFiles) {
          const full = path.join(jobInputDir, fname);
          if (fs.existsSync(full)) {
            const rel = `inputs/${job.id}/${fname}`;
            entries.push({ name: rel, data: await fs.promises.readFile(full) });
            images.push(rel);
          }
        }
      }
      const isSingleFirstFrame =
        current.references?.length === 1 &&
        current.references[0]?.role === "first_frame";
      const mode = isSingleFirstFrame
        ? "fl2va"
        : current.references?.length
          ? "ref2va"
          : images.length
            ? "fl2va"
            : "t2va";
      jobSpecs.push({
        id: current.id,
        mode,
        prompt: current.colabPrompt || current.prompt,
        renderWidth: current.dimensions?.width || 864,
        renderHeight: current.dimensions?.height || 480,
        finalWidth: current.dimensions?.finalWidth || 854,
        finalHeight: current.dimensions?.finalHeight || 480,
        frames: current.frames || 141,
        seed: current.seed ?? 42,
        steps: defaultSteps,
        images,
      });
    }

    if (!jobSpecs.length) return;

    entries.unshift({
      name: "batch_spec.json",
      data: Buffer.from(
        JSON.stringify({ qualityMode, jobs: jobSpecs }, null, 2),
        "utf8",
      ),
    });
    const zipBuf = buildStoreZip(entries);
    const localZip = path.join(os.tmpdir(), `qwen-batch-${waveId}.zip`);
    const remoteZip = `/content/batch_${waveId}.zip`;
    await fs.promises.writeFile(localZip, zipBuf);

    const decodedMap = new Map();
    const onRunLine = (line) => {
      handleWorkerLine(line);
      const idx = line.indexOf("@@H3_EVENT ");
      if (idx >= 0) {
        try {
          const ev = JSON.parse(line.slice(idx + 11));
          if (ev.type === "decoded" && ev.jobId && ev.remotePath) {
            decodedMap.set(ev.jobId, ev.remotePath);
          }
        } catch {
          /* ignore */
        }
      }
    };

    try {
      sessionState = "running";
      setProgress({
        phase: "running",
        percent: 5,
        download: null,
        batchIndex: 1,
        batchTotal: jobSpecs.length,
        detail: `正在上传本批 ${jobSpecs.length} 条视频素材包 (${(zipBuf.length / 1e6).toFixed(2)} MB)…`,
      });
      pushLog(
        `[batch:${waveId}] 上传批次包（${jobSpecs.length} 条视频，${(zipBuf.length / 1e6).toFixed(2)} MB）…`,
      );
      await runColabRetry(["upload", "-s", sName, localZip, remoteZip], {
        retries: 4,
        timeoutMs: 120000,
      });
      setProgress({
        phase: "running",
        percent: 10,
        detail: `素材包已就绪，开始云端视频推理（共 ${jobSpecs.length} 条）…`,
      });
      pushLog(`[batch:${waveId}] 开始批量推理（共 ${jobSpecs.length} 条）…`);
      await runDetachedRemoteWorker(
        sName,
        `run_${waveId}`,
        ["run", remoteZip],
        { onLine: onRunLine, maxAttachAttempts: 8 },
      );

      for (let i = 0; i < jobSpecs.length; i++) {
        const spec = jobSpecs[i];
        const latest = storage.get(spec.id);
        if (!latest || latest.status === "cancelled") continue;
        const remotePath =
          decodedMap.get(spec.id) || `/content/out_${spec.id}.mp4`;
        const localMp4 = path.join(videosDir, `${spec.id}.mp4`);
        updateJob(spec.id, { status: "running", stage: "downloading" });
        setProgress({
          phase: "downloading",
          percent: Math.round(((i + 0.5) / jobSpecs.length) * 100),
          batchIndex: i + 1,
          batchTotal: jobSpecs.length,
          detail: `正在下载第 ${i + 1}/${jobSpecs.length} 条成片回本地…`,
        });
        pushLog(
          `[download] 正在回传视频 ${i + 1}/${jobSpecs.length} (${spec.id.slice(0, 8)})…`,
        );
        await runColabRetry(["download", "-s", sName, remotePath, localMp4], {
          retries: 4,
          timeoutMs: 180000,
        });
        await execRunner(resolvedExe(), ["rm", "-s", sName, remotePath], {
          timeoutMs: 15000,
        }).catch(() => {});
        const finalCheck = storage.get(spec.id);
        if (finalCheck?.status === "cancelled") {
          await fs.promises.unlink(localMp4).catch(() => {});
          continue;
        }
        storage.put(spec.id, {
          ...finalCheck,
          status: "completed",
          stage: "completed",
          error: undefined,
          localVideoPath: localMp4,
          videoUrl: `/api/videos/media/${spec.id}`,
          downloadUrl: `/api/videos/media/${spec.id}?download=1`,
          completedAt: Date.now(),
        });
        await fs.promises
          .rm(path.join(inputsDir, spec.id), { recursive: true, force: true })
          .catch(() => {});
        pushLog(`[done] 视频 ${spec.id.slice(0, 8)} 已永久保存到本地`);
      }
    } finally {
      activeJobId = null;
      await fs.promises.unlink(localZip).catch(() => {});
    }
  }

  async function pumpLoop() {
    if (pumping || closed || !bootstrapped) return;
    pumping = true;
    releaseRequested = false;
    lastError = "";
    clearIdleTimer();
    try {
      while (!releaseRequested && !closed) {
        const waveJobs = listColabJobs()
          .filter((j) => j.status === "queued" && j.stage !== "staged")
          .sort((a, b) => a.createdAt - b.createdAt);
        if (!waveJobs.length) break;
        try {
          await processWave(waveJobs);
        } catch (err) {
          lastError = err.message || "云端视频推理失败";
          pushLog(`[error] ${lastError}`);
          for (const j of waveJobs) {
            const latest = storage.get(j.id);
            if (latest && ["queued", "running"].includes(latest.status)) {
              storage.put(j.id, {
                ...latest,
                status: "failed",
                error: lastError,
              });
            }
          }
          break;
        }
      }
    } finally {
      pumping = false;
    }

    if (releaseRequested || closed) {
      await releaseNow();
    } else if (bootstrapped && sessionState !== "idle" && sessionState !== "stopping") {
      const more = listColabJobs().some(
        (j) => j.status === "queued" && j.stage !== "staged",
      );
      if (more) {
        void pumpLoop();
      } else {
        scheduleIdleRelease("ready");
      }
    }
  }

  async function releaseNow() {
    clearIdleTimer();
    releaseRequested = true;
    if (activeChild) {
      killProcessTree(activeChild);
      activeChild = null;
    }
    const prevState = sessionState;
    if (prevState === "idle") {
      releaseRequested = false;
      return getStatus();
    }
    sessionState = "stopping";
    setProgress({
      phase: "stopping",
      percent: 0,
      download: null,
      detail: `正在关闭并释放云端服务器 ${settings.sessionName}…`,
    });
    pushLog(`[server] 正在关闭云端服务器 ${settings.sessionName}…`);
    try {
      await execRunner(resolvedExe(), ["stop", "-s", settings.sessionName], {
        timeoutMs: 30000,
      }).catch(() => {});
    } finally {
      sessionState = "idle";
      bootstrapped = false;
      allocating = false;
      deploying = false;
      gpuName = "";
      vramGb = null;
      activeJobId = null;
      releaseRequested = false;
      accountCache = null;
      resetTelemetry();
      pushLog("[server] 云端服务器已关闭释放（0.00/hr）");
      for (const j of listColabJobs()) {
        if (
          j.status === "running" ||
          (j.status === "queued" && j.stage !== "staged")
        ) {
          storage.put(j.id, {
            ...j,
            status: "cancelled",
            error: "云端服务器已关闭，任务已停止",
          });
        }
      }
    }
    return getStatus();
  }

  async function enqueueJob({
    job,
    promptText,
    imageBuffers = [],
    deferPump = false,
  }) {
    assertReadyForGeneration();
    const jobInputDir = path.join(inputsDir, job.id);
    const inputFiles = [];
    if (imageBuffers.length) {
      await fs.promises.mkdir(jobInputDir, { recursive: true });
      for (let i = 0; i < imageBuffers.length; i++) {
        const fname = `ref_${i}.png`;
        await fs.promises.writeFile(
          path.join(jobInputDir, fname),
          imageBuffers[i],
        );
        inputFiles.push(fname);
      }
    }
    const stored = {
      ...job,
      provider: "colab",
      model: job.model || "MiniMax H3 · Colab 高清 FP16",
      status: "queued",
      stage: "batch_queued",
      startedAt: Date.now(),
      colabPrompt: promptText,
      colabInputFiles: inputFiles,
    };
    storage.put(stored.id, stored);
    if (!deferPump) {
      clearIdleTimer();
      void pumpLoop();
    }
    return stored;
  }

  function startBatch(jobIds) {
    assertReadyForGeneration();
    const filterSet =
      Array.isArray(jobIds) && jobIds.length ? new Set(jobIds) : null;
    const targets = listColabJobs().filter(
      (j) =>
        j.status === "queued" &&
        (!filterSet || filterSet.has(j.id)),
    );
    if (!targets.length) {
      throw new Error("当前没有待运行的 Colab 视频任务");
    }
    const now = Date.now();
    for (const j of targets) {
      storage.put(j.id, {
        ...j,
        stage: "batch_queued",
        startedAt: j.startedAt || now,
        error: undefined,
      });
    }
    clearIdleTimer();
    void pumpLoop();
    return {
      startedCount: targets.length,
      status: getStatus(),
    };
  }

  function cancelJob(id) {
    const job = storage.get(id);
    if (!job || job.provider !== "colab") return null;
    if (!["queued", "running"].includes(job.status)) return job;
    const cancelled = { ...job, status: "cancelled", error: "任务已取消" };
    storage.put(id, cancelled);
    void fs.promises
      .rm(path.join(inputsDir, id), { recursive: true, force: true })
      .catch(() => {});
    return cancelled;
  }

  function localVideoPathFor(job) {
    if (!job?.localVideoPath || typeof job.localVideoPath !== "string")
      return null;
    const resolved = path.resolve(job.localVideoPath);
    const base = path.resolve(videosDir) + path.sep;
    if (!resolved.startsWith(base)) return null;
    return fs.existsSync(resolved) ? resolved : null;
  }

  if (app) {
    app.get("/api/videos/colab/settings", async (_req, res) => {
      try {
        res.json(await publicSettings(false));
      } catch (error) {
        res.status(500).json({ error: error.message });
      }
    });
    app.put("/api/videos/colab/settings", async (req, res) => {
      try {
        res.json(await saveSettings(req.body || {}));
      } catch (error) {
        res.status(400).json({ error: error.message });
      }
    });
    app.post("/api/videos/colab/check", async (_req, res) => {
      try {
        const info = await publicSettings(true);
        let sessionsText = "";
        if (info.cli.cliFound) {
          const s = await execRunner(resolvedExe(), ["sessions"], {
            timeoutMs: 15000,
          }).catch(() => ({ stdout: "", stderr: "" }));
          sessionsText = (s.stdout || s.stderr || "").trim();
        }
        res.json({ ...info, sessionsText });
      } catch (error) {
        res.status(500).json({ error: error.message });
      }
    });
    app.get("/api/videos/colab/status", (_req, res) => {
      res.json(getStatus());
    });
    app.get("/api/videos/colab/account", async (req, res) => {
      try {
        const force = req.query.force === "1" || req.query.force === "true";
        res.json(await getAccountSummary(force));
      } catch (error) {
        res.status(500).json({ error: error.message });
      }
    });
    app.post("/api/videos/colab/sessions/stop", async (req, res) => {
      try {
        const target = String(req.body?.sessionName || "").trim();
        if (!target || !/^[a-zA-Z0-9_.-]{1,60}$/.test(target)) {
          return res.status(400).json({ error: "无效的会话名称" });
        }
        if (target === settings.sessionName) {
          const st = await releaseNow();
          accountCache = null;
          return res.json({ stopped: target, status: st });
        }
        await execRunner(resolvedExe(), ["stop", "-s", target], {
          timeoutMs: 30000,
        });
        accountCache = null;
        pushLog(`[server] 已手动关闭云端会话 ${target}`);
        res.json({ stopped: target, status: getStatus() });
      } catch (error) {
        res.status(500).json({ error: error.message });
      }
    });
    app.post("/api/videos/colab/allocate", (_req, res) => {
      try {
        const result = allocateServer();
        res.status(result.started ? 202 : 200).json(result);
      } catch (error) {
        res.status(error.status || 400).json({ error: error.message });
      }
    });
    app.post("/api/videos/colab/deploy", (_req, res) => {
      try {
        const result = deployModel();
        res.status(result.started ? 202 : 200).json(result);
      } catch (error) {
        res.status(error.status || 400).json({ error: error.message });
      }
    });
    app.post("/api/videos/colab/start", (req, res) => {
      try {
        res.status(202).json(startBatch(req.body?.jobIds));
      } catch (error) {
        res.status(error.status || 400).json({
          error: error.message,
          ...(error.code ? { code: error.code } : {}),
        });
      }
    });
    app.post("/api/videos/colab/release", async (_req, res) => {
      try {
        res.json(await releaseNow());
      } catch (error) {
        res.status(500).json({ error: error.message });
      }
    });
  }

  async function adoptExistingSessionIfAny() {
    if (closed || sessionState !== "idle" || pumping || allocating || deploying)
      return;
    try {
      const exe = resolvedExe();
      const sName = settings.sessionName;
      const statusRes = await execRunner(exe, ["status", "-s", sName], {
        timeoutMs: 15000,
      }).catch(() => ({ code: 1, stdout: "", stderr: "" }));
      const outTxt = `${statusRes.stdout || ""}\n${statusRes.stderr || ""}`;
      const alive =
        statusRes.code === 0 &&
        !/not found/i.test(outTxt) &&
        outTxt.includes(sName);
      if (!alive || closed || sessionState !== "idle" || pumping || allocating)
        return;
      const hwMatch = /Hardware:\s*([^\|\r\n]+)/i.exec(outTxt);
      if (hwMatch) gpuName = hwMatch[1].trim();
      const probed = await probeRemoteState(sName);
      if (closed || sessionState !== "idle" || pumping || allocating) return;
      if (probed.gpuName) gpuName = probed.gpuName;
      if (probed.vramGb) vramGb = probed.vramGb;
      bootstrapped = !!probed.deployed;
      allocation.allocated = true;
      allocation.active = false;
      allocation.allocatedGpu = gpuName
        ? `${gpuName}${vramGb ? ` (${vramGb} GB)` : ""}`
        : `复用会话 ${sName}`;
      pushLog(
        `[server] 检测到已有活跃云端服务器 ${sName}（${allocation.allocatedGpu}，${bootstrapped ? "模型已部署" : "待部署模型"}），已接管 ${settings.idleReleaseMinutes} 分钟空闲自动关闭倒计时`,
      );
      scheduleIdleRelease(bootstrapped ? "ready" : "server_ready");
    } catch {
      /* ignore */
    }
  }

  if (execRunner === defaultExecRunner) {
    setTimeout(() => {
      void adoptExistingSessionIfAny();
    }, 500).unref?.();
  }

  return {
    getProvider: () => settings.provider,
    getStatus,
    publicSettings,
    saveSettings,
    checkCli,
    allocateServer,
    deployModel,
    assertReadyForGeneration,
    enqueueJob,
    startBatch,
    cancelJob,
    releaseNow,
    localVideoPathFor,
    videosDir,
    close: () => {
      closed = true;
      clearIdleTimer();
      if (sessionState !== "idle") {
        void releaseNow();
      }
    },
  };
}

module.exports = {
  createColabVideo,
  buildStoreZip,
  discoverColabExe,
  DEFAULT_GPU_CASCADE,
  DEFAULT_IDLE_RELEASE_MINUTES,
  DEFAULT_QUALITY_MODE,
};
