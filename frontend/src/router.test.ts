// A plugin's pages carry the plugin in the route's meta (router.ts); the menu and the page's gate read it there.
import { expect, test, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";

vi.mock("./api/client", () => ({ ApiError: class extends Error {}, api: vi.fn(), apiUrl: (path: string) => path }));

// The views read the device preferences at import; jsdom has no matchMedia.
window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined })) as unknown as typeof window.matchMedia;

const { pluginRoutes, router } = await import("./router");

test("no core page names a plugin: the jobs page is the core's (Paket 7), always shown", () => {
  for (const path of ["/", "/agents", "/documents", "/memory", "/jobs", "/audio", "/maintenance", "/settings", "/auctor"]) {
    expect(router.resolve(path).meta.plugin).toBeUndefined();
  }
});

const page = (plugin: string, path: string) => ({ plugin, part: { path, component: { template: "<i />" }, menu: { icon: { template: "<i />" }, label: "x" } } });

test("a plugin page on a path a core route or another plugin's page holds is an error", () => {
  const core = router.options.routes;
  expect(() => pluginRoutes([...core], [page("a", "/audio")])).toThrow("page /audio of plugin a: the path is taken");
  expect(() => pluginRoutes([...core], [page("a", "/x"), page("b", "/x")])).toThrow("page /x of plugin b: the path is taken");
  expect(pluginRoutes([...core], [page("a", "/x")])[0]).toMatchObject({ path: "/x", meta: { plugin: "a" } });
});

test("a plugin page with sub-pages: the parent names the plugin and leads to its first sub-page; what stays while off is kept raw", async () => {
  const stored = { template: "<i />" };
  const tabbed = {
    plugin: "a",
    part: {
      path: "/tabbed", redirect: "/tabbed/one", children: [{ path: ":tab", component: { template: "<i />" } }],
      menu: { icon: { template: "<i />" }, label: "a.nav" }, whileOff: stored,
    },
  };
  const [route] = pluginRoutes([...router.options.routes], [tabbed]);
  expect(route).toMatchObject({ path: "/tabbed", redirect: "/tabbed/one", meta: { plugin: "a" } });
  expect(route?.meta?.whileOff).toBe(stored);
  expect((stored as { __v_skip?: boolean }).__v_skip).toBe(true);   // markRaw: never made reactive inside the route
  const local = createRouter({ history: createMemoryHistory(), routes: [route!] });
  await local.push("/tabbed");
  expect(local.currentRoute.value.path).toBe("/tabbed/one");
  expect(local.resolve("/tabbed/two").meta.plugin).toBe("a");
});
