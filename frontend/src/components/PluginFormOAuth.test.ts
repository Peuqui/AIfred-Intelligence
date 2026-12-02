// A plugin that signs in through OAuth: the button names the plugin's own provider ("Mit {provider} verbinden");
// the core's text names none (Paket 8a: it said "Mit Google verbinden").
import { flushPromises, mount } from "@vue/test-utils";
import { beforeEach, expect, test, vi } from "vitest";

const api = vi.fn();
vi.mock("../api/client", () => ({
  ApiError: class extends Error { constructor(readonly status: number, readonly detail: string) { super(detail); } },
  api: (path: string, init?: RequestInit) => api(path, init),
}));
vi.mock("../i18n", () => ({
  t: (key: string, values?: Record<string, string>) => (values ? `${key}(${JSON.stringify(values)})` : key),
  language: { value: "de" },
}));

const { default: PluginForm } = await import("./PluginForm.vue");

const form = (oauthProvider: string) => ({
  plugin: "calendar", title: "Kalender", oauth_provider: oauthProvider, connected: false, rights_missing: false,
  tables: [], status: [], fields: [],
});

beforeEach(() => api.mockReset());

test("the connect button names the provider the plugin reports", async () => {
  api.mockResolvedValueOnce(form("Acme")).mockResolvedValueOnce({ url: "https://acme.example/auth" });
  const wrapper = mount(PluginForm, { props: { plugin: "calendar" } });
  await flushPromises();
  const connect = wrapper.find("a.connect");
  expect(connect.attributes("href")).toBe("https://acme.example/auth");
  expect(connect.text()).toBe('oauth_connect_idle({"provider":"Acme"})');
  expect(api.mock.calls[1]![0]).toMatch(/^plugins\/calendar\/oauth-link\?origin=/);
});

test("a plugin without OAuth shows no connect part", async () => {
  api.mockResolvedValueOnce(form(""));
  const wrapper = mount(PluginForm, { props: { plugin: "calendar" } });
  await flushPromises();
  expect(wrapper.find(".oauth").exists()).toBe(false);
  expect(api).toHaveBeenCalledTimes(1);
});
