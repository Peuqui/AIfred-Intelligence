// The camera's burst films and recordings play in the chat's bubbles where a text names them: the plugin names their
// folders (plugin.ts, filmFolders), the core's Markdown plays what lies there.
import { describe, expect, it } from "vitest";
import { renderMarkdown } from "@core/lib/markdown";

describe("films of the camera", () => {
  const film = "/_upload/vigilantia/films/cam_rtsp_reolink/2026-11-09/c-1_wide.mp4";

  it("plays a film named as a link, with the link's words above", () => {
    const html = renderMarkdown(`Hier: [Weitwinkel](${film})`);
    expect(html).toContain("<video controls");
    expect(html).toContain(`src="${film}"`);
    expect(html).toContain("🎬 Weitwinkel");
    expect(html).not.toContain("<a ");
  });

  it("plays a recording as well, and leaves the camera's other mp4 links alone", () => {
    expect(renderMarkdown("[x](/_upload/vigilantia/recordings/cam/2026-11-12/a_6s.mp4)")).toContain("<video");
    const other = renderMarkdown("[y](/_upload/vigilantia/photos/abc/film.mp4)");
    expect(other).not.toContain("<video");
    expect(other).toContain("<a ");
  });
});
