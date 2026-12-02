// 创作工作台 · 极简版交互逻辑 (app.js)

const state = {
  dashboard: null,
  projects: [],
  statusFilter: 'published',
  platformFilter: '',
  quickPlatform: 'shipinhao',
  refIds: new Set(JSON.parse(localStorage.getItem('studio_ref_ids') || '[]')),
  currentDetail: null,
  detailActiveDoc: '',
  importRows: [],
  editorCurrentProjectId: '',
  editorCurrentFilePath: '',
  benchmarks: [],
  currentBench: null,
  benchFilter: '',
  benchCatFilter: '',
  fuseBenchIds: new Set(),
  pendingDeleteProjectIds: [],
  worksBatchMode: false,
  selectedProjectIds: new Set(),
  lastVisibleProjectIds: [],
  benchBatchMode: false,
  selectedBenchIds: new Set(),
  lastVisibleBenchIds: [],
  feishu: {
    loaded: false,
    connected: false,
    user_name: '',
    folder_token: '',
    folder_name: '',
    folder_url: '',
    include_storyboard: false,
    folders: [],
  },
};

const CHECK_SVG = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none"><path d="M3.5 8.5L6.5 11.5L12.5 4.5" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function fmtNum(n) {
  const num = Number(n || 0);
  if (!num) return '0';
  if (num >= 10000) return (num / 10000).toFixed(1).replace(/\.0$/, '') + '万';
  return num.toLocaleString('zh-CN');
}

function fmtDur(sec) {
  if (sec === null || sec === undefined || isNaN(sec)) return '';
  const s = Math.round(Number(sec));
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

function mediaUrl(relPath) {
  if (!relPath) return '';
  return '/media/' + relPath.split('/').map(encodeURIComponent).join('/');
}

function toast(msg, isError = false) {
  const box = document.getElementById('toasts');
  const el = document.createElement('div');
  el.className = 'toast' + (isError ? ' error' : '');
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3000);
}

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `请求失败 (${res.status})`);
  return data;
}

function saveRefState() {
  localStorage.setItem('studio_ref_ids', JSON.stringify([...state.refIds]));
  const n = state.refIds.size;
  const countEl = document.getElementById('top-ref-count');
  const pillEl = document.getElementById('top-ref-pill');
  const studioCountEl = document.getElementById('studio-ref-count');
  if (countEl) countEl.textContent = n;
  if (pillEl) pillEl.classList.toggle('has-items', n > 0);
  if (studioCountEl) studioCountEl.textContent = n;
}

function toggleRef(projectId) {
  if (state.refIds.has(projectId)) {
    state.refIds.delete(projectId);
    toast('已移出参考篮');
  } else {
    state.refIds.add(projectId);
    toast('已加入参考篮');
  }
  saveRefState();
  renderWorks();
  renderStudioRefs();
  if (state.currentDetail && state.currentDetail.id === projectId) {
    updateDetailRefBtn();
  }
}

function clearRefs() {
  state.refIds.clear();
  saveRefState();
  renderWorks();
  renderStudioRefs();
  toast('已清空参考篮');
}

function openLightbox(src) {
  document.getElementById('lightbox-img').src = src;
  document.getElementById('lightbox').classList.add('open');
}

// ---------------- Navigation ----------------

function switchView(viewName) {
  document.querySelectorAll('.nav-tab').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.view === viewName);
  });
  document.querySelectorAll('.view-section').forEach(sec => {
    sec.classList.toggle('active', sec.id === `view-${viewName}`);
  });
  if (viewName === 'remix') {
    loadBenchmarks();
    pollBenchJobs();
    loadFeishuState(false);
  } else if (viewName === 'studio') {
    renderStudioRefs();
    populateEditorSelectors();
  } else if (viewName === 'metrics') {
    renderQuickMetricsTable();
  } else if (viewName === 'playbook') {
    loadPlaybook();
    renderTemplatesTable();
  }
}

document.querySelectorAll('.nav-tab').forEach(btn => {
  btn.addEventListener('click', () => switchView(btn.dataset.view));
});

async function refreshAll() {
  try {
    const [dash, list] = await Promise.all([
      api('/api/dashboard'),
      api('/api/projects?sort_by=date'),
    ]);
    state.dashboard = dash;
    state.projects = list.items || [];
    const valid = new Set(state.projects.map(p => p.id));
    for (const id of [...state.refIds]) {
      if (!valid.has(id)) state.refIds.delete(id);
    }
    saveRefState();
    renderSummaryStrip();
    renderWorks();
    renderStudioRefs();
    populateCloneTemplates();
    populateEditorSelectors();
    renderQuickMetricsTable();
    renderTemplatesTable();
  } catch (e) {
    toast('加载失败：' + e.message, true);
  }
}

async function triggerScan() {
  const btn = document.getElementById('btn-scan');
  btn.disabled = true;
  btn.textContent = '同步中...';
  try {
    const res = await api('/api/scan', { method: 'POST' });
    await refreshAll();
    toast(`同步完成：新增 ${res.added}，更新 ${res.updated}`);
  } catch (e) {
    toast('同步失败：' + e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = '同步目录';
  }
}

// ---------------- VIEW 1: Works Library ----------------

function renderSummaryStrip() {
  const st = state.dashboard?.stats || {};
  const pubCount = state.projects.filter(p => p.status === 'published').length;
  const draftCount = state.projects.length - pubCount;
  const cPub = document.getElementById('cnt-pub');
  const cDraft = document.getElementById('cnt-draft');
  const cAll = document.getElementById('cnt-all');
  if (cPub) cPub.textContent = pubCount;
  if (cDraft) cDraft.textContent = draftCount;
  if (cAll) cAll.textContent = state.projects.length;

  const items = [
    { label: '已发布', val: `${pubCount} / ${state.projects.length}` },
    { label: '视频号播放', val: fmtNum(st.total_sph_views || 0) },
    { label: '公众号阅读', val: fmtNum(st.total_gzh_reads || 0) },
    { label: '666 线索', val: fmtNum(st.total_leads_666 || 0) },
  ];
  document.getElementById('summary-strip').innerHTML = items.map((it, idx) => `
    ${idx > 0 ? '<div class="metric-divider"></div>' : ''}
    <div class="metric-item">
      <span class="metric-label">${esc(it.label)}</span>
      <span class="metric-num">${esc(it.val)}</span>
    </div>
  `).join('');
}

function setStatusFilter(st) {
  state.statusFilter = st;
  document.querySelectorAll('#status-seg .seg-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.status === st);
  });
  renderWorks();
}

function setPlatformFilter(plat) {
  state.platformFilter = plat;
  document.querySelectorAll('#plat-seg .seg-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.plat === plat);
  });
  renderWorks();
}

function renderWorks() {
  const q = (document.getElementById('kb-search')?.value || '').trim().toLowerCase();
  const sortBy = document.getElementById('kb-sort')?.value || 'date';
  let list = [...state.projects];

  if (state.statusFilter === 'published') {
    list = list.filter(p => p.status === 'published');
  } else if (state.statusFilter === 'draft') {
    list = list.filter(p => p.status !== 'published');
  }
  if (state.platformFilter) {
    list = list.filter(p => (p.platforms || []).includes(state.platformFilter));
  }
  if (q) {
    list = list.filter(p =>
      p.title.toLowerCase().includes(q) ||
      p.id.toLowerCase().includes(q) ||
      p.style_tag.toLowerCase().includes(q) ||
      p.hook.toLowerCase().includes(q) ||
      p.review_notes.toLowerCase().includes(q) ||
      p.script_excerpt.toLowerCase().includes(q)
    );
  }

  list.sort((a, b) => {
    if (sortBy === 'views') return (b.shipinhao_views - a.shipinhao_views) || b.date.localeCompare(a.date);
    if (sortBy === 'reads') return (b.gongzhonghao_reads - a.gongzhonghao_reads) || b.date.localeCompare(a.date);
    if (sortBy === 'leads') return (b.leads_666 - a.leads_666) || b.date.localeCompare(a.date);
    if (sortBy === 'starred') return (Number(b.starred) - Number(a.starred)) || (b.total_exposure - a.total_exposure);
    return b.date.localeCompare(a.date) || b.id.localeCompare(a.id);
  });

  const grid = document.getElementById('works-grid');
  const validProjectIds = new Set(state.projects.map(p => p.id));
  for (const id of [...state.selectedProjectIds]) {
    if (!validProjectIds.has(id)) state.selectedProjectIds.delete(id);
  }
  state.lastVisibleProjectIds = list.map(p => p.id);
  updateWorksBatchBar();

  if (!list.length) {
    grid.innerHTML = '<div style="grid-column:1/-1; text-align:center; color:var(--ink-3); padding:64px 0;">当前筛选下暂无作品</div>';
    return;
  }

  grid.innerHTML = list.map(p => {
    const isRef = state.refIds.has(p.id);
    const isPub = p.status === 'published';
    const isSel = state.selectedProjectIds.has(p.id);
    const nextStatus = isPub ? 'draft' : 'published';
    const mainVid = p.videos?.[0];
    const coverHtml = p.cover_path
      ? `<img src="${mediaUrl(p.cover_path)}" alt="" loading="lazy" />`
      : `<div class="work-cover-empty">${esc(p.style_tag)}</div>`;

    let statText = '';
    if (p.shipinhao_views > 0 && p.gongzhonghao_reads > 0) {
      statText = `播放 ${fmtNum(p.shipinhao_views)} · 阅读 ${fmtNum(p.gongzhonghao_reads)}`;
    } else if (p.shipinhao_views > 0) {
      statText = `播放 ${fmtNum(p.shipinhao_views)}` + (p.leads_666 ? ` · 666:${p.leads_666}` : '');
    } else if (p.gongzhonghao_reads > 0) {
      statText = `阅读 ${fmtNum(p.gongzhonghao_reads)}`;
    }

    const cardClick = state.worksBatchMode
      ? `toggleSelectProject('${esc(p.id)}')`
      : `openDetailModal('${esc(p.id)}')`;

    return `
      <article class="work-card ${isRef ? 'is-ref' : ''} ${isPub ? '' : 'is-draft'} ${state.worksBatchMode && isSel ? 'is-selected' : ''}" onclick="${cardClick}">
        <div class="work-cover">
          ${coverHtml}
          ${state.worksBatchMode ? `<span class="batch-check ${isSel ? 'checked' : ''}">${isSel ? CHECK_SVG : ''}</span>` : ''}
          <button class="cover-star ${p.starred ? 'starred' : ''}" title="星标" onclick="event.stopPropagation(); toggleStar('${esc(p.id)}', ${!p.starred})">★</button>
          ${mainVid ? `<span class="cover-dur">${fmtDur(mainVid.duration_sec) || '视频'}</span>` : ''}
        </div>
        <div class="work-body">
          <h3 class="work-title">${esc(p.title)}</h3>
          <div class="work-meta">${esc(p.date)} · ${esc(p.style_tag)}</div>
          <div class="work-footer">
            <div style="display:flex; align-items:center; gap:8px; min-width:0;">
              <button class="status-btn ${isPub ? 'published' : ''}" title="点击切换发布状态" onclick="event.stopPropagation(); toggleStatus('${esc(p.id)}', '${nextStatus}')">
                <span class="status-dot"></span>${isPub ? '已发布' : '未发布'}
              </button>
              ${statText ? `<span class="work-stat">${esc(statText)}</span>` : ''}
            </div>
            <div class="card-actions">
              <button class="ref-link ${isRef ? 'active' : ''}" onclick="event.stopPropagation(); toggleRef('${esc(p.id)}')">
                ${isRef ? '已参考' : '+ 参考'}
              </button>
              <button class="card-del-btn" title="删除作品" onclick="event.stopPropagation(); openDeleteProjectModal('${esc(p.id)}')">删除</button>
            </div>
          </div>
        </div>
      </article>
    `;
  }).join('');
}

async function toggleStatus(projectId, nextStatus) {
  try {
    await api(`/api/projects/${encodeURIComponent(projectId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status: nextStatus }),
    });
    if (state.currentDetail && state.currentDetail.id === projectId) {
      state.currentDetail.status = nextStatus;
      updateDetailStatusBtn();
    }
    await refreshAll();
    toast(nextStatus === 'published' ? '已设为「已发布」' : '已设为「未发布」');
  } catch (e) {
    toast(e.message, true);
  }
}

async function toggleStar(projectId, nextVal) {
  try {
    await api(`/api/projects/${encodeURIComponent(projectId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ starred: nextVal }),
    });
    await refreshAll();
    toast(nextVal ? '已标星' : '已取消星标');
  } catch (e) {
    toast(e.message, true);
  }
}

function toggleWorksBatchMode(forceVal) {
  state.worksBatchMode = typeof forceVal === 'boolean' ? forceVal : !state.worksBatchMode;
  if (!state.worksBatchMode) state.selectedProjectIds.clear();
  renderWorks();
}

function toggleSelectProject(pid) {
  if (state.selectedProjectIds.has(pid)) state.selectedProjectIds.delete(pid);
  else state.selectedProjectIds.add(pid);
  renderWorks();
}

function selectAllVisibleWorks() {
  state.lastVisibleProjectIds.forEach(id => state.selectedProjectIds.add(id));
  renderWorks();
}

function clearSelectedWorks() {
  state.selectedProjectIds.clear();
  renderWorks();
}

function updateWorksBatchBar() {
  const bar = document.getElementById('works-batch-bar');
  const btn = document.getElementById('btn-works-batch');
  const cnt = document.getElementById('works-batch-count');
  const delBtn = document.getElementById('btn-works-batch-del');
  if (bar) bar.style.display = state.worksBatchMode ? 'flex' : 'none';
  if (btn) {
    btn.textContent = state.worksBatchMode ? '退出管理' : '批量管理';
    btn.classList.toggle('btn-danger', state.worksBatchMode);
  }
  const n = state.selectedProjectIds.size;
  if (cnt) cnt.textContent = n;
  if (delBtn) {
    delBtn.disabled = n === 0;
    delBtn.textContent = n > 0 ? `批量删除 (${n})` : '批量删除';
  }
}

function openDeleteProjectModal(projectId = '') {
  const pid = projectId || (state.currentDetail && state.currentDetail.id) || '';
  if (!pid) return;
  const proj = state.projects.find(p => p.id === pid) || (state.currentDetail && state.currentDetail.id === pid ? state.currentDetail : null);
  state.pendingDeleteProjectIds = [pid];
  document.getElementById('dp-msg').textContent = `确认删除作品「${proj?.title || pid}」？默认仅从工作台移除，并加入扫描忽略列表（刷新扫描不会再出现）。`;
  document.getElementById('dp-delete-files').checked = false;
  document.getElementById('delete-project-modal').classList.add('open');
}

function openBatchDeleteProjectsModal() {
  const ids = [...state.selectedProjectIds];
  if (!ids.length) return;
  state.pendingDeleteProjectIds = ids;
  document.getElementById('dp-msg').textContent = `确认批量删除选中的 ${ids.length} 个作品？默认仅从工作台移除并加入扫描忽略列表（刷新扫描不会再出现）。`;
  document.getElementById('dp-delete-files').checked = false;
  document.getElementById('delete-project-modal').classList.add('open');
}

function closeDeleteProjectModal() {
  state.pendingDeleteProjectIds = [];
  document.getElementById('delete-project-modal').classList.remove('open');
}

async function confirmDeleteProject() {
  const ids = [...state.pendingDeleteProjectIds];
  if (!ids.length) return;
  const deleteFiles = Boolean(document.getElementById('dp-delete-files').checked);
  try {
    if (ids.length === 1) {
      await api(`/api/projects/${encodeURIComponent(ids[0])}?delete_files=${deleteFiles ? 'true' : 'false'}`, {
        method: 'DELETE',
      });
    } else {
      await api('/api/projects/batch-delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project_ids: ids, delete_files: deleteFiles }),
      });
    }
    let refChanged = false;
    ids.forEach(pid => {
      if (state.refIds.delete(pid)) refChanged = true;
      state.selectedProjectIds.delete(pid);
    });
    if (refChanged) saveRefState();
    const wasDetailOpen = state.currentDetail && ids.includes(state.currentDetail.id);
    closeDeleteProjectModal();
    if (wasDetailOpen) {
      state.currentDetail = null;
      closeDetailModal();
    }
    await refreshAll();
    const msg = ids.length > 1
      ? (deleteFiles ? `已批量删除 ${ids.length} 个作品及本地目录` : `已从工作台移除 ${ids.length} 个作品（保留本地目录）`)
      : (deleteFiles ? '已删除作品及本地目录' : '已从工作台移除（保留本地目录）');
    toast(msg);
  } catch (e) {
    toast('删除失败：' + e.message, true);
  }
}

// ---------------- Detail Modal ----------------

async function openDetailModal(projectId, initialTab = 'meta') {
  try {
    const p = await api(`/api/projects/${encodeURIComponent(projectId)}`);
    state.currentDetail = p;
    document.getElementById('dm-title').textContent = p.title;
    document.getElementById('dm-sub').textContent = `${p.date} · ${p.style_tag} · ${p.id}`;
    updateDetailStatusBtn();
    updateDetailRefBtn();

    renderDetailLeft(p);
    renderDetailMetaTab(p);
    renderDetailDocsTab(p);
    renderDetailMetricsTab(p);
    switchDetailTab(initialTab);
    document.getElementById('detail-modal').classList.add('open');
  } catch (e) {
    toast('打开失败：' + e.message, true);
  }
}

function closeDetailModal() {
  document.getElementById('detail-modal').classList.remove('open');
  const vid = document.querySelector('#dm-left video');
  if (vid) vid.pause();
}

function updateDetailStatusBtn() {
  const btn = document.getElementById('dm-status-btn');
  if (!btn || !state.currentDetail) return;
  const isPub = state.currentDetail.status === 'published';
  btn.innerHTML = `<span class="status-dot" style="display:inline-block;margin-right:5px;background:${isPub ? '#16A34A' : '#C4C8D0'}"></span>${isPub ? '已发布' : '未发布'}`;
}

function toggleDetailStatus() {
  if (!state.currentDetail) return;
  const next = state.currentDetail.status === 'published' ? 'draft' : 'published';
  toggleStatus(state.currentDetail.id, next);
}

function updateDetailRefBtn() {
  const btn = document.getElementById('dm-ref-btn');
  const isRef = state.currentDetail && state.refIds.has(state.currentDetail.id);
  btn.textContent = isRef ? '已加入参考' : '+ 参考';
  btn.className = 'btn btn-sm ' + (isRef ? 'btn-accent' : '');
}

function toggleDetailRef() {
  if (state.currentDetail) toggleRef(state.currentDetail.id);
}

async function openDetailFolder() {
  if (!state.currentDetail) return;
  try {
    await api('/api/open-folder', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rel_path: state.currentDetail.folder_path }),
    });
    toast('已打开本地文件夹');
  } catch (e) {
    toast(e.message, true);
  }
}

function switchDetailTab(tab) {
  document.querySelectorAll('[data-dtab]').forEach(b => b.classList.toggle('active', b.dataset.dtab === tab));
  ['meta', 'docs', 'metrics'].forEach(t => {
    document.getElementById(`dm-tab-${t}`).style.display = t === tab ? 'block' : 'none';
  });
}

function renderDetailLeft(p) {
  let html = '';
  if (p.videos?.length) {
    const v0 = p.videos[0];
    html += `
      <div class="video-frame">
        <video id="dm-video-el" controls preload="metadata" poster="${p.cover_path ? mediaUrl(p.cover_path) : ''}" src="${mediaUrl(v0.path)}"></video>
      </div>
    `;
    if (p.videos.length > 1) {
      html += `<div style="display:flex; gap:6px; flex-wrap:wrap; margin-bottom:14px;">` +
        p.videos.map((v, i) => `
          <button class="btn btn-sm ${i === 0 ? 'btn-primary' : ''}" onclick="switchModalVideo(this, '${esc(v.path)}')">
            ${esc(v.name.slice(0, 18))}
          </button>
        `).join('') + `</div>`;
    }
  } else if (p.cover_path) {
    html += `<img src="${mediaUrl(p.cover_path)}" style="width:100%; border-radius:10px; cursor:zoom-in; margin-bottom:14px;" onclick="openLightbox(this.src)" />`;
  }

  const wechatHtml = p.docs?.find(d => d.role === 'wechat_html');
  if (wechatHtml) {
    html += `<a class="btn btn-sm w-full" style="margin-bottom:16px;" href="${mediaUrl(wechatHtml.path)}" target="_blank">预览公众号排版 HTML ↗</a>`;
  }

  if (p.storyboard_path) {
    html += `
      <div style="margin-bottom:16px;">
        <div style="font-size:12px; color:var(--ink-3); margin-bottom:6px;">分镜速览</div>
        <img src="${mediaUrl(p.storyboard_path)}" style="width:100%; border-radius:8px; border:1px solid var(--border); cursor:zoom-in;" onclick="openLightbox(this.src)" />
      </div>
    `;
  }

  const gallery = (p.images || []).filter(i => i.path !== p.storyboard_path).slice(0, 9);
  if (gallery.length) {
    html += `
      <div style="font-size:12px; color:var(--ink-3);">视觉资产 (${gallery.length})</div>
      <div class="thumb-strip">
        ${gallery.map(img => `
          <div class="thumb-item" onclick="openLightbox('${mediaUrl(img.path)}')">
            <img src="${mediaUrl(img.path)}" loading="lazy" />
          </div>
        `).join('')}
      </div>
    `;
  }
  document.getElementById('dm-left').innerHTML = html;
}

function switchModalVideo(btn, relPath) {
  const vid = document.getElementById('dm-video-el');
  if (vid) {
    vid.src = mediaUrl(relPath);
    vid.play().catch(() => {});
  }
  btn.parentElement.querySelectorAll('button').forEach(b => b.classList.remove('btn-primary'));
  btn.classList.add('btn-primary');
}

function renderDetailMetaTab(p) {
  document.getElementById('dm-tab-meta').innerHTML = `
    <div class="form-field">
      <label>标题</label>
      <input id="dm-in-title" class="input w-full" value="${esc(p.title)}" />
    </div>
    <div class="grid-2" style="gap:12px;">
      <div class="form-field">
        <label>画风</label>
        <input id="dm-in-style" class="input w-full" value="${esc(p.style_tag)}" />
      </div>
      <div class="form-field">
        <label>转化钩子 / CTA</label>
        <input id="dm-in-cta" class="input w-full" value="${esc(p.cta_pattern)}" />
      </div>
    </div>
    <div class="form-field">
      <label>开场 Hook</label>
      <input id="dm-in-hook" class="input w-full" value="${esc(p.hook)}" />
    </div>
    <div class="form-field">
      <label>复盘笔记（AI 下次创作会自动参考）</label>
      <textarea id="dm-in-review" class="textarea w-full" rows="5" placeholder="记录为什么这条数据好/不好，供后续复用...">${esc(p.review_notes)}</textarea>
    </div>
    ${p.template_path ? `
      <div style="display:flex; align-items:center; justify-content:space-between; padding:10px 12px; background:var(--surface-subtle); border-radius:8px; margin-bottom:16px; font-size:12px;">
        <span style="color:var(--ink-2);">工程模板：<code>${esc(p.template_path)}</code></span>
        <button class="btn btn-sm btn-ghost" onclick="navigator.clipboard.writeText('${esc(p.template_path)}'); toast('已复制路径')">复制</button>
      </div>
    ` : ''}
    <div style="text-align:right;">
      <button class="btn btn-primary btn-sm" onclick="saveDetailMeta()">保存并同步知识库</button>
    </div>
  `;
}

async function saveDetailMeta() {
  const p = state.currentDetail;
  if (!p) return;
  try {
    const updated = await api(`/api/projects/${encodeURIComponent(p.id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: document.getElementById('dm-in-title').value.trim(),
        style_tag: document.getElementById('dm-in-style').value.trim(),
        hook: document.getElementById('dm-in-hook').value.trim(),
        cta_pattern: document.getElementById('dm-in-cta').value.trim(),
        review_notes: document.getElementById('dm-in-review').value.trim(),
      }),
    });
    state.currentDetail = updated;
    document.getElementById('dm-title').textContent = updated.title;
    await refreshAll();
    toast('已保存');
  } catch (e) {
    toast(e.message, true);
  }
}

function renderDetailDocsTab(p) {
  const docs = (p.docs || []).filter(d => /\.(md|json|srt|txt)$/i.test(d.name));
  if (!docs.length) {
    document.getElementById('dm-tab-docs').innerHTML = '<div style="color:var(--ink-3); padding:24px 0;">暂无文本文件</div>';
    return;
  }
  document.getElementById('dm-tab-docs').innerHTML = `
    <div style="display:flex; gap:8px; margin-bottom:12px;">
      <select id="dm-doc-select" class="select" style="flex:1;" onchange="loadDetailDoc(this.value)">
        ${docs.map(d => `<option value="${esc(d.path)}">${esc(d.name)}</option>`).join('')}
      </select>
      <button class="btn btn-sm" onclick="navigator.clipboard.writeText(document.getElementById('dm-doc-editor').value); toast('已复制')">复制</button>
      <button class="btn btn-sm btn-primary" onclick="saveDetailDoc()">保存</button>
    </div>
    <textarea id="dm-doc-editor" class="editor-area" style="min-height:420px;"></textarea>
  `;
  loadDetailDoc(docs[0].path);
}

async function loadDetailDoc(relPath) {
  state.detailActiveDoc = relPath;
  try {
    const res = await api(`/api/file?path=${encodeURIComponent(relPath)}`);
    document.getElementById('dm-doc-editor').value = res.content;
  } catch (e) {
    toast(e.message, true);
  }
}

async function saveDetailDoc() {
  if (!state.detailActiveDoc) return;
  try {
    await api('/api/file', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: state.detailActiveDoc,
        content: document.getElementById('dm-doc-editor').value,
      }),
    });
    toast('已保存回硬盘');
  } catch (e) {
    toast(e.message, true);
  }
}

function renderDetailMetricsTab(p) {
  const hist = [...(p.metrics_history || [])].reverse();
  document.getElementById('dm-tab-metrics').innerHTML = `
    <div style="background:var(--surface-subtle); padding:16px; border-radius:10px; margin-bottom:20px;">
      <div style="display:grid; grid-template-columns:repeat(4,1fr); gap:10px; margin-bottom:10px;">
        <select id="dm-m-plat" class="select"><option value="shipinhao">视频号</option><option value="gongzhonghao">公众号</option></select>
        <select id="dm-m-cp" class="select"><option value="latest">最新累计</option><option value="24h">24h</option><option value="72h">72h</option><option value="7d">7天</option></select>
        <input id="dm-m-views" class="input" placeholder="播放/阅读 (1.8万)" />
        <input id="dm-m-comp" class="input" placeholder="完播率%" />
      </div>
      <div style="display:grid; grid-template-columns:repeat(5,1fr); gap:10px; margin-bottom:12px;">
        <input id="dm-m-likes" class="input" placeholder="点赞/在看" />
        <input id="dm-m-shares" class="input" placeholder="转发" />
        <input id="dm-m-comments" class="input" placeholder="评论/留言" />
        <input id="dm-m-leads" class="input" placeholder="666线索" />
        <input id="dm-m-followers" class="input" placeholder="涨粉" />
      </div>
      <div style="text-align:right;">
        <button class="btn btn-primary btn-sm" onclick="submitDetailMetric()">记录快照</button>
      </div>
    </div>

    <div class="table-box">
      <table class="clean-table">
        <thead>
          <tr><th>时间</th><th>平台</th><th>播放/阅读</th><th>完播</th><th>赞/转/评</th><th>666/涨粉</th><th></th></tr>
        </thead>
        <tbody>
          ${hist.length ? hist.map(h => `
            <tr>
              <td style="font-size:12px; color:var(--ink-3);">${esc(h.recorded_at.slice(5, 16))}</td>
              <td>${h.platform === 'shipinhao' ? '视频号' : '公众号'}</td>
              <td><strong>${h.views.toLocaleString()}</strong></td>
              <td>${h.completion_rate != null ? h.completion_rate + '%' : '—'}</td>
              <td>${h.likes} / ${h.shares} / ${h.comments}</td>
              <td>${h.leads_666} / ${h.new_followers}</td>
              <td><button class="btn btn-ghost btn-sm" style="color:#DC2626;" onclick="deleteSnapshot(${h.id})">删</button></td>
            </tr>
          `).join('') : '<tr><td colspan="7" style="text-align:center; color:var(--ink-3); padding:20px;">暂无记录</td></tr>'}
        </tbody>
      </table>
    </div>
  `;
}

async function submitDetailMetric() {
  const p = state.currentDetail;
  if (!p) return;
  try {
    await api('/api/metrics', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        project_id: p.id,
        platform: document.getElementById('dm-m-plat').value,
        checkpoint: document.getElementById('dm-m-cp').value,
        views: document.getElementById('dm-m-views').value,
        completion_rate: document.getElementById('dm-m-comp').value || null,
        likes: document.getElementById('dm-m-likes').value,
        shares: document.getElementById('dm-m-shares').value,
        comments: document.getElementById('dm-m-comments').value,
        leads_666: document.getElementById('dm-m-leads').value,
        new_followers: document.getElementById('dm-m-followers').value,
        source: 'manual',
      }),
    });
    toast('数据已写入');
    await refreshAll();
    openDetailModal(p.id, 'metrics');
  } catch (e) {
    toast(e.message, true);
  }
}

async function deleteSnapshot(snapId) {
  if (!confirm('确认删除？')) return;
  try {
    await api(`/api/metrics/${snapId}`, { method: 'DELETE' });
    await refreshAll();
    if (state.currentDetail) openDetailModal(state.currentDetail.id, 'metrics');
    toast('已删除');
  } catch (e) {
    toast(e.message, true);
  }
}

// ---------------- VIEW 2: Creation Studio ----------------

function renderStudioRefs() {
  const box = document.getElementById('studio-ref-list');
  if (!box) return;
  box.innerHTML = state.projects.map(p => {
    const sel = state.refIds.has(p.id);
    const stat = p.shipinhao_views
      ? fmtNum(p.shipinhao_views) + '播'
      : p.gongzhonghao_reads
      ? fmtNum(p.gongzhonghao_reads) + '读'
      : p.date.slice(5);
    return `
      <label class="ref-row ${sel ? 'selected' : ''}">
        <input type="checkbox" ${sel ? 'checked' : ''} onchange="toggleRef('${esc(p.id)}')" />
        <span class="ref-row-title">${esc(p.title)}</span>
        <span class="ref-row-sub">${esc(stat)}</span>
      </label>
    `;
  }).join('');
}

function pickTopRefs() {
  const top3 = [...state.projects]
    .sort((a, b) => (b.total_exposure - a.total_exposure) || (Number(b.starred) - Number(a.starred)) || b.date.localeCompare(a.date))
    .slice(0, 3);
  state.refIds = new Set(top3.map(p => p.id));
  saveRefState();
  renderStudioRefs();
  renderWorks();
  toast(`已选中 Top ${top3.length} 作为参考`);
}

function populateCloneTemplates() {
  const sel = document.getElementById('new-clone-tpl');
  if (!sel) return;
  const list = state.projects.filter(p => p.template_path);
  sel.innerHTML = '<option value="">不复制</option>' +
    list.map(p => `<option value="${esc(p.template_path)}">${esc(p.style_tag)} (${esc(p.id.slice(5, 10))})</option>`).join('');
}

async function generateBrief() {
  if (!state.refIds.size) pickTopRefs();
  try {
    const res = await api('/api/brief', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        project_ids: [...state.refIds],
        new_topic: document.getElementById('new-topic').value.trim(),
        target_type: document.getElementById('new-type').value,
      }),
    });
    document.getElementById('brief-output').value = res.brief;
    document.getElementById('brief-preview-box').style.display = 'block';
    toast('已生成 AI Brief');
  } catch (e) {
    toast(e.message, true);
  }
}

function copyBrief() {
  navigator.clipboard.writeText(document.getElementById('brief-output').value);
  toast('已复制到剪贴板');
}

async function createScaffold() {
  const topic = document.getElementById('new-topic').value.trim();
  if (!topic) return toast('请填写选题名称', true);
  try {
    const res = await api('/api/projects/scaffold', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        topic,
        date: document.getElementById('new-date').value,
        content_type: document.getElementById('new-type').value,
        style_tag: document.getElementById('new-style').value,
        reference_ids: [...state.refIds],
        clone_template_from: document.getElementById('new-clone-tpl').value,
      }),
    });
    toast(`已创建目录：${res.project.id}`);
    await refreshAll();
    document.getElementById('editor-project').value = res.project.id;
    onEditorProjectChange();
  } catch (e) {
    toast(e.message, true);
  }
}

function populateEditorSelectors() {
  const psel = document.getElementById('editor-project');
  if (!psel || !state.projects.length) return;
  const prev = state.editorCurrentProjectId || psel.value;
  psel.innerHTML = state.projects.map(p => `<option value="${esc(p.id)}">${esc(p.date.slice(5))} · ${esc(p.title.slice(0, 18))}</option>`).join('');
  if (prev && state.projects.some(p => p.id === prev)) psel.value = prev;
  onEditorProjectChange();
}

function onEditorProjectChange() {
  const pid = document.getElementById('editor-project').value;
  state.editorCurrentProjectId = pid;
  const p = state.projects.find(x => x.id === pid);
  const fsel = document.getElementById('editor-file');
  const htmlBtn = document.getElementById('btn-preview-html');
  if (!p) return;

  htmlBtn.style.display = (p.docs || []).some(d => d.role === 'wechat_html') ? 'inline-flex' : 'none';
  const editable = (p.docs || []).filter(d => /\.(md|json|srt|txt)$/i.test(d.name));
  editable.sort((a, b) => {
    const order = { script: 0, article: 1, intel: 2, lead_magnet: 3, readme: 4 };
    return (order[a.role] ?? 9) - (order[b.role] ?? 9);
  });

  if (!editable.length) {
    fsel.innerHTML = '<option value="">无文本文件</option>';
    document.getElementById('editor-textarea').value = '';
    document.getElementById('editor-path-hint').textContent = '';
    updateEditorStats();
    return;
  }
  fsel.innerHTML = editable.map(d => `<option value="${esc(d.path)}">${esc(d.name)}</option>`).join('');
  loadEditorFile();
}

async function loadEditorFile() {
  const fpath = document.getElementById('editor-file').value;
  state.editorCurrentFilePath = fpath;
  document.getElementById('editor-path-hint').textContent = fpath;
  if (!fpath) return;
  try {
    const res = await api(`/api/file?path=${encodeURIComponent(fpath)}`);
    document.getElementById('editor-textarea').value = res.content;
    updateEditorStats();
  } catch (e) {
    toast(e.message, true);
  }
}

function updateEditorStats() {
  const txt = document.getElementById('editor-textarea').value || '';
  const cn = (txt.match(/[\u4e00-\u9fa5]/g) || []).length;
  const en = (txt.match(/[A-Za-z0-9]+/g) || []).length;
  const units = cn + en;
  document.getElementById('editor-stats-line').textContent =
    `${units.toLocaleString()} 净字 · 云希 +22% 约 ${fmtDur(units / 4.9) || '0s'} · 常速约 ${fmtDur(units / 4.0) || '0s'}`;
}

async function saveEditorFile() {
  if (!state.editorCurrentFilePath) return;
  try {
    await api('/api/file', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: state.editorCurrentFilePath,
        content: document.getElementById('editor-textarea').value,
      }),
    });
    toast('已保存');
  } catch (e) {
    toast(e.message, true);
  }
}

function copyEditorText() {
  navigator.clipboard.writeText(document.getElementById('editor-textarea').value);
  toast('已复制全文');
}

function openProjectWechatHtml() {
  const p = state.projects.find(x => x.id === state.editorCurrentProjectId);
  const doc = p?.docs?.find(d => d.role === 'wechat_html');
  if (doc) window.open(mediaUrl(doc.path), '_blank');
}

// ---------------- VIEW 3: Metrics ----------------

function switchMetricsTab(tab) {
  document.querySelectorAll('[data-mtab]').forEach(b => b.classList.toggle('active', b.dataset.mtab === tab));
  ['quick', 'import', 'ai'].forEach(t => {
    document.getElementById(`mtab-${t}`).style.display = t === tab ? 'block' : 'none';
  });
}

function setQuickPlatform(plat) {
  state.quickPlatform = plat;
  document.getElementById('qm-seg-sph').classList.toggle('active', plat === 'shipinhao');
  document.getElementById('qm-seg-gzh').classList.toggle('active', plat === 'gongzhonghao');
  renderQuickMetricsTable();
}

function renderQuickMetricsTable() {
  const wrap = document.getElementById('quick-metrics-table-wrap');
  if (!wrap) return;
  const plat = state.quickPlatform;
  const isSph = plat === 'shipinhao';
  const onlyPub = document.getElementById('qm-only-pub')?.checked ?? true;
  let list = onlyPub ? state.projects.filter(p => p.status === 'published') : [...state.projects];
  if (isSph) {
    list = list.filter(p => (p.platforms || []).includes('shipinhao') || (p.videos || []).length > 0);
  } else {
    list = list.filter(p => (p.platforms || []).includes('gongzhonghao'));
  }

  const rowsHtml = list.map(p => {
    const s = p.metrics_latest?.[plat] || {};
    return `
      <tr data-pid="${esc(p.id)}">
        <td style="color:var(--ink-3); font-size:12px; white-space:nowrap;">${esc(p.date.slice(5))}</td>
        <td style="max-width:280px; font-weight:500; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="${esc(p.title)}">${esc(p.title)}</td>
        <td><input class="num-cell" data-field="views" value="${s.views ?? ''}" placeholder="0" oninput="markDirty(this)" /></td>
        ${isSph ? `<td><input class="num-cell" data-field="completion_rate" value="${s.completion_rate ?? ''}" placeholder="%" oninput="markDirty(this)" /></td>` : ''}
        <td><input class="num-cell" data-field="likes" value="${s.likes ?? ''}" placeholder="0" oninput="markDirty(this)" /></td>
        <td><input class="num-cell" data-field="shares" value="${s.shares ?? ''}" placeholder="0" oninput="markDirty(this)" /></td>
        <td><input class="num-cell" data-field="comments" value="${s.comments ?? ''}" placeholder="0" oninput="markDirty(this)" /></td>
        ${isSph ? `<td><input class="num-cell" data-field="leads_666" value="${s.leads_666 ?? ''}" placeholder="0" oninput="markDirty(this)" /></td>` : ''}
        <td><input class="num-cell" data-field="new_followers" value="${s.new_followers ?? ''}" placeholder="0" oninput="markDirty(this)" /></td>
      </tr>
    `;
  }).join('');

  wrap.innerHTML = `
    <table class="clean-table">
      <thead>
        <tr>
          <th>日期</th>
          <th>作品</th>
          <th>${isSph ? '播放量' : '阅读量'}</th>
          ${isSph ? '<th>完播率</th>' : ''}
          <th>${isSph ? '点赞' : '在看/赞'}</th>
          <th>转发</th>
          <th>${isSph ? '评论' : '留言'}</th>
          ${isSph ? '<th>666线索</th>' : ''}
          <th>涨粉</th>
        </tr>
      </thead>
      <tbody>${rowsHtml}</tbody>
    </table>
  `;
}

function markDirty(input) {
  input.classList.add('dirty');
  input.closest('tr').dataset.dirty = '1';
}

async function saveQuickMetrics() {
  const dirtyRows = [...document.querySelectorAll('#quick-metrics-table-wrap tr[data-dirty="1"]')];
  if (!dirtyRows.length) return toast('没有修改过的单元格');
  const cp = document.getElementById('qm-checkpoint').value;
  const rows = dirtyRows.map(tr => {
    const v = f => tr.querySelector(`[data-field="${f}"]`)?.value ?? '';
    return {
      project_id: tr.dataset.pid,
      platform: state.quickPlatform,
      checkpoint: cp,
      views: v('views') || 0,
      completion_rate: v('completion_rate') || null,
      likes: v('likes') || 0,
      shares: v('shares') || 0,
      comments: v('comments') || 0,
      leads_666: v('leads_666') || 0,
      new_followers: v('new_followers') || 0,
      source: 'manual',
    };
  });
  try {
    const res = await api('/api/metrics/batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rows }),
    });
    toast(`已保存 ${res.saved} 条记录`);
    await refreshAll();
  } catch (e) {
    toast(e.message, true);
  }
}

const dz = document.getElementById('import-dropzone');
if (dz) {
  dz.addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('dragover'); });
  dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
  dz.addEventListener('drop', e => {
    e.preventDefault();
    dz.classList.remove('dragover');
    if (e.dataTransfer.files?.[0]) handleImportFile(e.dataTransfer.files[0]);
  });
}

async function handleImportFile(file) {
  if (!file) return;
  const fd = new FormData();
  fd.append('file', file);
  fd.append('default_platform', document.getElementById('imp-platform').value);
  try {
    const res = await api('/api/metrics/import/upload', { method: 'POST', body: fd });
    showImportPreview(res.rows || [], file.name.endsWith('.xlsx') ? 'excel_import' : 'csv_import');
    toast(`识别到 ${res.rows?.length || 0} 行`);
  } catch (e) {
    toast(e.message, true);
  }
}

async function handleImportPaste() {
  const text = document.getElementById('imp-paste-text').value.trim();
  if (!text) return toast('请先粘贴表格内容', true);
  try {
    const res = await api('/api/metrics/import/paste', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text,
        default_platform: document.getElementById('imp-platform').value,
      }),
    });
    showImportPreview(res.rows || [], 'paste_import');
    toast(`识别到 ${res.rows?.length || 0} 行`);
  } catch (e) {
    toast(e.message, true);
  }
}

function showImportPreview(rows, sourceTag) {
  state.importRows = rows.map(r => ({ ...r, source: sourceTag }));
  document.getElementById('imp-row-count').textContent = state.importRows.length;
  document.getElementById('import-preview-card').style.display = 'block';

  const projOpts = state.projects.map(p => `<option value="${esc(p.id)}">${esc(p.date.slice(5))} · ${esc(p.title.slice(0, 22))}</option>`).join('');
  document.getElementById('import-preview-wrap').innerHTML = `
    <table class="clean-table">
      <thead>
        <tr><th>导入标题</th><th>匹配作品</th><th>平台</th><th>播放/阅读</th><th>完播</th><th>赞/转/评</th><th>666</th></tr>
      </thead>
      <tbody>
        ${state.importRows.map((r, i) => `
          <tr>
            <td style="font-size:12px; max-width:200px;">${esc(r.raw_title || '—')}</td>
            <td>
              <select class="select" style="max-width:230px;" onchange="state.importRows[${i}].matched_project_id = this.value">
                <option value="">跳过</option>
                ${projOpts.replace(`value="${esc(r.matched_project_id)}"`, `value="${esc(r.matched_project_id)}" selected`)}
              </select>
            </td>
            <td>
              <select class="select" onchange="state.importRows[${i}].platform = this.value">
                <option value="shipinhao" ${r.platform === 'shipinhao' ? 'selected' : ''}>视频号</option>
                <option value="gongzhonghao" ${r.platform === 'gongzhonghao' ? 'selected' : ''}>公众号</option>
              </select>
            </td>
            <td><strong>${(r.views || 0).toLocaleString()}</strong></td>
            <td>${r.completion_rate != null ? r.completion_rate + '%' : '—'}</td>
            <td>${r.likes}/${r.shares}/${r.comments}</td>
            <td>${r.leads_666}</td>
          </tr>
        `).join('')}
      </tbody>
    </table>
  `;
}

async function commitImportRows() {
  const valid = state.importRows.filter(r => r.matched_project_id);
  if (!valid.length) return toast('请至少匹配一条作品', true);
  try {
    const res = await api('/api/metrics/batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        rows: valid.map(r => ({
          project_id: r.matched_project_id,
          platform: r.platform,
          checkpoint: r.checkpoint || 'latest',
          views: r.views,
          completion_rate: r.completion_rate,
          likes: r.likes,
          shares: r.shares,
          favorites: r.favorites,
          comments: r.comments,
          leads_666: r.leads_666,
          new_followers: r.new_followers,
          source: r.source || 'excel_import',
        })),
      }),
    });
    toast(`已写入 ${res.saved} 条记录`);
    document.getElementById('import-preview-card').style.display = 'none';
    await refreshAll();
  } catch (e) {
    toast(e.message, true);
  }
}

// ---------------- VIEW 4: Playbook ----------------

async function loadPlaybook() {
  try {
    const res = await api('/api/playbook');
    document.getElementById('playbook-editor').value = res.content;
  } catch (e) {
    toast(e.message, true);
  }
}

async function savePlaybook() {
  try {
    await api('/api/playbook', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        path: '_workbench/kb/STYLE_PLAYBOOK.md',
        content: document.getElementById('playbook-editor').value,
      }),
    });
    toast('方法论已保存');
  } catch (e) {
    toast(e.message, true);
  }
}

function renderTemplatesTable() {
  const wrap = document.getElementById('templates-table-wrap');
  if (!wrap) return;
  const list = state.projects.filter(p => p.template_path);
  wrap.innerHTML = `
    <table class="clean-table">
      <thead><tr><th>画风</th><th>来源作品</th><th>路径</th><th></th></tr></thead>
      <tbody>
        ${list.map(p => `
          <tr>
            <td style="font-weight:500;">${esc(p.style_tag)}</td>
            <td style="color:var(--ink-2);">${esc(p.title.slice(0, 26))}</td>
            <td><code style="font-size:12px; color:var(--ink-3);">${esc(p.template_path)}</code></td>
            <td style="text-align:right;">
              <button class="btn btn-ghost btn-sm" onclick="navigator.clipboard.writeText('${esc(p.template_path)}'); toast('已复制')">复制</button>
            </td>
          </tr>
        `).join('')}
      </tbody>
    </table>
  `;
}

document.addEventListener('DOMContentLoaded', () => {
  const dateInput = document.getElementById('new-date');
  if (dateInput) dateInput.value = new Date().toISOString().slice(0, 10);
  setupRemixDropzone();
  refreshAll();
});

// ---------------- VIEW 1.5: Benchmark Deconstruct & Rapid Remix ----------------

function benchMediaUrl(relPath) {
  if (!relPath) return '';
  return '/bench-media/' + relPath.split('/').map(encodeURIComponent).join('/');
}

function setupRemixDropzone() {
  const bar = document.getElementById('remix-intake-bar');
  if (!bar) return;
  bar.addEventListener('dragover', e => { e.preventDefault(); bar.classList.add('dragover'); });
  bar.addEventListener('dragleave', () => bar.classList.remove('dragover'));
  bar.addEventListener('drop', e => {
    e.preventDefault();
    bar.classList.remove('dragover');
    if (e.dataTransfer.files?.length) submitBenchFiles(e.dataTransfer.files);
  });
}

async function loadBenchmarks(openDetailId = '') {
  try {
    const res = await api('/api/benchmarks');
    state.benchmarks = res.items || [];
    const valid = new Set(state.benchmarks.map(b => b.id));
    for (const id of [...state.fuseBenchIds]) {
      if (!valid.has(id)) state.fuseBenchIds.delete(id);
    }

    const sel = document.getElementById('bench-select');
    if (sel) {
      sel.innerHTML = state.benchmarks.map(b =>
        `<option value="${esc(b.id)}">${esc(b.title.slice(0, 24))} (${fmtDur(b.duration_sec)})</option>`
      ).join('');
    }

    renderBenchGrid();
    if (openDetailId && valid.has(openDetailId)) {
      openBenchDetail(openDetailId);
    } else if (!state.benchmarks.length) {
      backToBenchGrid();
    }
  } catch (e) {
    toast('加载对标库失败：' + e.message, true);
  }
}

function setBenchFilter(st) {
  state.benchFilter = st;
  document.querySelectorAll('#bench-status-seg .seg-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.bstat === st);
  });
  renderBenchGrid();
}

function setBenchCatFilter(cat) {
  state.benchCatFilter = cat;
  document.querySelectorAll('#bench-cat-seg .seg-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.bcat === cat);
  });
  // Keep intake dropdown synced when user is browsing a specific group
  if (cat === 'creative' || cat === 'product') {
    const intakeSel = document.getElementById('remix-intake-category');
    if (intakeSel) intakeSel.value = cat;
  }
  renderBenchGrid();
}

async function changeBenchCategory(benchId, nextCat) {
  if (!benchId || !nextCat) return;
  try {
    const updated = await api(`/api/benchmarks/${encodeURIComponent(benchId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ category: nextCat }),
    });
    const idx = state.benchmarks.findIndex(x => x.id === updated.id);
    if (idx >= 0) state.benchmarks[idx] = updated;
    if (state.currentBench && state.currentBench.id === updated.id) {
      state.currentBench = updated;
    }
    renderBenchGrid();
    toast(`已移至「${nextCat === 'product' ? '产品设计' : '创意'}」分组`);
  } catch (e) {
    toast(e.message, true);
  }
}

function renderBenchGrid() {
  const emptyEl = document.getElementById('remix-empty');
  const filterBar = document.getElementById('remix-filter-bar');
  const grid = document.getElementById('bench-grid');
  if (!grid) return;

  const allCount = state.benchmarks.length;
  const doneCount = state.benchmarks.filter(b => !!b.created_project_id).length;
  const todoCount = allCount - doneCount;
  const creativeCount = state.benchmarks.filter(b => (b.category || 'creative') === 'creative').length;
  const productCount = state.benchmarks.filter(b => b.category === 'product').length;
  const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
  setTxt('bcnt-all', allCount);
  setTxt('bcnt-todo', todoCount);
  setTxt('bcnt-done', doneCount);
  setTxt('bcat-all', allCount);
  setTxt('bcat-creative', creativeCount);
  setTxt('bcat-product', productCount);

  if (!allCount) {
    state.selectedBenchIds.clear();
    state.lastVisibleBenchIds = [];
    state.benchBatchMode = false;
    updateBenchBatchBar();
    emptyEl.style.display = 'block';
    filterBar.style.display = 'none';
    grid.innerHTML = '';
    return;
  }
  emptyEl.style.display = 'none';
  filterBar.style.display = 'flex';
  updateFuseBar();

  const q = (document.getElementById('bench-search')?.value || '').trim().toLowerCase();
  let list = [...state.benchmarks];
  if (state.benchCatFilter) list = list.filter(b => (b.category || 'creative') === state.benchCatFilter);
  if (state.benchFilter === 'todo') list = list.filter(b => !b.created_project_id);
  if (state.benchFilter === 'done') list = list.filter(b => !!b.created_project_id);
  if (q) {
    list = list.filter(b =>
      (b.title || '').toLowerCase().includes(q) ||
      (b.full_transcript || '').toLowerCase().includes(q) ||
      (b.remix_topic || '').toLowerCase().includes(q)
    );
  }

  const validBenchIds = new Set(state.benchmarks.map(b => b.id));
  for (const id of [...state.selectedBenchIds]) {
    if (!validBenchIds.has(id)) state.selectedBenchIds.delete(id);
  }
  state.lastVisibleBenchIds = list.map(b => b.id);
  updateBenchBatchBar();

  if (!list.length) {
    grid.innerHTML = '<div style="grid-column:1/-1; text-align:center; color:var(--ink-3); padding:56px 0;">当前筛选下暂无对标视频</div>';
    return;
  }

  grid.innerHTML = list.map(b => {
    const fused = state.fuseBenchIds.has(b.id);
    const isSel = state.selectedBenchIds.has(b.id);
    const done = !!b.created_project_id;
    const cat = b.category === 'product' ? 'product' : 'creative';
    const nextCat = cat === 'product' ? 'creative' : 'product';
    const catLabel = cat === 'product' ? '产品设计' : '创意';
    const coverHtml = b.cover_rel
      ? `<img src="${benchMediaUrl(b.cover_rel)}" alt="" loading="lazy" />`
      : `<div class="work-cover-empty">对标视频</div>`;
    const cardClick = state.benchBatchMode
      ? `toggleSelectBench('${esc(b.id)}')`
      : `openBenchDetail('${esc(b.id)}')`;
    return `
      <article class="work-card ${fused ? 'is-ref' : ''} ${state.benchBatchMode && isSel ? 'is-selected' : ''}" onclick="${cardClick}">
        <div class="work-cover">
          ${coverHtml}
          ${state.benchBatchMode ? `<span class="batch-check ${isSel ? 'checked' : ''}">${isSel ? CHECK_SVG : ''}</span>` : ''}
          <span class="cover-dur">${fmtDur(b.duration_sec) || '视频'}</span>
        </div>
        <div class="work-body">
          <h3 class="work-title">${esc(b.title)}</h3>
          <div class="work-meta">${esc((b.created_at || '').slice(5, 16))} · ${b.char_count}字 · ${b.chars_per_sec}字/秒</div>
          <div class="work-footer">
            <div style="display:flex; align-items:center; gap:6px;">
              <button class="status-btn" style="background:var(--surface-subtle); color:var(--ink-2);" title="点击切换分组（创意 / 产品设计）" onclick="event.stopPropagation(); changeBenchCategory('${esc(b.id)}', '${nextCat}')">
                ${catLabel}
              </button>
              <span class="status-btn ${done ? 'published' : ''}" style="cursor:default;">
                <span class="status-dot"></span>${done ? '已复刻' : '待复刻'}
              </span>
            </div>
            <div class="card-actions">
              <button class="ref-link ${fused ? 'active' : ''}" onclick="event.stopPropagation(); toggleFuseBench('${esc(b.id)}')">
                ${fused ? '已选融合' : '+ 融合'}
              </button>
              ${b.feishu_doc_url
                ? `<a class="card-feishu-btn synced" href="${esc(b.feishu_doc_url)}" target="_blank" rel="noopener" title="打开已存入的飞书文档" onclick="event.stopPropagation()">飞书 ↗</a>`
                : `<button class="card-feishu-btn" title="通过 lark-cli 直接存入飞书云文档" onclick="event.stopPropagation(); saveBenchToFeishuCard('${esc(b.id)}', this)">存飞书</button>`}
              <button class="card-del-btn" title="删除对标视频" onclick="event.stopPropagation(); deleteBenchmarkCard('${esc(b.id)}')">删除</button>
            </div>
          </div>
        </div>
      </article>
    `;
  }).join('');
}

function toggleBenchBatchMode(forceVal) {
  state.benchBatchMode = typeof forceVal === 'boolean' ? forceVal : !state.benchBatchMode;
  if (!state.benchBatchMode) state.selectedBenchIds.clear();
  renderBenchGrid();
}

function toggleSelectBench(bid) {
  if (state.selectedBenchIds.has(bid)) state.selectedBenchIds.delete(bid);
  else state.selectedBenchIds.add(bid);
  renderBenchGrid();
}

function selectAllVisibleBenches() {
  state.lastVisibleBenchIds.forEach(id => state.selectedBenchIds.add(id));
  renderBenchGrid();
}

function clearSelectedBenches() {
  state.selectedBenchIds.clear();
  renderBenchGrid();
}

function updateBenchBatchBar() {
  const bar = document.getElementById('bench-batch-bar');
  const btn = document.getElementById('btn-bench-batch');
  const cnt = document.getElementById('bench-batch-count');
  const delBtn = document.getElementById('btn-bench-batch-del');
  const show = state.benchBatchMode && state.benchmarks.length > 0;
  if (bar) bar.style.display = show ? 'flex' : 'none';
  if (btn) {
    btn.textContent = state.benchBatchMode ? '退出管理' : '批量管理';
    btn.classList.toggle('btn-danger', state.benchBatchMode);
  }
  const n = state.selectedBenchIds.size;
  if (cnt) cnt.textContent = n;
  if (delBtn) {
    delBtn.disabled = n === 0;
    delBtn.textContent = n > 0 ? `批量删除 (${n})` : '批量删除';
  }
  const fsBtn = document.getElementById('btn-bench-batch-feishu');
  if (fsBtn) {
    fsBtn.disabled = n === 0;
    fsBtn.textContent = n > 0 ? `批量存飞书 (${n})` : '批量存飞书';
  }
}

async function confirmBatchDeleteBenchmarks() {
  const ids = [...state.selectedBenchIds];
  if (!ids.length) return;
  if (!confirm(`确认批量删除选中的 ${ids.length} 条对标视频？对应的本地拆解缓存也会一并清理。`)) return;
  try {
    const res = await api('/api/benchmarks/batch-delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bench_ids: ids }),
    });
    ids.forEach(id => {
      state.selectedBenchIds.delete(id);
      state.fuseBenchIds.delete(id);
    });
    if (state.currentBench && ids.includes(state.currentBench.id)) {
      state.currentBench = null;
      backToBenchGrid();
    }
    toast(`已批量删除 ${res.deleted ?? ids.length} 条对标视频`);
    await loadBenchmarks();
  } catch (e) {
    toast('批量删除失败：' + e.message, true);
  }
}

function toggleFuseBench(benchId) {
  if (state.fuseBenchIds.has(benchId)) state.fuseBenchIds.delete(benchId);
  else state.fuseBenchIds.add(benchId);
  renderBenchGrid();
}

function clearFuseSelection() {
  state.fuseBenchIds.clear();
  document.getElementById('multi-remix-box').style.display = 'none';
  renderBenchGrid();
}

function updateFuseBar() {
  const n = state.fuseBenchIds.size;
  const btnOpen = document.getElementById('btn-open-fuse');
  const btnClear = document.getElementById('btn-clear-fuse');
  const cnt = document.getElementById('fuse-count');
  if (cnt) cnt.textContent = n;
  if (btnOpen) btnOpen.style.display = n >= 2 ? 'inline-flex' : 'none';
  if (btnClear) btnClear.style.display = n >= 1 ? 'inline-flex' : 'none';
}

function toggleMultiRemixBox() {
  const box = document.getElementById('multi-remix-box');
  box.style.display = box.style.display === 'none' ? 'block' : 'none';
}

async function generateMultiRemixPrompt() {
  const ids = [...state.fuseBenchIds];
  if (ids.length < 2) return toast('请至少勾选 2 条对标爆款', true);
  try {
    const res = await api('/api/benchmarks/multi-prompt', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        bench_ids: ids,
        target_topic: document.getElementById('multi-remix-topic').value.trim(),
        target_style: document.getElementById('multi-remix-style').value,
      }),
    });
    const out = document.getElementById('multi-remix-output');
    out.value = res.prompt;
    out.style.display = 'block';
    navigator.clipboard.writeText(res.prompt).catch(() => {});
    toast(`已生成 ${ids.length} 条爆款融合复刻指令并复制到剪贴板`);
  } catch (e) {
    toast(e.message, true);
  }
}

function openBenchDetail(benchId) {
  document.getElementById('remix-list-view').style.display = 'none';
  document.getElementById('remix-detail-view').style.display = 'block';
  const sel = document.getElementById('bench-select');
  if (sel) sel.value = benchId;
  selectBenchmark(benchId);
}

function backToBenchGrid() {
  const vid = document.getElementById('bench-video');
  if (vid) vid.pause();
  document.getElementById('remix-detail-view').style.display = 'none';
  document.getElementById('remix-list-view').style.display = 'block';
  renderBenchGrid();
}

function selectBenchmark(benchId) {
  const b = state.benchmarks.find(x => x.id === benchId);
  if (!b) return;
  state.currentBench = b;
  const catSel = document.getElementById('bench-detail-cat');
  if (catSel) catSel.value = b.category === 'product' ? 'product' : 'creative';

  const vid = document.getElementById('bench-video');
  vid.src = benchMediaUrl(b.video_rel);
  vid.poster = b.cover_rel ? benchMediaUrl(b.cover_rel) : '';

  document.getElementById('bench-pacing').textContent = b.pacing_summary || '';
  document.getElementById('bench-sb-link').style.display = b.storyboard_rel ? 'inline' : 'none';

  const segBox = document.getElementById('bench-segments');
  const segs = b.segments || [];
  segBox.innerHTML = segs.length ? segs.map(s => `
    <div class="seg-item" onclick="seekBenchVideo(${s.start})">
      ${s.frame_rel ? `<img class="seg-thumb" src="${benchMediaUrl(s.frame_rel)}" loading="lazy" />` : ''}
      <div style="flex:1; min-width:0;">
        <div class="seg-meta">
          <span>${s.start.toFixed(1)}s - ${s.end.toFixed(1)}s</span>
          <span class="seg-role">${esc(s.role)}</span>
        </div>
        <div class="seg-text">${esc(s.text)}</div>
      </div>
    </div>
  `).join('') : '<div style="color:var(--ink-3); font-size:12px; padding:16px 0;">该视频未检测到清晰人声台词（纯音乐/画面片），可直接查看上方分镜大图复刻视觉节奏。</div>';

  document.getElementById('remix-topic').value = b.remix_topic || '';
  document.getElementById('remix-editor').value = b.remix_script || '';
  updateDetailFeishuUI(b);
  updateRemixStats();
}

// ---------------- Feishu Sync (lark-cli) ----------------

async function loadFeishuState(forceRefresh = false) {
  if (state.feishu.loaded && !forceRefresh) {
    renderFeishuBar();
    return;
  }
  const stText = document.getElementById('feishu-status-text');
  if (stText && forceRefresh) stText.textContent = '刷新飞书目录中...';
  try {
    const statusRes = await api('/api/feishu/status');
    state.feishu.connected = Boolean(statusRes.connected);
    state.feishu.user_name = statusRes.user_name || '';
    state.feishu.folder_token = statusRes.folder_token || '';
    state.feishu.folder_name = statusRes.folder_name || '';
    state.feishu.folder_url = statusRes.folder_url || '';
    state.feishu.include_storyboard = Boolean(statusRes.include_storyboard);
    state.feishu.note = statusRes.note || '';

    if (state.feishu.connected) {
      try {
        const foldersRes = await api('/api/feishu/folders');
        state.feishu.folders = foldersRes.items || [];
      } catch (fe) {
        state.feishu.folders = [];
      }
    } else {
      state.feishu.folders = [];
    }
    state.feishu.loaded = true;
    renderFeishuBar();
  } catch (e) {
    state.feishu.connected = false;
    state.feishu.note = e.message;
    renderFeishuBar();
  }
}

function renderFeishuBar() {
  const dot = document.getElementById('feishu-dot');
  const txt = document.getElementById('feishu-status-text');
  const sel = document.getElementById('feishu-folder-select');
  const sb = document.getElementById('feishu-inc-sb');
  const link = document.getElementById('feishu-folder-link');
  if (!dot || !txt || !sel) return;

  dot.classList.toggle('ok', state.feishu.connected);
  dot.classList.toggle('err', !state.feishu.connected && state.feishu.loaded);
  if (state.feishu.connected) {
    txt.textContent = state.feishu.user_name
      ? `飞书已连接（${state.feishu.user_name}）`
      : '飞书已连接';
  } else if (state.feishu.loaded) {
    txt.textContent = '飞书未连接（请先执行 lark-cli auth login）';
  } else {
    txt.textContent = '飞书状态检测中...';
  }

  const folders = state.feishu.folders || [];
  const curTok = state.feishu.folder_token || '';
  const opts = ['<option value="">自动创建「对标复刻文案库」</option>'];
  const seen = new Set(['']);
  folders.forEach(f => {
    if (!f.token || seen.has(f.token)) return;
    seen.add(f.token);
    opts.push(`<option value="${esc(f.token)}">${esc(f.name)}</option>`);
  });
  if (curTok && !seen.has(curTok)) {
    opts.push(`<option value="${esc(curTok)}">${esc(state.feishu.folder_name || curTok)}</option>`);
  }
  sel.innerHTML = opts.join('');
  sel.value = curTok;

  if (sb) sb.checked = Boolean(state.feishu.include_storyboard);
  if (link) {
    const fUrl = state.feishu.folder_url || (curTok ? `https://my.feishu.cn/drive/folder/${curTok}` : '');
    if (fUrl) {
      link.href = fUrl;
      link.style.display = 'inline';
    } else {
      link.style.display = 'none';
    }
  }
}

async function onFeishuFolderChange(token) {
  const folderObj = (state.feishu.folders || []).find(f => f.token === token);
  try {
    const res = await api('/api/feishu/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        folder_token: token,
        folder_name: folderObj ? folderObj.name : '',
        folder_url: folderObj ? folderObj.url : '',
      }),
    });
    const cfg = res.config || {};
    state.feishu.folder_token = cfg.folder_token || '';
    state.feishu.folder_name = cfg.folder_name || '';
    state.feishu.folder_url = cfg.folder_url || '';
    renderFeishuBar();
    toast(folderObj ? `飞书默认目录已切换为「${folderObj.name}」` : '已切回自动目录「对标复刻文案库」');
  } catch (e) {
    toast('保存飞书目录失败：' + e.message, true);
  }
}

async function onFeishuStoryboardToggle(checked) {
  try {
    await api('/api/feishu/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ include_storyboard: Boolean(checked) }),
    });
    state.feishu.include_storyboard = Boolean(checked);
    toast(checked ? '存入飞书时将附带分镜速览图' : '已设为仅存纯文案（速度更快）');
  } catch (e) {
    toast(e.message, true);
  }
}

async function promptCreateFeishuFolder() {
  const name = prompt('请输入要在飞书云盘根目录新建的文件夹名称：', '对标复刻文案库');
  if (!name || !name.trim()) return;
  try {
    toast('正在创建飞书文件夹...');
    const res = await api('/api/feishu/folders', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name.trim(), set_as_default: true }),
    });
    const f = res.folder;
    state.feishu.folder_token = f.token;
    state.feishu.folder_name = f.name;
    state.feishu.folder_url = f.url;
    state.feishu.folders = [f, ...(state.feishu.folders || []).filter(x => x.token !== f.token)];
    renderFeishuBar();
    toast(`已创建并选中飞书文件夹「${f.name}」`);
  } catch (e) {
    toast('创建飞书文件夹失败：' + e.message, true);
  }
}

function updateDetailFeishuUI(b) {
  const btn = document.getElementById('btn-save-feishu');
  const link = document.getElementById('bench-feishu-link');
  if (!btn || !link) return;
  if (b && b.feishu_doc_url) {
    btn.textContent = '更新到飞书';
    link.href = b.feishu_doc_url;
    link.style.display = 'inline-flex';
  } else {
    btn.textContent = '存入飞书';
    link.style.display = 'none';
  }
}

function _applyBenchUpdate(updated) {
  if (!updated || !updated.id) return;
  const idx = state.benchmarks.findIndex(x => x.id === updated.id);
  if (idx >= 0) state.benchmarks[idx] = updated;
  if (state.currentBench && state.currentBench.id === updated.id) {
    state.currentBench = updated;
    updateDetailFeishuUI(updated);
  }
}

async function saveBenchToFeishuCard(benchId, btnEl) {
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = '存入中...';
  }
  try {
    const res = await api(`/api/benchmarks/${encodeURIComponent(benchId)}/feishu`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        folder_token: state.feishu.folder_token || '',
        include_storyboard: state.feishu.include_storyboard,
      }),
    });
    if (res.folder_token && !state.feishu.folder_token) {
      state.feishu.folder_token = res.folder_token;
      state.feishu.folder_name = res.folder_name || '对标复刻文案库';
      state.feishu.folder_url = `https://my.feishu.cn/drive/folder/${res.folder_token}`;
      loadFeishuState(true);
    }
    _applyBenchUpdate(res.benchmark);
    renderBenchGrid();
    toast(res.action === 'updated' ? '已同步更新到飞书云文档' : '已存入飞书云文档');
  } catch (e) {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = '存飞书';
    }
    toast('存入飞书失败：' + e.message, true);
  }
}

async function saveCurrentBenchToFeishu(forceNew = false) {
  const b = state.currentBench;
  if (!b) return;
  const btn = document.getElementById('btn-save-feishu');
  const prevText = btn ? btn.textContent : '存入飞书';
  if (btn) {
    btn.disabled = true;
    btn.textContent = '同步飞书中...';
  }
  try {
    const res = await api(`/api/benchmarks/${encodeURIComponent(b.id)}/feishu`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        remix_topic: document.getElementById('remix-topic').value.trim(),
        remix_script: document.getElementById('remix-editor').value,
        folder_token: state.feishu.folder_token || '',
        force_new: Boolean(forceNew),
        include_storyboard: state.feishu.include_storyboard,
      }),
    });
    if (res.folder_token && !state.feishu.folder_token) {
      state.feishu.folder_token = res.folder_token;
      state.feishu.folder_name = res.folder_name || '对标复刻文案库';
      state.feishu.folder_url = `https://my.feishu.cn/drive/folder/${res.folder_token}`;
      loadFeishuState(true);
    }
    _applyBenchUpdate(res.benchmark);
    toast(res.action === 'updated' ? '文案已同步更新到飞书云文档' : '文案已存入飞书云文档');
  } catch (e) {
    toast('存入飞书失败：' + e.message, true);
  } finally {
    if (btn) {
      btn.disabled = false;
      updateDetailFeishuUI(state.currentBench);
      if (!state.currentBench) btn.textContent = prevText;
    }
  }
}

async function batchSaveSelectedBenchesToFeishu() {
  const ids = [...state.selectedBenchIds];
  if (!ids.length) return;
  const btn = document.getElementById('btn-bench-batch-feishu');
  if (btn) {
    btn.disabled = true;
    btn.textContent = `存入中 (0/${ids.length})...`;
  }
  try {
    toast(`正在通过 lark-cli 逐条存入 ${ids.length} 篇飞书文档，请稍候...`);
    const res = await api('/api/benchmarks/batch-feishu', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        bench_ids: ids,
        folder_token: state.feishu.folder_token || '',
        include_storyboard: state.feishu.include_storyboard,
      }),
    });
    if (res.folder_token && !state.feishu.folder_token) {
      state.feishu.folder_token = res.folder_token;
      state.feishu.folder_name = res.folder_name || '对标复刻文案库';
      state.feishu.folder_url = res.folder_url || `https://my.feishu.cn/drive/folder/${res.folder_token}`;
      loadFeishuState(true);
    }
    const okN = (res.succeeded || []).length;
    const failN = (res.failed || []).length;
    await loadBenchmarks();
    if (failN === 0) {
      toast(`成功存入 ${okN} 篇文案到飞书云文档`);
    } else {
      toast(`成功 ${okN} 篇，失败 ${failN} 篇（${res.failed[0]?.error || ''}）`, true);
    }
  } catch (e) {
    toast('批量存飞书失败：' + e.message, true);
  } finally {
    updateBenchBatchBar();
  }
}

function seekBenchVideo(sec) {
  const vid = document.getElementById('bench-video');
  if (!vid) return;
  vid.currentTime = sec;
  vid.play().catch(() => {});
}

function openBenchStoryboard() {
  if (state.currentBench?.storyboard_rel) {
    openLightbox(benchMediaUrl(state.currentBench.storyboard_rel));
  }
}

function copyBenchPath(kind) {
  const b = state.currentBench;
  if (!b) return;
  let text = '';
  let label = '';
  if (kind === 'video') {
    text = b.video_abs_path || '';
    label = '视频本地路径';
  } else if (kind === 'transcript') {
    text = b.transcript_abs_path || '';
    label = '文案本地路径';
  } else {
    text = `视频：${b.video_abs_path || ''}\n文案：${b.transcript_abs_path || ''}`;
    label = '视频与文案路径';
  }
  navigator.clipboard.writeText(text).then(() => toast(`已复制${label}`)).catch(() => toast('复制失败', true));
}

async function openBenchFolder() {
  if (!state.currentBench) return;
  try {
    await api(`/api/benchmarks/${encodeURIComponent(state.currentBench.id)}/open-folder`, { method: 'POST' });
    toast('已打开本地文件夹');
  } catch (e) {
    toast(e.message, true);
  }
}

let _jobPollTimer = null;
const _knownDoneJobIds = new Set();

function renderBenchJobs(jobs) {
  const card = document.getElementById('remix-queue-card');
  const listEl = document.getElementById('remix-queue-list');
  const sumEl = document.getElementById('rq-summary');
  if (!card || !listEl) return;

  if (!jobs.length) {
    card.style.display = 'none';
    return;
  }
  card.style.display = 'block';

  const activeCount = jobs.filter(j => !['done', 'error'].includes(j.stage)).length;
  sumEl.textContent = activeCount > 0
    ? `并发拆解中：${activeCount} 个进行中 · 可继续粘贴或拖入更多视频`
    : `拆解队列（共 ${jobs.length} 条已完成）`;

  listEl.innerHTML = jobs.map(j => {
    const isDone = j.stage === 'done';
    const isErr = j.stage === 'error';
    const icon = isDone
      ? '<span style="color:#16A34A; font-weight:700;">✓</span>'
      : isErr
      ? '<span style="color:#DC2626; font-weight:700;">✕</span>'
      : '<span class="spinner"></span>';
    const catTag = j.category === 'product' ? '产品设计' : '创意';
    const msgCls = isErr ? 'err' : isDone ? 'ok' : '';
    const msgText = isErr ? (j.error || j.message).slice(0, 70) : j.message;
    const barCls = isDone ? 'done' : isErr ? 'error' : '';
    const openBtn = isDone && j.bench_id
      ? `<button class="btn btn-ghost btn-sm" style="padding:2px 8px;" onclick="openBenchDetail('${esc(j.bench_id)}')">查看 →</button>`
      : '';
    return `
      <div class="queue-row">
        <div class="queue-row-top">
          <div class="queue-row-left">
            ${icon}
            <span class="queue-label" title="${esc(j.label)}">[${catTag}] ${esc(j.label)}</span>
          </div>
          <span class="queue-msg ${msgCls}" title="${esc(j.error || j.message)}">${esc(msgText)}</span>
          <span class="progress-timer">${j.elapsed_sec.toFixed(1)}s</span>
          ${openBtn}
        </div>
        <div class="queue-bar">
          <div class="queue-bar-fill ${barCls}" style="width:${j.progress}%;"></div>
        </div>
      </div>
    `;
  }).join('');
}

async function pollBenchJobs() {
  try {
    const res = await api('/api/benchmarks/jobs');
    const jobs = res.items || [];
    renderBenchJobs(jobs);

    let newlyDone = false;
    for (const j of jobs) {
      if (j.stage === 'done' && !_knownDoneJobIds.has(j.id)) {
        _knownDoneJobIds.add(j.id);
        newlyDone = true;
      }
    }
    if (newlyDone) {
      await loadBenchmarks();
      if (state.currentBench) {
        const refreshed = state.benchmarks.find(x => x.id === state.currentBench.id);
        if (refreshed) selectBenchmark(refreshed.id);
      }
    }

    const hasActive = jobs.some(j => !['done', 'error'].includes(j.stage));
    if (hasActive) {
      if (!_jobPollTimer) {
        _jobPollTimer = setInterval(pollBenchJobs, 900);
      }
    } else if (_jobPollTimer) {
      clearInterval(_jobPollTimer);
      _jobPollTimer = null;
    }
  } catch (_) {}
}

async function clearFinishedBenchJobs() {
  try {
    await api('/api/benchmarks/jobs/finished', { method: 'DELETE' });
    await pollBenchJobs();
  } catch (e) {
    toast(e.message, true);
  }
}

async function submitBenchUrl() {
  const inp = document.getElementById('remix-url-input');
  const text = inp.value.trim();
  if (!text) return toast('请先粘贴抖音分享口令或视频链接', true);
  const cat = document.getElementById('remix-intake-category')?.value || 'creative';
  try {
    const res = await api('/api/benchmarks/jobs/url', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, category: cat }),
    });
    inp.value = '';
    const cnt = (res.jobs || []).length;
    toast(`已加入并发队列（${cnt} 条），可继续粘贴下一条`);
    pollBenchJobs();
  } catch (e) {
    toast(e.message, true);
  }
}

async function submitBenchFiles(fileList) {
  const files = [...(fileList || [])];
  if (!files.length) return;
  const cat = document.getElementById('remix-intake-category')?.value || 'creative';
  document.getElementById('remix-file-input').value = '';
  let queued = 0;
  await Promise.all(files.map(async f => {
    const fd = new FormData();
    fd.append('file', f);
    fd.append('category', cat);
    try {
      await api('/api/benchmarks/jobs/upload', { method: 'POST', body: fd });
      queued++;
    } catch (e) {
      toast(`${f.name} 提交失败：${e.message}`, true);
    }
  }));
  if (queued) {
    toast(`已加入并发队列（${queued} 个本地视频），可继续添加`);
    pollBenchJobs();
  }
}

async function removeCurrentBenchmark() {
  if (!state.currentBench) return;
  if (!confirm('确认删除这条对标拆解记录？')) return;
  try {
    await api(`/api/benchmarks/${encodeURIComponent(state.currentBench.id)}`, { method: 'DELETE' });
    state.fuseBenchIds.delete(state.currentBench.id);
    state.currentBench = null;
    toast('已删除');
    backToBenchGrid();
    await loadBenchmarks();
  } catch (e) {
    toast(e.message, true);
  }
}

async function deleteBenchmarkCard(benchId) {
  const b = state.benchmarks.find(x => x.id === benchId);
  if (!confirm(`确认删除对标视频「${b?.title || benchId}」？本地拆解缓存也会一并清理。`)) return;
  try {
    await api(`/api/benchmarks/${encodeURIComponent(benchId)}`, { method: 'DELETE' });
    state.fuseBenchIds.delete(benchId);
    if (state.currentBench && state.currentBench.id === benchId) {
      state.currentBench = null;
      backToBenchGrid();
    }
    toast('已删除');
    await loadBenchmarks();
  } catch (e) {
    toast('删除失败：' + e.message, true);
  }
}

async function retranscribeCurrentBenchmark() {
  if (!state.currentBench) return;
  try {
    await api(`/api/benchmarks/${encodeURIComponent(state.currentBench.id)}/retranscribe-job`, { method: 'POST' });
    toast('已加入后台高精度识别队列');
    pollBenchJobs();
  } catch (e) {
    toast(e.message, true);
  }
}

async function generateRemixPrompt() {
  if (!state.currentBench) return;
  try {
    const res = await api(`/api/benchmarks/${encodeURIComponent(state.currentBench.id)}/prompt`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        target_topic: document.getElementById('remix-topic').value.trim(),
        target_style: document.getElementById('remix-style').value,
      }),
    });
    document.getElementById('remix-editor').value = res.prompt;
    updateRemixStats();
    navigator.clipboard.writeText(res.prompt).catch(() => {});
    toast('已生成 AI 1:1 复刻指令并自动复制到剪贴板');
  } catch (e) {
    toast(e.message, true);
  }
}

function copyRemixText() {
  navigator.clipboard.writeText(document.getElementById('remix-editor').value);
  toast('已复制');
}

async function saveBenchDraft() {
  if (!state.currentBench) return;
  try {
    const updated = await api(`/api/benchmarks/${encodeURIComponent(state.currentBench.id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        remix_topic: document.getElementById('remix-topic').value.trim(),
        remix_script: document.getElementById('remix-editor').value,
      }),
    });
    const idx = state.benchmarks.findIndex(x => x.id === updated.id);
    if (idx >= 0) state.benchmarks[idx] = updated;
    state.currentBench = updated;
    toast('草稿已暂存');
  } catch (e) {
    toast(e.message, true);
  }
}

function updateRemixStats() {
  const txt = document.getElementById('remix-editor')?.value || '';
  const cn = (txt.match(/[\u4e00-\u9fa5]/g) || []).length;
  const en = (txt.match(/[A-Za-z0-9]+/g) || []).length;
  const units = cn + en;
  document.getElementById('remix-stats-line').textContent =
    `当前净字 ${units.toLocaleString()} · 云希 +22% 约 ${fmtDur(units / 4.9) || '0s'}`;
  const b = state.currentBench;
  document.getElementById('remix-compare-hint').textContent = b
    ? `原片对照：${b.char_count} 字 / ${fmtDur(b.duration_sec)}（语速 ${b.chars_per_sec} 字/秒）`
    : '';
}

async function createProjectFromBench() {
  if (!state.currentBench) return;
  const topic = document.getElementById('remix-topic').value.trim();
  if (!topic) return toast('请先在上方填写你要复刻成的「主题名称」', true);
  try {
    const res = await api(`/api/benchmarks/${encodeURIComponent(state.currentBench.id)}/create-project`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        topic,
        remix_script: document.getElementById('remix-editor').value,
        style_tag: document.getElementById('remix-style').value,
        clone_template_from: '2026-11-19_视频号AI新闻/xili-remotion',
      }),
    });
    toast(`已创建复刻项目：${res.project.id}`);
    await refreshAll();
    state.editorCurrentProjectId = res.project.id;
    switchView('studio');
  } catch (e) {
    toast(e.message, true);
  }
}

// Sync cross-app link URL from backend env (non-blocking)
(async function syncSuiteLinks() {
  try {
    const res = await fetch('/api/suite-links');
    if (!res.ok) return;
    const data = await res.json();
    const link = document.getElementById('link-qwen-studio');
    if (link && data.qwen_studio_url) link.href = data.qwen_studio_url;
  } catch (_) {}
})();
