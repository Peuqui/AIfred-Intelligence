// The list of saved chats has a text size of its own, kept per device like the others (localStorage of this browser).
import { nextTick } from "vue";
import { beforeEach, expect, test, vi } from "vitest";

// jsdom has no matchMedia; the device preferences read it at import.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

beforeEach(() => {
  localStorage.clear();
  vi.resetModules();
});

test("the size of the chat list is read from this device and written back when it changes", async () => {
  localStorage.setItem("aifred-session-list-zoom", "80");
  const prefs = await import("./devicePrefs");
  expect(prefs.sessionListZoom.value).toBe(80);
  prefs.zoomBy("sessionList", 2);
  await nextTick();
  expect(localStorage.getItem("aifred-session-list-zoom")).toBe("100");
});

test("without a kept size the chat list has the default, and the other sizes do not move with it", async () => {
  const prefs = await import("./devicePrefs");
  prefs.zoomBy("sessionList", -1);
  expect([prefs.sessionListZoom.value, prefs.uiZoom.value, prefs.consoleZoom.value, prefs.chatZoom.value]).toEqual([90, 100, 100, 100]);
});

test("the reset of all sizes includes the chat list", async () => {
  const prefs = await import("./devicePrefs");
  prefs.zoomBy("sessionList", 3);
  prefs.resetZooms();
  expect(prefs.sessionListZoom.value).toBe(prefs.ZOOM.default);
});
