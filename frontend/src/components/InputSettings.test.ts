// The dictation switch names the STT-Suite without a machine: the suite hands a recording on to other machines itself.
import { mount } from "@vue/test-utils";
import { expect, test, vi } from "vitest";
import type { Settings } from "../api/types";

// jsdom has no matchMedia; the device preferences read it at import.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

vi.mock("../i18n", () => ({ t: (key: string, params?: Record<string, string>) => (params ? `${key} ${JSON.stringify(params)}` : key) }));

const { default: InputSettings } = await import("./InputSettings.vue");
const settings = { dictation_engine: "stt_suite", show_transcription: false } as Settings;

test("the STT-Suite is named without a machine", () => {
  const wrapper = mount(InputSettings, { props: { settings } });
  expect(wrapper.text()).toContain("dictation_engine_stt_suite");
  expect(wrapper.text()).not.toContain("machine");
});
