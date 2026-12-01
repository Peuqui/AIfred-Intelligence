// Vigilantia's parts of the interface (gathered by the core, frontend/src/lib/pluginFrontends.ts): its page with one
// address per tab (#/vigilantia/<tab>, so the live view also opens in a window of its own), while it is off only what
// it keeps about people to delete; its card in the chat's toolbar with the row the chat's help gives it; its models in
// the help on the models' lifecycle; its films in the chat's bubbles.
import { Eye } from "lucide-vue-next";
import type { PluginFrontend } from "@core/lib/pluginFrontends";
import ChatHelpRow from "./ChatHelpRow.vue";
import LifecycleSections from "./LifecycleSections.vue";
import VisionBadge from "./VisionBadge.vue";
import VisionStored from "./VisionStored.vue";
import VisionView from "./VisionView.vue";

const frontend: PluginFrontend = {
  pages: [{
    path: "/vigilantia",
    redirect: "/vigilantia/live",
    children: [{ path: ":tab", component: VisionView }],
    whileOff: VisionStored,
    menu: { icon: Eye, label: "vigilantia.nav_vision", color: "var(--aifred-accent-purple)", after: "/documents" },
  }],
  slots: { "chat-toolbar": VisionBadge, "chat-toolbar-help": ChatHelpRow, "model-lifecycle-sections": LifecycleSections },
  // Its burst films and recordings (camera_utils.FILMS_DIR, RECORDINGS_DIR under VIGILANTIA_URL).
  filmFolders: ["/_upload/vigilantia/films", "/_upload/vigilantia/recordings"],
};
export default frontend;
