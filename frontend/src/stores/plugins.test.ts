// The one place the interface knows which plugins are on; a switch announced by the server loads it anew.
import { createPinia, setActivePinia } from "pinia";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { PluginOverview } from "../api/types";
import { resourceChanged } from "../lib/resourceChanges";

let answer: PluginOverview;
const api = vi.fn(async () => answer);
vi.mock("../api/client", () => ({ ApiError: class extends Error {}, api: () => api() }));

const { usePlugins } = await import("./plugins");
const { filmFolders } = await import("../lib/filmFolders");

const overview = (demoOn: boolean, mailOn: boolean): PluginOverview =>
  ({
    tools: [{ name: "demo", label: "Demo", enabled: demoOn }],
    channels: [{ name: "mail", label: "Mail", monitor: mailOn }],
    tiers: [],
    film_folders: demoOn ? ["/_upload/demo/films"] : [],
  }) as unknown as PluginOverview;

beforeEach(() => {
  vi.useFakeTimers();
  setActivePinia(createPinia());
  api.mockClear();
  answer = overview(true, false);
});
afterEach(() => vi.useRealTimers());

test("tools and channels are on as the server says, unknown ones and an unloaded list are off", async () => {
  const plugins = usePlugins();
  expect(plugins.toolOn("demo")).toBe(false);
  await plugins.load();
  expect([plugins.toolOn("demo"), plugins.toolOn("nope"), plugins.channelOn("mail"), plugins.channelOn("nope")]).toEqual([true, false, false, false]);
});

test("the event \"plugins\" loads the list anew", async () => {
  const plugins = usePlugins();
  await plugins.load();
  answer = overview(false, true);
  resourceChanged("plugins");
  await vi.advanceTimersByTimeAsync(400);
  expect([plugins.toolOn("demo"), plugins.channelOn("mail")]).toEqual([false, true]);
});

test("each load hands the server's film folders to the Markdown (lib/filmFolders.ts)", async () => {
  const plugins = usePlugins();
  await plugins.load();
  expect(filmFolders.value).toEqual(["/_upload/demo/films"]);
  answer = overview(false, false);
  await plugins.load();
  expect(filmFolders.value).toEqual([]);
});
