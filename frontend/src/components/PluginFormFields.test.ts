// A plugin's settings form: the dialog has a width of its own, a field that is no credential tells the browser not to
// fill it (a password manager wrote the login's user name into the port), a number field is a number input that still
// sends text, and the plugin's status list (the devices connected now) shows with an empty state and a refresh button.
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";
import type { PluginForm } from "../api/types";

const api = vi.fn();
vi.mock("../api/client", () => ({
  ApiError: class extends Error { constructor(readonly status: number, readonly detail: string) { super(detail); } },
  api: (path: string, init?: RequestInit) => api(path, init),
}));
vi.mock("../i18n", () => ({ t: (key: string) => key, language: { value: "de" } }));

const { default: PluginFormDialog } = await import("./PluginForm.vue");

const field = (key: string, extra: Record<string, unknown> = {}) => ({
  key, label: key, hint: "", placeholder: "", password: false, group: "", width: 1, options: [], value: "", is_set: false, number: null, ...extra,
});
const devices = (rows: Record<string, string | boolean>[]) => ({
  key: "devices", label: "Verbundene Geräte", hint: "Was die Liste zeigt.", empty: "Kein Gerät verbunden.",
  columns: [
    { key: "room", label: "Raum", is_time: false },
    { key: "address", label: "IP-Adresse", is_time: false },
    { key: "since", label: "Verbunden seit", is_time: true },
    { key: "busy", label: "Runde läuft", is_time: false },
  ],
  rows,
});
const form = (status: ReturnType<typeof devices>[] = [], tables: PluginForm["tables"] = []) => ({
  plugin: "intercom", title: "Sprechanlage", oauth_provider: "", connected: false, rights_missing: false, tables, status,
  fields: [
    field("INTERCOM_PORT", { value: "9777", number: { minimum: 1, maximum: 65535, integer: true } }),
    field("INTERCOM_ROOM_SIMILARITY", { value: "0.75", number: { minimum: 0, maximum: 1, integer: false } }),
    field("INTERCOM_NAME", { value: "Haus" }),
    field("INTERCOM_AUTH_TOKEN", { password: true, is_set: true }),
  ],
});
const wohnzimmer = { room: "wohnzimmer", address: "192.168.0.42", since: "2026-11-30T20:15:00+01:00", busy: true };

async function opened(described = form()) {
  api.mockResolvedValueOnce(described);
  const wrapper = mount(PluginFormDialog, { props: { plugin: "intercom" } });
  await flushPromises();
  return wrapper;
}
const inputOf = (wrapper: Awaited<ReturnType<typeof opened>>, key: string) =>
  wrapper.findAll("label.field").find((found) => found.text().includes(key))!.find("input");

beforeEach(() => api.mockReset());

test("the dialog has the wide size, not the width of its widest field", async () => {
  const wrapper = await opened();
  expect(wrapper.find(".dialog").classes()).toContain("wide");
});

test("no field but the secret one may be filled by the browser; the secret one gets no saved password either", async () => {
  const wrapper = await opened();
  expect(inputOf(wrapper, "INTERCOM_PORT").attributes("autocomplete")).toBe("off");
  expect(inputOf(wrapper, "INTERCOM_NAME").attributes("autocomplete")).toBe("off");
  expect(inputOf(wrapper, "INTERCOM_AUTH_TOKEN").attributes("autocomplete")).toBe("new-password");
  expect(inputOf(wrapper, "INTERCOM_AUTH_TOKEN").attributes("type")).toBe("password");
});

test("a number field is a number input with its bounds, a text field stays text", async () => {
  const wrapper = await opened();
  const port = inputOf(wrapper, "INTERCOM_PORT");
  expect(port.attributes("type")).toBe("number");
  expect([port.attributes("min"), port.attributes("max"), port.attributes("step")]).toEqual(["1", "65535", "1"]);
  const similarity = inputOf(wrapper, "INTERCOM_ROOM_SIMILARITY");
  expect([similarity.attributes("min"), similarity.attributes("max"), similarity.attributes("step")]).toEqual(["0", "1", "any"]);
  expect(inputOf(wrapper, "INTERCOM_NAME").attributes("type")).toBe("text");
});

test("Save sends the number field as text", async () => {
  const wrapper = await opened();
  await inputOf(wrapper, "INTERCOM_PORT").setValue("9800");
  api.mockResolvedValueOnce(form());
  await wrapper.findAll("button").find((found) => found.text() === "cred_save")!.trigger("click");
  await flushPromises();
  expect(JSON.parse(api.mock.calls.at(-1)![1].body).values.INTERCOM_PORT).toBe("9800");
});

test("the status list shows its explanation and a row per device, the time in local time, the flag as yes or no", async () => {
  const wrapper = await opened(form([devices([wohnzimmer])]));
  expect(wrapper.text()).toContain("Verbundene Geräte");
  expect(wrapper.text()).toContain("Was die Liste zeigt.");
  const cells = wrapper.findAll(".status tbody .cell-value").map((cellOf) => cellOf.text());
  expect(cells[0]).toBe("wohnzimmer");
  expect(cells[1]).toBe("192.168.0.42");
  expect(cells[2]).toBe(new Date("2026-11-30T20:15:00+01:00").toLocaleString("de"));
  expect(cells[3]).toBe("plugin_status_yes");
});

// jsdom applies no media query, so the two drawings are checked by their structure: one set of rows and cells, in which
// the table shows the column heads and each cell carries its column name for the card view of a phone (shown by the
// CSS under 760 px, hidden above; seen in the screenshots of the change).
test("the status list is one set of cells that serves the table (heads) and the cards (a name in every cell)", async () => {
  const wrapper = await opened(form([devices([wohnzimmer, { ...wohnzimmer, room: "kueche", busy: false }])]));
  const heads = wrapper.findAll(".status thead th").map((head) => head.text());
  expect(heads).toEqual(["Raum", "IP-Adresse", "Verbunden seit", "Runde läuft"]);
  const rows = wrapper.findAll(".status tbody tr");
  expect(rows).toHaveLength(2);
  for (const row of rows) {
    expect(row.findAll("td")).toHaveLength(heads.length);
    expect(row.findAll(".cell-name").map((name) => name.text())).toEqual(heads);
  }
  expect(rows[1]!.findAll(".cell-value").map((value) => value.text())[0]).toBe("kueche");
  expect(rows[1]!.findAll(".cell-value")[3]!.text()).toBe("plugin_status_no");
});

test("an empty cell stays an empty value (its column name still shows on a card)", async () => {
  const wrapper = await opened(form([devices([{ ...wohnzimmer, address: "" }])]));
  const cellOf = wrapper.findAll(".status tbody td")[1]!;
  expect(cellOf.find(".cell-name").text()).toBe("IP-Adresse");
  expect(cellOf.find(".cell-value").text()).toBe("");
});

test("an empty time stays an empty cell, not an invalid date (no run yet)", async () => {
  const wrapper = await opened(form([devices([{ ...wohnzimmer, since: "" }])]));
  expect(wrapper.findAll(".status tbody .cell-value")[2]!.text()).toBe("");
});

test("no device connected: the empty text instead of the table", async () => {
  const wrapper = await opened(form([devices([])]));
  expect(wrapper.text()).toContain("Kein Gerät verbunden.");
  expect(wrapper.find(".status table").exists()).toBe(false);
});

test("the refresh button reads the list again", async () => {
  const wrapper = await opened(form([devices([])]));
  api.mockResolvedValueOnce([devices([{ ...wohnzimmer, busy: false }])]);
  await wrapper.find(".status-head button").trigger("click");
  await flushPromises();
  expect(api.mock.calls.at(-1)![0]).toBe("plugins/intercom/status");
  expect(wrapper.findAll(".status tbody tr")).toHaveLength(1);
  expect(wrapper.findAll(".status tbody .cell-value")[3]!.text()).toBe("plugin_status_no");
});

// The light bulb in the head shows the explanations of all fields at once, each as text under its own field (a phone has
// no mouse-over); it is there only when some field has one. The hints of a table stay visible always.
const explained = () => {
  const described = form();
  described.fields[0] = field("INTERCOM_PORT", { hint: "Der Port, auf dem die Pucks sich melden." });
  described.fields[2] = field("INTERCOM_NAME", { hint: "Wie das Haus heißt." });
  return described;
};
// The help bulb every explanation in AIfred has (button.icon.help in controls.css: amber, no box), not a look of its own.
const bulb = (wrapper: Awaited<ReturnType<typeof opened>>) => wrapper.find("header button.icon.help");
const hintsOfFields = (wrapper: Awaited<ReturnType<typeof opened>>) => wrapper.findAll("label.field .hint").map((hint) => hint.text());

// A leftover "tooltip" in the data (the server does not send one any more) is not read: no title, no small light bulb.
test("no field has an explanation: no light bulb, no hint, and a stray tooltip shows nothing", async () => {
  const described = form();
  described.fields[0] = field("INTERCOM_PORT", { tooltip: "Ein alter Tooltip." });
  const wrapper = await opened(described);
  expect(bulb(wrapper).exists()).toBe(false);
  expect(hintsOfFields(wrapper)).toEqual([]);
  expect(wrapper.find("label.field svg").exists()).toBe(false);
  expect(wrapper.findAll("label.field").every((label) => label.attributes("title") === undefined)).toBe(true);
});

test("a field has no tooltip any more: its label carries no title attribute and no small light bulb", async () => {
  const described = explained();
  described.fields[0] = field("INTERCOM_PORT", { hint: "Der Port.", tooltip: "Ein alter Tooltip." });
  const wrapper = await opened(described);
  expect(wrapper.findAll("label.field").every((label) => label.attributes("title") === undefined)).toBe(true);
  expect(wrapper.find("label.field svg").exists()).toBe(false);
});

test("with explanations the light bulb is there, off at first: the explanations are not shown", async () => {
  const wrapper = await opened(explained());
  expect(bulb(wrapper).exists()).toBe(true);
  expect(bulb(wrapper).attributes("aria-label")).toBe("plugin_form_explanations");
  expect(bulb(wrapper).find("svg.lucide-lightbulb").exists()).toBe(true);
  expect(bulb(wrapper).attributes("aria-pressed")).toBe("false");
  expect(bulb(wrapper).classes()).not.toContain("on");
  expect(hintsOfFields(wrapper)).toEqual([]);
});

test("one tap on the light bulb shows every explanation under its own field, a second tap hides them again", async () => {
  const wrapper = await opened(explained());
  await bulb(wrapper).trigger("click");
  expect(bulb(wrapper).attributes("aria-pressed")).toBe("true");
  expect(bulb(wrapper).classes()).toContain("on");
  const labels = wrapper.findAll("label.field");
  expect(labels[0]!.find(".hint").text()).toBe("Der Port, auf dem die Pucks sich melden.");
  expect(labels[1]!.find(".hint").exists()).toBe(false);
  expect(labels[2]!.find(".hint").text()).toBe("Wie das Haus heißt.");
  expect(labels[3]!.find(".hint").exists()).toBe(false);
  await bulb(wrapper).trigger("click");
  expect(bulb(wrapper).attributes("aria-pressed")).toBe("false");
  expect(hintsOfFields(wrapper)).toEqual([]);
});

test("a reopened form starts with the explanations off (nothing is stored)", async () => {
  const first = await opened(explained());
  await bulb(first).trigger("click");
  first.unmount();
  const second = await opened(explained());
  expect(bulb(second).attributes("aria-pressed")).toBe("false");
  expect(hintsOfFields(second)).toEqual([]);
});

test("the hint of a table stays visible whether the light bulb is on or off", async () => {
  const doors = {
    key: "doors", label: "Türen", hint: "Eine Zeile je Tür.", columns: [{ key: "name", label: "Name", is_number: false, placeholder: "", is_password: false }],
    rows: [], stored: [],
  };
  const wrapper = await opened({ ...explained(), tables: [doors] });
  expect(wrapper.find(".table .hint").text()).toBe("Eine Zeile je Tür.");
  await bulb(wrapper).trigger("click");
  expect(wrapper.find(".table .hint").text()).toBe("Eine Zeile je Tür.");
  await bulb(wrapper).trigger("click");
  expect(wrapper.find(".table .hint").text()).toBe("Eine Zeile je Tür.");
});
