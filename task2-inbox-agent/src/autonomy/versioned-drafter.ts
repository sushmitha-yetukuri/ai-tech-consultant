import type { BrainResponse } from "../knowledge-client/client.js";
import type { Classification } from "../email/classifier.js";
import type { EmailRecord } from "../email/schema.js";
import { z } from "zod";
import { draftSchema, type Draft } from "../drafting/schemas.js";
import type { Drafter } from "../drafting/drafter.js";
import { callPart7Claude } from "./model-caller.js";

export type DraftPromptVersion = "v1" | "v2";

export class VersionedClaudeDrafter implements Drafter {
  constructor(private readonly model: string, private readonly promptVersion: DraftPromptVersion) {}

  async draft(email: EmailRecord, classification: Classification, brain: BrainResponse): Promise<Draft> {
    const schema = draftSchema.superRefine((draft, context) => {
      if (draft.category !== classification.category || draft.risk !== classification.risk) {
        context.addIssue({ code: z.ZodIssueCode.custom, message: "Draft category and risk must match the classifier" });
      }
      if (brain.status === "answered" && draft.sources.length === 0) {
        context.addIssue({ code: z.ZodIssueCode.custom, message: "Answered drafts must cite Brain evidence" });
      }
      for (const source of draft.sources) {
        const found = brain.status === "answered" && brain.sources.some((item) => item.title === source.title
          && item.url === source.url && item.snippet === source.snippet);
        if (!found) context.addIssue({ code: z.ZodIssueCode.custom, message: "Draft sources must match retrieved Brain evidence" });
      }
    });
    const result = await callPart7Claude({
      task: "email_draft",
      model: this.model,
      promptFile: this.promptVersion === "v1" ? "draft-reply.v1.txt" : "draft.v2.txt",
      payload: JSON.stringify({
        email: { from: email.from, subject: email.subject, body: email.body },
        classification,
        brain: { answer: brain.answer, status: brain.status, sources: brain.sources },
        output_rules: "Use supplied evidence only. No unauthorized financial or date commitments.",
      }),
      schema,
    });
    return { ...result, sources: brain.status === "answered" ? result.sources : [] };
  }
}
