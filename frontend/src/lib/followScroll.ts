// Where a scrolling box goes when something happens, and whether it follows what is added at its end. One place for the
// rules and their numbers; the chat's movement itself is in lib/useChatScroll.ts. The numbers are Agent-Orc's
// (feedScroll.ts), so both apps feel the same.
//
// The reader is either FOLLOWING (stands at the end) or READING (has scrolled up). That is decided by the reader's own
// scrolling alone, never by a measurement before each change:
//   - Following: while a turn runs, the box stays at the end, over every bubble of the turn (unread or not); when the
//     turn is done, it goes up to the "read up to here" line, so the answer is read from its beginning (Peuqui
//     04.12.2026: before, the box stopped at the line as soon as it reached the upper edge, and in a long review the
//     answer being written grew out of sight below).
//   - Reading: nothing moves; a button says what came in below.
// Opening a chat: to the line when something is unread; else to where the reader was; else the end.

/** The reader is following within this distance (px) of the end of the box. */
export const FOLLOW_WITHIN_PX = 80;
/** One line of the jog (the scroll strip beside the box) in px: about the line height of the answers' text (Agent-Orc's number). */
export const JOG_LINE_PX = 24;
/** The room kept above what is read from its top (a line, a bubble) at the upper edge of the box. */
export const TOP_ROOM_PX = 12;

/** What happened: `opened` a chat was shown, `own` the reader sent something, `incoming` the chat grew (a bubble, an
 * answer being written), `finished` the turn ended. */
export type Reason = "opened" | "own" | "incoming" | "finished";
export type Move = "end" | "oldestUnread" | "remembered" | "stay";

export interface Situation {
  following: boolean;
  hasUnread: boolean;
  hasRemembered: boolean;
}

export function isFollowing(distanceFromEnd: number): boolean {
  return distanceFromEnd <= FOLLOW_WITHIN_PX;
}

export function isAtEnd(box: HTMLElement): boolean {
  return isFollowing(box.scrollHeight - box.scrollTop - box.clientHeight);
}

export function moveFor(reason: Reason, situation: Situation): Move {
  if (reason === "opened") {
    if (situation.hasUnread) return "oldestUnread";
    return situation.hasRemembered ? "remembered" : "end";
  }
  if (reason === "own") return "end";
  if (!situation.following) return "stay";
  if (reason === "incoming") return "end";
  return situation.hasUnread ? "oldestUnread" : "end";
}
