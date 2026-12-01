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
  "speech/choices": { engines: [{ id: "edge", label: "Edge" }, { id: "xtts", label: "XTTS" }], units: [], languages: [], speeds: [], pitches: [], service_error: "" },
  "speech/recognition": { available: true },
  "speech/agents?engine=edge": [{ agent: "aifred", display_name: "AIfred", emoji: "", enabled: true, language: "de", voice: "", voices: [], speed: "", pitch: "" }],
  "speech/agents?engine=xtts": [],
  "speech/narrator/edge": { engine: "edge", voice: "Katja", voices: ["Katja", "Conrad"] },
  "speech/narrator/xtts": { engine: "xtts", voice: "Anton", voices: ["Anton", "Bettina"] },
  "speech/announce/edge": { engine: "edge", own: false, voice: "Katja", speed: "", pitch: "", voices: [] },
  "speech/announce/xtts": { engine: "xtts", own: false, voice: "Anton", speed: "", pitch: "", voices: [] },
};
// The agents of both engines: the table (and the row in it) stays while the engine changes.
answers["speech/agents?engine=xtts"] = answers["speech/agents?engine=edge"];

// An answer the test sends when it wants to, to make it come late.
function held(): { promise: Promise<unknown>; send: (value: unknown) => void } {
  let send: (value: unknown) => void = () => undefined;
  const promise = new Promise<unknown>((resolve) => {
    send = resolve;
  });
  return { promise, send };
}
const shownVoice = (wrapper: ReturnType<typeof mount>): string | undefined =>
  (row(wrapper)?.find("select").element as HTMLSelectElement | undefined)?.value;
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

test("another engine: the row loads that engine's voice; the late answer for the engine before does not count", async () => {
  usePlugins().overview = overview(true);
  const late = held();
  api.mockImplementation((path: string) => (path === "speech/narrator/edge" ? late.promise : Promise.resolve(answers[path])));
  const wrapper = mount(AudioView);
  await flushPromises();
  await wrapper.find(".voices .head select").setValue("xtts");
  await flushPromises();
  expect(api).toHaveBeenCalledWith("speech/narrator/xtts");
  expect(shownVoice(wrapper)).toBe("Anton");

  late.send(answers["speech/narrator/edge"]);
  await flushPromises();
  expect(shownVoice(wrapper)).toBe("Anton");
});

test("switched off while its voice loads: the late answer does not show when the row comes back", async () => {
  const plugins = usePlugins();
  plugins.overview = overview(true);
  const first = held();
  const second = held();
  let asked = 0;
  api.mockImplementation((path: string) =>
    path === "speech/narrator/edge" ? [first, second][asked++]!.promise : Promise.resolve(answers[path]));
  const wrapper = mount(AudioView);
  await flushPromises();
  plugins.overview = overview(false);
  await flushPromises();
  first.send({ engine: "edge", voice: "Conrad", voices: ["Katja", "Conrad"] });
  await flushPromises();

  plugins.overview = overview(true);
  await flushPromises();
  expect(row(wrapper)).toBeUndefined();                                     // nothing old while the new one loads
  second.send(answers["speech/narrator/edge"]);
  await flushPromises();
  expect(shownVoice(wrapper)).toBe("Katja");
});

test("a voice saved for the engine before does not show once another engine is shown", async () => {
  usePlugins().overview = overview(true);
  const wrapper = mount(AudioView);
  await flushPromises();
  const saving = held();
  api.mockImplementation((path: string, init?: object) => (init ? saving.promise : Promise.resolve(answers[path])));
  await row(wrapper)!.find("select").setValue("Conrad");
  await wrapper.find(".voices .head select").setValue("xtts");
  await flushPromises();
  saving.send({ engine: "edge", voice: "Conrad", voices: ["Katja", "Conrad"] });
  await flushPromises();
  expect(shownVoice(wrapper)).toBe("Anton");
});
