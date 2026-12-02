<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount } from "vue";
import { request, jsonOptions } from "../domain";
import AppIcon from "./AppIcon.vue";
import CardMicroArt from "./CardMicroArt.vue";
import { spotlightMove, spotlightLeave } from "../composables/useSpotlight";

const props = defineProps({ store: Object, standalone: Boolean });
const { s } = props.store;

const loading = ref(true);
const saving = ref(false);
const checking = ref(false);
const allocatingBtn = ref(false);
const deployingBtn = ref(false);
const releasing = ref(false);
const accountLoading = ref(false);
const stoppingSession = ref("");
const now = ref(Date.now());
const error = ref("");
const checkResult = ref(null);

const account = reactive({
  ok: false,
  balance: null,
  usageRate: null,
  activeAssignments: 0,
  email: "",
  tokenExpiresIn: "",
  sessions: [],
  localVideos: { count: 0, totalMb: 0 },
  fetchedAt: 0,
  error: "",
});

const VRAM_TIERS = [
  {
    id: 40,
    title: ">= 40 GB",
    badge: "默认推荐",
    desc: "A100 40G+ / A100 High 80G / G4 / H100，稳抢最快",
    cascade: ["A100", "A100_HIGH", "G4", "H100"],
  },
  {
    id: 80,
    title: ">= 80 GB",
    badge: "旗舰显存",
    desc: "G4 102G / A100 High 80G / H100 80G，1080P 余量足",
    cascade: ["G4", "A100_HIGH", "H100"],
  },
  {
    id: 96,
    title: ">= 96 GB",
    badge: "顶级 G4",
    desc: "仅抢 RTX PRO 6000 Blackwell (102GB)",
    cascade: ["G4", "G4_HIGH"],
  },
];

const SELECTABLE_GPUS = [
  { id: "A100", name: "A100", spec: "40GB+", vram: 40 },
  { id: "A100_HIGH", name: "A100 High", spec: "80GB", vram: 80 },
  { id: "G4", name: "G4 Blackwell", spec: "102GB", vram: 102 },
  { id: "H100", name: "H100", spec: "80GB", vram: 80 },
];

const QUALITY_RECIPES = [
  {
    id: "hd",
    title: "高清标准档",
    badge: "默认推荐 · 14步",
    desc: "全精度 FP16 VAE + 全密集注意力 + res_multistep 14 步，去掉模糊 4 步 LoRA，40G~102G 均清晰锐利",
  },
  {
    id: "cinema_bf16",
    title: "电影满血 BF16",
    badge: "西瓜摊同款 · 20步",
    desc: "未剪枝全量 BF16 主模型 + 20 步采样，专供 >=80G/G4 102G 旗舰画质，40G 卡自动回退高清档",
  },
  {
    id: "fast",
    title: "极速试镜档",
    badge: "8 步 · 快速出片",
    desc: "保留全精度 FP16 VAE 与全注意力，8 步 res_multistep 快速试动作与台词",
  },
];

const form = reactive({
  provider: "local",
  colabExe: "",
  resolvedExe: "",
  sessionName: "qwen_gallery_video",
  idleReleaseMinutes: 15,
  maxAllocRounds: 3,
  minVramGb: 40,
  deployPreset: "standard",
  qualityMode: "hd",
  gpuCascade: ["A100", "A100_HIGH", "G4", "H100"],
  cli: { cliFound: false, cliPath: "", cliVersion: "", error: "" },
});

const status = computed(() => s.colabStatus || {});
const st = computed(() => status.value.state || "idle");
const alloc = computed(() => status.value.allocation || {});
const prog = computed(() => status.value.progress || {});

const serverAllocated = computed(() =>
  ["server_ready", "deploying", "ready", "running"].includes(st.value),
);
const modelDeployed = computed(
  () => !!status.value.bootstrapped && ["ready", "running"].includes(st.value),
);
const sessionActive = computed(() => st.value !== "idle");

const allocElapsedSec = computed(() => {
  if (st.value !== "allocating" || !alloc.value.startedAt) return 0;
  return Math.max(0, Math.floor((now.value - alloc.value.startedAt) / 1000));
});

const idleCountdown = computed(() => {
  if (
    !["server_ready", "ready"].includes(st.value) ||
    !status.value.idleReleaseAt
  )
    return "";
  const sec = Math.max(
    0,
    Math.ceil((status.value.idleReleaseAt - now.value) / 1000),
  );
  const m = Math.floor(sec / 60);
  const r = String(sec % 60).padStart(2, "0");
  return `${m}分${r}秒`;
});

const estHoursLeft = computed(() => {
  if (
    account.balance === null ||
    account.usageRate === null ||
    account.usageRate <= 0
  )
    return "";
  const hrs = account.balance / account.usageRate;
  return hrs >= 10 ? `约 ${Math.round(hrs)} 小时` : `约 ${hrs.toFixed(1)} 小时`;
});

const stateHeadline = computed(
  () =>
    ({
      idle: "未申请服务器（当前 0 费用）",
      allocating: `正在申请高显存服务器（第 ${alloc.value.round || 1}/${alloc.value.maxRounds || form.maxAllocRounds} 轮）`,
      server_ready: "服务器已就绪，请点击「部署模型」",
      deploying: `正在部署量化版 MiniMax-H3 模型（${prog.value.percent || 5}%）`,
      ready: "服务器与模型全部就绪，可直接前往画布生成视频",
      running: `画布视频推理中（运行 ${status.value.runningCount || 0} / 排队 ${status.value.queuedCount || 0}）`,
      stopping: "正在关闭并释放云端服务器…",
    })[st.value] || "未申请服务器",
);

const step1Badge = computed(() => {
  if (serverAllocated.value) return { kind: "done", text: "已申请" };
  if (st.value === "allocating")
    return { kind: "active", text: `抢卡中 ${allocElapsedSec.value}s` };
  if (st.value === "stopping") return { kind: "muted", text: "关闭中" };
  return { kind: "idle", text: "未申请" };
});

const step2Badge = computed(() => {
  if (modelDeployed.value) return { kind: "done", text: "已部署" };
  if (st.value === "deploying")
    return { kind: "active", text: `部署中 ${prog.value.percent || 5}%` };
  if (st.value === "server_ready") return { kind: "ready", text: "待部署" };
  return { kind: "idle", text: "等待服务器" };
});

const GPU_SHORT_NAMES = {
  A100: { name: "A100", spec: "40GB+" },
  A100_HIGH: { name: "A100 High", spec: "80GB" },
  G4: { name: "G4", spec: "102GB" },
  G4_HIGH: { name: "G4 High", spec: "102GB" },
  H100: { name: "H100", spec: "80GB" },
};

function friendlyModelLabel(file) {
  const f = String(file || "");
  if (f.includes("qwen3vl") && f.includes("bf16"))
    return "全量 BF16 文本视觉编码器 (Qwen3-VL 32B)";
  if (f.includes("qwen3vl")) return "文本视觉编码器 (Qwen3-VL 32B)";
  if (f.includes("video_vae_fp16")) return "全精度视频解码器 (FP16 Video VAE)";
  if (f.includes("video_vae")) return "视频解码器 (Video VAE)";
  if (f.includes("audio_vae")) return "音频解码器 (FP32 Audio VAE)";
  if (f.includes("fl2va_bf16")) return "全量 BF16 首帧主模型 (MiniMax-H3)";
  if (f.includes("ref2va_bf16")) return "全量 BF16 参考主模型 (Ref2VA)";
  if (f.includes("fl2va")) return "首帧扩散主模型 (MiniMax-H3 DiT)";
  if (f.includes("ref2va")) return "人物/多图参考主模型 (Ref2VA DiT)";
  if (f.includes("lora") || f.includes("turbo")) return "首帧 8 步加速 LoRA";
  return "模型权重";
}

const bannerDetailLine = computed(() => {
  if (st.value === "deploying" && prog.value.download) {
    const d = prog.value.download;
    return `正在下载第 ${d.index}/${d.total} 个权重 · ${friendlyModelLabel(d.file)}（${d.doneGb} / ${d.totalGb} GB · ${d.percent}%）`;
  }
  return prog.value.detail || "";
});

const gpuSlots = computed(() => {
  const attempts = alloc.value.attempts || [];
  if (!attempts.length) return [];
  const order = [];
  const byKey = new Map();
  for (const key of form.gpuCascade || []) {
    const meta = GPU_SHORT_NAMES[key] || { name: key, spec: "" };
    const slot = {
      key,
      name: meta.name,
      spec: meta.spec,
      status: "pending",
      subTry: 1,
      failCount: 0,
      lastReason: "",
    };
    byKey.set(key, slot);
    order.push(slot);
  }
  for (const att of attempts) {
    let slot = byKey.get(att.gpuKey);
    if (!slot) {
      const meta = GPU_SHORT_NAMES[att.gpuKey] || {
        name: att.label || att.gpuKey,
        spec: "",
      };
      slot = {
        key: att.gpuKey,
        name: meta.name,
        spec: meta.spec,
        status: "pending",
        subTry: 1,
        failCount: 0,
        lastReason: "",
      };
      byKey.set(att.gpuKey, slot);
      order.push(slot);
    }
    if (att.status === "unavailable") {
      slot.failCount += 1;
      slot.lastReason = att.reason || "暂满";
      if (slot.status !== "allocated") slot.status = "unavailable";
    } else if (att.status === "trying") {
      slot.status = "trying";
      slot.subTry = att.subTry || 1;
    } else if (att.status === "allocated") {
      slot.status = "allocated";
      slot.lastReason = "已抢到";
    }
  }
  return order;
});

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const data = await request("/api/videos/colab/settings");
    Object.assign(form, {
      provider: data.provider || "local",
      colabExe: data.colabExe || "",
      resolvedExe: data.resolvedExe || "",
      sessionName: data.sessionName || "qwen_gallery_video",
      idleReleaseMinutes: data.idleReleaseMinutes ?? 15,
      maxAllocRounds: data.maxAllocRounds ?? 3,
      minVramGb: data.minVramGb ?? 40,
      deployPreset: data.deployPreset || "standard",
      qualityMode: data.qualityMode || "hd",
      gpuCascade: data.gpuCascade || ["A100", "A100_HIGH", "G4", "H100"],
      cli: data.cli || form.cli,
    });
    if (data.status) Object.assign(s.colabStatus, data.status);
  } catch (err) {
    error.value = err.message;
  } finally {
    loading.value = false;
  }
}

async function fetchAccount(force = false) {
  if (accountLoading.value) return;
  accountLoading.value = true;
  try {
    const data = await request(
      `/api/videos/colab/account${force ? "?force=1" : ""}`,
    );
    Object.assign(account, data);
    if (force && data.ok) {
      props.store.toast(
        data.balance !== null
          ? `Colab 余额已刷新：${data.balance.toFixed(2)} CU`
          : "Colab 账户状态已刷新",
      );
    }
  } catch (err) {
    account.error = err.message;
  } finally {
    accountLoading.value = false;
  }
}

async function save(silent = false) {
  saving.value = true;
  error.value = "";
  try {
    const data = await request(
      "/api/videos/colab/settings",
      jsonOptions(
        {
          provider: form.provider,
          colabExe: form.colabExe,
          sessionName: form.sessionName,
          idleReleaseMinutes: Number(form.idleReleaseMinutes),
          maxAllocRounds: Number(form.maxAllocRounds),
          minVramGb: Number(form.minVramGb),
          deployPreset: form.deployPreset,
          qualityMode: form.qualityMode,
          gpuCascade: form.gpuCascade,
        },
        "PUT",
      ),
    );
    Object.assign(form, {
      provider: data.provider,
      colabExe: data.colabExe,
      resolvedExe: data.resolvedExe,
      sessionName: data.sessionName,
      idleReleaseMinutes: data.idleReleaseMinutes,
      maxAllocRounds: data.maxAllocRounds,
      minVramGb: data.minVramGb ?? form.minVramGb,
      deployPreset: data.deployPreset || form.deployPreset,
      qualityMode: data.qualityMode || form.qualityMode,
      gpuCascade: data.gpuCascade || form.gpuCascade,
      cli: data.cli || form.cli,
    });
    if (data.status) Object.assign(s.colabStatus, data.status);
    await props.store.checkVideoEngine();
    if (!silent) {
      props.store.toast("云端算力配置已保存");
    }
  } catch (err) {
    error.value = err.message;
  } finally {
    saving.value = false;
  }
}

async function selectVramTier(tier) {
  if (st.value === "allocating" || saving.value) return;
  form.minVramGb = tier.id;
  form.gpuCascade = [...tier.cascade];
  await save(true);
}

async function toggleGpuInCascade(gpuId) {
  if (st.value === "allocating" || saving.value) return;
  const set = new Set(form.gpuCascade || []);
  if (set.has(gpuId)) {
    if (set.size <= 1) {
      props.store.toast("至少保留 1 种 GPU 型号用于申请", "error");
      return;
    }
    set.delete(gpuId);
  } else {
    set.add(gpuId);
  }
  const ordered = ["A100", "A100_HIGH", "G4", "H100", "G4_HIGH"].filter((k) =>
    set.has(k),
  );
  form.gpuCascade = form.minVramGb >= 80
    ? ["G4", "G4_HIGH", "A100_HIGH", "H100", "A100"].filter((k) => set.has(k))
    : ordered;
  await save(true);
}

async function selectDeployPreset(preset) {
  if (st.value === "deploying" || saving.value) return;
  form.deployPreset = preset;
  await save(true);
}

async function selectQualityMode(mode) {
  if (st.value === "deploying" || st.value === "running" || saving.value)
    return;
  form.qualityMode = mode;
  await save(true);
  const label =
    QUALITY_RECIPES.find((q) => q.id === mode)?.title || "高清标准档";
  props.store.toast(`画质配方已切为「${label}」，下一条视频或重新部署即生效`);
}

async function switchProviderQuick(nextProvider) {
  if (form.provider === nextProvider) return;
  form.provider = nextProvider;
  await save(true);
  props.store.toast(
    nextProvider === "colab"
      ? "视频引擎已切至 Colab 云端模式（生图继续走本地/API）"
      : "视频引擎已切回本地 ComfyUI",
  );
}

async function handleAllocate() {
  if (allocatingBtn.value) return;
  allocatingBtn.value = true;
  error.value = "";
  try {
    if (form.provider !== "colab") {
      form.provider = "colab";
    }
    await save(true);
    await props.store.allocateColabServer();
  } finally {
    allocatingBtn.value = false;
  }
}

async function handleDeploy() {
  if (deployingBtn.value) return;
  deployingBtn.value = true;
  error.value = "";
  try {
    await save(true);
    await props.store.deployColabModel();
  } finally {
    deployingBtn.value = false;
  }
}

async function handleRelease() {
  if (releasing.value) return;
  releasing.value = true;
  try {
    await props.store.releaseColab();
    void fetchAccount(true);
  } finally {
    releasing.value = false;
  }
}

async function stopRemoteSession(sessionName) {
  if (stoppingSession.value) return;
  stoppingSession.value = sessionName;
  try {
    const res = await request(
      "/api/videos/colab/sessions/stop",
      jsonOptions({ sessionName }),
    );
    if (res.status) Object.assign(s.colabStatus, res.status);
    props.store.toast(`已关闭云端会话 ${sessionName}`);
    await fetchAccount(true);
  } catch (err) {
    props.store.toast(err.message, "error");
  } finally {
    stoppingSession.value = "";
  }
}

async function checkCli() {
  checking.value = true;
  error.value = "";
  checkResult.value = null;
  try {
    await save(true);
    const data = await request("/api/videos/colab/check", jsonOptions({}));
    form.cli = data.cli || form.cli;
    form.resolvedExe = data.resolvedExe || form.resolvedExe;
    checkResult.value = data;
    await props.store.checkVideoEngine();
    await fetchAccount(true);
  } catch (err) {
    error.value = err.message;
  } finally {
    checking.value = false;
  }
}

function goCanvas() {
  props.store.navigate("canvas");
}

let pollTimer;
let clockTimer;
onMounted(() => {
  void load();
  void fetchAccount(false);
  pollTimer = setInterval(() => void props.store.refreshColabStatus(), 1500);
  clockTimer = setInterval(() => (now.value = Date.now()), 1000);
});
onBeforeUnmount(() => {
  clearInterval(pollTimer);
  clearInterval(clockTimer);
});
</script>

<template>
  <section
    class="colab-settings-panel cloud-console-panel"
    :class="{
      'api-settings-panel settings-embedded': !standalone,
      'is-standalone': standalone,
    }"
  >
    <header class="cloud-page-header">
      <div>
        <span class="api-settings-kicker">独立云端视频算力工作台</span>
        <h2>Colab 云端服务器与模型部署中心</h2>
        <p>
          服务器申请、显存规格选择、余额监控与模型部署全在此处独立完成；就绪后切回画布专心创作视频（支持
          480P / 720P / 1080P），空闲满 {{ form.idleReleaseMinutes }} 分钟自动关闭归零计费。
        </p>
      </div>
      <div class="cloud-header-actions">
        <button
          type="button"
          class="ghost-button"
          :disabled="accountLoading"
          @click="fetchAccount(true)"
        >
          <AppIcon name="refresh" :class="{ spinning: accountLoading }" />{{
            accountLoading ? "查询余额中…" : "刷新余额与会话"
          }}
        </button>
        <button
          v-if="modelDeployed"
          type="button"
          class="primary-button"
          @click="goCanvas"
        >
          前往画布生成视频<AppIcon name="arrow" />
        </button>
      </div>
    </header>

    <!-- Row 1: 4 Full-Width KPI Cards -->
    <div class="cloud-kpi-grid">
      <div
        class="cloud-kpi-card craft-card"
        data-tier="emerald"
        @pointermove="spotlightMove"
        @pointerleave="spotlightLeave"
      >
        <div class="cloud-kpi-top">
          <span class="cloud-kpi-label">Colab 算力余额</span>
          <button
            type="button"
            class="cloud-kpi-refresh"
            title="刷新 Colab 算力余额"
            :disabled="accountLoading"
            @click="fetchAccount(true)"
          >
            {{ accountLoading ? "查询中…" : "查询" }}
          </button>
        </div>
        <div class="cloud-kpi-body">
          <div>
            <strong class="cloud-kpi-value is-accent">
              <template v-if="account.balance !== null">
                {{ account.balance.toFixed(2) }} <small>CU</small>
              </template>
              <template v-else>{{ accountLoading ? "查询中…" : "--" }}</template>
            </strong>
            <span class="cloud-kpi-sub" :title="account.email || account.error">
              {{
                account.email
                  ? `${account.email}${account.tokenExpiresIn ? ` · 凭证 ${account.tokenExpiresIn}` : ""}`
                  : account.error || "点击右上角刷新查询余额"
              }}
            </span>
          </div>
          <CardMicroArt kind="kpi-balance" />
        </div>
      </div>

      <div
        class="cloud-kpi-card craft-card"
        data-tier="gold"
        @pointermove="spotlightMove"
        @pointerleave="spotlightLeave"
      >
        <div class="cloud-kpi-top">
          <span class="cloud-kpi-label">当前消耗速率</span>
          <span
            class="cloud-kpi-pill"
            :data-kind="account.usageRate > 0 ? 'warn' : 'ok'"
          >
            {{ account.usageRate > 0 ? "计费运行中" : "零消耗" }}
          </span>
        </div>
        <div class="cloud-kpi-body">
          <div>
            <strong class="cloud-kpi-value">
              <template v-if="account.usageRate !== null">
                {{ account.usageRate.toFixed(2) }} <small>CU/hr</small>
              </template>
              <template v-else>0.00 <small>CU/hr</small></template>
            </strong>
            <span class="cloud-kpi-sub">
              {{
                estHoursLeft
                  ? `按当前速率预计可用 ${estHoursLeft}`
                  : "未占用 GPU 时不消耗任何算力点"
              }}
            </span>
          </div>
          <CardMicroArt kind="kpi-rate" />
        </div>
      </div>

      <div
        class="cloud-kpi-card craft-card"
        data-tier="holo"
        @pointermove="spotlightMove"
        @pointerleave="spotlightLeave"
      >
        <div class="cloud-kpi-top">
          <span class="cloud-kpi-label">当前云端 GPU</span>
          <span class="colab-status-dot" :data-state="st"></span>
        </div>
        <div class="cloud-kpi-body">
          <div>
            <strong class="cloud-kpi-value is-compact">
              <template v-if="status.gpuName">
                {{ status.gpuName.replace(/^NVIDIA\s+/i, "") }}
              </template>
              <template v-else>未申请</template>
            </strong>
            <span class="cloud-kpi-sub">
              <template v-if="status.vramGb">
                显存 {{ status.vramGb }} GB · 会话 {{ form.sessionName }}
              </template>
              <template v-else>
                默认门槛 >= {{ form.minVramGb }} GB · 在线会话 {{ account.activeAssignments }} 个
              </template>
            </span>
          </div>
          <CardMicroArt kind="kpi-gpu" />
        </div>
      </div>

      <div
        class="cloud-kpi-card craft-card"
        data-tier="silver"
        @pointermove="spotlightMove"
        @pointerleave="spotlightLeave"
      >
        <div class="cloud-kpi-top">
          <span class="cloud-kpi-label">空闲自动关闭</span>
          <span class="cloud-kpi-pill" :data-kind="idleCountdown ? 'info' : 'muted'">
            {{ idleCountdown ? "倒计时中" : `${form.idleReleaseMinutes} 分钟` }}
          </span>
        </div>
        <div class="cloud-kpi-body">
          <div>
            <strong class="cloud-kpi-value is-compact">
              {{ idleCountdown || `${form.idleReleaseMinutes} 分钟` }}
            </strong>
            <span class="cloud-kpi-sub">
              本地已存 Colab 成片 {{ account.localVideos.count }} 条（{{ account.localVideos.totalMb }} MB）
            </span>
          </div>
          <CardMicroArt kind="kpi-timer" />
        </div>
      </div>
    </div>

    <!-- Row 2: Live Power Status Strip -->
    <div class="cloud-power-banner" :data-state="st">
      <div class="cloud-power-main">
        <div class="cloud-power-title-row">
          <span class="colab-status-dot" :data-state="st"></span>
          <strong>{{ stateHeadline }}</strong>
          <span v-if="status.gpuName" class="colab-gpu-pill">
            {{ status.gpuName }}
            <template v-if="status.vramGb"> · {{ status.vramGb }} GB</template>
          </span>
        </div>
        <div
          v-if="bannerDetailLine && st !== 'idle' && !idleCountdown"
          class="cloud-power-detail"
        >
          {{ bannerDetailLine }}
        </div>
        <div class="cloud-power-meta">
          <span v-if="idleCountdown" class="cloud-countdown-badge">
            空闲自动关闭倒计时：<strong>{{ idleCountdown }}</strong>
          </span>
          <span v-else-if="st === 'idle'">
            准备就绪 · 点击下方「申请服务器」开始抢占高显存 GPU
          </span>
          <span>
            CLI：<strong>{{ form.cli.cliFound ? `已就绪 (${form.cli.cliVersion})` : "未检测到" }}</strong>
          </span>
          <span>
            画布引擎：<strong>{{ form.provider === "colab" ? "Colab 云端" : "本地 ComfyUI" }}</strong>
          </span>
        </div>
      </div>
      <div class="cloud-power-actions">
        <button
          v-if="modelDeployed"
          type="button"
          class="primary-button"
          @click="goCanvas"
        >
          前往画布生成视频<AppIcon name="arrow" />
        </button>
        <button
          v-if="sessionActive"
          type="button"
          class="ghost-button colab-release-button"
          :disabled="releasing || st === 'stopping'"
          @click="handleRelease"
        >
          {{
            releasing || st === "stopping"
              ? "关闭中…"
              : st === "allocating"
                ? "取消申请"
                : "立刻关闭服务器"
          }}
        </button>
      </div>
    </div>

    <!-- Row 3: Rich 2-Column Full-Width Workspace -->
    <div class="cloud-workspace-grid">
      <!-- LEFT COLUMN: Step 1 + Step 2 + Engine Switch -->
      <div class="cloud-col-main">
        <!-- STEP 1: Allocate Server with VRAM Tier & GPU Picker -->
        <article class="cloud-step-card" :data-status="step1Badge.kind">
          <header class="cloud-step-head">
            <div>
              <span class="cloud-step-num">步骤 1</span>
              <h3>申请云端服务器（选择显存规格）</h3>
            </div>
            <span class="cloud-step-badge" :data-kind="step1Badge.kind">{{
              step1Badge.text
            }}</span>
          </header>

          <!-- VRAM Tier Selector (default >= 40GB) -->
          <div class="cloud-tier-group" role="radiogroup" aria-label="选择抢卡显存规格">
            <button
              v-for="tier in VRAM_TIERS"
              :key="tier.id"
              type="button"
              role="radio"
              class="cloud-tier-btn craft-card"
              :data-tier="tier.id === 96 ? 'holo' : tier.id === 80 ? 'gold' : 'emerald'"
              :aria-checked="form.minVramGb === tier.id"
              :class="{ active: form.minVramGb === tier.id }"
              :disabled="st === 'allocating' || serverAllocated || saving"
              @pointermove="spotlightMove"
              @pointerleave="spotlightLeave"
              @click="selectVramTier(tier)"
            >
              <div class="cloud-tier-top">
                <strong
                  :class="
                    tier.id === 96
                      ? 'tier-holo'
                      : tier.id === 80
                        ? 'tier-metal-gold'
                        : ''
                  "
                  >{{ tier.title }}</strong
                >
                <span>{{ tier.badge }}</span>
              </div>
              <small>{{ tier.desc }}</small>
              <CardMicroArt :kind="'vram-' + tier.id" />
            </button>
          </div>

          <!-- Fine-grained GPU checkboxes -->
          <div class="cloud-gpu-picker">
            <span class="cloud-gpu-picker-label">候选 GPU（可勾选微调）：</span>
            <button
              v-for="gpu in SELECTABLE_GPUS"
              :key="gpu.id"
              type="button"
              class="cloud-gpu-toggle"
              :class="{ active: form.gpuCascade.includes(gpu.id) }"
              :disabled="st === 'allocating' || serverAllocated || saving"
              @click="toggleGpuInCascade(gpu.id)"
            >
              <span>{{ gpu.name }}</span>
              <small>{{ gpu.spec }}</small>
            </button>
          </div>

          <div v-if="st === 'allocating'" class="cloud-step-progress">
            <div class="colab-bar-track">
              <div
                class="colab-bar-fill"
                :style="{ width: Math.max(6, prog.percent || 6) + '%' }"
              ></div>
            </div>
            <small>{{ prog.detail || "正在向 Colab 申请高显存显卡…" }}</small>
          </div>

          <div v-if="gpuSlots.length" class="cloud-gpu-matrix-wrap">
            <div class="cloud-gpu-matrix-head">
              <span>第 {{ alloc.round || 1 }}/{{ alloc.maxRounds || form.maxAllocRounds }} 轮</span>
              <span>累计尝试 {{ alloc.attempts?.length || 0 }} 次</span>
            </div>
            <div class="cloud-gpu-matrix">
              <div
                v-for="slot in gpuSlots"
                :key="slot.key"
                class="cloud-gpu-slot"
                :data-status="slot.status"
                :title="slot.lastReason || slot.name"
              >
                <div class="cloud-gpu-slot-name">
                  <strong>{{ slot.name }}</strong>
                  <small v-if="slot.spec">{{ slot.spec }}</small>
                </div>
                <span class="cloud-gpu-slot-state">
                  {{
                    slot.status === "allocated"
                      ? "已抢到"
                      : slot.status === "trying"
                        ? slot.subTry > 1
                          ? `冷启动 ${slot.subTry}/4…`
                          : "申请中…"
                        : slot.status === "unavailable"
                          ? `暂满 ×${slot.failCount}`
                          : "等待"
                  }}
                </span>
              </div>
            </div>
          </div>

          <div v-if="serverAllocated" class="cloud-step-done-info">
            当前已连接服务器：<strong>{{ alloc.allocatedGpu || status.gpuName || form.sessionName }}</strong>
          </div>

          <div class="cloud-step-footer">
            <button
              type="button"
              :class="serverAllocated ? 'ghost-button cloud-done-btn' : 'primary-button'"
              :disabled="
                allocatingBtn ||
                loading ||
                !form.cli.cliFound ||
                st === 'allocating' ||
                st === 'stopping' ||
                serverAllocated
              "
              @click="handleAllocate"
            >
              {{
                serverAllocated
                  ? "服务器已就绪"
                  : st === "allocating" || allocatingBtn
                    ? "正在申请服务器…"
                    : `申请服务器 (>= ${form.minVramGb}GB)`
              }}
            </button>
            <button
              v-if="st === 'allocating'"
              type="button"
              class="ghost-button colab-release-button"
              :disabled="releasing"
              @click="handleRelease"
            >
              取消申请
            </button>
          </div>
        </article>

        <!-- STEP 2: Deploy Model with Quality Recipe & Preset Picker -->
        <article class="cloud-step-card" :data-status="step2Badge.kind">
          <header class="cloud-step-head">
            <div>
              <span class="cloud-step-num">步骤 2</span>
              <h3>部署 MiniMax-H3 视频模型与画质配方</h3>
            </div>
            <span class="cloud-step-badge" :data-kind="step2Badge.kind">{{
              step2Badge.text
            }}</span>
          </header>

          <div class="cloud-sub-label">
            画质与采样配方（全档启用全精度 FP16 VAE + 全注意力 + res_multistep）
          </div>
          <div class="cloud-tier-group" role="radiogroup" aria-label="选择画质与采样配方">
            <button
              v-for="q in QUALITY_RECIPES"
              :key="q.id"
              type="button"
              role="radio"
              class="cloud-tier-btn craft-card"
              :data-tier="
                q.id === 'cinema_bf16'
                  ? 'holo'
                  : q.id === 'fast'
                    ? 'gold'
                    : 'emerald'
              "
              :aria-checked="form.qualityMode === q.id"
              :class="{ active: form.qualityMode === q.id }"
              :disabled="st === 'deploying' || st === 'running' || saving"
              @pointermove="spotlightMove"
              @pointerleave="spotlightLeave"
              @click="selectQualityMode(q.id)"
            >
              <div class="cloud-tier-top">
                <strong
                  :class="
                    q.id === 'cinema_bf16'
                      ? 'tier-holo'
                      : q.id === 'fast'
                        ? 'tier-metal-gold'
                        : ''
                  "
                  >{{ q.title }}</strong
                >
                <span>{{ q.badge }}</span>
              </div>
              <small>{{ q.desc }}</small>
            </button>
          </div>

          <div class="cloud-sub-label">预装模型范围（未预装的参考模型会自动按需补拉）</div>
          <div class="cloud-preset-grid" role="radiogroup" aria-label="选择模型部署范围">
            <button
              type="button"
              role="radio"
              class="cloud-tier-btn craft-card"
              data-tier="emerald"
              :aria-checked="form.deployPreset === 'standard'"
              :class="{ active: form.deployPreset === 'standard' }"
              :disabled="st === 'deploying' || saving"
              @pointermove="spotlightMove"
              @pointerleave="spotlightLeave"
              @click="selectDeployPreset('standard')"
            >
              <div class="cloud-tier-top">
                <strong>首帧 + 文生基础套</strong>
                <span>{{ form.qualityMode === "cinema_bf16" ? "BF16 ~123 GB" : "FP16 VAE ~42 GB" }}</span>
              </div>
              <small>含首帧锚定（FL2VA）+ 文生视频；使用人物多图参考时自动按需补拉</small>
            </button>
            <button
              type="button"
              role="radio"
              class="cloud-tier-btn craft-card"
              data-tier="silver"
              :aria-checked="form.deployPreset === 'full'"
              :class="{ active: form.deployPreset === 'full' }"
              :disabled="st === 'deploying' || saving"
              @pointermove="spotlightMove"
              @pointerleave="spotlightLeave"
              @click="selectDeployPreset('full')"
            >
              <div class="cloud-tier-top">
                <strong>全套预装（含多图 Ref2VA）</strong>
                <span>{{ form.qualityMode === "cinema_bf16" ? "需大硬盘" : "多图免等待" }}</span>
              </div>
              <small>一次性预装首帧（FL2VA）+ 人物/多图参考（Ref2VA）全套权重</small>
            </button>
          </div>

          <div v-if="st === 'deploying'" class="cloud-step-progress">
            <div class="cloud-progress-meta-row">
              <span>部署总进度</span>
              <strong>{{ prog.percent || 5 }}%</strong>
            </div>
            <div class="colab-bar-track">
              <div
                class="colab-bar-fill"
                :style="{ width: Math.max(5, prog.percent || 5) + '%' }"
              ></div>
            </div>
            <div v-if="prog.download" class="cloud-dl-pill">
              <div class="cloud-dl-head">
                <span class="cloud-dl-tag">权重 {{ prog.download.index }}/{{ prog.download.total }}</span>
                <span class="cloud-dl-label">{{ friendlyModelLabel(prog.download.file) }}</span>
                <span class="cloud-dl-pct">{{ prog.download.percent }}%</span>
              </div>
              <div class="cloud-dl-file" :title="prog.download.file">
                {{ prog.download.file }}
              </div>
              <div class="cloud-dl-foot">
                <div class="colab-bar-track cloud-dl-subtrack">
                  <div
                    class="colab-bar-fill"
                    :style="{ width: Math.max(2, prog.download.percent || 0) + '%' }"
                  ></div>
                </div>
                <span class="cloud-dl-bytes">
                  {{ prog.download.doneGb }} / {{ prog.download.totalGb }} GB
                </span>
              </div>
            </div>
            <small v-else>
              {{ prog.detail || "正在初始化环境与拉取模型…" }}
            </small>
          </div>

          <div v-if="modelDeployed" class="cloud-step-done-info">
            MiniMax-H3（全精度 FP16 VAE · 全密集注意力 · 支持 480P / 720P / 1080P 原生音视频）已部署完毕，可直接前往画布连跑多条视频。
          </div>

          <div class="cloud-step-footer">
            <button
              type="button"
              :class="st === 'server_ready' ? 'primary-button' : 'ghost-button'"
              :disabled="
                deployingBtn ||
                loading ||
                !serverAllocated ||
                st === 'deploying' ||
                st === 'running' ||
                st === 'stopping'
              "
              @click="handleDeploy"
            >
              {{
                st === "deploying" || deployingBtn
                  ? `正在部署模型 (${prog.percent || 5}%)…`
                  : modelDeployed
                    ? "重新校验 / 补齐模型"
                    : "部署模型"
              }}
            </button>
            <button
              v-if="modelDeployed"
              type="button"
              class="primary-button"
              @click="goCanvas"
            >
              去画布使用<AppIcon name="arrow" />
            </button>
          </div>
        </article>

        <!-- Engine Switch -->
        <div class="cloud-config-block">
          <div class="cloud-section-head">
            <h3>画布默认视频引擎</h3>
            <span>生图始终保持本地 ComfyUI 或云端 API，不受此项影响</span>
          </div>
          <div
            class="settings-engine-options"
            role="radiogroup"
            aria-label="选择视频算力引擎"
          >
            <button
              type="button"
              role="radio"
              class="craft-card"
              data-tier="emerald"
              :aria-checked="form.provider === 'local'"
              :disabled="loading || saving"
              @pointermove="spotlightMove"
              @pointerleave="spotlightLeave"
              @click="switchProviderQuick('local')"
            >
              <div class="engine-card-row">
                <div class="engine-card-copy">
                  <strong>本地 ComfyUI</strong>
                  <span>本机显卡直出 MiniMax H3 · 无需云端服务器</span>
                </div>
                <CardMicroArt kind="engine-local" />
              </div>
            </button>
            <button
              type="button"
              role="radio"
              class="craft-card"
              data-tier="gold"
              :aria-checked="form.provider === 'colab'"
              :disabled="loading || saving"
              @pointermove="spotlightMove"
              @pointerleave="spotlightLeave"
              @click="switchProviderQuick('colab')"
            >
              <div class="engine-card-row">
                <div class="engine-card-copy">
                  <strong class="tier-metal-gold">Colab 云端算力（MiniMax-H3 高清）</strong>
                  <span>全精度 FP16 VAE + 14/20 步采样 · 支持 1080P 与多条连跑</span>
                </div>
                <CardMicroArt kind="engine-cloud" />
              </div>
            </button>
          </div>
        </div>
      </div>

      <!-- RIGHT COLUMN: Active Sessions + Live Logs + Server Settings -->
      <aside class="cloud-col-side">
        <!-- Active Remote Colab Sessions Monitor -->
        <div class="cloud-side-card">
          <div class="cloud-logs-bar">
            <div>
              <h3>云端活跃会话监控</h3>
              <small>实时核对账号下正在计费的 Colab 实例，防遗漏扣费</small>
            </div>
            <button
              type="button"
              class="ghost-button"
              :disabled="accountLoading"
              @click="fetchAccount(true)"
            >
              刷新
            </button>
          </div>

          <div v-if="!account.sessions?.length" class="cloud-empty-sessions">
            当前账号下无在线 Colab 实例（计费 0.00 CU/hr）
          </div>
          <div v-else class="cloud-session-list">
            <div
              v-for="sess in account.sessions"
              :key="sess.endpoint"
              class="cloud-session-item"
            >
              <div class="cloud-session-info">
                <strong>{{ sess.name }}</strong>
                <span>{{ sess.hardware }} · {{ sess.shape }} · {{ sess.variant }}</span>
              </div>
              <button
                type="button"
                class="ghost-button colab-release-button cloud-mini-btn"
                :disabled="stoppingSession === sess.name"
                @click="stopRemoteSession(sess.name)"
              >
                {{ stoppingSession === sess.name ? "关闭中…" : "关闭" }}
              </button>
            </div>
          </div>
        </div>

        <!-- Always-Visible Live Execution Log Terminal -->
        <div class="cloud-side-card">
          <div class="cloud-logs-bar">
            <div>
              <h3>实时云端执行日志</h3>
              <small>抢卡冷启动续连、权重下载与采样步数实时流</small>
            </div>
            <span class="cloud-log-count">{{ status.recentLogs?.length || 0 }} 条</span>
          </div>
          <div class="colab-logs-drawer cloud-logs-box is-tall">
            <div v-if="!status.recentLogs?.length" class="colab-log-empty">
              暂无云端日志，点击左侧「申请服务器」后将实时滚动显示日志。
            </div>
            <div
              v-for="(item, idx) in status.recentLogs"
              :key="idx"
              class="colab-log-line"
            >
              <span class="colab-log-time">{{
                new Date(item.at).toLocaleTimeString()
              }}</span>
              <span>{{ item.text }}</span>
            </div>
          </div>
        </div>

        <!-- Server Parameters -->
        <div class="cloud-side-card">
          <div class="cloud-logs-bar">
            <div>
              <h3>服务器与自动关闭参数</h3>
              <small>保存后立即生效，可按需调整空闲关机时长与重试轮次</small>
            </div>
          </div>

          <form class="colab-settings-form cloud-side-form" @submit.prevent="save(false)">
            <div class="colab-form-grid">
              <div>
                <label class="field-label" for="colabSessionName">Colab 会话名</label>
                <input
                  id="colabSessionName"
                  v-model="form.sessionName"
                  type="text"
                  required
                  pattern="[A-Za-z0-9_\-]{3,40}"
                  :disabled="loading || saving"
                />
              </div>
              <div>
                <label class="field-label" for="colabIdleMinutes">
                  空闲自动关闭（分钟）
                </label>
                <input
                  id="colabIdleMinutes"
                  v-model.number="form.idleReleaseMinutes"
                  type="number"
                  min="0"
                  max="120"
                  step="1"
                  :disabled="loading || saving"
                />
              </div>
            </div>

            <div class="colab-form-grid">
              <div>
                <label class="field-label" for="colabMaxRounds">
                  最大抢卡轮次（1-10 轮）
                </label>
                <input
                  id="colabMaxRounds"
                  v-model.number="form.maxAllocRounds"
                  type="number"
                  min="1"
                  max="10"
                  step="1"
                  :disabled="loading || saving"
                />
              </div>
              <div>
                <label class="field-label" for="colabExePath">
                  Colab CLI 路径（留空自动）
                </label>
                <input
                  id="colabExePath"
                  v-model="form.colabExe"
                  type="text"
                  :disabled="loading || saving"
                  placeholder="自动探测 colab.exe"
                  autocomplete="off"
                  spellcheck="false"
                />
              </div>
            </div>

            <p v-if="error" class="form-error">{{ error }}</p>
            <p v-else-if="status.lastError && st !== 'running'" class="form-error">
              {{ status.lastError }}
            </p>
            <p v-else-if="form.cli.error && !form.cli.cliFound" class="form-error">
              {{ form.cli.error }}
            </p>

            <div v-if="checkResult" class="colab-check-box">
              <strong>{{
                checkResult.cli?.cliFound
                  ? `CLI 检测通过（${checkResult.cli.cliVersion}）`
                  : "CLI 检测未通过"
              }}</strong>
              <pre v-if="checkResult.sessionsText">{{ checkResult.sessionsText }}</pre>
            </div>

            <div class="api-settings-actions">
              <button
                type="submit"
                class="primary-button"
                :disabled="loading || saving"
              >
                {{ saving ? "正在保存…" : "保存参数" }}
              </button>
              <button
                type="button"
                class="ghost-button"
                :disabled="loading || checking"
                @click="checkCli"
              >
                <AppIcon name="refresh" />{{ checking ? "检测中…" : "检测 CLI" }}
              </button>
            </div>
          </form>
        </div>
      </aside>
    </div>
  </section>
</template>
