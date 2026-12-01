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

export interface PluginPage {
  path: string;
  component: RouteComponent | (() => Promise<RouteComponent>);
  menu: PluginMenuEntry;
}

export interface PluginFrontend {
  pages?: PluginPage[];
  slots?: Record<string, Component>;   // place name (PluginSlot's `name`) → the plugin's part there
}

export interface PluginPart<T> {
  plugin: string;
  part: T;
}

export interface GatheredFrontends {
  pages: PluginPart<PluginPage>[];
  slots: Map<string, PluginPart<Component>[]>;
}

const PLUGIN_OF_FILE = /\/plugins\/tools\/([^/]+)\/frontend\/plugin\.ts$/;

// The plugin a manifest belongs to is its folder's name, the name the server knows it by.
function pluginOf(file: string): string {
  const match = PLUGIN_OF_FILE.exec(file);
  if (!match?.[1]) throw new Error(`not a plugin's frontend manifest: ${file}`);
  return match[1];
}

export function gather(manifests: Record<string, PluginFrontend>): GatheredFrontends {
  const gathered: GatheredFrontends = { pages: [], slots: new Map() };
  for (const [file, manifest] of Object.entries(manifests).sort(([a], [b]) => a.localeCompare(b))) {
    const plugin = pluginOf(file);
    for (const page of manifest.pages ?? []) gathered.pages.push({ plugin, part: page });
    for (const [place, part] of Object.entries(manifest.slots ?? {})) {
      gathered.slots.set(place, [...(gathered.slots.get(place) ?? []), { plugin, part }]);
    }
  }
  return gathered;
}

const gathered = gather(
  import.meta.glob<PluginFrontend>("../../../aifred/plugins/tools/*/frontend/plugin.ts", { eager: true, import: "default" }),
);

export const pluginPages = gathered.pages;

export function slotParts(place: string): PluginPart<Component>[] {
  return gathered.slots.get(place) ?? [];
}
