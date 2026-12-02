/* Colab CLI Resource Console Frontend */

const state = {
  overview: null,
  filter: "all",
  rawTab: "ccu",
  probingAcc: null,
  batchJobId: null,
  batchPollTimer: null,
  autoRefreshTimer: null,
  selectedHistory: null,
};

const HIGH_MEM_IGNORED = new Set(["L4", "V5E1", "V6E1"]);

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function toast(msg, type = "ok") {
  const stack = document.getElementById("toast-stack");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.25s";
    setTimeout(() => el.remove(), 260);
  }, 3600);
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = null;
  }
  if (!res.ok) {
    const detail = (data && (data.detail || data.message || data.error)) || `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data;
}

function isGlobalHighMem() {
  const el = document.getElementById("global-high-mem");
  return Boolean(el && el.checked);
}

function buildCliCommand(acc, sessionName, highMem) {
  const u = String(acc || "CPU").toUpperCase();
  const sName = sessionName || `${u.toLowerCase()}_work`;
  const parts = ["colab", "new", "-s", sName];
  if (u === "V5E1" || u === "V6E1") {
    parts.push("--tpu", u);
  } else if (u !== "CPU") {
    parts.push("--gpu", u);
  }
  if (highMem && !HIGH_MEM_IGNORED.has(u)) {
    parts.push("--high-mem");
  }
  return parts.join(" ");
}

async function copyText(text, label = "命令已复制") {
  try {
    await navigator.clipboard.writeText(text);
    toast(`${label}: ${text}`, "ok");
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    toast(`${label}: ${text}`, "ok");
  }
}

/* ---------------- Overview Refresh (0 CU Cost) ---------------- */

async function refreshOverview(showToast = false) {
  const btn = document.getElementById("btn-refresh");
  btn.classList.add("is-loading");
  btn.disabled = true;

  try {
    const data = await apiFetch("/api/colab/overview?include_account=true");
    state.overview = data;
    hideError();
    renderAll();
    if (showToast) {
      toast(`已同步 Colab 实时状态 (${data.duration_ms}ms · 0 消耗)`, "ok");
    }
  } catch (err) {
    showError(`同步 Colab CLI 失败: ${err.message}`);
  } finally {
    btn.classList.remove("is-loading");
    btn.disabled = false;
  }
}

function showError(msg) {
  const banner = document.getElementById("error-banner");
  document.getElementById("error-banner-text").textContent = msg;
  banner.style.display = "flex";
}

function hideError() {
  document.getElementById("error-banner").style.display = "none";
}

function renderAll() {
  const data = state.overview;
  if (!data) return;

  renderHeader(data);
  renderTelemetryDeck(data);
  renderSessions(data.sessions || []);
  renderMatrix();
  renderRawBox();
}

function renderHeader(data) {
  const cli = data.cli || {};
  const metaParts = [`CLI ${cli.version || "unknown"}`];
  if (cli.update_available && cli.latest_version) {
    metaParts.push(`可更新至 ${cli.latest_version}`);
  }
  document.getElementById("cli-meta").textContent = metaParts.join(" · ");
  document.getElementById("refresh-latency").textContent = `${(data.duration_ms / 1000).toFixed(1)}s · 0 消耗`;

  const acc = data.account || {};
  const led = document.getElementById("account-led");
  if (acc.ok && acc.email) {
    led.className = "led led-safe";
    document.getElementById("account-email").textContent = acc.email;
    document.getElementById("account-provider").textContent = acc.auth_provider || "oauth2";
  } else {
    led.className = "led led-danger";
    document.getElementById("account-email").textContent = "未认证 / 请检查登录";
    document.getElementById("account-provider").textContent = "ERR";
  }

  const activeCount = (data.sessions || []).length;
  const stopAllBtn = document.getElementById("btn-stop-all");
  if (activeCount > 0) {
    stopAllBtn.classList.add("armed");
    stopAllBtn.querySelector("span").textContent = `全部停止 (${activeCount})`;
  } else {
    stopAllBtn.classList.remove("armed");
    stopAllBtn.querySelector("span").textContent = "全部停止";
  }
}

function renderTelemetryDeck(data) {
  const usage = data.usage || {};
  const summary = data.summary || {};
  const acc = data.account || {};

  // Balance & runway
  const bal = usage.balance;
  document.getElementById("metric-balance").textContent = bal !== null && bal !== undefined ? bal.toFixed(2) : "--";
  document.getElementById("metric-balance-exact").textContent =
    bal !== null && bal !== undefined
      ? `精确余额: ${bal.toFixed(4)} CU`
      : `余额读取失败: ${usage.error || "未知错误"}`;

  if (bal !== null && bal !== undefined) {
    document.getElementById("runway-h100").textContent = `~${Math.floor(bal / 13.0)}h`;
    document.getElementById("runway-a100").textContent = `~${Math.floor(bal / 8.0)}h`;
    document.getElementById("runway-l4").textContent = `~${Math.floor(bal / 3.5)}h`;
  }

  // Burn rate & active status
  const rate = usage.consumption_rate_hourly;
  const activeCount = (data.sessions || []).length;
  const assignCount = usage.assignments_count ?? activeCount;
  document.getElementById("metric-rate").textContent = rate !== null && rate !== undefined ? rate.toFixed(2) : "--";

  const pill = document.getElementById("burn-status-pill");
  const burnHint = document.getElementById("metric-burn-hint");
  const alertBar = document.getElementById("burn-alert");

  if ((rate && rate > 0) || assignCount > 0 || activeCount > 0) {
    pill.className = "status-pill pill-danger";
    pill.textContent = "计费运行中";
    const leftTxt = usage.est_hours_left ? ` · 按当前速率约可续航 ${usage.est_hours_left} 小时` : "";
    burnHint.textContent = `后端活跃分配: ${assignCount} 个${leftTxt}`;
    alertBar.style.display = "flex";
    document.getElementById("burn-alert-text").textContent =
      `当前有 ${Math.max(activeCount, assignCount)} 个在线 Colab 实例，实时速率 ${(rate || 0).toFixed(2)} CU/hr，用完请及时释放。`;
  } else {
    pill.className = "status-pill pill-safe";
    pill.textContent = "零空转安全";
    burnHint.textContent = "后端活跃分配: 0 个 · 当前未产生任何算力扣费";
    alertBar.style.display = "none";
  }

  // API Channel dots (if ccu-info succeeded via tunnel, reflect Tunnel OK immediately)
  const inferredTunnel = acc.tunnel_api_ok !== null && acc.tunnel_api_ok !== undefined
    ? acc.tunnel_api_ok
    : (usage.ok ? true : null);
  setApiIndicator("tunnel", inferredTunnel);
  setApiIndicator("public", acc.public_api_ok);

  // Entitlement stats
  document.getElementById("stat-gpu-elig").textContent = `${summary.gpu_eligible ?? 0}/${summary.gpu_total ?? 5}`;
  document.getElementById("stat-highvram-elig").textContent = `${summary.high_vram_eligible ?? 0}/3`;
  document.getElementById("stat-tpu-elig").textContent = `${summary.tpu_eligible ?? 0}/${summary.tpu_total ?? 2}`;
  document.getElementById("stat-active-count").textContent = `${activeCount}`;
  document.getElementById("last-updated-at").textContent = data.fetched_at || "--";
}

function setApiIndicator(kind, val) {
  const led = document.getElementById(`led-${kind}`);
  const text = document.getElementById(`val-${kind}`);
  if (val === true) {
    led.className = "led led-safe";
    text.textContent = "OK";
    text.style.color = "#6ee7b7";
  } else if (val === false) {
    led.className = "led led-danger";
    text.textContent = "FAIL";
    text.style.color = "#fda4af";
  } else {
    led.className = "led led-muted";
    text.textContent = "未测";
    text.style.color = "";
  }
}

async function checkAccountApis() {
  const btn = document.getElementById("btn-test-api");
  btn.textContent = "检测中...";
  btn.disabled = true;
  try {
    const acc = await apiFetch("/api/colab/account?check_apis=true&force=true");
    if (state.overview) {
      state.overview.account = acc;
      renderHeader(state.overview);
      renderTelemetryDeck(state.overview);
      renderRawBox();
    }
    toast(
      `API 检测完成: Tunnel ${acc.tunnel_api_ok ? "OK" : "FAIL"} | Public ${acc.public_api_ok ? "OK" : "FAIL"}`,
      acc.tunnel_api_ok ? "ok" : "warn"
    );
  } catch (err) {
    toast(`账号/API 检测失败: ${err.message}`, "err");
  } finally {
    btn.textContent = "测连通";
    btn.disabled = false;
  }
}

/* ---------------- Active Sessions ---------------- */

function renderSessions(sessions) {
  const container = document.getElementById("sessions-container");
  const badge = document.getElementById("sessions-count-badge");
  badge.textContent = String(sessions.length);

  if (!sessions.length) {
    container.innerHTML = `
      <div class="empty-safe-bar">
        <div class="empty-safe-left">
          <span class="led led-safe"></span>
          <span>当前没有运行中的 Colab 实例（0.00 CU/hr 零空转状态）。需要算力时可在下方矩阵点击「实测库存」或「启动实例」。</span>
        </div>
        <span class="mono muted-xs">colab sessions: empty</span>
      </div>
    `;
    return;
  }

  container.innerHTML = `<div class="sessions-list">${sessions.map(renderSessionCard).join("")}</div>`;
}

function renderSessionCard(s) {
  const isOrphan = Boolean(s.is_orphan);
  const hw = s.hardware_info;
  let hwBlock = "";

  if (hw) {
    const gpu = (hw.gpus && hw.gpus[0]) || null;
    const gpuPct = gpu && gpu.vram_total_mb ? Math.min(100, Math.round(((gpu.vram_used_mb || 0) / gpu.vram_total_mb) * 100)) : 0;
    const ramPct = hw.ram_total_gb ? Math.min(100, Math.round(((hw.ram_used_gb || 0) / hw.ram_total_gb) * 100)) : 0;
    const diskPct = hw.disk_total_gb ? Math.min(100, Math.round(((hw.disk_used_gb || 0) / hw.disk_total_gb) * 100)) : 0;

    hwBlock = `
      <div class="hw-inspect-box">
        ${gpu ? `
          <div class="hw-bar-row">
            <div class="hw-bar-label">
              <span>${esc(gpu.name)} (驱动 ${esc(gpu.driver || "-")}${gpu.temp_c != null ? ` · ${gpu.temp_c}C` : ""})</span>
              <span>${Math.round(gpu.vram_used_mb || 0)} / ${Math.round(gpu.vram_total_mb || 0)} MiB</span>
            </div>
            <div class="hw-bar-track"><div class="hw-bar-fill" style="width:${gpuPct}%"></div></div>
          </div>
        ` : ""}
        ${hw.ram_total_gb ? `
          <div class="hw-bar-row">
            <div class="hw-bar-label">
              <span>系统内存 RAM (${hw.cpu_cores || "?"} vCPU)</span>
              <span>${hw.ram_used_gb} / ${hw.ram_total_gb} GB</span>
            </div>
            <div class="hw-bar-track"><div class="hw-bar-fill" style="width:${ramPct}%"></div></div>
          </div>
        ` : ""}
        ${hw.disk_total_gb ? `
          <div class="hw-bar-row">
            <div class="hw-bar-label">
              <span>/content 磁盘空间</span>
              <span>剩余 ${hw.disk_free_gb} GB / 共 ${hw.disk_total_gb} GB</span>
            </div>
            <div class="hw-bar-track"><div class="hw-bar-fill" style="width:${diskPct}%"></div></div>
          </div>
        ` : ""}
        <div class="muted-xs mono">体检时间: ${esc(hw.checked_at || "")}</div>
      </div>
    `;
  }

  return `
    <article class="session-card ${isOrphan ? "orphan" : ""}">
      <div class="session-top">
        <div>
          <div class="session-name">
            <span class="led ${isOrphan ? "led-danger" : "led-amber"} pulse"></span>
            <span>${isOrphan ? "[?] 远端孤儿实例" : esc(s.name)}</span>
          </div>
          <div class="session-endpoint">${esc(s.endpoint)}</div>
        </div>
        <span class="status-pill ${s.status && s.status.startsWith("BUSY") ? "pill-warn" : "pill-safe"}">${esc(s.status || "ACTIVE")}</span>
      </div>

      <div class="session-tags">
        <span class="tag-chip hw">${esc(s.hardware)}</span>
        <span class="tag-chip">${esc(s.shape)}</span>
        <span class="tag-chip">${esc(s.variant)}</span>
        ${s.last_execution ? `<span class="tag-chip">上次执行: ${esc(s.last_execution)}</span>` : ""}
      </div>

      ${hwBlock}

      ${isOrphan ? `
        <div class="muted-xs">
          该实例不在本地 sessions.json 中（可能由网页端或其他机器启动）。如需释放，请前往 <a class="text-link" href="https://colab.research.google.com/" target="_blank" rel="noopener">Colab 网页端 · 管理会话</a> 终止。
        </div>
      ` : `
        <div class="session-actions">
          <button class="btn btn-xs btn-secondary" onclick="inspectSession('${esc(s.name)}', this)">硬件体检</button>
          <button class="btn btn-xs btn-secondary" onclick="openSessionWeb('${esc(s.name)}')">网页打开 ↗</button>
          <button class="btn btn-xs btn-secondary" onclick="restartKernel('${esc(s.name)}', this)">重启内核</button>
          <button class="btn btn-xs btn-secondary" onclick="copyText('colab ssh -s ${esc(s.name)}', 'SSH 命令已复制')">复制 SSH</button>
          <button class="btn btn-xs btn-danger" style="margin-left:auto;" onclick="stopSingleSession('${esc(s.name)}', this)">停止释放</button>
        </div>
      `}
    </article>
  `;
}

async function inspectSession(name, btn) {
  const old = btn.textContent;
  btn.textContent = "体检中...";
  btn.disabled = true;
  try {
    const res = await apiFetch(`/api/colab/sessions/${encodeURIComponent(name)}/inspect`, { method: "POST" });
    if (res.ok) {
      toast(`${name} 硬件体检完成: ${res.hardware.summary || "已获取参数"}`, "ok");
      await refreshOverview(false);
    } else {
      toast(`体检失败: ${res.error || "未知错误"}`, "err");
    }
  } catch (err) {
    toast(`体检出错: ${err.message}`, "err");
  } finally {
    btn.textContent = old;
    btn.disabled = false;
  }
}

async function openSessionWeb(name) {
  try {
    const res = await apiFetch(`/api/colab/sessions/${encodeURIComponent(name)}/url`);
    if (res.ok && res.url) {
      window.open(res.url, "_blank", "noopener");
      toast(`已在新标签页打开 ${name}`, "ok");
    } else {
      toast(`获取连接 URL 失败: ${res.error || "未知错误"}`, "err");
    }
  } catch (err) {
    toast(`获取 URL 失败: ${err.message}`, "err");
  }
}

async function restartKernel(name, btn) {
  const old = btn.textContent;
  btn.textContent = "重启中...";
  btn.disabled = true;
  try {
    const res = await apiFetch(`/api/colab/sessions/${encodeURIComponent(name)}/restart-kernel`, { method: "POST" });
    toast(res.ok ? `已重启 ${name} 内核` : `重启失败: ${res.message}`, res.ok ? "ok" : "err");
    await refreshOverview(false);
  } catch (err) {
    toast(`重启失败: ${err.message}`, "err");
  } finally {
    btn.textContent = old;
    btn.disabled = false;
  }
}

async function stopSingleSession(name, btn) {
  if (!confirm(`确认立即停止并释放实例「${name}」？`)) return;
  const old = btn.textContent;
  btn.textContent = "释放中...";
  btn.disabled = true;
  try {
    const res = await apiFetch(`/api/colab/sessions/${encodeURIComponent(name)}/stop`, { method: "POST" });
    toast(res.ok ? `已释放实例 ${name}` : `停止失败: ${res.message}`, res.ok ? "ok" : "err");
    await refreshOverview(false);
  } catch (err) {
    toast(`停止失败: ${err.message}`, "err");
  } finally {
    btn.textContent = old;
    btn.disabled = false;
  }
}

async function stopAllSessions() {
  const activeCount = (state.overview && state.overview.sessions ? state.overview.sessions.length : 0);
  const promptText = activeCount > 0
    ? `确认立即停止全部 ${activeCount} 个在线实例并释放算力？`
    : "当前列表为空，仍要执行一次 `colab stop --all` 确认清空吗？";
  if (!confirm(promptText)) return;

  const btn = document.getElementById("btn-stop-all");
  btn.disabled = true;
  try {
    const res = await apiFetch("/api/colab/sessions/stop-all", { method: "POST" });
    toast(res.message || "已执行 colab stop --all", res.ok ? "ok" : "warn");
    await refreshOverview(false);
  } catch (err) {
    toast(`执行失败: ${err.message}`, "err");
  } finally {
    btn.disabled = false;
  }
}

/* ---------------- Resource Matrix ---------------- */

function setResourceFilter(filter) {
  state.filter = filter;
  document.querySelectorAll("#resource-filter-tabs .seg-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.filter === filter);
  });
  renderMatrix();
}

function renderMatrix() {
  const grid = document.getElementById("resource-grid");
  const resources = (state.overview && state.overview.resources) || [];
  if (!resources.length) {
    grid.innerHTML = `<div class="muted-xs">暂无资源数据</div>`;
    return;
  }

  const filtered = resources.filter((r) => {
    if (state.filter === "highvram") return Boolean(r.recommended_high_vram);
    if (state.filter === "gpu") return r.kind === "gpu";
    if (state.filter === "tpu") return r.kind === "tpu";
    if (state.filter === "cpu") return r.kind === "cpu";
    return true;
  });

  const highMem = isGlobalHighMem();
  grid.innerHTML = filtered.map((r) => renderResourceCard(r, highMem)).join("");
}

function renderResourceCard(r, highMem) {
  const isProbing = state.probingAcc === r.id;
  const eligClass = r.eligible === true ? "elig-yes" : (r.eligible === false ? "elig-no" : "elig-unknown");
  const eligText = r.eligible === true ? "账号已开通" : (r.eligible === false ? "未开通" : "权限未知");

  const cardClasses = ["res-card"];
  if (r.recommended_high_vram) cardClasses.push("is-highvram");
  if (r.kind === "tpu") cardClasses.push("is-tpu");
  if (r.eligible === false) cardClasses.push("is-ineligible");

  const cmd = buildCliCommand(r.id, `${r.id.toLowerCase()}_work`, highMem);
  const shapeText = r.high_mem_supported
    ? (highMem ? "将申请 High-RAM" : "支持 --high-mem")
    : "固定单规格 (忽略 --high-mem)";

  let probeHtml = "";
  const lp = r.last_probe;
  if (isProbing) {
    probeHtml = `
      <div class="probe-box probing">
        <div class="probe-box-head">
          <span>正在实测此刻库存...</span>
          <span class="mono">自动释放保护</span>
        </div>
        <div>正在通过 colab new 尝试分配并读取硬件信息</div>
      </div>
    `;
  } else if (lp) {
    const ok = Boolean(lp.available);
    const label = ok
      ? `此刻有现货 · ${lp.alloc_sec || lp.total_sec}s`
      : (lp.status === "busy_or_capacity" ? "暂时无货 / 412 限流" : lp.status === "timeout" ? "排队超时 / 紧缺" : "暂不可分配");
    probeHtml = `
      <div class="probe-box ${ok ? "available" : "unavailable"}">
        <div class="probe-box-head">
          <span>${esc(label)}</span>
          <span class="mono">${esc((lp.checked_at || "").slice(11))}</span>
        </div>
        ${lp.hardware_summary ? `<div class="probe-hw-line">${esc(lp.hardware_summary)}</div>` : ""}
        <div>${esc(lp.message || "")}</div>
      </div>
    `;
  } else {
    probeHtml = `
      <div class="probe-box">
        <div class="probe-box-head">
          <span>尚未实测此刻库存</span>
          <span class="mono">按需探测</span>
        </div>
        <div>${r.eligible === true ? "账号具备该规格权限，点击下方「实测库存」可验证机房现货" : "当前账号 ccu-info 未列出该规格"}</div>
      </div>
    `;
  }

  return `
    <article class="${cardClasses.join(" ")}">
      <div class="res-top">
        <div>
          <div class="res-code-row">
            <span class="res-code">${esc(r.short_name)}</span>
            ${r.recommended_high_vram ? `<span class="rec-badge">48G+ 推荐</span>` : ""}
            ${r.active_count > 0 ? `<span class="active-badge">运行中 x${r.active_count}</span>` : ""}
          </div>
          <div class="res-model">${esc(r.display_name)} · ${esc(r.architecture)}</div>
        </div>
        <span class="elig-badge ${eligClass}">
          <span class="led ${r.eligible === true ? "led-safe" : (r.eligible === false ? "led-danger" : "led-muted")}"></span>
          <span>${eligText}</span>
        </span>
      </div>

      <div class="res-specs">
        <div class="spec-cell">
          <div class="spec-k">显存 / HBM</div>
          <div class="spec-v">${esc(r.vram_label)}</div>
        </div>
        <div class="spec-cell">
          <div class="spec-k">参考消耗</div>
          <div class="spec-v">${esc(r.est_rate_hint)}</div>
        </div>
        <div class="spec-cell" style="grid-column: 1 / -1;">
          <div class="spec-k">内存形态</div>
          <div class="spec-v">${esc(shapeText)}</div>
        </div>
      </div>

      <div class="res-usecase">${esc(r.use_cases)}</div>

      ${probeHtml}

      <div class="res-actions">
        <button class="btn btn-xs btn-secondary btn-probe-card"
                onclick="probeSingle('${esc(r.id)}')"
                ${state.probingAcc || state.batchJobId ? "disabled" : ""}>
          ${isProbing ? "探测中..." : "实测库存"}
        </button>
        <button class="btn btn-xs btn-primary"
                onclick="openLaunchModal('${esc(r.id)}')"
                ${r.eligible === false ? "title='账号 ccu-info 未显示该规格，尝试启动可能被拒绝'" : ""}>
          启动
        </button>
        <button class="btn btn-xs btn-secondary" onclick="copyText('${esc(cmd)}', '已复制启动命令')" title="${esc(cmd)}">
          CLI
        </button>
      </div>
    </article>
  `;
}

/* ---------------- Single & Batch Live Capacity Probes ---------------- */

async function probeSingle(acc) {
  if (state.probingAcc || state.batchJobId) {
    toast("已有探测任务在运行，请稍候", "warn");
    return;
  }
  state.probingAcc = acc;
  renderMatrix();
  toast(`开始实测 ${acc} 库存（测完自动 stop 释放）...`, "warn");

  try {
    const rec = await apiFetch("/api/colab/probe", {
      method: "POST",
      body: JSON.stringify({
        accelerator: acc,
        high_mem: isGlobalHighMem(),
        timeout_sec: 35,
        inspect_hardware: true,
      }),
    });
    toast(
      rec.available
        ? `${acc} 此刻有现货! ${rec.hardware_summary || ""}（已自动释放）`
        : `${acc} 探测结果: ${rec.message}`,
      rec.available ? "ok" : "warn"
    );
  } catch (err) {
    toast(`${acc} 探测失败: ${err.message}`, "err");
  } finally {
    state.probingAcc = null;
    await refreshOverview(false);
  }
}

async function startBatchProbe(accelerators) {
  if (state.probingAcc || state.batchJobId) {
    toast("已有探测任务正在执行中", "warn");
    return;
  }
  try {
    const job = await apiFetch("/api/colab/probe/batch", {
      method: "POST",
      body: JSON.stringify({
        accelerators,
        high_mem: isGlobalHighMem(),
        timeout_sec: 35,
        inspect_hardware: true,
      }),
    });
    state.batchJobId = job.job_id;
    renderBatchPanel(job);
    pollBatchJob(job.job_id);
  } catch (err) {
    toast(`启动批量探测失败: ${err.message}`, "err");
  }
}

function pollBatchJob(jobId) {
  clearInterval(state.batchPollTimer);
  state.batchPollTimer = setInterval(async () => {
    try {
      const job = await apiFetch(`/api/colab/probe/batch/${encodeURIComponent(jobId)}`);
      state.probingAcc = job.state === "running" ? job.current_target : null;
      renderBatchPanel(job);
      await refreshOverview(false);

      if (job.state !== "running") {
        clearInterval(state.batchPollTimer);
        state.batchPollTimer = null;
        state.batchJobId = null;
        state.probingAcc = null;
        renderMatrix();
        toast("批量库存探测已完成，所有测试实例均已自动释放", "ok");
      }
    } catch {
      clearInterval(state.batchPollTimer);
      state.batchPollTimer = null;
      state.batchJobId = null;
    }
  }, 2200);
}

function renderBatchPanel(job) {
  const panel = document.getElementById("batch-panel");
  panel.style.display = "flex";

  const isRunning = job.state === "running";
  const led = document.getElementById("batch-led");
  led.className = isRunning ? "led led-amber pulse" : (job.state === "completed" ? "led led-safe" : "led led-danger");

  const doneCount = (job.results || []).length;
  const totalCount = (job.targets || []).length;
  document.getElementById("batch-title").textContent = isRunning
    ? `串行实测中: ${job.current_target || "..."}`
    : (job.state === "cancelled" ? "批量实测已中止" : "批量实测已完成");
  document.getElementById("batch-progress").textContent = `${doneCount}/${totalCount}`;

  document.getElementById("btn-cancel-batch").style.display = isRunning ? "inline-flex" : "none";
  document.getElementById("btn-hide-batch").style.display = isRunning ? "none" : "inline-flex";

  const logEl = document.getElementById("batch-log");
  logEl.textContent = (job.logs || []).join("\n");
  logEl.scrollTop = logEl.scrollHeight;
}

async function cancelBatchProbe() {
  if (!state.batchJobId) return;
  try {
    await apiFetch(`/api/colab/probe/batch/${encodeURIComponent(state.batchJobId)}/cancel`, { method: "POST" });
    toast("已发送中止信号，当前正在测的规格释放后即停止", "warn");
  } catch (err) {
    toast(`中止失败: ${err.message}`, "err");
  }
}

function hideBatchPanel() {
  document.getElementById("batch-panel").style.display = "none";
}

/* ---------------- Launch Persistent Session Modal ---------------- */

function openLaunchModal(acc = "H100") {
  const modal = document.getElementById("launch-modal");
  document.getElementById("launch-acc").value = acc;
  document.getElementById("launch-name").value = `${acc.toLowerCase()}_work`;
  document.getElementById("launch-high-mem").checked = isGlobalHighMem();
  updateLaunchPreview();
  modal.style.display = "grid";
}

function closeLaunchModal() {
  document.getElementById("launch-modal").style.display = "none";
}

function updateLaunchPreview() {
  const acc = document.getElementById("launch-acc").value;
  const name = document.getElementById("launch-name").value.trim() || `${acc.toLowerCase()}_work`;
  const hmCheckbox = document.getElementById("launch-high-mem");
  const hmHint = document.getElementById("launch-high-mem-hint");

  if (HIGH_MEM_IGNORED.has(acc)) {
    hmCheckbox.disabled = true;
    hmHint.textContent = `${acc} 仅提供单一固定规格，CLI 自动忽略 --high-mem`;
  } else {
    hmCheckbox.disabled = false;
    hmHint.textContent = "";
  }
  document.getElementById("launch-cmd-preview").textContent = buildCliCommand(acc, name, hmCheckbox.checked);
}

async function submitLaunchSession() {
  const acc = document.getElementById("launch-acc").value;
  const name = document.getElementById("launch-name").value.trim();
  const highMem = document.getElementById("launch-high-mem").checked;
  const btn = document.getElementById("btn-confirm-launch");

  btn.disabled = true;
  btn.textContent = "分配中 (约 5-25s)...";
  try {
    const res = await apiFetch("/api/colab/sessions/launch", {
      method: "POST",
      body: JSON.stringify({
        accelerator: acc,
        session_name: name || null,
        high_mem: highMem,
      }),
    });
    if (res.ok) {
      toast(res.message || `实例 ${res.session} 已启动`, "ok");
      closeLaunchModal();
      await refreshOverview(false);
    } else {
      toast(`启动失败 (${res.status_code || "ERR"}): ${res.message}`, "err");
    }
  } catch (err) {
    toast(`启动失败: ${err.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "确认启动实例";
  }
}

/* ---------------- History Logs & Raw Inspector ---------------- */

async function loadHistoryList() {
  const container = document.getElementById("history-pills");
  try {
    const res = await apiFetch("/api/colab/logs");
    const list = res.sessions || [];
    if (!list.length) {
      container.innerHTML = `<span class="muted-xs">暂无本地历史会话日志</span>`;
      return;
    }
    container.innerHTML = list
      .map(
        (name) =>
          `<button class="hist-pill ${state.selectedHistory === name ? "active" : ""}" onclick="loadHistoryDetail('${esc(name)}')">${esc(name)}</button>`
      )
      .join("");
    if (!state.selectedHistory && list.length) {
      loadHistoryDetail(list[list.length - 1]);
    }
  } catch (err) {
    container.innerHTML = `<span class="muted-xs">读取失败: ${esc(err.message)}</span>`;
  }
}

async function loadHistoryDetail(name) {
  state.selectedHistory = name;
  document.querySelectorAll(".hist-pill").forEach((el) => {
    el.classList.toggle("active", el.textContent === name);
  });
  const box = document.getElementById("history-log-box");
  box.textContent = `正在读取 ${name} 的日志...`;
  try {
    const res = await apiFetch(`/api/colab/logs/${encodeURIComponent(name)}?limit=50`);
    box.textContent = (res.events && res.events.length)
      ? res.events.join("\n")
      : `会话 ${name} 暂无事件记录。`;
  } catch (err) {
    box.textContent = `读取日志失败: ${err.message}`;
  }
}

function switchRawTab(tab) {
  state.rawTab = tab;
  document.querySelectorAll("#raw-tabs .mini-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.raw === tab);
  });
  renderRawBox();
}

function renderRawBox() {
  const box = document.getElementById("raw-output-box");
  const d = state.overview;
  if (!d) return;

  if (state.rawTab === "ccu") {
    box.textContent = d.usage && d.usage.raw_ccu_json
      ? JSON.stringify(d.usage.raw_ccu_json, null, 2)
      : "未从 colab --logtostderr usage 捕获到 JSON body。";
  } else if (state.rawTab === "usage") {
    box.textContent = (d.usage && d.usage.raw_stdout) || "(空)";
  } else if (state.rawTab === "sessions") {
    const sr = d.sessions_raw || {};
    box.textContent = `[colab sessions]\n${sr.sessions || "(空)"}\n\n[colab status]\n${sr.status || "(空)"}`;
  } else if (state.rawTab === "whoami") {
    const acc = d.account || {};
    box.textContent = [acc.raw_whoami || "(未加载)", acc.raw_api ? `\n[test-public-api]\n${acc.raw_api}` : ""].join("\n").trim();
  }
}

/* ---------------- Auto Refresh & Boot ---------------- */

function setAutoRefresh(secStr) {
  clearInterval(state.autoRefreshTimer);
  state.autoRefreshTimer = null;
  const sec = Number(secStr);
  if (sec > 0) {
    state.autoRefreshTimer = setInterval(() => {
      if (!state.probingAcc && !state.batchJobId) {
        refreshOverview(false);
      }
    }, sec * 1000);
    toast(`已开启每 ${sec} 秒自动刷新只读状态`, "ok");
  }
}

async function restoreBatchIfAny() {
  try {
    const res = await apiFetch("/api/colab/probe/batch/latest");
    if (res && res.job) {
      renderBatchPanel(res.job);
      if (res.job.state === "running") {
        state.batchJobId = res.job.job_id;
        pollBatchJob(res.job.job_id);
      }
    }
  } catch {
    // ignore
  }
}

document.addEventListener("DOMContentLoaded", () => {
  refreshOverview(false);
  loadHistoryList();
  restoreBatchIfAny();
});
