import { beforeEach, describe, expect, it, vi } from "vitest";
import { filmFolders } from "./filmFolders";
import { renderMarkdown } from "./markdown";

// The Markdown needs nothing of the plugins' manifests: their parts may import it, and a manifest gathered first would
// otherwise meet a half-loaded module (S1 of the review of 5c-5). Loading the manifests here fails the import.
vi.mock("./pluginFrontends", () => {
  throw new Error("lib/markdown.ts must not import lib/pluginFrontends.ts");
});

describe("renderMarkdown", () => {
  it("keeps the note of a tool call as a block of its own between the paragraphs, with its class", () => {
    const html = renderMarkdown('Vorher.\n\n<div class="tool-note">📐 teil.step</div>\n\nDanach.');
    expect(html).toContain('<div class="tool-note">📐 teil.step</div>');
    expect(html.indexOf("Vorher.")).toBeLessThan(html.indexOf("tool-note"));
    expect(html.indexOf("tool-note")).toBeLessThan(html.indexOf("Danach."));
  });

  it("keeps the result line (links that open in a new tab) and the collapsed screenshot gallery of a bubble", () => {
    const line = '<div class="result-files"><b>Ergebnis:</b> <a href="/_upload/documents/a.html" target="_blank" rel="noopener noreferrer">a.html</a></div>';
    const gallery = '<details data-gallery><summary>🖼️ Screenshots (2)</summary><div class="aifred-thumbrow"><img src="/_upload/chat_output/s/a.png" style="width:50px"><img src="/_upload/chat_output/s/b.png" style="width:50px"></div></details>';
    const html = renderMarkdown(`Antwort.\n\n${gallery}\n\n${line}`);
    expect(html).toContain('<div class="result-files">');
    expect(html).toContain('href="/_upload/documents/a.html"');
    expect(html).toContain('target="_blank"');
    expect(html).toMatch(/<details data-gallery(="")?>/);
    expect(html).not.toContain("<details data-gallery open");
    expect(html.match(/<img /g)).toHaveLength(2);
    expect(html.indexOf("data-gallery")).toBeLessThan(html.indexOf("result-files"));
  });

  it("removes what could run script, from a model's answer", () => {
    const html = renderMarkdown('Bild: <img src="x" onerror="alert(1)"> und <script>alert(2)</script>');
    expect(html).not.toContain("onerror");
    expect(html).not.toContain("<script");
    expect(html).toContain("<img");
  });

  it("keeps the server's own HTML parts: thinking block and mode marker", () => {
    const html = renderMarkdown(
      "<details><summary>Denkprozess</summary>\n\nüberlegt\n\n</details>\n\n" +
        "<span style='color: rgba(255, 255, 255, 0.6); font-style: italic;'>[Tribunal R1]</span>\n\nText",
    );
    expect(html).toContain("<details>");
    expect(html).toContain("<summary>Denkprozess</summary>");
    expect(html).toContain('style="color: rgba(255, 255, 255, 0.6); font-style: italic;"');
  });

  it("embeds the server's visualisation of a tool's page, always isolated to scripts", () => {
    // Until 08.11.2026 DOMPurify removed every iframe: in Vue such a visualisation was only a link.
    const html = renderMarkdown(
      '<details data-output><summary>📊</summary><iframe src="/_upload/chat_output/abc/plot-1.html" ' +
        'sandbox="allow-scripts allow-same-origin" scrolling="no" loading="lazy"></iframe></details>',
    );
    expect(html).toContain('<iframe src="/_upload/chat_output/abc/plot-1.html"');
    expect(html).toContain('sandbox="allow-scripts"');
    expect(html).not.toContain("allow-same-origin");
  });

  it("embeds a page of the documents folder as write_file reports it, isolated to scripts as well", () => {
    // Until 01.12.2026 only the chat's output was let through: a page written into the documents folder showed its
    // title line and source, the frame was gone (since 08.11.2026).
    for (const src of ["/_upload/documents/seite.html", "/_upload/documents/Projekt/Mein%20Plan.html"]) {
      const html = renderMarkdown(`<details data-output><summary>📊</summary><iframe src="${src}" scrolling="no"></iframe></details>`);
      expect(html).toContain(`<iframe src="${src}"`);
      expect(html).toContain('sandbox="allow-scripts"');
    }
  });

  it("removes every other iframe", () => {
    for (const src of [
      "https://example.org/_upload/chat_output/a/b.html",
      "https://example.org/_upload/documents/x.html",
      "/_upload/chat_output/../images/x.html",
      "/_upload/chat_output/%2e%2e/images/x.html",
      "/_upload/documents/../images/x.html",
      "/_upload/documents/%2e%2e/html_preview/x.html",
      "/_upload/documentsx/x.html",
      "/api/app/",
      "javascript:alert(1)",
    ]) {
      expect(renderMarkdown(`<iframe src="${src}"></iframe>`)).not.toContain("<iframe");
    }
    expect(renderMarkdown("<iframe></iframe>")).not.toContain("<iframe");
  });

  it("opens links in a new tab without access to this page", () => {
    const html = renderMarkdown("[AIfred](https://example.org)");
    expect(html).toContain('target="_blank"');
    expect(html).toContain('rel="noopener noreferrer"');
  });

  it("renders code with highlighting and math with KaTeX", () => {
    const html = renderMarkdown("```python\nprint(1)\n```\n\n$a^2$");
    expect(html).toContain("hljs");
    expect(html).toContain("katex");
  });
});

describe("films of the folders the server names", () => {
  const film = "/_upload/demo/films/source/2026-11-09/c-1_wide.mp4";

  // The server's list as stores/plugins.ts sets it; here two folders of a plugin that is none.
  beforeEach(() => {
    filmFolders.value = ["/_upload/demo/films", "/_upload/demo/clips"];
  });

  it("plays a film named as a link, with the link's words above", () => {
    const html = renderMarkdown(`Hier: [Weitwinkel](${film})`);
    expect(html).toContain("<video controls");
    expect(html).toContain(`src="${film}"`);
    expect(html).toContain("🎬 Weitwinkel");
    expect(html).not.toContain("<a ");
  });

  it("plays a film named as a bare path, in the middle of a sentence", () => {
    const html = renderMarkdown(`Der Film ${film} zeigt eine Person.`);
    expect(html).toContain(`src="${film}"`);
    expect(html).toContain("Der Film");
    expect(html).toContain("zeigt eine Person.");
  });

  it("plays one of every folder named, and leaves other mp4 links alone", () => {
    expect(renderMarkdown("[x](/_upload/demo/clips/source/2026-11-12/a_6s.mp4)")).toContain("<video");
    const other = renderMarkdown("[x](https://example.org/film.mp4) [y](/_upload/images/abc/film.mp4) [z](/_upload/demo/filmsx/a.mp4)");
    expect(other).not.toContain("<video");
    expect(other).toContain("<a ");
  });

  it("resolves the path first: a way out of the folder by .. or %2e%2e plays nothing, as a link or bare", () => {
    for (const away of ["/_upload/demo/films/../../documents/a.mp4", "/_upload/demo/films/%2e%2e/%2e%2e/documents/a.mp4"]) {
      expect(renderMarkdown(`[x](${away})`)).not.toContain("<video");
      const bare = renderMarkdown(`Hier ${away} ist es.`);
      expect(bare).not.toContain("<video");
      expect(bare).toContain("documents/a.mp4");
    }
    expect(renderMarkdown("Hier /_upload/demo/films/a/../b.mp4 ist es.")).toContain('src="/_upload/demo/films/b.mp4"');
    expect(renderMarkdown("[x](https://example.org/_upload/demo/films/a.mp4)")).not.toContain("<video");
  });

  it.each(["http://[::1", "//[/f.mp4", "http://%zz/f.mp4"])("a link no URL can be made of (%s) is no film: the bubble renders, the link stays as markdown-it shows it", (link) => {
    const text = `Vorher [x](${link}) nachher`;
    const html = renderMarkdown(text);
    expect(html).not.toContain("<video");
    expect(html).toContain("Vorher");
    expect(html).toContain("nachher");
    filmFolders.value = [];
    expect(html).toBe(renderMarkdown(text));    // as without any film folder, where the rule does nothing
  });

  it("without a folder named no text is a film, and a text renders anew once they come", async () => {
    filmFolders.value = [];
    expect(renderMarkdown(`[x](${film})`)).not.toContain("<video");
    const { computed } = await import("vue");
    const html = computed(() => renderMarkdown(`[x](${film})`));
    expect(html.value).not.toContain("<video");
    filmFolders.value = ["/_upload/demo/films"];
    expect(html.value).toContain("<video");
  });
});
