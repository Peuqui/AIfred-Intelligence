// Preferences of this device, kept in its browser (another screen may want them otherwise): whether Enter sends,
// whether a question sticks at the top, where the saved chats stand, and four sizes — the chat's text, the interface (controls and labels), the console and the list of saved chats. A browser that keeps nothing
// (private window, blocked storage) gets the default.
import { type Ref, ref, watch } from "vue";
import { SPLIT } from "./splitter";

function stored<T>(key: string, fallback: T, valid: (value: unknown) => value is T): Ref<T> {
  let initial = fallback;
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(key) ?? "null");
    if (valid(saved)) initial = saved;
  } catch {
    // nothing kept on this device: the default
  }
  const value = ref(initial) as Ref<T>;
  watch(value, (next) => {
    try {
      localStorage.setItem(key, JSON.stringify(next));
    } catch {
      // the browser keeps nothing: it holds for this page only
    }
  });
  return value;
}

const isBoolean = (value: unknown): value is boolean => typeof value === "boolean";

// A size in percent, in steps between the bounds (as the Reflex page had it for the chat: 80 to 200, by 10).
export const ZOOM = { min: 80, max: 200, step: 10, default: 100 } as const;
// The list of saved chats reads well a step smaller and may go two steps further down: its titles are long, and
// smaller text shows more of them in the same width (Peuqui 30.11.2026).
export const SESSION_LIST_ZOOM = { ...ZOOM, min: 70, default: 90 } as const;
type ZoomBounds = { min: number; max: number; step: number; default: number };
const isZoomWithin = (bounds: ZoomBounds) => (value: unknown): value is number =>
  typeof value === "number" && value >= bounds.min && value <= bounds.max;
const isZoom = isZoomWithin(ZOOM);

export const enterSends = stored("aifred-enter-sends", true, isBoolean);
// A narrow screen as the interface's CSS counts it (@media (max-width: 760px)): some defaults differ on a phone.
const NARROW_SCREEN = window.matchMedia("(max-width: 760px)").matches;
// A finger rather than a mouse is the main pointer (phones, tablets): there, giving the input field the focus by
// itself would raise the on-screen keyboard.
export const TOUCH_FIRST = window.matchMedia("(pointer: coarse)");
// The question of a turn sticks at the top of the chat while its answer scrolls; on a phone it took too much of the
// screen, so there it starts off (Peuqui 09.11.2026).
export const pinQuestion = stored("aifred-pin-question", !NARROW_SCREEN, isBoolean);
// The saved chats as a column at the left of the chat on a wide window (lib/sessionsColumn.ts), or above it.
export const sessionsColumn = stored("aifred-sessions-column", true, isBoolean);
// The share of the width the file list takes beside the preview on the documents page (lib/splitter.ts).
const isSplit = (value: unknown): value is number => typeof value === "number" && value >= SPLIT.min && value <= SPLIT.max;
export const documentsSplit = stored("aifred-documents-split", SPLIT.default, isSplit);
// The bar of results above the input field (its files of the session) is open or folded.
export const resultsOpen = stored("aifred-results-open", false, isBoolean);
export const chatZoom = stored("aifred-chat-zoom", ZOOM.default, isZoom);
export const uiZoom = stored("aifred-ui-zoom", ZOOM.default, isZoom);
export const consoleZoom = stored("aifred-console-zoom", ZOOM.default, isZoom);
export const sessionListZoom = stored("aifred-session-list-zoom", SESSION_LIST_ZOOM.default, isZoomWithin(SESSION_LIST_ZOOM));

// The heights the user dragged with the grips under the chat, the input field and the console (px in the box's own
// units); none = the default height.
const isHeight = (value: unknown): value is number | null => value === null || (typeof value === "number" && value > 0);
export const chatHeight = stored<number | null>("aifred-chat-height", null, isHeight);
export const inputHeight = stored<number | null>("aifred-input-height", null, isHeight);
export const consoleHeight = stored<number | null>("aifred-console-height", null, isHeight);

// Each size with the bounds it moves in: the one place that knows which size has which (zoomBy, zoomBounds, resetZooms).
const sizes = {
  chat: { zoom: chatZoom, bounds: ZOOM },
  ui: { zoom: uiZoom, bounds: ZOOM },
  console: { zoom: consoleZoom, bounds: ZOOM },
  sessionList: { zoom: sessionListZoom, bounds: SESSION_LIST_ZOOM },
};
export type ZoomName = keyof typeof sizes;

/** The bounds and the default of one size (the buttons are greyed at its ends). */
export function zoomBounds(name: ZoomName): ZoomBounds {
  return sizes[name].bounds;
}

/** Every size of this device back to the default (the chat's, the interface's, the console's, the list of chats', and the dragged heights). */
export function resetZooms(): void {
  for (const { zoom, bounds } of Object.values(sizes)) zoom.value = bounds.default;
  for (const height of [chatHeight, inputHeight, consoleHeight]) height.value = null;
}

export function zoomBy(name: ZoomName, steps: number): void {
  const { zoom, bounds } = sizes[name];
  zoom.value = Math.min(bounds.max, Math.max(bounds.min, zoom.value + steps * bounds.step));
}
