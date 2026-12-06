// The eye's name is its accessible name; no tooltip (none shows on a phone, 06.12.2026): what it does stands as text beside it
// (settings) or in the help next to it (the chat's toolbar).
import { mount } from "@vue/test-utils";
import { expect, test } from "vitest";
import VigilantiaEye from "./VigilantiaEye.vue";

test("the label is the accessible name, there is no title", () => {
  const eye = mount(VigilantiaEye, { props: { armed: true, label: "Vigilantia deaktivieren" } });
  expect(eye.attributes("aria-label")).toBe("Vigilantia deaktivieren");
  expect(eye.attributes("title")).toBeUndefined();
  expect(eye.attributes("aria-pressed")).toBe("true");
});

test("a click asks for a toggle", async () => {
  const eye = mount(VigilantiaEye, { props: { armed: false, label: "scharf" } });
  await eye.trigger("click");
  expect(eye.emitted("toggle")).toHaveLength(1);
});
