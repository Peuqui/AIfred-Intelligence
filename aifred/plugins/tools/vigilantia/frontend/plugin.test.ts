// Vigilantia's page comes from its folder (plugin.ts): one address per tab under #/vigilantia, the menu's entry after
// the documents. Off, the interface shows nothing of it, neither entry nor page, only what it keeps about people to
// delete (data protection); on, the entry and the page are back.
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { expect, test, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import type { PluginOverview } from "@core/api/types";

// jsdom has no matchMedia; the device preferences read it at import.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

let vigilantiaOn = true;
const overview = (): PluginOverview =>
  ({ tools: [{ name: "vigilantia", label: "Vigilantia", enabled: vigilantiaOn }], channels: [], tiers: [], film_folders: [] }) as unknown as PluginOverview;
const answers = (path: string): unknown =>
  path === "plugins" ? overview()
    : path === "vigilantia/stored" ? { events: 2, persons: [] }
      : { user: "ki", ui_language: "de" };
vi.mock("@core/i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, formatNumber: (value: number) => String(value), loadLanguage: () => Promise.resolve() }));
vi.mock("@core/api/client", () => ({
  api: (path: string) => Promise.resolve(answers(path)),
  apiUrl: (path: string) => `/api/${path}`,
  checkForUpdate: () => Promise.resolve(),
  UPDATE_CHECK_MS: 60_000,
  ApiError: class extends Error {},
}));
vi.mock("@core/stores/chat", () => ({ useChat: () => ({ openLatest: () => Promise.resolve(), resync: () => undefined, close: () => undefined }) }));

const { default: App } = await import("@core/App.vue");
const { router } = await import("@core/router");
const { menuEntries } = await import("@core/lib/menuEntries");

test("every tab of the page and the menu's link to it name the plugin; the page's address opens the live tab", async () => {
  for (const path of ["/vigilantia", "/vigilantia/live", "/vigilantia/events", "/vigilantia/persons", "/vigilantia/settings"]) {
    expect(router.resolve(path).meta.plugin, path).toBe("vigilantia");
  }
  await router.push("/vigilantia");
  expect(router.currentRoute.value.path).toBe("/vigilantia/live");
});

test("the menu's entry follows the documents'", () => {
  const paths = menuEntries.map((entry) => entry.to);
  expect(paths[paths.indexOf("/documents") + 1]).toBe("/vigilantia");
});

async function shownAt(path: string) {
  setActivePinia(createPinia());
  const local = createRouter({ history: createMemoryHistory(), routes: router.options.routes });
  await local.push(path);
  const wrapper = mount(App, {
    global: {
      plugins: [local],
      stubs: { FileViewer: true, HubNoticeToast: true, ServiceStatusBar: true, UpdateNotice: true, VisionView: { template: "<p class='camera-page' />" } },
    },
  });
  await local.isReady();
  await flushPromises();
  await wrapper.find("button.burger").trigger("click");
  return wrapper;
}

test("off: no menu entry and no page, only the hint and the stored data to delete", async () => {
  vigilantiaOn = false;
  const wrapper = await shownAt("/vigilantia/live");
  const links = wrapper.findAll("nav.menu a").map((link) => link.text());
  expect(links).toContain("nav_agents");
  expect(links).not.toContain("vigilantia.nav_vision");
  expect(wrapper.find(".camera-page").exists()).toBe(false);
  expect(wrapper.find(".plugin-off").text()).toContain("Vigilantia: plugin_off_hint");
  expect(wrapper.find(".plugin-off .stored").text()).toContain("vigilantia.vision_stored_title");
});

test("on: the menu entry and the page, headed by its entry on a tab's address, no hint", async () => {
  vigilantiaOn = true;
  const wrapper = await shownAt("/vigilantia/live");
  expect(wrapper.find("h2.page-title").text()).toBe("vigilantia.nav_vision");
  expect(wrapper.findAll("nav.menu a").map((link) => link.text())).toContain("vigilantia.nav_vision");
  expect(wrapper.find(".camera-page").exists()).toBe(true);
  expect(wrapper.find(".plugin-off").exists()).toBe(false);
});
