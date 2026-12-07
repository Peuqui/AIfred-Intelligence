<script setup lang="ts">
// A plugin's settings form (GET/PUT plugins/{name}/form): the fields in the plugin's own words, grouped in rows, a
// password only as "stored" (an empty field keeps it), and for an OAuth plugin the connection: the provider's
// sign-in page opens in a new tab, the form then asks every few seconds whether the connection has come.
// A plugin's table setting (several rows kept in a file of the plugin's own) is a table below the fields: rows can be
// added, edited and deleted, and Save sends them with the values; the plugin refuses a wrong row with the reason,
// which stays on the form. A password column is a masked input like a single password field: the server never sends the
// password, only per row whether one is stored (placeholder "stored"); an empty cell keeps it. A row object therefore
// carries its "stored" mark next to its cells (``EditableRow``), not in them: Save sends the cells only, and deleting a
// row cannot shift the mark of another. A plugin's read-only status list (the devices connected now) shows above the buttons and is read
// again by its refresh button. The light bulb in the head shows the explanations of all fields (each as text under its
// field; off whenever the form opens, nothing is stored) and is there only when some field has one; the hints of the
// tables and status lists stay visible, one needs them to use them. A field that is no credential tells the browser not to fill it (autocomplete off; a
// secret: new-password), or its password manager writes the login's user name into the first text field before it.
import { CircleCheck, Lightbulb, RefreshCw, TriangleAlert } from "lucide-vue-next";
import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { ApiError, api } from "../api/client";
import type { PluginForm } from "../api/types";
import { language, t } from "../i18n";
import ModalDialog from "./ModalDialog.vue";

const props = defineProps<{ plugin: string }>();
const emit = defineEmits<{ close: []; saved: [] }>();

const OAUTH_POLL_MS = 5000;
const OAUTH_POLL_TIMES = 60;   // five minutes: a sign-in with consent can take a while

const form = ref<PluginForm | null>(null);
type TableRow = Record<string, string | number>;
// The cells are what Save sends (by column key); ``stored`` names the password columns that hold a password on the server.
type EditableRow = { cells: TableRow; stored: string[] };
const values = reactive<Record<string, string>>({});
const tableRows = reactive<Record<string, EditableRow[]>>({});
const status = ref<PluginForm["status"]>([]);
const notice = ref("");
const busy = ref(false);
const link = ref("");
const connecting = ref(false);
const explained = ref(false);
let poll: number | undefined;

const hasExplanations = computed(() => form.value?.fields.some((field) => field.hint) ?? false);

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
  status.value = described.status;
  for (const field of described.fields) values[field.key] = field.value;
  for (const table of described.tables) {
    tableRows[table.key] = table.rows.map((row, index) => ({ cells: { ...row }, stored: [...(table.stored[index] ?? [])] }));
  }
  link.value = "";
  if (described.oauth_provider && !described.connected) {
    const offered = await call(() => api<{ url: string }>(`plugins/${props.plugin}/oauth-link?origin=${encodeURIComponent(window.location.origin)}`));
    link.value = offered?.url ?? "";
  }
}
onMounted(async () => load(await call(() => api<PluginForm>(`plugins/${props.plugin}/form`))));
onBeforeUnmount(() => window.clearInterval(poll));

async function refreshStatus(): Promise<void> {
  const fresh = await call(() => api<PluginForm["status"]>(`plugins/${props.plugin}/status`));
  if (fresh) status.value = fresh;
}

function cell(column: PluginForm["status"][number]["columns"][number], value: string | boolean | undefined): string {
  if (typeof value === "boolean") return t(value ? "plugin_status_yes" : "plugin_status_no");
  if (column.is_time) return value ? new Date(value).toLocaleString(language.value) : "";  // no time yet: an empty cell
  return value ?? "";
}

function inputType(field: PluginForm["fields"][number]): string {
  if (field.password) return "password";
  return field.number ? "number" : "text";
}

function addRow(table: PluginForm["tables"][number]): void {
  tableRows[table.key]?.push({ cells: Object.fromEntries(table.columns.map((column) => [column.key, ""])), stored: [] });
}

function cellPlaceholder(column: PluginForm["tables"][number]["columns"][number], row: EditableRow): string {
  return column.is_password && row.stored.includes(column.key) ? t("plugin_password_stored") : column.placeholder;
}

function tablesToSend(): Record<string, TableRow[]> {
  return Object.fromEntries(Object.entries(tableRows).map(([key, rowsOfTable]) => [key, rowsOfTable.map((row) => row.cells)]));
}

async function save(): Promise<void> {
  busy.value = true;
  const saved = await call(() => api<PluginForm>(`plugins/${props.plugin}/form`, { method: "PUT", body: JSON.stringify({ values, tables: tablesToSend() }) }));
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
  <ModalDialog size="wide" @close="emit('close')">
    <header class="head">
      <strong>{{ form?.title ?? plugin }}</strong>
      <button
        v-if="hasExplanations"
        class="icon help"
        :class="{ on: explained }"
        :title="t('plugin_form_explanations')"
        :aria-label="t('plugin_form_explanations')"
        :aria-pressed="explained"
        @click="explained = !explained"
      ><Lightbulb :size="16" /></button>
      <button class="close" :title="t('dialog_close')" @click="emit('close')">×</button>
    </header>
    <p v-if="notice" class="notice"><TriangleAlert :size="16" /> {{ notice }}</p>
    <template v-if="form">
      <div v-for="(row, index) in rows" :key="index" class="row">
        <label v-for="field in row" :key="field.key" class="field" :style="{ flex: field.width }">
          <span class="label">{{ field.label }}</span>
          <select v-if="field.options.length" v-model="values[field.key]">
            <option v-for="option in field.options" :key="option.value" :value="option.value">{{ option.label }}</option>
          </select>
          <!-- :value and @input, not v-model: a number input would hand the value over as a number, the form sends text. -->
          <input
            v-else
            :value="values[field.key]"
            :type="inputType(field)"
            :min="field.number?.minimum"
            :max="field.number?.maximum ?? undefined"
            :step="field.number ? (field.number.integer ? 1 : 'any') : undefined"
            :placeholder="field.password && field.is_set ? t('plugin_password_stored') : field.placeholder"
            :autocomplete="field.password ? 'new-password' : 'off'"
            @input="values[field.key] = ($event.target as HTMLInputElement).value"
          />
          <span v-if="explained && field.hint" class="hint">{{ field.hint }}</span>
        </label>
      </div>
      <section v-for="table in form.tables" :key="table.key" class="table">
        <strong>{{ table.label }}</strong>
        <p class="hint">{{ table.hint }}</p>
        <p v-if="!tableRows[table.key]?.length" class="hint">{{ t("plugin_table_empty") }}</p>
        <div v-else class="grid head-row" :style="{ '--columns': table.columns.length }">
          <span v-for="column in table.columns" :key="column.key" class="label">{{ column.label }}</span>
        </div>
        <div v-for="(row, index) in tableRows[table.key]" :key="index" class="grid card" :style="{ '--columns': table.columns.length }">
          <label v-for="column in table.columns" :key="column.key" class="cell">
            <span class="label cell-label">{{ column.label }}</span>
            <select v-if="column.options?.length" v-model="row.cells[column.key]" :aria-label="column.label">
              <option v-for="option in column.options" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
            <input
              v-else-if="column.is_number"
              v-model.number="row.cells[column.key]"
              :aria-label="column.label"
              type="number"
              min="0"
              step="any"
              :placeholder="column.placeholder"
            />
            <input
              v-else-if="column.is_password"
              v-model="row.cells[column.key]"
              :aria-label="column.label"
              type="password"
              :placeholder="cellPlaceholder(column, row)"
              autocomplete="new-password"
            />
            <input v-else v-model="row.cells[column.key]" :aria-label="column.label" type="text" :placeholder="column.placeholder" autocomplete="off" />
          </label>
          <button class="delete" @click="tableRows[table.key]?.splice(index, 1)">{{ t("plugin_table_delete") }}</button>
        </div>
        <div><button @click="addRow(table)">{{ t("plugin_table_add") }}</button></div>
      </section>
      <section v-for="list in status" :key="list.key" class="status">
        <div class="status-head">
          <strong>{{ list.label }}</strong>
          <button :title="t('plugin_status_refresh')" @click="refreshStatus"><RefreshCw :size="14" /> {{ t("plugin_status_refresh") }}</button>
        </div>
        <p class="hint">{{ list.hint }}</p>
        <p v-if="!list.rows.length" class="hint">{{ list.empty }}</p>
        <div v-else class="status-scroll">
          <table>
            <thead><tr><th v-for="column in list.columns" :key="column.key">{{ column.label }}</th></tr></thead>
            <tbody>
              <tr v-for="(row, index) in list.rows" :key="index" class="card">
                <td v-for="column in list.columns" :key="column.key"><span class="cell-name">{{ column.label }}</span><span class="cell-value">{{ cell(column, row[column.key]) }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <div v-if="form.oauth_provider" class="oauth">
        <template v-if="form.connected">
          <span class="ok"><CircleCheck :size="16" /> {{ t("oauth_connect_connected") }}</span>
          <button @click="disconnect">{{ t("oauth_connect_disconnect") }}</button>
        </template>
        <template v-else>
          <p v-if="form.rights_missing" class="notice">{{ t("oauth_connect_rights_missing") }}</p>
          <a v-if="link" class="connect" :href="link" target="_blank" rel="noopener" @click="waitForConnection">
            {{ t(connecting ? "oauth_connect_connecting" : "oauth_connect_idle", { provider: form.oauth_provider }) }}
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
.head { display: flex; align-items: center; gap: 10px; }
.head strong { flex: 1; color: var(--aifred-primary); }
.close { background: none; border: none; color: inherit; font-size: 1.3rem; cursor: pointer; }
.row { display: flex; gap: 10px; flex-wrap: wrap; }
.field { display: flex; flex-direction: column; gap: 3px; min-width: 160px; font-size: 0.85rem; }
.label { color: var(--aifred-text-secondary); }
input, select { background: var(--aifred-input-bg); color: inherit; border: 1px solid var(--aifred-border); border-radius: 6px; padding: 4px 8px; font: inherit; font-size: 0.85rem; }
/* A number needs no more than its digits; the text fields take the row. */
input[type="number"] { max-width: 12rem; }
button { padding: 4px 8px; font-size: 0.85rem; }
button.primary { font-weight: 600; }
.table { display: flex; flex-direction: column; gap: 6px; font-size: 0.85rem; }
.table > strong { color: var(--aifred-primary); }
.grid { display: grid; grid-template-columns: repeat(var(--columns), minmax(0, 1fr)) 8rem; gap: 6px; align-items: end; }
.head-row { align-items: start; }
.head-row::after { content: ""; }     /* the width of the delete buttons below */
.cell { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
/* Shown only where the column heads are not (a phone); the inputs carry their name as aria-label on every width. */
.cell-label { display: none; }
.delete { white-space: nowrap; }
.status { display: flex; flex-direction: column; gap: 6px; font-size: 0.85rem; }
.status-head { display: flex; align-items: center; gap: 10px; }
.status-head strong { color: var(--aifred-primary); margin-right: auto; }
.status-scroll { overflow-x: auto; }
.status table { border-collapse: collapse; }
.status th { text-align: left; color: var(--aifred-text-secondary); font-weight: normal; }
.status th, .status td { padding: 2px 14px 2px 0; white-space: nowrap; }
/* The column name inside a cell shows only in the card view below, where the column heads are gone. */
.cell-name { display: none; }
/* A phone (the interface's breakpoint, as App.vue and devicePrefs.ts count it). A wide status list would scroll sideways
   and hide its right columns, and a table row of inputs would be squeezed, so every row becomes a card (``.card``: the
   same look for both kinds): the status list with "column: value" one below the other (the same rows and cells as the
   table, only drawn differently), the editable table with its inputs one below the other, each under its column name. */
@media (max-width: 760px) {
  .card { padding: 8px 10px; background: var(--aifred-input-bg); border: 1px solid var(--aifred-border); border-radius: 8px; }
  .head-row { display: none; }
  .grid { grid-template-columns: 1fr; }
  .cell-label { display: inline; }
  .status-scroll { overflow-x: visible; }
  .status thead { display: none; }
  .status table, .status td { display: block; }
  .status tbody { display: flex; flex-direction: column; gap: 6px; }
  .status td { display: flex; gap: 8px; padding: 2px 0; white-space: normal; overflow-wrap: anywhere; }
  .cell-name { display: inline; flex: 0 0 40%; color: var(--aifred-text-secondary); }
  .cell-name::after { content: ":"; }
}
.oauth { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 0.85rem; }
.connect { color: var(--aifred-primary); font-weight: 600; }
.ok { color: var(--aifred-accent-success); --icon-own: currentColor; }
.hint { color: var(--aifred-text-muted); font-size: 0.8rem; }
footer { display: flex; justify-content: flex-end; gap: 8px; }
.notice { margin: 0; color: var(--aifred-accent-amber); --icon-own: currentColor; }
</style>
