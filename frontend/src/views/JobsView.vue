<script setup lang="ts">
// The jobs page: every scheduled job with its switch, agent, schedule, next and last run; new, change, its
// recent runs, delete. A job of an agent switched off fails at its time (the scheduler says why). The switch
// "Horarium pausiert" stops every run by schedule and locks run now; the page says so above the list, in text
// (no tooltip), and the run-now buttons stay visible, greyed out.
import { CirclePause, Clock, Pencil, Play, ScrollText, Trash2, TriangleAlert } from "lucide-vue-next";
import { computed, onMounted, ref } from "vue";
import type { JobRow, JobRun } from "../api/types";
import JobForm from "../components/JobForm.vue";
import ModalDialog from "../components/ModalDialog.vue";
import { t, tCount } from "../i18n";
import { renderMarkdown } from "../lib/markdown";
import { positionCount } from "../lib/taskPlan";
import { useJobs } from "../stores/jobs";

const jobs = useJobs();
onMounted(() => void jobs.load());

const agentLabel = computed(() => new Map((jobs.options?.agents ?? []).map((agent) => [agent.id, agent.label])));
const when = (stamp: string | null): string => (stamp ? stamp.slice(0, 16).replace("T", " ") : "–");

const editing = ref<{ job: JobRow | null } | null>(null);
const deleting = ref<JobRow | null>(null);
async function confirmDelete(): Promise<void> {
  if (!deleting.value) return;
  const id = deleting.value.job_id;
  deleting.value = null;
  await jobs.remove(id);
}

const runs = ref<{ job: JobRow; runs: JobRun[] } | null>(null);
async function showRuns(job: JobRow): Promise<void> {
  runs.value = { job, runs: await jobs.runs(job.job_id) };
}

// Run a job now: the button of the job being called is disabled until the answer (202) is there, every one while
// the Horarium pauses; the server's refusal (paused, already running, unknown job) shows in the page's notice.
const running = ref<number | null>(null);
async function runNow(job: JobRow): Promise<void> {
  if (running.value !== null) return;
  running.value = job.job_id;
  try {
    await jobs.runNow(job.job_id);
  } finally {
    running.value = null;
  }
}
</script>

<template>
  <main class="jobs">
    <header class="bar page-head">
      <label v-if="jobs.options" class="pause-switch">
        <input type="checkbox" :checked="jobs.paused" data-test="pause-switch" @change="jobs.setPaused(!jobs.paused)" />
        {{ t("jobs_paused_switch") }}
      </label>
      <button v-if="jobs.options" @click="editing = { job: null }">＋ {{ t("scheduler_new_job") }}</button>
    </header>
    <p v-if="jobs.paused" class="paused" data-test="paused-notice"><CirclePause :size="16" /> {{ t("jobs_paused_notice") }}</p>
    <p v-if="jobs.notice && !editing" class="notice"><TriangleAlert :size="16" /> {{ jobs.notice }}</p>
    <p v-if="jobs.options && !jobs.jobs.length" class="empty">{{ t("scheduler_no_jobs") }}</p>
    <table v-else-if="jobs.jobs.length" class="list">
      <thead>
        <tr>
          <th></th>
          <th>{{ t("agent_editor_name") }}</th>
          <th>{{ t("jobs_agent") }}</th>
          <th>{{ t("sched_label_schedule") }}</th>
          <th>{{ t("sched_next") }}</th>
          <th>{{ t("sched_last") }}</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="job in jobs.jobs" :key="job.job_id" :class="{ off: !job.enabled }">
          <td><input type="checkbox" :checked="job.enabled" @change="jobs.switchJob(job.job_id, !job.enabled)" /></td>
          <td class="name">{{ job.name }}<span class="delivery">{{ t(`sched_delivery_${job.delivery}`) }}{{ job.channel ? ` · ${jobs.channelLabel(job.channel)}` : "" }}</span><span v-if="job.parts.length" class="delivery" data-test="plan-count">{{ tCount("jobs_plan_parts", job.parts.length) }}, {{ tCount("jobs_plan_positions", positionCount(job.parts)) }}</span></td>
          <td>{{ agentLabel.get(job.agent) ?? job.agent }}</td>
          <td><span class="type">{{ t(`sched_type_${job.schedule_type}`) }}</span> <code>{{ job.schedule_expr }}</code><span v-if="job.ends_at" class="until">{{ t("sched_until") }} {{ job.ends_at.replace("T", " ") }}</span></td>
          <td class="stamp" :class="{ held: jobs.paused && job.enabled }" data-test="next-run">
            {{ job.enabled ? when(job.next_run) : "–" }}<span v-if="jobs.paused && job.enabled" class="held-mark">{{ t("jobs_next_paused") }}</span>
          </td>
          <td class="stamp">{{ when(job.last_run) }}</td>
          <td class="row-actions">
            <button class="run-now" :title="t('job_run_now_hint')" :aria-label="t('job_run_now')" :disabled="jobs.paused || running === job.job_id" @click="runNow(job)"><Play :size="16" /></button>
            <button :title="t('jobs_runs')" @click="showRuns(job)"><ScrollText :size="16" /></button>
            <button :title="t('agent_editor_edit')" @click="editing = { job }"><Pencil :size="16" /></button>
            <button :title="t('agent_editor_delete')" @click="deleting = job"><Trash2 :size="16" /></button>
          </td>
        </tr>
      </tbody>
    </table>

    <JobForm v-if="editing && jobs.options" :job="editing.job" :options="jobs.options" @close="editing = null" />

    <ModalDialog v-if="deleting" @close="deleting = null">
      <strong><Clock :size="16" /> {{ deleting.name }}: {{ t("horarium_delete_confirm") }}</strong>
      <div class="dialog-actions">
        <button @click="deleting = null">{{ t("agent_editor_cancel") }}</button>
        <button class="danger" @click="confirmDelete">{{ t("agent_editor_delete") }}</button>
      </div>
    </ModalDialog>

    <ModalDialog v-if="runs" size="medium" @close="runs = null">
      <div class="runs">
        <strong><ScrollText :size="16" /> {{ runs.job.name }}: {{ t("jobs_runs") }}</strong>
        <p v-if="!runs.runs.length" class="empty">–</p>
        <article v-for="run in runs.runs" :key="run.ran_at">
          <span class="stamp">{{ when(run.ran_at) }}</span>
          <div class="text" v-html="renderMarkdown(run.text)" />
        </article>
      </div>
    </ModalDialog>
  </main>
</template>

<style scoped>
.jobs { padding: 4px 0 12px; display: flex; flex-direction: column; gap: 12px; }
button { padding: 4px 8px; }
.notice { margin: 0; color: var(--aifred-accent-amber); --icon-own: currentColor; }
.paused { margin: 0; padding: 8px 10px; border: 1px solid var(--aifred-accent-amber); border-radius: 6px; color: var(--aifred-accent-amber); --icon-own: currentColor; }
.pause-switch { display: inline-flex; align-items: center; gap: 6px; font-size: 0.9rem; cursor: pointer; }
/* While the Horarium pauses, the next run is held: an appointment that falls into the pause lapses (said in text). */
.stamp.held { color: var(--aifred-text-muted); }
.held-mark { display: block; font-size: 0.75rem; color: var(--aifred-accent-amber); white-space: normal; }  /* wraps on a phone: no page wider than the screen */
.row-actions button:disabled { opacity: 0.5; cursor: not-allowed; filter: grayscale(1); }
.empty { margin: 0; color: var(--aifred-text-muted); }
.list { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
.list th { text-align: left; font-weight: 500; font-size: 0.75rem; color: var(--aifred-text-muted); padding: 4px 6px; }
.list td { padding: 6px; border-top: 1px solid var(--aifred-border); vertical-align: middle; }
.list tr.off { opacity: 0.55; }
.name { overflow-wrap: anywhere; }
.delivery { display: block; font-size: 0.75rem; color: var(--aifred-text-muted); }
.until { display: block; font-size: 0.75rem; color: var(--aifred-text-muted); }
.type { font-size: 0.75rem; color: var(--aifred-accent-cyan); }
.stamp { font-size: 0.8rem; color: var(--aifred-text-secondary); white-space: nowrap; }
.row-actions { white-space: nowrap; text-align: right; }
.row-actions button { background: none; border: none; padding: 2px 4px; }
input[type="checkbox"] { accent-color: var(--aifred-primary); }
.dialog-actions { display: flex; gap: 10px; justify-content: flex-end; margin-top: 10px; }
.runs { max-height: calc(70 * var(--dvh)); overflow-y: auto; overscroll-behavior: contain; display: flex; flex-direction: column; gap: 10px; }
/* What a run delivered, set like the chat's bubbles (the same renderer), a little smaller. */
.runs .text { margin-top: 4px; font-size: 0.9rem; overflow-wrap: anywhere; }
.runs .text :deep(p) { margin: 0.5em 0; }
.runs .text :deep(h1), .runs .text :deep(h2), .runs .text :deep(h3) { margin: 0.8em 0 0.3em; font-size: 1rem; }
.runs .text :deep(ul), .runs .text :deep(ol) { margin: 0.4em 0; padding-left: 1.4em; }
.runs .text :deep(img) { max-width: 100%; }
.runs article { padding-bottom: 10px; border-bottom: 1px solid var(--aifred-border); }
.runs article:last-child { border-bottom: none; }
@media (max-width: 760px) {
  .list th:nth-child(3), .list td:nth-child(3), .list th:nth-child(6), .list td:nth-child(6) { display: none; }
}
</style>
