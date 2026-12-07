// The bar of the session's files above the input field: nothing without files, the head folds by its own button and
// opens the newest page by its link without folding, and the fold is kept on this device.
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";
import { nextTick } from "vue";

window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;
vi.mock("../i18n", () => ({
  t: (key: string) => key,
  tCount: (key: string, count: number) => `${key}:${count}`,
  language: { value: "de" },
}));
vi.mock("../api/client", () => ({ api: () => Promise.resolve({}), ApiError: class extends Error {} }));

beforeEach(() => {
  localStorage.clear();
  vi.resetModules();
  setActivePinia(createPinia());
});

const file = (path: string, changed_at: number, page = false, opens = true) => ({ path, url: `/u/${path}`, changed_at, page, opens });

async function mountBar(files: ReturnType<typeof file>[], entry: string | null = null) {
  const { useChat } = await import("../stores/chat");
  const { default: ResultsBar } = await import("./ResultsBar.vue");
  useChat().sessionFiles = new Map(files.map((f) => [f.path, f]));
  useChat().sessionEntry = entry;
  return mount(ResultsBar);
}

test("a session without files shows no bar", async () => {
  const bar = await mountBar([]);
  expect(bar.find(".results").exists()).toBe(false);
});

test("the head shows the number and the newest page as a link into a new tab, folded", async () => {
  const bar = await mountBar([file("a.css", 9), file("alt.html", 1, true), file("neu.html", 5, true)]);
  expect(bar.find(".toggle").text()).toContain("results_files:3");
  expect(bar.find(".toggle").attributes("aria-expanded")).toBe("false");
  const link = bar.find(".latest");
  expect(link.text()).toContain("neu.html");
  expect(link.attributes()).toMatchObject({ href: "/u/neu.html", target: "_blank", rel: "noopener" });
  expect(bar.find(".list").exists()).toBe(false);
});

test("without a page the head offers the newest file", async () => {
  const bar = await mountBar([file("a.css", 2), file("b.js", 7)]);
  expect(bar.find(".latest").text()).toContain("b.js");
});

test("a click on the link does not fold, a click on the toggle does, and the fold is kept", async () => {
  const bar = await mountBar([file("a.css", 9), file("p.html", 5, true)]);
  const link = bar.find(".latest");
  link.element.addEventListener("click", (event) => event.preventDefault());   // jsdom does not navigate
  await link.trigger("click");
  expect(bar.find(".list").exists()).toBe(false);
  await bar.find(".toggle").trigger("click");
  expect(bar.find(".toggle").attributes("aria-expanded")).toBe("true");
  expect(bar.findAll(".list li:not(.rule) a").map((a) => a.text())).toEqual(["p.html", "a.css"]);
  expect(bar.find(".rule").exists()).toBe(true);
  await nextTick();
  expect(localStorage.getItem("aifred-results-open")).toBe("true");
});

test("the fold of this device decides whether it starts open", async () => {
  localStorage.setItem("aifred-results-open", "true");
  const bar = await mountBar([file("p.html", 5, true)]);
  expect(bar.find(".list").exists()).toBe(true);
  expect(bar.find(".rule").exists()).toBe(false);   // no line without both groups
});

test("a file a tab cannot show is saved (download icon), one it shows opens in a new tab (external-link icon)", async () => {
  const bar = await mountBar([file("teil.step", 9, false, false), file("p.html", 5, true)]);
  await bar.find(".toggle").trigger("click");
  const [page, step] = bar.findAll(".list li:not(.rule) a");
  expect(page?.find("svg").classes()).toContain("lucide-external-link");
  expect(page?.attributes()).toMatchObject({ href: "/u/p.html", target: "_blank" });
  expect(step?.find("svg").classes()).toContain("lucide-download");
  expect(step?.attributes("download")).toBe("");
  expect(step?.attributes("target")).toBeUndefined();
});

test("the entry of the session is the head, with its word before the name, before the newest page", async () => {
  const bar = await mountBar([file("neu.html", 9, true), file("viewer.html", 1)], "viewer.html");
  expect(bar.find(".latest").text()).toContain("results_entry");
  expect(bar.find(".latest").text()).toContain("viewer.html");
  expect(bar.find(".latest").text()).not.toContain("neu.html");
  expect(bar.find(".latest").attributes("href")).toBe("/u/viewer.html");
});

test("unfolded the entry is the first row with its word, and it is not repeated in the groups", async () => {
  const bar = await mountBar([file("neu.html", 9, true), file("viewer.html", 1), file("a.css", 5)], "viewer.html");
  await bar.find(".toggle").trigger("click");
  expect(bar.findAll(".list .name").map((name) => name.text())).toEqual(["viewer.html", "neu.html", "a.css"]);
  const [entryRow] = bar.findAll(".list li:not(.rule)");
  expect(entryRow?.classes()).toContain("entry");
  expect(entryRow?.find(".entry-word").text()).toBe("results_entry");
});

test("a session whose entry is not among its files shows no word", async () => {
  const bar = await mountBar([file("neu.html", 9, true)], "weg.html");
  expect(bar.find(".entry-word").exists()).toBe(false);
  expect(bar.find(".latest").text()).toContain("neu.html");
});
