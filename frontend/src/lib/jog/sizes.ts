// generiert von STT-Suite/scripts/sync_ui.py aus Agent-Orc/frontend/src/jog/ — nicht von Hand ändern
// The jog's sizes in CSS pixels, the same in every program that shows it (copied by STT-Suite/scripts/sync_ui.py).
// A finger needs about 40 px, a mouse less: with a mouse only the track is narrower, the pills keep their length
// (Peuqui 04.12.2026: shortened pills looked odd, finger-wide ones oversized on a desktop).

/** A finger rather than a mouse is the main pointer (phones, tablets without a mouse). */
export const TOUCH_POINTER_QUERY = '(pointer: coarse)'

export const JOG_ARROW_HEIGHT_PX = 40
export const JOG_GRIP_HEIGHT_PX = 48

/** Width of the track (and of the arrows and the grip on it). */
export function jogTrackWidth(touchFirst: boolean): number {
  return touchFirst ? 20 : 16
}

/** The arrows' triangle in whole pixels with even room on every side (the pill's border is 1 px): a half pixel left
 * blurs it off the middle. */
export function jogTriangle(trackWidth: number): { width: number; height: number; up: string; down: string } {
  const width = trackWidth - 6
  const height = 2 * Math.round((width * 0.85) / 2)
  return { width, height, up: `M${width / 2} 0 ${width} ${height}H0Z`, down: `M0 0H${width}L${width / 2} ${height}Z` }
}
