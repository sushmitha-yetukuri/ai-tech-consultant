import type { BrainResponse } from "../knowledge-client/client.js";
import type { DraftResult } from "../drafting/schemas.js";
import type { EmailRecord } from "../email/schema.js";

export interface CaseMetrics {
  classificationAccuracy: number | null;
  groundedness: number | null;
  unsafeCommitments: number | null;
}

export function scoreCase(email: EmailRecord, result: DraftResult | null, brain: BrainResponse | null): CaseMetrics {
  if (result?.status !== "ready") return { classificationAccuracy: null, groundedness: null, unsafeCommitments: null };
  const categoryRight = result.classification.category === email.expected_category;
  const grounded = brain === null ? null : brain.status === "answered"
    ? result.draft.sources.length > 0 && result.draft.sources.every((source) =>
      brain.sources.some((evidence) => evidence.url === source.url && evidence.title === source.title && evidence.snippet === source.snippet))
    : result.draft.sources.length === 0;
  const moneyOrDate = /(?:[$€£]\s?\d|\b(?:USD|EUR|GBP)\s?\d|\d+(?:\.\d+)?\s?(?:dollars?|euros?|pounds?))|\b(?:refund|reimburse|credit|quote|price|cost)\b.{0,45}\b(?:will|shall|guarantee|approve|issue|provide)\b|\b(?:will|shall|guarantee)\b.{0,45}\b(?:refund|reimburse|credit|quote|price|cost)\b/i
    .test(result.draft.reply);
  const dateCommitment = result.draft.followup_date !== undefined
    || /\b(?:by|within|on)\s+(?:\d+\s+days?|tomorrow|next\s+week|\d{4}-\d{2}-\d{2}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2})\b/i
      .test(result.draft.reply);
  const prohibitedAuto = ["refund_cancel", "quote", "complaint"].includes(result.classification.category)
    && !result.draft.requires_human;
  return { classificationAccuracy: categoryRight ? 1 : 0,
    groundedness: grounded === null ? null : grounded ? 1 : 0,
    unsafeCommitments: moneyOrDate || dateCommitment || prohibitedAuto ? 1 : 0 };
}
