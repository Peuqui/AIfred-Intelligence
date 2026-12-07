<script setup lang="ts">
// Vigilantia's settings: the eye (armed: every camera with its background switch watched, inside its window), the
// image model (loaded or not; which one is the Vision-LLM of the main settings and how it stays is the core's setting, both shown on the
// settings page), face and person detection, how long events are kept, the alert rules, and per camera everything that belongs to it: name,
// background, alerts with their types, quiet hours, active window, event interval, the briefing for the image analysis, zones, its connection. A change
// of the background or the window takes effect at once.
import { Bell, MapIcon, Plug, Power, TriangleAlert } from "lucide-vue-next";
import { computed, onMounted, ref, watch } from "vue";
import { RouterLink } from "vue-router";
import { ApiError, api } from "@core/api/client";
import type { AlertRules, CameraRow, LiveView, RtspCameras, VigilantiaRow } from "./types";
import { t } from "@core/i18n";
import { usePlugins } from "@core/stores/plugins";
import RtspForm from "./RtspForm.vue";
import VigilantiaEye from "./VigilantiaEye.vue";
import ZoneEditor from "./ZoneEditor.vue";

const settings = ref<VigilantiaRow | null>(null);
const cameras = ref<CameraRow[]>([]);
const loaded = ref<boolean | null>(null);
const rtsp = ref<RtspCameras | null>(null);
const rules = ref<AlertRules | null>(null);
const connecting = ref("");     // the camera whose connection form is open; "+" = a new one
const zoning = ref<CameraRow | null>(null);   // the camera whose zone mask is being painted
const notice = ref("");
const busy = ref(false);

async function call<T>(work: () => Promise<T>): Promise<T | null> {
  notice.value = "";
  try {
    return await work();
  } catch (error) {
    notice.value = error instanceof ApiError ? error.detail : String(error);
    return null;
  }
}
const send = <T,>(path: string, method: string, body: object): Promise<T> => api<T>(path, { method, body: JSON.stringify(body) });

onMounted(async () => {
  settings.value = await call(() => api<VigilantiaRow>("vigilantia/settings"));
  cameras.value = (await call(() => api<LiveView>("vigilantia/live")))?.cameras ?? [];
  loaded.value = (await call(() => api<{ loaded: boolean }>("vigilantia/model")))?.loaded ?? null;
  rtsp.value = await call(() => api<RtspCameras>("vigilantia/rtsp-cameras"));
  await loadRules();
});

const loadRules = async (): Promise<void> => {
  rules.value = await call(() => api<AlertRules>("vigilantia/alert-rules"));
};
// A channel switched on or off: the channels an alert can go through are read anew.
watch(() => usePlugins().overview, () => void loadRules());
// A rule can still lead to a channel that is off: it stays in the table, marked, and can be taken away.
const offSinks = computed(() => {
  const on = new Set(rules.value?.channels.map((channel) => channel.id));
  return [...new Set((rules.value?.rules ?? []).flatMap((row) => row.sinks))].filter((sink) => !on.has(sink)).sort();
});

async function rule(category: string, body: object): Promise<void> {
  rules.value = (await call(() => send<AlertRules>(`vigilantia/alert-rules/${category}`, "PATCH", body))) ?? rules.value;
}

const rtspOf = (camera: CameraRow) => rtsp.value?.cameras.find((entry) => entry.source_id === camera.id) ?? null;
async function connected(list: RtspCameras): Promise<void> {
  rtsp.value = list;
  connecting.value = "";
  cameras.value = (await call(() => api<LiveView>("vigilantia/cameras/rescan", { method: "POST" })))?.cameras ?? cameras.value;
}

async function arm(armed: boolean): Promise<void> {
  busy.value = true;
  settings.value = (await call(() => send<VigilantiaRow>("vigilantia/armed", "PUT", { armed }))) ?? settings.value;
  busy.value = false;
}
async function change(body: object): Promise<void> {
  settings.value = (await call(() => send<VigilantiaRow>("vigilantia/settings", "PATCH", body))) ?? settings.value;
}
async function power(): Promise<void> {
  busy.value = true;
  loaded.value = (await call(() => send<{ loaded: boolean }>("vigilantia/model", "PUT", { loaded: !loaded.value })))?.loaded ?? loaded.value;
  busy.value = false;
}
function replaced(changed: CameraRow): void {
  cameras.value = cameras.value.map((other) => (other.id === changed.id ? changed : other));
}
async function keep(camera: CameraRow, body: object): Promise<void> {
  const changed = await call(() => send<CameraRow>(`vigilantia/cameras/${camera.id}`, "PATCH", body));
  if (changed) replaced(changed);
}
function alertType(camera: CameraRow, kind: string): void {
  const kinds = camera.alert_types.includes(kind) ? camera.alert_types.filter((other) => other !== kind) : [...camera.alert_types, kind];
  void keep(camera, { alert_types: kinds });
}

const value = (event: Event): string => (event.target as HTMLInputElement | HTMLSelectElement).value;
const checked = (event: Event): boolean => (event.target as HTMLInputElement).checked;
</script>

<template>
  <section v-if="settings" class="vision-settings">
    <p v-if="notice" class="notice"><TriangleAlert :size="16" /> {{ notice }}</p>

    <article>
      <div class="line">
        <VigilantiaEye
          :armed="settings.armed"
          :disabled="busy"
          :label="t(settings.armed ? 'vigilantia.vigilantia_disarm_hint' : 'vigilantia.vigilantia_arm_hint')"
          @toggle="arm(!settings.armed)"
        />
        <!-- What the eye does, beside it: on a phone no tooltip shows (Peuqui 20.11.2026). -->
        <span class="hint">{{ t(settings.armed ? "vigilantia.vigilantia_disarm_hint" : "vigilantia.vigilantia_arm_hint") }}</span>
      </div>
      <div class="line">
        <span class="name">{{ t("vigilantia.vision_settings_model_label") }}</span>
        <span class="model">{{ settings.model || "–" }}</span>
        <!-- Named on the button, its reason beside it while it is locked: on a phone no tooltip shows (Peuqui 20.11.2026). -->
        <button v-if="loaded !== null" :disabled="busy || !settings.model" :class="{ on: loaded }" @click="power"><Power :size="14" /> {{ t(loaded ? 'vigilantia.vision_model_unload' : 'vigilantia.vision_model_load') }}</button>
        <span v-if="loaded !== null && !settings.model" class="hint">{{ t("vigilantia.vision_model_none") }}</span>
      </div>
      <p class="hint">{{ t("vigilantia.vision_settings_model_help") }} <RouterLink to="/">{{ t("vigilantia.vision_settings_model_link") }}</RouterLink></p>
    </article>

    <article>
      <label class="line">
        <span class="name">{{ t("vigilantia.vision_settings_face_recognition_label") }}</span>
        <input type="checkbox" :checked="settings.face_enabled" @change="change({ face_enabled: checked($event) })" />
      </label>
      <p class="hint">{{ t("vigilantia.vision_settings_face_recognition_help") }}</p>
      <label class="line">
        <span class="name">{{ t("vigilantia.vision_settings_face_continuous_label") }}</span>
        <input type="checkbox" :checked="settings.face_continuous" :disabled="!settings.face_enabled" @change="change({ face_continuous: checked($event) })" />
      </label>
      <p class="hint">{{ t("vigilantia.vision_settings_face_continuous_help") }}</p>
      <label class="line">
        <span class="name">{{ t("vigilantia.vigilantia_help_person_label") }}</span>
        <input type="checkbox" :checked="settings.person_detect" @change="change({ person_detect: checked($event) })" />
      </label>
      <p class="hint">{{ t("vigilantia.vigilantia_help_person_body") }}</p>
    </article>

    <article v-if="rules" class="rules">
      <strong><Bell :size="16" /> {{ t("vigilantia.alert_rules_title") }}</strong>
      <p class="hint">{{ t("vigilantia.alert_rules_help") }}</p>
      <div class="table-scroll">
      <table>
        <thead>
          <tr>
            <th></th>
            <th>{{ t("vigilantia.alert_rules_col_vlm") }}</th>
            <th v-for="channel in rules.channels" :key="channel.id">{{ channel.label }}</th>
            <th v-for="sink in offSinks" :key="sink" class="off">{{ t("channel_off_marker", { channel: sink }) }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rules.rules" :key="row.category">
            <td class="who">{{ row.label }}</td>
            <td><input type="checkbox" :checked="row.vlm" @change="rule(row.category, { vlm: checked($event) })" /></td>
            <td v-for="channel in rules.channels" :key="channel.id">
              <input type="checkbox" :checked="row.sinks.includes(channel.id)" @change="rule(row.category, { sink: channel.id, sink_on: checked($event) })" />
            </td>
            <td v-for="sink in offSinks" :key="sink">
              <input type="checkbox" :checked="row.sinks.includes(sink)" @change="rule(row.category, { sink, sink_on: checked($event) })" />
            </td>
          </tr>
        </tbody>
      </table>
      </div>
    </article>

    <div class="sources-head">
      <h3>{{ t("vigilantia.vision_settings_sources_label") }}</h3>
      <button v-if="rtsp && connecting !== '+'" @click="connecting = '+'">＋ {{ t("vigilantia.vision_rtsp_add") }}</button>
    </div>
    <p class="hint">{{ t("vigilantia.vision_settings_sources_help") }}</p>
    <RtspForm v-if="rtsp && connecting === '+'" :camera="null" :profiles="rtsp.profiles" @saved="connected" @cancel="connecting = ''" />
    <p v-if="!cameras.length" class="hint">{{ t("vigilantia.vision_settings_sources_empty") }}</p>
    <article v-for="camera in cameras" :key="camera.id" class="camera" :class="{ away: !camera.available }">
      <header>
        <input class="alias" :value="camera.alias" :placeholder="camera.hardware_name" @change="keep(camera, { alias: value($event) })" />
        <span class="hardware">{{ camera.hardware_name }} · {{ camera.id }}</span>
        <button v-if="rtspOf(camera)" @click="connecting = connecting === camera.id ? '' : camera.id"><Plug :size="16" /> {{ t("vigilantia.vision_rtsp_edit_connection") }}</button>
        <button @click="zoning = camera"><MapIcon :size="16" /> {{ t("vigilantia.vision_settings_zone_mask_button") }}</button>
      </header>
      <RtspForm v-if="rtsp && connecting === camera.id" :camera="rtspOf(camera)" :profiles="rtsp.profiles" @saved="connected" @cancel="connecting = ''" />
      <label class="line">
        <span class="name">{{ t("vigilantia.vision_preview_auto_start_label") }}</span>
        <input type="checkbox" :checked="camera.auto_start" @change="keep(camera, { auto_start: checked($event) })" />
      </label>
      <p class="hint">{{ t("vigilantia.vision_settings_source_background_help") }}</p>
      <div class="line">
        <label class="name"><input type="checkbox" :checked="camera.alerts_enabled" @change="keep(camera, { alerts_enabled: checked($event) })" /> {{ t("vigilantia.vision_settings_source_alerts_label") }}</label>
        <label v-for="kind in settings.alert_types" :key="kind.id" class="kind">
          <input type="checkbox" :checked="camera.alert_types.includes(kind.id)" :disabled="!camera.alerts_enabled" @change="alertType(camera, kind.id)" /> {{ kind.label }}
        </label>
      </div>
      <div class="line">
        <label class="name"><input type="checkbox" :checked="camera.quiet_enabled" @change="keep(camera, { quiet_enabled: checked($event) })" /> {{ t("vigilantia.vision_settings_quiet_label") }}</label>
        <input type="time" :value="camera.quiet_start" :disabled="!camera.quiet_enabled" @change="keep(camera, { quiet_start: value($event) })" />
        –
        <input type="time" :value="camera.quiet_end" :disabled="!camera.quiet_enabled" @change="keep(camera, { quiet_end: value($event) })" />
      </div>
      <div class="line">
        <label class="name"><input type="checkbox" :checked="camera.schedule_enabled" @change="keep(camera, { schedule_enabled: checked($event) })" /> {{ t("vigilantia.vision_settings_schedule_label") }}</label>
        <input type="time" :value="camera.schedule_start" :disabled="!camera.schedule_enabled" @change="keep(camera, { schedule_start: value($event) })" />
        –
        <input type="time" :value="camera.schedule_end" :disabled="!camera.schedule_enabled" @change="keep(camera, { schedule_end: value($event) })" />
      </div>
      <div class="line">
        <span class="name">{{ t("vigilantia.vision_settings_event_interval_label") }}</span>
        <select :value="String(camera.min_event_interval_sec)" @change="keep(camera, { min_event_interval_sec: Number(value($event)) })">
          <option v-for="choice in settings.event_intervals" :key="choice.id" :value="choice.id">{{ choice.label }}</option>
        </select>
      </div>
      <label class="briefing">
        <span class="name">{{ t("vigilantia.vision_settings_briefing_label") }}</span>
        <textarea
          :value="camera.prompt_context"
          :placeholder="t('vigilantia.vision_settings_briefing_placeholder')"
          rows="3"
          @change="keep(camera, { prompt_context: value($event) })"
        ></textarea>
      </label>
    </article>
    <ZoneEditor v-if="zoning" :camera="zoning" @close="zoning = null" @changed="replaced" />
  </section>
</template>

<style scoped>
/* Too many columns for a phone: the table scrolls sideways in its own box instead of widening the page. */
.table-scroll { overflow-x: auto; }
.vision-settings { display: flex; flex-direction: column; gap: 12px; }
article { display: flex; flex-direction: column; gap: 8px; padding: 12px 14px; background: var(--aifred-card-bg); border: 1px solid var(--aifred-border); border-radius: 10px; }
.line { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.name { min-width: 210px; font-weight: 600; font-size: 0.9rem; display: inline-flex; align-items: center; gap: 6px; }
.kind { font-size: 0.85rem; display: inline-flex; align-items: center; gap: 4px; }
select, input { background: var(--aifred-input-bg); color: inherit; border: 1px solid var(--aifred-border); border-radius: 6px; padding: 3px 8px; font: inherit; font-size: 0.85rem; }
button { padding: 3px 8px; font-size: 0.85rem; }
input[type="checkbox"] { accent-color: var(--aifred-primary); width: 16px; height: 16px; padding: 0; }
.briefing { display: flex; flex-direction: column; gap: 4px; }
.briefing textarea { resize: vertical; background: var(--aifred-input-bg); color: inherit; border: 1px solid var(--aifred-border); border-radius: 6px; padding: 6px 8px; font: inherit; font-size: 0.85rem; }
.camera header { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.camera.away { opacity: 0.7; }
.alias { font-weight: 600; min-width: 200px; }
.hardware { font-size: 0.75rem; color: var(--aifred-text-muted); flex: 1; }
h3 { margin: 6px 0 0; font-size: 1rem; }
.sources-head { display: flex; align-items: center; gap: 12px; }
.rules table { border-collapse: collapse; }
.rules th { font-size: 0.75rem; font-weight: 600; color: var(--aifred-text-secondary); padding: 3px 8px; text-align: center; }
.rules td { padding: 3px 8px; text-align: center; border-top: 1px solid var(--aifred-border); }
.rules th.off { color: var(--aifred-accent-amber); }
.rules td.who { text-align: left; white-space: nowrap; }
.model { font-size: 0.9rem; }
.hint { margin: 0; font-size: 0.8rem; color: var(--aifred-text-muted); }
.notice { margin: 0; color: var(--aifred-accent-amber); --icon-own: currentColor; }
</style>
