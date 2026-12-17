// The Auctor page shows the release number as plain text (no tooltip: a phone has no mouse-over), the commit beside it.
import { flushPromises, mount } from "@vue/test-utils";
import { expect, test, vi } from "vitest";

const api = vi.fn();
vi.mock("../api/client", () => ({ api: (path: string) => api(path) }));
vi.mock("../i18n", () => ({ t: (key: string) => key }));

const { default: AuctorView } = await import("./AuctorView.vue");

const about = {
  author_notice: "Required Notice: x",
  license_name: "Licence",
  license_url: "https://example.org",
  version: "7.8.9",
  version_commit: "abc1234",
  version_date: "2026-12-17T10:00:00+01:00",
  repo_url: "https://example.org/repo",
};

test("the release number stands in the text, the commit beside it", async () => {
  api.mockResolvedValue(about);
  const page = mount(AuctorView);
  await flushPromises();
  expect(page.text()).toContain("auctor_version: 7.8.9");
  expect(page.text()).toContain("abc1234");
});

test("without git the release number still stands there", async () => {
  api.mockResolvedValue({ ...about, version_commit: null, version_date: null });
  const page = mount(AuctorView);
  await flushPromises();
  expect(page.text()).toContain("7.8.9");
  expect(page.text()).not.toContain("abc1234");
});
