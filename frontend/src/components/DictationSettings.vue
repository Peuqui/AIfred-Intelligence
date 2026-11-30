<script setup lang="ts">
// Who recognizes a dictation (the STT-Suite, which picks the machine itself, or the browser's own recognition, which
// sends the speech out of the house in Chrome and Edge) and whether it goes into the input field first. Both live in
// settings.json (lib/dictation.py), so they hold for every device; the audio page shows them with the rest of speech.
import type { Settings, SettingsUpdate } from "../api/types";
import { t } from "../i18n";

defineProps<{ settings: Settings }>();
const emit = defineEmits<{ change: [changes: SettingsUpdate] }>();
</script>

<template>
  <div class="dictation-settings">
    <p class="heading">{{ t("dictation_engine") }}</p>
    <label>
      <input
        type="radio"
        name="dictation-engine"
        :checked="settings.dictation_engine === 'stt_suite'"
        @change="emit('change', { dictation_engine: 'stt_suite' })"
      />
      {{ t("dictation_engine_stt_suite") }}
    </label>
    <label>
      <input
        type="radio"
        name="dictation-engine"
        :checked="settings.dictation_engine === 'browser'"
        @change="emit('change', { dictation_engine: 'browser' })"
      />
      {{ t("dictation_engine_browser") }}
    </label>
    <p class="hint">{{ t("dictation_engine_browser_hint") }}</p>
    <label>
      <input
        type="checkbox"
        :checked="settings.show_transcription"
        @change="emit('change', { show_transcription: ($event.target as HTMLInputElement).checked })"
      />
      {{ t("dictation_edit_first") }}
    </label>
  </div>
</template>

<style scoped>
.dictation-settings { display: flex; flex-direction: column; gap: 6px; }
.heading { margin: 0; font-weight: 600; color: var(--aifred-text-secondary); }
.hint { margin: 0 0 4px 22px; font-size: var(--text-small); color: var(--aifred-text-muted); }
label { display: flex; align-items: center; gap: 6px; cursor: pointer; }
input { accent-color: var(--aifred-primary); }
</style>
