// A dialog's width is one of three sizes the dialog takes from the shared rule; without a size it is as wide as its content.
import { mount } from "@vue/test-utils";
import { expect, test } from "vitest";
import ModalDialog from "./ModalDialog.vue";

test.each(["narrow", "medium", "wide"] as const)("size %s is a class of the dialog", (size) => {
  const wrapper = mount(ModalDialog, { props: { size }, slots: { default: "<p>content</p>" } });
  expect(wrapper.find(".dialog").classes()).toContain(size);
});

test("no size: no width class", () => {
  const wrapper = mount(ModalDialog, { slots: { default: "<p>content</p>" } });
  expect(wrapper.find(".dialog").classes()).toEqual(["dialog"]);
});
