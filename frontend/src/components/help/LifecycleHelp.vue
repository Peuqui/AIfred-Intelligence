<script setup lang="ts">
// When which model loads and what unloads it: the models of the plugins (PluginSlot "model-lifecycle-sections"), image
// describers, TTS, STT, language models, then the practice with the cards and the calibration. The models are numbered
// here, the plugins' among them, whichever are on.
import { t } from "../../i18n";
import PluginSlot from "../PluginSlot.vue";

// Each section: title, a line of size and backend (or none), what it does, what starts it (or none).
const MODELS = [
  [t("model_lifecycle_help_base_title"), t("model_lifecycle_help_base_size"), t("model_lifecycle_help_base_body"), t("model_lifecycle_help_base_triggers")],
  [t("model_lifecycle_help_person_title"), "", t("model_lifecycle_help_person_body"), ""],
  [t("model_lifecycle_help_vlm_title"), t("model_lifecycle_help_vlm_size"), t("model_lifecycle_help_vlm_body"), t("model_lifecycle_help_vlm_triggers")],
  [t("model_lifecycle_help_tts_title"), t("model_lifecycle_help_tts_size"), t("model_lifecycle_help_tts_body"), t("model_lifecycle_help_tts_triggers")],
  [t("model_lifecycle_help_stt_title"), "", t("model_lifecycle_help_stt_body"), t("model_lifecycle_help_stt_triggers")],
  [t("model_lifecycle_help_llm_title"), t("model_lifecycle_help_llm_size"), t("model_lifecycle_help_llm_body"), t("model_lifecycle_help_llm_triggers")],
];
const PRACTICE = [
  [t("model_lifecycle_help_vram_title"), "", t("model_lifecycle_help_vram_body"), ""],
  [t("model_lifecycle_help_calibration_title"), "", t("model_lifecycle_help_calibration_body"), t("model_lifecycle_help_calibration_resweep")],
];
</script>

<template>
  <p class="intro">{{ t("model_lifecycle_help_intro") }}</p>
  <div class="models">
    <PluginSlot name="model-lifecycle-sections" />
    <section v-for="[title, size, body, triggers] in MODELS" :key="title">
      <h3 class="model">{{ title }}</h3>
      <p v-if="size" class="size">{{ size }}</p>
      <p>{{ body }}</p>
      <p v-if="triggers" class="triggers">{{ triggers }}</p>
    </section>
  </div>
  <section v-for="[title, size, body, triggers] in PRACTICE" :key="title">
    <h3>{{ title }}</h3>
    <p v-if="size" class="size">{{ size }}</p>
    <p>{{ body }}</p>
    <p v-if="triggers" class="triggers">{{ triggers }}</p>
  </section>
</template>

<style scoped>
.intro { margin: 0; color: var(--aifred-text-secondary); }
/* The dialog's column (HelpDialog: gap 14px) goes on inside; the counter numbers the models' titles, a plugin's too. */
.models { display: flex; flex-direction: column; gap: 14px; counter-reset: model; }
section, .models :deep(section) { padding-top: 10px; border-top: 1px solid var(--aifred-border); }
h3, .models :deep(h3) { margin: 0 0 4px; font-size: 0.95rem; color: var(--aifred-accent-gold); }
.models :deep(h3.model::before) { counter-increment: model; content: counter(model) ". "; }
p, .models :deep(p) { margin: 0 0 4px; font-size: 0.9rem; }
.size, .models :deep(.size) { font-family: monospace; font-size: 0.8rem; color: var(--aifred-text-secondary); }
.triggers, .models :deep(.triggers) { color: var(--aifred-text-secondary); }
</style>
