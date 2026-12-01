// A plugin's menu entry names the core entry it follows; one that names none there is an error, not an entry at the end,
// and so is one that names another plugin's entry (the two plugins would hang together).
import { expect, test, vi } from "vitest";

vi.mock("./pluginFrontends", () => ({ pluginPages: [], slotParts: () => [] }));
vi.mock("../components/TtsIcon.vue", () => ({ default: { template: "<i />" } }));

const { menuEntries, withPluginEntries } = await import("./menuEntries");

test("an entry after a core entry that does not exist is refused", () => {
  const page = { path: "/x", component: { template: "<i />" }, menu: { icon: { template: "<i />" }, label: "x.nav", after: "/nowhere" } };
  expect(() => withPluginEntries(menuEntries, [{ plugin: "x", part: page }])).toThrow("no core entry /nowhere");
});

const pageOf = (path: string, after?: string) => ({
  path, component: { template: "<i />" }, menu: { icon: { template: "<i />" }, label: `${path}.nav`, ...(after ? { after } : {}) },
});

test("after another plugin's entry is an error, even when that plugin comes first", () => {
  const pages = [{ plugin: "a", part: pageOf("/a") }, { plugin: "b", part: pageOf("/b", "/a") }];
  expect(() => withPluginEntries(menuEntries, pages)).toThrow("no core entry /a");
});

test("entries after the same core entry keep the plugins' order", () => {
  const pages = [{ plugin: "a", part: pageOf("/a", "/documents") }, { plugin: "b", part: pageOf("/b", "/documents") }];
  const paths = withPluginEntries(menuEntries, pages).map((entry) => entry.to);
  expect(paths.slice(paths.indexOf("/documents"), paths.indexOf("/documents") + 3)).toEqual(["/documents", "/a", "/b"]);
});
