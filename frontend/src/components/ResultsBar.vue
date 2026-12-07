<script setup lang="ts">
// The files of the whole session, in a bar of its own above the input field: while a long turn builds a page one opens the
// half-finished result from here, without looking for it in the chat. Folded it shows the number of files and the entry of
// the session (marked with its word), else the page changed last, as a link; unfolded the entry first, then the pages (newest
// first), a thin line, the other files. Shown only when the session has files.
// A file a tab cannot show (STEP, GLB, a script) is saved (Download icon) instead of opening a tab that only downloads it.
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { t, tCount } from "../i18n";
import { resultsOpen } from "../lib/devicePrefs";
import { Download, ExternalLink } from "lucide-vue-next";
import { agoText, latestResult, linkAttributes, sortResults } from "../lib/resultFiles";
import { useChat } from "../stores/chat";

const chat = useChat();
const sorted = computed(() => sortResults(chat.sessionFiles.values(), chat.sessionEntry));
const latest = computed(() => latestResult(sorted.value));
const count = computed(() => chat.sessionFiles.size);

// The ages move on while nothing else changes.
const now = ref(Date.now() / 1000);
let clock: number | undefined;
onMounted(() => (clock = window.setInterval(() => (now.value = Date.now() / 1000), 30000)));
onBeforeUnmount(() => window.clearInterval(clock));
</script>

<template>
  <section v-if="latest" class="results">
    <div class="head">
      <button type="button" class="toggle" :aria-expanded="resultsOpen" @click="resultsOpen = !resultsOpen">
        <span class="fold-chevron" :class="{ open: resultsOpen }" aria-hidden="true" />{{ tCount("results_files", count) }}
      </button>
      <a class="link latest" v-bind="linkAttributes(latest)"><span v-if="latest === sorted.entry" class="entry-word">{{ t("results_entry") }}</span><span class="name">{{ latest.path }}</span><span class="mark" aria-hidden="true"><component :is="latest.opens ? ExternalLink : Download" :size="15" :stroke-width="2.25" /></span></a>
      <span class="age">{{ agoText(latest.changed_at, now) }}</span>
    </div>
    <ul v-if="resultsOpen" class="list">
      <li v-if="sorted.entry" class="entry">
        <a class="link" v-bind="linkAttributes(sorted.entry)"><span class="entry-word">{{ t("results_entry") }}</span><span class="name">{{ sorted.entry.path }}</span><span class="mark" aria-hidden="true"><component :is="sorted.entry.opens ? ExternalLink : Download" :size="15" :stroke-width="2.25" /></span></a>
        <span class="age">{{ agoText(sorted.entry.changed_at, now) }}</span>
      </li>
      <li v-for="file in sorted.pages" :key="file.path">
        <a class="link" v-bind="linkAttributes(file)"><span class="name">{{ file.path }}</span><span class="mark" aria-hidden="true"><component :is="file.opens ? ExternalLink : Download" :size="15" :stroke-width="2.25" /></span></a>
        <span class="age">{{ agoText(file.changed_at, now) }}</span>
      </li>
      <li v-if="sorted.pages.length && sorted.others.length" class="rule" role="separator" />
      <li v-for="file in sorted.others" :key="file.path">
        <a class="link" v-bind="linkAttributes(file)"><span class="name">{{ file.path }}</span><span class="mark" aria-hidden="true"><component :is="file.opens ? ExternalLink : Download" :size="15" :stroke-width="2.25" /></span></a>
        <span class="age">{{ agoText(file.changed_at, now) }}</span>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.results { border: 1px solid var(--aifred-border); border-radius: 6px; background: var(--aifred-card-bg); font-size: var(--text-small); }
.head { display: flex; align-items: center; gap: 0.8em; padding-right: 0.8em; }
/* The whole free width of the head folds and unfolds; both parts are at least a finger high. */
.toggle {
  flex: 1 1 auto; min-height: 2.75em; padding: 0 0.8em; border: 0; background: none; color: var(--aifred-text-primary);
  text-align: left; cursor: pointer; white-space: nowrap;
}
/* The name shortens with … at the end; the icon (ExternalLink or Download) is a small button behind it (Peuqui 04.12.2026: the bare sign was hard to
   hit, by mouse and more so by finger), small enough to keep the height of a row. The whole link stays the target. */
.link { display: inline-flex; align-items: center; min-width: 0; color: var(--aifred-radix-blue-text); text-decoration: none; }
.name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.link:hover .name { text-decoration: underline; }
.mark {
  display: inline-flex; align-items: center; justify-content: center; flex: none; min-width: 1.9em; height: 1.6em;
  margin-left: 0.5em; border: 1px solid color-mix(in srgb, var(--aifred-primary) 55%, transparent); border-radius: 5px;
  background: var(--aifred-primary-bg); color: var(--aifred-primary); --icon-own: currentColor;
}
/* AIfred's orange, as everything to press (Peuqui 04.12.2026), the icon too (--icon-own, controls.css); on hover filled. */
.link:hover .mark { background: var(--aifred-primary); color: var(--aifred-text-on-accent); }
.latest { min-height: 2.75em; max-width: 55%; }
/* The word of the entry stands before its name (visible text, no tooltip: a touch screen has no hover). */
.entry-word { flex: none; margin-right: 0.5em; padding: 0 0.4em; border-radius: 4px; background: var(--aifred-primary-bg); color: var(--aifred-primary); }
.age { color: var(--aifred-text-muted); white-space: nowrap; }
.list { list-style: none; margin: 0; padding: 0.2em 0.8em 0.4em; max-height: 9em; overflow-y: auto; border-top: 1px solid var(--aifred-border); }
.list li { display: flex; justify-content: space-between; align-items: center; gap: 0.8em; min-height: 2em; }
.list .rule { min-height: 0; border-top: 1px solid var(--aifred-border); margin: 0.2em 0; }
</style>
