"use client";
import { Children, isValidElement, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import type { Source } from "@/lib/events";
import { safeHref } from "@/lib/format";
import { CitationChip } from "./CitationChip";

/** Turn "[1]" markers inside rendered text into citation chips (recursing through inline elements). */
function withCitations(node: ReactNode, sources: Source[]): ReactNode {
  return Children.map(node, (child) => {
    if (typeof child === "string") {
      return child.split(/(\[\d{1,2}\])/g).map((part, i) => {
        const m = /^\[(\d{1,2})\]$/.exec(part);
        return m ? <CitationChip key={i} n={Number(m[1])} source={sources.find((s) => s.n === Number(m[1]))} /> : part;
      });
    }
    if (isValidElement<{ children?: ReactNode }>(child) && child.props.children !== undefined && typeof child.type === "string") {
      return { ...child, props: { ...child.props, children: withCitations(child.props.children, sources) } };
    }
    return child;
  });
}

/**
 * Renders assistant text. react-markdown never renders raw HTML (no rehype-raw), links are restricted to
 * http(s)/mailto, and images are not rendered at all: model/tool output is untrusted.
 */
export function Markdown({ text, sources = [] }: { text: string; sources?: Source[] }) {
  return (
    <div className="prose-chat break-words text-[15px]" data-testid="markdown">
      <ReactMarkdown
        skipHtml
        components={{
          p: ({ children }) => <p>{withCitations(children, sources)}</p>,
          li: ({ children }) => <li>{withCitations(children, sources)}</li>,
          td: ({ children }) => <td>{withCitations(children, sources)}</td>,
          img: () => null,
          a: ({ href, children }) => {
            const safe = safeHref(href);
            return safe ? <a href={safe} target="_blank" rel="noopener noreferrer nofollow">{children}</a> : <span>{children}</span>;
          },
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
