// The URL folders whose films (.mp4) a chat bubble plays where its text names them. A plugin marks them on the server
// (upload_files.UploadFolder.films), which hands them out with the plugins' overview, on or off like the folders
// themselves; stores/plugins.ts sets them at each load. lib/markdown.ts reads them at each rendering, so a bubble
// rendered before they came renders anew.
import { ref } from "vue";

export const filmFolders = ref<string[]>([]);
