// The "Display" menu lists a size for the list of saved chats (and the interface's size says it scales everything);
// the reset button takes it back with the others.
import { flushPromises, mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { createMemoryHistory, createRouter } from "vue-router";
import { expect, test, vi } from "vitest";

// jsdom has no matchMedia; the device preferences read it at import.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

vi.mock("./i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, loadLanguage: () => Promise.resolve() }));
vi.mock("./api/client", () => ({
  api: () => Promise.resolve({ user: "ki", ui_language: "de", tools: [], channels: [] }),
  checkForUpdate: () => Promise.resolve(),
  UPDATE_CHECK_MS: 60_000,
  ApiError: class extends Error {},
}));
vi.mock("./stores/chat", () => ({ useChat: () => ({ openLatest: () => Promise.resolve(), resync: () => undefined, close: () => undefined }) }));

const { default: App } = await import("./App.vue");
const { sessionListZoom, resetZooms } = await import("./lib/devicePrefs");

async function openedMenu() {
  setActivePinia(createPinia());
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/", component: { template: "<div />" } }] });
  const wrapper = mount(App, {
    global: { plugins: [router], stubs: { PluginGate: true, FileViewer: true, HubNoticeToast: true, ServiceStatusBar: true, UpdateNotice: true } },
  });
  await router.isReady();
  await flushPromises();
  await wrapper.find("button.burger").trigger("click");
  return wrapper;
}

test("the menu has a size for the chat list; the interface's size is named as everything", async () => {
  const wrapper = await openedMenu();
  expect(wrapper.findAll(".size > span").map((label) => label.text())).toEqual(["size_interface", "size_console", "size_session_list"]);
});

test("the chat list's buttons change its size, and the reset takes it back", async () => {
  resetZooms();
  const wrapper = await openedMenu();
  const [smaller, larger] = wrapper.findAll(".size").filter((row) => row.text().includes("size_session_list"))[0]!.findAll("button");
  if (!smaller || !larger) throw new Error("the size's buttons are missing");
  expect(sessionListZoom.value).toBe(90);
  await smaller.trigger("click");
  await smaller.trigger("click");
  expect(sessionListZoom.value).toBe(70);
  // At its smallest the button is greyed: no further step.
  expect(smaller.attributes("disabled")).toBeDefined();
  await larger.trigger("click");
  expect(sessionListZoom.value).toBe(80);
  await wrapper.find("button.reset").trigger("click");
  expect(sessionListZoom.value).toBe(90);
});
