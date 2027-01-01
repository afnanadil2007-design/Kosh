import type { ReactNode } from "react";

function inline(text: string): ReactNode[] {
  return text
    .split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/g)
    .map((part, index) =>
      index % 2 === 0 ? (
        part
      ) : part.startsWith("`") ? (
        <code key={index}>{part.slice(1, -1)}</code>
      ) : (
        <strong key={index}>{part.slice(2, -2)}</strong>
      ),
    );
}

/** Keeps “20-day” on one line, where a browser may break it after the hyphen. */
export function Days({ children }: { children: string }) {
  return children.split(/(\d+-day)/).map((part, index) =>
    index % 2 ? (
      <span key={index} className="unbroken">
        {part}
      </span>
    ) : (
      part
    ),
  );
}

const bullet = /^\s*[-*] /;
const number = /^\s*\d+\. /;

/**
 * A small, closed subset of Markdown. Everything becomes React text, so markup, links, images
 * and scripts inside an answer or a document are shown as characters and never run.
 */
export function Prose({ children }: { children: string }) {
  return children
    .trim()
    .split(/\n{2,}/)
    .map((part, index) => {
      const lines = part.split("\n");
      const list = lines.every((line) => bullet.test(line))
        ? bullet
        : lines.every((line) => number.test(line))
          ? number
          : null;
      if (list) {
        const items = lines.map((line, item) => (
          <li key={item}>{inline(line.replace(list, ""))}</li>
        ));
        return list === bullet ? (
          <ul key={index}>{items}</ul>
        ) : (
          <ol key={index}>{items}</ol>
        );
      }
      if (lines.length === 1 && /^#{1,6}\s/.test(part))
        return <h4 key={index}>{inline(part.replace(/^#{1,6}\s+/, ""))}</h4>;
      return <p key={index}>{inline(part)}</p>;
    });
}
