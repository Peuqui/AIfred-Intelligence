// A plugin's help comes from its folder with its own texts and body; the core's bulb and dialog show it as a core topic,
// and its body can lead on to a core topic in the same dialog.
import { mount } from "@vue/test-utils";
import { expect, test, vi } from "vitest";
import { defineComponent, h, inject } from "vue";

vi.mock("../../i18n", () => ({ t: (key: string) => key }));
vi.mock("./LifecycleHelp.vue", () => ({ default: { template: "<p class='lifecycle'>lifecycle body</p>" } }));

const { default: HelpButton } = await import("./HelpButton.vue");
const { OPEN_HELP } = await import("./topics");

const PluginBody = defineComponent(() => {
  const openHelp = inject(OPEN_HELP);
  return () => h("button", { class: "own", onClick: () => openHelp?.("lifecycle") }, "own body");
});
const pluginHelp = { title: () => "Own title", tooltip: () => "Own tooltip", body: PluginBody };

test("a plugin's help: its tooltip on the bulb, its title and body in the dialog, a link on to a core topic", async () => {
  const wrapper = mount(HelpButton, { props: { topic: pluginHelp }, attachTo: document.body });
  const bulb = wrapper.find("button.help");
  expect(bulb.attributes("title")).toBe("Own tooltip");
  await bulb.trigger("click");
  expect(wrapper.find(".head strong").text()).toBe("Own title");
  await wrapper.find("button.own").trigger("click");
  expect(wrapper.find(".lifecycle").exists()).toBe(true);
  expect(wrapper.find(".head strong").text()).toBe("model_lifecycle_help_title");
  wrapper.unmount();
});

test("a core topic still by its name", async () => {
  const wrapper = mount(HelpButton, { props: { topic: "lifecycle" } });
  expect(wrapper.find("button.help").attributes("title")).toBe("model_lifecycle_help_tooltip");
  await wrapper.find("button.help").trigger("click");
  expect(wrapper.find(".lifecycle").exists()).toBe(true);
});
