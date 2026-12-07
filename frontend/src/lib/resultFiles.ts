// The files of the session for the bar of results above the input field: the order it shows them in (the entry of the
// session first, then pages, each group newest first) and how old a change is. One place for both, the bar only draws.
import type { ResultFile } from "../api/types";
import { t } from "../i18n";

export interface SortedResults {
  entry: ResultFile | undefined;   // the session's entry (its own row, in neither group); undefined when it is not in the list
  pages: ResultFile[];
  others: ResultFile[];
}

export function sortResults(files: Iterable<ResultFile>, entryPath: string | null): SortedResults {
  const newestFirst = [...files].sort((a, b) => b.changed_at - a.changed_at);
  const entry = newestFirst.find((file) => file.path === entryPath);
  const rest = newestFirst.filter((file) => file !== entry);
  return { entry, pages: rest.filter((file) => file.page), others: rest.filter((file) => !file.page) };
}

// What the head of the bar offers: the entry of the session if it is in the list, else the page changed last, and
// without any page the file changed last.
export function latestResult(sorted: SortedResults): ResultFile | undefined {
  return sorted.entry ?? sorted.pages[0] ?? sorted.others[0];
}

// How a link opens its file: what a tab shows (``opens``, turn_files.opens_in_browser) in a new tab, anything else is
// saved at once: a STEP or GLB file opened a tab that only downloaded it, and nobody could tell before (04.12.2026).
export function linkAttributes(file: ResultFile): Record<string, string> {
  return file.opens ? { href: file.url, target: "_blank", rel: "noopener" } : { href: file.url, download: "" };
}

// How long ago ``changedAt`` was (both in seconds since the epoch), in the largest unit that fits: "2 min ago".
export function agoText(changedAt: number, now: number): string {
  const seconds = Math.max(0, now - changedAt);
  if (seconds < 60) return t("results_ago_now");
  if (seconds < 3600) return t("results_ago_minutes", { count: Math.floor(seconds / 60) });
  if (seconds < 86400) return t("results_ago_hours", { count: Math.floor(seconds / 3600) });
  return t("results_ago_days", { count: Math.floor(seconds / 86400) });
}
