// What the tool plugins bring from their folders is gathered by the folder's name; the core names no plugin.
import { expect, test } from "vitest";
import { defineComponent } from "vue";
import { type PluginFrontend, gather } from "./pluginFrontends";

const Part = (name: string) => defineComponent({ name, template: "<i />" });
const rowsA = Part("RowsA");
const rowsB = Part("RowsB");
const hintB = Part("HintB");
const page = { path: "/b", component: Part("PageB"), menu: { icon: Part("Icon"), label: "b.nav" } };

test("each part belongs to the plugin its folder names, a place gathers the parts of every plugin in folder order", () => {
  const gathered = gather({
    "../../../aifred/plugins/tools/b/frontend/plugin.ts": { pages: [page], slots: { "audio-voice-rows": rowsB, "audio-voice-hints": hintB } },
    "../../../aifred/plugins/tools/a/frontend/plugin.ts": { slots: { "audio-voice-rows": rowsA } },
  });
  expect(gathered.slots.get("audio-voice-rows")).toEqual([{ plugin: "a", part: rowsA }, { plugin: "b", part: rowsB }]);
  expect(gathered.slots.get("audio-voice-hints")).toEqual([{ plugin: "b", part: hintB }]);
  expect(gathered.pages).toEqual([{ plugin: "b", part: page }]);
});

test("the film folders of every plugin are gathered in folder order", () => {
  const gathered = gather({
    "../../../aifred/plugins/tools/b/frontend/plugin.ts": { filmFolders: ["/_upload/b/films"] },
    "../../../aifred/plugins/tools/a/frontend/plugin.ts": { filmFolders: ["/_upload/a/films", "/_upload/a/clips"] },
    "../../../aifred/plugins/tools/c/frontend/plugin.ts": {},
  });
  expect(gathered.filmFolders).toEqual(["/_upload/a/films", "/_upload/a/clips", "/_upload/b/films"]);
});

test("a file that is no plugin's manifest is an error, not a part without a plugin", () => {
  expect(() => gather({ "../../../aifred/lib/plugin.ts": {} })).toThrow("not a plugin's frontend manifest");
});

test("a manifest without its default export is an error that names the file", () => {
  expect(() => gather({ "../../../aifred/plugins/tools/a/frontend/plugin.ts": undefined })).toThrow(
    "../../../aifred/plugins/tools/a/frontend/plugin.ts: no default export",
  );
});

test("a place's name is one of the core's places: a mistyped one does not compile", () => {
  // vue-tsc (npm run build) fails if the misspelt place below were accepted.
  // @ts-expect-error "audio-voice-row" is no place of the core
  const manifest: PluginFrontend = { slots: { "audio-voice-row": rowsA } };
  expect(manifest.slots).toBeDefined();
});
