// The camera's burst films and recordings play in the chat's bubbles where a text names them: the server names their
// folders (UploadFolder.films in the plugin's upload_folders, handed out with the plugins' overview), the core's
// Markdown plays what lies there. The plugins' manifests loaded first (as the router does) leave the Markdown whole:
// it reads the folders when it renders, not when it loads.
import { describe, expect, it } from "vitest";

await import("@core/lib/pluginFrontends");
const { renderMarkdown } = await import("@core/lib/markdown");
const { filmFolders } = await import("@core/lib/filmFolders");

describe("films of the camera", () => {
  const film = "/_upload/vigilantia/films/cam_rtsp_reolink/2026-11-09/c-1_wide.mp4";
  // What GET /plugins names for Vigilantia (tests/test_film_folders.py).
  filmFolders.value = ["/_upload/vigilantia/films", "/_upload/vigilantia/recordings"];

  it("plays a film named as a link, with the link's words above", () => {
    const html = renderMarkdown(`Hier: [Weitwinkel](${film})`);
    expect(html).toContain("<video controls");
    expect(html).toContain(`src="${film}"`);
    expect(html).toContain("🎬 Weitwinkel");
  });

  it("plays a recording as well, and leaves the camera's other mp4 links alone", () => {
    expect(renderMarkdown("[x](/_upload/vigilantia/recordings/cam/2026-11-12/a_6s.mp4)")).toContain("<video");
    const other = renderMarkdown("[y](/_upload/vigilantia/photos/abc/film.mp4)");
    expect(other).not.toContain("<video");
    expect(other).toContain("<a ");
  });
});
