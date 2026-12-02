<script setup>
import { computed, ref } from "vue";
import AppIcon from "./AppIcon.vue";
import VideoReferences from "./VideoReferences.vue";
import VideoPromptViewer from "./VideoPromptViewer.vue";
import { originalVideoPrompt } from "../../shared/video-inline.mjs";
import {
  videoQualities,
  videoRatios,
  videoDurations,
} from "../../shared/video.mjs";
const props = defineProps({
  model: Object,
  reference: Object,
  references: { type: Array, default: () => [] },
  referenceCount: Number,
  disabled: Boolean,
  engine: Object,
});
const emit = defineEmits([
  "submit",
  "remove-reference",
  "check-engine",
  "upload-references",
  "optimize",
  "configure-ai",
]);
const promptView = ref(null);
const original = computed(() => originalVideoPrompt(props.model));
const referenceItems = computed(() =>
  props.references.map((r, i) => ({
    ...r,
    key: r.id,
    role:
      props.model.referenceRoles?.[r.id] || (i === 0 ? "character" : "scene"),
  })),
);
function setRole(id, role) {
  props.model.referenceRoles ||= {};
  props.model.referenceRoles[id] = role;
}
const isColab = computed(() => props.engine?.videoProvider === "colab");
const colabReady = computed(
  () =>
    !!props.engine?.colab?.bootstrapped &&
    ["ready", "running"].includes(props.engine?.colab?.state),
);
const busy = computed(
  () =>
    props.disabled ||
    props.model.referencesUploading ||
    !!props.model.inlinePending,
);
const dialogueText = computed(() => String(props.model.dialogue || "").trim());
const detectedSpeech = computed(() => {
  if (dialogueText.value) return "";
  const text = String(props.model.prompt || "");
  if (!text.trim()) return "";
  const clean = (s) =>
    String(s || "")
      .replace(/<\/?d>|\[CN\]|\[Chinese\]/gi, "")
      .replace(/^[“”"'「」『』\s]+|[“”"'「」『』\s]+$/g, "")
      .replace(/\s*\r?\n\s*/g, " ")
      .trim();
  const markers =
    "口播(?:内容|台词)?|旁白(?:内容|台词)?|台词|说(?:道|出|着)?|讲述|问(?:道|出|着)?|询问|质问|回答|答(?:道|复)?|回应|喊(?:道|出|着)?|叫(?:道|喊)?|演唱|歌词|唱(?:歌|出|着|道)?|says?|speaks?|asks?|answers?|replies|shouts?|voiceover|narration|sings?|lyrics";
  const neg =
    /(?:不要|不需要|无需|禁止|没有|不会|不能|避免|别|不|without|\bno|\bnot)\s*(?:任何|进行|添加|加上|any\s+)?\s*$/i;
  const re = new RegExp(
    `(${markers})\\s*(?:[:：]\\s*|(?=[“”"「『]))(?:[“”"「『]([\\s\\S]+?)(?:[”"」』“]|$)|([^\\n。！？!?；;]+[。！？!?]*))`,
    "gi",
  );
  const found = [];
  let m;
  while ((m = re.exec(text)) !== null) {
    if (neg.test(text.slice(Math.max(0, m.index - 24), m.index))) continue;
    const line = clean(m[2] || m[3] || "");
    if (line) found.push(line);
  }
  if (found.length) return found.join(" ");
  const qRe = /[“”"「『]([\s\S]{2,220}?)(?:[”"」』“]|$)/g;
  while ((m = qRe.exec(text)) !== null) {
    const line = clean(m[1]);
    if (line) found.push(line);
  }
  return found.join(" ");
});
const currentViewerText = computed(() => {
  const p = props.model.prompt || "";
  const d = dialogueText.value;
  return d ? (p ? `${p}\n\n口播台词（原文）：${d}` : `口播台词（原文）：${d}`) : p;
});
const blocked = computed(
  () =>
    busy.value ||
    props.referenceCount > (props.engine.maxReferences || 9) ||
    props.model.referencesUploading ||
    (!props.model.prompt.trim() && !dialogueText.value),
);
</script>
<template>
  <form
    class="video-composer generation-composer"
    @pointerdown.stop
    @submit.prevent="!blocked && engine.ready && emit('submit')"
    @keydown.ctrl.enter.prevent="!blocked && engine.ready && emit('submit')"
  >
    <div class="video-model-line">
      <span class="video-model-badge" :class="{ 'is-colab': isColab }"
        ><AppIcon name="video" />MiniMax H3<template v-if="isColab">
          · Colab</template
        ></span
      ><span>{{
        isColab
          ? `${engine.workflowLabel || "Colab 云端 · 高清标准 (14步)"} · 批量连跑`
          : `${engine.workflowLabel || "本地生成"} · 画面与声音同步`
      }}</span>
    </div>
    <VideoReferences
      :items="referenceItems"
      :disabled="busy"
      @role="setRole"
      @remove="emit('remove-reference', $event)"
      @upload="emit('upload-references', $event)"
    />
    <p v-if="isColab && referenceItems.length === 1" class="video-colab-tip">
      清晰度技巧：单图选「首帧锚定」为西瓜摊同款最锐利最稳；选「人物」可自由切换新构图。
    </p>
    <p v-if="referenceCount > (engine.maxReferences || 9)" class="video-note">
      参考图超出当前工作流支持的数量。
    </p>
    <div class="video-scene-heading">
      <label :for="'video-scene-' + model.id"
        >画面描述 <small>{{ dialogueText ? "选填" : "必填" }}</small></label
      >
      <button
        type="button"
        class="ghost-button video-optimize-button"
        :disabled="blocked"
        @click="emit('optimize')"
      >
        <AppIcon name="edit" />{{
          model.inlinePending === "optimize" ? "AI 优化中…" : "AI 优化提示词"
        }}
      </button>
      <button
        type="button"
        class="quiet-icon"
        aria-label="配置提示词 AI"
        :disabled="busy"
        @click="emit('configure-ai')"
      >
        <AppIcon name="settings" />
      </button>
    </div>
    <textarea
      :id="'video-scene-' + model.id"
      v-model="model.prompt"
      :data-node-text="model.id"
      :disabled="busy"
      maxlength="4000"
      rows="3"
      placeholder="描述画面、动作与神态，例如：女生皱眉盯着镜头，神态冷傲，自然光线，固定近景"
    ></textarea>
    <div class="video-dialogue-block">
      <div class="video-dialogue-heading">
        <label :for="'video-dialogue-' + model.id">中文口播台词</label>
        <span v-if="dialogueText" class="video-speech-badge is-active">
          原声直出 · {{ dialogueText.length }}/200 字
        </span>
        <span v-else-if="detectedSpeech" class="video-speech-badge is-detected">
          已识别台词 · {{ detectedSpeech.length }} 字
        </span>
        <small v-else>选填 · 填入后人物将原声中文说出</small>
      </div>
      <textarea
        :id="'video-dialogue-' + model.id"
        v-model="model.dialogue"
        class="video-dialogue-input"
        :disabled="busy"
        maxlength="200"
        rows="2"
        placeholder="直接填人物要说出的中文原话（无需加引号），例如：猜？那你肯定是中国人！直接封号！"
      ></textarea>
      <p
        v-if="!dialogueText && detectedSpeech"
        class="video-speech-preview"
      >
        <span>将原声中文说出：</span>“{{ detectedSpeech }}”
      </p>
      <p
        v-else-if="!dialogueText && !detectedSpeech && model.prompt.trim()"
        class="video-speech-hint"
      >
        当前为无声画面；如需让人物开口说中文，请直接把台词填进上方「中文口播台词」框。
      </p>
    </div>
    <div class="video-prompt-view-actions">
      <button
        type="button"
        class="ghost-button"
        @click="promptView = 'original'"
      >
        查看原始提示词
      </button>
      <button
        type="button"
        class="ghost-button"
        @click="promptView = 'current'"
      >
        <AppIcon name="expand" />放大当前提示词
      </button>
    </div>
    <p v-if="model.inlineError" class="video-review-warning" role="alert">
      {{ model.inlineError }}
    </p>
    <div class="video-options-row">
      <div>
        <label :for="'video-quality-' + model.id">清晰度</label>
        <select
          :id="'video-quality-' + model.id"
          v-model="model.quality"
          :disabled="busy"
        >
          <option
            v-for="(_, quality) in videoQualities"
            :key="quality"
            :value="quality"
          >
            {{ quality }}
          </option>
        </select>
      </div>
      <div>
        <label :for="'video-duration-' + model.id">时长</label
        ><select
          :id="'video-duration-' + model.id"
          v-model.number="model.seconds"
          :disabled="busy"
        >
          <option
            v-for="seconds in videoDurations"
            :key="seconds"
            :value="seconds"
          >
            {{ seconds }} 秒
          </option>
        </select>
      </div>
      <div>
        <label :for="'video-ratio-' + model.id">画面比例</label>
        <select
          :id="'video-ratio-' + model.id"
          v-model="model.ratio"
          :disabled="busy"
        >
          <option
            v-for="(name, ratio) in videoRatios"
            :key="ratio"
            :value="ratio"
          >
            {{ ratio }} {{ name }}
          </option>
        </select>
      </div>
    </div>
    <div v-if="!engine.ready" class="video-engine-status" role="status">
      <span>{{
        engine.checking
          ? "正在连接视频引擎…"
          : engine.missing?.length
            ? "本地视频模型尚未就绪"
            : engine.error || "视频引擎未连接"
      }}</span
      ><button
        type="button"
        class="ghost-button"
        :disabled="engine.checking"
        @click="emit('check-engine')"
      >
        重新连接
      </button>
    </div>
    <div class="video-submit-footer">
      <button
        class="primary-button video-submit"
        type="submit"
        :disabled="blocked || !engine.ready"
      >
        {{
          model.inlinePending === "optimize"
            ? "AI 优化中…"
            : model.inlinePending === "generate" || disabled
              ? "正在准备视频…"
              : "生成视频"
        }}<AppIcon name="arrow" />
      </button>
      <div class="composer-shortcut">
        {{
          isColab
            ? colabReady
              ? "云端服务已就绪 · 可连续点击多条视频自动排队生成"
              : "请先在左侧「云端算力」完成申请服务器与部署模型"
            : "Ctrl / ⌘ + Enter 生成视频 · 自动保存到本机"
        }}
      </div>
    </div>
  </form>
  <VideoPromptViewer
    :open="!!promptView"
    :initial-view="promptView || 'original'"
    :original="original"
    :current="currentViewerText"
    @close="promptView = null"
  />
</template>
