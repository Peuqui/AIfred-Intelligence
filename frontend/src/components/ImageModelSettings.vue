<script setup lang="ts">
// This machine's image model (lib/image_model.py, a setting of the core): which one it is (the Vision-LLM of the main
// settings, shown here only), how it stays (on demand or always loaded) and whether its space on the graphics cards is
// held, with the reason in plain sight: the reserve, or the plugins that are on and need it.
import { TriangleAlert } from "lucide-vue-next";
import { onActivated, ref } from "vue";
import { ApiError, api } from "../api/client";
import type { ImageModelState } from "../api/types";
import { t } from "../i18n";

const state = ref<ImageModelState | null>(null);
const notice = ref("");

async function call(work: () => Promise<ImageModelState>): Promise<void> {
  notice.value = "";
  try {
    state.value = await work();
  } catch (error) {
    notice.value = error instanceof ApiError ? error.detail : String(error);
  }
}
const change = (body: { mode?: string; reserve?: boolean }): Promise<void> =>
  call(() => api<ImageModelState>("image-model", { method: "PATCH", body: JSON.stringify(body) }));

// Read anew whenever the page is shown: the Vision-LLM and the plugins that need it change elsewhere.
onActivated(() => call(() => api<ImageModelState>("image-model")));
</script>

<template>
  <article class="image-model">
    <strong>{{ t("image_model_title") }}</strong>
    <p v-if="notice" class="notice"><TriangleAlert :size="16" /> {{ notice }}</p>
    <template v-if="state">
      <div class="line">
        <span class="model">{{ state.model || "–" }}</span>
      </div>
      <p class="hint">{{ t("image_model_model_help") }}</p>
      <label class="line">
        <span class="name">{{ t("image_model_mode_label") }}</span>
        <select :value="state.mode" @change="change({ mode: ($event.target as HTMLSelectElement).value })">
          <option v-for="mode in state.modes" :key="mode.id" :value="mode.id">{{ mode.label }}</option>
        </select>
      </label>
      <p class="hint">{{ t("image_model_mode_help") }}</p>
      <label class="line">
        <input type="checkbox" :checked="state.reserve" @change="change({ reserve: ($event.target as HTMLInputElement).checked })" />
        <span class="name">{{ t("image_model_reserve_label") }}</span>
      </label>
      <p class="hint">{{ t("image_model_reserve_help") }}</p>
      <p v-if="state.needed_by.length" class="hint held">{{ t("image_model_held_by", { plugins: state.needed_by.join(", ") }) }}</p>
      <p v-else-if="!state.held && state.mode === 'live'" class="hint">{{ t("image_model_not_held") }}</p>
    </template>
  </article>
</template>

<style scoped>
.image-model { display: flex; flex-direction: column; gap: 6px; padding: 12px 14px; background: var(--aifred-card-bg); border: 1px solid var(--aifred-border); border-radius: 10px; }
.line { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.name { font-weight: 600; font-size: 0.9rem; }
.model { font-size: 0.9rem; overflow-wrap: anywhere; }
select { background: var(--aifred-input-bg); color: inherit; border: 1px solid var(--aifred-border); border-radius: 6px; padding: 3px 8px; font: inherit; font-size: 0.85rem; }
input[type="checkbox"] { accent-color: var(--aifred-primary); width: 16px; height: 16px; }
.hint { margin: 0; font-size: 0.8rem; color: var(--aifred-text-muted); }
.hint.held { color: var(--aifred-text-secondary); }
.notice { margin: 0; color: var(--aifred-accent-amber); --icon-own: currentColor; }
</style>
