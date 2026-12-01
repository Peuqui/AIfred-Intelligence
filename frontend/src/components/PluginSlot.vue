<script setup lang="ts">
// A named place on a core page where plugins put a part of their own (lib/pluginFrontends.ts). The page names only the
// place; a part shows only while its plugin is on and follows the switch live. The place's attributes go to every part.
import { computed } from "vue";
import { type SlotName, slotParts } from "../lib/pluginFrontends";
import { usePlugins } from "../stores/plugins";

defineOptions({ inheritAttrs: false });
const props = defineProps<{ name: SlotName }>();
const plugins = usePlugins();
const shown = computed(() => slotParts(props.name).filter((part) => plugins.toolOn(part.plugin)));
</script>

<template>
  <component :is="part.part" v-for="part in shown" :key="part.plugin" v-bind="$attrs" />
</template>
