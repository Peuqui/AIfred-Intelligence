// VueFinder (4.7.6, also 4.8.0) lets its own defaults win over the view handed to it in ``config`` (stores/config.ts spreads
// its defaults after what it is given) and keeps its settings in the browser under ``vuefinder_config_<id>``. So the view
// goes there before it starts: every opening shows the list with details (Peuqui 04.12.2026); the toolbar's switch to the
// icons holds until the next opening.
export function startWithDetails(storage: Storage, finderId: string): void {
  const key = `vuefinder_config_${finderId}`;
  const stored = JSON.parse(storage.getItem(key) ?? "{}") as Record<string, unknown>;
  storage.setItem(key, JSON.stringify({ ...stored, view: "list" }));
}
