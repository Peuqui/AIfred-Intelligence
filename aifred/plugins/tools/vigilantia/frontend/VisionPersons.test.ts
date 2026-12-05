// "At the door" per person: how a channel that speaks to visitors addresses it and its own greeting. Chosen on the
// person's row, sent with one button; the explanation stands in the page as text.
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";

const api = vi.fn();
vi.mock("@core/api/client", () => ({
  ApiError: class extends Error { detail = ""; },
  PROGRESS_POLL_MS: 700,
  api: (path: string, init?: RequestInit) => api(path, init),
}));
vi.mock("@core/i18n", () => ({ t: (key: string) => key, formatNumber: (value: number) => String(value) }));

const { default: VisionPersons } = await import("./VisionPersons.vue");

const anna = { id: 7, name: "Anna", embedding_count: 2, last_seen: "", last_seen_display: "", crop_url: "", notes: "", address: "by_name", greeting: "" };

beforeEach(() => {
  api.mockReset();
  api.mockImplementation(async (path: string) => {
    if (path === "vigilantia/face/list") return { faces: [anna] };
    if (path === "vigilantia/face/open") return [];
    if (path === "vigilantia/face/rematch") return { running: false, message: "" };
    return { success: true, message: "" };
  });
});

async function shown() {
  const wrapper = mount(VisionPersons, { global: { stubs: { RouterLink: true, EnrollPoses: true } } });
  await flushPromises();
  return wrapper;
}

test("every person offers the three ways to be addressed, by name chosen, and an empty greeting field", async () => {
  const wrapper = await shown();
  const options = wrapper.findAll(".door select option");
  expect(options.map((option) => option.attributes("value"))).toEqual(["by_name", "not", "as_stranger"]);
  expect(options.map((option) => option.text())).toEqual([
    "vigilantia.personarium_door_by_name", "vigilantia.personarium_door_not", "vigilantia.personarium_door_as_stranger",
  ]);
  expect((wrapper.find(".door select").element as HTMLSelectElement).value).toBe("by_name");
  expect((wrapper.find(".door input").element as HTMLInputElement).value).toBe("");
  expect(wrapper.text()).toContain("vigilantia.personarium_door_title");
  expect(wrapper.text()).toContain("vigilantia.personarium_door_greeting");
});

test("the explanation is text in the page, not a tooltip", async () => {
  const wrapper = await shown();
  expect(wrapper.find("p.hint").exists()).toBe(true);
  expect(wrapper.text()).toContain("vigilantia.personarium_door_help");
});

test("the button waits for a change, then sends the choice and the greeting of that person", async () => {
  const wrapper = await shown();
  const save = () => wrapper.find(".door button");
  expect(save().attributes("disabled")).toBeDefined();
  await wrapper.find(".door select").setValue("as_stranger");
  await wrapper.find(".door input").setValue("Grüß dich!");
  expect(save().attributes("disabled")).toBeUndefined();
  await save().trigger("click");
  await flushPromises();
  expect(api).toHaveBeenCalledWith("vigilantia/face/7/address", {
    method: "POST", body: JSON.stringify({ address: "as_stranger", greeting: "Grüß dich!" }),
  });
});

test("a person that is stored with another choice shows it", async () => {
  api.mockImplementation(async (path: string) => {
    if (path === "vigilantia/face/list") return { faces: [{ ...anna, address: "not", greeting: "Hallo Anna!" }] };
    return path === "vigilantia/face/rematch" ? { running: false, message: "" } : [];
  });
  const wrapper = await shown();
  expect((wrapper.find(".door select").element as HTMLSelectElement).value).toBe("not");
  expect((wrapper.find(".door input").element as HTMLInputElement).value).toBe("Hallo Anna!");
});
