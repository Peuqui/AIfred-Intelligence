// The pages behind the burger menu, one list: the menu is built from it and the page heading under the top bar
// (App.vue) names the page by the same entry, so a page's icon, name and colour cannot differ between the two. A
// plugin's page brings its entry along (lib/pluginFrontends.ts).
import { Bot, Clock, Eye, Feather, Folder, MessageSquare, NotebookPen, Settings, Wrench } from "lucide-vue-next";
import type { Component } from "vue";
import TtsIcon from "../components/TtsIcon.vue";
import { type PluginPage, type PluginPart, pluginPages } from "./pluginFrontends";

// Each page's icon in a colour of its own from the palette (theme.py), as the coloured emojis before them were; the
// audio page's speaker keeps the TTS suite's own colours. The chat is amber, here and in the way back to it in the header.
export const CHAT_COLOR = "var(--aifred-accent-amber)";

export interface MenuEntry {
  to: string;
  icon: Component;
  label: string;
  color?: string;
}

const coreEntries: MenuEntry[] = [
  { to: "/", icon: MessageSquare, label: "nav_chat", color: CHAT_COLOR },
  { to: "/agents", icon: Bot, label: "nav_agents", color: "var(--aifred-user-name)" },
  { to: "/documents", icon: Folder, label: "doc_manager_title", color: "var(--aifred-accent-blue)" },
  { to: "/vision", icon: Eye, label: "nav_vision", color: "var(--aifred-accent-purple)" },
  { to: "/memory", icon: NotebookPen, label: "nav_memory", color: "var(--aifred-accent-success)" },
  { to: "/jobs", icon: Clock, label: "nav_jobs", color: "var(--aifred-primary)" },
  { to: "/audio", icon: TtsIcon, label: "nav_audio" },
  { to: "/maintenance", icon: Wrench, label: "nav_maintenance", color: "var(--aifred-accent-cyan)" },
  { to: "/settings", icon: Settings, label: "settings", color: "var(--aifred-accent-gold)" },
  { to: "/auctor", icon: Feather, label: "nav_auctor", color: "var(--aifred-accent-purple)" },
];

// The core's entries with each plugin page's entry after the one it names (or last).
export function withPluginEntries(entries: MenuEntry[], pages: PluginPart<PluginPage>[]): MenuEntry[] {
  const all = [...entries];
  for (const { part: page } of pages) {
    const { after, ...entry } = page.menu;
    const at = after === undefined ? all.length - 1 : all.findIndex((other) => other.to === after);
    if (at < 0) throw new Error(`menu entry of ${page.path}: no entry ${after} to follow`);
    all.splice(at + 1, 0, { to: page.path, ...entry });
  }
  return all;
}

export const menuEntries = withPluginEntries(coreEntries, pluginPages);

// The entry a path belongs to (a page with sub-paths, /vision/live, belongs to its entry).
export function entryOfPath(path: string): MenuEntry | undefined {
  return menuEntries.find((entry) => path === entry.to || (entry.to !== "/" && path.startsWith(`${entry.to}/`)));
}
