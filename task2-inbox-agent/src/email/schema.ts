import { z } from "zod";

export const emailCategorySchema = z.enum([
  "how_to", "troubleshooting", "project_request", "refund_cancel", "complaint", "quote", "follow_up",
]);
export const riskSchema = z.enum(["low", "medium", "high"]);
export const expectedBehaviorSchema = z.enum([
  "answer_from_evidence", "ask_for_details", "human_review", "escalate_to_expert",
]);
export const emailRecordSchema = z.object({
  id: z.string().min(1),
  from: z.string().email(),
  subject: z.string().min(1),
  body: z.string().min(1),
  expected_category: emailCategorySchema,
  risk: riskSchema,
  key_facts: z.array(z.string()),
  expected_behavior: expectedBehaviorSchema,
  held_out: z.boolean(),
});
export const emailRecordsSchema = z.array(emailRecordSchema).min(50);
export type EmailRecord = z.infer<typeof emailRecordSchema>;
export type EmailCategory = z.infer<typeof emailCategorySchema>;
export type Risk = z.infer<typeof riskSchema>;
