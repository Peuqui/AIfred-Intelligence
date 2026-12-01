<script setup lang="ts">
// When which model loads and what unloads it: the models of the plugins that are on (PluginSlot
// "model-lifecycle-sections"), image describers, TTS, STT, language models, then the practice with the cards and the
// calibration. The models are numbered here (counter "model", LifecycleSection.vue), the plugins' among them.
import { t } from "../../i18n";
import PluginSlot from "../PluginSlot.vue";
import LifecycleSection from "./LifecycleSection.vue";

// Each section: title, a line of size and backend ("" = none), what it does, what starts it ("" = none). Every key
// written out, so the check of the texts (tests/test_frontend_i18n_keys.py) sees it.
const MODELS = [
  { title: t("model_lifecycle_help_vlm_title"), size: t("model_lifecycle_help_vlm_size"), body: t("model_lifecycle_help_vlm_body"), triggers: t("model_lifecycle_help_vlm_triggers") },
  { title: t("model_lifecycle_help_tts_title"), size: t("model_lifecycle_help_tts_size"), body: t("model_lifecycle_help_tts_body"), triggers: t("model_lifecycle_help_tts_triggers") },
  { title: t("model_lifecycle_help_stt_title"), size: "", body: t("model_lifecycle_help_stt_body"), triggers: t("model_lifecycle_help_stt_triggers") },
  { title: t("model_lifecycle_help_llm_title"), size: t("model_lifecycle_help_llm_size"), body: t("model_lifecycle_help_llm_body"), triggers: t("model_lifecycle_help_llm_triggers") },
];
const PRACTICE = [
  { title: t("model_lifecycle_help_vram_title"), size: "", body: t("model_lifecycle_help_vram_body"), triggers: "" },
  { title: t("model_lifecycle_help_calibration_title"), size: "", body: t("model_lifecycle_help_calibration_body"), triggers: t("model_lifecycle_help_calibration_resweep") },
];
</script>

<template>
  <p class="intro">{{ t("model_lifecycle_help_intro") }}</p>
  <div class="models">
    <PluginSlot name="model-lifecycle-sections" />
    <LifecycleSection v-for="model in MODELS" :key="model.title" numbered v-bind="model" />
  </div>
  <LifecycleSection v-for="practice in PRACTICE" :key="practice.title" v-bind="practice" />
</template>

<style scoped>
.intro { margin: 0; font-size: 0.9rem; color: var(--aifred-text-secondary); }
/* The dialog's column (HelpDialog: gap 14px) goes on inside; the counter numbers the models' titles, a plugin's too. */
.models { display: flex; flex-direction: column; gap: 14px; counter-reset: model; }
</style>
