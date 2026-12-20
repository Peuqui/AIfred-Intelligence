import { expect, it, vi } from "vitest";

it("adds AbortSignal.any where the browser has none", async () => {
  const own = AbortSignal.any;
  Reflect.deleteProperty(AbortSignal, "any");
  vi.resetModules();
  await import("./abortSignalAny");
  const first = new AbortController();
  const second = new AbortController();
  const joined = AbortSignal.any([first.signal, second.signal]);
  expect(joined.aborted).toBe(false);
  second.abort("gone");
  expect([joined.aborted, joined.reason]).toEqual([true, "gone"]);
  expect(AbortSignal.any([second.signal]).aborted).toBe(true);
  AbortSignal.any = own;
});
