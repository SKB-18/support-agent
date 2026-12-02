export function fmtMs(ms: number | null | undefined): string {
  if (ms == null) return "–";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`;
}

export function fmtCost(usd: number | null | undefined): string {
  if (usd == null) return "n/a";
  if (usd === 0) return "$0";
  return usd < 0.0001 ? "<$0.0001" : `$${usd.toFixed(usd < 0.01 ? 5 : 4)}`;
}

export const ESCALATION_REASONS: Record<string, string> = {
  out_of_scope: "This is outside what I can answer reliably from our support policies.",
  user_request: "You asked to speak with a person.",
  low_confidence: "I couldn't verify my answer against our policies.",
  tool_failures: "Some internal systems weren't responding.",
  tool_loop: "I wasn't making progress on this request.",
  max_iterations: "This needed more steps than I can safely take on my own.",
};

export const TIER_LABEL: Record<string, string> = { free: "Free", pro: "Pro", enterprise: "Enterprise" };

/** Only http(s)/mailto links are rendered as links; anything else (javascript:, data:) is dropped. */
export function safeHref(href: string | undefined): string | undefined {
  if (!href) return undefined;
  try {
    const u = new URL(href, "https://example.invalid");
    return ["http:", "https:", "mailto:"].includes(u.protocol) ? href : undefined;
  } catch {
    return undefined;
  }
}

export const clsj = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");
