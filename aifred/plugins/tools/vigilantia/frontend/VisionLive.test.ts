// The live view names what its buttons do on the buttons themselves: a tooltip does not exist on a phone
// (Peuqui 20.11.2026, 06.12.2026), so what an icon alone does not say stands as text beside it.
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";

const api = vi.fn();
vi.mock("@core/api/client", () => ({
  ApiError: class extends Error { detail = ""; },
  api: (path: string) => api(path),
  apiUrl: (path: string) => `/api/${path}`,
}));
vi.mock("@core/i18n", () => ({ t: (key: string) => key, formatNumber: (value: number) => String(value) }));
vi.mock("@core/components/ImageLightbox.vue", () => ({ default: { template: "<i class='lightbox' />" } }));
const streams: { onmessage: ((message: MessageEvent<string>) => void) | null }[] = [];
vi.stubGlobal("EventSource", class {
  onmessage: ((message: MessageEvent<string>) => void) | null = null;
  constructor() { streams.push(this); }
  close(): void {}
});

const { default: VisionLive } = await import("./VisionLive.vue");

const camera = {
  id: "cam", label: "Garten", alias: "", hardware_name: "Garten", available: true, ptz: false, resolution: "", prompt_context: "",
};
const view = {
  cameras: [camera], visible: ["cam"], analysis: { cam: { vlm: true, faces: false } }, ptz_default_speed: "1", ptz_heartbeat_ms: 500, ptz_speeds: [],
  settings: { fps: 0, vlm_cooldown_sec: 0, face_throttle_sec: 0, teleprompter_mode: "overlay" },
  fps_choices: [], cooldown_choices: [], face_throttle_choices: [],
};

async function shown() {
  api.mockImplementation(async (path: string) => (path === "vigilantia/live" ? view : []));
  const wrapper = mount(VisionLive, { global: { stubs: { teleport: true } } });
  await flushPromises();
  return wrapper;
}

beforeEach(() => {
  api.mockReset();
  streams.length = 0;
});

test("the buttons whose icon does not say what they do carry their name as text", async () => {
  const tools = (await shown()).find(".tools").text();
  for (const key of ["vision_preview_photo", "vision_preview_watch_start", "vision_preview_face_button"]) {
    expect(tools).toContain(`vigilantia.${key}`);
  }
});

test("the clear button names itself as soon as there is something to clear", async () => {
  const wrapper = await shown();
  expect(wrapper.find(".tools").text()).not.toContain("vigilantia.vision_preview_teleprompter_clear");
  streams[0]?.onmessage?.({ data: JSON.stringify({ type: "vlm_analysis", description: "Ein Mann." }) } as MessageEvent<string>);
  await flushPromises();
  expect(wrapper.find(".tools").text()).toContain("vigilantia.vision_preview_teleprompter_clear");
});

test("enlarging a camera is a button with its name, not only a click on the picture with a tooltip", async () => {
  const wrapper = await shown();
  expect(wrapper.find("header .focus").text()).toContain("vigilantia.vision_preview_focus_enlarge");
  await wrapper.find("header .focus").trigger("click");
  expect(wrapper.find("header .focus").text()).toContain("vigilantia.vision_preview_focus_shrink");
  expect(wrapper.find(".picture img").attributes("title")).toBeUndefined();
});

test("a taken photo's thumbnail says what it opens in its alt text, not in a tooltip", async () => {
  api.mockImplementation(async (path: string) => {
    if (path === "vigilantia/live") return view;
    return path.startsWith("vigilantia/photo/") ? { url: "/_upload/photo.jpg" } : [];
  });
  const wrapper = mount(VisionLive, { global: { stubs: { teleport: true } } });
  await flushPromises();
  const photo = wrapper.findAll(".tools button").find((button) => button.text().includes("vigilantia.vision_preview_photo"));
  await photo?.trigger("click");
  await flushPromises();
  const thumbnail = wrapper.find(".photos img");
  expect(thumbnail.attributes("alt")).toBe("vigilantia.vision_preview_photo_open");
  expect(thumbnail.attributes("title")).toBeUndefined();
});

test("the talk button stands only where somebody can speak", async () => {
  const atDoor = { ...camera, address: "192.168.1.50" };
  const silent = { ...camera, id: "cam2", address: "192.168.1.51" };
  const local = { ...camera, id: "cam3", address: "" };        // a local device: nobody to ask
  api.mockImplementation(async (path: string) => {
    if (path === "vigilantia/live") return { ...view, cameras: [atDoor, silent, local], visible: ["cam", "cam2", "cam3"] };
    if (path.startsWith("camera-speaker?address=192.168.1.50")) return { available: true, label: "Someone" };
    if (path.startsWith("camera-speaker?address=192.168.1.51")) return { available: false, label: "" };
    return [];
  });
  const wrapper = mount(VisionLive, { global: { stubs: { teleport: true } } });
  await flushPromises();
  expect(wrapper.findAll(".talk").length).toBe(1);
  const asked = api.mock.calls.map(([path]) => String(path)).filter((path) => path.startsWith("camera-speaker?address="));
  expect(asked).toEqual(["camera-speaker?address=192.168.1.50", "camera-speaker?address=192.168.1.51"]);
});
