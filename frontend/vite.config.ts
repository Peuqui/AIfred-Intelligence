import { defineConfig } from "vitest/config";
import vue from "@vitejs/plugin-vue";
import { existsSync, readdirSync } from "node:fs";

// Identifies this build: baked into the app and written next to it, where the server reads it and sends it with
// every API answer (X-Build-Id), so an open page notices a newer build and loads it (as Agent-Orc does). The server
// reads this file name too (aifred/lib/api/app_shell.py, BUILD_ID_FILE).
const BUILD_ID = new Date().toISOString();
const BUILD_ID_FILE = "build-id.txt";

// The tool plugins bring their own frontend parts in their folders (src/lib/pluginFrontends.ts gathers them), outside
// this one: the dev server may serve them, and they reach the core's modules as "@core/…". The packages they import
// (vue, lucide-vue-next, vitest …) are this folder's, but the resolver looks for them beside the importing file, where
// no node_modules is: "plugin-packages" resolves a bare import of a plugin's file as if the core's src imported it.
const PLUGINS_DIR = decodeURIComponent(new URL("../aifred/plugins/tools", import.meta.url).pathname);
const CORE_DIR = decodeURIComponent(new URL("./src", import.meta.url).pathname);
// The dev server serves only the plugins' frontend folders, never the rest of a plugin's folder (its code, its
// machine-local settings.json with addresses and accounts).
const PLUGIN_FRONTEND_DIRS = readdirSync(PLUGINS_DIR)
  .map((name) => `${PLUGINS_DIR}/${name}/frontend`)
  .filter((dir) => existsSync(dir));

// Relative asset paths: the same build runs under /api/app/ (beside Reflex) and later /aifred/.
// The dev server forwards the API to the running backend.
export default defineConfig({
  base: "./",
  resolve: { alias: { "@core": CORE_DIR } },
  define: { __BUILD_ID__: JSON.stringify(BUILD_ID) },
  plugins: [
    {
      name: "build-id",
      generateBundle() {
        this.emitFile({ type: "asset", fileName: BUILD_ID_FILE, source: BUILD_ID });
      },
    },
    {
      name: "plugin-packages",
      enforce: "pre",
      resolveId(source, importer, options) {
        const bare = !/^[./\0]/.test(source);
        if (!bare || !importer?.startsWith(PLUGINS_DIR)) return null;
        return this.resolve(source, `${CORE_DIR}/main.ts`, { ...options, skipSelf: true });
      },
    },
    vue(),
  ],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    // KaTeX alone is about 520 kB minified and cannot be split further; it sits in its own chunk.
    chunkSizeWarningLimit: 600,
    // The big libraries in chunks of their own: the app's code changes, they do not.
    rolldownOptions: {
      output: {
        codeSplitting: {
          // A group takes only what its test names: by default it pulled in Vue itself (imported by VueFinder), and
          // the chat page loaded the requester's chunk at once.
          includeDependenciesRecursively: false,
          groups: [
            { name: "katex", test: /node_modules[\\/]katex/ },
            { name: "highlight", test: /node_modules[\\/]highlight\.js/ },
            // The file requester's VueFinder, loaded only when a requester opens, in three parts below the size limit: its
            // text preview's CodeMirror (VueFinder imports it when a text is shown), the libraries it ships bundled in
            // dist/, and VueFinder itself with the packages it imports.
            { name: "codemirror", test: /node_modules[\\/]vuefinder[\\/]dist[\\/]CodeMirrorEditor/ },
            { name: "finder-libs", test: /node_modules[\\/]vuefinder[\\/]dist[\\/](dist-|papaparse)/ },
            {
              name: "finder",
              test: /node_modules[\\/](vuefinder|@uppy|vue-advanced-cropper|@viselect|vanilla-lazyload|overlayscrollbars|nanostores|@nanostores|vue-sonner|@floating-ui|@tanstack)[\\/]/,
            },
            { name: "vendor", test: /node_modules/ },
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    fs: { allow: [".", ...PLUGIN_FRONTEND_DIRS] },
    proxy: {
      "/api": { target: "http://127.0.0.1:8002", changeOrigin: false },
      "/_upload": { target: "http://127.0.0.1:8002", changeOrigin: false },
    },
  },
  // The tests of the core and those the tool plugins bring in their own folders.
  test: { environment: "jsdom", dir: "..", include: ["frontend/src/**/*.test.ts", "aifred/plugins/tools/*/frontend/**/*.test.ts"] },
});
