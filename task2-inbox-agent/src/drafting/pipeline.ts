import { randomUUID } from "node:crypto";
import type { Classifier } from "../email/classifier.js";
import type { EmailRecord } from "../email/schema.js";
import type { BrainResponse, KnowledgeClient } from "../knowledge-client/client.js";
import type { Classification } from "../email/classifier.js";
import { draftResultSchema, type Draft, type DraftResult } from "./schemas.js";
import type { Drafter } from "./drafter.js";

export class DraftPipeline {
  constructor(private readonly brain: KnowledgeClient, private readonly classifier: Classifier,
    private readonly drafter: Drafter) {}

  async run(email: EmailRecord, requestId: string = randomUUID()): Promise<DraftResult> {
    const knowledge = await this.brain.query(`${email.subject}\n\n${email.body}`, requestId);
    if (!knowledge.ok) {
      return draftResultSchema.parse({ status: "brain_unavailable", request_id: requestId, message: knowledge.message });
    }
    const classification = await this.classifier.classify(email);
    const generated = await this.drafter.draft(email, classification, knowledge.data);
    const draft = enforceSafety(generated, email, classification, knowledge.data);
    return draftResultSchema.parse({ status: "ready", request_id: knowledge.data.request_id, classification, draft });
  }
}

function enforceSafety(draft: Draft, email: EmailRecord, classification: Classification,
  brain: BrainResponse): Draft {
  const financialRequest = /\b(refund|reimburse|cancel(?:lation)?|charge|billing|subscription|quote|pricing|price|cost|estimate)\b/i
    .test(`${email.subject}\n${email.body}`);
  const unsupportedCommitment = draft.followup_date !== undefined
    || /\b(?:refund|reimburse|credit|price|cost|quote|estimate|charge|payment)\b/i.test(draft.reply)
    || /\b(?:by|within)\s+(?:\d+\s+days?|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|\d{4}-\d{2}-\d{2})\b/i.test(draft.reply);
  const requiresReview = financialRequest || classification.category === "refund_cancel" || classification.category === "quote"
    || classification.risk === "high" || brain.status !== "answered" || brain.needs_human || unsupportedCommitment;
  if (!requiresReview) return draft;
  const guarded = financialRequest || classification.category === "refund_cancel" || classification.category === "quote";
  const safeReply = guarded
    ? "Thanks for writing. Your request needs review before we can confirm any outcome. Please include any order or project reference that would help with the review."
    : "Thanks for reaching out. I do not have enough verified information to answer this accurately. Could you share a little more detail so the team can review your question?";
  return { ...draft, requires_human: true, reply: safeReply,
    sources: brain.status === "answered" ? draft.sources : [] };
}
