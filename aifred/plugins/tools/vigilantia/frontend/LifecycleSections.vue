<script setup lang="ts">
// The models Vigilantia loads, first in the help on the models' lifecycle (PluginSlot "model-lifecycle-sections"), as
// the core's sections (LifecycleSection, numbered among the models): face recognition and person detection.
import LifecycleSection from "@core/components/help/LifecycleSection.vue";
import { t } from "@core/i18n";
</script>

<template>
  <LifecycleSection
    numbered
    :title="t('vigilantia.model_lifecycle_help_base_title')"
    :size="t('vigilantia.model_lifecycle_help_base_size')"
    :body="t('vigilantia.model_lifecycle_help_base_body')"
    :triggers="t('vigilantia.model_lifecycle_help_base_triggers')"
  />
  <LifecycleSection numbered :title="t('vigilantia.model_lifecycle_help_person_title')" :body="t('vigilantia.model_lifecycle_help_person_body')" />
</template>
