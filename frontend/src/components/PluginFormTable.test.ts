// A plugin's table setting in its settings form: the explanation is visible text, rows can be added, edited and
// deleted, Save sends them with the values, and a row the plugin refuses shows its reason and keeps the form open.
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";

const api = vi.fn();
vi.mock("../api/client", () => ({
  ApiError: class extends Error { constructor(readonly status: number, readonly detail: string) { super(detail); } },
  api: (path: string, init?: RequestInit) => api(path, init),
}));
vi.mock("../i18n", () => ({ t: (key: string) => key }));

const { default: PluginForm } = await import("./PluginForm.vue");
const { ApiError } = await import("../api/client");

const form = (rows: Record<string, string | number>[]) => ({
  plugin: "intercom", title: "Sprechanlage", fields: [], status: [], oauth_provider: "", connected: false, rights_missing: false,
  tables: [{
    key: "voice_routes", label: "Sprach-Weichen", hint: "Was eine Weiche ist.", rows, stored: rows.map(() => []),
    columns: [
      { key: "name", label: "Name", is_number: false, is_password: false, placeholder: "orc" },
      { key: "timeout_seconds", label: "Zeitlimit", is_number: true, is_password: false, placeholder: "10" },
    ],
  }],
});
const orc = { name: "orc", timeout_seconds: 10 };

async function opened(rows = [orc]) {
  api.mockResolvedValueOnce(form(rows));
  const wrapper = mount(PluginForm, { props: { plugin: "intercom" } });
  await flushPromises();
  return wrapper;
}
const rowsOf = (wrapper: Awaited<ReturnType<typeof opened>>) => wrapper.findAll(".grid:not(.head-row)");
const button = (wrapper: Awaited<ReturnType<typeof opened>>, key: string) => wrapper.findAll("button").find((found) => found.text() === key)!;
const sentTables = () => JSON.parse(api.mock.calls.at(-1)![1].body).tables.voice_routes;

beforeEach(() => api.mockReset());

test("the explanation, the headings and the rows are visible text", async () => {
  const wrapper = await opened();
  expect(wrapper.text()).toContain("Sprach-Weichen");
  expect(wrapper.text()).toContain("Was eine Weiche ist.");
  expect(wrapper.find(".head-row").text()).toContain("Zeitlimit");
  expect((rowsOf(wrapper)[0]!.findAll("input")[0]!.element as HTMLInputElement).value).toBe("orc");
});

test("no rows: the empty hint instead of the headings", async () => {
  const wrapper = await opened([]);
  expect(wrapper.text()).toContain("plugin_table_empty");
  expect(wrapper.find(".head-row").exists()).toBe(false);
});

test("add and edit: Save sends the rows, the number as a number", async () => {
  const wrapper = await opened();
  await button(wrapper, "plugin_table_add").trigger("click");
  const added = rowsOf(wrapper)[1]!.findAll("input");
  await added[0]!.setValue("hermes");
  await added[1]!.setValue("2.5");
  await rowsOf(wrapper)[0]!.findAll("input")[1]!.setValue("20");
  api.mockResolvedValueOnce(form([]));
  await button(wrapper, "cred_save").trigger("click");
  await flushPromises();
  expect(api.mock.calls.at(-1)![0]).toBe("plugins/intercom/form");
  expect(sentTables()).toEqual([{ name: "orc", timeout_seconds: 20 }, { name: "hermes", timeout_seconds: 2.5 }]);
  expect(wrapper.emitted("saved")).toHaveLength(1);
});

test("delete: the row is gone from what Save sends", async () => {
  const wrapper = await opened([orc, { name: "hermes", timeout_seconds: 5 }]);
  await rowsOf(wrapper)[0]!.find("button").trigger("click");
  expect(rowsOf(wrapper)).toHaveLength(1);
  api.mockResolvedValueOnce(form([]));
  await button(wrapper, "cred_save").trigger("click");
  await flushPromises();
  expect(sentTables()).toEqual([{ name: "hermes", timeout_seconds: 5 }]);
});

test("a refused row: the reason shows and the form stays open", async () => {
  const wrapper = await opened();
  api.mockRejectedValueOnce(new ApiError(422, "Sprach-Weiche „orc“: Das Zeitlimit muss eine Zahl größer als 0 sein."));
  await button(wrapper, "cred_save").trigger("click");
  await flushPromises();
  expect(wrapper.find(".notice").text()).toContain("Das Zeitlimit muss eine Zahl größer als 0 sein.");
  expect(wrapper.emitted("saved")).toBeUndefined();
  expect(rowsOf(wrapper)).toHaveLength(1);
});

test("every input of a table row is named for screen readers, on a wide screen too (the visible label is hidden there)", async () => {
  const wrapper = await opened();
  expect(rowsOf(wrapper)[0]!.findAll("input").map((input) => input.attributes("aria-label"))).toEqual(["Name", "Zeitlimit"]);
});

// A password column: the server sends empty cells and says per row which one holds a password.
const secretForm = (rows: Record<string, string>[], stored: string[][]) => ({
  plugin: "intercom", title: "Sprechanlage", fields: [], status: [], oauth_provider: "", connected: false, rights_missing: false,
  tables: [{
    key: "voice_routes", label: "Sprach-Weichen", hint: "", rows, stored,
    columns: [
      { key: "name", label: "Name", is_number: false, is_password: false, placeholder: "orc" },
      { key: "secret", label: "Geheimnis", is_number: false, is_password: true, placeholder: "neu" },
    ],
  }],
});
async function openedWithSecrets(rows: Record<string, string>[], stored: string[][]) {
  api.mockResolvedValueOnce(secretForm(rows, stored));
  const wrapper = mount(PluginForm, { props: { plugin: "intercom" } });
  await flushPromises();
  return wrapper;
}
const secretInput = (wrapper: Awaited<ReturnType<typeof opened>>, row: number) => rowsOf(wrapper)[row]!.findAll("input")[1]!;

test("a password column is a masked input: 'stored' where the row holds one, the column's own placeholder where not", async () => {
  const wrapper = await openedWithSecrets([{ name: "orc", secret: "" }, { name: "hermes", secret: "" }], [["secret"], []]);
  expect(secretInput(wrapper, 0).attributes("type")).toBe("password");
  expect(secretInput(wrapper, 0).attributes("autocomplete")).toBe("new-password");
  expect(secretInput(wrapper, 0).attributes("placeholder")).toBe("plugin_password_stored");
  expect(secretInput(wrapper, 1).attributes("placeholder")).toBe("neu");
  expect((secretInput(wrapper, 0).element as HTMLInputElement).value).toBe("");
});

test("a new row has nothing stored", async () => {
  const wrapper = await openedWithSecrets([{ name: "orc", secret: "" }], [["secret"]]);
  await button(wrapper, "plugin_table_add").trigger("click");
  expect(secretInput(wrapper, 1).attributes("placeholder")).toBe("neu");
});

test("deleting a row does not move the 'stored' mark of the others", async () => {
  const wrapper = await openedWithSecrets([{ name: "a", secret: "" }, { name: "b", secret: "" }, { name: "c", secret: "" }], [[], ["secret"], []]);
  await rowsOf(wrapper)[0]!.find("button").trigger("click");
  expect(rowsOf(wrapper)).toHaveLength(2);
  expect((rowsOf(wrapper)[0]!.findAll("input")[0]!.element as HTMLInputElement).value).toBe("b");
  expect(secretInput(wrapper, 0).attributes("placeholder")).toBe("plugin_password_stored");
  expect(secretInput(wrapper, 1).attributes("placeholder")).toBe("neu");
});

test("Save sends the column keys only: an empty password cell stays empty (keep it), a typed one goes along", async () => {
  const wrapper = await openedWithSecrets([{ name: "orc", secret: "" }, { name: "hermes", secret: "" }], [["secret"], []]);
  await secretInput(wrapper, 1).setValue("neu-hermes");
  api.mockResolvedValueOnce(secretForm([], []));
  await button(wrapper, "cred_save").trigger("click");
  await flushPromises();
  expect(sentTables()).toEqual([{ name: "orc", secret: "" }, { name: "hermes", secret: "neu-hermes" }]);
});

// A column with options: the cell is a dropdown like a single field with options, named for screen readers like every input.
const choiceForm = (rows: Record<string, string>[]) => ({
  plugin: "intercom", title: "Sprechanlage", fields: [], status: [], oauth_provider: "", connected: false, rights_missing: false,
  tables: [{
    key: "voice_routes", label: "Sprach-Weichen", hint: "", rows, stored: rows.map(() => []),
    columns: [
      { key: "name", label: "Name", is_number: false, is_password: false, placeholder: "orc" },
      { key: "channel", label: "Kanal", is_number: false, is_password: false, placeholder: "",
        options: [{ value: "mail", label: "Post" }, { value: "chat", label: "Chat" }] },
    ],
  }],
});
async function openedWithChoices(rows: Record<string, string>[]) {
  api.mockResolvedValueOnce(choiceForm(rows));
  const wrapper = mount(PluginForm, { props: { plugin: "intercom" } });
  await flushPromises();
  return wrapper;
}
const choiceSelect = (wrapper: Awaited<ReturnType<typeof opened>>, row: number) => rowsOf(wrapper)[row]!.find("select")!;

test("a column with options is a select: the labels are shown, the value of the row preselects", async () => {
  const wrapper = await openedWithChoices([{ name: "orc", channel: "chat" }]);
  const select = choiceSelect(wrapper, 0);
  expect(select.findAll("option").map((option) => option.text())).toEqual(["Post", "Chat"]);
  expect((select.element as HTMLSelectElement).value).toBe("chat");
  expect(select.attributes("aria-label")).toBe("Kanal");
});

test("the select's choice is what Save sends, a new row sends its empty cell", async () => {
  const wrapper = await openedWithChoices([{ name: "orc", channel: "mail" }]);
  await choiceSelect(wrapper, 0).setValue("chat");
  await button(wrapper, "plugin_table_add").trigger("click");
  api.mockResolvedValueOnce(choiceForm([]));
  await button(wrapper, "cred_save").trigger("click");
  await flushPromises();
  expect(sentTables()).toEqual([{ name: "orc", channel: "chat" }, { name: "", channel: "" }]);
});
