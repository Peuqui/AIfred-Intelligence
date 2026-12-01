<script setup lang="ts">
// One section of the help on the models' lifecycle: its title, a line of size and backend (or none), what it does, what
// starts it (or none). A model's section is `numbered`: the help around it (LifecycleHelp.vue, counter "model") counts
// the models, a plugin's among them; a plugin's part (PluginSlot "model-lifecycle-sections") uses this component too.
defineProps<{ title: string; size?: string; body: string; triggers?: string; numbered?: boolean }>();
</script>

<template>
  <section>
    <h3 :class="{ numbered }">{{ title }}</h3>
    <p v-if="size" class="size">{{ size }}</p>
    <p>{{ body }}</p>
    <p v-if="triggers" class="triggers">{{ triggers }}</p>
  </section>
</template>

<style scoped>
section { padding-top: 10px; border-top: 1px solid var(--aifred-border); }
h3 { margin: 0 0 4px; font-size: 0.95rem; color: var(--aifred-accent-gold); }
h3.numbered::before { counter-increment: model; content: counter(model) ". "; }
p { margin: 0 0 4px; font-size: 0.9rem; }
.size { font-family: monospace; font-size: 0.8rem; color: var(--aifred-text-secondary); }
.triggers { color: var(--aifred-text-secondary); }
</style>
