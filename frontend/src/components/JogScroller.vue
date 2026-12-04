<script setup lang="ts">
import { onBeforeUnmount, ref } from "vue";
import { t } from "../i18n";
import { useJog } from "../lib/jog/useJog";

// Fast scrolling beside the chat's box: a grip that scrolls while it is pulled away from the middle (the mechanics are the
// shared ones in lib/jog/useJog.ts, also in Agent-Orc), with an arrow above it to the start and one below it to the end.
// The width is the parent's (--jog-width): a finger needs about 28 px or more, a mouse less (22 px).
defineProps<{
  /** The arrow to the end is lit: below the view waits something the reader has not seen. */
  newBelow?: boolean;
}>();
const emit = defineEmits<{ scroll: [lines: number]; top: []; end: [] }>();

const track = ref<HTMLElement>();
const { offset, pulling, onPointerDown, onPointerMove, stop } = useJog(track, (lines) => emit("scroll", lines));
onBeforeUnmount(stop);
</script>

<template>
  <div class="jog">
    <button type="button" class="arrow jog-top" :title="t('jog_to_top')" :aria-label="t('jog_to_top')" @click="emit('top')">
      <svg viewBox="0 0 18 16" preserveAspectRatio="none" aria-hidden="true"><path d="M9 0 18 16H0Z" fill="currentColor" /></svg>
    </button>
    <div
      ref="track"
      class="track"
      :title="t('jog_track')"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="stop"
      @pointercancel="stop"
    >
      <div class="rail" />
      <div class="grip" :class="{ pulling }" :style="{ marginTop: `${offset}px` }" />
    </div>
    <button type="button" class="arrow jog-end" :class="{ lit: newBelow }" :title="t('jog_to_end')" :aria-label="t('jog_to_end')" @click="emit('end')">
      <svg viewBox="0 0 18 16" preserveAspectRatio="none" aria-hidden="true"><path d="M0 0H18L9 16Z" fill="currentColor" /></svg>
    </button>
  </div>
</template>

<style scoped>
.jog { display: flex; flex-direction: column; flex: none; width: var(--jog-width); }
/* The arrows look like the grip (a pill across the track) with a drawn triangle almost as wide: as easy to see and hit. */
.arrow {
  flex: none; display: flex; align-items: center; justify-content: center; height: 40px; padding: 0; box-sizing: border-box;
  border: 1px solid var(--aifred-border-light); border-radius: 999px; background: var(--aifred-input-bg);
  color: var(--aifred-text-secondary); cursor: pointer;
}
/* The triangle in whole pixels with even room on every side (border 1 px): a half pixel left blurs it off the middle. */
.arrow svg { width: 18px; height: 16px; }
@media (pointer: fine) { .arrow svg { width: 12px; height: 10px; } }
.jog-top { margin-bottom: 4px; }
.jog-end { margin-top: 4px; }
.arrow:hover { color: var(--aifred-text-primary); }
.arrow.lit { border-color: var(--aifred-primary); background: var(--aifred-primary); color: var(--aifred-text-on-accent); }
.arrow.lit:hover { background: var(--aifred-primary-hover); }
/* touch-action none: a finger on the track pulls the grip instead of scrolling the page. */
.track { position: relative; flex: 1; min-height: 0; cursor: ns-resize; touch-action: none; user-select: none; }
.rail { position: absolute; top: 8px; bottom: 8px; left: 50%; width: 2px; transform: translateX(-50%); border-radius: 1px; background: var(--aifred-border); }
.grip {
  position: absolute; top: 50%; left: 0; width: 100%; height: 48px; transform: translateY(-50%); box-sizing: border-box;
  border: 1px solid var(--aifred-border-light); border-radius: 999px; background: var(--aifred-input-bg);
}
.grip.pulling { border-color: var(--aifred-primary); background: var(--aifred-primary-bg); }
</style>
