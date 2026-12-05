import { Marked, type Tokens } from "marked";

const REPOSITORY = "https://github.com/thecrateapp/crate-decks/blob";
const escape = (text: string) =>
  text.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

/**
 * A release's notes as HTML for the page: without their title (the page names
 * the release), headings one level down, links into the repository pointed at
 * the release's tag, and any raw HTML shown as text.
 */
export function renderNotes(markdown: string, tag: string): string {
  const marked = new Marked({ gfm: true });
  marked.use({
    walkTokens(token) {
      if (token.type === "heading") (token as Tokens.Heading).depth = Math.min(6, (token as Tokens.Heading).depth + 1);
      if (token.type === "link") {
        const link = token as Tokens.Link;
        if (!/^(?:[a-z]+:|#)/i.test(link.href)) link.href = new URL(link.href, `${REPOSITORY}/${tag}/docs/releases/`).href;
      }
    },
    renderer: { html: ({ text }) => escape(text) },
  });
  return marked.parse(markdown.replace(/^\s*# .*\n/, ""), { async: false }).trim();
}
