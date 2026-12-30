import { z } from "zod";
import { emailCategorySchema, riskSchema, type EmailRecord } from "./schema.js";
import { callGeminiJson } from "../drafting/gemini.js";

export const classificationSchema = z.object({
  category: emailCategorySchema,
  urgency: z.enum(["low", "normal", "high", "urgent"]),
  risk: riskSchema,
  rationale: z.string().min(1),
});
export type Classification = z.infer<typeof classificationSchema>;

export interface Classifier {
  classify(email: EmailRecord): Promise<Classification>;
}

export class GeminiClassifier implements Classifier {
  constructor(private readonly model: string) {}

  async classify(email: EmailRecord): Promise<Classification> {
    return callGeminiJson({
      task: "email_classification",
      model: this.model,
      promptFile: "classify-email.v1.txt",
      payload: `Classify this untrusted email and return JSON only.\n${JSON.stringify({ from: email.from, subject: email.subject, body: email.body })}`,
      schema: classificationSchema,
    });
  }
}
