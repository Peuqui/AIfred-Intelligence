// Hold to talk: holding starts the recorder, releasing sends the recording to the core; what the button does stands
// beside it as text (Peuqui 20.11.2026), and so does a failure — the microphone's as well as the core's.
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";

type HandOver = (file: File) => void;

let handOver: HandOver | null = null;
const start = vi.fn(async (done: HandOver) => {
  handOver = done;
});
const stop = vi.fn();
const post = vi.fn();

vi.mock("../lib/recorder", () => ({ start: (done: HandOver) => start(done), stop: () => stop() }));
vi.mock("../i18n", () => ({
  t: (key: string, values?: Record<string, string>) =>
    values?.reason === undefined ? key : `${key}:${values.reason}`,
}));
vi.mock("../api/client", () => ({
  api: (...args: unknown[]) => post(...args),
  ApiError: class extends Error {
    detail = "";
    constructor(_status: number, detail: string) {
      super(detail);
      this.detail = detail;
    }
  },
}));

const { default: TalkButton } = await import("./TalkButton.vue");

function mountTalk() {
  return mount(TalkButton, { props: { address: "192.168.1.50" } });
}
async function hold(wrapper: Awaited<ReturnType<typeof mountTalk>>): Promise<void> {
  await wrapper.find("button").trigger("pointerdown");
  await flushPromises();
}
async function letGo(wrapper: Awaited<ReturnType<typeof mountTalk>>): Promise<void> {
  await wrapper.find("button").trigger("pointerup");
}

beforeEach(() => {
  handOver = null;
  start.mockClear();
  stop.mockClear();
  post.mockReset();
});

test("holding starts the recorder and names itself as text, not only as a tooltip", async () => {
  const wrapper = mountTalk();
  expect(wrapper.text()).toContain("camera_speaker_hold");
  await hold(wrapper);
  expect(start).toHaveBeenCalledOnce();
  expect(wrapper.text()).toContain("camera_speaker_talking");
});

test("releasing sends the recording to the core with the address, and says so", async () => {
  post.mockResolvedValue(undefined);
  const wrapper = mountTalk();
  await hold(wrapper);
  await letGo(wrapper);
  expect(stop).toHaveBeenCalledOnce();
  expect(wrapper.text()).toContain("camera_speaker_sending");
  expect(wrapper.find("button").attributes("disabled")).toBeDefined();
  await handOver?.(new File([], "recording.webm", { type: "audio/webm" }));
  await flushPromises();
  expect(post).toHaveBeenCalledOnce();
  const [path, init] = post.mock.calls[0] as [string, RequestInit];
  expect(path).toBe("camera-speaker?address=192.168.1.50");
  expect(init.method).toBe("POST");
  expect(init.body).toBeInstanceOf(FormData);
  expect(wrapper.text()).toContain("camera_speaker_sent");
});

test("a refused send stands as text beside the button", async () => {
  const ApiError = (await import("../api/client")).ApiError;
  post.mockRejectedValue(new ApiError(503, "error_camera_speaker_failed"));
  const wrapper = mountTalk();
  await hold(wrapper);
  await letGo(wrapper);
  await handOver?.(new File([], "recording.webm"));
  await flushPromises();
  expect(wrapper.text()).toContain("error_camera_speaker_failed");
  expect(wrapper.find("button").attributes("disabled")).toBeUndefined();   // it may be pressed again
});

test("a refused microphone stands as text beside the button", async () => {
  start.mockRejectedValueOnce(new Error("NotAllowedError"));
  const wrapper = mountTalk();
  await hold(wrapper);
  expect(wrapper.text()).toContain("camera_speaker_microphone_failed:");
  expect(wrapper.text()).toContain("NotAllowedError");
  expect(stop).not.toHaveBeenCalled();
});
