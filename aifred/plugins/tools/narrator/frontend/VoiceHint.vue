<script setup lang="ts">
// The hint below the voice table of the audio page (place "audio-voice-hints"), there while the narrator's row is.
import { t } from "@core/i18n";
import { narrator } from "./voice";
</script>

<template>
  <p v-if="narrator" class="hint">{{ t("narrator.voice_row") }}: {{ t("narrator.voice_hint") }}</p>
</template>
