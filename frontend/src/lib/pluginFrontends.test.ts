// What the tool plugins bring from their folders is gathered by the folder's name; the core names no plugin.
import { expect, test } from "vitest";
import { defineComponent } from "vue";
import { gather } from "./pluginFrontends";

const Part = (name: string) => defineComponent({ name, template: "<i />" });
const rowsA = Part("RowsA");
const rowsB = Part("RowsB");
const hintB = Part("HintB");
const page = { path: "/b", component: Part("PageB"), menu: { icon: Part("Icon"), label: "b.nav" } };

test("each part belongs to the plugin its folder names, a place gathers the parts of every plugin in folder order", () => {
  const gathered = gather({
    "../../../aifred/plugins/tools/b/frontend/plugin.ts": { pages: [page], slots: { rows: rowsB, hints: hintB } },
    "../../../aifred/plugins/tools/a/frontend/plugin.ts": { slots: { rows: rowsA } },
  });
  expect(gathered.slots.get("rows")).toEqual([{ plugin: "a", part: rowsA }, { plugin: "b", part: rowsB }]);
  expect(gathered.slots.get("hints")).toEqual([{ plugin: "b", part: hintB }]);
  expect(gathered.pages).toEqual([{ plugin: "b", part: page }]);
});

test("a file that is no plugin's manifest is an error, not a part without a plugin", () => {
  expect(() => gather({ "../../../aifred/lib/plugin.ts": {} })).toThrow("not a plugin's frontend manifest");
});
