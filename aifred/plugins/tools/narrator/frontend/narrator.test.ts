// The narrator's parts on the audio page, as the build gathers them from this folder: its row in the voice table and
// the hint below it follow the plugin's switch live; off, its voice is not asked for (its endpoints answer 409 then).
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";
import type { PluginOverview } from "@core/api/types";

const api = vi.fn();
// A call without options is a read; the test asserts those by their path alone.
vi.mock("@core/api/client", () => ({ ApiError: class extends Error {}, api: (path: string, init?: object) => (init ? api(path, init) : api(path)) }));
vi.mock("@core/i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, formatNumber: (value: number) => String(value) }));
vi.mock("@core/components/AudioSources.vue", () => ({ default: { template: "<i />" } }));
vi.mock("@core/components/TtsIcon.vue", () => ({ default: { template: "<i />" } }));
vi.mock("@core/components/FileRequester.vue", () => ({ default: { template: "<i />" } }));

const { default: AudioView } = await import("@core/views/AudioView.vue");
const { usePlugins } = await import("@core/stores/plugins");
const { useSettings } = await import("@core/stores/settings");

const overview = (narrator: boolean): PluginOverview =>
  ({ tools: [{ name: "narrator", label: "Narrator", enabled: narrator }], channels: [], tiers: [] }) as unknown as PluginOverview;
const answers: Record<string, unknown> = {
  "speech/list": { rows: [], service_error: "" },
  "speech/choices": { engines: [{ id: "edge", label: "Edge" }], units: [], languages: [], speeds: [], pitches: [], service_error: "" },
  "speech/recognition": { available: true },
  "speech/agents?engine=edge": [{ agent: "aifred", display_name: "AIfred", emoji: "", enabled: true, language: "de", voice: "", voices: [], speed: "", pitch: "" }],
  "speech/narrator/edge": { engine: "edge", voice: "Katja", voices: ["Katja", "Conrad"] },
  "speech/announce/edge": { engine: "edge", own: false, voice: "Katja", speed: "", pitch: "", voices: [] },
};
const row = (wrapper: ReturnType<typeof mount>) => wrapper.findAll("tbody tr").find((tr) => tr.text().includes("narrator.voice_row"));

beforeEach(() => {
  setActivePinia(createPinia());
  api.mockReset();
  api.mockImplementation((path: string) => Promise.resolve(answers[path]));
  useSettings().current = { enable_tts: true, tts_autoplay: false, tts_list_max: 5, dictation_engine: "stt_suite", show_transcription: false } as never;
});

test("off: no row, no hint, its voice is not asked for; on: row and hint; off again: both gone", async () => {
  const plugins = usePlugins();
  plugins.overview = overview(false);
  const wrapper = mount(AudioView);
  await flushPromises();
  expect(row(wrapper)).toBeUndefined();
  expect(wrapper.text()).not.toContain("narrator.voice_hint");
  expect(api).not.toHaveBeenCalledWith("speech/narrator/edge");

  plugins.overview = overview(true);
  await flushPromises();
  expect(api).toHaveBeenCalledWith("speech/narrator/edge");
  expect(row(wrapper)?.classes()).toContain("apart");                       // set off by the page's thicker line
  expect((row(wrapper)!.find("select").element as HTMLSelectElement).value).toBe("Katja");
  expect(wrapper.text()).toContain("narrator.voice_row: narrator.voice_hint");

  plugins.overview = overview(false);
  await flushPromises();
  expect(row(wrapper)).toBeUndefined();
  expect(wrapper.text()).not.toContain("narrator.voice_hint");
});

test("choosing a voice saves it for the engine shown", async () => {
  usePlugins().overview = overview(true);
  const wrapper = mount(AudioView);
  await flushPromises();
  api.mockImplementation((path: string, init?: object) =>
    Promise.resolve(init ? { engine: "edge", voice: "Conrad", voices: ["Katja", "Conrad"] } : answers[path]));
  await row(wrapper)!.find("select").setValue("Conrad");
  expect(api).toHaveBeenCalledWith("speech/narrator/edge", { method: "PUT", body: JSON.stringify({ voice: "Conrad" }) });
  await flushPromises();
  expect((row(wrapper)!.find("select").element as HTMLSelectElement).value).toBe("Conrad");
});
