// The audio page, the one place for everything spoken. The narrator's row follows the narrator plugin's switch live:
// off, no row and no request for its voice; the announcements' row follows the Echo channel's. Speech input (who
// recognizes a dictation, whether it goes into the field first) is shown here and changes the same settings as before.
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";
import type { PluginOverview } from "../api/types";

const api = vi.fn();
// A call without options is a read; the test asserts those by their path alone.
vi.mock("../api/client", () => ({ ApiError: class extends Error {}, api: (path: string, init?: object) => (init ? api(path, init) : api(path)) }));
vi.mock("../i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, formatNumber: (value: number) => String(value) }));
vi.mock("../components/AudioSources.vue", () => ({ default: { template: "<i />" } }));
vi.mock("../components/TtsIcon.vue", () => ({ default: { template: "<i />" } }));
vi.mock("../components/FileRequester.vue", () => ({ default: { template: "<i />" } }));

const { default: AudioView } = await import("./AudioView.vue");
const { usePlugins } = await import("../stores/plugins");
const { useSettings } = await import("../stores/settings");

const overview = (narrator: boolean, echo = false): PluginOverview =>
  ({ tools: [{ name: "narrator", label: "Narrator", enabled: narrator }], channels: [{ name: "freeecho2", monitor: echo }], tiers: [] }) as unknown as PluginOverview;
const announced = (own: boolean) => ({ engine: "edge", own, voice: own ? "Conrad" : "Katja", speed: "1.0x", pitch: "1.0", voices: ["Katja", "Conrad"] });
const answers: Record<string, unknown> = {
  "speech/list": { rows: [], service_error: "" },
  "speech/choices": { engines: [{ id: "edge", label: "Edge" }], units: [], languages: [], speeds: ["1.0x", "1.25x"], pitches: ["1.0"], service_error: "" },
  "speech/recognition": { available: true },
  "speech/agents?engine=edge": [{ agent: "aifred", display_name: "AIfred", emoji: "", enabled: true, language: "de", voice: "", voices: [], speed: "", pitch: "" }],
  "speech/narrator/edge": { engine: "edge", voice: "Katja", voices: ["Katja"] },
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

test("narrator off: no row, its voice is not asked for; on: the row appears, off again: it is gone", async () => {
  const plugins = usePlugins();
  plugins.overview = overview(false);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find("tr.narrator").exists()).toBe(false);
  expect(api).not.toHaveBeenCalledWith("speech/narrator/edge");

  plugins.overview = overview(true);
  await flushPromises();
  expect(wrapper.find("tr.narrator").exists()).toBe(true);
  expect(api).toHaveBeenCalledWith("speech/narrator/edge");

  plugins.overview = overview(false);
  await flushPromises();
  expect(wrapper.find("tr.narrator").exists()).toBe(false);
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

test("a visible pointer sends to the plugin settings for the puck's wake words and voice routes", async () => {
  usePlugins().overview = overview(false);
  const wrapper = mountPage();
  await flushPromises();
  const pointer = wrapper.find("p.puck");
  expect(pointer.text()).toContain("speech_input_puck_pointer");
  expect(pointer.text()).toContain("speech_input_puck_where");
  expect(pointer.find("a").attributes("href")).toBe("/settings");   // the plugin list is on the settings page; there is no deeper target
});

test("announcements: no row and no request while the Echo channel is off; on: the row with AIfred's voice as the default", async () => {
  const plugins = usePlugins();
  plugins.overview = overview(false, false);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find("tr.announce").exists()).toBe(false);
  expect(api).not.toHaveBeenCalledWith("speech/announce/edge");

  plugins.overview = overview(false, true);
  await flushPromises();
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
  usePlugins().overview = overview(false, true);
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
  usePlugins().overview = overview(false, true);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find("tr.announce").exists()).toBe(false);
  expect(wrapper.text()).not.toContain("speech_announce_hint");
});

// The page's explanations are text on the page, never only a tooltip (a phone has no mouse-over); a state's explanation
// stands at its entry and only while the state is there.
const entry = (index: number, extra: object) => ({ index, engine: `e${index}`, label: `E${index}`, enabled: true, unavailable: false, reserved: false, warn: false, status: "", unit: "", note: "", ...extra });
const withRows = (rows: object[]) => api.mockImplementation((path: string) => Promise.resolve(path === "speech/list" ? { rows, service_error: "" } : answers[path]));
const HINTS = ["audio_settings_list_max_help", "tts_list_tooltip", "speech_voices_folder_tooltip", "narrator_settings_subtitle"];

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
