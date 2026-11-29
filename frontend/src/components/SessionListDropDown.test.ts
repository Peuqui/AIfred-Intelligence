// The saved chats above the chat (the phone, a narrow window): a drop-down over the chat that closes like a small window.
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";

// jsdom has no matchMedia; the device preferences read it at import.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

// The first tap unlocks the speech output (lib/speech.ts): jsdom's play() gives no promise.
HTMLMediaElement.prototype.play = () => Promise.resolve();

vi.mock("../i18n", () => ({ t: (key: string) => key, tCount: (key: string, count: number) => `${key} ${count}` }));
vi.mock("../api/client", () => ({ api: () => Promise.resolve([]), ApiError: class extends Error {} }));

const { default: SessionList } = await import("./SessionList.vue");
const { useSessions } = await import("../stores/sessions");

const row = (session_id: string) => ({ session_id, title: session_id, last_message_display: "", message_count: 3, read_until: "", unread: 0 });

beforeEach(() => {
  setActivePinia(createPinia()); // no settings: the column is not possible, the list is the drop-down
  useSessions().list = [row("a"), row("b")] as never;
});

async function opened() {
  const wrapper = mount(SessionList, { props: { current: "a" }, attachTo: document.body });
  await wrapper.find("button.toggle").trigger("click");
  expect(wrapper.find(".panel").exists()).toBe(true);
  return wrapper;
}

test("a tap into the drop-down keeps it open, a tap beside it closes it", async () => {
  const wrapper = await opened();
  wrapper.find("ul").element.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  await wrapper.vm.$nextTick();
  expect(wrapper.find(".panel").exists()).toBe(true);
  document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
  await wrapper.vm.$nextTick();
  expect(wrapper.find(".panel").exists()).toBe(false);
  wrapper.unmount();
});

test("Escape, a chosen chat and a new chat close it", async () => {
  for (const close of [
    (wrapper: Awaited<ReturnType<typeof opened>>) => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })) && wrapper,
    (wrapper: Awaited<ReturnType<typeof opened>>) => wrapper.find("button.entry").trigger("click"),
    (wrapper: Awaited<ReturnType<typeof opened>>) => wrapper.find("button.new").trigger("click"),
  ]) {
    const wrapper = await opened();
    await close(wrapper);
    await wrapper.vm.$nextTick();
    expect(wrapper.find(".panel").exists()).toBe(false);
    wrapper.unmount();
  }
});

test("the drop-down reaches down to the window's lower edge, measured in its own pixels (the interface's zoom out)", async () => {
  const getRect = HTMLElement.prototype.getBoundingClientRect;
  const offset = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "offsetHeight")!;
  // A zoom of 1.2: on screen it begins at 150 and shows 300 high; its own height is 250.
  HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
    return (this.classList.contains("panel") ? { top: 150, height: 300 } : { top: 0, height: 0 }) as DOMRect;
  };
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", { configurable: true, get: () => 250 });
  try {
    const wrapper = await opened();
    await wrapper.vm.$nextTick();
    const room = (window.innerHeight - 150) / 1.2;
    expect(wrapper.find(".panel").attributes("style")).toBe(`--panel-room: ${room}px;`);
    wrapper.unmount();
  } finally {
    HTMLElement.prototype.getBoundingClientRect = getRect;
    Object.defineProperty(HTMLElement.prototype, "offsetHeight", offset);
  }
});
