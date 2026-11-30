<script setup lang="ts">
// A plugin's settings form (GET/PUT plugins/{name}/form): the fields in the plugin's own words, grouped in rows, a
// password only as "stored" (an empty field keeps it), and for an OAuth plugin the connection: the provider's
// sign-in page opens in a new tab, the form then asks every few seconds whether the connection has come.
// A plugin's table setting (several rows kept in a file of the plugin's own) is a table below the fields: rows can be
// added, edited and deleted, and Save sends them with the values; the plugin refuses a wrong row with the reason,
// which stays on the form.
import { CircleCheck, Lightbulb, TriangleAlert } from "lucide-vue-next";
import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { ApiError, api } from "../api/client";
import type { PluginForm } from "../api/types";
import { t } from "../i18n";
import ModalDialog from "./ModalDialog.vue";

const props = defineProps<{ plugin: string }>();
const emit = defineEmits<{ close: []; saved: [] }>();

const OAUTH_POLL_MS = 5000;
const OAUTH_POLL_TIMES = 60;   // five minutes: a sign-in with consent can take a while

const form = ref<PluginForm | null>(null);
type TableRow = Record<string, string | number>;
const values = reactive<Record<string, string>>({});
const tableRows = reactive<Record<string, TableRow[]>>({});
const notice = ref("");
const busy = ref(false);
const link = ref("");
const connecting = ref(false);
let poll: number | undefined;

const rows = computed(() => {
  const grouped: PluginForm["fields"][] = [];
  for (const field of form.value?.fields ?? []) {
    const last = grouped.at(-1);
    if (field.group && last?.[0]?.group === field.group) last.push(field);
    else grouped.push([field]);
  }
  return grouped;
});

async function call<T>(work: () => Promise<T>): Promise<T | null> {
  notice.value = "";
  try {
    return await work();
  } catch (error) {
    notice.value = error instanceof ApiError ? error.detail : String(error);
    return null;
  }
}

async function load(described: PluginForm | null): Promise<void> {
  if (!described) return;
  form.value = described;
  for (const field of described.fields) values[field.key] = field.value;
  for (const table of described.tables) tableRows[table.key] = table.rows.map((row) => ({ ...row }));
  link.value = "";
  if (described.oauth_provider && !described.connected) {
    const offered = await call(() => api<{ url: string }>(`plugins/${props.plugin}/oauth-link?origin=${encodeURIComponent(window.location.origin)}`));
    link.value = offered?.url ?? "";
  }
}
onMounted(async () => load(await call(() => api<PluginForm>(`plugins/${props.plugin}/form`))));
onBeforeUnmount(() => window.clearInterval(poll));

function addRow(table: PluginForm["tables"][number]): void {
  tableRows[table.key]?.push(Object.fromEntries(table.columns.map((column) => [column.key, ""])));
}

async function save(): Promise<void> {
  busy.value = true;
  const saved = await call(() => api<PluginForm>(`plugins/${props.plugin}/form`, { method: "PUT", body: JSON.stringify({ values, tables: tableRows }) }));
  busy.value = false;
  if (!saved) return;
  emit("saved");
  emit("close");
}

// The tab with the provider's page is the user's own click (no pop-up blocker); here only the waiting.
function waitForConnection(): void {
  connecting.value = true;
  let asked = 0;
  window.clearInterval(poll);
  poll = window.setInterval(async () => {
    asked++;
    const now = await call(() => api<PluginForm>(`plugins/${props.plugin}/form`));
    if (now?.connected || asked >= OAUTH_POLL_TIMES) {
      window.clearInterval(poll);
      connecting.value = false;
      if (now) await load(now);
      if (!now?.connected) notice.value = t("oauth_connect_error");
    }
  }, OAUTH_POLL_MS);
}
async function disconnect(): Promise<void> {
  await call(() => api(`plugins/${props.plugin}/oauth`, { method: "DELETE" }));
  await load(await call(() => api<PluginForm>(`plugins/${props.plugin}/form`)));
}
</script>

<template>
  <ModalDialog @close="emit('close')">
    <header class="head">
      <strong>{{ form?.title ?? plugin }}</strong>
      <button class="icon" :title="t('dialog_close')" @click="emit('close')">×</button>
    </header>
    <p v-if="notice" class="notice"><TriangleAlert :size="16" /> {{ notice }}</p>
    <template v-if="form">
      <div v-for="(row, index) in rows" :key="index" class="row">
        <label v-for="field in row" :key="field.key" class="field" :style="{ flex: field.width }" :title="field.tooltip">
          <span class="label">{{ field.label }}<template v-if="field.tooltip"> <Lightbulb :size="14" /></template></span>
          <select v-if="field.options.length" v-model="values[field.key]">
            <option v-for="option in field.options" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
          <input
            v-else
            v-model="values[field.key]"
            :type="field.password ? 'password' : 'text'"
            :placeholder="field.password && field.is_set ? t('plugin_password_stored') : field.placeholder"
            autocomplete="off"
          />
        </label>
      </div>
      <section v-for="table in form.tables" :key="table.key" class="table">
        <strong>{{ table.label }}</strong>
        <p class="hint">{{ table.hint }}</p>
        <p v-if="!tableRows[table.key]?.length" class="hint">{{ t("plugin_table_empty") }}</p>
        <div v-else class="grid head-row" :style="{ '--columns': table.columns.length }">
          <span v-for="column in table.columns" :key="column.key" class="label">{{ column.label }}</span>
        </div>
        <div v-for="(row, index) in tableRows[table.key]" :key="index" class="grid" :style="{ '--columns': table.columns.length }">
          <label v-for="column in table.columns" :key="column.key" class="cell">
            <span class="label cell-label">{{ column.label }}</span>
            <input
              v-if="column.is_number"
              v-model.number="row[column.key]"
              type="number"
              min="0"
              step="any"
              :placeholder="column.placeholder"
            />
            <input v-else v-model="row[column.key]" type="text" :placeholder="column.placeholder" autocomplete="off" />
          </label>
          <button class="delete" @click="tableRows[table.key]?.splice(index, 1)">{{ t("plugin_table_delete") }}</button>
        </div>
        <div><button @click="addRow(table)">{{ t("plugin_table_add") }}</button></div>
      </section>
      <div v-if="form.oauth_provider" class="oauth">
        <template v-if="form.connected">
          <span class="ok"><CircleCheck :size="16" /> {{ t("oauth_connect_connected") }}</span>
          <button @click="disconnect">{{ t("oauth_connect_disconnect") }}</button>
        </template>
        <template v-else>
          <p v-if="form.rights_missing" class="notice">{{ t("oauth_connect_rights_missing") }}</p>
          <a v-if="link" class="connect" :href="link" target="_blank" rel="noopener" @click="waitForConnection">
            {{ t(connecting ? "oauth_connect_connecting" : "oauth_connect_idle") }}
          </a>
          <span v-else class="hint">{{ t("oauth_connect_no_credentials") }}</span>
          <span v-if="link" class="hint">{{ t("oauth_connect_hint") }}</span>
        </template>
      </div>
      <footer>
        <button @click="emit('close')">{{ t("cred_cancel") }}</button>
        <button class="primary" :disabled="busy" @click="save">{{ t("cred_save") }}</button>
      </footer>
    </template>
  </ModalDialog>
</template>

<style scoped>
.head { display: flex; align-items: center; gap: 10px; min-width: min(560px, calc(88 * var(--vw))); }
.head strong { flex: 1; color: var(--aifred-primary); }
.icon { background: none; border: none; color: inherit; font-size: 1.3rem; cursor: pointer; }
.row { display: flex; gap: 10px; flex-wrap: wrap; }
.field { display: flex; flex-direction: column; gap: 3px; min-width: 160px; font-size: 0.85rem; }
.label { color: var(--aifred-text-secondary); }
input, select { background: var(--aifred-input-bg); color: inherit; border: 1px solid var(--aifred-border); border-radius: 6px; padding: 4px 8px; font: inherit; font-size: 0.85rem; }
button { padding: 4px 8px; font-size: 0.85rem; }
button.primary { font-weight: 600; }
.table { display: flex; flex-direction: column; gap: 6px; font-size: 0.85rem; min-width: min(820px, calc(88 * var(--vw))); }
.table > strong { color: var(--aifred-primary); }
.grid { display: grid; grid-template-columns: repeat(var(--columns), minmax(0, 1fr)) 8rem; gap: 6px; align-items: end; }
.head-row { align-items: start; }
.head-row::after { content: ""; }     /* the width of the delete buttons below */
.cell { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.cell-label { display: none; }
.delete { white-space: nowrap; }
@media (max-width: 640px) {
  .head-row { display: none; }
  .grid { grid-template-columns: 1fr; }
  .cell-label { display: inline; }
}
.oauth { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 0.85rem; }
.connect { color: var(--aifred-primary); font-weight: 600; }
.ok { color: var(--aifred-accent-success); --icon-own: currentColor; }
.hint { color: var(--aifred-text-muted); font-size: 0.8rem; }
footer { display: flex; justify-content: flex-end; gap: 8px; }
.notice { margin: 0; color: var(--aifred-accent-amber); --icon-own: currentColor; }
</style>
