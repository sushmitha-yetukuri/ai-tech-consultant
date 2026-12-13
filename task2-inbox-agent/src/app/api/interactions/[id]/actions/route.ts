import { randomUUID } from "node:crypto";
import { z } from "zod";
import { InteractionStore } from "../../../../../feedback/store.js";
import { interactionForClient, jsonResponse } from "../../../view.js";

export const runtime = "nodejs";

const actionSchema = z.object({
  action: z.enum(["approve", "edit_send", "reject_write_own", "escalate"]),
  finalReply: z.string().max(20_000).optional(),
  correctionReason: z.string().max(1_000).optional(),
}).strict();
const pathSchema = z.string().min(1).max(128);

export async function POST(request: Request, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  const rawRequestId = request.headers.get("idempotency-key");
  const requestId = rawRequestId && pathSchema.safeParse(rawRequestId).success ? rawRequestId : randomUUID();
  const store = new InteractionStore();
  try {
    const parsed = actionSchema.safeParse(await request.json().catch(() => null));
    if (!parsed.success) {
      store.recordFailedCheck(id, requestId, `Invalid review action: ${parsed.error.message}`);
      return jsonResponse({ error: "Invalid action payload", details: parsed.error.issues }, { status: 400 });
    }
    if (!rawRequestId || !pathSchema.safeParse(rawRequestId).success) {
      store.recordFailedCheck(id, requestId, "Missing or invalid Idempotency-Key header");
      return jsonResponse({ error: "Idempotency-Key header is required" }, { status: 400 });
    }
    const reviewerValue = request.headers.get("x-reviewer")?.trim();
    if (!reviewerValue || reviewerValue.length > 120) {
      store.recordFailedCheck(id, requestId, "Missing named reviewer");
      return jsonResponse({ error: "x-reviewer must contain a name of at most 120 characters" }, { status: 400 });
    }
    const reviewer = reviewerValue;
    const action = store.applyAction({ interactionId: id, requestId, action: parsed.data.action,
      reviewer, ...(parsed.data.finalReply === undefined ? {} : { finalReply: parsed.data.finalReply }),
      ...(parsed.data.correctionReason === undefined ? {} : { correctionReason: parsed.data.correctionReason }) });
    return jsonResponse({ interaction: interactionForClient(action),
      history: store.history(id), autonomy: store.getAutonomyState(action.classification.category) });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Could not record review action";
    if (message !== "Interaction not found") {
      try { store.recordFailedCheck(id, `${requestId}:failed-check`, message); } catch { /* Keep the original API error. */ }
    }
    const status = message === "Interaction not found" ? 404 : 400;
    return jsonResponse({ error: message }, { status });
  } finally { store.close(); }
}
