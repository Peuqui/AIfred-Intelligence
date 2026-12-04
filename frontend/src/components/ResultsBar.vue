<script setup lang="ts">
// The files of the whole session, in a bar of its own above the input field: while a long turn builds a page one opens the
// half-finished result from here, without looking for it in the chat. Folded it shows the number of files and the page
// changed last as a link; unfolded the pages (newest first), a thin line, the other files. Shown only when the session has files.
// A file a tab cannot show (STEP, GLB, a script) is saved with ⬇ instead of opening a tab that only downloads it.
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { tCount } from "../i18n";
import { resultsOpen } from "../lib/devicePrefs";
import { agoText, latestResult, linkAttributes, linkMark, sortResults } from "../lib/resultFiles";
import { useChat } from "../stores/chat";

const chat = useChat();
const sorted = computed(() => sortResults(chat.sessionFiles.values()));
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
        <span class="arrow" aria-hidden="true">{{ resultsOpen ? "▾" : "▸" }}</span>{{ tCount("results_files", count) }}
      </button>
      <a class="link latest" v-bind="linkAttributes(latest)">{{ latest.path }}<span class="mark" aria-hidden="true">{{ linkMark(latest) }}</span></a>
      <span class="age">{{ agoText(latest.changed_at, now) }}</span>
    </div>
    <ul v-if="resultsOpen" class="list">
      <li v-for="file in sorted.pages" :key="file.path">
        <a class="link" v-bind="linkAttributes(file)">{{ file.path }}<span class="mark" aria-hidden="true">{{ linkMark(file) }}</span></a>
        <span class="age">{{ agoText(file.changed_at, now) }}</span>
      </li>
      <li v-if="sorted.pages.length && sorted.others.length" class="rule" role="separator" />
      <li v-for="file in sorted.others" :key="file.path">
        <a class="link" v-bind="linkAttributes(file)">{{ file.path }}<span class="mark" aria-hidden="true">{{ linkMark(file) }}</span></a>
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
.arrow { display: inline-block; width: 1.3em; }
.link { color: var(--aifred-radix-blue-text); text-decoration: none; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.link:hover { text-decoration: underline; }
.latest { display: inline-flex; align-items: center; min-height: 2.75em; max-width: 55%; }
/* A margin, not a space: the head's link is a flex box, which drops a space at the start of its item. */
.mark { margin-left: 0.3em; }
.age { color: var(--aifred-text-muted); white-space: nowrap; }
.list { list-style: none; margin: 0; padding: 0.2em 0.8em 0.4em; max-height: 9em; overflow-y: auto; border-top: 1px solid var(--aifred-border); }
.list li { display: flex; justify-content: space-between; align-items: center; gap: 0.8em; min-height: 2em; }
.list .link { min-width: 0; }
.rule { min-height: 0; border-top: 1px solid var(--aifred-border); margin: 0.2em 0; }
</style>
