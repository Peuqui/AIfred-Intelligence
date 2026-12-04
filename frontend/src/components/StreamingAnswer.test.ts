// The answer being written looks like the saved bubble: its sections are rendered Markdown with the same rules
// (markdown.css), so a long code line scrolls inside its block instead of widening the whole chat (04.12.2026).
import { mount } from "@vue/test-utils";
import { createPinia, setActivePinia } from "pinia";
import { beforeEach, expect, test, vi } from "vitest";

vi.mock("../i18n", () => ({ t: (key: string) => key, tCount: (key: string) => key, language: { value: "de" } }));
vi.mock("../api/client", () => ({ api: () => Promise.resolve({}), ApiError: class extends Error {} }));

beforeEach(() => setActivePinia(createPinia()));

test("each section of the answer being written carries the Markdown look", async () => {
  const { useChat } = await import("../stores/chat");
  const { default: StreamingAnswer } = await import("./StreamingAnswer.vue");
  useChat().streaming = { agent: "codine", displayName: "Codine", emoji: "🛠️", text: "" } as never;
  const answer = mount(StreamingAnswer, { props: { sections: [{ html: "<pre><code>x</code></pre>" }] as never, progress: null } });
  expect(answer.find("pre").element.parentElement?.classList.contains("markdown")).toBe(true);
});
