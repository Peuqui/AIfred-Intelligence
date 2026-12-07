// The open session: its history, the turn that runs, its debug lines. The server is the truth;
// this store only follows its event stream (src/api/events.ts) and sends commands.
import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { ApiError, api } from "../api/client";
import { RESOURCES, followSession } from "../api/events";
import type {
  ChatEntry,
  ChatExported,
  CropBox,
  DictatedTextResult,
  DictationAccepted,
  LocalHoldStatus,
  MessageAccepted,
  ResultFile,
  ServiceSnapshot,
  SessionConfig,
  SessionConfigUpdate,
  SessionDetail,
  SessionRemembered,
  UploadedImage,
} from "../api/types";
import { t } from "../i18n";
import * as media from "../lib/media";
import { resourceChanged, resourceOfKind } from "../lib/resourceChanges";
import { withConfigChanges } from "../lib/sessionConfig";
import * as speech from "../lib/speech";
import { unreadCount } from "../lib/unread";
import type { TurnPhase } from "../lib/turnProgress";
import { type HubNotice, useHubNotice } from "./hubNotice";
import { useServiceStatus } from "./serviceStatus";
import { useSessions } from "./sessions";

interface Streaming {
  agent: string;
  displayName: string;
  emoji: string;
  text: string;
}


export const useChat = defineStore("chat", () => {
  const sessionId = ref<string | null>(null);
  const title = ref<string | null>(null);
  const history = ref<ChatEntry[]>([]);
  const debugLines = ref<string[]>([]);
  const config = ref<SessionConfig>({
    active_agent: "aifred", multi_agent_mode: "standard", symposion_agents: [], incognito: false, interjections: true, debate_seats: {},
  });
  const running = ref(false);
  const streaming = ref<Streaming | null>(null);
  // The line of the tool call in flight; a complete call leaves its note in the streamed text instead (turn_service).
  const toolStatus = ref("");
  // The files the answer being written has put into the documents so far (turn_files): the same list as the one the saved
  // bubble ends with, as markup (the server builds it) and as the entries (path, url, changed_at) for whatever else shows them.
  // Every file of the session in the documents, by path (the bar of results above the input field): from the opened
  // session, then the files of each turn_files and each saved bubble; a deleted one leaves.
  const sessionFiles = ref<Map<string, ResultFile>>(new Map());
  // The entry of the session (set_entry_file, a path in the documents): the file the bar opens first; null: none. Its
  // file is in sessionFiles as long as it is there (session_entry brings it along).
  const sessionEntry = ref<string | null>(null);
  // What the turn does while it has no text (turn_phase); null: no phase reported.
  const phase = ref<TurnPhase | null>(null);
  const notice = ref("");
  // What an action of the chat's toolbar reports (not a warning): "Merken".
  const info = ref("");
  const remembering = ref(false);
  const queued = ref<string[]>([]);
  // Images uploaded for the next message (they sit in the session's upload folder until it is sent).
  const pendingImages = ref<UploadedImage[]>([]);
  const uploading = ref(false);
  // The text in the input field; a dictation in edit mode lands here.
  const draft = ref("");
  // Dictations this tab sent that are not finished yet: only this tab asks their questions and
  // takes their text into its input field.
  const dictations = ref<string[]>([]);
  // Counts the dictated texts put into the input field: the field takes the focus for each (ChatInput).
  const dictationsLanded = ref(0);
  // The bubble (its timestamp) whose reading this tab asked for and that has not sounded yet: its button turns meanwhile,
  // so a second click is not needed. Over with the first part of the reading, a notice (the reading failed) or a stop.
  const readingRequested = ref<string | null>(null);
  // Every reply of the session is being read into new audio (its button is off meanwhile).
  const regenerating = ref(false);
  // The timestamp of the last bubble read ("" = none); the server keeps it and it only moves forward. The answers after it
  // are unread (lib/unread.ts).
  const readUntil = ref("");
  const unread = computed(() => unreadCount(history.value, readUntil.value));
  let source: EventSource | null = null;
  media.onQueueEnd(() => void mediaControl("ended"));
  // A bubble read aloud by its own buttons, to its end, counts as read.
  speech.onFinished((timestamp) => void markRead(timestamp));

  async function open(id: string): Promise<void> {
    speech.stop(); // the other session's reading goes on for its other tabs, not here
    speech.forget();
    await load(id);
    notice.value = "";
    info.value = "";
    queued.value = [];
    pendingImages.value = [];
    draft.value = "";
    dictations.value = [];
    readingRequested.value = null;
  }

  // The session as the server has it, and its event stream from there on. Also when the stream says it may have
  // missed events (``resync``: a new turn emptied the replay, or the server started anew): what the user is
  // typing, attaching or dictating stays.
  async function load(id: string): Promise<void> {
    source?.close();
    const detail = await api<SessionDetail>(`sessions/${id}`);
    sessionId.value = id;
    title.value = detail.title ?? null;
    history.value = detail.chat_history;
    sessionFiles.value = new Map(detail.files.map((file) => [file.path, file]));
    sessionEntry.value = detail.entry;
    readUntil.value = detail.read_until;
    const lastSpoken = [...detail.chat_history].reverse().find((entry) => entry.metadata?.audio_urls?.length || entry.metadata?.browser_speech?.length);
    speech.keep(lastSpoken?.metadata?.audio_urls ?? [], lastSpoken?.metadata?.browser_speech ?? []);
    debugLines.value = detail.debug_messages;
    config.value = detail.config;
    running.value = detail.running;
    regenerating.value = detail.speech_regenerating;
    streaming.value = null;
    toolStatus.value = "";
    phase.value = null;
    // A turn that runs now: the answer so far (the stream sent it before this page asked) is handled like events that arrive.
    for (const event of detail.live_events) handle(event.kind, event.data);
    source = followSession(id, detail.last_event_id, handle);
  }

  // The session the user works in: the newest, or a new one when there is none. Opened once per login, on whatever page the
  // user lands: its event stream also carries the changes of the lists the other pages show (lib/resourceChanges.ts).
  async function openLatest(): Promise<void> {
    const sessions = useSessions();
    await sessions.refresh();
    const latest = sessions.list[0];
    await open(latest ? latest.session_id : await sessions.create());
  }

  // The page may have missed what the server pushes only on change (it started anew, the stream ended, the user was on
  // another device): the status line, every list and the open session are read anew. A page that comes back to the front
  // calls it too (App.vue); the second call of the focus events that arrive together is skipped.
  const RESYNC_MIN_GAP_MS = 2000;
  let resyncedAt = -Infinity;
  function resync(): void {
    if (performance.now() - resyncedAt < RESYNC_MIN_GAP_MS) return;
    resyncedAt = performance.now();
    void useServiceStatus().fetch(false);
    RESOURCES.forEach(resourceChanged);
    if (sessionId.value) void load(sessionId.value);
  }

  function close(): void {
    source?.close();
    speech.stop();
    speech.forget();
    source = null;
    sessionId.value = null;
  }

  function changeSessionFiles(written: ResultFile[], deleted: string[]): void {
    const files = new Map(sessionFiles.value);
    for (const file of written) files.set(file.path, file);
    for (const path of deleted) files.delete(path);
    sessionFiles.value = files;
  }

  function handle(kind: string, data: Record<string, unknown>): void {
    const resource = resourceOfKind(kind);
    if (resource) return resourceChanged(resource);   // a list the server changed: its store loads it anew
    switch (kind) {
      case "turn_started":
        running.value = true;
        phase.value = null;
        notice.value = "";
        info.value = "";
        queued.value = queued.value.slice(1);
        history.value = [...history.value, data.user_entry as ChatEntry];
        break;
      case "message_queued":
        queued.value = [...queued.value, String(data.text)];
        break;
      case "message_interjected":
        // The oldest waiting message reached the working agent between two tool rounds: it shows in the history at once,
        // the answer being written goes on below it.
        queued.value = queued.value.slice(1);
        history.value = [...history.value, data.entry as ChatEntry];
        break;
      case "agent_started":
        streaming.value = {
          agent: String(data.agent),
          displayName: String(data.display_name),
          emoji: String(data.emoji),
          text: "",
        };
        break;
      case "token":
        if (streaming.value) streaming.value.text += String(data.text);
        break;
      case "tool_status":
        toolStatus.value = String(data.text);
        break;
      case "turn_files":
        changeSessionFiles(data.files as ResultFile[], data.deleted as string[]);
        break;
      case "session_entry":
        sessionEntry.value = data.entry as string | null;
        if (data.file) changeSessionFiles([data.file as ResultFile], []);
        break;
      case "turn_phase":
        phase.value = data.phase ? (data as unknown as TurnPhase) : null;
        break;
      case "message_added": {
        const added = data.entry as ChatEntry;
        // A page that opened after the bubble was saved but before this event has it from the file already (the
        // timestamp names a bubble, as in message_updated).
        const known = history.value.some((old) => old.role === added.role && old.timestamp === added.timestamp);
        if (!known) history.value = [...history.value, added];
        changeSessionFiles(added.files ?? [], []);
        // A bubble from outside the turn (an alert, a job's part) leaves a running answer as it is.
        if (data.ends_turn !== false) {
          streaming.value = null;
          toolStatus.value = "";
        }
        break;
      }
      case "message_updated": {
        // The bubble with what was spoken of it, once its reading is over.
        const entry = data.entry as ChatEntry;
        history.value = history.value.map((old) => (old.role === entry.role && old.timestamp === entry.timestamp ? entry : old));
        // The player offers the reading that was spoken last (again, rewound), also when it has ended.
        if (entry.metadata?.audio_urls?.length || entry.metadata?.browser_speech?.length) {
          speech.keep(entry.metadata.audio_urls ?? [], entry.metadata.browser_speech ?? []);
        }
        break;
      }
      case "resync":
        resync();
        break;
      case "history_replaced":
        history.value = data.chat_history as ChatEntry[];
        break;
      case "read_until":
        if (String(data.timestamp) > readUntil.value) readUntil.value = String(data.timestamp);
        break;
      case "chat_cleared":
        history.value = [];
        // The entry stays with the session (clear_chat keeps it): its file stays in the bar.
        sessionFiles.value = new Map([...sessionFiles.value].filter(([path]) => path === sessionEntry.value));
        readUntil.value = "";
        debugLines.value = [];
        queued.value = [];
        pendingImages.value = [];
        streaming.value = null;
        toolStatus.value = "";
        phase.value = null;
        notice.value = "";
        info.value = "";
        title.value = "";
        void useSessions().refresh();
        break;
      case "session_config":
        // While this tab's own changes are on their way, the last of them brings the state (configure).
        if (!changesOnTheirWay) config.value = data as unknown as SessionConfig;
        break;
      case "session_title":
        title.value = String(data.title);
        if (sessionId.value) useSessions().retitle(sessionId.value, title.value);
        break;
      case "turn_rejected":
        notice.value = String(data.message);
        break;
      case "notice":
        notice.value = String(data.text);
        readingRequested.value = null;
        break;
      case "tts":
      case "tts_pause":
      case "tts_speak":
        // The reading a bubble's button asked for: it belongs to that bubble (read when heard to its end).
        if (readingRequested.value) speech.claim(readingRequested.value);
        readingRequested.value = null;
        speech.enqueue(kind, data);
        break;
      case "tts_end":
        speech.ended();
        break;
      case "stop":
        speech.stop();
        media.stop();
        break;
      case "media":
        media.handle(kind, data);   // its control_path steers the session that started it, also from another one
        break;
      case "pause":
      case "resume":
      case "seek":
      case "speed":
        media.handle(kind, data);
        break;
      case "speech_regenerating":
        regenerating.value = Boolean(data.running);
        break;
      case "dictation_question":
        if (dictations.value.includes(String(data.job_id))) void answerDictation(String(data.job_id), String(data.text));
        break;
      case "dictation_text":
        if (dictations.value.includes(String(data.job_id))) appendDictated(String(data.text));
        break;
      case "dictation_finished":
        dictations.value = dictations.value.filter((job) => job !== String(data.job_id));
        break;
      case "turn_finished":
        running.value = false;
        streaming.value = null;
        toolStatus.value = "";
        phase.value = null;
        void useSessions().refresh();
        break;
      case "debug":
        debugLines.value = [...debugLines.value, String(data.line)];
        break;
      case "hub_notification":
        // A channel's message: the hint, and the session list (a channel may have made a session).
        useHubNotice().receive(data as unknown as HubNotice);
        void useSessions().refresh();
        break;
      case "service_status":
        useServiceStatus().receive(data as unknown as ServiceSnapshot);
        break;
      case "local_hold":
        useServiceStatus().receiveLocalHold(data as unknown as LocalHoldStatus);
        break;
    }
  }

  // True when the server took the message; a refusal is shown like the other actions' (before, it went unseen).
  async function send(text: string): Promise<boolean> {
    if (!sessionId.value) return false;
    const images = pendingImages.value.map((image) => image.url);
    try {
      await api<MessageAccepted>(`sessions/${sessionId.value}/messages`, {
        method: "POST",
        body: JSON.stringify({ text, images }),
      });
    } catch (error) {
      notice.value = error instanceof ApiError ? error.detail : String(error);
      return false;
    }
    pendingImages.value = [];
    return true;
  }

  async function uploadImages(files: File[]): Promise<void> {
    if (!sessionId.value || files.length === 0) return;
    const form = new FormData();
    for (const file of files) form.append("files", file, file.name);
    uploading.value = true;
    try {
      const stored = await api<UploadedImage[]>(`sessions/${sessionId.value}/images`, { method: "POST", body: form });
      pendingImages.value = [...pendingImages.value, ...stored];
    } catch (error) {
      notice.value = error instanceof ApiError ? error.detail : String(error);
    } finally {
      uploading.value = false;
    }
  }

  // A recording (source "mic") or an audio file (source "file") goes to the server, which transcribes it.
  async function dictate(file: File, source: "mic" | "file"): Promise<void> {
    if (!sessionId.value) return;
    // The job's id is known here before the upload: its question or text may arrive before the answer.
    const jobId = crypto.randomUUID().replaceAll("-", "");
    const form = new FormData();
    form.append("file", file, file.name);
    form.append("source", source);
    form.append("job_id", jobId);
    dictations.value = [...dictations.value, jobId];
    try {
      await api<DictationAccepted>(`sessions/${sessionId.value}/dictation`, { method: "POST", body: form });
    } catch (error) {
      dictations.value = dictations.value.filter((job) => job !== jobId);
      notice.value = error instanceof ApiError ? error.detail : String(error);
    }
  }

  // What the browser's own recognition heard: the server sends it to the AI or gives it back for the
  // input field, by the same rule as a transcription (dictation.hand_on).
  async function dictated(text: string): Promise<void> {
    if (!sessionId.value) return;
    const result = await api<DictatedTextResult>(`sessions/${sessionId.value}/dictation/text`, {
      method: "POST",
      body: JSON.stringify({ text }),
    });
    if (!result.sent) appendDictated(text);
  }

  // A dictated text after what the field holds already, transcribed by the STT-Suite or heard by the browser.
  function appendDictated(text: string): void {
    draft.value = draft.value.trim() ? `${draft.value.trim()} ${text}` : text;
    dictationsLanded.value += 1;
  }

  // A finished reply read aloud again; the reading arrives over the event stream like a new one.
  // The server answers at once; the stop it sends first (what played before ends) does not end the waiting here.
  async function readAgain(timestamp: string): Promise<void> {
    if (!sessionId.value) return;
    readingRequested.value = timestamp;
    try {
      await api<void>(`sessions/${sessionId.value}/messages/speech`, { method: "POST", body: JSON.stringify({ timestamp }) });
    } catch (error) {
      readingRequested.value = null;
      notice.value = error instanceof ApiError ? error.detail : String(error);
    }
  }

  // Everything up to this bubble is read; what stands below stays new. The mark only moves forward: it shows at once, the
  // server's answer or event changes nothing; a refused one takes it back.
  async function markRead(timestamp: string): Promise<void> {
    const id = sessionId.value;
    if (!id || timestamp <= readUntil.value) return;
    const before = readUntil.value;
    readUntil.value = timestamp;
    try {
      await api<void>(`sessions/${id}/read`, { method: "POST", body: JSON.stringify({ timestamp }) });
    } catch (error) {
      if (readUntil.value === timestamp) readUntil.value = before;
      notice.value = error instanceof ApiError ? error.detail : String(error);
    }
  }

  // "Mark all read": up to the newest bubble of the chat.
  async function markAllRead(): Promise<void> {
    const newest = history.value.at(-1);
    if (newest) await markRead(newest.timestamp);
  }

  // Every reply read into new audio, without playing it; each bubble comes back as message_updated.
  async function regenerateAll(): Promise<void> {
    if (!sessionId.value) return;
    try {
      await api<void>(`sessions/${sessionId.value}/speech/regenerate`, { method: "POST" });
    } catch (error) {
      notice.value = error instanceof ApiError ? error.detail : String(error);
    }
  }

  // „Merken“: the chat summarized into the memory of the agents that spoke in it.
  async function remember(): Promise<void> {
    if (!sessionId.value) return;
    remembering.value = true;
    info.value = "";
    try {
      const done = await api<SessionRemembered>(`sessions/${sessionId.value}/remember`, { method: "POST" });
      info.value = t("save_memory_done", { agents: done.agents.join(", "), stored: done.stored, updated: done.updated });
    } catch (error) {
      notice.value = error instanceof ApiError ? error.detail : String(error);
    } finally {
      remembering.value = false;
    }
  }

  // The player's buttons: through the server, so every tab of the session and the agents' tools see the same.
  async function mediaControl(action: "pause" | "resume" | "stop" | "seek" | "ended", positionSec = 0): Promise<void> {
    const path = media.controlTarget();   // the path the "media" event that started it names (its sender's)
    if (!path) return;
    try {
      await api(path, { method: "POST", body: JSON.stringify({ action, position_sec: positionSec }) });
    } catch (error) {
      notice.value = error instanceof ApiError ? error.detail : String(error);
    }
    if (action === "stop" || action === "ended") media.releaseControl();
  }

  // The chat emptied on the server; every tab of the session, this one too, follows chat_cleared.
  async function clearChat(): Promise<void> {
    if (!sessionId.value) return;
    try {
      await api<void>(`sessions/${sessionId.value}/clear`, { method: "POST" });
    } catch (error) {
      notice.value = error instanceof ApiError ? error.detail : String(error);
    }
  }

  // The chat as one standalone HTML file (lib/chat_export.py): where it lies and a plain file name for saving it.
  async function exportChat(): Promise<ChatExported | null> {
    if (!sessionId.value) return null;
    try {
      return await api<ChatExported>(`sessions/${sessionId.value}/export`, { method: "POST" });
    } catch (error) {
      notice.value = error instanceof ApiError ? error.detail : String(error);
      return null;
    }
  }

  async function answerDictation(jobId: string, question: string): Promise<void> {
    if (!sessionId.value) return;
    await api<void>(`sessions/${sessionId.value}/dictation/${jobId}/answer`, {
      method: "POST",
      body: JSON.stringify({ yes: window.confirm(question) }),
    });
  }

  // An image of the next message turned or cut; the server keeps it as another file, the entry follows.
  async function editImage(index: number, action: "rotate" | "crop", body: object): Promise<boolean> {
    const image = pendingImages.value[index];
    if (!sessionId.value || !image) return false;
    try {
      const edited = await api<UploadedImage>(`sessions/${sessionId.value}/images/${encodeURIComponent(image.name)}/${action}`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      pendingImages.value = pendingImages.value.map((old, at) => (at === index ? edited : old));
      return true;
    } catch (error) {
      notice.value = error instanceof ApiError ? error.detail : String(error);
      return false;
    }
  }

  function rotateImage(index: number, clockwise: boolean): Promise<boolean> {
    return editImage(index, "rotate", { clockwise });
  }

  function cropImage(index: number, box: CropBox): Promise<boolean> {
    return editImage(index, "crop", box);
  }

  async function removeImage(name: string): Promise<void> {
    if (!sessionId.value) return;
    await api<void>(`sessions/${sessionId.value}/images/${encodeURIComponent(name)}`, { method: "DELETE" });
    pendingImages.value = pendingImages.value.filter((image) => image.name !== name);
  }

  // Ends the turn and the reading aloud, in every tab of the session (the server sends "stop").
  async function stop(): Promise<void> {
    if (!sessionId.value) return;
    speech.stop();
    readingRequested.value = null;
    await api<{ cancelled: boolean }>(`sessions/${sessionId.value}/stop`, { method: "POST" });
  }

  // A choice of this session (agent, mode, seats, incognito); a refused one shows why. It shows at once and the
  // changes go out one after another: the next click builds on what this one shows, not on the server's last answer
  // (quick clicks on the symposion's pills overwrote each other, and answers could arrive in any order). The server's
  // own state (its answer, its session_config event) is taken only once no change is on its way.
  let configuring: Promise<void> = Promise.resolve();
  let changesOnTheirWay = 0;

  function configure(changes: SessionConfigUpdate): Promise<void> {
    const id = sessionId.value;
    if (!id) return configuring;
    config.value = withConfigChanges(config.value, changes);
    changesOnTheirWay += 1;
    configuring = configuring.then(async () => {
      let confirmed: SessionConfig | null = null;
      try {
        confirmed = await api<SessionConfig>(`sessions/${id}/config`, { method: "PATCH", body: JSON.stringify(changes) });
      } catch (error) {
        notice.value = error instanceof ApiError ? error.detail : String(error);
      }
      changesOnTheirWay -= 1;
      if (changesOnTheirWay || sessionId.value !== id) return;
      // After a refused change what shows is not what the server has: its state again.
      config.value = confirmed ?? (await api<SessionDetail>(`sessions/${id}`)).config;
    });
    return configuring;
  }

  return {
    sessionId, title, history, debugLines, config, running, streaming, toolStatus, sessionFiles, sessionEntry, phase, notice, info,
    queued,
    pendingImages, uploading, draft, dictations, dictationsLanded, open, openLatest, resync, close, send, stop, configure,
    uploadImages, removeImage, dictate, dictated,
    readAgain, readingRequested, regenerating, regenerateAll, rotateImage, cropImage, exportChat, clearChat,
    remembering, remember, mediaControl, readUntil, unread, markRead, markAllRead,
  };
});
