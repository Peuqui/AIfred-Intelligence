// Vigilantia's helps (PluginHelp: the core's bulb and dialog show them): the overview of its levels, beside its tabs
// and its card in the chat, and the actions of the events tab.
import type { PluginHelp } from "@core/components/help/topics";
import { t } from "@core/i18n";
import CasusHelp from "./CasusHelp.vue";
import VigilantiaHelp from "./VigilantiaHelp.vue";

export const VIGILANTIA_HELP: PluginHelp = {
  title: () => t("vigilantia.vigilantia_help_title"), tooltip: () => t("vigilantia.vigilantia_help_tooltip"), body: VigilantiaHelp,
};
export const CASUS_HELP: PluginHelp = { title: () => t("vigilantia.casus_help_title"), tooltip: () => t("vigilantia.casus_help_tooltip"), body: CasusHelp };
