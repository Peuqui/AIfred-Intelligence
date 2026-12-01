// The helps of the page (until 08.11.2026 the help modals of Reflex): each topic's title and the tooltip of its 💡. A
// plugin brings its own help from its folder (PluginHelp, with its body); the same button and dialog show it.
import type { Component, InjectionKey } from "vue";
import { t } from "../../i18n";

export type HelpTopic = "chat" | "debate" | "thinking" | "lifecycle" | "vigilantia" | "casus";

export interface HelpTexts {
  title: () => string;
  tooltip: () => string;
}

// A plugin's help: its texts and its body, all of the plugin's folder (the core names none of them).
export interface PluginHelp extends HelpTexts {
  body: Component;
}

export type Help = HelpTopic | PluginHelp;

export const HELP_TOPICS: Record<HelpTopic, HelpTexts> = {
  chat: { title: () => t("chat_toolbar_help_title"), tooltip: () => t("chat_toolbar_help_tooltip") },
  debate: { title: () => t("multi_agent_help_title"), tooltip: () => t("discussion_mode_tooltip") },
  thinking: { title: () => t("reasoning_thinking_help_title"), tooltip: () => t("reasoning_thinking_help_lightbulb_tooltip") },
  lifecycle: { title: () => t("model_lifecycle_help_title"), tooltip: () => t("model_lifecycle_help_tooltip") },
  vigilantia: { title: () => t("vigilantia_help_title"), tooltip: () => t("vigilantia_help_tooltip") },
  casus: { title: () => t("casus_help_title"), tooltip: () => t("casus_help_tooltip") },
};

export function helpTexts(help: Help): HelpTexts {
  return typeof help === "string" ? HELP_TOPICS[help] : help;
}

// A help that leads to another shows it in the same dialog (HelpDialog provides it).
export const OPEN_HELP: InjectionKey<(help: Help) => void> = Symbol("open help");
