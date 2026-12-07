// A page that opens (or comes back to the front) while a turn runs shows the answer so far, not only what is sent from
// then on (16.11.2026: after a reload the running reply was gone until its end).
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";

const detail = {
  session_id: "s1",
  title: "T",
  config: { active_agent: "aifred", multi_agent_mode: "standard", symposion_agents: [], incognito: false, debate_seats: {} },
  chat_history: [],
  debug_messages: [],
  running: true,
  speech_regenerating: false,
  live_events: [] as { kind: string; data: Record<string, unknown> }[],
  last_event_id: 7,
  read_until: "",
  files: [] as unknown[],
  entry: null as string | null,
};
const followed: { afterId: number; handle: (kind: string, data: Record<string, unknown>) => void }[] = [];

vi.mock("../api/client", () => ({ ApiError: class extends Error {}, api: () => Promise.resolve(detail) }));
vi.mock("../api/events", () => ({
  RESOURCES: [],
  followSession: (_id: string, afterId: number, handle: (kind: string, data: Record<string, unknown>) => void) => {
    followed.push({ afterId, handle });
    return { close() {} };
  },
}));

const { useChat } = await import("./chat");
const { useSessions } = await import("./sessions");
const { renderStream } = await import("../lib/streamBlocks");

beforeEach(() => {
  setActivePinia(createPinia());
  followed.length = 0;
});

test("the answer so far is shown at once and the stream goes on from the position the server gave", async () => {
  detail.live_events = [
    { kind: "agent_started", data: { agent: "codine", display_name: "Codine", emoji: "🛠️" } },
    { kind: "token", data: { text: "Ein brauner Hund" } },
    { kind: "tool_status", data: { text: "Suche" } },
  ];
  const chat = useChat();
  await chat.open("s1");
  expect(chat.streaming).toEqual({ agent: "codine", displayName: "Codine", emoji: "🛠️", text: "Ein brauner Hund" });
  expect(chat.toolStatus).toBe("Suche");
  expect(followed[0]?.afterId).toBe(7);
  followed[0]?.handle("token", { text: " auf der Wiese" });
  expect(chat.streaming?.text).toBe("Ein brauner Hund auf der Wiese");
});

test("a session without a running turn shows no stream", async () => {
  detail.live_events = [];
  const chat = useChat();
  await chat.open("s1");
  expect(chat.streaming).toBeNull();
});

test("a message the working agent took in between two tool rounds leaves the queue and joins the history, the answer goes on", async () => {
  detail.live_events = [{ kind: "agent_started", data: { agent: "codine", display_name: "Codine", emoji: "🛠️" } }];
  const chat = useChat();
  await chat.open("s1");
  const handle = followed[0]!.handle;
  handle("message_queued", { text: "Nimm auch Bonn", images: [] });
  handle("message_queued", { text: "Danach Köln", images: [] });
  handle("token", { text: "Ich suche" });
  handle("message_interjected", { entry: { role: "user", content: "Nimm auch Bonn", timestamp: "t1" } });
  expect(chat.queued).toEqual(["Danach Köln"]);
  expect(chat.history.map((entry) => entry.content)).toEqual(["Nimm auch Bonn"]);
  expect(chat.streaming?.text).toBe("Ich suche");
});

test("a bubble from outside the turn (alert, job part) joins the history at once and the running answer goes on", async () => {
  detail.live_events = [
    { kind: "agent_started", data: { agent: "codine", display_name: "Codine", emoji: "🛠️" } },
    { kind: "token", data: { text: "Ein brauner Hund" } },
  ];
  const chat = useChat();
  await chat.open("s1");
  followed[0]?.handle("message_added", { entry: { role: "assistant", content: "Erinnerung: Termin", timestamp: "t1" }, ends_turn: false });
  expect(chat.history.at(-1)?.content).toBe("Erinnerung: Termin");
  expect(chat.streaming?.text).toBe("Ein brauner Hund");
});

test("a bubble the page already loaded from the file is not added a second time by its message_added", async () => {
  detail.live_events = [];
  detail.chat_history = [{ role: "assistant", content: "Erinnerung: Termin", timestamp: "t1" }] as never;
  const chat = useChat();
  await chat.open("s1");
  followed[0]?.handle("message_added", { entry: { role: "assistant", content: "Erinnerung: Termin", timestamp: "t1" }, ends_turn: false });
  detail.chat_history = [];
  expect(chat.history.map((entry) => entry.content)).toEqual(["Erinnerung: Termin"]);
});

// The status line of a tool call: the live line (tool_status) is that of the call in flight; once the call is complete the
// server puts its note into the streamed text (turn_service, the markup of bubble.tool_note_markup) where the call
// happened, and the saved bubble has it at the same place.
const note = (text: string) => `\n\n<div class="tool-note">${text}</div>\n\n`;
const notesIn = (chat: ReturnType<typeof useChat>) =>
  renderStream(chat.streaming?.text ?? "", []).map((section) => section.html).join("");

test("the notes of two tool calls stay in the streamed text where the calls happened, the live line is gone", async () => {
  detail.live_events = [{ kind: "agent_started", data: { agent: "codine", display_name: "Codine", emoji: "🛠️" } }];
  const chat = useChat();
  await chat.open("s1");
  const handle = followed[0]!.handle;
  handle("token", { text: "Ich konstruiere." });
  handle("tool_status", { text: "⚙️ Code wird generiert…" });      // the call starts: the live line
  expect(chat.toolStatus).toBe("⚙️ Code wird generiert…");
  handle("tool_status", { text: "" });                              // the call is complete: the note takes over
  handle("token", { text: note("📐 teil.step") });
  expect(chat.toolStatus).toBe("");
  handle("token", { text: "Jetzt messe ich." });
  handle("tool_status", { text: "⚙️ Code wird generiert…" });
  handle("tool_status", { text: "" });
  handle("token", { text: note("📏 Teil wird vermessen") + "Fertig." });
  handle("tool_status", { text: "" });                              // the result

  const html = notesIn(chat);
  expect(html.match(/class="tool-note"/g)).toHaveLength(2);
  const order = ["Ich konstruiere.", "📐 teil.step", "Jetzt messe ich.", "📏 Teil wird vermessen", "Fertig."].map((part) => html.indexOf(part));
  expect(order.every((position) => position >= 0)).toBe(true);
  expect(order).toEqual([...order].sort((a, b) => a - b));
});

test("a page that opens during the turn finds the notes in its answer so far, once each and in place", async () => {
  detail.live_events = [
    { kind: "agent_started", data: { agent: "codine", display_name: "Codine", emoji: "🛠️" } },
    { kind: "token", data: { text: "Vorher." } },
    { kind: "token", data: { text: note("📐 teil.step") } },
    { kind: "token", data: { text: "Danach." } },
    { kind: "tool_status", data: { text: "⚙️ Code wird generiert…" } },   // the replay keeps the newest live line only
  ];
  const chat = useChat();
  await chat.open("s1");
  const html = notesIn(chat);
  expect(html.match(/class="tool-note"/g)).toHaveLength(1);
  expect(html.indexOf("Vorher.")).toBeLessThan(html.indexOf("📐 teil.step"));
  expect(html.indexOf("📐 teil.step")).toBeLessThan(html.indexOf("Danach."));
  expect(chat.toolStatus).toBe("⚙️ Code wird generiert…");
  // the saved bubble replaces the stream: the live line is gone with it
  followed[0]?.handle("message_added", { entry: { role: "assistant", content: "x", timestamp: "t9" } });
  expect(chat.streaming).toBeNull();
  expect(chat.toolStatus).toBe("");
});

// The files the turn has written (turn_files): the bar of the session's files has them as soon as a tool reported them
// (the bubble shows no list of its own).
const written = (...paths: string[]) => ({
  files: paths.map((path) => ({ path, url: `/_upload/documents/${path}`, changed_at: 5, page: true, opens: true })),
  deleted: [] as string[],
});

test("a page that opens during the turn finds the files so far", async () => {
  detail.live_events = [
    { kind: "agent_started", data: { agent: "codine", display_name: "Codine", emoji: "🛠️" } },
    { kind: "turn_files", data: written("a.html") },
  ];
  const chat = useChat();
  await chat.open("s1");
  expect([...chat.sessionFiles.keys()]).toEqual(["a.html"]);
});

// The files of the whole session (sessionFiles, the bar of results above the input field).
const sessionFile = (path: string, changed_at = 5) => ({ path, url: `/_upload/documents/${path}`, changed_at, page: path.endsWith(".html"), opens: true });

test("the session's files come with the session, grow with each turn_files and bubble, shrink with what was deleted", async () => {
  Object.assign(detail, { files: [sessionFile("alt.html", 1)], live_events: [] });
  const chat = useChat();
  await chat.open("s1");
  expect([...chat.sessionFiles.keys()]).toEqual(["alt.html"]);
  followed[0]?.handle("turn_files", { ...written("neu.html", "x.css"), files: [sessionFile("neu.html", 7), sessionFile("x.css", 7)], deleted: [] });
  expect([...chat.sessionFiles.keys()]).toEqual(["alt.html", "neu.html", "x.css"]);
  followed[0]?.handle("turn_files", { files: [sessionFile("neu.html", 9)], deleted: ["x.css", "alt.html"], markup: "" });
  expect([...chat.sessionFiles.entries()].map(([path, file]) => [path, file.changed_at])).toEqual([["neu.html", 9]]);
  followed[0]?.handle("message_added", { entry: { role: "assistant", content: "x", timestamp: "t9", files: [sessionFile("neu.html", 11), sessionFile("b.html", 11)] } });
  expect([...chat.sessionFiles.values()].map((file) => file.changed_at)).toEqual([11, 11]);
  vi.spyOn(useSessions(), "refresh").mockResolvedValue();   // the list of chats is not what is looked at here
  followed[0]?.handle("chat_cleared", {});
  expect(chat.sessionFiles.size).toBe(0);
});

test("another session replaces the files", async () => {
  Object.assign(detail, { files: [sessionFile("a.html")], live_events: [] });
  const chat = useChat();
  await chat.open("s1");
  Object.assign(detail, { files: [sessionFile("b.html")] });
  await chat.open("s2");
  expect([...chat.sessionFiles.keys()]).toEqual(["b.html"]);
});

// The entry of the session (set_entry_file): it comes with the session and moves with session_entry, which brings its file.
test("the session's entry comes with the session and session_entry moves it, bringing its file along", async () => {
  Object.assign(detail, { files: [sessionFile("viewer.html", 1), sessionFile("alt.html", 2)], entry: "viewer.html", live_events: [] });
  const chat = useChat();
  await chat.open("s1");
  expect(chat.sessionEntry).toBe("viewer.html");
  followed[0]?.handle("session_entry", { entry: "neu.html", file: sessionFile("neu.html", 7) });
  expect(chat.sessionEntry).toBe("neu.html");
  expect([...chat.sessionFiles.keys()]).toEqual(["viewer.html", "alt.html", "neu.html"]);
  followed[0]?.handle("session_entry", { entry: null, file: null });
  expect(chat.sessionEntry).toBeNull();
  Object.assign(detail, { entry: null });
});

test("clearing the chat keeps the entry's file, the other files leave", async () => {
  Object.assign(detail, { files: [sessionFile("viewer.html", 1), sessionFile("alt.html", 2)], entry: "viewer.html", live_events: [] });
  const chat = useChat();
  await chat.open("s1");
  vi.spyOn(useSessions(), "refresh").mockResolvedValue();
  followed[0]?.handle("chat_cleared", {});
  expect([...chat.sessionFiles.keys()]).toEqual(["viewer.html"]);
  Object.assign(detail, { entry: null });
});
