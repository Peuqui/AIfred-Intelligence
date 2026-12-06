// The Casus after a burst: its events keep no single picture (they live in the film), so a row shows no picture
// address that leads nowhere, and the film button plays the burst films in the shared file viewer.
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";

const api = vi.fn();
vi.mock("@core/api/client", () => ({
  ApiError: class extends Error {},
  PROGRESS_POLL_MS: 1000,
  api: (path: string) => api(path),
  apiUrl: (path: string) => `/api/${path}`,
}));
vi.mock("@core/i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, formatNumber: (value: number) => String(value) }));
vi.mock("vue-router", () => ({ useRoute: () => ({ query: {} }) }));
vi.mock("@core/components/help/HelpButton.vue", () => ({ default: { template: "<i />" } }));
vi.mock("@core/components/ImageLightbox.vue", () => ({ default: { template: "<i class='lightbox' />" } }));
const viewFile = vi.fn();
vi.mock("@core/lib/fileViewer", () => ({ viewFile: (place: unknown) => viewFile(place) }));
vi.stubGlobal("EventSource", class { addEventListener(): void {} close(): void {} });

const { default: VisionEvents } = await import("./VisionEvents.vue");

const FILM = "/_upload/vigilantia/films/cam/2026-11-04/c1_140300_wide.mp4";
const burstEvent = {
  id: 7, source_id: "cam", source_name: "Garten", event_type: "person", timestamp: "2026-11-04T14:03:00",
  date_display: "04.11.", time_display: "14:03", crop_url: "", has_frame: false, has_zoom: false, has_thumb: false, has_zoom_thumb: false, has_film: true,
  face_id: null, face_name: "", matched_name: "", description: "Ein Mann.", cluster_id: "c1", cluster_member_count: 0,
};
const pictureEvent = { ...burstEvent, id: 8, has_frame: true, has_film: false, cluster_id: "" };

function serve(film: unknown): void {
  api.mockImplementation(async (path: string) => {
    if (path.startsWith("vigilantia/casus/events?")) return { events: [burstEvent, pictureEvent], total: 2, offset: 0, page_size: 50 };
    if (path === "vigilantia/casus/choices") return { sources: [], types: [], faces: [], taggable_types: [] };
    if (path === "vigilantia/casus/runs") return { analysis: { running: 0, last: 0, error: "" }, describe_all: { running: false, cancelling: false } };
    if (path.endsWith("/film")) return film;
    return {};
  });
}

beforeEach(() => {
  api.mockReset();
  viewFile.mockReset();
});

test("a row without a single picture renders no vigilantia/frame image and no analyse button", async () => {
  serve({ clips: [], pictures: [] });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  const [burstRow, pictureRow] = wrapper.findAll(".event");
  expect(burstRow?.findAll("img")).toHaveLength(0);
  expect(burstRow?.find(".none").exists()).toBe(true);
  expect(burstRow?.find("button[title*='vigilantia.casus_analyze']").exists()).toBe(false);
  expect(pictureRow?.find("img").attributes("src")).toBe("/api/vigilantia/frame?id=8&w=80");
  expect(pictureRow?.find("button[title*='vigilantia.casus_analyze']").exists()).toBe(true);
});

test("a burst event without pictures shows the preview it kept, wide and tele, as the thumb address", async () => {
  const kept = { ...burstEvent, has_thumb: true, has_zoom_thumb: true };
  api.mockImplementation(async (path: string) => {
    if (path.startsWith("vigilantia/casus/events?")) return { events: [kept], total: 1, offset: 0, page_size: 50 };
    if (path === "vigilantia/casus/choices") return { sources: [], types: [], faces: [], taggable_types: [] };
    if (path === "vigilantia/casus/runs") return { analysis: { running: 0, last: 0, error: "" }, describe_all: { running: false, cancelling: false } };
    return {};
  });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  const sources = wrapper.findAll(".event img").map((image) => image.attributes("src"));
  expect(sources).toEqual(["/api/vigilantia/frame?id=7&thumb=1", "/api/vigilantia/frame?id=7&zoom=1&thumb=1"]);
  expect(wrapper.find(".event .none").exists()).toBe(false);
});

test("the film button shows only where there is something to play", async () => {
  serve({ clips: [], pictures: [] });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  const [burstRow, pictureRow] = wrapper.findAll(".event");
  expect(burstRow?.find("button[title='vigilantia.casus_film_button']").exists()).toBe(true);
  expect(pictureRow?.find("button[title='vigilantia.casus_film_button']").exists()).toBe(false);
});

test("a burst's film opens in the file viewer with its URL", async () => {
  serve({ clips: [{ label: "Weitwinkel", url: FILM }], pictures: [] });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  await wrapper.find("button[title='vigilantia.casus_film_button']").trigger("click");
  await flushPromises();
  expect(viewFile).toHaveBeenCalledTimes(1);
  expect(viewFile.mock.calls[0]?.[0]).toMatchObject({ name: "c1_140300_wide.mp4", viewUrl: FILM });
  expect(wrapper.find(".lightbox").exists()).toBe(false);
});

test("several burst films ask which one, then open it", async () => {
  const zoom = FILM.replace("wide", "zoom");
  serve({ clips: [{ label: "Weitwinkel", url: FILM }, { label: "Zoom", url: zoom }], pictures: [] });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  await wrapper.find("button[title='vigilantia.casus_film_button']").trigger("click");
  await flushPromises();
  expect(viewFile).not.toHaveBeenCalled();
  const zoomButton = wrapper.findAll(".actions button").find((button) => button.text() === "Zoom");
  await zoomButton?.trigger("click");
  expect(viewFile.mock.calls[0]?.[0]).toMatchObject({ viewUrl: zoom });
});

test("an occurrence without films runs its pictures as the slideshow", async () => {
  serve({ clips: [], pictures: [{ id: 1, has_zoom: false }, { id: 2, has_zoom: true }] });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  await wrapper.find("button[title='vigilantia.casus_film_button']").trigger("click");
  await flushPromises();
  expect(viewFile).not.toHaveBeenCalled();
  expect(wrapper.find(".lightbox").exists()).toBe(true);
});

// Nothing the page explains stands only in a tooltip: on a phone none shows (Peuqui 20.11.2026, 06.12.2026).
test("what the bulk button does and why the row buttons are locked stand as text beside it", async () => {
  api.mockImplementation(async (path: string) => {
    if (path.startsWith("vigilantia/casus/events?")) return { events: [pictureEvent], total: 1, offset: 0, page_size: 50 };
    if (path === "vigilantia/casus/choices") return { sources: [], types: [], faces: [], taggable_types: [] };
    if (path === "vigilantia/casus/runs") return { analysis: { running: 8, last: 0, error: "" }, describe_all: { running: false, cancelling: false } };
    return {};
  });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  const bulk = wrapper.find(".bulk");
  expect(bulk.text()).toContain("vigilantia.casus_bulk_start_hint");
  expect(bulk.text()).toContain("vigilantia.casus_analysis_running");
  expect(bulk.find("button").attributes("title")).toBeUndefined();
});

test("the lock reason is not shown while no analysis runs", async () => {
  serve({ clips: [], pictures: [] });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  expect(wrapper.find(".bulk").text()).not.toContain("vigilantia.casus_analysis_running");
});

test("the assign button names itself as text and no row element explains itself in a tooltip", async () => {
  api.mockImplementation(async (path: string) => {
    if (path.startsWith("vigilantia/casus/events?")) return { events: [pictureEvent], total: 1, offset: 0, page_size: 50 };
    if (path === "vigilantia/casus/choices") return { sources: [], types: [], faces: [], taggable_types: ["person"] };
    if (path === "vigilantia/casus/runs") return { analysis: { running: 0, last: 0, error: "" }, describe_all: { running: false, cancelling: false } };
    return {};
  });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  const row = wrapper.find(".event");
  expect(row.find(".actions").text()).toContain("vigilantia.casus_tag_button");
  expect(row.find(".source").attributes("title")).toBeUndefined();
  expect(row.find(".description").attributes("title")).toBeUndefined();
  expect(wrapper.find(".switch").attributes("title")).toBeUndefined();
  for (const element of row.findAll("[title]")) expect(element.attributes("title")?.length).toBeLessThan(40);
});

test("what the grouped list shows is text above it while it is on", async () => {
  serve({ clips: [], pictures: [] });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  expect(wrapper.text()).not.toContain("vigilantia.casus_help_grouped_body");
  await wrapper.find(".switch input").setValue(true);
  await flushPromises();
  expect(wrapper.find("p.hint").text()).toBe("vigilantia.casus_help_grouped_body");
});

test("the film button's explanation is a row of the page's help, its button carries only the name", async () => {
  const { default: CasusHelp } = await import("./CasusHelp.vue");
  const help = mount(CasusHelp);
  expect(help.text()).toContain("vigilantia.casus_help_film_label");
  expect(help.text()).toContain("vigilantia.casus_help_film_body");
  serve({ clips: [], pictures: [] });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  const film = wrapper.find("button[title='vigilantia.casus_film_button']");
  expect(film.attributes("aria-label")).toBe("vigilantia.casus_film_button");
});

test("the delete button of a row asks first; only the confirmation deletes, cancel keeps the event", async () => {
  serve({ clips: [], pictures: [] });
  const wrapper = mount(VisionEvents, { global: { stubs: { teleport: true } } });
  await flushPromises();
  const row = () => wrapper.findAll(".event")[1]!;
  const deletes = () => api.mock.calls.filter(([path]) => path === "vigilantia/casus/events/8");

  await row().find("button[title='vigilantia.casus_delete']").trigger("click");
  expect(deletes()).toHaveLength(0);
  expect(row().find(".confirm").text()).toBe("vigilantia.casus_delete_confirm");
  expect(wrapper.findAll(".event")[0]!.find(".confirm").exists()).toBe(false);

  await row().findAll("button").find((button) => button.text() === "vigilantia.delete_all_cancel")!.trigger("click");
  expect(row().find(".confirm").exists()).toBe(false);
  expect(deletes()).toHaveLength(0);

  await row().find("button[title='vigilantia.casus_delete']").trigger("click");
  await row().findAll("button").find((button) => button.text() === "vigilantia.casus_delete")!.trigger("click");
  await flushPromises();
  expect(deletes()).toHaveLength(1);
  expect(row().find(".confirm").exists()).toBe(false);
});
