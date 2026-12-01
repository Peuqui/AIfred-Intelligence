// The image model's card on the settings page: why its space is held stays in plain sight (no tooltip), and a change
// goes to the core's setting (PATCH image-model), not to a plugin's page.
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";
import { KeepAlive, defineComponent, h } from "vue";
import type { ImageModelState } from "../api/types";

let state: ImageModelState;
const api = vi.fn(async (_path: string, init?: { method?: string; body?: string }) => {
  if (init?.method === "PATCH") state = { ...state, ...JSON.parse(init.body ?? "{}") };
  return state;
});
vi.mock("../api/client", () => ({ ApiError: class extends Error {}, api: (path: string, init?: object) => api(path, init) }));
vi.mock("../i18n", () => ({ t: (key: string, values?: { plugins?: string }) => (values?.plugins ? `${key}:${values.plugins}` : key) }));

const { default: ImageModelSettings } = await import("./ImageModelSettings.vue");
// The page lives in the app's KeepAlive: the card reads its state when it is shown (onActivated).
const Page = defineComponent({ render: () => h(KeepAlive, null, [h(ImageModelSettings)]) });

const base = (changes: Partial<ImageModelState>): ImageModelState => ({
  model: "Vision-LLM-27B", mode: "on-demand", reserve: false, held: false, needed_by: [],
  modes: [{ id: "on-demand", label: "on" }, { id: "live", label: "live" }], ...changes,
});

beforeEach(() => api.mockClear());

test("the plugins that hold the space are named as text", async () => {
  state = base({ held: true, needed_by: ["Vigilantia"] });
  const wrapper = mount(Page);
  await flushPromises();
  expect(wrapper.find(".model").text()).toBe("Vision-LLM-27B");
  expect(wrapper.text()).toContain("image_model_held_by:Vigilantia");
  expect(wrapper.text()).not.toContain("image_model_not_held");
});

test("without held space only live says that it waits for the space; the reserve goes to the core's setting", async () => {
  state = base({});
  const wrapper = mount(Page);
  await flushPromises();
  expect(wrapper.text()).not.toContain("image_model_not_held");   // on demand: nothing waits for the space
  await wrapper.find("select").setValue("live");
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith("image-model", { method: "PATCH", body: JSON.stringify({ mode: "live" }) });
  expect(wrapper.text()).toContain("image_model_not_held");
  await wrapper.find("input[type=checkbox]").setValue(true);
  await flushPromises();
  expect(api).toHaveBeenLastCalledWith("image-model", { method: "PATCH", body: JSON.stringify({ reserve: true }) });
});
