// generiert von STT-Suite/scripts/sync_ui.py aus Agent-Orc/frontend/src/jog/ — nicht von Hand ändern
import { type Ref, ref } from 'vue'

// The mechanics of the jog (fast scrolling for a history whose length nobody outside knows): a grip that scrolls
// while it is pulled away from the middle of its track, the faster the further, and springs back when released.
// Mouse and finger alike. Only the mechanics are here, shared by every program that shows a jog (one source,
// Agent-Orc/frontend/src/jog/, handed out by STT-Suite/scripts/sync_ui.py); the look and the width of the track
// belong to each program.

/** Pulls shorter than this (px) do nothing, so a grip that is merely touched stays still. */
export const DEAD_ZONE_PX = 6
// At the end of the track the history moves at this many lines per second. The cubic curve below keeps the first
// part of the track slow, so a high top speed does not make slow scrolling harder (100 until 11.10.2026, 200 until
// 17.10.2026: still too slow for long histories).
export const MAX_LINES_PER_SECOND = 400
/** Cubic: slow over most of the way, fast only near the end of the track. */
export const SPEED_CURVE = 3
const MILLISECONDS_PER_SECOND = 1000

/** Lines per second for a grip `offset` px from the middle (negative is up) of a track whose half height is `reach`. */
export function jogSpeed(offset: number, reach: number): number {
  const pull = Math.abs(offset) - DEAD_ZONE_PX
  if (reach <= DEAD_ZONE_PX || pull <= 0) return 0
  return Math.sign(offset) * (pull / (reach - DEAD_ZONE_PX)) ** SPEED_CURVE * MAX_LINES_PER_SECOND
}

/**
 * The grip on `track`: bind `onPointerDown`, `onPointerMove` and `stop` (up, cancel and before unmount) to it and
 * show the grip `offset` px from the middle. While it is pulled, `scroll(lines)` is called with whole lines,
 * negative towards older output.
 */
export function useJog(track: Ref<HTMLElement | undefined>, scroll: (lines: number) => void) {
  /** Grip offset from the middle in pixels; negative is up. */
  const offset = ref(0)
  const pulling = ref(false)
  let pointerId: number | null = null
  let frame: number | null = null
  let pending = 0

  function run(): void {
    let previous = performance.now()
    const step = (now: number): void => {
      pending += (jogSpeed(offset.value, (track.value?.clientHeight ?? 0) / 2) * (now - previous)) / MILLISECONDS_PER_SECOND
      previous = now
      const lines = Math.trunc(pending)
      if (lines !== 0) {
        pending -= lines
        scroll(lines)
      }
      frame = requestAnimationFrame(step)
    }
    frame = requestAnimationFrame(step)
  }

  function stop(): void {
    if (frame !== null) cancelAnimationFrame(frame)
    frame = null
    pointerId = null
    pulling.value = false
    offset.value = 0
    pending = 0
  }

  function follow(event: PointerEvent): void {
    const box = track.value?.getBoundingClientRect()
    if (!box) return
    const reach = box.height / 2
    offset.value = Math.max(-reach, Math.min(reach, event.clientY - (box.top + reach)))
  }

  function onPointerDown(event: PointerEvent): void {
    if (event.button !== 0) return
    pointerId = event.pointerId
    pulling.value = true
    // Keeps the pointer events coming while the pointer leaves the narrow track.
    ;(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId)
    follow(event)
    run()
  }

  function onPointerMove(event: PointerEvent): void {
    if (event.pointerId === pointerId) follow(event)
  }

  return { offset, pulling, onPointerDown, onPointerMove, stop }
}
