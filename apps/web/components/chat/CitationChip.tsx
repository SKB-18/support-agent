"use client";
import { useId } from "react";
import type { Source } from "@/lib/events";

/** Inline [n] citation. Hover or keyboard-focus reveals which policy section it points to. */
export function CitationChip({ n, source }: { n: number; source?: Source }) {
  const id = useId();
  return (
    <span className="group relative ml-0.5 mr-px inline-block align-baseline">
      <button
        type="button"
        aria-describedby={source ? id : undefined}
        aria-label={source ? `Source ${n}: ${source.title}` : `Source ${n}`}
        className="inline-flex h-[1.35em] min-w-[1.35em] items-center justify-center rounded-md bg-accentsoft px-1 text-[0.72em] font-semibold text-accent transition hover:bg-accent hover:text-white focus-visible:bg-accent focus-visible:text-white"
      >
        {n}
      </button>
      {source && (
        <span
          id={id}
          role="tooltip"
          className="pointer-events-none absolute bottom-full left-1/2 z-30 mb-2 hidden w-64 -translate-x-1/2 rounded-xl border border-line bg-panel p-3 text-left text-xs shadow-card group-focus-within:block group-hover:block"
        >
          <span className="block text-[10px] font-semibold uppercase tracking-wide text-muted">Policy source {n}</span>
          <span className="mt-0.5 block font-semibold text-fg">{source.title}</span>
          {source.section && <span className="block text-muted">{source.section}</span>}
          <span className="mt-1.5 flex items-center gap-2 text-muted">
            <span>relevance {source.score.toFixed(2)}</span>
            <span aria-hidden>·</span>
            <span>{source.tiers.join(", ")}</span>
          </span>
        </span>
      )}
    </span>
  );
}
