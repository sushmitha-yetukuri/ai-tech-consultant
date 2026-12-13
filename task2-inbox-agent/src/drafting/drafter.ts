import { z } from "zod";
import type { BrainResponse } from "../knowledge-client/client.js";
import type { Classification } from "../email/classifier.js";
import type { EmailRecord } from "../email/schema.js";
import { draftSchema, type Draft } from "./schemas.js";
import { callClaudeJson } from "./claude.js";

export interface Drafter {
  draft(email: EmailRecord, classification: Classification, brain: BrainResponse): Promise<Draft>;
}

export class ClaudeDrafter implements Drafter {
  constructor(private readonly model: string) {}

  async draft(email: EmailRecord, classification: Classification, brain: BrainResponse): Promise<Draft> {
    const generated = await callClaudeJson({
      task: "email_draft",
      model: this.model,
      promptFile: "draft-reply.v1.txt",
      payload: JSON.stringify({
        email: { from: email.from, subject: email.subject, body: email.body },
        classification,
        brain: { answer: brain.answer, status: brain.status, sources: brain.sources },
        output_rules: "No commitments about refunds, prices, or dates. No statements unsupported by Brain evidence.",
      }),
      schema: draftSchema,
    });
    const sources = brain.status === "answered" ? brain.sources.map(({ title, url, snippet }) => ({ title, url, snippet })) : [];
    const guarded = classification.category === "refund_cancel" || classification.category === "quote";
    const weakEvidence = brain.status !== "answered" || brain.needs_human;
    if (guarded) {
      return { ...generated, category: classification.category, risk: classification.risk,
        sources, requires_human: true,
        reply: "Thanks for writing. Your request needs review before we can confirm any outcome. Please include any order or project reference that would help with the review." };
    }
    if (weakEvidence) {
      return { ...generated, category: classification.category, risk: classification.risk,
        sources, requires_human: true,
        reply: "Thanks for reaching out. I do not have enough verified information to answer this accurately. Could you share a little more detail so the team can review your question?" };
    }
    return { ...generated, category: classification.category, risk: classification.risk, sources,
      requires_human: generated.requires_human || classification.risk === "high" };
  }
}

export const draftResponseSchema = z.object({ draft: draftSchema });
