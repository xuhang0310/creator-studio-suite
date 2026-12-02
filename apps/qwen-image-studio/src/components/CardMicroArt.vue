<script setup>
defineProps({
  kind: { type: String, required: true },
});
</script>

<template>
  <span class="micro-art" :class="'art-' + kind" aria-hidden="true">
    <!-- 1K 快速: 极速快门 + 速度光束 -->
    <svg v-if="kind === 'quality-1k'" viewBox="0 0 64 42" fill="none">
      <rect
        class="ma-frame"
        x="8"
        y="5"
        width="48"
        height="32"
        rx="6"
      />
      <line class="ma-streak ma-s1" x1="14" y1="15" x2="26" y2="15" />
      <line class="ma-streak ma-s2" x1="12" y1="21" x2="22" y2="21" />
      <line class="ma-streak ma-s3" x1="15" y1="27" x2="25" y2="27" />
      <path
        class="ma-bolt"
        d="M37 11 L29 22 H35 L33 31 L43 19 H37 Z"
      />
    </svg>

    <!-- 2K 精细: 黄金构图取景框 + 对焦锁框 + 扫光 -->
    <svg v-else-if="kind === 'quality-2k'" viewBox="0 0 64 42" fill="none">
      <rect class="ma-frame" x="8" y="5" width="48" height="32" rx="6" />
      <path class="ma-corner ma-c1" d="M16 14 V10 H20" />
      <path class="ma-corner ma-c2" d="M48 14 V10 H44" />
      <path class="ma-corner ma-c3" d="M16 28 V32 H20" />
      <path class="ma-corner ma-c4" d="M48 28 V32 H44" />
      <circle class="ma-lens-ring" cx="32" cy="21" r="7" />
      <circle class="ma-lens-dot" cx="32" cy="21" r="2.2" />
      <line class="ma-scan-gold" x1="12" y1="8" x2="12" y2="34" />
    </svg>

    <!-- 4K 超分: 像素块 -> 全息极光激光扫描超分高清山景 -->
    <svg v-else-if="kind === 'quality-4k'" viewBox="0 0 64 42" fill="none">
      <defs>
        <linearGradient id="maHoloGrad" x1="0%" y1="0%" x2="100%" y2="100%">
          <stop offset="0%" stop-color="#a99cff" />
          <stop offset="35%" stop-color="#7fe0f0" />
          <stop offset="70%" stop-color="#c7a6ff" />
          <stop offset="100%" stop-color="#ff9cc8" />
        </linearGradient>
      </defs>
      <rect class="ma-frame" x="8" y="5" width="48" height="32" rx="6" />
      <g class="ma-pixels">
        <rect x="13" y="11" width="5" height="5" rx="1" />
        <rect x="20" y="11" width="5" height="5" rx="1" />
        <rect x="13" y="18" width="5" height="5" rx="1" />
        <rect x="20" y="18" width="5" height="5" rx="1" />
        <rect x="13" y="25" width="5" height="5" rx="1" />
      </g>
      <path
        class="ma-aurora-hill"
        d="M12 32 L25 20 L34 27 L44 16 L54 32 Z"
      />
      <circle class="ma-star" cx="46" cy="12" r="2.1" />
      <line
        class="ma-holo-beam"
        x1="31"
        y1="6"
        x2="31"
        y2="36"
        stroke="url(#maHoloGrad)"
      />
    </svg>

    <!-- KPI 1: 算力余额 — 动态算力能量条 -->
    <svg v-else-if="kind === 'kpi-balance'" viewBox="0 0 72 48" fill="none">
      <rect class="ma-frame" x="6" y="6" width="60" height="36" rx="8" />
      <rect class="ma-bar ma-b1" x="15" y="26" width="7" height="10" rx="2" />
      <rect class="ma-bar ma-b2" x="26" y="21" width="7" height="15" rx="2" />
      <rect class="ma-bar ma-b3" x="37" y="16" width="7" height="20" rx="2" />
      <rect class="ma-bar ma-b4" x="48" y="12" width="9" height="24" rx="2.5" />
    </svg>

    <!-- KPI 2: 消耗速率 — 实时遥测脉冲折线 -->
    <svg v-else-if="kind === 'kpi-rate'" viewBox="0 0 72 48" fill="none">
      <rect class="ma-frame" x="6" y="6" width="60" height="36" rx="8" />
      <line class="ma-grid-line" x1="12" y1="24" x2="60" y2="24" />
      <path
        class="ma-wave"
        d="M12 28 L22 28 L27 17 L33 32 L39 14 L45 26 L51 22 L60 22"
      />
      <circle class="ma-wave-dot" cx="60" cy="22" r="2.8" />
    </svg>

    <!-- KPI 3: 云端 GPU — 核心芯片 + 旋转散热扇 -->
    <svg v-else-if="kind === 'kpi-gpu'" viewBox="0 0 72 48" fill="none">
      <rect class="ma-frame" x="6" y="6" width="60" height="36" rx="8" />
      <rect class="ma-chip-core" x="15" y="14" width="18" height="20" rx="3" />
      <line class="ma-chip-pin" x1="12" y1="18" x2="15" y2="18" />
      <line class="ma-chip-pin" x1="12" y1="24" x2="15" y2="24" />
      <line class="ma-chip-pin" x1="12" y1="30" x2="15" y2="30" />
      <circle class="ma-fan-ring" cx="48" cy="24" r="10.5" />
      <g class="ma-fan-blades">
        <path d="M48 16 C51 16 52 21 48 24 C44 21 45 16 48 16 Z" />
        <path d="M56 24 C56 27 51 28 48 24 C51 20 56 21 56 24 Z" />
        <path d="M48 32 C45 32 44 27 48 24 C52 27 51 32 48 32 Z" />
        <path d="M40 24 C40 21 45 20 48 24 C45 28 40 27 40 24 Z" />
      </g>
      <circle class="ma-fan-hub" cx="48" cy="24" r="2.2" />
    </svg>

    <!-- KPI 4: 空闲自动关闭 — ProdClub 风格雷达扫描仪 -->
    <svg v-else-if="kind === 'kpi-timer'" viewBox="0 0 72 48" fill="none">
      <rect class="ma-frame" x="6" y="6" width="60" height="36" rx="8" />
      <circle class="ma-radar-ring" cx="36" cy="24" r="13" />
      <circle class="ma-radar-ring ma-rr-inner" cx="36" cy="24" r="7.5" />
      <g class="ma-radar-sweep">
        <path d="M36 24 L36 11 A13 13 0 0 1 48 19 Z" class="ma-radar-cone" />
        <line class="ma-radar-hand" x1="36" y1="24" x2="36" y2="11" />
      </g>
      <circle class="ma-radar-blip" cx="43" cy="18" r="2" />
      <circle class="ma-radar-center" cx="36" cy="24" r="2" />
    </svg>

    <!-- 显存规格: 堆叠 HBM 显存晶圆条 -->
    <svg
      v-else-if="kind === 'vram-40' || kind === 'vram-80' || kind === 'vram-96'"
      viewBox="0 0 56 32"
      fill="none"
    >
      <rect class="ma-vram-slot ma-vs1" x="4" y="21" width="48" height="6" rx="2" />
      <rect class="ma-vram-slot ma-vs2" x="4" y="13" width="48" height="6" rx="2" />
      <rect
        v-if="kind === 'vram-80' || kind === 'vram-96'"
        class="ma-vram-slot ma-vs3"
        x="4"
        y="5"
        width="48"
        height="6"
        rx="2"
      />
      <circle class="ma-vram-led ma-vl1" cx="10" cy="24" r="1.4" />
      <circle class="ma-vram-led ma-vl2" cx="10" cy="16" r="1.4" />
      <circle
        v-if="kind === 'vram-80' || kind === 'vram-96'"
        class="ma-vram-led ma-vl3"
        cx="10"
        cy="8"
        r="1.4"
      />
    </svg>

    <!-- 引擎卡 1: 本地显卡工作站 (机箱 + 风扇 + LED) -->
    <svg v-else-if="kind === 'engine-local'" viewBox="0 0 84 54" fill="none">
      <rect class="ma-chassis" x="8" y="7" width="68" height="40" rx="7" />
      <rect class="ma-screen-bg" x="14" y="13" width="30" height="28" rx="4" />
      <g class="ma-fan-blades ma-fan-local">
        <circle class="ma-fan-ring" cx="29" cy="27" r="9" />
        <path d="M29 20 C32 20 32 24 29 27 C26 24 26 20 29 20 Z" />
        <path d="M36 27 C36 30 32 30 29 27 C32 24 36 24 36 27 Z" />
        <path d="M29 34 C26 34 26 30 29 27 C32 30 32 34 29 34 Z" />
        <path d="M22 27 C22 24 26 24 29 27 C26 30 22 30 22 27 Z" />
      </g>
      <circle class="ma-fan-hub" cx="29" cy="27" r="2" />
      <rect class="ma-vbar ma-vb1" x="50" y="15" width="18" height="4" rx="2" />
      <rect class="ma-vbar ma-vb2" x="50" y="22" width="14" height="4" rx="2" />
      <rect class="ma-vbar ma-vb3" x="50" y="29" width="20" height="4" rx="2" />
      <circle class="ma-led-pulse" cx="65" cy="39" r="2" />
    </svg>

    <!-- 引擎卡 2: 云端算力 / API 笔记本终端 (直接致敬 ProdClub Pro 20x 笔记本敲代码动效!) -->
    <svg v-else-if="kind === 'engine-cloud'" viewBox="0 0 84 54" fill="none">
      <!-- Laptop Lid & Screen -->
      <rect class="ma-laptop-lid" x="13" y="6" width="58" height="35" rx="4.5" />
      <rect class="ma-screen-bg" x="16" y="9" width="52" height="29" rx="2.5" />
      <!-- Traffic dots -->
      <circle class="ma-dot-muted" cx="20" cy="12.5" r="1" />
      <circle class="ma-dot-muted" cx="23.5" cy="12.5" r="1" />
      <circle class="ma-dot-muted" cx="27" cy="12.5" r="1" />
      <!-- Syntax Highlighted Animated Code Lines -->
      <rect class="ma-code ma-cd1 ma-code-accent" x="21" y="16.5" width="9" height="2.6" rx="1.2" />
      <rect class="ma-code ma-cd1b" x="32" y="16.5" width="22" height="2.6" rx="1.2" />
      <rect class="ma-code ma-cd2 ma-code-accent" x="24" y="21.5" width="12" height="2.6" rx="1.2" />
      <rect class="ma-code ma-cd2b" x="38" y="21.5" width="10" height="2.6" rx="1.2" />
      <rect class="ma-code ma-cd2c ma-code-soft" x="50" y="21.5" width="13" height="2.6" rx="1.2" />
      <rect class="ma-code ma-cd3" x="24" y="26.5" width="19" height="2.6" rx="1.2" />
      <rect class="ma-code ma-cd3b ma-code-accent" x="45" y="26.5" width="11" height="2.6" rx="1.2" />
      <!-- Blinking Terminal Cursor + Progress Pill -->
      <circle class="ma-cursor-dot" cx="22.5" cy="33" r="1.8" />
      <rect class="ma-code-bar" x="48" y="32" width="14" height="2.2" rx="1.1" />
      <!-- Laptop Base & Keyboard Deck -->
      <path class="ma-laptop-deck" d="M12 41.5 H72 L76 48.5 H8 Z" />
      <line class="ma-deck-row" x1="17" y1="44" x2="67" y2="44" />
      <line class="ma-deck-row" x1="15" y1="46.3" x2="69" y2="46.3" />
    </svg>

    <!-- 空白画布项目封面: 迷你节点图 + 沿贝塞尔曲线流动的信号光点 -->
    <svg v-else-if="kind === 'empty-board'" viewBox="0 0 120 68" fill="none">
      <path
        class="ma-wire-base"
        d="M34 34 C50 34, 52 20, 68 20 M34 34 C50 34, 52 48, 68 48"
      />
      <path
        class="ma-wire-pulse"
        d="M34 34 C50 34, 52 20, 68 20 M34 34 C50 34, 52 48, 68 48"
      />
      <rect class="ma-mini-node ma-mn1" x="10" y="22" width="24" height="24" rx="5" />
      <rect class="ma-mini-node ma-mn2" x="68" y="10" width="40" height="20" rx="5" />
      <rect class="ma-mini-node ma-mn3" x="68" y="38" width="40" height="20" rx="5" />
      <circle class="ma-port-dot" cx="34" cy="34" r="2.5" />
      <circle class="ma-port-dot" cx="68" cy="20" r="2.5" />
      <circle class="ma-port-dot" cx="68" cy="48" r="2.5" />
    </svg>

    <!-- 预览空舞台: 堆叠画卡扇形展开 + 灵光一闪 (致敬 ProdClub Plus 堆叠纸张动效) -->
    <svg v-else-if="kind === 'empty-stage'" viewBox="0 0 96 68" fill="none">
      <rect class="ma-stack ma-st-back" x="24" y="14" width="48" height="38" rx="7" />
      <rect class="ma-stack ma-st-mid" x="24" y="14" width="48" height="38" rx="7" />
      <rect class="ma-stack ma-st-front" x="24" y="14" width="48" height="38" rx="7" />
      <path
        class="ma-stage-hill"
        d="M30 45 L42 32 L51 40 L59 29 L66 45 Z"
      />
      <circle class="ma-stage-sun" cx="40" cy="24" r="3" />
      <path
        class="ma-stage-spark"
        d="M77 10 L78.6 14.4 L83 16 L78.6 17.6 L77 22 L75.4 17.6 L71 16 L75.4 14.4 Z"
      />
    </svg>
  </span>
</template>
