// The first request of a page names the browser's language, not a fixed one.
import { afterEach, expect, test, vi } from "vitest";
import { api } from "../api/client";
import { useBrowserLanguage } from "./browserLanguage";

afterEach(() => vi.unstubAllGlobals());

test("before the UI texts are loaded the page's language is the browser's main language", async () => {
  vi.spyOn(navigator, "language", "get").mockReturnValue("en-GB");
  const fetchMock = vi.fn(async () => new Response("{}", { status: 200 }));
  vi.stubGlobal("fetch", fetchMock);
  useBrowserLanguage();
  await api("app/ui-settings");
  const sent = new Headers((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].headers).get("X-UI-Language");
  expect(sent).toBe("en");
});
