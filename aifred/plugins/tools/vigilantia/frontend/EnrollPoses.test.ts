// A pose taken shows which pose it was and how good, under its picture as text (on a phone no tooltip shows; 06.12.2026).
import { flushPromises, mount } from "@vue/test-utils";
import { expect, test, vi } from "vitest";

const api = vi.fn();
vi.mock("@core/api/client", () => ({
  ApiError: class extends Error { detail = ""; },
  api: (path: string) => api(path),
  apiUrl: (path: string) => `/api/${path}`,
}));
vi.mock("@core/i18n", () => ({ t: (key: string) => key, formatNumber: (value: number, digits?: number) => value.toFixed(digits ?? 0) }));
vi.mock("@core/components/ModalDialog.vue", () => ({ default: { template: "<div><slot /></div>" } }));

const { default: EnrollPoses } = await import("./EnrollPoses.vue");

test("each capture has its pose and score as a caption, not as a tooltip", async () => {
  api.mockImplementation(async (path: string) => {
    if (path === "vigilantia/enroll") {
      return { token: "t", face_id: 0, name: "", poses: [{ id: "front", label: "Geradeaus" }], step: 1, preview_interval_ms: 500,
        captures: [{ url: "/c1.jpg", pose: "Geradeaus", score: 0.91 }, { url: "/c2.jpg", pose: "Links", score: 0.8 }] };
    }
    return path === "vigilantia/live" ? { cameras: [] } : {};
  });
  const wrapper = mount(EnrollPoses, { props: { faceId: 0, name: "" } });
  await flushPromises();
  expect(wrapper.findAll(".captures figcaption").map((caption) => caption.text())).toEqual(["Geradeaus · 0.91", "Links · 0.80"]);
  for (const image of wrapper.findAll(".captures img")) expect(image.attributes("title")).toBeUndefined();
});
