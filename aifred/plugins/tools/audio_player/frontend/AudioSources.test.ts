// The player's box on the audio page, as the build gathers it from this folder (the place "audio-sections"): it is
// there only while the plugin is on and follows the switch live: off, it is gone and asks for nothing (its endpoints
// answer 409 then); on, it reads the sources; on again after off, it reads them anew.
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";
import type { PluginOverview } from "@core/api/types";

const api = vi.fn();
// A call without options is a read; the test asserts those by their path alone.
vi.mock("@core/api/client", () => ({
  ApiError: class extends Error {},
  api: (path: string, init?: object) => (init ? api(path, init) : api(path)),
  PROGRESS_POLL_MS: 1000,
}));
vi.mock("@core/i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, formatNumber: (value: number) => String(value) }));
vi.mock("@core/components/TtsIcon.vue", () => ({ default: { template: "<i />" } }));
vi.mock("@core/components/FileRequester.vue", () => ({ default: { template: "<i />" } }));

const { default: AudioView } = await import("@core/views/AudioView.vue");
const { usePlugins } = await import("@core/stores/plugins");
const { useSettings } = await import("@core/stores/settings");

const overview = (on: boolean): PluginOverview =>
  ({ tools: [{ name: "audio_player", label: "Player", enabled: on }], channels: [], tiers: [] }) as unknown as PluginOverview;
const library = { sources: [{ label: "Musik", type: "local_folder", target: "/x", is_symlink: true, indexed: 3 }], picker_root: "/mnt", indexing: "", message: "" };
const answers: Record<string, unknown> = {
  "speech/list": { rows: [], service_error: "" },
  "speech/choices": { engines: [{ id: "edge", label: "Edge" }], units: [], languages: [], speeds: [], pitches: [], service_error: "" },
  "speech/recognition": { available: true },
  "speech/agents?engine=edge": [],
  "speech/announce/edge": { engine: "edge", own: false, voice: "Katja", speed: "", pitch: "", voices: [] },
  "audio/sources": library,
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

test("off: no box on the page, the sources are not asked for", async () => {
  usePlugins().overview = overview(false);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find(".sources").exists()).toBe(false);
  expect(api).not.toHaveBeenCalledWith("audio/sources");
});

test("on: the sources are read and shown; the switch off takes the box away, on again brings it back", async () => {
  const plugins = usePlugins();
  plugins.overview = overview(true);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find(".sources").exists()).toBe(true);
  expect(wrapper.find(".sources").text()).toContain("Musik");
  expect(wrapper.find(".sources").text()).toContain("audio_player.audio_sources_title");   // its own texts
  expect(api).toHaveBeenCalledWith("audio/sources");

  plugins.overview = overview(false);
  await flushPromises();
  expect(wrapper.find(".sources").exists()).toBe(false);

  api.mockClear();
  plugins.overview = overview(true);
  await flushPromises();
  expect(wrapper.find(".sources").exists()).toBe(true);
  expect(api).toHaveBeenCalledWith("audio/sources");
});

test("switched off while the sources load: the late answer shows nothing and starts no following", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const plugins = usePlugins();
  plugins.overview = overview(true);
  let send: (value: unknown) => void = () => undefined;
  api.mockImplementation((path: string) =>
    path === "audio/sources" ? new Promise((resolve) => (send = resolve)) : Promise.resolve(answers[path]));
  const wrapper = mountPage();
  await flushPromises();
  plugins.overview = overview(false);
  await flushPromises();
  send({ ...library, indexing: "Musik" });         // a reading that runs would start the following
  await flushPromises();
  vi.advanceTimersByTime(5000);
  await flushPromises();
  vi.useRealTimers();
  expect(wrapper.find(".sources").exists()).toBe(false);
  expect(api.mock.calls.filter(([path]) => path === "audio/sources")).toHaveLength(1);   // nothing asked again
});

test("the sources' root hint is visible text, and a long target is not cut with a tooltip as the only way to read it", async () => {
  usePlugins().overview = overview(true);
  const wrapper = mountPage();
  await flushPromises();
  expect(wrapper.find(".sources p.hint:last-of-type").text()).toBe("audio_player.audio_settings_root_help");
  expect(wrapper.find("[title='audio_player.audio_settings_root_help']").exists()).toBe(false);
  expect(wrapper.find(".target").attributes("title")).toBeUndefined();
});

test("every button of a source says in words what it does, not only in a tooltip (no mouse-over on a phone)", async () => {
  usePlugins().overview = overview(true);
  const wrapper = mountPage();
  await flushPromises();
  const buttons = wrapper.findAll(".sources .entry button");
  expect(buttons.map((button) => button.text())).toEqual([
    "audio_player.audio_source_index", "audio_player.audio_source_index_force_short",
    "audio_player.audio_source_clear_short", "audio_player.audio_source_remove_short",
  ]);
});
