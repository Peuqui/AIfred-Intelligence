// The chat's help and the lifecycle help give a plugin's part its place: its rows and its models' sections show
// while the plugin is on and are gone while it is off; the core's own rows and sections stay either way.
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";
import type { PluginOverview } from "../../api/types";

vi.mock("../../api/client", () => ({ ApiError: class extends Error {}, api: vi.fn() }));
vi.mock("../../i18n", () => ({ t: (key: string) => key }));
const { default: LifecycleSection } = await import("./LifecycleSection.vue");
const parts: Record<string, object> = {
  "chat-toolbar-help": { template: "<dt class='demo'>D</dt><dd class='demo'>demo row</dd>" },
  "model-lifecycle-sections": { components: { LifecycleSection }, template: "<LifecycleSection class='demo' numbered title='Demo model' body='b' />" },
};
vi.mock("../../lib/pluginFrontends", () => ({ slotParts: (place: string) => [{ plugin: "demo", part: parts[place] }] }));

const { default: ChatToolbarHelp } = await import("./ChatToolbarHelp.vue");
const { default: LifecycleHelp } = await import("./LifecycleHelp.vue");
const { usePlugins } = await import("../../stores/plugins");

const overview = (enabled: boolean): PluginOverview =>
  ({ tools: [{ name: "demo", label: "Demo", enabled }], channels: [], tiers: [] }) as unknown as PluginOverview;

beforeEach(() => setActivePinia(createPinia()));

test("on: the plugin's rows in the chat's help, after the core's", () => {
  usePlugins().overview = overview(true);
  const wrapper = mount(ChatToolbarHelp);
  const terms = wrapper.findAll("dl > dt");
  expect(terms.at(-1)?.classes()).toContain("demo");
  expect(wrapper.find("dd.demo").text()).toBe("demo row");
  expect(wrapper.text()).toContain("chat_toolbar_help_attach");
});

test("off: no row of the plugin in the chat's help", () => {
  usePlugins().overview = overview(false);
  const wrapper = mount(ChatToolbarHelp);
  expect(wrapper.find(".demo").exists()).toBe(false);
  expect(wrapper.text()).toContain("chat_toolbar_help_attach");
});

test("the plugin's models come first among the numbered ones, the practice after them is not numbered", () => {
  usePlugins().overview = overview(true);
  const wrapper = mount(LifecycleHelp);
  const numbered = wrapper.findAll(".models h3.numbered").map((title) => title.text());
  expect(numbered[0]).toBe("Demo model");
  expect(numbered).toContain("model_lifecycle_help_vlm_title");
  expect(wrapper.findAll("h3:not(.numbered)").map((title) => title.text())).toEqual([
    "model_lifecycle_help_vram_title", "model_lifecycle_help_calibration_title",
  ]);
  usePlugins().overview = overview(false);
});

test("off: the plugin's models are gone from the lifecycle help", () => {
  usePlugins().overview = overview(false);
  const wrapper = mount(LifecycleHelp);
  expect(wrapper.find(".demo").exists()).toBe(false);
  expect(wrapper.findAll(".models h3.numbered")[0]?.text()).not.toBe("Demo model");
});
