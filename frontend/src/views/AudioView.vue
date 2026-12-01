<script setup lang="ts">
// The audio page, the one place for everything spoken: speech output on or off, AIfred's list of speech engines
// (order, switch, unit; the first that can speaks), each chat agent's voice on an engine, the announcements' (a row of
// its own, always there: every channel that speaks reads messages from outside with it), the speech input
// (who recognizes a dictation, whether it goes into the field first, whether recognition answers) and from how many entries a list in a reply is not read
// aloud. What exists (engines, places, voices) is the TTS service's catalog; when it does not answer the
// list shows from the settings and says why.
// Plugins add rows of their own to the voice table and hints below it (PluginSlot "audio-voice-rows" with the engine
// shown and `call`, which shows a refusal as the page's notice, "audio-voice-hints"); the page styles them by its classes: `who`, `apart` (a row set off
// by a thicker line), `hint`. A plugin's own section (a `<section>`, PluginSlot "audio-sections") comes last and looks
// like the page's own.
import { ChevronDown, ChevronUp, CircleCheck, FolderOpen, Megaphone, Mic, RefreshCw, TriangleAlert } from "lucide-vue-next";
import { defineAsyncComponent, onMounted, ref, watch } from "vue";
import { ApiError, api } from "../api/client";
import type { AgentSpeech, AnnounceVoice, SpeechChoices, SpeechList, SpeechRecognition } from "../api/types";
import { t } from "../i18n";
import DictationSettings from "../components/DictationSettings.vue";
import PluginSlot from "../components/PluginSlot.vue";
import TtsIcon from "../components/TtsIcon.vue";
import { useSettings } from "../stores/settings";

// The voices folder of the TTS-Suite in the file requester (loaded when it opens: it brings VueFinder).
const FileRequester = defineAsyncComponent(() => import("../components/FileRequester.vue"));
const voicesOpen = ref(false);

const settings = useSettings();
const list = ref<SpeechList | null>(null);
const choices = ref<SpeechChoices | null>(null);
const recognition = ref<SpeechRecognition | null>(null);
const engine = ref("");   // the engine whose voices are shown
const agents = ref<AgentSpeech[]>([]);
const announce = ref<AnnounceVoice | null>(null);
const notice = ref("");
const checking = ref(false);

// A refusal shows as the page's notice. A call of the page itself first clears the notice of the one before; a
// plugin's part only reports (`report`): it loads later than the page and would clear a notice the page's own loading
// had set.
async function report<T>(work: () => Promise<T>): Promise<T | null> {
  try {
    return await work();
  } catch (error) {
    notice.value = error instanceof ApiError ? error.detail : String(error);
    return null;
  }
}
async function call<T>(work: () => Promise<T>): Promise<T | null> {
  notice.value = "";
  return report(work);
}
const send = <T,>(path: string, method: string, body: object): Promise<T> => api<T>(path, { method, body: JSON.stringify(body) });

onMounted(async () => {
  [list.value, choices.value, recognition.value] = await Promise.all([
    call(() => api<SpeechList>("speech/list")),
    call(() => api<SpeechChoices>("speech/choices")),
    call(() => api<SpeechRecognition>("speech/recognition")),
  ]);
  engine.value = choices.value?.engines[0]?.id ?? "";
});

// New or renamed voice folders show in the choices once the requester closes.
async function closeVoices(): Promise<void> {
  voicesOpen.value = false;
  choices.value = await call(() => api<SpeechChoices>("speech/choices"));
}

async function changeList(path: string, method: string, body: object): Promise<void> {
  const changed = await call(() => send<SpeechList>(path, method, body));
  if (changed) list.value = changed;
}

async function refresh(): Promise<void> {
  checking.value = true;
  const fresh = await call(() => api<SpeechList>("speech/list/refresh", { method: "POST" }));
  if (fresh) list.value = fresh;
  checking.value = false;
}

watch(engine, async (chosen) => {
  if (!chosen) return;
  agents.value = (await call(() => api<AgentSpeech[]>(`speech/agents?engine=${encodeURIComponent(chosen)}`))) ?? [];
});

// The announcements' voice on the engine shown: no plugin of its own, it is there whatever is switched on.
watch(
  engine,
  async (chosen) => {
    announce.value = chosen ? await call(() => api<AnnounceVoice>(`speech/announce/${encodeURIComponent(chosen)}`)) : null;
  },
  { immediate: true },
);

function replace(updated: AgentSpeech | null): void {
  if (updated) agents.value = agents.value.map((agent) => (agent.agent === updated.agent ? updated : agent));
}

async function speech(agent: AgentSpeech, change: { enabled?: boolean; language?: string }): Promise<void> {
  replace(await call(() => send<AgentSpeech>(`speech/agents/${agent.agent}?engine=${encodeURIComponent(engine.value)}`, "PATCH", change)));
}

async function voice(agent: AgentSpeech, change: { voice?: string; speed?: string; pitch?: string }): Promise<void> {
  const chosen = { voice: agent.voice, speed: agent.speed, pitch: agent.pitch, ...change };
  replace(await call(() => send<AgentSpeech>(`speech/agents/${agent.agent}/voices/${encodeURIComponent(engine.value)}`, "PUT", chosen)));
}

// An empty voice returns to the default, AIfred's voice.
async function announceVoice(chosen: { voice: string; speed: string; pitch: string }): Promise<void> {
  announce.value = (await call(() => send<AnnounceVoice>(`speech/announce/${encodeURIComponent(engine.value)}`, "PUT", chosen))) ?? announce.value;
}

// A number below 1 is refused by the server (its words appear as the notice); the field then shows the saved one again.
async function changeListMax(event: Event): Promise<void> {
  const field = event.target as HTMLInputElement;
  await settings.change({ tts_list_max: Number(field.value) });
  notice.value = settings.notice;
  field.value = String(settings.current?.tts_list_max ?? "");
}

const picked = (event: Event): string => (event.target as HTMLSelectElement).value;
</script>

<template>
  <main class="speech">
    <p v-if="notice" class="notice"><TriangleAlert :size="16" /> {{ notice }}</p>

    <section v-if="settings.current">
      <label class="line">
        <span class="name"><TtsIcon /> {{ t("tts_heading") }}</span>
        <input type="checkbox" :checked="settings.current.enable_tts" @change="settings.change({ enable_tts: !settings.current.enable_tts })" />
      </label>
      <label class="line">
        <span class="name">{{ t("tts_autoplay_label") }}</span>
        <input type="checkbox" :checked="settings.current.tts_autoplay" :disabled="!settings.current.enable_tts" @change="settings.change({ tts_autoplay: !settings.current.tts_autoplay })" />
      </label>
      <label class="line">
        <span class="name">{{ t("audio_settings_list_max") }}</span>
        <input type="number" min="1" class="number" :value="settings.current.tts_list_max" @change="changeListMax" />
      </label>
      <p class="hint">{{ t("audio_settings_list_max_help") }}</p>
    </section>

    <section v-if="list" class="engines">
      <div class="head">
        <strong>{{ t("tts_list_heading") }}</strong>
        <button :disabled="checking" @click="refresh"><RefreshCw :size="16" /> {{ t("tts_check_status") }}</button>
      </div>
      <p class="hint">{{ t("tts_list_tooltip") }}</p>
      <p v-if="list.service_error" class="error">{{ list.service_error }}</p>
      <div v-for="row in list.rows" :key="`${row.index}-${row.engine}`" class="entry" :class="{ off: !row.enabled, gone: row.unavailable }">
        <span class="order">
          <button :title="t('tts_entry_up')" :disabled="row.index === 0" @click="changeList('speech/list/move', 'POST', { index: row.index, delta: -1 })"><ChevronUp :size="14" /></button>
          <button :title="t('tts_entry_down')" :disabled="row.index === list.rows.length - 1" @click="changeList('speech/list/move', 'POST', { index: row.index, delta: 1 })"><ChevronDown :size="14" /></button>
        </span>
        <input type="checkbox" :checked="row.enabled" :disabled="row.unavailable" @change="changeList('speech/list/switch', 'POST', { index: row.index, enabled: !row.enabled })" />
        <span class="label">{{ row.label }}</span>
        <span v-if="row.reserved" class="badge">{{ t("tts_entry_reserved") }}</span>
        <span class="status">{{ row.status }}</span>
        <select v-if="choices && row.unit" :value="row.unit" @change="changeList(`speech/units/${encodeURIComponent(row.engine)}`, 'PUT', { unit: picked($event) })">
          <option v-for="unit in choices.units" :key="unit.id" :value="unit.id">{{ unit.label }}</option>
        </select>
        <span v-if="row.reserved" class="note">{{ t("tts_entry_reserved_tooltip") }}</span>
        <span v-if="row.warn" class="note warn"><TriangleAlert :size="14" /> {{ t("tts_entry_unreachable_warning") }}</span>
        <span v-if="row.note" class="note">{{ row.note }}</span>
      </div>
    </section>

    <FileRequester v-if="voicesOpen" area="voices" :title="t('speech_voices_folder')" @close="closeVoices" />
    <section v-if="choices" class="voices">
      <div class="head">
        <strong>{{ t("speech_voices_title") }}</strong>
        <button @click="voicesOpen = true"><FolderOpen :size="16" /> {{ t("speech_voices_folder") }}</button>
        <select v-if="choices.engines.length" v-model="engine">
          <option v-for="offered in choices.engines" :key="offered.id" :value="offered.id">{{ offered.label }}</option>
        </select>
      </div>
      <p class="hint">{{ t("speech_voices_folder_tooltip") }}</p>
      <p v-if="choices.service_error" class="error">{{ choices.service_error }}</p>
      <div v-if="agents.length" class="table-scroll">
      <table>
        <thead>
          <tr>
            <th></th>
            <th>{{ t("speech_agent_speaks") }}</th>
            <th>{{ t("agent_editor_tts_language") }}</th>
            <th>{{ t("agent_editor_tts_voice") }}</th>
            <th>{{ t("agent_editor_tts_speed") }}</th>
            <th>{{ t("agent_editor_tts_pitch") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="agent in agents" :key="agent.agent" :class="{ off: !agent.enabled }">
            <td class="who">{{ agent.emoji }} {{ agent.display_name }}</td>
            <td><input type="checkbox" :checked="agent.enabled" @change="speech(agent, { enabled: !agent.enabled })" /></td>
            <td>
              <select :value="agent.language" @change="speech(agent, { language: picked($event) })">
                <option v-for="language in choices.languages" :key="language.id" :value="language.id">{{ language.label }}</option>
              </select>
            </td>
            <td>
              <select :value="agent.voice" @change="voice(agent, { voice: picked($event) })">
                <option v-if="!agent.voice" value="">–</option>
                <option v-for="name in agent.voices" :key="name" :value="name">{{ name }}</option>
              </select>
            </td>
            <td>
              <select :value="agent.speed" @change="voice(agent, { speed: picked($event) })">
                <option v-for="speed in choices.speeds" :key="speed" :value="speed">{{ speed }}</option>
              </select>
            </td>
            <td>
              <select :value="agent.pitch" @change="voice(agent, { pitch: picked($event) })">
                <option v-for="pitch in choices.pitches" :key="pitch" :value="pitch">{{ pitch }}</option>
              </select>
            </td>
          </tr>
          <PluginSlot name="audio-voice-rows" :engine="engine" :call="report" />
          <tr v-if="announce" class="announce apart">
            <td class="who"><Megaphone :size="16" /> {{ t("speech_announce") }}</td>
            <td></td>
            <td></td>
            <td>
              <select :value="announce.own ? announce.voice : ''" @change="announceVoice({ voice: picked($event), speed: announce.speed, pitch: announce.pitch })">
                <option value="">{{ t("speech_announce_default") }}</option>
                <option v-for="name in announce.voices" :key="name" :value="name">{{ name }}</option>
              </select>
            </td>
            <td>
              <select :value="announce.speed" :disabled="!announce.own" @change="announceVoice({ voice: announce.voice, speed: picked($event), pitch: announce.pitch })">
                <option v-for="speed in choices.speeds" :key="speed" :value="speed">{{ speed }}</option>
              </select>
            </td>
            <td>
              <select :value="announce.pitch" :disabled="!announce.own" @change="announceVoice({ voice: announce.voice, speed: announce.speed, pitch: picked($event) })">
                <option v-for="pitch in choices.pitches" :key="pitch" :value="pitch">{{ pitch }}</option>
              </select>
            </td>
          </tr>
        </tbody>
      </table>
      </div>
      <PluginSlot v-if="agents.length" name="audio-voice-hints" />
      <p v-if="agents.length && announce" class="hint">{{ t("speech_announce_hint") }}</p>
    </section>

    <section v-if="settings.current">
      <strong>{{ t("speech_input_heading") }}</strong>
      <DictationSettings :settings="settings.current" @change="settings.change" />
      <div v-if="recognition" class="line">
        <span class="name"><Mic :size="16" /> {{ t("service_status_stt") }}</span>
        <span v-if="recognition.available" class="ok"><CircleCheck :size="16" /> {{ t("speech_recognition_answers") }}</span>
        <span v-else class="error">{{ t("stt_unavailable") }}</span>
      </div>
      <p class="hint">{{ t("stt_suite_hint") }}</p>
    </section>

    <PluginSlot name="audio-sections" />
  </main>
</template>

<style scoped>
.speech { overflow-y: auto; padding: 16px 0; display: flex; flex-direction: column; gap: 14px; }
section, .speech > :deep(section) { display: flex; flex-direction: column; gap: 8px; padding: 14px 16px; background: var(--aifred-card-bg); border: 1px solid var(--aifred-border); border-radius: 10px; }
.head, .line { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.head { justify-content: space-between; }
.name { min-width: 170px; font-weight: 600; font-size: 0.9rem; }
select, table :deep(select) { background: var(--aifred-input-bg); color: inherit; border: 1px solid var(--aifred-border); border-radius: 6px; padding: 3px 6px; font: inherit; font-size: 0.85rem; }
button { padding: 3px 6px; font-size: 0.85rem; }
.number { width: 80px; background: var(--aifred-input-bg); color: inherit; border: 1px solid var(--aifred-border); border-radius: 6px; padding: 3px 8px; font: inherit; font-size: 0.85rem; }
input[type="checkbox"] { accent-color: var(--aifred-primary); width: 16px; height: 16px; }
.entry { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 6px 0; border-top: 1px solid var(--aifred-border); }
.entry.off .label, tr.off .who { opacity: 0.6; }
.entry.gone .label { text-decoration: line-through; }
.order { display: inline-flex; gap: 2px; }
.order button { padding: 1px 5px; }
.label { flex: 1; min-width: 160px; }
.status { font-size: 0.8rem; color: var(--aifred-text-secondary); }
.badge { font-size: 0.72rem; color: var(--aifred-accent-amber); border: 1px solid var(--aifred-accent-amber); border-radius: 999px; padding: 0 6px; }
.note { flex-basis: 100%; font-size: 0.78rem; color: var(--aifred-text-muted); padding-left: 56px; overflow-wrap: anywhere; }
/* Too many columns for a phone: the table scrolls sideways in its own box instead of widening the page. */
.table-scroll { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; }
th { text-align: left; font-size: 0.78rem; font-weight: 600; color: var(--aifred-text-secondary); padding: 4px 6px; }
table :deep(td) { padding: 4px 6px; border-top: 1px solid var(--aifred-border); }
table :deep(td.who) { white-space: nowrap; }
table :deep(tr.apart td) { border-top: 2px solid var(--aifred-border); }
.error { margin: 0; color: var(--aifred-danger); font-size: 0.85rem; }
.note.warn { color: var(--aifred-accent-amber); --icon-own: currentColor; }
.ok { color: var(--aifred-text-secondary); }
.hint, .voices :deep(.hint) { margin: 0; font-size: 0.8rem; color: var(--aifred-text-muted); }
.notice { margin: 0; color: var(--aifred-accent-amber); --icon-own: currentColor; }
</style>
