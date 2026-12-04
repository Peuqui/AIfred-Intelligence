// The buttons of what plays in the page (MediaPlayer.vue → chat.mediaControl) go to the path the "media" event that
// started it names: its sender's endpoint, the page knows none of its own (a plugin plays there, the core names none).
// Without a track nothing is sent; after stop or the end of the last track neither.
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";

const detail = {
  session_id: "s1",
  title: "T",
  config: { active_agent: "aifred", multi_agent_mode: "standard", symposion_agents: [], incognito: false, debate_seats: {} },
  chat_history: [] as unknown[],
  debug_messages: [],
  running: false,
  speech_regenerating: false,
  live_events: [],
  last_event_id: 0,
  read_until: "",
  files: [] as unknown[],
};
const followed: ((kind: string, data: Record<string, unknown>) => void)[] = [];
const posted: { path: string; body: string }[] = [];

vi.mock("../api/client", () => ({
  ApiError: class extends Error {},
  api: (path: string, init?: { method?: string; body?: string }) => {
    if (init?.method === "POST") posted.push({ path, body: String(init.body) });
    return Promise.resolve(init ? undefined : detail);
  },
  apiUrl: (path: string) => path,
}));
vi.mock("../api/events", () => ({
  RESOURCES: [],
  followSession: (_id: string, _afterId: number, handle: (kind: string, data: Record<string, unknown>) => void) => {
    followed.push(handle);
    return { close() {} };
  },
}));

class FakeAudio {
  volume = 1;
  currentTime = 0;
  duration = 1;
  paused = true;
  src = "";
  playbackRate = 1;
  play(): Promise<void> {
    this.paused = false;
    return Promise.resolve();
  }
  pause(): void {
    this.paused = true;
  }
  addEventListener(): void {}
}
vi.stubGlobal("Audio", FakeAudio);

const { useChat } = await import("./chat");

beforeEach(() => {
  setActivePinia(createPinia());
  followed.length = 0;
  posted.length = 0;
});

async function opened() {
  const chat = useChat();
  await chat.open("s1");
  return { chat, handle: followed[0]! };
}

test("the buttons go to the path the track's event names, and nowhere without a track", async () => {
  const { chat, handle } = await opened();
  await chat.mediaControl("pause");
  expect(posted).toEqual([]);

  handle("media", { url: "/x/a.mp3", state_key: "Shelf/a.mp3", pre_roll_sec: 0, position_save_sec: 0,
                   position_path: "shelf/where", control_path: "shelf/s1/buttons" });
  await chat.mediaControl("pause");
  await chat.mediaControl("seek", 12);
  expect(posted.map(({ path }) => path).filter((path) => path !== "shelf/where")).toEqual(["shelf/s1/buttons", "shelf/s1/buttons"]);
  expect(posted.filter(({ path }) => path === "shelf/s1/buttons").map(({ body }) => JSON.parse(body))).toEqual([
    { action: "pause", position_sec: 0 }, { action: "seek", position_sec: 12 },
  ]);

  await chat.mediaControl("stop");
  posted.length = 0;
  await chat.mediaControl("resume");
  expect(posted.filter(({ path }) => path === "shelf/s1/buttons")).toEqual([]);
});
