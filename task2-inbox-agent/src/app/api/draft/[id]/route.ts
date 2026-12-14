import { loadEmail } from "../../../../email/load.js";
import { BrainHttpClient } from "../../../../knowledge-client/client.js";
import { DraftPipeline } from "../../../../drafting/pipeline.js";
import { InteractionStore } from "../../../../feedback/store.js";
import { VersionedClaudeDrafter } from "../../../../autonomy/versioned-drafter.js";
import { VersionedClaudeClassifier } from "../../../../autonomy/versioned-classifier.js";
import { interactionForClient, jsonResponse } from "../../view.js";
import type { EmailRecord } from "../../../../email/schema.js";

export const runtime = "nodejs";

export async function POST(_request: Request, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  const store = new InteractionStore();
  let email: EmailRecord | null = null;
  try {
    const existing = store.getByEmailId(id);
    if (existing) return jsonResponse({ interaction: interactionForClient(existing), reused: true });
    email = await loadEmail(id);
    const modelFast = process.env.MODEL_FAST;
    const modelStrong = process.env.MODEL_STRONG;
    if (!modelFast || !modelStrong) {
      store.recordDraftFailure(email.id, "MODEL_FAST and MODEL_STRONG must be configured");
      return jsonResponse({ error: "MODEL_FAST and MODEL_STRONG must be configured" }, { status: 503 });
    }
    const promptVersion = store.promptVersion();
    const brain = new BrainHttpClient();
    const pipeline = new DraftPipeline(brain, new VersionedClaudeClassifier(modelFast),
      new VersionedClaudeDrafter(modelStrong, promptVersion === "v2" ? "v2" : "v1"));
    const result = await pipeline.run(email);
    if (result.status === "brain_unavailable") {
      store.recordDraftFailure(email.id, `Brain unavailable before classification: ${result.message}`);
      return jsonResponse({ status: result.status, message: result.message, reply: null }, { status: 503 });
    }
    const interaction = store.create({ email, classification: result.classification, draft: result.draft,
      promptVersion, modelVersion: `${modelFast};${modelStrong}` });
    const afterAutonomy = store.tryAutoSend(interaction.id);
    return jsonResponse({ interaction: interactionForClient(afterAutonomy), reused: false });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Draft generation failed";
    if (email) store.recordDraftFailure(email.id, message);
    return jsonResponse({ error: message }, { status: 502 });
  } finally { store.close(); }
}
