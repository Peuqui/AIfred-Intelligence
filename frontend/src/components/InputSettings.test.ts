// The keyboard section of the settings page holds only what is the keyboard's: Enter sends. Who recognizes a dictation
// and whether it goes into the field first moved to the audio page (DictationSettings, AudioView.test.ts).
import { mount } from "@vue/test-utils";
import { expect, test, vi } from "vitest";

// jsdom has no matchMedia; the device preferences read it at import.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

vi.mock("../i18n", () => ({ t: (key: string) => key }));

const { default: InputSettings } = await import("./InputSettings.vue");

test("the section shows Enter sends and no speech setting", () => {
  const wrapper = mount(InputSettings);
  expect(wrapper.find("h3").text()).toBe("keyboard_settings");
  expect(wrapper.findAll("input")).toHaveLength(1);
  expect(wrapper.find("input").attributes("type")).toBe("checkbox");
  expect(wrapper.text()).toContain("enter_sends");
  expect(wrapper.text()).not.toContain("dictation");
});

test("the Shift+Enter hint is visible text, not a tooltip (a phone has no mouse-over)", () => {
  const wrapper = mount(InputSettings);
  expect(wrapper.find("label").attributes("title")).toBeUndefined();
  expect(wrapper.find("p.hint").text()).toContain("enter_sends_hint");
});
