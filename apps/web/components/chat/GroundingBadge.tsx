"use client";
import { ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import type { Grounding } from "@/lib/events";
import { clsj } from "@/lib/format";

/** Shows the verifier's verdict on the answer: grounded / low-confidence / unverified. */
export function GroundingBadge({ g }: { g: Grounding | null }) {
  if (!g || g.status === "ungrounded") return null;
  const unverified = g.status === "unverified";
  const low = !unverified && g.score != null && g.score < 0.6;
  const Icon = unverified ? ShieldQuestion : low ? ShieldAlert : ShieldCheck;
  const tone = unverified || low ? "bg-warnsoft text-warn" : "bg-oksoft text-ok";
  const label = unverified ? "Unverified" : low ? "Low confidence" : "Grounded";
  const claims = g.claims.filter((c) => c.supported).length;
  const title = unverified
    ? "The fact-checker was unavailable, so this answer was not verified against the policies."
    : `${claims}/${g.claims.length} factual claims checked against policy sources${g.score != null ? ` · grounding score ${g.score.toFixed(2)}` : ""}`;
  return (
    <span data-testid="grounding-badge" data-status={g.status} title={title}
      className={clsj("inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium", tone)}>
      <Icon className="h-3 w-3" aria-hidden />
      {label}
      {g.score != null && <span className="tabular-nums">{g.score.toFixed(2)}</span>}
    </span>
  );
}
