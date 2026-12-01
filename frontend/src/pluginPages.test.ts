// A plugin's page comes from its folder (lib/pluginFrontends.ts): a route that names the plugin, an entry in the menu
// after the core entry it names, both there only while the plugin is on; the core names no plugin.
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { expect, test, vi } from "vitest";
import type { PluginOverview } from "./api/types";

window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

vi.mock("./i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, loadLanguage: () => Promise.resolve() }));
vi.mock("./api/client", () => ({
  api: () => Promise.resolve({ user: "ki", ui_language: "de", tools: [], channels: [] }),
  apiUrl: (path: string) => path,
  checkForUpdate: () => Promise.resolve(),
  UPDATE_CHECK_MS: 60_000,
  ApiError: class extends Error {},
}));
vi.mock("./stores/chat", () => ({ useChat: () => ({ openLatest: () => Promise.resolve(), resync: () => undefined, close: () => undefined }) }));
vi.mock("./lib/pluginFrontends", () => ({
  pluginPages: [
    { plugin: "fake", part: { path: "/fake", component: { template: "<main class='fake-page'>fake</main>" }, menu: { icon: { template: "<i />" }, label: "fake.nav", after: "/documents" } } },
    { plugin: "other", part: { path: "/other", component: { template: "<main />" }, menu: { icon: { template: "<i />" }, label: "other.nav" } } },
  ],
  slotParts: () => [],
  pluginFilmFolders: [],
}));

const { menuEntries } = await import("./lib/menuEntries");
const { router } = await import("./router");
const { default: App } = await import("./App.vue");
const { usePlugins } = await import("./stores/plugins");

const overview = (enabled: boolean): PluginOverview =>
  ({ tools: [{ name: "fake", label: "Fake", enabled }], channels: [], tiers: [] }) as unknown as PluginOverview;

test("the page's route names its plugin, its menu entry follows the core entry it names, one without comes last", () => {
  expect(router.resolve("/fake").meta.plugin).toBe("fake");
  const paths = menuEntries.map((entry) => entry.to);
  expect(paths[paths.indexOf("/documents") + 1]).toBe("/fake");
  expect(paths.at(-1)).toBe("/other");
  expect(menuEntries.find((entry) => entry.to === "/fake")?.label).toBe("fake.nav");
});

test("in the menu and on its address only while the plugin is on", async () => {
  setActivePinia(createPinia());
  await router.push("/fake");
  const wrapper = mount(App, { global: { plugins: [router], stubs: { FileViewer: true, HubNoticeToast: true, ServiceStatusBar: true, UpdateNotice: true } } });
  await router.isReady();
  await flushPromises();
  const plugins = usePlugins();
  plugins.overview = overview(false);
  await flushPromises();
  await wrapper.find("button.burger").trigger("click");
  expect(wrapper.find('nav.menu a[href="#/fake"]').exists()).toBe(false);
  expect(wrapper.find(".fake-page").exists()).toBe(false);
  expect(wrapper.text()).toContain("plugin_off_hint");

  plugins.overview = overview(true);
  await flushPromises();
  expect(wrapper.find('nav.menu a[href="#/fake"]').exists()).toBe(true);
  expect(wrapper.find(".fake-page").exists()).toBe(true);
});
