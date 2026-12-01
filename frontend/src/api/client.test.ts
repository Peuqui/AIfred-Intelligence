// Every request names the language the page has its texts in: the server words an error in it when its settings
// (where it keeps the language) cannot be read.
import { afterEach, expect, test, vi } from "vitest";
import { language } from "../i18n";
import { api } from "./client";

afterEach(() => vi.unstubAllGlobals());

test("a request carries the language of the page's texts", async () => {
  const fetchMock = vi.fn(async () => new Response("{}", { status: 200 }));
  vi.stubGlobal("fetch", fetchMock);
  language.value = "en";
  await api("app/ui-settings");
  language.value = "de";
  await api("app/ui-settings");
  const sent = fetchMock.mock.calls.map((call) => new Headers((call as unknown as [string, RequestInit])[1].headers).get("X-UI-Language"));
  expect(sent).toEqual(["en", "de"]);
});
