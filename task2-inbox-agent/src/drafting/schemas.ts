import { z } from "zod";
import { emailCategorySchema, riskSchema } from "../email/schema.js";

export const draftSchema = z.object({
  category: emailCategorySchema,
  summary: z.string().min(1),
  reply: z.string().min(1),
  sources: z.array(z.object({ title: z.string(), url: z.string().url(), snippet: z.string() })),
  risk: riskSchema,
  requires_human: z.boolean(),
  followup_date: z.string().date().optional(),
}).strict();
export type Draft = z.infer<typeof draftSchema>;

export const draftResultSchema = z.discriminatedUnion("status", [
  z.object({ status: z.literal("ready"), request_id: z.string().min(1), classification: z.object({
    category: emailCategorySchema,
    urgency: z.enum(["low", "normal", "high", "urgent"]),
    risk: riskSchema,
    rationale: z.string(),
  }), draft: draftSchema }),
  z.object({ status: z.literal("brain_unavailable"), request_id: z.string().min(1), message: z.string() }),
]);
export type DraftResult = z.infer<typeof draftResultSchema>;
