// Chat text to safe HTML. The server's bubbles hold Markdown with HTML parts of its own making
// (thinking as <details>, mode markers as <span style>), so HTML stays on; DOMPurify then removes
// whatever could run script (an answer may contain <img onerror=…>), before v-html sees it.
import DOMPurify from "dompurify";
import hljs from "highlight.js/lib/common";
import MarkdownIt, { type StateCore, type Token } from "markdown-it";
import texmath from "markdown-it-texmath";
import katex from "katex";
import { filmFolders } from "./filmFolders";

const markdown = new MarkdownIt({ html: true, linkify: true, breaks: true }).use(texmath, {
  engine: katex,
  delimiters: ["dollars", "brackets"],
});
markdown.set({
  highlight(code: string, language: string): string {
    if (language && hljs.getLanguage(language)) {
      return hljs.highlight(code, { language, ignoreIllegals: true }).value;
    }
    return markdown.utils.escapeHtml(code);
  },
});

// Links open in a new tab, without access to this page.
const defaultLinkOpen = markdown.renderer.rules.link_open;
markdown.renderer.rules.link_open = (tokens, index, options, env, self) => {
  const token = tokens[index];
  if (token) {
    token.attrSet("target", "_blank");
    token.attrSet("rel", "noopener noreferrer");
  }
  return defaultLinkOpen ? defaultLinkOpen(tokens, index, options, env, self) : self.renderToken(tokens, index, options);
};

// A film (.mp4) in one of the film folders the server names (lib/filmFolders.ts) that the text names, as a link or as
// a bare path, plays right there instead of being a link to open (the page's markup only: a chat channel gets the text
// with its link). The link's words stay as a line above the player. The folders are read at each rendering, not when
// this module loads: they come from the server after the login. Without such a folder no text is a film.
const FILM_IN_TEXT = /\/_upload\/[^\s)"'<>]+\.mp4/g;   // the candidates in a text; filmPath decides

// The film's path on this server, resolved like every link ("../" and "%2e%2e" lead nowhere else), when it lies in a
// film folder; otherwise null. A link no URL can be made of (markdown-it lets "http://[::1" through) is no film either.
function filmPath(address: string): string | null {
  let url: URL;
  try {
    url = new URL(address, window.location.origin);   // not URL.canParse: Chrome 120, the Android 6 tablet has 106
  } catch (error) {
    if (error instanceof TypeError) return null;
    throw error;
  }
  const inFolder = filmFolders.value.some((folder) => url.pathname.startsWith(`${folder}/`));
  return url.origin === window.location.origin && inFolder && url.pathname.endsWith(".mp4") ? url.pathname : null;
}

function inlineToken(state: StateCore, type: "html_inline" | "text", content: string): Token {
  const token = new state.Token(type, "", 0);
  token.content = content;
  return token;
}

function filmTokens(state: StateCore, url: string, label: string): Token[] {
  const player =
    `<video controls preload="metadata" playsinline style="max-width:100%;border-radius:8px" ` +
    `src="${markdown.utils.escapeHtml(url)}"></video>`;
  const caption = label ? `<span style="display:block">🎬 ${markdown.utils.escapeHtml(label)}</span>` : "";
  return [inlineToken(state, "html_inline", caption + player)];
}

markdown.core.ruler.push("films", (state) => {
  if (!filmFolders.value.length) return;
  for (const block of state.tokens) {
    if (block.type !== "inline" || !block.children) continue;
    const children: Token[] = [];
    for (let at = 0; at < block.children.length; at++) {
      const token = block.children[at] as Token;
      const linked = token.type === "link_open" ? filmPath(String(token.attrGet("href") ?? "")) : null;
      if (linked) {
        let close = at + 1;
        while (close < block.children.length && block.children[close]?.type !== "link_close") close++;
        const label = block.children.slice(at + 1, close).map((word) => word.content).join("");
        children.push(...filmTokens(state, linked, label));
        at = close;
      } else if (token.type === "text") {
        let rest = 0;
        for (const found of token.content.matchAll(FILM_IN_TEXT)) {
          const path = filmPath(found[0]);
          if (!path) continue;
          if (found.index > rest) children.push(inlineToken(state, "text", token.content.slice(rest, found.index)));
          children.push(...filmTokens(state, path, ""));
          rest = found.index + found[0].length;
        }
        if (rest === 0) children.push(token);
        else if (rest < token.content.length) children.push(inlineToken(state, "text", token.content.slice(rest)));
      } else {
        children.push(token);
      }
    }
    block.children = children;
  }
});

// The server's visualisations of a page (formatting.build_output_iframe): an iframe stays when it shows a file of one
// of AIfred's folders whose pages an answer embeds, resolved, so "../" leads nowhere else; it always runs isolated,
// scripts only, without access to this page (the attribute is set after sanitizing, whatever the HTML said). Every other
// iframe goes. The folders: the chat's output (upload_files.CHAT_OUTPUT_URL) and the documents folder, whose pages
// write_file reports for embedding (upload_files.DOCUMENTS_URL, document_tools).
const EMBEDDED_PAGE_FOLDERS = ["/_upload/chat_output/", "/_upload/documents/"];

function isEmbeddedPage(src: string | null): boolean {
  if (!src) return false;
  const url = new URL(src, window.location.origin);
  return url.origin === window.location.origin && EMBEDDED_PAGE_FOLDERS.some((folder) => url.pathname.startsWith(folder));
}

DOMPurify.addHook("uponSanitizeElement", (node, data) => {
  if (data.tagName === "iframe" && !isEmbeddedPage((node as Element).getAttribute("src"))) {
    node.parentNode?.removeChild(node);
  }
});
DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "IFRAME") node.setAttribute("sandbox", "allow-scripts");
});

// The metrics line under an answer (formatting.py writes it as *( TTFT: … )* or *( Inference: … )*), marked so the bubble
// sets it in the small size; chat_export.py does the same for the export.
// After sanitizing, the line's no-break spaces stand as &nbsp;.
const METRICS_LINE = /<em>(\((?:\s|&nbsp;)*(?:TTFT|Inference):)/g;

export function renderMarkdown(text: string): string {
  const html = DOMPurify.sanitize(markdown.render(text), {
    ADD_TAGS: ["iframe"],
    ADD_ATTR: ["target", "scrolling", "loading"],
  });
  return html.replace(METRICS_LINE, '<em class="metrics">$1');
}
