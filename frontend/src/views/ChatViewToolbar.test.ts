// The plugins' controls in the chat's toolbar (PluginSlot "chat-toolbar"): together in one box at the right end of the
// row below the agents, there while the plugin is on and gone while it is off.
import { flushPromises, shallowMount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";
import type { PluginOverview } from "../api/types";
import source from "./ChatView.vue?raw";

// jsdom has no matchMedia; the device preferences read it at import.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

vi.mock("../i18n", () => ({ t: (key: string) => key, tCount: (key: string, count: number) => `${key} ${count}` }));
vi.mock("../api/client", () => ({ ApiError: class extends Error {}, api: (path: string) => Promise.resolve(path === "agents/colors" ? {} : []) }));
vi.mock("../api/events", () => ({ RESOURCES: [], followSession: () => ({ close() {} }) }));
vi.mock("../lib/pluginFrontends", () => ({
  slotParts: (place: string) => (place === "chat-toolbar" ? [{ plugin: "demo", part: { name: "DemoTool", template: "<span class='demo-tool'>D</span>" } }] : []),
}));
vi.stubGlobal("ResizeObserver", class { observe(): void {} disconnect(): void {} });

const { default: ChatView } = await import("./ChatView.vue");
const { usePlugins } = await import("../stores/plugins");

const overview = (enabled: boolean): PluginOverview =>
  ({ tools: [{ name: "demo", label: "Demo", enabled }], channels: [], tiers: [], film_folders: [] }) as unknown as PluginOverview;

beforeEach(() => setActivePinia(createPinia()));

async function toolbar(enabled: boolean) {
  usePlugins().overview = overview(enabled);
  const wrapper = shallowMount(ChatView, { global: { stubs: { PluginSlot: false, DemoTool: false } } });
  await flushPromises();
  return wrapper.find(".how");
}

test("on: the plugin's control stands in the box at the end of the row", async () => {
  const row = await toolbar(true);
  const box = row.element.lastElementChild;
  expect(box?.classList.contains("plugin-tools")).toBe(true);
  expect(box?.querySelector(".demo-tool")?.textContent).toBe("D");
});

test("off: the box holds nothing", async () => {
  const row = await toolbar(false);
  expect(row.find(".plugin-tools").element.children).toHaveLength(0);
  expect(row.find(".demo-tool").exists()).toBe(false);
});

test("the box goes to the right end of the row and takes no room while empty", () => {
  expect(source).toMatch(/\.how \.plugin-tools \{[^}]*margin-left: auto;[^}]*display: flex;/);
  expect(source).toMatch(/\.how \.plugin-tools:empty \{ display: none; \}/);
});
