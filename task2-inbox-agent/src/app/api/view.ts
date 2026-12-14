import type { Interaction } from "../../feedback/store.js";

export function jsonResponse(data: unknown, init: ResponseInit = {}): Response {
  const headers = new Headers(init.headers);
  headers.set("content-type", "application/json; charset=utf-8");
  return new Response(JSON.stringify(data), { ...init, headers });
}

export function interactionForClient(item: Interaction) {
  return {
    id: item.id,
    email: { id: item.email.id, from: item.email.from, subject: item.email.subject, body: item.email.body },
    classification: item.classification,
    draft: item.draft,
    humanEditedReply: item.humanEditedReply,
    finalSentReply: item.finalSentReply,
    promptVersion: item.promptVersion,
    modelVersion: item.modelVersion,
    requestId: item.requestId,
    outcome: item.outcome,
    createdAt: item.createdAt,
    updatedAt: item.updatedAt,
  };
}
