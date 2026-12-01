// A page that cannot start because the server cannot read its settings says why on the page: the server's own
// message (in the language of the page), not an empty page and an error only the console shows.
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";
import { expect, test, vi } from "vitest";

window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

const MESSAGE = "/data/settings.json lässt sich nicht lesen (Expecting value). Die Datei bitte prüfen oder ersetzen.";

vi.mock("./i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, loadLanguage: () => Promise.resolve() }));
vi.mock("./api/client", () => {
  class ApiError extends Error {
    constructor(readonly status: number, readonly detail: string) {
      super(`${status}: ${detail}`);
    }
  }
  return {
    api: () => Promise.reject(new ApiError(500, MESSAGE)),
    checkForUpdate: () => Promise.resolve(),
    UPDATE_CHECK_MS: 60_000,
    ApiError,
  };
});
vi.mock("./stores/chat", () => ({ useChat: () => ({ openLatest: () => Promise.resolve(), resync: () => undefined, close: () => undefined }) }));

const { default: App } = await import("./App.vue");

test("the server's message about a settings file it cannot read stands on the page", async () => {
  setActivePinia(createPinia());
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/", component: { template: "<div />" } }] });
  const wrapper = mount(App, {
    global: { plugins: [router], stubs: { PluginGate: true, FileViewer: true, HubNoticeToast: true, ServiceStatusBar: true, UpdateNotice: true } },
  });
  await router.isReady();
  await flushPromises();
  expect(wrapper.find(".start-error").text()).toBe(MESSAGE);
});
