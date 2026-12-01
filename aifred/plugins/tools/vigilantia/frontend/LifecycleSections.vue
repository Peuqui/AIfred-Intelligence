<script setup lang="ts">
// The models Vigilantia loads, first in the help on the models' lifecycle (PluginSlot "model-lifecycle-sections"; the
// help numbers the titles of class "model" and styles the sections): face recognition and person detection.
import { t } from "@core/i18n";

// Each section: title, a line of size and device (or none), what it does, what starts it (or none).
const SECTIONS = [
  [t("vigilantia.model_lifecycle_help_base_title"), t("vigilantia.model_lifecycle_help_base_size"), t("vigilantia.model_lifecycle_help_base_body"), t("vigilantia.model_lifecycle_help_base_triggers")],
  [t("vigilantia.model_lifecycle_help_person_title"), "", t("vigilantia.model_lifecycle_help_person_body"), ""],
];
</script>

<template>
  <section v-for="[title, size, body, triggers] in SECTIONS" :key="title">
    <h3 class="model">{{ title }}</h3>
    <p v-if="size" class="size">{{ size }}</p>
    <p>{{ body }}</p>
    <p v-if="triggers" class="triggers">{{ triggers }}</p>
  </section>
</template>
