<script setup lang="ts">
// The user's sessions, the last used first: open, start a new one, delete one, or select several (or all) and delete
// them. On a wide window a column at the left of the chat, always open (lib/sessionsColumn.ts), else a drop-down above
// it that lies over the chat when open, so the chat does not move (Peuqui 29.11.2026); the switch between both shows
// only where the column is possible.
import { ChevronDown, ChevronRight, ListChecks, MessagesSquare, PanelLeft, PanelTop, RefreshCw, Trash2 } from "lucide-vue-next";
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { t, tCount } from "../i18n";
import { useSessionsColumn } from "../lib/sessionsColumn";
import { sessionListZoom } from "../lib/devicePrefs";
import { closeWhenBeside } from "../lib/dismiss";
import { useChat } from "../stores/chat";
import { useSessions } from "../stores/sessions";

const props = defineProps<{ current: string | null }>();
// The open chat counts what it shows itself: a click on a bubble changes its "new" here at once, not only when the
// server's list comes back (as Agent-Orc does).
const chat = useChat();
const unreadOf = (session: { session_id: string; unread: number }): number =>
  session.session_id === props.current && chat.sessionId === props.current ? chat.unread : session.unread;
const emit = defineEmits<{ open: [sessionId: string]; create: []; remove: [sessionIds: string[]] }>();
const sessions = useSessions();
const column = useSessionsColumn();
const opened = ref(false); // the drop-down closed at first, as the Reflex accordion was
const open = computed(() => column.shown.value || opened.value);
// The drop-down closes like a small window: a tap beside it, or Escape.
const box = ref<HTMLElement | null>(null);
closeWhenBeside(opened, box);
// The drop-down reaches down to the window's lower edge (Peuqui 29.11.2026, not a fixed share of the screen): the room
// from where it begins, in its own pixels (the interface's zoom out: what the screen shows of its height against its
// height). Measured when it opens, and anew when the window changes or something scrolls under it.
const panel = ref<HTMLElement | null>(null);
const panelRoom = ref<number | null>(null);
function fitPanel(): void {
  const element = panel.value;
  if (!element) return;
  const shown = element.getBoundingClientRect();
  panelRoom.value = (window.innerHeight - shown.top) / (shown.height / element.offsetHeight);
}
function followWindow(on: boolean): void {
  if (on) {
    window.addEventListener("resize", fitPanel);
    document.addEventListener("scroll", fitPanel, { capture: true, passive: true });
  } else {
    window.removeEventListener("resize", fitPanel);
    document.removeEventListener("scroll", fitPanel, { capture: true });
  }
}
const dropDown = computed(() => opened.value && !column.shown.value);
watch(dropDown, async (on) => {
  followWindow(on);
  if (on) {
    await nextTick();
    fitPanel();
  }
});
onBeforeUnmount(() => followWindow(false));
// A channel's session is titled "<channel name> <room> · <route>" (lib/message_processor.open_routed_session): the
// channel shows as its emoji in front, so the title's own beginning does not repeat it and two lines suffice for the
// part that tells the chats apart. The stored title stays whole.
function shownTitle(session: { title: string | null; channel_label: string }): string {
  const title = session.title ?? "";
  const prefix = `${session.channel_label} `;
  return session.channel_label && title.startsWith(prefix) ? title.slice(prefix.length) : title;
}
const selecting = ref(false);
const chosen = ref<string[]>([]);

// A chosen chat or a new one closes the drop-down (in the column there is nothing to close): the chat shows.
function openSession(sessionId: string): void {
  emit("open", sessionId);
  opened.value = false;
}

function createSession(): void {
  emit("create");
  opened.value = false;
}

function toggleSelecting(): void {
  selecting.value = !selecting.value;
  chosen.value = [];
}

function removeChosen(): void {
  emit("remove", chosen.value);
  chosen.value = [];
}

function removeAll(): void {
  if (window.confirm(t("delete_all_chats_confirm"))) emit("remove", sessions.list.map((session) => session.session_id));
  chosen.value = [];
}
</script>

<template>
  <nav ref="box" class="sessions" :class="{ column: column.shown.value }">
    <header>
      <span v-if="column.shown.value" class="toggle"><MessagesSquare :size="16" /> {{ t("saved_chats") }} <span class="count">{{ sessions.list.length }}</span></span>
      <button v-else class="toggle" :aria-expanded="opened" @click="opened = !opened">
        <ChevronDown v-if="opened" :size="16" /><ChevronRight v-else :size="16" /> <MessagesSquare :size="16" /> {{ t("saved_chats") }} <span class="count">{{ sessions.list.length }}</span>
      </button>
      <button
        v-if="column.possible.value"
        class="placement"
        :title="column.shown.value ? t('sessions_place_above') : t('sessions_place_column')"
        :aria-label="column.shown.value ? t('sessions_place_above') : t('sessions_place_column')"
        @click="column.toggle"
      >
        <PanelTop v-if="column.shown.value" :size="16" /><PanelLeft v-else :size="16" />
      </button>
      <button class="reload" :title="t('sessions_reload')" :aria-label="t('sessions_reload')" @click="sessions.refresh()">
        <RefreshCw :size="16" />
      </button>
      <button class="new" @click="createSession">＋ {{ t("new_chat") }}</button>
    </header>
    <div v-if="open" ref="panel" class="panel" :style="dropDown && panelRoom !== null ? { '--panel-room': `${panelRoom}px` } : undefined">
    <!-- The choosing of chats in a row of its own, as soon as the list is open; its buttons (and the boxes at the chats)
         only while choosing: without boxes they would have nothing to act on (Peuqui 09.11.2026). -->
    <div v-if="sessions.list.length" class="bulk">
      <button class="select" :class="{ on: selecting }" :title="selecting ? t('sessions_select_done') : t('sessions_select')" @click="toggleSelecting"><ListChecks :size="16" /></button>
      <template v-if="selecting">
        <button @click="chosen = sessions.list.map((session) => session.session_id)">{{ t("select_all") }}</button>
        <button :disabled="!chosen.length" @click="removeChosen">{{ t("delete_selected") }} ({{ chosen.length }})</button>
        <button class="danger" @click="removeAll">{{ t("delete_all") }}</button>
      </template>
    </div>
    <p v-if="!sessions.list.length" class="empty">{{ t("no_saved_chats") }}</p>
    <ul :style="{ '--session-list-zoom': sessionListZoom / 100 }">
      <li v-for="session in sessions.list" :key="session.session_id" :class="{ active: session.session_id === current }">
        <input v-if="selecting" v-model="chosen" type="checkbox" :value="session.session_id" class="pick" />
        <button class="entry" :title="session.title ?? undefined" @click="openSession(session.session_id)">
          <span class="title"><span v-if="session.channel" class="channel" role="img" :aria-label="session.channel_label" :title="session.channel_label">{{ session.channel_emoji }}</span><span class="name clamped">{{ shownTitle(session) || t("untitled_chat") }}</span><span v-if="unreadOf(session)" class="unread" role="img" :aria-label="tCount('session_unread', unreadOf(session))" /></span>
          <span class="meta">{{ session.last_message_display }} · {{ session.message_count }}</span>
        </button>
        <button v-if="!selecting" class="remove" :title="t('delete_chat')" @click="emit('remove', [session.session_id])"><Trash2 :size="16" /></button>
      </li>
    </ul>
    </div>
  </nav>
</template>

<style scoped>
.sessions { position: relative; display: flex; flex-direction: column; gap: 8px; min-width: 0; padding: 8px 12px; border: 1px solid var(--aifred-border); border-radius: 8px; background: var(--aifred-card-bg); }
/* The whole bar up to „New chat“ opens and closes the list, not only its words. */
.toggle { flex: 1; align-self: stretch; background: none; border: none; color: inherit; cursor: pointer; font: inherit; font-weight: 600; padding: 4px 0; text-align: left; }
/* What opens under the head: the choosing row and the list, which scrolls by itself and keeps the finger, so the page
   with the chat does not move along (Peuqui 29.11.2026). */
.panel { display: flex; flex-direction: column; gap: 8px; min-height: 0; }
/* Above the chat (the phone, or a window where it was put above) a drop-down that lies over the chat instead of pushing
   it down; bounded by the room down to the window's lower edge (--panel-room, measured), less the margin the column
   keeps too, since a box that keeps the finger without a bound let neither it nor the page move (as the pages on
   25.11.). Above the sticking question (z-index 3) and the button "N new" (4). */
.sessions:not(.column) .panel {
  position: absolute; top: calc(100% + 4px); left: 0; right: 0; z-index: 20;
  box-sizing: border-box; max-height: calc(var(--panel-room) - 12px);
  padding: 8px 12px; background: var(--aifred-card-bg); border: 1px solid var(--aifred-border-light); border-radius: 8px;
  box-shadow: 0 8px 24px var(--aifred-page-bg);
}
/* In the column the list fills its height. */
.sessions.column { box-sizing: border-box; overflow: hidden; }
.sessions.column .panel { flex: 1; }
/* The column is narrow: the title on a line of its own, the switch and „New chat“ below it on the right. */
.sessions.column header { flex-wrap: wrap; }
.sessions.column .toggle { flex-basis: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sessions.column .placement { margin-left: auto; }
.reload:hover { color: var(--aifred-primary); --icon-own: currentColor; }
.placement, .reload { display: inline-flex; align-items: center; background: none; border: none; padding: 2px; color: var(--aifred-text-secondary); cursor: pointer; }
.count { margin-left: 6px; font-weight: 400; color: var(--aifred-text-muted); }
header { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-weight: 600; }
.new, .remove, .entry { background: none; border: none; color: inherit; cursor: pointer; font: inherit; }
.new { color: var(--aifred-primary); }
.bulk { display: flex; flex-wrap: wrap; gap: 6px; }
.bulk button { font-size: var(--text-small); padding: 2px 8px; }
.bulk .select.on { border-color: var(--aifred-primary); color: var(--aifred-primary); --icon-own: currentColor; }
.pick { accent-color: var(--aifred-primary); margin-left: 6px; }
ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 2px; flex: 0 1 auto; min-height: 0; overflow-y: auto; overscroll-behavior: contain; }
/* The list's own text size (the menu's "chat list"): only the entries scale, the box keeps its width and its scrolling, so
   a smaller size shows more of each title and more entries. Zoom rather than font-size: the icons and paddings are px.
   The interface's size, which the whole panel carries, is taken out again, as the console does. */
li { display: flex; align-items: center; border-radius: 6px; zoom: calc(var(--session-list-zoom) / var(--ui-zoom)); }
li.active, li:hover { background: var(--aifred-input-bg); }
.entry { flex: 1; min-width: 0; text-align: left; padding: 6px 8px; display: flex; flex-direction: column; }
.title { display: flex; align-items: center; gap: 8px; min-width: 0; }
/* A long title (a channel's room and route) breaks over two lines before it ends in an ellipsis; a word longer than the
   narrow phone's line breaks too instead of widening the list. */
.name { min-width: 0; overflow: hidden; overflow-wrap: anywhere; }
.name.clamped { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
.channel { flex: none; }
/* Unread answers in the chat: a dot in the green of the read line, beside the title so that a long one does not cut it
   off (Peuqui 28.11.2026: smaller than "N new"). It stays until the last answer is read. */
.unread { flex: none; width: 8px; height: 8px; border-radius: 50%; background: var(--aifred-accent-success); }
.meta { font-size: var(--text-small); color: var(--aifred-text-muted); }
.remove { opacity: 0.5; padding: 4px 8px; }
.remove:hover { opacity: 1; }
.empty { color: var(--aifred-text-muted); font-size: var(--text-small); }
</style>
