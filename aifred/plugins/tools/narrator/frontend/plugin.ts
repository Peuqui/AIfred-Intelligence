// The narrator's parts on the audio page (gathered by the core, frontend/src/lib/pluginFrontends.ts): its row in the
// voice table and the hint below the table.
import type { PluginFrontend } from "@core/lib/pluginFrontends";
import VoiceHint from "./VoiceHint.vue";
import VoiceRow from "./VoiceRow.vue";

const frontend: PluginFrontend = { slots: { "audio-voice-rows": VoiceRow, "audio-voice-hints": VoiceHint } };
export default frontend;
