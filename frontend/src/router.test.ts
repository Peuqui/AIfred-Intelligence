// A plugin's pages carry the plugin in the route's meta (router.ts); the menu and the page's gate read it there.
import { expect, test, vi } from "vitest";

vi.mock("./api/client", () => ({ ApiError: class extends Error {}, api: vi.fn(), apiUrl: (path: string) => path }));

// The views read the device preferences at import; jsdom has no matchMedia.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

const { pluginRoutes, router } = await import("./router");

test("every tab of the Vigilantia page and the menu's link to it name the Vigilantia plugin", () => {
  for (const path of ["/vigilantia", "/vigilantia/live", "/vigilantia/events", "/vigilantia/settings"]) {
    expect(router.resolve(path).meta.plugin, path).toBe("vigilantia");
  }
});

test("the jobs page names its plugin, other pages none", () => {
  expect(router.resolve("/jobs").meta.plugin).toBe("horarium");
  expect(router.resolve("/agents").meta.plugin).toBeUndefined();
});

test("the Vigilantia address opens the live tab", async () => {
  await router.push("/vigilantia");
  expect(router.currentRoute.value.path).toBe("/vigilantia/live");
});

const page = (plugin: string, path: string) => ({ plugin, part: { path, component: { template: "<i />" }, menu: { icon: { template: "<i />" }, label: "x" } } });

test("a plugin page on a path a core route or another plugin's page holds is an error", () => {
  const core = router.options.routes;
  expect(() => pluginRoutes([...core], [page("a", "/audio")])).toThrow("page /audio of plugin a: the path is taken");
  expect(() => pluginRoutes([...core], [page("a", "/x"), page("b", "/x")])).toThrow("page /x of plugin b: the path is taken");
  expect(pluginRoutes([...core], [page("a", "/x")])[0]).toMatchObject({ path: "/x", meta: { plugin: "a" } });
});
