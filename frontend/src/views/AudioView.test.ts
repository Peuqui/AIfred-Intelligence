// The audio page, the one place for everything spoken. A plugin's rows in the voice table and its hints below it come
// through the page's places (PluginSlot), only while the plugin is on; the announcements' row is always there (no plugin
// of its own). Speech input (who recognizes a dictation, whether it goes into the field first) is shown here and changes
// the same settings as before.
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";
import type { PluginOverview } from "../api/types";

const api = vi.fn();
// A call without options is a read; the test asserts those by their path alone.
vi.mock("../api/client", () => ({
  ApiError: class extends Error {
    constructor(readonly status: number, readonly detail: string) {
      super(detail);
    }
  },
  api: (path: string, init?: object) => (init ? api(path, init) : api(path)),
}));
vi.mock("../i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, formatNumber: (value: number) => String(value) }));
vi.mock("../components/AudioSources.vue", () => ({ default: { template: "<i />" } }));
vi.mock("../components/TtsIcon.vue", () => ({ default: { template: "<i />" } }));
vi.mock("../components/FileRequester.vue", () => ({ default: { template: "<i />" } }));
// A plugin "fake" fills both places of the page: a row that shows the engine it gets and reports through the page's
// `call`, and a hint.
vi.mock("../lib/pluginFrontends", () => ({
  slotParts: (place: string) => ({
    "audio-voice-rows": [{
      plugin: "fake",
      part: {
        props: ["engine", "call"],
        // Loads as soon as it is there, as a real part does: after the page's own loading.
        mounted(this: { call: (work: () => Promise<null>) => Promise<null> }) {
          void this.call(() => Promise.resolve(null));
        },
        methods: {
          refuse(this: { call: (work: () => Promise<never>) => Promise<null> }) {
            return this.call(() => Promise.reject(new Error("refused")));
          },
        },
        template: "<tr class='apart fake-row'><td class='who'>fake {{ engine }}</td><td><button @click='refuse'>x</button></td></tr>",
      },
    }],
    "audio-voice-hints": [{ plugin: "fake", part: { template: "<p class='hint fake-hint'>fake hint</p>" } }],
  })[place] ?? [],
}));

const { default: AudioView } = await import("./AudioView.vue");
const { usePlugins } = await import("../stores/plugins");
const { useSettings } = await import("../stores/settings");

const overview = (fake: boolean): PluginOverview =>
  ({ tools: [{ name: "fake", label: "Fake", enabled: fake }], channels: [], tiers: [] }) as unknown as PluginOverview;
const announced = (own: boolean) => ({ engine: "edge", own, voice: own ? "Conrad" : "Katja", speed: "1.0x", pitch: "1.0", voices: ["Katja", "Conrad"] });
const answers: Record<string, unknown> = {
  "speech/list": { rows: [], service_error: "" },
  "speech/choices": { engines: [{ id: "edge", label: "Edge" }], units: [], languages: [], speeds: ["1.0x", "1.25x"], pitches: ["1.0"], service_error: "" },
  "speech/recognition": { available: true },
  "speech/agents?engine=edge": [{ agent: "aifred", display_name: "AIfred", emoji: "", enabled: true, language: "de", voice: "", voices: [], speed: "", pitch: "" }],
  "speech/announce/edge": announced(false),
};
// RouterLink needs the app's router; the page only places it.
const stubs = { RouterLink: { props: ["to"], template: '<a :href="to"><slot /></a>' } };
const mountPage = () => mount(AudioView, { global: { stubs } });

beforeEach(() => {
  setActivePinia(createPinia());
  api.mockReset();
  api.mockImplementation((path: string) => Promise.resolve(answers[path]));
  useSettings().current = { enable_tts: true, tts_autoplay: false, tts_list_max: 5, dictation_engine: "stt_suite", show_transcription: false } as never;
});

test("a plugin's row and hint: there while it is on, between the agents and the announcements, gone when it is off", async () => {
  const plugins = usePlugins();
  plugins.overview = overview(false);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find("tr.fake-row").exists()).toBe(false);
  expect(wrapper.find(".fake-hint").exists()).toBe(false);

  plugins.overview = overview(true);
  await flushPromises();
  const rows = wrapper.findAll("tbody tr").map((row) => row.classes());
  expect(rows.map((classes) => classes.includes("fake-row") ? "fake" : classes.includes("announce") ? "announce" : "agent")).toEqual(["agent", "fake", "announce"]);
  expect(wrapper.find("tr.fake-row").text()).toContain("fake edge");          // the engine shown
  expect(wrapper.find(".fake-hint").exists()).toBe(true);

  await wrapper.find("tr.fake-row button").trigger("click");                    // a refusal shows as the page's notice
  await flushPromises();
  expect(wrapper.find(".notice").text()).toContain("refused");

  plugins.overview = overview(false);
  await flushPromises();
  expect(wrapper.find("tr.fake-row").exists()).toBe(false);
  expect(wrapper.find(".fake-hint").exists()).toBe(false);
});

test("a plugin's part loading later does not clear a notice the page's own loading set", async () => {
  const { ApiError } = await import("../api/client");
  api.mockImplementation((path: string) =>
    path === "speech/announce/edge" ? Promise.reject(new ApiError(503, "announce refused")) : Promise.resolve(answers[path]));
  usePlugins().overview = overview(true);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find("tr.fake-row").exists()).toBe(true);
  expect(wrapper.find(".notice").text()).toContain("announce refused");
});

test("no hint of a plugin's row when there is no table (no agent rows)", async () => {
  api.mockImplementation((path: string) => Promise.resolve(path === "speech/agents?engine=edge" ? [] : answers[path]));
  usePlugins().overview = overview(true);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find(".fake-hint").exists()).toBe(false);
});

test("the cut of lists in the spoken reply is a speech setting, there while no plugin is on", async () => {
  usePlugins().overview = overview(false);
  const wrapper = mountPage();
  await flushPromises();
  expect((wrapper.find("input.number").element as HTMLInputElement).value).toBe("5");
});

test("speech input: the recognition choice and edit-first are here and change the same settings as before", async () => {
  usePlugins().overview = overview(false);
  const settings = useSettings();
  settings.change = vi.fn();
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.text()).toContain("speech_input_heading");
  expect(wrapper.text()).toContain("dictation_engine_stt_suite");
  expect(wrapper.text()).toContain("dictation_engine_browser_hint");   // visible text, not only a tooltip
  expect(wrapper.text()).toContain("speech_recognition_answers");      // the status row beside them

  await wrapper.findAll("input[type=radio]")[1]!.trigger("change");
  expect(settings.change).toHaveBeenLastCalledWith({ dictation_engine: "browser" });
  const editFirst = wrapper.findAll("input[type=checkbox]").find((box) => box.element.parentElement?.textContent?.includes("dictation_edit_first"));
  await editFirst!.setValue(true);
  expect(settings.change).toHaveBeenLastCalledWith({ show_transcription: true });
});

test("the core page points to no plugin: no text and no link about the puck's settings (core → plugin is forbidden)", async () => {
  usePlugins().overview = overview(false);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.text()).not.toContain("speech_input_puck");
  expect(wrapper.find('a[href="/settings"]').exists()).toBe(false);
});

test("announcements: the row is there with no channel at all, AIfred's voice as the default", async () => {
  usePlugins().overview = overview(false);
  const wrapper = mountPage();
  await flushPromises();
  expect(api).toHaveBeenCalledWith("speech/announce/edge");
  const row = wrapper.find("tr.announce");
  expect(row.exists()).toBe(true);
  const [voice, speed, pitch] = row.findAll("select");
  expect((voice!.element as HTMLSelectElement).value).toBe("");          // the default, shown as such
  expect(voice!.find("option").text()).toBe("speech_announce_default");
  expect(speed!.attributes("disabled")).toBeDefined();                   // speed and pitch belong to a voice of its own
  expect(pitch!.attributes("disabled")).toBeDefined();
  expect(wrapper.text()).toContain("speech_announce_hint");
});

test("announcements: choosing a voice saves it with its speed and pitch, the default option takes it back", async () => {
  usePlugins().overview = overview(false);
  const wrapper = mountPage();
  await flushPromises();
  const voice = wrapper.find("tr.announce select");
  api.mockImplementation((path: string, init?: { body?: string }) => Promise.resolve(init?.body && JSON.parse(init.body).voice ? announced(true) : answers[path]));
  await voice.setValue("Conrad");
  expect(api).toHaveBeenCalledWith("speech/announce/edge", { method: "PUT", body: JSON.stringify({ voice: "Conrad", speed: "1.0x", pitch: "1.0" }) });
  await flushPromises();
  expect((wrapper.findAll("tr.announce select")[1]!.element as HTMLSelectElement).disabled).toBe(false);

  api.mockImplementation((path: string) => Promise.resolve(answers[path]));
  await wrapper.find("tr.announce select").setValue("");
  expect(api).toHaveBeenLastCalledWith("speech/announce/edge", { method: "PUT", body: JSON.stringify({ voice: "", speed: "1.0x", pitch: "1.0" }) });
});

test("announcements: no explanation of a row that is not shown (no agent rows, so no table)", async () => {
  api.mockImplementation((path: string) => Promise.resolve(path === "speech/agents?engine=edge" ? [] : answers[path]));
  usePlugins().overview = overview(false);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find("tr.announce").exists()).toBe(false);
  expect(wrapper.text()).not.toContain("speech_announce_hint");
});

// The page's explanations are text on the page, never only a tooltip (a phone has no mouse-over); a state's explanation
// stands at its entry and only while the state is there.
const entry = (index: number, extra: object) => ({ index, engine: `e${index}`, label: `E${index}`, enabled: true, unavailable: false, reserved: false, warn: false, status: "", unit: "", note: "", ...extra });
const withRows = (rows: object[]) => api.mockImplementation((path: string) => Promise.resolve(path === "speech/list" ? { rows, service_error: "" } : answers[path]));
const HINTS = ["audio_settings_list_max_help", "tts_list_tooltip", "speech_voices_folder_tooltip"];

test("the explanations of the page's settings are visible text, not tooltips", async () => {
  withRows([entry(0, {})]);
  usePlugins().overview = overview(true);
  const wrapper = mountPage();
  await flushPromises();
  for (const key of HINTS) {
    expect(wrapper.text()).toContain(key);
    expect(wrapper.find(`[title*='${key}']`).exists()).toBe(false);
  }
});

test("a reserved engine and an unreachable engine explain themselves at their entry, the others do not", async () => {
  withRows([entry(0, { reserved: true }), entry(1, { warn: true }), entry(2, {})]);
  const wrapper = mountPage();
  await flushPromises();
  const [reserved, unreachable, plain] = wrapper.findAll(".entry");
  expect(reserved!.text()).toContain("tts_entry_reserved_tooltip");
  expect(reserved!.text()).not.toContain("tts_entry_unreachable_warning");
  expect(unreachable!.text()).toContain("tts_entry_unreachable_warning");
  expect(plain!.text()).not.toContain("tts_entry_reserved_tooltip");
  expect(plain!.text()).not.toContain("tts_entry_unreachable_warning");
  expect(wrapper.find("[title='tts_entry_reserved_tooltip'], [title='tts_entry_unreachable_warning']").exists()).toBe(false);
});
