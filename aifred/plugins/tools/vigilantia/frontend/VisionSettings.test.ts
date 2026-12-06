// The settings explain themselves as text, never only in a tooltip (on a phone none shows; Peuqui 20.11.2026, 06.12.2026):
// what the eye does, the image model's button with its reason while it is locked, the camera's two editing buttons.
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";

const api = vi.fn();
vi.mock("@core/api/client", () => ({
  ApiError: class extends Error { detail = ""; },
  api: (path: string) => api(path),
}));
vi.mock("@core/i18n", () => ({ t: (key: string) => key, formatNumber: (value: number) => String(value) }));
vi.mock("@core/stores/plugins", () => ({ usePlugins: () => ({ overview: null }) }));
vi.mock("./RtspForm.vue", () => ({ default: { template: "<i />" } }));
vi.mock("./ZoneEditor.vue", () => ({ default: { template: "<i />" } }));

const { default: VisionSettings } = await import("./VisionSettings.vue");

const settings = {
  armed: false, model: "qwen-vl", face_enabled: true, face_continuous: false, person_detect: true, alert_types: [], event_intervals: [],
};
const camera = {
  id: "cam", label: "Garten", alias: "", hardware_name: "Garten", available: true, auto_start: false, alerts_enabled: false, alert_types: [],
  quiet_enabled: false, quiet_start: "", quiet_end: "", schedule_enabled: false, schedule_start: "", schedule_end: "", min_event_interval_sec: 0,
};

async function shown(model: string) {
  api.mockImplementation(async (path: string) => {
    if (path === "vigilantia/settings") return { ...settings, model };
    if (path === "vigilantia/live") return { cameras: [camera] };
    if (path === "vigilantia/model") return { loaded: false };
    if (path === "vigilantia/rtsp-cameras") return { cameras: [{ source_id: "cam" }], profiles: [] };
    if (path === "vigilantia/alert-rules") return null;
    return {};
  });
  const wrapper = mount(VisionSettings, { global: { stubs: { RouterLink: { template: "<a><slot /></a>" } } } });
  await flushPromises();
  return wrapper;
}

beforeEach(() => api.mockReset());

test("the eye has its explanation as text beside it and only an accessible name on itself", async () => {
  const wrapper = await shown("qwen-vl");
  expect(wrapper.find(".line .hint").text()).toBe("vigilantia.vigilantia_arm_hint");
  expect(wrapper.find("button.eye").attributes("title")).toBeUndefined();
  expect(wrapper.find("button.eye").attributes("aria-label")).toBe("vigilantia.vigilantia_arm_hint");
});

test("the image model's button names itself and says nothing is locked while a model is chosen", async () => {
  const wrapper = await shown("qwen-vl");
  const power = wrapper.findAll("button").find((button) => button.text().includes("vigilantia.vision_model_load"));
  expect(power?.attributes("disabled")).toBeUndefined();
  expect(wrapper.text()).not.toContain("vigilantia.vision_model_none");
});

test("without a model the button is locked and its reason stands beside it", async () => {
  const wrapper = await shown("");
  const power = wrapper.findAll("button").find((button) => button.text().includes("vigilantia.vision_model_load"));
  expect(power?.attributes("disabled")).toBeDefined();
  expect(wrapper.text()).toContain("vigilantia.vision_model_none");
});

test("a camera's editing buttons carry their name as text", async () => {
  const header = (await shown("qwen-vl")).find(".camera header").text();
  expect(header).toContain("vigilantia.vision_rtsp_edit_connection");
  expect(header).toContain("vigilantia.vision_settings_zone_mask_button");
});
