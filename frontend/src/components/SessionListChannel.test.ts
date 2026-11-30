// The list of chats shows a long title over two lines, a channel's session with the channel's emoji (named for
// screen readers) in front, and the title without the channel name the emoji already says.
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { expect, test, vi } from "vitest";
import source from "./SessionList.vue?raw";

// jsdom has no matchMedia; the device preferences read it at import.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

vi.mock("../i18n", () => ({ t: (key: string) => key, tCount: (key: string, count: number) => `${key} ${count}` }));
vi.mock("../api/client", () => ({ api: () => Promise.resolve([]), ApiError: class extends Error {} }));

const { default: SessionList } = await import("./SessionList.vue");
const { useSessions } = await import("../stores/sessions");
const { sessionsColumn } = await import("../lib/devicePrefs");

const row = (session_id: string, title: string | null, channel = "", channel_label = "", channel_emoji = "") =>
  ({ session_id, title, channel, channel_label, channel_emoji, last_message_display: "", message_count: 3, read_until: "", unread: 0 });

function mounted(rows: ReturnType<typeof row>[]) {
  setActivePinia(createPinia());
  sessionsColumn.value = true;
  useSessions().list = rows as never;
  return mount(SessionList, { props: { current: null } });
}

async function opened(rows: ReturnType<typeof row>[]) {
  const wrapper = mounted(rows);
  await wrapper.find("button.toggle").trigger("click");
  return wrapper;
}

test("a channel's session shows its emoji, named for screen readers, and the title without the channel's name", async () => {
  const wrapper = await opened([row("a", "FreeEcho.2 Buero-Puck-2 · Agent-Orc", "freeecho2", "FreeEcho.2", "🎤")]);
  const icon = wrapper.find(".channel");
  expect(icon.text()).toBe("🎤");
  expect(icon.attributes("aria-label")).toBe("FreeEcho.2");
  expect(wrapper.find(".name").text()).toBe("Buero-Puck-2 · Agent-Orc");
});

test("the whole stored title is the entry's tooltip", async () => {
  const wrapper = await opened([row("a", "FreeEcho.2 Buero-Puck-2 · Agent-Orc", "freeecho2", "FreeEcho.2", "🎤")]);
  expect(wrapper.find("button.entry").attributes("title")).toBe("FreeEcho.2 Buero-Puck-2 · Agent-Orc");
});

test("a title that does not begin with the channel's name stays whole", async () => {
  const wrapper = await opened([row("a", "Wochenplan besprechen", "telegram", "Telegram", "✈️")]);
  expect(wrapper.find(".channel").text()).toBe("✈️");
  expect(wrapper.find(".name").text()).toBe("Wochenplan besprechen");
});

test("a session of the browser has no emoji and keeps its title", async () => {
  const wrapper = await opened([row("a", "Mein Chat")]);
  expect(wrapper.find(".channel").exists()).toBe(false);
  expect(wrapper.find(".name").text()).toBe("Mein Chat");
});

test("the title breaks over two lines before it ends in an ellipsis", async () => {
  const wrapper = await opened([row("a", "Ein sehr langer Titel")]);
  expect(wrapper.find(".name").classes()).toContain("clamped");
});

test("a session without a title shows the placeholder and has no tooltip", async () => {
  const wrapper = await opened([row("a", null)]);
  expect(wrapper.find(".name").text()).toBe("untitled_chat");
  expect(wrapper.find("button.entry").attributes("title")).toBeUndefined();
});

test("the list takes the size of this device for its entries only, the box keeps its width", async () => {
  const { sessionListZoom } = await import("../lib/devicePrefs");
  sessionListZoom.value = 80;
  const wrapper = await opened([row("a", "Chat")]);
  expect(wrapper.find("ul").element.style.getPropertyValue("--session-list-zoom")).toBe("0.8");
  expect(wrapper.find("nav").attributes("style") ?? "").not.toContain("zoom");
  sessionListZoom.value = 100;
});

test("the entries scale by the list's size less the interface's, the panel itself is never zoomed", () => {
  expect(source).toMatch(/^li \{[^}]*zoom: calc\(var\(--session-list-zoom\) \/ var\(--ui-zoom\)\)/m);
  expect(source).not.toMatch(/^\.sessions[^{]*\{[^}]*zoom:/m);
});
