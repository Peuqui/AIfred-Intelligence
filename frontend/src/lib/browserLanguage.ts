// Until the server's UI texts are loaded the page has no language of its own: the browser's stands in, so even the
// first request names one (api/client.ts sends the page's lang). loadLanguage (i18n.ts) replaces it by the UI language.
export function useBrowserLanguage(): void {
  document.documentElement.lang = navigator.language.split("-")[0] ?? "";
}
