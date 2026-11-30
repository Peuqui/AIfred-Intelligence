// The dictation settings (moved from the input section to the audio page): the STT-Suite is named without a machine
// (the suite hands a recording on to other machines itself), and each control emits the change it always did.
import { mount } from "@vue/test-utils";
import { expect, test, vi } from "vitest";
import type { Settings } from "../api/types";

vi.mock("../i18n", () => ({ t: (key: string) => key }));

const { default: DictationSettings } = await import("./DictationSettings.vue");
const settings = { dictation_engine: "stt_suite", show_transcription: false } as Settings;

test("the STT-Suite is named without a machine", () => {
  const wrapper = mount(DictationSettings, { props: { settings } });
  expect(wrapper.text()).toContain("dictation_engine_stt_suite");
  expect(wrapper.text()).not.toContain("machine");
});

test("the engine and the edit-first switch emit their settings.json fields", async () => {
  const wrapper = mount(DictationSettings, { props: { settings } });
  const [stt, browser] = wrapper.findAll("input[type=radio]");
  expect((stt!.element as HTMLInputElement).checked).toBe(true);
  await browser!.trigger("change");
  await wrapper.find("input[type=checkbox]").setValue(true);
  expect(wrapper.emitted("change")).toEqual([[{ dictation_engine: "browser" }], [{ show_transcription: true }]]);
});

test("the hint about the browser sending speech out is visible text, not a tooltip", () => {
  const wrapper = mount(DictationSettings, { props: { settings } });
  expect(wrapper.find("p.hint").text()).toBe("dictation_engine_browser_hint");
});
