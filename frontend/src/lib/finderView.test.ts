import { beforeEach, expect, test } from "vitest";
import { startWithDetails } from "./finderView";

beforeEach(() => localStorage.clear());

test("a browser that never opened the finder starts with the list", () => {
  startWithDetails(localStorage, "files-documents");
  expect(JSON.parse(localStorage.getItem("vuefinder_config_files-documents") ?? "")).toEqual({ view: "list" });
});

test("the icons VueFinder stored give way to the list, its other settings stay", () => {
  localStorage.setItem("vuefinder_config_files-documents", JSON.stringify({ view: "grid", theme: "midnight", showTreeView: true }));
  startWithDetails(localStorage, "files-documents");
  expect(JSON.parse(localStorage.getItem("vuefinder_config_files-documents") ?? "")).toEqual({ view: "list", theme: "midnight", showTreeView: true });
});
