<script setup lang="ts">
// Speaking from the browser into a device a channel serves (e.g. a camera with a speaker), hold to talk: the
// microphone records while the button is held, and the recording goes to the core when it is released
// (POST /camera-speaker, the core hands it to the channel that serves the device). The badge is the STT-Suite's
// (DictationBadge: the files are generated copies — never change them). What the button does stands beside it as
// text: on a phone no tooltip shows (Peuqui 20.11.2026).
import { computed, ref } from "vue";
import { ApiError, api } from "../api/client";
import { t } from "../i18n";
import DictationBadge, { type BadgePhase } from "./DictationBadge.vue";
import * as recorder from "../lib/recorder";

const props = defineProps<{ address: string }>();

// One state at a time, with what it says beside the button: idle (the invitation to hold), listening (recording),
// sending (the recording is on its way), sent, failed (its reason standing there instead).
const state = ref<"idle" | "listening" | "sending" | "sent" | "failed">("idle");
const reason = ref("");

const badgePhase = computed<BadgePhase>(() =>
  state.value === "listening" ? "listening" : state.value === "sending" ? "transcribing" : "ready",
);
const status = computed(() => {
  switch (state.value) {
    case "listening":
      return t("camera_speaker_talking");
    case "sending":
      return t("camera_speaker_sending");
    case "sent":
      return t("camera_speaker_sent");
    case "failed":
      return reason.value;
    default:
      return t("camera_speaker_hold");
  }
});

async function press(): Promise<void> {
  if (state.value === "listening" || state.value === "sending") return;    // already going
  state.value = "idle";
  reason.value = "";
  try {
    await recorder.start((file) => void speak(file));
  } catch (error) {
    state.value = "failed";
    reason.value = t("camera_speaker_microphone_failed", { reason: String(error) });
    return;
  }
  state.value = "listening";
}

function release(): void {
  if (state.value !== "listening") return;
  state.value = "sending";
  recorder.stop();
}

async function speak(file: File): Promise<void> {
  const body = new FormData();
  body.append("file", file);
  try {
    await api(`camera-speaker?address=${encodeURIComponent(props.address)}`, { method: "POST", body });
    state.value = "sent";
  } catch (error) {
    state.value = "failed";
    reason.value = error instanceof ApiError ? error.detail : String(error);
  }
}
</script>

<template>
  <span class="dictation-mic talk">
    <button
      type="button"
      :aria-label="t('camera_speaker_hold')"
      :disabled="state === 'sending'"
      @pointerdown.prevent="press"
      @pointerup="release"
      @pointerleave="release"
      @pointercancel="release"
    ><DictationBadge :phase="badgePhase" /></button>
    <span class="state" :class="{ failed: state === 'failed' }">{{ status }}</span>
  </span>
</template>

<style scoped>
/* Hold to talk: the pointer never selects or scrolls while it is held (the recording would end mid-word). */
.talk > button {
  touch-action: none;
  user-select: none;
}
.state { font-size: 0.8rem; color: var(--aifred-text-secondary); }
.state.failed { color: var(--aifred-accent-amber); }
</style>
