// A place on a core page shows the part of each plugin that fills it, only while that plugin is on, and follows the
// switch live; the place's attributes reach the part.
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";
import type { PluginOverview } from "../api/types";

vi.mock("../api/client", () => ({ ApiError: class extends Error {}, api: vi.fn() }));
vi.mock("../lib/pluginFrontends", () => ({
  slotParts: (place: string) =>
    place === "audio-voice-rows"
      ? [
          { plugin: "a", part: { props: ["engine"], template: "<p class='a'>a {{ engine }}</p>" } },
          { plugin: "b", part: { props: ["engine"], template: "<p class='b'>b {{ engine }}</p>" } },
        ]
      : [],
}));

const { default: PluginSlot } = await import("./PluginSlot.vue");
const { usePlugins } = await import("../stores/plugins");

const overview = (a: boolean, b: boolean): PluginOverview =>
  ({ tools: [{ name: "a", label: "A", enabled: a }, { name: "b", label: "B", enabled: b }], channels: [], tiers: [] }) as unknown as PluginOverview;

beforeEach(() => setActivePinia(createPinia()));

test("only the parts of plugins that are on, with the place's attributes, following the switch", async () => {
  const plugins = usePlugins();
  plugins.overview = overview(true, false);
  const wrapper = mount(PluginSlot, { props: { name: "audio-voice-rows" }, attrs: { engine: "edge" } });
  expect(wrapper.find(".a").text()).toBe("a edge");
  expect(wrapper.find(".b").exists()).toBe(false);

  plugins.overview = overview(false, true);
  await flushPromises();
  expect(wrapper.find(".a").exists()).toBe(false);
  expect(wrapper.find(".b").text()).toBe("b edge");
});

test("a place no plugin fills, or before the switches are known, shows nothing", () => {
  expect(mount(PluginSlot, { props: { name: "audio-voice-rows" } }).find("p").exists()).toBe(false);
  usePlugins().overview = overview(true, true);
  expect(mount(PluginSlot, { props: { name: "audio-voice-hints" } }).text()).toBe("");
});
