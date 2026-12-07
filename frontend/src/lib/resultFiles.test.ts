import { expect, test, vi } from "vitest";
import type { ResultFile } from "../api/types";

vi.mock("../i18n", () => ({
  t: (key: string, values: Record<string, number> = {}) => (values.count === undefined ? key : `${key}:${values.count}`),
}));
const { agoText, latestResult, sortResults } = await import("./resultFiles");

const file = (path: string, changed_at: number, page = false): ResultFile => ({ path, url: `/u/${path}`, changed_at, page, opens: true });

test("pages come first and each group is newest first", () => {
  const sorted = sortResults([file("a.css", 5), file("old.html", 1, true), file("b.js", 9), file("new.html", 3, true)], null);
  expect(sorted.pages.map((f) => f.path)).toEqual(["new.html", "old.html"]);
  expect(sorted.others.map((f) => f.path)).toEqual(["b.js", "a.css"]);
});

test("the head offers the newest page, without a page the newest file, without files nothing", () => {
  expect(latestResult(sortResults([file("z.css", 99), file("p.html", 1, true)], null))?.path).toBe("p.html");
  expect(latestResult(sortResults([file("a.css", 5), file("b.js", 9)], null))?.path).toBe("b.js");
  expect(latestResult(sortResults([], null))).toBeUndefined();
});

test("the entry of the session is the head, before the newest page and the newest file", () => {
  const sorted = sortResults([file("z.css", 99), file("p.html", 5, true), file("e.js", 1)], "e.js");
  expect(latestResult(sorted)?.path).toBe("e.js");
  expect(sorted.entry?.path).toBe("e.js");
});

test("the entry is no row of the groups", () => {
  const sorted = sortResults([file("z.css", 99), file("p.html", 5, true), file("e.js", 1)], "e.js");
  expect(sorted.pages.map((f) => f.path)).toEqual(["p.html"]);
  expect(sorted.others.map((f) => f.path)).toEqual(["z.css"]);
});

test("an entry that is not in the list, or none, leaves the head as it was", () => {
  const files = [file("z.css", 99), file("p.html", 1, true)];
  expect(latestResult(sortResults(files, "weg.html"))?.path).toBe("p.html");
  expect(sortResults(files, "weg.html").entry).toBeUndefined();
  expect(latestResult(sortResults(files, null))?.path).toBe("p.html");
});

test("the age is given in the largest unit that fits", () => {
  const now = 100000;
  expect(agoText(now - 59, now)).toBe("results_ago_now");
  expect(agoText(now - 120, now)).toBe("results_ago_minutes:2");
  expect(agoText(now - 3 * 3600 - 5, now)).toBe("results_ago_hours:3");
  expect(agoText(now - 2 * 86400, now)).toBe("results_ago_days:2");
  expect(agoText(now + 30, now)).toBe("results_ago_now");   // a clock a little ahead is not "in the future"
});
