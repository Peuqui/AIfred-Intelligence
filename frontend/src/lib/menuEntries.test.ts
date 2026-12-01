// A plugin's menu entry names the core entry it follows; one that names none there is an error, not an entry at the end.
import { expect, test, vi } from "vitest";

vi.mock("./pluginFrontends", () => ({ pluginPages: [], slotParts: () => [] }));
vi.mock("../components/TtsIcon.vue", () => ({ default: { template: "<i />" } }));

const { menuEntries, withPluginEntries } = await import("./menuEntries");

test("an entry after a core entry that does not exist is refused", () => {
  const page = { path: "/x", component: { template: "<i />" }, menu: { icon: { template: "<i />" }, label: "x.nav", after: "/nowhere" } };
  expect(() => withPluginEntries(menuEntries, [{ plugin: "x", part: page }])).toThrow("no entry /nowhere");
});
