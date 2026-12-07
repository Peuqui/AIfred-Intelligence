// The event stream of one session (GET /api/sessions/{id}/events). The browser reconnects by
// itself and sends the last id it saw, so no event is lost or doubled.
import { apiUrl } from "./client";

export type SessionEventHandler = (kind: string, data: Record<string, unknown>) => void;

// The lists of the server's data a page shows and that tell it when they change (lib/browser_push.py: RESOURCES): the
// event is "<name>_changed", the page loads the list anew (lib/resourceChanges.ts).
export const RESOURCES = ["jobs", "sessions", "agents", "memory", "plugins"] as const;
export type Resource = (typeof RESOURCES)[number];
export const changedKind = (resource: Resource): string => `${resource}_changed`;

// Every kind the server sends (lib/turn_service.py, lib/turn_files.py (turn_files, session_entry), lib/reply_speech.py, lib/dictation.py,
// lib/api/sessions.py, lib/debug_bus.py (debug, turn_phase), lib/api/service_status.py, lib/gpu_hold.py (local_hold), lib/message_processor.py). The browser only hears the kinds listed here.
export const SESSION_EVENT_KINDS = [
  "turn_started",
  "turn_rejected",
  "turn_finished",
  "message_queued",
  "message_interjected",
  "agent_started",
  "token",
  "tool_status",
  "turn_files",
  "session_entry",
  "turn_phase",
  "message_added",
  "message_updated",
  "history_replaced",
  "read_until",
  "chat_cleared",
  "session_config",
  "session_title",
  "debug",
  "notice",
  "tts",
  "tts_pause",
  "tts_speak",
  "tts_end",
  "stop",
  "media",
  "pause",
  "resume",
  "seek",
  "speed",
  "speech_regenerating",
  "dictation_question",
  "dictation_text",
  "dictation_finished",
  "service_status",
  "local_hold",
  "hub_notification",
  "resync",
  ...RESOURCES.map(changedKind),
] as const satisfies readonly string[];

export function followSession(sessionId: string, afterId: number, handle: SessionEventHandler): EventSource {
  const source = new EventSource(apiUrl(`sessions/${sessionId}/events?after=${afterId}`));
  for (const kind of SESSION_EVENT_KINDS) {
    source.addEventListener(kind, (event) => handle(kind, JSON.parse((event as MessageEvent).data)));
  }
  return source;
}
