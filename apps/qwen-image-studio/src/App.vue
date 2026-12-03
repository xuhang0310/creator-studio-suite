<script setup>
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from "vue";
import GenerationForm from "./components/GenerationForm.vue";
import ResultPanel from "./components/ResultPanel.vue";
import TaskHistory from "./components/TaskHistory.vue";
import CanvasBoard from "./components/CanvasBoard.vue";
import PreviewDialog from "./components/PreviewDialog.vue";
import ProjectsCenter from "./components/ProjectsCenter.vue";
import MediaLibrary from "./components/MediaLibrary.vue";
import SettingsCenter from "./components/SettingsCenter.vue";
import ColabVideoSettings from "./components/ColabVideoSettings.vue";
import SetupWizard from "./components/SetupWizard.vue";
import EngineSwitch from "./components/EngineSwitch.vue";
import AppIcon from "./components/AppIcon.vue";
import { useWorkbench } from "./composables/useWorkbench";
import { useTheme } from "./composables/useTheme";
const store = useWorkbench(),
  { s } = store;
const { theme, setTheme } = useTheme();
const copyWorkbenchUrl =
  import.meta.env.VITE_COPY_WORKBENCH_URL || "http://127.0.0.1:8765";
const importInput = ref(),
  setupOpen = ref(false),
  projectMenuOpen = ref(false),
  navEl = ref(),
  navThumb = ref({ y: 0, h: 40, visible: false }),
  routeBarKey = ref(0),
  routeBarActive = ref(false);
let routeBarTimer;
function syncNavThumb() {
  const el = navEl.value;
  if (!el) return;
  const activeBtn = el.querySelector("button.active");
  if (!activeBtn) {
    navThumb.value = { ...navThumb.value, visible: false };
    return;
  }
  navThumb.value = {
    y: activeBtn.offsetTop,
    h: activeBtn.offsetHeight,
    visible: true,
  };
}
function triggerRouteBar() {
  routeBarKey.value += 1;
  routeBarActive.value = true;
  clearTimeout(routeBarTimer);
  routeBarTimer = setTimeout(() => {
    routeBarActive.value = false;
  }, 460);
}
const pages = [
  { id: "workbench", label: "工作台", icon: "home" },
  { id: "projects", label: "项目中心", icon: "folder" },
  { id: "library", label: "素材库", icon: "library" },
  { id: "canvas", label: "无限画布", icon: "grid" },
  { id: "cloud-server", label: "云端算力", icon: "server" },
];
const pageTitle = computed(
  () =>
    ({
      workbench: "图像工作台",
      projects: "项目中心",
      library: "素材库",
      canvas: s.currentProject.name,
      "cloud-server": "云端算力与模型部署",
      settings: "设置",
    })[s.view],
);
const saveLabel = computed(
  () =>
    s.saveConflict
      ? "保存冲突"
      : ({
          saved: "已保存",
          error: "保存失败",
          loading: "正在恢复…",
        })[s.saved] || "保存中…",
);
const connectionLabel = computed(() =>
  s.health.state === "online"
    ? s.engine.provider === "api"
      ? "API 已连接"
      : "ComfyUI 已连接"
    : s.engine.provider === "api"
      ? "API 未连接"
      : "ComfyUI 未连接",
);
function configure(provider) {
  store.openSettings("generation", provider);
}
function setup() {
  store.navigate("settings");
  s.settingsTab = "generation";
  setupOpen.value = true;
}
function importFile(event) {
  void store.importProject(event.target.files[0]);
  event.target.value = "";
}
function toggleProjectMenu() {
  projectMenuOpen.value = !projectMenuOpen.value;
}
async function switchProject(id) {
  projectMenuOpen.value = false;
  if (id === s.currentProject.id) return;
  await store.openProject(id, s.view === "settings" ? "canvas" : s.view);
}
function closeProjectMenu(event) {
  if (!event.target.closest(".project-switcher")) projectMenuOpen.value = false;
}
let healthRetry;
watch(
  () => s.health.state,
  (state) => {
    clearTimeout(healthRetry);
    if (state === "offline")
      healthRetry = setTimeout(() => void store.checkHealth(), 5000);
  },
);
function key(event) {
  if (event.key === "Escape" && projectMenuOpen.value) {
    projectMenuOpen.value = false;
    return;
  }
  if (
    s.view === "workbench" &&
    !setupOpen.value &&
    !s.preview &&
    !event.isComposing &&
    (event.ctrlKey || event.metaKey) &&
    event.key === "Enter"
  ) {
    event.preventDefault();
    document.querySelector("#generateForm")?.requestSubmit();
  }
}
watch(
  () => s.view,
  async () => {
    triggerRouteBar();
    await nextTick();
    syncNavThumb();
  },
);
onMounted(() => {
  store.initialize();
  document.addEventListener("keydown", key);
  document.addEventListener("pointerdown", closeProjectMenu);
  window.addEventListener("resize", syncNavThumb);
  nextTick(() => requestAnimationFrame(syncNavThumb));
});
onBeforeUnmount(() => {
  document.removeEventListener("keydown", key);
  document.removeEventListener("pointerdown", closeProjectMenu);
  window.removeEventListener("resize", syncNavThumb);
  clearTimeout(healthRetry);
  clearTimeout(routeBarTimer);
});
</script>
<template>
  <div
    :key="routeBarKey"
    class="route-progress-bar"
    :class="{ 'is-running': routeBarActive }"
    aria-hidden="true"
  ></div>
  <div class="studio-layout" :inert="setupOpen">
    <aside class="studio-sidebar" aria-label="主导航">
      <button
        class="studio-brand"
        aria-label="返回工作台"
        @click="store.navigate('workbench')"
      >
        <span class="brand-mark"><AppIcon name="image" /></span
        ><span><strong>Qwen Image</strong><small>创作工作室</small></span>
      </button>
      <div class="sidebar-label">工作空间</div>
      <nav ref="navEl" class="studio-navigation">
        <span
          class="nav-sliding-thumb"
          aria-hidden="true"
          :style="{
            transform: `translateY(${navThumb.y}px)`,
            height: `${navThumb.h}px`,
            opacity: navThumb.visible ? 1 : 0,
          }"
        ></span>
        <button
          v-for="page in pages"
          :key="page.id"
          :id="'nav-' + page.id"
          :aria-label="page.label"
          :title="page.label"
          :class="{ active: s.view === page.id }"
          :aria-current="s.view === page.id ? 'page' : undefined"
          :disabled="s.projectBusy"
          @click="store.navigate(page.id)"
        >
          <AppIcon :name="page.icon" /><span>{{ page.label }}</span
          ><span v-if="page.id === 'projects'" class="nav-count">{{
            s.projects.length
          }}</span
          ><span
            v-if="page.id === 'cloud-server' && s.colabStatus?.state && s.colabStatus.state !== 'idle'"
            class="colab-status-dot nav-cloud-dot"
            :data-state="s.colabStatus.state"
            :title="'云端服务器：' + s.colabStatus.state"
          ></span>
        </button>
      </nav>
      <div class="sidebar-current">
        <span class="sidebar-label">当前项目</span
        ><button
          :disabled="s.projectBusy || !s.ready"
          @click="store.navigate('canvas')"
        >
          <AppIcon name="folder" /><span>{{
            s.currentProject.name
          }}</span></button
        ><small
          class="save-status"
          :class="['is-' + s.saved, { 'save-error': s.saved === 'error' }]"
          :title="
            s.saved === 'error' ? s.saveError : '项目画布与记录自动保存到本机'
          "
          role="status"
          ><AppIcon
            :name="s.saved === 'saved' ? 'check' : 'refresh'"
            :class="{ spinning: !['saved', 'error'].includes(s.saved) }"
          />{{ saveLabel }}</small
        ><template v-if="s.saveConflict">
          <button class="sidebar-retry" @click="store.exportProject">
            导出草稿
          </button>
          <button class="sidebar-retry" @click="store.reloadSavedProject">
            载入已保存版本
          </button>
        </template>
        <button
          v-else-if="s.saved === 'error'"
          class="sidebar-retry"
          @click="store.flush"
        >
          重试保存
        </button>
      </div>
      <div class="sidebar-bottom">
        <button
          id="nav-settings"
          aria-label="设置"
          title="设置"
          :class="{ active: s.view === 'settings' }"
          :disabled="s.projectBusy"
          @click="store.openSettings(s.settingsTab)"
        >
          <AppIcon name="settings" /><span>设置</span></button
        ><small>本机保存 · 项目自动同步</small>
      </div>
    </aside>
    <div class="studio-content" :inert="s.projectBusy">
      <header v-show="!s.boardOpen" class="studio-header">
        <div>
          <span class="header-eyebrow">{{
            s.view === "workbench" ? "创作" : "工作空间"
          }}</span>
          <h1>{{ pageTitle }}</h1>
        </div>
        <div class="studio-header-actions">
          <div class="project-switcher" :class="{ open: projectMenuOpen }">
            <button
              class="project-switcher-button"
              :disabled="s.projectBusy || !s.ready || !s.projects.length"
              aria-haspopup="listbox"
              :aria-expanded="projectMenuOpen"
              :title="'当前项目：' + s.currentProject.name"
              @click="toggleProjectMenu"
            >
              <AppIcon name="folder" /><span class="project-switcher-name">{{
                s.currentProject.name
              }}</span
              ><AppIcon name="chevron" class="project-switcher-chevron" />
            </button>
            <div
              v-if="projectMenuOpen"
              class="project-switcher-menu"
              role="listbox"
              aria-label="切换项目"
            >
              <button
                v-for="project in s.projects"
                :key="project.id"
                role="option"
                :aria-selected="project.id === s.currentProject.id"
                :class="{ active: project.id === s.currentProject.id }"
                @click="switchProject(project.id)"
              >
                <AppIcon name="check" class="project-switcher-check" /><span>{{
                  project.name
                }}</span>
              </button>
            </div>
          </div>
          <button
            id="connectionPill"
            class="connection-pill"
            :data-state="s.health.state"
            :class="{ 'is-offline': s.health.state === 'offline' }"
            :title="
              s.health.state === 'offline'
                ? '连接失败，点击重试（5 秒后也会自动重试）'
                : '点击重新检查连接'
            "
            @click="store.checkHealth"
          >
            <span class="status-dot"></span
            ><span id="connectionText">{{
              s.health.state === "checking"
                ? "正在检查连接"
                : connectionLabel +
                  (s.health.state === "offline" ? " · 点击重试" : "")
            }}</span>
            <AppIcon
              v-if="s.health.state === 'offline'"
              name="refresh"
              class="connection-retry-icon"
            />
          </button>
          <button
            v-if="s.view === 'workbench'"
            id="openBoard"
            class="ghost-button"
            @click="store.navigate('canvas')"
          >
            <AppIcon name="grid" />打开画布
          </button>
          <a
            id="openCopyWorkbench"
            class="ghost-button"
            :href="copyWorkbenchUrl"
            target="_blank"
            rel="noopener"
            title="跳转到自媒体文案与爆款拆解工作台"
            style="text-decoration: none"
          >
            <AppIcon name="folder" />文案工作台 ↗
          </a>
          <div
            class="theme-toggle"
            :data-theme="theme"
            role="group"
            aria-label="切换浅色或深色主题"
          >
            <span class="theme-toggle-thumb" aria-hidden="true"></span>
            <button
              type="button"
              aria-label="浅色主题"
              title="浅色主题"
              :aria-pressed="theme === 'light'"
              @click="setTheme('light', $event)"
            >
              <AppIcon name="sun" />
            </button>
            <button
              type="button"
              aria-label="深色主题"
              title="深色主题"
              :aria-pressed="theme === 'dark'"
              @click="setTheme('dark', $event)"
            >
              <AppIcon name="moon" />
            </button>
          </div>
        </div>
      </header>
      <div v-show="s.view === 'workbench'" class="app-shell workbench-page">
        <EngineSwitch :store="store" @configure="configure" />
        <main class="workspace">
          <GenerationForm :store="store" /><ResultPanel
            :store="store"
          /><TaskHistory :store="store" />
        </main>
      </div>
      <ProjectsCenter
        v-if="s.view === 'projects'"
        :store="store"
        @import="importInput.click()"
      />
      <SettingsCenter
        v-if="s.view === 'settings'"
        :store="store"
        @setup-local="setup"
      />
      <MediaLibrary v-if="s.view === 'library'" :store="store" />
      <div v-if="s.view === 'cloud-server'" class="cloud-server-page">
        <ColabVideoSettings :store="store" standalone />
      </div>
      <CanvasBoard :store="store" @configure-engine="configure" />
    </div>
    <input
      ref="importInput"
      class="hidden"
      type="file"
      accept="application/json,.json"
      @change="importFile"
    />
  </div>
  <SetupWizard
    :open="setupOpen"
    :auto-check="s.ready && s.engine.provider === 'local'"
    return-label="返回设置"
    @close="setupOpen = false"
    @needs-setup="store.toast('本地引擎需要配置，请打开设置 → 本地模型')"
    @changed="store.checkHealth"
  />
  <PreviewDialog :preview="s.preview" @close="s.preview = null" />
  <div class="toast-stack" role="status" aria-live="polite">
    <div
      v-for="item in s.toasts"
      :key="item.id"
      class="toast"
      :class="['toast-' + item.kind, 'is-visible']"
    >
      <span class="toast-message">{{ item.message }}</span>
      <button
        class="toast-close"
        aria-label="关闭通知"
        @click="store.dismissToast(item.id)"
      >
        <AppIcon name="close" />
      </button>
    </div>
  </div>
</template>
