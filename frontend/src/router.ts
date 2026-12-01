// Hash history: the app needs no server-side rewrites and runs under any mount point.
import { type Component, markRaw } from "vue";
import { type RouteRecordRaw, createRouter, createWebHashHistory } from "vue-router";
import AuctorView from "./views/AuctorView.vue";
import AgentsView from "./views/AgentsView.vue";
import ChatView from "./views/ChatView.vue";
import DocumentsView from "./views/DocumentsView.vue";
import JobsView from "./views/JobsView.vue";
import MaintenanceView from "./views/MaintenanceView.vue";
import MemoryView from "./views/MemoryView.vue";
import SettingsView from "./views/SettingsView.vue";
import AudioView from "./views/AudioView.vue";
import VisionStored from "./components/VisionStored.vue";
import VisionView from "./views/VisionView.vue";
import { type PluginPage, type PluginPart, pluginPages } from "./lib/pluginFrontends";

// A route with `plugin` shows the page only while that tool plugin is on (App.vue, PluginGate); `whileOff` is what
// it shows below the hint while the plugin is off. A plugin's own pages come from its folder (lib/pluginFrontends.ts).
declare module "vue-router" {
  interface RouteMeta {
    plugin?: string;
    whileOff?: Component;
  }
}

// Each plugin page as a route that names its plugin (the parent of sub-pages carries it for them and for the menu's
// link to the page: resolve takes no redirect). A path a core route or another plugin's page holds already is an
// error, never one page silently hiding the other.
export function pluginRoutes(core: RouteRecordRaw[], pages: PluginPart<PluginPage>[]): RouteRecordRaw[] {
  const taken = new Set(core.map((route) => route.path));
  return pages.map(({ plugin, part: page }) => {
    if (taken.has(page.path)) throw new Error(`page ${page.path} of plugin ${plugin}: the path is taken`);
    taken.add(page.path);
    const meta = page.whileOff ? { plugin, whileOff: markRaw(page.whileOff) } : { plugin };
    return "children" in page
      ? { path: page.path, meta, redirect: page.redirect, children: page.children }
      : { path: page.path, meta, component: page.component };
  });
}

const coreRoutes: RouteRecordRaw[] = [
  { path: "/", component: ChatView },
  { path: "/agents", component: AgentsView },
  { path: "/documents", component: DocumentsView },
  { path: "/memory", component: MemoryView },
  { path: "/jobs", component: JobsView, meta: { plugin: "horarium" } },
  { path: "/audio", component: AudioView },
  { path: "/maintenance", component: MaintenanceView },
  // The parent carries the plugin for the pages below it and for the menu's link to "/vigilantia" (resolve takes no redirect).
  { path: "/vigilantia", meta: { plugin: "vigilantia", whileOff: markRaw(VisionStored) }, redirect: "/vigilantia/live", children: [{ path: ":tab", component: VisionView }] },
  { path: "/settings", component: SettingsView },
  { path: "/auctor", component: AuctorView },
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [...coreRoutes, ...pluginRoutes(coreRoutes, pluginPages)],
});
