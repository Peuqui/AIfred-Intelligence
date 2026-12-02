// The jobs page's run-now button: the endpoint it calls, disabled while the call runs, and the
// server's refusal text at 409 (shown like every other error, in the page's notice). The switch "Horarium pausiert":
// the notice above the list, in text, and the run-now buttons greyed out, not hidden.

import { flushPromises, mount } from "@vue/test-utils";
import { nextTick } from "vue";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, describe, expect, it, vi } from "vitest";

const requests: { path: string; init?: RequestInit; answer: (value: unknown) => void; refuse: (error: unknown) => void }[] = [];

vi.mock("../api/client", () => ({
  ApiError: class extends Error {
    constructor(
      readonly status: number,
      readonly detail: string,
    ) {
      super(`${status}: ${detail}`);
    }
  },
  api: (path: string, init?: RequestInit) =>
    new Promise((resolve, refuse) => requests.push({ path, init, answer: resolve, refuse })),
}));

const { ApiError } = await import("../api/client");
import JobsView from "./JobsView.vue";

const job = {
  job_id: 1, name: "Morgengruß", enabled: true, delivery: "review", schedule_type: "cron",
  schedule_expr: "0 8 * * *", next_run: "2026-11-15T08:00:00", last_run: "", frame: "", parts: [], columns: [],
};

let listed: unknown[] = [job];
let paused = false;

// The view's mount reads the options and the list; both stay open until answered here.
function mountView(): ReturnType<typeof mount> {
  setActivePinia(createPinia());
  return mount(JobsView);
}

// Every answered change makes the store read the list anew (options, the list, after a run too),
// so the open requests are answered in rounds.
async function answerAll(): Promise<void> {
  for (let round = 0; round < 3; round++) {
    for (const request of [...requests]) {
      if (request.path === "jobs/options") request.answer({ agents: [], channels: [], rooms_channels: [] });
      if (request.path === "jobs") request.answer({ paused, jobs: listed });
    }
    await flushPromises();
  }
}

function runNowButton(view: ReturnType<typeof mount>) {
  const button = view.findAll("button").find((candidate) => candidate.attributes("aria-label") === "job_run_now");
  if (!button) throw new Error("the run-now button is not on the page");
  return button;
}

describe("the run-now button", () => {
  beforeEach(() => {
    requests.length = 0;
    listed = [job];
    paused = false;
  });

  it("calls the run endpoint and is disabled until the 202 is there", async () => {
    const view = mountView();
    await answerAll();
    const button = runNowButton(view);
    expect(button.attributes("disabled")).toBeUndefined();

    await button.trigger("click");
    expect(button.attributes("disabled")).toBeDefined();   // while the call runs
    const sent = requests.find((request) => request.path === "jobs/1/run");
    expect(sent).toBeDefined();
    expect(sent?.init?.method).toBe("POST");

    sent?.answer({ job_id: 1, name: "Morgengruß" });
    await answerAll();       // the store reads the list anew after the change, before runNow returns
    await nextTick();
    expect(button.attributes("disabled")).toBeUndefined();  // enabled again after the answer
  });

  it("shows the server's refusal text at 409", async () => {
    const view = mountView();
    await answerAll();
    const button = runNowButton(view);

    await button.trigger("click");
    const sent = requests.find((request) => request.path === "jobs/1/run");
    sent?.refuse(new ApiError(409, "Der Auftrag „Morgengruß“ läuft gerade schon."));
    await flushPromises();
    expect(view.find(".notice").text()).toContain("läuft gerade schon");
  });
});

describe("the pause of the Horarium", () => {
  beforeEach(() => {
    requests.length = 0;
    listed = [job];
    paused = false;
  });

  it("says so above the list and greys the run-now buttons out, still shown", async () => {
    paused = true;
    const view = mountView();
    await answerAll();
    expect(view.find("[data-test=paused-notice]").text()).toContain("jobs_paused_notice");
    expect(runNowButton(view).attributes("disabled")).toBeDefined();
    expect((view.find("[data-test=pause-switch]").element as HTMLInputElement).checked).toBe(true);
  });

  it("marks the next run as held, in text, while paused, and not while it goes on", async () => {
    paused = true;
    const view = mountView();
    await answerAll();
    const next = view.find("[data-test=next-run]");
    expect(next.classes()).toContain("held");
    expect(next.text()).toContain("2026-11-15 08:00");
    expect(next.find(".held-mark").text()).toBe("jobs_next_paused");
    paused = false;
    const running = mountView();
    await answerAll();
    expect(running.find("[data-test=next-run]").find(".held-mark").exists()).toBe(false);
  });

  it("lets the mark wrap inside the column that keeps the time on one line (no page wider than a phone)", async () => {
    const { default: source } = await import("./JobsView.vue?raw");
    expect(source).toMatch(/^\.stamp \{[^}]*white-space: nowrap/m);
    expect(source).toMatch(/^\.held-mark \{[^}]*white-space: normal/m);
  });

  it("shows no notice and lets a job run while the Horarium goes on", async () => {
    const view = mountView();
    await answerAll();
    expect(view.find("[data-test=paused-notice]").exists()).toBe(false);
    expect(runNowButton(view).attributes("disabled")).toBeUndefined();
  });

  it("the switch sends the pause and the page follows the server's list", async () => {
    const view = mountView();
    await answerAll();
    await view.find("[data-test=pause-switch]").trigger("change");
    const sent = requests.find((request) => request.path === "jobs/paused");
    expect(sent?.init?.method).toBe("PUT");
    expect(JSON.parse(String(sent?.init?.body))).toEqual({ paused: true });
    sent?.answer({ paused: true });
    paused = true;
    await answerAll();
    expect(view.find("[data-test=paused-notice]").exists()).toBe(true);
  });
});

describe("the list", () => {
  beforeEach(() => {
    requests.length = 0;
    paused = false;
  });

  it("counts the parts and positions of a job with a plan, and only of such a job", async () => {
    const plan = { ...job, job_id: 2, name: "Plan", parts: [{ id: "a", title: "A", task: "t", positions: [{ id: "p", name: "P" }] }] };
    listed = [job, plan];
    const view = mountView();
    await answerAll();
    const counts = view.findAll("[data-test=plan-count]");
    expect(counts).toHaveLength(1);
    expect(counts[0]?.text()).toBe("jobs_plan_parts, jobs_plan_positions");   // texts not loaded: the keys (count 1 = singular)
  });
});

// The buttons of a page's head (agents, jobs) stand at the right by one rule of the shell, not by a rule of each page.
import appSource from "../App.vue?raw";
import agentsSource from "./AgentsView.vue?raw";
import jobsSource from "./JobsView.vue?raw";

describe("page head with buttons", () => {
  it("is aligned right by the shell's rule alone", () => {
    expect(appSource).toMatch(/^\.page-head\.bar \{[^}]*justify-content: flex-end/m);
    for (const source of [agentsSource, jobsSource]) expect(source).not.toMatch(/^\.bar\b/m);
  });
});
