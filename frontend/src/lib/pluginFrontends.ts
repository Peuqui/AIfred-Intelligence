// What tool plugins bring to the interface from their own folders: each may have `frontend/plugin.ts` beside its
// code (default export: a PluginFrontend), with its pages (route and menu entry) and its parts for the named places of
// core pages (PluginSlot.vue). The build gathers every such file by its folder; the core never names a plugin, the
// folder names it. A plugin's page and parts show only while it is on (stores/plugins.ts: off means off). Its texts
// are its own i18n.json, which the server hands out as "<plugin>.<key>" (GET /app/i18n/{lang}).
import type { Component } from "vue";
import type { RouteComponent } from "vue-router";

export interface PluginMenuEntry {
  icon: Component;
  label: string;              // a text key, "<plugin>.<key>"
  color?: string;
  after?: string;             // the path of the core entry it follows; without it, it comes last
}

type PageComponent = RouteComponent | (() => Promise<RouteComponent>);

// A sub-page of a plugin's page: an address of its own below the page's (#/<page>/<path>), e.g. one per tab, so a
// tab also opens in a window of its own and keeps its bookmark.
export interface PluginSubPage {
  path: string;
  component: PageComponent;
}

interface PageEntry {
  path: string;
  menu: PluginMenuEntry;
  // What stays reachable below the hint while the plugin is off (PluginGate's slot `off`): only what data protection
  // needs, the data the plugin keeps about people to see and delete (CLAUDE.md, "Aus heißt aus").
  whileOff?: Component;
}

// A page is one component, or sub-pages with the one the page's own address leads to (`redirect`, a full path).
export type PluginPage = PageEntry & ({ component: PageComponent } | { children: PluginSubPage[]; redirect: string });

// The places core pages offer (PluginSlot's `name`), one list: a place's name mistyped in a page or a manifest is a
// type error. audio-voice-rows: rows of the voice table on the audio page (AudioView.vue says what they get);
// audio-voice-hints: hints below that table; audio-sections: sections of their own at the end of the audio page;
// chat-toolbar: controls at the right end of the chat's toolbar (ChatView.vue); chat-toolbar-help: rows (<dt> and
// <dd>) the chat's help gives them (ChatToolbarHelp.vue); model-lifecycle-sections: sections (<section>, its title an
// <h3 class="model">) on the models a plugin loads, first in the help on the models' lifecycle (LifecycleHelp.vue).
export type SlotName =
  | "audio-voice-rows" | "audio-voice-hints" | "audio-sections"
  | "chat-toolbar" | "chat-toolbar-help" | "model-lifecycle-sections";

export interface PluginFrontend {
  pages?: PluginPage[];
  slots?: Partial<Record<SlotName, Component>>;   // place → the plugin's part there
  // Folders of the plugin's own under /_upload/ (upload_folders on the server) whose films (.mp4) a chat bubble plays
  // where its text names them, instead of a link (lib/markdown.ts).
  filmFolders?: string[];
}

export interface PluginPart<T> {
  plugin: string;
  part: T;
}

export interface GatheredFrontends {
  pages: PluginPart<PluginPage>[];
  slots: Map<SlotName, PluginPart<Component>[]>;
  filmFolders: string[];
}

const PLUGIN_OF_FILE = /\/plugins\/tools\/([^/]+)\/frontend\/plugin\.ts$/;

// The plugin a manifest belongs to is its folder's name, the name the server knows it by.
function pluginOf(file: string): string {
  const match = PLUGIN_OF_FILE.exec(file);
  if (!match?.[1]) throw new Error(`not a plugin's frontend manifest: ${file}`);
  return match[1];
}

// A manifest without its default export is an error that names the file, not a plugin that brings nothing.
export function gather(manifests: Record<string, PluginFrontend | undefined>): GatheredFrontends {
  const gathered: GatheredFrontends = { pages: [], slots: new Map(), filmFolders: [] };
  for (const [file, manifest] of Object.entries(manifests).sort(([a], [b]) => a.localeCompare(b))) {
    const plugin = pluginOf(file);
    if (!manifest) throw new Error(`${file}: no default export (a PluginFrontend)`);
    for (const page of manifest.pages ?? []) gathered.pages.push({ plugin, part: page });
    for (const [place, part] of Object.entries(manifest.slots ?? {}) as [SlotName, Component][]) {
      gathered.slots.set(place, [...(gathered.slots.get(place) ?? []), { plugin, part }]);
    }
    gathered.filmFolders.push(...(manifest.filmFolders ?? []));
  }
  return gathered;
}

const gathered = gather(
  import.meta.glob<PluginFrontend | undefined>("../../../aifred/plugins/tools/*/frontend/plugin.ts", { eager: true, import: "default" }),
);

export const pluginPages = gathered.pages;
export const pluginFilmFolders = gathered.filmFolders;

export function slotParts(place: SlotName): PluginPart<Component>[] {
  return gathered.slots.get(place) ?? [];
}
