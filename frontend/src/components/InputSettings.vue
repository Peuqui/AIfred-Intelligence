<script setup lang="ts">
// The keyboard's setting, a section of the settings page: whether Enter sends (this device only). Speech input
// (who recognizes a dictation, whether it goes into the field first) is on the audio page, with the rest of speech.
import { CornerDownLeft } from "lucide-vue-next";
import { t } from "../i18n";
import { enterSends } from "../lib/devicePrefs";
</script>

<template>
  <section class="input-settings">
    <h3>{{ t("keyboard_settings") }}</h3>
    <label :title="t('enter_sends_hint')">
      <input v-model="enterSends" type="checkbox" />
      <CornerDownLeft :size="16" /> {{ t("enter_sends") }}
    </label>
    <p class="hint">{{ t("enter_sends_hint") }} · {{ t("input_settings_device_only") }}</p>
  </section>
</template>

<style scoped>
.input-settings { display: flex; flex-direction: column; gap: 6px; }
h3 { margin: 0 0 4px; font-size: 1rem; }
.hint { margin: 0 0 4px 22px; font-size: var(--text-small); color: var(--aifred-text-muted); }
label { display: flex; align-items: center; gap: 6px; cursor: pointer; }
input { accent-color: var(--aifred-primary); }
</style>
