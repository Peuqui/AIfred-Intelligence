<script setup lang="ts">
// Vigilantia in the chat, after the Reflex page (vigilantia_feed.py): a one-line card with the newest event (or the
// eye's state while there is none), a click shows the newest events above the card (it sits at the page's foot), the
// step into Casus last. Next to the card the eye (VigilantiaEye.vue) arms the background watch or disarms it, the 💡
// outermost explains it (Peuqui 13.11.2026: eye inside, bulb at the edge). New events arrive over the events' stream;
// once a minute it asks again after the time the server names, so older events leave the window. It stands in the
// chat's toolbar (PluginSlot "chat-toolbar"), which shows it only while the plugin is on: switched off, it is unmounted
// and neither asks nor holds the stream; on again, it starts anew.
import { ScrollText } from "lucide-vue-next";
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { RouterLink } from "vue-router";
import { ApiError, api, apiUrl } from "@core/api/client";
import type { CasusRecent } from "./types";
import { formatNumber, t, tCount } from "@core/i18n";
import { closeWhenBeside } from "@core/lib/dismiss";
import HelpButton from "@core/components/help/HelpButton.vue";
import { VIGILANTIA_HELP } from "./helps";
import VigilantiaEye from "./VigilantiaEye.vue";

const state = ref<CasusRecent | null>(null);
const open = ref(false);
const arming = ref(false);
const box = ref<HTMLElement | null>(null);
closeWhenBeside(open, box);
let stream: EventSource | null = null;
let refreshing: number | null = null;
let gone = false;

// What the card's count counts: the events inside the window.
const windowText = computed(() =>
  state.value ? tCount("vigilantia.vision_badge_title", state.value.recent, { minutes: formatNumber(state.value.window_minutes) }) : "",
);
const latest = computed(() => state.value?.events[0] ?? null);
// What the card says while no event is in the window: off, armed without a watched camera, or quiet.
const idle = computed(() =>
  !state.value?.armed ? t("vigilantia.vigilantia_feed_disarmed") : state.value.has_watched_camera ? t("vigilantia.vigilantia_feed_idle") : t("vigilantia.vigilantia_feed_no_sources"),
);

async function load(): Promise<void> {
  state.value = await api<CasusRecent>("vigilantia/casus/recent");
}

async function arm(): Promise<void> {
  if (!state.value) return;
  arming.value = true;
  try {
    await api("vigilantia/armed", { method: "PUT", body: JSON.stringify({ armed: !state.value.armed }) });
    await load();
  } catch (error) {
    window.alert(error instanceof ApiError ? error.detail : String(error));
  } finally {
    arming.value = false;
  }
}

async function start(): Promise<void> {
  await load();
  if (gone) return;     // switched off (unmounted) while the first answer was on its way
  stream = new EventSource(apiUrl("vigilantia/casus/stream"));
  stream.addEventListener("stored", () => void load());
  refreshing = window.setInterval(() => void load(), (state.value?.refresh_seconds ?? 0) * 1000);
}
onMounted(() => void start());
onBeforeUnmount(() => {
  gone = true;
  stream?.close();
  if (refreshing !== null) window.clearInterval(refreshing);
});
</script>

<template>
  <span v-if="state" ref="box" class="vigilantia">
    <button
      class="card"
      :class="{ fresh: state.recent > 0, off: !state.armed }"
      :aria-label="windowText"
      @click="open = !open"
    >
      <template v-if="latest">
        <img v-if="latest.crop_url" :src="latest.crop_url" alt="" />
        <img v-else-if="latest.has_frame" :src="apiUrl(`vigilantia/frame?id=${latest.id}&w=64`)" alt="" />
        <img v-else-if="latest.has_thumb" :src="apiUrl(`vigilantia/frame?id=${latest.id}&thumb=1`)" alt="" />
        <span class="when">{{ latest.time_display }}</span>
        <span class="kind">{{ t(`vigilantia.casus_badge_${latest.event_type}`) }}</span>
        <span class="what">{{ latest.face_name || latest.matched_name || latest.description || latest.source_name }}</span>
        <span v-if="state.recent" class="count">{{ formatNumber(state.recent) }}</span>
      </template>
      <span v-else class="idle" :class="{ warn: state.armed && !state.has_watched_camera }">{{ idle }}</span>
    </button>
    <VigilantiaEye
      :armed="state.armed"
      :disabled="arming"
      :label="t(state.armed ? 'vigilantia.vigilantia_disarm_hint' : 'vigilantia.vigilantia_arm_hint')"
      @toggle="arm"
    />
    <HelpButton :topic="VIGILANTIA_HELP" />
    <div v-if="open" class="popover">
      <!-- What the count on the card counts, above the events: on a phone no tooltip shows (Peuqui 20.11.2026). -->
      <p class="hint">{{ windowText }}</p>
      <p v-if="!state.events.length" class="hint">{{ t("vigilantia.vision_badge_empty") }}</p>
      <RouterLink
        v-for="event in state.events"
        :key="event.id"
        class="event"
        :to="{ path: '/vigilantia/events', query: { source: event.source_id } }"
        @click="open = false"
      >
        <img v-if="event.crop_url" :src="event.crop_url" alt="" loading="lazy" />
        <img v-else-if="event.has_frame" :src="apiUrl(`vigilantia/frame?id=${event.id}&w=64`)" alt="" loading="lazy" />
        <img v-else-if="event.has_thumb" :src="apiUrl(`vigilantia/frame?id=${event.id}&thumb=1`)" alt="" loading="lazy" />
        <span v-else class="none">∿</span>
        <span class="text">
          <span class="kind">{{ t(`vigilantia.casus_badge_${event.event_type}`) }}</span>
          <span class="meta">{{ event.time_display }} · {{ event.source_name }}<template v-if="event.face_name || event.matched_name"> · {{ event.face_name || event.matched_name }}</template></span>
        </span>
      </RouterLink>
      <RouterLink class="all" to="/vigilantia/events" @click="open = false"><ScrollText :size="14" /> {{ t("vigilantia.vigilantia_feed_open_casus") }}</RouterLink>
    </div>
  </span>
</template>

<style scoped>
.vigilantia { position: relative; display: inline-flex; align-items: center; gap: 6px; min-width: 0; max-width: 100%; }
/* The one-line card of the Reflex page: the newest event, its words cut where the row ends. */
.card {
  display: inline-flex; align-items: center; gap: 6px; min-width: 0; max-width: min(420px, 60vw); padding: 3px 10px;
  font: inherit; font-size: var(--text-small); color: inherit; cursor: pointer;
  background: var(--aifred-input-bg); border: 1px solid var(--aifred-primary); border-radius: 999px;
}
.card.off { border-color: var(--aifred-border); }
.card img { width: 20px; height: 20px; border-radius: 3px; object-fit: cover; flex: none; }
.when { flex: none; font-family: monospace; color: var(--aifred-text-muted); }
.card .kind { flex: none; color: var(--aifred-accent-blue); }
.what { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--aifred-text-secondary); }
.idle { white-space: nowrap; color: var(--aifred-text-muted); }
.idle.warn { color: var(--aifred-accent-amber); }
.count { flex: none; font-size: 0.75rem; min-width: 1.2em; padding: 0 5px; border-radius: 999px; background: var(--aifred-accent-amber); color: var(--aifred-text-on-accent); }
.popover { position: absolute; right: 0; bottom: calc(100% + 6px); z-index: 30; width: 320px; max-height: calc(60 * var(--dvh)); overflow-y: auto; overscroll-behavior: contain; display: flex; flex-direction: column; gap: 2px; padding: 8px; background: var(--aifred-card-bg); border: 1px solid var(--aifred-border-light); border-radius: 10px; box-shadow: 0 8px 24px var(--aifred-page-bg); }
.event, .all { display: flex; align-items: center; gap: 8px; padding: 4px; border-radius: 6px; color: inherit; text-decoration: none; }
.event:hover, .all:hover { background: var(--aifred-input-bg); }
.event img, .event .none { width: 32px; height: 32px; border-radius: 4px; object-fit: cover; border: 1px solid var(--aifred-border); display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; }
.text { display: flex; flex-direction: column; min-width: 0; }
.popover .kind { font-size: 0.8rem; }
.meta { font-size: 0.72rem; color: var(--aifred-text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.all { justify-content: center; font-size: 0.82rem; border-top: 1px solid var(--aifred-border); margin-top: 4px; }
.hint { margin: 0; font-size: 0.8rem; color: var(--aifred-text-muted); }
</style>
