// The chat's Vigilantia badge stands in the chat's toolbar (PluginSlot "chat-toolbar", plugin.ts) and follows the
// plugin's switch: off, it is gone, asks for nothing and holds no stream; on, it loads and listens again.
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";
import type { PluginOverview } from "@core/api/types";

const api = vi.fn();
vi.mock("@core/api/client", () => ({ ApiError: class extends Error {}, api: (path: string) => api(path), apiUrl: (path: string) => `/api/${path}` }));
vi.mock("@core/i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, formatNumber: (value: number) => String(value) }));
vi.mock("@core/components/help/HelpButton.vue", () => ({ default: { template: "<i />" } }));
vi.mock("./VigilantiaEye.vue", () => ({ default: { template: "<i />" } }));

const opened: { url: string; closed: boolean }[] = [];
class FakeEventSource {
  closed = false;
  constructor(readonly url: string) {
    opened.push(this);
  }
  addEventListener(): void {}
  close(): void {
    this.closed = true;
  }
}
vi.stubGlobal("EventSource", FakeEventSource);

const { default: PluginSlot } = await import("@core/components/PluginSlot.vue");
const { usePlugins } = await import("@core/stores/plugins");

const overview = (enabled: boolean): PluginOverview =>
  ({ tools: [{ name: "vigilantia", label: "Vigilantia", enabled }], channels: [], tiers: [] }) as unknown as PluginOverview;
const recent = { armed: true, has_watched_camera: true, window_minutes: 10, recent: 0, events: [], refresh_seconds: 60 };

beforeEach(() => {
  setActivePinia(createPinia());
  opened.length = 0;
  api.mockReset();
  api.mockResolvedValue(recent);
});

test("off: nothing shown, nothing asked, no stream", async () => {
  usePlugins().overview = overview(false);
  const wrapper = mount(PluginSlot, { props: { name: "chat-toolbar" } });
  await flushPromises();
  expect(wrapper.find(".vigilantia").exists()).toBe(false);
  expect(api).not.toHaveBeenCalled();
  expect(opened).toHaveLength(0);
});

test("on: loads, shows itself and listens", async () => {
  usePlugins().overview = overview(true);
  const wrapper = mount(PluginSlot, { props: { name: "chat-toolbar" } });
  await flushPromises();
  expect(api).toHaveBeenCalledWith("vigilantia/casus/recent");
  expect(wrapper.find(".vigilantia").exists()).toBe(true);
  expect(opened.map((source) => source.url)).toEqual(["/api/vigilantia/casus/stream"]);
});

test("switched off live: the stream closes and the badge goes; on again: a new stream", async () => {
  const plugins = usePlugins();
  plugins.overview = overview(true);
  const wrapper = mount(PluginSlot, { props: { name: "chat-toolbar" } });
  await flushPromises();
  plugins.overview = overview(false);
  await flushPromises();
  expect(opened[0]?.closed).toBe(true);
  expect(wrapper.find(".vigilantia").exists()).toBe(false);
  plugins.overview = overview(true);
  await flushPromises();
  expect(opened).toHaveLength(2);
  expect(opened[1]?.closed).toBe(false);
  expect(wrapper.find(".vigilantia").exists()).toBe(true);
});

test("what the count counts is text in the opened list, not a tooltip on the card", async () => {
  usePlugins().overview = overview(true);
  const wrapper = mount(PluginSlot, { props: { name: "chat-toolbar" }, global: { stubs: { RouterLink: { template: "<a><slot /></a>" } } } });
  await flushPromises();
  expect(wrapper.find(".card").attributes("title")).toBeUndefined();
  expect(wrapper.find(".popover").exists()).toBe(false);
  await wrapper.find(".card").trigger("click");
  expect(wrapper.find(".popover .hint").text()).toBe("vigilantia.vision_badge_title");
});
