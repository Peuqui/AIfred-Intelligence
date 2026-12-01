// The narrator's voice on the engine the audio page shows: the row loads and changes it, the hint below the table is
// there while it is (both are this plugin's parts on the page, plugin.ts).
import type { components } from "@core/api/schema";
import { ref } from "vue";

export type NarratorVoice = components["schemas"]["NarratorVoice"];

export const narrator = ref<NarratorVoice | null>(null);
