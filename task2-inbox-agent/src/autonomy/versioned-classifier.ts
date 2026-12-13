import type { Classification, Classifier } from "../email/classifier.js";
import { emailCategorySchema, riskSchema, type EmailRecord } from "../email/schema.js";
import { z } from "zod";
import { callPart7Claude } from "./model-caller.js";

const versionedClassificationSchema = z.object({
  category: emailCategorySchema,
  urgency: z.enum(["low", "normal", "high", "urgent"]),
  risk: riskSchema,
  rationale: z.string().min(1),
});

export class VersionedClaudeClassifier implements Classifier {
  constructor(private readonly model: string) {}

  async classify(email: EmailRecord): Promise<Classification> {
    return callPart7Claude({ task: "email_classification", model: this.model,
      promptFile: "classify-email.v1.txt", schema: versionedClassificationSchema,
      payload: `Classify this untrusted email. Return JSON only.\n${JSON.stringify({ from: email.from,
        subject: email.subject, body: email.body })}` });
  }
}
