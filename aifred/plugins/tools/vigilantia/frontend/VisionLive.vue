<script setup lang="ts">
// The live view: the cameras shown, each with its picture (a stream at the chosen frame rate, or a still image
// renewed by hand), its resolution and briefing, the head of a camera that can move (held keys, home), photos
// in full resolution and its live analysis (the image model describing, faces recognised; the plugin's vision_live_analysis.py),
// which lasts while a page follows it. What is shown and how often is kept by the server (data/vigilantia/preview.json).
import {
  BrushCleaning, Camera, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, House, Maximize2, Minimize2, RefreshCw, ScanSearch, Sparkles, TriangleAlert,
  User, X, ZoomIn, ZoomOut,
} from "lucide-vue-next";
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from "vue";
import { ApiError, api, apiUrl } from "@core/api/client";
import type { CameraRow, LiveAnalysisRow, LiveView, SpeakerInfo } from "./types";
import type { ChoiceOption } from "@core/api/types";
import { formatNumber, t } from "@core/i18n";
import { type Feed, emptyFeed, received } from "./liveFeed";
import ImageLightbox from "@core/components/ImageLightbox.vue";
import TalkButton from "@core/components/TalkButton.vue";

const live = ref<LiveView | null>(null);
const notice = ref("");
const focus = ref("");                                    // the camera shown large; "" = all
const renewed = ref(0);                                   // the still images' counter
const resolutions = reactive<Record<string, ChoiceOption[]>>({});
const photos = reactive<Record<string, string[]>>({});    // taken in this view
// Whether somebody can speak into a camera (a channel serves its speaker, the core answers for the address);
// asked once per camera, like the resolutions.
const speakers = reactive<Record<string, boolean>>({});
const speed = ref("");
const opened = ref<{ images: string[]; start: number } | null>(null);
const busy = ref("");

async function call<T>(work: () => Promise<T>): Promise<T | null> {
  notice.value = "";
  try {
    return await work();
  } catch (error) {
    notice.value = error instanceof ApiError ? error.detail : String(error);
    return null;
  }
}
const send = <T,>(path: string, method: string, body?: object): Promise<T> =>
  api<T>(path, { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) });

async function show(view: LiveView | null): Promise<void> {
  if (!view) return;
  live.value = view;
  speed.value ||= view.ptz_default_speed;
  for (const id of view.visible) {
    if (!(id in resolutions)) resolutions[id] = (await call(() => api<ChoiceOption[]>(`vigilantia/cameras/${id}/resolutions`))) ?? [];
  }
  for (const camera of view.cameras) {
    // A camera without an address (a local device) has no speaker to ask for.
    if (camera.address && !(camera.id in speakers)) {
      speakers[camera.id] = (await call(() => api<SpeakerInfo>(`camera-speaker?address=${encodeURIComponent(camera.address)}`)))?.available === true;
    }
  }
}
onMounted(async () => show(await call(() => api<LiveView>("vigilantia/live"))));

const shown = computed<CameraRow[]>(() => {
  const view = live.value;
  if (!view) return [];
  const visible = view.cameras.filter((camera) => view.visible.includes(camera.id));
  return focus.value ? visible.filter((camera) => camera.id === focus.value) : visible;
});

const change = async (body: object): Promise<void> => show(await call(() => send<LiveView>("vigilantia/live", "PATCH", body)));
function toggle(id: string): void {
  const visible = live.value?.visible ?? [];
  void change({ visible_sources: visible.includes(id) ? visible.filter((other) => other !== id) : [...visible, id] });
}

// The server takes the camera's stored resolution; it is in the address only so a change loads the picture anew.
function picture(camera: CameraRow): string {
  const fps = live.value?.settings.fps ?? 0;
  const version = `${camera.resolution}-${renewed.value}`;
  return apiUrl(fps > 0 ? `vigilantia/stream/${camera.id}?fps=${fps}&v=${version}` : `vigilantia/snapshot/${camera.id}?v=${version}`);
}

async function keep(camera: CameraRow, body: object): Promise<void> {
  const changed = await call(() => send<CameraRow>(`vigilantia/cameras/${camera.id}`, "PATCH", body));
  if (changed && live.value) live.value.cameras = live.value.cameras.map((other) => (other.id === changed.id ? changed : other));
}

// ── The head: moves while a key is held, the server stops it without a sign of life ──
let heartbeat: number | undefined;
let held = "";
async function press(camera: CameraRow, direction: string): Promise<void> {
  held = camera.id;
  await call(() => send<void>(`vigilantia/ptz/${camera.id}/press`, "POST", { direction, speed: speed.value }));
  window.clearInterval(heartbeat);
  heartbeat = window.setInterval(() => void api(`vigilantia/ptz/${held}/keepalive`, { method: "POST" }), live.value?.ptz_heartbeat_ms);
}
async function release(): Promise<void> {
  window.clearInterval(heartbeat);
  if (!held) return;
  const camera = held;
  held = "";
  await call(() => send<void>(`vigilantia/ptz/${camera}/release`, "POST"));
}
onBeforeUnmount(() => void release());
const home = (camera: CameraRow): Promise<unknown> => call(() => send<void>(`vigilantia/ptz/${camera.id}/home`, "POST"));

async function photo(camera: CameraRow): Promise<void> {
  busy.value = camera.id;
  const taken = await call(() => send<{ url: string }>(`vigilantia/photo/${camera.id}`, "POST"));
  busy.value = "";
  if (taken) photos[camera.id] = [taken.url, ...(photos[camera.id] ?? [])];
}

const pad = [
  { direction: "up", icon: ChevronUp, tip: "vigilantia.vision_preview_ptz_up" },
  { direction: "left", icon: ChevronLeft, tip: "vigilantia.vision_preview_ptz_left" },
  { direction: "right", icon: ChevronRight, tip: "vigilantia.vision_preview_ptz_right" },
  { direction: "down", icon: ChevronDown, tip: "vigilantia.vision_preview_ptz_down" },
  { direction: "zoom_in", icon: ZoomIn, tip: "vigilantia.vision_preview_ptz_zoom_in" },
  { direction: "zoom_out", icon: ZoomOut, tip: "vigilantia.vision_preview_ptz_zoom_out" },
];
const picked = (event: Event): string => (event.target as HTMLSelectElement).value;

// ── The live analysis: switched per camera, followed over the camera's event stream while the view shows it ──
const OFF: LiveAnalysisRow = { vlm: false, faces: false };
const feeds = reactive<Record<string, Feed>>({});
const streams = new Map<string, EventSource>();
const analysisOf = (camera: CameraRow): LiveAnalysisRow => live.value?.analysis[camera.id] ?? OFF;
const analysing = computed(() => Object.keys(live.value?.analysis ?? {}).length > 0);

async function analyse(camera: CameraRow, change: Partial<LiveAnalysisRow>): Promise<void> {
  busy.value = camera.id;
  const running = await call(() => send<LiveAnalysisRow>(`vigilantia/live/analysis/${camera.id}`, "PUT", { ...analysisOf(camera), ...change }));
  busy.value = "";
  if (!running || !live.value) return;
  const { [camera.id]: _left, ...others } = live.value.analysis;
  live.value.analysis = running.vlm || running.faces ? { ...others, [camera.id]: running } : others;
}

// The app keeps a page while another one is shown (KeepAlive): meanwhile the pictures and the analysis' streams rest,
// so no camera streams and no analysis runs for a page nobody looks at (the server ends one nobody follows).
const onScreen = ref(true);
onDeactivated(() => {
  onScreen.value = false;
  follow();
});
onActivated(async () => {
  if (onScreen.value) return;                 // the first showing: onMounted loads
  onScreen.value = true;
  await show(await call(() => api<LiveView>("vigilantia/live")));
  follow();
});

// One stream per camera in the view with a running analysis.
function follow(): void {
  const view = live.value;
  const wanted = new Set(onScreen.value ? (view?.visible ?? []).filter((id) => view?.analysis[id]) : []);
  for (const [id, stream] of streams) {
    if (wanted.has(id)) continue;
    stream.close();
    streams.delete(id);
  }
  for (const id of wanted) {
    if (streams.has(id)) continue;
    feeds[id] ??= emptyFeed();
    const stream = new EventSource(apiUrl(`vigilantia/events/${id}`));
    stream.onmessage = (message: MessageEvent<string>) => {
      feeds[id] = received(feeds[id] ?? emptyFeed(), JSON.parse(message.data) as Record<string, unknown>);
    };
    streams.set(id, stream);
  }
}
watch(() => [live.value?.visible, live.value?.analysis], follow);
onBeforeUnmount(() => {
  for (const stream of streams.values()) stream.close();
  streams.clear();
});
const feedOf = (camera: CameraRow): Feed => feeds[camera.id] ?? emptyFeed();
function forget(camera: CameraRow, key: number): void {
  const feed = feedOf(camera);
  feeds[camera.id] = { ...feed, faces: feed.faces.filter((face) => face.key !== key) };
}
const similarity = (value: number | null): string => (value === null ? "" : ` · ${t("vigilantia.vision_preview_face_similarity", { percent: formatNumber(value * 100) })}`);
</script>

<template>
  <section v-if="live" class="live">
    <Teleport defer to="#vision-head">
    <div class="bar">
      <button v-for="camera in live.cameras" :key="camera.id" class="chip" :class="{ on: live.visible.includes(camera.id), away: !camera.available }" @click="toggle(camera.id)">
        {{ camera.label }}<template v-if="!camera.available"> <X :size="16" /></template>
      </button>
      <label class="fps">
        {{ t("vigilantia.vision_preview_fps_label") }}
        <select :value="String(live.settings.fps)" @change="change({ fps: Number(picked($event)) })">
          <option v-for="choice in live.fps_choices" :key="choice.id" :value="choice.id">{{ choice.label }}</option>
        </select>
      </label>
      <template v-if="analysing">
        <label class="fps">
          {{ t("vigilantia.vision_preview_cooldown_label") }}
          <select :value="String(live.settings.vlm_cooldown_sec)" @change="change({ vlm_cooldown_sec: Number(picked($event)) })">
            <option v-for="choice in live.cooldown_choices" :key="choice.id" :value="choice.id">{{ choice.label }}</option>
          </select>
        </label>
        <label class="fps">
          {{ t("vigilantia.vision_preview_face_throttle_label") }}
          <select :value="String(live.settings.face_throttle_sec)" @change="change({ face_throttle_sec: Number(picked($event)) })">
            <option v-for="choice in live.face_throttle_choices" :key="choice.id" :value="choice.id">{{ choice.label }}</option>
          </select>
        </label>
        <label class="fps">
          {{ t("vigilantia.vision_preview_teleprompter_mode_label") }}
          <select :value="live.settings.teleprompter_mode" @change="change({ teleprompter_mode: picked($event) })">
            <option value="overlay">{{ t("vigilantia.vision_preview_teleprompter_mode_overlay") }}</option>
            <option value="below">{{ t("vigilantia.vision_preview_teleprompter_mode_below") }}</option>
          </select>
        </label>
      </template>
      <!-- Named on the button, not only in a tooltip: on a phone none shows (Peuqui 20.11.2026). -->
      <button v-if="live.settings.fps === 0" @click="renewed++"><RefreshCw :size="16" /> {{ t("vigilantia.vision_preview_refresh_label") }}</button>
      <button @click="call(() => send<LiveView>('vigilantia/cameras/rescan', 'POST')).then(show)"><ScanSearch :size="16" /> {{ t("vigilantia.vision_preview_rescan_label") }}</button>
    </div>
    </Teleport>
    <p v-if="notice" class="notice"><TriangleAlert :size="16" /> {{ notice }}</p>
    <p v-if="!live.cameras.length" class="empty">{{ t("vigilantia.vision_preview_no_source") }}</p>

    <div class="grid" :class="{ single: focus || shown.length === 1 }">
      <article v-for="camera in shown" :key="camera.id" class="camera">
        <header>
          <strong>{{ camera.label }}</strong>
          <span v-if="camera.alias" class="hardware">{{ camera.hardware_name }}</span>
          <!-- Named on the button; a click on the picture does the same: on a phone no tooltip shows (Peuqui 20.11.2026). -->
          <button class="focus" @click="focus = focus ? '' : camera.id">
            <Minimize2 v-if="focus" :size="16" /><Maximize2 v-else :size="16" /> {{ t(focus ? "vigilantia.vision_preview_focus_shrink" : "vigilantia.vision_preview_focus_enlarge") }}
          </button>
        </header>
        <div class="picture">
          <img
            v-if="onScreen"
            :src="picture(camera)"
            :alt="camera.label"
            @click="focus = focus ? '' : camera.id"
          />
          <ol v-if="live.settings.teleprompter_mode === 'overlay' && feedOf(camera).descriptions.length" class="prompter over">
            <li v-for="(line, index) in feedOf(camera).descriptions.slice(-3)" :key="index"><span class="times">{{ line.times }}</span> {{ line.text }}</li>
          </ol>
        </div>
        <div class="tools">
          <span v-if="camera.ptz" class="pad">
            <button
              v-for="key in pad"
              :key="key.direction"
              :title="t(key.tip)"
              :aria-label="t(key.tip)"
              @pointerdown.prevent="press(camera, key.direction)"
              @pointerup="release"
              @pointerleave="release"
              @pointercancel="release"
            ><component :is="key.icon" :size="16" /></button>
            <button :title="t('vigilantia.vision_preview_ptz_home')" :aria-label="t('vigilantia.vision_preview_ptz_home')" @click="home(camera)"><House :size="16" /></button>
            <select v-model="speed">
              <option v-for="choice in live.ptz_speeds" :key="choice.id" :value="choice.id">{{ choice.label }}</option>
            </select>
          </span>
          <!-- What these four do stands on them: the icons alone do not say it, and on a phone no tooltip shows (Peuqui 20.11.2026). -->
          <button :disabled="busy === camera.id" @click="photo(camera)"><Camera :size="16" /> {{ t("vigilantia.vision_preview_photo") }}</button>
          <button :class="{ on: analysisOf(camera).vlm }" :disabled="busy === camera.id" @click="analyse(camera, { vlm: !analysisOf(camera).vlm })"><Sparkles :size="16" /> {{ t("vigilantia.vision_preview_watch_start") }}</button>
          <button :class="{ on: analysisOf(camera).faces }" :disabled="busy === camera.id" @click="analyse(camera, { faces: !analysisOf(camera).faces })"><User :size="16" /> {{ t("vigilantia.vision_preview_face_button") }}</button>
          <!-- Speak into this camera, hold to talk; the state stands beside the button, a tooltip does not exist on a
               phone (Peuqui 20.11.2026). -->
          <TalkButton v-if="speakers[camera.id]" :address="camera.address" />
          <button v-if="feedOf(camera).descriptions.length || feedOf(camera).faces.length" @click="feeds[camera.id] = emptyFeed()"><BrushCleaning :size="16" /> {{ t("vigilantia.vision_preview_teleprompter_clear") }}</button>
          <select v-if="(resolutions[camera.id] ?? []).length > 1" :value="camera.resolution" @change="keep(camera, { resolution: picked($event) })">
            <option v-for="choice in resolutions[camera.id]" :key="choice.id" :value="choice.id">{{ choice.label }}</option>
          </select>
        </div>
        <!-- What was recognised stays after the analysis is switched off, until the clear button empties it (Peuqui 09.11.2026). -->
        <section v-if="live.settings.teleprompter_mode === 'below' && (analysisOf(camera).vlm || feedOf(camera).descriptions.length)" class="prompter">
          <strong>{{ t("vigilantia.vision_preview_teleprompter_label") }}</strong>
          <ol>
            <li v-for="(line, index) in feedOf(camera).descriptions" :key="index"><span class="times">{{ line.times }}</span> {{ line.text }}</li>
          </ol>
        </section>
        <section v-if="analysisOf(camera).faces || feedOf(camera).faces.length" class="prompter">
          <strong>{{ t("vigilantia.vision_preview_faces_section_label") }}</strong>
          <p v-if="analysisOf(camera).faces && !feedOf(camera).faces.length" class="empty">{{ t("vigilantia.vision_preview_faces_idle") }}</p>
          <div v-for="face in feedOf(camera).faces" :key="face.key" class="face">
            <img v-if="face.crop" :src="face.crop" alt="" @click="opened = { images: [face.crop], start: 0 }" />
            <span class="who">
              <span class="times">{{ face.time }}</span>
              {{ face.name || t("vigilantia.vision_preview_face_unknown_label") }}{{ similarity(face.similarity) }}
            </span>
            <a v-if="!face.name" class="tag" href="#/vigilantia/persons">{{ t("vigilantia.vision_preview_face_enroll_button") }}</a>
            <button @click="forget(camera, face.key)">{{ t("vigilantia.vision_preview_face_discard_button") }}</button>
          </div>
        </section>
        <label class="briefing">
          <span>{{ t("vigilantia.vision_preview_briefing_label") }}</span>
          <textarea
            :value="camera.prompt_context"
            :placeholder="t('vigilantia.vision_preview_briefing_placeholder')"
            rows="2"
            @blur="($event.target as HTMLTextAreaElement).value !== camera.prompt_context && keep(camera, { prompt_context: ($event.target as HTMLTextAreaElement).value })"
          ></textarea>
        </label>
        <div v-if="photos[camera.id]?.length" class="photos">
          <img
            v-for="(url, index) in photos[camera.id]"
            :key="url"
            :src="url"
            :alt="t('vigilantia.vision_preview_photo_open')"
            @click="opened = { images: photos[camera.id] ?? [], start: index }"
          />
        </div>
      </article>
    </div>
    <ImageLightbox v-if="opened" :count="opened.images.length" :start="opened.start" :pictures="(at) => [opened?.images[at] ?? '']" @close="opened = null" />
  </section>
</template>

<style scoped>
.live { display: flex; flex-direction: column; gap: 10px; }
.bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
select, textarea { background: var(--aifred-input-bg); color: inherit; border: 1px solid var(--aifred-border); border-radius: 6px; padding: 3px 8px; font: inherit; font-size: 0.85rem; }
button { padding: 3px 8px; font-size: 0.85rem; }
.chip.on { border-color: var(--aifred-primary); color: var(--aifred-primary); --icon-own: currentColor; }
.chip.away { opacity: 0.6; }
.fps { display: inline-flex; align-items: center; gap: 6px; font-size: 0.85rem; }
/* At least 420 px a camera, but never wider than the screen (one column on a phone). */
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(420px, 100%), 1fr)); gap: 12px; }
.grid.single { grid-template-columns: 1fr; }
.camera { display: flex; flex-direction: column; gap: 8px; padding: 10px; background: var(--aifred-card-bg); border: 1px solid var(--aifred-border); border-radius: 10px; }
.camera header { display: flex; align-items: center; gap: 8px; }
.camera header .focus { margin-left: auto; }
.hardware { font-size: 0.75rem; color: var(--aifred-text-muted); }
.picture { position: relative; }
.picture > img { display: block; width: 100%; border-radius: 6px; background: var(--aifred-media-bg); cursor: zoom-in; min-height: 120px; }
.grid.single .picture > img { cursor: zoom-out; }
.prompter { display: flex; flex-direction: column; gap: 4px; font-size: 0.8rem; }
.prompter ol, ol.prompter { margin: 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 3px; }
.prompter.over { position: absolute; left: 8px; right: 8px; bottom: 8px; padding: 6px 8px; border-radius: 6px; background: var(--aifred-backdrop); pointer-events: none; }
.times { color: var(--aifred-text-muted); font-variant-numeric: tabular-nums; }
.face { display: flex; align-items: center; gap: 8px; }
.face img { width: 36px; height: 36px; object-fit: cover; border-radius: 4px; cursor: zoom-in; }
.face .who { flex: 1; }
.tag { color: var(--aifred-primary); font-size: 0.8rem; }
.tools { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.pad { display: inline-flex; flex-wrap: wrap; gap: 3px; align-items: center; }
.pad button { touch-action: none; user-select: none; min-width: 32px; }
.briefing { display: flex; flex-direction: column; gap: 3px; font-size: 0.8rem; color: var(--aifred-text-secondary); }
.briefing textarea { resize: vertical; color: var(--aifred-text-primary); }
.photos { display: flex; gap: 6px; flex-wrap: wrap; }
.photos img { height: 60px; border-radius: 4px; cursor: zoom-in; }
.notice { margin: 0; color: var(--aifred-accent-amber); --icon-own: currentColor; }
.empty { margin: 0; color: var(--aifred-text-muted); }
</style>
