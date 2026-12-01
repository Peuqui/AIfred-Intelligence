<script setup lang="ts">
// The row the chat's help gives the card in the chat's toolbar (PluginSlot "chat-toolbar-help"): the eye and the count.
import { Eye, EyeOff } from "lucide-vue-next";
import { t } from "@core/i18n";
</script>

<template>
  <dt><EyeOff :size="14" /> / <Eye :size="14" /></dt><dd>{{ t("vigilantia.chat_toolbar_help_vision") }}</dd>
</template>
