<script setup lang="ts">
// The narrator's row in the voice table of the audio page (place "audio-voice-rows"): the voice it reads files with on
// the engine shown. The page's `call` shows a refusal in the page's notice.
import { api } from "@core/api/client";
import { t } from "@core/i18n";
import { BookOpen } from "lucide-vue-next";
import { onUnmounted, watch } from "vue";
import { type NarratorVoice, narrator } from "./voice";

const props = defineProps<{ engine: string; call: <T>(work: () => Promise<T>) => Promise<T | null> }>();
const path = (engine: string): string => `speech/narrator/${encodeURIComponent(engine)}`;

watch(
  () => props.engine,
  async (engine) => {
    narrator.value = engine ? await props.call(() => api<NarratorVoice>(path(engine))) : null;
  },
  { immediate: true },
);
onUnmounted(() => {
  narrator.value = null;
});

async function choose(event: Event): Promise<void> {
  const voice = (event.target as HTMLSelectElement).value;
  const body = JSON.stringify({ voice });
  narrator.value = (await props.call(() => api<NarratorVoice>(path(props.engine), { method: "PUT", body }))) ?? narrator.value;
}
</script>

<template>
  <tr v-if="narrator" class="apart">
    <td class="who"><BookOpen :size="16" /> {{ t("narrator.voice_row") }}</td>
    <td></td>
    <td></td>
    <td>
      <select :value="narrator.voice" @change="choose">
        <option v-for="name in narrator.voices" :key="name" :value="name">{{ name }}</option>
      </select>
    </td>
    <td></td>
    <td></td>
  </tr>
</template>
