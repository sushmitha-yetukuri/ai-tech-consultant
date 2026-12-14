import { randomUUID } from "node:crypto";
import { loadEmail } from "../../../../email/load.js";
import { BrainHttpClient } from "../../../../knowledge-client/client.js";
import { DraftPipeline } from "../../../../drafting/pipeline.js";
import { InteractionStore } from "../../../../feedback/store.js";
import { VersionedClaudeDrafter } from "../../../../autonomy/versioned-drafter.js";
import { VersionedClaudeClassifier } from "../../../../autonomy/versioned-classifier.js";
import { interactionForClient, jsonResponse } from "../../view.js";
import type { EmailRecord } from "../../../../email/schema.js";

export const runtime = "nodejs";

export async function POST(request: Request, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  const incomingId = request.headers.get("x-request-id");
  const requestId = incomingId && /^[\x20-\x7e]{1,128}$/.test(incomingId)
    ? incomingId : randomUUID();
  const store = new InteractionStore();
  let email: EmailRecord | null = null;
  try {
    const existing = store.getByEmailId(id);
    if (existing) return jsonResponse({ request_id: existing.requestId ?? requestId,
      interaction: interactionForClient(existing), reused: true }, { headers: { "x-request-id": existing.requestId ?? requestId } });
    email = await loadEmail(id);
    const modelFast = process.env.MODEL_FAST;
    const modelStrong = process.env.MODEL_STRONG;
    if (!modelFast || !modelStrong) {
      store.recordDraftFailure(email.id, "MODEL_FAST and MODEL_STRONG must be configured");
      return jsonResponse({ request_id: requestId, error: "MODEL_FAST and MODEL_STRONG must be configured" }, { status: 503, headers: { "x-request-id": requestId } });
    }
    const promptVersion = store.promptVersion();
    const brain = new BrainHttpClient();
    const pipeline = new DraftPipeline(brain, new VersionedClaudeClassifier(modelFast),
      new VersionedClaudeDrafter(modelStrong, promptVersion === "v2" ? "v2" : "v1"));
    const result = await pipeline.run(email, requestId);
    if (result.status === "brain_unavailable") {
      store.recordDraftFailure(email.id, `Brain unavailable before classification: ${result.message}`);
      return jsonResponse({ status: result.status, request_id: result.request_id, message: result.message, reply: null }, { status: 503, headers: { "x-request-id": result.request_id } });
    }
    const interaction = store.create({ email, classification: result.classification, draft: result.draft,
      promptVersion, modelVersion: `${modelFast};${modelStrong}`, requestId: result.request_id });
    const afterAutonomy = store.tryAutoSend(interaction.id);
    return jsonResponse({ request_id: result.request_id, interaction: interactionForClient(afterAutonomy), reused: false },
      { headers: { "x-request-id": result.request_id } });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Draft generation failed";
    if (email) store.recordDraftFailure(email.id, message);
    const responseId = email ? store.getByEmailId(email.id)?.requestId ?? requestId : requestId;
    return jsonResponse({ request_id: responseId, error: message }, { status: 502, headers: { "x-request-id": responseId } });
  } finally { store.close(); }
}
