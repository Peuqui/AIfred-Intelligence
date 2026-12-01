// The player's part of the audio page (gathered by the core, frontend/src/lib/pluginFrontends.ts): the box with its
// sources and the sandbox, a section of its own on the page.
import type { PluginFrontend } from "@core/lib/pluginFrontends";
import AudioSources from "./AudioSources.vue";

const frontend: PluginFrontend = { slots: { "audio-sections": AudioSources } };
export default frontend;
